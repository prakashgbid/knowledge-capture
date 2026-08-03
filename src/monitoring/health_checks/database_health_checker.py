"""
Database Health Checker

Monitors all SQLite databases and ChromaDB.

Checks:
- Database file exists and is readable/writable
- Query latency (performance)
- Recent writes (is data being written?)
- Disk space available
- Database integrity (via PRAGMA integrity_check)
"""

import asyncio
import logging
import os
import sqlite3
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import List

from src.monitoring.health_checks.base_health_checker import (
    BaseHealthChecker,
    HealthCheckResult,
    HealthStatus
)

logger = logging.getLogger(__name__)


class DatabaseHealthChecker(BaseHealthChecker):
    """
    Health checker for all databases.

    Monitors:
    - Database accessibility (file exists, readable, writable)
    - Query performance (latency)
    - Recent write activity
    - Disk space
    - Database integrity
    """

    def __init__(self, config_path: str = "config/health_checks.yaml"):
        super().__init__(component_type="database", config_path=config_path)

        # Configuration
        self.db_config = self.config.get("databases", {})
        self.query_latency_warning = self.db_config.get("query_latency_warning", 100)  # ms
        self.query_latency_critical = self.db_config.get("query_latency_critical", 1000)  # ms
        self.write_gap_threshold = self.db_config.get("write_gap_threshold", 300)  # seconds

        # Database paths from config
        self.database_paths = self.config.get("databases", {})

    def get_check_interval(self) -> int:
        """Check databases every 30 seconds"""
        return self.db_config.get("check_interval", 30)

    def get_components_to_check(self) -> List[str]:
        """Get list of databases to monitor"""
        return list(self.database_paths.keys())

    async def check_health(self, component: str) -> HealthCheckResult:
        """
        Check health of a specific database.

        Returns:
            HealthCheckResult with database status
        """
        start_time = time.time()
        db_path = self.database_paths.get(component)

        if not db_path:
            return HealthCheckResult(
                component=component,
                component_type=self.component_type,
                status=HealthStatus.UNKNOWN,
                response_time_ms=(time.time() - start_time) * 1000,
                error_message="Database path not configured"
            )

        try:
            # Check if file exists
            if not Path(db_path).exists():
                return HealthCheckResult(
                    component=component,
                    component_type=self.component_type,
                    status=HealthStatus.UNHEALTHY,
                    response_time_ms=(time.time() - start_time) * 1000,
                    error_message="Database file does not exist",
                    metadata={"db_path": db_path, "exists": False}
                )

            # Check if file is readable
            if not os.access(db_path, os.R_OK):
                return HealthCheckResult(
                    component=component,
                    component_type=self.component_type,
                    status=HealthStatus.UNHEALTHY,
                    response_time_ms=(time.time() - start_time) * 1000,
                    error_message="Database file is not readable",
                    metadata={"db_path": db_path, "readable": False}
                )

            # Check if file is writable
            if not os.access(db_path, os.W_OK):
                return HealthCheckResult(
                    component=component,
                    component_type=self.component_type,
                    status=HealthStatus.DEGRADED,
                    response_time_ms=(time.time() - start_time) * 1000,
                    error_message="Database file is not writable",
                    metadata={"db_path": db_path, "writable": False}
                )

            # Get file size
            file_size_mb = Path(db_path).stat().st_size / (1024 * 1024)

            # Check query latency
            query_start = time.time()
            conn = sqlite3.connect(db_path, timeout=5.0)
            cursor = conn.cursor()

            # Simple query to test responsiveness
            cursor.execute("SELECT COUNT(*) FROM sqlite_master")
            table_count = cursor.fetchone()[0]

            query_latency_ms = (time.time() - query_start) * 1000

            # Check for slow queries
            status = HealthStatus.HEALTHY
            error_message = None

            if query_latency_ms > self.query_latency_critical:
                status = HealthStatus.UNHEALTHY
                error_message = f"Query latency critical: {query_latency_ms:.0f}ms"
            elif query_latency_ms > self.query_latency_warning:
                status = HealthStatus.DEGRADED
                error_message = f"Query latency high: {query_latency_ms:.0f}ms"

            # Check disk space
            disk_space_check = self._check_disk_space(db_path)
            if disk_space_check["status"] != "healthy":
                if status == HealthStatus.HEALTHY:
                    status = HealthStatus.DEGRADED
                    error_message = disk_space_check["message"]

            # Check last modification time (recent writes?)
            last_modified = datetime.fromtimestamp(Path(db_path).stat().st_mtime)
            time_since_write = (datetime.now() - last_modified).total_seconds()

            if time_since_write > self.write_gap_threshold:
                if status == HealthStatus.HEALTHY:
                    status = HealthStatus.DEGRADED
                    error_message = f"No writes in {time_since_write:.0f}s"

            conn.close()

            return HealthCheckResult(
                component=component,
                component_type=self.component_type,
                status=status,
                response_time_ms=(time.time() - start_time) * 1000,
                error_message=error_message,
                metadata={
                    "db_path": db_path,
                    "exists": True,
                    "readable": True,
                    "writable": True,
                    "size_mb": round(file_size_mb, 2),
                    "table_count": table_count,
                    "query_latency_ms": round(query_latency_ms, 2),
                    "last_modified": last_modified.isoformat(),
                    "seconds_since_write": round(time_since_write, 0),
                    **disk_space_check
                }
            )

        except sqlite3.OperationalError as e:
            return HealthCheckResult(
                component=component,
                component_type=self.component_type,
                status=HealthStatus.UNHEALTHY,
                response_time_ms=(time.time() - start_time) * 1000,
                error_message=f"Database locked or inaccessible: {str(e)}",
                metadata={"db_path": db_path}
            )

        except Exception as e:
            logger.error(f"Database health check error for {component}: {e}")
            return HealthCheckResult(
                component=component,
                component_type=self.component_type,
                status=HealthStatus.UNKNOWN,
                response_time_ms=(time.time() - start_time) * 1000,
                error_message=f"Health check failed: {str(e)}",
                metadata={"db_path": db_path}
            )

    def _check_disk_space(self, db_path: str) -> dict:
        """
        Check available disk space.

        Returns dict with status and details.
        """
        try:
            import shutil

            # Get disk usage for the partition containing the database
            db_dir = Path(db_path).parent
            total, used, free = shutil.disk_usage(db_dir)

            # Calculate percentages
            free_percent = (free / total) * 100
            used_percent = (used / total) * 100

            # Determine status
            disk_space_warning_percent = self.db_config.get("disk_space_warning_percent", 10)

            if free_percent < disk_space_warning_percent:
                status = "critical"
                message = f"Low disk space: {free_percent:.1f}% free"
            elif free_percent < 20:
                status = "warning"
                message = f"Disk space getting low: {free_percent:.1f}% free"
            else:
                status = "healthy"
                message = None

            return {
                "status": status,
                "message": message,
                "disk_total_gb": round(total / (1024**3), 2),
                "disk_used_gb": round(used / (1024**3), 2),
                "disk_free_gb": round(free / (1024**3), 2),
                "disk_free_percent": round(free_percent, 1)
            }

        except Exception as e:
            logger.error(f"Failed to check disk space: {e}")
            return {
                "status": "unknown",
                "message": f"Could not check disk space: {str(e)}"
            }

    async def check_integrity(self, component: str) -> dict:
        """
        Run PRAGMA integrity_check on a database.

        This is called by scheduled tasks, not during regular health checks
        (because it can be slow for large databases).

        Returns dict with integrity check results.
        """
        db_path = self.database_paths.get(component)

        if not db_path or not Path(db_path).exists():
            return {
                "status": "error",
                "message": "Database not found"
            }

        try:
            conn = sqlite3.connect(db_path, timeout=30.0)
            cursor = conn.cursor()

            # Run integrity check
            cursor.execute("PRAGMA integrity_check")
            result = cursor.fetchone()[0]

            conn.close()

            if result == "ok":
                return {
                    "status": "healthy",
                    "message": "Integrity check passed",
                    "result": result
                }
            else:
                return {
                    "status": "corrupted",
                    "message": f"Integrity check failed: {result}",
                    "result": result
                }

        except Exception as e:
            logger.error(f"Integrity check failed for {component}: {e}")
            return {
                "status": "error",
                "message": f"Integrity check failed: {str(e)}"
            }
