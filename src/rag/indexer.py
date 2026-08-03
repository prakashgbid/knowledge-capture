#!/usr/bin/env python3
"""PKA RAG indexer — ingest all local sources, source-aware chunk, embed (local
nomic-embed-text via Ollama), and build a dual index (vector blobs + FTS5/BM25)
in ~/pka/data/rag_index.db. 100% local. Incremental (skips already-indexed chunks).

Sources fused:
  - chats          (sources.db `messages`)         tenant-tagged (Workspace/EM/ECS)
  - meetings       (data/live_transcripts/*.json)  speaker captions, per session
  - jira           (data/jira_live.json)           one chunk per ticket
  - confluence     (data/confluence_index.json)    one chunk per page
  - codebase       (data/codebase_findings.json)   one chunk per finding

Usage:  python -m rag.indexer [--sources chats,jira,confluence,codebase,meetings]
"""
import argparse
import hashlib
import json
import os
import sqlite3
import struct
import sys
import time
from datetime import datetime

import requests

_BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_DATA = os.path.join(_BASE, "data")
_SOURCES_DB = os.path.join(_DATA, "sources.db")
_RAG_DB = os.path.join(_DATA, "rag_index.db")
_OLLAMA = "http://127.0.0.1:11434"
_EMBED_MODEL = "nomic-embed-text"
_TENANT = {9222: "Workspace", 9222: "ECS", 9223: "EM"}
# User-dropped documents: anything placed here (or uploaded via /documents) is
# auto-ingested into the knowledge base.
_DOCS_DIR = os.path.join(_DATA, "documents")

_session = requests.Session()


# ----------------------------- storage ------------------------------------
def _connect():
    db = sqlite3.connect(_RAG_DB, timeout=30)
    db.execute("""CREATE TABLE IF NOT EXISTS chunks(
        chunk_id TEXT PRIMARY KEY, source_type TEXT, source_id TEXT,
        title TEXT, url TEXT, author TEXT, ts TEXT, tenant TEXT,
        container TEXT, text TEXT, embedding BLOB, dim INTEGER, indexed_at REAL)""")
    db.execute("CREATE INDEX IF NOT EXISTS ix_src ON chunks(source_type)")
    db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5("
               "text, chunk_id UNINDEXED, tokenize='porter unicode61')")
    db.commit()
    return db


def _pack(vec):
    return struct.pack(f"{len(vec)}f", *vec)


def embed(text):
    """Local embedding via Ollama nomic-embed-text. Returns list[float] or None."""
    text = (text or "").strip()[:4000]
    if not text:
        return None
    for attempt in range(3):
        try:
            r = _session.post(f"{_OLLAMA}/api/embeddings",
                              json={"model": _EMBED_MODEL, "prompt": text}, timeout=60)
            r.raise_for_status()
            return r.json().get("embedding")
        except Exception:
            time.sleep(1.5 * (attempt + 1))
    return None


def _chunk_id(source_type, source_id, text):
    return hashlib.sha256(f"{source_type}|{source_id}|{text[:200]}".encode()).hexdigest()[:24]


