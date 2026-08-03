#!/usr/bin/env python3
"""
Teams Chat Watcher — Chat Capture v2 (signal-driven, per-chat, scalable)

Replaces the v1 full-sweep (teams_chat_sweeper.py). Instead of opening every
chat every cycle, v2:

  BEACON   — one cheap read of the chat list (NO clicking). For each chat it
             computes a change signal (the row's text with volatile relative-
             time tokens stripped) and compares it to the chat's last-seen
             signal in the REGISTRY. Only changed chats become "dirty".
  CAPTURE  — opens ONLY dirty chats (real Playwright click), scrapes, and stores
             only messages newer than that chat's high-water mark.
  SUPERVISOR — reconciles the live chat list with the registry every beacon:
             new threads auto-register a ChatWatcher; vanished ones retire.

Per-chat "ownership" is lightweight STATE (ChatWatcher), not a process — so it
scales to thousands of chats at ~zero cost. Architecture doc:
  docs/CHAT_CAPTURE_V2_ARCHITECTURE.md

Reuses the proven primitives from v1: dedicated background page (no interference
with the user's window), real-click navigation, TeamsMessageScraper extraction,
SourcesDB storage, the meeting stand-down gate, and the fail-loud alarm.

Storage: new messages -> SourcesDB.messages (source="teams_chat").  Local only.
"""

import asyncio
import hashlib
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from playwright.async_api import async_playwright  # noqa: E402
from browser.teams_message_scraper import TeamsMessageScraper  # noqa: E402
from storage.sources_db import SourcesDB  # noqa: E402

_BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_STATE_DIR = Path(_BASE_DIR) / "data" / "teams_chat"
_DB_PATH = os.path.join(_BASE_DIR, "data", "sources.db")
_TEAMS_URL = "https://teams.microsoft.com/v2/"

# Volatile tokens that change without a new message (relative times, clocks,
# weekday/relative-day words, dates). Stripped before hashing the row so a
# ticking "2m ago -> 5m ago" does NOT look like a change, but a new last-message
# preview (or unread badge) DOES.
_VOLATILE_PATTERNS = [
    re.compile(r"\b\d{1,2}:\d{2}\s?(?:am|pm)?\b", re.I),
    re.compile(r"\b\d+\s?(?:m|min|mins|minute|minutes|h|hr|hrs|hour|hours|"
               r"d|day|days|w|wk|wks|week|weeks|mo|month|months|y|yr|yrs|year|years)\b", re.I),
    re.compile(r"\b(?:now|just now|yesterday|today|mon|tue|wed|thu|fri|sat|sun|"
               r"monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", re.I),
    re.compile(r"\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b"),
    re.compile(r"\b\d{1,2}\s?(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*\b", re.I),
    re.compile(r"\bago\b", re.I),  # strip trailing "ago" from "N hours ago" style stamps
]


def _signal_of(raw_row_text: str) -> str:
    """Stable change-signal for a chat row: its text minus volatile time tokens."""
    s = raw_row_text or ""
    for pat in _VOLATILE_PATTERNS:
        s = pat.sub(" ", s)
    s = re.sub(r"\s+", " ", s).strip().lower()
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


