#!/usr/bin/env python3
"""Query layer over the persistent entity graph (knowledge_graph.db).

entity_view(id) returns everything connected to an entity across all sources:
its full resolved record, every place it's mentioned (grouped by source), and its
linked entities — the backing data for the dashboard 'entity view'."""
import json
import os
import sqlite3

from knowledge import link_graph

_BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_GRAPH = os.path.join(_BASE, "data", "knowledge_graph.db")


def _db():
    return sqlite3.connect(_GRAPH)


def normalize(raw):
    """Map a user string (CSW-3374, PR 3740, page id) to a node id."""
    import re
    raw = raw.strip()
    if re.match(r"^(jira|pr|confluence|commit):", raw):
        return raw
    m = re.match(r"^(CSW|ECSR|ECS|EM)-\d+$", raw, re.I)
    if m:
        return "jira:" + raw.upper()
    m = re.match(r"^#?(\d{2,6})$", raw)
    if m:
        return "pr:" + m.group(1)
    if re.match(r"^[0-9a-f]{7,40}$", raw):
        return "commit:" + raw[:12]
    return raw


def _resolve_full(node_id):
    kind, _, rid = node_id.partition(":")
    try:
        if kind == "jira":
            return link_graph.resolve_jira(rid)
        if kind == "pr":
            return link_graph.resolve_pr(rid)
        if kind == "confluence":
            return link_graph.resolve_confluence(rid)
        if kind == "commit":
            return link_graph.resolve_commit(rid)
    except Exception:
        return None
    return None


def entity_view(raw, max_mentions=60):
    nid = normalize(raw)
    db = _db()
    node = db.execute("SELECT id,type,title,url,mentions FROM nodes WHERE id=?", (nid,)).fetchone()
    full = _resolve_full(nid)
    # mentions across sources
    ms = db.execute("SELECT source_type,container,ts,title,url,chunk_id FROM edges "
                    "WHERE dst=? AND rel='mentioned_in' ORDER BY ts DESC LIMIT ?",
                    (nid, max_mentions)).fetchall()
    by_source = {}
    for st, cont, ts, title, url, cid in ms:
        by_source.setdefault(st, []).append(
            {"container": cont, "ts": ts, "title": title, "url": url, "chunk_id": cid})
    # linked entities
    links = db.execute("SELECT DISTINCT dst FROM edges WHERE src=? AND rel='relates_to'",
                       (nid,)).fetchall()
    linked = []
    for (dst,) in links:
        n = db.execute("SELECT id,type,title,url,mentions FROM nodes WHERE id=?", (dst,)).fetchone()
        if n:
            linked.append({"id": n[0], "type": n[1], "title": n[2], "url": n[3], "mentions": n[4]})
    linked.sort(key=lambda x: -(x.get("mentions") or 0))
    db.close()
    return {
        "id": nid,
        "type": (node[1] if node else nid.split(":")[0]),
        "title": (full or {}).get("title") or (node[2] if node else nid),
        "url": (full or {}).get("url") or (node[3] if node else ""),
        "full_text": (full or {}).get("text", ""),
        "mention_count": (node[4] if node else 0),
        "mentions_by_source": by_source,
        "linked": linked[:40],
    }


def top_entities(limit=40, etype=None):
    db = _db()
    q = "SELECT id,type,title,url,mentions FROM nodes"
    args = []
    if etype:
        q += " WHERE type=?"; args.append(etype)
    else:
        # exclude container nodes (chat/meeting/email) — they belong on
        # /containers, not /entities; otherwise high-mention containers like
        # 'ctr:chat:Unread' dominate the real jira/pr/confluence entities.
        q += " WHERE type != 'container'"
    q += " ORDER BY mentions DESC LIMIT ?"; args.append(limit)
    rows = db.execute(q, args).fetchall()
    db.close()
    return [{"id": r[0], "type": r[1], "title": r[2], "url": r[3], "mentions": r[4]} for r in rows]


def container_view(raw):
    """Everything discussed inside a meeting / chat / channel / email thread."""
    db = _db()
    nid = raw if raw.startswith("ctr:") else None
    if nid is None:
        # match by name fragment
        r = db.execute("SELECT id FROM nodes WHERE type='container' AND "
                       "(id=? OR lower(title) LIKE ?) ORDER BY mentions DESC LIMIT 1",
                       (raw, f"%{raw.lower()}%")).fetchone()
        nid = r[0] if r else raw
    node = db.execute("SELECT id,type,title,url,mentions,meta FROM nodes WHERE id=?",
                      (nid,)).fetchone()
    if not node:
        db.close()
        return {"id": nid, "found": False, "entities_by_type": {}}
    try:
        meta = json.loads(node[5] or "{}")
    except Exception:
        meta = {}
    rows = db.execute("SELECT DISTINCT dst FROM edges WHERE src=? AND rel='discusses'",
                      (nid,)).fetchall()
    by_type = {}
    for (dst,) in rows:
        n = db.execute("SELECT id,type,title,url,mentions FROM nodes WHERE id=?",
                       (dst,)).fetchone()
        if n:
            by_type.setdefault(n[1], []).append(
                {"id": n[0], "type": n[1], "title": n[2], "url": n[3], "mentions": n[4]})
    for t in by_type:
        by_type[t].sort(key=lambda x: -(x.get("mentions") or 0))
    db.close()
    return {"id": nid, "found": True, "name": meta.get("name") or node[2],
            "ctype": meta.get("ctype", "container"), "last_ts": meta.get("last_ts", ""),
            "mentions": node[4], "entities_by_type": by_type}


def top_containers(limit=40, ctype=None):
    db = _db()
    rows = db.execute("SELECT id,title,url,mentions,meta FROM nodes WHERE type='container' "
                      "ORDER BY mentions DESC LIMIT ?", (limit * 3,)).fetchall()
    out = []
    for r in rows:
        try:
            m = json.loads(r[4] or "{}")
        except Exception:
            m = {}
        if ctype and m.get("ctype") != ctype:
            continue
        out.append({"id": r[0], "title": r[1], "ctype": m.get("ctype", ""),
                    "mentions": r[3], "last_ts": m.get("last_ts", "")})
        if len(out) >= limit:
            break
    db.close()
    return out
