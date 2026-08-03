#!/usr/bin/env python3
"""Message Comprehension Layer (prototype) — turns structured messages into
enriched, densely-connected nodes. See docs/CONVERSATIONAL_INTELLIGENCE.md §5b.

Tier 0 (deterministic, free): attributes, people (addressed/referenced),
entities (literal + gazetteer), reply-edge resolution, embedding-similarity
edges.
Tier 1 (one small-LLM call per thread): speech act, topic, gist, addressed-to,
Q->A pairing, opens-topic.

Read-only. Local (Ollama). Designed so the same functions feed the production
pipeline later."""
import json
import math
import re
from datetime import datetime

import requests

_OLLAMA = "http://127.0.0.1:11434"
_EMB_MODEL = "nomic-embed-text"
_GEN_MODEL = "llama3:8b"

# --- gazetteers -------------------------------------------------------------
SYSTEMS = ["diagrams", "jamf", "jira", "confluence", "atlassian", "dam",
           "use environment", "use ", "pqa", "analytics", "buy/sell trade",
           "finance landing", "sprint 52", "sprint 53", "regression", "uat",
           "hotfix", "cutover", "jazel", "secure document portal"]
_ENT_RX = re.compile(r"\b(CSW-\d+)\b", re.I)
_PR_RX = re.compile(r"\bPR\s*#?(\d+)\b", re.I)
_URL_RX = re.compile(r"https?://[^\s)]+")


def people_directory(msgs):
    """Derive a people set from authors + a few commonly-referenced first names."""
    people = set()
    for m in msgs:
        if m.get("author"):
            people.add(m["author"].strip())
    # common referenced first names seen in this org's chats
    extra = ["Disha", "Pankti", "Preeti", "Subbu", "Chetan", "Karthik",
             "Juliana", "Dean", "Rupali", "Amy", "Mary", "Nikita", "Tyler",
             "Jennifer", "Tiffany", "User", "Steph", "John"]
    for e in extra:
        people.add(e)
    # index by first name -> full name(s)
    first = {}
    for p in people:
        first.setdefault(p.split()[0], p)
    return people, first


# --- Tier 0: deterministic --------------------------------------------------
def _attrs(m):
    ts = m.get("sent_at")
    a = {"author": m.get("author"), "sent_at": ts}
    try:
        dt = datetime.fromisoformat((ts or "").replace("Z", "+00:00"))
        a.update(date=dt.strftime("%Y-%m-%d"), weekday=dt.strftime("%A"),
                 time=dt.strftime("%H:%M"))
    except Exception:
        pass
    return a


def _people_in(body, people, first):
    found, addressed = set(), None
    # addressed-to: leading "Name[,/ ]" or "@Name"
    head = body.strip()[:40]
    for fn, full in first.items():
        if re.match(rf"^@?{re.escape(fn)}\b", head):
            addressed = full
            break
    for full in people:
        if re.search(rf"\b{re.escape(full)}\b", body):
            found.add(full)
        else:
            fn = full.split()[0]
            if re.search(rf"\b{re.escape(fn)}\b", body):
                found.add(full)
    return sorted(found), addressed


def _entities(body):
    ents = []
    for k in set(_ENT_RX.findall(body)):
        ents.append({"type": "jira", "id": k.upper()})
    for k in set(_PR_RX.findall(body)):
        ents.append({"type": "pr", "id": k})
    for u in set(_URL_RX.findall(body)):
        ents.append({"type": "url", "id": u[:60]})
    low = body.lower()
    for s in SYSTEMS:
        if s in low:
            ents.append({"type": "system", "id": s.strip()})
    # dedup
    seen, out = set(), []
    for e in ents:
        k = (e["type"], e["id"])
        if k not in seen:
            seen.add(k); out.append(e)
    return out


def _resolve_reply(m, prior):
    """Match a reply_to ref to an actual prior message order."""
    ref = m.get("reply_to")
    if not ref:
        return None
    pa = (ref.get("author") or "").strip()
    pv = (ref.get("preview") or "").strip()[:30].lower()
    for p in reversed(prior):
        if p["author"] == pa and pv and pv in (p["body"] or "").lower():
            return p["order"]
    for p in reversed(prior):           # fallback: author only
        if p["author"] == pa:
            return p["order"]
    return None


def _embed(text):
    try:
        r = requests.post(f"{_OLLAMA}/api/embeddings",
                          json={"model": _EMB_MODEL, "prompt": text[:1500]}, timeout=30)
        return r.json().get("embedding")
    except Exception:
        return None


def _cos(a, b):
    if not a or not b:
        return 0.0
    s = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a)); nb = math.sqrt(sum(y * y for y in b))
    return s / (na * nb) if na and nb else 0.0


