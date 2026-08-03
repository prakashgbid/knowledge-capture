#!/usr/bin/env python3
"""Involvement Engine — continuously scans ALL captured data (chats, emails,
meeting transcripts, derived tasks) and produces the single ranked list of
everything that needs User: questions to him, his own promises, tasks assigned
to him, his open questions awaiting answers, and anything that even indirectly
asks for his involvement. Each item carries context + a suggested next action +
a ready-to-use DRAFT (reply / Jira ticket / meeting agenda / Confluence outline).

Max-recall: Tier-0 heuristics cast a wide net; a local LLM (llama3:8b) confirms,
classifies, ranks (action vs possible), and drafts. 100% local. SUGGEST-ONLY —
never sends, posts, or creates anything.
"""
import glob
import json
import os
import re
import sqlite3
from datetime import datetime, timedelta

import requests

from intelligence import involvement_store as store

_BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_DATA = os.path.join(_BASE, "data")
_OLLAMA = "http://127.0.0.1:11434"
_MODEL = os.environ.get("PKA_RAG_MODEL", "llama3:8b")
_ME = ("User", "User")

_ROLE = ("User User is Technical Director / Solutions Architect at Workspace "
         "Workspace on the ECS / CSW program for Enterprise Holdings. He owns the "
         "architecture, technology and engineering decisions.")

# ---- Tier-0 cue patterns (generous = max recall) -------------------------
_Q = re.compile(r"\?")
_REQUEST = re.compile(
    r"\b(could you|can you|can we|would you|please|pls|kindly|need (you|your)|"
    r"your (input|thoughts|help|review|take|guidance|sign[- ]?off|approval)|"
    r"waiting (on|for) you|over to you|assign|action item|follow[- ]?up|"
    r"get back to|let me know|lmk|send me|share the|share with|when can you|"
    r"are you able|can you join|join us|set up a|schedule|set time|connect on)\b", re.I)
_COMMIT = re.compile(
    r"\b(i'?ll|i will|i'?m going to|let me (send|do|take|get|set|share|check|look|pull|"
    r"grab|follow|circle)|i can (send|do|take|get|set|share|check|look|create|raise|"
    r"set ?up|connect|sync|own|drive)|on me\b|will do\b|i'?ll handle|i'?ll own|"
    r"i'?ll (send|review|get|take|do|follow|check|set ?up|share|update|circle|pull|"
    r"raise|create|connect|sync|confirm|draft|prepare))\b", re.I)
_TOPIC = re.compile(
    r"\b(architect|design|solution|integration|api|environment|release|deploy|"
    r"migration|infra|pipeline|aem|frontend|backend|data ?model|estimate|estimation|"
    r"scope|technical|engineering|sprint|story|defect|incident|cutover|go[- ]?live)\b", re.I)
_NOISE = re.compile(r"^(re:|fwd:)?\s*$|unsubscribe|do not reply|automated|no-?reply|"
                    r"out of office|calendar invite|accepted:|declined:|tentative:", re.I)


def _is_me(name):
    return any(t in (name or "").lower() for t in _ME)


def _mentions_me(text):
    low = (text or "").lower()
    return ("User" in low) or ("@User" in low) or ("User, User" in low)


def _rich_msgs(days=10, limit=2500):
    """Pull recent chat/email messages with enough metadata to key + link them."""
    try:
        db = sqlite3.connect(os.path.join(_DATA, "sources.db"))
        rows = db.execute(
            "SELECT source, source_id, sender, text, timestamp, metadata FROM messages "
            "WHERE source IN ('teams_chat','email') ORDER BY timestamp DESC LIMIT ?",
            (limit,)).fetchall()
        db.close()
    except Exception:
        return []
    cut = (datetime.now() - timedelta(days=days)).isoformat()
    out = []
    for src, sid, sender, text, ts, meta in rows:
        if (ts or "") < cut or not (text or "").strip():
            continue
        if _NOISE.search(text[:60]):
            continue
        container = ""
        try:
            m = json.loads(meta) if meta else {}
            container = m.get("chat_name") or m.get("container") or ""
        except Exception:
            pass
        out.append({"source": src, "source_id": sid or "", "sender": sender or "",
                    "text": text, "ts": ts or "", "container": container})
    return out


