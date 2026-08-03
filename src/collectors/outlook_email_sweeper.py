#!/usr/bin/env python3
"""Outlook (Workspace) email sweeper — READ-ONLY Chrome-tab scrape.

WHY THIS DESIGN:
  * No API key for email — Outlook web is open as a tab in the Workspace Chrome
    (:9222). We read its DOM via the page-level CDP driver (browser/page_cdp.py),
    the same robust per-page approach used for EM chats.
  * STRICTLY READ-ONLY. Clicking a message in Outlook marks it READ, which would
    corrupt the user's inbox triage — so this sweeper NEVER clicks a message. It
    reads the message-list rows (role=option: sender + subject + time + preview +
    read-state, all in the aria-label, + a stable data-convid) and, when the user
    has a message open, the reading-pane body. Full bodies therefore accrue for
    mail the user has already opened; for the rest we keep the rich preview.
  * Attaches to the EXISTING Outlook tab (never opens a new window) and only
    evaluates JS — it does not scroll or move the user's view in continuous mode.
  * Tenant = Workspace (email is Workspace-only in the two-tenant model).

Stores into SourcesDB messages table with source="email". Stands down during
meetings + outside active hours (passed in via is_busy). Incremental + deduped.
"""
import hashlib
import json
import os
import re
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from browser.page_cdp import PageCDP  # noqa: E402
from storage.sources_db import SourcesDB  # noqa: E402

_BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_DB_PATH = os.path.join(_BASE, "data", "sources.db")
_STATE = Path(_BASE) / "data" / "outlook_email"
_SEEN_FILE = _STATE / "seen.json"

# Leading aria-label flag tokens to strip to isolate sender+subject.
_FLAGS = ("Unread", "Read", "Collapsed", "Expanded", "Important", "Replied",
          "Forwarded", "Flagged", "Has attachments", "External sender",
          "Draft", "Pinned", "Mentioned", "Snoozed")
# time token: "10:50 AM", "Thu 6:07 PM", "Thu 4:27 PM", "6/4/2026", "Mon 9:07 AM"
_TIME_RE = re.compile(
    r"((?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\s+)?(\d{1,2}:\d{2}\s?[AP]M|\d{1,2}/\d{1,2}/\d{2,4})")
_PUA = re.compile(r"[-]")  # icon glyphs (private-use area)

# --- list extraction (single snapshot; retried in python if empty) ----------
READ_LIST = r"""(() => {
  const out = [];
  document.querySelectorAll('div[role=option]').forEach(o => {
    const aria = (o.getAttribute('aria-label') || '').trim();
    if (!aria) return;
    const host = o.matches('[data-convid]') ? o : o.closest('[data-convid]');
    const convid = host ? host.getAttribute('data-convid') : null;
    // Structured fields from distinct DOM spans (robust to obfuscated classes):
    // sender = span whose title has '@'; time = span whose title looks like a date;
    // subject = the no-title text span between sender and time; preview = after time.
    const BADGE = /^(External|External sender|Important|Replied|Forwarded|Flagged|Draft|Pinned|Mentioned|Snoozed|Has attachments|Unread|Read|Collapsed|Expanded)$/i;
    const spans = [...o.querySelectorAll('span')].filter(e => e.childElementCount === 0);
    let sender = '', email = '', subject = '', time = '', preview = '', sIdx = -1, tIdx = -1;
    spans.forEach((e, i) => {
      const t = (e.innerText || '').trim();
      const ti = e.getAttribute('title') || '';
      if (!sender && ti.includes('@')) { sender = t; email = ti; sIdx = i; }
      if (!time && /\d{1,2}:\d{2}\s?[AP]M/i.test(ti)) { time = t; tIdx = i; }
    });
    // subject = first non-badge no-title text span between sender and time.
    // Only trust DOM order when we have the sender (@-title) anchor; otherwise
    // leave empty so the caller falls back to the aria-label parse.
    if (sIdx >= 0) for (let i = sIdx + 1; i < spans.length; i++) {
      if (tIdx >= 0 && i >= tIdx) break;
      const t = (spans[i].innerText || '').trim();
      const ti = spans[i].getAttribute('title') || '';
      if (t && !ti && t.length > 1 && !/^[A-Z]{2}$/.test(t) && !BADGE.test(t)) { subject = t; break; }
    }
    if (tIdx >= 0) for (let i = tIdx + 1; i < spans.length; i++) {
      const t = (spans[i].innerText || '').trim();
      if (t) { preview = t; break; }
    }
    out.push({convid, aria, unread: /^Unread\b/.test(aria),
              sender, email, subject, time, preview});
  });
  return out;
})()"""

