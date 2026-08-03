# -*- coding: utf-8 -*-
"""Narrative (prose) sections of the PKA operating manual. Source of truth for
both the /help screen and the offline Word export. Keep in sync with suite.py.

Each section: dict(anchor, title, html). 'html' is rendered as-is in /help and
converted to the Word doc by the exporter. Use simple, portable HTML
(<p>, <ul>/<li>, <table>, <strong>, <code>, <a>)."""

SECTIONS = [
 dict(anchor="use", title="How to use this guide", html="""
<p>This guide is two things at once: an <strong>operating manual</strong> that explains every capability of your PKA system in plain language, and a <strong>structured test suite</strong> you can execute by hand to learn the system and verify that every feature &mdash; down to the smallest one &mdash; actually works.</p>
<p>Work through it top to bottom the first time to build a complete mental model. After that, use it as a reference and as a regression checklist whenever something changes.</p>
<p>This page is the <strong>living source of truth</strong>. The offline Word manual and Excel tracker are generated <em>from this same content</em>, so they never drift &mdash; regenerate them anytime with <code>scripts/export_docs.py</code>. When a feature changes, the people maintaining PKA update <code>src/docs/suite.py</code> and <code>src/docs/narrative.py</code>; this screen then updates on the next reload.</p>
<p><strong>Reading conventions.</strong> Commands are shown as you would type them in Terminal. Paths use <code>~</code> for your home folder. The web app is at <code>http://127.0.0.1:8099</code>. Ports that matter: <strong>8099</strong> Ask app, <strong>11434</strong> local Ollama LLM, <strong>9222</strong> Workspace Chrome, <strong>9223</strong> EM Chrome, <strong>9222</strong> ECS Chrome (disabled).</p>
"""),

 dict(anchor="dashboards2026", title="Navigation, To-Do & analytics dashboards", html="""
<p><strong>Two-bar navigation.</strong> Every screen has a sticky <strong>top bar</strong> (☰ menu, Ask, My Radar, To-Do) and a slide-in <strong>left drawer</strong> (the ☰ hamburger) that groups all destinations into Workspace, Dashboards, Knowledge, and System. Press <code>Esc</code> or click outside to close the drawer.</p>
<p><strong>To-Do hub</strong> (<code>/todos</code>). One unified action list. Add your own to-dos inline (title + priority + due), and promote items from My Radar (the &ldquo;+ To-Do&rdquo; button on any Radar card) or meeting action-items into the list. Origins are never modified &mdash; to-dos only reference them. Backed by <code>data/todos.db</code>.</p>
<p><strong>Developer Productivity</strong> (<code>/dev-productivity</code>). Day-to-day, per-developer tracking across the whole team, modeled on the productivity Excel (Jira tickets) and enriched with git commits and Bitbucket PRs. Team KPI strip + 30-day activity chart, a sortable per-developer table (resolved, story points, commits, PRs, approvals, reviews, carryovers, bug %, avg resolution), and a click-through drill-down per developer. Computed by <code>src/intelligence/dev_productivity.py</code> into <code>data/dev_productivity.json</code>.</p>
<p><strong>Sprint Metrics</strong> (<code>/sprints</code>). Velocity trend, current-sprint progress with burn-up, scope churn, carryover, and bug-injection per sprint, plus per-sprint drill-down (type mix + top contributors). Sprints are currently approximated as 2-week date windows (real Jira sprints are not captured yet) behind a clean provider seam in <code>sprint_provider.py</code>; <code>sprint_metrics.py</code> writes <code>data/sprint_metrics.json</code>.</p>
<p>Both analytics caches refresh automatically every 45 minutes via the <code>com.pka.dashboards</code> agent, or on demand with the &ldquo;Recompute&rdquo; button. All four features are additive &mdash; no existing screen or data was changed. Charts render as inline SVG (no external libraries; 100% local).</p>
"""),

 dict(anchor="what", title="What PKA is", html="""
<p>PKA (Personal Knowledge Assistant) is a private, on-device &ldquo;chief of staff.&rdquo; It continuously and passively captures your work surfaces &mdash; Teams meeting captions, Teams chats (Workspace and EM), Teams channels, and Outlook email &mdash; and combines them with your project systems &mdash; Jira, Confluence, Bitbucket pull requests, and git history. It indexes everything into a local searchable knowledge base, links it into a knowledge graph, and lets you ask natural-language questions answered by a local LLM with citations.</p>
<p>On top of that it runs proactive intelligence: daily briefings, a command center of &ldquo;what needs me&rdquo; panes, and a &ldquo;Needs Your Input&rdquo; queue that only escalates questions it genuinely cannot answer itself. Everything runs as background services that survive reboots and crashes.</p>
"""),

 dict(anchor="arch", title="Architecture at a glance", html="""
<p>PKA is a set of always-on background services plus scheduled jobs, coordinated on your Mac:</p>
<ul>
<li><strong>Capture daemon</strong> (<code>com.pka.daemon</code>) &mdash; the live brain. Reads Teams captions over CDP, runs the Workspace chat watcher, the EM chat sweeper, and the Outlook email sweeper, and manages the meeting lifecycle. Writes a heartbeat every cycle.</li>
<li><strong>Ask web server</strong> (<code>com.pka.ask-server</code>) &mdash; the FastAPI app on port 8099 serving the Ask screen, dashboards, graph views, this Help screen, and the <code>/ask</code> answer stream.</li>
<li><strong>Near-real-time indexer</strong> (<code>com.pka.realtime-index</code>) &mdash; embeds new content ~45s after capture and re-indexes changed source files.</li>
<li><strong>Mac command bridge</strong> (<code>com.pka.mac-bridge</code>) &mdash; a file-queue executor for Mac commands.</li>
<li><strong>Task scheduler</strong> (<code>com.pka.task-scheduler</code>) &mdash; internal scheduling support.</li>
<li><strong>Scheduled jobs</strong> &mdash; 5-min incremental source refresh, 6-hour full reconcile, 2-hourly panes, briefings at 7:30am/6pm, clarifications at 8am/1pm/5pm, 2-min capture-health, 15-sec Chrome watchdog, 12-sec sweeper-minimize.</li>
</ul>
<p>Data lands in <code>~/pka/data</code>: <code>sources.db</code> (messages/email/jira/confluence/captions), <code>rag_index.db</code> (dual vector+keyword index), <code>knowledge_graph.db</code> (entity + container graph), plus JSON stores for Jira, PRs, git, Confluence, panes, briefings, clarifications, and the user model.</p>
"""),

 dict(anchor="ready", title="Before you test: readiness checklist", html="""
<p>Run these four checks first. If they pass, the system is up and the rest of the suite will be meaningful.</p>
<ol>
<li><strong>Services up:</strong> <code>launchctl list | grep com.pka | sort</code> &mdash; the five core labels show numeric PIDs (test A1).</li>
<li><strong>Web app answers:</strong> <code>curl -s -o /dev/null -w '%{http_code}\\n' http://127.0.0.1:8099/</code> returns <code>200</code> (test E1).</li>
<li><strong>Index fresh:</strong> <code>curl -s http://127.0.0.1:8099/index-status</code> shows a recent, large <code>known_chunks</code> (test D5).</li>
<li><strong>Daemon alive &amp; idle:</strong> <code>cat ~/pka/data/daemon_heartbeat.json</code> shows a recent timestamp and <code>state</code> IDLE (test A6).</li>
</ol>
<p><strong>Golden safety rule:</strong> never restart the capture daemon while a meeting is live. Always check the heartbeat (A6) first and proceed only if <code>state</code> is IDLE. The Ask server is always safe to restart.</p>
"""),

 dict(anchor="cheat", title="Operating cheat-sheet", html="""
<table>
<tr><th>Goal</th><th>Command</th></tr>
<tr><td>List PKA services</td><td><code>launchctl list | grep com.pka | sort</code></td></tr>
<tr><td>Restart the Ask server (safe)</td><td><code>launchctl kickstart -k gui/$(id -u)/com.pka.ask-server</code></td></tr>
<tr><td>Daemon heartbeat</td><td><code>cat ~/pka/data/daemon_heartbeat.json</code></td></tr>
<tr><td>Both-tenant capture status</td><td><code>cd ~/pka/src &amp;&amp; ../.venv/bin/python ../scripts/both_tenant_status.py</code></td></tr>
<tr><td>Full deployment status</td><td><code>cd ~/pka/src &amp;&amp; ../.venv/bin/python ../scripts/system_status.py</code></td></tr>
<tr><td>Whole-dashboard QA sweep</td><td><code>cd ~/pka &amp;&amp; ./.venv/bin/python scripts/qa_screens.py</code></td></tr>
<tr><td>Index freshness</td><td><code>curl -s http://127.0.0.1:8099/index-status</code></td></tr>
<tr><td>Regenerate Word + Excel from this guide</td><td><code>cd ~/pka &amp;&amp; ./.venv/bin/python scripts/export_docs.py</code></td></tr>
</table>
"""),

 dict(anchor="template", title="The test-case template", html="""
<p>Every test below uses the same structure so you always know what to do and how to judge the result:</p>
<ul>
<li><strong>What it does</strong> &mdash; plain-language description of the functionality.</li>
<li><strong>Why it matters</strong> &mdash; the reason it exists / what breaks without it.</li>
<li><strong>Preconditions</strong> &mdash; what must be true before you start.</li>
<li><strong>Test data</strong> &mdash; the specific inputs, files, or endpoints involved.</li>
<li><strong>Steps</strong> &mdash; the exact actions to mimic the functionality.</li>
<li><strong>Acceptance criteria</strong> &mdash; multiple, independently checkable conditions. A test <strong>passes only if every</strong> criterion is met; if any fails, mark it Fail and note which.</li>
</ul>
<p>Record outcomes in the Excel tracker (Pass / Fail / Blocked / Not Run / N/A) with the date and notes.</p>
"""),

 dict(anchor="security", title="Security guardrails (must always hold)", html="""
<ul>
<li><strong>Read-only</strong> against Teams, Outlook, Jira, Bitbucket, Confluence. PKA never posts, sends, approves, or mutates.</li>
<li><strong>Email read-state untouched</strong> &mdash; the Outlook sweeper never clicks, so it never marks mail read.</li>
<li><strong>100% local</strong> &mdash; all data under <code>~/pka</code>; nothing written to OneDrive; answers generated by local Ollama.</li>
<li><strong>Credentials runtime-only</strong> &mdash; tokens are read from local config at runtime and never stored in the knowledge base, logs, or memory. (Action item: rotate the previously-leaked Atlassian token.)</li>
<li><strong>Never restart the daemon mid-call</strong> &mdash; only when the heartbeat state is IDLE.</li>
<li><strong>Personal Chrome profile is off-limits</strong> &mdash; PKA only ever drives the two work debug instances.</li>
</ul>
"""),

 dict(anchor="glossary", title="Mini glossary", html="""
<ul>
<li><strong>CDP</strong> &mdash; Chrome DevTools Protocol; how PKA reads Teams/Outlook tabs without an extension.</li>
<li><strong>Caption-driven lifecycle</strong> &mdash; a meeting session starts on the first live caption and ends after a silence window.</li>
<li><strong>Hybrid retrieval</strong> &mdash; combining semantic (vector) and keyword (BM25) search, fused with RRF.</li>
<li><strong>Reranker</strong> &mdash; a lightweight re-scoring pass that pushes the most relevant chunk to the top.</li>
<li><strong>Link traversal</strong> &mdash; resolving entity mentions (CSW-#, PR #, Confluence id) to their full records at query time.</li>
<li><strong>Container node</strong> &mdash; a conversation (meeting/chat/email) represented as a node in the knowledge graph.</li>
<li><strong>Self-answer gate</strong> &mdash; the check that tries to answer a candidate question from the KB before escalating it to you.</li>
<li><strong>Tenant</strong> &mdash; Workspace or EM; every captured item is tenant-tagged.</li>
</ul>
"""),
]

