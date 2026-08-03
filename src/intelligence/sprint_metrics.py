"""Sprint metrics from captured Jira (data/jira_live.json), computed over the
windows from sprint_provider. Deterministic, 100% local. Caches to
data/sprint_metrics.json.

Note: sprint membership is approximated by resolution/creation date within each
2-week window (real Jira sprints not captured yet — see sprint_provider)."""
import collections
import json
import os
from datetime import datetime, timedelta

from intelligence.sprint_provider import get_provider

_BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_DATA = os.path.join(_BASE, "data")
_OUT = os.path.join(_DATA, "sprint_metrics.json")
_DONE = {"done", "closed", "resolved"}


def _parse(d):
    if not d:
        return None
    s = str(d)[:19]
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(s[:10] if fmt == "%Y-%m-%d" else s, fmt)
        except Exception:
            continue
    return None


def _pts(it):
    try:
        return float(it.get("story_points") or 0)
    except Exception:
        return 0.0


def compute(n_sprints=8):
    try:
        jira = json.load(open(os.path.join(_DATA, "jira_live.json")))
    except Exception:
        jira = []
    prov = get_provider()
    sprints = prov.get_sprints(n=n_sprints)
    now = datetime.now()

    # pre-parse
    issues = []
    for it in jira:
        issues.append({
            "type": it.get("type") or "Other",
            "status": (it.get("status") or "").lower(),
            "pts": _pts(it),
            "created": _parse(it.get("created")),
            "resolved": _parse(it.get("resolved")),
            "assignee": it.get("assignee"),
        })

    out = []
    for sp in sprints:
        s0, s1 = _parse(sp["start"]), _parse(sp["end"])
        completed = [x for x in issues if x["resolved"] and s0 <= x["resolved"] < s1]
        added = [x for x in issues if x["created"] and s0 <= x["created"] < s1]
        carry_in = [x for x in completed if x["created"] and x["created"] < s0]
        comp_pts = round(sum(x["pts"] for x in completed), 1)
        by_type = dict(collections.Counter(x["type"] for x in completed))
        bug_inj = sum(1 for x in added if x["type"] == "Bug")
        # burnup: cumulative completed points per day in window
        days = max(1, (min(s1, now) - s0).days + 1) if s0 <= now else (s1 - s0).days
        burn = []
        cum = 0.0
        for di in range((s1 - s0).days):
            day = s0 + timedelta(days=di)
            if day > now:
                break
            cum += round(sum(x["pts"] for x in completed
                             if x["resolved"] and x["resolved"].date() == day.date()), 1)
            burn.append({"day": day.strftime("%m/%d"), "done": round(cum, 1)})
        out.append({
            "name": sp["name"], "start": sp["start"][:10], "end": sp["end"][:10],
            "is_current": sp["is_current"],
            "completed_count": len(completed), "completed_points": comp_pts,
            "velocity": comp_pts, "added_count": len(added),
            "added_points": round(sum(x["pts"] for x in added), 1),
            "carry_in": len(carry_in), "carry_in_points": round(sum(x["pts"] for x in carry_in), 1),
            "bug_injection": bug_inj, "by_type": by_type, "burnup": burn,
            "contributors": dict(collections.Counter(
                x["assignee"] for x in completed if x["assignee"]).most_common(8)),
        })

    vels = [s["velocity"] for s in out if not s["is_current"]]
    avg_vel = round(sum(vels) / len(vels), 1) if vels else 0
    current = next((s for s in out if s["is_current"]), out[-1] if out else None)
    if current:
        cs, ce = _parse(current["start"]), _parse(current["end"])
        elapsed = max(0, (now - cs).days)
        current = dict(current, days_elapsed=elapsed, days_total=(ce - cs).days,
                       blocked_now=sum(1 for x in issues if x["status"] == "blocked"),
                       avg_velocity=avg_vel,
                       pace_vs_avg=(round(current["completed_points"] / avg_vel, 2) if avg_vel else None))
    result = {
        "generated_at": now.strftime("%Y-%m-%d %H:%M"),
        "method": prov.method,
        "sprints": out,
        "velocity_trend": [{"name": s["name"], "velocity": s["velocity"],
                            "added": s["added_points"], "carry": s["carry_in_points"]} for s in out],
        "avg_velocity": avg_vel,
        "current": current,
    }
    json.dump(result, open(_OUT, "w"), indent=1, default=str)
    return result


if __name__ == "__main__":
    r = compute()
    print(f"[sprint_metrics] {len(r['sprints'])} sprints | avg velocity {r['avg_velocity']} pts")
    for s in r["sprints"]:
        cur = " <CURRENT>" if s["is_current"] else ""
        print(f"  {s['name']:22} vel={s['velocity']:6} done={s['completed_count']:3} "
              f"added={s['added_count']:3} carry={s['carry_in']:3} bugs+={s['bug_injection']}{cur}")
