#!/usr/bin/env python3
"""
Active-hours gate for PKA continuous monitoring.

All continuous monitoring — Teams captions, the chat sweep, and future
Outlook / Jira / Confluence / diagrams / Figma pulls — runs ONLY during working
hours so the machine isn't under load overnight. Default window: 08:00–20:00
(8 AM – 8 PM) US Eastern, every day.

Eastern is resolved via the IANA zone 'America/New_York', so it automatically
tracks EST/EDT (daylight saving): "8 AM Eastern" is always 8 AM *local* Eastern,
winter or summer — no manual offset to maintain.

Usage:
    ah = ActiveHours.from_config(config)   # reads config['active_hours']
    if ah.is_active():
        ...do monitoring...

The window is half-open [start, end): active from 08:00:00 up to (but not
including) 20:00:00, i.e. it stops at 8 PM exactly.
"""

from datetime import datetime, timedelta

try:
    from zoneinfo import ZoneInfo
    _HAVE_ZONEINFO = True
except Exception:  # pragma: no cover
    _HAVE_ZONEINFO = False


class ActiveHours:
    def __init__(self, start_hour=8, end_hour=20, timezone="America/New_York",
                 enabled=True, weekdays_only=False):
        self.start_hour = int(start_hour)
        self.end_hour = int(end_hour)
        self.timezone = timezone
        self.enabled = bool(enabled)
        self.weekdays_only = bool(weekdays_only)
        self._tz = None
        if _HAVE_ZONEINFO:
            try:
                self._tz = ZoneInfo(timezone)
            except Exception:
                self._tz = None

    @classmethod
    def from_config(cls, config):
        ah = ((config or {}).get("active_hours") or {})
        return cls(
            start_hour=ah.get("start_hour", 8),
            end_hour=ah.get("end_hour", 20),
            timezone=ah.get("timezone", "America/New_York"),
            enabled=ah.get("enabled", True),
            weekdays_only=ah.get("weekdays_only", False),
        )

    # -- time source --------------------------------------------------------
    def now_eastern(self) -> datetime:
        """Current time in the configured zone (real tz if available, else a
        DST-aware US-Eastern fallback computed from UTC)."""
        if self._tz is not None:
            return datetime.now(self._tz)
        utc = datetime.utcnow()
        return utc - timedelta(hours=(4 if self._is_us_dst(utc) else 5))

    @staticmethod
    def _is_us_dst(utc_dt: datetime) -> bool:
        """US DST (approx): 2nd Sunday of March 07:00 UTC → 1st Sunday of Nov
        06:00 UTC. Only used if zoneinfo/tzdata is unavailable."""
        year = utc_dt.year

        def nth_sunday(month, n):
            d = datetime(year, month, 1)
            # weekday(): Mon=0..Sun=6
            first_sunday = 1 + ((6 - d.weekday()) % 7)
            return first_sunday + (n - 1) * 7

        dst_start = datetime(year, 3, nth_sunday(3, 2), 7)   # 07:00 UTC
        dst_end = datetime(year, 11, nth_sunday(11, 1), 6)   # 06:00 UTC
        return dst_start <= utc_dt < dst_end

    # -- the gate -----------------------------------------------------------
    def is_active(self, now: datetime = None) -> bool:
        """True if monitoring should run right now."""
        if not self.enabled:
            return True
        now = now or self.now_eastern()
        if self.weekdays_only and now.weekday() >= 5:   # Sat=5, Sun=6
            return False
        return self.start_hour <= now.hour < self.end_hour

    def describe(self) -> dict:
        now = self.now_eastern()
        return {
            "enabled": self.enabled,
            "window": f"{self.start_hour:02d}:00-{self.end_hour:02d}:00",
            "timezone": self.timezone,
            "weekdays_only": self.weekdays_only,
            "now_eastern": now.strftime("%Y-%m-%d %H:%M %Z").strip(),
            "active_now": self.is_active(now),
        }


if __name__ == "__main__":
    import json
    print(json.dumps(ActiveHours().describe(), indent=2))
