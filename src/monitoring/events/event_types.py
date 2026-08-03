"""
Event Type Definitions for PKA Status Monitoring System

All events in the system are defined here.
Event-driven architecture allows loose coupling between components.
"""

from enum import Enum
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, Any, Optional
import uuid


class EventType(Enum):
    """All event types in the monitoring system"""

    # Health Check Events
    COMPONENT_HEALTHY = "component.healthy"
    COMPONENT_DEGRADED = "component.degraded"
    COMPONENT_FAILED = "component.failed"
    COMPONENT_RECOVERED = "component.recovered"

    # Recovery Events
    RECOVERY_STARTED = "recovery.started"
    RECOVERY_SUCCEEDED = "recovery.succeeded"
    RECOVERY_FAILED = "recovery.failed"
    RECOVERY_RETRYING = "recovery.retrying"

    # Pipeline Events
    PIPELINE_STAGE_STARTED = "pipeline.stage.started"
    PIPELINE_STAGE_COMPLETE = "pipeline.stage.complete"
    PIPELINE_STAGE_FAILED = "pipeline.stage.failed"
    PIPELINE_BOTTLENECK_DETECTED = "pipeline.bottleneck"
    PIPELINE_HEALTHY = "pipeline.healthy"
    PIPELINE_DEGRADED = "pipeline.degraded"

    # Alert Events
    ALERT_CREATED = "alert.created"
    ALERT_UPDATED = "alert.updated"
    ALERT_RESOLVED = "alert.resolved"
    ALERT_ACKNOWLEDGED = "alert.acknowledged"
    ALERT_ESCALATED = "alert.escalated"

    # Heartbeat Events
    HEARTBEAT_RECEIVED = "heartbeat.received"
    HEARTBEAT_TIMEOUT = "heartbeat.timeout"
    HEARTBEAT_RESTORED = "heartbeat.restored"

    # Database Events
    DATABASE_WRITE_COMPLETE = "database.write.complete"
    DATABASE_READ_COMPLETE = "database.read.complete"
    DATABASE_QUERY_SLOW = "database.query.slow"
    DATABASE_INTEGRITY_CHECK_COMPLETE = "database.integrity_check.complete"

    # External Service Events
    EXTERNAL_SERVICE_CONNECTED = "external_service.connected"
    EXTERNAL_SERVICE_DISCONNECTED = "external_service.disconnected"
    EXTERNAL_SERVICE_RATE_LIMITED = "external_service.rate_limited"

    # Infrastructure Events
    CHROME_PROCESS_STARTED = "chrome.process.started"
    CHROME_PROCESS_STOPPED = "chrome.process.stopped"
    CHROME_PROCESS_CRASHED = "chrome.process.crashed"
    CDP_CONNECTION_ESTABLISHED = "cdp.connection.established"
    CDP_CONNECTION_LOST = "cdp.connection.lost"
    WEBSOCKET_SERVER_STARTED = "websocket.server.started"
    WEBSOCKET_SERVER_STOPPED = "websocket.server.stopped"
    WEBSOCKET_CLIENT_CONNECTED = "websocket.client.connected"
    WEBSOCKET_CLIENT_DISCONNECTED = "websocket.client.disconnected"

    # Collector Events
    COLLECTOR_STARTED = "collector.started"
    COLLECTOR_STOPPED = "collector.stopped"
    COLLECTOR_COLLECTION_COMPLETE = "collector.collection.complete"
    COLLECTOR_COLLECTION_FAILED = "collector.collection.failed"
    COLLECTOR_ERROR_RATE_HIGH = "collector.error_rate_high"

    # System Events
    DAEMON_STARTED = "daemon.started"
    DAEMON_STOPPED = "daemon.stopped"
    DAEMON_ERROR = "daemon.error"
    SCHEDULED_TASK_STARTED = "scheduled_task.started"
    SCHEDULED_TASK_COMPLETE = "scheduled_task.complete"
    SCHEDULED_TASK_FAILED = "scheduled_task.failed"

    # Maintenance Events
    CLEANUP_STARTED = "cleanup.started"
    CLEANUP_COMPLETE = "cleanup.complete"
    BACKUP_STARTED = "backup.started"
    BACKUP_COMPLETE = "backup.complete"


