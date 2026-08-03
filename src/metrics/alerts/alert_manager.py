"""
Alert Manager - Event-Driven Alert Creation and Management

Subscribes to health events from the event bus.
Automatically creates, aggregates, and stores alerts.
NO manual intervention required - fully autonomous.
"""

import asyncio
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from typing import Dict, List, Optional
import yaml

from src.monitoring.events.event_bus import get_event_bus
from src.monitoring.events.event_types import Event, EventType

logger = logging.getLogger(__name__)


class AlertSeverity(Enum):
    """Alert severity levels"""
    INFO = 1        # Auto-recovery succeeded
    WARNING = 2     # Degraded but functioning
    ERROR = 3       # Component failed, recovery attempted
    CRITICAL = 4    # Critical component down
    EMERGENCY = 5   # System-wide failure


@dataclass
class SystemAlert:
    """System alert with full context"""
    alert_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    alert_type: str = ""
    component: str = ""
    severity: AlertSeverity = AlertSeverity.INFO
    title: str = ""
    message: str = ""
    error_trace: Optional[str] = None
    error_count: int = 1
    first_occurrence: datetime = field(default_factory=datetime.now)
    last_occurrence: datetime = field(default_factory=datetime.now)
    recovery_attempted: bool = False
    recovery_strategy: Optional[str] = None
    recovery_success: bool = False
    acknowledged: bool = False
    resolved: bool = False
    resolved_at: Optional[datetime] = None
    metadata: Dict = field(default_factory=dict)

    def to_dict(self) -> Dict:
        """Convert to dictionary for storage"""
        return {
            "alert_id": self.alert_id,
            "alert_type": self.alert_type,
            "component": self.component,
            "severity": self.severity.value,
            "severity_name": self.severity.name,
            "title": self.title,
            "message": self.message,
            "error_trace": self.error_trace,
            "error_count": self.error_count,
            "first_occurrence": self.first_occurrence.isoformat(),
            "last_occurrence": self.last_occurrence.isoformat(),
            "recovery_attempted": self.recovery_attempted,
            "recovery_strategy": self.recovery_strategy,
            "recovery_success": self.recovery_success,
            "acknowledged": self.acknowledged,
            "resolved": self.resolved,
            "resolved_at": self.resolved_at.isoformat() if self.resolved_at else None,
            "metadata": self.metadata
        }


