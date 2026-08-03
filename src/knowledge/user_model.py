#!/usr/bin/env python3
"""User model — the system that learns User's preferences, rules, concerns,
decisions, and patterns, so the AI increasingly acts the way he would and needs
less and less input over time.

Every clarification he answers, every correction, every stated preference is
captured here as a typed entry. The generator reads the relevant entries into its
system prompt ("what you know about the user — honor these"), and the
clarifications engine writes new ones back. Plain JSON so it's inspectable.

Entry kinds:
  preference  — how he likes things done (format, tone, depth)
  rule        — a hard constraint ("never X", "always Y")
  concern     — what he worries about / watches for
  fact        — a confirmed fact about his world (ownership, who-owns-what)
  decision    — a decision he made (with rationale)
  pattern     — a derived behavioural pattern (inferred, lower confidence)
"""
import json
import os
import re
import time

_BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_STORE = os.path.join(_BASE, "data", "user_model.json")
_KINDS = ("preference", "rule", "concern", "fact", "decision", "pattern")


def _load():
    try:
        return json.load(open(_STORE))
    except Exception:
        return {"entries": []}


def _save(d):
    os.makedirs(os.path.dirname(_STORE), exist_ok=True)
    json.dump(d, open(_STORE, "w"), indent=2)


def _norm(t):
    return re.sub(r"\s+", " ", (t or "").lower()).strip()


def add(kind, text, source="", tags=None, confidence=0.9):
    """Add/refresh a learned entry. Deduped by normalized text."""
    if kind not in _KINDS or not (text or "").strip():
        return None
    d = _load()
    n = _norm(text)
    for e in d["entries"]:
        if _norm(e["text"]) == n:
            e["confidence"] = max(e.get("confidence", 0), confidence)
            e["last_seen"] = time.strftime("%Y-%m-%d")
            e["count"] = e.get("count", 1) + 1
            _save(d)
            return e["id"]
    eid = f"um_{int(time.time()*1000)%10**10}"
    d["entries"].append({"id": eid, "kind": kind, "text": text.strip(),
                         "source": source, "tags": tags or [], "confidence": confidence,
                         "count": 1, "created": time.strftime("%Y-%m-%d"),
                         "last_seen": time.strftime("%Y-%m-%d")})
    _save(d)
    return eid


def all_entries(kind=None):
    es = _load()["entries"]
    return [e for e in es if (kind is None or e["kind"] == kind)]


def relevant(query, k=10):
    """Entries relevant to a query: all rules/preferences/concerns always count
    (they're global), plus keyword-overlapping facts/decisions/patterns."""
    es = _load()["entries"]
    qtok = set(re.findall(r"[a-z0-9]+", _norm(query)))
    scored = []
    for e in es:
        base = 3 if e["kind"] in ("rule", "preference", "concern") else 0
        etok = set(re.findall(r"[a-z0-9]+", _norm(e["text"]) + " " + " ".join(e.get("tags", []))))
        overlap = len(qtok & etok)
        score = base + overlap + e.get("confidence", 0)
        if score > 0.5:
            scored.append((score, e))
    scored.sort(key=lambda x: -x[0])
    return [e for _, e in scored[:k]]


def prompt_block(query=None, limit=14):
    """Compact 'what you know about the user' block for the system prompt."""
    es = relevant(query, k=limit) if query else _load()["entries"][:limit]
    if not es:
        return ""
    order = {"rule": 0, "preference": 1, "concern": 2, "fact": 3, "decision": 4, "pattern": 5}
    es = sorted(es, key=lambda e: order.get(e["kind"], 9))
    lines = [f"- ({e['kind']}) {e['text']}" for e in es]
    return ("WHAT YOU KNOW ABOUT THE USER (honor these — preferences, rules, "
            "concerns, and confirmed facts he has taught you):\n" + "\n".join(lines))


# ---- seed with what we already know (idempotent; dedup by text) -----------
_SEED = [
    ("fact", "User User is a Tech Director / Solutions Architect at Workspace Workspace, working on the ECS / Enterprise (CSW) program for Enterprise Holdings.", "profile"),
    ("preference", "Wants answers that are comprehensive, detailed and end-to-end — the answer itself must carry the substance; references are supplementary, never a replacement.", "stated"),
    ("preference", "Be concise and direct in conversation; minimize filler and verbosity, but be thorough in deliverables and analyses.", "stated"),
    ("rule", "All confidential EM/Workspace data and AI processing stays 100% local by default — no cloud unless explicitly toggled.", "stated"),
    ("rule", "Read-only against work systems; never post, send, approve, or mutate anything (Teams, email, Jira, Bitbucket) without explicit confirmation.", "stated"),
    ("fact", "Two-tenant model: Workspace Teams = Workspace-internal; EM Teams = Workspace↔Enterprise cross-company; email = Workspace Outlook only.", "stated"),
    ("concern", "Wants to be ahead/proactive across ~15-20 task scopes — surfaced what needs him before it's urgent, not chasing.", "stated"),
    ("preference", "Before asking him a question, the system should first try to answer it from the knowledge base + graph and exhaustively search every source; only escalate what truly can't be found.", "stated"),
    ("concern", "Wants the system to learn his preferences/patterns over time so it needs less and less input from him.", "stated"),
]


def seed():
    for kind, text, src in _SEED:
        add(kind, text, source=src, confidence=0.95)
    return len(_load()["entries"])


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "seed":
        print("entries after seed:", seed())
    else:
        for e in all_entries():
            print(f"[{e['kind']}] {e['text'][:90]}")
