#!/usr/bin/env python3
"""Sprint windows for the Sprint Metrics dashboard.

Jira sprint membership is NOT captured today (no sprint field/label, collector
doesn't fetch it), so the default provider approximates sprints as fixed 2-week
windows derived from issue dates. The interface is a clean seam: a real
AgileApiSprintProvider can be dropped in later (needs Atlassian token rotation +
board id) WITHOUT changing sprint_metrics.py or the dashboard."""
import os
from datetime import datetime, timedelta

SPRINT_DAYS = 14


def _anchor(now=None):
    now = now or datetime.now()
    # align bucket boundaries to a Monday so windows are stable week-over-week
    monday = now - timedelta(days=now.weekday())
    return monday.replace(hour=0, minute=0, second=0, microsecond=0)


class DateBucketSprintProvider:
    """2-week buckets ending at the current week-aligned anchor."""

    method = "date-bucket (2-week, approximation — real Jira sprints not captured)"

    def get_sprints(self, n=8, now=None):
        now = now or datetime.now()
        end = _anchor(now) + timedelta(days=SPRINT_DAYS)  # current window's end (future-ish)
        sprints = []
        for i in range(n):
            s_end = end - timedelta(days=SPRINT_DAYS * i)
            s_start = s_end - timedelta(days=SPRINT_DAYS)
            idx = n - i
            sprints.append({
                "name": f"S{idx} · {s_start:%b %-d}–{(s_end - timedelta(days=1)):%b %-d}",
                "start": s_start.isoformat(), "end": s_end.isoformat(),
                "is_current": s_start <= now < s_end,
            })
        sprints.reverse()  # oldest first
        return sprints


def get_provider():
    """Swap point for a future AgileApiSprintProvider."""
    return DateBucketSprintProvider()


if __name__ == "__main__":
    for s in get_provider().get_sprints():
        print(s["name"], s["start"][:10], "->", s["end"][:10], "CURRENT" if s["is_current"] else "")
