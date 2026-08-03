#!/usr/bin/env python3
"""
Workflow Engine for PKA
Enables complex multi-step autonomous workflows
"""

import asyncio
from typing import Dict, List, Optional, Callable, Any
from dataclasses import dataclass
from datetime import datetime
from enum import Enum


class WorkflowStatus(Enum):
    """Workflow execution status"""
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class WorkflowStep:
    """Single workflow step"""
    name: str
    action: Callable
    parameters: Dict
    condition: Optional[Callable] = None  # Condition to check before executing
    timeout: float = 30.0
    retry_count: int = 0
    max_retries: int = 2


@dataclass
class WorkflowResult:
    """Workflow execution result"""
    workflow_id: str
    status: WorkflowStatus
    steps_completed: int
    steps_total: int
    outputs: Dict[str, Any]
    errors: List[str]
    start_time: datetime
    end_time: Optional[datetime]


class Workflow:
    """
    A workflow is a sequence of steps with conditional execution.

    Example:
        workflow = Workflow("unblock_teammate")
        workflow.add_step("detect_frustration", detect_fn, {...})
        workflow.add_step("identify_blocker", identify_fn, {...})
        workflow.add_step("suggest_help", suggest_fn, {...})
    """

    def __init__(self, name: str, description: str):
        self.name = name
        self.description = description
        self.steps: List[WorkflowStep] = []
        self.context: Dict[str, Any] = {}

    def add_step(
        self,
        name: str,
        action: Callable,
        parameters: Dict,
        condition: Optional[Callable] = None,
        timeout: float = 30.0,
        max_retries: int = 2
    ):
        """Add a step to the workflow"""
        step = WorkflowStep(
            name=name,
            action=action,
            parameters=parameters,
            condition=condition,
            timeout=timeout,
            max_retries=max_retries
        )
        self.steps.append(step)

    def get_step_count(self) -> int:
        """Get total number of steps"""
        return len(self.steps)