# ----------------------------- chunkers -----------------------------------
def chunk_chats(window=8, gap_minutes=15):
    """Group messages by container into conversational windows.

    CONVERSATIONAL INTELLIGENCE: for any container that has a conversation graph
    (data/conversation.db), yield the corrected, speaker-attributed,
    reply-annotated segments from the graph instead of the raw mis-attributed
    message blobs. Other containers fall back to the legacy message grouping."""
    graphed = set()
    try:
        import knowledge.conversation_store as CS
        _cdb_path = os.path.join(os.path.dirname(_SOURCES_DB), "conversation.db")
        if os.path.exists(_cdb_path):
            _cdb = CS.connect(_cdb_path)
            graphed = CS.graphed_containers(_cdb)
            for ch in CS.segment_chunks(_cdb, window=window, gap_minutes=gap_minutes):
                yield ch
            _cdb.close()
    except Exception as e:
        print(f"[chunk_chats] graph path skipped: {e}")

    if not os.path.exists(_SOURCES_DB):
        return
    db = sqlite3.connect(_SOURCES_DB)
    rows = db.execute("SELECT sender, text, timestamp, metadata FROM messages "
                      "WHERE source='teams_chat' ORDER BY metadata, timestamp").fetchall()
    db.close()
    buckets = {}
    for sender, text, ts, meta in rows:
        try:
            m = json.loads(meta or "{}")
        except Exception:
            m = {}
        container = m.get("container") or m.get("chat_name") or "chat"
        if container in graphed:          # corrected segments already yielded above
            continue
        tenant = _TENANT.get(m.get("cdp_port"), "Workspace")
        buckets.setdefault((tenant, container), []).append((sender, text, ts))
    for (tenant, container), msgs in buckets.items():
        for i in range(0, len(msgs), window):
            grp = msgs[i:i + window]
            lines = [f"{s}: {(t or '').strip()}" for s, t, _ in grp if (t or '').strip()]
            if not lines:
                continue
            body = "\n".join(lines)
            txt = f"[{tenant} chat — {container}]\n{body}"
            ts0 = grp[0][2] or ""
            yield {"source_type": "chat", "source_id": f"{container}|{ts0}|{i}",
                   "title": container, "url": "", "author": grp[0][0],
                   "ts": ts0, "tenant": tenant, "container": container, "text": txt}


def chunk_jira():
    p = os.path.join(_DATA, "jira_live.json")
    if not os.path.exists(p):
        return
    data = json.load(open(p))
    issues = data if isinstance(data, list) else data.get("issues", data.get("data", []))
    for it in issues:
        key = it.get("key") or it.get("Key") or ""
        if not key:
            continue
        summ = it.get("summary") or it.get("Summary") or ""
        status = it.get("status") or it.get("Status") or ""
        typ = it.get("type") or it.get("issuetype") or it.get("Type") or ""
        assignee = it.get("assignee") or it.get("Assignee") or ""
        pri = it.get("priority") or it.get("Priority") or ""
        sp = it.get("story_points") or it.get("Story Points") or ""
        comps = it.get("components") or it.get("Components") or ""
        if isinstance(comps, list):
            comps = ", ".join(str(c) for c in comps)
        txt = (f"Jira {key} [{status}] ({typ}) — {summ}\n"
               f"Assignee: {assignee} | Priority: {pri} | Points: {sp} | Components: {comps}")
        yield {"source_type": "jira", "source_id": key, "title": f"{key}: {summ}"[:120],
               "url": f"https://your-org.example.com/browse/{key}",  # TODO: read from CONFIG
               "author": str(assignee), "ts": str(it.get("updated") or it.get("Updated") or ""),
               "tenant": "EM", "container": "jira", "text": txt}


def chunk_git():
    """One chunk per git commit (message carries PR titles + CSW refs from merge
    commits + changed files). Bitbucket repos via local git; tagged by repo."""
    p = os.path.join(_DATA, "git_history.json")
    if not os.path.exists(p):
        return
    data = json.load(open(p))
    base = "https://your-org.example.com"  # TODO: read from CONFIG
    for c in data.get("commits", []):
        repo = c.get("repo", "")
        files = c.get("files", [])
        flist = ("\nFiles: " + ", ".join(files[:20])) if files else ""
        pr = c.get("pr_number")
        tickets = ", ".join(c.get("tickets") or [])
        header = f"[{repo}] commit {c.get('hash','')} by {c.get('author','')} on {c.get('date','')}"
        if pr:
            header += f" (PR #{pr})"
        if tickets:
            header += f" [{tickets}]"
        txt = f"{header}\n{c.get('text','')}{flist}"
        url = (f"{base}/projects/CSWEB/repos/{repo}/pull-requests/{pr}/overview"
               if pr else f"{base}/projects/CSWEB/repos/{repo}/commits/{c.get('hash','')}")
        yield {"source_type": "git", "source_id": f"{repo}|{c.get('hash','')}",
               "title": (c.get("subject") or "")[:120], "url": url,
               "author": c.get("author", ""), "ts": c.get("date", ""),
               "tenant": c.get("tenant", "Workspace"), "container": f"git/{repo}", "text": txt}


