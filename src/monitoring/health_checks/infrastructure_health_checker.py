"""
Infrastructure Health Checker

Monitors core infrastructure components.

Checks:
- Chrome processes (via ChromeProcessManager)
- WebSocket server (running state + client count)
- System resources (CPU, memory, disk)
"""

import asyncio
import logging
import time
import psutil
from typing import List

from src.monitoring.health_checks.base_health_checker import (
    BaseHealthChecker,
    HealthCheckResult,
    HealthStatus
)

logger = logging.getLogger(__name__)


class InfrastructureHealthChecker(BaseHealthChecker):
    """
    Health checker for infrastructure components.

    Monitors:
    - Chrome processes and CDP connections
    - WebSocket server
    - System resources
    """

    def __init__(
        self,
        chrome_manager=None,
        websocket_manager=None,
        config_path: str = "config/health_checks.yaml"
    ):
        super().__init__(component_type="infrastructure", config_path=config_path)

        # References to managers (dependency injection)
        self.chrome_manager = chrome_manager
        self.websocket_manager = websocket_manager

        # Configuration
        self.infra_config = self.config.get("infrastructure", {})

    def set_chrome_manager(self, chrome_manager):
        """Set Chrome process manager"""
        self.chrome_manager = chrome_manager

    def set_websocket_manager(self, websocket_manager):
        """Set WebSocket manager"""
        self.websocket_manager = websocket_manager

    def get_check_interval(self) -> int:
        """Check infrastructure every 15 seconds"""
        return self.infra_config.get("chrome_check_interval", 15)

    def get_components_to_check(self) -> List[str]:
        """Get list of infrastructure components"""
        components = []

        # Always check system resources
        components.append("system_resources")

        # Check Chrome if manager available
        if self.chrome_manager:
            components.append("chrome_processes")

        # Check WebSocket if manager available
        if self.websocket_manager:
            components.append("websocket_server")

        return components

    async def check_health(self, component: str) -> HealthCheckResult:
        """Check health of infrastructure component"""
        start_time = time.time()

        try:
            if component == "chrome_processes":
                return await self._check_chrome_processes(start_time)
            elif component == "websocket_server":
                return await self._check_websocket_server(start_time)
            elif component == "system_resources":
                return await self._check_system_resources(start_time)
            else:
                return HealthCheckResult(
                    component=component,
                    component_type=self.component_type,
                    status=HealthStatus.UNKNOWN,
                    response_time_ms=(time.time() - start_time) * 1000,
                    error_message="Unknown infrastructure component"
                )

        except Exception as e:
            logger.error(f"Infrastructure health check error for {component}: {e}")
            return HealthCheckResult(
                component=component,
                component_type=self.component_type,
                status=HealthStatus.UNKNOWN,
                response_time_ms=(time.time() - start_time) * 1000,
                error_message=f"Health check failed: {str(e)}"
            )

    async def _check_chrome_processes(self, start_time: float) -> HealthCheckResult:
        """Check Chrome processes and CDP connections"""
        if not self.chrome_manager:
            return HealthCheckResult(
                component="chrome_processes",
                component_type=self.component_type,
                status=HealthStatus.UNKNOWN,
                response_time_ms=(time.time() - start_time) * 1000,
                error_message="Chrome manager not available"
            )

        try:
            # Use existing health check from ChromeProcessManager
            health_status = await self.chrome_manager.health_check()

            # Convert to our HealthStatus
            if health_status.get("overall_healthy", False):
                status = HealthStatus.HEALTHY
                error_message = None
            elif health_status.get("critical_issues", 0) > 0:
                status = HealthStatus.UNHEALTHY
                error_message = f"Critical issues: {health_status['critical_issues']}"
            else:
                status = HealthStatus.DEGRADED
                error_message = f"Warnings: {health_status.get('warnings', 0)}"

            return HealthCheckResult(
                component="chrome_processes",
                component_type=self.component_type,
                status=status,
                response_time_ms=(time.time() - start_time) * 1000,
                error_message=error_message,
                metadata=health_status
            )

        except Exception as e:
            return HealthCheckResult(
                component="chrome_processes",
                component_type=self.component_type,
                status=HealthStatus.UNKNOWN,
                response_time_ms=(time.time() - start_time) * 1000,
                error_message=f"Chrome health check failed: {str(e)}"
            )

    async def _check_websocket_server(self, start_time: float) -> HealthCheckResult:
        """Check WebSocket server status"""
        if not self.websocket_manager:
            return HealthCheckResult(
                component="websocket_server",
                component_type=self.component_type,
                status=HealthStatus.UNKNOWN,
                response_time_ms=(time.time() - start_time) * 1000,
                error_message="WebSocket manager not available"
            )

        try:
            # Check if WebSocket server is running
            is_running = getattr(self.websocket_manager, "is_running", False)

            if not is_running:
                return HealthCheckResult(
                    component="websocket_server",
                    component_type=self.component_type,
                    status=HealthStatus.UNHEALTHY,
                    response_time_ms=(time.time() - start_time) * 1000,
                    error_message="WebSocket server not running",
                    metadata={"is_running": False}
                )

            # Get client count
            client_count = 0
            if hasattr(self.websocket_manager, "get_client_count"):
                try:
                    client_count = self.websocket_manager.get_client_count()
                except:
                    pass

            return HealthCheckResult(
                component="websocket_server",
                component_type=self.component_type,
                status=HealthStatus.HEALTHY,
                response_time_ms=(time.time() - start_time) * 1000,
                metadata={
                    "is_running": True,
                    "client_count": client_count
                }
            )

        except Exception as e:
            return HealthCheckResult(
                component="websocket_server",
                component_type=self.component_type,
                status=HealthStatus.UNKNOWN,
                response_time_ms=(time.time() - start_time) * 1000,
                error_message=f"WebSocket check failed: {str(e)}"
            )

    async def _check_system_resources(self, start_time: float) -> HealthCheckResult:
        """Check system resources (CPU, memory, disk)"""
        try:
            # Get system stats
            cpu_percent = psutil.cpu_percent(interval=0.1)
            memory = psutil.virtual_memory()
            disk = psutil.disk_usage('/')

            # Determine status based on resource usage
            status = HealthStatus.HEALTHY
            issues = []

            # Check CPU
            if cpu_percent > 90:
                status = HealthStatus.DEGRADED
                issues.append(f"High CPU usage: {cpu_percent}%")
            elif cpu_percent > 95:
                status = HealthStatus.UNHEALTHY
                issues.append(f"Critical CPU usage: {cpu_percent}%")

            # Check memory
            if memory.percent > 85:
                if status == HealthStatus.HEALTHY:
                    status = HealthStatus.DEGRADED
                issues.append(f"High memory usage: {memory.percent}%")
            elif memory.percent > 95:
                status = HealthStatus.UNHEALTHY
                issues.append(f"Critical memory usage: {memory.percent}%")

            # Check disk
            if disk.percent > 90:
                if status == HealthStatus.HEALTHY:
                    status = HealthStatus.DEGRADED
                issues.append(f"Low disk space: {disk.percent}% used")
            elif disk.percent > 95:
                status = HealthStatus.UNHEALTHY
                issues.append(f"Critical disk space: {disk.percent}% used")

            error_message = "; ".join(issues) if issues else None

            return HealthCheckResult(
                component="system_resources",
                component_type=self.component_type,
                status=status,
                response_time_ms=(time.time() - start_time) * 1000,
                error_message=error_message,
                metadata={
                    "cpu_percent": round(cpu_percent, 1),
                    "memory_percent": round(memory.percent, 1),
                    "memory_available_gb": round(memory.available / (1024**3), 2),
                    "disk_percent": round(disk.percent, 1),
                    "disk_free_gb": round(disk.free / (1024**3), 2)
                }
            )

        except Exception as e:
            return HealthCheckResult(
                component="system_resources",
                component_type=self.component_type,
                status=HealthStatus.UNKNOWN,
                response_time_ms=(time.time() - start_time) * 1000,
                error_message=f"System resource check failed: {str(e)}"
            )
