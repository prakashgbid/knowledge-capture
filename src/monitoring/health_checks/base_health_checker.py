"""
Base Health Checker Framework

Defines the core health checking classes and status enums.
All specialized health checkers inherit from these base classes.
"""

import asyncio
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Dict, Any, Optional
import yaml

from src.monitoring.events.event_bus import get_event_bus
from src.monitoring.events.event_types import Event, EventType, create_health_event

logger = logging.getLogger(__name__)


class HealthStatus(Enum):
    """Component health status levels"""
    HEALTHY = "healthy"      # Component functioning normally
    DEGRADED = "degraded"    # Component working but performance degraded
    UNHEALTHY = "unhealthy"  # Component failed or non-functional
    UNKNOWN = "unknown"      # Cannot determine health status


@dataclass
class HealthCheckResult:
    """
    Result of a health check.

    This is returned by all health check operations.
    Contains full context about the component's health.
    """
    component: str
    component_type: str  # "collector", "database", "integration", "infrastructure"
    status: HealthStatus
    response_time_ms: float
    last_check: datetime = field(default_factory=datetime.now)
    error_message: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for events and storage"""
        return {
            "component": self.component,
            "component_type": self.component_type,
            "status": self.status.value,
            "response_time_ms": self.response_time_ms,
            "last_check": self.last_check.isoformat(),
            "error_message": self.error_message,
            "metadata": self.metadata
        }

    def is_healthy(self) -> bool:
        """Check if status is healthy"""
        return self.status == HealthStatus.HEALTHY

    def is_degraded(self) -> bool:
        """Check if status is degraded"""
        return self.status == HealthStatus.DEGRADED

    def is_unhealthy(self) -> bool:
        """Check if status is unhealthy"""
        return self.status == HealthStatus.UNHEALTHY


class BaseHealthChecker(ABC):
    """
    Base class for all health checkers.

    Responsibilities:
    - Load configuration from YAML
    - Run health checks at configured intervals
    - Publish events to event bus (not direct alerting)
    - Track previous state to detect status changes

    Subclasses implement the actual health check logic.
    """

    def __init__(
        self,
        component_type: str,
        config_path: str = "config/health_checks.yaml"
    ):
        self.component_type = component_type
        self.config = self._load_config(config_path)
        self.event_bus = get_event_bus()

        # Track previous status for each component (to detect changes)
        self._previous_status: Dict[str, HealthStatus] = {}

        # Running state
        self._running = False
        self._check_task: Optional[asyncio.Task] = None

        logger.info(f"{self.__class__.__name__} initialized")

    def _load_config(self, config_path: str) -> dict:
        """Load health check configuration from YAML"""
        try:
            with open(config_path, "r") as f:
                config = yaml.safe_load(f)
                return config.get("health_checks", {})
        except Exception as e:
            logger.error(f"Failed to load health check config: {e}")
            return {}

    @abstractmethod
    async def check_health(self, component: str) -> HealthCheckResult:
        """
        Perform health check for a component.

        This must be implemented by subclasses.

        Args:
            component: Name of the component to check

        Returns:
            HealthCheckResult with status and metadata
        """
        pass

    @abstractmethod
    def get_components_to_check(self) -> list:
        """
        Get list of components this checker should monitor.

        This must be implemented by subclasses.

        Returns:
            List of component names
        """
        pass

    @abstractmethod
    def get_check_interval(self) -> int:
        """
        Get interval in seconds between health checks.

        This must be implemented by subclasses.

        Returns:
            Interval in seconds
        """
        pass

    async def run_continuous_checks(self) -> None:
        """
        Run health checks continuously at configured interval.

        This runs autonomously in the daemon process.
        Publishes events to event bus when status changes.
        """
        self._running = True
        interval = self.get_check_interval()

        logger.info(
            f"{self.__class__.__name__} starting continuous checks "
            f"(interval={interval}s)"
        )

        try:
            while self._running:
                await asyncio.sleep(interval)

                # Get all components to check
                components = self.get_components_to_check()

                # Check each component
                for component in components:
                    try:
                        result = await self.check_health(component)
                        await self._process_result(result)

                    except Exception as e:
                        logger.error(
                            f"Health check failed for {component}: {e}",
                            exc_info=True
                        )

                        # Create unhealthy result for exception
                        error_result = HealthCheckResult(
                            component=component,
                            component_type=self.component_type,
                            status=HealthStatus.UNHEALTHY,
                            response_time_ms=0,
                            error_message=str(e)
                        )
                        await self._process_result(error_result)

        except asyncio.CancelledError:
            logger.info(f"{self.__class__.__name__} stopped")
            raise

    async def _process_result(self, result: HealthCheckResult) -> None:
        """
        Process a health check result.

        Publishes events if status changed.
        Always updates previous status tracking.
        """
        component = result.component
        current_status = result.status
        previous_status = self._previous_status.get(component, HealthStatus.UNKNOWN)

        # Check if status changed
        status_changed = current_status != previous_status

        if status_changed:
            logger.info(
                f"Health status changed for {component}: "
                f"{previous_status.value} → {current_status.value}"
            )

            # Publish health event
            await self.event_bus.publish(
                create_health_event(
                    component=component,
                    status=current_status.value,
                    source=self.__class__.__name__,
                    component_type=self.component_type,
                    response_time_ms=result.response_time_ms,
                    error_message=result.error_message,
                    previous_status=previous_status.value,
                    **result.metadata
                )
            )

        # Update previous status
        self._previous_status[component] = current_status

    async def start(self) -> None:
        """Start continuous health checking"""
        if not self._running:
            self._check_task = asyncio.create_task(self.run_continuous_checks())
            logger.info(f"{self.__class__.__name__} started")

    async def stop(self) -> None:
        """Stop continuous health checking"""
        self._running = False

        if self._check_task:
            self._check_task.cancel()
            try:
                await self._check_task
            except asyncio.CancelledError:
                pass

        logger.info(f"{self.__class__.__name__} stopped")

    def get_current_status(self, component: str) -> Optional[HealthStatus]:
        """Get the last known status of a component"""
        return self._previous_status.get(component)

    def get_all_statuses(self) -> Dict[str, HealthStatus]:
        """Get all component statuses"""
        return dict(self._previous_status)
