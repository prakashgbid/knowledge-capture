#!/usr/bin/env python3
"""
PKA Chief-of-Staff Dashboard builder.

Reads the local data products and emits ONE self-contained HTML (data + JS
embedded, Chart.js from CDN) that opens with no server:
  ~/pka/dashboard.html  and  src/app/static/dashboard.html (served at /dashboard)

Panes:
  🎯 Reply Radar          — where you should reply, with drafted replies (LLM)
  🗓 Briefing & To-dos    — what needs you today, across roles
  ❓ Questions-for-you    — questions awaiting you, with drafted answers
  📊 Sprint & Stories     — live Jira health + story-completeness flags
  🏛 Arch & Process       — architecture/process signals needing you
  🐛 Codebase             — Project-web P0–P5 findings

Inputs: data/interventions.json (LLM analyzer), data/jira_live.json (4,605
issues), data/codebase_findings.json. Rebuild via scripts/refresh_dashboard.sh.
"""
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

_BASE = Path(__file__).resolve().parents[2]
_DATA = _BASE / "data"
DONE = {"Done", "Closed", "Resolved", "Released", "Complete"}


def _load(name, default):
    try:
        return json.load(open(_DATA / name))
    except Exception:
        return default


def compute_sprint(rows):
    rows = [r for r in rows if isinstance(r, dict) and r.get("key")]
    status = Counter((r.get("status") or "Unknown") for r in rows)
    types = Counter((r.get("type") or "Unknown") for r in rows)
    per_dev = defaultdict(lambda: {"total": 0, "done": 0, "points": 0.0})
    for r in rows:
        a = r.get("assignee") or "Unassigned"
        d = per_dev[a]
        d["total"] += 1
        if (r.get("status") or "") in DONE:
            d["done"] += 1
        try:
            d["points"] += float(r.get("story_points") or 0)
        except Exception:
            pass
    leaderboard = sorted(
        [{"dev": k, **v, "completion": round(100*v["done"]/v["total"]) if v["total"] else 0}
         for k, v in per_dev.items() if k != "Unassigned"],
        key=lambda x: x["points"], reverse=True)[:15]
    total = len(rows)
    done = sum(1 for r in rows if (r.get("status") or "") in DONE)
    return {
        "total": total, "done": done,
        "completion": round(100*done/total) if total else 0,
        "unassigned": sum(1 for r in rows if (r.get("assignee") or "Unassigned") == "Unassigned"),
        "status": dict(status.most_common()), "types": dict(types.most_common()),
        "leaderboard": leaderboard,
    }


def story_completeness(rows):
    """Open stories missing the things needed before they're 'ready'."""
    flags = []
    for r in rows:
        if (r.get("type") or "") not in ("Story", "Bug", "Task"):
            continue
        if (r.get("status") or "") in DONE:
            continue
        missing = []
        if not r.get("story_points"):
            missing.append("estimate")
        if not (r.get("components") or "").strip():
            missing.append("component")
        if (r.get("assignee") or "Unassigned") == "Unassigned" and (r.get("status") or "") not in ("To Do", "Backlog", "New"):
            missing.append("owner")
        summ = (r.get("summary") or "").lower()
        if "design" not in summ and "figma" not in (r.get("labels") or "").lower() and (r.get("type") == "Story"):
            pass  # design-link heuristic is noisy; skip unless we wire Figma
        if missing:
            flags.append({"key": r.get("key"), "summary": (r.get("summary") or "")[:80],
                          "status": r.get("status"), "assignee": r.get("assignee"),
                          "missing": missing})
    flags.sort(key=lambda x: len(x["missing"]), reverse=True)
    return flags[:60], len(flags)


