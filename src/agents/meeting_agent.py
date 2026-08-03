#!/usr/bin/env python3
"""
Meeting Agent for PKA
Specializes in meeting analysis, summarization, and action item extraction
"""

import asyncio
import json
from typing import Dict, Any, List, Optional
from dataclasses import dataclass

from ai.task_scheduler import AITaskScheduler, AITaskPriority


@dataclass
class ActionItem:
    """An action item extracted from a meeting"""
    who: str
    task: str
    due: Optional[str] = None
    context: str = ""


@dataclass
class MeetingInsight:
    """Key insights from a meeting"""
    summary: str
    key_points: List[str]
    action_items: List[ActionItem]
    decisions: List[str]
    blockers: List[str]
    followups: List[str]


class MeetingAgent:
    """
    Meeting Agent - Specializes in meeting analysis.

    Capabilities:
    - Summarize meetings with key points
    - Extract action items with owners
    - Identify blockers and urgent issues
    - Track follow-ups and decisions
    """

    def __init__(
        self,
        model: str = "mistral:7b",
        scheduler: Optional[AITaskScheduler] = None
    ):
        self.model = model
        self.scheduler = scheduler

    async def analyze_meeting(
        self,
        transcript: str,
        metadata: Optional[Dict[str, Any]] = None
    ) -> MeetingInsight:
        """
        Analyze a meeting transcript.

        Args:
            transcript: Full meeting transcript
            metadata: Meeting metadata (title, attendees, date)

        Returns:
            MeetingInsight with summary and extracted items
        """
        metadata = metadata or {}

        # Extract each component
        summary = await self._summarize(transcript, metadata)
        key_points = await self._extract_key_points(transcript)
        action_items = await self._extract_action_items(transcript)
        decisions = await self._extract_decisions(transcript)
        blockers = await self._extract_blockers(transcript)
        followups = await self._extract_followups(transcript)

        return MeetingInsight(
            summary=summary,
            key_points=key_points,
            action_items=action_items,
            decisions=decisions,
            blockers=blockers,
            followups=followups
        )

    async def _summarize(self, transcript: str, metadata: Dict[str, Any]) -> str:
        """Generate meeting summary"""
        prompt = f"""Summarize this meeting in 2-3 sentences. Focus on what was discussed and the main outcomes.

Meeting: {metadata.get('title', 'Untitled')}
Attendees: {', '.join(metadata.get('attendees', []))}

Transcript:
{transcript[:3000]}

Summary:"""

        result = await self._call_llm(prompt, "summarize")
        return result.strip()

    async def _extract_key_points(self, transcript: str) -> List[str]:
        """Extract key discussion points"""
        prompt = f"""Extract 3-5 key points from this meeting. Return as JSON array.

Transcript:
{transcript[:3000]}

Return ONLY a JSON array like: ["point 1", "point 2", "point 3"]

Key points:"""

        result = await self._call_llm(prompt, "key_points")
        try:
            return json.loads(result)
        except:
            return [result]

    async def _extract_action_items(self, transcript: str) -> List[ActionItem]:
        """Extract action items with owners"""
        prompt = f"""Extract action items from this meeting. For each item, identify WHO is responsible and WHAT they need to do.

Transcript:
{transcript[:3000]}

Return ONLY a JSON array like:
[
  {{"who": "Person Name", "task": "What they need to do", "due": "when (if mentioned)"}},
  ...
]

Action items:"""

        result = await self._call_llm(prompt, "action_items")
        try:
            items_data = json.loads(result)
            return [
                ActionItem(
                    who=item.get("who", "Unknown"),
                    task=item.get("task", ""),
                    due=item.get("due"),
                    context=item.get("context", "")
                )
                for item in items_data
            ]
        except:
            return []

    async def _extract_decisions(self, transcript: str) -> List[str]:
        """Extract decisions made"""
        prompt = f"""Extract key decisions made in this meeting. Return as JSON array.

Transcript:
{transcript[:3000]}

Return ONLY a JSON array like: ["decision 1", "decision 2"]

Decisions:"""

        result = await self._call_llm(prompt, "decisions")
        try:
            return json.loads(result)
        except:
            return []

    async def _extract_blockers(self, transcript: str) -> List[str]:
        """Extract blockers and issues"""
        prompt = f"""Identify any blockers, issues, or concerns mentioned in this meeting. Return as JSON array.

Transcript:
{transcript[:3000]}

Return ONLY a JSON array like: ["blocker 1", "blocker 2"]

Blockers:"""

        result = await self._call_llm(prompt, "blockers")
        try:
            return json.loads(result)
        except:
            return []

    async def _extract_followups(self, transcript: str) -> List[str]:
        """Extract follow-up questions or next steps"""
        prompt = f"""Extract follow-up questions or next steps discussed in this meeting. Return as JSON array.

Transcript:
{transcript[:3000]}

Return ONLY a JSON array like: ["followup 1", "followup 2"]

Follow-ups:"""

        result = await self._call_llm(prompt, "followups")
        try:
            return json.loads(result)
        except:
            return []

    async def _call_llm(self, prompt: str, task_type: str) -> str:
        """Call LLM via scheduler"""
        if self.scheduler:
            task_id = await self.scheduler.submit_task(
                task_type=f"meeting_{task_type}",
                model=self.model,
                prompt=prompt,
                priority=AITaskPriority.MEDIUM,
                timeout=15.0
            )

            # Wait for result
            for _ in range(150):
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

    agent = MeetingAgent(scheduler=scheduler)

    # Test transcript
    transcript = """
    Mario: We need to fix the OAuth issue in the API.
    Lucas: I can help with that. When do you need it by?
    Mario: End of this week would be great.
    Jean: Let's also discuss the database migration.
    Mario: Good point. I'm blocked on the schema approval though.
    """

    insight = await agent.analyze_meeting(
        transcript,
        metadata={"title": "API Team Sync", "attendees": ["Mario", "Lucas", "Jean"]}
    )

    print(f"Summary: {insight.summary}")
    print(f"\nKey Points: {insight.key_points}")
    print(f"\nAction Items: {insight.action_items}")
    print(f"\nBlockers: {insight.blockers}")

    await scheduler.stop()


if __name__ == "__main__":
    asyncio.run(main())
