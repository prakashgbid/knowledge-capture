#!/usr/bin/env python3
"""
Teams Chat Collector for PKA  [LEGACY]

NOTE: The CANONICAL chat-capture path for the live daemon (src/daemon/orchestrator.py)
is now `collectors/teams_chat_sweeper.py` (TeamsChatSweeper) — it sweeps ALL chats,
dedups persistently, and stands down during meetings. This collector is retained
only because the older all-in-one entry point `src/main_orchestrator.py` still
registers it via CollectorManager. Prefer the sweeper for new work.

Monitors Teams chats via CDP (Chrome DevTools Protocol).
"""

import asyncio
import json
from datetime import datetime
from typing import List, Optional
from playwright.async_api import async_playwright, Page

from collectors.base_collector import BaseDataCollector, CollectedItem


class TeamsChatCollector(BaseDataCollector):
    """
    Collect Teams chat messages via CDP.

    Monitors:
    - 1-on-1 chats
    - Group chats
    - Channel messages
    - Reactions
    - Attachments (metadata)
    """

    def __init__(
        self,
        cdp_port: int = 9222,
        poll_interval: float = 2.0
    ):
        super().__init__(
            name="teams_chat",
            poll_interval=poll_interval
        )
        self.cdp_port = cdp_port
        self.playwright = None
        self.browser = None
        self.page: Optional[Page] = None

        # Track last seen message ID per chat
        self._last_message_ids = {}

    async def connect(self) -> bool:
        """Connect to Teams via CDP"""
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

            # Find Teams page
            for page in context.pages:
                if "teams.microsoft.com" in page.url:
                    self.page = page
                    print(f"[{self.name}] Connected to Teams: {page.url[:50]}")
                    return True

            print(f"[{self.name}] No Teams page found")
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
        """Collect new chat messages"""
        if not self.page:
            return []

        try:
            # Extract chat messages from DOM
            messages = await self._extract_messages()
            items = []

            for msg in messages:
                # Generate hash for deduplication
                content_hash = self._compute_hash(
                    f"{msg['sender']}:{msg['timestamp']}:{msg['text']}"
                )

                item = CollectedItem(
                    source="teams_chat",
                    source_id=msg.get("message_id", content_hash),
                    content_hash=content_hash,
                    timestamp=datetime.fromisoformat(msg["timestamp"]),
                    data=msg
                )
                items.append(item)

            return items

        except Exception as e:
            print(f"[{self.name}] Collection error: {e}")
            return []

    async def _extract_messages(self) -> List[dict]:
        """Extract messages from Teams DOM"""
        script = """
        () => {
            const messages = [];

            // Teams message selectors (v2 UI)
            const messageElements = document.querySelectorAll([
                '[data-tid="message-content"]',
                '[data-tid="chat-pane-message"]',
                '[class*="message-"]',
                '[role="listitem"][class*="message"]'
            ].join(','));

            for (const elem of messageElements) {
                try {
                    // Extract sender
                    const senderElem = elem.querySelector('[data-tid="message-author-name"]')
                        || elem.querySelector('[class*="author"]')
                        || elem.querySelector('[class*="sender"]');
                    const sender = senderElem?.innerText?.trim() || 'Unknown';

                    // Extract text
                    const textElem = elem.querySelector('[data-tid="messageBodyContent"]')
                        || elem.querySelector('[class*="message-body"]')
                        || elem;
                    const text = textElem?.innerText?.trim() || '';

                    // Skip if no text
                    if (!text || text.length === 0) continue;

                    // Extract timestamp
                    const timeElem = elem.querySelector('[data-tid="message-timestamp"]')
                        || elem.querySelector('time')
                        || elem.querySelector('[class*="timestamp"]');
                    const timestamp = timeElem?.getAttribute('datetime')
                        || timeElem?.innerText
                        || new Date().toISOString();

                    // Extract message ID (if available)
                    const messageId = elem.getAttribute('id')
                        || elem.getAttribute('data-mid')
                        || `msg_${sender}_${Date.now()}`;

                    // Extract reactions (if any)
                    const reactions = [];
                    const reactionElements = elem.querySelectorAll('[data-tid="message-reaction"]');
                    for (const reaction of reactionElements) {
                        reactions.push({
                            emoji: reaction.innerText?.trim(),
                            count: parseInt(reaction.getAttribute('data-count') || '1')
                        });
                    }

                    // Check for attachments
                    const attachments = [];
                    const attachmentElements = elem.querySelectorAll('[data-tid="attachment"]');
                    for (const attachment of attachmentElements) {
                        attachments.push({
                            name: attachment.innerText?.trim(),
                            type: attachment.getAttribute('data-type') || 'file'
                        });
                    }

                    messages.push({
                        message_id: messageId,
                        sender: sender,
                        text: text,
                        timestamp: timestamp,
                        reactions: reactions,
                        attachments: attachments
                    });

                } catch (err) {
                    // Skip malformed messages
                    continue;
                }
            }

            return messages;
        }
        """

        try:
            result = await self.page.evaluate(script)
            return result if isinstance(result, list) else []
        except Exception as e:
            print(f"[{self.name}] Extraction script error: {e}")
            return []


# Example usage
async def main():
    collector = TeamsChatCollector(cdp_port=9222)

    def on_message(item: CollectedItem):
        msg = item.data
        print(f"[{msg['sender']}] {msg['text'][:50]}...")

    collector.on_item_collected(on_message)

    collector.start()

    # Run for 60 seconds
    await asyncio.sleep(60)

    await collector.stop()

    print("\n=== STATS ===")
    print(json.dumps(collector.get_status(), indent=2))


if __name__ == "__main__":
    asyncio.run(main())
