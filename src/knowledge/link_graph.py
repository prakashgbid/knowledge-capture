#!/usr/bin/env python3
"""Link-traversal engine: turn entity mentions into full context.

Extracts entity references (Jira keys, PR numbers, Confluence page IDs, commit
hashes) from a question + retrieved chunks, resolves each to its FULL record via
the right source (Atlassian REST for Jira/Confluence; local JSON for PRs/commits),
follows one hop of neighbors, and returns context blocks for the generator.

Read-only. Disk-cached. Never raises into the answer path."""
import json
import os
import re
import time
import html as _html

import requests

_BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_DATA = os.path.join(_BASE, "data")
_CACHE = os.path.join(_DATA, "entity_cache")
_ATLAS_CFG = os.path.expanduser(
    "~/Library/CloudStorage/OneDrive-Workspace/Documents/ECS/productivity-reports/.jira_config")
_TTL = 12 * 3600
_session = requests.Session()

# ---- entity reference extraction ------------------------------------------
_RE_JIRA = re.compile(r"\b(CSW|ECSR|ECS|EM)-(\d+)\b")
_RE_PR = re.compile(r"(?:pull request|PR)\s*#?\s*(\d{2,6})\b", re.I)
_RE_CONF = re.compile(r"/wiki/spaces/[^/]+/pages/(\d+)")
_RE_COMMIT = re.compile(r"\bcommit\s+([0-9a-f]{7,40})\b", re.I)


def extract_entities(text):
    t = text or ""
    jira = {f"{m.group(1)}-{m.group(2)}" for m in _RE_JIRA.finditer(t) if int(m.group(2)) > 0}
    pr = {m.group(1) for m in _RE_PR.finditer(t)}
    conf = {m.group(1) for m in _RE_CONF.finditer(t)}
    commit = {m.group(1)[:12] for m in _RE_COMMIT.finditer(t)}
    return {"jira": jira, "pr": pr, "confluence": conf, "commit": commit}


# ---- cache ----------------------------------------------------------------
def _cache_get(kind, eid):
    p = os.path.join(_CACHE, kind, f"{eid}.json")
    try:
        st = json.load(open(p))
        if time.time() - st.get("_at", 0) < _TTL:
            return st.get("block")
    except Exception:
        pass
    return None


def _cache_put(kind, eid, block):
    try:
        d = os.path.join(_CACHE, kind)
        os.makedirs(d, exist_ok=True)
        json.dump({"_at": time.time(), "block": block}, open(os.path.join(d, f"{eid}.json"), "w"))
    except Exception:
        pass


# ---- atlassian auth -------------------------------------------------------
_atlas = {}


def _atlas_cfg():
    if _atlas:
        return _atlas
    try:
        for l in open(_ATLAS_CFG):
            if "=" in l and not l.strip().startswith("#"):
                k, v = l.strip().split("=", 1)
                _atlas[k] = v
    except Exception:
        pass
    return _atlas


def _strip_html(s):
    s = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", s or "", flags=re.S | re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = _html.unescape(s)
    return re.sub(r"\s+", " ", s).strip()


# ---- resolvers ------------------------------------------------------------
def resolve_jira(key):
    c = _cache_get("jira", key)
    if c:
        return c
    cfg = _atlas_cfg()
    if not cfg.get("JIRA_INSTANCE"):
        return None
    base = "https://" + cfg["JIRA_INSTANCE"]
    try:
        r = _session.get(base + f"/rest/api/2/issue/{key}",
                         params={"fields": "summary,description,status,assignee,priority,"
                                 "comment,issuelinks,components,labels,updated"},
                         auth=(cfg["JIRA_EMAIL"], cfg["JIRA_API_TOKEN"]), timeout=15)
        if r.status_code != 200:
            return None
        f = r.json().get("fields", {})
    except Exception:
        return None
    status = (f.get("status") or {}).get("name", "")
    assignee = (f.get("assignee") or {}).get("displayName", "Unassigned")
    pri = (f.get("priority") or {}).get("name", "")
    desc = (f.get("description") or "").strip()
    comments = (f.get("comment") or {}).get("comments", [])
    clines = "\n".join(f"  - {(c.get('author') or {}).get('displayName','')}: "
                       f"{re.sub(chr(92)+'s+',' ',c.get('body',''))[:400]}" for c in comments[-8:])
    links, link_keys = [], []
    for il in f.get("issuelinks", []) or []:
        o = il.get("outwardIssue") or il.get("inwardIssue") or {}
        if o.get("key"):
            rel = (il.get("type") or {}).get("outward") or (il.get("type") or {}).get("name", "rel")
            links.append(f"{rel} {o['key']} ({(o.get('fields') or {}).get('summary','')[:50]})")
            link_keys.append(o["key"])
    txt = (f"JIRA {key} [{status}] — {f.get('summary','')}\n"
           f"Assignee: {assignee} | Priority: {pri}\n"
           f"Description:\n{desc[:2500]}\n"
           + (f"Linked issues: {'; '.join(links[:10])}\n" if links else "")
           + (f"Recent comments ({len(comments)}):\n{clines}" if comments else ""))
    block = {"kind": "jira", "id": key, "title": f"{key}: {f.get('summary','')}"[:120],
             "url": base + f"/browse/{key}", "text": txt[:4000],
             "neighbors": link_keys[:6]}
    _cache_put("jira", key, block)
    return block


