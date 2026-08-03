#!/usr/bin/env python3
"""
PKA Insight Extractor — turns raw captured chat into the things User needs
to see each day. Heuristic (rule/keyword) engine that runs anywhere (no LLM
required), with a clean hook to upgrade to local-LLM classification on the Mac.

Four insight streams (mapped to dashboard panes):
  1. questions_for_you  — questions other people asked User (who + when + where)
  2. follow_ups         — commitments User made to people ("I'll …")
  3. architecture       — architectural discussions / follow-ups / deep-dive /
                          possible-miss signals (with surrounding context)
  4. process            — signals of incomplete/confusing/inefficient process

Output: data/insights.json  (consumed by the dashboard).

LLM upgrade: set classify_fn=ollama_classify (or any callable) to refine/justify
each heuristic hit; the heuristics still pre-filter so the LLM only sees candidates.
"""

import json
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

_BASE = Path(__file__).resolve().parents[2]
_DB = _BASE / "data" / "sources.db"
_OUT = _BASE / "data" / "insights.json"

USER_NAME = "User User"          # the principal; his own messages = commitments
USER_FIRST = "User"

# ---- keyword lexicons -------------------------------------------------------
ARCH_KW = [
    "architect", "design pattern", "system design", "scalab", "integration",
    "microservice", "api ", "endpoint", "schema", "data model", "aem", "dispatcher",
    "caching", "cache", "performance", "latency", "throughput", "refactor",
    "tech debt", "technical debt", "deployment", "infrastructure", "infra ",
    "sling model", "osgi", "dependency", "coupling", "contract", "payload",
    "auth", "token", "jwt", "pipeline", "ci/cd", "build ", "framework",
]
RISK_KW = [
    "concern", "worried", "risk", "issue", "problem", "blocker", "blocked",
    "miss", "gap", "broken", "fail", "regression", "incident", "outage",
    "bug", "not working", "doesn't work", "won't work", "breaking",
]
PROCESS_KW = [
    "process", "workflow", "hand off", "handoff", "hand-off", "who owns",
    "not sure who", "unclear", "confusion", "confusing", "no process",
    "manual", "inefficient", "duplicate effort", "waiting on", "approval",
    "sign off", "sign-off", "sign-off", "missing step", "out of sync",
    "should we have", "do we have a process", "next time", "going forward",
    "ownership", "responsib",
]
COMMIT_KW = [
    r"\bi'?ll\b", r"\bi will\b", r"\blet me\b", r"\bi can\b", r"\bi'?ve got\b",
    r"\bwill do\b", r"\bon it\b", r"\bi'?ll send\b", r"\bi'?ll check\b",
    r"\bi'?ll follow up\b", r"\bget back to you\b", r"\bi'?ll take care\b",
    r"\bi'?ll look\b", r"\bi'?ll update\b", r"\bi'?ll share\b", r"\bi'?ll set up\b",
]
DEADLINE_KW = [
    "today", "tomorrow", "eod", "cob", "end of day", "by monday", "by tuesday",
    "by wednesday", "by thursday", "by friday", "this week", "next week",
    "by tonight", "shortly", "in a bit", "this afternoon", "this morning",
]
NOISE_MARKERS = [
    "log in with atlassian account", "log in to jira", "enable javascript",
    "we're setting things up", "loading", "sign in to your account",
]
COMMIT_RE = re.compile("|".join(COMMIT_KW), re.I)
MENTION_RE = re.compile(r"@?\bUser\b", re.I)
URL_RE = re.compile(r"https?://\S+")


def _is_noise(text: str) -> bool:
    t = (text or "").strip().lower()
    if len(t) < 6:
        return True
    if any(m in t for m in NOISE_MARKERS):
        return True
    # mostly-a-URL preview
    stripped = URL_RE.sub("", t).strip()
    if len(stripped) < 8:
        return True
    return False


def _clean(text: str) -> str:
    t = URL_RE.sub("[link]", text or "").strip()
    return re.sub(r"\s+", " ", t)[:400]


def _has(text: str, kws) -> bool:
    t = text.lower()
    return any(k in t for k in kws)


def _score(base: int, text: str) -> int:
    s = base
    if _has(text, RISK_KW):
        s += 2
    if _has(text, DEADLINE_KW):
        s += 1
    if MENTION_RE.search(text):
        s += 1
    return s


def load_messages():
    con = sqlite3.connect(str(_DB))
    con.row_factory = sqlite3.Row
    rows = con.execute(
        "SELECT sender, text, timestamp, metadata FROM messages ORDER BY timestamp"
    ).fetchall()
    con.close()
    out = []
    for r in rows:
        md = {}
        try:
            md = json.loads(r["metadata"] or "{}")
        except Exception:
            pass
        out.append({
            "sender": (r["sender"] or "").strip(),
            "text": r["text"] or "",
            "timestamp": r["timestamp"] or "",
            "chat": md.get("chat_name", "") or "",
        })
    return out


