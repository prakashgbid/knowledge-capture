#!/usr/bin/env python3
"""
Teams Chat Sweeper for PKA  (Priority #2: continuous chat capture)

ONE clean, automated path for capturing ALL Teams chats (1:1 + group) into the
same consolidated knowledge store as meeting captions.

ARCHITECTURE — background page (no API available, so we scrape):
  The sweeper opens its OWN dedicated Teams page via the shared, already-
  authenticated browser context (context.new_page) and does ALL chat navigation
  there. The page you actually look at is never touched — sweeping a chat does
  not move your view. (Verified live: a second Teams session in the same Workspace
  profile loads and works fully alongside the main window.)

Principles (deliberate):
  * SINGLE path. Supersedes the old teams_chat_collector.py (legacy).
  * NO INTERFERENCE. Own background page + stands down entirely while a meeting
    is active (is_busy gate), as belt-and-suspenders.
  * REAL CLICKS. Chat rows have no link/button and a synthetic .click() does NOT
    navigate Teams (validated) — so we use Playwright's real click().
  * STABLE DEDUP. Keys off data-fui-tree-item-value (immune to unread/name
    changes) + UNIQUE content_hash in SQLite -> re-sweeps never duplicate.
  * FAILS LOUDLY. Connected-but-no-chats raises a one-shot alarm.

Storage: every new message -> SourcesDB.messages (source="teams_chat"), the
structured feed for the knowledge graph / entity extraction.
"""

import asyncio
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Callable, List, Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from playwright.async_api import async_playwright  # noqa: E402
from browser.teams_message_scraper import TeamsMessageScraper  # noqa: E402
from storage.sources_db import SourcesDB  # noqa: E402

_BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_STATE_DIR = Path(_BASE_DIR) / "data" / "teams_chat"
_DB_PATH = os.path.join(_BASE_DIR, "data", "sources.db")

_TEAMS_URL = "https://teams.microsoft.com/v2/"


