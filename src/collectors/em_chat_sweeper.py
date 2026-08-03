#!/usr/bin/env python3
"""EM Teams chat sweeper — PAGE-LEVEL CDP edition.

WHY SEPARATE FROM THE Workspace WATCHER: Playwright connect_over_cdp HANGS on the EM
Chrome (busy multi-tab browser: Confluence/Jira/Bitbucket/Teams) because it
attaches to every target. This sweeper uses the raw page-level CDP driver
(browser/page_cdp.py) which talks to ONE page at a time and never hangs, with
REAL clicks via Input.dispatchMouseEvent.

Captures 1:1 + group chats. Stores to SourcesDB tagged tenant="EM". Runs in its
OWN minimized window (never the user's visible EM tab). Stands down during
meetings and outside active hours. Incremental (high-water per chat) + deduped.
"""
import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from browser.page_cdp import create_page, close_page, PageCDP  # noqa: E402
from browser.teams_login import login_state  # noqa: E402
from storage.sources_db import SourcesDB  # noqa: E402

_BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_DB_PATH = os.path.join(_BASE, "data", "sources.db")
_STATE = Path(_BASE) / "data" / "em_chat"
_SEEN_FILE = _STATE / "seen.json"
_HW_FILE = _STATE / "high_water.json"

# --- JS run via page-level CDP (self-invoking expressions) -------------------
ENUM_CHATS = r"""(() => {
  const out = [];
  document.querySelectorAll('[role="treeitem"]').forEach(el => {
    const it = el.getAttribute('data-item-type') || '';
    if (it !== 'chat' && it !== 'muted-chat') return;
    const v = el.getAttribute('data-fui-tree-item-value') || '';
    if (!v) return;
    out.push({value: v, text: (el.innerText||'').replace(/\s+/g,' ').trim().slice(0,90)});
  });
  return out;
})()"""

CENTER_BY_VALUE = r"""(v) => {
  const el = [...document.querySelectorAll('[role="treeitem"]')]
    .find(e => e.getAttribute('data-fui-tree-item-value') === v);
  if (!el) return null;
  el.scrollIntoView({block:'center'});
  const r = el.getBoundingClientRect();
  if (r.width===0 && r.height===0) return null;
  return {x: r.left + r.width/2, y: r.top + Math.min(r.height/2, 18)};
}"""

# Proven Workspace extraction logic (carries author across grouped messages).
EXTRACT_MESSAGES = r"""(() => {
  const messages = [];
  const seen = new Set();
  const authorTimeMap = [];
  document.querySelectorAll('[data-tid="message-author-name"]').forEach(authorEl => {
    const rect = authorEl.getBoundingClientRect();
    const name = (authorEl.innerText || '').trim();
    let timeEl = null, parent = authorEl.parentElement;
    for (let i = 0; i < 5 && parent; i++) {
      timeEl = parent.querySelector('time[datetime]');
      if (timeEl) break;
      parent = parent.parentElement;
    }
    if (name) authorTimeMap.push({name, top: rect.top, time: timeEl ? (timeEl.getAttribute('datetime')||'') : ''});
  });
  authorTimeMap.sort((a,b) => a.top - b.top);
  document.querySelectorAll('[data-tid="chat-pane-message"]').forEach(msg => {
    const rect = msg.getBoundingClientRect();
    let text = (msg.innerText || '').trim();
    if (!text) return;
    let sender = 'Unknown', time = '';
    for (let i = authorTimeMap.length - 1; i >= 0; i--) {
      if (authorTimeMap[i].top <= rect.top + 50) { sender = authorTimeMap[i].name; time = authorTimeMap[i].time; break; }
    }
    text = text.replace(/\d+ Like reactions?\.?/gi, '').replace(/^Edited\.?\s*/i, '').trim();
    const key = sender + ':' + text.substring(0,100);
    if (seen.has(key)) return;
    seen.add(key);
    if (text.length < 3) return;
    messages.push({sender, text: text.substring(0,2000), time, top: rect.top});
  });
  messages.sort((a,b) => a.top - b.top);
  return messages;
})()"""


