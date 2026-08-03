#!/usr/bin/env python3
"""
Outlook Email Collector for PKA
Monitors Outlook inbox via CDP (Chrome DevTools Protocol)
"""

import asyncio
import json
import re
from datetime import datetime
from typing import List, Optional, Dict
from playwright.async_api import async_playwright, Page

from collectors.base_collector import BaseDataCollector, CollectedItem


class OutlookCollector(BaseDataCollector):
    """
    Collect Outlook emails via CDP.

    Monitors:
    - Inbox messages
    - Sent items
    - Email threads
    - Attachments (metadata)
    """

    def __init__(
        self,
        cdp_port: int = 9222,
        poll_interval: float = 30.0,
        folders: List[str] = None
    ):
        super().__init__(
            name="outlook",
            poll_interval=poll_interval
        )
        self.cdp_port = cdp_port
        self.playwright = None
        self.browser = None
        self.page: Optional[Page] = None
        self.folders = folders or ["Inbox", "Sent Items"]

    async def connect(self) -> bool:
        """Connect to Outlook via CDP"""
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

            # Find Outlook page
            for page in context.pages:
                if "outlook.office.com" in page.url or "outlook.live.com" in page.url:
                    self.page = page
                    print(f"[{self.name}] Connected to Outlook: {page.url[:50]}")
                    return True

            print(f"[{self.name}] No Outlook page found")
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
        """Collect new emails"""
        if not self.page:
            return []

        try:
            # Extract emails from DOM
            emails = await self._extract_emails()
            items = []

            for email in emails:
                # Generate hash for deduplication
                content_hash = self._compute_hash(
                    f"{email['from']}:{email['subject']}:{email.get('received_time', '')}"
                )

                item = CollectedItem(
                    source="outlook",
                    source_id=email.get("message_id", content_hash),
                    content_hash=content_hash,
                    timestamp=self._parse_timestamp(email.get("received_time")),
                    data=email
                )
                items.append(item)

            return items

        except Exception as e:
            print(f"[{self.name}] Collection error: {e}")
            return []

    async def _extract_emails(self) -> List[dict]:
        """Extract emails from Outlook DOM"""
        script = """
        () => {
            const emails = [];

            // Outlook email list selectors (new UI)
            const emailElements = document.querySelectorAll([
                '[role="listitem"][aria-label*="message"]',
                '[data-convid]',
                'div[class*="customScrollBar"] [role="listitem"]'
            ].join(','));

            const seen = new Set();

            for (const elem of emailElements) {
                try {
                    // Get conversation ID (unique message ID)
                    const convId = elem.getAttribute('data-convid')
                        || elem.getAttribute('id')
                        || `msg_${Date.now()}_${Math.random()}`;

                    // Skip duplicates
                    if (seen.has(convId)) continue;
                    seen.add(convId);

                    // Extract sender
                    const senderElem = elem.querySelector('[aria-label*="From"]')
                        || elem.querySelector('[class*="sender"]')
                        || elem.querySelector('[class*="from"]');
                    const from = senderElem?.innerText?.trim() || 'Unknown';

                    // Extract subject
                    const subjectElem = elem.querySelector('[aria-label*="Subject"]')
                        || elem.querySelector('[class*="subject"]')
                        || elem.querySelector('span[title]');
                    const subject = subjectElem?.innerText?.trim()
                        || subjectElem?.getAttribute('title')
                        || '(No subject)';

                    // Extract preview/body snippet
                    const previewElem = elem.querySelector('[class*="preview"]')
                        || elem.querySelector('[class*="snippet"]');
                    const preview = previewElem?.innerText?.trim() || '';

                    // Extract timestamp
                    const timeElem = elem.querySelector('time')
                        || elem.querySelector('[class*="timestamp"]')
                        || elem.querySelector('[class*="date"]');
                    const receivedTime = timeElem?.getAttribute('datetime')
                        || timeElem?.innerText
                        || new Date().toISOString();

                    // Check if unread
                    const unread = elem.getAttribute('aria-label')?.includes('unread')
                        || elem.classList.contains('unread')
                        || false;

                    // Check for attachments
                    const hasAttachments = elem.querySelector('[class*="attachment"]')
                        || elem.querySelector('[aria-label*="attachment"]')
                        ? true : false;

                    // Check if flagged/important
                    const flagged = elem.querySelector('[data-icon-name="Flag"]')
                        || elem.querySelector('[class*="flagged"]')
                        ? true : false;

                    emails.push({
                        message_id: convId,
                        from: from,
                        subject: subject,
                        preview: preview,
                        received_time: receivedTime,
                        unread: unread,
                        has_attachments: hasAttachments,
                        flagged: flagged
                    });

                } catch (err) {
                    // Skip malformed emails
                    continue;
                }
            }

            return emails;
        }
        """

        try:
            result = await self.page.evaluate(script)
            return result if isinstance(result, list) else []
        except Exception as e:
            print(f"[{self.name}] Extraction script error: {e}")
            return []

    async def get_full_email(self, message_id: str) -> Optional[Dict]:
        """
        Get full email content by clicking into it.
        Used for detailed processing of important emails.
        """
        if not self.page:
            return None

        try:
            # Click on the email to open it
            script = f"""
            () => {{
                const elem = document.querySelector('[data-convid="{message_id}"]');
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

            # Wait for email to load
            await asyncio.sleep(2)

            # Extract full email details
            full_script = """
            () => {
                // Find reading pane
                const readingPane = document.querySelector('[role="document"][aria-label*="message"]')
                    || document.querySelector('[class*="ReadingPane"]');

                if (!readingPane) return null;

                // Extract full body
                const bodyElem = readingPane.querySelector('[class*="MessageBody"]')
                    || readingPane.querySelector('[role="document"]');
                const body = bodyElem?.innerText?.trim() || '';

                // Extract recipients
                const toElem = readingPane.querySelector('[aria-label*="To"]');
                const to = toElem?.innerText?.trim() || '';

                const ccElem = readingPane.querySelector('[aria-label*="Cc"]');
                const cc = ccElem?.innerText?.trim() || '';

                // Extract attachments
                const attachments = [];
                const attachmentElems = readingPane.querySelectorAll('[class*="Attachment"]');
                for (const att of attachmentElems) {
                    attachments.push({
                        name: att.innerText?.trim(),
                        type: att.getAttribute('data-type') || 'file'
                    });
                }

                return {
                    body: body,
                    to: to,
                    cc: cc,
                    attachments: attachments
                };
            }
            """

            details = await self.page.evaluate(full_script)
            return details

        except Exception as e:
            print(f"[{self.name}] Error getting full email: {e}")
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
                "%b %d, %Y %I:%M %p"
            ]:
                try:
                    return datetime.strptime(time_str, fmt)
                except:
                    continue
        except:
            pass

        # Default to now if parsing fails
        return datetime.now()

    async def get_thread_emails(self, thread_id: str) -> List[Dict]:
        """
        Get all emails in a thread.
        Useful for understanding email context.
        """
        # This would require opening the thread and extracting all messages
        # For now, return empty list - can be implemented later if needed
        return []


# Example usage
async def main():
    collector = OutlookCollector(cdp_port=9222, poll_interval=30)

    def on_email(item: CollectedItem):
        email = item.data
        print(f"[{email['from']}] {email['subject'][:50]}... {'📎' if email['has_attachments'] else ''}")

    collector.on_item_collected(on_email)

    collector.start()

    # Run for 120 seconds
    await asyncio.sleep(120)

    await collector.stop()

    print("\n=== STATS ===")
    print(json.dumps(collector.get_status(), indent=2))


if __name__ == "__main__":
    asyncio.run(main())