def _meeting_lines(days=6):
    out = []
    cut = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    for f in sorted(glob.glob(os.path.join(_DATA, "live_transcripts", "live_*.json")),
                    reverse=True)[:14]:
        base = os.path.basename(f)
        if base[5:15] < cut:
            continue
        try:
            d = json.load(open(f))
        except Exception:
            continue
        title = d.get("meeting_title") or base
        last = ""
        for s in d.get("segments", []):
            tx = (s.get("text") or "").strip()
            spk = s.get("speaker", "?")
            if tx and not tx.startswith(last[:14]):
                out.append({"title": title, "speaker": spk, "text": tx,
                            "ts": d.get("started_at") or base[5:15]})
            last = tx
    return out


def _derived_tasks():
    """Existing meeting-extracted tasks assigned to User (tasks.db)."""
    out = []
    try:
        db = sqlite3.connect(os.path.join(_DATA, "tasks.db"))
        rows = db.execute("SELECT who, task, due, context, meeting_date FROM tasks "
                          "WHERE status!='completed'").fetchall()
        db.close()
    except Exception:
        return []
    for who, task, due, ctx, mdate in rows:
        if _is_me(who) or who in (None, "", "unassigned"):
            out.append({"who": who or "?", "task": task, "due": due or "",
                        "context": ctx or "", "ts": mdate or ""})
    return out


# ---- candidate gathering (Tier 0) ----------------------------------------
def gather_candidates(days=10):
    cands = []

    def add(kind, hint, src, sid, who, ts, container, text, url=""):
        cands.append({"kind": kind, "hint": hint, "source": src, "source_id": sid,
                      "who": who, "ts": ts, "container": container,
                      "text": text[:600], "url": url})

    for m in _rich_msgs(days=days):
        me = _is_me(m["sender"])
        mentions = _mentions_me(m["text"])
        is_dm = m["source"] == "teams_chat" and m["container"] and \
            not re.search(r"[|🚗🍉🥭#]|channel|team|chat\b", m["container"], re.I)
        if not me and mentions and _Q.search(m["text"]):
            add("question_to_me", "mentions User + question", m["source"],
                m["source_id"], m["sender"], m["ts"], m["container"], m["text"])
        elif not me and mentions and _REQUEST.search(m["text"]):
            add("assigned_to_me", "mentions User + request", m["source"],
                m["source_id"], m["sender"], m["ts"], m["container"], m["text"])
        elif not me and is_dm and (_Q.search(m["text"]) or _REQUEST.search(m["text"])):
            add("question_to_me", "direct 1:1 ask", m["source"], m["source_id"],
                m["sender"], m["ts"], m["container"], m["text"])
        elif me and _COMMIT.search(m["text"]):
            add("my_promise", "User committed", m["source"], m["source_id"],
                m["sender"], m["ts"], m["container"], m["text"])
        elif me and _Q.search(m["text"]):
            add("my_open_question", "User asked", m["source"], m["source_id"],
                m["sender"], m["ts"], m["container"], m["text"])
        elif not me and _TOPIC.search(m["text"]):
            add("implied", "his topic area", m["source"], m["source_id"],
                m["sender"], m["ts"], m["container"], m["text"])

    for ln in _meeting_lines(days=6):
        spk_me = _is_me(ln["speaker"])
        if spk_me and _COMMIT.search(ln["text"]):
            add("my_promise", "User committed (meeting)", "teams_meeting",
                f"mtg:{ln['title'][:30]}:{ln['text'][:40]}", ln["speaker"], ln["ts"],
                ln["title"], ln["text"])
        elif not spk_me and _mentions_me(ln["text"]) and (_Q.search(ln["text"]) or _REQUEST.search(ln["text"])):
            add("question_to_me", "asked in meeting", "teams_meeting",
                f"mtg:{ln['title'][:30]}:{ln['text'][:40]}", ln["speaker"], ln["ts"],
                ln["title"], ln["text"])

    for t in _derived_tasks():
        add("assigned_to_me", "meeting action item", "tasks_db",
            f"task:{t['task'][:50]}", t["who"], t["ts"], "meeting",
            f"TASK: {t['task']}  (due {t['due']})  context: {t['context']}")

    # cap per-kind so the LLM pass stays bounded (max-recall but tractable)
    caps = {"question_to_me": 22, "assigned_to_me": 18, "my_promise": 14,
            "my_open_question": 12, "implied": 16}
    out, perkind = [], {}
    seen = set()
    for c in cands:
        k = re.sub(r"\W+", " ", c["text"].lower())[:70]
        if k in seen:
            continue
        seen.add(k)
        n = perkind.get(c["kind"], 0)
        if n >= caps.get(c["kind"], 12):
            continue
        perkind[c["kind"]] = n + 1
        out.append(c)
    return out


