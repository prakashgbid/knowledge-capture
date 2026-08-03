#!/usr/bin/env python3
"""PKA — Ask Anything: local web app. A FastAPI server with a streaming chat UI
over the local RAG engine. 100% local. Run:
  uvicorn rag.server:app --host 127.0.0.1 --port 8099
Then open http://127.0.0.1:8099
"""
import json
import os
import sys
from datetime import datetime

import threading

from fastapi import FastAPI, Request, UploadFile, File
from fastapi.responses import HTMLResponse, StreamingResponse, JSONResponse, RedirectResponse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from rag.retriever import retrieve  # noqa: E402
from rag.generate import generate  # noqa: E402
try:
    from knowledge.link_graph import expand as graph_expand  # noqa: E402
except Exception:
    graph_expand = None
try:
    from knowledge.graph_query import entity_view, top_entities, container_view, top_containers  # noqa: E402
except Exception:
    entity_view = top_entities = container_view = top_containers = None
try:
    from knowledge import clarifications as clar  # noqa: E402
except Exception:
    clar = None
_clar_building = {"on": False}
try:
    from intelligence import involvement_store as invstore  # noqa: E402
    from intelligence import involvement_engine as invengine  # noqa: E402
except Exception:
    invstore = invengine = None
_inv_building = {"on": False}
try:
    from intelligence import todo_store  # noqa: E402
except Exception:
    todo_store = None
try:
    from intelligence import dev_productivity  # noqa: E402
except Exception:
    dev_productivity = None
try:
    from intelligence import sprint_metrics  # noqa: E402
except Exception:
    sprint_metrics = None
try:
    from docs import suite as docsuite  # noqa: E402  (Help / Test Suite source of truth)
    from docs import narrative as docnarr  # noqa: E402
except Exception:
    docsuite = docnarr = None

app = FastAPI(title="PKA — Ask Anything")

PAGE = r"""<!doctype html><html><head><meta charset="utf-8">
<title>PKA — Ask Anything</title><meta name="viewport" content="width=device-width,initial-scale=1">
<style>
:root{--bg:#0d1117;--panel:#161b22;--bd:#30363d;--tx:#e6edf3;--mut:#8b949e;--acc:#2f81f7;--ac2:#3fb950}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--tx);font:15px/1.55 -apple-system,Segoe UI,Roboto,sans-serif}
.wrap{max-width:920px;margin:0 auto;padding:22px}
h1{font-size:19px;margin:0 0 2px}.sub{color:var(--mut);font-size:13px;margin-bottom:18px}
.dot{display:inline-block;width:8px;height:8px;border-radius:50%;background:var(--ac2);margin-right:6px}
form{display:flex;gap:8px;margin-bottom:16px}
input{flex:1;background:var(--panel);border:1px solid var(--bd);color:var(--tx);border-radius:9px;padding:12px 14px;font-size:15px}
button{background:var(--acc);color:#fff;border:0;border-radius:9px;padding:0 18px;font-size:15px;cursor:pointer}
button:disabled{opacity:.5}
.ex{color:var(--mut);font-size:12.5px;margin:-6px 0 16px}.ex a{color:var(--acc);text-decoration:none;margin-right:12px;cursor:pointer}
.ans{background:var(--panel);border:1px solid var(--bd);border-radius:11px;padding:16px 18px;white-space:pre-wrap;min-height:30px}
.cite{color:var(--acc);font-weight:600}
.srcs{margin-top:14px}.srcs h3{font-size:12px;color:var(--mut);text-transform:uppercase;letter-spacing:.06em;margin:0 0 8px}
.src{background:var(--panel);border:1px solid var(--bd);border-radius:8px;padding:9px 12px;margin-bottom:7px;font-size:13.5px;display:flex;gap:9px}
.tag{font-size:11px;padding:2px 7px;border-radius:5px;background:#1f6feb22;color:var(--acc);white-space:nowrap;height:fit-content}
.tag.jira{background:#3fb95022;color:var(--ac2)}.tag.meeting{background:#a371f722;color:#a371f7}.tag.chat{background:#db61a222;color:#db61a2}.tag.confluence{background:#1f6feb22;color:#2f81f7}.tag.email{background:#d2992222;color:#e3b341}.tag.git{background:#f0883e22;color:#f0883e}.tag.pr{background:#8957e522;color:#a371f7}.tag.commit{background:#f0883e22;color:#f0883e}
.src a{color:var(--tx);text-decoration:none}.src a:hover{color:var(--acc)}
.meta{color:var(--mut);font-size:12px}
.spin{color:var(--mut);font-size:13px}
.fresh{display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--mut);border:1px solid var(--bd);background:var(--panel);border-radius:20px;padding:3px 10px;margin-left:10px;vertical-align:middle}
.fresh .fdot{width:7px;height:7px;border-radius:50%;background:var(--mut)}
.fresh.lvl-fresh .fdot{background:var(--ac2);box-shadow:0 0 0 3px #3fb95022}
.fresh.lvl-fresh{color:var(--ac2)}
.fresh.lvl-ok .fdot{background:#d2992a}
.fresh.lvl-stale .fdot,.fresh.lvl-down .fdot{background:#f85149}
</style></head><body><div class="wrap">
<h1><span class="dot"></span>PKA — Ask Anything<span id="fresh" class="fresh" title="Knowledge-base index freshness"><span class="fdot"></span><span id="freshtxt">checking…</span></span></h1>
<div class="sub">Local, private answers across your Workspace + EM chats, meeting captions, email, Jira, Confluence, Bitbucket PRs &amp; code. &nbsp;·&nbsp; <a href="/clarifications" style="color:var(--acc)">🧭 Needs Your Input</a> &nbsp;·&nbsp; <a href="/help" style="color:var(--acc)">📖 Help &amp; Test Suite</a></div>
<form id="f"><input id="q" placeholder="Ask anything about your work…" autocomplete="off" autofocus>
<button id="b">Ask</button></form>
<div class="ex">Try:
<a onclick="go(this)">What's the status of the Secure Document Portal?</a>
<a onclick="go(this)">What did EM say about Cequence recently?</a>
<a onclick="go(this)">What decisions came out of today's meetings?</a></div>
<div id="ans" class="ans" style="display:none"></div>
<div id="srcs" class="srcs"></div>
<script>
const f=document.getElementById('f'),q=document.getElementById('q'),b=document.getElementById('b'),
ans=document.getElementById('ans'),srcs=document.getElementById('srcs');
function go(a){q.value=a.textContent;f.requestSubmit();}
function fmt(t){return t.replace(/\[(\d+)\]/g,'<span class="cite">[$1]</span>');}
f.onsubmit=e=>{e.preventDefault();const question=q.value.trim();if(!question)return;
 b.disabled=true;ans.style.display='block';ans.innerHTML='<span class="spin">thinking… (retrieving + local LLM)</span>';srcs.innerHTML='';
 let buf='';const es=new EventSource('/ask?q='+encodeURIComponent(question));
 es.addEventListener('sources',ev=>{const s=JSON.parse(ev.data);
   srcs.innerHTML='<h3>Sources</h3>'+s.map(x=>{const lbl=x.linked?'🔗 '+x.source_type:x.source_type+'/'+(x.tenant||'');const titleHtml=x.eid?`<a href="/entity?id=${encodeURIComponent(x.eid)}">${x.title||''}</a>`:(x.url?`<a href="${x.url}" target="_blank">${x.title||x.container||''}</a>`:(x.title||x.container||''));return `<div class="src"><span class="tag ${x.source_type}">[${x.n}] ${lbl}</span><div>${titleHtml}<div class="meta">${x.linked?'full linked record · click to explore':(x.ts||'').slice(0,16)}</div></div></div>`;}).join('');});
 es.onmessage=ev=>{const d=JSON.parse(ev.data);if(d.token){if(buf===''){ans.innerHTML='';}buf+=d.token;ans.innerHTML=fmt(buf);}};
 es.addEventListener('done',()=>{es.close();b.disabled=false;});
 es.onerror=()=>{es.close();b.disabled=false;if(buf==='')ans.textContent='(error — is Ollama running?)';};
};
// --- index freshness badge -------------------------------------------------
function agoStr(s){if(s<60)return s+'s ago';if(s<3600)return Math.floor(s/60)+'m ago';return Math.floor(s/3600)+'h ago';}
async function pollFresh(){
 const el=document.getElementById('fresh'),tx=document.getElementById('freshtxt');
 try{const r=await fetch('/index-status');const d=await r.json();
  el.className='fresh lvl-'+(d.level||'down');
  if(!d.ok){tx.textContent='index: offline';el.title='Real-time indexer not running';return;}
  const n=(d.known_chunks||0).toLocaleString();
  const live=d.last_cycle_new>0?(' · +'+d.last_cycle_new):'';
  tx.textContent=(d.level==='fresh'?'live':'index')+' · '+n+' · '+agoStr(d.age_seconds)+live;
  el.title='Near-real-time index — '+n+' chunks, updated '+d.updated+' (every ~'+(d.interval||45)+'s)';
 }catch(e){el.className='fresh lvl-down';tx.textContent='index: ?';}
}
pollFresh();setInterval(pollFresh,20000);
</script></div></body></html>"""


@app.get("/", response_class=HTMLResponse)
def index():
    return PAGE.replace('<body><div class="wrap">',
                        '<body><div class="wrap">' + nav("/"), 1)


