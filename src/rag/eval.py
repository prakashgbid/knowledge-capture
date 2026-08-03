#!/usr/bin/env python3
"""PKA RAG eval harness. Scores the retrieval layer (and optionally answer
faithfulness) against a golden Q&A set, so we can measure the reranker / graph /
any retrieval change BEFORE/AFTER and catch regressions.

Retrieval scoring (fast, always): for each question, run hybrid retrieval +
graph expansion, then check the retrieved context for the expected entities,
source types, and keywords. A question 'passes' retrieval if it surfaces an
expected source AND an expected keyword (AND all expected entities, if given).

Faithfulness (slow, --grade): generate the answer and have the local LLM judge
whether it is supported by the retrieved context (0/1).

Usage:
  python -m rag.eval                 # retrieval scoring + baseline
  python -m rag.eval --grade         # also LLM-grade faithfulness (slow)
  python -m rag.eval --k 12 --tag baseline
100% local.
"""
import argparse
import json
import os
import time
from datetime import datetime

from rag.retriever import retrieve
from rag.generate import generate
try:
    from knowledge.link_graph import expand as graph_expand
except Exception:
    graph_expand = None

import requests

_BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_GOLD = os.path.join(_BASE, "eval", "golden.jsonl")
_OUTDIR = os.path.join(_BASE, "eval")
_OLLAMA = "http://127.0.0.1:11434"
_MODEL = os.environ.get("PKA_RAG_MODEL", "llama3:8b")

_GRADE_SYS = (
    "You are a strict grader. Given a QUESTION, the CONTEXT retrieved for it, and "
    "an ANSWER, decide if the answer is SUPPORTED by the context (no invented "
    "facts). Reply ONLY with JSON: {\"faithful\": true|false, \"score\": 0.0-1.0}.")


def _load_gold():
    rows = []
    with open(_GOLD) as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def _retrieved_blob(chunks, linked):
    txt = " ".join((c.get("text") or "") for c in chunks).lower()
    src = {c.get("source_type") for c in chunks}
    for b in (linked or []):
        txt += " " + (b.get("text") or "").lower()
        src.add(b.get("kind"))
    return txt, src


def score_retrieval(item, k):
    chunks = retrieve(item["q"], k=k)
    linked = []
    if graph_expand:
        try:
            linked = graph_expand(item["q"], chunks)
        except Exception:
            linked = []
    blob, srcs = _retrieved_blob(chunks, linked)
    ents = item.get("entities", [])
    kws = item.get("keywords", [])
    exp_src = item.get("sources", [])
    ent_hit = all(e.lower() in blob for e in ents) if ents else None
    src_hit = (any(s in srcs for s in exp_src)) if exp_src else True
    kw_hit = (any(kw.lower() in blob for kw in kws)) if kws else True
    passed = src_hit and kw_hit and (ent_hit is not False)
    # RANKING quality (sensitive to reranker): rank of the FIRST chunk that
    # actually contains an expected keyword/entity. top3 + reciprocal rank.
    targets = [k.lower() for k in kws] + [e.lower() for e in ents]
    rank = 0
    for idx, c in enumerate(chunks, 1):
        t = (c.get("text") or "").lower()
        if targets and any(tg in t for tg in targets):
            rank = idx
            break
    rr = round(1.0 / rank, 3) if rank else 0.0
    top3 = bool(rank and rank <= 3)
    return {"passed": passed, "entity_hit": ent_hit, "source_hit": src_hit,
            "keyword_hit": kw_hit, "rank": rank, "rr": rr, "top3": top3,
            "n_chunks": len(chunks), "n_linked": len(linked),
            "srcs": sorted(s for s in srcs if s)}, chunks, linked


def grade_faithfulness(q, chunks, linked, timeout=120):
    try:
        res = generate(q, chunks, linked=linked)
        ans = res.get("answer", "")
        ctx = " ".join((c.get("text") or "")[:600] for c in chunks[:8])
        r = requests.post(f"{_OLLAMA}/api/chat", json={
            "model": _MODEL, "stream": False, "format": "json",
            "options": {"temperature": 0.0, "num_ctx": 8192},
            "messages": [{"role": "system", "content": _GRADE_SYS},
                         {"role": "user", "content": f"QUESTION: {q}\n\nCONTEXT:\n{ctx[:7000]}\n\nANSWER:\n{ans[:1500]}\n\nJSON:"}]},
            timeout=timeout)
        v = json.loads(r.json().get("message", {}).get("content", "{}"))
        return float(v.get("score", 1.0 if v.get("faithful") else 0.0))
    except Exception as e:
        return -1.0  # error


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--k", type=int, default=12)
    ap.add_argument("--grade", action="store_true")
    ap.add_argument("--tag", default="baseline")
    ap.add_argument("--limit", type=int, default=0,
                    help="evaluate only the first N golden items (0 = all)")
    a = ap.parse_args()

    gold = _load_gold()
    if a.limit:
        gold = gold[:a.limit]
    t0 = time.time()
    rows, passes, faiths = [], 0, []
    for i, item in enumerate(gold, 1):
        sc, chunks, linked = score_retrieval(item, a.k)
        passes += 1 if sc["passed"] else 0
        f = None
        if a.grade:
            f = grade_faithfulness(item["q"], chunks, linked)
            if f >= 0:
                faiths.append(f)
        rows.append({"q": item["q"], **sc, "faithful": f})
        flag = "PASS" if sc["passed"] else "MISS"
        print(f"[{i:2d}/{len(gold)}] {flag}  src={sc['source_hit']} kw={sc['keyword_hit']} "
              f"ent={sc['entity_hit']}  {item['q'][:60]}")

    n = len(gold)
    scored = [r for r in rows if r.get("rank") is not None and (r.get("rr", 0) or r.get("rank"))]
    mrr = round(sum(r.get("rr", 0.0) for r in rows) / n, 3)
    top3 = round(sum(1 for r in rows if r.get("top3")) / n, 3)
    found = round(sum(1 for r in rows if r.get("rank")) / n, 3)
    summary = {
        "tag": a.tag, "when": datetime.now().isoformat(), "k": a.k, "n": n,
        "retrieval_pass_rate": round(passes / n, 3),
        "top3_hit_rate": top3,          # relevant chunk in top-3 (reranker target)
        "mrr": mrr,                     # mean reciprocal rank of first relevant chunk
        "found_rate": found,            # relevant chunk anywhere in top-k
        "faithfulness_mean": round(sum(faiths) / len(faiths), 3) if faiths else None,
        "rerank": os.environ.get("PKA_RERANK", "0"),
        "elapsed_s": round(time.time() - t0, 1),
    }
    print("\n=== SUMMARY ===")
    print(json.dumps(summary, indent=2))
    out = os.path.join(_OUTDIR, f"results_{a.tag}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json")
    json.dump({"summary": summary, "rows": rows}, open(out, "w"), indent=2)
    print(f"\nwrote {out}")


if __name__ == "__main__":
    main()