@dataclass
class Event:
    """
    Base event class for pub-sub communication.

    Events are immutable records of things that happened in the system.
    They are published to the event bus and consumed by subscribers.
    """

    # Event metadata
    event_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    event_type: EventType = None
    timestamp: datetime = field(default_factory=datetime.now)

    # Event payload
    component: str = ""  # Which component this event is about
    data: Dict[str, Any] = field(default_factory=dict)  # Event-specific data
    source: str = ""  # Which component/module published this event

    # Optional context
    correlation_id: Optional[str] = None  # Link related events
    parent_event_id: Optional[str] = None  # Event that triggered this

    def to_dict(self) -> Dict[str, Any]:
        """Convert event to dictionary for storage/transmission"""
        return {
            "event_id": self.event_id,
            "event_type": self.event_type.value if self.event_type else None,
            "timestamp": self.timestamp.isoformat(),
            "component": self.component,
            "data": self.data,
            "source": self.source,
            "correlation_id": self.correlation_id,
            "parent_event_id": self.parent_event_id,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Event":
        """Create event from dictionary"""
        return cls(
            event_id=data.get("event_id", str(uuid.uuid4())),
            event_type=EventType(data["event_type"]) if data.get("event_type") else None,
            timestamp=datetime.fromisoformat(data["timestamp"]) if data.get("timestamp") else datetime.now(),
            component=data.get("component", ""),
            data=data.get("data", {}),
            source=data.get("source", ""),
            correlation_id=data.get("correlation_id"),
            parent_event_id=data.get("parent_event_id"),
        )

    def __repr__(self) -> str:
        return f"Event({self.event_type.value if self.event_type else 'UNKNOWN'}, component={self.component}, source={self.source})"


# Convenience functions for creating common events

def create_health_event(
    component: str,
    status: str,  # "healthy", "degraded", "failed"
    source: str,
    **kwargs
) -> Event:
    """Create a component health event"""
    event_type_map = {
        "healthy": EventType.COMPONENT_HEALTHY,
        "degraded": EventType.COMPONENT_DEGRADED,
        "failed": EventType.COMPONENT_FAILED,
        "recovered": EventType.COMPONENT_RECOVERED,
    }

    return Event(
        event_type=event_type_map[status],
        component=component,
        source=source,
        data=kwargs
    )


def create_alert_event(
    alert_type: str,
    component: str,
    severity: str,
    message: str,
    source: str = "alert_manager",
    **kwargs
) -> Event:
    """Create an alert event"""
    return Event(
        event_type=EventType.ALERT_CREATED,
        component=component,
        source=source,
        data={
            "alert_type": alert_type,
            "severity": severity,
            "message": message,
            **kwargs
        }
    )


def create_recovery_event(
    component: str,
    status: str,  # "started", "succeeded", "failed", "retrying"
    strategy: str,
    source: str = "recovery_orchestrator",
    **kwargs
) -> Event:
    """Create a recovery event"""
    event_type_map = {
        "started": EventType.RECOVERY_STARTED,
        "succeeded": EventType.RECOVERY_SUCCEEDED,
        "failed": EventType.RECOVERY_FAILED,
        "retrying": EventType.RECOVERY_RETRYING,
    }

    return Event(
        event_type=event_type_map[status],
        component=component,
        source=source,
        data={
            "strategy": strategy,
            **kwargs
        }
    )


def create_pipeline_event(
    pipeline: str,
    stage: str,
    status: str,  # "started", "complete", "failed"
    source: str,
    **kwargs
) -> Event:
    """Create a pipeline stage event"""
    event_type_map = {
        "started": EventType.PIPELINE_STAGE_STARTED,
        "complete": EventType.PIPELINE_STAGE_COMPLETE,
        "failed": EventType.PIPELINE_STAGE_FAILED,
    }

    return Event(
        event_type=event_type_map[status],
        component=pipeline,
        source=source,
        data={
            "pipeline": pipeline,
            "stage": stage,
            **kwargs
        }
    )