def tier0(msgs):
    """Deterministic enrichment + edges for a list of structured messages
    (assumed in chronological order with an 'order' field)."""
    people, first = people_directory(msgs)
    embeds = {}
    enriched = []
    for i, m in enumerate(msgs):
        body = m.get("body") or ""
        refs, addressed = _people_in(body, people, first)
        node = {
            "order": m["order"], **_attrs(m), "body": body,
            "people_referenced": refs, "addressed_to_det": addressed,
            "entities": _entities(body), "edges": [],
        }
        rid = _resolve_reply(m, msgs[:i])
        if rid is not None:
            node["edges"].append({"rel": "reply_to", "to": rid})
        for r in refs:
            node["edges"].append({"rel": "refers_to_person", "to": r})
        for e in node["entities"]:
            node["edges"].append({"rel": "refers_to_entity", "to": f"{e['type']}:{e['id']}"})
        enriched.append(node)
        embeds[m["order"]] = _embed(body)
    # embedding-similarity edges (backward, within a 12-window, top-1 > .62)
    for i, node in enumerate(enriched):
        best, bo = 0.0, None
        for j in range(max(0, i - 12), i):
            c = _cos(embeds.get(node["order"]), embeds.get(enriched[j]["order"]))
            if c > best:
                best, bo = c, enriched[j]["order"]
        if bo is not None and best >= 0.62:
            node["edges"].append({"rel": "relates_to_message", "to": bo,
                                  "score": round(best, 2)})
    return enriched


# --- Tier 1: one LLM call per thread ---------------------------------------
_ACTS = {"question", "answer", "request", "commitment", "decision",
         "status_update", "fyi", "acknowledgement", "escalation", "social"}


_T1_SYS = (
    "You label each message in a work chat thread. Output ONE line per message, "
    "nothing else, in this EXACT pipe format (do NOT print the word ORDER, print "
    "the message's number):\n"
    "<number>|speech_act|topic|gist|addressed_to|answers\n"
    "Rules: speech_act is one of "
    "question, answer, request, commitment, decision, status_update, fyi, "
    "acknowledgement, escalation, social. topic = <=4 words. gist = <=12 words. "
    "addressed_to = the person the message is directed at, or - . "
    "answers = the number of the earlier message this one answers/resolves, or - "
    ". Use the EXACT numbers shown.\n"
    "Example for messages #41 and #42:\n"
    "41|request|diagrams access|asks User for chart access|User|-\n"
    "42|commitment|diagrams access|agrees to grant access|Jennifer|41")


def _tier1_batch(chunk):
    """One LLM call for a small window of messages; tolerant line parsing."""
    valid = {m["order"] for m in chunk}
    lines = [f'#{m["order"]} {m.get("author")}: {(m.get("body") or "")[:220]}'
             for m in chunk]
    user = "THREAD:\n" + "\n".join(lines) + "\n\nLABELS:"
    try:
        r = requests.post(f"{_OLLAMA}/api/chat", json={
            "model": _GEN_MODEL, "stream": False,
            "options": {"temperature": 0.0, "num_ctx": 4096},
            "messages": [{"role": "system", "content": _T1_SYS},
                         {"role": "user", "content": user}]}, timeout=120)
        content = r.json().get("message", {}).get("content", "")
    except Exception as e:
        print("[tier1] error:", e)
        return {}
    out = {}
    for ln in content.splitlines():
        s = ln.strip()
        # tolerate a leading literal 'ORDER|' the model sometimes echoes
        s = re.sub(r"^(?:ORDER|#)\s*\|?\s*", "", s, flags=re.I)
        m = re.match(r"#?(\d+)\s*\|(.*)", s)
        if not m:
            continue
        order = int(m.group(1))
        if order not in valid:               # reject hallucinated order numbers
            continue
        parts = [p.strip() for p in m.group(2).split("|")]
        act = (parts[0].lower() if parts else "").replace(" ", "_")
        ans = parts[4] if len(parts) > 4 else "-"
        m2 = re.search(r"\d+", ans or "")
        ans_i = int(m2.group()) if m2 else None
        out[order] = {
            "order": order,
            "speech_act": act if act in _ACTS else (act or None),
            "topic": parts[1] if len(parts) > 1 else None,
            "gist": parts[2] if len(parts) > 2 else None,
            "addressed_to": (parts[3] if len(parts) > 3 and parts[3] not in ("-", "") else None),
            "answers": ans_i if ans_i in valid else None,
            "opens_topic": (act in ("question", "request")),
        }
    if not out:
        print("[tier1] batch unparsed; raw head:", (content or "")[:140])
    return out


def tier1(thread, batch=8):
    """Classify each message (speech act / topic / gist / addressed_to / Q->A).
    Processes in SMALL windows — an 8B local model loses order alignment and
    format discipline on long batches, so we keep each call to <=`batch`
    messages (validated: 8-12 reliable, 25 degrades)."""
    out = {}
    for i in range(0, len(thread), batch):
        out.update(_tier1_batch(thread[i:i + batch]))
    return out


def comprehend(thread):
    """Full prototype: Tier 0 + Tier 1 merged into enriched nodes with edges."""
    nodes = tier0(thread)
    t1 = tier1(thread)
    for n in nodes:
        meta = t1.get(n["order"], {})
        n["speech_act"] = meta.get("speech_act")
        n["topic"] = meta.get("topic")
        n["gist"] = meta.get("gist")
        n["opens_topic"] = meta.get("opens_topic")
        n["addressed_to"] = meta.get("addressed_to") or n.get("addressed_to_det")
        if n["addressed_to"]:
            n["edges"].append({"rel": "addressed_to", "to": n["addressed_to"]})
        ans = meta.get("answers")
        if isinstance(ans, int):
            n["edges"].append({"rel": "answers", "to": ans})
    return nodes
