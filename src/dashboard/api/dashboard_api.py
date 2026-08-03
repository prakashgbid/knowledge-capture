"""
Dashboard REST API Endpoints

Provides HTTP endpoints for querying dashboard data, metrics, and insights.
"""

import logging
from datetime import datetime, timedelta
from typing import Dict, List, Any, Optional
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

logger = logging.getLogger(__name__)

# Create API router
router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


# Request/Response Models

class AgentStatus(BaseModel):
    name: str
    status: str  # idle, processing, error
    tasks_completed: int
    avg_latency_ms: float
    success_rate: float
    queue_depth: int
    current_task: Optional[str] = None
    model: Optional[str] = None

class CollectorStatus(BaseModel):
    name: str
    status: str  # active, inactive, error
    items_collected_hour: int
    items_collected_today: int
    items_collected_total: int
    current_rate_per_min: float
    error_rate: float
    last_item_ago_seconds: Optional[int] = None

class WorkflowStatus(BaseModel):
    name: str
    status: str  # idle, running, completed, failed
    last_execution: Optional[str] = None
    success_count: int
    failure_count: int

class SystemMetrics(BaseModel):
    cpu_percent: float
    memory_percent: float
    memory_used_gb: float
    memory_total_gb: float
    disk_percent: float
    disk_used_gb: float
    disk_total_gb: float
    network_mbps: float
    uptime_seconds: int
    uptime_formatted: str


# Endpoints

@router.get("/status")
async def get_dashboard_status():
    """
    Get overall dashboard status summary.

    Returns:
        Overall system health, active components, recent alerts
    """
    try:
        # TODO: Implement actual status aggregation
        return {
            "status": "healthy",
            "agents_active": 9,
            "collectors_active": 5,
            "workflows_registered": 3,
            "clients_connected": 0,  # TODO: Get from WebSocket manager
            "last_update": datetime.now().isoformat()
        }
    except Exception as e:
        logger.error(f"Error getting dashboard status: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/agents", response_model=List[AgentStatus])
async def get_agents_status():
    """
    Get status of all AI agents.

    Returns:
        List of agent statuses with metrics
    """
    try:
        # TODO: Get actual agent status from orchestrator
        agents = [
            {
                "name": "orchestrator",
                "status": "idle",
                "tasks_completed": 0,
                "avg_latency_ms": 0,
                "success_rate": 0.0,
                "queue_depth": 0,
                "model": "llama3.1:70b"
            }
        ]
        return agents
    except Exception as e:
        logger.error(f"Error getting agents status: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/agents/{agent_name}")
async def get_agent_detail(agent_name: str):
    """
    Get detailed status for a specific agent.

    Args:
        agent_name: Name of the agent

    Returns:
        Detailed agent metrics and history
    """
    try:
        # TODO: Implement agent detail retrieval
        return {
            "name": agent_name,
            "status": "idle",
            "metrics": {},
            "recent_tasks": []
        }
    except Exception as e:
        logger.error(f"Error getting agent {agent_name} detail: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/collectors", response_model=List[CollectorStatus])
async def get_collectors_status():
    """
    Get status of all data collectors.

    Returns:
        List of collector statuses with metrics
    """
    try:
        # TODO: Get actual collector status
        collectors = []
        return collectors
    except Exception as e:
        logger.error(f"Error getting collectors status: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/workflows", response_model=List[WorkflowStatus])
async def get_workflows_status():
    """
    Get status of all registered workflows.

    Returns:
        List of workflow statuses
    """
    try:
        # TODO: Get actual workflow status
        workflows = []
        return workflows
    except Exception as e:
        logger.error(f"Error getting workflows status: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/system", response_model=SystemMetrics)
async def get_system_metrics():
    """
    Get current system metrics.

    Returns:
        System resource usage metrics
    """
    try:
        # TODO: Get actual system metrics from SystemMonitor
        return {
            "cpu_percent": 0.0,
            "memory_percent": 0.0,
            "memory_used_gb": 0.0,
            "memory_total_gb": 16.0,
            "disk_percent": 0.0,
            "disk_used_gb": 0.0,
            "disk_total_gb": 500.0,
            "network_mbps": 0.0,
            "uptime_seconds": 0,
            "uptime_formatted": "0m"
        }
    except Exception as e:
        logger.error(f"Error getting system metrics: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/timeline")
