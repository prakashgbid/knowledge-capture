#!/usr/bin/env python3
"""Bitbucket Server PR collector — READ-ONLY. Pulls pull requests + their
descriptions, reviewers/approvals, and comment threads (the discussion that does
NOT exist in git) from your-org.example.com via the HTTP access token.

Internal host — only reachable from the Mac, so run via the mac-bridge. Default
window = PRs updated in the last 150 days; --since-days N / --all for deeper
history. Writes data/bitbucket_prs.json for the RAG indexer.
"""
import argparse
import json
import os
import re
import time
from datetime import datetime

import requests
import urllib3

urllib3.disable_warnings()

_BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_CFG = os.path.join(_BASE, "config", ".bitbucket_config")
_OUT = os.path.join(_BASE, "data", "bitbucket_prs.json")

# (projectKey, repoSlug, tenant). Add more repos as needed.
_REPOS = [("csweb", "Project-web", "Workspace")]
_TICKET_RE = re.compile(r"CSW-\d+")


def _cfg():
    c = {}
    for line in open(_CFG):
        line = line.strip()
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            c[k] = v
    return c


def _flatten_comment(c, out):
    """Recursively collect a comment + its nested replies."""
    txt = (c.get("text") or "").strip()
    if txt:
        out.append({"author": (c.get("author") or {}).get("displayName", ""),
                    "text": txt[:1500],
                    "created": c.get("createdDate")})
    for r in c.get("comments", []) or []:
        _flatten_comment(r, out)


class BitbucketClient:
    def __init__(self, base, token):
        self.base = base.rstrip("/")
        self.s = requests.Session()
        self.s.headers.update({"Authorization": "Bearer " + token,
                               "Accept": "application/json"})
        self.s.verify = False

    def _paged(self, path, params=None, hard_cap=100000):
        params = dict(params or {})
        start, got = 0, 0
        while True:
            params["start"] = start
            r = self.s.get(self.base + path, params=params, timeout=30)
            r.raise_for_status()
            d = r.json()
            for v in d.get("values", []):
                yield v
                got += 1
                if got >= hard_cap:
                    return
            if d.get("isLastPage", True):
                return
            start = d.get("nextPageStart", start + len(d.get("values", [])))

    def pull_requests(self, proj, repo, since_ms, max_prs):
        path = f"/rest/api/1.0/projects/{proj}/repos/{repo}/pull-requests"
        n = 0
        for pr in self._paged(path, {"state": "ALL", "order": "NEWEST", "limit": 50}):
            upd = pr.get("updatedDate", 0)
            if since_ms and upd < since_ms:
                return                       # NEWEST order -> rest are older
            yield pr
            n += 1
            if n >= max_prs:
                return

    def activities(self, proj, repo, pr_id):
        path = f"/rest/api/1.0/projects/{proj}/repos/{repo}/pull-requests/{pr_id}/activities"
        return self._paged(path, {"limit": 100}, hard_cap=400)


def collect():
    cfg = _cfg()
    cli = BitbucketClient(cfg["BITBUCKET_BASE"], cfg["BITBUCKET_TOKEN"])
    base_web = cfg["BITBUCKET_BASE"].rstrip("/")

    ap = argparse.ArgumentParser()
    ap.add_argument("--since-days", type=int, default=150)
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--max-prs", type=int, default=3000)
    ap.add_argument("--comments", action="store_true", default=True)
    ap.add_argument("--updated-since-minutes", type=int, default=0,
                    help="incremental: only PRs updated in the last N minutes, "
                         "merged into the existing store. Lightweight for ~5-min runs.")
    a = ap.parse_args()
    incremental = a.updated_since_minutes > 0
    if incremental:
        since_ms = int((time.time() - a.updated_since_minutes * 60) * 1000)
    else:
        since_ms = 0 if a.all else int((time.time() - a.since_days * 86400) * 1000)

    out = []
    for proj, repo, tenant in _REPOS:
        c = 0
        for pr in cli.pull_requests(proj, repo, since_ms, a.max_prs):
            pid = pr.get("id")
            title = pr.get("title") or ""
            desc = pr.get("description") or ""
            reviewers = [{"name": (rv.get("user") or {}).get("displayName", ""),
                          "approved": rv.get("approved", False),
                          "status": rv.get("status", "")}
                         for rv in pr.get("reviewers", [])]
            comments = []
            if a.comments:
                try:
                    for act in cli.activities(proj, repo, pid):
                        if act.get("action") == "COMMENTED" and act.get("comment"):
                            _flatten_comment(act["comment"], comments)
                except Exception as e:
                    print(f"[bb] activities err PR#{pid}: {str(e)[:60]}")
            blob = title + " " + desc + " " + " ".join(x["text"] for x in comments)
            out.append({
                "repo": repo, "tenant": tenant, "id": pid, "title": title[:300],
                "description": desc[:3000], "state": pr.get("state"),
                "author": (pr.get("author") or {}).get("user", {}).get("displayName", ""),
                "created": pr.get("createdDate"), "updated": pr.get("updatedDate"),
                "from_branch": (pr.get("fromRef") or {}).get("displayId", ""),
                "to_branch": (pr.get("toRef") or {}).get("displayId", ""),
                "reviewers": reviewers,
                "approvals": [r["name"] for r in reviewers if r["approved"]],
                "comments": comments[:60], "comment_count": len(comments),
                "tickets": sorted(set(_TICKET_RE.findall(blob))),
                "url": f"{base_web}/projects/{proj.upper()}/repos/{repo}/pull-requests/{pid}/overview",
            })
            c += 1
            if c % 100 == 0:
                print(f"[bb] {repo}: {c} PRs (+comments) ...", flush=True)
        print(f"[bb] {repo}: {c} PRs collected", flush=True)

    if incremental:
        # Merge the recently-updated PRs into the existing store by id.
        existing = []
        try:
            existing = json.load(open(_OUT)).get("pull_requests", [])
        except Exception:
            pass
        by_id = {str(p.get("id")): p for p in existing}
        for p in out:
            by_id[str(p.get("id"))] = p
        merged = list(by_id.values())
        payload = {"generated_at": datetime.now().isoformat(),
                   "incremental_minutes": a.updated_since_minutes,
                   "count": len(merged), "pull_requests": merged}
        with open(_OUT, "w") as f:
            json.dump(payload, f)
        print(f"[bb] incremental ({a.updated_since_minutes}m): {len(out)} updated; "
              f"store now {len(merged)} PRs")
        return

    payload = {"generated_at": datetime.now().isoformat(),
               "since_days": (None if a.all else a.since_days),
               "count": len(out), "pull_requests": out}
    with open(_OUT, "w") as f:
        json.dump(payload, f)
    print(f"[bb] wrote {len(out)} PRs -> {_OUT}")


if __name__ == "__main__":
    collect()
