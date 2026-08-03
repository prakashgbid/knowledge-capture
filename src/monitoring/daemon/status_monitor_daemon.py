"""
PKA Status Monitor Daemon

Main daemon process - runs continuously, no human intervention.
Launched automatically by launchd on system startup.

Responsibilities:
- Initialize all health checkers
- Initialize alert manager and recovery orchestrator
- Initialize heartbeat manager
- Run all monitoring loops continuously
- Handle graceful shutdown
"""

import asyncio
import logging
import signal
import sys
from pathlib import Path
from typing import Optional

# Add project root to path
project_root = Path(__file__).parent.parent.parent.parent
sys.path.insert(0, str(project_root))

from src.monitoring.events.event_bus import init_event_bus
from src.monitoring.events.event_log_db import EventLogDB
from src.monitoring.heartbeat.heartbeat_manager import init_heartbeat_manager
from src.monitoring.health_checks.collector_health_checker import CollectorHealthChecker
from src.monitoring.health_checks.database_health_checker import DatabaseHealthChecker
from src.monitoring.health_checks.integration_health_checker import IntegrationHealthChecker
from src.monitoring.health_checks.infrastructure_health_checker import InfrastructureHealthChecker
from src.monitoring.health_checks.pipeline_health_checker import PipelineHealthChecker
from src.metrics.alerts.alert_manager import init_alert_manager
from src.metrics.alerts.recovery_orchestrator import init_recovery_orchestrator

logger = logging.getLogger(__name__)


class StatusMonitorDaemon:
    """
    Main daemon process - runs continuously, no human intervention.
    Launched automatically by launchd on system startup.
    """

    def __init__(self):
        logger.info("Initializing PKA Status Monitor Daemon")

        # Initialize event infrastructure
        self.event_log_db = EventLogDB("data/events.db")
        self.event_bus = init_event_bus(event_log_db=self.event_log_db)

        # Initialize heartbeat manager
        self.heartbeat_manager = init_heartbeat_manager()

        # Initialize health checkers
        self.collector_checker = CollectorHealthChecker()
        self.database_checker = DatabaseHealthChecker()
        self.integration_checker = IntegrationHealthChecker()
        self.infrastructure_checker = InfrastructureHealthChecker()
        self.pipeline_checker = PipelineHealthChecker()

        # Initialize alert manager (subscribes to failure events)
        self.alert_manager = init_alert_manager()

        # Initialize recovery orchestrator (subscribes to failure events)
        self.recovery_orchestrator = init_recovery_orchestrator()

        # Running state
        self._running = False
        self._tasks = []

        logger.info("PKA Status Monitor Daemon initialized")

    async def start(self):
        """
        Start all autonomous monitoring loops.
        Runs forever until killed by launchd or system shutdown.
        """
        if self._running:
            logger.warning("Daemon already running")
            return

        self._running = True

        logger.info("=" * 60)
        logger.info("PKA Status Monitor Daemon Starting")
        logger.info("=" * 60)
        logger.info("All data processing is local - no cloud dependencies")
        logger.info("=" * 60)

        try:
            # Start event log database writer
            await self.event_log_db.start()

            # Start heartbeat monitoring
            await self.heartbeat_manager.start()

            # Start all health check loops (run independently)
            self._tasks = [
                asyncio.create_task(
                    self.collector_checker.run_continuous_checks(),
                    name="collector_health_checker"
                ),
                asyncio.create_task(
                    self.database_checker.run_continuous_checks(),
                    name="database_health_checker"
                ),
                asyncio.create_task(
                    self.integration_checker.run_continuous_checks(),
                    name="integration_health_checker"
                ),
                asyncio.create_task(
                    self.infrastructure_checker.run_continuous_checks(),
                    name="infrastructure_health_checker"
                ),
                asyncio.create_task(
                    self.pipeline_checker.run_continuous_checks(),
                    name="pipeline_health_checker"
                ),
                asyncio.create_task(
                    self._cleanup_old_status_daily(),
                    name="status_cleanup"
                )
            ]

            logger.info(f"Started {len(self._tasks)} monitoring tasks")
            logger.info("PKA Status Monitor Daemon running - Press Ctrl+C to stop")

            # Run forever (until cancelled)
            await asyncio.gather(*self._tasks, return_exceptions=True)

        except asyncio.CancelledError:
            logger.info("Daemon shutdown requested")
            await self.stop()

        except Exception as e:
            logger.error(f"Daemon error: {e}", exc_info=True)
            await self.stop()
            raise

    async def stop(self):
        """Stop all monitoring tasks"""
        if not self._running:
            return

        logger.info("Stopping PKA Status Monitor Daemon...")
        self._running = False

        # Cancel all tasks
        for task in self._tasks:
            task.cancel()

        # Wait for tasks to complete
        await asyncio.gather(*self._tasks, return_exceptions=True)

        # Stop heartbeat manager
        await self.heartbeat_manager.stop()

        # Stop health checkers
        await self.collector_checker.stop()
        await self.database_checker.stop()
        await self.integration_checker.stop()
        await self.infrastructure_checker.stop()
        await self.pipeline_checker.stop()

        # Stop event log
        await self.event_log_db.stop()

        logger.info("PKA Status Monitor Daemon stopped")

    async def _cleanup_old_status_daily(self):
        """Clean up old status data daily"""
        while self._running:
            try:
                # Run once per day
                await asyncio.sleep(86400)  # 24 hours

                logger.info("Running daily status cleanup")

                # Cleanup old events (30 days retention)
                deleted_count = await self.event_log_db.cleanup_old_events(retention_days=30)

                logger.info(f"Cleaned up {deleted_count} old events")

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Cleanup error: {e}")

    async def get_comprehensive_status(self):
        """
        Get comprehensive status for all components.
        Called by API endpoints.
        """
        return {
            "integrations": await self.integration_checker.get_summary(),
            "collectors": await self.collector_checker.get_summary(),
            "storage": await self.database_checker.get_summary(),
            "infrastructure": await self.infrastructure_checker.get_summary(),
            "pipelines": await self.pipeline_checker.get_pipelines_status()
        }


# Global instance for API access
_status_monitor_instance: Optional[StatusMonitorDaemon] = None


def get_status_monitor() -> Optional[StatusMonitorDaemon]:
    """Get the global status monitor instance"""
    return _status_monitor_instance


async def main():
    """Entry point for daemon"""
    global _status_monitor_instance

    # Set up logging
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        handlers=[
            logging.FileHandler('/tmp/pka-status-monitor.log'),
            logging.StreamHandler()
        ]
    )

    # Create daemon instance
    daemon = StatusMonitorDaemon()
    _status_monitor_instance = daemon

    # Handle signals for graceful shutdown
    def signal_handler(signum, frame):
        logger.info(f"Received signal {signum}")
        # Cancel all tasks
        for task in asyncio.all_tasks():
            task.cancel()

    signal.signal(signal.SIGTERM, signal_handler)
    signal.signal(signal.SIGINT, signal_handler)

    # Run daemon
    try:
        await daemon.start()
    except KeyboardInterrupt:
        logger.info("Keyboard interrupt received")
    finally:
        await daemon.stop()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Exiting")
    sys.exit(0)
