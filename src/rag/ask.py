#!/usr/bin/env python3
"""PKA — Ask Anything (local RAG). Retrieve across all captured work data
(chats, meetings, Jira, Confluence, code) and generate a grounded, cited answer.
100% local. Usage: python -m rag.ask "your question"
"""
import sys
import time

from rag.retriever import retrieve
from rag.generate import generate
try:
    from knowledge.link_graph import expand as graph_expand
except Exception:
    graph_expand = None


def ask(question, k=12, source_types=None, tenant=None, history=None):
    chunks = retrieve(question, k=k, source_types=source_types, tenant=tenant)
    linked = []
    if graph_expand is not None:
        try:
            linked = graph_expand(question, chunks)
        except Exception:
            linked = []
    res = generate(question, chunks, history=history, linked=linked)
    res["chunks"] = chunks
    res["linked"] = linked
    return res


def _print(res):
    print("\n" + (res.get("answer") or "").strip() + "\n")
    if res.get("sources"):
        print("─ Sources ─")
        for s in res["sources"]:
            label = (s.get("title") or s.get("container") or "")[:64]
            url = (" " + s["url"]) if s.get("url") else ""
            print(f"  [{s['n']}] {s['source_type']}/{s.get('tenant','')} — {label}{url}")


if __name__ == "__main__":
    q = " ".join(sys.argv[1:])
    if not q:
        print('usage: python -m rag.ask "your question"'); sys.exit(1)
    t0 = time.time()
    _print(ask(q))
    print(f"\n({time.time()-t0:.1f}s, local)")