def _signal(text):
    """Volatile-time-stripped change signal for dirty detection."""
    t = (text or "").lower()
    t = re.sub(r"\b\d+\s*(m|h|min|mins|hour|hours|minute|minutes|d|day|days)\b", "", t)
    t = re.sub(r"\b(just now|yesterday|today|now)\b", "", t)
    return re.sub(r"\s+", " ", t).strip()


def _parse_ts(s):
    if not s:
        return datetime.now()
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).replace(tzinfo=None)
    except Exception:
        return datetime.now()


def _name_token(name):
    """First significant word of a chat/channel name — used to VERIFY the right
    target opened (its name shows up in document.title)."""
    for w in re.split(r"[,\s]+", (name or "").strip()):
        if len(w) > 2:
            return w
    return ""


def _verify_title(token):
    tok = (token or "").lower().replace('"', "").replace("\\", "")
    return f'document.title.toLowerCase().includes("{tok}")'


# --- channel JS ---
ENUM_CHANNELS = r"""(() => {
  const o=[];
  document.querySelectorAll('[role="treeitem"]').forEach(el => {
    if ((el.getAttribute('data-item-type')||'') !== 'channel') return;
    const v = el.getAttribute('data-fui-tree-item-value')||''; if (!v) return;
    o.push({value:v, text:(el.innerText||'').replace(/\s+/g,' ').trim().slice(0,60)});
  });
  return o;
})()"""

THREAD_BTN_COUNT = (r"""[...document.querySelectorAll('button,[role="button"]')]"""
                    r""".filter(x=>/\d+\s*repl(y|ies)/i.test(x.innerText||'')).length""")

THREAD_OPEN_VERIFY = '!!document.querySelector(\'[data-tid="thread-details-header"]\')'

# Real chat title from the open chat header (list rows often render only an
# "Unread" badge with no name — same issue fixed on Workspace 2026-06-11).
EM_HEADER = r"""(() => {
  const c=document.querySelector('[id*="chat-header"]');
  if(c){const t=(c.innerText||'').trim().split('\n')[0]; if(t) return t.slice(0,90);}
  const h=document.querySelector('h2');
  if(h&&(h.innerText||'').trim()) return h.innerText.trim().slice(0,90);
  return '';
})()"""

# Name-agnostic "a chat actually rendered" check — used to open rows whose list
# name is unusable ("Unread"/blank) so they are NOT skipped (their real name is
# then resolved from EM_HEADER after opening).
GENERIC_OPEN_VERIFY = ('(!!document.querySelector(\'[id*="chat-header"]\')'
                       ' || !!document.querySelector(\'[data-tid="chat-pane-message"]\'))')

CLICK_NTH_THREAD = r"""(i) => {
  const b=[...document.querySelectorAll('button,[role="button"]')]
    .filter(x=>/\d+\s*repl(y|ies)/i.test(x.innerText||''))[i];
  if(!b) return false;
  b.scrollIntoView({block:'center',behavior:'instant'});
  const r=b.getBoundingClientRect(); const cx=r.left+r.width/2, cy=r.top+r.height/2;
  const f=(t,C)=>b.dispatchEvent(new C(t,{bubbles:true,cancelable:true,view:window,clientX:cx,clientY:cy,button:0,buttons:1,pointerId:1,isPrimary:true}));
  f('pointerover',PointerEvent);f('pointerdown',PointerEvent);f('mousedown',MouseEvent);
  f('pointerup',PointerEvent);f('mouseup',MouseEvent);f('click',MouseEvent);
  return true;
}"""


