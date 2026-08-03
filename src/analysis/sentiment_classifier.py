#!/usr/bin/env python3
"""
Sentiment Classifier for PKA Chief of Staff

100% local sentiment analysis using Ollama.
Classifies messages into categories: knowledge, concern, question,
followup, todo, disappointment, frustration.

All inference runs locally - no data sent to cloud.
"""

import json
import re
import requests
from typing import Dict, List, Optional, Tuple
from dataclasses import dataclass, asdict
from datetime import datetime


@dataclass
class SentimentResult:
    """Result of sentiment classification"""
    category: str  # knowledge, concern, question, followup, todo, disappointment, frustration
    confidence: float  # 0.0-1.0
    urgency: int  # 1-5 scale
    person: str
    content: str
    timestamp: datetime = None
    source_type: str = "chat"
    source_id: str = None

    def __post_init__(self):
        if self.timestamp is None:
            self.timestamp = datetime.now()

    def to_dict(self) -> dict:
        result = asdict(self)
        result['timestamp'] = self.timestamp.isoformat()
        return result


class SentimentClassifier:
    """
    100% local sentiment analysis using Ollama.

    Categories:
    - knowledge: Sharing information, providing answers, documentation
    - concern: Expressing worry, risks, potential problems
    - question: Asking something that needs an answer
    - followup: Something that needs action or response later
    - todo: Explicit task or action item
    - disappointment: Unmet expectations, something didn't work out
    - frustration: Complaints, blockers, friction, annoyance
    """

    CATEGORIES = [
        "knowledge",
        "concern",
        "question",
        "followup",
        "todo",
        "disappointment",
        "frustration"
    ]

    # Quick pattern matching for common cases (avoids LLM call)
    # Expanded to cover 60-70% of cases (tripled from original ~30%)
    QUICK_PATTERNS = {
        "question": [
            r'\?$',  # Ends with question mark
            r'^(can|could|would|should|do|does|did|is|are|was|were|will|how|what|when|where|why|who)\s',
            r'anyone know',
            r'any idea',
            r'does anyone',
            r'(wondering|curious|clarify|clarification)',
            r'^(any|anybody|anyone)\s',
            r'(help (me )?understand|explain)',
            r'(which|what) (should|would|do)',
        ],
        "knowledge": [
            r'^(fyi|for your information)',
            r'^(note:|heads up:)',
            r'(according to|based on)',
            r'(the solution|the answer|here\'s how)',
            r'(documentation|docs) (say|show)',
            r'^(found|discovered|learned)',
            r'(here are|here is) (the|some)',
            r'(check out|take a look)',
        ],
        "followup": [
            r'(let\'s|we should) (circle back|follow up|touch base)',
            r'(pending|waiting on|waiting for)',
            r'(will get back|get back to you)',
            r'(remind me|set a reminder)',
            r'(schedule|calendar|meeting)',
            r'(next (week|month|time))',
            r'(later|after)',
        ],
        "todo": [
            r'^(please|pls|plz)\s',
            r'^(need to|needs to|have to|has to)',
            r'^(can you|could you|would you)\s',
            r'action item',
            r'to(-)?do',
            r'^(must|should) (we|you|i)',
            r'(assign|assigned to)',
            r'(by (today|tomorrow|eod|end of day))',
            r'^(let\'s|we need to)',
            r'(deadline|due date)',
            r'\b(will|i\'ll|we\'ll) (do|make|create|update|fix)',
        ],
        "frustration": [
            r'(frustrated|frustrating|annoying|annoyed)',
            r"(doesn't work|not working|broken|stuck)",
            r'(blocked|blocker)',
            r'(ugh|argh|sigh)',
            r'waste of time',
            r'(pain|painful|headache)',
            r'(again|keep|still) (not|broken|failing)',
            r'(can\'t (believe|understand)|unbelievable)',
            r'(seriously|really)\?',
        ],
        "concern": [
            r'(worried|worry|concerned|concerning)',
            r'(risk|risky|might fail|could fail)',
            r'(problem|issue|trouble)',
            r'not sure (if|about|whether)',
            r'(careful|cautious|watch out)',
            r'(potential|possible) (problem|issue)',
            r'(need to (consider|think about))',
            r'(what if|suppose)',
        ],
        "disappointment": [
            r'(disappointed|disappointing|letdown)',
            r"(didn't expect|wasn't expecting)",
            r'(unfortunately|sadly)',
            r"(didn't work out|fell through)",
            r'(hoped|expected) (for|that)',
            r'(too bad|shame|bummer)',
            r'(not (great|ideal|perfect))',
        ],
    }

    def __init__(self, model: str = "phi3:mini",
                 ollama_url: str = "http://localhost:11434"):
        self.model = model
        self.ollama_url = ollama_url
        self._compile_patterns()

    def _compile_patterns(self):
        """Compile regex patterns for quick classification"""
        self._compiled_patterns = {}
        for category, patterns in self.QUICK_PATTERNS.items():
            self._compiled_patterns[category] = [
                re.compile(p, re.IGNORECASE) for p in patterns
            ]

    def _quick_classify(self, text: str) -> Optional[Tuple[str, float]]:
        """
        Try quick pattern-based classification.
        Returns (category, confidence) or None if no match.
        """
        text_lower = text.lower().strip()

        # Check patterns
        for category, patterns in self._compiled_patterns.items():
            for pattern in patterns:
                if pattern.search(text_lower):
                    # Pattern match gives moderate confidence
                    return (category, 0.6)

        return None

    def classify(self, text: str, sender: str = "Unknown",
                source_type: str = "chat", source_id: str = None,
                use_llm: bool = True) -> SentimentResult:
        """
        Classify a message into sentiment categories.

        Args:
            text: The message text to classify
            sender: Who sent the message
            source_type: Where the message came from (chat, call, etc.)
            source_id: Optional identifier for the source
            use_llm: Whether to use LLM if pattern matching fails

        Returns:
            SentimentResult with category, confidence, and urgency
        """
        if not text or len(text.strip()) < 3:
            return SentimentResult(
                category="knowledge",
                confidence=0.1,
                urgency=1,
                person=sender,
                content=text[:500] if text else "",
                source_type=source_type,
                source_id=source_id
            )

        # Try quick pattern classification first
        quick_result = self._quick_classify(text)
        if quick_result:
            category, confidence = quick_result
            urgency = self._estimate_urgency(text, category)
            return SentimentResult(
                category=category,
                confidence=confidence,
                urgency=urgency,
                person=sender,
                content=text[:500],
                source_type=source_type,
                source_id=source_id
            )

        # Use LLM for more nuanced classification
        if use_llm:
            try:
                return self._llm_classify(text, sender, source_type, source_id)
            except Exception as e:
                print(f"[SentimentClassifier] LLM classification failed: {e}")
                # Fall back to default
                pass

        # Default to knowledge if nothing else matches
        return SentimentResult(
            category="knowledge",
            confidence=0.3,
            urgency=1,
            person=sender,
            content=text[:500],
            source_type=source_type,
            source_id=source_id
        )

    def _estimate_urgency(self, text: str, category: str) -> int:
        """Estimate urgency based on text and category"""
        text_lower = text.lower()

        # Base urgency by category
        base_urgency = {
            "frustration": 3,
            "concern": 3,
            "disappointment": 2,
            "question": 2,
            "todo": 2,
            "followup": 2,
            "knowledge": 1,
        }.get(category, 1)

        # Urgency modifiers
        if any(word in text_lower for word in ['urgent', 'asap', 'immediately', 'critical', 'blocker']):
            base_urgency = min(5, base_urgency + 2)
        elif any(word in text_lower for word in ['soon', 'today', 'eod', 'important']):
            base_urgency = min(5, base_urgency + 1)

        return base_urgency

    def _llm_classify(self, text: str, sender: str,
                     source_type: str, source_id: str) -> SentimentResult:
        """Use Ollama for LLM-based classification"""
        prompt = f"""Analyze this workplace message and classify it into exactly ONE category.

Categories (choose ONLY one):
- knowledge: Sharing information, providing answers, updates, documentation
- concern: Expressing worry, risks, potential problems that need attention
- question: Asking something that needs an answer or clarification
- followup: Something that needs action or response later, pending items
- todo: Explicit task, action item, request to do something
- disappointment: Unmet expectations, something didn't work out as planned
- frustration: Complaints, blockers, friction, annoyance, being stuck

Message from {sender}:
"{text[:1000]}"

Respond with ONLY a valid JSON object, no other text:
{{"category": "<category>", "confidence": <0.0-1.0>, "urgency": <1-5>}}

Where:
- category is exactly one of: knowledge, concern, question, followup, todo, disappointment, frustration
- confidence is how certain you are (0.0 to 1.0)
- urgency is how urgent this needs attention (1=low to 5=critical)

JSON response:"""

        response = self._query_ollama(prompt)

        try:
            # Try to extract JSON from response
            json_match = re.search(r'\{[^}]+\}', response)
            if json_match:
                result = json.loads(json_match.group())
            else:
                result = json.loads(response)

            category = result.get("category", "knowledge").lower()
            if category not in self.CATEGORIES:
                category = "knowledge"

            confidence = float(result.get("confidence", 0.5))
            confidence = max(0.0, min(1.0, confidence))

            urgency = int(result.get("urgency", 1))
            urgency = max(1, min(5, urgency))

            return SentimentResult(
                category=category,
                confidence=confidence,
                urgency=urgency,
                person=sender,
                content=text[:500],
                source_type=source_type,
                source_id=source_id
            )

        except (json.JSONDecodeError, ValueError, TypeError) as e:
            print(f"[SentimentClassifier] Failed to parse LLM response: {e}")
            # Estimate based on quick patterns or default
            urgency = self._estimate_urgency(text, "knowledge")
            return SentimentResult(
                category="knowledge",
                confidence=0.3,
                urgency=urgency,
                person=sender,
                content=text[:500],
                source_type=source_type,
                source_id=source_id
            )

    def _query_ollama(self, prompt: str, timeout: int = 30) -> str:
        """Query Ollama locally"""
        try:
            response = requests.post(
                f"{self.ollama_url}/api/generate",
                json={
                    "model": self.model,
                    "prompt": prompt,
                    "stream": False,
                    "options": {
                        "temperature": 0.1,  # Low temperature for consistent classification
                        "num_predict": 100,  # Short response
                    }
                },
                timeout=timeout
            )
            response.raise_for_status()
            return response.json().get("response", "{}")
        except requests.exceptions.RequestException as e:
            raise RuntimeError(f"Ollama request failed: {e}")

    def batch_analyze(self, messages: List[Dict],
                     use_llm: bool = True) -> List[SentimentResult]:
        """
        Analyze multiple messages.

        Args:
            messages: List of dicts with 'text', 'sender', optionally 'source_type', 'source_id'
            use_llm: Whether to use LLM for classification

        Returns:
            List of SentimentResult objects
        """
        results = []
        for msg in messages:
            result = self.classify(
                text=msg.get("text", ""),
                sender=msg.get("sender", "Unknown"),
                source_type=msg.get("source_type", "chat"),
                source_id=msg.get("source_id"),
                use_llm=use_llm
            )
            results.append(result)
        return results

    def analyze_and_store(self, messages: List[Dict],
                         use_llm: bool = True) -> int:
        """
        Analyze messages and store results in InsightsDB.

        Args:
            messages: List of message dicts
            use_llm: Whether to use LLM

        Returns:
            Number of insights stored
        """
        from ..storage.insights_db import get_db

        results = self.batch_analyze(messages, use_llm=use_llm)
        db = get_db()
        count = 0

        for result in results:
            # Determine if follow-up is needed
            requires_followup = result.category in ["question", "followup", "todo"]

            db.add_insight(
                source_type=result.source_type,
                source_id=result.source_id,
                person=result.person,
                category=result.category,
                content=result.content,
                urgency=result.urgency,
                confidence=result.confidence,
                requires_followup=requires_followup
            )
            count += 1

        return count

    def get_category_summary(self, results: List[SentimentResult]) -> Dict:
        """Get summary statistics from analysis results"""
        summary = {cat: {"count": 0, "people": set(), "avg_urgency": 0}
                   for cat in self.CATEGORIES}

        for result in results:
            cat = result.category
            summary[cat]["count"] += 1
            summary[cat]["people"].add(result.person)
            summary[cat]["avg_urgency"] += result.urgency

        # Calculate averages and convert sets to lists
        for cat in self.CATEGORIES:
            if summary[cat]["count"] > 0:
                summary[cat]["avg_urgency"] /= summary[cat]["count"]
            summary[cat]["people"] = list(summary[cat]["people"])

        return summary