# ---- Tier 1 LLM enrichment ------------------------------------------------
_SYS = (
    "You are the involvement analyst for User. " + _ROLE + "\n"
    "You receive candidate signals captured from his chats, emails and meetings. "
    "For EACH candidate decide whether it requires User's attention or involvement "
    "— be INCLUSIVE (capture direct asks, tasks assigned to him, promises HE made, "
    "questions HE asked that await answers, AND anything that even indirectly needs "
    "his input as the architecture/tech/engineering lead). Only drop pure noise "
    "(automated/marketing/irrelevant).\n"
    "Return ONLY a JSON array; one object per INVOLVED candidate:\n"
    '{"id":<int>, "type":"question_to_me|assigned_to_me|my_promise|my_open_question|implied|fyi",'
    ' "tier":"action|possible", "title":"<=12 word summary of what he must do",'
    ' "who":"the other person/people", "urgency":0.0-1.0, "importance":0.0-1.0,'
    ' "suggested_action":"the concrete next step he should take",'
    ' "action_kind":"reply|meeting|jira|confluence|email|review|decision|other",'
    ' "draft":"a ready-to-USE draft for that action — actual reply text, or a Jira '
    'title+body, or a meeting agenda, or a Confluence outline. Concrete, not a placeholder."}\n'
    "tier='action' for clear/direct obligations; 'possible' for indirect/implied. "
    "Omit candidates that need nothing from him.")


def _enrich(batch):
    lines = []
    for c in batch:
        lines.append(f'id={c["_id"]} | type-guess={c["kind"]} | from={c["who"]} | '
                     f'where={c["container"][:40]} | when={c["ts"][:16]} | "{c["text"][:400]}"')
    user = "CANDIDATES:\n" + "\n".join(lines) + "\n\nJSON array:"
    try:
        r = requests.post(f"{_OLLAMA}/api/chat", json={
            "model": _MODEL, "stream": False, "format": "json",
            "options": {"temperature": 0.2, "num_ctx": 8192},
            "messages": [{"role": "system", "content": _SYS},
                         {"role": "user", "content": user}]}, timeout=180)
        r.raise_for_status()
        d = json.loads(r.json().get("message", {}).get("content", "{}"))
        if isinstance(d, dict):
            for v in d.values():
                if isinstance(v, list):
                    d = v
                    break
            else:
                d = [d] if d.get("id") is not None else []
        return d if isinstance(d, list) else []
    except Exception as e:
        print(f"[involvement] llm error: {e}")
        return []


def run(days=10, batch_size=6, verbose=True, max_new=40, skip_seen=True):
    store.init()
    cands = gather_candidates(days=days)
    if skip_seen:
        seen = store.seen_source_refs(within_days=3)
        cands = [c for c in cands if c["source_id"] not in seen]
    cands = cands[:max_new]   # bound LLM work per cycle (steady-state stays cheap)
    for i, c in enumerate(cands):
        c["_id"] = i
    if verbose:
        print(f"[involvement] {len(cands)} new candidates to enrich")
    if not cands:
        return 0
    by_id = {c["_id"]: c for c in cands}
    written = 0
    for i in range(0, len(cands), batch_size):
        batch = cands[i:i + batch_size]
        items = _enrich(batch)
        for it in items:
            try:
                cid = int(it.get("id"))
            except Exception:
                continue
            src = by_id.get(cid)
            if not src:
                continue
            typ = it.get("type") or src["kind"]
            iid = store.make_id(typ, src["source"], src["source_id"] or src["text"][:60])
            store.upsert({
                "item_id": iid, "type": typ, "tier": it.get("tier", "possible"),
                "title": (it.get("title") or "").strip()[:200],
                "context": src["text"][:600],
                "counterparties": (it.get("who") or src["who"])[:120],
                "suggested_action": (it.get("suggested_action") or "").strip()[:600],
                "draft": (it.get("draft") or "").strip()[:2000],
                "action_kind": it.get("action_kind", "other"),
                "source": src["source"], "source_ref": src["source_id"],
                "url": src.get("url", ""), "container": src["container"],
                "occurred_at": src["ts"],
                "confidence": 0.85 if it.get("tier") == "action" else 0.5,
                "urgency": float(it.get("urgency", 0.4) or 0.4),
                "importance": float(it.get("importance", 0.4) or 0.4),
            })
            written += 1
        if verbose:
            print(f"  batch {i//batch_size+1}: +{len(items)} items "
                  f"({i+len(batch)}/{len(cands)} cands)")
    if verbose:
        print(f"[involvement] wrote/updated {written} items. counts={store.counts()}")
    return written


if __name__ == "__main__":
    import sys
    days = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    run(days=days)
