"""
Recovery Orchestrator - Autonomous Recovery System

Subscribes to failure events and automatically attempts recovery.
NO manual intervention - runs autonomously in daemon.
"""

import asyncio
import logging
from typing import Optional, Dict
import yaml

from src.monitoring.events.event_bus import get_event_bus
from src.monitoring.events.event_types import Event, EventType, create_recovery_event
from src.metrics.alerts.recovery_strategies import (
    RecoveryStrategy,
    ExponentialBackoffStrategy,
    RestartCollectorStrategy,
    CDPReconnectStrategy
)

logger = logging.getLogger(__name__)


class RecoveryOrchestrator:
    """
    Subscribes to failure events.
    Automatically attempts recovery based on config rules.
    NO manual intervention - runs autonomously in daemon.
    """

    def __init__(self, config_path: str = "config/recovery_strategies.yaml"):
        self.event_bus = get_event_bus()
        self.config = self._load_config(config_path)

        # Track ongoing recovery attempts
        self.active_recoveries: Dict[str, asyncio.Task] = {}

        # Subscribe to failure events
        self.event_bus.subscribe(EventType.COMPONENT_FAILED, self._auto_recover)
        self.event_bus.subscribe(EventType.HEARTBEAT_TIMEOUT, self._auto_recover)
        self.event_bus.subscribe(EventType.CDP_CONNECTION_LOST, self._auto_recover)

        logger.info("RecoveryOrchestrator initialized and subscribed to events")

    def _load_config(self, config_path: str) -> dict:
        """Load recovery strategies configuration"""
        try:
            with open(config_path, "r") as f:
                return yaml.safe_load(f)
        except Exception as e:
            logger.error(f"Failed to load recovery config: {e}")
            return {}

    async def _auto_recover(self, event: Event) -> None:
        """
        Automatically triggered when component fails.
        Loads recovery strategy from config and executes.
        """
        component = event.component

        # Check if recovery is already in progress
        if component in self.active_recoveries:
            logger.debug(f"Recovery already in progress for {component}")
            return

        # Get recovery strategy config
        strategy_config = self._get_recovery_config(component, event)

        # Check if auto-recovery is enabled
        if not strategy_config or not strategy_config.get("auto_recover", False):
            logger.info(f"No auto-recovery configured for {component}")
            return

        logger.info(f"Starting auto-recovery for {component}")

        # Publish recovery started event
        await self.event_bus.publish(
            create_recovery_event(
                component=component,
                status="started",
                strategy=strategy_config.get("strategy", "unknown"),
                config=strategy_config
            )
        )

        # Start recovery task (run in background)
        recovery_task = asyncio.create_task(
            self._execute_recovery(component, strategy_config, event)
        )
        self.active_recoveries[component] = recovery_task

    async def _execute_recovery(
        self,
        component: str,
        strategy_config: dict,
        event: Event
    ) -> None:
        """Execute recovery strategy"""
        try:
            # Load recovery strategy
            strategy = self._get_recovery_strategy(strategy_config)

            if not strategy:
                logger.error(f"Unknown recovery strategy for {component}")
                await self._publish_recovery_failed(component, "Unknown strategy")
                return

            # Execute recovery
            logger.info(
                f"Executing {strategy_config['strategy']} recovery for {component}"
            )

            success = await strategy.execute(component, event)

            if success:
                logger.info(f"Recovery succeeded for {component}")
                await self._publish_recovery_succeeded(component, strategy_config)
            else:
                logger.error(f"Recovery failed for {component}")
                await self._publish_recovery_failed(
                    component,
                    f"Strategy failed after {strategy.attempt} attempts",
                    strategy_config
                )

        except Exception as e:
            logger.error(f"Recovery exception for {component}: {e}", exc_info=True)
            await self._publish_recovery_failed(component, str(e))

        finally:
            # Remove from active recoveries
            if component in self.active_recoveries:
                del self.active_recoveries[component]

    def _get_recovery_config(self, component: str, event: Event) -> Optional[dict]:
        """Get recovery configuration for component"""

        # Try component-specific config first
        if component in self.config:
            return self.config[component]

        # Try event-type based config
        event_type_map = {
            EventType.COMPONENT_FAILED: "collector_crash",
            EventType.HEARTBEAT_TIMEOUT: "collector_crash",
            EventType.CDP_CONNECTION_LOST: "cdp_connection_lost",
        }

        config_key = event_type_map.get(event.event_type)
        if config_key and config_key in self.config:
            return self.config[config_key]

        # Default to generic failure recovery
        return self.config.get("collector_crash")

    def _get_recovery_strategy(self, config: dict) -> Optional[RecoveryStrategy]:
        """Get recovery strategy instance from config"""
        strategy_name = config.get("strategy", "exponential_backoff")

        strategy_map = {
            "exponential_backoff": ExponentialBackoffStrategy,
            "restart_collector": RestartCollectorStrategy,
            "cdp_reconnect": CDPReconnectStrategy,
        }

        strategy_class = strategy_map.get(strategy_name)
        if not strategy_class:
            logger.error(f"Unknown recovery strategy: {strategy_name}")
            return None

        return strategy_class(config)

    async def _publish_recovery_succeeded(
        self,
        component: str,
        strategy_config: dict
    ) -> None:
        """Publish recovery succeeded event"""
        await self.event_bus.publish(
            create_recovery_event(
                component=component,
                status="succeeded",
                strategy=strategy_config.get("strategy", "unknown")
            )
        )

    async def _publish_recovery_failed(
        self,
        component: str,
        reason: str,
        strategy_config: dict = None
    ) -> None:
        """Publish recovery failed event"""
        await self.event_bus.publish(
            create_recovery_event(
                component=component,
                status="failed",
                strategy=strategy_config.get("strategy", "unknown") if strategy_config else "unknown",
                reason=reason
            )
        )

    def get_active_recoveries(self) -> list:
        """Get list of components currently recovering"""
        return list(self.active_recoveries.keys())


# Global recovery orchestrator singleton
_recovery_orchestrator_instance: Optional[RecoveryOrchestrator] = None


def get_recovery_orchestrator() -> RecoveryOrchestrator:
    """Get the global recovery orchestrator instance"""
    global _recovery_orchestrator_instance

    if _recovery_orchestrator_instance is None:
        _recovery_orchestrator_instance = RecoveryOrchestrator()

    return _recovery_orchestrator_instance


def init_recovery_orchestrator(
    config_path: str = "config/recovery_strategies.yaml"
) -> RecoveryOrchestrator:
    """Initialize the global recovery orchestrator"""
    global _recovery_orchestrator_instance

    _recovery_orchestrator_instance = RecoveryOrchestrator(config_path=config_path)
    logger.info("Global recovery orchestrator initialized")

    return _recovery_orchestrator_instance
