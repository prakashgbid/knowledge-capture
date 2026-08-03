#!/usr/bin/env python3
"""
PKA Confluence Indexer — makes the Project space (ECSR) searchable.

For every page: title, URL, last-updated, version, labels, a text excerpt, and a
1-2 sentence LLM summary of what the page covers — so future "where's the doc on
X / the API details for Y" queries are instant.

Modes:
  full        index every page in the space (LLM-summarizes each)
  incremental re-check the space; only (re)index pages whose version changed
              (this is what the daily watcher runs)

Creds: ~/…/productivity-reports/.jira_config (Atlassian token, shared with Jira).
Store: sources.db -> table confluence_index. Run on the Mac (network + Ollama).
    ./.venv/bin/python src/integrations/confluence_indexer.py [--space ECSR] [--limit N] [--full|--incremental] [--no-llm]
"""
import argparse
import base64
import json
import re
import sqlite3
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

_BASE = Path(__file__).resolve().parents[2]
_DB = _BASE / "data" / "sources.db"
_CFG = Path.home() / "Library/CloudStorage/OneDrive-Workspace/Documents/ECS/productivity-reports/.jira_config"
OLLAMA = "http://localhost:11434/api/generate"
SUMMARY_MODEL = "qwen2.5:3b"   # fast; good enough for recall summaries


def cfg():
    c = {}
    for ln in _CFG.read_text().splitlines():
        if "=" in ln and not ln.strip().startswith("#"):
            k, v = ln.split("=", 1); c[k.strip()] = v.strip()
    return c


def _auth(c):
    return "Basic " + base64.b64encode(f"{c['JIRA_EMAIL']}:{c['JIRA_API_TOKEN']}".encode()).decode()


def _get(url, c):
    r = urllib.request.Request(url, headers={"Authorization": _auth(c), "Accept": "application/json"})
    with urllib.request.urlopen(r, timeout=30) as resp:
        return json.loads(resp.read().decode())


def _strip(html):
    t = re.sub(r"<[^>]+>", " ", html or "")
    t = re.sub(r"&[a-z]+;", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def llm_summary(title, text, model=SUMMARY_MODEL):
    prompt = (f"In 1-2 sentences, summarize what this Confluence page covers so it's "
              f"easy to find later. Be specific about systems/APIs/topics.\n\n"
              f"Title: {title}\nContent: {text[:2500]}")
    try:
        body = json.dumps({"model": model, "stream": False, "prompt": prompt}).encode()
        req = urllib.request.Request(OLLAMA, body, {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())["response"].strip()[:600]
    except Exception:
        return ""


def ensure_table(con):
    con.execute("""CREATE TABLE IF NOT EXISTS confluence_index(
        id TEXT PRIMARY KEY, space TEXT, title TEXT, url TEXT, updated TEXT,
        version INTEGER, labels TEXT, excerpt TEXT, summary TEXT, indexed_at TEXT)""")


def known_versions(con):
    try:
        return {r[0]: r[1] for r in con.execute("SELECT id, version FROM confluence_index")}
    except Exception:
        return {}


def index_space(space="ECSR", limit=None, incremental=False, use_llm=True):
    c = cfg()
    inst = c["JIRA_INSTANCE"]
    base = f"https://{inst}/wiki"
    con = sqlite3.connect(str(_DB)); ensure_table(con)
    seen_ver = known_versions(con) if incremental else {}

    start, page_size, n_new, n_upd, total = 0, 50, 0, 0, 0
    while True:
        url = (f"{base}/rest/api/content?spaceKey={space}&type=page&status=current"
               f"&limit={page_size}&start={start}"
               f"&expand=body.storage,version,metadata.labels")
        data = _get(url, c)
        results = data.get("results", [])
        if not results:
            break
        for p in results:
            total += 1
            pid = p["id"]
            ver = (p.get("version") or {}).get("number", 0)
            if incremental and seen_ver.get(pid) == ver:
                continue   # unchanged
            title = p.get("title", "")
            updated = (p.get("version") or {}).get("when", "")
            webui = (((p.get("_links") or {}).get("webui")) or "")
            urlp = base + webui
            labels = ", ".join(l.get("name", "") for l in
                               (((p.get("metadata") or {}).get("labels") or {}).get("results") or []))
            text = _strip((((p.get("body") or {}).get("storage") or {}).get("value")) or "")
            excerpt = text[:600]
            summary = llm_summary(title, text) if (use_llm and text) else excerpt[:200]
            con.execute("""INSERT INTO confluence_index
                (id,space,title,url,updated,version,labels,excerpt,summary,indexed_at)
                VALUES (?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET title=excluded.title,url=excluded.url,
                  updated=excluded.updated,version=excluded.version,labels=excluded.labels,
                  excerpt=excluded.excerpt,summary=excluded.summary,indexed_at=excluded.indexed_at""",
                (pid, space, title, urlp, updated, ver, labels, excerpt, summary,
                 datetime.now(timezone.utc).isoformat()))
            if pid in seen_ver:
                n_upd += 1
            else:
                n_new += 1
            if limit and (n_new + n_upd) >= limit:
                con.commit(); break
        con.commit()
        start += page_size
        if limit and (n_new + n_upd) >= limit:
            break
        if start >= data.get("size", 0) + start and len(results) < page_size:
            break
    grand = con.execute("SELECT COUNT(*) FROM confluence_index WHERE space=?", (space,)).fetchone()[0]
    con.close()
    print(f"{space}: scanned {total} pages, +{n_new} new / {n_upd} updated this run; index now {grand} pages")
    # export a lightweight searchable json for the dashboard
    _export(space)


def _export(space):
    con = sqlite3.connect(str(_DB))
    rows = [dict(zip(["id", "title", "url", "updated", "labels", "summary"], r))
            for r in con.execute(
                "SELECT id,title,url,updated,labels,summary FROM confluence_index "
                "WHERE space=? ORDER BY updated DESC", (space,))]
    con.close()
    (_BASE / "data" / "confluence_index.json").write_text(json.dumps(rows, indent=2, default=str))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--space", default="ECSR")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--incremental", action="store_true")
    ap.add_argument("--no-llm", action="store_true")
    a = ap.parse_args()
    index_space(a.space, a.limit, a.incremental, use_llm=not a.no_llm)


if __name__ == "__main__":
    main()
