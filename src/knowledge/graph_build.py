#!/usr/bin/env python3
"""Phase 2 — persistent entity knowledge graph.

Scans the RAG index (every chunk across chats, email, meetings, Jira, Confluence,
git, PRs) for entity mentions and builds a standing graph:

  nodes  : entities (jira / pr / confluence / commit) + sources they appear in
  edges  : entity ──mentioned_in──▶ source-chunk (with source_type/container/ts)
           entity ──relates_to────▶ entity  (PR⇄ticket, commit⇄ticket/PR)

This is the substrate for the entity-view dashboard, blast-radius analysis,
per-ticket timelines, and future intelligent reports. Cheap to (re)build — pure
scan, no embeddings. Output: data/knowledge_graph.db.
"""
import json
import os
import sqlite3
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from knowledge.link_graph import extract_entities  # noqa: E402

_BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_DATA = os.path.join(_BASE, "data")
_RAG = os.path.join(_DATA, "rag_index.db")
_GRAPH = os.path.join(_DATA, "knowledge_graph.db")


def _ent_id(kind, raw):
    return f"{kind}:{raw}"


def _connect():
    db = sqlite3.connect(_GRAPH)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS nodes(
            id TEXT PRIMARY KEY, type TEXT, title TEXT, url TEXT,
            mentions INTEGER DEFAULT 0, meta TEXT);
        CREATE TABLE IF NOT EXISTS edges(
            src TEXT, dst TEXT, rel TEXT, source_type TEXT, container TEXT,
            ts TEXT, chunk_id TEXT, title TEXT, url TEXT);
        CREATE INDEX IF NOT EXISTS ix_edge_dst ON edges(dst);
        CREATE INDEX IF NOT EXISTS ix_edge_src ON edges(src);
        CREATE INDEX IF NOT EXISTS ix_node_type ON nodes(type);
    """)
    return db


def _upsert_node(db, nid, ntype, title="", url=""):
    db.execute("INSERT INTO nodes(id,type,title,url,mentions,meta) VALUES(?,?,?,?,0,'{}') "
               "ON CONFLICT(id) DO UPDATE SET title=COALESCE(NULLIF(title,''),excluded.title), "
               "url=COALESCE(NULLIF(url,''),excluded.url)", (nid, ntype, title, url))


def build():
    if not os.path.exists(_RAG):
        print("[graph] no rag_index.db"); return
    db = _connect()
    db.execute("DELETE FROM edges"); db.execute("DELETE FROM nodes")
    rag = sqlite3.connect(_RAG)
    rows = rag.execute("SELECT chunk_id,source_type,source_id,title,url,tenant,"
                       "container,ts,text FROM chunks").fetchall()
    rag.close()
    t0 = time.time()
    ent_url = {}   # canonical url/title per entity from its own chunk
    # first pass: capture canonical title/url for entities that ARE a source row
    for cid, st, sid, title, url, ten, cont, ts, text in rows:
        if st in ("jira", "pr", "git", "confluence"):
            ents = extract_entities(text + " " + (title or ""))
            # the row's own id (jira key / pr#) — best-effort from source_id
            for kind, raws in ents.items():
                for raw in raws:
                    nid = _ent_id("commit" if kind == "commit" else kind, raw)
                    if url and nid not in ent_url:
                        ent_url[nid] = (title or "", url)
    mentions = {}
    rel_edges = set()
    containers = {}   # ctr-id -> {type,name,entities,mentions,last_ts,url}
    for cid, st, sid, title, url, ten, cont, ts, text in rows:
        ents = extract_entities((text or "") + " " + (title or ""))
        present = []
        for kind, raws in ents.items():
            ek = "commit" if kind == "commit" else kind
            for raw in raws:
                nid = _ent_id(ek, raw)
                present.append(nid)
                t, u = ent_url.get(nid, ("", ""))
                _upsert_node(db, nid, ek, t, u)
                db.execute("INSERT INTO edges(src,dst,rel,source_type,container,ts,chunk_id,title,url)"
                           " VALUES(?,?,?,?,?,?,?,?,?)",
                           (nid, nid, "mentioned_in", st, cont or "", ts or "", cid, title or "", url or ""))
                mentions[nid] = mentions.get(nid, 0) + 1
        # CONTAINER tracking: chats / meetings / channels / email threads become
        # navigable nodes ("what was discussed in <meeting/channel>").
        if st in ("chat", "meeting", "email") and cont:
            ckey = f"ctr:{st}:{cont}"
            c = containers.setdefault(ckey, {"type": st, "name": cont, "entities": set(),
                                             "mentions": 0, "last_ts": "", "url": ""})
            c["mentions"] += 1
            c["entities"].update(present)
            if (ts or "") > c["last_ts"]:
                c["last_ts"] = ts or ""
            if url and not c["url"]:
                c["url"] = url
        # entity-entity co-mention edges within the same chunk (lightweight relate)
        for i in range(len(present)):
            for j in range(i + 1, len(present)):
                a, b = sorted((present[i], present[j]))
                if a != b:
                    rel_edges.add((a, b))
    # strong entity-entity edges from structured local data
    _structured_edges(db, rel_edges)
    for (a, b) in rel_edges:
        db.execute("INSERT INTO edges(src,dst,rel,source_type,container,ts,chunk_id,title,url)"
                   " VALUES(?,?,?,?,?,?,?,?,?)", (a, b, "relates_to", "graph", "", "", "", "", ""))
        db.execute("INSERT INTO edges(src,dst,rel,source_type,container,ts,chunk_id,title,url)"
                   " VALUES(?,?,?,?,?,?,?,?,?)", (b, a, "relates_to", "graph", "", "", "", "", ""))
    for nid, n in mentions.items():
        db.execute("UPDATE nodes SET mentions=? WHERE id=?", (n, nid))
    # container nodes + edges to the entities discussed inside them
    for ckey, c in containers.items():
        _upsert_node(db, ckey, "container", c["name"][:120], c.get("url", ""))
        db.execute("UPDATE nodes SET mentions=?, meta=? WHERE id=?",
                   (c["mentions"], json.dumps({"ctype": c["type"], "name": c["name"],
                                               "last_ts": c["last_ts"]}), ckey))
        for ent in c["entities"]:
            db.execute("INSERT INTO edges(src,dst,rel,source_type,container,ts,chunk_id,title,url)"
                       " VALUES(?,?,?,?,?,?,?,?,?)",
                       (ckey, ent, "discusses", c["type"], c["name"], c["last_ts"], "", "", ""))
    db.commit()
    nn = db.execute("SELECT COUNT(*) FROM nodes").fetchone()[0]
    ne = db.execute("SELECT COUNT(*) FROM edges").fetchone()[0]
    by = dict(db.execute("SELECT type,COUNT(*) FROM nodes GROUP BY type").fetchall())
    db.close()
    print(f"[graph] built {nn} nodes / {ne} edges in {time.time()-t0:.1f}s — {by}")


def _structured_edges(db, rel_edges):
    """PR⇄ticket and commit⇄ticket/PR from local JSON (free, authoritative)."""
    try:
        d = json.load(open(os.path.join(_DATA, "bitbucket_prs.json")))
        for pr in d.get("pull_requests", []):
            pid = _ent_id("pr", str(pr.get("id")))
            _upsert_node(db, pid, "pr", f"PR #{pr.get('id')}: {pr.get('title','')}"[:120], pr.get("url", ""))
            for tk in pr.get("tickets", []):
                jid = _ent_id("jira", tk)
                _upsert_node(db, jid, "jira", "", "")
                rel_edges.add(tuple(sorted((pid, jid))))
    except Exception:
        pass
    try:
        d = json.load(open(os.path.join(_DATA, "git_history.json")))
        for c in d.get("commits", []):
            cid = _ent_id("commit", c.get("hash", "")[:12])
            for tk in c.get("tickets", []):
                rel_edges.add(tuple(sorted((cid, _ent_id("jira", tk)))))
            if c.get("pr_number"):
                rel_edges.add(tuple(sorted((cid, _ent_id("pr", str(c["pr_number"]))))))
    except Exception:
        pass


if __name__ == "__main__":
    build()