# --- reading-pane body (whatever message the USER currently has open) --------
READ_OPEN = r"""(() => {
  const rp = document.querySelector('div[aria-label*="Reading"]');
  if (!rp) return null;
  const host = rp.querySelector('[data-convid]');
  const convid = host ? host.getAttribute('data-convid') : null;
  // subject heading
  const h = rp.querySelector('[role=heading], h1');
  const subject = h ? (h.innerText||'').replace(/\s+/g,' ').trim().slice(0,200) : '';
  // sender email if exposed
  const fr = rp.querySelector('span[title*="@"], a[title*="@"]');
  const from = fr ? (fr.getAttribute('title')||fr.innerText||'').trim().slice(0,120) : '';
  // body: the message body container if we can find it, else the whole pane text
  let bodyEl = rp.querySelector('div[aria-label="Message body"]')
            || rp.querySelector('[id*="UniqueMessageBody"]');
  let body = bodyEl ? (bodyEl.innerText||'') : (rp.innerText||'');
  body = body.replace(/\s+\n/g,'\n').replace(/[ \t]{2,}/g,' ').trim().slice(0,8000);
  return {convid, subject, from, body};
})()"""


def _clean(s):
    return _PUA.sub("", s or "").replace("​", "").strip()


def _parse_aria(aria):
    """Split a list-row aria-label into {unread, time, header, preview}.
    header = sender + subject (kept together — not reliably separable); preview =
    the snippet after the timestamp. Whole thing is the searchable content."""
    a = _clean(aria)
    unread = a.startswith("Unread")
    # strip leading flag tokens
    changed = True
    while changed:
        changed = False
        for f in _FLAGS:
            if a.startswith(f + " "):
                a = a[len(f) + 1:]
                changed = True
    m = _TIME_RE.search(a)
    if m:
        header = a[:m.start()].strip(" -|")
        time_s = (m.group(0) or "").strip()
        preview = a[m.end():].strip()
    else:
        header, time_s, preview = a, "", ""
    return {"unread": unread, "time": time_s, "header": header[:300], "preview": preview[:600]}


def _signal(parsed):
    """Volatile-free change signal for a list row (header + preview, time stripped)."""
    return re.sub(r"\s+", " ", (parsed["header"] + " " + parsed["preview"]).lower()).strip()


