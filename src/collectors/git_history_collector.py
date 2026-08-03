#!/usr/bin/env python3
"""Git history collector — reads commit history from cloned Bitbucket repos via
local git (SSH key already configured; no API token needed). Captures commit
messages (which include PR titles + CSW ticket refs from merge commits), authors,
dates, and changed files. Writes data/git_history.json for the RAG indexer.

Default window = last 5 months; pass --since 'N years ago' / --all for deep
history going back years. Runs on the Mac (your-org.example.com is internal — only
reachable there), so invoke via the mac-bridge.
"""
import argparse
import json
import os
import re
import subprocess
from datetime import datetime

_BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_OUT = os.path.join(_BASE, "data", "git_history.json")

# repo path -> (tenant, friendly name). Add more repos here as they're cloned.
_REPOS = {
    os.path.expanduser("~/Project-web"): ("Workspace", "Project-web"),
}

_RS, _US, _BE = "@@C@@", "\x1f", "@@E@@"
_FMT = f"{_RS}%H{_US}%an{_US}%ae{_US}%ad{_US}%s{_US}%b{_US}{_BE}"
_PR_RE = re.compile(r"[Pp]ull request #(\d+)")
_TICKET_RE = re.compile(r"CSW-\d+")


def _run(repo, args):
    return subprocess.run(["git", "-C", repo] + args, capture_output=True,
                          text=True, timeout=180).stdout


def collect_repo(repo, tenant, name, since, fetch=True, max_files=40):
    if not os.path.isdir(os.path.join(repo, ".git")):
        print(f"[git] skip (not a repo): {repo}")
        return []
    if fetch:
        try:
            subprocess.run(["git", "-C", repo, "fetch", "--all", "--quiet"],
                           capture_output=True, text=True, timeout=300)
        except Exception as e:
            print(f"[git] fetch warning {name}: {e}")
    rng = [] if since == "ALL" else [f"--since={since}"]
    out = _run(repo, ["log", "--all", "--date=short", f"--pretty=tformat:{_FMT}",
                      "--name-only"] + rng)
    commits, seen = [], set()
    for block in out.split(_RS):
        block = block.strip()
        if not block:
            continue
        head, _, files_part = block.partition(_BE)
        fields = head.split(_US)
        if len(fields) < 6:
            continue
        h, an, ae, ad, subj, body = fields[0], fields[1], fields[2], fields[3], fields[4], fields[5]
        if h in seen:
            continue
        seen.add(h)
        files = [f.strip() for f in files_part.splitlines() if f.strip()][:max_files]
        text = (subj + ("\n" + body if body.strip() else "")).strip()
        pr = _PR_RE.search(subj + " " + body)
        commits.append({
            "repo": name, "tenant": tenant, "hash": h[:12], "author": an,
            "author_email": ae, "date": ad, "subject": subj[:300],
            "body": body[:1500], "text": text[:1800],
            "files": files, "n_files": len(files),
            "pr_number": pr.group(1) if pr else None,
            "tickets": sorted(set(_TICKET_RE.findall(subj + " " + body))),
        })
    print(f"[git] {name}: {len(commits)} commits (since={since})")
    return commits


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="5 months ago",
                    help="git --since value, or 'ALL' for full history")
    ap.add_argument("--since-minutes", type=int, default=0,
                    help="incremental: only commits from the last N minutes, "
                         "merged into the existing store by hash (for ~5-min runs)")
    ap.add_argument("--no-fetch", action="store_true")
    a = ap.parse_args()
    since = f"{a.since_minutes} minutes ago" if a.since_minutes else a.since
    all_commits = []
    for repo, (tenant, name) in _REPOS.items():
        all_commits += collect_repo(repo, tenant, name, since, fetch=not a.no_fetch)

    if a.since_minutes:
        # merge into the existing store by hash (keep full history, add new)
        existing = []
        try:
            existing = json.load(open(_OUT)).get("commits", [])
        except Exception:
            pass
        by_hash = {c.get("hash"): c for c in existing}
        for c in all_commits:
            by_hash[c.get("hash")] = c
        merged = list(by_hash.values())
        payload = {"generated_at": datetime.now().isoformat(),
                   "incremental_minutes": a.since_minutes,
                   "count": len(merged), "commits": merged}
        os.makedirs(os.path.dirname(_OUT), exist_ok=True)
        with open(_OUT, "w") as f:
            json.dump(payload, f)
        print(f"[git] incremental ({a.since_minutes}m): {len(all_commits)} new; "
              f"store now {len(merged)} commits")
        return

    payload = {"generated_at": datetime.now().isoformat(),
               "since": a.since, "count": len(all_commits), "commits": all_commits}
    os.makedirs(os.path.dirname(_OUT), exist_ok=True)
    with open(_OUT, "w") as f:
        json.dump(payload, f)
    print(f"[git] wrote {len(all_commits)} commits -> {_OUT}")


if __name__ == "__main__":
    main()
