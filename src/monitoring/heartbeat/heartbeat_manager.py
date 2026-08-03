"""
Heartbeat Manager - Component Liveness Tracking

Detects crashed or hung components by monitoring heartbeats.

Components send heartbeats periodically. If a component misses heartbeats,
it's considered failed and a failure event is published.

This is autonomous - no manual intervention required.
"""

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Dict, Optional
import yaml
from pathlib import Path

from src.monitoring.events.event_bus import get_event_bus
from src.monitoring.events.event_types import Event, EventType, create_health_event

logger = logging.getLogger(__name__)


class HeartbeatManager:
    """
    Manages heartbeats from all system components.

    Responsibilities:
    - Track heartbeats from components
    - Detect heartbeat timeouts
    - Publish failure events for timed-out components
    - Publish recovery events when heartbeats resume

    This runs autonomously in the daemon process.
    """

    def __init__(self, config_path: str = "config/health_checks.yaml"):
        # Load configuration
        self.config = self._load_config(config_path)

        # Heartbeat state
        self._heartbeats: Dict[str, datetime] = {}  # component -> last heartbeat time
        self._failed_components: set = set()  # components currently in failed state

        # Configuration
        self.default_timeout = timedelta(
            seconds=self.config.get("heartbeat_timeout", 60)
        )
        self.check_interval = 10  # Check every 10 seconds

        # Event bus
        self.event_bus = get_event_bus()

        # Running state
        self._running = False
        self._monitor_task: Optional[asyncio.Task] = None

        logger.info(
            f"HeartbeatManager initialized (timeout={self.default_timeout.total_seconds()}s)"
        )

    def _load_config(self, config_path: str) -> dict:
        """Load configuration from YAML file"""
        try:
            with open(config_path, "r") as f:
                config = yaml.safe_load(f)
                return config.get("health_checks", {}).get("collectors", {})
        except Exception as e:
            logger.error(f"Failed to load heartbeat config: {e}")
            return {}

    def record_heartbeat(self, component: str) -> None:
        """
        Record a heartbeat from a component.

        Components should call this regularly (every iteration of their main loop).

        Args:
            component: Name of the component sending heartbeat
        """
        now = datetime.now()
        was_failed = component in self._failed_components

        # Update heartbeat timestamp
        self._heartbeats[component] = now

        # If component was previously failed, it has recovered
        if was_failed:
            self._failed_components.discard(component)
            logger.info(f"Heartbeat restored for {component}")

            # Publish recovery event
            self.event_bus.publish(Event(
                event_type=EventType.HEARTBEAT_RESTORED,
                component=component,
                source="heartbeat_manager",
                data={
                    "restored_at": now.isoformat(),
                    "last_heartbeat": self._heartbeats[component].isoformat()
                }
            ))

            # Also publish component recovered event
            self.event_bus.publish(
                create_health_event(
                    component=component,
                    status="recovered",
                    source="heartbeat_manager",
                    reason="heartbeat_restored"
                )
            )

        # Always log heartbeat events for debugging (at debug level)
        logger.debug(f"Heartbeat received from {component}")

        # Publish heartbeat received event
        self.event_bus.publish(Event(
            event_type=EventType.HEARTBEAT_RECEIVED,
            component=component,
            source="heartbeat_manager",
            data={"timestamp": now.isoformat()}
        ))

    async def monitor_heartbeats(self) -> None:
        """
        Continuously monitor heartbeats and detect timeouts.

        This runs forever in the daemon process.
        Publishes failure events when heartbeats timeout.
        """
        self._running = True
        logger.info("Heartbeat monitoring started")

        try:
            while self._running:
                await asyncio.sleep(self.check_interval)

                now = datetime.now()

                # Check each component's heartbeat
                for component, last_heartbeat in list(self._heartbeats.items()):
                    time_since_heartbeat = now - last_heartbeat

                    # Check if heartbeat has timed out
                    if time_since_heartbeat > self.default_timeout:
                        # Component hasn't sent heartbeat recently
                        if component not in self._failed_components:
                            # First time detecting failure
                            self._failed_components.add(component)

                            logger.error(
                                f"Heartbeat timeout for {component} "
                                f"(last heartbeat: {time_since_heartbeat.total_seconds()}s ago)"
                            )

                            # Publish heartbeat timeout event
                            await self.event_bus.publish(Event(
                                event_type=EventType.HEARTBEAT_TIMEOUT,
                                component=component,
                                source="heartbeat_manager",
                                data={
                                    "last_heartbeat": last_heartbeat.isoformat(),
                                    "timeout_seconds": self.default_timeout.total_seconds(),
                                    "time_since_heartbeat_seconds": time_since_heartbeat.total_seconds()
                                }
                            ))

                            # Publish component failed event
                            await self.event_bus.publish(
                                create_health_event(
                                    component=component,
                                    status="failed",
                                    source="heartbeat_manager",
                                    reason="heartbeat_timeout",
                                    last_heartbeat=last_heartbeat.isoformat(),
                                    timeout_seconds=self.default_timeout.total_seconds()
                                )
                            )

        except asyncio.CancelledError:
            logger.info("Heartbeat monitoring stopped")
            raise

    async def start(self) -> None:
        """Start heartbeat monitoring"""
        if not self._running:
            self._monitor_task = asyncio.create_task(self.monitor_heartbeats())
            logger.info("Heartbeat monitoring task started")

    async def stop(self) -> None:
        """Stop heartbeat monitoring"""
        self._running = False

        if self._monitor_task:
            self._monitor_task.cancel()
            try:
                await self._monitor_task
            except asyncio.CancelledError:
                pass

        logger.info("Heartbeat monitoring stopped")

    def get_status(self) -> Dict:
        """
        Get current heartbeat status for all components.

        Returns dict with:
        - components being monitored
        - failed components
        - time since last heartbeat for each
        """
        now = datetime.now()

        status = {
            "total_components": len(self._heartbeats),
            "failed_components": list(self._failed_components),
            "healthy_components": [
                c for c in self._heartbeats.keys()
                if c not in self._failed_components
            ],
            "heartbeats": {}
        }

        for component, last_heartbeat in self._heartbeats.items():
            time_since = now - last_heartbeat
            status["heartbeats"][component] = {
                "last_heartbeat": last_heartbeat.isoformat(),
                "seconds_since_heartbeat": time_since.total_seconds(),
                "is_failed": component in self._failed_components
            }

        return status

    def get_component_heartbeat_age(self, component: str) -> Optional[float]:
        """Get seconds since last heartbeat for a component"""
        if component in self._heartbeats:
            age = datetime.now() - self._heartbeats[component]
            return age.total_seconds()
        return None


# Global heartbeat manager singleton
_heartbeat_manager_instance: Optional[HeartbeatManager] = None


def get_heartbeat_manager() -> HeartbeatManager:
    """
    Get the global heartbeat manager instance.

    Singleton - one heartbeat manager per process.
    """
    global _heartbeat_manager_instance

    if _heartbeat_manager_instance is None:
        _heartbeat_manager_instance = HeartbeatManager()

    return _heartbeat_manager_instance


def init_heartbeat_manager(config_path: str = "config/health_checks.yaml") -> HeartbeatManager:
    """
    Initialize the global heartbeat manager.

    Call this once at application startup.
    """
    global _heartbeat_manager_instance

    _heartbeat_manager_instance = HeartbeatManager(config_path=config_path)
    logger.info("Global heartbeat manager initialized")

    return _heartbeat_manager_instance