def build():
    interventions = _load("interventions.json", {})
    findings = _load("codebase_findings.json", [])
    if isinstance(findings, dict):
        findings = findings.get("findings", [])
    jira = _load("jira_live.json", [])
    if not jira:
        jira = _load("productivity_data.json", [])
        jira = [{"key": r.get("Key"), "summary": r.get("Summary"), "status": r.get("Status"),
                 "type": r.get("Type"), "assignee": r.get("Assignee"), "priority": r.get("Priority"),
                 "story_points": r.get("Story Points"), "components": r.get("Components"),
                 "labels": r.get("Labels")} for r in jira if isinstance(r, dict)]

    sprint = compute_sprint(jira)
    sflags, sflag_total = story_completeness(jira)
    by_pri = defaultdict(list)
    for f in findings:
        by_pri[str(f.get("priority", "P?")).upper()].append(f)

    confluence = _load("confluence_index.json", [])
    bundle = {
        "generated_at": datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M %Z"),
        "interventions": interventions,
        "confluence": confluence,
        "sprint": sprint,
        "story_flags": sflags, "story_flag_total": sflag_total,
        "findings": findings,
        "findings_summary": {p: len(by_pri.get(p, [])) for p in ["P0","P1","P2","P3","P4","P5"]},
    }
    html = _TEMPLATE.replace("/*__DATA__*/", json.dumps(bundle))
    for out in (_BASE / "dashboard.html", _BASE / "src" / "app" / "static" / "dashboard.html"):
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(html)
        print("wrote", out)
    ic = interventions.get("counts", {})
    print("interventions:", ic, "| reply", len(interventions.get("reply_radar", [])),
          "todos", len(interventions.get("todos", [])), "questions", len(interventions.get("questions", [])),
          "| jira", sprint["total"], "story-flags", sflag_total, "findings", len(findings))


_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>PKA — Chief of Staff</title>
<script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.min.js"></script>
<style>
:root{--bg:#0f1419;--card:#1a2129;--card2:#212a35;--line:#2c3744;--tx:#e6edf3;--mut:#8b98a5;--ac:#4493f8;
--dir:#f85149;--ind:#e3b341;--p0:#f85149;--p1:#fb8500;--p2:#e3b341;--p3:#3fb950;--p4:#58a6ff;--p5:#8b949e;}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--tx);font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}
.wrap{max-width:1200px;margin:0 auto;padding:24px}
h1{font-size:20px;margin:0}h2{font-size:15px;margin:0 0 12px}
.sub{color:var(--mut);font-size:12px}
.tabs{display:flex;gap:4px;margin:18px 0;border-bottom:1px solid var(--line);flex-wrap:wrap}
.tab{padding:9px 15px;cursor:pointer;color:var(--mut);border-bottom:2px solid transparent;font-weight:600}
.tab.on{color:var(--tx);border-bottom-color:var(--ac)}
.pane{display:none}.pane.on{display:block}
.grid{display:grid;gap:14px}.g2{grid-template-columns:1fr 1fr}.g4{grid-template-columns:repeat(4,1fr)}
@media(max-width:860px){.g2,.g4{grid-template-columns:1fr}}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px}
.kpi{font-size:28px;font-weight:700}.kpi small{font-size:12px;color:var(--mut);font-weight:400}
.item{padding:12px 0;border-bottom:1px solid var(--line)}.item:last-child{border:0}
.who{color:var(--ac);font-weight:600}.meta{color:var(--mut);font-size:12px}
.badge{display:inline-block;padding:1px 7px;border-radius:20px;font-size:11px;font-weight:700;color:#0f1419}
.draft{background:var(--card2);border-left:3px solid var(--ac);border-radius:0 6px 6px 0;padding:8px 10px;margin-top:6px;font-size:13px}
.draft b{color:var(--ac);font-weight:600}
.tx{margin-top:3px}.muted{color:var(--mut)}
.bar{height:8px;border-radius:6px;background:var(--card2);overflow:hidden}.bar>i{display:block;height:100%;background:var(--ac)}
table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:7px 8px;border-bottom:1px solid var(--line);font-size:13px}
th{color:var(--mut);font-weight:600}
.f{border-left:3px solid var(--line);padding:10px 12px;margin-bottom:8px;background:var(--card2);border-radius:0 8px 8px 0}
.filterbtn{padding:4px 10px;border:1px solid var(--line);border-radius:16px;background:transparent;color:var(--mut);cursor:pointer;font-weight:600}
.filterbtn.on{color:var(--tx);border-color:var(--ac)}
.tag{font-size:11px;padding:1px 7px;border-radius:10px;background:var(--card2);color:var(--mut);margin-left:4px}
canvas{max-height:220px}
.copy{float:right;font-size:11px;color:var(--ac);cursor:pointer;border:1px solid var(--line);border-radius:6px;padding:1px 8px}
</style></head><body><div class="wrap">
<div style="display:flex;justify-content:space-between;align-items:baseline">
  <h1>🧭 PKA — Chief of Staff</h1><div class="sub" id="gen"></div></div>
