#!/usr/bin/env python3
"""
Continuous Learning System for PKA
Learns from user feedback to improve suggestions over time
"""

import sqlite3
import json
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple
from dataclasses import dataclass
from enum import Enum
from pathlib import Path


class FeedbackType(Enum):
    """Type of feedback"""
    THUMBS_UP = "thumbs_up"
    THUMBS_DOWN = "thumbs_down"
    EDITED = "edited"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    RATING = "rating"


@dataclass
class FeedbackEntry:
    """Single feedback entry"""
    id: int
    agent: str
    task_type: str
    input_context: str
    output: str
    feedback_type: FeedbackType
    feedback_value: str  # Rating (1-5), edit distance, or boolean
    user_edit: Optional[str]
    timestamp: datetime


@dataclass
class LearningInsight:
    """Insight from learning analysis"""
    category: str
    finding: str
    confidence: float
    recommended_action: str


class FeedbackDatabase:
    """Database for storing feedback"""

    def __init__(self, db_path: str = "data/feedback.db"):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = None
        self._init_database()

    def _init_database(self):
        """Initialize feedback database"""
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.row_factory = sqlite3.Row

        cursor = self.conn.cursor()

        # Feedback table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS feedback (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agent TEXT NOT NULL,
                task_type TEXT NOT NULL,
                input_context TEXT,
                output TEXT,
                feedback_type TEXT NOT NULL,
                feedback_value TEXT,
                user_edit TEXT,
                timestamp DATETIME NOT NULL,
                metadata JSON
            )
        """)

        # Learning insights table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS learning_insights (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category TEXT,
                finding TEXT,
                confidence REAL,
                recommended_action TEXT,
                applied BOOLEAN DEFAULT 0,
                created_at DATETIME,
                applied_at DATETIME
            )
        """)

        # Prompt versions table (for A/B testing)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS prompt_versions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agent TEXT,
                task_type TEXT,
                prompt_template TEXT,
                version INTEGER,
                active BOOLEAN DEFAULT 0,
                performance_score REAL,
                created_at DATETIME
            )
        """)

        # Create indexes
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_feedback_agent ON feedback(agent)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_feedback_task ON feedback(task_type)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_feedback_timestamp ON feedback(timestamp)")

        self.conn.commit()

    def add_feedback(
        self,
        agent: str,
        task_type: str,
        input_context: str,
        output: str,
        feedback_type: FeedbackType,
        feedback_value: str,
        user_edit: Optional[str] = None,
        metadata: Optional[Dict] = None
    ) -> int:
        """Add feedback entry"""
        cursor = self.conn.cursor()

        cursor.execute("""
            INSERT INTO feedback (agent, task_type, input_context, output, feedback_type, feedback_value, user_edit, timestamp, metadata)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            agent,
            task_type,
            input_context,
            output,
            feedback_type.value,
            feedback_value,
            user_edit,
            datetime.now().isoformat(),
            json.dumps(metadata) if metadata else None
        ))

        self.conn.commit()
        return cursor.lastrowid

    def get_feedback_by_agent(
        self,
        agent: str,
        days_back: int = 30,
        limit: int = 100
    ) -> List[FeedbackEntry]:
        """Get feedback for specific agent"""
        cursor = self.conn.cursor()

        cutoff = datetime.now() - timedelta(days=days_back)

        cursor.execute("""
            SELECT * FROM feedback
            WHERE agent = ? AND timestamp >= ?
            ORDER BY timestamp DESC
            LIMIT ?
        """, (agent, cutoff.isoformat(), limit))

        rows = cursor.fetchall()
        return [self._row_to_feedback(row) for row in rows]

    def get_feedback_by_task(
        self,
        task_type: str,
        days_back: int = 30
    ) -> List[FeedbackEntry]:
        """Get feedback for specific task type"""
        cursor = self.conn.cursor()

        cutoff = datetime.now() - timedelta(days=days_back)

        cursor.execute("""
            SELECT * FROM feedback
            WHERE task_type = ? AND timestamp >= ?
            ORDER BY timestamp DESC
        """, (task_type, cutoff.isoformat()))

        rows = cursor.fetchall()
        return [self._row_to_feedback(row) for row in rows]

    def _row_to_feedback(self, row) -> FeedbackEntry:
        """Convert DB row to FeedbackEntry"""
        return FeedbackEntry(
            id=row["id"],
            agent=row["agent"],
            task_type=row["task_type"],
            input_context=row["input_context"],
            output=row["output"],
            feedback_type=FeedbackType(row["feedback_type"]),
            feedback_value=row["feedback_value"],
            user_edit=row["user_edit"],
            timestamp=datetime.fromisoformat(row["timestamp"])
        )

    def close(self):
        """Close database"""
        if self.conn:
            self.conn.close()