@app.get("/ask")
def ask(q: str):
    def stream():
        try:
            chunks = retrieve(q, k=12)
        except Exception as e:
            yield f"data: {json.dumps({'token': f'(retrieval error: {e})'})}\n\n"
            yield "event: done\ndata: {}\n\n"
            return
        linked = []
        if graph_expand is not None:
            try:
                linked = graph_expand(q, chunks)
            except Exception:
                linked = []
        sources = [{"n": i, "source_type": c["source_type"], "tenant": c.get("tenant"),
                    "title": c.get("title"), "url": c.get("url"),
                    "container": c.get("container"), "ts": c.get("ts")}
                   for i, c in enumerate(chunks, 1)]
        sources += [{"n": len(chunks) + j + 1, "source_type": b["kind"], "tenant": "",
                     "title": b.get("title"), "url": b.get("url"),
                     "container": "linked", "ts": "", "linked": True,
                     "eid": f"{b['kind']}:{b['id']}"}
                    for j, b in enumerate(linked)]
        yield f"event: sources\ndata: {json.dumps(sources)}\n\n"
        for ev in generate(q, chunks, stream=True, linked=linked):
            if "token" in ev:
                yield f"data: {json.dumps({'token': ev['token']})}\n\n"
        yield "event: done\ndata: {}\n\n"
    return StreamingResponse(stream(), media_type="text/event-stream")


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/panes", response_class=HTMLResponse)
def panes_page():
    """Proactive command-center: commitments, reviews, releases, team pulse, risks."""
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                     "data", "panes.json")
    try:
        d = json.load(open(p))
    except Exception:
        return "<div style='font-family:sans-serif;padding:24px'>No panes yet — they refresh on a schedule.</div>"

    def card(inner):
        return f'<div class="c">{inner}</div>'
    # Commitments
    com = "".join(card(f'<b>{_esc(x.get("commitment",""))}</b><div class="m">{_esc(x.get("context",""))[:120]} · {_esc(x.get("made_on",""))}</div>')
                  for x in d.get("commitments", [])) or '<div class="e">No open commitments detected.</div>'
    # Reviews
    rev = "".join(card(f'<a href="{_esc(x.get("url",""))}" target="_blank">{_esc(x.get("title",""))}</a><div class="m">by {_esc(x.get("author",""))}</div>')
                  for x in d.get("reviews", [])) or '<div class="e">No PRs awaiting your review.</div>'
    # Releases
    rel = "".join(card(f'{_esc(x.get("snippet",""))}<div class="m">{_esc(x.get("src",""))} · {_esc(x.get("ts",""))}</div>')
                  for x in d.get("releases", [])[:10]) or '<div class="e">Nothing release-related recently.</div>'
    # Team pulse
    tp = "".join(card(f'<b>{_esc(t)}</b> <span class="cnt">{v.get("activity",0)}</span><div class="m">{_esc(v.get("latest",""))[:110]}</div>')
                 for t, v in (d.get("team_pulse", {}) or {}).items())
    # Risks
    sevcol = {"high": "#f85149", "med": "#d2992a", "low": "#8b949e"}
    rk = "".join(card(f'<b style="color:{sevcol.get(x.get("severity"),"#e6edf3")}">⚠ {_esc(x.get("risk",""))}</b><div class="m">{_esc(x.get("why_it_matters",""))[:140]}</div>')
                 for x in d.get("risks", [])) or '<div class="e">No forming risks flagged.</div>'

    def col(title, body):
        return f'<div class="pane"><h3>{title}</h3>{body}</div>'
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>PKA — Command Center</title>
<meta name="viewport" content="width=device-width,initial-scale=1"><style>
body{{margin:0;background:#0d1117;color:#e6edf3;font:14px/1.5 -apple-system,Segoe UI,sans-serif}}
.wrap{{max-width:1200px;margin:0 auto;padding:20px}}a{{color:#2f81f7;text-decoration:none}}
.bar{{display:flex;align-items:center;gap:14px;margin-bottom:14px}}h1{{font-size:19px;margin:0}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(330px,1fr));gap:14px}}
.pane{{background:#0d1117;border:1px solid #30363d;border-radius:12px;padding:14px}}
.pane h3{{font-size:13px;color:#8b949e;text-transform:uppercase;letter-spacing:.05em;margin:0 0 10px}}
.c{{background:#161b22;border:1px solid #30363d;border-radius:8px;padding:9px 11px;margin-bottom:7px}}
.m{{color:#8b949e;font-size:12px;margin-top:3px}}.e{{color:#8b949e;font-size:13px}}
.cnt{{background:#2f81f733;color:#2f81f7;border-radius:10px;padding:1px 7px;font-size:11px}}
.sub{{color:#8b949e;font-size:12px}}</style></head><body><div class="wrap">{nav("/panes")}
<div class="bar"><h1>🧭 Command Center</h1><span class="sub">updated {_esc(d.get('generated_at',''))}</span>
<span style="flex:1"></span><a href="/">Ask</a> · <a href="/clarifications">Needs Input</a> · <a href="/briefing">Briefing</a> · <a href="/help">📖 Help</a></div>
<div class="grid">
{col("✅ Commitments", com)}
{col("🔀 Review queue", rev)}
{col("🚀 Release management", rel)}
{col("👥 Per-team pulse", tp)}
{col("⚠️ Risk &amp; escalation watch", rk)}
</div></div></body></html>"""


@app.get("/briefing", response_class=HTMLResponse)
def briefing():
    """Latest scheduled briefing, rendered."""
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                     "data", "briefings", "latest.md")
    try:
        md = open(p).read()
    except Exception:
        return "<div style='font-family:sans-serif;padding:24px'>No briefing yet. " \
               "It runs at 7:30am and 6pm; or generate one on demand.</div>"
    import re as _re
    h = md
    h = _re.sub(r"^# (.+)$", r"<h1>\1</h1>", h, flags=_re.M)
    h = _re.sub(r"^\*\*(.+?)\*\*$", r"<h3>\1</h3>", h, flags=_re.M)
    h = _re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", h)
    h = _re.sub(r"^_(.+)_$", r"<div class='meta'>\1</div>", h, flags=_re.M)
    h = _re.sub(r"^\s*[\*\+\-] (.+)$", r"<li>\1</li>", h, flags=_re.M)
    h = h.replace("\n", "<br>")
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>PKA Briefing</title>
<style>body{{margin:0;background:#0d1117;color:#e6edf3;font:15px/1.6 -apple-system,Segoe UI,sans-serif}}
.wrap{{max-width:820px;margin:0 auto;padding:24px}}a{{color:#2f81f7;text-decoration:none}}
h1{{font-size:22px}}h3{{font-size:14px;color:#8b949e;text-transform:uppercase;letter-spacing:.05em;margin:18px 0 6px}}
.meta{{color:#8b949e;font-size:13px;margin-bottom:14px}}li{{margin:3px 0}}b{{color:#fff}}</style>
</head><body><div class="wrap">{nav("/briefing")}{h}</div></body></html>"""


@app.get("/index-status")
def index_status():
    """Freshness of the near-real-time RAG index (written each cycle by
    realtime_indexer.py). Drives the header badge."""
    base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    p = os.path.join(base, "data", "rag_index_status.json")
    try:
        st = json.load(open(p))
        upd = datetime.strptime(st.get("updated", ""), "%Y-%m-%d %H:%M:%S")
        age = (datetime.now() - upd).total_seconds()
    except Exception:
        return {"ok": False, "level": "down", "label": "indexer offline"}
    # worker writes every ~hot_interval (45s); fresh if recent, stale if it stalled
    level = "fresh" if age < 95 else ("ok" if age < 600 else "stale")
    return {"ok": True, "level": level, "age_seconds": int(age),
            "known_chunks": st.get("known_chunks"),
            "last_cycle_new": st.get("last_cycle_new"),
            "interval": st.get("hot_interval"), "updated": st.get("updated")}


def _esc(s):
    return (str(s or "")).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


@app.get("/help/data")
def help_data():
    """Machine-readable form of the in-app operating manual + test suite. This
    and /help render the SAME source of truth (src/docs/), which the offline
    Word/Excel exports are also generated from."""
    if docsuite is None:
        return JSONResponse({"ok": False, "error": "docs module not available"})
    return {"ok": True, "version": docsuite.VERSION,
            "last_updated": docsuite.LAST_UPDATED,
            "counts": docsuite.counts(), "tests": docsuite.TESTS,
            "sections": [{"anchor": s["anchor"], "title": s["title"]}
                         for s in (docnarr.SECTIONS if docnarr else [])]}


@app.get("/help", response_class=HTMLResponse)
def help_page():
    """In-app operating manual + end-to-end test suite (living source of truth)."""
    if docsuite is None or docnarr is None:
        return "<p>Help module not available.</p>"
    e = _esc
    ba = docsuite.by_area()
    # table of contents
    toc = ['<a href="#use" class="tocitem">Guide &amp; conventions</a>']
    for s in docnarr.SECTIONS:
        if s["anchor"] == "use":
            continue
        toc.append(f'<a href="#{s["anchor"]}" class="tocitem">{e(s["title"])}</a>')
    toc.append('<div class="tocsep">Test areas</div>')
    for area in ba:
        aid = "area-" + area.split(".")[0].strip()
        toc.append(f'<a href="#{aid}" class="tocitem">{e(area)} '
                   f'<span class="cnt">{len(ba[area])}</span></a>')
    toc_html = "".join(toc)

    # narrative sections
    narr = []
    for s in docnarr.SECTIONS:
        narr.append(f'<section id="{s["anchor"]}" class="block"><h2>{e(s["title"])}</h2>{s["html"]}</section>')
    narr_html = "".join(narr)

    # agents table
    agrows = "".join(
        f"<tr><td><code>{e(a[0])}</code></td><td>{e(a[1])}</td><td>{e(a[2])}</td><td>{e(a[3])}</td></tr>"
        for a in docnarr.AGENTS)
    agents_html = (f'<section id="agents" class="block"><h2>Appendix &mdash; launchd agents</h2>'
                   f'<table class="tbl"><tr><th>Label</th><th>Type</th><th>Cadence</th><th>Role</th></tr>{agrows}</table></section>')

    # test cases by area
    tcs = ['<section id="tests" class="block"><h2>Test cases</h2>'
           '<input id="filter" placeholder="Filter tests by id, feature, or keyword…" oninput="flt()">'
           '<div class="hint">A test passes only if <b>every</b> acceptance criterion holds. '
           'Record results in the Excel tracker.</div>']
    for area, items in ba.items():
        aid = "area-" + area.split(".")[0].strip()
        tcs.append(f'<h3 class="areah" id="{aid}">{e(area)}</h3>')
        for t in items:
            steps = "".join(f"<li>{e(s)}</li>" for s in t["steps"])
            acc = "".join(f'<li><span class="box">&#9744;</span> {e(a)}</li>' for a in t["accept"])
            blob = e(t["id"] + " " + t["feature"] + " " + t["desc"] + " " + t["area"]).lower()
            tcs.append(
                f'<div class="tc" data-s="{blob}">'
                f'<div class="tch"><span class="tid">{e(t["id"])}</span>'
                f'<span class="tfeat">{e(t["feature"])}</span></div>'
                f'<div class="tbody">'
                f'<p><b>What it does:</b> {e(t["desc"])}</p>'
                f'<p><b>Why it matters:</b> {e(t["why"])}</p>'
                f'<p><b>Preconditions:</b> {e(t["pre"])} &nbsp; <b>Test data:</b> {e(t["data"])}</p>'
                f'<p><b>Steps:</b></p><ol class="steps">{steps}</ol>'
                f'<p><b>Acceptance criteria (all must hold):</b></p><ul class="acc">{acc}</ul>'
                f'</div></div>')
    tcs.append('</section>')
    tcs_html = "".join(tcs)

    c = docsuite.counts()
    return f"""<!doctype html><html><head><meta charset="utf-8">
<title>PKA — Help &amp; Test Suite</title><meta name="viewport" content="width=device-width,initial-scale=1">
<style>
:root{{--bg:#0d1117;--panel:#161b22;--bd:#30363d;--tx:#e6edf3;--mut:#8b949e;--acc:#2f81f7;--ac2:#3fb950}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--tx);font:15px/1.6 -apple-system,Segoe UI,Roboto,sans-serif}}
.layout{{display:flex;max-width:1180px;margin:0 auto}}
.toc{{position:sticky;top:0;align-self:flex-start;width:270px;height:100vh;overflow:auto;padding:20px 14px;border-right:1px solid var(--bd)}}
.toc a{{display:block;color:var(--mut);text-decoration:none;font-size:13px;padding:4px 8px;border-radius:6px}}
.toc a:hover{{background:var(--panel);color:var(--tx)}}
.tocsep{{color:var(--mut);font-size:11px;text-transform:uppercase;letter-spacing:.07em;margin:14px 8px 4px;opacity:.7}}
.main{{flex:1;min-width:0;padding:22px 26px}}
h1{{font-size:21px;margin:0 0 2px}}.dot{{display:inline-block;width:9px;height:9px;border-radius:50%;background:var(--ac2);margin-right:7px}}
.sub{{color:var(--mut);font-size:13px;margin-bottom:6px}}
.topnav a{{color:var(--acc);text-decoration:none;margin-right:14px;font-size:13px}}
.block{{background:var(--panel);border:1px solid var(--bd);border-radius:12px;padding:6px 20px 16px;margin:16px 0}}
.block h2{{font-size:16px;border-bottom:1px solid var(--bd);padding-bottom:8px}}
.block code{{background:#0d1117;border:1px solid var(--bd);border-radius:5px;padding:1px 5px;font-size:12.5px;color:#e3b341}}
.block a{{color:var(--acc)}}
.tbl{{width:100%;border-collapse:collapse;font-size:13px}}
.tbl th,.tbl td{{border:1px solid var(--bd);padding:6px 9px;text-align:left;vertical-align:top}}
.tbl th{{background:#1f6feb18;color:var(--tx)}}
.cnt{{font-size:11px;color:var(--mut);background:#1f6feb18;border-radius:10px;padding:0 6px}}
.areah{{font-size:15px;color:#a371f7;margin:22px 0 8px;scroll-margin-top:12px}}
#filter{{width:100%;background:#0d1117;border:1px solid var(--bd);color:var(--tx);border-radius:9px;padding:10px 13px;font-size:14px;margin:6px 0}}
.hint{{color:var(--mut);font-size:12px;margin-bottom:8px}}
.tc{{border:1px solid var(--bd);border-radius:9px;margin:8px 0;overflow:hidden}}
.tch{{display:flex;gap:10px;align-items:center;background:#161b22;padding:9px 12px;cursor:pointer}}
.tid{{font-weight:700;color:var(--acc);font-size:13px;min-width:34px}}
.tfeat{{font-weight:600;font-size:14px}}
.tbody{{padding:4px 14px 10px;border-top:1px solid var(--bd);font-size:13.5px}}
.tbody p{{margin:7px 0}}
.steps li,.acc li{{margin:3px 0;font-size:13px}}
.acc{{list-style:none;padding-left:4px}}.box{{color:var(--acc);margin-right:5px}}
.areah{{scroll-margin-top:10px}} section{{scroll-margin-top:10px}}
</style></head><body>
{nav("/help")}
<div class="layout">
<nav class="toc">{toc_html}</nav>
<div class="main">
<h1><span class="dot"></span>PKA — Help &amp; Test Suite</h1>
<div class="sub">Living operating manual + {c['tests']} test cases across {c['areas']} areas &nbsp;·&nbsp; v{e(docsuite.VERSION)} · updated {e(docsuite.LAST_UPDATED)}</div>
<div class="topnav"><a href="/">← Ask</a><a href="/panes">Command Center</a><a href="/clarifications">Needs Your Input</a><a href="/help/data">JSON</a></div>
{narr_html}
{tcs_html}
{agents_html}
</div></div>
<script>
function flt(){{var q=document.getElementById('filter').value.toLowerCase().trim();
document.querySelectorAll('.tc').forEach(function(el){{
 el.style.display = (!q || el.dataset.s.indexOf(q)>=0) ? '' : 'none';}});
document.querySelectorAll('.areah').forEach(function(h){{
 var n=h.nextElementSibling,vis=false;
 while(n && n.classList.contains('tc')){{ if(n.style.display!=='none') vis=true; n=n.nextElementSibling;}}
 h.style.display = vis?'':'none';}});}}
document.querySelectorAll('.tch').forEach(function(h){{h.onclick=function(){{
 var b=h.nextElementSibling; b.style.display = b.style.display==='none'?'':'none';}};}});
</script>
</body></html>"""


@app.get("/entity", response_class=HTMLResponse)
def entity(id: str):
    """Entity view — everything connected to a ticket/PR/page/commit across all
    sources (full record + mentions grouped by source + linked entities)."""
    if entity_view is None:
        return "<p>graph not available</p>"
    v = entity_view(id)
    head = (f'<div class="ehead"><span class="tag {v["type"]}">{v["type"]}</span> '
            f'<h2>{_esc(v["title"])}</h2>'
            + (f'<a class="ext" href="{_esc(v["url"])}" target="_blank">open source ↗</a>' if v.get("url") else "")
            + f'<div class="meta">{v["mention_count"]} mentions across all sources</div></div>')
    full = f'<div class="card"><h3>Full record</h3><pre>{_esc(v["full_text"][:6000]) or "(resolved on demand — not cached)"}</pre></div>' if v.get("full_text") else ""
    # mentions grouped by source
    secs = ""
    label = {"chat": "💬 Chats", "meeting": "🎙 Meetings", "email": "✉️ Email",
             "jira": "🎟 Jira", "confluence": "📄 Confluence", "pr": "🔀 PRs", "git": "⎇ Commits"}
    for st, items in sorted(v["mentions_by_source"].items(), key=lambda x: -len(x[1])):
        rows = "".join(
            f'<div class="mrow"><span class="mc">{_esc(i.get("container") or i.get("title"))}</span>'
            f'<span class="mt">{_esc((i.get("ts") or "")[:16])}</span></div>' for i in items[:25])
        secs += f'<div class="card"><h3>{label.get(st, st)} <span class="cnt">{len(items)}</span></h3>{rows}</div>'
    # linked
    chips = "".join(
        f'<a class="chip tag {l["type"]}" href="/entity?id={_esc(l["id"])}">{_esc(l["title"] or l["id"])}'
        f' <span class="cnt">{l.get("mentions") or 0}</span></a>' for l in v["linked"])
    linked = f'<div class="card"><h3>Linked entities</h3><div class="chips">{chips or "(none)"}</div></div>'
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>{_esc(v['title'])[:60]}</title>
<style>:root{{--bg:#0d1117;--panel:#161b22;--bd:#30363d;--tx:#e6edf3;--mut:#8b949e;--acc:#2f81f7;--ac2:#3fb950}}
body{{margin:0;background:var(--bg);color:var(--tx);font:15px/1.55 -apple-system,Segoe UI,Roboto,sans-serif}}
.wrap{{max-width:980px;margin:0 auto;padding:22px}} a{{color:var(--acc);text-decoration:none}}
.ehead h2{{display:inline;font-size:20px;margin:0 8px}} .ehead{{margin-bottom:16px}}
.meta{{color:var(--mut);font-size:13px;margin-top:6px}} .ext{{font-size:13px;margin-left:8px}}
.card{{background:var(--panel);border:1px solid var(--bd);border-radius:11px;padding:14px 16px;margin-bottom:12px}}
.card h3{{font-size:13px;color:var(--mut);text-transform:uppercase;letter-spacing:.05em;margin:0 0 10px}}
.cnt{{background:#2f81f733;color:var(--acc);border-radius:10px;padding:1px 7px;font-size:11px;margin-left:6px}}
pre{{white-space:pre-wrap;font:13px/1.5 ui-monospace,monospace;color:var(--tx);margin:0;max-height:340px;overflow:auto}}
.mrow{{display:flex;justify-content:space-between;border-bottom:1px solid #ffffff0f;padding:5px 0;font-size:13.5px}}
.mt{{color:var(--mut);font-size:12px;white-space:nowrap;margin-left:12px}}
.chips{{display:flex;flex-wrap:wrap;gap:7px}} .chip{{font-size:12.5px;padding:4px 9px;border-radius:7px;border:1px solid var(--bd)}}
.tag{{font-size:11px;padding:2px 7px;border-radius:5px;background:#1f6feb22;color:var(--acc)}}
.tag.jira{{background:#3fb95022;color:var(--ac2)}}.tag.pr{{background:#8957e522;color:#a371f7}}
.tag.confluence{{background:#1f6feb22;color:#2f81f7}}.tag.commit{{background:#f0883e22;color:#f0883e}}
</style></head><body><div class="wrap"><a href="/">← Ask</a> · <a href="/help">📖 Help</a>{head}{full}<div>{secs}</div>{linked}</div></body></html>"""


@app.get("/entities")
def entities_top(type: str = None, limit: int = 40):
    return top_entities(limit=limit, etype=type) if top_entities else []


@app.get("/container", response_class=HTMLResponse)
def container(id: str):
    """Container view — everything discussed inside a meeting / chat / channel."""
    if container_view is None:
        return "<p>graph not available</p>"
    v = container_view(id)
    if not v.get("found"):
        return f"<div style='font-family:sans-serif;padding:24px'>No container '{_esc(id)}'. " \
               f"<a href='/containers'>Browse all</a></div>"
    icon = {"meeting": "🎙", "chat": "💬", "email": "✉️"}.get(v.get("ctype"), "🗂")
    label = {"jira": "🎟 Jira tickets", "pr": "🔀 PRs", "git": "⎇ Commits",
             "confluence": "📄 Confluence"}
    secs = ""
    for et, items in sorted(v["entities_by_type"].items(), key=lambda x: -len(x[1])):
        chips = "".join(
            f'<a class="chip tag {i["type"]}" href="/entity?id={_esc(i["id"])}">'
            f'{_esc(i["title"] or i["id"])} <span class="cnt">{i.get("mentions") or 0}</span></a>'
            for i in items[:60])
        secs += f'<div class="card"><h3>{label.get(et, et)} <span class="cnt">{len(items)}</span></h3>' \
                f'<div class="chips">{chips}</div></div>'
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>{_esc(v['name'])[:50]}</title>
<style>:root{{--bg:#0d1117;--panel:#161b22;--bd:#30363d;--tx:#e6edf3;--mut:#8b949e;--acc:#2f81f7;--ac2:#3fb950}}
body{{margin:0;background:var(--bg);color:var(--tx);font:15px/1.55 -apple-system,Segoe UI,Roboto,sans-serif}}
.wrap{{max-width:980px;margin:0 auto;padding:22px}} a{{color:var(--acc);text-decoration:none}}
h2{{font-size:20px;margin:6px 0}} .meta{{color:var(--mut);font-size:13px;margin-bottom:14px}}
.card{{background:var(--panel);border:1px solid var(--bd);border-radius:11px;padding:14px 16px;margin-bottom:12px}}
.card h3{{font-size:13px;color:var(--mut);text-transform:uppercase;letter-spacing:.05em;margin:0 0 10px}}
.cnt{{background:#2f81f733;color:var(--acc);border-radius:10px;padding:1px 7px;font-size:11px;margin-left:6px}}
.chips{{display:flex;flex-wrap:wrap;gap:7px}} .chip{{font-size:12.5px;padding:4px 9px;border-radius:7px;border:1px solid var(--bd)}}
.tag{{font-size:11px;padding:2px 7px;border-radius:5px;background:#1f6feb22;color:var(--acc)}}
.tag.jira{{background:#3fb95022;color:var(--ac2)}}.tag.pr{{background:#8957e522;color:#a371f7}}
.tag.confluence{{background:#1f6feb22;color:#2f81f7}}.tag.commit{{background:#f0883e22;color:#f0883e}}
</style></head><body><div class="wrap"><a href="/containers">← containers</a> · <a href="/">Ask</a> · <a href="/help">📖 Help</a>
<h2>{icon} {_esc(v['name'])}</h2>
<div class="meta">{v.get('ctype')} · {v['mentions']} mentions · last activity {_esc(v.get('last_ts','')[:16])}</div>
{secs or '<div class="card">No linked tickets/PRs/pages discussed here.</div>'}
<div class="meta" style="margin-top:14px">Ask: <a href="/?q={_esc('what was discussed in '+v['name'])}">summarize what was discussed in {_esc(v['name'])[:40]}</a></div>
</div></body></html>"""


@app.get("/containers", response_class=HTMLResponse)
def containers_page(type: str = None):
    if top_containers is None:
        return "<p>graph not available</p>"
    rows = top_containers(limit=60, ctype=type)
    items = "".join(
        f'<a class="row" href="/container?id={_esc(c["id"])}"><span>{_esc(c["title"])}</span>'
        f'<span class="m">{c.get("ctype","")} · {c["mentions"]}</span></a>' for c in rows)
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>Containers</title>
<style>body{{margin:0;background:#0d1117;color:#e6edf3;font:15px -apple-system,Segoe UI,sans-serif}}
.wrap{{max-width:820px;margin:0 auto;padding:22px}}a{{color:#2f81f7;text-decoration:none}}
.row{{display:flex;justify-content:space-between;background:#161b22;border:1px solid #30363d;border-radius:8px;padding:9px 12px;margin-bottom:6px;color:#e6edf3}}
.row:hover{{border-color:#2f81f7}}.m{{color:#8b949e;font-size:12px;white-space:nowrap;margin-left:12px}}
h1{{font-size:18px}}</style></head><body><div class="wrap"><a href="/">← Ask</a>
{nav("/containers")}<h1>🗂 Conversations & meetings</h1>{items}</div></body></html>"""


# ---------------------- Documents (upload / knowledge ingest) --------------
_DOCS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), "data", "documents")

# Shared top navigation bar (self-contained styling so it works on any page).
# Flat list kept for backward-compat (any external reference). Source of truth
# for the rendered nav is _NAV_TOP (top bar) + _NAV_GROUPS (drawer).
_NAV_ITEMS = [("/", "💬 Ask"), ("/involvement", "🎯 My Radar"),
              ("/panes", "🧭 Command Center"),
              ("/briefing", "📰 Briefing"), ("/clarifications", "❓ Needs Input"),
              ("/containers", "🗂 Conversations"), ("/documents", "📄 Documents"),
              ("/help", "📖 Help")]

# Top bar: the few most-used destinations (always visible).
_NAV_TOP = [("/", "💬 Ask"), ("/involvement", "🎯 My Radar"), ("/todos", "✅ To-Do")]

# Drawer (hamburger): every destination, grouped.
_NAV_GROUPS = [
    ("Workspace", [("/", "💬 Ask"), ("/involvement", "🎯 My Radar"), ("/todos", "✅ To-Do")]),
    ("Dashboards", [("/dev-productivity", "👥 Dev Productivity"),
                    ("/sprints", "🏃 Sprint Metrics"),
                    ("/panes", "🧭 Command Center"), ("/briefing", "📰 Briefing")]),
    ("Knowledge", [("/containers", "🗂 Conversations"), ("/documents", "📄 Documents"),
                   ("/clarifications", "❓ Needs Input")]),
    ("System", [("/help", "📖 Help"), ("/index-status", "📊 Index Status")]),
]

_NAV_CSS = """<style>
.pkanav-bar{display:flex;align-items:center;gap:10px;position:sticky;top:0;z-index:1000;
 background:#0d1117;border-bottom:1px solid #30363d;padding:8px 2px;margin:-6px 0 14px;
 font:14px -apple-system,Segoe UI,Roboto,sans-serif}
.pkanav-burger{cursor:pointer;background:#161b22;border:1px solid #30363d;color:#e6edf3;
 border-radius:8px;padding:5px 11px;font-size:16px;line-height:1}
.pkanav-burger:hover{border-color:#2f81f7}
.pkanav-brand{font-weight:700;color:#e6edf3;letter-spacing:.5px}
.pkanav-top{display:flex;gap:6px;flex-wrap:wrap;margin-left:auto}
.pkanav-top a{text-decoration:none;padding:5px 11px;border-radius:7px;border:1px solid #30363d;
 white-space:nowrap;color:#2f81f7;background:#161b22}
.pkanav-top a.act{background:#2f81f7;color:#fff}
.pkanav-backdrop{position:fixed;inset:0;background:rgba(0,0,0,.55);z-index:1001;display:none}
.pkanav-backdrop.open{display:block}
.pkanav-drawer{position:fixed;top:0;left:0;height:100%;width:258px;background:#161b22;
 border-right:1px solid #30363d;z-index:1002;transform:translateX(-100%);
 transition:transform .2s ease;overflow-y:auto;padding:14px;box-sizing:border-box;
 font:14px -apple-system,Segoe UI,Roboto,sans-serif}
.pkanav-drawer.open{transform:none}
.pkanav-dhead{display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;
 color:#e6edf3;font-weight:700}
.pkanav-dhead button{cursor:pointer;background:none;border:none;color:#8b949e;font-size:17px}
.pkanav-group{margin-bottom:14px}
.pkanav-gtitle{font-size:11px;text-transform:uppercase;letter-spacing:.6px;color:#8b949e;margin:6px 2px 5px}
.pkanav-link{display:block;color:#adbac7;text-decoration:none;padding:7px 9px;border-radius:7px;margin-bottom:2px}
.pkanav-link:hover{background:#21262d;color:#e6edf3}
.pkanav-link.act{background:#2f81f7;color:#fff}
</style>"""

_NAV_JS = """<script>
function pkanavToggle(){var d=document.getElementById('pkanavDrawer'),
 b=document.getElementById('pkanavBackdrop');if(!d)return;var o=d.classList.toggle('open');
 b.classList.toggle('open',o);}
document.addEventListener('keydown',function(e){if(e.key==='Escape'){
 var d=document.getElementById('pkanavDrawer');if(d&&d.classList.contains('open'))pkanavToggle();}});
</script>"""


def nav(active=""):
    top = "".join(
        f'<a href="{h}" class="{"act" if h==active else ""}">{t}</a>'
        for h, t in _NAV_TOP)
    groups = ""
    for title, items in _NAV_GROUPS:
        links = "".join(
            f'<a href="{h}" class="pkanav-link {"act" if h==active else ""}">{t}</a>'
            for h, t in items)
        groups += f'<div class="pkanav-group"><div class="pkanav-gtitle">{title}</div>{links}</div>'
    return (_NAV_CSS
            + '<div class="pkanav-bar">'
            + '<button class="pkanav-burger" onclick="pkanavToggle()" aria-label="Menu">☰</button>'
            + '<span class="pkanav-brand">PKA</span>'
            + f'<div class="pkanav-top">{top}</div></div>'
            + '<div class="pkanav-backdrop" id="pkanavBackdrop" onclick="pkanavToggle()"></div>'
            + '<aside class="pkanav-drawer" id="pkanavDrawer">'
            + '<div class="pkanav-dhead"><span>PKA Menu</span>'
            + '<button onclick="pkanavToggle()" aria-label="Close">✕</button></div>'
            + groups + '</aside>' + _NAV_JS)


@app.get("/documents", response_class=HTMLResponse)
def documents_page():
    os.makedirs(_DOCS, exist_ok=True)
    files = []
    for fn in sorted(os.listdir(_DOCS)):
        if fn.startswith("."):
            continue
        p = os.path.join(_DOCS, fn)
        if os.path.isfile(p):
            files.append((fn, os.path.getsize(p), os.path.getmtime(p)))
    counts = {}
    try:
        import sqlite3 as _sq
        c = _sq.connect(os.path.join(os.path.dirname(_DOCS), "rag_index.db"))
        for sid, n in c.execute("SELECT source_id, COUNT(*) FROM chunks "
                                "WHERE source_type='document' GROUP BY source_id"):
            fn = (sid or "").split("|")[0]
            counts[fn] = counts.get(fn, 0) + n
        c.close()
    except Exception:
        pass

    def _sz(b):
        for u in ("B", "KB", "MB", "GB"):
            if b < 1024:
                return f"{b:.0f} {u}"
            b /= 1024
        return f"{b:.0f} TB"

    rows = ""
    for fn, sz, mt in files:
        ind = counts.get(fn, 0)
        badge = (f'<span style="color:#3fb950">&#10003; indexed ({ind} chunks)</span>'
                 if ind else '<span style="color:#d2992a">&#9203; indexing&hellip; (~1 min)</span>')
        rows += (f'<div style="display:flex;justify-content:space-between;gap:12px;'
                 f'background:#161b22;border:1px solid #30363d;border-radius:8px;'
                 f'padding:10px 13px;margin-bottom:7px">'
                 f'<span>&#128196; {_esc(fn)} <span style="color:#8b949e;font-size:12px">'
                 f'&middot; {_sz(sz)}</span></span>{badge}</div>')
    if not rows:
        rows = '<div style="color:#8b949e">No documents yet. Upload one below, or drop files into the folder.</div>'
    return f"""<!doctype html><html><head><meta charset="utf-8">
<title>PKA &mdash; Documents</title><meta name="viewport" content="width=device-width,initial-scale=1">
<style>body{{margin:0;background:#0d1117;color:#e6edf3;font:15px/1.55 -apple-system,Segoe UI,Roboto,sans-serif}}
.wrap{{max-width:920px;margin:0 auto;padding:22px}} h1{{font-size:20px;margin:0 0 4px}}
.sub{{color:#8b949e;font-size:13px;margin-bottom:8px}} code{{background:#161b22;border:1px solid #30363d;border-radius:5px;padding:1px 6px;font-size:12.5px;color:#e3b341}}
a{{color:#2f81f7}} .up{{background:#161b22;border:1px dashed #30363d;border-radius:11px;padding:18px;margin:14px 0}}
button{{background:#2f81f7;color:#fff;border:0;border-radius:8px;padding:9px 16px;font-size:14px;cursor:pointer}}
input[type=file]{{color:#e6edf3}}</style></head>
<body><div class="wrap">{nav("/documents")}
<h1>&#128196; Documents</h1>
<div class="sub">Add documents to PKA's knowledge base. Anything here is parsed, indexed, and becomes searchable in <a href="/">Ask</a> within ~1 minute. Supports txt, md, csv, pdf, docx, html.</div>
<div class="sub">Tip: you can also just drop files into <code>~/pka/data/documents</code> &mdash; PKA tracks that folder automatically.</div>
<form class="up" action="/documents/upload" method="post" enctype="multipart/form-data">
  <input type="file" name="file" required>
  <button type="submit">Upload to knowledge base</button>
</form>
<h3 style="font-size:13px;color:#8b949e;text-transform:uppercase;letter-spacing:.06em">Tracked documents</h3>
{rows}
</div></body></html>"""


@app.post("/documents/upload")
async def documents_upload(file: UploadFile = File(...)):
    os.makedirs(_DOCS, exist_ok=True)
    name = os.path.basename(file.filename or "upload.bin")
    with open(os.path.join(_DOCS, name), "wb") as f:
        f.write(await file.read())
    os.utime(_DOCS, None)
    return RedirectResponse("/documents", status_code=303)


# ---------------------- Needs Your Input (clarifications) -------------------
CLAR_PAGE = r"""<!doctype html><html><head><meta charset="utf-8">
<title>PKA — Needs Your Input</title><meta name="viewport" content="width=device-width,initial-scale=1">
<style>
:root{--bg:#0d1117;--panel:#161b22;--bd:#30363d;--tx:#e6edf3;--mut:#8b949e;--acc:#2f81f7;--ac2:#3fb950;--warn:#d2992a}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--tx);font:15px/1.55 -apple-system,Segoe UI,Roboto,sans-serif}
.wrap{max-width:880px;margin:0 auto;padding:22px}a{color:var(--acc);text-decoration:none}
h1{font-size:20px;margin:0 0 2px}.sub{color:var(--mut);font-size:13px;margin-bottom:16px}
.bar{display:flex;align-items:center;gap:12px;margin-bottom:14px}
.btn{background:var(--acc);color:#fff;border:0;border-radius:8px;padding:8px 14px;font-size:14px;cursor:pointer}
.btn.ghost{background:transparent;border:1px solid var(--bd);color:var(--tx)}
.card{background:var(--panel);border:1px solid var(--bd);border-radius:12px;padding:16px 18px;margin-bottom:14px}
.kind{font-size:11px;text-transform:uppercase;letter-spacing:.05em;padding:2px 8px;border-radius:6px;background:#8957e522;color:#a371f7}
.q{font-size:16px;font-weight:600;margin:10px 0 8px}
.meta{color:var(--mut);font-size:13px;margin:3px 0}.meta b{color:var(--tx);font-weight:600}
.assume{background:#d2992a14;border:1px solid #d2992a44;border-radius:8px;padding:8px 11px;font-size:13.5px;margin:9px 0}
textarea{width:100%;background:#0d1117;border:1px solid var(--bd);color:var(--tx);border-radius:8px;padding:9px 11px;font:14px inherit;resize:vertical;min-height:54px}
.row{display:flex;gap:8px;margin-top:8px}
.empty{color:var(--mut);text-align:center;padding:40px}
.spin{color:var(--mut);font-size:13px}
</style></head><body><div class="wrap">
<div class="bar"><h1>🧭 Needs Your Input</h1><span id="cnt" class="sub" style="margin:0"></span>
<span style="flex:1"></span><a href="/" class="btn ghost">Ask</a><a href="/help" class="btn ghost">📖 Help</a>
<button id="refresh" class="btn">Scan for new</button></div>
<div class="sub">Only questions the system <b>couldn't answer itself</b> after searching every source. Your answers teach it, so it won't ask again.</div>
<div id="list"></div></div>
<script>
const list=document.getElementById('list'),cnt=document.getElementById('cnt'),rb=document.getElementById('refresh');
function esc(s){return (s||'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');}
async function load(){const r=await fetch('/clarifications/data');const d=await r.json();
 cnt.textContent=(d.building?'scanning… ':'')+d.cards.length+' open · updated '+(d.generated_at||'—');
 rb.disabled=d.building; rb.textContent=d.building?'scanning…':'Scan for new';
 if(d.building) setTimeout(load,4000);
 if(!d.cards.length){list.innerHTML='<div class="empty">Nothing needs you right now. 🎉<br>Hit “Scan for new” to check recent activity.</div>';return;}
 list.innerHTML=d.cards.map(c=>`<div class="card" data-id="${c.id}">
  <span class="kind">${esc(c.kind)}</span>
  <div class="q">${esc(c.question)}</div>
  ${c.why?`<div class="meta"><b>Why:</b> ${esc(c.why)}</div>`:''}
  ${c.blocks?`<div class="meta"><b>Blocking:</b> ${esc(c.blocks)}</div>`:''}
  ${c.missing?`<div class="meta"><b>Missing:</b> ${esc(c.missing)}</div>`:''}
  ${c.assumption?`<div class="assume"><b>My current assumption:</b> ${esc(c.assumption)}</div>`:''}
  <textarea placeholder="Your answer (teaches the system)…"></textarea>
  <div class="row"><button class="btn save">Save answer</button><button class="btn ghost dismiss">Dismiss</button></div>
 </div>`).join('');
 list.querySelectorAll('.card').forEach(el=>{const id=el.dataset.id;
  el.querySelector('.save').onclick=async()=>{const t=el.querySelector('textarea').value.trim();if(!t)return;
    el.querySelector('.save').textContent='Saving…';
    await fetch('/clarifications/answer',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({card_id:id,text:t})});load();};
  el.querySelector('.dismiss').onclick=async()=>{await fetch('/clarifications/dismiss',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({card_id:id})});load();};});
}
rb.onclick=async()=>{rb.disabled=true;rb.textContent='scanning…';await fetch('/clarifications/refresh',{method:'POST'});setTimeout(load,1500);};
load();
</script></body></html>"""


@app.get("/clarifications", response_class=HTMLResponse)
def clar_page():
    return CLAR_PAGE.replace('<body><div class="wrap">',
                             '<body><div class="wrap">' + nav("/clarifications"), 1)


@app.get("/clarifications/data")
def clar_data():
    if clar is None:
        return {"cards": [], "generated_at": "", "building": False}
    d = clar._load()
    return {"cards": clar.open_cards(), "generated_at": d.get("generated_at", ""),
            "building": _clar_building["on"]}


@app.post("/clarifications/answer")
async def clar_answer(req: Request):
    b = await req.json()
    ok = clar.answer(b.get("card_id"), b.get("text", "")) if clar else False
    return JSONResponse({"ok": ok})


@app.post("/clarifications/dismiss")
async def clar_dismiss(req: Request):
    b = await req.json()
    ok = clar.dismiss(b.get("card_id")) if clar else False
    return JSONResponse({"ok": ok})


@app.post("/clarifications/refresh")
def clar_refresh():
    if clar is None or _clar_building["on"]:
        return {"building": _clar_building["on"]}

    def _run():
        _clar_building["on"] = True
        try:
            clar.build()
        except Exception as e:
            print(f"[clar] build error: {e}")
        finally:
            _clar_building["on"] = False
    threading.Thread(target=_run, daemon=True).start()
    return {"building": True}


# ===== Involvement Engine: "My Radar" =====================================
INV_PAGE = r"""<!doctype html><html><head><meta charset="utf-8">
<title>PKA — My Radar</title><meta name="viewport" content="width=device-width,initial-scale=1">
<style>
:root{--bg:#0d1117;--panel:#161b22;--bd:#30363d;--tx:#e6edf3;--mut:#8b949e;--acc:#2f81f7;--ac2:#3fb950;--red:#f85149;--amb:#d29922}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--tx);font:15px/1.5 -apple-system,Segoe UI,Roboto,sans-serif}
.wrap{max-width:1000px;margin:0 auto;padding:16px}
h1{font-size:20px;margin:4px 0}.sub{color:var(--mut);font-size:13px;margin-bottom:10px}
.bar{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:12px}
button{cursor:pointer;border:1px solid var(--bd);background:var(--panel);color:var(--tx);border-radius:7px;padding:5px 10px;font-size:13px}
button:hover{border-color:var(--acc)}
.chip{font-size:12px;padding:3px 9px;border-radius:20px;border:1px solid var(--bd);background:var(--panel);color:var(--mut);cursor:pointer}
.chip.on{background:var(--acc);color:#fff;border-color:var(--acc)}
.sec{margin:18px 0 8px;font-weight:600;font-size:15px;display:flex;align-items:center;gap:8px}
.count{color:var(--mut);font-weight:400;font-size:13px}
.card{background:var(--panel);border:1px solid var(--bd);border-left:3px solid var(--acc);border-radius:9px;padding:12px 14px;margin-bottom:10px}
.card.action{border-left-color:var(--red)}.card.possible{border-left-color:var(--amb)}
.chd{display:flex;align-items:center;gap:9px;margin-bottom:5px}
.score{font-size:11px;font-weight:700;background:#21262d;border:1px solid var(--bd);border-radius:6px;padding:1px 6px;color:var(--ac2)}
.badge{font-size:10.5px;text-transform:uppercase;letter-spacing:.4px;padding:1px 7px;border-radius:5px;background:#21262d;color:var(--mut);border:1px solid var(--bd)}
.ttl{font-weight:600;font-size:15px}
.meta{color:var(--mut);font-size:12.5px;margin:3px 0 7px}
.lbl{font-size:11px;text-transform:uppercase;letter-spacing:.5px;color:var(--mut);margin:8px 0 2px}
.act{font-size:14px}
.ctx{color:var(--mut);font-size:12.5px;border-left:2px solid var(--bd);padding-left:8px;margin:4px 0}
pre.draft{white-space:pre-wrap;background:#0b0f14;border:1px solid var(--bd);border-radius:7px;padding:9px 10px;font:12.5px/1.45 ui-monospace,Menlo,monospace;color:#cdd9e5;margin:3px 0}
.btns{display:flex;gap:6px;flex-wrap:wrap;margin-top:8px}
.btns .done{border-color:#238636;color:#3fb950}.btns .dismiss{color:var(--mut)}
a.src{color:var(--acc);text-decoration:none;font-size:12.5px}
.empty{color:var(--mut);padding:30px;text-align:center}
</style></head>
<body><div class="wrap">
<h1>🎯 My Radar <span class="count" id="cnt"></span></h1>
<div class="sub">Everything that needs you — questions, promises you made, tasks assigned to you, and anything that even indirectly asks for your involvement. Each item has a suggested next step + a ready-to-use draft. Suggest-only; nothing is sent.</div>
<div class="bar">
  <button onclick="refresh()" id="rbtn">↻ Re-scan now</button>
  <span id="filters"></span>
  <span id="status" style="color:var(--mut);font-size:13px"></span>
</div>
<div id="body"><div class="empty">Loading…</div></div>
</div>
<script>
let FILTER='all';let ITEMS={};
const TYPE_LABEL={question_to_me:'question to you',assigned_to_me:'assigned to you',my_promise:'you promised',my_open_question:'your open question',implied:'implied',fyi:'fyi'};
function esc(s){return (s||'').replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));}
async function load(){
  const r=await fetch('/involvement/data');const d=await r.json();
  ITEMS={};[...(d.action||[]),...(d.possible||[])].forEach(i=>{ITEMS[i.item_id]=i;});
  document.getElementById('cnt').textContent='· '+((d.action?.length||0)+(d.possible?.length||0))+' open';
  document.getElementById('status').textContent=d.building?'scanning…':(d.generated_at?('updated '+d.generated_at):'');
  // type filters
  const types={};[...(d.action||[]),...(d.possible||[])].forEach(i=>types[i.type]=(types[i.type]||0)+1);
  let fh='<span class="chip '+(FILTER==='all'?'on':'')+'" onclick="setF(\'all\')">all</span>';
  Object.keys(types).forEach(t=>{fh+='<span class="chip '+(FILTER===t?'on':'')+'" onclick="setF(\''+t+'\')">'+TYPE_LABEL[t]+' '+types[t]+'</span>';});
  document.getElementById('filters').innerHTML=fh;
  let h='';
  h+=sec('🔴 Action needed','action',d.action||[]);
  h+=sec('🟡 Possible / implied','possible',d.possible||[]);
  if(!(d.action||[]).length && !(d.possible||[]).length) h='<div class="empty">No open items. 🎉 Re-scan to refresh.</div>';
  document.getElementById('body').innerHTML=h;
}
function sec(title,tier,items){
  items=items.filter(i=>FILTER==='all'||i.type===FILTER);
  if(!items.length) return '';
  let h='<div class="sec">'+title+' <span class="count">'+items.length+'</span></div>';
  items.forEach(i=>{h+=card(i,tier);});return h;
}
function card(i,tier){
  const url=i.url?(' · <a class="src" href="'+esc(i.url)+'" target="_blank">open source ↗</a>'):'';
  const draft=i.draft?('<div class="lbl">Draft <button onclick="cp(this)" style="padding:1px 7px;font-size:11px">copy</button></div><pre class="draft">'+esc(i.draft)+'</pre>'):'';
  return '<div class="card '+tier+'" id="c_'+i.item_id+'">'
    +'<div class="chd"><span class="score">'+(i.score!=null?i.score.toFixed(2):'')+'</span>'
    +'<span class="badge">'+esc(TYPE_LABEL[i.type]||i.type)+'</span>'
    +'<span class="badge">'+esc(i.action_kind||'')+'</span>'
    +'<span class="ttl">'+esc(i.title||'(untitled)')+'</span></div>'
    +'<div class="meta">'+esc(i.counterparties||'?')+' · '+esc(i.container||i.source||'')+' · '+esc((i.occurred_at||'').slice(0,16))+url+'</div>'
    +(i.context?'<div class="ctx">'+esc(i.context.slice(0,260))+'</div>':'')
    +'<div class="lbl">Suggested next step</div><div class="act">'+esc(i.suggested_action||'')+'</div>'
    +draft
    +'<div class="btns"><button class="done" onclick="act(\''+i.item_id+'\',\'done\')">✓ Done</button>'
    +'<button onclick="toTodo(\''+i.item_id+'\',this)">➕ To-Do</button>'
    +'<button onclick="act(\''+i.item_id+'\',\'snoozed\',1)">😴 1d</button>'
    +'<button onclick="act(\''+i.item_id+'\',\'snoozed\',7)">😴 7d</button>'
    +'<button class="dismiss" onclick="act(\''+i.item_id+'\',\'dismissed\')">✕ Dismiss</button></div></div>';
}
async function toTodo(id,btn){
  const i=ITEMS[id];if(!i)return;
  await fetch('/todos/promote',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({title:i.title,notes:(i.suggested_action||''),source:'radar',
      source_ref:id,source_url:i.url||'',priority:(i.tier==='action'?'high':'med')})});
  if(btn){btn.textContent='✓ added';btn.disabled=true;}
}
function setF(t){FILTER=t;load();}
function cp(b){const pre=b.parentElement.nextElementSibling;navigator.clipboard.writeText(pre.textContent);b.textContent='copied';setTimeout(()=>b.textContent='copy',1200);}
async function act(id,status,snooze){
  await fetch('/involvement/status',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({item_id:id,status:status,snooze_days:snooze||0})});
  const el=document.getElementById('c_'+id);if(el)el.remove();
}
async function refresh(){
  const b=document.getElementById('rbtn');b.disabled=true;b.textContent='scanning…';
  await fetch('/involvement/refresh',{method:'POST'});
  let n=0;const t=setInterval(async()=>{const r=await fetch('/involvement/data');const d=await r.json();
    if(!d.building||++n>40){clearInterval(t);b.disabled=false;b.textContent='↻ Re-scan now';load();}},3000);
}
load();setInterval(load,60000);
</script></body></html>"""


@app.get("/involvement", response_class=HTMLResponse)
def involvement_page():
    return INV_PAGE.replace('<body><div class="wrap">',
                            '<body><div class="wrap">' + nav("/involvement"), 1)


@app.get("/involvement/data")
def involvement_data():
    if invstore is None:
        return {"action": [], "possible": [], "building": False, "generated_at": ""}
    items = invstore.list_items(status="open", limit=300)
    action = [i for i in items if i.get("tier") == "action"]
    possible = [i for i in items if i.get("tier") != "action"]
    gen = ""
    if items:
        gen = max((i.get("last_seen") or "") for i in items)[:16].replace("T", " ")
    return {"action": action, "possible": possible,
            "building": _inv_building["on"], "generated_at": gen,
            "counts": invstore.counts()}


@app.post("/involvement/status")
async def involvement_status(req: Request):
    if invstore is None:
        return JSONResponse({"ok": False})
    b = await req.json()
    snooze_until = None
    if b.get("status") == "snoozed" and b.get("snooze_days"):
        from datetime import timedelta
        snooze_until = (datetime.now() + timedelta(days=int(b["snooze_days"]))).isoformat(timespec="seconds")
    n = invstore.set_status(b.get("item_id"), b.get("status", "done"), snooze_until)
    return JSONResponse({"ok": bool(n)})


@app.post("/involvement/refresh")
def involvement_refresh():
    if invengine is None or _inv_building["on"]:
        return {"building": _inv_building["on"]}

    def _run():
        _inv_building["on"] = True
        try:
            invengine.run(days=10, verbose=False)
        except Exception as e:
            print(f"[involvement] build error: {e}")
        finally:
            _inv_building["on"] = False
    threading.Thread(target=_run, daemon=True).start()
    return {"building": True}


# ===== Placeholder routes (real pages land in later phases) ================
def _coming_soon(active, title, blurb):
    body = (f'<!doctype html><html><head><meta charset="utf-8"><title>PKA — {title}</title>'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<style>body{margin:0;background:#0d1117;color:#e6edf3;'
            'font:15px/1.6 -apple-system,Segoe UI,Roboto,sans-serif}'
            '.wrap{max-width:900px;margin:0 auto;padding:16px}'
            '.cs{margin-top:40px;padding:30px;border:1px dashed #30363d;border-radius:12px;'
            'text-align:center;color:#8b949e}</style></head><body><div class="wrap">'
            + nav(active)
            + f'<h1>{title}</h1><div class="cs">🚧 {blurb}</div></div></body></html>')
    return HTMLResponse(body)


TODO_PAGE = r"""<!doctype html><html><head><meta charset="utf-8">
<title>PKA — To-Do</title><meta name="viewport" content="width=device-width,initial-scale=1">
<style>
:root{--bg:#0d1117;--panel:#161b22;--bd:#30363d;--tx:#e6edf3;--mut:#8b949e;--acc:#2f81f7;--ac2:#3fb950;--red:#f85149;--amb:#d29922}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--tx);font:15px/1.5 -apple-system,Segoe UI,Roboto,sans-serif}
.wrap{max-width:920px;margin:0 auto;padding:16px}
h1{font-size:20px;margin:4px 0}.sub{color:var(--mut);font-size:13px;margin-bottom:12px}
.add{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:14px}
.add input[type=text]{flex:1;min-width:200px;background:var(--panel);border:1px solid var(--bd);color:var(--tx);border-radius:8px;padding:8px 10px;font-size:14px}
.add select,.add input[type=date]{background:var(--panel);border:1px solid var(--bd);color:var(--tx);border-radius:8px;padding:8px;font-size:13px}
button{cursor:pointer;border:1px solid var(--bd);background:var(--panel);color:var(--tx);border-radius:8px;padding:8px 12px;font-size:13px}
button.pri{background:var(--acc);color:#fff;border-color:var(--acc)}
button:hover{border-color:var(--acc)}
.sec{margin:16px 0 6px;font-weight:600;display:flex;gap:8px;align-items:center}
.count{color:var(--mut);font-weight:400;font-size:13px}
.t{display:flex;gap:10px;align-items:flex-start;background:var(--panel);border:1px solid var(--bd);border-left:3px solid var(--mut);border-radius:9px;padding:10px 12px;margin-bottom:8px}
.t.high{border-left-color:var(--red)}.t.med{border-left-color:var(--amb)}.t.low{border-left-color:var(--mut)}
.t.done{opacity:.55}.t.done .ttl{text-decoration:line-through}
.cbx{width:18px;height:18px;margin-top:2px;cursor:pointer;flex:none}
.tbody{flex:1;min-width:0}
.ttl{font-weight:600}
.meta{color:var(--mut);font-size:12px;margin-top:3px;display:flex;gap:8px;flex-wrap:wrap}
.badge{font-size:10.5px;text-transform:uppercase;letter-spacing:.3px;padding:1px 6px;border-radius:5px;background:#21262d;border:1px solid var(--bd);color:var(--mut)}
.badge.radar{color:#d2a8ff}.badge.meeting{color:#79c0ff}.badge.manual{color:var(--ac2)}
a.ref{color:var(--acc);text-decoration:none}
.del{background:none;border:none;color:var(--mut);cursor:pointer;font-size:14px}
.empty{color:var(--mut);padding:24px;text-align:center}
</style></head>
<body><div class="wrap">
<h1>✅ To-Do <span class="count" id="cnt"></span></h1>
<div class="sub">Your unified action list — add your own, or promote items from 🎯 My Radar and meeting action-items. Origins stay intact; these reference them.</div>
<div class="add">
  <input type="text" id="ttl" placeholder="Add a to-do and press Enter…" onkeydown="if(event.key==='Enter')addT()">
  <select id="pri"><option value="high">High</option><option value="med" selected>Med</option><option value="low">Low</option></select>
  <input type="date" id="due">
  <button class="pri" onclick="addT()">+ Add</button>
</div>
<div id="body"><div class="empty">Loading…</div></div>
</div>
<script>
function esc(s){return (s||'').replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));}
async function load(){
  const r=await fetch('/todos/data');const d=await r.json();
  const open=d.todos.filter(t=>t.status==='open'), done=d.todos.filter(t=>t.status==='done');
  document.getElementById('cnt').textContent='· '+open.length+' open';
  let h=sec('Open',open,false);
  if(done.length) h+=sec('Done',done.slice(0,40),true);
  if(!d.todos.length) h='<div class="empty">No to-dos yet. Add one above, or promote items from My Radar.</div>';
  document.getElementById('body').innerHTML=h;
}
function sec(title,items,done){
  if(!items.length) return '';
  let h='<div class="sec">'+title+' <span class="count">'+items.length+'</span></div>';
  items.forEach(t=>{h+=row(t,done);});return h;
}
function row(t,done){
  const ref=t.source!=='manual'?('<span class="badge '+t.source+'">'+t.source+'</span>'):'<span class="badge manual">manual</span>';
  const link=t.source_url?(' · <a class="ref" href="'+esc(t.source_url)+'" target="_blank">source ↗</a>'):'';
  const due=t.due?(' · 📅 '+esc(t.due)):'';
  return '<div class="t '+t.priority+(done?' done':'')+'" id="t_'+t.id+'">'
    +'<input type="checkbox" class="cbx" '+(done?'checked':'')+' onchange="toggle('+t.id+',this.checked)">'
    +'<div class="tbody"><div class="ttl">'+esc(t.title)+'</div>'
    +'<div class="meta">'+ref+'<span class="badge">'+t.priority+'</span>'+due+link+'</div>'
    +(t.notes?'<div class="meta">'+esc(t.notes)+'</div>':'')+'</div>'
    +'<button class="del" title="Delete" onclick="delT('+t.id+')">🗑</button></div>';
}
async function addT(){
  const ttl=document.getElementById('ttl');const v=ttl.value.trim();if(!v)return;
  await fetch('/todos/add',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({title:v,priority:document.getElementById('pri').value,due:document.getElementById('due').value||null})});
  ttl.value='';document.getElementById('due').value='';load();
}
async function toggle(id,done){
  await fetch('/todos/update',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({id:id,status:done?'done':'open'})});load();
}
async function delT(id){
  await fetch('/todos/update',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({id:id,action:'delete'})});
  const el=document.getElementById('t_'+id);if(el)el.remove();
}
load();setInterval(load,30000);
</script></body></html>"""


@app.get("/todos", response_class=HTMLResponse)
def todos_page():
    return HTMLResponse(TODO_PAGE.replace('<body><div class="wrap">',
                        '<body><div class="wrap">' + nav("/todos"), 1))


@app.get("/todos/data")
def todos_data():
    if todo_store is None:
        return {"todos": []}
    return {"todos": todo_store.list_todos(), "counts": todo_store.counts()}


@app.post("/todos/add")
async def todos_add(req: Request):
    if todo_store is None:
        return JSONResponse({"ok": False})
    b = await req.json()
    tid = todo_store.add(b.get("title", ""), notes=b.get("notes", ""),
                         priority=b.get("priority", "med"), due=b.get("due"))
    return JSONResponse({"ok": tid is not None, "id": tid})


@app.post("/todos/update")
async def todos_update(req: Request):
    if todo_store is None:
        return JSONResponse({"ok": False})
    b = await req.json()
    if b.get("action") == "delete":
        return JSONResponse({"ok": bool(todo_store.delete(b.get("id")))})
    fields = {k: b[k] for k in ("title", "notes", "status", "priority", "due", "sort_index") if k in b}
    return JSONResponse({"ok": bool(todo_store.update(b.get("id"), **fields))})


@app.post("/todos/promote")
async def todos_promote(req: Request):
    """Non-destructive pull-in from My Radar or meeting tasks → a new todo."""
    if todo_store is None:
        return JSONResponse({"ok": False})
    b = await req.json()
    tid = todo_store.add(b.get("title", ""), notes=b.get("notes", ""),
                         source=b.get("source", "radar"), source_ref=str(b.get("source_ref") or ""),
                         source_url=b.get("source_url", ""), priority=b.get("priority", "med"),
                         due=b.get("due"))
    return JSONResponse({"ok": tid is not None, "id": tid})


DEVPROD_PAGE = r"""<!doctype html><html><head><meta charset="utf-8">
<title>PKA — Dev Productivity</title><meta name="viewport" content="width=device-width,initial-scale=1">
<style>
:root{--bg:#0d1117;--panel:#161b22;--bd:#30363d;--tx:#e6edf3;--mut:#8b949e;--acc:#2f81f7;--ac2:#3fb950;--red:#f85149;--amb:#d29922;--pur:#d2a8ff}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--tx);font:14px/1.5 -apple-system,Segoe UI,Roboto,sans-serif}
.wrap{max-width:1180px;margin:0 auto;padding:16px}
h1{font-size:20px;margin:4px 0}.sub{color:var(--mut);font-size:13px;margin-bottom:12px}
.kpis{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:14px}
.kpi{background:var(--panel);border:1px solid var(--bd);border-radius:10px;padding:10px 14px;min-width:104px}
.kpi .n{font-size:22px;font-weight:700}.kpi .l{color:var(--mut);font-size:11px;text-transform:uppercase;letter-spacing:.4px}
.card{background:var(--panel);border:1px solid var(--bd);border-radius:10px;padding:12px 14px;margin-bottom:14px}
.bar{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:10px}
input,select,button{background:var(--panel);border:1px solid var(--bd);color:var(--tx);border-radius:7px;padding:6px 9px;font-size:13px}
button{cursor:pointer}button:hover{border-color:var(--acc)}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{padding:7px 8px;text-align:right;border-bottom:1px solid #21262d;white-space:nowrap}
th:first-child,td:first-child{text-align:left}
th{color:var(--mut);font-weight:600;cursor:pointer;user-select:none;position:sticky;top:0;background:var(--panel)}
th:hover{color:var(--tx)}
tr.dev{cursor:pointer}tr.dev:hover{background:#1c2128}
.me{color:var(--ac2);font-weight:700}
.muted{color:var(--mut)}
.drill{margin-top:12px;border-top:1px solid var(--bd);padding-top:12px;display:none}
.dgrid{display:flex;gap:18px;flex-wrap:wrap}
.dcol{min-width:240px}
.lbl{font-size:11px;text-transform:uppercase;letter-spacing:.4px;color:var(--mut);margin:8px 0 4px}
.mrow{display:flex;justify-content:space-between;border-bottom:1px solid #21262d;padding:3px 0}
.mrow b{color:var(--tx)}
.tag{display:inline-block;font-size:11px;background:#21262d;border:1px solid var(--bd);border-radius:5px;padding:1px 6px;margin:2px}
</style></head>
<body><div class="wrap">
<h1>👥 Developer Productivity <span class="muted" id="gen" style="font-size:12px;font-weight:400"></span></h1>
<div class="sub">Day-to-day per-developer tracking across the team — Jira tickets (the productivity model) enriched with git commits + Bitbucket PRs. Click a developer to drill in.</div>
<div class="kpis" id="kpis"></div>
<div class="card"><div class="lbl">Team activity — last 30 days (commits + resolved + PRs / day)</div><div id="teamchart"></div></div>
<div class="card">
  <div class="bar">
    <input type="text" id="q" placeholder="Filter developer…" oninput="render()">
    <select id="sort" onchange="render()">
      <option value="activity_score">Sort: Activity</option>
      <option value="resolved">Resolved</option>
      <option value="points_done">Story points</option>
      <option value="commits">Commits</option>
      <option value="prs">PRs</option>
      <option value="reviews">Reviews</option>
      <option value="carryovers">Carryovers</option>
    </select>
    <button onclick="refresh()" id="rbtn">↻ Recompute</button>
  </div>
  <div style="overflow-x:auto"><table id="tbl"></table></div>
  <div class="drill" id="drill"></div>
</div>
</div>
<script>
let DATA={developers:[],team:{}};let SORT='activity_score';
function esc(s){return (''+(s==null?'':s)).replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));}
function val(d,k){const m={resolved:(d.jira||{}).resolved||0,commits:(d.git||{}).commits||0,
  prs:(d.prs||{}).authored||0,reviews:(d.prs||{}).reviewed||0,points_done:d.points_done||0,
  carryovers:d.carryovers||0,activity_score:d.activity_score||0};return m[k]!=null?m[k]:(d[k]||0);}
function spark(series,keys,w,h){
  const days=series.map(r=>r.date);const tot=series.map(r=>keys.reduce((a,k)=>a+(r[k]||0),0));
  const max=Math.max(1,...tot);const n=tot.length||1;
  if(!n||max<=0)return '<div class="muted" style="font-size:12px">no recent activity</div>';
  const pts=tot.map((v,i)=>`${(i/(n-1||1)*w).toFixed(1)},${(h-(v/max)*h*0.92-2).toFixed(1)}`).join(' ');
  const bars=tot.map((v,i)=>`<rect x="${(i/n*w).toFixed(1)}" y="${(h-(v/max)*h*0.92-2).toFixed(1)}" width="${(w/n*0.7).toFixed(1)}" height="${((v/max)*h*0.92).toFixed(1)}" fill="#2f81f7" opacity=".35"/>`).join('');
  return `<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}">${bars}<polyline fill="none" stroke="#3fb950" stroke-width="1.5" points="${pts}"/></svg>`;
}
function hbar(pairs){
  const max=Math.max(1,...pairs.map(p=>p[1]));
  return pairs.map(p=>`<div style="display:flex;align-items:center;gap:6px;margin:2px 0">
    <span style="width:62px;font-size:11px;color:#8b949e">${esc(p[0])}</span>
    <span style="background:#2f81f7;height:11px;border-radius:3px;width:${(p[1]/max*140).toFixed(0)}px"></span>
    <span style="font-size:11px">${p[1]}</span></div>`).join('');
}
async function load(){const r=await fetch('/dev-productivity/data');DATA=await r.json();
  document.getElementById('gen').textContent=DATA.generated_at?('· updated '+DATA.generated_at):'';
  kpis();teamchart();render();}
function kpis(){const t=DATA.team||{};const k=[['Developers',t.developers],['Resolved',t.total_resolved],
  ['Story pts',t.total_points_done],['Commits',t.total_commits],['PRs',t.total_prs],
  ['Bugs',t.total_bugs],['Blocked',t.open_blocked]];
  document.getElementById('kpis').innerHTML=k.map(x=>`<div class="kpi"><div class="n">${x[1]!=null?x[1]:'–'}</div><div class="l">${x[0]}</div></div>`).join('');}
function teamchart(){document.getElementById('teamchart').innerHTML=spark((DATA.team||{}).daily||[],['commits','resolved','prs'],1080,80);}
function render(){
  const q=document.getElementById('q').value.toLowerCase();SORT=document.getElementById('sort').value;
  let devs=DATA.developers.filter(d=>d.name.toLowerCase().includes(q));
  devs.sort((a,b)=>val(b,SORT)-val(a,SORT));
  let h='<tr><th onclick="setSort(\'name\')">Developer</th><th onclick="setSort(\'resolved\')">Resolved</th>'
   +'<th onclick="setSort(\'points_done\')">Pts</th><th onclick="setSort(\'commits\')">Commits</th>'
   +'<th onclick="setSort(\'prs\')">PRs</th><th>Approvals</th><th onclick="setSort(\'reviews\')">Reviews</th>'
   +'<th onclick="setSort(\'carryovers\')">Carry</th><th>Bug%</th><th>AvgRes(d)</th></tr>';
  devs.forEach((d,idx)=>{const me=/User|User/i.test(d.name);
    h+=`<tr class="dev" onclick="drill(${DATA.developers.indexOf(d)})">
     <td class="${me?'me':''}">${esc(d.name)}</td>
     <td>${(d.jira||{}).resolved||0}</td><td>${d.points_done||0}</td>
     <td>${(d.git||{}).commits||0}</td><td>${(d.prs||{}).authored||0}</td>
     <td>${(d.prs||{}).approvals_given||0}</td><td>${(d.prs||{}).reviewed||0}</td>
     <td>${d.carryovers||0}</td><td>${d.bug_ratio!=null?(d.bug_ratio*100).toFixed(0)+'%':'–'}</td>
     <td>${d.avg_resolution_days!=null?d.avg_resolution_days:'–'}</td></tr>`;});
  document.getElementById('tbl').innerHTML=h;
}
function setSort(k){document.getElementById('sort').value=k==='name'?'activity_score':k;render();}
function drill(i){const d=DATA.developers[i];if(!d)return;const el=document.getElementById('drill');
  const tm=Object.entries(d.by_type||{}).sort((a,b)=>b[1]-a[1]);
  const j=d.jira||{},g=d.git||{},p=d.prs||{};
  el.style.display='block';
  el.innerHTML=`<h3 style="margin:0 0 4px">${esc(d.name)}</h3>
   <div class="dgrid">
    <div class="dcol"><div class="lbl">Daily activity (30d)</div>${spark(d.daily||[],['commits','resolved','prs'],300,70)}</div>
    <div class="dcol"><div class="lbl">Ticket types</div>${hbar(tm)}</div>
    <div class="dcol"><div class="lbl">Jira</div>
      <div class="mrow"><span>Assigned</span><b>${j.assigned||0}</b></div>
      <div class="mrow"><span>Resolved</span><b>${j.resolved||0}</b></div>
      <div class="mrow"><span>In progress</span><b>${j.in_progress||0}</b></div>
      <div class="mrow"><span>Blocked</span><b>${j.blocked||0}</b></div>
      <div class="mrow"><span>Points done</span><b>${d.points_done||0}</b></div>
      <div class="mrow"><span>Carryovers</span><b>${d.carryovers||0}</b></div>
      <div class="mrow"><span>Avg resolution</span><b>${d.avg_resolution_days!=null?d.avg_resolution_days+'d':'–'}</b></div></div>
    <div class="dcol"><div class="lbl">Code</div>
      <div class="mrow"><span>Commits</span><b>${g.commits||0}</b></div>
      <div class="mrow"><span>Files changed</span><b>${g.files||0}</b></div>
      <div class="mrow"><span>Repos</span><b>${d.repos||0}</b></div>
      <div class="mrow"><span>Ticket-linked</span><b>${d.ticket_link_ratio!=null?(d.ticket_link_ratio*100).toFixed(0)+'%':'–'}</b></div>
      <div class="mrow"><span>PRs authored</span><b>${p.authored||0}</b></div>
      <div class="mrow"><span>PRs merged</span><b>${p.merged||0}</b></div>
      <div class="mrow"><span>Approvals given</span><b>${p.approvals_given||0}</b></div>
      <div class="mrow"><span>Avg merge time</span><b>${d.avg_merge_days!=null?d.avg_merge_days+'d':'–'}</b></div></div>
   </div>`;
  el.scrollIntoView({behavior:'smooth',block:'nearest'});
}
async function refresh(){const b=document.getElementById('rbtn');b.disabled=true;b.textContent='computing…';
  await fetch('/dev-productivity/refresh',{method:'POST'});setTimeout(async()=>{await load();b.disabled=false;b.textContent='↻ Recompute';},1500);}
load();
</script></body></html>"""


@app.get("/dev-productivity", response_class=HTMLResponse)
def devprod_page():
    return HTMLResponse(DEVPROD_PAGE.replace('<body><div class="wrap">',
                        '<body><div class="wrap">' + nav("/dev-productivity"), 1))


@app.get("/dev-productivity/data")
def devprod_data():
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "data", "dev_productivity.json")
    try:
        return json.load(open(p))
    except Exception:
        if dev_productivity:
            try:
                return dev_productivity.compute()
            except Exception as e:
                return {"developers": [], "team": {}, "error": str(e)}
        return {"developers": [], "team": {}}


_devprod_building = {"on": False}


@app.post("/dev-productivity/refresh")
def devprod_refresh():
    if dev_productivity is None or _devprod_building["on"]:
        return {"building": _devprod_building["on"]}

    def _run():
        _devprod_building["on"] = True
        try:
            dev_productivity.compute()
        except Exception as e:
            print(f"[dev_productivity] {e}")
        finally:
            _devprod_building["on"] = False
    threading.Thread(target=_run, daemon=True).start()
    return {"building": True}


SPRINTS_PAGE = r"""<!doctype html><html><head><meta charset="utf-8">
<title>PKA — Sprint Metrics</title><meta name="viewport" content="width=device-width,initial-scale=1">
<style>
:root{--bg:#0d1117;--panel:#161b22;--bd:#30363d;--tx:#e6edf3;--mut:#8b949e;--acc:#2f81f7;--ac2:#3fb950;--red:#f85149;--amb:#d29922}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--tx);font:14px/1.5 -apple-system,Segoe UI,Roboto,sans-serif}
.wrap{max-width:1140px;margin:0 auto;padding:16px}
h1{font-size:20px;margin:4px 0}.sub{color:var(--mut);font-size:13px;margin-bottom:12px}
.note{color:var(--amb);font-size:12px;margin-bottom:12px}
.card{background:var(--panel);border:1px solid var(--bd);border-radius:10px;padding:13px 15px;margin-bottom:14px}
.kpis{display:flex;gap:10px;flex-wrap:wrap}
.kpi{background:#0d1117;border:1px solid var(--bd);border-radius:9px;padding:9px 13px;min-width:96px}
.kpi .n{font-size:20px;font-weight:700}.kpi .l{color:var(--mut);font-size:11px;text-transform:uppercase;letter-spacing:.4px}
.lbl{font-size:11px;text-transform:uppercase;letter-spacing:.4px;color:var(--mut);margin:6px 0 5px}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{padding:7px 8px;text-align:right;border-bottom:1px solid #21262d;white-space:nowrap}
th:first-child,td:first-child{text-align:left}
th{color:var(--mut);font-weight:600}
tr.sp{cursor:pointer}tr.sp:hover{background:#1c2128}tr.cur{background:#13251a}
button{cursor:pointer;background:var(--panel);border:1px solid var(--bd);color:var(--tx);border-radius:7px;padding:6px 10px;font-size:13px}
button:hover{border-color:var(--acc)}
.bars{display:flex;align-items:flex-end;gap:6px;height:120px;padding-top:6px}
.vb{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:flex-end;gap:3px}
.vb .bar{width:70%;background:#2f81f7;border-radius:3px 3px 0 0;min-height:2px}
.vb.cur .bar{background:#3fb950}
.vb .cap{font-size:10px;color:var(--mut);white-space:nowrap}
.drill{display:none;margin-top:12px;border-top:1px solid var(--bd);padding-top:12px}
.prog{height:10px;background:#21262d;border-radius:6px;overflow:hidden;margin:4px 0}
.prog>span{display:block;height:100%;background:#3fb950}
.dgrid{display:flex;gap:18px;flex-wrap:wrap}.dcol{min-width:220px}
.mrow{display:flex;justify-content:space-between;border-bottom:1px solid #21262d;padding:3px 0}
</style></head>
<body><div class="wrap">
<h1>🏃 Sprint Metrics <span class="mut" id="gen" style="font-size:12px;color:#8b949e"></span></h1>
<div class="sub">Velocity, burn-up, scope churn and carryover across sprints, with the current sprint's progress.</div>
<div class="note" id="method"></div>
<div class="card" id="current"></div>
<div class="card"><div class="lbl">Velocity trend (story points completed per sprint)</div><div class="bars" id="vtrend"></div></div>
<div class="card">
  <div style="display:flex;justify-content:space-between;align-items:center"><div class="lbl">All sprints</div>
  <button onclick="refresh()" id="rbtn">↻ Recompute</button></div>
  <div style="overflow-x:auto"><table id="tbl"></table></div>
  <div class="drill" id="drill"></div>
</div>
</div>
<script>
let DATA={sprints:[],velocity_trend:[]};
function esc(s){return (''+(s==null?'':s)).replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));}
async function load(){const r=await fetch('/sprints/data');DATA=await r.json();
  document.getElementById('gen').textContent=DATA.generated_at?('· updated '+DATA.generated_at):'';
  document.getElementById('method').textContent='Sprint basis: '+(DATA.method||'');
  cur();vtrend();table();}
function burnup(burn,w,h){if(!burn||!burn.length)return '';const max=Math.max(1,...burn.map(b=>b.done));
  const n=burn.length;const pts=burn.map((b,i)=>`${(i/(n-1||1)*w).toFixed(1)},${(h-(b.done/max)*h*0.9-2).toFixed(1)}`).join(' ');
  return `<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}"><polyline fill="none" stroke="#3fb950" stroke-width="2" points="${pts}"/></svg>`;}
function cur(){const c=DATA.current;if(!c){document.getElementById('current').innerHTML='';return;}
  const pace=c.pace_vs_avg!=null?(c.pace_vs_avg*100).toFixed(0)+'% of avg':'–';
  const prog=c.days_total?Math.min(100,Math.round(c.days_elapsed/c.days_total*100)):0;
  document.getElementById('current').innerHTML=`<div class="lbl">Current sprint — ${esc(c.name)}</div>
   <div class="kpis"><div class="kpi"><div class="n">${c.completed_points}</div><div class="l">Pts done</div></div>
   <div class="kpi"><div class="n">${c.completed_count}</div><div class="l">Tickets done</div></div>
   <div class="kpi"><div class="n">${c.carry_in}</div><div class="l">Carried in</div></div>
   <div class="kpi"><div class="n">${c.added_count}</div><div class="l">Added scope</div></div>
   <div class="kpi"><div class="n">${c.bug_injection}</div><div class="l">Bugs created</div></div>
   <div class="kpi"><div class="n">${c.blocked_now}</div><div class="l">Blocked now</div></div>
   <div class="kpi"><div class="n">${pace}</div><div class="l">Pace vs avg(${DATA.avg_velocity})</div></div></div>
   <div class="lbl" style="margin-top:10px">Time elapsed: ${c.days_elapsed}/${c.days_total} days (${prog}%)</div>
   <div class="prog"><span style="width:${prog}%"></span></div>
   <div class="lbl">Burn-up</div>${burnup(c.burnup,1060,90)}`;}
function vtrend(){const v=DATA.velocity_trend||[];const max=Math.max(1,...v.map(s=>s.velocity));
  document.getElementById('vtrend').innerHTML=v.map(s=>{const cur=DATA.current&&s.name===DATA.current.name;
   return `<div class="vb ${cur?'cur':''}"><span style="font-size:10px">${s.velocity}</span>
    <div class="bar" style="height:${(s.velocity/max*96).toFixed(0)}px"></div>
    <span class="cap">${esc(s.name.split(' · ')[0])}</span></div>`;}).join('');}
function table(){let h='<tr><th>Sprint</th><th>Velocity</th><th>Done</th><th>Added</th><th>Carry-in</th>'
   +'<th>Bugs+</th></tr>';
  DATA.sprints.slice().reverse().forEach((s,i)=>{const real=DATA.sprints.length-1-i;
    h+=`<tr class="sp ${s.is_current?'cur':''}" onclick="drill(${real})"><td>${esc(s.name)}</td>
     <td>${s.velocity}</td><td>${s.completed_count}</td><td>${s.added_count}</td>
     <td>${s.carry_in}</td><td>${s.bug_injection}</td></tr>`;});
  document.getElementById('tbl').innerHTML=h;}
function drill(i){const s=DATA.sprints[i];if(!s)return;const el=document.getElementById('drill');
  const tm=Object.entries(s.by_type||{}).sort((a,b)=>b[1]-a[1]).map(t=>`<div class="mrow"><span>${esc(t[0])}</span><b>${t[1]}</b></div>`).join('');
  const cb=Object.entries(s.contributors||{}).map(t=>`<div class="mrow"><span>${esc(t[0])}</span><b>${t[1]}</b></div>`).join('');
  el.style.display='block';
  el.innerHTML=`<h3 style="margin:0 0 6px">${esc(s.name)} <span style="color:#8b949e;font-size:12px;font-weight:400">${s.start} → ${s.end}</span></h3>
   <div class="dgrid"><div class="dcol"><div class="lbl">Burn-up</div>${burnup(s.burnup,300,80)}
     <div class="mrow"><span>Velocity</span><b>${s.velocity} pts</b></div>
     <div class="mrow"><span>Completed</span><b>${s.completed_count}</b></div>
     <div class="mrow"><span>Added scope</span><b>${s.added_count} (${s.added_points} pts)</b></div>
     <div class="mrow"><span>Carried in</span><b>${s.carry_in} (${s.carry_in_points} pts)</b></div>
     <div class="mrow"><span>Bugs created</span><b>${s.bug_injection}</b></div></div>
   <div class="dcol"><div class="lbl">Completed by type</div>${tm||'<span class="mut">—</span>'}</div>
   <div class="dcol"><div class="lbl">Top contributors</div>${cb||'<span class="mut">—</span>'}</div></div>`;
  el.scrollIntoView({behavior:'smooth',block:'nearest'});}
async function refresh(){const b=document.getElementById('rbtn');b.disabled=true;b.textContent='computing…';
  await fetch('/sprints/refresh',{method:'POST'});setTimeout(async()=>{await load();b.disabled=false;b.textContent='↻ Recompute';},1500);}
load();
</script></body></html>"""


@app.get("/sprints", response_class=HTMLResponse)
def sprints_page():
    return HTMLResponse(SPRINTS_PAGE.replace('<body><div class="wrap">',
                        '<body><div class="wrap">' + nav("/sprints"), 1))


@app.get("/sprints/data")
def sprints_data():
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "data", "sprint_metrics.json")
    try:
        return json.load(open(p))
    except Exception:
        if sprint_metrics:
            try:
                return sprint_metrics.compute()
            except Exception as e:
                return {"sprints": [], "error": str(e)}
        return {"sprints": []}


_sprint_building = {"on": False}


@app.post("/sprints/refresh")
def sprints_refresh():
    if sprint_metrics is None or _sprint_building["on"]:
        return {"building": _sprint_building["on"]}

    def _run():
        _sprint_building["on"] = True
        try:
            sprint_metrics.compute()
        except Exception as e:
            print(f"[sprint_metrics] {e}")
        finally:
            _sprint_building["on"] = False
    threading.Thread(target=_run, daemon=True).start()
    return {"building": True}
