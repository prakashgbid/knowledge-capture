#!/usr/bin/env python3
"""
Calendar Collector for PKA
Monitors Outlook/Teams calendar via CDP
"""

import asyncio
import json
from datetime import datetime, timedelta
from typing import List, Optional, Dict
from playwright.async_api import async_playwright, Page

from collectors.base_collector import BaseDataCollector, CollectedItem


class CalendarCollector(BaseDataCollector):
    """
    Collect calendar events via CDP.

    Monitors:
    - Upcoming meetings (next 24-48 hours)
    - Meeting attendees
    - Meeting notes/agenda
    - Location/virtual meeting links
    """

    def __init__(
        self,
        cdp_port: int = 9222,
        poll_interval: float = 60.0,
        lookahead_hours: int = 48
    ):
        super().__init__(
            name="calendar",
            poll_interval=poll_interval
        )
        self.cdp_port = cdp_port
        self.playwright = None
        self.browser = None
        self.page: Optional[Page] = None
        self.lookahead_hours = lookahead_hours

    async def connect(self) -> bool:
        """Connect to Outlook/Teams calendar via CDP"""
        try:
            print(f"[{self.name}] Connecting to Chrome on port {self.cdp_port}...")

            self.playwright = await async_playwright().start()
            self.browser = await self.playwright.chromium.connect_over_cdp(
                f"http://127.0.0.1:{self.cdp_port}"
            )

            # Get default context
            contexts = self.browser.contexts
            if not contexts:
                print(f"[{self.name}] No browser contexts found")
                return False

            context = contexts[0]

            # Find Outlook or Teams page
            for page in context.pages:
                url = page.url.lower()
                if "outlook.office.com" in url or "teams.microsoft.com" in url:
                    self.page = page
                    print(f"[{self.name}] Connected to calendar: {page.url[:50]}")
                    return True

            print(f"[{self.name}] No Outlook/Teams page found")
            return False

        except Exception as e:
            print(f"[{self.name}] Connection error: {e}")
            return False

    async def disconnect(self):
        """Disconnect from CDP"""
        try:
            if self.browser:
                await self.browser.close()
            if self.playwright:
                await self.playwright.stop()
        except Exception as e:
            print(f"[{self.name}] Disconnect error: {e}")

    async def collect(self) -> List[CollectedItem]:
        """Collect upcoming calendar events"""
        if not self.page:
            return []

        try:
            # Navigate to calendar if not already there
            await self._ensure_calendar_view()

            # Extract events from DOM
            events = await self._extract_events()
            items = []

            for event in events:
                # Generate hash for deduplication
                content_hash = self._compute_hash(
                    f"{event['title']}:{event.get('start_time', '')}:{event.get('organizer', '')}"
                )

                item = CollectedItem(
                    source="calendar",
                    source_id=event.get("event_id", content_hash),
                    content_hash=content_hash,
                    timestamp=self._parse_timestamp(event.get("start_time")),
                    data=event
                )
                items.append(item)

            return items

        except Exception as e:
            print(f"[{self.name}] Collection error: {e}")
            return []

    async def _ensure_calendar_view(self):
        """Navigate to calendar if not already there"""
        try:
            url = self.page.url.lower()

            # If on Teams, navigate to calendar
            if "teams.microsoft.com" in url and "calendar" not in url:
                # Click calendar icon if visible
                await self.page.evaluate("""
                    () => {
                        const calBtn = document.querySelector('[data-tid="app-bar-calendar"]')
                            || document.querySelector('[aria-label*="Calendar"]');
                        if (calBtn) calBtn.click();
                    }
                """)
                await asyncio.sleep(2)

            # If on Outlook, navigate to calendar
            elif "outlook.office.com" in url and "calendar" not in url:
                await self.page.evaluate("""
                    () => {
                        const calBtn = document.querySelector('[aria-label*="Calendar"]')
                            || document.querySelector('[href*="calendar"]');
                        if (calBtn) calBtn.click();
                    }
                """)
                await asyncio.sleep(2)

        except Exception as e:
            print(f"[{self.name}] Error ensuring calendar view: {e}")

    async def _extract_events(self) -> List[dict]:
        """Extract calendar events from DOM"""
        script = f"""
        () => {{
            const events = [];
            const now = new Date();
            const futureLimit = new Date(now.getTime() + ({self.lookahead_hours} * 60 * 60 * 1000));

            // Teams/Outlook calendar event selectors
            const eventElements = document.querySelectorAll([
                '[data-event-id]',
                '[class*="calendarEvent"]',
                '[class*="CalendarEvent"]',
                '[role="button"][class*="event"]'
            ].join(','));

            const seen = new Set();

            for (const elem of eventElements) {{
                try {{
                    // Get event ID
                    const eventId = elem.getAttribute('data-event-id')
                        || elem.getAttribute('id')
                        || `event_${{Date.now()}}_${{Math.random()}}`;

                    // Skip duplicates
                    if (seen.has(eventId)) continue;
                    seen.add(eventId);

                    // Extract title
                    const titleElem = elem.querySelector('[class*="subject"]')
                        || elem.querySelector('[class*="title"]')
                        || elem;
                    const title = titleElem?.innerText?.trim()
                        || titleElem?.getAttribute('aria-label')
                        || '(No title)';

                    // Extract time
                    const timeElem = elem.querySelector('time')
                        || elem.querySelector('[class*="time"]')
                        || elem.querySelector('[class*="date"]');
                    const startTime = timeElem?.getAttribute('datetime')
                        || timeElem?.innerText
                        || '';

                    // Extract organizer
                    const organizerElem = elem.querySelector('[class*="organizer"]')
                        || elem.querySelector('[data-organizer]');
                    const organizer = organizerElem?.innerText?.trim() || '';

                    // Extract location
                    const locationElem = elem.querySelector('[class*="location"]')
                        || elem.querySelector('[aria-label*="location"]');
                    const location = locationElem?.innerText?.trim() || '';

                    // Check if Teams meeting
                    const isTeamsMeeting = elem.querySelector('[class*="teams"]')
                        || elem.querySelector('[aria-label*="Teams"]')
                        || title.toLowerCase().includes('teams meeting');

                    // Extract attendees count (if visible)
                    const attendeesElem = elem.querySelector('[class*="attendees"]');
                    const attendeesCount = attendeesElem?.innerText?.match(/\\d+/)?.[0] || '0';

                    // Check response status
                    const responseElem = elem.querySelector('[class*="response"]');
                    const response = responseElem?.innerText?.trim() || 'Unknown';

                    events.push({{
                        event_id: eventId,
                        title: title,
                        start_time: startTime,
                        organizer: organizer,
                        location: location,
                        is_teams_meeting: isTeamsMeeting,
                        attendees_count: parseInt(attendeesCount),
                        response_status: response
                    }});

                }} catch (err) {{
                    // Skip malformed events
                    continue;
                }}
            }}

            return events;
        }}
        """

        try:
            result = await self.page.evaluate(script)
            return result if isinstance(result, list) else []
        except Exception as e:
            print(f"[{self.name}] Extraction script error: {e}")
            return []

    async def get_event_details(self, event_id: str) -> Optional[Dict]:
        """
        Get full event details by clicking into it.
        Useful for getting agenda, notes, full attendee list.
        """
        if not self.page:
            return None

        try:
            # Click on the event to open details
            script = f"""
            () => {{
                const elem = document.querySelector('[data-event-id="{event_id}"]');
                if (elem) {{
                    elem.click();
                    return true;
                }}
                return false;
            }}
            """
            clicked = await self.page.evaluate(script)

            if not clicked:
                return None

            # Wait for details pane to load
            await asyncio.sleep(2)

            # Extract full details
            details_script = """
            () => {
                // Find details pane
                const detailsPane = document.querySelector('[class*="EventDetails"]')
                    || document.querySelector('[role="dialog"]');

                if (!detailsPane) return null;

                // Extract description/notes
                const descElem = detailsPane.querySelector('[class*="description"]')
                    || detailsPane.querySelector('[class*="notes"]');
                const description = descElem?.innerText?.trim() || '';

                // Extract full attendee list
                const attendees = [];
                const attendeeElems = detailsPane.querySelectorAll('[class*="attendee"]');
                for (const att of attendeeElems) {
                    const name = att.innerText?.trim();
                    if (name) attendees.push(name);
                }

                // Extract meeting link
                const linkElem = detailsPane.querySelector('a[href*="teams.microsoft.com"]')
                    || detailsPane.querySelector('a[href*="zoom"]');
                const meetingLink = linkElem?.getAttribute('href') || '';

                // Extract recurrence info
                const recurrenceElem = detailsPane.querySelector('[class*="recurrence"]');
                const recurrence = recurrenceElem?.innerText?.trim() || '';

                return {
                    description: description,
                    attendees: attendees,
                    meeting_link: meetingLink,
                    recurrence: recurrence
                };
            }
            """

            details = await self.page.evaluate(details_script)
            return details

        except Exception as e:
            print(f"[{self.name}] Error getting event details: {e}")
            return None

    def _parse_timestamp(self, time_str: Optional[str]) -> datetime:
        """Parse timestamp from various formats"""
        if not time_str:
            return datetime.now()

        try:
            # Try ISO format first
            return datetime.fromisoformat(time_str.replace('Z', '+00:00'))
        except:
            pass

        try:
            # Try common formats
            for fmt in [
                "%Y-%m-%d %H:%M:%S",
                "%m/%d/%Y %I:%M %p",
                "%b %d, %Y %I:%M %p",
                "%I:%M %p"
            ]:
                try:
                    return datetime.strptime(time_str, fmt)
                except:
                    continue
        except:
            pass

        # Default to now if parsing fails
        return datetime.now()

    async def get_upcoming_meetings(self, hours: int = 4) -> List[Dict]:
        """
        Get meetings starting within the next N hours.
        Useful for proactive briefing preparation.
        """
        if not self.page:
            return []

        all_events = await self._extract_events()
        upcoming = []

        now = datetime.now()
        future_limit = now + timedelta(hours=hours)

        for event in all_events:
            start_time = self._parse_timestamp(event.get("start_time"))
            if now <= start_time <= future_limit:
                upcoming.append(event)

        # Sort by start time
        upcoming.sort(key=lambda e: self._parse_timestamp(e.get("start_time")))

        return upcoming


# Example usage
async def main():
    collector = CalendarCollector(cdp_port=9222, poll_interval=60)

    def on_event(item: CollectedItem):
        event = item.data
        print(f"[{event['start_time']}] {event['title']} - {event.get('organizer', 'Unknown')}")

    collector.on_item_collected(on_event)

    collector.start()

    # Run for 120 seconds
    await asyncio.sleep(120)

    await collector.stop()

    print("\n=== STATS ===")
    print(json.dumps(collector.get_status(), indent=2))


if __name__ == "__main__":
    asyncio.run(main())
