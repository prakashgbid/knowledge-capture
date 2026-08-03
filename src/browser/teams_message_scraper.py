#!/usr/bin/env python3
"""
Teams Message Scraper for Personal Knowledge Assistant

Scrapes chat messages from MS Teams PWA via Chrome DevTools Protocol.
Extracts messages with sender names, timestamps, and content.
Feeds into the knowledge base for semantic search.
"""

import asyncio
import json
import re
from datetime import datetime, timedelta
from typing import List, Dict, Optional, Callable
from dataclasses import dataclass, asdict

from playwright.async_api import async_playwright, Browser, Page, BrowserContext


@dataclass
class TeamsMessage:
    """A single Teams chat message"""
    sender: str
    text: str
    timestamp: datetime
    chat_name: str  # Name of the chat/channel
    message_id: str = ""

    def to_dict(self) -> dict:
        return {
            "sender": self.sender,
            "text": self.text,
            "timestamp": self.timestamp.isoformat(),
            "chat_name": self.chat_name,
            "message_id": self.message_id
        }


class TeamsMessageScraper:
    """
    Scrapes Teams chat messages via CDP.

    Features:
    - Extracts messages from current chat view
    - Scrolls to load historical messages
    - Parses sender names and timestamps
    - Handles multiple chat conversations
    """

    # Date parsing patterns
    DATE_PATTERNS = [
        # "4/14/2026 11:27 AM"
        re.compile(r'(\d{1,2}/\d{1,2}/\d{4})\s+(\d{1,2}:\d{2}\s*[AP]M)', re.IGNORECASE),
        # "Apr 14, 2026 11:27 AM"
        re.compile(r'([A-Za-z]+\s+\d{1,2},?\s+\d{4})\s+(\d{1,2}:\d{2}\s*[AP]M)', re.IGNORECASE),
        # "Yesterday 11:27 AM"
        re.compile(r'(Yesterday|Today)\s+(\d{1,2}:\d{2}\s*[AP]M)', re.IGNORECASE),
    ]

    def __init__(self, cdp_port: int = 9222):
        self.cdp_port = cdp_port
        self.browser: Optional[Browser] = None
        self.context: Optional[BrowserContext] = None
        self._playwright = None  # Store for cleanup

    async def connect(self) -> bool:
        """Connect to Chrome via CDP"""
        try:
            cdp_url = f"http://localhost:{self.cdp_port}"
            self._playwright = await async_playwright().start()
            self.browser = await self._playwright.chromium.connect_over_cdp(cdp_url)

            contexts = self.browser.contexts
            if contexts:
                self.context = contexts[0]
                print(f"[MessageScraper] Connected to Chrome on port {self.cdp_port}")
                return True
            # No contexts - cleanup
            await self.disconnect()
            return False
        except Exception as e:
            print(f"[MessageScraper] Connection failed: {e}")
            # Clean up on failure
            await self.disconnect()
            return False

    async def disconnect(self):
        """Disconnect and cleanup resources"""
        if self.browser:
            try:
                await self.browser.close()
            except Exception:
                pass
            self.browser = None
        if self._playwright:
            try:
                await self._playwright.stop()
            except Exception:
                pass
            self._playwright = None
        self.context = None

    async def _find_teams_page(self) -> Optional[Page]:
        """Find the Teams page"""
        if not self.context:
            return None

        for page in self.context.pages:
            if "teams.microsoft.com" in page.url:
                return page
        return None

    async def _get_chat_list(self, page: Page) -> List[Dict]:
        """Get list of available chats"""
        return await page.evaluate('''
        () => {
            const chats = [];

            // Find chat list items
            const chatItems = document.querySelectorAll('[data-tid*="chat-list-item"], [role="listitem"]');

            for (const item of chatItems) {
                const nameEl = item.querySelector('[class*="name"], [class*="title"]');
                const name = nameEl?.innerText?.trim() || '';

                if (name && name.length > 0 && name.length < 100) {
                    chats.push({
                        name: name,
                        element: true
                    });
                }
            }

            return chats.slice(0, 50);  // Limit to 50 chats
        }
        ''')

    async def _extract_visible_messages(self, page: Page) -> List[Dict]:
        """Extract all currently visible messages with proper timestamps"""
        return await page.evaluate('''
        () => {
            const messages = [];
            const seen = new Set();

            // Find all message groups (each group has author + timestamp + messages)
            const messageGroups = document.querySelectorAll('[class*="message-group"], [data-tid*="message-pane"]');

            // Build a map of positions to author/time info
            const authorTimeMap = [];

            // Find all author elements with their timestamps
            const authorElements = document.querySelectorAll('[data-tid="message-author-name"]');
            for (const authorEl of authorElements) {
                const rect = authorEl.getBoundingClientRect();
                const name = authorEl.innerText?.trim();

                // Find associated time element (usually nearby)
                let timeEl = null;
                let parent = authorEl.parentElement;

                // Look up the DOM tree for a time element
                for (let i = 0; i < 5 && parent; i++) {
                    timeEl = parent.querySelector('time[datetime]');
                    if (timeEl) break;
                    parent = parent.parentElement;
                }

                if (name) {
                    authorTimeMap.push({
                        name: name,
                        top: rect.top,
                        time: timeEl?.getAttribute('datetime') || ''
                    });
                }
            }

            // Sort by vertical position
            authorTimeMap.sort((a, b) => a.top - b.top);

            // Extract messages
            const msgContainers = document.querySelectorAll('[data-tid="chat-pane-message"]');

            for (const msg of msgContainers) {
                const rect = msg.getBoundingClientRect();
                let text = msg.innerText?.trim();

                if (!text || text.length === 0) continue;

                // Find the author for this message (closest one above it)
                let sender = 'Unknown';
                let time = '';

                for (let i = authorTimeMap.length - 1; i >= 0; i--) {
                    if (authorTimeMap[i].top <= rect.top + 50) {  // Allow small margin
                        sender = authorTimeMap[i].name;
                        time = authorTimeMap[i].time;
                        break;
                    }
                }

                // Clean up text - remove reactions, embedded metadata
                text = text.replace(/\\d+ Like reactions?\\.?/gi, '');
                text = text.replace(/^Edited\\.?\\s*/i, '');
                text = text.trim();

                // Skip duplicates
                const key = sender + ':' + text.substring(0, 100);
                if (seen.has(key)) continue;
                seen.add(key);

                // Skip very short or metadata-only messages
                if (text.length < 3) continue;

                messages.push({
                    sender: sender,
                    text: text.substring(0, 2000),
                    time: time,
                    top: rect.top
                });
            }

            // Sort chronologically by position
            messages.sort((a, b) => a.top - b.top);

            return messages;
        }
        ''')

    async def _scroll_to_load_more(self, page: Page, scroll_count: int = 10) -> int:
        """Scroll up to load older messages, returns number of new messages loaded"""
        initial_count = await page.evaluate('''
        () => document.querySelectorAll('[data-tid="chat-pane-message"]').length
        ''')

        for i in range(scroll_count):
            # Scroll to top of message pane
            await page.evaluate('''
            () => {
                const pane = document.querySelector('[data-tid="message-pane-list-viewport"]');
                if (pane) {
                    pane.scrollTop = 0;
                }
            }
            ''')
            await asyncio.sleep(0.5)

        final_count = await page.evaluate('''
        () => document.querySelectorAll('[data-tid="chat-pane-message"]').length
        ''')

        return final_count - initial_count

    def _parse_timestamp(self, time_str: str) -> Optional[datetime]:
        """Parse timestamp string to datetime"""
        if not time_str:
            return None

        # Try ISO format first
        try:
            return datetime.fromisoformat(time_str.replace('Z', '+00:00'))
        except:
            pass

        # Try common patterns
        for pattern in self.DATE_PATTERNS:
            match = pattern.search(time_str)
            if match:
                try:
                    date_part = match.group(1)
                    time_part = match.group(2)

                    if date_part.lower() == 'today':
                        date_part = datetime.now().strftime('%m/%d/%Y')
                    elif date_part.lower() == 'yesterday':
                        date_part = (datetime.now() - timedelta(days=1)).strftime('%m/%d/%Y')

                    full_str = f"{date_part} {time_part}"

                    # Try different formats
                    for fmt in ['%m/%d/%Y %I:%M %p', '%m/%d/%Y %I:%M%p',
                               '%b %d, %Y %I:%M %p', '%B %d, %Y %I:%M %p']:
                        try:
                            return datetime.strptime(full_str, fmt)
                        except:
                            continue
                except:
                    pass

        return None

    async def scrape_current_chat(self, scroll_loads: int = 5) -> List[TeamsMessage]:
        """
        Scrape messages from the currently open chat.

        Args:
            scroll_loads: Number of times to scroll up to load older messages

        Returns:
            List of TeamsMessage objects
        """
        page = await self._find_teams_page()
        if not page:
            print("[MessageScraper] No Teams page found")
            return []

        # Get current chat name from page title or header
        chat_name = await page.evaluate('''
        () => {
            // Try to get chat name from header
            const header = document.querySelector('[data-tid="chat-header-title"], [class*="chat-header"] [class*="title"]');
            if (header) return header.innerText.trim();

            // Fall back to page title
            return document.title.replace(' - Microsoft Teams', '').trim();
        }
        ''')

        print(f"[MessageScraper] Scraping chat: {chat_name}")

        # Scroll to load more messages
        if scroll_loads > 0:
            print(f"[MessageScraper] Loading historical messages...")
            for i in range(scroll_loads):
                new_msgs = await self._scroll_to_load_more(page, 3)
                if new_msgs == 0:
                    print(f"[MessageScraper] No more messages to load after {i+1} scrolls")
                    break
                print(f"[MessageScraper] Loaded {new_msgs} more messages")
                await asyncio.sleep(0.3)

        # Extract messages
        raw_messages = await self._extract_visible_messages(page)
        print(f"[MessageScraper] Found {len(raw_messages)} messages")

        # Convert to TeamsMessage objects
        messages = []
        for msg in raw_messages:
            timestamp = self._parse_timestamp(msg.get('time', ''))
            if not timestamp:
                timestamp = datetime.now()

            messages.append(TeamsMessage(
                sender=msg.get('sender', 'Unknown'),
                text=msg.get('text', ''),
                timestamp=timestamp,
                chat_name=chat_name,
                message_id=f"{chat_name}:{timestamp.isoformat()}:{msg.get('sender', '')}"
            ))

        return messages

    async def scrape_all_chats(self, max_chats: int = 10, scroll_loads: int = 3) -> List[TeamsMessage]:
        """
        Scrape messages from multiple chats.

        Note: This requires navigating between chats which may be disruptive.
        """
        # For now, just scrape the current chat
        # Full implementation would click through chat list
        return await self.scrape_current_chat(scroll_loads)


