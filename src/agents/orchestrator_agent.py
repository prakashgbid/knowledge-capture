#!/usr/bin/env python3
"""
Orchestrator Agent for PKA
Central planning agent using ReAct (Reasoning + Acting) pattern
Coordinates specialist agents and decomposes complex tasks
"""

import asyncio
import json
from typing import Optional, Dict, Any, List
from dataclasses import dataclass
from enum import Enum

from ai.task_scheduler import AITaskScheduler, AITaskPriority


class AgentState(Enum):
    """Agent execution state"""
    IDLE = "idle"
    THINKING = "thinking"
    ACTING = "acting"
    OBSERVING = "observing"
    COMPLETE = "complete"
    ERROR = "error"


@dataclass
class ReActStep:
    """A single ReAct cycle step"""
    step_number: int
    thought: str
    action: str
    action_input: Dict[str, Any]
    observation: Optional[str] = None
    completed: bool = False


class OrchestratorAgent:
    """
    Central planning agent using ReAct (Reasoning + Acting) pattern.

    ReAct Loop:
    1. Thought: Reason about the task and what to do next
    2. Action: Execute an action (call tool or delegate to specialist)
    3. Observation: Observe the result
    4. Repeat until task is complete

    Example Flow:
    User: "Respond to Jean's email about API design"

    Thought 1: "I need to find Jean's email first"
    Action 1: search_emails(query="Jean API design")
    Observation 1: [Email found with content...]

    Thought 2: "Now I need context on our API design decisions"
    Action 2: search_knowledge_graph(query="API design decisions")
    Observation 2: [Related documents and discussions...]

    Thought 3: "I have enough context, let me draft a response"
    Action 3: delegate_to_writing_agent(context={...})
    Observation 3: [Draft response...]

    Thought 4: "The response looks good, task complete"
    Action 4: return_result(response=draft)
    """

    # Available actions the orchestrator can take
    ACTIONS = {
        "search_knowledge": "Search knowledge base (vector + graph)",
        "search_emails": "Search email history",
        "search_chats": "Search Teams/Slack chats",
        "get_calendar": "Get calendar events",
        "delegate_to_meeting_agent": "Delegate to Meeting Agent",
        "delegate_to_email_agent": "Delegate to Email Agent",
        "delegate_to_code_agent": "Delegate to Code Agent",
        "delegate_to_priority_agent": "Delegate to Priority Agent",
        "delegate_to_research_agent": "Delegate to Research Agent",
        "delegate_to_writing_agent": "Delegate to Writing Agent",
        "return_result": "Return final result to user"
    }

    def __init__(
        self,
        model: str = "llama3:8b",  # Using 8B instead of 70B for 16GB RAM
        scheduler: Optional[AITaskScheduler] = None,
        max_steps: int = 10
    ):
        self.model = model
        self.scheduler = scheduler
        self.max_steps = max_steps

        # State
        self.state = AgentState.IDLE
        self.current_task: Optional[str] = None
        self.steps: List[ReActStep] = []

        # Specialist agents (placeholders for now)
        self.specialist_agents = {}

    async def execute_task(self, task: str, context: Optional[Dict[str, Any]] = None) -> str:
        """
        Execute a task using ReAct pattern.

        Args:
            task: The user's request/question
            context: Optional context (recent messages, current state, etc.)

        Returns:
            Final result/answer
        """
        self.state = AgentState.THINKING
        self.current_task = task
        self.steps = []
        context = context or {}

        # ReAct loop
        for step_num in range(1, self.max_steps + 1):
            # THINK: Generate thought and action
            thought, action, action_input = await self._think(task, context, self.steps)

            step = ReActStep(
                step_number=step_num,
                thought=thought,
                action=action,
                action_input=action_input
            )
            self.steps.append(step)

            print(f"\n[Orchestrator] Step {step_num}")
            print(f"  Thought: {thought}")
            print(f"  Action: {action}({json.dumps(action_input, indent=2)})")

            # Check if we're returning result
            if action == "return_result":
                step.observation = action_input.get("result", "")
                step.completed = True
                self.state = AgentState.COMPLETE
                return step.observation

            # ACT: Execute the action
            self.state = AgentState.ACTING
            observation = await self._act(action, action_input)

            # OBSERVE: Record observation
            self.state = AgentState.OBSERVING
            step.observation = observation
            step.completed = True

            print(f"  Observation: {observation[:200]}...")

            # Update context with new observation
            context[f"observation_{step_num}"] = observation

        # Max steps reached
        self.state = AgentState.ERROR
        return "Task could not be completed within step limit"

    async def _think(
        self,
        task: str,
        context: Dict[str, Any],
        previous_steps: List[ReActStep]
    ) -> tuple[str, str, Dict[str, Any]]:
        """
        Generate thought and next action using LLM.

        Returns: (thought, action, action_input)
        """
        # Build prompt for LLM
        prompt = self._build_react_prompt(task, context, previous_steps)

        # Call LLM via scheduler
        if self.scheduler:
            task_id = await self.scheduler.submit_task(
                task_type="orchestrator_think",
                model=self.model,
                prompt=prompt,
                priority=AITaskPriority.HIGH,
                timeout=10.0
            )

            # Wait for result (simple polling for now)
            for _ in range(100):  # 10s timeout
                status = self.scheduler.get_task_status(task_id)
                if status and status["status"] == "completed":
                    response = status["result"]
                    return self._parse_react_response(response)
                await asyncio.sleep(0.1)

        # Fallback if scheduler unavailable
        return self._fallback_think(task, previous_steps)

    def _build_react_prompt(
        self,
        task: str,
        context: Dict[str, Any],
        previous_steps: List[ReActStep]
    ) -> str:
        """Build ReAct prompt for LLM"""
        prompt = f"""You are an AI orchestrator agent. Your job is to break down complex tasks and coordinate specialist agents.

USER TASK: {task}

AVAILABLE ACTIONS:
{json.dumps(self.ACTIONS, indent=2)}

CONTEXT:
{json.dumps(context, indent=2)}

PREVIOUS STEPS:
{self._format_previous_steps(previous_steps)}

Based on the task and what you've done so far, determine the next step using this format:

Thought: [Your reasoning about what to do next]
Action: [The action to take from AVAILABLE ACTIONS]
Action Input: {{"key": "value"}}

If the task is complete, use:
Thought: The task is complete
Action: return_result
Action Input: {{"result": "Your final answer"}}

Your response:"""
        return prompt

    def _format_previous_steps(self, steps: List[ReActStep]) -> str:
        """Format previous steps for prompt"""
        if not steps:
            return "(No previous steps)"

        formatted = []
        for step in steps:
            formatted.append(f"""
Step {step.step_number}:
  Thought: {step.thought}
  Action: {step.action}
  Observation: {step.observation[:200] if step.observation else "..."}
""")
        return "\n".join(formatted)

    def _parse_react_response(self, response: str) -> tuple[str, str, Dict[str, Any]]:
        """Parse LLM response into (thought, action, action_input)"""
        lines = response.strip().split('\n')

        thought = ""
        action = ""
        action_input = {}

        for line in lines:
            line = line.strip()
            if line.startswith("Thought:"):
                thought = line.replace("Thought:", "").strip()
            elif line.startswith("Action:"):
                action = line.replace("Action:", "").strip()
            elif line.startswith("Action Input:"):
                input_str = line.replace("Action Input:", "").strip()
                try:
                    action_input = json.loads(input_str)
                except json.JSONDecodeError:
                    # Fallback: treat as simple text
                    action_input = {"query": input_str}

        # Validate action exists
        if action not in self.ACTIONS and action != "return_result":
            # Default to return_result if invalid
            action = "return_result"
            action_input = {"result": response}

        return thought, action, action_input

    def _fallback_think(
        self,
        task: str,
        previous_steps: List[ReActStep]
    ) -> tuple[str, str, Dict[str, Any]]:
        """Fallback thinking when LLM unavailable"""
        if not previous_steps:
            # First step - try to search knowledge
            return (
                "I should search for relevant information first",
                "search_knowledge",
                {"query": task}
            )
        else:
            # Return what we have
            return (
                "Returning available information",
                "return_result",
                {"result": "Task completed with limited functionality"}
            )

    async def _act(self, action: str, action_input: Dict[str, Any]) -> str:
        """
        Execute an action.

        Returns: Observation string
        """
        # Route to appropriate handler
        if action == "search_knowledge":
            return await self._search_knowledge(action_input)
        elif action == "search_emails":
            return await self._search_emails(action_input)
        elif action == "search_chats":
            return await self._search_chats(action_input)
        elif action == "get_calendar":
            return await self._get_calendar(action_input)
        elif action.startswith("delegate_to_"):
            agent_name = action.replace("delegate_to_", "").replace("_agent", "")
            return await self._delegate_to_specialist(agent_name, action_input)
        else:
            return f"Unknown action: {action}"

    async def _search_knowledge(self, input_data: Dict[str, Any]) -> str:
        """Search knowledge base (vector + graph)"""
        query = input_data.get("query", "")
        # Placeholder - will integrate with KnowledgeBase and Graph
        return f"Knowledge search results for '{query}': [Placeholder - will integrate with ChromaDB + NetworkX]"

    async def _search_emails(self, input_data: Dict[str, Any]) -> str:
        """Search email history"""
        query = input_data.get("query", "")
        # Placeholder - will integrate with Outlook collector
        return f"Email search results for '{query}': [Placeholder - will integrate with email collector]"

    async def _search_chats(self, input_data: Dict[str, Any]) -> str:
        """Search Teams/Slack chats"""
        query = input_data.get("query", "")
        # Placeholder - will integrate with chat collectors
        return f"Chat search results for '{query}': [Placeholder - will integrate with chat collectors]"

    async def _get_calendar(self, input_data: Dict[str, Any]) -> str:
        """Get calendar events"""
        # Placeholder - will integrate with calendar collector
        return "Upcoming events: [Placeholder - will integrate with calendar collector]"

    async def _delegate_to_specialist(self, agent_name: str, input_data: Dict[str, Any]) -> str:
        """Delegate to a specialist agent"""
        # Placeholder - will integrate with specialist agents
        return f"Delegated to {agent_name} agent: [Placeholder - specialist agents not yet implemented]"

    def get_status(self) -> Dict[str, Any]:
        """Get current agent status"""
        return {
            "state": self.state.value,
            "current_task": self.current_task,
            "steps_completed": len([s for s in self.steps if s.completed]),
            "total_steps": len(self.steps),
            "steps": [
                {
                    "step": s.step_number,
                    "thought": s.thought,
                    "action": s.action,
                    "completed": s.completed
                }
                for s in self.steps
            ]
        }


# Example usage
async def main():
    from ai.task_scheduler import AITaskScheduler

    # Start scheduler
    scheduler = AITaskScheduler()
    scheduler.start()

    # Create orchestrator
    orchestrator = OrchestratorAgent(scheduler=scheduler)

    # Execute a test task
    result = await orchestrator.execute_task(
        task="What meetings do I have today?",
        context={"current_time": "2026-04-24 10:00"}
    )

    print(f"\n=== FINAL RESULT ===")
    print(result)

    # Get status
    print(f"\n=== STATUS ===")
    print(json.dumps(orchestrator.get_status(), indent=2))

    # Stop scheduler
    await scheduler.stop()


if __name__ == "__main__":
    asyncio.run(main())
