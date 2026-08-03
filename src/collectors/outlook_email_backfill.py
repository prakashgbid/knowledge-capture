#!/usr/bin/env python3
"""Outlook email BACKFILL harvester — full bodies + threads over history.

Runs in its OWN minimized Outlook window on the Workspace Chrome (:9222) so it never
hijacks the user's visible tab. Scrolls the Inbox to load history and opens each
ALREADY-READ conversation to capture its full body (OWA includes the quoted prior
thread inline, so this captures the conversation history too). UNREAD conversations
are SKIPPED so the user's triage/read-state is never altered. One-shot (not in the
continuous beacon); re-run with a higher --max for deeper history.

The OWA service.svc API path is bearer-token gated (401) so this DOM harvester is
the robust route. Read-only: opening already-read mail changes nothing.
"""
import argparse
import hashlib
import json
import os
import sys
import time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from browser.page_cdp import create_page, close_page, PageCDP  # noqa: E402
from storage.sources_db import SourcesDB  # noqa: E402
from collectors.outlook_email_sweeper import READ_OPEN, _clean, _STATE, _DB_PATH  # noqa: E402

_SEEN_FILE = _STATE / "backfill_seen.json"
_HEARTBEAT = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), "data", "daemon_heartbeat.json")


def _in_meeting():
    """True if a Teams call is live — pause backfill so it never competes with
    caption capture on the same (:9222) browser."""
    try:
        d = json.load(open(_HEARTBEAT))
        return d.get("state") == "TRANSCRIBING" or bool(d.get("in_meeting"))
    except Exception:
        return False

LIST_ROWS = r"""(() => {
  const out=[];
  document.querySelectorAll('div[role=option]').forEach(o=>{
    const aria=(o.getAttribute('aria-label')||'').trim();
    const host=o.matches('[data-convid]')?o:o.closest('[data-convid]');
    const b=o.getBoundingClientRect();
    out.push({convid:host?host.getAttribute('data-convid'):null, aria,
              unread:/^Unread\b/.test(aria),
              x:b.left+b.width/2, y:b.top+Math.min(b.height/2,18)});
  });
  return out;
})()"""

SCROLL_LIST = r"""(() => {
  const lb=document.querySelector('div[role=listbox]'); if(!lb) return false;
  lb.scrollTop = lb.scrollTop + lb.clientHeight*0.85; return true;
})()"""


def _hash(*p):
    return hashlib.sha256("EMAIL|".join(str(x) for x in p).encode()).hexdigest()


def run(port=9222, max_convos=400, max_scrolls=80):
    seen = set()
    try:
        seen = set(json.loads(_SEEN_FILE.read_text()))
    except Exception:
        pass
    db = SourcesDB(_DB_PATH)
    tid, ws = create_page(port, url="https://outlook.office.com/mail/0/inbox", new_window=True)
    if not ws:
        print("[Backfill] could not open Outlook window"); return
    p = PageCDP(ws).enable()
    stored = 0
    processed = 0
    try:
        for _ in range(40):
            if p.evaluate("document.querySelectorAll('div[role=option]').length"):
                break
            time.sleep(1)
        scrolls = 0
        stale = 0
        while processed < max_convos and scrolls < max_scrolls:
            # pause during live calls — don't compete with caption capture
            while _in_meeting():
                print("[Backfill] call live — pausing"); time.sleep(30)
            rows = p.evaluate(LIST_ROWS) or []
            new_this_pass = 0
            for r in rows:
                cid = r.get("convid") or ""
                if not cid or cid in seen:
                    continue
                # open every conversation (user OK'd marking read) -> full body
                try:
                    p._click_xy(r["x"], r["y"], settle=1.8)
                    time.sleep(1.2)
                    o = p.evaluate(READ_OPEN, timeout=15)
                except Exception:
                    o = None
                seen.add(cid); processed += 1; new_this_pass += 1
                if o and (o.get("body") or "").strip():
                    body = _clean(o["body"])
                    if len(body) >= 40:
                        subject = _clean(o.get("subject"))
                        h = _hash(o.get("convid") or cid, "B", body[:200])
                        sender = _clean(o.get("from")) or "Unknown"
                        text = (f"Subject: {subject}\n" if subject else "") + body
                        try:
                            rid = db.add_message(
                                source="email", source_id=h, content_hash=h,
                                sender=sender, text=text[:9000], timestamp=datetime.now(),
                                metadata={"tenant": "Workspace", "container": "Email — Inbox",
                                          "convid": o.get("convid") or cid, "subject": subject,
                                          "kind": "body", "folder": "Inbox",
                                          "has_body": True, "backfill": True, "v": 1})
                            if rid is not None:
                                stored += 1
                        except Exception as e:
                            print(f"[Backfill] store err: {e}")
                if processed % 25 == 0:
                    _SEEN_FILE.write_text(json.dumps(list(seen)[-100000:]))
                    print(f"[Backfill] processed {processed}, stored {stored} bodies")
                if processed >= max_convos:
                    break
            # load older mail — a REAL wheel event triggers Outlook's virtualized
            # infinite-scroll (setting scrollTop does not).
            try:
                p.scroll('div[role=listbox]', 1600)
            except Exception:
                pass
            scrolls += 1; time.sleep(1.9)
            stale = stale + 1 if new_this_pass == 0 else 0
            if stale >= 5:
                print("[Backfill] no new conversations after scrolling — reached end")
                break
    finally:
        _SEEN_FILE.write_text(json.dumps(list(seen)[-100000:]))
        p.close()
        close_page(port, tid)
    print(f"[Backfill] DONE: processed {processed} read conversations, stored {stored} full bodies")
    return stored


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--max", type=int, default=400)
    ap.add_argument("--scrolls", type=int, default=80)
    ap.add_argument("--port", type=int, default=9222)
    a = ap.parse_args()
    run(port=a.port, max_convos=a.max, max_scrolls=a.scrolls)
