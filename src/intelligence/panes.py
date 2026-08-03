#!/usr/bin/env python3
"""Proactive dashboard panes — each watches a slice of User's world and
surfaces what needs him. Computes from the already-captured fused data and writes
data/panes.json, served by the Ask server at /panes. Scheduled + on-demand.

Panes: Commitments · Review queues · Release management · Per-team pulse ·
Risk & escalation watch. 100% local.
"""
import glob
import json
import os
import re
import sqlite3
from datetime import datetime, timedelta

import requests

_BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_DATA = os.path.join(_BASE, "data")
_OUT = os.path.join(_DATA, "panes.json")
_OLLAMA = "http://127.0.0.1:11434"
_MODEL = os.environ.get("PKA_RAG_MODEL", "llama3:8b")
_ME = ("User", "User")


def _db():
    return sqlite3.connect(os.path.join(_DATA, "sources.db"))


def _recent_msgs(hours=72, sources=("teams_chat", "email"), limit=400):
    try:
        db = _db()
        rows = db.execute(
            "SELECT sender,text,timestamp,source,metadata FROM messages "
            "WHERE source IN (%s) ORDER BY timestamp DESC LIMIT ?" %
            ",".join("?" * len(sources)), (*sources, limit)).fetchall()
        db.close()
    except Exception:
        return []
    cut = (datetime.now() - timedelta(hours=hours)).isoformat()
    out = []
    for sender, text, ts, src, meta in rows:
        if (ts or "") >= cut:
            out.append({"sender": sender, "text": text or "", "ts": ts, "src": src})
    return out


def _recent_meetings(days=3):
    out = []
    cut = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    for f in sorted(glob.glob(os.path.join(_DATA, "live_transcripts", "live_*.json")),
                    reverse=True)[:12]:
        base = os.path.basename(f)
        if base[5:15] < cut:
            continue
        try:
            d = json.load(open(f))
        except Exception:
            continue
        segs = d.get("segments", [])
        if len(segs) < 12:
            continue
        lines, last = [], ""
        for s in segs:
            tx = (s.get("text") or "").strip()
            if tx and not tx.startswith(last[:12]):
                lines.append(f"{s.get('speaker','?')}: {tx}")
            last = tx
        out.append({"title": d.get("meeting_title", base), "text": "\n".join(lines)[:4000]})
    return out


def _llm_json(system, user, timeout=150):
    try:
        r = requests.post(f"{_OLLAMA}/api/chat", json={
            "model": _MODEL, "stream": False, "format": "json",
            "options": {"temperature": 0.2, "num_ctx": 8192},
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}]}, timeout=timeout)
        r.raise_for_status()
        d = json.loads(r.json().get("message", {}).get("content", "{}"))
        if isinstance(d, list):
            return d
        for v in d.values():
            if isinstance(v, list):
                return v
        return []
    except Exception as e:
        print(f"[panes] llm error: {e}")
        return []


# ---- 1. Commitments ------------------------------------------------------
_COMMIT = re.compile(
    r"\b(i'?ll|i will|i'?m going to|i can (send|do|take|get|set|share|check|look)|"
    r"let me (send|do|take|get|set|share|check|look|pull|grab|follow)|"
    r"i'?ll (send|review|get|take|do|follow|check|set ?up|share|update|circle|pull|grab|raise|create|connect|sync|confirm)|"
    r"on me\b|i'?ve got it|will do\b|i shall|i'?ll handle|i'?ll own)\b", re.I)


def pane_commitments():
    cues = []
    # User's own chat / email messages with a commitment cue
    for m in _recent_msgs(hours=120):
        if any(t in (m["sender"] or "").lower() for t in _ME) and _COMMIT.search(m["text"]):
            cues.append(f"[{(m['ts'] or '')[:10]} {m['src']}] {m['text'][:200]}")
    # User's spoken lines in recent meetings with a commitment cue
    for mt in _recent_meetings(days=5):
        for line in mt["text"].split("\n"):
            head = line.lower()[:24]
            if any(t in head for t in _ME) and _COMMIT.search(line):
                cues.append(f"[{mt['title'][:34]}] {line[:200]}")
    # dedup
    seen, uniq = set(), []
    for c in cues:
        k = re.sub(r"\W+", " ", c.lower())[:80]
        if k not in seen:
            seen.add(k); uniq.append(c)
    if not uniq:
        return []
    sys = ("These are statements User made. Extract the ones that are real "
           "COMMITMENTS — things he said he would do. Return ONLY a JSON array of "
           "{commitment, context, made_on} (max 8). Merge duplicates; drop filler/"
           "rhetorical 'I'll' that isn't an actual task.")
    return _llm_json(sys, "STATEMENTS:\n" + "\n".join(uniq[:50]) + "\n\nJSON array:")[:8]


