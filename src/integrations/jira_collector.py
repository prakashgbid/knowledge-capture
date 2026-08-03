#!/usr/bin/env python3
"""
PKA Jira Collector (priority #3 — source consolidation, READ-ONLY).

Pulls CSW issues live from Jira into the local store. Mirrors the proven request
pattern from the user's generate_excel_report.py: POST /rest/api/3/search/jql
with a JSON body and Basic (email:token) auth.

Credentials: read at runtime from the canonical creds file (NOT duplicated into
the repo or memory):
    ~/Library/CloudStorage/OneDrive-Workspace/Documents/ECS/productivity-reports/.jira_config
Override with JIRA_CONFIG env var.

Writes to data/sources.db -> table `jira_issues` (idempotent upsert on key).
Run on the Mac (needs network + creds): python3 src/integrations/jira_collector.py
"""
import argparse
import base64
import json
import os
import sqlite3
import urllib.request
import urllib.error
from datetime import datetime, timezone
from pathlib import Path

_BASE = Path(__file__).resolve().parents[2]
_DB = _BASE / "data" / "sources.db"
_DEFAULT_CFG = (Path.home() / "Library/CloudStorage/OneDrive-Workspace/Documents/ECS/"
                "productivity-reports/.jira_config")
FIELDS = ["key", "summary", "status", "issuetype", "assignee", "priority",
          "created", "updated", "resolutiondate", "components", "labels",
          "customfield_10002", "customfield_10004"]


def load_cfg():
    p = Path(os.environ.get("JIRA_CONFIG", str(_DEFAULT_CFG)))
    cfg = {}
    for ln in p.read_text().splitlines():
        if "=" in ln and not ln.strip().startswith("#"):
            k, v = ln.split("=", 1)
            cfg[k.strip()] = v.strip()
    return cfg


def _auth(cfg):
    raw = f"{cfg['JIRA_EMAIL']}:{cfg['JIRA_API_TOKEN']}".encode()
    return "Basic " + base64.b64encode(raw).decode()


def fetch(cfg, jql="project = CSW ORDER BY updated DESC", page_size=100, max_pages=60):
    url = f"https://{cfg['JIRA_INSTANCE']}/rest/api/3/search/jql"
    headers = {"Authorization": _auth(cfg), "Accept": "application/json",
               "Content-Type": "application/json"}
    issues, token, pages = [], None, 0
    while pages < max_pages:
        body = {"jql": jql, "maxResults": page_size, "fields": FIELDS}
        if token:
            body["nextPageToken"] = token
        req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                     headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.loads(r.read().decode())
        batch = data.get("issues", [])
        issues.extend(batch)
        pages += 1
        token = data.get("nextPageToken")
        if not token or not batch:
            break
    return issues


def _flat(issue):
    f = issue.get("fields", {})
    sp = f.get("customfield_10002") or f.get("customfield_10004")
    return {
        "key": issue.get("key"),
        "summary": f.get("summary", ""),
        "status": (f.get("status") or {}).get("name", ""),
        "type": (f.get("issuetype") or {}).get("name", ""),
        "assignee": (f.get("assignee") or {}).get("displayName") if f.get("assignee") else "Unassigned",
        "priority": (f.get("priority") or {}).get("name", ""),
        "created": f.get("created", ""),
        "updated": f.get("updated", ""),
        "resolved": f.get("resolutiondate", ""),
        "story_points": sp,
        "components": ", ".join(c.get("name", "") for c in (f.get("components") or [])),
        "labels": ", ".join(f.get("labels") or []),
    }


def store(rows):
    con = sqlite3.connect(str(_DB))
    con.execute("""CREATE TABLE IF NOT EXISTS jira_issues(
        key TEXT PRIMARY KEY, summary TEXT, status TEXT, type TEXT, assignee TEXT,
        priority TEXT, created TEXT, updated TEXT, resolved TEXT, story_points REAL,
        components TEXT, labels TEXT, pulled_at TEXT)""")
    now = datetime.now(timezone.utc).isoformat()
    for r in rows:
        con.execute("""INSERT INTO jira_issues
            (key,summary,status,type,assignee,priority,created,updated,resolved,
             story_points,components,labels,pulled_at)
            VALUES (:key,:summary,:status,:type,:assignee,:priority,:created,:updated,
             :resolved,:story_points,:components,:labels,:pulled_at)
            ON CONFLICT(key) DO UPDATE SET
              summary=excluded.summary,status=excluded.status,type=excluded.type,
              assignee=excluded.assignee,priority=excluded.priority,updated=excluded.updated,
              resolved=excluded.resolved,story_points=excluded.story_points,
              components=excluded.components,labels=excluded.labels,pulled_at=excluded.pulled_at""",
            {**r, "pulled_at": now})
    con.commit()
    n = con.execute("SELECT COUNT(*) FROM jira_issues").fetchone()[0]
    con.close()
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since-minutes", type=int, default=0,
                    help="incremental: only issues updated in the last N minutes "
                         "(merged into the existing store). 0 = full pull.")
    a = ap.parse_args()
    cfg = load_cfg()
    out = _BASE / "data" / "jira_live.json"

    if a.since_minutes:
        jql = (f"project = CSW AND updated >= -{a.since_minutes}m ORDER BY updated DESC")
        issues = fetch(cfg, jql=jql, max_pages=10)
        rows = [_flat(i) for i in issues]
        store(rows)  # DB upsert by key
        existing = []
        try:
            existing = json.loads(out.read_text())
        except Exception:
            pass
        by_key = {r["key"]: r for r in existing}
        for r in rows:
            by_key[r["key"]] = r
        merged = list(by_key.values())
        out.write_text(json.dumps(merged, indent=2, default=str))
        print(f"jira incremental ({a.since_minutes}m): {len(rows)} updated; "
              f"json now {len(merged)}")
        return

    print(f"Jira pull: {cfg.get('JIRA_INSTANCE')} as {cfg.get('JIRA_EMAIL')}")
    issues = fetch(cfg)
    rows = [_flat(i) for i in issues]
    total = store(rows)
    print(f"pulled {len(rows)} issues; jira_issues table now has {total} rows")
    out.write_text(json.dumps(rows, indent=2, default=str))
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
