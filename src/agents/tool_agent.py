#!/usr/bin/env python3
"""
Tool Agent for PKA
Specializes in executing actions and tool calls
"""

import json
from typing import Dict, List, Optional, Any
from dataclasses import dataclass
from datetime import datetime


@dataclass
class ToolResult:
    """Result of tool execution"""
    success: bool
    output: Any
    error: Optional[str]


class ToolAgent:
    """
    Specialist agent for tool execution and actions.

    Uses Llama 3.1 8B with function calling.

    Capabilities:
    - Create Jira tickets
    - Update calendar
    - Send notifications
    - Execute API calls
    - Query databases
    - File operations (READ-ONLY by default)

    Safety:
    - READ-ONLY by default
    - WRITE operations require confirmation
    - No destructive operations without explicit approval
    """

    def __init__(self, scheduler=None, model: str = "llama3.1:8b"):
        self.scheduler = scheduler
        self.model = model
        self.name = "tool_agent"

        # Available tools registry
        self.tools = {
            "create_jira_ticket": self._create_jira_ticket,
            "search_jira": self._search_jira,
            "add_calendar_event": self._add_calendar_event,
            "send_notification": self._send_notification,
            "read_file": self._read_file,
            "search_code": self._search_code,
        }

        # Confirmation required for these operations
        self.requires_confirmation = {
            "create_jira_ticket",
            "add_calendar_event",
            "write_file",
            "delete_file"
        }

    async def execute_tool(
        self,
        tool_name: str,
        parameters: Dict,
        require_confirmation: bool = True
    ) -> ToolResult:
        """
        Execute a tool with given parameters.

        Args:
            tool_name: Name of tool to execute
            parameters: Tool parameters
            require_confirmation: Whether to require user confirmation

        Returns:
            ToolResult with execution outcome
        """
        # Validate tool exists
        if tool_name not in self.tools:
            return ToolResult(
                success=False,
                output=None,
                error=f"Unknown tool: {tool_name}"
            )

        # Check if confirmation required
        if require_confirmation and tool_name in self.requires_confirmation:
            print(f"[{self.name}] CONFIRMATION REQUIRED: {tool_name}")
            print(f"[{self.name}] Parameters: {json.dumps(parameters, indent=2)}")
            # In production, would send to dashboard for user approval
            return ToolResult(
                success=False,
                output=None,
                error="User confirmation required (not implemented)"
            )

        # Execute tool
        try:
            tool_func = self.tools[tool_name]
            output = await tool_func(parameters)

            return ToolResult(
                success=True,
                output=output,
                error=None
            )

        except Exception as e:
            print(f"[{self.name}] Tool execution error: {e}")
            return ToolResult(
                success=False,
                output=None,
                error=str(e)
            )

    async def plan_and_execute(
        self,
        task_description: str,
        context: Optional[Dict] = None
    ) -> List[ToolResult]:
        """
        Use LLM to plan which tools to call, then execute them.

        Args:
            task_description: Natural language task description
            context: Additional context

        Returns:
            List of ToolResult for each executed tool
        """
        # Generate tool plan using LLM
        tool_plan = await self._generate_tool_plan(task_description, context)

        # Execute tools in sequence
        results = []
        for tool_call in tool_plan:
            result = await self.execute_tool(
                tool_name=tool_call["tool"],
                parameters=tool_call["parameters"],
                require_confirmation=True
            )
            results.append(result)

            # Stop if any tool fails
            if not result.success:
                break

        return results

    async def _generate_tool_plan(
        self,
        task: str,
        context: Optional[Dict]
    ) -> List[Dict]:
        """
        Use LLM to determine which tools to call.

        Returns list of tool calls: [{"tool": "name", "parameters": {...}}]
        """
        tools_description = self._get_tools_description()

        prompt = f"""You are a tool planning assistant. Given a task, determine which tools to call and in what order.

AVAILABLE TOOLS:
{tools_description}

TASK: {task}

{f'CONTEXT: {json.dumps(context, indent=2)}' if context else ''}

Return a JSON array of tool calls to execute:
[
  {{"tool": "tool_name", "parameters": {{"param1": "value1"}}}},
  ...
]

Rules:
1. Only use available tools
2. Provide all required parameters
3. Order tools logically (dependencies first)
4. READ-ONLY operations don't need confirmation
5. WRITE operations will be confirmed with user

Return ONLY valid JSON array.
"""

        try:
            if self.scheduler:
                result = await self.scheduler.submit_task(
                    task_type="tool_planning",
                    model=self.model,
                    prompt=prompt,
                    priority=2,  # HIGH
                    timeout=15.0
                )
            else:
                result = await self._call_llm(prompt)

            # Parse JSON response
            tool_plan = json.loads(result)
            return tool_plan if isinstance(tool_plan, list) else []

        except Exception as e:
            print(f"[{self.name}] Tool planning error: {e}")
            return []

    # === Tool Implementations ===

    async def _create_jira_ticket(self, params: Dict) -> Dict:
        """Create a Jira ticket"""
        # In production, would use actual Jira API
        print(f"[{self.name}] Would create Jira ticket:")
        print(f"  Project: {params.get('project', 'CSW')}")
        print(f"  Summary: {params.get('summary')}")
        print(f"  Description: {params.get('description')}")
        print(f"  Type: {params.get('type', 'Task')}")

        return {
            "ticket_id": "CSW-XXXX",
            "url": "https://jira.example.com/browse/CSW-XXXX",
            "status": "created"
        }

    async def _search_jira(self, params: Dict) -> List[Dict]:
        """Search Jira tickets"""
        # In production, would use actual Jira API
        query = params.get("query", "")
        print(f"[{self.name}] Searching Jira: {query}")

        return [
            {
                "key": "CSW-3982",
                "summary": "Example ticket",
                "status": "In Progress"
            }
        ]

    async def _add_calendar_event(self, params: Dict) -> Dict:
        """Add calendar event"""
        # In production, would use Outlook/Teams API
        print(f"[{self.name}] Would add calendar event:")
        print(f"  Title: {params.get('title')}")
        print(f"  Start: {params.get('start_time')}")
        print(f"  Duration: {params.get('duration_minutes')} min")
        print(f"  Attendees: {params.get('attendees', [])}")

        return {
            "event_id": "cal_event_123",
            "status": "created"
        }

    async def _send_notification(self, params: Dict) -> Dict:
        """Send notification to user"""
        message = params.get("message")
        priority = params.get("priority", "normal")

        print(f"[{self.name}] NOTIFICATION [{priority.upper()}]: {message}")

        return {
            "sent": True,
            "timestamp": datetime.now().isoformat()
        }

    async def _read_file(self, params: Dict) -> str:
        """Read file content"""
        file_path = params.get("path")

        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                content = f.read(10000)  # Limit to 10K chars
            return content
        except Exception as e:
            raise Exception(f"File read error: {e}")

    async def _search_code(self, params: Dict) -> List[Dict]:
        """Search code repositories"""
        query = params.get("query")
        repo = params.get("repo", "all")

        # In production, would use git grep or similar
        print(f"[{self.name}] Searching code: {query} in {repo}")

        return [
            {
                "file": "src/auth/oauth.py",
                "line": 42,
                "content": "def authenticate(token):"
            }
        ]

    def _get_tools_description(self) -> str:
        """Get formatted description of available tools"""
        return """
1. create_jira_ticket - Create a new Jira ticket
   Parameters: {project, summary, description, type}
   Confirmation: REQUIRED

2. search_jira - Search Jira tickets
   Parameters: {query}
   Confirmation: Not required

3. add_calendar_event - Add calendar event
   Parameters: {title, start_time, duration_minutes, attendees[]}
   Confirmation: REQUIRED

4. send_notification - Send notification to user
   Parameters: {message, priority}
   Confirmation: Not required

5. read_file - Read file content
   Parameters: {path}
   Confirmation: Not required

6. search_code - Search code repositories
   Parameters: {query, repo}
   Confirmation: Not required
"""

    async def _call_llm(self, prompt: str) -> str:
        """Direct LLM call (for testing without scheduler)"""
        import aiohttp

        async with aiohttp.ClientSession() as session:
            async with session.post(
                "http://localhost:11434/api/generate",
                json={
                    "model": self.model,
                    "prompt": prompt,
                    "stream": False,
                    "options": {
                        "temperature": 0.3,
                        "top_p": 0.9
                    }
                }
            ) as response:
                data = await response.json()
                return data.get("response", "")


# Example usage
async def main():
    agent = ToolAgent()

    # Example 1: Direct tool execution
    print("=== DIRECT TOOL EXECUTION ===")
    result = await agent.execute_tool(
        tool_name="search_jira",
        parameters={"query": "status=In Progress"},
        require_confirmation=False
    )
    print(f"Success: {result.success}")
    print(f"Output: {json.dumps(result.output, indent=2)}")

    # Example 2: LLM-planned execution
    print("\n=== LLM-PLANNED EXECUTION ===")
    results = await agent.plan_and_execute(
        task_description="Find all in-progress Jira tickets and notify me",
        context={"user": "Prashant"}
    )
    print(f"Executed {len(results)} tools")
    for i, result in enumerate(results):
        print(f"{i+1}. Success: {result.success}, Output: {result.output}")


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
