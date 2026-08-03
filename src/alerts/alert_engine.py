#!/usr/bin/env python3
"""
Alert Engine for PKA Chief of Staff

Proactive alerting system that detects patterns requiring attention.
All processing done locally - no cloud dependencies.

Alert Types:
- frustration_escalation: Same person expressing frustration multiple times
- unanswered_question: Questions without response past threshold
- blocked_ticket: Tickets blocked too long
- sprint_risk: Velocity trending below target
- review_bottleneck: PRs waiting too long
- meeting_overload: Too many meetings
"""

import subprocess
from datetime import datetime, timedelta
from typing import List, Dict, Optional
from dataclasses import dataclass, asdict


@dataclass
class Alert:
    """Represents an alert requiring attention"""
    alert_type: str
    title: str
    content: str
    severity: int  # 1-5
    person: Optional[str] = None
    source_insights: List[int] = None
    created: datetime = None

    def __post_init__(self):
        if self.created is None:
            self.created = datetime.now()
        if self.source_insights is None:
            self.source_insights = []

    def to_dict(self) -> dict:
        result = asdict(self)
        result['created'] = self.created.isoformat()
        return result


class AlertEngine:
    """
    Proactive alert engine that monitors for patterns needing attention.
    All processing is local - no cloud dependencies.
    """

    # Default thresholds
    DEFAULT_THRESHOLDS = {
        "frustration_count": 2,  # Number of frustrations from same person to trigger
        "frustration_window_hours": 48,  # Time window for frustration counting
        "unanswered_question_hours": 24,  # Hours before question is considered unanswered
        "blocked_ticket_days": 2,  # Days before blocked ticket alert
        "pr_review_hours": 48,  # Hours waiting for PR review
        "meeting_hours_per_day": 6,  # Max meeting hours before alert
    }

    def __init__(self, db=None, thresholds: Dict = None):
        """
        Initialize alert engine.

        Args:
            db: InsightsDB instance (or None to use default)
            thresholds: Custom threshold overrides
        """
        if db is None:
            from ..storage.insights_db import get_db
            db = get_db()

        self.db = db
        self.thresholds = {**self.DEFAULT_THRESHOLDS, **(thresholds or {})}

    def check_all(self) -> List[Alert]:
        """
        Run all alert checks and return new alerts.

        Returns:
            List of new Alert objects
        """
        alerts = []

        # Check each alert type
        alerts.extend(self.check_frustration_escalation())
        alerts.extend(self.check_unanswered_questions())
        # Future: Add more checks as integrations are added
        # alerts.extend(self.check_blocked_tickets())
        # alerts.extend(self.check_pr_bottlenecks())

        # Store alerts in database
        for alert in alerts:
            self.db.add_alert(
                alert_type=alert.alert_type,
                title=alert.title,
                severity=alert.severity,
                person=alert.person,
                content=alert.content,
                source_insights=alert.source_insights
            )

        return alerts

    def check_frustration_escalation(self) -> List[Alert]:
        """
        Check for people expressing repeated frustrations.

        Returns:
            List of frustration escalation alerts
        """
        alerts = []
        threshold = self.thresholds["frustration_count"]
        window_hours = self.thresholds["frustration_window_hours"]

        # Get recent frustration/disappointment insights
        frustrations = self.db.get_insights_by_category("frustration", days=window_hours // 24 + 1)
        frustrations.extend(self.db.get_insights_by_category("disappointment", days=window_hours // 24 + 1))

        # Filter to time window
        cutoff = datetime.now() - timedelta(hours=window_hours)
        recent = [f for f in frustrations
                 if datetime.fromisoformat(f['timestamp']) > cutoff]

        # Group by person
        by_person = {}
        for f in recent:
            person = f['person']
            if person not in by_person:
                by_person[person] = []
            by_person[person].append(f)

        # Check for escalation
        for person, items in by_person.items():
            if len(items) >= threshold:
                # Check if we already have an active alert for this person
                existing = self._has_active_alert("frustration_escalation", person)
                if existing:
                    continue

                # Create alert
                content = f"{person} has expressed frustration {len(items)} times in the last {window_hours} hours:\n"
                for item in items[-3:]:  # Show last 3
                    content += f"  - {item['content'][:100]}...\n"

                alerts.append(Alert(
                    alert_type="frustration_escalation",
                    title=f"Frustration escalation: {person}",
                    content=content,
                    severity=4 if len(items) >= threshold * 2 else 3,
                    person=person,
                    source_insights=[i['id'] for i in items]
                ))

        return alerts

    def check_unanswered_questions(self) -> List[Alert]:
        """
        Check for questions that haven't been answered.

        Returns:
            List of unanswered question alerts
        """
        alerts = []
        threshold_hours = self.thresholds["unanswered_question_hours"]

        # Get unanswered questions past threshold
        questions = self.db.get_unanswered_questions(threshold_hours)

        # Group by person
        by_person = {}
        for q in questions:
            person = q['person']
            if person not in by_person:
                by_person[person] = []
            by_person[person].append(q)

        # Create alerts for each person with unanswered questions
        for person, items in by_person.items():
            # Check if alert already exists
            if self._has_active_alert("unanswered_question", person):
                continue

            content = f"{person} has {len(items)} unanswered question(s):\n"
            for item in items[:3]:
                hours_ago = (datetime.now() - datetime.fromisoformat(item['timestamp'])).total_seconds() / 3600
                content += f"  - [{hours_ago:.0f}h ago] {item['content'][:80]}...\n"

            # Severity based on how old and how many
            max_hours = max((datetime.now() - datetime.fromisoformat(q['timestamp'])).total_seconds() / 3600
                           for q in items)
            severity = 2
            if max_hours > 48 or len(items) > 3:
                severity = 3
            if max_hours > 72 or len(items) > 5:
                severity = 4

            alerts.append(Alert(
                alert_type="unanswered_question",
                title=f"Unanswered questions from {person}",
                content=content,
                severity=severity,
                person=person,
                source_insights=[i['id'] for i in items]
            ))

        return alerts

    def check_blocked_tickets(self, jira_client=None) -> List[Alert]:
        """
        Check for tickets blocked too long.
        Requires Jira client integration.

        Args:
            jira_client: JiraClient instance

        Returns:
            List of blocked ticket alerts
        """
        if jira_client is None:
            return []

        alerts = []
        threshold_days = self.thresholds["blocked_ticket_days"]

        try:
            blocked = jira_client.get_blocked_tickets()

            for ticket in blocked:
                # Calculate days blocked (rough estimate from updated time)
                updated = datetime.fromisoformat(ticket.updated.replace('Z', '+00:00'))
                days_blocked = (datetime.now(updated.tzinfo) - updated).days

                if days_blocked >= threshold_days:
                    if self._has_active_alert("blocked_ticket", ticket.key):
                        continue

                    severity = 3
                    if days_blocked > threshold_days * 2:
                        severity = 4
                    if days_blocked > threshold_days * 3:
                        severity = 5

                    alerts.append(Alert(
                        alert_type="blocked_ticket",
                        title=f"Blocked ticket: {ticket.key}",
                        content=f"{ticket.key}: {ticket.summary}\n"
                                f"Assignee: {ticket.assignee}\n"
                                f"Blocked for ~{days_blocked} days",
                        severity=severity,
                        person=ticket.assignee
                    ))

        except Exception as e:
            print(f"[AlertEngine] Failed to check blocked tickets: {e}")

        return alerts

    def check_high_urgency_items(self) -> List[Alert]:
        """
        Check for high urgency items that need attention.

        Returns:
            List of high urgency alerts
        """
        alerts = []

        # Get all open concerns with high urgency
        concerns = self.db.get_open_concerns(limit=100)
        high_urgency = [c for c in concerns if c['urgency'] >= 4]

        for item in high_urgency:
            # Only alert once per item
            if self._has_active_alert("high_urgency", str(item['id'])):
                continue

            alerts.append(Alert(
                alert_type="high_urgency",
                title=f"High urgency: {item['person']}",
                content=f"{item['category']}: {item['content'][:200]}",
                severity=item['urgency'],
                person=item['person'],
                source_insights=[item['id']]
            ))

        return alerts

    def _has_active_alert(self, alert_type: str, identifier: str) -> bool:
        """Check if there's already an active alert of this type"""
        active = self.db.get_active_alerts()
        for alert in active:
            if (alert['alert_type'] == alert_type and
                (alert['person'] == identifier or identifier in (alert['title'] or ''))):
                return True
        return False

    def get_priority_actions(self, limit: int = 10) -> List[Dict]:
        """
        Get prioritized list of actions to take.

        Returns:
            List of action items sorted by priority
        """
        actions = []

        # Get active alerts
        alerts = self.db.get_active_alerts()
        for alert in alerts[:limit]:
            actions.append({
                "type": "alert",
                "priority": alert['severity'],
                "title": alert['title'],
                "content": alert['content'],
                "person": alert['person'],
                "alert_id": alert['id']
            })

        # Get pending followups
        followups = self.db.get_pending_followups()
        for followup in followups[:limit]:
            priority = followup['priority'] + (2 if followup.get('is_overdue') else 0)
            actions.append({
                "type": "followup",
                "priority": min(5, priority),
                "title": f"Follow up with {followup['person']}",
                "content": followup['topic'],
                "person": followup['person'],
                "followup_id": followup['id'],
                "overdue": followup.get('is_overdue', False)
            })

        # Sort by priority descending
        actions.sort(key=lambda x: x['priority'], reverse=True)
        return actions[:limit]

    def send_notification(self, alert: Alert, notify_system: bool = True):
        """
        Send a notification for an alert.

        Args:
            alert: The alert to notify about
            notify_system: Whether to send macOS notification
        """
        if notify_system:
            self._send_macos_notification(alert.title, alert.content[:100])

    def _send_macos_notification(self, title: str, message: str):
        """Send macOS notification via osascript"""
        try:
            script = f'''display notification "{message}" with title "PKA Alert" subtitle "{title}"'''
            subprocess.run(
                ["osascript", "-e", script],
                capture_output=True,
                timeout=5
            )
        except Exception as e:
            print(f"[AlertEngine] Failed to send notification: {e}")


# Convenience function
def check_alerts() -> List[Alert]:
    """Quick function to check all alerts"""
    engine = AlertEngine()
    return engine.check_all()


if __name__ == "__main__":
    # Test the alert engine
    engine = AlertEngine()

    print("Checking for alerts...\n")
    alerts = engine.check_all()

    if alerts:
        print(f"Found {len(alerts)} new alerts:\n")
        for alert in alerts:
            print(f"[{alert.severity}/5] {alert.alert_type}: {alert.title}")
            print(f"   {alert.content[:100]}...")
            print()
    else:
        print("No new alerts")

    print("\nPriority actions:")
    actions = engine.get_priority_actions()
    for action in actions:
        print(f"  [{action['priority']}/5] {action['title']}")
