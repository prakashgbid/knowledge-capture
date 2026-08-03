#!/usr/bin/env python3
"""Self-answer gate — the rule: before the system ever asks User a question,
it must FIRST try to answer it from the knowledge base + graph, searching every
source. Only what genuinely can't be resolved gets escalated to him.

try_answer(question) runs retrieval + link-graph traversal, then asks the local
LLM to judge — strictly — whether the context truly answers it, returning:
  {answerable, confidence, answer, missing}

The clarifications engine calls this on every candidate question and only queues
the ones that come back not-answerable (with the 'missing' note explaining why).
100% local."""
import json
import os
import re
import sys

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from rag.retriever import retrieve  # noqa: E402
from rag.generate import _format_context, _format_linked  # noqa: E402
try:
    from knowledge.link_graph import expand as graph_expand
except Exception:
    graph_expand = None

_OLLAMA = "http://127.0.0.1:11434"
_MODEL = os.environ.get("PKA_RAG_MODEL", "llama3:8b")

_JUDGE = (
    "You are a strict adjudicator. Given a QUESTION and CONTEXT gathered from the "
    "user's complete work knowledge base (chats, meetings, email, Jira, Confluence, "
    "PRs, code) plus full linked records, decide whether the context ACTUALLY and "
    "CONFIDENTLY answers the question. Do not guess or infer beyond the context. "
    "Respond with ONLY a JSON object: "
    '{"answerable": true|false, "confidence": 0.0-1.0, "answer": "the answer if '
    'answerable, else empty", "missing": "if not answerable, exactly what '
    'information is missing and would need to be asked"}.'
)


def try_answer(question, k=10, min_conf=0.6, timeout=120):
    chunks = retrieve(question, k=k)
    linked = []
    if graph_expand is not None:
        try:
            linked = graph_expand(question, chunks)
        except Exception:
            linked = []
    ctx = _format_context(chunks)
    if linked:
        ctx += "\n\n--- LINKED RECORDS ---\n\n" + _format_linked(linked, len(chunks) + 1)
    if not ctx.strip():
        return {"answerable": False, "confidence": 0.0, "answer": "",
                "missing": "No relevant information found in any source.",
                "sources": 0}
    user = f"QUESTION: {question}\n\nCONTEXT:\n{ctx[:9000]}\n\nReturn ONLY the JSON verdict."
    raw = "{}"
    try:
        r = requests.post(f"{_OLLAMA}/api/chat", json={
            "model": _MODEL, "stream": False, "format": "json",
            "options": {"temperature": 0.1, "num_ctx": 8192},
            "messages": [{"role": "system", "content": _JUDGE},
                         {"role": "user", "content": user}]}, timeout=timeout)
        r.raise_for_status()
        raw = r.json().get("message", {}).get("content", "{}")
        v = json.loads(raw)
    except Exception as e:
        return {"answerable": False, "confidence": 0.0, "answer": "",
                "missing": f"judge error: {e}", "sources": len(chunks)}
    v.setdefault("answerable", False)
    v.setdefault("confidence", 0.0)
    v.setdefault("answer", "")
    v.setdefault("missing", "")
    v["answerable"] = bool(v["answerable"]) and float(v.get("confidence", 0)) >= min_conf
    v["sources"] = len(chunks) + len(linked)
    return v


def should_ask_user(question, **kw):
    """True only if the knowledge system cannot answer — i.e. it's worth asking."""
    v = try_answer(question, **kw)
    return (not v["answerable"]), v


if __name__ == "__main__":
    q = " ".join(sys.argv[1:]) or "Who is the final approver for production releases on the CSW program?"
    import time
    t0 = time.time()
    v = try_answer(q)
    print(json.dumps(v, indent=2)[:1500])
    print(f"({time.time()-t0:.1f}s)")
