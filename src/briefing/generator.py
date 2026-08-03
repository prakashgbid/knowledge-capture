#!/usr/bin/env python3
"""
Executive Briefing Generator for PKA Chief of Staff

Generates daily briefings using local AI (Ollama).
All processing happens locally - no data sent to cloud.

Briefing includes:
- Critical alerts
- People concerns
- Pending follow-ups
- Sprint/release status (when available)
- Sentiment overview
"""

import requests
from datetime import datetime, timedelta
from typing import Dict, List, Optional
from dataclasses import dataclass


@dataclass
class Briefing:
    """Executive briefing structure"""
    date: str
    summary: str
    alerts: List[Dict]
    people_concerns: List[Dict]
    followups: List[Dict]
    sentiment_overview: Dict
    sprint_status: Optional[Dict] = None
    generated_at: str = None

    def __post_init__(self):
        if self.generated_at is None:
            self.generated_at = datetime.now().isoformat()

    def to_dict(self) -> dict:
        return {
            "date": self.date,
            "summary": self.summary,
            "alerts": self.alerts,
            "people_concerns": self.people_concerns,
            "followups": self.followups,
            "sentiment_overview": self.sentiment_overview,
            "sprint_status": self.sprint_status,
            "generated_at": self.generated_at
        }

    def to_text(self) -> str:
        """Generate human-readable briefing text"""
        lines = [
            "=" * 60,
            f"DAILY BRIEFING - {self.date}",
            "=" * 60,
            "",
            self.summary,
            "",
        ]

        if self.alerts:
            lines.append("-" * 40)
            lines.append("ACTIVE ALERTS")
            lines.append("-" * 40)
            for alert in self.alerts:
                severity = alert.get('severity', 1)
                lines.append(f"  [{severity}/5] {alert.get('title', 'Alert')}")
                if alert.get('content'):
                    lines.append(f"       {alert['content'][:80]}...")
            lines.append("")

        if self.people_concerns:
            lines.append("-" * 40)
            lines.append("PEOPLE NEEDING ATTENTION")
            lines.append("-" * 40)
            for person in self.people_concerns:
                name = person.get('name', 'Unknown')
                concerns = person.get('open_concerns', 0)
                questions = person.get('open_questions', 0)
                trend = person.get('sentiment_trend', 'stable')
                lines.append(f"  {name}: {concerns} concerns, {questions} questions (trend: {trend})")
            lines.append("")

        if self.followups:
            lines.append("-" * 40)
            lines.append("PENDING FOLLOW-UPS")
            lines.append("-" * 40)
            for followup in self.followups:
                person = followup.get('person', 'Unknown')
                topic = followup.get('topic', '')
                overdue = "[OVERDUE] " if followup.get('is_overdue') else ""
                lines.append(f"  {overdue}{person}: {topic[:60]}")
            lines.append("")

        if self.sentiment_overview:
            lines.append("-" * 40)
            lines.append("SENTIMENT OVERVIEW (Last 7 days)")
            lines.append("-" * 40)
            by_category = self.sentiment_overview.get('by_category', {})
            for cat, count in sorted(by_category.items(), key=lambda x: -x[1]):
                lines.append(f"  {cat}: {count}")
            lines.append("")

        lines.append("=" * 60)
        lines.append(f"Generated at {self.generated_at}")
        lines.append("=" * 60)

        return "\n".join(lines)


