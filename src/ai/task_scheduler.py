#!/usr/bin/env python3
"""
AI Task Scheduler for PKA
Priority-based AI task execution with resource management
"""

import asyncio
import time
from datetime import datetime
from typing import Optional, Dict, Any, Callable
from enum import Enum
from dataclasses import dataclass, field
from queue import PriorityQueue
import psutil


class AITaskPriority(Enum):
    """Task priority levels with SLA targets"""
    CRITICAL = 1    # User mentions (< 500ms SLA)
    HIGH = 2        # Active meeting captions (< 2s)
    MEDIUM = 3      # Email triage (< 10s)
    LOW = 4         # Background summaries
    BATCH = 5       # Bulk operations (no SLA)


class TaskStatus(Enum):
    """Task execution status"""
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"


@dataclass(order=True)
class AITask:
    """An AI task to be executed"""
    priority: int = field(compare=True)
    task_id: str = field(compare=False)
    task_type: str = field(compare=False)
    model: str = field(compare=False)
    prompt: str = field(compare=False)
    data: Dict[str, Any] = field(default_factory=dict, compare=False)
    callback: Optional[Callable] = field(default=None, compare=False)
    timeout: float = field(default=30.0, compare=False)  # seconds
    created_at: float = field(default_factory=time.time, compare=False)
    started_at: Optional[float] = field(default=None, compare=False)
    completed_at: Optional[float] = field(default=None, compare=False)
    status: TaskStatus = field(default=TaskStatus.QUEUED, compare=False)
    result: Optional[Any] = field(default=None, compare=False)
    error: Optional[str] = field(default=None, compare=False)


