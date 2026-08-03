#!/usr/bin/env python3
"""
Priority Agent for PKA
Specializes in ranking urgency and recommending focus areas
"""

import asyncio
from typing import List, Dict, Any, Optional
from dataclasses import dataclass
from datetime import datetime

from ai.task_scheduler import AITaskScheduler, AITaskPriority


@dataclass
class PriorityItem:
    """An item to be prioritized"""
    item_id: str
    item_type: str  # "task", "email", "alert", "question"
    title: str
    description: str
    metadata: Dict[str, Any]
    urgency_score: float = 0.0  # 0-100


@dataclass
class FocusRecommendation:
    """Focus area recommendation"""
    top_items: List[PriorityItem]
    reasoning: str
    time_horizon: str  # "next 2 hours", "today", "this week"


class PriorityAgent:
    """
    Priority Agent - Ranks all tasks/alerts/questions by urgency.

    Scoring factors:
    - Deadlines (blocking, time-sensitive)
    - Blockers (team members waiting)
    - Sentiment (frustration signals)
    - Strategic importance (align with goals)
    - Tech director perspective (unblock team, quality, delivery)
    """

    def __init__(
        self,
        model: str = "llama3:8b",
        scheduler: Optional[AITaskScheduler] = None
    ):
        self.model = model
        self.scheduler = scheduler

    async def prioritize(
        self,
        items: List[PriorityItem],
        context: Optional[Dict[str, Any]] = None
    ) -> List[PriorityItem]:
        """
        Score and rank items by urgency.

        Args:
            items: List of items to prioritize
            context: Current context (meetings, blockers, goals)

        Returns:
            Sorted list with urgency scores
        """
        # Score each item
        for item in items:
            item.urgency_score = await self._score_item(item, context)

        # Sort by score (highest first)
        items.sort(key=lambda x: x.urgency_score, reverse=True)

        return items

    async def recommend_focus(
        self,
        items: List[PriorityItem],
        time_horizon: str = "next 2 hours",
        max_items: int = 5
    ) -> FocusRecommendation:
        """
        Recommend top priority items to focus on.

        Args:
            items: All items (pre-scored)
            time_horizon: Time window for focus
            max_items: Max items to recommend

        Returns:
            FocusRecommendation with top items and reasoning
        """
        # Get top N items
        top_items = items[:max_items]

        # Generate reasoning
        items_summary = "\n".join([
            f"- {item.title} (score: {item.urgency_score:.0f}, type: {item.item_type})"
            for item in top_items
        ])

        prompt = f"""You are a tech director's priority assistant. Explain why these items should be the focus for {time_horizon}.

Top Priority Items:
{items_summary}

Provide a brief (2-3 sentences) explanation of why these items are most important right now. Focus on:
- Unblocking team members
- Meeting deadlines
- Addressing critical issues
- Strategic value

Reasoning:"""

        reasoning = await self._call_llm(prompt, "focus_reasoning")

        return FocusRecommendation(
            top_items=top_items,
            reasoning=reasoning.strip(),
            time_horizon=time_horizon
        )

    async def _score_item(
        self,
        item: PriorityItem,
        context: Optional[Dict[str, Any]]
    ) -> float:
        """
        Score an item's urgency (0-100).

        Scoring rubric:
        - 90-100: CRITICAL (production down, team blocked, urgent deadline < 4h)
        - 70-89:  HIGH (important deadline < 2 days, blocking issue)
        - 50-69:  MEDIUM (normal priority, no deadline pressure)
        - 30-49:  LOW (nice to have, no urgency)
        - 0-29:   DEFERRED (can wait, low importance)
        """
        # Base score from metadata
        base_score = 50.0

        # Factor 1: Deadline proximity
        if "deadline" in item.metadata:
            deadline = item.metadata["deadline"]
            # Parse deadline and calculate urgency
            # (placeholder - would parse actual date)
            base_score += 20

        # Factor 2: Blocking others
        if item.metadata.get("blocking_team", False):
            base_score += 25

        # Factor 3: Sentiment/frustration
        if item.metadata.get("frustration_detected", False):
            base_score += 15

        # Factor 4: Type-specific scoring
        if item.item_type == "alert":
            base_score += 10
        elif item.item_type == "email" and item.metadata.get("from_leadership", False):
            base_score += 15

        # Cap at 100
        return min(base_score, 100.0)

    async def _call_llm(self, prompt: str, task_type: str) -> str:
        """Call LLM via scheduler"""
        if self.scheduler:
            task_id = await self.scheduler.submit_task(
                task_type=f"priority_{task_type}",
                model=self.model,
                prompt=prompt,
                priority=AITaskPriority.LOW,  # Priority analysis is not urgent
                timeout=10.0
            )

            # Wait for result
            for _ in range(100):
                status = self.scheduler.get_task_status(task_id)
                if status and status["status"] == "completed":
                    return status["result"]
                await asyncio.sleep(0.1)

        return ""


# Example usage
async def main():
    from ai.task_scheduler import AITaskScheduler

    scheduler = AITaskScheduler()
    scheduler.start()

    agent = PriorityAgent(scheduler=scheduler)

    # Test items
    items = [
        PriorityItem(
            item_id="1",
            item_type="task",
            title="Fix OAuth bug",
            description="API authentication broken",
            metadata={"blocking_team": True, "deadline": "today"}
        ),
        PriorityItem(
            item_id="2",
            item_type="email",
            title="Code review request",
            description="PR needs review",
            metadata={}
        ),
        PriorityItem(
            item_id="3",
            item_type="alert",
            title="Mario seems frustrated",
            description="Detected frustration in chat",
            metadata={"frustration_detected": True}
        )
    ]

    # Prioritize
    ranked = await agent.prioritize(items)

    print("=== PRIORITY RANKING ===")
    for item in ranked:
        print(f"{item.urgency_score:.0f} - {item.title} ({item.item_type})")

    # Get focus recommendation
    focus = await agent.recommend_focus(ranked, time_horizon="next 2 hours", max_items=2)

    print(f"\n=== FOCUS FOR {focus.time_horizon} ===")
    print(focus.reasoning)
    print("\nTop items:")
    for item in focus.top_items:
        print(f"  - {item.title}")

    await scheduler.stop()


if __name__ == "__main__":
    asyncio.run(main())