def chunk_pr():
    """One chunk per Bitbucket pull request: title + description + reviewers/
    approvals + comment threads (the review discussion that git can't see)."""
    p = os.path.join(_DATA, "bitbucket_prs.json")
    if not os.path.exists(p):
        return
    data = json.load(open(p))
    for pr in data.get("pull_requests", []):
        pid = pr.get("id")
        repo = pr.get("repo", "")
        reviewers = pr.get("reviewers", [])
        rev_str = ", ".join(f"{r['name']}{' (approved)' if r.get('approved') else ''}"
                            for r in reviewers) or "none"
        comments = pr.get("comments", [])
        clines = "\n".join(f"  - {c.get('author','')}: {c.get('text','')}" for c in comments[:40])
        tickets = ", ".join(pr.get("tickets") or [])
        header = (f"[{repo}] PR #{pid} [{pr.get('state','')}] — {pr.get('title','')}\n"
                  f"Author: {pr.get('author','')} | {pr.get('from_branch','')} -> "
                  f"{pr.get('to_branch','')} | Reviewers: {rev_str}"
                  + (f" | Tickets: {tickets}" if tickets else ""))
        body = pr.get("description", "")
        txt = header + (f"\n\nDescription:\n{body}" if body.strip() else "")
        if comments:
            txt += f"\n\nReview comments ({pr.get('comment_count', len(comments))}):\n{clines}"
        ts = ""
        if pr.get("updated"):
            try:
                ts = datetime.fromtimestamp(pr["updated"] / 1000).isoformat()
            except Exception:
                ts = ""
        yield {"source_type": "pr", "source_id": f"{repo}|PR{pid}",
               "title": f"PR #{pid}: {pr.get('title','')}"[:120], "url": pr.get("url", ""),
               "author": pr.get("author", ""), "ts": ts,
               "tenant": pr.get("tenant", "Workspace"), "container": f"PRs/{repo}", "text": txt}


def chunk_confluence():
    p = os.path.join(_DATA, "confluence_index.json")
    if not os.path.exists(p):
        return
    data = json.load(open(p))
    pages = data if isinstance(data, list) else data.get("pages", data.get("data", []))
    for pg in pages:
        title = pg.get("title") or ""
        summary = pg.get("summary") or pg.get("excerpt") or ""
        labels = pg.get("labels") or []
        if isinstance(labels, list):
            labels = ", ".join(str(x) for x in labels)
        txt = f"Confluence page: {title}\n{summary}\nLabels: {labels}"
        yield {"source_type": "confluence", "source_id": pg.get("id") or title,
               "title": title[:120], "url": pg.get("url") or "",
               "author": pg.get("author") or "", "ts": str(pg.get("updated") or ""),
               "tenant": "EM", "container": "confluence", "text": txt}


# ---------------------------- user documents -------------------------------
_DOC_EXT_TEXT = {".txt", ".md", ".markdown", ".csv", ".tsv", ".log", ".json",
                 ".yaml", ".yml", ".html", ".htm", ".rtf"}


def _read_doc(path):
    """Extract plain text from a document. Supports txt/md/csv/json/etc (direct),
    .docx (python-docx), .pdf (pypdf). Returns '' if it can't be read."""
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext in _DOC_EXT_TEXT:
            return open(path, "r", encoding="utf-8", errors="ignore").read()
        if ext == ".docx":
            import docx
            d = docx.Document(path)
            return "\n".join(p.text for p in d.paragraphs)
        if ext == ".pdf":
            import pypdf
            r = pypdf.PdfReader(path)
            return "\n".join((pg.extract_text() or "") for pg in r.pages)
    except Exception as e:
        print(f"[docs] read error {os.path.basename(path)}: {e}")
    return ""


def _doc_chunks(text, size=1100, overlap=150):
    text = text.strip()
    if not text:
        return
    i = 0
    while i < len(text):
        yield text[i:i + size]
        i += size - overlap


