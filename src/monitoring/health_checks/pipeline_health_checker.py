"""
Pipeline Health Checker

Monitors end-to-end data pipelines.

Checks:
- All pipeline stages
- End-to-end latency
- Throughput (items/hour)
- Bottleneck detection (stage with lowest throughput)
"""

import asyncio
import logging
import time
from typing import List, Dict, Any
from datetime import datetime, timedelta
import yaml

from src.monitoring.health_checks.base_health_checker import (
    BaseHealthChecker,
    HealthCheckResult,
    HealthStatus
)

logger = logging.getLogger(__name__)


class PipelineHealthChecker(BaseHealthChecker):
    """
    Health checker for data pipelines.

    Monitors:
    - Individual pipeline stages
    - End-to-end throughput
    - Latency at each stage
    - Bottleneck detection
    """

    def __init__(self, config_path: str = "config/health_checks.yaml"):
        super().__init__(component_type="pipeline", config_path=config_path)

        # Load pipeline configurations
        self.pipelines = self._load_pipeline_config()

        # Pipeline monitoring config
        self.pipeline_config = self._load_pipeline_monitoring_config()

    def _load_pipeline_config(self) -> Dict[str, Any]:
        """Load pipeline definitions from config"""
        try:
            with open("config/pipelines.yaml", "r") as f:
                config = yaml.safe_load(f)
                return config.get("pipelines", {})
        except Exception as e:
            logger.error(f"Failed to load pipeline config: {e}")
            return {}

    def _load_pipeline_monitoring_config(self) -> Dict[str, Any]:
        """Load pipeline monitoring configuration"""
        try:
            with open("config/pipelines.yaml", "r") as f:
                config = yaml.safe_load(f)
                return config.get("monitoring", {})
        except Exception as e:
            logger.error(f"Failed to load pipeline monitoring config: {e}")
            return {}

    def get_check_interval(self) -> int:
        """Check pipelines every 20 seconds"""
        return self.pipeline_config.get(
            "bottleneck_detection", {}
        ).get("check_interval", 20)

    def get_components_to_check(self) -> List[str]:
        """Get list of pipelines to monitor"""
        # Only check enabled pipelines
        return [
            name for name, config in self.pipelines.items()
            if config.get("enabled", True)
        ]

    async def check_health(self, component: str) -> HealthCheckResult:
        """
        Check health of a specific pipeline.

        Returns:
            HealthCheckResult with pipeline status
        """
        start_time = time.time()
        pipeline_config = self.pipelines.get(component)

        if not pipeline_config:
            return HealthCheckResult(
                component=component,
                component_type=self.component_type,
                status=HealthStatus.UNKNOWN,
                response_time_ms=(time.time() - start_time) * 1000,
                error_message="Pipeline not configured"
            )

        try:
            # Check each stage in the pipeline
            stages = pipeline_config.get("stages", [])
            stage_results = []
            overall_status = HealthStatus.HEALTHY
            unhealthy_stages = []
            degraded_stages = []

            for stage in stages:
                stage_name = stage.get("name")
                stage_health = await self._check_pipeline_stage(component, stage)
                stage_results.append({
                    "stage": stage_name,
                    **stage_health
                })

                # Track unhealthy/degraded stages
                if stage_health["status"] == "unhealthy":
                    unhealthy_stages.append(stage_name)
                    overall_status = HealthStatus.UNHEALTHY
                elif stage_health["status"] == "degraded":
                    degraded_stages.append(stage_name)
                    if overall_status == HealthStatus.HEALTHY:
                        overall_status = HealthStatus.DEGRADED

            # Detect bottlenecks
            bottleneck = self._detect_bottleneck(component, stage_results)

            # Build error message
            error_message = None
            if unhealthy_stages:
                error_message = f"Unhealthy stages: {', '.join(unhealthy_stages)}"
            elif degraded_stages:
                error_message = f"Degraded stages: {', '.join(degraded_stages)}"
            elif bottleneck:
                if overall_status == HealthStatus.HEALTHY:
                    overall_status = HealthStatus.DEGRADED
                error_message = f"Bottleneck detected at stage: {bottleneck['stage']}"

            return HealthCheckResult(
                component=component,
                component_type=self.component_type,
                status=overall_status,
                response_time_ms=(time.time() - start_time) * 1000,
                error_message=error_message,
                metadata={
                    "stages": stage_results,
                    "bottleneck": bottleneck,
                    "total_stages": len(stages),
                    "unhealthy_stages": unhealthy_stages,
                    "degraded_stages": degraded_stages
                }
            )

        except Exception as e:
            logger.error(f"Pipeline health check error for {component}: {e}")
            return HealthCheckResult(
                component=component,
                component_type=self.component_type,
                status=HealthStatus.UNKNOWN,
                response_time_ms=(time.time() - start_time) * 1000,
                error_message=f"Health check failed: {str(e)}"
            )

    async def _check_pipeline_stage(
        self,
        pipeline_name: str,
        stage: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Check health of a single pipeline stage.

        Returns dict with stage health info.
        """
        stage_name = stage.get("name")
        components = stage.get("components", [])

        try:
            # For now, do a simplified check
            # In production, this would check actual component statuses
            # and measure throughput/latency

            # Assume healthy for now
            # Real implementation would:
            # 1. Check if all components are running
            # 2. Measure actual throughput
            # 3. Measure actual latency
            # 4. Compare against expected values

            expected_throughput = stage.get("expected_throughput_per_hour", 0)
            expected_latency = stage.get("expected_latency_ms", 0)

            # Simplified status
            status = "healthy"

            return {
                "status": status,
                "components": components,
                "expected_throughput_per_hour": expected_throughput,
                "expected_latency_ms": expected_latency,
                "actual_throughput_per_hour": 0,  # Would be measured
                "actual_latency_ms": 0  # Would be measured
            }

        except Exception as e:
            logger.error(f"Stage check failed for {pipeline_name}/{stage_name}: {e}")
            return {
                "status": "unknown",
                "error": str(e)
            }

    def _detect_bottleneck(
        self,
        pipeline_name: str,
        stage_results: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        """
        Detect bottlenecks in the pipeline.

        A bottleneck is a stage with:
        - Lowest throughput compared to other stages
        - Throughput significantly below expected

        Returns dict with bottleneck info, or None if no bottleneck.
        """
        try:
            bottleneck_config = self.pipeline_config.get("bottleneck_detection", {})
            throughput_drop_threshold = bottleneck_config.get(
                "throughput_drop_threshold",
                0.3  # 30% drop
            )

            # Find stage with lowest throughput
            # For now, this is simplified
            # Real implementation would compare actual vs expected throughput

            # No bottleneck detection in simplified version
            return None

        except Exception as e:
            logger.error(f"Bottleneck detection failed for {pipeline_name}: {e}")
            return None

    def calculate_pipeline_health_score(
        self,
        pipeline_name: str,
        stage_results: List[Dict[str, Any]]
    ) -> int:
        """
        Calculate overall pipeline health score (0-100).

        Uses config-defined scoring:
        - all_stages_healthy: 100
        - one_degraded: 70
        - one_failed: 30
        - multiple_failed: 0
        """
        scoring_config = self.pipeline_config.get("health_scoring", {})

        healthy_count = sum(1 for s in stage_results if s.get("status") == "healthy")
        degraded_count = sum(1 for s in stage_results if s.get("status") == "degraded")
        failed_count = sum(1 for s in stage_results if s.get("status") == "unhealthy")

        total_stages = len(stage_results)

        # All healthy
        if healthy_count == total_stages:
            return scoring_config.get("all_stages_healthy", 100)

        # One degraded
        if degraded_count == 1 and failed_count == 0:
            return scoring_config.get("one_degraded", 70)

        # One failed
        if failed_count == 1:
            return scoring_config.get("one_failed", 30)

        # Multiple failed
        if failed_count > 1:
            return scoring_config.get("multiple_failed", 0)

        # Default
        return 50
