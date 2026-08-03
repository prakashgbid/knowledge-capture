#!/usr/bin/env python3
"""
Teams Calendar Scraper for PKA Chief of Staff

READ-ONLY calendar extraction via Chrome DevTools Protocol.
Scrapes meeting information from Teams PWA - NO meeting creation.

Features:
- Today's meetings
- Upcoming week's meetings
- Meeting attendees and duration
"""

import asyncio
from datetime import datetime, timedelta
from typing import List, Dict, Optional
from dataclasses import dataclass, asdict

from playwright.async_api import async_playwright, Browser, Page, BrowserContext


@dataclass
class Meeting:
    """A calendar meeting"""
    title: str
    start_time: datetime
    end_time: datetime
    attendees: List[str]
    location: str = ""
    is_recurring: bool = False
    meeting_id: str = ""

    def duration_minutes(self) -> int:
        return int((self.end_time - self.start_time).total_seconds() / 60)

    def to_dict(self) -> dict:
        result = asdict(self)
        result['start_time'] = self.start_time.isoformat()
        result['end_time'] = self.end_time.isoformat()
        result['duration_minutes'] = self.duration_minutes()
        return result


class TeamsCalendarScraper:
    """
    READ-ONLY Teams calendar scraper via CDP.

    IMPORTANT: This scraper only reads calendar data.
    No meetings are created, updated, or deleted.
    All modifications must be done manually by the user.
    """

    def __init__(self, cdp_port: int = 9222):
        """
        Initialize calendar scraper.

        Args:
            cdp_port: Chrome DevTools Protocol port (default: 9222 for Workspace)
        """
        self.cdp_port = cdp_port
        self.browser: Optional[Browser] = None
        self.context: Optional[BrowserContext] = None
        self.playwright = None

    async def connect(self) -> bool:
        """Connect to Chrome via CDP"""
        try:
            cdp_url = f"http://localhost:{self.cdp_port}"
            self.playwright = await async_playwright().start()
            self.browser = await self.playwright.chromium.connect_over_cdp(cdp_url)

            contexts = self.browser.contexts
            if contexts:
                self.context = contexts[0]
                print(f"[CalendarScraper] Connected to Chrome on port {self.cdp_port}")
                return True
            return False
        except Exception as e:
            print(f"[CalendarScraper] Connection failed: {e}")
            return False

    async def disconnect(self):
        """Disconnect from Chrome"""
        if self.browser:
            await self.browser.close()
        if self.playwright:
            await self.playwright.stop()

    async def _find_teams_page(self) -> Optional[Page]:
        """Find the Teams page"""
        if not self.context:
            return None

        for page in self.context.pages:
            if "teams.microsoft.com" in page.url:
                return page
        return None

    async def _navigate_to_calendar(self, page: Page) -> bool:
        """Navigate to calendar view if not already there"""
        try:
            # Check if already on calendar
            current_url = page.url
            if "/calendar" in current_url:
                return True

            # Try to find and click calendar nav item
            clicked = await page.evaluate('''
            () => {
                // Find calendar button in left nav
                const calBtn = document.querySelector('[data-tid="calendar-tab"], [aria-label*="Calendar"]');
                if (calBtn) {
                    calBtn.click();
                    return true;
                }
                return false;
            }
            ''')

            if clicked:
                await asyncio.sleep(2)  # Wait for calendar to load
                return True

            return False
        except Exception as e:
            print(f"[CalendarScraper] Navigation error: {e}")
            return False

    async def get_today_meetings(self) -> List[Meeting]:
        """
        Get today's meetings.

        Returns:
            List of Meeting objects for today
        """
        page = await self._find_teams_page()
        if not page:
            print("[CalendarScraper] No Teams page found")
            return []

        # Navigate to calendar
        await self._navigate_to_calendar(page)

        # Extract meetings from calendar view
        raw_meetings = await page.evaluate('''
        () => {
            const meetings = [];
            const today = new Date().toDateString();

            // Find meeting elements
            const meetingElements = document.querySelectorAll(
                '[data-tid*="calendar-event"], ' +
                '[class*="calendar-event"], ' +
                '[role="button"][aria-label*="meeting"], ' +
                '[class*="event-item"]'
            );

            for (const el of meetingElements) {
                try {
                    // Get title
                    const titleEl = el.querySelector('[class*="title"], [class*="subject"]');
                    const title = titleEl?.innerText?.trim() || el.getAttribute('aria-label') || '';

                    if (!title || title.length < 2) continue;

                    // Get time from aria-label or data attributes
                    const ariaLabel = el.getAttribute('aria-label') || '';
                    const timeMatch = ariaLabel.match(/(\\d{1,2}:\\d{2})\\s*(AM|PM)?/gi);

                    // Get attendees if visible
                    const attendeeEls = el.querySelectorAll('[class*="attendee"], [class*="participant"]');
                    const attendees = [];
                    for (const att of attendeeEls) {
                        const name = att.innerText?.trim();
                        if (name) attendees.push(name);
                    }

                    meetings.push({
                        title: title.substring(0, 200),
                        time_str: timeMatch ? timeMatch.join(' - ') : '',
                        attendees: attendees,
                        raw_label: ariaLabel.substring(0, 300)
                    });
                } catch (e) {
                    console.error('Error parsing meeting:', e);
                }
            }

            return meetings;
        }
        ''')

        # Parse into Meeting objects
        meetings = []
        today = datetime.now().date()

        for raw in raw_meetings:
            try:
                # Parse time if available
                start_time = datetime.combine(today, datetime.min.time())
                end_time = start_time + timedelta(hours=1)

                # Try to extract time from raw label
                time_str = raw.get('time_str', '')
                if time_str:
                    # Simple time parsing
                    times = time_str.split(' - ')
                    if times:
                        try:
                            start_time = datetime.strptime(
                                f"{today} {times[0]}", "%Y-%m-%d %I:%M %p"
                            )
                            if len(times) > 1:
                                end_time = datetime.strptime(
                                    f"{today} {times[1]}", "%Y-%m-%d %I:%M %p"
                                )
                        except ValueError:
                            pass

                meetings.append(Meeting(
                    title=raw.get('title', 'Unknown Meeting'),
                    start_time=start_time,
                    end_time=end_time,
                    attendees=raw.get('attendees', []),
                    meeting_id=f"{today}:{raw.get('title', '')[:20]}"
                ))
            except Exception as e:
                print(f"[CalendarScraper] Error parsing meeting: {e}")

        return meetings

    async def get_week_meetings(self) -> List[Meeting]:
        """
        Get meetings for the current week.

        Returns:
            List of Meeting objects for the week
        """
        # For now, return today's meetings
        # Full implementation would navigate through week view
        return await self.get_today_meetings()

    async def get_meeting_count_per_day(self, days: int = 7) -> Dict[str, int]:
        """
        Get meeting count per day for analysis.

        Args:
            days: Number of days to analyze

        Returns:
            Dict mapping date strings to meeting counts
        """
        meetings = await self.get_today_meetings()
        counts = {}

        for meeting in meetings:
            date_str = meeting.start_time.strftime("%Y-%m-%d")
            counts[date_str] = counts.get(date_str, 0) + 1

        return counts

    def calculate_meeting_load(self, meetings: List[Meeting]) -> Dict:
        """
        Calculate meeting load statistics.

        Args:
            meetings: List of meetings to analyze

        Returns:
            Dict with meeting load statistics
        """
        if not meetings:
            return {
                "total_meetings": 0,
                "total_hours": 0,
                "avg_duration_minutes": 0,
                "busiest_hour": None
            }

        total_minutes = sum(m.duration_minutes() for m in meetings)
        hour_counts = {}

        for meeting in meetings:
            hour = meeting.start_time.hour
            hour_counts[hour] = hour_counts.get(hour, 0) + 1

        busiest_hour = max(hour_counts.items(), key=lambda x: x[1])[0] if hour_counts else None

        return {
            "total_meetings": len(meetings),
            "total_hours": total_minutes / 60,
            "avg_duration_minutes": total_minutes / len(meetings),
            "busiest_hour": busiest_hour
        }