class LearningEngine:
    """
    Analyzes feedback and generates learning insights.

    Learning mechanisms:
    1. Acceptance rate analysis (which suggestions work?)
    2. Edit distance analysis (how much do users modify?)
    3. Pattern detection (what contexts lead to good/bad suggestions?)
    4. Preference learning (user's writing style, priorities)
    5. Confidence calibration (adjust confidence thresholds)
    """

    def __init__(self, db: FeedbackDatabase):
        self.db = db

    def analyze_agent_performance(
        self,
        agent: str,
        days_back: int = 7
    ) -> Dict:
        """
        Analyze agent performance over time.

        Returns:
            Dict with metrics like acceptance rate, avg rating, etc.
        """
        feedback = self.db.get_feedback_by_agent(agent, days_back)

        if not feedback:
            return {"error": "No feedback data", "agent": agent}

        # Calculate metrics
        total = len(feedback)
        accepted = sum(1 for f in feedback if f.feedback_type == FeedbackType.ACCEPTED)
        rejected = sum(1 for f in feedback if f.feedback_type == FeedbackType.REJECTED)
        thumbs_up = sum(1 for f in feedback if f.feedback_type == FeedbackType.THUMBS_UP)
        thumbs_down = sum(1 for f in feedback if f.feedback_type == FeedbackType.THUMBS_DOWN)

        # Calculate ratings
        ratings = [
            int(f.feedback_value)
            for f in feedback
            if f.feedback_type == FeedbackType.RATING and f.feedback_value.isdigit()
        ]
        avg_rating = sum(ratings) / len(ratings) if ratings else None

        # Calculate edit distance (how much users modify suggestions)
        edited = [f for f in feedback if f.feedback_type == FeedbackType.EDITED and f.user_edit]
        avg_edit_distance = self._calculate_avg_edit_distance(edited) if edited else None

        return {
            "agent": agent,
            "total_feedback": total,
            "acceptance_rate": accepted / total if total > 0 else 0,
            "rejection_rate": rejected / total if total > 0 else 0,
            "thumbs_up_rate": thumbs_up / total if total > 0 else 0,
            "thumbs_down_rate": thumbs_down / total if total > 0 else 0,
            "avg_rating": avg_rating,
            "avg_edit_distance": avg_edit_distance
        }

    def detect_patterns(
        self,
        task_type: str,
        days_back: int = 30
    ) -> List[LearningInsight]:
        """
        Detect patterns in feedback for a task type.

        Identifies:
        - Contexts that lead to good suggestions
        - Contexts that lead to bad suggestions
        - Common failure modes
        """
        feedback = self.db.get_feedback_by_task(task_type, days_back)

        if len(feedback) < 10:
            return []  # Not enough data

        insights = []

        # Analyze positive vs negative feedback
        positive = [f for f in feedback if f.feedback_type in [FeedbackType.ACCEPTED, FeedbackType.THUMBS_UP]]
        negative = [f for f in feedback if f.feedback_type in [FeedbackType.REJECTED, FeedbackType.THUMBS_DOWN]]

        # Pattern 1: Time of day
        hour_performance = self._analyze_time_patterns(feedback)
        if hour_performance:
            insights.append(LearningInsight(
                category="temporal",
                finding=hour_performance["finding"],
                confidence=hour_performance["confidence"],
                recommended_action=hour_performance["action"]
            ))

        # Pattern 2: Context length
        length_insight = self._analyze_context_length(positive, negative)
        if length_insight:
            insights.append(length_insight)

        # Pattern 3: Common keywords in successful suggestions
        keyword_insight = self._analyze_keyword_patterns(positive, negative)
        if keyword_insight:
            insights.append(keyword_insight)

        return insights

    def learn_user_preferences(
        self,
        agent: str = "writing_agent",
        days_back: int = 30
    ) -> Dict:
        """
        Learn user's writing style and preferences.

        Returns:
            Dict with learned preferences (tone, length, style)
        """
        feedback = self.db.get_feedback_by_agent(agent, days_back)

        # Get edited versions to learn style
        edited = [
            f for f in feedback
            if f.feedback_type == FeedbackType.EDITED and f.user_edit
        ]

        if len(edited) < 5:
            return {"error": "Not enough edited examples"}

        # Analyze edits
        preferences = {
            "preferred_length": self._analyze_length_preference(edited),
            "preferred_tone": self._analyze_tone_preference(edited),
            "common_phrases": self._extract_common_phrases(edited),
            "style_notes": self._extract_style_notes(edited)
        }

        return preferences

    def recommend_confidence_adjustment(
        self,
        agent: str,
        task_type: str
    ) -> Optional[float]:
        """
        Recommend confidence threshold adjustment.

        If agent is over-confident (low acceptance at high confidence),
        or under-confident (high acceptance at low confidence), adjust.

        Returns:
            New confidence threshold or None
        """
        feedback = self.db.get_feedback_by_task(task_type, days_back=30)

        # Would analyze confidence vs acceptance correlation
        # For now, simplified
        metrics = self.analyze_agent_performance(agent, days_back=30)
        acceptance_rate = metrics.get("acceptance_rate", 0)

        if acceptance_rate > 0.85:
            return 0.75  # Lower threshold (be more confident)
        elif acceptance_rate < 0.60:
            return 0.90  # Raise threshold (be more conservative)
        else:
            return None  # No change needed

    def _calculate_avg_edit_distance(self, edited_feedback: List[FeedbackEntry]) -> float:
        """Calculate average edit distance (Levenshtein)"""
        distances = []

        for f in edited_feedback:
            original = f.output or ""
            edited = f.user_edit or ""
            distance = self._levenshtein_distance(original, edited)
            # Normalize by length
            normalized = distance / max(len(original), len(edited), 1)
            distances.append(normalized)

        return sum(distances) / len(distances) if distances else 0

    def _levenshtein_distance(self, s1: str, s2: str) -> int:
        """Calculate Levenshtein distance"""
        if len(s1) < len(s2):
            return self._levenshtein_distance(s2, s1)

        if len(s2) == 0:
            return len(s1)

        previous_row = range(len(s2) + 1)
        for i, c1 in enumerate(s1):
            current_row = [i + 1]
            for j, c2 in enumerate(s2):
                insertions = previous_row[j + 1] + 1
                deletions = current_row[j] + 1
                substitutions = previous_row[j] + (c1 != c2)
                current_row.append(min(insertions, deletions, substitutions))
            previous_row = current_row

        return previous_row[-1]

    def _analyze_time_patterns(self, feedback: List[FeedbackEntry]) -> Optional[Dict]:
        """Analyze if performance varies by time of day"""
        # Simplified - would do actual statistical analysis
        return None

    def _analyze_context_length(
        self,
        positive: List[FeedbackEntry],
        negative: List[FeedbackEntry]
    ) -> Optional[LearningInsight]:
        """Analyze if context length affects performance"""
        if not positive or not negative:
            return None

        avg_pos_len = sum(len(f.input_context) for f in positive) / len(positive)
        avg_neg_len = sum(len(f.input_context) for f in negative) / len(negative)

        if avg_pos_len > avg_neg_len * 1.3:
            return LearningInsight(
                category="context_length",
                finding="Longer context leads to better suggestions",
                confidence=0.75,
                recommended_action="Increase context window for this task"
            )

        return None

    def _analyze_keyword_patterns(
        self,
        positive: List[FeedbackEntry],
        negative: List[FeedbackEntry]
    ) -> Optional[LearningInsight]:
        """Find keywords associated with good/bad suggestions"""
        # Simplified - would use NLP
        return None

    def _analyze_length_preference(self, edited: List[FeedbackEntry]) -> str:
        """Analyze preferred message length"""
        lengths = [len(f.user_edit or "") for f in edited]
        avg_length = sum(lengths) / len(lengths)

        if avg_length < 100:
            return "short (< 100 chars)"
        elif avg_length < 200:
            return "medium (100-200 chars)"
        else:
            return "long (> 200 chars)"

    def _analyze_tone_preference(self, edited: List[FeedbackEntry]) -> str:
        """Analyze preferred tone"""
        # Would analyze formality, directness, etc.
        return "professional yet approachable"

    def _extract_common_phrases(self, edited: List[FeedbackEntry]) -> List[str]:
        """Extract commonly used phrases"""
        # Would do text analysis
        return ["Let me know if", "Happy to discuss", "Thanks for"]

    def _extract_style_notes(self, edited: List[FeedbackEntry]) -> List[str]:
        """Extract style patterns"""
        return [
            "Prefers bullet points over paragraphs",
            "Uses technical terms without explanation",
            "Concise over verbose"
        ]


# Example usage
async def main():
    db = FeedbackDatabase("data/feedback_test.db")
    engine = LearningEngine(db)

    # Add some sample feedback
    db.add_feedback(
        agent="writing_agent",
        task_type="email_draft",
        input_context="Reply to Jean about API design",
        output="Hi Jean, regarding the API design...",
        feedback_type=FeedbackType.EDITED,
        feedback_value="0.3",
        user_edit="Hey Jean, about the API - let's go with OAuth..."
    )

    db.add_feedback(
        agent="writing_agent",
        task_type="email_draft",
        input_context="Reply to Mario about OAuth",
        output="Hi Mario, I can help with OAuth...",
        feedback_type=FeedbackType.ACCEPTED,
        feedback_value="true"
    )

    # Analyze performance
    print("=== AGENT PERFORMANCE ===")
    perf = engine.analyze_agent_performance("writing_agent", days_back=30)
    print(json.dumps(perf, indent=2))

    # Learn preferences
    print("\n=== USER PREFERENCES ===")
    prefs = engine.learn_user_preferences("writing_agent")
    print(json.dumps(prefs, indent=2))

    db.close()


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
