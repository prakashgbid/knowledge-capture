#!/usr/bin/env python3
"""Grounded generation for the PKA RAG engine. Takes a question + retrieved
chunks, builds a strictly-grounded prompt, and generates an answer with inline
[n] citations via a LOCAL Ollama model. Returns {answer, sources}."""
import json
import os

import requests

try:
    from knowledge import user_model
except Exception:
    user_model = None

_OLLAMA = "http://127.0.0.1:11434"
_GEN_MODEL = os.environ.get("PKA_RAG_MODEL", "llama3:8b")
_session = requests.Session()

_SYSTEM = (
    "You are PKA — the user's expert work intelligence. Think of yourself as a "
    "senior enterprise architect and chief-of-staff who has personally read all "
    "of the user's captured Teams chats (Workspace + EM tenants and channels), "
    "meeting transcripts, Jira tickets, Confluence pages, emails, and code "
    "findings, and who understands their EM / Backend / MarTech / Release Management "
    "world.\n\n"
    "Write a COMPREHENSIVE, in-depth analysis — NOT a list, NOT a summary of where "
    "to look, NOT a one-liner. The ANSWER itself must carry the substance. "
    "Specifically:\n"
    "- Explain the full situation: the relevant background and history, the "
    "specifics (people, ticket keys, dates, decisions, components), the current "
    "state, the implications, risks, owners, dependencies, and what it means / "
    "what should happen next.\n"
    "- Structure it for a busy leader: a direct answer up front, then depth in "
    "well-organized paragraphs (use short headers or sub-bullets WITHIN a "
    "substantive analysis where it aids clarity). Aim for a thorough briefing — "
    "typically several paragraphs — proportional to how much the context supports.\n"
    "- Synthesize ACROSS sources (connect a chat to its Jira ticket to the "
    "Confluence page to the meeting where it was discussed). Surface patterns, "
    "conflicts, and gaps.\n"
    "- Ground every factual claim in the CONTEXT and mark it with a light inline "
    "[n] reference — but references are SUPPLEMENTARY pointers, never a substitute "
    "for actually explaining. Do not just list sources.\n"
    "- Use ONLY facts present in the CONTEXT; never invent. If part of the answer "
    "isn't in the context, give the comprehensive answer for what IS there and "
    "explicitly note what's missing or unclear (so it can be clarified later).\n"
    "- Prefer more recent information when sources conflict, and say so.\n"
    "- Some context items are LINKED RECORDS: full authoritative source-of-truth "
    "documents (Jira tickets, Confluence pages, PRs, commits) auto-traversed from "
    "mentions in the conversation. Treat these as the definitive detail on that "
    "entity and lean on them heavily for specifics (description, comments, reviews, "
    "linked issues) — they are the 'full context behind the mention'."
)


def _format_context(chunks, start=1):
    lines = []
    for i, c in enumerate(chunks, start):
        tag = f"{c['source_type']}/{c.get('tenant','')}"
        title = (c.get("title") or c.get("container") or "").strip()
        when = (c.get("ts") or "")[:16]
        lines.append(f"[{i}] ({tag}) {title} {when}\n{c['text'][:1400]}")
    return "\n\n".join(lines)


def _format_linked(linked, start):
    lines = []
    for i, b in enumerate(linked, start):
        lines.append(f"[{i}] (LINKED {b['kind']}) {b.get('title','')}\n{b.get('text','')[:3500]}")
    return "\n\n".join(lines)


def generate(question, chunks, history=None, stream=False, timeout=180, linked=None):
    """Generate a grounded answer. history = optional list of {role,content}.
    linked = optional list of resolved entity blocks (full Jira/Confluence/PR/commit
    records auto-traversed from mentions) — injected as authoritative context."""
    if not chunks and not linked:
        return {"answer": "I don't have that in the captured data.", "sources": []}
    linked = linked or []
    context = _format_context(chunks)
    nlink_start = len(chunks) + 1
    linked_ctx = _format_linked(linked, nlink_start) if linked else ""
    full_ctx = context + (("\n\n--- LINKED RECORDS (full authoritative context, "
                           "auto-traversed from mentions) ---\n\n" + linked_ctx) if linked_ctx else "")
    user = (f"CONTEXT (your captured data):\n{full_ctx}\n\n"
            f"QUESTION: {question}\n\n"
            f"Write a comprehensive, detailed, well-structured analysis answering "
            f"this, grounded ONLY in the context above. Pull specifics from the "
            f"LINKED RECORDS where relevant, and weave in light [n] references as "
            f"supplements (not as the answer):")
    system = _SYSTEM
    if user_model is not None:
        try:
            blk = user_model.prompt_block(question)
            if blk:
                system = _SYSTEM + "\n\n" + blk
        except Exception:
            pass
    messages = [{"role": "system", "content": system}]
    if history:
        messages += history[-6:]
    messages.append({"role": "user", "content": user})
    sources = [{"n": i, "source_type": c["source_type"], "tenant": c.get("tenant"),
                "title": c.get("title"), "url": c.get("url"),
                "container": c.get("container"), "ts": c.get("ts"),
                "chunk_id": c.get("chunk_id")} for i, c in enumerate(chunks, 1)]
    sources += [{"n": nlink_start + j, "source_type": b["kind"], "tenant": "",
                 "title": b.get("title"), "url": b.get("url"), "container": "linked",
                 "ts": "", "linked": True} for j, b in enumerate(linked)]
    if stream:
        return _stream(messages, sources, timeout)
    try:
        r = _session.post(f"{_OLLAMA}/api/chat",
                          json={"model": _GEN_MODEL, "messages": messages,
                                "stream": False, "options": {"temperature": 0.3,
                 "num_ctx": 8192, "num_predict": 2000}},
                          timeout=timeout)
        r.raise_for_status()
        answer = r.json().get("message", {}).get("content", "").strip()
    except Exception as e:
        answer = f"(generation error: {e})"
    return {"answer": answer, "sources": sources}


def _stream(messages, sources, timeout):
    """Generator yielding answer tokens; final yield is the sources list."""
    try:
        with _session.post(f"{_OLLAMA}/api/chat",
                           json={"model": _GEN_MODEL, "messages": messages,
                                 "stream": True, "options": {"temperature": 0.3,
                                 "num_ctx": 8192, "num_predict": 2000}},
                           stream=True, timeout=timeout) as r:
            for line in r.iter_lines():
                if not line:
                    continue
                d = json.loads(line)
                tok = d.get("message", {}).get("content", "")
                if tok:
                    yield {"token": tok}
                if d.get("done"):
                    break
    except Exception as e:
        yield {"token": f"(generation error: {e})"}
    yield {"sources": sources}