class OutlookEmailSweeper:
    def __init__(self, port: int = 9222, beacon_interval_seconds: float = 90,
                 is_busy: Optional[Callable[[], bool]] = None,
                 on_alarm: Optional[Callable[[str, str], None]] = None):
        self.port = port
        self.beacon = float(beacon_interval_seconds)
        self.is_busy = is_busy or (lambda: False)
        self.on_alarm = on_alarm
        self.running = False
        self.cdp: Optional[PageCDP] = None
        self.db: Optional[SourcesDB] = None
        _STATE.mkdir(parents=True, exist_ok=True)
        self._seen = set(self._load(_SEEN_FILE, []))
        self._last_sig = {}        # convid -> last list signal
        self.stats = {"beacons": 0, "new_list": 0, "new_body": 0, "rows": 0, "errors": 0}

    # ---- persistence -------------------------------------------------------
    @staticmethod
    def _load(path, default):
        try:
            return json.loads(Path(path).read_text())
        except Exception:
            return default

    def _save(self):
        try:
            _SEEN_FILE.write_text(json.dumps(list(self._seen)[-80000:]))
        except Exception:
            pass

    @staticmethod
    def _hash(*parts):
        return hashlib.sha256("EMAIL|".join(str(p) for p in parts).encode("utf-8")).hexdigest()

    # ---- page lifecycle (attach to the EXISTING Outlook tab) ---------------
    def _find_outlook_ws(self):
        try:
            tg = json.load(urllib.request.urlopen(
                f"http://127.0.0.1:{self.port}/json/list", timeout=5))
        except Exception:
            return None
        for t in tg:
            if t.get("type") != "page":
                continue
            u = (t.get("url") or "").lower()
            ti = (t.get("title") or "").lower()
            if "outlook" in u or "outlook" in ti:
                return t.get("webSocketDebuggerUrl")
        return None

    def _page_alive(self):
        if not self.cdp:
            return False
        try:
            return bool(self.cdp.evaluate("location.href.toLowerCase().includes('outlook')"))
        except Exception:
            return False

    def _ensure_page(self):
        if self._page_alive():
            return True
        try:
            if self.cdp:
                self.cdp.close()
        except Exception:
            pass
        self.cdp = None
        ws = self._find_outlook_ws()
        if not ws:
            return False
        try:
            self.cdp = PageCDP(ws).enable()
            return True
        except Exception as e:
            print(f"[Email] attach failed: {e}")
            return False

    # ---- read list (retry against virtualization re-renders) ---------------
    def _read_list(self, tries=4):
        for _ in range(tries):
            try:
                rows = self.cdp.evaluate(READ_LIST, timeout=15) or []
            except Exception:
                rows = []
            if rows:
                return rows
            time.sleep(1.0)
        return []

    # ---- store ------------------------------------------------------------
    def _store_list_rows(self, rows):
        new = 0
        for r in rows:
            convid = r.get("convid") or ""
            # Prefer the clean structured DOM fields; fall back to aria parsing.
            sender = _clean(r.get("sender"))
            subject = _clean(r.get("subject"))
            email = _clean(r.get("email"))
            preview = _clean(r.get("preview"))
            time_label = _clean(r.get("time"))
            p = _parse_aria(r.get("aria", ""))
            if not subject:
                subject = p["header"]
            if not sender:
                sender = re.split(r"\s{2,}|;|\|", p["header"])[0][:80]
            if not preview:
                preview = p["preview"]
            if not (subject or sender):
                continue
            sender = (sender or "Unknown")[:90]
            sig = re.sub(r"\s+", " ", (subject + " " + preview).lower()).strip()
            key = convid or subject[:40]
            if self._last_sig.get(key) == sig:
                continue           # unchanged since last beacon
            self._last_sig[key] = sig
            h = self._hash(convid, "L", sig[:160])
            if h in self._seen:
                continue
            # Lead the chunk with the SUBJECT (the email's title) as a first-class
            # context signal, then sender + preview.
            text = (f"Subject: {subject}\nFrom: {sender}"
                    + (f" <{email}>" if email else "")
                    + (f"\n{preview}" if preview else "")).strip()
            try:
                rid = self.db.add_message(
                    source="email", source_id=h, content_hash=h,
                    sender=sender, text=text, timestamp=datetime.now(),
                    metadata={"tenant": "Workspace", "container": "Email — Inbox",
                              "convid": convid, "unread": bool(r.get("unread")) or p["unread"],
                              "subject": subject, "sender_email": email,
                              "time_label": time_label or p["time"], "kind": "list",
                              "folder": "Inbox", "has_body": False, "v": 2})
            except Exception as e:
                print(f"[Email] store list error: {e}"); rid = None
            self._seen.add(h)
            if rid is not None:
                new += 1; self.stats["new_list"] += 1
        return new

    def _store_open_body(self):
        try:
            o = self.cdp.evaluate(READ_OPEN, timeout=15)
        except Exception:
            o = None
        if not o or not (o.get("body") or "").strip():
            return 0
        body = _clean(o["body"])
        if len(body) < 40:
            return 0
        convid = o.get("convid") or ""
        subject = _clean(o.get("subject"))
        h = self._hash(convid, "B", body[:200])
        if h in self._seen:
            return 0
        sender = _clean(o.get("from")) or "Unknown"
        text = (f"Subject: {subject}\n" if subject else "") + body
        try:
            rid = self.db.add_message(
                source="email", source_id=h, content_hash=h,
                sender=sender, text=text[:9000], timestamp=datetime.now(),
                metadata={"tenant": "Workspace", "container": "Email — Inbox",
                          "convid": convid, "subject": subject, "kind": "body",
                          "folder": "Inbox", "has_body": True, "v": 1})
        except Exception as e:
            print(f"[Email] store body error: {e}"); rid = None
        self._seen.add(h)
        if rid is not None:
            self.stats["new_body"] += 1
            return 1
        return 0

    # ---- one beacon cycle --------------------------------------------------
    def sweep_once(self):
        if not self._ensure_page():
            print("[Email] no Outlook tab on :%d this cycle" % self.port)
            return
        rows = self._read_list()
        self.stats["rows"] = len(rows)
        if not rows:
            if self.on_alarm:
                self.on_alarm("PKA: Outlook list empty",
                              "Attached to Outlook but read 0 message rows.")
            return
        nl = self._store_list_rows(rows)
        nb = self._store_open_body()
        self.stats["beacons"] += 1
        if nl or nb:
            print(f"[Email] beacon #{self.stats['beacons']}: {len(rows)} rows, "
                  f"+{nl} list, +{nb} body")
        self._save()

    def run(self):
        self.running = True
        self.db = SourcesDB(_DB_PATH)
        print(f"[Email] started (read-only Outlook scrape, port {self.port}, "
              f"beacon {self.beacon:.0f}s)")
        while self.running:
            try:
                if not self.is_busy():
                    self.sweep_once()
            except Exception as e:
                self.stats["errors"] += 1
                print(f"[Email] cycle error: {e}")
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
        self._save()


# Standalone: one read-only sweep cycle, print stats.
if __name__ == "__main__":
    sw = OutlookEmailSweeper()
    sw.db = SourcesDB(_DB_PATH)
    sw.running = True
    sw.sweep_once()
    print("stats:", sw.stats)
    sw._teardown()
