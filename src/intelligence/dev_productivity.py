#!/usr/bin/env python3
"""Developer Productivity — per-developer + team metrics for day-to-day tracking.
Models the existing productivity Excel (Jira per-ticket) and ENRICHES with git
commits + Bitbucket PRs. Deterministic (no LLM). Caches to data/dev_productivity.json.
Read-only over already-captured data. 100% local."""
import collections
import json
import os
from datetime import datetime, timedelta

_BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_DATA = os.path.join(_BASE, "data")
_OUT = os.path.join(_DATA, "dev_productivity.json")

# Known name aliases (git/PR author -> canonical Jira display name). Seed/empty;
# extend as mismatches are spotted. Keys are lowercased.
_ALIAS = {}

_DONE = {"done", "closed", "resolved"}
_PROGRESS = {"in development", "in review", "in test", "in uat", "in progress"}


def _norm(name):
    """Canonical identity key independent of name format ('First Last' vs
    'Last, First' vs with middle initials) — token-set match. Merges Jira
    assignees with git/PR authors."""
    import re
    toks = sorted({t for t in re.split(r"[^a-z0-9]+", (name or "").lower()) if len(t) > 1})
    key = " ".join(toks) or (name or "").strip().lower()
    return _ALIAS.get(key, key)


def _pretty(name):
    """'Last, First' -> 'First Last' for display; leave others as-is."""
    n = (name or "").strip()
    if "," in n:
        parts = [p.strip() for p in n.split(",", 1)]
        if len(parts) == 2 and parts[1]:
            return f"{parts[1]} {parts[0]}"
    return n


def _load(name):
    try:
        return json.load(open(os.path.join(_DATA, name)))
    except Exception:
        return None


def _parse(d):
    if not d:
        return None
    s = str(d)[:19]
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(s[:len(fmt) + 2] if "%H" in fmt else s[:10], fmt)
        except Exception:
            continue
    try:
        return datetime.fromisoformat(s)
    except Exception:
        return None


def _bucket(dt, anchor):
    """2-week bucket index from an anchor date."""
    if not dt:
        return None
    return (dt - anchor).days // 14


