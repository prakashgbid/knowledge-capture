#!/usr/bin/env python3
"""Scheduled briefings — a synthesized digest of the day, generated on a schedule
so User starts already caught up instead of piecing it together across Teams,
email and Jira.

Pulls the day's signals (meetings + their topics, recent email, ticket/PR updates)
from the already-captured stores, then has the local LLM write a tight briefing.
Saves a dated .md, exposes the latest via the Ask server (/briefing), and fires a
desktop notification. 100% local.
"""
import glob
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta

import requests

_BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_DATA = os.path.join(_BASE, "data")
_OUT = os.path.join(_DATA, "briefings")
_OLLAMA = "http://127.0.0.1:11434"
_MODEL = os.environ.get("PKA_RAG_MODEL", "llama3:8b")


def _today():
    return datetime.now().strftime("%Y-%m-%d")


def _todays_meetings(date):
    out = []
    for f in sorted(glob.glob(os.path.join(_DATA, "live_transcripts", f"live_{date}_*.json"))):
        try:
            d = json.load(open(f))
        except Exception:
            continue
        segs = d.get("segments", [])
        if len(segs) < 12:
            continue
        # collapse incremental dupes, sample the discussion
        lines, last = [], ""
        for s in segs:
            tx = (s.get("text") or "").strip()
            if tx and not tx.startswith(last[:12]):
                lines.append(f"{s.get('speaker','?')}: {tx}")
            last = tx
        speakers = sorted({s.get("speaker", "") for s in segs if s.get("speaker")})
        out.append({"title": d.get("meeting_title") or f"Meeting {date}",
                    "speakers": speakers[:8], "n": len(segs),
                    "excerpt": "\n".join(lines[:40])[:2500]})
    return out


def _todays_email(date):
    import sqlite3
    try:
        db = sqlite3.connect(os.path.join(_DATA, "sources.db"))
        rows = db.execute("SELECT metadata FROM messages WHERE source='email'").fetchall()
        db.close()
    except Exception:
        return []
    subs = []
    for (m,) in rows:
        try:
            md = json.loads(m or "{}")
        except Exception:
            md = {}
        s = md.get("subject")
        if s and s not in subs:
            subs.append(s)
    return subs[:25]


def _recent_jira(hours=30):
    p = os.path.join(_DATA, "jira_live.json")
    try:
        rows = json.load(open(p))
    except Exception:
        return []
    cut = (datetime.now() - timedelta(hours=hours)).isoformat()
    out = []
    for r in rows if isinstance(rows, list) else rows.get("issues", []):
        if (r.get("updated") or "") >= cut:
            out.append(f"{r.get('key')} [{r.get('status')}] {r.get('summary','')[:70]}")
    return out[:25]


def _recent_prs(hours=30):
    p = os.path.join(_DATA, "bitbucket_prs.json")
    try:
        d = json.load(open(p))
    except Exception:
        return []
    cutms = (datetime.now() - timedelta(hours=hours)).timestamp() * 1000
    out = []
    for pr in d.get("pull_requests", []):
        if (pr.get("updated") or 0) >= cutms:
            out.append(f"PR #{pr.get('id')} [{pr.get('state')}] {pr.get('title','')[:70]}")
    return out[:25]


_SYS = (
    "You are PKA, User's chief-of-staff. Write a concise, scannable morning "
    "briefing from the signals below. Sections: **Meetings & decisions** (per "
    "meeting: 1-2 lines on what it was about + any decision/action item), **Tickets "
    "& PRs moving**, **Email worth noting**, **Watch / follow-ups** (anything that "
    "looks like it needs User). Be specific (names, ticket keys, topics). Use only "
    "the given signals; don't invent. Keep it tight — a 60-second read.")


def generate(date=None, save=True, notify=True):
    date = date or _today()
    meetings = _todays_meetings(date)
    emails = _todays_email(date)
    jira = _recent_jira()
    prs = _recent_prs()

    ctx = [f"DATE: {date}", f"\nMEETINGS TODAY ({len(meetings)}):"]
    for m in meetings:
        ctx.append(f"\n### {m['title']}  (speakers: {', '.join(m['speakers'])})\n{m['excerpt']}")
    ctx.append("\nRECENT EMAIL SUBJECTS:\n- " + "\n- ".join(emails))
    ctx.append("\nTICKETS UPDATED RECENTLY:\n- " + "\n- ".join(jira))
    ctx.append("\nPRs UPDATED RECENTLY:\n- " + "\n- ".join(prs))
    context = "\n".join(ctx)[:11000]

    try:
        r = requests.post(f"{_OLLAMA}/api/chat", json={
            "model": _MODEL, "stream": False,
            "options": {"temperature": 0.3, "num_ctx": 8192, "num_predict": 1200},
            "messages": [{"role": "system", "content": _SYS},
                         {"role": "user", "content": context +
                          "\n\nWrite User's briefing now."}]}, timeout=180)
        r.raise_for_status()
        body = r.json().get("message", {}).get("content", "").strip()
    except Exception as e:
        body = f"(briefing generation error: {e})"

    md = f"# Briefing — {date}\n\n_Generated {datetime.now().strftime('%H:%M')} · {len(meetings)} meetings, {len(jira)} ticket updates, {len(prs)} PR updates_\n\n{body}\n"
    if save:
        os.makedirs(_OUT, exist_ok=True)
        open(os.path.join(_OUT, f"briefing_{date}.md"), "w").write(md)
        open(os.path.join(_OUT, "latest.md"), "w").write(md)
    if notify:
        try:
            subprocess.run(["osascript", "-e",
                            f'display notification "Your {date} briefing is ready" '
                            f'with title "PKA Briefing"'], timeout=5, check=False)
        except Exception:
            pass
    return md


if __name__ == "__main__":
    print(generate(save="--no-save" not in sys.argv))
