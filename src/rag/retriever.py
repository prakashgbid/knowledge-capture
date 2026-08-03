#!/usr/bin/env python3
"""Hybrid retriever for the PKA RAG engine: dense vector search (cosine over
nomic-embed-text vectors) + keyword search (SQLite FTS5/BM25), fused via
Reciprocal Rank Fusion, with optional metadata filters (tenant/source/date).
100% local. The vector matrix is cached in-process."""
import os
import re
import sqlite3
import struct
import time

import numpy as np
import requests

_BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_RAG_DB = os.path.join(_BASE, "data", "rag_index.db")
_OLLAMA = "http://127.0.0.1:11434"
_EMBED_MODEL = "nomic-embed-text"
_session = requests.Session()

_CACHE = {"mtime": 0, "ids": None, "meta": None, "mat": None}

# Second-stage reranker (flag PKA_RERANK=1). Re-scores the fused candidate pool
# with lexical signals the dense+BM25 fusion under-weights — exact entity matches
# (CSW-1234 / PR #123), query-term coverage in body + title, and slight recency —
# pulling the genuinely-relevant chunk to the top. Dependency-free, ~0 ms.
_RERANK = os.environ.get("PKA_RERANK", "1").lower() not in ("0", "", "false", "no")
_STOP = {"the", "a", "an", "is", "are", "what", "who", "did", "does", "of", "on",
         "in", "to", "and", "for", "with", "about", "how", "was", "we", "i", "do",
         "any", "that", "this", "from", "it", "give", "me", "status", "summarize",
         "tell", "explain", "whats", "what's", "their", "there", "come", "came"}
_QENT = re.compile(r"\b(?:CSW|ECSR|ECS|EM)-\d+\b", re.I)
_QPR = re.compile(r"\bPR\s*#?\s*(\d{2,6})\b", re.I)


def _qterms(q):
    return [t for t in re.findall(r"[a-z0-9][a-z0-9\-/]{2,}", q.lower())
            if t not in _STOP]


def _rerank(query, cands):
    qt = _qterms(query)
    ents = {m.group(0).lower() for m in _QENT.finditer(query)}
    prs = {m.group(1) for m in _QPR.finditer(query)}
    nqt = len(qt) or 1
    for c in cands:
        body = (c.get("text") or "").lower()
        title = (c.get("title") or "").lower()
        cov = sum(1 for t in qt if t in body) / nqt
        tcov = sum(1 for t in qt if t in title) / nqt
        ent = sum(1.0 for e in ents if e in body)
        ent += sum(1.0 for p in prs if ("#" + p) in body or ("pr " + p) in body or
                   ("pull request #" + p) in body)
        rec = 0.0
        ts = (c.get("ts") or "")[:7]
        if ts >= "2026-05":
            rec = 0.15
        c["rerank"] = round(c.get("score", 0) * 4 + cov * 1.0 + tcov * 0.6
                            + ent * 1.5 + rec, 5)
    cands.sort(key=lambda x: -x["rerank"])
    return cands


def _load_index():
    """Load + cache all chunk vectors/metadata. Reloads if the DB changed."""
    try:
        mtime = os.path.getmtime(_RAG_DB)
    except OSError:
        return [], [], None
    if _CACHE["ids"] is not None and _CACHE["mtime"] == mtime:
        return _CACHE["ids"], _CACHE["meta"], _CACHE["mat"]
    db = sqlite3.connect(_RAG_DB)
    rows = db.execute("SELECT chunk_id,source_type,title,url,author,ts,tenant,"
                      "container,text,embedding FROM chunks").fetchall()
    db.close()
    ids, meta, vecs = [], [], []
    for cid, st, title, url, author, ts, tenant, container, text, emb in rows:
        if not emb:
            continue
        ids.append(cid)
        meta.append({"chunk_id": cid, "source_type": st, "title": title, "url": url,
                     "author": author, "ts": ts, "tenant": tenant,
                     "container": container, "text": text})
        vecs.append(np.frombuffer(emb, dtype=np.float32))
    mat = np.vstack(vecs).astype(np.float32) if vecs else None
    if mat is not None:
        mat /= (np.linalg.norm(mat, axis=1, keepdims=True) + 1e-9)
    _CACHE.update({"mtime": mtime, "ids": ids, "meta": meta, "mat": mat})
    return ids, meta, mat


