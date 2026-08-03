#!/usr/bin/env python3
"""Near-real-time incremental RAG indexer.

Replaces the 3-hourly full-rescan cron. Runs as a long-lived worker:

  * HOT sources (chats, email, live captions) — re-chunked every ~45s, but ONLY
    genuinely-new chunks are embedded (tracked via an in-memory set of known
    chunk_ids, seeded once from the DB). Captions use a recent-files filter so we
    never re-read every old transcript. New content is searchable within ~45s.
  * COLD sources (jira, confluence, git, pr, codebase) — re-indexed only when
    their data file's mtime changes (i.e. right after a collector runs).

Single writer (this worker), so the old StartInterval reindex agent must be
disabled to avoid double-writing. The retriever auto-reloads on DB change, so no
server restart is needed — answers just go current.
100% local (Ollama nomic-embed-text)."""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from rag import indexer as IX  # noqa: E402

_DATA = IX._DATA
_STATUS = os.path.join(_DATA, "rag_index_status.json")
_HEARTBEAT = os.path.join(_DATA, "daemon_heartbeat.json")

HOT_INTERVAL = float(os.environ.get("PKA_RT_INTERVAL", "45"))
CAPTION_RECENT_MIN = int(os.environ.get("PKA_RT_CAPTION_MIN", "360"))  # re-scan last 6h of transcripts

# cold source -> data file that changes when its collector runs
_COLD = {
    "jira": "jira_live.json",
    "confluence": "confluence_index.json",
    "codebase": "codebase_findings.json",
    "git": "git_history.json",
    "pr": "bitbucket_prs.json",
}


def _hot_chunkers():
    return [("chat", IX.chunk_chats),
            ("email", IX.chunk_email),
            ("meeting", lambda: IX.chunk_meetings(recent_minutes=CAPTION_RECENT_MIN))]


def _embed_new(db, have, chunker):
    """Embed + insert only chunks whose id is not already known. Returns count."""
    n = 0
    for ch in chunker():
        cid = IX._chunk_id(ch["source_type"], ch["source_id"], ch["text"])
        if cid in have:
            continue
        vec = IX.embed(ch["text"])
        if vec is None:
            continue
        db.execute(
            "INSERT OR REPLACE INTO chunks(chunk_id,source_type,source_id,title,url,"
            "author,ts,tenant,container,text,embedding,dim,indexed_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (cid, ch["source_type"], ch["source_id"], ch.get("title", ""), ch.get("url", ""),
             ch.get("author", ""), ch.get("ts", ""), ch.get("tenant", ""),
             ch.get("container", ""), ch["text"], IX._pack(vec), len(vec), time.time()))
        db.execute("INSERT INTO chunks_fts(text, chunk_id) VALUES(?,?)", (ch["text"], cid))
        have.add(cid)
        n += 1
    return n


def _write_status(**kw):
    try:
        kw["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
        json.dump(kw, open(_STATUS, "w"))
    except Exception:
        pass


def run():
    db = IX._connect()
    try:
        db.execute("PRAGMA journal_mode=WAL")
    except Exception:
        pass
    have = {r[0] for r in db.execute("SELECT chunk_id FROM chunks").fetchall()}
    cold_mtime = {}
    # seed cold mtimes so we don't reindex everything on first boot (already indexed)
    for src, fn in _COLD.items():
        p = os.path.join(_DATA, fn)
        cold_mtime[src] = os.path.getmtime(p) if os.path.exists(p) else 0
    cold_mtime["document"] = IX.docs_dir_mtime()   # user-dropped/uploaded docs
    print(f"[rt-index] started — {len(have)} chunks known, hot loop {HOT_INTERVAL:.0f}s",
          flush=True)
    cycle = 0
    total_new = 0
    while True:
        cycle += 1
        cyc_new = 0
        try:
            # HOT — chats, email, recent captions
            for name, ch in _hot_chunkers():
                cyc_new += _embed_new(db, have, ch)
            # COLD — only when the collector's data file changed
            for src, fn in _COLD.items():
                p = os.path.join(_DATA, fn)
                if not os.path.exists(p):
                    continue
                m = os.path.getmtime(p)
                if m > cold_mtime.get(src, 0):
                    added = _embed_new(db, have, IX._CHUNKERS[src])
                    cold_mtime[src] = m
                    cyc_new += added
                    if added:
                        print(f"[rt-index] cold '{src}' changed -> +{added}", flush=True)
            # COLD — user documents folder (auto-ingest any new/changed file)
            try:
                dm = IX.docs_dir_mtime()
                if dm > cold_mtime.get("document", 0):
                    added = _embed_new(db, have, IX.chunk_documents)
                    cold_mtime["document"] = dm
                    cyc_new += added
                    print(f"[rt-index] documents changed -> +{added}", flush=True)
            except Exception as e:
                print("[rt-index] documents pass error:", e, flush=True)
            if cyc_new:
                db.commit()
                total_new += cyc_new
                print(f"[rt-index] cycle {cycle}: +{cyc_new} new (total session {total_new})",
                      flush=True)
            _write_status(known_chunks=len(have), session_new=total_new,
                          last_cycle_new=cyc_new, cycle=cycle, hot_interval=HOT_INTERVAL)
        except Exception as e:
            print(f"[rt-index] cycle error: {e}", flush=True)
        time.sleep(HOT_INTERVAL)


if __name__ == "__main__":
    run()