<div class="tabs" id="tabs"></div><div id="panes"></div></div>
<script>
const D = /*__DATA__*/;
document.getElementById('gen').textContent = 'generated ' + D.generated_at;
const PC={P0:'#f85149',P1:'#fb8500',P2:'#e3b341',P3:'#3fb950',P4:'#58a6ff',P5:'#8b949e'};
const esc=s=>(s||'').replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));
const I=D.interventions||{}, C=I.counts||{}, S=D.sprint||{}, FS=D.findings_summary||{};
const needBadge=n=>n==='direct'?`<span class="badge" style="background:var(--dir)">DIRECT</span>`
  :n==='indirect'?`<span class="badge" style="background:var(--ind)">INDIRECT</span>`:'';

function replyItem(r){return `<div class="item">${needBadge(r.needs)}
  <span class="who"> ${esc(r.sender||'')}</span> <span class="meta">${r.chat?esc(r.chat)+' · ':''}${esc(r.role||'')} · p${r.priority||0}</span>
  <div class="tx">${esc(r.text||'')}</div>
  ${r.draft?`<div class="draft"><span class="copy" onclick="navigator.clipboard&&navigator.clipboard.writeText(this.nextSibling.textContent)">copy</span><b>Draft reply:</b> ${esc(r.draft)}</div>`:''}</div>`;}
function todoItem(r){return `<div class="item">${needBadge(r.needs)}
  <span class="badge" style="background:var(--card2);color:var(--tx)">${esc((r.action||'').toUpperCase())}</span>
  <span class="meta"> ${esc(r.role||'')} · ${esc(r.sender||'')} · p${r.priority||0}</span>
  <div class="tx">${esc(r.text||'')}</div></div>`;}
function qItem(r){return `<div class="item"><span class="who">${esc(r.sender||'')}</span>
  <span class="meta"> ${r.chat?esc(r.chat)+' · ':''}p${r.priority||0}</span>
  <div class="tx">${esc(r.text||'')}</div>
  ${r.draft?`<div class="draft"><b>Suggested answer:</b> ${esc(r.draft)}</div>`:''}</div>`;}
const rowsOr=(a,f)=>a&&a.length?a.map(f).join(''):'<div class="muted">Nothing surfaced.</div>';