# ---- 2. Review queues (PRs awaiting User) -----------------------------
def pane_reviews():
    cards = []
    try:
        d = json.load(open(os.path.join(_DATA, "bitbucket_prs.json")))
    except Exception:
        d = {"pull_requests": []}
    for pr in d.get("pull_requests", []):
        if pr.get("state") != "OPEN":
            continue
        revs = pr.get("reviewers", [])
        mine = [r for r in revs if any(t in (r.get("name") or "").lower() for t in _ME)]
        if mine and not any(r.get("approved") for r in mine):
            cards.append({"title": f"PR #{pr.get('id')}: {pr.get('title','')}"[:90],
                          "author": pr.get("author", ""), "url": pr.get("url", ""),
                          "kind": "PR"})
    return cards[:20]


# ---- 3. Release management ------------------------------------------------
_REL = re.compile(r"\b(release|deploy|cut[- ]?off|cutover|go[- ]?live|go/no-go|"
                  r"freeze|rollback|hotfix|prod(uction)? deploy)\b", re.I)


def pane_releases():
    items = []
    seen = set()
    for m in _recent_msgs(hours=120) + [{"sender": "", "text": x["text"], "ts": "",
                                         "src": "meeting"} for x in _recent_meetings()]:
        t = m["text"]
        if _REL.search(t):
            key = t[:80].lower()
            if key in seen:
                continue
            seen.add(key)
            items.append({"snippet": t[:160], "src": m["src"], "ts": (m["ts"] or "")[:10]})
        if len(items) >= 15:
            break
    return items


# ---- 4. Per-team pulse ----------------------------------------------------
_TEAMS = {"EM": ["em ", "enterprise", "@em.com"], "MarTech": ["martech", "marte"],
          "Release Mgmt": ["release", "deploy", "uat", "regression"],
          "Backend / Dev": ["backend", "dev ", "frontend", "backend", "fe ", "be "]}


def pane_team_pulse():
    msgs = _recent_msgs(hours=72)
    out = {}
    for team, kws in _TEAMS.items():
        hits = [m for m in msgs if any(k in (m["text"] or "").lower() for k in kws)]
        out[team] = {"activity": len(hits),
                     "latest": (hits[0]["text"][:120] if hits else "")}
    return out


# ---- 5. Risk & escalation watch ------------------------------------------
_RISK = re.compile(r"\b(blocked|blocker|escalat|urgent|broken|failing|regress|"
                   r"concern|risk|problem|issue|disconnect|mismatch|not working|"
                   r"slipping|behind schedule|missed)\b", re.I)


def pane_risks():
    msgs = _recent_msgs(hours=72)
    cand = []
    for m in msgs:
        if _RISK.search(m["text"]):
            cand.append(f"[{m['src']}] {m['sender']}: {m['text'][:180]}")
        if len(cand) >= 40:
            break
    if not cand:
        return []
    sys = ("From these recent work messages, identify FORMING RISKS or escalations "
           "User should watch (blockers, slipping items, recurring complaints, "
           "broken things, disconnects). Return ONLY a JSON array of "
           "{risk, why_it_matters, severity:'high'|'med'|'low'} (max 6).")
    return _llm_json(sys, "MESSAGES:\n" + "\n".join(cand) + "\n\nJSON array:")[:6]


def build():
    panes = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "commitments": pane_commitments(),
        "reviews": pane_reviews(),
        "releases": pane_releases(),
        "team_pulse": pane_team_pulse(),
        "risks": pane_risks(),
    }
    json.dump(panes, open(_OUT, "w"), indent=2)
    print(f"[panes] commitments={len(panes['commitments'])} reviews={len(panes['reviews'])} "
          f"releases={len(panes['releases'])} risks={len(panes['risks'])}")
    return panes


if __name__ == "__main__":
    build()