class EMChatSweeper:
    def __init__(self, port: int = 9223, beacon_interval_seconds: float = 60,
                 is_busy: Optional[Callable[[], bool]] = None,
                 on_alarm: Optional[Callable[[str, str], None]] = None,
                 channel_targets=None, channel_every: int = 5):
        self.port = port
        self.beacon = float(beacon_interval_seconds)
        self.is_busy = is_busy or (lambda: False)
        self.on_alarm = on_alarm
        # Channels to sweep (substring match on channel name). Each channel's
        # threads + expanded reply trees are captured every `channel_every` cycles.
        self.channel_targets = channel_targets or ["Developer Discussion", "Workspace and EM Leads"]
        self.channel_every = max(1, int(channel_every))
        self._cycle_count = 0
        self.running = False
        self.tid = None
        self.cdp: Optional[PageCDP] = None
        self.db: Optional[SourcesDB] = None
        _STATE.mkdir(parents=True, exist_ok=True)
        self._seen = set(self._load(_SEEN_FILE, []))
        self._hw = self._load(_HW_FILE, {})           # chat_value -> last ts iso
        self._last_sig = {}                            # chat_value -> last signal
        self._last_login_alarm = 0.0                   # throttle sign-out alerts
        self.login_state = "unknown"                   # last known EM login state
        self.stats = {"beacons": 0, "new": 0, "errors": 0, "chats_seen": 0}

    # ---- persistence -------------------------------------------------------
    @staticmethod
    def _load(path, default):
        try:
            return json.loads(Path(path).read_text())
        except Exception:
            return default

    def _save(self):
        try:
            _SEEN_FILE.write_text(json.dumps(list(self._seen)[-60000:]))
            _HW_FILE.write_text(json.dumps(self._hw))
        except Exception:
            pass

    @staticmethod
    def _hash(value, sender, ts, text):
        return hashlib.sha256(f"EM|{value}|{sender}|{ts}|{text}".encode("utf-8")).hexdigest()

    # ---- page lifecycle (own minimized window, recreate if dead) -----------
    def _page_alive(self):
        if not self.cdp:
            return False
        try:
            self.cdp.evaluate("1")
            return True
        except Exception:
            return False

    def _ensure_page(self):
        if self._page_alive():
            return True
        # tear down stale
        try:
            if self.cdp:
                self.cdp.close()
        except Exception:
            pass
        if self.tid:
            close_page(self.port, self.tid)
        self.cdp, self.tid = None, None
        tid, ws = create_page(self.port)
        if not ws:
            return False
        try:
            self.cdp = PageCDP(ws).enable()
            self.tid = tid
        except Exception as e:
            print(f"[EMSweep] page connect failed: {e}")
            return False
        self._wait_chat_tree()
        return True

    def _wait_chat_tree(self):
        """Wait for the chat list to LOAD AND STABILIZE — not just the first item.
        The list is virtualized and renders incrementally; breaking on the first
        chat (the old behaviour) captured a near-empty list of ~1 chat after a
        re-login, missing everything."""
        prev, stable = -1, 0
        for _ in range(45):
            try:
                n = len(self.cdp.evaluate(ENUM_CHATS) or [])
            except Exception:
                n = 0
            if n > 0 and n == prev:
                stable += 1
            else:
                stable = 0
            if n >= 3 and stable >= 2:   # populated + unchanged ~2s => rendered
                return n
            prev = n
            time.sleep(1)
        return prev if prev > 0 else 0

    def _reload_page(self):
        """Force the sweeper's window to reload Teams (recovers a stale window
        after the EM session was signed out then back in), then await the tree."""
        try:
            self.cdp._call("Page.navigate", {"url": "https://teams.microsoft.com/v2/"})
        except Exception:
            return 0
        time.sleep(3)
        return self._wait_chat_tree()

    # ---- one capture of one chat ------------------------------------------
    def _store_messages(self, raw, container, thread_key, kind):
        """Store extracted messages (deduped by hash) tagged with tenant/container/
        thread. Returns count of newly-stored."""
        new = 0
        for m in raw:
            sender = (m.get("sender") or "Unknown").strip()
            text = (m.get("text") or "").strip()
            if not text:
                continue
            ts = _parse_ts(m.get("time", ""))
            h = self._hash(container + "|" + thread_key, sender, ts.isoformat(), text)
            if h in self._seen:
                continue
            try:
                rid = self.db.add_message(
                    source="teams_chat", source_id=h, content_hash=h,
                    sender=sender, text=text, timestamp=ts,
                    metadata={"tenant": "EM", "container": container,
                              "thread_key": thread_key, "kind": kind,
                              "cdp_port": self.port, "v": 3},
                )
            except Exception as e:
                print(f"[EMSweep] store error: {e}")
                rid = None
            self._seen.add(h)
            if rid is not None:
                new += 1
                self.stats["new"] += 1
        return new

    def _capture_chat(self, value, name):
        # Rows that render only "Unread"/blank can't be verified by name token —
        # use a generic "chat rendered" check so they are captured, not skipped.
        token = _name_token(name)
        verify = (_verify_title(token)
                  if token and token.lower() != "unread" else GENERIC_OPEN_VERIFY)
        try:
            if not self.cdp.open_tree_value(value, verify, tries=4):
                return 0
            time.sleep(1.2)
            real_name = name
            try:
                hdr = self.cdp.evaluate(EM_HEADER, timeout=8)
                if hdr and str(hdr).strip().lower() not in ("chat", "unread", ""):
                    real_name = str(hdr).strip()
            except Exception:
                pass
            raw = self.cdp.evaluate(EXTRACT_MESSAGES, timeout=20) or []
        except Exception as e:
            self.stats["errors"] += 1
            print(f"[EMSweep] chat extract error '{name[:30]}': {e}")
            return 0
        n = self._store_messages(raw, real_name, thread_key="__chat__", kind="chat")
        print(f"[EMSweep] capture row='{name[:22]}' opened='{real_name[:22]}' "
              f"raw={len(raw)} new={n}")
        return n

    # ---- channels: threads + expanded reply trees -------------------------
    def _read_channels(self):
        try:
            chans = self.cdp.evaluate(ENUM_CHANNELS) or []
        except Exception:
            return []
        out = []
        for c in chans:
            if any(t.lower() in c["text"].lower() for t in self.channel_targets):
                out.append(c)
        return out

    def _capture_channel(self, value, name):
        verify = _verify_title(_name_token(name))
        if not self.cdp.open_tree_value(value, verify, tries=5):
            print(f"[EMSweep] channel open failed: {name[:30]}")
            return 0
        time.sleep(1.5)
        new = 0
        # 1) thread root posts (topics + any non-threaded messages)
        try:
            new += self._store_messages(self.cdp.evaluate(EXTRACT_MESSAGES) or [],
                                        name, thread_key="__root__", kind="channel")
        except Exception:
            pass
        # 2) expand each thread's reply tree
        try:
            nthreads = int(self.cdp.evaluate(THREAD_BTN_COUNT) or 0)
        except Exception:
            nthreads = 0
        for i in range(min(nthreads, 50)):
            if not self.running or self.is_busy():
                break
            try:
                # reset to the channel thread-list, then open the i-th thread
                if not self.cdp.open_tree_value(value, verify, tries=3):
                    break
                time.sleep(1.0)
                self.cdp.call_fn(CLICK_NTH_THREAD, i)
                time.sleep(2.5)
                if not self.cdp.evaluate(THREAD_OPEN_VERIFY):
                    self.cdp.call_fn(CLICK_NTH_THREAD, i)
                    time.sleep(2.5)
                    if not self.cdp.evaluate(THREAD_OPEN_VERIFY):
                        continue
                msgs = self.cdp.evaluate(EXTRACT_MESSAGES, timeout=20) or []
                root = (msgs[0]["text"][:80] if msgs else str(i))
                tkey = hashlib.sha256((name + "|" + root).encode("utf-8")).hexdigest()[:16]
                new += self._store_messages(msgs, name, thread_key=tkey, kind="channel-thread")
            except Exception as e:
                print(f"[EMSweep] thread {i} error in '{name[:20]}': {e}")
                continue
        print(f"[EMSweep] channel '{name[:28]}': {nthreads} threads, +{new} new msgs")
        return new

    def _alert_empty_chats(self):
        """Empty chat list -> figure out WHY and alert actionably (throttled).
        The big one: EM Teams is SIGNED OUT (cached shell shows but no session),
        which must say 'sign in', not 'connected, no chats'."""
        try:
            ls = login_state(self.port).get("state", "unknown")
        except Exception:
            ls = "unknown"
        self.login_state = ls
        now = time.time()
        if now - self._last_login_alarm < 1800:   # at most once / 30 min
            return
        if not self.on_alarm:
            return
        if ls == "logged_out":
            self._last_login_alarm = now
            self.on_alarm("PKA: EM Teams is SIGNED OUT",
                          "EM Teams (port 9223) is signed out — I can't collect EM "
                          "chats until you sign in again. Open the EM Capture Chrome "
                          "and sign in, then capture resumes automatically.")
        elif ls in ("unreachable", "no_tab", "loading"):
            self._last_login_alarm = now
            self.on_alarm("PKA: EM Teams not ready",
                          f"EM Teams isn't capturable right now (state: {ls}). "
                          "Check the EM Capture Chrome / its Teams tab.")
        else:  # logged_in but genuinely no chats (rare)
            self._last_login_alarm = now
            self.on_alarm("PKA: EM chats empty",
                          "Signed in to EM Teams but the chat list came back empty.")

    # ---- one beacon+capture cycle -----------------------------------------
    def sweep_once(self):
        if not self._ensure_page():
            print("[EMSweep] could not establish EM page this cycle")
            return
        try:
            chats = self.cdp.evaluate(ENUM_CHATS, timeout=15) or []
        except Exception as e:
            print(f"[EMSweep] chat-list read failed: {e}")
            return
        self.stats["chats_seen"] = len(chats)
        # DEGRADED-LIST RECOVERY: a stale window (e.g. after the EM session was
        # signed out for a while then back in) can render only 1-2 chats while the
        # account actually has many. Reload once and re-read before trusting it.
        if len(chats) < 3:
            n = self._reload_page()
            try:
                chats = self.cdp.evaluate(ENUM_CHATS, timeout=15) or []
            except Exception:
                pass
            self.stats["chats_seen"] = len(chats)
            if chats:
                print(f"[EMSweep] recovered chat list after reload: {len(chats)} chats")
        if not chats:
            # Empty chat list has TWO very different causes — disambiguate so the
            # alert is actionable instead of a misleading "connected, no chats".
            self._alert_empty_chats()
            return
        # dirty detection: capture first-seen + changed chats
        dirty = []
        for c in chats:
            sig = _signal(c["text"])
            if self._last_sig.get(c["value"]) != sig:
                dirty.append(c)
            self._last_sig[c["value"]] = sig
        total_new = 0
        for c in dirty:
            if not self.running or self.is_busy():
                break
            total_new += self._capture_chat(c["value"], c["text"])
        self.stats["beacons"] += 1
        if dirty:
            print(f"[EMSweep] beacon #{self.stats['beacons']}: {len(dirty)} dirty "
                  f"of {len(chats)} chats, +{total_new} new msgs")

        # Channels (threads + reply trees) on a slower cadence — they're heavier
        # (re-open + expand each thread), so we don't run them every chat beacon.
        self._cycle_count += 1
        if self._cycle_count % self.channel_every == 0:
            for ch in self._read_channels():
                if not self.running or self.is_busy():
                    break
                try:
                    self._capture_channel(ch["value"], ch["text"])
                except Exception as e:
                    print(f"[EMSweep] channel '{ch['text'][:25]}' error: {e}")

        self._save()

    # ---- main loop ---------------------------------------------------------
    def run(self):
        self.running = True
        self.db = SourcesDB(_DB_PATH)
        print(f"[EMSweep] started (page-level CDP, port {self.port}, beacon {self.beacon:.0f}s)")
        while self.running:
            try:
                if not self.is_busy():
                    self.sweep_once()
            except Exception as e:
                self.stats["errors"] += 1
                print(f"[EMSweep] cycle error: {e}")
            slept = 0.0
            while self.running and slept < self.beacon:
                time.sleep(2.0)
                slept += 2.0
        self._teardown()

    def stop(self):
        self.running = False

    def _teardown(self):
        try:
            if self.cdp:
                self.cdp.close()
        except Exception:
            pass
        if self.tid:
            close_page(self.port, self.tid)
        self._save()


# Standalone test: one sweep cycle, no daemon.
if __name__ == "__main__":
    sw = EMChatSweeper()
    sw.db = SourcesDB(_DB_PATH)
    sw.running = True
    sw.sweep_once()
    print("stats:", sw.stats)
    sw._teardown()