const panes={
 reply:{label:'🎯 Reply Radar', html:()=>`
  <div class="grid g4" style="margin-bottom:14px">
   <div class="card"><div class="kpi" style="color:var(--dir)">${C.direct||0}</div><small>need you directly</small></div>
   <div class="card"><div class="kpi" style="color:var(--ind)">${C.indirect||0}</div><small>indirect</small></div>
   <div class="card"><div class="kpi">${(I.reply_radar||[]).length}</div><small>replies suggested</small></div>
   <div class="card"><div class="kpi">${I.total_candidates||0}</div><small>lines analyzed</small></div></div>
  <div class="card"><h2>Where you should reply <span class="sub">drafted in your voice — approve & copy</span></h2>
   ${rowsOr((I.reply_radar||[]).slice(0,40),replyItem)}</div>`},
 brief:{label:'🗓 Briefing & To-dos', html:()=>`
  <div class="card" style="margin-bottom:14px"><h2>Today, you have…</h2>
   <div class="grid g4">
    <div><div class="kpi">${(I.reply_radar||[]).length}</div><small>replies owed</small></div>
    <div><div class="kpi">${(I.todos||[]).filter(t=>t.action==='decide').length}</div><small>decisions</small></div>
    <div><div class="kpi">${(I.todos||[]).filter(t=>t.action==='review').length}</div><small>reviews</small></div>
    <div><div class="kpi">${(I.todos||[]).filter(t=>t.action==='escalate').length}</div><small>escalations</small></div></div></div>
  <div class="card"><h2>Derived to-dos <span class="sub">decide · review · escalate · document · track</span></h2>
   ${rowsOr((I.todos||[]).slice(0,40),todoItem)}</div>`},
 q:{label:'❓ Questions', html:()=>`
  <div class="card"><h2>Questions awaiting you <span class="sub">${(I.questions||[]).length} total · with suggested answers</span></h2>
   ${rowsOr((I.questions||[]).slice(0,40),qItem)}</div>`},
 sprint:{label:'📊 Sprint & Stories', html:()=>`
  <div class="grid g4" style="margin-bottom:14px">
   <div class="card"><div class="kpi">${S.total||0}</div><small>issues</small></div>
   <div class="card"><div class="kpi">${S.completion||0}%</div><small>completion</small></div>
   <div class="card"><div class="kpi">${S.unassigned||0}</div><small>unassigned</small></div>
   <div class="card"><div class="kpi" style="color:var(--ind)">${D.story_flag_total||0}</div><small>incomplete stories</small></div></div>
  <div class="grid g2">
   <div class="card"><h2>Status</h2><canvas id="cStatus"></canvas></div>
   <div class="card"><h2>Developer leaderboard</h2><table><thead><tr><th>Dev</th><th>Tickets</th><th>Done</th><th>Pts</th></tr></thead>
    <tbody>${(S.leaderboard||[]).map(d=>`<tr><td>${esc(d.dev)}</td><td>${d.total}</td><td>${d.done}</td><td>${d.points}</td></tr>`).join('')}</tbody></table></div></div>
  <div class="card" style="margin-top:14px"><h2>Story completeness — missing before 'ready' <span class="sub">${D.story_flag_total||0} flagged</span></h2>
   <table><thead><tr><th>Key</th><th>Summary</th><th>Status</th><th>Missing</th></tr></thead><tbody>
   ${(D.story_flags||[]).slice(0,25).map(s=>`<tr><td>${esc(s.key)}</td><td>${esc(s.summary)}</td><td>${esc(s.status)}</td>
     <td>${s.missing.map(m=>`<span class="tag">${m}</span>`).join('')}</td></tr>`).join('')}</tbody></table></div>`},
 arch:{label:'🏛 Arch & Process', html:()=>`
  <div class="card"><h2>Architecture & process signals needing you</h2>
   ${rowsOr((I.all||[]).filter(r=>r.needs!=='none' && /architect|process|engineer|technology|policy/i.test(r.role||'')).slice(0,40),todoItem)}</div>`},
 conf:{label:'📚 Confluence', html:()=>`
  <div class="card"><h2>Search Confluence (ECSR) <span class="sub">${(D.confluence||[]).length} pages indexed · title · summary · labels</span></h2>
   <input id="cfq" placeholder="Search e.g. 'API', 'release process', 'caching'…" style="width:100%;padding:9px;margin-bottom:10px;background:var(--card2);border:1px solid var(--line);border-radius:8px;color:var(--tx)">
   <div id="cflist"></div></div>`},
 code:{label:'🐛 Codebase', html:()=>`
  <div style="margin-bottom:12px">${['P0','P1','P2','P3','P4','P5'].map(p=>`<button class="filterbtn" data-p="${p}" style="border-color:${PC[p]}">${p}·${FS[p]||0}</button>`).join(' ')}
   <button class="filterbtn on" data-p="ALL">All·${(D.findings||[]).length}</button></div><div id="findings"></div>`},
};
const order=['reply','brief','q','sprint','arch','conf','code'];
function renderConf(q){const box=document.getElementById('cflist');if(!box)return;const all=D.confluence||[];
 q=(q||'').toLowerCase();const items=(q?all.filter(p=>((p.title||'')+(p.summary||'')+(p.labels||'')).toLowerCase().includes(q)):all).slice(0,60);
 box.innerHTML=items.length?items.map(p=>`<div class="item"><a class="who" href="${esc(p.url)}" target="_blank">${esc(p.title)}</a>
   <span class="meta"> ${(p.updated||'').slice(0,10)}${p.labels?' · '+esc(p.labels):''}</span>
   <div class="tx muted">${esc(p.summary||'')}</div></div>`).join(''):'<div class="muted">No matches.</div>';}