class BriefingGenerator:
    """
    Generates executive briefings using local AI.
    All inference runs locally via Ollama.
    """

    def __init__(self, db=None, model: str = "llama3:8b",
                 ollama_url: str = "http://localhost:11434"):
        """
        Initialize briefing generator.

        Args:
            db: InsightsDB instance (or None to use default)
            model: Ollama model to use
            ollama_url: Ollama server URL
        """
        if db is None:
            from ..storage.insights_db import get_db
            db = get_db()

        self.db = db
        self.model = model
        self.ollama_url = ollama_url

    def generate_daily_briefing(self, use_ai_summary: bool = True) -> Briefing:
        """
        Generate the daily executive briefing.

        Args:
            use_ai_summary: Whether to generate AI summary (slower but better)

        Returns:
            Briefing object
        """
        today = datetime.now().strftime("%Y-%m-%d")

        # Gather data
        alerts = self.db.get_active_alerts()
        people = self.db.get_all_people()
        followups = self.db.get_pending_followups()
        sentiment = self.db.get_sentiment_summary(days=7)

        # Filter people with concerns
        people_with_concerns = [
            p for p in people
            if p.get('open_concerns', 0) > 0 or p.get('open_questions', 0) > 0
        ]

        # Sort by concern count
        people_with_concerns.sort(
            key=lambda p: (p.get('open_concerns', 0) + p.get('open_questions', 0)),
            reverse=True
        )

        # Generate summary
        if use_ai_summary:
            summary = self._generate_ai_summary(
                alerts, people_with_concerns, followups, sentiment
            )
        else:
            summary = self._generate_simple_summary(
                alerts, people_with_concerns, followups
            )

        return Briefing(
            date=today,
            summary=summary,
            alerts=alerts[:10],
            people_concerns=people_with_concerns[:10],
            followups=followups[:10],
            sentiment_overview=sentiment
        )

    def generate_person_briefing(self, name: str) -> Dict:
        """
        Generate a briefing focused on a specific person.

        Args:
            name: Person's name

        Returns:
            Dict with person-specific briefing
        """
        person = self.db.get_person(name)
        if not person:
            return {"error": f"Person '{name}' not found"}

        insights = self.db.get_insights_by_person(name, limit=30)
        concerns = self.db.get_concerns_by_person(name, limit=10)

        # Group insights by category
        by_category = {}
        for insight in insights:
            cat = insight['category']
            if cat not in by_category:
                by_category[cat] = []
            by_category[cat].append(insight)

        # Generate AI analysis if we have enough data
        analysis = ""
        if len(insights) >= 3:
            analysis = self._generate_person_analysis(name, insights, concerns)

        return {
            "person": person,
            "insights_by_category": {
                cat: items[:5] for cat, items in by_category.items()
            },
            "open_concerns": concerns,
            "analysis": analysis,
            "generated_at": datetime.now().isoformat()
        }

    def _generate_ai_summary(self, alerts: List[Dict],
                            people_concerns: List[Dict],
                            followups: List[Dict],
                            sentiment: Dict) -> str:
        """Generate AI-powered executive summary"""
        # Build context for AI
        context_parts = []

        if alerts:
            alert_summary = ", ".join([
                f"{a['title']} (severity {a['severity']})"
                for a in alerts[:5]
            ])
            context_parts.append(f"Active alerts: {alert_summary}")

        if people_concerns:
            people_summary = ", ".join([
                f"{p['name']} ({p.get('open_concerns', 0)} concerns)"
                for p in people_concerns[:5]
            ])
            context_parts.append(f"People needing attention: {people_summary}")

        if followups:
            overdue = sum(1 for f in followups if f.get('is_overdue'))
            context_parts.append(f"Pending follow-ups: {len(followups)} total, {overdue} overdue")

        if sentiment.get('by_category'):
            cat = sentiment['by_category']
            concerns = cat.get('concern', 0) + cat.get('frustration', 0)
            questions = cat.get('question', 0)
            context_parts.append(f"This week: {concerns} concerns/frustrations, {questions} questions")

        context = "\n".join(context_parts)

        prompt = f"""You are an AI assistant helping a Technology Director with their daily briefing.
Based on the following data, write a brief (2-3 sentences) executive summary highlighting the most important items that need attention today.

Data:
{context}

Write a concise, actionable executive summary:"""

        try:
            response = self._query_ollama(prompt)
            return response.strip()
        except Exception as e:
            print(f"[BriefingGenerator] AI summary failed: {e}")
            return self._generate_simple_summary(alerts, people_concerns, followups)

    def _generate_simple_summary(self, alerts: List[Dict],
                                people_concerns: List[Dict],
                                followups: List[Dict]) -> str:
        """Generate simple rule-based summary"""
        parts = []

        if alerts:
            high_severity = sum(1 for a in alerts if a.get('severity', 1) >= 4)
            if high_severity:
                parts.append(f"{high_severity} high-priority alert(s) need attention")
            else:
                parts.append(f"{len(alerts)} alert(s) active")

        if people_concerns:
            parts.append(f"{len(people_concerns)} team member(s) have open concerns")

        if followups:
            overdue = sum(1 for f in followups if f.get('is_overdue'))
            if overdue:
                parts.append(f"{overdue} follow-up(s) are overdue")
            else:
                parts.append(f"{len(followups)} follow-up(s) pending")

        if not parts:
            return "No urgent items requiring attention today."

        return ". ".join(parts) + "."

    def _generate_person_analysis(self, name: str,
                                 insights: List[Dict],
                                 concerns: List[Dict]) -> str:
        """Generate AI analysis for a specific person"""
        # Build context
        recent_messages = [
            f"- [{i['category']}] {i['content'][:100]}"
            for i in insights[:10]
        ]
        messages_text = "\n".join(recent_messages)

        prompt = f"""Analyze the following recent communications from {name} and provide a brief assessment.

Recent messages:
{messages_text}

Open concerns: {len(concerns)}

In 2-3 sentences, describe:
1. {name}'s current sentiment/mood
2. Any patterns or recurring themes
3. Suggested actions for their manager

Analysis:"""

        try:
            response = self._query_ollama(prompt)
            return response.strip()
        except Exception as e:
            print(f"[BriefingGenerator] Person analysis failed: {e}")
            return ""

    def _query_ollama(self, prompt: str, timeout: int = 60) -> str:
        """Query Ollama locally"""
        try:
            response = requests.post(
                f"{self.ollama_url}/api/generate",
                json={
                    "model": self.model,
                    "prompt": prompt,
                    "stream": False,
                    "options": {
                        "temperature": 0.3,
                        "num_predict": 200,
                    }
                },
                timeout=timeout
            )
            response.raise_for_status()
            return response.json().get("response", "")
        except requests.exceptions.RequestException as e:
            raise RuntimeError(f"Ollama request failed: {e}")


# Convenience functions
def generate_briefing() -> Briefing:
    """Quick function to generate today's briefing"""
    generator = BriefingGenerator()
    return generator.generate_daily_briefing()


def print_briefing():
    """Generate and print today's briefing"""
    briefing = generate_briefing()
    print(briefing.to_text())


if __name__ == "__main__":
    print_briefing()