class TeamsChatSweeper:
    """Continuously sweeps all Teams chats in a dedicated background page."""

    # Real chats only (folders/sections excluded); stable id = data-fui-tree-item-value
    _CHAT_TYPES = ("chat", "muted-chat")
    _CHAT_LIST_JS = """
    (types) => [...document.querySelectorAll('[role="treeitem"]')]
        .filter(el => types.includes(el.getAttribute('data-item-type')))
        .map(el => ({
            value: el.getAttribute('data-fui-tree-item-value') || '',
            name: (el.innerText || '').trim().split('\\n')[0].slice(0, 80)
        }))
        .filter(c => c.value)
        .slice(0, 300)
    """
    # Finder used with Playwright's REAL click (synthetic clicks don't navigate)
    _FIND_CHAT_JS = """
    (value) => [...document.querySelectorAll('[role="treeitem"]')]
        .find(e => e.getAttribute('data-fui-tree-item-value') === value) || null
    """

    def __init__(
        self,
        cdp_ports: Optional[List[int]] = None,
        sweep_interval_seconds: float = 180.0,
        max_chats: int = 60,
        scroll_loads: int = 1,
        is_busy: Optional[Callable[[], bool]] = None,
        on_alarm: Optional[Callable[[str, str], None]] = None,
    ):
        self.cdp_ports = cdp_ports or [9222, 9222]  # 9222 Workspace, 9222 ECS
        self.sweep_interval_seconds = sweep_interval_seconds
        self.max_chats = max_chats
        self.scroll_loads = scroll_loads
        self.is_busy = is_busy or (lambda: False)
        self.on_alarm = on_alarm or (lambda title, msg: None)

        self.running = False
        self.db: Optional[SourcesDB] = None

        # Playwright handles + dedicated background page, per port
        self._pw = None
        self._browsers: dict = {}   # port -> browser
        self._pages: dict = {}      # port -> dedicated scrape page
        self._extractor = TeamsMessageScraper()  # used only for its DOM helpers

        _STATE_DIR.mkdir(parents=True, exist_ok=True)
        self._seen_file = _STATE_DIR / "seen_hashes.json"
        self._seen: set = self._load_seen()
        self.stats = {"sweeps": 0, "messages_new": 0, "messages_seen": 0, "errors": 0}

    # ---- dedup persistence -------------------------------------------------
    def _load_seen(self) -> set:
        try:
            if self._seen_file.exists():
                return set(json.load(open(self._seen_file)))
        except Exception:
            pass
        return set()

    def _save_seen(self):
        try:
            json.dump(list(self._seen)[-50000:], open(self._seen_file, "w"))
        except Exception:
            pass

    @staticmethod
    def _hash(chat: str, sender: str, ts: str, text: str) -> str:
        return hashlib.sha256(f"{chat}|{sender}|{ts}|{text}".encode("utf-8")).hexdigest()

    # ---- background page lifecycle ----------------------------------------
    async def _get_page(self, port: int):
        """Return a live dedicated scrape page for this port, (re)creating as needed."""
        page = self._pages.get(port)
        if page is not None:
            try:
                await page.evaluate("1")  # liveness probe
                return page
            except Exception:
                self._pages.pop(port, None)  # dead -> recreate below

        if self._pw is None:
            self._pw = await async_playwright().start()
        try:
            browser = self._browsers.get(port)
            if browser is None or not browser.is_connected():
                browser = await self._pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
                self._browsers[port] = browser
            contexts = browser.contexts
            if not contexts:
                return None
            ctx = contexts[0]
            # Dedicated background page — NOT the user's visible Teams page.
            page = await ctx.new_page()
            await page.goto(_TEAMS_URL, wait_until="domcontentloaded", timeout=30000)
            self._pages[port] = page
            return page
        except Exception as e:
            print(f"[ChatSweeper] connect/new_page failed on :{port}: {e}")
            return None

    async def _open_by_value(self, page, value: str) -> bool:
        """Open a chat by its stable tree-item value using a REAL Playwright click."""
        if not value:
            return False
        try:
            handle = await page.evaluate_handle(self._FIND_CHAT_JS, value)
            el = handle.as_element()
            if not el:
                return False
            await el.scroll_into_view_if_needed(timeout=3000)
            await el.click(timeout=3000)
            return True
        except Exception:
            return False

    async def _extract_current(self, page, chat_key: str, chat_name: str, port: int) -> int:
        """Scrape the currently-open chat on `page`, persist new messages."""
        new_count = 0
        try:
            if self.scroll_loads > 0:
                try:
                    await self._extractor._scroll_to_load_more(page, self.scroll_loads)
                except Exception:
                    pass
            raw = await self._extractor._extract_visible_messages(page)
        except Exception as e:
            self.stats["errors"] += 1
            print(f"[ChatSweeper] extract error '{chat_name}': {e}")
            return 0

        from datetime import datetime
        for m in raw:
            sender = (m.get("sender") or "Unknown").strip()
            text = (m.get("text") or "").strip()
            if not text:
                continue
            ts = self._extractor._parse_timestamp(m.get("time", "")) or datetime.now()
            h = self._hash(chat_key, sender, ts.isoformat(), text)
            if h in self._seen:
                self.stats["messages_seen"] += 1
                continue
            rid = self.db.add_message(
                source="teams_chat",
                source_id=h,
                content_hash=h,
                sender=sender,
                text=text,
                timestamp=ts,
                metadata={"chat_name": chat_name, "chat_key": chat_key, "cdp_port": port},
            )
            self._seen.add(h)
            if rid is not None:
                new_count += 1
                self.stats["messages_new"] += 1
        return new_count

    # ---- one sweep of one Chrome profile ----------------------------------
    async def _sweep_port(self, port: int) -> int:
        page = await self._get_page(port)
        if page is None:
            return 0

        # Chat list lazy-loads (~10-15s); retry before alarming.
        chats = []
        for _ in range(4):
            if not self.running or self.is_busy():
                return 0
            try:
                chats = await page.evaluate(self._CHAT_LIST_JS, list(self._CHAT_TYPES))
            except Exception:
                chats = []
            if chats:
                break
            await asyncio.sleep(5)
        if not chats:
            self.on_alarm(
                "PKA: chat sweep found no chats",
                f"Connected to Teams on :{port} but the chat list stayed empty - "
                f"check the Teams window / login.",
            )
            return 0

        new_count = 0
        for chat in chats[: self.max_chats]:
            if not self.running or self.is_busy():
                break  # meeting started or shutdown
            chat_key = chat["value"]
            chat_name = chat.get("name", "")
            try:
                if not await self._open_by_value(page, chat_key):
                    continue
                await asyncio.sleep(1.5)  # let the thread render
                new_count += await self._extract_current(page, chat_key, chat_name, port)
            except Exception as e:
                self.stats["errors"] += 1
                print(f"[ChatSweeper] chat '{chat_name}' error: {e}")
        return new_count

    # ---- continuous loop ---------------------------------------------------
    async def run(self):
        self.running = True
        self.db = SourcesDB(_DB_PATH)  # SQLite connection must be created in-thread
        print(f"[ChatSweeper] started (every {self.sweep_interval_seconds:.0f}s, "
              f"ports {self.cdp_ports}, background page, stands down during meetings)")
        while self.running:
            try:
                if not self.is_busy():
                    total = 0
                    for port in self.cdp_ports:
                        if not self.running or self.is_busy():
                            break
                        total += await self._sweep_port(port)
                    self.stats["sweeps"] += 1
                    if total:
                        print(f"[ChatSweeper] sweep #{self.stats['sweeps']}: +{total} new messages")
                    self._save_seen()
            except Exception as e:
                self.stats["errors"] += 1
                print(f"[ChatSweeper] sweep error: {e}")
            slept = 0.0
            while self.running and slept < self.sweep_interval_seconds:
                await asyncio.sleep(2.0)
                slept += 2.0
        await self._teardown()

    async def _teardown(self):
        for page in list(self._pages.values()):
            try:
                await page.close()
            except Exception:
                pass
        self._pages.clear()
        if self._pw is not None:
            try:
                await self._pw.stop()
            except Exception:
                pass
            self._pw = None

    def stop(self):
        self.running = False
        self._save_seen()

    def get_status(self) -> dict:
        return {"running": self.running, "pages": list(self._pages.keys()), **self.stats}


async def _main():
    """Standalone test: one sweep per port, print stats."""
    sweeper = TeamsChatSweeper(sweep_interval_seconds=9999)
    sweeper.running = True
    sweeper.db = SourcesDB(_DB_PATH)
    for port in sweeper.cdp_ports:
        n = await sweeper._sweep_port(port)
        print(f"port {port}: +{n} new")
    sweeper._save_seen()
    await sweeper._teardown()
    print(json.dumps(sweeper.get_status(), indent=2))


if __name__ == "__main__":
    asyncio.run(_main())