const tabsEl=document.getElementById('tabs'),panesEl=document.getElementById('panes');
order.forEach((k,i)=>{const t=document.createElement('div');t.className='tab'+(i===0?' on':'');t.textContent=panes[k].label;t.dataset.k=k;tabsEl.appendChild(t);
 const pn=document.createElement('div');pn.className='pane'+(i===0?' on':'');pn.id='pane-'+k;pn.innerHTML=panes[k].html();panesEl.appendChild(pn);});
tabsEl.addEventListener('click',e=>{const k=e.target.dataset.k;if(!k)return;
 document.querySelectorAll('.tab').forEach(x=>x.classList.toggle('on',x.dataset.k===k));
 document.querySelectorAll('.pane').forEach(x=>x.classList.toggle('on',x.id==='pane-'+k));
 if(k==='sprint')drawCharts(); if(k==='code')renderFindings('ALL');
 if(k==='conf'){renderConf('');const i=document.getElementById('cfq');if(i)i.oninput=e=>renderConf(e.target.value);}});
function renderFindings(p){const box=document.getElementById('findings');const all=D.findings||[];
 const rk={P0:0,P1:1,P2:2,P3:3,P4:4,P5:5};const items=(p==='ALL'?all:all.filter(f=>String(f.priority).toUpperCase()===p)).slice().sort((a,b)=>(rk[String(a.priority).toUpperCase()]??9)-(rk[String(b.priority).toUpperCase()]??9));
 box.innerHTML=items.length?items.map(f=>{const pr=String(f.priority).toUpperCase();return `<div class="f" style="border-left-color:${PC[pr]||'#888'}">
  <span class="badge" style="background:${PC[pr]||'#888'}">${pr}</span> <b>${esc(f.title)}</b>
  <div class="meta">${esc(f.area||'')} · ${esc(Array.isArray(f.files)?f.files.join(', '):(f.files||''))}</div>
  <div class="tx">${esc(f.problem||'')}</div><div class="tx muted">→ ${esc(f.recommendation||'')}</div></div>`;}).join(''):'<div class="muted">None.</div>';}
document.addEventListener('click',e=>{if(e.target.dataset&&e.target.dataset.p){document.querySelectorAll('#pane-code .filterbtn').forEach(b=>b.classList.toggle('on',b===e.target));renderFindings(e.target.dataset.p);}});
let drawn=false;function drawCharts(){if(drawn)return;drawn=true;const el=document.getElementById('cStatus');if(!el)return;
 const pal=['#4493f8','#3fb950','#e3b341','#fb8500','#f85149','#a371f7','#58a6ff','#8b949e'];
 new Chart(el,{type:'doughnut',data:{labels:Object.keys(S.status||{}),datasets:[{data:Object.values(S.status||{}),backgroundColor:pal}]},options:{plugins:{legend:{position:'right',labels:{color:'#8b98a5',boxWidth:12}}}}});}
renderFindings('ALL');
</script></body></html>"""


if __name__ == "__main__":
    build()