def chunk_documents():
    """Chunk every readable file in the watched documents folder."""
    if not os.path.isdir(_DOCS_DIR):
        return
    for fn in sorted(os.listdir(_DOCS_DIR)):
        if fn.startswith("."):
            continue
        path = os.path.join(_DOCS_DIR, fn)
        if not os.path.isfile(path):
            continue
        text = _read_doc(path)
        if not text.strip():
            continue
        ts = ""
        try:
            ts = datetime.fromtimestamp(os.path.getmtime(path)).isoformat()
        except Exception:
            pass
        for idx, ch in enumerate(_doc_chunks(text)):
            yield {"source_type": "document", "source_id": f"{fn}|{idx}",
                   "title": fn[:120], "url": "", "author": "", "ts": ts,
                   "tenant": "", "container": f"document: {fn}",
                   "text": f"[Document: {fn}]\n{ch}"}


def docs_dir_mtime():
    """Newest mtime across the documents folder (drives re-index on change)."""
    if not os.path.isdir(_DOCS_DIR):
        return 0
    m = os.path.getmtime(_DOCS_DIR)
    for fn in os.listdir(_DOCS_DIR):
        try:
            m = max(m, os.path.getmtime(os.path.join(_DOCS_DIR, fn)))
        except Exception:
            pass
    return m


def chunk_codebase():
    p = os.path.join(_DATA, "codebase_findings.json")
    if not os.path.exists(p):
        return
    data = json.load(open(p))
    findings = data if isinstance(data, list) else data.get("findings", data.get("data", []))
    for f in findings:
        txt = (f"Codebase finding [{f.get('priority','')}] {f.get('area','')}: "
               f"{f.get('problem') or f.get('title','')}\nFiles: {f.get('files','')}\n"
               f"Recommendation: {f.get('recommendation','')}")
        yield {"source_type": "codebase", "source_id": str(f.get("id") or f.get("title") or txt[:40]),
               "title": (f.get("title") or f.get("problem") or "")[:120], "url": "",
               "author": "", "ts": "", "tenant": "Workspace", "container": "Project-web", "text": txt}


def chunk_meetings(max_words=140, recent_minutes=None):
    """Per caption session, group consecutive segments into ~max_words chunks.
    recent_minutes: if set, only process transcript files modified within that
    window (used by the near-real-time incremental indexer to avoid re-reading
    every old transcript every cycle)."""
    tdir = os.path.join(_DATA, "live_transcripts")
    if not os.path.isdir(tdir):
        return
    files = sorted([f for f in os.listdir(tdir) if f.endswith(".json")])
    if recent_minutes is not None:
        cutoff = time.time() - recent_minutes * 60
        files = [f for f in files
                 if os.path.getmtime(os.path.join(tdir, f)) >= cutoff]
    # prefer .clean.json; skip the raw twin if a clean exists
    cleans = {f[:-len(".clean.json")] for f in files if f.endswith(".clean.json")}
    for fn in files:
        base = fn[:-len(".json")]
        if not fn.endswith(".clean.json") and base in cleans:
            continue
        try:
            d = json.load(open(os.path.join(tdir, fn)))
        except Exception:
            continue
        segs = d.get("segments", [])
        if not segs:
            continue
        sess = d.get("session_id") or fn
        date = (d.get("date") or fn[5:15])
        mtitle = (d.get("meeting_title") or "").strip()
        label = f"{mtitle} ({date})" if mtitle else f"Meeting {date}"
        ctx_prefix = f"[Meeting: {label}]" if mtitle else f"[Meeting {date}]"
        container = f"meeting {date}" + (f" — {mtitle}" if mtitle else "")
        buf, words, idx, first_ts = [], 0, 0, None
        for s in segs:
            sp = (s.get("speaker") or "?"); tx = (s.get("text") or "").strip()
            if not tx:
                continue
            if first_ts is None:
                first_ts = s.get("time", "")
            buf.append(f"{sp}: {tx}"); words += len(tx.split())
            if words >= max_words:
                txt = f"{ctx_prefix}\n" + "\n".join(buf)
                yield {"source_type": "meeting", "source_id": f"{sess}|{idx}",
                       "title": label[:120], "url": "", "author": "",
                       "ts": first_ts or date, "tenant": "Workspace",
                       "container": container, "text": txt}
                buf, words, first_ts = [], 0, None; idx += 1
        if buf:
            txt = f"{ctx_prefix}\n" + "\n".join(buf)
            yield {"source_type": "meeting", "source_id": f"{sess}|{idx}",
                   "title": label[:120], "url": "", "author": "",
                   "ts": first_ts or date, "tenant": "Workspace",
                   "container": container, "text": txt}


