#!/usr/bin/env python3
"""Clarifications engine — the "Needs Your Input" queue.

Pipeline (the rule User set):
  1. Scan recent captured work (chats, meetings, email) for candidate items that
     might need his input — ambiguous ownership, unclear priority/deadline, a
     decision awaiting him, conflicting info, an unanswered question to him.
  2. Run EVERY candidate through the self-answer gate (KB + graph + strict judge).
     If the system can already answer it, DROP it (optionally learn the answer).
  3. Only genuinely-unanswerable items become cards — each with why it's asking,
     what it blocks, the system's best-guess assumption, and what's missing.
  4. His answer (captured via the dashboard) writes to the user_model, so the
     system learns and never re-asks.

100% local. Output: data/clarifications.json.
"""
import json
import os
import re
import sqlite3
import sys
import time
from datetime import datetime, timedelta

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from knowledge import self_answer, user_model  # noqa: E402

_BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_DATA = os.path.join(_BASE, "data")
_RAG = os.path.join(_DATA, "rag_index.db")
_STORE = os.path.join(_DATA, "clarifications.json")
_OLLAMA = "http://127.0.0.1:11434"
_MODEL = os.environ.get("PKA_RAG_MODEL", "llama3:8b")

_EXTRACT = (
    "You are User's chief-of-staff scanning his recent work activity. Identify "
    "concrete items that would genuinely need HIS input or decision — things like: "
    "ambiguous ownership, unclear priority or deadline, a decision awaiting him, "
    "conflicting statements across people, or a direct question to him left "
    "unanswered. Be specific and reference the actual topic/people/tickets. "
    "Return ONLY a JSON array (max 8) of objects: "
    '{"question": "the precise question to ask User", '
    '"why": "the trigger — what in the activity prompted this", '
    '"blocks": "what this is holding up", '
    '"kind": "ownership|priority|deadline|decision|conflict|question|undefined"}. '
    "If nothing genuinely needs his input, return []."
)


def _load():
    try:
        return json.load(open(_STORE))
    except Exception:
        return {"generated_at": "", "cards": []}


def _save(d):
    json.dump(d, open(_STORE, "w"), indent=2)


def _norm(s):
    return re.sub(r"\s+", " ", (s or "").lower()).strip()


def _recent_content(days=4, per_source=14):
    if not os.path.exists(_RAG):
        return ""
    cut = (datetime.now() - timedelta(days=days)).isoformat()[:10]
    db = sqlite3.connect(_RAG)
    blocks = []
    for st in ("chat", "meeting", "email"):
        rows = db.execute("SELECT container,ts,text FROM chunks WHERE source_type=? "
                          "AND ts>=? ORDER BY ts DESC LIMIT ?", (st, cut, per_source)).fetchall()
        for cont, ts, text in rows:
            blocks.append(f"[{st} | {cont} | {ts[:16]}]\n{(text or '')[:700]}")
    db.close()
    return "\n\n".join(blocks)[:11000]


def _extract_candidates(content, timeout=150):
    if not content.strip():
        return []
    try:
        r = requests.post(f"{_OLLAMA}/api/chat", json={
            "model": _MODEL, "stream": False, "format": "json",
            "options": {"temperature": 0.3, "num_ctx": 8192},
            "messages": [{"role": "system", "content": _EXTRACT},
                         {"role": "user", "content": "RECENT ACTIVITY:\n" + content +
                          "\n\nReturn the JSON array."}]}, timeout=timeout)
        r.raise_for_status()
        raw = r.json().get("message", {}).get("content", "[]")
        data = json.loads(raw)
        if isinstance(data, dict):
            data = data.get("items") or data.get("questions") or next(
                (v for v in data.values() if isinstance(v, list)), [])
        return data if isinstance(data, list) else []
    except Exception as e:
        print(f"[clarify] extract error: {e}")
        return []


def _already_known(q):
    """Skip if already answered/queued (user_model or an existing card)."""
    nq = _norm(q)
    for e in user_model.all_entries():
        if nq and nq in _norm(e["text"]):
            return True
    return False


def build(max_cards=10, gate=True):
    content = _recent_content()
    cands = _extract_candidates(content)
    store = _load()
    open_norms = {_norm(c["question"]) for c in store["cards"] if c.get("status") == "open"}
    new_cards = []
    for c in cands:
        q = (c.get("question") or "").strip()
        if not q or _norm(q) in open_norms or _already_known(q):
            continue
        assumption, missing = "", ""
        if gate:
            # Strict: only suppress when the system is HIGHLY confident (>=0.8).
            # Below that, still surface a card but pre-fill the system's best guess
            # as a "confirm my assumption" so User just confirms/corrects.
            v = self_answer.try_answer(q, min_conf=0.8)
            if v.get("answerable"):
                continue  # system is confidently sure -> don't bother User
            assumption = v.get("answer", "")  # best-guess to confirm/correct
            missing = v.get("missing", "")
        card = {"id": f"clr_{int(time.time()*1000)%10**11}",
                "question": q, "why": c.get("why", ""), "blocks": c.get("blocks", ""),
                "kind": c.get("kind", "question"), "assumption": assumption,
                "missing": missing, "status": "open",
                "created": datetime.now().strftime("%Y-%m-%d %H:%M")}
        new_cards.append(card)
        open_norms.add(_norm(q))
        if len(new_cards) >= max_cards:
            break
    store["cards"] = new_cards + store["cards"]
    store["generated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    _save(store)
    print(f"[clarify] {len(cands)} candidates -> {len(new_cards)} new cards "
          f"({sum(1 for c in store['cards'] if c['status']=='open')} open total)")
    return new_cards


def answer(card_id, text):
    """Capture User's answer: resolve the card + teach the user_model."""
    store = _load()
    for c in store["cards"]:
        if c["id"] == card_id:
            c["status"] = "answered"
            c["answer"] = text
            c["answered_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
            kind = {"decision": "decision", "ownership": "fact", "deadline": "fact",
                    "priority": "preference", "conflict": "fact"}.get(c.get("kind"), "fact")
            user_model.add(kind, f"{c['question']} -> {text}", source="clarification",
                           confidence=1.0)
            _save(store)
            return True
    return False


def dismiss(card_id):
    store = _load()
    for c in store["cards"]:
        if c["id"] == card_id:
            c["status"] = "dismissed"
            _save(store)
            return True
    return False


def open_cards():
    return [c for c in _load()["cards"] if c.get("status") == "open"]


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "build":
        build()
    else:
        for c in open_cards():
            print(f"\n[{c['kind']}] {c['question']}\n  why: {c['why']}\n  missing: {c['missing']}")