def resolve_confluence(page_id):
    c = _cache_get("confluence", page_id)
    if c:
        return c
    cfg = _atlas_cfg()
    if not cfg.get("JIRA_INSTANCE"):
        return None
    base = "https://" + cfg["JIRA_INSTANCE"]
    try:
        r = _session.get(base + f"/wiki/rest/api/content/{page_id}",
                         params={"expand": "body.storage,version,space"},
                         auth=(cfg["JIRA_EMAIL"], cfg["JIRA_API_TOKEN"]), timeout=15)
        if r.status_code != 200:
            return None
        d = r.json()
    except Exception:
        return None
    body = _strip_html(d.get("body", {}).get("storage", {}).get("value", ""))
    title = d.get("title", "")
    url = base + "/wiki" + (d.get("_links", {}).get("webui", "") or f"/pages/{page_id}")
    txt = f"CONFLUENCE page: {title}\n{body[:3500]}"
    block = {"kind": "confluence", "id": page_id, "title": title[:120],
             "url": url, "text": txt[:4000], "neighbors": []}
    _cache_put("confluence", page_id, block)
    return block


_pr_idx = None
_commit_idx = None


def _load_pr_idx():
    global _pr_idx
    if _pr_idx is not None:
        return _pr_idx
    _pr_idx = {}
    try:
        d = json.load(open(os.path.join(_DATA, "bitbucket_prs.json")))
        for pr in d.get("pull_requests", []):
            _pr_idx[str(pr.get("id"))] = pr
    except Exception:
        pass
    return _pr_idx


def resolve_pr(num):
    pr = _load_pr_idx().get(str(num))
    if not pr:
        return None
    revs = ", ".join(f"{r['name']}{'(approved)' if r.get('approved') else ''}"
                     for r in pr.get("reviewers", []))
    cmts = "\n".join(f"  - {c.get('author','')}: {c.get('text','')[:300]}"
                     for c in pr.get("comments", [])[:12])
    txt = (f"PR #{pr.get('id')} [{pr.get('state')}] {pr.get('repo')} — {pr.get('title')}\n"
           f"Author: {pr.get('author')} | {pr.get('from_branch')} -> {pr.get('to_branch')}\n"
           f"Reviewers: {revs}\n"
           f"Description:\n{pr.get('description','')[:1500]}\n"
           + (f"Comments:\n{cmts}" if cmts else ""))
    return {"kind": "pr", "id": str(num), "title": f"PR #{pr.get('id')}: {pr.get('title')}"[:120],
            "url": pr.get("url", ""), "text": txt[:4000],
            "neighbors": pr.get("tickets", [])[:5]}


def _load_commit_idx():
    global _commit_idx
    if _commit_idx is not None:
        return _commit_idx
    _commit_idx = {}
    try:
        d = json.load(open(os.path.join(_DATA, "git_history.json")))
        for c in d.get("commits", []):
            _commit_idx[c.get("hash", "")[:12]] = c
    except Exception:
        pass
    return _commit_idx


def resolve_commit(h):
    c = _load_commit_idx().get(h[:12])
    if not c:
        return None
    txt = (f"COMMIT {c.get('hash')} [{c.get('repo')}] by {c.get('author')} on {c.get('date')}\n"
           f"{c.get('text','')}\nFiles: {', '.join(c.get('files',[])[:20])}")
    return {"kind": "commit", "id": h[:12], "title": (c.get("subject") or "")[:120],
            "url": "", "text": txt[:3000], "neighbors": c.get("tickets", [])[:4]}


# ---- top-level expansion --------------------------------------------------
def expand(question, chunks, max_entities=6, follow_hops=True):
    """Return a list of resolved entity context blocks for question + top chunks.
    Mentions in the QUESTION and earliest (highest-ranked) chunks win priority."""
    seen = {"jira": [], "pr": [], "confluence": [], "commit": []}
    order = []

    def add(found):
        for kind in ("jira", "pr", "confluence", "commit"):
            for e in found.get(kind, []):
                if e not in seen[kind]:
                    seen[kind].append(e)
                    order.append((kind, e))

    add(extract_entities(question))
    for ch in (chunks or [])[:8]:
        add(extract_entities(ch.get("text", "")))

    resolvers = {"jira": resolve_jira, "pr": resolve_pr,
                 "confluence": resolve_confluence, "commit": resolve_commit}
    blocks, resolved_ids = [], set()
    queue = list(order)
    while queue and len(blocks) < max_entities:
        kind, eid = queue.pop(0)
        if (kind, eid) in resolved_ids:
            continue
        resolved_ids.add((kind, eid))
        try:
            b = resolvers[kind](eid)
        except Exception:
            b = None
        if not b:
            continue
        blocks.append(b)
        # one hop: queue neighbor tickets (resolve as jira) if room
        if follow_hops:
            for nb in b.get("neighbors", [])[:3]:
                if re.match(r"^(CSW|ECSR|ECS|EM)-\d+$", nb) and ("jira", nb) not in resolved_ids:
                    queue.append(("jira", nb))
    return blocks


if __name__ == "__main__":
    import sys
    q = " ".join(sys.argv[1:]) or "What is the status of CSW-3374 and its PR?"
    for b in expand(q, [], max_entities=5):
        print(f"\n### {b['kind'].upper()} {b['id']} — {b['title']}\n{b['text'][:300]}...")
