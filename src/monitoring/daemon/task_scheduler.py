"""
Task Scheduler Daemon

Second daemon process - handles scheduled maintenance tasks.
Runs alongside status_monitor_daemon.

Responsibilities:
- Load scheduled tasks from config
- Execute tasks at scheduled times (cron format)
- Log execution results
- No human intervention required
"""

import asyncio
import logging
import signal
import sys
import subprocess
from pathlib import Path
from datetime import datetime
import yaml

# Add project root to path
project_root = Path(__file__).parent.parent.parent.parent
sys.path.insert(0, str(project_root))

try:
    from apscheduler.schedulers.asyncio import AsyncIOScheduler
    from apscheduler.triggers.cron import CronTrigger
except ImportError:
    logger.error("APScheduler not installed. Run: pip install apscheduler")
    sys.exit(1)

logger = logging.getLogger(__name__)


class TaskScheduler:
    """
    Second daemon process - handles scheduled maintenance tasks.
    Runs alongside status_monitor_daemon.
    """

    def __init__(self, config_path: str = "config/monitoring_schedule.yaml"):
        logger.info("Initializing Task Scheduler Daemon")

        self.config_path = config_path
        self.config = self._load_config()
        self.scheduler = AsyncIOScheduler()

        # Task execution tracking
        self.task_history = []

        # Running state
        self._running = False

        logger.info("Task Scheduler Daemon initialized")

    def _load_config(self) -> dict:
        """Load scheduled tasks configuration"""
        try:
            with open(self.config_path, "r") as f:
                return yaml.safe_load(f)
        except Exception as e:
            logger.error(f"Failed to load scheduler config: {e}")
            return {"scheduled_tasks": []}

    async def start(self):
        """Load all scheduled tasks from config and run forever"""
        if self._running:
            logger.warning("Scheduler already running")
            return

        self._running = True

        logger.info("=" * 60)
        logger.info("PKA Task Scheduler Daemon Starting")
        logger.info("=" * 60)

        # Load and schedule all tasks
        scheduled_tasks = self.config.get("scheduled_tasks", [])

        for task_config in scheduled_tasks:
            if not task_config.get("enabled", True):
                logger.info(f"Skipping disabled task: {task_config['name']}")
                continue

            self._schedule_task(task_config)

        # Start scheduler
        self.scheduler.start()

        logger.info(f"Scheduled {len(self.scheduler.get_jobs())} tasks")
        logger.info("Task Scheduler Daemon running - Press Ctrl+C to stop")

        # Run forever
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            logger.info("Scheduler shutdown requested")
            await self.stop()

    async def stop(self):
        """Stop the scheduler"""
        if not self._running:
            return

        logger.info("Stopping Task Scheduler Daemon...")
        self._running = False

        # Shutdown scheduler
        self.scheduler.shutdown(wait=True)

        logger.info("Task Scheduler Daemon stopped")

    def _schedule_task(self, task_config: dict):
        """Schedule a single task"""
        name = task_config.get("name")
        schedule = task_config.get("schedule")
        script = task_config.get("script")

        if not all([name, schedule, script]):
            logger.error(f"Invalid task config: {task_config}")
            return

        try:
            # Parse cron schedule
            cron_parts = schedule.split()

            if len(cron_parts) != 5:
                logger.error(f"Invalid cron schedule for {name}: {schedule}")
                return

            # Create cron trigger
            trigger = CronTrigger(
                minute=cron_parts[0],
                hour=cron_parts[1],
                day=cron_parts[2],
                month=cron_parts[3],
                day_of_week=cron_parts[4]
            )

            # Add job to scheduler
            self.scheduler.add_job(
                func=self._run_task,
                args=[task_config],
                trigger=trigger,
                id=name,
                name=name,
                replace_existing=True
            )

            logger.info(f"Scheduled task '{name}': {schedule}")

        except Exception as e:
            logger.error(f"Failed to schedule task '{name}': {e}")

    async def _run_task(self, task_config: dict):
        """Execute a scheduled task"""
        name = task_config.get("name")
        script = task_config.get("script")
        timeout = task_config.get("timeout", 300)  # 5 minutes default
        on_failure = task_config.get("on_failure", "alert")

        logger.info(f"Running scheduled task: {name}")

        start_time = datetime.now()

        try:
            # Ensure script is executable
            script_path = Path(script)
            if not script_path.exists():
                logger.error(f"Script not found: {script}")
                return

            # Make sure parent directory exists and is absolute path
            if not script_path.is_absolute():
                script_path = project_root / script_path

            # Run script
            process = await asyncio.create_subprocess_exec(
                str(script_path),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE
            )

            try:
                stdout, stderr = await asyncio.wait_for(
                    process.communicate(),
                    timeout=timeout
                )

                duration = (datetime.now() - start_time).total_seconds()

                if process.returncode == 0:
                    logger.info(
                        f"Task '{name}' completed successfully in {duration:.1f}s"
                    )

                    # Log to history
                    self._log_task_execution(name, "success", duration)

                else:
                    logger.error(
                        f"Task '{name}' failed with exit code {process.returncode}"
                    )
                    logger.error(f"stderr: {stderr.decode()}")

                    self._log_task_execution(name, "failed", duration, stderr.decode())

                    if on_failure == "alert":
                        # Publish alert event
                        # For now, just log
                        logger.warning(f"Task failure alert for: {name}")

            except asyncio.TimeoutError:
                logger.error(f"Task '{name}' timed out after {timeout}s")
                process.kill()
                await process.wait()

                self._log_task_execution(name, "timeout", timeout)

        except Exception as e:
            logger.error(f"Error executing task '{name}': {e}", exc_info=True)
            duration = (datetime.now() - start_time).total_seconds()
            self._log_task_execution(name, "error", duration, str(e))

    def _log_task_execution(
        self,
        name: str,
        status: str,
        duration: float,
        error: str = None
    ):
        """Log task execution to history"""
        execution = {
            "task": name,
            "timestamp": datetime.now().isoformat(),
            "status": status,
            "duration_seconds": duration,
            "error": error
        }

        self.task_history.append(execution)

        # Keep last 1000 executions
        if len(self.task_history) > 1000:
            self.task_history = self.task_history[-1000:]

    def get_task_history(self, task_name: str = None, limit: int = 10) -> list:
        """Get task execution history"""
        history = self.task_history

        if task_name:
            history = [h for h in history if h["task"] == task_name]

        return history[-limit:]


async def main():
    """Entry point for task scheduler daemon"""
    # Set up logging
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        handlers=[
            logging.FileHandler('/tmp/pka-task-scheduler.log'),
            logging.StreamHandler()
        ]
    )

    # Create scheduler instance
    scheduler = TaskScheduler()

    # Handle signals for graceful shutdown
    def signal_handler(signum, frame):
        logger.info(f"Received signal {signum}")
        for task in asyncio.all_tasks():
            task.cancel()

    signal.signal(signal.SIGTERM, signal_handler)
    signal.signal(signal.SIGINT, signal_handler)

    # Run scheduler
    try:
        await scheduler.start()
    except KeyboardInterrupt:
        logger.info("Keyboard interrupt received")
    finally:
        await scheduler.stop()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Exiting")
    sys.exit(0)