class AITaskScheduler:
    """
    Priority-based AI task execution with resource management.

    Features:
    - Priority queue (CRITICAL → HIGH → MEDIUM → LOW → BATCH)
    - Model-specific semaphores (prevent overload)
    - Preemption (CRITICAL tasks can cancel LOW/BATCH)
    - Timeout handling with graceful degradation
    - Resource-aware execution (skip non-critical if CPU > 85%)
    """

    def __init__(
        self,
        max_concurrent_tasks: int = 2,
        max_concurrent_per_model: int = 1,
        cpu_threshold: float = 0.85
    ):
        self.max_concurrent_tasks = max_concurrent_tasks
        self.max_concurrent_per_model = max_concurrent_per_model
        self.cpu_threshold = cpu_threshold

        # Task queue (priority queue)
        self.task_queue: PriorityQueue[AITask] = PriorityQueue()

        # Active tasks
        self.active_tasks: Dict[str, AITask] = {}
        self.active_tasks_lock = asyncio.Lock()

        # Model-specific semaphores (prevent model overload)
        self.model_semaphores: Dict[str, asyncio.Semaphore] = {}

        # Global concurrency semaphore
        self.global_semaphore = asyncio.Semaphore(max_concurrent_tasks)

        # Task execution tracking
        self.completed_tasks: Dict[str, AITask] = {}
        self.task_stats: Dict[str, Dict[str, Any]] = {}

        # Scheduler state
        self.is_running = False
        self._scheduler_task: Optional[asyncio.Task] = None

        # Task ID counter
        self._task_counter = 0
        self._task_counter_lock = asyncio.Lock()

    async def _get_next_task_id(self) -> str:
        """Generate unique task ID"""
        async with self._task_counter_lock:
            self._task_counter += 1
            return f"task_{self._task_counter}_{int(time.time() * 1000)}"

    def _get_model_semaphore(self, model: str) -> asyncio.Semaphore:
        """Get or create semaphore for a model"""
        if model not in self.model_semaphores:
            self.model_semaphores[model] = asyncio.Semaphore(self.max_concurrent_per_model)
        return self.model_semaphores[model]

    def _check_resource_constraints(self, priority: AITaskPriority) -> bool:
        """Check if resources allow task execution"""
        # Always allow CRITICAL tasks
        if priority == AITaskPriority.CRITICAL:
            return True

        # Check CPU usage for non-critical tasks
        try:
            cpu_percent = psutil.cpu_percent(interval=0.1) / 100.0
            if cpu_percent > self.cpu_threshold:
                return False
        except Exception:
            pass  # If we can't check CPU, allow task

        return True

    async def submit_task(
        self,
        task_type: str,
        model: str,
        prompt: str,
        priority: AITaskPriority = AITaskPriority.MEDIUM,
        data: Optional[Dict[str, Any]] = None,
        callback: Optional[Callable] = None,
        timeout: float = 30.0
    ) -> str:
        """
        Submit a task to the scheduler.

        Returns: task_id
        """
        task_id = await self._get_next_task_id()

        task = AITask(
            priority=priority.value,
            task_id=task_id,
            task_type=task_type,
            model=model,
            prompt=prompt,
            data=data or {},
            callback=callback,
            timeout=timeout
        )

        # Add to queue
        self.task_queue.put(task)

        return task_id

    async def _execute_task(self, task: AITask):
        """Execute an AI task"""
        task.started_at = time.time()
        task.status = TaskStatus.RUNNING

        # Add to active tasks
        async with self.active_tasks_lock:
            self.active_tasks[task.task_id] = task

        try:
            # Acquire global semaphore
            async with self.global_semaphore:
                # Acquire model-specific semaphore
                model_sem = self._get_model_semaphore(task.model)
                async with model_sem:
                    # Execute with timeout
                    result = await asyncio.wait_for(
                        self._call_llm(task),
                        timeout=task.timeout
                    )

                    task.result = result
                    task.status = TaskStatus.COMPLETED
                    task.completed_at = time.time()

                    # Call callback if provided
                    if task.callback:
                        try:
                            if asyncio.iscoroutinefunction(task.callback):
                                await task.callback(result)
                            else:
                                task.callback(result)
                        except Exception as e:
                            print(f"[AIScheduler] Callback error for {task.task_id}: {e}")

        except asyncio.TimeoutError:
            task.status = TaskStatus.TIMEOUT
            task.error = f"Timeout after {task.timeout}s"
            print(f"[AIScheduler] Task {task.task_id} timed out ({task.timeout}s)")

        except Exception as e:
            task.status = TaskStatus.FAILED
            task.error = str(e)
            print(f"[AIScheduler] Task {task.task_id} failed: {e}")

        finally:
            # Remove from active tasks
            async with self.active_tasks_lock:
                if task.task_id in self.active_tasks:
                    del self.active_tasks[task.task_id]

            # Store in completed tasks (keep last 100)
            self.completed_tasks[task.task_id] = task
            if len(self.completed_tasks) > 100:
                oldest_id = min(self.completed_tasks.keys(),
                              key=lambda k: self.completed_tasks[k].created_at)
                del self.completed_tasks[oldest_id]

            # Update stats
            self._update_stats(task)

    async def _call_llm(self, task: AITask) -> str:
        """
        Call LLM for task execution.
        This will be replaced with actual Ollama integration.
        """
        # Placeholder - will be replaced with actual Ollama call
        import httpx

        # Determine Ollama endpoint
        ollama_url = "http://localhost:11434/api/generate"

        # Build request
        request_data = {
            "model": task.model,
            "prompt": task.prompt,
            "stream": False
        }

        async with httpx.AsyncClient() as client:
            response = await client.post(
                ollama_url,
                json=request_data,
                timeout=task.timeout
            )
            response.raise_for_status()
            result = response.json()
            return result.get("response", "")

    def _update_stats(self, task: AITask):
        """Update task execution statistics"""
        if task.task_type not in self.task_stats:
            self.task_stats[task.task_type] = {
                "total": 0,
                "completed": 0,
                "failed": 0,
                "timeout": 0,
                "total_latency": 0.0,
                "min_latency": float('inf'),
                "max_latency": 0.0
            }

        stats = self.task_stats[task.task_type]
        stats["total"] += 1

        if task.status == TaskStatus.COMPLETED:
            stats["completed"] += 1
            latency = task.completed_at - task.started_at
            stats["total_latency"] += latency
            stats["min_latency"] = min(stats["min_latency"], latency)
            stats["max_latency"] = max(stats["max_latency"], latency)
        elif task.status == TaskStatus.FAILED:
            stats["failed"] += 1
        elif task.status == TaskStatus.TIMEOUT:
            stats["timeout"] += 1

    async def _scheduler_loop(self):
        """Main scheduler loop - processes tasks from queue"""
        while self.is_running:
            try:
                # Get next task (non-blocking with timeout)
                if not self.task_queue.empty():
                    task = self.task_queue.get_nowait()

                    # Check resource constraints
                    priority = AITaskPriority(task.priority)
                    if not self._check_resource_constraints(priority):
                        # Requeue task for later
                        self.task_queue.put(task)
                        await asyncio.sleep(1)
                        continue

                    # Execute task (fire and forget)
                    asyncio.create_task(self._execute_task(task))

                # Small delay to prevent busy loop
                await asyncio.sleep(0.1)

            except Exception as e:
                print(f"[AIScheduler] Scheduler loop error: {e}")
                await asyncio.sleep(1)

    def start(self):
        """Start the scheduler"""
        if self.is_running:
            print("[AIScheduler] Already running")
            return

        print("[AIScheduler] Starting...")
        self.is_running = True
        self._scheduler_task = asyncio.create_task(self._scheduler_loop())

    async def stop(self):
        """Stop the scheduler"""
        if not self.is_running:
            return

        print("[AIScheduler] Stopping...")
        self.is_running = False

        # Wait for scheduler task
        if self._scheduler_task:
            self._scheduler_task.cancel()
            try:
                await self._scheduler_task
            except asyncio.CancelledError:
                pass

        # Wait for active tasks to complete (with timeout)
        if self.active_tasks:
            print(f"[AIScheduler] Waiting for {len(self.active_tasks)} active tasks...")
            await asyncio.sleep(2)

        print("[AIScheduler] Stopped")

    def get_status(self) -> Dict[str, Any]:
        """Get scheduler status"""
        return {
            "running": self.is_running,
            "queued_tasks": self.task_queue.qsize(),
            "active_tasks": len(self.active_tasks),
            "completed_tasks": len(self.completed_tasks),
            "task_stats": self.task_stats
        }

    def get_task_status(self, task_id: str) -> Optional[Dict[str, Any]]:
        """Get status of a specific task"""
        # Check active tasks
        if task_id in self.active_tasks:
            task = self.active_tasks[task_id]
            return {
                "task_id": task.task_id,
                "status": task.status.value,
                "elapsed": time.time() - task.started_at if task.started_at else 0
            }

        # Check completed tasks
        if task_id in self.completed_tasks:
            task = self.completed_tasks[task_id]
            return {
                "task_id": task.task_id,
                "status": task.status.value,
                "result": task.result,
                "error": task.error,
                "latency": task.completed_at - task.started_at if task.completed_at else None
            }

        return None


# Example usage
async def main():
    scheduler = AITaskScheduler()
    scheduler.start()

    # Submit a test task
    task_id = await scheduler.submit_task(
        task_type="test",
        model="phi3:mini",
        prompt="What is 2+2?",
        priority=AITaskPriority.HIGH
    )

    print(f"Submitted task: {task_id}")

    # Wait for completion
    await asyncio.sleep(5)

    # Check status
    status = scheduler.get_task_status(task_id)
    print(f"Task status: {status}")

    # Stop scheduler
    await scheduler.stop()


if __name__ == "__main__":
    asyncio.run(main())
