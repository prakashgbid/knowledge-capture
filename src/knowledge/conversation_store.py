#!/usr/bin/env python3
"""Conversation graph store (Phase 2). Persists structured, enriched messages
and their typed edges — the conversation mesh from the Message Comprehension
Layer (docs/CONVERSATIONAL_INTELLIGENCE.md).

Schema (data/conversation.db):
  messages(msg_id PK, conversation_id, tenant, container, author, sent_at,
           date, weekday, time, body, speech_act, topic, gist, addressed_to,
           opens_topic, reply_to_msg_id, enriched_tier, created_at)
  edges(id PK, src_msg_id, rel, dst, dst_type, score, created_at)

Edges connect a message to: another message (reply_to / answers /
relates_to_message), a person (refers_to_person / addressed_to), or an entity
(refers_to_entity → 'jira:CSW-1234', 'system:diagrams', …). Read paths are simple
SQL; this is the substrate segment-retrieval + global memory build on."""
import hashlib
import os
import sqlite3
from datetime import datetime

_DB = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), "data", "conversation.db")

_MSG_EDGE_RELS = {"reply_to", "answers", "relates_to_message"}
_PERSON_RELS = {"refers_to_person", "addressed_to"}


def msg_id(conversation_id, author, sent_at, body):
    raw = f"{conversation_id}|{author}|{sent_at}|{(body or '')[:120]}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def connect(path=None):
    db = sqlite3.connect(path or _DB)
    db.execute("""CREATE TABLE IF NOT EXISTS messages(
        msg_id TEXT PRIMARY KEY, conversation_id TEXT, tenant TEXT, container TEXT,
        author TEXT, sent_at TEXT, date TEXT, weekday TEXT, time TEXT, body TEXT,
        speech_act TEXT, topic TEXT, gist TEXT, addressed_to TEXT,
        opens_topic INTEGER, reply_to_msg_id TEXT, enriched_tier INTEGER,
        created_at TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS edges(
        id INTEGER PRIMARY KEY AUTOINCREMENT, src_msg_id TEXT, rel TEXT,
        dst TEXT, dst_type TEXT, score REAL, created_at TEXT,
        UNIQUE(src_msg_id, rel, dst))""")
    db.execute("CREATE INDEX IF NOT EXISTS ix_msg_conv ON messages(conversation_id, sent_at)")
    db.execute("CREATE INDEX IF NOT EXISTS ix_msg_author ON messages(author)")
    db.execute("CREATE INDEX IF NOT EXISTS ix_edge_src ON edges(src_msg_id)")
    db.execute("CREATE INDEX IF NOT EXISTS ix_edge_rel ON edges(rel, dst)")
    db.commit()
    return db


