#!/usr/bin/env python3
"""Unified To-Do store for PKA. data/todos.db. Holds manual todos + non-destructive
pull-ins (promotions) of My Radar involvement items and meeting action-items. The
origin records (involvement.db, tasks.db) are NEVER mutated — todos only reference
them by id. 100% local."""
import os
import sqlite3
import time
from datetime import datetime

_BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_DB = os.path.join(_BASE, "data", "todos.db")
SOURCES = ("manual", "radar", "meeting", "pka")


def _conn():
    c = sqlite3.connect(_DB, timeout=30)
    c.execute("PRAGMA journal_mode=WAL")
    return c


def init():
    c = _conn()
    c.execute("""CREATE TABLE IF NOT EXISTS todos(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL, notes TEXT,
        source TEXT DEFAULT 'manual', source_ref TEXT, source_url TEXT,
        status TEXT DEFAULT 'open', priority TEXT DEFAULT 'med', due TEXT,
        created_at TEXT, completed_at TEXT, sort_index REAL DEFAULT 0)""")
    c.execute("CREATE INDEX IF NOT EXISTS ix_todo_status ON todos(status, sort_index)")
    # dedup guard for promotions: one todo per (source, source_ref)
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_todo_src ON todos(source, source_ref) "
              "WHERE source_ref IS NOT NULL")
    c.commit()
    c.close()


def add(title, notes="", source="manual", source_ref=None, source_url="",
        priority="med", due=None):
    init()
    if not (title or "").strip():
        return None
    now = datetime.now().isoformat(timespec="seconds")
    c = _conn()
    try:
        cur = c.execute(
            "INSERT INTO todos(title,notes,source,source_ref,source_url,status,priority,"
            "due,created_at,sort_index) VALUES(?,?,?,?,?,'open',?,?,?,?)",
            (title.strip()[:300], (notes or "")[:2000], source, source_ref, source_url,
             priority, due, now, time.time()))
        c.commit()
        return cur.lastrowid
    except sqlite3.IntegrityError:
        # already promoted — return the existing id
        row = c.execute("SELECT id FROM todos WHERE source=? AND source_ref=?",
                        (source, source_ref)).fetchone()
        return row[0] if row else None
    finally:
        c.close()


def update(todo_id, **fields):
    init()
    allowed = {"title", "notes", "status", "priority", "due", "sort_index"}
    sets, args = [], []
    for k, v in fields.items():
        if k in allowed:
            sets.append(f"{k}=?")
            args.append(v)
    if "status" in fields and fields["status"] == "done":
        sets.append("completed_at=?")
        args.append(datetime.now().isoformat(timespec="seconds"))
    if not sets:
        return 0
    args.append(todo_id)
    c = _conn()
    c.execute(f"UPDATE todos SET {','.join(sets)} WHERE id=?", args)
    c.commit()
    n = c.total_changes
    c.close()
    return n


def delete(todo_id):
    init()
    c = _conn()
    c.execute("DELETE FROM todos WHERE id=?", (todo_id,))
    c.commit()
    n = c.total_changes
    c.close()
    return n


def list_todos(status=None):
    init()
    c = _conn()
    q = "SELECT id,title,notes,source,source_ref,source_url,status,priority,due," \
        "created_at,completed_at,sort_index FROM todos"
    args = []
    if status:
        q += " WHERE status=?"
        args.append(status)
    q += " ORDER BY CASE priority WHEN 'high' THEN 0 WHEN 'med' THEN 1 ELSE 2 END, " \
         "sort_index DESC, id DESC"
    cols = ["id", "title", "notes", "source", "source_ref", "source_url", "status",
            "priority", "due", "created_at", "completed_at", "sort_index"]
    rows = [dict(zip(cols, r)) for r in c.execute(q, args).fetchall()]
    c.close()
    return rows


def counts():
    init()
    c = _conn()
    out = dict(c.execute("SELECT status, COUNT(*) FROM todos GROUP BY status").fetchall())
    c.close()
    return out


if __name__ == "__main__":
    init()
    print("todos.db ready at", _DB, "| counts:", counts())