def embed_query(q):
    try:
        r = _session.post(f"{_OLLAMA}/api/embeddings",
                          json={"model": _EMBED_MODEL, "prompt": q[:4000]}, timeout=60)
        r.raise_for_status()
        v = np.array(r.json()["embedding"], dtype=np.float32)
        return v / (np.linalg.norm(v) + 1e-9)
    except Exception:
        return None


def _fts_query(q):
    """Build a safe FTS5 MATCH expression: OR of the significant terms (quoted)."""
    terms = re.findall(r"[A-Za-z0-9][A-Za-z0-9\-_/\.]{1,}", q)
    stop = {"the", "a", "an", "is", "are", "what", "who", "did", "does", "of",
            "on", "in", "to", "and", "for", "with", "about", "how", "was", "we",
            "i", "do", "any", "that", "this", "from", "it"}
    terms = [t for t in terms if t.lower() not in stop][:12]
    if not terms:
        return None
    return " OR ".join(f'"{t}"' for t in terms)


def keyword_search(query, k=20):
    q = _fts_query(query)
    if not q:
        return []
    try:
        db = sqlite3.connect(_RAG_DB)
        rows = db.execute(
            "SELECT chunk_id FROM chunks_fts WHERE chunks_fts MATCH ? "
            "ORDER BY bm25(chunks_fts) LIMIT ?", (q, k)).fetchall()
        db.close()
        return [r[0] for r in rows]
    except Exception:
        return []


def vector_search(query, k=20):
    ids, meta, mat = _load_index()
    if mat is None:
        return []
    qv = embed_query(query)
    if qv is None:
        return []
    scores = mat @ qv
    top = np.argsort(-scores)[:k]
    return [ids[i] for i in top]


def retrieve(query, k=8, source_types=None, tenant=None, vec_k=24, kw_k=24,
             rerank=None):
    """Hybrid retrieval via Reciprocal Rank Fusion of dense + keyword results,
    with optional metadata filters and an optional second-stage reranker.
    Returns up to k chunk dicts (with scores)."""
    do_rerank = _RERANK if rerank is None else rerank
    ids, meta, mat = _load_index()
    if not ids:
        return []
    by_id = {m["chunk_id"]: m for m in meta}
    v_ids = vector_search(query, vec_k)
    k_ids = keyword_search(query, kw_k)
    # RRF
    rrf = {}
    for rank, cid in enumerate(v_ids):
        rrf[cid] = rrf.get(cid, 0) + 1.0 / (60 + rank)
    for rank, cid in enumerate(k_ids):
        rrf[cid] = rrf.get(cid, 0) + 1.0 / (60 + rank)
    ordered = sorted(rrf.items(), key=lambda x: -x[1])
    # When reranking, keep a larger candidate POOL to re-score; else just top-k.
    pool = max(k, 30) if do_rerank else k
    out = []
    for cid, score in ordered:
        m = by_id.get(cid)
        if not m:
            continue
        if source_types and m["source_type"] not in source_types:
            continue
        if tenant and m["tenant"] != tenant:
            continue
        out.append({**m, "score": round(score, 4)})
        if len(out) >= pool:
            break
    if do_rerank:
        out = _rerank(query, out)
    return out[:k]


if __name__ == "__main__":
    import sys
    q = " ".join(sys.argv[1:]) or "what is the status of the cequence rollout?"
    t0 = time.time()
    hits = retrieve(q, k=6)
    print(f"query: {q}  ({(time.time()-t0):.2f}s, {len(hits)} hits)\n")
    for h in hits:
        print(f"[{h['source_type']}/{h['tenant']}] {h['title'][:60]}  score={h['score']}")
        print("   ", h["text"][:140].replace("\n", " "), "\n")