def extract(classify_fn=None):
    """classify_fn(category, message_dict) -> optional dict override/justification.
    When None, pure heuristics. Hook point for local-LLM refinement."""
    msgs = load_messages()
    questions, follow_ups, architecture, process = [], [], [], []

    for m in msgs:
        text, sender, ts, chat = m["text"], m["sender"], m["timestamp"], m["chat"]
        if _is_noise(text):
            continue
        low = text.lower()
        is_user = USER_NAME.lower() in sender.lower()
        snippet = _clean(text)
        base = {"sender": sender, "chat": chat, "timestamp": ts, "text": snippet}

        # 1) Questions for the user (from others, directed at / likely for him)
        if (not is_user) and "?" in text:
            directed = bool(MENTION_RE.search(text)) or _looks_oneonone(chat)
            if directed:
                item = dict(base, priority=_score(3 if MENTION_RE.search(text) else 2, text),
                            kind="question")
                if classify_fn:
                    item.update(classify_fn("question", m) or {})
                questions.append(item)

        # 2) Follow-ups / commitments the USER made
        if is_user and COMMIT_RE.search(text):
            item = dict(base, priority=_score(2, text),
                        deadline=_first_deadline(low), kind="commitment")
            if classify_fn:
                item.update(classify_fn("commitment", m) or {})
            follow_ups.append(item)

        # 3) Architecture signals
        if _has(low, ARCH_KW):
            tag = "possible_miss" if _has(low, RISK_KW) else (
                "deep_dive" if _has(low, ["deep dive", "spike", "poc", "investigate"]) else "discussion")
            item = dict(base, priority=_score(2, text), tag=tag, kind="architecture")
            if classify_fn:
                item.update(classify_fn("architecture", m) or {})
            architecture.append(item)

        # 4) Process signals
        if _has(low, PROCESS_KW):
            item = dict(base, priority=_score(2, text), kind="process")
            if classify_fn:
                item.update(classify_fn("process", m) or {})
            process.append(item)

    # newest + highest priority first; cap each stream
    def rank(items):
        return sorted(items, key=lambda x: (x.get("priority", 0), x["timestamp"]), reverse=True)

    result = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_messages": len(msgs),
        "engine": "heuristic-v1" + ("+llm" if classify_fn else ""),
        "questions_for_you": rank(questions)[:100],
        "follow_ups": rank(follow_ups)[:100],
        "architecture": rank(architecture)[:150],
        "process": rank(process)[:100],
        "counts": {
            "questions_for_you": len(questions),
            "follow_ups": len(follow_ups),
            "architecture": len(architecture),
            "process": len(process),
        },
    }
    return result


def _looks_oneonone(chat: str) -> bool:
    """1:1 chats are named after a single person (no group markers)."""
    if not chat or chat.lower() in ("unread", ""):
        return False
    if any(x in chat for x in (",", "+", "|", "Process", "Team", "Chat", "Group", "🚗")):
        return False
    return len(chat.split()) <= 3


def _first_deadline(low: str):
    for d in DEADLINE_KW:
        if d in low:
            return d
    return None


def ollama_classify(category, message, model="llama3:8b", url="http://localhost:11434"):
    """LLM hook (runs only where Ollama is reachable, i.e. the Mac). Returns a
    refinement dict {keep: bool, summary: str, priority: int} or None on failure.
    Heuristics pre-select candidates so this stays cheap."""
    import urllib.request
    prompts = {
        "question": "Is this a question that needs User to answer? Reply JSON {keep, summary, priority 1-5}.",
        "commitment": "Did User commit to do something here? Reply JSON {keep, summary, priority 1-5}.",
        "architecture": "Summarize the architectural point/risk in <=12 words. Reply JSON {keep, summary, priority 1-5}.",
        "process": "Summarize the process gap/improvement in <=12 words. Reply JSON {keep, summary, priority 1-5}.",
    }
    try:
        body = json.dumps({
            "model": model,
            "prompt": f"{prompts[category]}\n\nMessage: {message['text'][:500]}",
            "format": "json", "stream": False,
        }).encode()
        req = urllib.request.Request(f"{url}/api/generate", body,
                                     {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.loads(json.loads(r.read())["response"])
        return {"summary": data.get("summary"), "priority": int(data.get("priority", 2))} \
            if data.get("keep", True) else {"_drop": True}
    except Exception:
        return None


def main():
    res = extract(classify_fn=None)   # heuristics now; pass ollama_classify on the Mac
    _OUT.parent.mkdir(parents=True, exist_ok=True)
    with open(_OUT, "w") as f:
        json.dump(res, f, indent=2)
    print(f"insights -> {_OUT}")
    print("counts:", json.dumps(res["counts"], indent=2))


if __name__ == "__main__":
    main()
