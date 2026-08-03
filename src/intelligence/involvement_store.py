#!/usr/bin/env python3
"""Persistence for the Involvement Engine — the single ranked list of everything
that needs User. SQLite at data/involvement.db.

Each item is stable-keyed so re-runs UPDATE (refresh score / last_seen) rather
than duplicate, and user status (done/snooze/dismiss) survives across runs.
100% local. Read-only w.r.t. work systems — items only ever SUGGEST actions.
"""
import hashlib
import json
import os
import sqlite3
import time
from datetime import datetime

_BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_DB = os.path.join(_BASE, "data", "involvement.db")

TYPES = ("question_to_me", "assigned_to_me", "my_promise", "my_open_question",
         "implied", "fyi")


def _conn():
    c = sqlite3.connect(_DB, timeout=30)
    c.execute("PRAGMA journal_mode=WAL")
    return c


def init():
    c = _conn()
    c.execute("""CREATE TABLE IF NOT EXISTS items(
        item_id TEXT PRIMARY KEY,
        type TEXT, tier TEXT,
        title TEXT, context TEXT,
        counterparties TEXT,
        suggested_action TEXT, draft TEXT, action_kind TEXT,
        source TEXT, source_ref TEXT, url TEXT, container TEXT,
        occurred_at TEXT,
        confidence REAL, urgency REAL, importance REAL, score REAL,
        status TEXT DEFAULT 'open',
        first_seen TEXT, last_seen TEXT, snooze_until TEXT)""")
    c.execute("CREATE INDEX IF NOT EXISTS ix_inv_status ON items(status, score)")
    c.execute("CREATE INDEX IF NOT EXISTS ix_inv_type ON items(type)")
    c.commit()
    c.close()


def make_id(type_, source, key):
    return hashlib.sha256(f"{type_}|{source}|{key}".encode("utf-8")).hexdigest()[:20]


def _recency(occurred_at):
    """0..1, newer = higher; ~14-day half-life."""
    try:
        dt = datetime.fromisoformat((occurred_at or "")[:19])
        age_days = max(0.0, (datetime.now() - dt).total_seconds() / 86400)
        return 0.5 ** (age_days / 14.0)
    except Exception:
        return 0.3


def score_of(confidence, urgency, importance, occurred_at):
    r = _recency(occurred_at)
    return round(0.40 * confidence + 0.28 * urgency + 0.20 * importance + 0.12 * r, 4)


def upsert(item: dict):
    """Insert or refresh. Preserves status, snooze, and first_seen across runs."""
    init()
    now = datetime.now().isoformat(timespec="seconds")
    conf = float(item.get("confidence", 0.5))
    urg = float(item.get("urgency", 0.4))
    imp = float(item.get("importance", 0.4))
    occ = item.get("occurred_at") or ""
    sc = score_of(conf, urg, imp, occ)
    iid = item["item_id"]
    c = _conn()
    ex = c.execute("SELECT first_seen, status FROM items WHERE item_id=?", (iid,)).fetchone()
    first_seen = ex[0] if ex else now
    status = ex[1] if ex else "open"
    c.execute("""INSERT INTO items(item_id,type,tier,title,context,counterparties,
        suggested_action,draft,action_kind,source,source_ref,url,container,occurred_at,
        confidence,urgency,importance,score,status,first_seen,last_seen,snooze_until)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(item_id) DO UPDATE SET
          tier=excluded.tier, title=excluded.title, context=excluded.context,
          counterparties=excluded.counterparties, suggested_action=excluded.suggested_action,
          draft=excluded.draft, action_kind=excluded.action_kind, url=excluded.url,
          container=excluded.container, occurred_at=excluded.occurred_at,
          confidence=excluded.confidence, urgency=excluded.urgency,
          importance=excluded.importance, score=excluded.score, last_seen=excluded.last_seen""",
              (iid, item.get("type"), item.get("tier"), item.get("title"),
               item.get("context"), item.get("counterparties"),
               item.get("suggested_action"), item.get("draft"), item.get("action_kind"),
               item.get("source"), item.get("source_ref"), item.get("url"),
               item.get("container"), occ, conf, urg, imp, sc, status, first_seen, now,
               item.get("snooze_until")))
    c.commit()
    c.close()
    return iid


def list_items(status="open", tier=None, type_=None, limit=200, include_snoozed=False):
    init()
    c = _conn()
    q = "SELECT * FROM items WHERE 1=1"
    args = []
    if status:
        q += " AND status=?"
        args.append(status)
    if tier:
        q += " AND tier=?"
        args.append(tier)
    if type_:
        q += " AND type=?"
        args.append(type_)
    if status == "open" and not include_snoozed:
        now = datetime.now().isoformat(timespec="seconds")
        q += " AND (snooze_until IS NULL OR snooze_until < ?)"
        args.append(now)
    q += " ORDER BY score DESC LIMIT ?"
    args.append(limit)
    cur = c.execute(q, args)
    cols = [d[0] for d in cur.description]
    rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    c.close()
    return rows


def set_status(item_id, status, snooze_until=None):
    init()
    c = _conn()
    c.execute("UPDATE items SET status=?, snooze_until=? WHERE item_id=?",
              (status, snooze_until, item_id))
    c.commit()
    n = c.total_changes
    c.close()
    return n


def seen_source_refs(within_days=3):
    """source_refs already turned into items recently — lets the engine skip
    re-enriching the same messages every cycle (cheap steady-state)."""
    init()
    from datetime import timedelta
    cut = (datetime.now() - timedelta(days=within_days)).isoformat(timespec="seconds")
    c = _conn()
    refs = {r[0] for r in c.execute(
        "SELECT source_ref FROM items WHERE last_seen >= ? AND source_ref IS NOT NULL",
        (cut,)).fetchall()}
    c.close()
    return refs


def counts():
    init()
    c = _conn()
    out = {}
    for row in c.execute("SELECT status, COUNT(*) FROM items GROUP BY status"):
        out[row[0]] = row[1]
    out["by_type"] = dict(c.execute(
        "SELECT type, COUNT(*) FROM items WHERE status='open' GROUP BY type").fetchall())
    out["by_tier"] = dict(c.execute(
        "SELECT tier, COUNT(*) FROM items WHERE status='open' GROUP BY tier").fetchall())
    c.close()
    return out


if __name__ == "__main__":
    init()
    print("involvement.db initialized at", _DB)
    print(json.dumps(counts(), indent=2))
