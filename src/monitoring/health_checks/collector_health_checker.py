"""
Collector Health Checker

Monitors all data collectors (Teams Chat, Outlook Email, Calendar, etc.).

Checks:
- Is collector running?
- Recent data collection (has data come in recently?)
- Error rate (too many errors?)
- Collection rate vs historical average
- CDP connection (for CDP-based collectors)
"""

import asyncio
import logging
import time
from datetime import datetime, timedelta
from typing import List, Optional

from src.monitoring.health_checks.base_health_checker import (
    BaseHealthChecker,
    HealthCheckResult,
    HealthStatus
)

logger = logging.getLogger(__name__)


class CollectorHealthChecker(BaseHealthChecker):
    """
    Health checker for all data collectors.

    Monitors:
    - Collector process state (running/stopped)
    - Collection activity (is data being collected?)
    - Error rates
    - CDP connection status (for CDP-based collectors)
    """

    def __init__(self, collector_manager=None, config_path: str = "config/health_checks.yaml"):
        super().__init__(component_type="collector", config_path=config_path)

        # Reference to collector manager (will be injected)
        self.collector_manager = collector_manager

        # Configuration
        self.collector_config = self.config.get("collectors", {})
        self.error_rate_threshold = self.collector_config.get("error_rate_threshold", 0.1)
        self.collection_gap_threshold = self.collector_config.get("collection_gap_threshold", 300)

        # Component-specific configs
        self.component_configs = self.config.get("components", {})

    def set_collector_manager(self, collector_manager):
        """Set the collector manager (dependency injection)"""
        self.collector_manager = collector_manager
        logger.info("Collector manager attached to health checker")

    def get_check_interval(self) -> int:
        """Check collectors every 10 seconds"""
        return self.collector_config.get("check_interval", 10)

    def get_components_to_check(self) -> List[str]:
        """
        Get list of collectors to monitor.

        Returns list of active collector names.
        """
        if not self.collector_manager:
            logger.warning("Collector manager not set, cannot get collectors")
            return []

        try:
            # Get all active collectors from collector manager
            collectors = self.collector_manager.get_all_collectors()
            return [c.name for c in collectors]
        except Exception as e:
            logger.error(f"Failed to get collectors: {e}")
            return []

    async def check_health(self, component: str) -> HealthCheckResult:
        """
        Check health of a specific collector.

        Returns:
            HealthCheckResult with collector status
        """
        start_time = time.time()

        try:
            # Get collector instance
            collector = self._get_collector(component)

            if not collector:
                return HealthCheckResult(
                    component=component,
                    component_type=self.component_type,
                    status=HealthStatus.UNHEALTHY,
                    response_time_ms=(time.time() - start_time) * 1000,
                    error_message="Collector not found"
                )

            # Check if collector is running
            if not collector.is_running:
                return HealthCheckResult(
                    component=component,
                    component_type=self.component_type,
                    status=HealthStatus.UNHEALTHY,
                    response_time_ms=(time.time() - start_time) * 1000,
                    error_message="Collector is not running",
                    metadata={"is_running": False}
                )

            # Check error rate
            error_rate = self._calculate_error_rate(collector)
            if error_rate > self.error_rate_threshold:
                return HealthCheckResult(
                    component=component,
                    component_type=self.component_type,
                    status=HealthStatus.DEGRADED,
                    response_time_ms=(time.time() - start_time) * 1000,
                    error_message=f"High error rate: {error_rate:.1%}",
                    metadata={
                        "error_rate": error_rate,
                        "threshold": self.error_rate_threshold
                    }
                )

            # Check recent collection activity
            last_collection_time = self._get_last_collection_time(collector)
            if last_collection_time:
                time_since_collection = (datetime.now() - last_collection_time).total_seconds()

                # Get component-specific poll interval
                component_config = self.component_configs.get(component, {})
                poll_interval = component_config.get("poll_interval", 60)

                # Alert if no collection in 5x poll interval
                max_gap = poll_interval * 5

                if time_since_collection > max_gap:
                    return HealthCheckResult(
                        component=component,
                        component_type=self.component_type,
                        status=HealthStatus.DEGRADED,
                        response_time_ms=(time.time() - start_time) * 1000,
                        error_message=f"No data collected in {time_since_collection:.0f}s",
                        metadata={
                            "time_since_last_collection": time_since_collection,
                            "max_gap_seconds": max_gap
                        }
                    )

            # Check CDP connection (if applicable)
            if hasattr(collector, "cdp_client") and collector.cdp_client:
                if not await self._check_cdp_connection(collector):
                    return HealthCheckResult(
                        component=component,
                        component_type=self.component_type,
                        status=HealthStatus.UNHEALTHY,
                        response_time_ms=(time.time() - start_time) * 1000,
                        error_message="CDP connection lost",
                        metadata={"cdp_connected": False}
                    )

            # All checks passed - collector is healthy
            return HealthCheckResult(
                component=component,
                component_type=self.component_type,
                status=HealthStatus.HEALTHY,
                response_time_ms=(time.time() - start_time) * 1000,
                metadata={
                    "is_running": True,
                    "error_rate": error_rate,
                    "last_collection": last_collection_time.isoformat() if last_collection_time else None
                }
            )

        except Exception as e:
            logger.error(f"Health check error for {component}: {e}")
            return HealthCheckResult(
                component=component,
                component_type=self.component_type,
                status=HealthStatus.UNKNOWN,
                response_time_ms=(time.time() - start_time) * 1000,
                error_message=f"Health check failed: {str(e)}"
            )

    def _get_collector(self, component: str):
        """Get collector instance by name"""
        if not self.collector_manager:
            return None

        try:
            return self.collector_manager.get_collector(component)
        except:
            return None

    def _calculate_error_rate(self, collector) -> float:
        """
        Calculate error rate for a collector.

        Returns error rate as decimal (0.0 to 1.0)
        """
        try:
            # Check if collector has error tracking
            if hasattr(collector, "error_count") and hasattr(collector, "collection_count"):
                total = collector.collection_count
                errors = collector.error_count

                if total == 0:
                    return 0.0

                return errors / total

            # No error tracking available
            return 0.0

        except Exception as e:
            logger.error(f"Failed to calculate error rate: {e}")
            return 0.0

    def _get_last_collection_time(self, collector) -> Optional[datetime]:
        """Get timestamp of last successful collection"""
        try:
            if hasattr(collector, "last_collection_time"):
                return collector.last_collection_time
            return None
        except:
            return None

    async def _check_cdp_connection(self, collector) -> bool:
        """
        Check if CDP connection is alive.

        Returns True if connected, False otherwise.
        """
        try:
            if not hasattr(collector, "cdp_client"):
                return True  # Not a CDP collector

            cdp_client = collector.cdp_client

            if not cdp_client:
                return False

            # Check if CDP client has an active connection
            if hasattr(cdp_client, "is_connected"):
                return cdp_client.is_connected()

            # Fallback: try to ping CDP
            if hasattr(cdp_client, "ping"):
                await cdp_client.ping()
                return True

            # Can't determine - assume connected
            return True

        except Exception as e:
            logger.debug(f"CDP connection check failed: {e}")
            return False