# launchd agent reference (shared by /help and the exporter)
AGENTS = [
 ("com.pka.daemon", "KeepAlive", "always", "Live capture brain (captions, chat, email, meeting lifecycle)"),
 ("com.pka.ask-server", "KeepAlive", "always", "FastAPI web app on :8099 (Ask + dashboards + graph + help)"),
 ("com.pka.realtime-index", "KeepAlive", "always", "Near-real-time embedder (~45s hot, mtime cold)"),
 ("com.pka.mac-bridge", "KeepAlive", "always", "File-queue Mac command executor"),
 ("com.pka.task-scheduler", "KeepAlive", "always", "Internal scheduling support"),
 ("com.pka.refresh-incremental", "Timer", "every 5 min", "Incremental Jira/PR/git/Confluence + graph rebuild"),
 ("com.pka.source-refresh", "Timer", "every 6 h", "Full source reconcile + deep history"),
 ("com.pka.panes", "Timer", "every 2 h", "Rebuild Command Center panes"),
 ("com.pka.briefing", "Calendar", "7:30am, 6pm", "Morning + EOD briefings"),
 ("com.pka.clarify", "Calendar", "8am, 1pm, 5pm", "Clarifications scan + self-answer gate"),
 ("com.pka.capture-health", "Timer", "every 2 min", "Capture-surface health + recovery"),
 ("com.pka.chrome-watchdog", "Timer", "every 15 s", "Keeps Chrome debug instances alive"),
 ("com.pka.sweeper-minimize", "Timer", "every 12 s", "Keeps sweeper windows backgrounded"),
]