class WorkflowEngine:
    """
    Executes workflows with error handling, retries, and monitoring.

    Features:
    - Sequential step execution
    - Conditional steps (skip if condition not met)
    - Retry on failure
    - Timeout handling
    - Context sharing between steps
    - Progress tracking
    """

    def __init__(self):
        self.workflows: Dict[str, Workflow] = {}
        self.active_executions: Dict[str, WorkflowResult] = {}

    def register_workflow(self, workflow: Workflow):
        """Register a workflow"""
        self.workflows[workflow.name] = workflow
        print(f"[WorkflowEngine] Registered workflow: {workflow.name}")

    async def execute_workflow(
        self,
        workflow_name: str,
        initial_context: Optional[Dict] = None
    ) -> WorkflowResult:
        """
        Execute a workflow.

        Args:
            workflow_name: Name of workflow to execute
            initial_context: Initial context data

        Returns:
            WorkflowResult with execution outcome
        """
        if workflow_name not in self.workflows:
            raise ValueError(f"Unknown workflow: {workflow_name}")

        workflow = self.workflows[workflow_name]
        workflow_id = f"{workflow_name}_{datetime.now().timestamp()}"

        # Initialize result
        result = WorkflowResult(
            workflow_id=workflow_id,
            status=WorkflowStatus.RUNNING,
            steps_completed=0,
            steps_total=workflow.get_step_count(),
            outputs={},
            errors=[],
            start_time=datetime.now(),
            end_time=None
        )

        self.active_executions[workflow_id] = result

        # Initialize context
        context = initial_context or {}

        # Execute steps
        try:
            for step_idx, step in enumerate(workflow.steps):
                print(f"[WorkflowEngine] Executing step {step_idx + 1}/{result.steps_total}: {step.name}")

                # Check condition if present
                if step.condition:
                    should_execute = await self._evaluate_condition(step.condition, context)
                    if not should_execute:
                        print(f"[WorkflowEngine] Skipping step {step.name} (condition not met)")
                        result.steps_completed += 1
                        continue

                # Execute step with retries
                step_result = await self._execute_step(step, context)

                if step_result["success"]:
                    # Update context with step output
                    context[step.name] = step_result["output"]
                    result.outputs[step.name] = step_result["output"]
                    result.steps_completed += 1
                else:
                    # Step failed
                    error_msg = f"Step {step.name} failed: {step_result['error']}"
                    result.errors.append(error_msg)
                    result.status = WorkflowStatus.FAILED
                    break

            # All steps completed successfully
            if result.status == WorkflowStatus.RUNNING:
                result.status = WorkflowStatus.COMPLETED

        except Exception as e:
            result.status = WorkflowStatus.FAILED
            result.errors.append(f"Workflow exception: {e}")

        finally:
            result.end_time = datetime.now()
            del self.active_executions[workflow_id]

        return result

    async def _execute_step(
        self,
        step: WorkflowStep,
        context: Dict
    ) -> Dict[str, Any]:
        """
        Execute a single step with timeout and retries.

        Returns:
            Dict with success, output, error
        """
        for attempt in range(step.max_retries + 1):
            try:
                # Merge step parameters with context
                params = {**context, **step.parameters}

                # Execute with timeout
                output = await asyncio.wait_for(
                    step.action(**params),
                    timeout=step.timeout
                )

                return {
                    "success": True,
                    "output": output,
                    "error": None
                }

            except asyncio.TimeoutError:
                error = f"Step timed out after {step.timeout}s"
                print(f"[WorkflowEngine] {error} (attempt {attempt + 1}/{step.max_retries + 1})")

                if attempt < step.max_retries:
                    await asyncio.sleep(2 ** attempt)  # Exponential backoff
                    continue

                return {"success": False, "output": None, "error": error}

            except Exception as e:
                error = str(e)
                print(f"[WorkflowEngine] Step error: {error} (attempt {attempt + 1}/{step.max_retries + 1})")

                if attempt < step.max_retries:
                    await asyncio.sleep(2 ** attempt)
                    continue

                return {"success": False, "output": None, "error": error}

        return {"success": False, "output": None, "error": "Max retries exceeded"}

    async def _evaluate_condition(
        self,
        condition: Callable,
        context: Dict
    ) -> bool:
        """Evaluate a condition function"""
        try:
            if asyncio.iscoroutinefunction(condition):
                return await condition(context)
            else:
                return condition(context)
        except Exception as e:
            print(f"[WorkflowEngine] Condition evaluation error: {e}")
            return False

    def get_workflow_status(self, workflow_id: str) -> Optional[WorkflowResult]:
        """Get status of active workflow"""
        return self.active_executions.get(workflow_id)

    def list_workflows(self) -> List[str]:
        """List all registered workflows"""
        return list(self.workflows.keys())


# Example usage
async def example_workflow():
    engine = WorkflowEngine()

    # Define workflow steps
    async def step1_detect(context):
        print("Step 1: Detecting issue...")
        await asyncio.sleep(1)
        return {"issue": "team_blocked", "person": "Mario"}

    async def step2_analyze(context):
        print(f"Step 2: Analyzing issue for {context.get('step1_detect', {}).get('person', 'Unknown')}")
        await asyncio.sleep(1)
        return {"blocker": "OAuth library", "priority": "high"}

    async def step3_suggest(context):
        print("Step 3: Suggesting solution...")
        await asyncio.sleep(1)
        return {"suggestion": "Offer to pair program on OAuth integration"}

    # Condition: only suggest if priority is high
    def should_suggest(context):
        analyze_result = context.get("step2_analyze", {})
        return analyze_result.get("priority") == "high"

    # Create workflow
    workflow = Workflow(
        name="unblock_teammate",
        description="Detect team blockers and suggest help"
    )

    workflow.add_step("step1_detect", step1_detect, {})
    workflow.add_step("step2_analyze", step2_analyze, {})
    workflow.add_step("step3_suggest", step3_suggest, {}, condition=should_suggest)

    # Register and execute
    engine.register_workflow(workflow)

    print("\n=== EXECUTING WORKFLOW ===")
    result = await engine.execute_workflow("unblock_teammate")

    print(f"\n=== WORKFLOW RESULT ===")
    print(f"Status: {result.status.value}")
    print(f"Steps: {result.steps_completed}/{result.steps_total}")
    print(f"Outputs: {result.outputs}")
    print(f"Errors: {result.errors}")
    print(f"Duration: {(result.end_time - result.start_time).total_seconds():.2f}s")


if __name__ == "__main__":
    asyncio.run(example_workflow())