async def get_today_calendar(cdp_port: int = 9222) -> List[Meeting]:
    """
    Quick function to get today's calendar.

    Args:
        cdp_port: Chrome DevTools Protocol port

    Returns:
        List of Meeting objects
    """
    scraper = TeamsCalendarScraper(cdp_port=cdp_port)

    if not await scraper.connect():
        return []

    try:
        meetings = await scraper.get_today_meetings()
        return meetings
    finally:
        await scraper.disconnect()


async def main():
    """Test the calendar scraper"""
    import argparse

    parser = argparse.ArgumentParser(description="Teams Calendar Scraper (READ-ONLY)")
    parser.add_argument("--port", type=int, default=9222, help="CDP port")

    args = parser.parse_args()

    print("=" * 60)
    print("Teams Calendar Scraper (READ-ONLY)")
    print("=" * 60)

    scraper = TeamsCalendarScraper(cdp_port=args.port)

    if not await scraper.connect():
        print("Failed to connect to Teams")
        return

    try:
        meetings = await scraper.get_today_meetings()

        print(f"\nFound {len(meetings)} meetings today:\n")

        for meeting in meetings:
            print(f"  {meeting.start_time.strftime('%H:%M')} - {meeting.title}")
            if meeting.attendees:
                print(f"    Attendees: {', '.join(meeting.attendees[:3])}")
            print()

        # Show meeting load
        load = scraper.calculate_meeting_load(meetings)
        print(f"Meeting load: {load['total_hours']:.1f} hours in {load['total_meetings']} meetings")

    finally:
        await scraper.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