def chunk_email():
    """One chunk per captured email record (list-preview rows + full bodies).
    Body records (kind='body') carry the full message; list rows carry
    sender+subject+preview. Both are useful retrieval targets, tagged Workspace."""
    if not os.path.exists(_SOURCES_DB):
        return
    db = sqlite3.connect(_SOURCES_DB)
    rows = db.execute("SELECT sender, text, timestamp, metadata FROM messages "
                      "WHERE source='email' ORDER BY timestamp").fetchall()
    db.close()
    for sender, text, ts, meta in rows:
        try:
            m = json.loads(meta or "{}")
        except Exception:
            m = {}
        body = (text or "").strip()
        if len(body) < 20:
            continue
        kind = m.get("kind", "list")
        subject = m.get("subject") or ""
        # derive a readable title from subject or the first line
        title = (subject or body.split("\n", 1)[0].replace("Subject:", "").strip())[:120]
        tag = "full email" if kind == "body" else "email preview"
        # body already leads with "Subject: …\nFrom: …" (v2); only prepend a From
        # line for older/body records that lack it, to avoid duplication.
        lead = "" if body.lower().startswith("subject:") else f"From: {sender}\n"
        txt = f"[Workspace email — {tag}]\n{lead}{body}"
        yield {"source_type": "email",
               "source_id": f"{m.get('convid','')}|{kind}|{(ts or '')[:19]}",
               "title": title, "url": "", "author": sender,
               "ts": ts or "", "tenant": "Workspace",
               "container": "Email — Inbox", "text": txt}


_CHUNKERS = {"chats": chunk_chats, "jira": chunk_jira, "confluence": chunk_confluence,
             "codebase": chunk_codebase, "meetings": chunk_meetings,
             "email": chunk_email, "git": chunk_git, "pr": chunk_pr}


# ----------------------------- build --------------------------------------
def build(sources):
    db = _connect()
    have = {r[0] for r in db.execute("SELECT chunk_id FROM chunks").fetchall()}
    total_new = 0
    for src in sources:
        chunker = _CHUNKERS.get(src)
        if not chunker:
            print(f"[rag] unknown source {src}"); continue
        n_src, skipped, t0 = 0, 0, time.time()
        for ch in chunker():
            cid = _chunk_id(ch["source_type"], ch["source_id"], ch["text"])
            if cid in have:
                skipped += 1; continue
            vec = embed(ch["text"])
            if vec is None:
                continue
            db.execute(
                "INSERT OR REPLACE INTO chunks(chunk_id,source_type,source_id,title,url,"
                "author,ts,tenant,container,text,embedding,dim,indexed_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (cid, ch["source_type"], ch["source_id"], ch["title"], ch["url"],
                 ch["author"], ch["ts"], ch["tenant"], ch["container"], ch["text"],
                 _pack(vec), len(vec), time.time()))
            db.execute("INSERT INTO chunks_fts(text, chunk_id) VALUES(?,?)", (ch["text"], cid))
            have.add(cid); n_src += 1; total_new += 1
            if n_src % 100 == 0:
                db.commit()
                print(f"[rag] {src}: {n_src} embedded ({skipped} skipped) "
                      f"{(time.time()-t0):.0f}s", flush=True)
        db.commit()
        print(f"[rag] {src}: DONE +{n_src} new, {skipped} already-indexed, "
              f"{(time.time()-t0):.0f}s", flush=True)
    db.close()
    print(f"[rag] build complete: +{total_new} new chunks total", flush=True)
    return total_new


def stats():
    db = _connect()
    rows = db.execute("SELECT source_type, COUNT(*) FROM chunks GROUP BY source_type").fetchall()
    db.close()
    return dict(rows)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", default="chats,email,jira,confluence,codebase,meetings,git,pr")
    ap.add_argument("--stats", action="store_true")
    a = ap.parse_args()
    if a.stats:
        print("index stats:", stats()); sys.exit(0)
    build([s.strip() for s in a.sources.split(",") if s.strip()])
    print("index stats:", stats())
