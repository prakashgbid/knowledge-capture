#!/usr/bin/env python3
"""
Autonomous Workflows for PKA
Pre-built workflows for common autonomous tasks
"""

import json
from typing import Dict, Optional
from datetime import datetime, timedelta

from workflows.workflow_engine import Workflow, WorkflowEngine


class AutonomousWorkflows:
    """
    Collection of pre-built autonomous workflows.

    Workflows:
    1. Unblock Team Member - Detect frustration and suggest help
    2. Prepare for Meeting - Gather context before meetings
    3. Code Review Automation - Analyze PRs and draft reviews
    """

    def __init__(
        self,
        memory_agent,
        meeting_agent,
        email_agent,
        priority_agent,
        code_agent,
        writing_agent,
        tool_agent
    ):
        self.memory = memory_agent
        self.meeting = meeting_agent
        self.email = email_agent
        self.priority = priority_agent
        self.code = code_agent
        self.writing = writing_agent
        self.tool = tool_agent

        self.engine = WorkflowEngine()
        self._register_all_workflows()

    def _register_all_workflows(self):
        """Register all autonomous workflows"""
        self.engine.register_workflow(self._build_unblock_workflow())
        self.engine.register_workflow(self._build_meeting_prep_workflow())
        self.engine.register_workflow(self._build_code_review_workflow())

    # ========== WORKFLOW 1: Unblock Team Member ==========

    def _build_unblock_workflow(self) -> Workflow:
        """
        Workflow: Detect team member frustration and suggest help

        Steps:
        1. Detect frustration in team chat
        2. Identify blocker via sentiment + context
        3. Check if you have relevant knowledge
        4. Draft suggestion
        5. Send to dashboard for approval (or auto-send if confidence > 90%)
        """
        workflow = Workflow(
            name="unblock_teammate",
            description="Detect frustration and proactively offer help"
        )

        workflow.add_step(
            name="detect_frustration",
            action=self._detect_frustration,
            parameters={}
        )

        workflow.add_step(
            name="identify_blocker",
            action=self._identify_blocker,
            parameters={},
            condition=lambda ctx: ctx.get("detect_frustration", {}).get("is_frustrated", False)
        )

        workflow.add_step(
            name="check_knowledge",
            action=self._check_relevant_knowledge,
            parameters={}
        )

        workflow.add_step(
            name="draft_help",
            action=self._draft_help_message,
            parameters={},
            condition=lambda ctx: ctx.get("check_knowledge", {}).get("has_knowledge", False)
        )

        workflow.add_step(
            name="send_notification",
            action=self._send_help_notification,
            parameters={}
        )

        return workflow

    async def _detect_frustration(self, **context) -> Dict:
        """Detect frustration in recent chat messages"""
        # Get recent chats
        recent_chats = await self.memory.get_recent_context(
            source="chats",
            hours_back=2,
            limit=20
        )

        # Analyze sentiment (simplified - could use LLM)
        frustration_keywords = [
            "stuck", "blocked", "frustrated", "confused",
            "not working", "doesn't work", "help", "unclear"
        ]

        frustrated_messages = []
        for chat in recent_chats:
            text = chat.get("content", "").lower()
            if any(kw in text for kw in frustration_keywords):
                frustrated_messages.append(chat)

        is_frustrated = len(frustrated_messages) > 0

        return {
            "is_frustrated": is_frustrated,
            "messages": frustrated_messages[:3],  # Top 3
            "person": frustrated_messages[0]["metadata"].get("sender") if frustrated_messages else None
        }

    async def _identify_blocker(self, detect_frustration, **context) -> Dict:
        """Identify what the person is blocked on"""
        messages = detect_frustration.get("messages", [])
        if not messages:
            return {"blocker": None}

        # Extract blocker using context
        combined_text = "\n".join([m.get("content", "") for m in messages])

        # Search for related context
        blocker_context = await self.memory.search(
            query=combined_text,
            sources=["meetings", "emails"],
            limit=5
        )

        return {
            "blocker": combined_text[:200],  # First 200 chars
            "context": blocker_context.documents[:2] if blocker_context.documents else []
        }

    async def _check_relevant_knowledge(self, identify_blocker, **context) -> Dict:
        """Check if user has relevant knowledge to help"""
        blocker = identify_blocker.get("blocker")
        if not blocker:
            return {"has_knowledge": False}

        # Search user's past work on similar topics
        related = await self.memory.search(
            query=blocker,
            sources=["meetings", "code", "documents"],
            limit=5
        )

        has_knowledge = len(related.documents) > 0

        return {
            "has_knowledge": has_knowledge,
            "related_work": related.documents[:3]
        }

    async def _draft_help_message(
        self,
        detect_frustration,
        identify_blocker,
        check_knowledge,
        **context
    ) -> Dict:
        """Draft a helpful message"""
        person = detect_frustration.get("person", "teammate")
        blocker = identify_blocker.get("blocker", "this issue")
        related_work = check_knowledge.get("related_work", [])

        message_context = {
            "conversation_history": f"{person} is blocked on: {blocker}",
            "key_points": f"You have experience with this: {related_work[0][:100] if related_work else 'general knowledge'}"
        }

        draft = await self.writing.draft_message(
            platform="teams",
            context=message_context,
            persona="teammate",
            max_length=200
        )

        confidence = 0.85 if related_work else 0.60

        return {
            "message": draft.content,
            "confidence": confidence,
            "recipient": person
        }

    async def _send_help_notification(self, draft_help, **context) -> Dict:
        """Send notification to user dashboard"""
        message = draft_help.get("message")
        confidence = draft_help.get("confidence", 0)
        recipient = draft_help.get("recipient")

        # Send notification
        await self.tool.execute_tool(
            tool_name="send_notification",
            parameters={
                "message": f"💡 Suggested help for {recipient}: {message[:100]}...",
                "priority": "high" if confidence > 0.8 else "normal"
            },
            require_confirmation=False
        )

        return {
            "sent": True,
            "auto_sent": confidence > 0.9  # Auto-send if very confident
        }

    # ========== WORKFLOW 2: Prepare for Meeting ==========

    def _build_meeting_prep_workflow(self) -> Workflow:
        """
        Workflow: Prepare briefing for upcoming meeting

        Steps:
        1. Detect upcoming meeting (1 hour before)
        2. Gather context (past meetings, Jira, recent discussions)
        3. Identify open questions and decisions needed
        4. Draft briefing with talking points
        5. Send to dashboard 30 min before meeting
        """
        workflow = Workflow(
            name="prepare_for_meeting",
            description="Proactively prepare meeting briefings"
        )

        workflow.add_step(
            name="get_upcoming_meeting",
            action=self._get_upcoming_meeting,
            parameters={}
        )

        workflow.add_step(
            name="gather_meeting_context",
            action=self._gather_meeting_context,
            parameters={},
            condition=lambda ctx: ctx.get("get_upcoming_meeting", {}).get("has_meeting", False)
        )

        workflow.add_step(
            name="identify_open_items",
            action=self._identify_open_items,
            parameters={}
        )

        workflow.add_step(
            name="draft_briefing",
            action=self._draft_meeting_briefing,
            parameters={}
        )

        workflow.add_step(
            name="send_briefing",
            action=self._send_meeting_briefing,
            parameters={}
        )

        return workflow

    async def _get_upcoming_meeting(self, **context) -> Dict:
        """Get next meeting within 1 hour"""
        # Would query calendar collector
        # For now, simulate
        now = datetime.now()
        meeting_time = now + timedelta(minutes=45)

        return {
            "has_meeting": True,
            "title": "API Design Review",
            "time": meeting_time.isoformat(),
            "attendees": ["Jean", "Lucas", "Mario"],
            "minutes_until": 45
        }

    async def _gather_meeting_context(self, get_upcoming_meeting, **context) -> Dict:
        """Gather context for the meeting"""
        title = get_upcoming_meeting.get("title", "")

        # Search past meetings
        past_meetings = await self.memory.search(
            query=title,
            sources=["meetings"],
            time_filter={"days_back": 30},
            limit=3
        )

        # Search related Jira tickets
        jira_results = await self.tool.execute_tool(
            tool_name="search_jira",
            parameters={"query": f'summary ~ "{title}" OR description ~ "{title}"'},
            require_confirmation=False
        )

        return {
            "past_meetings": past_meetings.documents,
            "jira_tickets": jira_results.output if jira_results.success else [],
            "context_summary": past_meetings.context_summary
        }

    async def _identify_open_items(self, gather_meeting_context, **context) -> Dict:
        """Identify open questions and decisions needed"""
        past_meetings = gather_meeting_context.get("past_meetings", [])

        # Extract action items and blockers from past meetings
        # Simplified - would use meeting agent
        open_items = [
            "Decision needed: OAuth vs JWT",
            "Blocker: API rate limiting design",
            "Follow-up: Security review results"
        ]

        return {
            "open_questions": open_items[:3],
            "decisions_needed": ["API authentication approach"]
        }

    async def _draft_meeting_briefing(
        self,
        get_upcoming_meeting,
        gather_meeting_context,
        identify_open_items,
        **context
    ) -> Dict:
        """Draft meeting briefing"""
        title = get_upcoming_meeting.get("title")
        attendees = get_upcoming_meeting.get("attendees", [])
        open_items = identify_open_items.get("open_questions", [])

        briefing_context = {
            "topic": title,
            "attendees": ", ".join(attendees),
            "open_items": "\n".join(f"- {item}" for item in open_items),
            "past_context": gather_meeting_context.get("context_summary", "")
        }

        # Use writing agent to create structured briefing
        briefing = f"""# Meeting Briefing: {title}

**Attendees:** {', '.join(attendees)}
**Time:** {get_upcoming_meeting.get('time')}

## Context
{briefing_context['past_context']}

## Open Items
{briefing_context['open_items']}

## Recommended Talking Points
- Review progress on API authentication
- Make decision on OAuth vs JWT approach
- Discuss rate limiting strategy
"""

        return {
            "briefing": briefing,
            "title": title
        }

    async def _send_meeting_briefing(self, draft_briefing, **context) -> Dict:
        """Send briefing to dashboard"""
        await self.tool.execute_tool(
            tool_name="send_notification",
            parameters={
                "message": f"📋 Meeting Briefing: {draft_briefing.get('title')}\n\n{draft_briefing.get('briefing')[:200]}...",
                "priority": "high"
            },
            require_confirmation=False
        )

        return {"sent": True}

    # ========== WORKFLOW 3: Code Review Automation ==========

    def _build_code_review_workflow(self) -> Workflow:
        """
        Workflow: Automated code review for PRs

        Steps:
        1. Detect new PR (via collector)
        2. Fetch code changes
        3. Analyze with code agent
        4. Cross-reference with team standards
        5. Draft review comments
        6. Send to dashboard for approval
        """
        workflow = Workflow(
            name="code_review_automation",
            description="Automated PR code review"
        )

        workflow.add_step(
            name="fetch_pr_changes",
            action=self._fetch_pr_changes,
            parameters={}
        )

        workflow.add_step(
            name="analyze_code",
            action=self._analyze_pr_code,
            parameters={}
        )

        workflow.add_step(
            name="check_standards",
            action=self._check_coding_standards,
            parameters={}
        )

        workflow.add_step(
            name="draft_review",
            action=self._draft_code_review,
            parameters={}
        )

        workflow.add_step(
            name="send_review",
            action=self._send_code_review,
            parameters={}
        )

        return workflow

    async def _fetch_pr_changes(self, pr_url=None, **context) -> Dict:
        """Fetch PR code changes"""
        # Would use GitHub/Bitbucket API via tool agent
        # Simulated for now
        return {
            "pr_id": "PR-123",
            "title": "Add OAuth authentication",
            "author": "Lucas",
            "files_changed": [
                {"path": "src/auth/oauth.py", "additions": 50, "deletions": 10}
            ],
            "diff": "... code diff ..."
        }

    async def _analyze_pr_code(self, fetch_pr_changes, **context) -> Dict:
        """Analyze code with code agent"""
        diff = fetch_pr_changes.get("diff", "")

        # Use code agent to review
        review = await self.code.review_code(
            code=diff,
            language="python",
            context=f"PR: {fetch_pr_changes.get('title')}"
        )

        return {
            "review": review,
            "issues_count": len(review.issues),
            "security_concerns": review.security_concerns
        }

    async def _check_coding_standards(self, fetch_pr_changes, **context) -> Dict:
        """Check against team coding standards"""
        # Search for coding standards docs
        standards = await self.memory.search(
            query="coding standards python best practices",
            sources=["documents"],
            limit=3
        )

        return {
            "standards_checked": True,
            "violations": []  # Would check for specific violations
        }

    async def _draft_code_review(
        self,
        fetch_pr_changes,
        analyze_pr_code,
        check_standards,
        **context
    ) -> Dict:
        """Draft review comments"""
        review = analyze_pr_code.get("review")
        pr_title = fetch_pr_changes.get("title")

        # Format review comments
        comments = []

        # Add issue comments
        for issue in review.issues[:5]:  # Top 5 issues
            comment = f"**{issue['severity'].upper()}**: {issue['description']} (Line {issue.get('line', '?')})"
            comments.append(comment)

        # Add security concerns
        for concern in review.security_concerns:
            comments.append(f"🔒 **Security**: {concern}")

        review_text = f"""## Code Review: {pr_title}

**Summary:** {review.summary}

**Issues Found:**
{chr(10).join(comments)}

**Suggestions:**
{chr(10).join(f'- {s}' for s in review.suggestions[:3])}

**Complexity Score:** {review.complexity_score}/10
"""

        return {
            "review_text": review_text,
            "approve_recommendation": len(review.security_concerns) == 0 and review.complexity_score < 7
        }

    async def _send_code_review(self, draft_review, **context) -> Dict:
        """Send review to dashboard"""
        await self.tool.execute_tool(
            tool_name="send_notification",
            parameters={
                "message": f"📝 Code Review Ready:\n\n{draft_review.get('review_text')[:300]}...",
                "priority": "normal"
            },
            require_confirmation=False
        )

        return {"sent": True}


# Example usage
async def main():
    # Would initialize with actual agents
    # For demo, using None
    workflows = AutonomousWorkflows(
        memory_agent=None,
        meeting_agent=None,
        email_agent=None,
        priority_agent=None,
        code_agent=None,
        writing_agent=None,
        tool_agent=None
    )

    print("=== REGISTERED WORKFLOWS ===")
    for workflow_name in workflows.engine.list_workflows():
        print(f"  - {workflow_name}")


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