def persist_enriched(db, enriched, conversation_id, tenant, container, tier=0):
    """Persist a batch of enriched nodes (from comprehension.tier0/comprehend).
    Edge dsts that reference an in-batch 'order' are resolved to msg_ids."""
    now = datetime.now().isoformat(timespec="seconds")
    # map batch order -> msg_id
    omap = {}
    for n in enriched:
        mid = msg_id(conversation_id, n.get("author"), n.get("sent_at"), n.get("body"))
        omap[n["order"]] = mid
    ins_m = ins_e = upd = 0
    for n in enriched:
        mid = omap[n["order"]]
        reply_mid = None
        for e in n.get("edges", []):
            if e["rel"] == "reply_to":
                reply_mid = omap.get(e["to"])
        row = (mid, conversation_id, tenant, container, n.get("author"),
               n.get("sent_at"), n.get("date"), n.get("weekday"), n.get("time"),
               n.get("body"), n.get("speech_act"), n.get("topic"), n.get("gist"),
               n.get("addressed_to"), 1 if n.get("opens_topic") else 0,
               reply_mid, tier, now)
        cur = db.execute("SELECT enriched_tier FROM messages WHERE msg_id=?", (mid,))
        exists = cur.fetchone()
        if exists is None:
            db.execute("""INSERT INTO messages VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", row)
            ins_m += 1
        else:
            # update enrichment (e.g., a later Tier-1 pass enriching a Tier-0 row)
            db.execute("""UPDATE messages SET speech_act=?, topic=?, gist=?,
                addressed_to=?, opens_topic=?, reply_to_msg_id=?, enriched_tier=?
                WHERE msg_id=?""",
                       (n.get("speech_act"), n.get("topic"), n.get("gist"),
                        n.get("addressed_to"), 1 if n.get("opens_topic") else 0,
                        reply_mid, max(tier, exists[0] or 0), mid))
            upd += 1
        # edges
        for e in n.get("edges", []):
            rel = e["rel"]
            if rel in _MSG_EDGE_RELS:
                dst = omap.get(e["to"]); dtype = "message"
                if dst is None:
                    continue
            elif rel in _PERSON_RELS:
                dst = str(e["to"]); dtype = "person"
            elif rel == "refers_to_entity":
                dst = str(e["to"]); dtype = "entity"
            else:
                dst = str(e.get("to")); dtype = "other"
            try:
                db.execute("""INSERT OR IGNORE INTO edges
                    (src_msg_id, rel, dst, dst_type, score, created_at)
                    VALUES(?,?,?,?,?,?)""",
                           (mid, rel, dst, dtype, e.get("score"), now))
                ins_e += db.total_changes and 1 or 0
            except Exception:
                pass
    db.commit()
    return {"messages_inserted": ins_m, "messages_updated": upd, "edges": ins_e}


# ---- read helpers ----------------------------------------------------------
def stats(db):
    m = db.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
    e = db.execute("SELECT COUNT(*) FROM edges").fetchone()[0]
    by_rel = dict(db.execute("SELECT rel, COUNT(*) FROM edges GROUP BY rel ORDER BY 2 DESC").fetchall())
    by_act = dict(db.execute("SELECT speech_act, COUNT(*) FROM messages WHERE speech_act IS NOT NULL GROUP BY speech_act ORDER BY 2 DESC").fetchall())
    return {"messages": m, "edges": e, "avg_edges": round(e / m, 2) if m else 0,
            "by_rel": by_rel, "by_speech_act": by_act}


def thread(db, conversation_id, limit=40):
    rows = db.execute("""SELECT msg_id, time, author, speech_act, topic, gist, body,
        addressed_to, reply_to_msg_id FROM messages WHERE conversation_id=?
        ORDER BY sent_at LIMIT ?""", (conversation_id, limit)).fetchall()
    return rows


def graphed_containers(db):
    """Container names that have a conversation graph (so the indexer can prefer
    the corrected, speaker-attributed segments over the raw message blobs)."""
    return {r[0] for r in db.execute(
        "SELECT DISTINCT container FROM messages WHERE container IS NOT NULL")}


def segment_chunks(db, window=8, gap_minutes=15):
    """Yield RAG chunk dicts (source_type='chat') built from the conversation
    graph: time/window-bounded, speaker-attributed, reply-annotated. This is the
    corrected replacement for indexer.chunk_chats on graphed conversations."""
    from datetime import datetime
    convs = [r[0] for r in db.execute(
        "SELECT DISTINCT conversation_id FROM messages")]
    out = []
    for conv in convs:
        rows = db.execute(
            "SELECT msg_id, tenant, container, author, sent_at, time, body, "
            "reply_to_msg_id FROM messages WHERE conversation_id=? ORDER BY sent_at",
            (conv,)).fetchall()
        if not rows:
            continue
        amap = {r[0]: (r[3], (r[6] or "")[:50]) for r in rows}  # msg_id -> (author, preview)
        tenant = rows[0][1] or "Workspace"
        container = rows[0][2] or "chat"
        # split into windows by gap + size
        groups, cur, last_dt = [], [], None
        for r in rows:
            try:
                dt = datetime.fromisoformat((r[4] or "").replace("Z", "+00:00"))
            except Exception:
                dt = None
            if cur and (len(cur) >= window or (last_dt and dt and
                        (dt - last_dt).total_seconds() > gap_minutes * 60)):
                groups.append(cur); cur = []
            cur.append(r); last_dt = dt
        if cur:
            groups.append(cur)
        for i, grp in enumerate(groups):
            lines = []
            for (_mid, _t, _c, author, sent_at, tm, body, reply_mid) in grp:
                ln = f"{tm or (sent_at or '')[:16]} {author}: {body}"
                if reply_mid and reply_mid in amap:
                    ra, rp = amap[reply_mid]
                    ln += f"  [↳ replying to {ra}: \"{rp}\"]"
                lines.append(ln)
            ts0 = grp[0][4] or ""
            txt = f"[{tenant} chat — {container}]\n" + "\n".join(lines)
            out.append({"source_type": "chat",
                        "source_id": f"conv:{container}|{ts0}|{i}",
                        "title": container, "url": "", "author": grp[0][3],
                        "ts": ts0, "tenant": tenant, "container": container,
                        "text": txt})
    return out


def open_questions(db, conversation_id):
    """Questions/requests that have no inbound 'answers' edge."""
    rows = db.execute("""SELECT m.msg_id, m.author, m.gist FROM messages m
        WHERE m.conversation_id=? AND m.speech_act IN ('question','request')
        AND m.msg_id NOT IN (SELECT dst FROM edges WHERE rel='answers')""",
                      (conversation_id,)).fetchall()
    return rows