class ChatRegistry:
    """Persistent per-chat state. One ChatWatcher record per thread.

    record = {
        name, signal (last-seen change signal hash),
        last_captured_ts (ISO high-water mark), last_captured_at (ISO),
        state (clean|dirty|error), errors (int)
    }
    """

    def __init__(self, path: Path):
        self.path = path
        self.data: Dict[str, dict] = {}
        self._load()

    def _load(self):
        try:
            if self.path.exists():
                self.data = json.load(open(self.path))
        except Exception:
            self.data = {}
        # SELF-HEAL on startup: revive error/retired chats so they are re-attempted
        # (keep their high-water mark). Prevents a degraded registry from
        # permanently skipping chats. (Root-caused 2026-06-11.)
        for rec in self.data.values():
            if rec.get("state") in ("error", "retired"):
                rec["state"] = "new"
                rec["errors"] = 0
            rec["absent"] = 0

    def save(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = str(self.path) + ".tmp"
            json.dump(self.data, open(tmp, "w"))
            os.replace(tmp, self.path)
        except Exception:
            pass

    _RETIRE_AFTER = 20   # consecutive beacons absent before retiring (~20 min)

    def reconcile(self, current_keys: List[str]) -> tuple:
        """Add new chats; retire a chat ONLY after sustained absence (not a single
        miss — the chat list re-orders / lazy-renders, so a one-beacon absence is
        normal and must NOT retire a live chat)."""
        cur = set(current_keys)
        known = set(self.data.keys())
        new = cur - known
        for k in new:
            self.data[k] = {
                "name": "", "signal": None, "last_captured_ts": None,
                "last_captured_at": None, "state": "new", "errors": 0, "absent": 0,
            }
        retired = []
        for k in known:
            rec = self.data[k]
            if k in cur:
                rec["absent"] = 0
            else:
                rec["absent"] = rec.get("absent", 0) + 1
                if rec["absent"] >= self._RETIRE_AFTER and rec.get("state") != "retired":
                    rec["state"] = "retired"
                    retired.append(k)
        return (list(new), retired)

    def is_dirty(self, key: str, new_signal: str) -> bool:
        rec = self.data.get(key)
        if rec is None:
            return True               # unknown -> capture
        if rec.get("signal") != new_signal:
            return True               # row changed -> new content
        return False

    def update_signal(self, key: str, name: str, signal: str):
        rec = self.data.setdefault(key, {"errors": 0})
        rec["name"] = name or rec.get("name", "")
        rec["signal"] = signal

    def high_water(self, key: str) -> Optional[datetime]:
        rec = self.data.get(key) or {}
        ts = rec.get("last_captured_ts")
        if ts:
            try:
                return datetime.fromisoformat(ts)
            except Exception:
                return None
        return None

    def mark_captured(self, key: str, newest_ts: Optional[datetime]):
        rec = self.data.setdefault(key, {"errors": 0})
        if newest_ts is not None:
            cur = rec.get("last_captured_ts")
            if cur is None or newest_ts.isoformat() > cur:
                rec["last_captured_ts"] = newest_ts.isoformat()
        rec["last_captured_at"] = datetime.now().isoformat()
        rec["state"] = "clean"
        rec["errors"] = 0

    def mark_error(self, key: str):
        rec = self.data.setdefault(key, {"errors": 0})
        rec["errors"] = rec.get("errors", 0) + 1
        rec["state"] = "error"

    def counts(self) -> dict:
        states: Dict[str, int] = {}
        for r in self.data.values():
            states[r.get("state", "?")] = states.get(r.get("state", "?"), 0) + 1
        return {"total": len(self.data), **states}


class TeamsChatWatcher:
    """v2 chat capture: beacon-driven, per-chat, incremental."""

    _CHAT_TYPES = ("chat", "muted-chat")
    # Beacon read: per real chat, return stable key + name + raw row text +
    # aria-label (covers unread/“N new” phrasing where present). No clicking.
    _BEACON_JS = """
    (types) => [...document.querySelectorAll('[role="treeitem"]')]
        .filter(el => types.includes(el.getAttribute('data-item-type')))
        .map(el => ({
            value: el.getAttribute('data-fui-tree-item-value') || '',
            name: (el.innerText || '').trim().split('\\n')[0].slice(0, 80),
            raw: (el.innerText || '').slice(0, 400),
            aria: (el.getAttribute('aria-label') || '').slice(0, 200)
        }))
        .filter(c => c.value)
        .slice(0, 500)
    """
    _FIND_CHAT_JS = """
    (value) => [...document.querySelectorAll('[role="treeitem"]')]
        .find(e => e.getAttribute('data-fui-tree-item-value') === value) || null
    """
    # Read the OPEN chat's real title from its header. The list row often renders
    # just an "Unread" badge (no name), so the reliable name is the open-chat
    # header (validated: <h2> / [id*="chat-header"] = the chat title).
    _HEADER_JS = """
    () => {
        const c = document.querySelector('[id*="chat-header"]');
        if (c) { const t = (c.innerText||'').trim().split('\\n')[0]; if (t) return t.slice(0,90); }
        const h = document.querySelector('h2');
        if (h && (h.innerText||'').trim()) return h.innerText.trim().slice(0,90);
        return '';
    }
    """
    # ROCK-SOLID COMPLETENESS: chats are grouped under collapsible folders
    # (Favorites, Dev Team, Chats, Muted). A COLLAPSED folder removes its chats
    # from the DOM entirely → the beacon would silently miss them. So before every
    # read we expand any collapsed chat folder. Returns how many we expanded.
    _EXPAND_FOLDERS_JS = """
    () => {
        const FOLDER_TYPES = ['custom-folder','chats','muted-chats','favorites','slice'];
        const collapsed = [...document.querySelectorAll('[role="treeitem"][aria-expanded="false"]')]
            .filter(e => FOLDER_TYPES.includes(e.getAttribute('data-item-type')));
        collapsed.forEach(e => { try { e.click(); } catch (_) {} });
        return collapsed.length;
    }
    """

    def __init__(
        self,
        cdp_ports: Optional[List[int]] = None,
        beacon_interval_seconds: float = 60.0,
        safety_sweep_seconds: float = 3 * 3600,   # full re-check backstop
        max_capture_per_cycle: int = 60,
        scroll_loads: int = 1,
        is_busy: Optional[Callable[[], bool]] = None,
        on_alarm: Optional[Callable[[str, str], None]] = None,
        shadow: bool = False,                      # log-only validation mode
    ):
        self.cdp_ports = cdp_ports or [9222, 9222]
        self.beacon_interval_seconds = beacon_interval_seconds
        self.safety_sweep_seconds = safety_sweep_seconds
        self.max_capture_per_cycle = max_capture_per_cycle
        self.scroll_loads = scroll_loads
        self.is_busy = is_busy or (lambda: False)
        self.on_alarm = on_alarm or (lambda t, m: None)
        self.shadow = shadow

        self.running = False
        self.db: Optional[SourcesDB] = None
        self._pw = None
        self._browsers: dict = {}
        self._pages: dict = {}
        self._extractor = TeamsMessageScraper()

        _STATE_DIR.mkdir(parents=True, exist_ok=True)
        self._registry = ChatRegistry(_STATE_DIR / "registry.json")
        self._seen_file = _STATE_DIR / "seen_hashes.json"
        self._seen: set = self._load_seen()
        self._last_safety = 0.0
        self.stats = {"beacons": 0, "dirty_total": 0, "captured_chats": 0,
                      "messages_new": 0, "errors": 0}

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

    # ---- background page lifecycle (reused from v1) ------------------------
    async def _get_page(self, port: int):
        page = self._pages.get(port)
        if page is not None:
            try:
                await page.evaluate("1")
                return page
            except Exception:
                self._pages.pop(port, None)
        if self._pw is None:
            self._pw = await async_playwright().start()
        try:
            browser = self._browsers.get(port)
            if browser is None or not browser.is_connected():
                # Fail FAST if a port is down — default is 180s, which stalls the
                # whole loop (observed live when the ECS Chrome was unhealthy).
                browser = await self._pw.chromium.connect_over_cdp(
                    f"http://127.0.0.1:{port}", timeout=10000
                )
                self._browsers[port] = browser
            if not browser.contexts:
                return None
            ctx = browser.contexts[0]
            # Open the sweeper's page in its OWN window (newWindow) and MINIMIZE it,
            # so it never shows as a tab in the user's working window. Same logged-in
            # browser (no second SSO login) — just tucked away in the Dock.
            before = set(ctx.pages)
            page = None
            try:
                cdp = await browser.new_browser_cdp_session()
                created = await cdp.send("Target.createTarget",
                                         {"url": _TEAMS_URL, "newWindow": True})
                target_id = created.get("targetId")
                try:
                    wi = await cdp.send("Browser.getWindowForTarget",
                                        {"targetId": target_id})
                    await cdp.send("Browser.setWindowBounds",
                                   {"windowId": wi["windowId"],
                                    "bounds": {"windowState": "minimized"}})
                except Exception as we:
                    print(f"[WatcherV2] minimize failed (continuing): {we}")
                for _ in range(40):
                    new_pages = [p for p in ctx.pages if p not in before]
                    if new_pages:
                        page = new_pages[0]
                        break
                    await asyncio.sleep(0.25)
            except Exception as ce:
                print(f"[WatcherV2] new-window create failed, fallback to tab: {ce}")
                page = None
            if page is None:
                page = await ctx.new_page()
                await page.goto(_TEAMS_URL, wait_until="domcontentloaded", timeout=30000)
            else:
                try:
                    await page.wait_for_load_state("domcontentloaded", timeout=30000)
                except Exception:
                    pass
            self._pages[port] = page
            return page
        except Exception as e:
            print(f"[WatcherV2] connect/new_page failed on :{port}: {e}")
            return None

    async def _read_chat_list(self, page) -> List[dict]:
        """Beacon read — chat list rows. Expands any collapsed chat folders first
        (completeness), then reads. Retries for lazy load."""
        # Expand collapsed folders (a couple of passes — expanding can reveal more).
        for _ in range(3):
            try:
                n = await page.evaluate(self._EXPAND_FOLDERS_JS)
            except Exception:
                n = 0
            if not n:
                break
            await asyncio.sleep(1.2)
        for _ in range(4):
            if not self.running or self.is_busy():
                return []
            try:
                rows = await page.evaluate(self._BEACON_JS, list(self._CHAT_TYPES))
            except Exception:
                rows = []
            if rows:
                return rows
            await asyncio.sleep(5)
        return []

    async def _open_by_value(self, page, value: str) -> bool:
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

    async def _capture_chat(self, page, key: str, name: str, port: int) -> int:
        """Open a dirty chat, store only messages newer than the high-water mark."""
        if not await self._open_by_value(page, key):
            self._registry.mark_error(key)
            return 0
        await asyncio.sleep(1.5)
        # Resolve the REAL chat name from the open chat header (the list row may
        # show only "Unread"). Use it so messages are filed under the right chat.
        real_name = name
        try:
            hdr = await page.evaluate(self._HEADER_JS)
            if hdr and hdr.strip().lower() not in ("chat", "unread", ""):
                real_name = hdr.strip()
        except Exception:
            pass
        try:
            if self.scroll_loads > 0:
                try:
                    await self._extractor._scroll_to_load_more(page, self.scroll_loads)
                except Exception:
                    pass
            raw = await self._extractor._extract_visible_messages(page)
        except Exception as e:
            self.stats["errors"] += 1
            self._registry.mark_error(key)
            print(f"[WatcherV2] extract error '{name}': {e}")
            return 0

        hw = self._registry.high_water(key)
        new_count = 0
        newest = hw
        for m in raw:
            sender = (m.get("sender") or "Unknown").strip()
            text = (m.get("text") or "").strip()
            if not text:
                continue
            ts = self._extractor._parse_timestamp(m.get("time", "")) or datetime.now()
            # incremental: skip anything at/older than the high-water mark
            if hw is not None and ts <= hw:
                continue
            h = self._hash(key, sender, ts.isoformat(), text)
            if h in self._seen:
                continue
            rid = self.db.add_message(
                source="teams_chat", source_id=h, content_hash=h,
                sender=sender, text=text, timestamp=ts,
                metadata={"chat_name": real_name, "chat_key": key,
                          "cdp_port": port, "v": 3},
            )
            self._seen.add(h)
            if newest is None or ts > newest:
                newest = ts
            if rid is not None:
                new_count += 1
                self.stats["messages_new"] += 1
        self._registry.mark_captured(key, newest)
        # remember the real name on the registry record for visibility
        if real_name and real_name != name:
            self._registry.data.setdefault(key, {})["name"] = real_name
        # diagnostic: target row vs actually-opened chat vs message yield — pins
        # down any "+0 new" (e.g. open didn't switch chat) on the next observation.
        print(f"[WatcherV2] capture row='{name[:24]}' opened='{real_name[:24]}' "
              f"raw={len(raw)} new={new_count}")
        return new_count

    # ---- one beacon+capture cycle for one profile --------------------------
    async def _cycle_port(self, port: int, force_all: bool = False) -> dict:
        page = await self._get_page(port)
        if page is None:
            return {"dirty": 0, "captured": 0, "new": 0}
        rows = await self._read_chat_list(page)
        if not rows:
            self.on_alarm("PKA: chat beacon found no chats",
                          f"Connected to Teams on :{port} but chat list stayed empty.")
            return {"dirty": 0, "captured": 0, "new": 0}

        # supervisor: register new / retire gone
        self._registry.reconcile([r["value"] for r in rows])

        # beacon: compute dirty set
        dirty = []
        for r in rows:
            sig = _signal_of((r.get("raw", "") + " " + r.get("aria", "")))
            if force_all or self._registry.is_dirty(r["value"], sig):
                dirty.append((r["value"], r.get("name", ""), sig))
            else:
                # keep name fresh even when clean
                self._registry.update_signal(r["value"], r.get("name", ""),
                                             self._registry.data[r["value"]].get("signal"))

        self.stats["dirty_total"] += len(dirty)
        new_total = 0
        captured = 0
        if self.shadow:
            names = [d[1] for d in dirty][:15]
            print(f"[WatcherV2:SHADOW :{port}] beacon: {len(rows)} chats, "
                  f"{len(dirty)} dirty -> would capture: {names}")
            # in shadow we still record signals so subsequent diffs are meaningful
            for key, name, sig in dirty:
                self._registry.update_signal(key, name, sig)
        else:
            for key, name, sig in dirty[: self.max_capture_per_cycle]:
                if not self.running or self.is_busy():
                    break
                try:
                    n = await self._capture_chat(page, key, name, port)
                    new_total += n
                    captured += 1
                    self._registry.update_signal(key, name, sig)  # signal advances only after capture
                except Exception as e:
                    self.stats["errors"] += 1
                    self._registry.mark_error(key)
                    print(f"[WatcherV2] chat '{name}' error: {e}")
        return {"dirty": len(dirty), "captured": captured, "new": new_total, "chats": len(rows)}

    # ---- continuous loop ---------------------------------------------------
    async def run(self):
        self.running = True
        self.db = SourcesDB(_DB_PATH)
        import time as _t
        self._last_safety = _t.time()
        mode = "SHADOW (log-only)" if self.shadow else "ACTIVE"
        print(f"[WatcherV2] started [{mode}] beacon every {self.beacon_interval_seconds:.0f}s, "
              f"ports {self.cdp_ports}, registry={self._registry.counts()}")
        was_busy = False
        while self.running:
            try:
                busy = self.is_busy()
                if not busy:
                    # Catch-up: if we were gated (off-hours) and just resumed, force a
                    # FULL sweep so any messages sent during the gap are recovered
                    # (high-water-mark incremental, so no duplicates).
                    force_all = (was_busy or
                                 (_t.time() - self._last_safety) >= self.safety_sweep_seconds)
                    if force_all:
                        self._last_safety = _t.time()
                    agg = {"dirty": 0, "captured": 0, "new": 0}
                    for port in self.cdp_ports:
                        if not self.running or self.is_busy():
                            break
                        r = await self._cycle_port(port, force_all=force_all)
                        for k in agg:
                            agg[k] += r.get(k, 0)
                    self.stats["beacons"] += 1
                    self.stats["captured_chats"] += agg["captured"]
                    tag = " [SAFETY-SWEEP]" if force_all else ""
                    if agg["dirty"] or force_all:
                        print(f"[WatcherV2] beacon #{self.stats['beacons']}{tag}: "
                              f"{agg['dirty']} dirty, captured {agg['captured']} chats, "
                              f"+{agg['new']} new msgs")
                    self._registry.save()
                    self._save_seen()
                was_busy = busy
            except Exception as e:
                self.stats["errors"] += 1
                print(f"[WatcherV2] cycle error: {e}")
            slept = 0.0
            while self.running and slept < self.beacon_interval_seconds:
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
        self._registry.save()
        self._save_seen()

    def get_status(self) -> dict:
        return {"running": self.running, "shadow": self.shadow,
                "registry": self._registry.counts(), **self.stats}


async def _main():
    """Standalone validation: run N beacon cycles (default 2), print stats.

    Usage: python src/collectors/teams_chat_watcher.py [cycles] [--capture]
      default = shadow (no writes); pass --capture to actually store.
    """
    cycles = 2
    capture = "--capture" in sys.argv
    for a in sys.argv[1:]:
        if a.isdigit():
            cycles = int(a)
    w = TeamsChatWatcher(beacon_interval_seconds=0, shadow=not capture)
    w.running = True
    w.db = SourcesDB(_DB_PATH)
    for i in range(cycles):
        print(f"\n===== cycle {i+1}/{cycles} (mode={'capture' if capture else 'shadow'}) =====")
        for port in w.cdp_ports:
            r = await w._cycle_port(port, force_all=(i == 0 and capture))
            print(f"  port {port}: {r}")
        w._registry.save(); w._save_seen()
        if i < cycles - 1:
            await asyncio.sleep(20)
    await w._teardown()
    print("\nSTATUS:", json.dumps(w.get_status(), indent=2))


if __name__ == "__main__":
    asyncio.run(_main())
