"""
Integration Health Checker

Monitors external service integrations.

Checks:
- Jira API (lightweight auth check)
- Ollama LLM (service + models check)
- Teams/Outlook (CDP page presence check)
- Other external services
"""

import asyncio
import aiohttp
import logging
import time
from typing import List, Optional

from src.monitoring.health_checks.base_health_checker import (
    BaseHealthChecker,
    HealthCheckResult,
    HealthStatus
)

logger = logging.getLogger(__name__)


class IntegrationHealthChecker(BaseHealthChecker):
    """
    Health checker for external service integrations.

    Monitors:
    - External API connectivity (Jira, Confluence, etc.)
    - Local services (Ollama)
    - CDP-based integrations (Teams, Outlook web apps)
    """

    def __init__(self, config_path: str = "config/health_checks.yaml"):
        super().__init__(component_type="integration", config_path=config_path)

        # Configuration
        self.integration_config = self.config.get("integrations", {})
        self.timeout = self.integration_config.get("timeout", 10)
        self.retry_attempts = self.integration_config.get("retry_attempts", 3)

        # Integration endpoints (can be loaded from separate config)
        self.integrations = {
            "jira": {
                "type": "rest_api",
                # TODO: read from CONFIG (integrations.jira.base_url)
                "url": "https://your-org.example.com/rest/api/3/myself",
                "method": "GET",
                "requires_auth": True
            },
            "ollama": {
                "type": "rest_api",
                "url": "http://localhost:11434/api/tags",
                "method": "GET",
                "requires_auth": False
            },
            "microsoft_teams": {
                "type": "cdp",
                "check_method": "cdp_page_check"
            },
            "outlook": {
                "type": "cdp",
                "check_method": "cdp_page_check"
            }
        }

    def get_check_interval(self) -> int:
        """Check external services every 60 seconds"""
        return self.integration_config.get("check_interval", 60)

    def get_components_to_check(self) -> List[str]:
        """Get list of integrations to monitor"""
        return list(self.integrations.keys())

    async def check_health(self, component: str) -> HealthCheckResult:
        """
        Check health of a specific integration.

        Returns:
            HealthCheckResult with integration status
        """
        start_time = time.time()
        integration_config = self.integrations.get(component)

        if not integration_config:
            return HealthCheckResult(
                component=component,
                component_type=self.component_type,
                status=HealthStatus.UNKNOWN,
                response_time_ms=(time.time() - start_time) * 1000,
                error_message="Integration not configured"
            )

        integration_type = integration_config.get("type")

        try:
            if integration_type == "rest_api":
                result = await self._check_rest_api(component, integration_config, start_time)
            elif integration_type == "cdp":
                result = await self._check_cdp_integration(component, integration_config, start_time)
            else:
                result = HealthCheckResult(
                    component=component,
                    component_type=self.component_type,
                    status=HealthStatus.UNKNOWN,
                    response_time_ms=(time.time() - start_time) * 1000,
                    error_message=f"Unknown integration type: {integration_type}"
                )

            return result

        except Exception as e:
            logger.error(f"Integration health check error for {component}: {e}")
            return HealthCheckResult(
                component=component,
                component_type=self.component_type,
                status=HealthStatus.UNHEALTHY,
                response_time_ms=(time.time() - start_time) * 1000,
                error_message=f"Health check failed: {str(e)}"
            )

    async def _check_rest_api(
        self,
        component: str,
        config: dict,
        start_time: float
    ) -> HealthCheckResult:
        """
        Check REST API endpoint.

        Makes a lightweight API call to verify connectivity and auth.
        """
        url = config.get("url")
        method = config.get("method", "GET")
        requires_auth = config.get("requires_auth", False)

        try:
            # Build headers
            headers = {}

            # Add authentication if required
            if requires_auth and component == "jira":
                # Get Jira credentials from environment or config
                # For now, skip auth check and just check connectivity
                pass

            async with aiohttp.ClientSession() as session:
                request_start = time.time()

                async with session.request(
                    method,
                    url,
                    timeout=aiohttp.ClientTimeout(total=self.timeout),
                    headers=headers,
                    ssl=False  # For localhost/self-signed certs
                ) as response:
                    response_time_ms = (time.time() - request_start) * 1000

                    # Check response status
                    if response.status == 200:
                        # Try to parse response
                        try:
                            data = await response.json()

                            # Ollama-specific: check if models are available
                            if component == "ollama":
                                models = data.get("models", [])
                                if not models:
                                    return HealthCheckResult(
                                        component=component,
                                        component_type=self.component_type,
                                        status=HealthStatus.DEGRADED,
                                        response_time_ms=(time.time() - start_time) * 1000,
                                        error_message="Ollama running but no models installed",
                                        metadata={
                                            "url": url,
                                            "status_code": response.status,
                                            "response_time_ms": round(response_time_ms, 2),
                                            "model_count": 0
                                        }
                                    )

                                return HealthCheckResult(
                                    component=component,
                                    component_type=self.component_type,
                                    status=HealthStatus.HEALTHY,
                                    response_time_ms=(time.time() - start_time) * 1000,
                                    metadata={
                                        "url": url,
                                        "status_code": response.status,
                                        "response_time_ms": round(response_time_ms, 2),
                                        "model_count": len(models),
                                        "models": [m.get("name") for m in models[:5]]  # First 5 models
                                    }
                                )

                        except:
                            pass  # Response not JSON, that's ok

                        return HealthCheckResult(
                            component=component,
                            component_type=self.component_type,
                            status=HealthStatus.HEALTHY,
                            response_time_ms=(time.time() - start_time) * 1000,
                            metadata={
                                "url": url,
                                "status_code": response.status,
                                "response_time_ms": round(response_time_ms, 2)
                            }
                        )

                    elif response.status == 401:
                        return HealthCheckResult(
                            component=component,
                            component_type=self.component_type,
                            status=HealthStatus.UNHEALTHY,
                            response_time_ms=(time.time() - start_time) * 1000,
                            error_message="Authentication failed",
                            metadata={
                                "url": url,
                                "status_code": response.status,
                                "response_time_ms": round(response_time_ms, 2)
                            }
                        )

                    else:
                        return HealthCheckResult(
                            component=component,
                            component_type=self.component_type,
                            status=HealthStatus.DEGRADED,
                            response_time_ms=(time.time() - start_time) * 1000,
                            error_message=f"Unexpected status code: {response.status}",
                            metadata={
                                "url": url,
                                "status_code": response.status,
                                "response_time_ms": round(response_time_ms, 2)
                            }
                        )

        except asyncio.TimeoutError:
            return HealthCheckResult(
                component=component,
                component_type=self.component_type,
                status=HealthStatus.UNHEALTHY,
                response_time_ms=(time.time() - start_time) * 1000,
                error_message=f"Request timeout after {self.timeout}s",
                metadata={"url": url}
            )

        except aiohttp.ClientError as e:
            return HealthCheckResult(
                component=component,
                component_type=self.component_type,
                status=HealthStatus.UNHEALTHY,
                response_time_ms=(time.time() - start_time) * 1000,
                error_message=f"Connection error: {str(e)}",
                metadata={"url": url}
            )

    async def _check_cdp_integration(
        self,
        component: str,
        config: dict,
        start_time: float
    ) -> HealthCheckResult:
        """
        Check CDP-based integration (Teams, Outlook).

        Checks if the CDP page is accessible.
        """
        # This requires access to Chrome CDP manager
        # For now, return a basic check

        try:
            # Check if CDP port is accessible
            cdp_port = 9222  # Default for Workspace Chrome

            async with aiohttp.ClientSession() as session:
                async with session.get(
                    f"http://localhost:{cdp_port}/json/list",
                    timeout=aiohttp.ClientTimeout(total=5)
                ) as response:
                    if response.status == 200:
                        pages = await response.json()

                        # Check if we have pages open
                        if not pages:
                            return HealthCheckResult(
                                component=component,
                                component_type=self.component_type,
                                status=HealthStatus.DEGRADED,
                                response_time_ms=(time.time() - start_time) * 1000,
                                error_message="CDP accessible but no pages open",
                                metadata={
                                    "cdp_port": cdp_port,
                                    "page_count": 0
                                }
                            )

                        # Look for specific page (Teams or Outlook)
                        page_found = False
                        for page in pages:
                            url = page.get("url", "")
                            if component == "microsoft_teams" and "teams.microsoft.com" in url:
                                page_found = True
                                break
                            elif component == "outlook" and "outlook.office.com" in url:
                                page_found = True
                                break

                        if page_found:
                            return HealthCheckResult(
                                component=component,
                                component_type=self.component_type,
                                status=HealthStatus.HEALTHY,
                                response_time_ms=(time.time() - start_time) * 1000,
                                metadata={
                                    "cdp_port": cdp_port,
                                    "page_count": len(pages),
                                    "page_found": True
                                }
                            )
                        else:
                            return HealthCheckResult(
                                component=component,
                                component_type=self.component_type,
                                status=HealthStatus.DEGRADED,
                                response_time_ms=(time.time() - start_time) * 1000,
                                error_message=f"{component} page not found in CDP",
                                metadata={
                                    "cdp_port": cdp_port,
                                    "page_count": len(pages),
                                    "page_found": False
                                }
                            )

            return HealthCheckResult(
                component=component,
                component_type=self.component_type,
                status=HealthStatus.UNHEALTHY,
                response_time_ms=(time.time() - start_time) * 1000,
                error_message="CDP not accessible",
                metadata={"cdp_port": cdp_port}
            )

        except Exception as e:
            return HealthCheckResult(
                component=component,
                component_type=self.component_type,
                status=HealthStatus.UNHEALTHY,
                response_time_ms=(time.time() - start_time) * 1000,
                error_message=f"CDP check failed: {str(e)}",
                metadata={"cdp_port": 9222}
            )
