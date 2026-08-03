#!/usr/bin/env python3
"""
Jira Client for PKA Chief of Staff

READ-ONLY Jira integration - absolutely no write operations.
Fetches tickets, sprint metrics, and developer productivity data.

All operations are GET requests only - no POST/PUT/DELETE.
"""

import os
import requests
from typing import List, Dict, Optional
from dataclasses import dataclass, asdict
from datetime import datetime


@dataclass
class JiraTicket:
    """Represents a Jira ticket"""
    key: str
    summary: str
    status: str
    assignee: str
    priority: str
    created: str
    updated: str
    story_points: Optional[float] = None
    is_blocked: bool = False
    labels: List[str] = None

    def __post_init__(self):
        if self.labels is None:
            self.labels = []

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class SprintMetrics:
    """Sprint velocity and burndown data"""
    sprint_name: str
    sprint_id: int
    total_issues: int
    completed_issues: int
    total_points: float
    completed_points: float
    completion_rate: float
    start_date: Optional[str] = None
    end_date: Optional[str] = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class DeveloperStats:
    """Developer productivity statistics"""
    username: str
    display_name: str
    total_assigned: int
    completed: int
    in_progress: int
    story_points_completed: float
    days: int

    def to_dict(self) -> dict:
        return asdict(self)


class JiraClient:
    """
    READ-ONLY Jira client.

    IMPORTANT: This client only performs GET requests.
    No tickets are created, updated, or deleted.
    All modifications must be done manually by the user.
    """

    # Story points custom field (may vary by Jira instance)
    STORY_POINTS_FIELD = "customfield_10016"

    def __init__(self, base_url: str = None, email: str = None,
                 token: str = None, project_keys: List[str] = None):
        """
        Initialize Jira client.

        Args:
            base_url: Jira base URL (e.g., https://your-org.example.com)
            email: Jira account email
            token: Jira API token
            project_keys: List of project keys to monitor (e.g., ["CSW"])

        All parameters can be set via environment variables:
        - JIRA_BASE_URL
        - JIRA_EMAIL
        - JIRA_TOKEN
        - JIRA_PROJECTS (comma-separated)
        """
        self.base_url = (base_url or os.getenv("JIRA_BASE_URL",
                        "https://your-org.example.com")).rstrip('/')
        self.email = email or os.getenv("JIRA_EMAIL", "")
        self.token = token or os.getenv("JIRA_TOKEN", "")
        self.project_keys = project_keys or os.getenv("JIRA_PROJECTS", "CSW").split(",")

        # Initialize session with authentication
        self.session = requests.Session()
        if self.email and self.token:
            self.session.auth = (self.email, self.token)
        self.session.headers.update({
            "Accept": "application/json",
            "Content-Type": "application/json"
        })

    def _get(self, endpoint: str, params: dict = None) -> dict:
        """
        Make a GET request to Jira API.

        This is the ONLY HTTP method used - READ-ONLY access.

        Args:
            endpoint: API endpoint (e.g., "search", "issue/KEY-123")
            params: Query parameters

        Returns:
            JSON response as dict
        """
        # Determine if this is a v3 API or agile API endpoint
        if endpoint.startswith("board/") or endpoint.startswith("sprint/"):
            url = f"{self.base_url}/rest/agile/1.0/{endpoint}"
        else:
            url = f"{self.base_url}/rest/api/3/{endpoint}"

        try:
            response = self.session.get(url, params=params, timeout=30)
            response.raise_for_status()
            return response.json()
        except requests.exceptions.RequestException as e:
            print(f"[JiraClient] GET {endpoint} failed: {e}")
            raise

    def get_my_tickets(self, status_exclude: List[str] = None) -> List[JiraTicket]:
        """
        Get tickets assigned to the current user.

        Args:
            status_exclude: List of statuses to exclude (default: ["Done"])

        Returns:
            List of JiraTicket objects
        """
        if status_exclude is None:
            status_exclude = ["Done"]

        status_filter = " AND ".join([f'status != "{s}"' for s in status_exclude])
        jql = f"assignee = currentUser() AND {status_filter} ORDER BY updated DESC"

        result = self._get("search", {"jql": jql, "maxResults": 50})
        return [self._parse_ticket(issue) for issue in result.get("issues", [])]

    def get_project_tickets(self, project_key: str = None,
                           status: str = None, limit: int = 50) -> List[JiraTicket]:
        """
        Get tickets for a project.

        Args:
            project_key: Project key (uses first configured if not specified)
            status: Filter by status (optional)
            limit: Maximum results

        Returns:
            List of JiraTicket objects
        """
        project = project_key or self.project_keys[0]
        jql_parts = [f"project = {project}"]

        if status:
            jql_parts.append(f'status = "{status}"')

        jql = " AND ".join(jql_parts) + " ORDER BY updated DESC"
        result = self._get("search", {"jql": jql, "maxResults": limit})
        return [self._parse_ticket(issue) for issue in result.get("issues", [])]

    def get_blocked_tickets(self) -> List[JiraTicket]:
        """
        Get tickets that are blocked.

        Returns:
            List of blocked JiraTicket objects
        """
        projects = ",".join(self.project_keys)
        jql = f"project IN ({projects}) AND (status = Blocked OR labels = blocked) ORDER BY priority DESC"

        try:
            result = self._get("search", {"jql": jql, "maxResults": 50})
            return [self._parse_ticket(issue, is_blocked=True)
                    for issue in result.get("issues", [])]
        except Exception:
            # Fall back to checking status only
            jql = f"project IN ({projects}) AND status = Blocked ORDER BY priority DESC"
            result = self._get("search", {"jql": jql, "maxResults": 50})
            return [self._parse_ticket(issue, is_blocked=True)
                    for issue in result.get("issues", [])]

    def get_overdue_tickets(self, days_overdue: int = 7) -> List[JiraTicket]:
        """
        Get tickets that are overdue (past due date).

        Args:
            days_overdue: Minimum days overdue

        Returns:
            List of overdue JiraTicket objects
        """
        projects = ",".join(self.project_keys)
        jql = (f"project IN ({projects}) AND duedate < -{days_overdue}d "
               f"AND status NOT IN (Done, Closed) ORDER BY duedate ASC")

        result = self._get("search", {"jql": jql, "maxResults": 50})
        return [self._parse_ticket(issue) for issue in result.get("issues", [])]

    def get_sprint_metrics(self, board_id: int = None) -> Optional[SprintMetrics]:
        """
        Get metrics for the current active sprint.

        Args:
            board_id: Jira board ID (will try to find one if not specified)

        Returns:
            SprintMetrics object or None if no active sprint
        """
        # Find board if not specified
        if board_id is None:
            try:
                boards = self._get("board", {"projectKeyOrId": self.project_keys[0]})
                if boards.get("values"):
                    board_id = boards["values"][0]["id"]
                else:
                    return None
            except Exception:
                return None

        # Get active sprint
        try:
            sprints = self._get(f"board/{board_id}/sprint", {"state": "active"})
            if not sprints.get("values"):
                return None

            sprint = sprints["values"][0]
            sprint_id = sprint["id"]

            # Get sprint issues
            issues = self._get(f"sprint/{sprint_id}/issue", {"maxResults": 200})

            total_points = 0
            completed_points = 0
            completed_issues = 0

            for issue in issues.get("issues", []):
                fields = issue.get("fields", {})
                points = fields.get(self.STORY_POINTS_FIELD, 0) or 0
                total_points += points

                status = fields.get("status", {}).get("name", "")
                if status in ["Done", "Closed"]:
                    completed_points += points
                    completed_issues += 1

            return SprintMetrics(
                sprint_name=sprint.get("name", "Unknown"),
                sprint_id=sprint_id,
                total_issues=len(issues.get("issues", [])),
                completed_issues=completed_issues,
                total_points=total_points,
                completed_points=completed_points,
                completion_rate=completed_points / total_points if total_points > 0 else 0,
                start_date=sprint.get("startDate"),
                end_date=sprint.get("endDate")
            )

        except Exception as e:
            print(f"[JiraClient] Failed to get sprint metrics: {e}")
            return None

    def get_developer_stats(self, username: str, days: int = 30) -> DeveloperStats:
        """
        Get productivity statistics for a developer.

        Args:
            username: Jira username or display name
            days: Number of days to look back

        Returns:
            DeveloperStats object
        """
        # Search for user's tickets
        jql = f"assignee = '{username}' AND updated >= -{days}d"
        result = self._get("search", {"jql": jql, "maxResults": 200})

        issues = result.get("issues", [])
        completed = 0
        in_progress = 0
        points_completed = 0

        for issue in issues:
            fields = issue.get("fields", {})
            status = fields.get("status", {}).get("name", "")
            points = fields.get(self.STORY_POINTS_FIELD, 0) or 0

            if status in ["Done", "Closed"]:
                completed += 1
                points_completed += points
            elif status in ["In Progress", "In Review"]:
                in_progress += 1

        return DeveloperStats(
            username=username,
            display_name=username,  # Would need separate API call for display name
            total_assigned=len(issues),
            completed=completed,
            in_progress=in_progress,
            story_points_completed=points_completed,
            days=days
        )

    def get_ticket(self, key: str) -> Optional[JiraTicket]:
        """
        Get a single ticket by key.

        Args:
            key: Ticket key (e.g., "CSW-1234")

        Returns:
            JiraTicket or None if not found
        """
        try:
            issue = self._get(f"issue/{key}")
            return self._parse_ticket(issue)
        except Exception:
            return None

    def search_tickets(self, query: str, limit: int = 20) -> List[JiraTicket]:
        """
        Search for tickets matching a text query.

        Args:
            query: Search text
            limit: Maximum results

        Returns:
            List of matching JiraTicket objects
        """
        projects = ",".join(self.project_keys)
        jql = f'project IN ({projects}) AND text ~ "{query}" ORDER BY updated DESC'

        result = self._get("search", {"jql": jql, "maxResults": limit})
        return [self._parse_ticket(issue) for issue in result.get("issues", [])]

    def _parse_ticket(self, issue: dict, is_blocked: bool = False) -> JiraTicket:
        """Parse Jira API response into JiraTicket object"""
        fields = issue.get("fields", {})

        # Get assignee name
        assignee = "Unassigned"
        if fields.get("assignee"):
            assignee = fields["assignee"].get("displayName", "Unknown")

        # Get labels
        labels = fields.get("labels", [])

        # Check if blocked via label
        if not is_blocked and "blocked" in [l.lower() for l in labels]:
            is_blocked = True

        return JiraTicket(
            key=issue.get("key", ""),
            summary=fields.get("summary", ""),
            status=fields.get("status", {}).get("name", "Unknown"),
            assignee=assignee,
            priority=fields.get("priority", {}).get("name", "Medium"),
            created=fields.get("created", ""),
            updated=fields.get("updated", ""),
            story_points=fields.get(self.STORY_POINTS_FIELD),
            is_blocked=is_blocked,
            labels=labels
        )


# Convenience function
def get_jira_client() -> JiraClient:
    """Get a configured Jira client instance"""
    return JiraClient()


if __name__ == "__main__":
    # Test the client
    client = JiraClient()

    print("Testing Jira client (READ-ONLY)...\n")

    print("My tickets:")
    try:
        tickets = client.get_my_tickets()
        for ticket in tickets[:5]:
            print(f"  {ticket.key}: {ticket.summary[:50]}... ({ticket.status})")
    except Exception as e:
        print(f"  Error: {e}")

    print("\nBlocked tickets:")
    try:
        blocked = client.get_blocked_tickets()
        if blocked:
            for ticket in blocked[:5]:
                print(f"  {ticket.key}: {ticket.summary[:50]}...")
        else:
            print("  None found")
    except Exception as e:
        print(f"  Error: {e}")

    print("\nSprint metrics:")
    try:
        metrics = client.get_sprint_metrics()
        if metrics:
            print(f"  Sprint: {metrics.sprint_name}")
            print(f"  Completion: {metrics.completion_rate:.0%}")
            print(f"  Points: {metrics.completed_points}/{metrics.total_points}")
        else:
            print("  No active sprint")
    except Exception as e:
        print(f"  Error: {e}")