async def scrape_and_index(cdp_port: int = 9222, scroll_loads: int = 10):
    """
    Scrape Teams messages and index them in the knowledge base.

    Args:
        cdp_port: Chrome DevTools Protocol port
        scroll_loads: Number of scroll operations to load history
    """
    import sys
    import os
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

    from knowledge.vectorstore import KnowledgeBase

    scraper = TeamsMessageScraper(cdp_port=cdp_port)

    if not await scraper.connect():
        print("Failed to connect to Teams")
        return

    print(f"\n{'='*60}")
    print("Teams Message Scraper - Knowledge Base Import")
    print('='*60)

    messages = await scraper.scrape_current_chat(scroll_loads=scroll_loads)

    if not messages:
        print("No messages found")
        return

    print(f"\nExtracted {len(messages)} messages")

    # Group messages by date for better organization
    from collections import defaultdict
    by_date = defaultdict(list)
    for msg in messages:
        date_key = msg.timestamp.strftime('%Y-%m-%d')
        by_date[date_key].append(msg)

    print(f"Messages span {len(by_date)} days")

    # Initialize knowledge base
    kb = KnowledgeBase()

    # Convert messages to dict format for knowledge base
    msg_dicts = []
    for msg in messages:
        msg_dicts.append({
            'sender': msg.sender,
            'text': msg.text,
            'timestamp': msg.timestamp.isoformat(),
            'chat_name': msg.chat_name
        })

    # Index messages
    indexed_count = kb.add_chat_messages(msg_dicts, chat_name=messages[0].chat_name if messages else "Teams Chat")

    print(f"\n{'='*60}")
    print(f"Successfully indexed {indexed_count} messages into knowledge base")
    print('='*60)

    # Show date range
    if messages:
        oldest = min(m.timestamp for m in messages)
        newest = max(m.timestamp for m in messages)
        print(f"Date range: {oldest.strftime('%Y-%m-%d')} to {newest.strftime('%Y-%m-%d')}")


async def main():
    """Test the message scraper"""
    import argparse

    parser = argparse.ArgumentParser(description="Teams Message Scraper")
    parser.add_argument("--port", type=int, default=9222, help="CDP port")
    parser.add_argument("--scroll", type=int, default=5, help="Scroll loads for history")
    parser.add_argument("--index", action="store_true", help="Index to knowledge base")

    args = parser.parse_args()

    if args.index:
        await scrape_and_index(cdp_port=args.port, scroll_loads=args.scroll)
    else:
        # Just display messages
        scraper = TeamsMessageScraper(cdp_port=args.port)

        if not await scraper.connect():
            print("Failed to connect to Teams")
            return

        messages = await scraper.scrape_current_chat(scroll_loads=args.scroll)

        print(f"\n{'='*60}")
        print(f"Extracted {len(messages)} messages")
        print('='*60)

        for msg in messages[:30]:
            time_str = msg.timestamp.strftime('%Y-%m-%d %H:%M')
            print(f"\n[{time_str}] {msg.sender}:")
            print(f"  {msg.text[:150]}...")


if __name__ == "__main__":
    asyncio.run(main())
