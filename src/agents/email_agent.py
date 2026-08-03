#!/usr/bin/env python3
"""
Email Agent for PKA
Specializes in email triage and response drafting
"""

import asyncio
from typing import Dict, Any, Optional
from enum import Enum
from dataclasses import dataclass

from ai.task_scheduler import AITaskScheduler, AITaskPriority


class EmailUrgency(Enum):
    """Email urgency levels"""
    URGENT = "urgent"           # Needs response within hours
    IMPORTANT = "important"     # Needs response within 1-2 days
    FYI = "fyi"                # Informational, no response needed
    SPAM = "spam"              # Ignore


@dataclass
class EmailTriage:
    """Email triage result"""
    urgency: EmailUrgency
    reason: str
    suggested_response: Optional[str] = None
    action_required: bool = False


class EmailAgent:
    """
    Email Agent - Specializes in email triage and response drafting.

    Capabilities:
    - Classify email urgency (4 levels)
    - Draft responses in tech director voice
    - Extract action items from emails
    - Thread correlation
    """

    def __init__(
        self,
        triage_model: str = "phi3:mini",  # Fast for classification
        drafting_model: str = "llama3:8b",  # Quality for writing
        scheduler: Optional[AITaskScheduler] = None
    ):
        self.triage_model = triage_model
        self.drafting_model = drafting_model
        self.scheduler = scheduler

    async def triage_email(
        self,
        from_addr: str,
        subject: str,
        body: str,
        context: Optional[Dict[str, Any]] = None
    ) -> EmailTriage:
        """
        Triage an email and classify urgency.

        Args:
            from_addr: Sender email
            subject: Email subject
            body: Email body
            context: Optional context (thread history, etc.)

        Returns:
            EmailTriage with urgency and reasoning
        """
        prompt = f"""Classify this email's urgency level and explain why.

From: {from_addr}
Subject: {subject}

Body:
{body[:1000]}

Urgency levels:
- urgent: Needs response within hours (blockers, production issues, time-sensitive)
- important: Needs response within 1-2 days (decisions, reviews, questions)
- fyi: Informational only, no response needed
- spam: Ignore

Return ONLY a single word: urgent, important, fyi, or spam

Urgency:"""

        # Use fast model for triage
        result = await self._call_llm(prompt, self.triage_model, "triage", priority=AITaskPriority.HIGH)
        urgency_str = result.strip().lower()

        # Parse urgency
        urgency_map = {
            "urgent": EmailUrgency.URGENT,
            "important": EmailUrgency.IMPORTANT,
            "fyi": EmailUrgency.FYI,
            "spam": EmailUrgency.SPAM
        }
        urgency = urgency_map.get(urgency_str, EmailUrgency.FYI)

        # Generate suggested response if urgent or important
        suggested_response = None
        if urgency in [EmailUrgency.URGENT, EmailUrgency.IMPORTANT]:
            suggested_response = await self.draft_response(from_addr, subject, body, context)

        return EmailTriage(
            urgency=urgency,
            reason=f"Classified as {urgency.value}",
            suggested_response=suggested_response,
            action_required=(urgency in [EmailUrgency.URGENT, EmailUrgency.IMPORTANT])
        )

    async def draft_response(
        self,
        to_addr: str,
        subject: str,
        original_body: str,
        context: Optional[Dict[str, Any]] = None
    ) -> str:
        """
        Draft a response email in tech director voice.

        Args:
            to_addr: Recipient
            subject: Original subject
            original_body: Original email body
            context: Additional context (projects, decisions, etc.)

        Returns:
            Draft response text
        """
        context_str = ""
        if context:
            context_str = f"\n\nContext:\n{context.get('relevant_info', '')}"

        prompt = f"""Draft a professional response to this email. Write in the voice of a technical director who is helpful, concise, and strategic.

Original Email:
From: {to_addr}
Subject: {subject}

{original_body[:1000]}
{context_str}

Guidelines:
- Be professional but friendly
- Keep it concise (2-3 short paragraphs max)
- Focus on next steps or answers
- Use tech director perspective (strategic, helpful, unblocking)

Draft response:"""

        # Use quality model for drafting
        return await self._call_llm(prompt, self.drafting_model, "draft", priority=AITaskPriority.MEDIUM)

    async def _call_llm(
        self,
        prompt: str,
        model: str,
        task_type: str,
        priority: AITaskPriority = AITaskPriority.MEDIUM
    ) -> str:
        """Call LLM via scheduler"""
        if self.scheduler:
            task_id = await self.scheduler.submit_task(
                task_type=f"email_{task_type}",
                model=model,
                prompt=prompt,
                priority=priority,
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

    agent = EmailAgent(scheduler=scheduler)

    # Test email
    triage = await agent.triage_email(
        from_addr="jean@example.com",
        subject="API Design Review Needed",
        body="Hi, can you review the API design doc I shared? We need to finalize this by Friday for the client demo."
    )

    print(f"Urgency: {triage.urgency.value}")
    print(f"Reason: {triage.reason}")
    print(f"\nSuggested Response:\n{triage.suggested_response}")

    await scheduler.stop()


if __name__ == "__main__":
    asyncio.run(main())