async def get_timeline_events(
    limit: int = Query(50, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    sources: Optional[str] = Query(None, description="Comma-separated source types")
):
    """
    Get timeline events from all data sources.

    Args:
        limit: Maximum number of events to return
        offset: Offset for pagination
        sources: Filter by source types (e.g., "teams_chat,outlook,calendar")

    Returns:
        List of timeline events
    """
    try:
        # TODO: Query events from sources database
        return {
            "events": [],
            "total": 0,
            "limit": limit,
            "offset": offset
        }
    except Exception as e:
        logger.error(f"Error getting timeline events: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/knowledge-graph")
async def get_knowledge_graph(
    center_entity: Optional[str] = None,
    max_depth: int = Query(2, ge=1, le=5)
):
    """
    Get knowledge graph data.

    Args:
        center_entity: Optional entity to center the graph on
        max_depth: Maximum depth of relationships to include

    Returns:
        Knowledge graph nodes and edges
    """
    try:
        # TODO: Query knowledge graph
        return {
            "nodes": [],
            "edges": [],
            "center": center_entity
        }
    except Exception as e:
        logger.error(f"Error getting knowledge graph: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/insights/recent")
async def get_recent_insights(
    limit: int = Query(10, ge=1, le=100),
    unread_only: bool = False
):
    """
    Get recent AI-generated insights.

    Args:
        limit: Maximum number of insights to return
        unread_only: Only return unread insights

    Returns:
        List of insights
    """
    try:
        # TODO: Query insights from analytics database
        return {
            "insights": [],
            "total": 0,
            "unread_count": 0
        }
    except Exception as e:
        logger.error(f"Error getting recent insights: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/insights/{insight_id}/read")
async def mark_insight_read(insight_id: str):
    """
    Mark an insight as read.

    Args:
        insight_id: ID of the insight

    Returns:
        Success status
    """
    try:
        # TODO: Update insight read status
        return {"success": True, "insight_id": insight_id}
    except Exception as e:
        logger.error(f"Error marking insight {insight_id} as read: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/health")
async def health_check():
    """
    Health check endpoint.

    Returns:
        Service health status
    """
    return {
        "status": "healthy",
        "timestamp": datetime.now().isoformat(),
        "version": "1.0.0"
    }


# Status Monitoring Endpoints

@router.get("/status/detailed")
async def get_detailed_status():
    """
    Get comprehensive status for all system components.

    Returns:
        Detailed status including integrations, collectors, storage, infrastructure, and pipelines
    """
    try:
        # Read from event database to get latest status
        import sqlite3
        conn = sqlite3.connect("data/events.db")
        cursor = conn.cursor()

        # Get latest status for each component
        cursor.execute("""
            SELECT component, event_type, timestamp, data
            FROM events
            WHERE event_type LIKE 'component.%'
            GROUP BY component
            HAVING MAX(timestamp)
            ORDER BY timestamp DESC
            LIMIT 50
        """)

        components = {}
        for row in cursor.fetchall():
            component_name = row[0]
            event_type = row[1]
            status = event_type.replace("component.", "")

            components[component_name] = {
                "name": component_name,
                "display_name": component_name.replace("_", " ").title(),
                "status": status,
                "last_check": row[2],
                "response_time_ms": None,
                "metadata": {}
            }

        conn.close()

        # Group by category
        integrations = {
            "components": [c for c in components.values() if "jira" in c["name"] or "ollama" in c["name"] or "teams" in c["name"]],
            "total_count": 0,
            "healthy_count": 0,
            "degraded_count": 0,
            "unhealthy_count": 0,
            "overall_status": "healthy"
        }

        collectors = {
            "components": [c for c in components.values() if "collector" in c["name"]],
            "total_count": 0,
            "healthy_count": 0,
            "degraded_count": 0,
            "unhealthy_count": 0,
            "overall_status": "healthy"
        }

        storage = {
            "components": [c for c in components.values() if "db" in c["name"] or "database" in c["name"]],
            "total_count": 0,
            "healthy_count": 0,
            "degraded_count": 0,
            "unhealthy_count": 0,
            "overall_status": "healthy"
        }

        infrastructure = {
            "components": [c for c in components.values() if "chrome" in c["name"] or "websocket" in c["name"] or "resources" in c["name"]],
            "total_count": 0,
            "healthy_count": 0,
            "degraded_count": 0,
            "unhealthy_count": 0,
            "overall_status": "healthy"
        }

        pipelines_list = [c for c in components.values() if "pipeline" in c["name"]]
        pipelines = []
        for p in pipelines_list:
            pipelines.append({
                "name": p["name"],
                "display_name": p["display_name"],
                "status": p["status"],
                "overall_status": p["status"],
                "stages": [],
                "throughput": 0,
                "latency_ms": 0
            })

        # Calculate counts
        for category in [integrations, collectors, storage, infrastructure]:
            category["total_count"] = len(category["components"])
            category["healthy_count"] = sum(1 for c in category["components"] if c["status"] == "healthy")
            category["degraded_count"] = sum(1 for c in category["components"] if c["status"] == "degraded")
            category["unhealthy_count"] = sum(1 for c in category["components"] if c["status"] == "unhealthy")

            if category["unhealthy_count"] > 0:
                category["overall_status"] = "unhealthy"
            elif category["degraded_count"] > 0:
                category["overall_status"] = "degraded"

        return {
            "integrations": integrations,
            "collectors": collectors,
            "storage": storage,
            "infrastructure": infrastructure,
            "pipelines": pipelines
        }
    except Exception as e:
        logger.error(f"Error getting detailed status: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/status/components/{component_name}")
async def get_component_status(component_name: str):
    """
    Get current status and 24-hour history for a specific component.

    Args:
        component_name: Name of the component

    Returns:
        Component status with metrics and historical data
    """
    try:
        import sqlite3
        import json

        conn = sqlite3.connect("data/events.db")
        cursor = conn.cursor()

        # Get 24-hour history for this component
        cutoff_time = (datetime.now() - timedelta(hours=24)).isoformat()

        cursor.execute("""
            SELECT timestamp, event_type, data
            FROM events
            WHERE component = ?
            AND timestamp >= ?
            ORDER BY timestamp DESC
            LIMIT 100
        """, (component_name, cutoff_time))

        history = []
        for row in cursor.fetchall():
            event_data = json.loads(row[2]) if row[2] else {}
            history.append({
                "timestamp": row[0],
                "event_type": row[1],
                "status": row[1].replace("component.", "") if row[1] and row[1].startswith("component.") else "unknown",
                "response_time_ms": event_data.get("response_time_ms"),
                "metadata": event_data
            })

        conn.close()

        # Current status is most recent event
        current_status = history[0] if history else {
            "status": "unknown",
            "timestamp": None
        }

        return {
            "component": component_name,
            "current_status": current_status,
            "history": history,
            "uptime_24h": _calculate_uptime(history),
            "avg_response_time_24h": _calculate_avg_response_time(history)
        }
    except Exception as e:
        logger.error(f"Error getting component status for {component_name}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/status/pipelines/{pipeline_name}")
async def get_pipeline_status(pipeline_name: str):
    """
    Get pipeline status with throughput and latency history.

    Args:
        pipeline_name: Name of the pipeline

    Returns:
        Pipeline status with stage-by-stage metrics
    """
    try:
        import sqlite3
        import json

        conn = sqlite3.connect("data/events.db")
        cursor = conn.cursor()

        # Get 24-hour history for pipeline events
        cutoff_time = (datetime.now() - timedelta(hours=24)).isoformat()

        cursor.execute("""
            SELECT timestamp, event_type, data
            FROM events
            WHERE (component LIKE ? OR data LIKE ?)
            AND timestamp >= ?
            ORDER BY timestamp DESC
            LIMIT 500
        """, (f"%{pipeline_name}%", f"%{pipeline_name}%", cutoff_time))

        history = []
        stages = {}

        for row in cursor.fetchall():
            event_data = json.loads(row[2]) if row[2] else {}

            history.append({
                "timestamp": row[0],
                "event_type": row[1],
                "throughput": event_data.get("throughput", 0),
                "latency_ms": event_data.get("latency_ms", 0),
                "stage": event_data.get("stage")
            })

            # Track stage metrics
            stage = event_data.get("stage")
            if stage:
                if stage not in stages:
                    stages[stage] = {
                        "name": stage,
                        "status": "healthy",
                        "avg_latency_ms": 0,
                        "total_items": 0
                    }

        conn.close()

        # Calculate current status from recent events
        recent_events = history[:10]
        has_bottleneck = any("bottleneck" in str(e.get("event_type", "")).lower() for e in recent_events)

        current_status = {
            "pipeline": pipeline_name,
            "status": "degraded" if has_bottleneck else "healthy",
            "stages": list(stages.values())
        }

        return {
            "pipeline": pipeline_name,
            "current_status": current_status,
            "history": history[:100],  # Limit to 100 most recent
            "bottleneck_stage": None,  # Would need more event data to determine
            "avg_throughput_24h": _calculate_avg_throughput(history),
            "avg_latency_24h": _calculate_avg_latency(history)
        }
    except Exception as e:
        logger.error(f"Error getting pipeline status for {pipeline_name}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/status/alerts")
async def get_active_alerts():
    """
    Get all active system alerts with counts by severity.

    Returns:
        Active alerts grouped by severity
    """
    try:
        from src.storage.insights_db import InsightsDB

        insights_db = InsightsDB()

        # Get all active (unresolved) alerts
        alerts = await insights_db.get_active_system_alerts()

        # Group by severity
        by_severity = {
            "emergency": [],
            "critical": [],
            "error": [],
            "warning": [],
            "info": []
        }

        for alert in alerts:
            severity = alert.get("severity", "info").lower()
            if severity in by_severity:
                by_severity[severity].append(alert)

        return {
            "alerts": alerts,
            "by_severity": by_severity,
            "total_count": len(alerts),
            "severity_counts": {
                severity: len(alerts_list)
                for severity, alerts_list in by_severity.items()
            }
        }
    except Exception as e:
        logger.error(f"Error getting active alerts: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/status/retry/{component_id}")
async def retry_component_connection(component_id: str):
    """
    Manually trigger retry for a failed component.

    Args:
        component_id: ID of the component to retry

    Returns:
        Retry status
    """
    try:
        from src.metrics.alerts.recovery_orchestrator import get_recovery_orchestrator
        from src.monitoring.events.event_types import Event, EventType

        recovery = get_recovery_orchestrator()
        if not recovery:
            raise HTTPException(status_code=503, detail="Recovery orchestrator not initialized")

        # Trigger manual recovery
        event = Event(
            event_type=EventType.MANUAL_RECOVERY_REQUESTED,
            component=component_id,
            timestamp=datetime.now(),
            data={"manual": True},
            source="api"
        )

        success = await recovery.handle_manual_recovery(event)

        return {
            "success": success,
            "component": component_id,
            "message": "Recovery initiated" if success else "Recovery failed"
        }
    except Exception as e:
        logger.error(f"Error retrying component {component_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# Helper functions for metrics calculation

def _calculate_uptime(history: List[Dict[str, Any]]) -> float:
    """Calculate uptime percentage from history."""
    if not history:
        return 0.0

    healthy_count = sum(1 for h in history if h.get("status") == "healthy")
    return (healthy_count / len(history)) * 100


def _calculate_avg_response_time(history: List[Dict[str, Any]]) -> float:
    """Calculate average response time from history."""
    response_times = [h.get("response_time_ms", 0) for h in history if h.get("response_time_ms")]
    return sum(response_times) / len(response_times) if response_times else 0.0


def _calculate_avg_throughput(history: List[Dict[str, Any]]) -> float:
    """Calculate average throughput from history."""
    throughputs = [h.get("throughput", 0) for h in history if h.get("throughput")]
    return sum(throughputs) / len(throughputs) if throughputs else 0.0


def _calculate_avg_latency(history: List[Dict[str, Any]]) -> float:
    """Calculate average latency from history."""
    latencies = [h.get("latency_ms", 0) for h in history if h.get("latency_ms")]
    return sum(latencies) / len(latencies) if latencies else 0.0