class AlertManager:
    """
    Subscribes to failure events from event bus.
    Automatically creates, aggregates, and stores alerts.
    NO manual intervention required.
    """

    def __init__(self, config_path: str = "config/alert_rules.yaml"):
        self.event_bus = get_event_bus()
        self.config = self._load_config(config_path)

        # Active alerts (alert_id -> SystemAlert)
        self.active_alerts: Dict[str, SystemAlert] = {}

        # Alert aggregation tracking
        self.recent_alerts: Dict[str, List[datetime]] = {}  # component -> timestamps

        # Subscribe to failure events
        self.event_bus.subscribe(EventType.COMPONENT_FAILED, self._handle_failure)
        self.event_bus.subscribe(EventType.COMPONENT_DEGRADED, self._handle_degradation)
        self.event_bus.subscribe(EventType.COMPONENT_RECOVERED, self._handle_recovery)
        self.event_bus.subscribe(EventType.HEARTBEAT_TIMEOUT, self._handle_heartbeat_timeout)

        logger.info("AlertManager initialized and subscribed to events")

    def _load_config(self, config_path: str) -> dict:
        """Load alert rules configuration"""
        try:
            with open(config_path, "r") as f:
                return yaml.safe_load(f)
        except Exception as e:
            logger.error(f"Failed to load alert config: {e}")
            return {}

    async def _handle_failure(self, event: Event) -> None:
        """Handle component failure event"""
        component = event.component
        logger.warning(f"Component failure detected: {component}")

        # Get alert rule for this component
        alert_rule = self._get_alert_rule(component, "failed")

        # Check if we should aggregate
        if self._should_aggregate(component, alert_rule):
            await self._aggregate_alert(component, event)
            return

        # Create new alert
        alert = await self._create_alert(
            component=component,
            alert_type="component_failed",
            severity=self._get_severity(alert_rule, AlertSeverity.ERROR),
            event=event,
            alert_rule=alert_rule
        )

        # Store alert
        self.active_alerts[alert.alert_id] = alert

        # Publish alert created event
        await self.event_bus.publish(Event(
            event_type=EventType.ALERT_CREATED,
            component=component,
            source="alert_manager",
            data=alert.to_dict()
        ))

        logger.info(f"Alert created: {alert.alert_id} for {component}")

    async def _handle_degradation(self, event: Event) -> None:
        """Handle component degradation event"""
        component = event.component
        logger.warning(f"Component degradation detected: {component}")

        alert_rule = self._get_alert_rule(component, "degraded")

        if self._should_aggregate(component, alert_rule):
            await self._aggregate_alert(component, event)
            return

        alert = await self._create_alert(
            component=component,
            alert_type="component_degraded",
            severity=self._get_severity(alert_rule, AlertSeverity.WARNING),
            event=event,
            alert_rule=alert_rule
        )

        self.active_alerts[alert.alert_id] = alert

        await self.event_bus.publish(Event(
            event_type=EventType.ALERT_CREATED,
            component=component,
            source="alert_manager",
            data=alert.to_dict()
        ))

    async def _handle_recovery(self, event: Event) -> None:
        """Handle component recovery event"""
        component = event.component
        logger.info(f"Component recovery detected: {component}")

        # Find and resolve active alerts for this component
        resolved_count = 0
        for alert_id, alert in list(self.active_alerts.items()):
            if alert.component == component and not alert.resolved:
                alert.resolved = True
                alert.resolved_at = datetime.now()
                resolved_count += 1

                # Publish alert resolved event
                await self.event_bus.publish(Event(
                    event_type=EventType.ALERT_RESOLVED,
                    component=component,
                    source="alert_manager",
                    data={
                        "alert_id": alert_id,
                        "component": component,
                        "resolved_at": alert.resolved_at.isoformat()
                    }
                ))

        if resolved_count > 0:
            logger.info(f"Resolved {resolved_count} alerts for {component}")

    async def _handle_heartbeat_timeout(self, event: Event) -> None:
        """Handle heartbeat timeout event"""
        component = event.component
        logger.error(f"Heartbeat timeout detected: {component}")

        alert_rule = self.config.get("alert_rules", {}).get("heartbeat_timeout", {})

        alert = await self._create_alert(
            component=component,
            alert_type="heartbeat_timeout",
            severity=AlertSeverity.ERROR,
            event=event,
            alert_rule=alert_rule
        )

        self.active_alerts[alert.alert_id] = alert

        await self.event_bus.publish(Event(
            event_type=EventType.ALERT_CREATED,
            component=component,
            source="alert_manager",
            data=alert.to_dict()
        ))

    async def _create_alert(
        self,
        component: str,
        alert_type: str,
        severity: AlertSeverity,
        event: Event,
        alert_rule: dict
    ) -> SystemAlert:
        """Create a new alert from event"""

        # Build title and message from templates
        title_template = alert_rule.get("title_template", "{component} issue")
        message_template = alert_rule.get("message_template", "Component has an issue")

        # Format templates
        format_data = {
            "component": component,
            "collector_name": component,
            "service_name": component,
            "database_name": component,
            **event.data
        }

        title = title_template.format(**format_data)
        message = message_template.format(**format_data)

        alert = SystemAlert(
            alert_type=alert_type,
            component=component,
            severity=severity,
            title=title,
            message=message,
            error_trace=event.data.get("error_message"),
            metadata=event.data
        )

        return alert

    def _get_alert_rule(self, component: str, status: str) -> dict:
        """Get alert rule for component and status"""
        alert_rules = self.config.get("alert_rules", {})

        # Try component-specific rule
        if component in alert_rules:
            return alert_rules[component]

        # Try generic rules
        generic_rules = {
            "failed": "collector_failed",
            "degraded": "database_degraded",
        }

        rule_name = generic_rules.get(status, "component_failed")
        return alert_rules.get(rule_name, {})

    def _get_severity(self, alert_rule: dict, default: AlertSeverity) -> AlertSeverity:
        """Get severity from alert rule"""
        severity_name = alert_rule.get("severity", default.name.lower())
        severity_map = {
            "info": AlertSeverity.INFO,
            "warning": AlertSeverity.WARNING,
            "error": AlertSeverity.ERROR,
            "critical": AlertSeverity.CRITICAL,
            "emergency": AlertSeverity.EMERGENCY
        }
        return severity_map.get(severity_name, default)

    def _should_aggregate(self, component: str, alert_rule: dict) -> bool:
        """Check if alert should be aggregated with existing alert"""
        aggregate_window = alert_rule.get("aggregate_window", 60)  # seconds

        if component not in self.recent_alerts:
            self.recent_alerts[component] = []
            return False

        # Clean old timestamps
        cutoff = datetime.now() - timedelta(seconds=aggregate_window)
        self.recent_alerts[component] = [
            ts for ts in self.recent_alerts[component]
            if ts > cutoff
        ]

        # If we have recent alerts, aggregate
        return len(self.recent_alerts[component]) > 0

    async def _aggregate_alert(self, component: str, event: Event) -> None:
        """Aggregate with existing alert"""
        # Find existing alert for component
        for alert in self.active_alerts.values():
            if alert.component == component and not alert.resolved:
                # Update existing alert
                alert.error_count += 1
                alert.last_occurrence = datetime.now()
                alert.metadata.update(event.data)

                # Publish alert updated event
                await self.event_bus.publish(Event(
                    event_type=EventType.ALERT_UPDATED,
                    component=component,
                    source="alert_manager",
                    data={
                        "alert_id": alert.alert_id,
                        "error_count": alert.error_count
                    }
                ))

                logger.debug(f"Aggregated alert for {component} (count={alert.error_count})")
                return

        # No existing alert found - shouldn't happen, but create one
        logger.warning(f"No existing alert found for aggregation: {component}")

    def get_active_alerts(self, severity_min: Optional[AlertSeverity] = None) -> List[SystemAlert]:
        """Get all active (unresolved) alerts"""
        alerts = [
            alert for alert in self.active_alerts.values()
            if not alert.resolved
        ]

        if severity_min:
            alerts = [a for a in alerts if a.severity.value >= severity_min.value]

        return sorted(alerts, key=lambda a: (a.severity.value, a.first_occurrence), reverse=True)

    def get_alert_counts(self) -> Dict[str, int]:
        """Get count of alerts by severity"""
        counts = {severity.name: 0 for severity in AlertSeverity}

        for alert in self.active_alerts.values():
            if not alert.resolved:
                counts[alert.severity.name] += 1

        return counts


# Global alert manager singleton
_alert_manager_instance: Optional[AlertManager] = None


def get_alert_manager() -> AlertManager:
    """Get the global alert manager instance"""
    global _alert_manager_instance

    if _alert_manager_instance is None:
        _alert_manager_instance = AlertManager()

    return _alert_manager_instance


def init_alert_manager(config_path: str = "config/alert_rules.yaml") -> AlertManager:
    """Initialize the global alert manager"""
    global _alert_manager_instance

    _alert_manager_instance = AlertManager(config_path=config_path)
    logger.info("Global alert manager initialized")

    return _alert_manager_instance