def compute(window_days=30):
    jira = _load("jira_live.json") or []
    git = (_load("git_history.json") or {}).get("commits", [])
    prs = (_load("bitbucket_prs.json") or {}).get("pull_requests", [])

    now = datetime.now()
    win_cut = now - timedelta(days=window_days)
    anchor = now - timedelta(days=now.weekday())  # week-aligned bucket anchor

    devs = collections.defaultdict(lambda: {
        "name": "", "jira": collections.Counter(), "by_type": collections.Counter(),
        "points_total": 0.0, "points_done": 0.0, "res_days": [], "carryover": 0,
        "git": collections.Counter(), "repos": set(),
        "prs": collections.Counter(), "merge_days": [], "comments_recv": 0,
        "daily": collections.defaultdict(lambda: collections.Counter()),
    })
    display = {}

    # ---- Jira ----
    for it in jira:
        who = it.get("assignee")
        if not who or who.lower() in ("unassigned", "none", ""):
            continue
        k = _norm(who)
        display.setdefault(k, _pretty(who))
        d = devs[k]
        d["jira"]["assigned"] += 1
        d["by_type"][it.get("type") or "Other"] += 1
        st = (it.get("status") or "").lower()
        sp = it.get("story_points") or 0
        try:
            sp = float(sp)
        except Exception:
            sp = 0.0
        d["points_total"] += sp
        created = _parse(it.get("created"))
        resolved = _parse(it.get("resolved"))
        is_done = st in _DONE or resolved is not None
        if is_done:
            d["jira"]["resolved"] += 1
            d["points_done"] += sp
            if it.get("type") == "Bug":
                d["jira"]["bugs_resolved"] += 1
            if created and resolved:
                d["res_days"].append(max(0, (resolved - created).days))
                if _bucket(created, anchor) != _bucket(resolved, anchor):
                    d["carryover"] += 1
            if resolved and resolved >= win_cut:
                d["daily"][resolved.strftime("%Y-%m-%d")]["resolved"] += 1
        else:
            if st in _PROGRESS:
                d["jira"]["in_progress"] += 1
            if st == "blocked":
                d["jira"]["blocked"] += 1
            d["jira"]["open"] += 1
            if created and _bucket(created, anchor) != _bucket(now, anchor):
                d["carryover"] += 1
        if it.get("type") == "Bug":
            d["jira"]["bugs"] += 1

    # ---- Git commits ----
    for c in git:
        who = c.get("author")
        if not who:
            continue
        k = _norm(who)
        display.setdefault(k, _pretty(who))
        d = devs[k]
        d["git"]["commits"] += 1
        d["git"]["files"] += int(c.get("n_files") or 0)
        if c.get("repo"):
            d["repos"].add(c["repo"])
        if c.get("tickets"):
            d["git"]["ticketed"] += 1
        cd = _parse(c.get("date"))
        if cd and cd >= win_cut:
            d["daily"][cd.strftime("%Y-%m-%d")]["commits"] += 1

    # ---- PRs ----
    for p in prs:
        who = p.get("author")
        if who:
            k = _norm(who)
            display.setdefault(k, _pretty(who))
            d = devs[k]
            d["prs"]["authored"] += 1
            if (p.get("state") or "").upper() == "MERGED":
                d["prs"]["merged"] += 1
                c0, c1 = _parse(p.get("created")), _parse(p.get("updated"))
                if c0 and c1:
                    d["merge_days"].append(max(0, (c1 - c0).days))
            d["comments_recv"] += int(p.get("comment_count") or 0)
            pd = _parse(p.get("created"))
            if pd and pd >= win_cut:
                d["daily"][pd.strftime("%Y-%m-%d")]["prs"] += 1
        for rv in (p.get("reviewers") or []):
            rn = rv.get("name") if isinstance(rv, dict) else rv
            if not rn:
                continue
            rk = _norm(rn)
            display.setdefault(rk, _pretty(rn))
            devs[rk]["prs"]["reviewed"] += 1
            if isinstance(rv, dict) and rv.get("approved"):
                devs[rk]["prs"]["approvals_given"] += 1

    # ---- assemble ----
    out_devs = []
    for k, d in devs.items():
        res_days = d["res_days"]
        merge_days = d["merge_days"]
        daily = [{"date": dt, **dict(d["daily"][dt])} for dt in sorted(d["daily"])]
        out_devs.append({
            "name": display.get(k, k),
            "jira": dict(d["jira"]),
            "by_type": dict(d["by_type"]),
            "points_total": round(d["points_total"], 1),
            "points_done": round(d["points_done"], 1),
            "avg_resolution_days": round(sum(res_days) / len(res_days), 1) if res_days else None,
            "carryovers": d["carryover"],
            "bug_ratio": round(d["jira"].get("bugs", 0) / max(1, d["jira"].get("assigned", 0)), 2),
            "git": dict(d["git"]),
            "repos": len(d["repos"]),
            "ticket_link_ratio": round(d["git"].get("ticketed", 0) / max(1, d["git"].get("commits", 0)), 2),
            "prs": dict(d["prs"]),
            "avg_merge_days": round(sum(merge_days) / len(merge_days), 1) if merge_days else None,
            "comments_received": d["comments_recv"],
            "daily": daily,
            "activity_score": (d["jira"].get("resolved", 0) * 2 + d["git"].get("commits", 0)
                               + d["prs"].get("authored", 0) + d["prs"].get("reviewed", 0)),
        })
    out_devs.sort(key=lambda x: x["activity_score"], reverse=True)

    # team rollup + team daily
    team_daily = collections.defaultdict(lambda: collections.Counter())
    for dv in out_devs:
        for row in dv["daily"]:
            for key in ("commits", "resolved", "prs"):
                team_daily[row["date"]][key] += row.get(key, 0)
    team = {
        "developers": len(out_devs),
        "total_resolved": sum(dv["jira"].get("resolved", 0) for dv in out_devs),
        "total_points_done": round(sum(dv["points_done"] for dv in out_devs), 1),
        "total_commits": sum(dv["git"].get("commits", 0) for dv in out_devs),
        "total_prs": sum(dv["prs"].get("authored", 0) for dv in out_devs),
        "total_bugs": sum(dv["jira"].get("bugs", 0) for dv in out_devs),
        "open_blocked": sum(dv["jira"].get("blocked", 0) for dv in out_devs),
        "daily": [{"date": dt, **dict(team_daily[dt])} for dt in sorted(team_daily)],
    }
    result = {"generated_at": now.strftime("%Y-%m-%d %H:%M"), "window_days": window_days,
              "developers": out_devs, "team": team}
    json.dump(result, open(_OUT, "w"), indent=1, default=str)
    return result


if __name__ == "__main__":
    r = compute()
    print(f"[dev_productivity] {len(r['developers'])} devs; team={r['team']['total_resolved']} resolved, "
          f"{r['team']['total_commits']} commits, {r['team']['total_prs']} PRs")
    for dv in r["developers"][:6]:
        print(f"  {dv['name'][:22]:22} resolved={dv['jira'].get('resolved',0):3} "
              f"pts={dv['points_done']:5} commits={dv['git'].get('commits',0):3} "
              f"PRs={dv['prs'].get('authored',0):3} reviews={dv['prs'].get('reviewed',0):3} "
              f"carry={dv['carryovers']}")
