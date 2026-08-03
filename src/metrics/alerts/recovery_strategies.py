"""
Recovery Strategies - Config-Driven Auto-Recovery

Implements various recovery strategies for automatic failure recovery.
All strategies are config-driven - behavior controlled by YAML files.
"""

import asyncio
import logging
import random
from abc import ABC, abstractmethod
from typing import Optional

from src.monitoring.events.event_types import Event

logger = logging.getLogger(__name__)


class RecoveryStrategy(ABC):
    """Base class for all recovery strategies"""

    def __init__(self, config: dict):
        self.config = config
        self.max_retries = config.get("max_retries", 3)
        self.retry_delay = config.get("retry_delay", 5)
        self.attempt = 0

    @abstractmethod
    async def execute(self, component: str, event: Event) -> bool:
        """
        Execute recovery - returns True if successful.

        Args:
            component: Component to recover
            event: The failure event that triggered recovery

        Returns:
            True if recovery succeeded, False otherwise
        """
        pass

    async def _attempt_recovery(self, component: str) -> bool:
        """
        Subclasses override this to implement actual recovery logic.

        Returns:
            True if recovery succeeded
        """
        return False


class ExponentialBackoffStrategy(RecoveryStrategy):
    """
    Exponential backoff with jitter.

    Retries with increasing delays: 1s, 2s, 4s, 8s, 16s, 32s, 60s (capped)
    """

    async def execute(self, component: str, event: Event) -> bool:
        """Execute exponential backoff recovery"""
        self.attempt = 0
        max_retries = self.max_retries if self.max_retries > 0 else 10

        while self.attempt < max_retries:
            # Calculate delay with exponential backoff
            delay = self._calculate_delay(self.attempt)

            logger.info(
                f"Recovery attempt {self.attempt + 1}/{max_retries} for {component} "
                f"(waiting {delay:.1f}s)"
            )

            await asyncio.sleep(delay)

            # Attempt recovery
            if await self._attempt_recovery(component):
                logger.info(f"Recovery succeeded for {component} after {self.attempt + 1} attempts")
                return True

            self.attempt += 1

        logger.error(f"Recovery failed for {component} after {max_retries} attempts")
        return False

    def _calculate_delay(self, attempt: int) -> float:
        """Calculate delay with exponential backoff and jitter"""
        base_delay = self.config.get("base_delay", 1)
        max_delay = self.config.get("max_delay", 60)

        # Exponential: 1, 2, 4, 8, 16, 32, ...
        delay = min(base_delay * (2 ** attempt), max_delay)

        # Add jitter to prevent thundering herd
        if self.config.get("jitter", True):
            jitter_factor = 0.5 + random.random() * 0.5  # 0.5 to 1.0
            delay = delay * jitter_factor

        return delay

    async def _attempt_recovery(self, component: str) -> bool:
        """
        Simple connectivity test - ping the component.

        For exponential backoff, we just wait and check if component recovered.
        Actual recovery is handled by the component itself or external systems.
        """
        # For now, assume recovery is handled externally
        # Real implementation would check if component is responsive
        return False


class RestartCollectorStrategy(RecoveryStrategy):
    """Restart crashed collector"""

    async def execute(self, component: str, event: Event) -> bool:
        """Execute collector restart"""
        from src.collectors.collector_manager import get_collector_manager

        collector_manager = get_collector_manager()
        if not collector_manager:
            logger.error("Collector manager not available")
            return False

        max_retries = self.max_retries if self.max_retries > 0 else 5

        for attempt in range(max_retries):
            self.attempt = attempt
            logger.info(f"Restarting {component} (attempt {attempt + 1}/{max_retries})")

            try:
                # Stop collector
                await collector_manager.stop_collector(component)
                await asyncio.sleep(1)

                # Start collector
                if await collector_manager.start_collector(component):
                    # Wait a bit and verify it's running
                    await asyncio.sleep(2)

                    collector = collector_manager.get_collector(component)
                    if collector and collector.is_running:
                        logger.info(f"Successfully restarted {component}")
                        return True

            except Exception as e:
                logger.error(f"Restart attempt failed for {component}: {e}")

            # Wait before next attempt
            await asyncio.sleep(self.retry_delay)

        logger.error(f"Failed to restart {component} after {max_retries} attempts")
        return False


class CDPReconnectStrategy(RecoveryStrategy):
    """Reconnect CDP connection via circuit breaker"""

    async def execute(self, component: str, event: Event) -> bool:
        """Execute CDP reconnection"""
        from src.integrations.chrome.chrome_process_manager import get_chrome_manager

        chrome_manager = get_chrome_manager()
        if not chrome_manager:
            logger.error("Chrome manager not available")
            return False

        max_retries = self.max_retries if self.max_retries > 0 else 3

        # Use circuit breaker pattern
        for attempt in range(max_retries):
            self.attempt = attempt
            delay = min(1 * (2 ** attempt), 32)  # Exponential

            logger.info(
                f"Reconnecting CDP for {component} "
                f"(attempt {attempt + 1}/{max_retries}, waiting {delay}s)"
            )

            await asyncio.sleep(delay)

            try:
                # Attempt reconnection
                if await chrome_manager.reconnect_cdp(component):
                    logger.info(f"CDP reconnected for {component}")
                    return True

            except Exception as e:
                logger.error(f"CDP reconnect attempt failed: {e}")

        logger.error(f"Failed to reconnect CDP for {component}")
        return False


class RetryTransactionStrategy(RecoveryStrategy):
    """Retry database transaction"""

    async def execute(self, component: str, event: Event) -> bool:
        """Execute transaction retry"""
        max_retries = self.max_retries if self.max_retries > 0 else 3

        for attempt in range(max_retries):
            self.attempt = attempt
            logger.info(f"Retrying transaction for {component} (attempt {attempt + 1})")

            # Small delay between retries
            await asyncio.sleep(self.retry_delay)

            # Attempt would go here
            # For now, return False (not implemented)

        return False


# Strategy registry
RECOVERY_STRATEGIES = {
    "exponential_backoff": ExponentialBackoffStrategy,
    "restart_collector": RestartCollectorStrategy,
    "cdp_reconnect": CDPReconnectStrategy,
    "retry_transaction": RetryTransactionStrategy,
}


def get_recovery_strategy(strategy_name: str, config: dict) -> Optional[RecoveryStrategy]:
    """Factory function to get recovery strategy by name"""
    strategy_class = RECOVERY_STRATEGIES.get(strategy_name)

    if not strategy_class:
        logger.error(f"Unknown recovery strategy: {strategy_name}")
        return None

    return strategy_class(config)