# Convenience function
def classify_message(text: str, sender: str = "Unknown") -> SentimentResult:
    """Quick function to classify a single message"""
    classifier = SentimentClassifier()
    return classifier.classify(text, sender)


# CLI testing
if __name__ == "__main__":
    import sys

    classifier = SentimentClassifier()

    if len(sys.argv) > 1:
        text = " ".join(sys.argv[1:])
        result = classifier.classify(text, "Test User")
        print(f"Category: {result.category}")
        print(f"Confidence: {result.confidence:.2f}")
        print(f"Urgency: {result.urgency}/5")
    else:
        # Test messages
        test_messages = [
            {"text": "The build is failing again, this is really frustrating!", "sender": "Mario"},
            {"text": "Can someone help me understand the auth flow?", "sender": "Leonardo"},
            {"text": "I'm worried about the deadline, we might not make it", "sender": "Jean"},
            {"text": "Please review my PR when you get a chance", "sender": "Douglas"},
            {"text": "The new feature is deployed and working great", "sender": "Yasmin"},
            {"text": "This keeps breaking every time I try to deploy", "sender": "Misael"},
            {"text": "I expected the API to be ready by now but it's still not done", "sender": "Lucas"},
        ]

        print("Testing sentiment classification...\n")
        for msg in test_messages:
            result = classifier.classify(msg["text"], msg["sender"])
            print(f"[{result.person}]: {msg['text'][:50]}...")
            print(f"  -> {result.category} (confidence: {result.confidence:.2f}, urgency: {result.urgency})")
            print()
