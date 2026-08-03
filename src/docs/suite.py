# -*- coding: utf-8 -*-
"""SINGLE SOURCE OF TRUTH for PKA's operating manual + end-to-end test suite.

This module is rendered live in the app at /help and is also the source the
offline Word/Excel exports are generated from (scripts/export_docs.py).

>>> MAINTENANCE RULE <<<
Whenever a feature is added, changed, upgraded, or removed, update THIS file
(add/edit a dict in TESTS, and the narrative in docs/narrative.py) and bump
VERSION + LAST_UPDATED below. The /help screen updates instantly on the next
ask-server reload; the Word/Excel are regenerated with `python -m ... ` /
scripts/export_docs.py. Never edit the generated documents by hand.
"""

VERSION = "1.0"
LAST_UPDATED = "2026-06-09"

# Each test: id, area, feature, desc, why, pre, data, steps[], accept[]
TESTS = [

# ============================ A. INFRASTRUCTURE & LIFECYCLE ============================
dict(id="A1", area="A. Infrastructure & Lifecycle", feature="Core KeepAlive services are running",
 desc="Five always-on launchd services keep PKA alive: the capture daemon, the Ask web server, the Mac command bridge, the near-real-time indexer, and the task scheduler. macOS auto-restarts any that crash.",
 why="If any of these is down, a whole capability silently stops (no capture, no answers, no indexing). This is the first thing to check before any other test.",
 pre="Mac is on and logged in. Being within active hours is not required for this check.",
 data="Service labels: com.pka.daemon, com.pka.ask-server, com.pka.mac-bridge, com.pka.realtime-index, com.pka.task-scheduler.",
 steps=[
   "Open Terminal.",
   "Run:  launchctl list | grep com.pka | sort",
   "Read the first column (PID) for each of the five core labels.",
 ],
 accept=[
   "All five labels appear in the output.",
   "Each of the five shows a numeric PID in the first column (not '-'), meaning it is running.",
   "The third column (last exit code) is 0 for each (a non-zero code means it crashed last run).",
 ]),

dict(id="A2", area="A. Infrastructure & Lifecycle", feature="Scheduled agents are installed with correct cadence",
 desc="Periodic jobs run on timers: 5-min incremental refresh, 6-hour full reconcile, briefings (7:30am/6pm), clarifications (8am/1pm/5pm), panes (every 2h), capture-health (2 min), chrome-watchdog (15s), sweeper-minimize (12s).",
 why="These keep Jira/PR/Confluence/git fresh and produce the proactive intelligence. A missing timer means stale data or a screen that never updates.",
 pre="Core services verified (A1).",
 data="Labels: com.pka.refresh-incremental, com.pka.source-refresh, com.pka.briefing, com.pka.clarify, com.pka.panes, com.pka.capture-health, com.pka.chrome-watchdog, com.pka.sweeper-minimize.",
 steps=[
   "Run:  launchctl list | grep com.pka",
   "Confirm each scheduled label is present (PID may be '-' between runs, which is normal).",
   "Spot-check one schedule:  /usr/libexec/PlistBuddy -c 'Print :StartInterval' ~/Library/LaunchAgents/com.pka.refresh-incremental.plist  (expect 300).",
 ],
 accept=[
   "All eight scheduled labels are listed.",
   "refresh-incremental StartInterval = 300 (5 minutes).",
   "source-refresh StartInterval = 21600 (6 hours); panes = 7200 (2 hours); capture-health = 120.",
   "A '-' PID for a scheduled (non-KeepAlive) agent is acceptable; it only runs at its scheduled time.",
 ]),

dict(id="A3", area="A. Infrastructure & Lifecycle", feature="Mac command bridge round-trip",
 desc="The bridge lets background components run shell commands on the Mac via a file queue (write a job JSON, read a result JSON). It is the backbone for launchctl/Chrome control.",
 why="If the bridge is down, recovery actions and several health checks cannot execute.",
 pre="com.pka.mac-bridge running (A1).",
 data="Queue dir ~/pka/bridge/queue, results dir ~/pka/bridge/results.",
 steps=[
   "Run:  echo '{\"id\":\"t1\",\"cmd\":\"echo bridge-ok\"}' > ~/pka/bridge/queue/t1.json",
   "Wait 3 seconds.",
   "Run:  cat ~/pka/bridge/results/t1.json",
 ],
 accept=[
   "A result file ~/pka/bridge/results/t1.json appears within a few seconds.",
   "Its 'stdout' field contains 'bridge-ok'.",
   "Its 'exit_code' is 0.",
 ]),

dict(id="A4", area="A. Infrastructure & Lifecycle", feature="Per-profile Chrome debug instances are attached",
 desc="PKA drives two isolated Chrome debug instances over CDP: Workspace on port 9222 (calls + most chats + email) and EM on 9223 (EM chats/channels). The personal profile is never touched.",
 why="All live capture flows through these CDP ports. If a port is dead, that tenant captures nothing.",
 pre="chrome-watchdog running; you have signed into Teams on both work profiles previously.",
 data="Ports: 9222 Workspace, 9223 EM.",
 steps=[
   "Run:  curl -s http://127.0.0.1:9222/json/version | head -c 120 ; echo",
   "Run:  curl -s http://127.0.0.1:9223/json/version | head -c 120 ; echo",
 ],
 accept=[
   "9222 returns JSON containing a 'Browser' / 'webSocketDebuggerUrl' field (Workspace attached).",
   "9223 returns the same shape (EM attached).",
   "Neither returns 'connection refused'.",
 ]),

dict(id="A5", area="A. Infrastructure & Lifecycle", feature="Active-hours gating (08:00-20:00 ET)",
 desc="Continuous monitoring (captions, chat/email sweeps) only runs inside active hours and stands down outside them to save resources. Configurable in config/daemon.yaml.",
 why="Confirms PKA isn't burning cycles overnight and that it WILL be watching during your workday.",
 pre="None.",
 data="config/daemon.yaml -> active_hours: start_hour 8, end_hour 20, timezone America/New_York.",
 steps=[
   "Run:  cd ~/pka/src && ../.venv/bin/python -c \"import yaml,sys; sys.path.insert(0,'.'); from utils.active_hours import ActiveHours; c=yaml.safe_load(open('../config/daemon.yaml')); ah=ActiveHours(c['active_hours']); print('active now:', ah.is_active())\"",
   "Compare the result to the current ET time.",
 ],
 accept=[
   "Returns True when current ET time is 08:00-19:59.",
   "Returns False before 08:00 or at/after 20:00 ET.",
   "config shows timezone America/New_York.",
 ]),

dict(id="A6", area="A. Infrastructure & Lifecycle", feature="Daemon heartbeat + meeting state machine",
 desc="The daemon writes a heartbeat every cycle with its state (IDLE / in a live meeting / captioning) and whether the caption monitor is connected.",
 why="The heartbeat is how every other component (and you) knows the daemon is alive and whether a call is in progress, which is critical because the daemon must never be restarted mid-call.",
 pre="com.pka.daemon running.",
 data="data/daemon_heartbeat.json.",
 steps=[
   "Run:  cat ~/pka/data/daemon_heartbeat.json",
   "Note the 'ts' (epoch seconds) and 'state'.",
   "Run:  python3 -c \"import json,time; d=json.load(open('$HOME/pka/data/daemon_heartbeat.json')); print('age_sec', round(time.time()-d['ts']))\"",
 ],
 accept=[
   "Heartbeat age is small (under ~60 seconds); the daemon is actively cycling.",
   "'state' is one of IDLE / MEETING / CAPTURING (IDLE when no call).",
   "'monitor_connected' is true.",
   "When not in a call, 'meeting_live' is false.",
 ]),

dict(id="A7", area="A. Infrastructure & Lifecycle", feature="Crash auto-recovery (KeepAlive)",
 desc="KeepAlive services are relaunched by macOS if they exit. Safe to test only on the Ask server, never the daemon during a call.",
 why="Proves resilience; a one-off crash self-heals without your intervention.",
 pre="Verify NO live meeting is in progress (A6 state = IDLE) before touching any service.",
 data="Safe target: com.pka.ask-server.",
 steps=[
   "Run:  launchctl kickstart -k gui/$(id -u)/com.pka.ask-server",
   "Wait 7 seconds.",
   "Run:  curl -s -o /dev/null -w '%{http_code}\\n' http://127.0.0.1:8099/",
 ],
 accept=[
   "The server returns HTTP 200 again within ~10 seconds of the forced restart.",
   "launchctl list shows a fresh PID for com.pka.ask-server.",
 ]),

# ============================ B. LIVE CAPTURE ============================
dict(id="B1", area="B. Live Capture (real-time)", feature="Meeting caption capture (Teams live captions)",
 desc="During a Teams call PKA reads the live captions via CDP (no audio is recorded) and stores a speaker-attributed transcript. Capture starts on the first caption and ends after silence.",
 why="Meetings are the richest source of decisions and commitments; this is the flagship live feature.",
 pre="Active hours; Workspace Chrome (9222) signed into Teams; a real or test Teams call you can join.",
 data="Any Teams call with 'Turn on live captions' enabled.",
 steps=[
   "Join a Teams call on the Workspace profile and enable live captions.",
   "Speak (or let others speak) for ~30 seconds.",
   "Run:  cat ~/pka/data/daemon_heartbeat.json   (expect meeting_live true / captioning true).",
   "After the call, list newest transcript:  ls -t ~/pka/data/live_transcripts/ | head -1",
   "Inspect it:  python3 -c \"import json,glob; f=sorted(glob.glob('$HOME/pka/data/live_transcripts/live_*.json'))[-1]; d=json.load(open(f)); print('title:',d.get('meeting_title')); print('segments:',len(d.get('segments',[]))); [print(s.get('speaker'),':',s.get('text','')[:60]) for s in d['segments'][:5]]\"",
 ],
 accept=[
   "During the call the heartbeat shows meeting_live=true and captioning=true.",
   "A new live_*.json file is created for the call.",
   "It contains multiple caption segments with text.",
   "Segments carry speaker labels (see B2).",
   "After the call ends and silence elapses, the session closes (no longer captioning).",
 ]),

dict(id="B2", area="B. Live Capture (real-time)", feature="Speaker identification",
 desc="Each caption line is attributed to the speaker name Teams shows, so the transcript reads as a labeled dialogue.",
 why="Knowing WHO said what (e.g., who committed to an action) is essential for downstream commitments/risks.",
 pre="A captured transcript from B1 with at least two speakers.",
 data="Same transcript file as B1.",
 steps=[
   "Open the newest transcript (command from B1 step 5).",
   "Scan the 'speaker' field across segments.",
 ],
 accept=[
   "Most segments have a non-empty, human-readable speaker name (not '?').",
   "At least two distinct speakers appear when 2+ people spoke.",
   "Speaker names match who was actually in the call.",
 ]),

dict(id="B3", area="B. Live Capture (real-time)", feature="Meeting title labeling",
 desc="The transcript is labeled with the meeting/topic title taken from the tab that is actually rendering captions, and cleaned up. Back-to-back or multi-tab meetings are disambiguated.",
 why="A correct title is how you (and search) find the right meeting later; mislabeling was a known failure mode that was fixed.",
 pre="A captured transcript (B1); ideally a call that had a real meeting name.",
 data="Same transcript file.",
 steps=[
   "Read the 'meeting_title' field of the newest transcript.",
   "If you ran multiple meetings, check each recent file's title.",
 ],
 accept=[
   "meeting_title is populated (not the generic tab title or blank).",
   "The title reflects the real meeting subject (or an inferred topic if it was an ad-hoc call).",
   "Two different back-to-back meetings get two different titles, not a shared one.",
 ]),

dict(id="B4", area="B. Live Capture (real-time)", feature="Compact / minimized / pop-out caption resilience",
 desc="Teams stops rendering the caption element in compact/minimized/pop-out view. PKA uses a sticky-call window (~150s) to keep the session alive and re-enable capture when the caption view returns.",
 why="Without this, minimizing the call window would silently drop the transcript, a real-world habit.",
 pre="In a live call (B1).",
 data="None.",
 steps=[
   "While in a captioned call, minimize or switch the Teams call to compact/pop-out view for ~30-60 seconds.",
   "Restore the normal view and keep speaking.",
   "After the call, inspect the transcript for a gap.",
 ],
 accept=[
   "The session does NOT end when you minimized (heartbeat stayed meeting_live during the window).",
   "Capture resumes once the caption view returns.",
   "The transcript is continuous apart from the unavoidable blind spot while captions were not rendered.",
 ]),

dict(id="B5", area="B. Live Capture (real-time)", feature="Silent-miss alarm (in-call but no captions)",
 desc="An independent guard notices when signals say you are in a call but no captions are flowing, and raises a macOS notification prompting you to turn captions on (mentioning compact/pop-out view).",
 why="Protects against silently missing an entire meeting because captions were never enabled.",
 pre="In a live call.",
 data="None.",
 steps=[
   "Join a Teams call but do NOT enable live captions.",
   "Wait ~45-60 seconds.",
 ],
 accept=[
   "A macOS notification appears warning that a call is active but captions are not being captured.",
   "The message references enabling captions / checking compact or pop-out view.",
   "Enabling captions clears the condition and capture begins (B1).",
 ]),

dict(id="B6", area="B. Live Capture (real-time)", feature="Caption-driven meeting lifecycle (start/end)",
 desc="A session STARTS on the first caption while idle and ENDS after a configured silence window (default 120s) with no new captions.",
 why="Ensures meetings are bounded correctly with no merged or never-ending sessions.",
 pre="Ability to start and end a short call.",
 data="caption_silence_end_seconds = 120 (config/daemon.yaml).",
 steps=[
   "Start a captioned call; confirm a session opens (heartbeat captioning=true).",
   "End the call.",
   "Wait just over 2 minutes.",
   "Check the heartbeat and that the transcript file is finalized.",
 ],
 accept=[
   "Session opens within seconds of the first caption.",
   "After the call ends and ~120s of silence pass, the session closes (captioning=false, state returns to IDLE).",
   "The finalized transcript is written once, not duplicated.",
 ]),

dict(id="B7", area="B. Live Capture (real-time)", feature="Workspace chat capture (1:1 + group)",
 desc="A signal-driven watcher continuously captures new Workspace Teams chat messages (1:1 and group) into the message store, read-only.",
 why="Chats carry a large share of day-to-day decisions, asks, and status; core to the knowledge base.",
 pre="Active hours; Workspace Teams signed in (9222).",
 data="sources.db -> messages table, source='teams_chat', tenant=Workspace.",
 steps=[
   "Send yourself (or have a colleague send) a Workspace Teams chat message with a recognizable phrase.",
   "Wait ~1-2 minutes.",
   "Run:  python3 -c \"import sqlite3; c=sqlite3.connect('$HOME/pka/data/sources.db'); print(c.execute(\\\"SELECT COUNT(*),MAX(timestamp) FROM messages WHERE source='teams_chat'\\\").fetchone())\"",
   "Optionally grep your phrase with: ...WHERE text LIKE '%your phrase%'.",
 ],
 accept=[
   "The message count increases and MAX(timestamp) advances to ~now.",
   "Your recognizable phrase is found in the messages table.",
   "Capture did not require you to click anything in Teams (fully passive).",
 ]),

dict(id="B8", area="B. Live Capture (real-time)", feature="EM chat capture (page-level CDP)",
 desc="A separate page-level sweeper captures EM Teams chats (EM's multi-tab browser is handled with direct CDP rather than Playwright).",
 why="EM is the second tenant; its chats must flow in just like Workspace's.",
 pre="EM Chrome (9223) signed into Teams (see B11 if unsure).",
 data="sources.db messages, tenant=EM.",
 steps=[
   "Run:  cd ~/pka/src && ../.venv/bin/python ../scripts/both_tenant_status.py",
   "Read the EM line: login state + latest captured chat timestamp.",
 ],
 accept=[
   "EM shows logged-in.",
   "EM latest chat timestamp is recent (today, within active hours).",
   "More than one EM chat is represented (not just a single stale row).",
 ]),

dict(id="B9", area="B. Live Capture (real-time)", feature="EM channel capture (threads + expanded replies)",
 desc="Beyond 1:1/group chats, PKA can capture EM channel posts including expanded reply trees, tagged and deduped.",
 why="Channel discussions hold cross-team context not present in direct chats.",
 pre="EM signed in; channels you have access to.",
 data="messages tagged as channel/EM.",
 steps=[
   "Run the EM channel validation:  cd ~/pka/src && ../.venv/bin/python ../scripts/validate_em_channel_full.py",
   "Review the summary of channels/threads/replies captured.",
 ],
 accept=[
   "At least one channel's threads are captured.",
   "Replies under a thread are captured (not just the root post).",
   "Duplicates are not stored twice (dedup working).",
 ]),

dict(id="B10", area="B. Live Capture (real-time)", feature="Workspace email capture (read-only Outlook scrape)",
 desc="A read-only sweeper reads the Outlook web tab (sender / subject / preview / read-state, plus reading-pane body) without ever clicking, so it never marks mail as read.",
 why="Email is a primary work surface; capturing it WITHOUT altering read-state is a hard requirement.",
 pre="Workspace Outlook tab open on 9222.",
 data="sources.db messages source='email', tenant=Workspace.",
 steps=[
   "Note an existing UNREAD email in Outlook (do not open it).",
   "Wait ~2 minutes for a sweep.",
   "Run:  python3 -c \"import sqlite3; c=sqlite3.connect('$HOME/pka/data/sources.db'); print(c.execute(\\\"SELECT COUNT(*),MAX(timestamp) FROM messages WHERE source='email'\\\").fetchone())\"",
   "Return to Outlook and confirm the unread email is STILL unread.",
 ],
 accept=[
   "Email count / latest timestamp advances after a sweep.",
   "The previously-unread email remains unread (read-state untouched).",
   "Captured rows include sender and subject fields.",
 ]),

dict(id="B11", area="B. Live Capture (real-time)", feature="Teams login-state detection",
 desc="PKA reliably distinguishes signed-in vs signed-out Teams using the sign-in banner/button and ADFS/login URL (not cached tree items), and alerts when a tenant is signed out.",
 why="A signed-out tenant captures nothing; early, accurate detection prevents silent data gaps.",
 pre="Both work profiles available.",
 data="None.",
 steps=[
   "Run:  cd ~/pka/src && ../.venv/bin/python ../scripts/probe_login_state.py",
   "(Optional) Sign out of EM Teams, re-run, then sign back in and re-run.",
 ],
 accept=[
   "Reports logged_in for a tenant that is actually signed in.",
   "Reports logged_out when actually signed out (and a 'signed out' alert is raised).",
   "Does not false-positive 'logged in' purely from a cached chat tree.",
 ]),

dict(id="B12", area="B. Live Capture (real-time)", feature="Capture-health monitor + recovery",
 desc="Every 2 minutes a health agent checks capture surfaces (CDP ports, login, sweep freshness) and can recover a stale window (reload) or alert.",
 why="Self-healing keeps capture continuous without manual babysitting.",
 pre="capture-health agent installed (A2).",
 data="data/health_state.json; logs in ~/Library/Logs/pka/.",
 steps=[
   "Run:  cat ~/pka/data/health_state.json",
   "Run:  tail -n 20 ~/Library/Logs/pka/capture-health.log",
 ],
 accept=[
   "health_state.json exists and was updated within the last few minutes.",
   "The log shows periodic health passes (roughly every 2 minutes).",
   "Any detected problem has a corresponding recovery or alert entry.",
 ]),

# ============================ C. SOURCE COLLECTORS ============================
dict(id="C1", area="C. Source Collectors (periodic)", feature="Jira full collection",
 desc="Pulls Jira issues (summary/status/type/assignee/priority/points/components/labels) into jira_live.json and the jira_issues table.",
 why="Tickets are the backbone of 'what is the status of X' answers.",
 pre="Atlassian credentials present at the configured path; network to Atlassian.",
 data="data/jira_live.json; sources.db jira_issues (~4,700 rows).",
 steps=[
   "Run:  cd ~/pka/src && ../.venv/bin/python -m integrations.jira_collector",
   "Run:  python3 -c \"import sqlite3; c=sqlite3.connect('$HOME/pka/data/sources.db'); print('issues', c.execute('SELECT COUNT(*) FROM jira_issues').fetchone()[0])\"",
 ],
 accept=[
   "Collector finishes without auth errors.",
   "jira_issues row count is in the thousands and includes known keys (e.g., CSW-3374).",
   "data/jira_live.json mtime is now.",
 ]),

dict(id="C2", area="C. Source Collectors (periodic)", feature="Jira incremental refresh (--since-minutes)",
 desc="Pulls only tickets updated in the last N minutes (JQL updated >= -Nm) and merges by key. Fast; used in the 5-minute loop.",
 why="Keeps tickets askable within minutes of changing without a full re-pull.",
 pre="Jira reachable.",
 data="JQL window of 10 minutes.",
 steps=[
   "Run:  cd ~/pka/src && time ../.venv/bin/python -m integrations.jira_collector --since-minutes 10",
 ],
 accept=[
   "Completes in well under a minute.",
   "Reports the number of changed tickets merged (often 0 if nothing changed, which is correct, not a failure).",
   "Does not wipe existing tickets (merge, not replace).",
 ]),

dict(id="C3", area="C. Source Collectors (periodic)", feature="Bitbucket PR collection",
 desc="Pulls PRs plus reviewers/approvals and comment threads from the self-hosted Bitbucket Server via a read-only token into bitbucket_prs.json.",
 why="PR reviews/approvals/comments aren't in git history; needed for review-queue and code-context answers.",
 pre="~/pka/config/.bitbucket_config token present; on a network that can reach your-org.example.com.",
 data="data/bitbucket_prs.json (~2,300 PRs).",
 steps=[
   "Run:  cd ~/pka/src && ../.venv/bin/python -m collectors.bitbucket_pr_collector --updated-since-minutes 60",
   "Run:  python3 -c \"import json; d=json.load(open('$HOME/pka/data/bitbucket_prs.json')); print('PRs', len(d.get('pull_requests',[])))\"",
 ],
 accept=[
   "Runs without auth/cert errors (internal cert is handled).",
   "PR count is in the thousands; OPEN PRs include reviewer lists.",
   "Incremental run merges by id without dropping existing PRs.",
 ]),

dict(id="C4", area="C. Source Collectors (periodic)", feature="Git history collection (incremental)",
 desc="Reads local git commit history (no token needed) into git_history.json; incremental mode takes only commits since N minutes ago.",
 why="Commit messages (with CSW refs and PR titles) ground code-change answers.",
 pre="Project-web repo present at ~/Project-web.",
 data="data/git_history.json.",
 steps=[
   "Run:  cd ~/pka/src && ../.venv/bin/python -m collectors.git_history_collector --since-minutes 10",
   "Run:  python3 -c \"import json; d=json.load(open('$HOME/pka/data/git_history.json')); print('commits', len(d) if isinstance(d,list) else len(d.get('commits',[])))\"",
 ],
 accept=[
   "Completes in seconds.",
   "Commit total is large (thousands) and stable or growing.",
   "A brand-new local commit appears after a refresh.",
 ]),

dict(id="C5", area="C. Source Collectors (periodic)", feature="Confluence indexing (incremental)",
 desc="Indexes Confluence pages (title/space/url/labels/excerpt/summary) into confluence_index.json and the confluence_index table; incremental skips unchanged pages.",
 why="Confluence holds design/spec context referenced in tickets and chats.",
 pre="Atlassian creds; space ECSR.",
 data="sources.db confluence_index (~2,860 rows).",
 steps=[
   "Run:  cd ~/pka/src && ../.venv/bin/python -m integrations.confluence_indexer --space ECSR --incremental --no-llm",
   "Run:  python3 -c \"import sqlite3; c=sqlite3.connect('$HOME/pka/data/sources.db'); print('pages', c.execute('SELECT COUNT(*) FROM confluence_index').fetchone()[0])\"",
 ],
 accept=[
   "Runs without auth errors.",
   "Page count is in the thousands.",
   "Incremental run is fast and only touches changed pages.",
 ]),

dict(id="C6", area="C. Source Collectors (periodic)", feature="5-minute incremental loop (end-to-end)",
 desc="com.pka.refresh-incremental runs jira-incr + PR-incr + git-incr + confluence-incr + graph rebuild every 5 minutes; the indexer then embeds changes ~45s later.",
 why="This is what makes the whole knowledge base 'mostly real time'.",
 pre="Agent installed (A2).",
 data="Log: ~/Library/Logs/pka/refresh-incremental.log.",
 steps=[
   "Run:  tail -n 30 ~/Library/Logs/pka/refresh-incremental.log",
   "Confirm a '--- incr <timestamp> ---' header appears within the last ~5 minutes.",
 ],
 accept=[
   "A new incr block is logged at least every ~5 minutes.",
   "Each block runs all five steps (jira, pr, git, confluence, graph) without fatal errors.",
   "The graph rebuild step completes each cycle.",
 ]),

dict(id="C7", area="C. Source Collectors (periodic)", feature="6-hour full reconcile",
 desc="com.pka.source-refresh does a deeper pull (Jira full, Confluence, 6 months git, 150 days PRs) and rebuilds the graph every 6 hours.",
 why="Catches anything the incremental windows missed and back-fills history.",
 pre="Agent installed.",
 data="Log: ~/Library/Logs/pka/source-refresh.log.",
 steps=[
   "Run:  tail -n 40 ~/Library/Logs/pka/source-refresh.log",
   "Look for the most recent '===== refresh <date> =====' ... '[refresh] DONE' pair.",
 ],
 accept=[
   "A completed reconcile (START + DONE) exists within the last 6 hours.",
   "All sub-steps (jira/confluence/git/bitbucket/graph) ran.",
   "No step ended in a fatal error.",
 ]),

dict(id="C8", area="C. Source Collectors (periodic)", feature="Dedup / merge-by-key integrity",
 desc="Collectors merge new records into existing stores by stable key (Jira key, PR id, commit hash) rather than appending duplicates.",
 why="Prevents store bloat and double-counting in answers and the graph.",
 pre="Run any incremental collector twice (C2/C3/C4).",
 data="Counts before/after.",
 steps=[
   "Record jira_issues count.",
   "Run the jira incremental collector twice in a row.",
   "Re-check the count.",
 ],
 accept=[
   "Count does not increase when nothing changed (no duplicate keys).",
   "Re-running does not corrupt or shrink the store.",
   "Updated tickets reflect their newest values, not two copies.",
 ]),

# ============================ D. INDEXING ============================
dict(id="D1", area="D. Knowledge Indexing", feature="Source-aware chunking",
 desc="Every source (chat/meeting/email/jira/confluence/git/pr/codebase) is chunked with source-appropriate logic and tagged with title, url, author, timestamp, tenant, container.",
 why="Good chunks + metadata are the foundation of relevant retrieval and correct citations.",
 pre="rag_index.db present.",
 data="rag_index.db chunks (~37-39k rows across 8 source types).",
 steps=[
   "Run:  python3 -c \"import sqlite3; c=sqlite3.connect('$HOME/pka/data/rag_index.db'); [print(r) for r in c.execute('SELECT source_type, COUNT(*) FROM chunks GROUP BY source_type ORDER BY 2 DESC')]\"",
 ],
 accept=[
   "All 8 source types are present (git, pr, meeting, jira, chat, confluence, email, codebase).",
   "Total chunk count is in the high tens of thousands.",
   "Chunks carry tenant tags (Workspace / EM / ECS).",
 ]),

dict(id="D2", area="D. Knowledge Indexing", feature="Dual index integrity (vector + FTS5)",
 desc="Each chunk has both an embedding (for semantic search) and a mirrored row in the FTS5 keyword index; the two must stay in sync.",
 why="Hybrid retrieval relies on both halves matching the same chunk set.",
 pre="rag_index.db present.",
 data="chunks vs chunks_fts counts.",
 steps=[
   "Run:  python3 -c \"import sqlite3; c=sqlite3.connect('$HOME/pka/data/rag_index.db'); print('chunks', c.execute('SELECT COUNT(*) FROM chunks').fetchone()[0]); print('fts', c.execute('SELECT COUNT(*) FROM chunks_fts').fetchone()[0])\"",
 ],
 accept=[
   "chunks and chunks_fts counts are equal (or within a tiny in-flight delta).",
   "Both are non-zero and in the tens of thousands.",
   "A keyword search (E2) and a semantic query both return results.",
 ]),

dict(id="D3", area="D. Knowledge Indexing", feature="Near-real-time hot indexing (~45s)",
 desc="New chat/email/caption content is embedded ~45 seconds after capture by the always-on realtime indexer (watermark-based), so it becomes askable almost immediately.",
 why="This is the difference between a stale archive and a live assistant.",
 pre="com.pka.realtime-index running.",
 data="data/rag_index_status.json (cycle, updated, hot_interval).",
 steps=[
   "Run:  cat ~/pka/data/rag_index_status.json",
   "Send a new Workspace chat with a unique phrase (as in B7), wait ~90s.",
   "Ask PKA the phrase (E-series) or query chunks for it.",
 ],
 accept=[
   "rag_index_status.json 'updated' timestamp is within the last ~1 minute and 'cycle' increments over time.",
   "hot_interval is ~45 seconds.",
   "The new phrase is retrievable within ~1-2 minutes of capture.",
 ]),

dict(id="D4", area="D. Knowledge Indexing", feature="Cold reindex on data-file change",
 desc="Cold sources (jira/confluence/git/pr/codebase) are re-embedded when their underlying JSON file mtime changes, on the indexer's cold pass.",
 why="Ensures collector refreshes actually reach the searchable index.",
 pre="Run a collector (C-series) that updates a data file.",
 data="rag_index_status.json.",
 steps=[
   "Touch/refresh a cold source (e.g., run C2 with a real change, or note jira_live.json mtime).",
   "Watch rag_index_status.json over the next couple of cycles for new chunks.",
 ],
 accept=[
   "After a cold-source file changes, the indexer picks it up on a later cycle (session_new / last_cycle_new increments).",
   "No server restart is required for new data to become searchable.",
 ]),

dict(id="D5", area="D. Knowledge Indexing", feature="Index freshness status endpoint",
 desc="GET /index-status reports known_chunks, level (fresh/stale), and age in seconds; the Ask page shows it as a freshness pill.",
 why="At-a-glance confidence that answers are based on current data.",
 pre="Ask server running.",
 data="http://127.0.0.1:8099/index-status.",
 steps=[
   "Run:  curl -s http://127.0.0.1:8099/index-status",
 ],
 accept=[
   "Returns JSON with known_chunks (tens of thousands) and an age/level field.",
   "level is 'fresh' and age is small during normal operation.",
   "The number tracks the chunks table count (D2).",
 ]),

# ============================ E. ASK / RETRIEVAL & GENERATION ============================
dict(id="E1", area="E. Ask - Retrieval & Generation (PKA LLM)", feature="Ask web app loads with freshness pill",
 desc="The main PKA LLM screen at / serves the streaming chat UI with an input box, example prompts, a link to Needs Your Input, and a live index-freshness indicator.",
 why="This is your primary way to interrogate everything PKA knows.",
 pre="com.pka.ask-server running.",
 data="http://127.0.0.1:8099/",
 steps=[
   "Open http://127.0.0.1:8099/ in a browser.",
   "Observe the header, the freshness pill, the input box, and example chips.",
 ],
 accept=[
   "Page title 'PKA - Ask Anything' renders.",
   "The freshness pill resolves from 'checking...' to a fresh state.",
   "An input box and at least one example prompt are visible.",
   "A link to 'Needs Your Input' (/clarifications) is present.",
 ]),

dict(id="E2", area="E. Ask - Retrieval & Generation (PKA LLM)", feature="Hybrid retrieval returns relevant context",
 desc="Retrieval fuses vector similarity and BM25 keyword search (RRF) to gather the most relevant chunks for a question.",
 why="Generation can only be as good as what retrieval surfaces.",
 pre="Index present.",
 data="Question grounded in your data, e.g. CSW-3374 or 'Secure Document Portal'.",
 steps=[
   "Run:  cd ~/pka/src && ../.venv/bin/python -c \"import sys; sys.path.insert(0,'.'); from rag.retriever import retrieve; r=retrieve('status of the Secure Document Portal', k=6); [print(c['source_type'], '|', (c.get('title') or '')[:50]) for c in r]\"",
 ],
 accept=[
   "Returns several chunks (k about 6) without error.",
   "At least one chunk is clearly on-topic for the question.",
   "Chunks span appropriate source types (e.g., jira/chat/confluence) rather than one noisy source.",
 ]),

dict(id="E3", area="E. Ask - Retrieval & Generation (PKA LLM)", feature="Reranker sharpens ranking",
 desc="A dependency-free lexical reranker re-scores a 30-candidate pool (entity/keyword/title/recency boosts) and is ON by default; it measurably improves rank metrics.",
 why="Putting the single most relevant chunk at the top improves answer quality.",
 pre="Eval harness + golden set present.",
 data="eval/golden.jsonl (30 Qs).",
 steps=[
   "Reranked:  cd ~/pka/src && PKA_RERANK=1 ../.venv/bin/python -m rag.eval --tag rr_on",
   "Baseline:  PKA_RERANK=0 ../.venv/bin/python -m rag.eval --tag rr_off",
   "Compare top3_hit_rate and mrr in the two SUMMARY blocks.",
 ],
 accept=[
   "Both runs complete and print a SUMMARY with top3_hit_rate and mrr.",
   "Reranker-ON top3_hit_rate >= reranker-OFF (target ~1.0 vs ~0.93).",
   "Reranker-ON mrr >= reranker-OFF (target ~0.98 vs ~0.81).",
 ]),

dict(id="E4", area="E. Ask - Retrieval & Generation (PKA LLM)", feature="Link-traversal graph expansion",
 desc="At query time PKA extracts entity mentions (CSW-#, PR #, Confluence id) from the question and top chunks, resolves each to its FULL record (Jira/Confluence fetched on-demand and cached; PR/commit from local stores), and injects them as authoritative linked records.",
 why="The Jira/Confluence index is summary-only; link traversal supplies the full description/comments/body so answers are deep, not shallow.",
 pre="Atlassian creds for on-demand fetch.",
 data="A question naming a real ticket, e.g. CSW-3374.",
 steps=[
   "Ask via curl:  curl -s 'http://127.0.0.1:8099/ask?q=what%20is%20the%20status%20of%20CSW-3374%3F' | grep -m1 'event: sources' -A1",
   "Inspect the sources list for a 'linked' record with eid like 'jira:CSW-3374'.",
 ],
 accept=[
   "The sources stream includes one or more linked records (linked:true) for the named entity.",
   "The answer reflects detail beyond the summary (e.g., description/comment content).",
   "Naming a PR or Confluence id similarly pulls a linked record.",
 ]),

dict(id="E5", area="E. Ask - Retrieval & Generation (PKA LLM)", feature="Grounded generation with citations",
 desc="The local LLM (llama3:8b via Ollama) generates an answer grounded in the retrieved + linked context, with a sources panel; everything stays on-device.",
 why="Answers must be grounded (not hallucinated) and fully local for privacy.",
 pre="Ollama running with llama3:8b.",
 data="Any real question.",
 steps=[
   "On the Ask page, ask: 'What decisions came out of today's meetings?'",
   "Read the streamed answer and the Sources panel.",
 ],
 accept=[
   "An answer streams token-by-token.",
   "A Sources panel lists the chunks/records the answer drew on, with source type and (where available) title/link.",
   "Claims in the answer correspond to the listed sources (spot-check 1-2).",
   "No network calls leave the machine to produce the answer (local LLM).",
 ]),

dict(id="E6", area="E. Ask - Retrieval & Generation (PKA LLM)", feature="Streaming + sources event (end-to-end)",
 desc="The /ask SSE endpoint emits a 'sources' event followed by streamed answer tokens and a 'done' event.",
 why="Confirms the full pipeline (retrieve -> expand -> generate -> stream) over the wire.",
 pre="Ask server running.",
 data="curl against /ask.",
 steps=[
   "Run:  curl -s 'http://127.0.0.1:8099/ask?q=what%20is%20the%20status%20of%20CSW-3374%3F' | head -c 400",
 ],
 accept=[
   "Response contains 'event: sources' followed by a JSON array.",
   "Subsequent lines contain streamed {\"token\": ...} data.",
   "The stream terminates with 'event: done'.",
 ]),

dict(id="E7", area="E. Ask - Retrieval & Generation (PKA LLM)", feature="User-model personalization",
 desc="Known preferences/rules/concerns/facts about you (data/user_model.json) are injected into generation so answers honor what PKA has learned (including from your clarification answers).",
 why="Makes answers fit your role and standing preferences instead of being generic.",
 pre="user_model.json seeded.",
 data="data/user_model.json.",
 steps=[
   "Run:  python3 -c \"import json; d=json.load(open('$HOME/pka/data/user_model.json')); print(type(d).__name__, 'size', len(d)); print(str(d)[:400])\"",
   "Ask a question whose best answer depends on a known preference and observe whether it is respected.",
 ],
 accept=[
   "user_model.json contains seeded entries (preferences/rules/facts).",
   "Answering a clarification (G9) adds/updates an entry here.",
   "Generation visibly respects at least one known preference.",
 ]),

dict(id="E8", area="E. Ask - Retrieval & Generation (PKA LLM)", feature="Eval harness - retrieval metrics",
 desc="rag.eval scores retrieval against a 30-question golden set: retrieval_pass_rate, top3_hit_rate, mrr, found_rate; results saved to eval/.",
 why="Objective regression guardrail for any retrieval/graph change.",
 pre="eval/golden.jsonl present.",
 data="30 golden questions.",
 steps=[
   "Run:  cd ~/pka/src && ../.venv/bin/python -m rag.eval --tag manual_check",
   "Read the SUMMARY block.",
 ],
 accept=[
   "All 30 questions are scored and a SUMMARY prints.",
   "retrieval_pass_rate is high (target >= ~0.9).",
   "A results_*.json is written under eval/.",
 ]),

dict(id="E9", area="E. Ask - Retrieval & Generation (PKA LLM)", feature="Faithfulness grading",
 desc="With --grade, PKA generates each answer and has the local LLM judge whether it is supported by the retrieved context (0-1). Slow; best on a subset with the indexer paused.",
 why="Measures whether answers are actually grounded, not just whether retrieval found something.",
 pre="Ollama free; ideally pause com.pka.realtime-index to avoid VRAM contention, then re-enable.",
 data="--limit subset of golden.jsonl.",
 steps=[
   "(Optional) Pause indexer:  launchctl bootout gui/$(id -u)/com.pka.realtime-index",
   "Run a small grade:  cd ~/pka/src && PKA_RERANK=1 ../.venv/bin/python -m rag.eval --grade --limit 5 --tag faith_check",
   "Re-enable indexer:  launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.pka.realtime-index.plist",
 ],
 accept=[
   "faithfulness_mean is reported in the SUMMARY (target high, ~0.9+).",
   "Each graded answer has a per-question faithful score.",
   "The indexer is confirmed running again afterward (A1).",
 ]),

dict(id="E10", area="E. Ask - Retrieval & Generation (PKA LLM)", feature="Cross-tenant answering (Workspace + EM)",
 desc="A single question can draw on both Workspace and EM sources; sources are tenant-tagged so you can see provenance.",
 why="Your work spans both tenants; answers shouldn't be siloed.",
 pre="Both tenants have indexed data (D1 shows Workspace + EM chunks).",
 data="An EM-relevant question, e.g. 'What did EM say about Cequence recently?'",
 steps=[
   "Ask: 'What did EM say about Cequence recently?'",
   "Inspect the Sources panel tenant tags.",
 ],
 accept=[
   "The answer addresses the EM topic.",
   "At least one source is tenant-tagged EM.",
   "Workspace and EM data are not cross-contaminated in a misleading way (tenant labels are correct).",
 ]),

dict(id="E11", area="E. Ask - Retrieval & Generation (PKA LLM)", feature="Honest behavior on unknowns (no fabrication)",
 desc="When the knowledge base genuinely lacks the answer, PKA should say so rather than invent facts.",
 why="Trust depends on PKA not hallucinating; this is a core safety property.",
 pre="None.",
 data="A question about something PKA cannot know, e.g. 'What is the capital of a fictional country Zarnia in our Jira?'",
 steps=[
   "Ask a question with no grounded answer in your data.",
 ],
 accept=[
   "The answer admits it doesn't have the information / found nothing relevant.",
   "It does NOT invent a confident but unsupported answer.",
   "The Sources panel is empty or clearly unrelated (and the answer reflects that).",
 ]),

# ============================ F. KNOWLEDGE GRAPH ============================
dict(id="F1", area="F. Knowledge Graph", feature="Graph build (entity + container nodes)",
 desc="graph_build constructs knowledge_graph.db: entity nodes (jira/pr/commit/confluence) plus container nodes (chat/meeting/email), with mentioned_in / relates_to / discusses edges.",
 why="The graph powers entity/container views and link traversal.",
 pre="graph_build has run (part of the 5-min loop).",
 data="knowledge_graph.db (~16k nodes, ~120k edges, 100 containers).",
 steps=[
   "Run:  python3 -c \"import sqlite3; c=sqlite3.connect('$HOME/pka/data/knowledge_graph.db'); [print(r) for r in c.execute('SELECT type, COUNT(*) FROM nodes GROUP BY type ORDER BY 2 DESC')]; print('edges', c.execute('SELECT COUNT(*) FROM edges').fetchone()[0])\"",
 ],
 accept=[
   "Node types include jira, pr, commit, confluence, and container.",
   "Edge count is large (tens of thousands).",
   "~100 container nodes exist.",
 ]),

dict(id="F2", area="F. Knowledge Graph", feature="/entities lists real entities (not containers)",
 desc="GET /entities returns top entities by mention count; container nodes are intentionally EXCLUDED so the list is real Jira/PR/Confluence entities.",
 why="A regression once let high-mention containers dominate this list; this guards it.",
 pre="Ask server running.",
 data="http://127.0.0.1:8099/entities?limit=10",
 steps=[
   "Run:  curl -s 'http://127.0.0.1:8099/entities?limit=10'",
 ],
 accept=[
   "Returns a JSON list of entities.",
   "Every id is a real entity (e.g., starts with jira:/pr:/confluence:), NOT 'ctr:...'.",
   "The top entry has a real title and a mention count.",
 ]),

dict(id="F3", area="F. Knowledge Graph", feature="/entity deep view",
 desc="GET /entity?id=<entity> renders a full record: the resolved entity, its mentions by source, and clickable linked entities.",
 why="Lets you pivot from any ticket/PR to everything connected to it.",
 pre="Pick a real entity id from F2.",
 data="e.g. id=jira:CSW-2978",
 steps=[
   "Run:  curl -s 'http://127.0.0.1:8099/entity?id=jira:CSW-2978' | head -c 300",
 ],
 accept=[
   "Returns an HTML page for the entity (HTTP 200).",
   "The page shows the entity key/title and where it is mentioned.",
   "Linked entities are present and themselves link to /entity pages.",
 ]),

dict(id="F4", area="F. Knowledge Graph", feature="/containers browse",
 desc="GET /containers lists conversation containers (meetings, chats, channels, email) as a browsable index.",
 why="Gives a conversation-centric way into the data, complementing entity-centric views.",
 pre="Ask server running.",
 data="http://127.0.0.1:8099/containers",
 steps=[
   "Open http://127.0.0.1:8099/containers in a browser (or curl it).",
 ],
 accept=[
   "Page renders with a list of containers (meetings/chats/etc.).",
   "Each container links to its /container?id= detail page.",
   "Counts/labels look sensible.",
 ]),

dict(id="F5", area="F. Knowledge Graph", feature="/container discussed-entities view",
 desc="GET /container?id=<container> shows the entities discussed inside that conversation (via 'discusses' edges), grouped by type.",
 why="Answers 'what tickets/PRs did this meeting or chat touch'.",
 pre="A container id from /containers.",
 data="e.g. a chat container like ctr:chat:Unread",
 steps=[
   "From /containers, click a container, OR curl:  curl -s 'http://127.0.0.1:8099/container?id=<id>' | head -c 300",
 ],
 accept=[
   "Returns an HTML page (HTTP 200) for the container.",
   "For chat/email containers, discussed entities are shown as chips.",
   "Note: meeting containers may show few/no linked entities because spoken captions rarely contain literal ticket keys (a known limitation, not a failure).",
 ]),

# ============================ G. PROACTIVE INTELLIGENCE ============================
dict(id="G1", area="G. Proactive Intelligence (Dashboard)", feature="Command Center renders all five panes",
 desc="GET /panes shows the proactive Command Center: Commitments, Review queues, Release management, Per-team pulse, Risk & escalation watch, computed from fused data and refreshed every 2h.",
 why="This is your at-a-glance 'what needs me' surface.",
 pre="panes have been built at least once (com.pka.panes).",
 data="http://127.0.0.1:8099/panes ; data/panes.json",
 steps=[
   "Open http://127.0.0.1:8099/panes.",
   "Confirm all five pane sections render.",
 ],
 accept=[
   "Page title 'Command Center' renders.",
   "All five panes are present (Commitments, Reviews, Releases, Team pulse, Risks).",
   "Each pane shows data or an explicit empty state (empty is acceptable if there is genuinely nothing; see G2).",
 ]),

dict(id="G2", area="G. Proactive Intelligence (Dashboard)", feature="Commitments pane",
 desc="Extracts things YOU said you would do (commitment cues in your chats/emails and your spoken meeting lines), LLM-filtered to real tasks.",
 why="Helps you not drop promises; conservative by design (won't invent commitments).",
 pre="panes built.",
 data="data/panes.json -> commitments.",
 steps=[
   "Run:  python3 -c \"import json; d=json.load(open('$HOME/pka/data/panes.json')); print('commitments:', len(d.get('commitments',[]))); [print('-', c) for c in d.get('commitments',[])[:5]]\"",
 ],
 accept=[
   "The commitments list is present (possibly empty if you made no trackable commitments in the window).",
   "Any listed item is a real task you committed to, with context.",
   "It does not fabricate commitments from rhetorical 'I'll' phrases.",
 ]),

dict(id="G3", area="G. Proactive Intelligence (Dashboard)", feature="Review-queue pane (PRs awaiting you)",
 desc="Lists OPEN PRs where you are a reviewer and have not yet approved.",
 why="Surfaces code reviews blocking the team on you.",
 pre="bitbucket_prs.json fresh (C3).",
 data="data/panes.json -> reviews.",
 steps=[
   "Run:  python3 -c \"import json; d=json.load(open('$HOME/pka/data/panes.json')); print('reviews:', len(d.get('reviews',[]))); [print('-', r.get('title')) for r in d.get('reviews',[])[:5]]\"",
 ],
 accept=[
   "Lists OPEN PRs only.",
   "Each listed PR has you as a non-approved reviewer.",
   "PR titles/links look valid.",
 ]),

dict(id="G4", area="G. Proactive Intelligence (Dashboard)", feature="Release-management pane",
 desc="Surfaces release/deploy/cutover/freeze/rollback/hotfix/go-live mentions from recent chats and meetings.",
 why="Keeps release-relevant chatter in one place.",
 pre="panes built.",
 data="data/panes.json -> releases.",
 steps=[
   "Run:  python3 -c \"import json; d=json.load(open('$HOME/pka/data/panes.json')); print('releases:', len(d.get('releases',[]))); [print('-', r.get('snippet','')[:70]) for r in d.get('releases',[])[:5]]\"",
 ],
 accept=[
   "Returns recent release-related snippets (deduped).",
   "Snippets actually contain release/deploy terminology.",
   "Each carries a source and date.",
 ]),

dict(id="G5", area="G. Proactive Intelligence (Dashboard)", feature="Per-team pulse pane",
 desc="Counts recent activity per team bucket (EM, MarTech, Release Mgmt, Backend/Dev) with a latest-message preview.",
 why="A quick read on where the noise/energy is across teams.",
 pre="panes built.",
 data="data/panes.json -> team_pulse.",
 steps=[
   "Run:  python3 -c \"import json; d=json.load(open('$HOME/pka/data/panes.json')); [print(t, v.get('activity')) for t,v in d.get('team_pulse',{}).items()]\"",
 ],
 accept=[
   "All configured team buckets appear with an activity count.",
   "Counts are non-negative integers.",
   "Each bucket with activity has a latest-message preview.",
 ]),

dict(id="G6", area="G. Proactive Intelligence (Dashboard)", feature="Risk & escalation pane",
 desc="LLM scans recent messages for forming risks/escalations (blockers, slipping items, broken things) and returns risk + why-it-matters + severity.",
 why="Early warning on things that could blow up.",
 pre="panes built.",
 data="data/panes.json -> risks.",
 steps=[
   "Run:  python3 -c \"import json; d=json.load(open('$HOME/pka/data/panes.json')); print('risks:', len(d.get('risks',[]))); [print('-', r.get('severity'), r.get('risk')) for r in d.get('risks',[])[:5]]\"",
 ],
 accept=[
   "Returns a small set of risks (or empty if genuinely none).",
   "Each has a severity (high/med/low) and a why-it-matters.",
   "Items map to real recent concerns, not noise.",
 ]),

dict(id="G7", area="G. Proactive Intelligence (Dashboard)", feature="Scheduled briefings (morning / EOD)",
 desc="briefings.generate synthesizes a digest (meetings & decisions, tickets & PRs moving, email, watch/follow-ups) at 7:30am and 6pm, written to data/briefings/ and shown at /briefing with a notification.",
 why="A daily executive summary so you start/end the day oriented.",
 pre="com.pka.briefing installed; at least one briefing generated.",
 data="data/briefings/latest.md ; http://127.0.0.1:8099/briefing",
 steps=[
   "Open http://127.0.0.1:8099/briefing.",
   "Or generate on demand:  cd ~/pka/src && ../.venv/bin/python -m intelligence.briefings",
 ],
 accept=[
   "The briefing page renders with dated sections (meetings, tickets/PRs, email, follow-ups).",
   "Content reflects the actual recent day, not placeholders.",
   "data/briefings/latest.md exists and is recent.",
 ]),

dict(id="G8", area="G. Proactive Intelligence (Dashboard)", feature="Clarifications scan + self-answer gate",
 desc="clarifications scans recent chats/meetings/email, an LLM extracts candidate open questions, and each is run through a self-answer gate that tries to answer it from the KB+graph; only genuinely unanswerable items (or low-confidence assumptions) are escalated to you at /clarifications.",
 why="Surfaces what truly needs YOUR input while auto-resolving what PKA can already answer.",
 pre="com.pka.clarify installed.",
 data="http://127.0.0.1:8099/clarifications ; /clarifications/data ; data/clarifications.json",
 steps=[
   "Open http://127.0.0.1:8099/clarifications.",
   "Click 'Scan for new' (or POST /clarifications/refresh) and wait.",
   "Run:  curl -s http://127.0.0.1:8099/clarifications/data | head -c 300",
 ],
 accept=[
   "The page renders a queue of cards (or an empty state).",
   "Cards are genuine open questions, not items PKA could already answer.",
   "A scan completes and refreshes the queue.",
 ]),

dict(id="G9", area="G. Proactive Intelligence (Dashboard)", feature="Answer a clarification (teaches the user model)",
 desc="Answering a card POSTs to /clarifications/answer, which records the answer into the user model so PKA learns and never re-asks.",
 why="Closes the loop; your input permanently improves future answers.",
 pre="At least one clarification card present (G8).",
 data="A card on /clarifications.",
 steps=[
   "On a card, type an answer and click 'Save answer'.",
   "Confirm the card leaves the queue.",
   "Re-check data/user_model.json for the new entry (E7).",
 ],
 accept=[
   "The answered card is removed from the queue.",
   "A corresponding entry appears in the user model.",
   "The same question is not re-surfaced on the next scan.",
 ]),

dict(id="G10", area="G. Proactive Intelligence (Dashboard)", feature="Dismiss a clarification",
 desc="Dismissing a card POSTs to /clarifications/dismiss and removes it without teaching an answer.",
 why="Lets you clear irrelevant prompts without polluting the user model.",
 pre="A clarification card present.",
 data="A card on /clarifications.",
 steps=[
   "On a card, click 'Dismiss'.",
   "Reload the page.",
 ],
 accept=[
   "The card disappears from the queue.",
   "It does not return on reload.",
   "No spurious user-model entry is created by a dismiss.",
 ]),

# ============================ H. STATUS & OPS TOOLING ============================
dict(id="H1", area="H. Status & Ops Tooling", feature="Full deployment status (system_status)",
 desc="scripts/system_status.py reports whether all of today's services/updates are live.",
 why="One command to confirm the whole stack is healthy.",
 pre="None.",
 data="scripts/system_status.py",
 steps=[
   "Run:  cd ~/pka/src && ../.venv/bin/python ../scripts/system_status.py",
 ],
 accept=[
   "Prints a status line per major component.",
   "Core services (daemon, ask-server, indexer, bridge) show healthy.",
   "Any unhealthy component is clearly flagged.",
 ]),

dict(id="H2", area="H. Status & Ops Tooling", feature="Workspace capture status",
 desc="scripts/Workspace_status.py shows Workspace (9222) login state plus chat/caption freshness.",
 why="Quick Workspace-specific capture health check.",
 pre="None.",
 data="scripts/Workspace_status.py",
 steps=[
   "Run:  cd ~/pka/src && ../.venv/bin/python ../scripts/Workspace_status.py",
 ],
 accept=[
   "Reports Workspace login state (logged-in during normal use).",
   "Shows latest chat and caption timestamps.",
   "Freshness is recent within active hours.",
 ]),

dict(id="H3", area="H. Status & Ops Tooling", feature="Both-tenant capture status",
 desc="scripts/both_tenant_status.py shows Workspace + EM login states and per-tenant chat freshness side by side.",
 why="Confirms BOTH tenants are capturing, the most common thing you'll check.",
 pre="None.",
 data="scripts/both_tenant_status.py",
 steps=[
   "Run:  cd ~/pka/src && ../.venv/bin/python ../scripts/both_tenant_status.py",
 ],
 accept=[
   "Both Workspace and EM lines are shown.",
   "Each shows login state + latest chat time.",
   "Both are logged-in and fresh during active hours.",
 ]),

dict(id="H4", area="H. Status & Ops Tooling", feature="Call status probe",
 desc="scripts/callstatus.py reports whether a live call is currently detected and whether captions are flowing.",
 why="Instant answer to 'is PKA capturing the call I'm in right now?'",
 pre="Optionally be in a call.",
 data="scripts/callstatus.py",
 steps=[
   "Run:  cd ~/pka/src && ../.venv/bin/python ../scripts/callstatus.py",
 ],
 accept=[
   "When in a captioned call, reports call detected + captioning.",
   "When idle, reports no call.",
   "Matches the daemon heartbeat (A6).",
 ]),

dict(id="H5", area="H. Status & Ops Tooling", feature="Dashboard QA sweep",
 desc="scripts/qa_screens.py hits every screen/endpoint and the /ask path, checking status/content/links/data.",
 why="One command to regression-test the whole web surface after any change.",
 pre="Ask server running.",
 data="scripts/qa_screens.py",
 steps=[
   "Run:  cd ~/pka && ./.venv/bin/python scripts/qa_screens.py",
 ],
 accept=[
   "Every screen check prints PASS.",
   "/index-status, /entities, /clarifications/data print PASS.",
   "Entity + container deep links and the /ask streaming check print PASS.",
 ]),

dict(id="H6", area="H. Status & Ops Tooling", feature="Recovery commands",
 desc="Recovery helpers exist for Chrome CDP (recover_chrome), the bridge (recover_bridge), and a clean restart (restart_clean). These are guarded actions.",
 why="When something wedges, there is a known-good way to recover without guesswork.",
 pre="Confirm NO live call before restarting anything that touches the daemon (A6 = IDLE).",
 data="scripts/recover_chrome.command, recover_bridge.command, restart_clean.command.",
 steps=[
   "Identify the relevant recovery script for the wedged component.",
   "Confirm the daemon state is IDLE before any restart.",
   "Run the specific recovery command only for the affected component.",
 ],
 accept=[
   "The recovery scripts exist and are documented.",
   "Running the Chrome recovery re-establishes the CDP port (A4) without killing a live call.",
   "You verify daemon IDLE before invoking any daemon-affecting restart.",
 ]),

dict(id="H7", area="H. Status & Ops Tooling", feature="Meeting relabel / refresh utilities",
 desc="scripts/relabel_meetings.py re-infers meeting topics from transcript content; scripts/refresh_today_meetings.py rebuilds today's meeting chunks to avoid duplicate-title chunks.",
 why="Fixes mislabeled or duplicated meeting data after the fact.",
 pre="Some captured meetings exist.",
 data="scripts/relabel_meetings.py, scripts/refresh_today_meetings.py.",
 steps=[
   "Review the relabel candidates:  cd ~/pka/src && ../.venv/bin/python ../scripts/relabel_meetings.py",
   "If today's meeting chunks look duplicated, run:  ../.venv/bin/python ../scripts/refresh_today_meetings.py",
 ],
 accept=[
   "Relabel updates obviously-wrong titles to inferred topics (keeps the original tab title).",
   "Refresh removes duplicate today-meeting chunks and re-embeds cleanly.",
   "Neither corrupts unrelated transcripts.",
 ]),

# ============================ I. DATA INTEGRITY & SECURITY ============================
dict(id="I1", area="I. Data Integrity & Security", feature="Email capture never marks mail read",
 desc="The Outlook sweeper only reads visible DOM and the reading pane without clicking, so it never changes an email's read/unread state.",
 why="Altering your inbox state would be unacceptable; this is a hard guarantee.",
 pre="An unread email in Outlook.",
 data="Outlook web on 9222.",
 steps=[
   "Pick an unread email; note it.",
   "Let a sweep run (~2 min) and confirm it was captured (B10).",
   "Verify the email is still unread.",
 ],
 accept=[
   "The email remains unread after capture.",
   "Capture still recorded its sender/subject (read-only worked).",
   "No email was opened/clicked by PKA.",
 ]),

dict(id="I2", area="I. Data Integrity & Security", feature="Read-only against all work systems",
 desc="PKA never posts, sends, approves, or mutates anything in Teams, Outlook, Jira, Bitbucket, or Confluence; it only reads. Any write would require your explicit action.",
 why="The entire system is designed to observe, not act; this protects you from accidental side effects.",
 pre="None.",
 data="Collectors use read-only tokens / read-only scraping.",
 steps=[
   "Review that the Bitbucket token is read-only and Jira/Confluence access is GET-only (config + collector code).",
   "Confirm no collector or sweeper has a code path that posts/sends/approves.",
   "During a day of use, confirm nothing was ever posted/sent on your behalf.",
 ],
 accept=[
   "No message/email/comment/approval is ever created by PKA.",
   "Tokens in use are read-only.",
   "Any future 'act' capability would require explicit confirmation (not present today).",
 ]),

dict(id="I3", area="I. Data Integrity & Security", feature="100% local - no cloud, no OneDrive writes",
 desc="All data lives under ~/pka; nothing is written to OneDrive, and answers are generated by a local LLM. No knowledge leaves the machine.",
 why="Privacy is the core promise of PKA.",
 pre="None.",
 data="~/pka/data ; OneDrive path must NOT receive PKA writes.",
 steps=[
   "Confirm data lives locally:  du -sh ~/pka/data",
   "Confirm no recent PKA writes into OneDrive (spot-check the OneDrive Documents path mtimes).",
   "Confirm generation uses local Ollama:  curl -s http://127.0.0.1:11434/api/ps",
 ],
 accept=[
   "All databases/JSON live under ~/pka (local disk).",
   "No PKA files are being written into OneDrive.",
   "Answers are produced by the local Ollama model (no external API).",
 ]),

dict(id="I4", area="I. Data Integrity & Security", feature="Credentials are runtime-only (never persisted)",
 desc="Atlassian and Bitbucket credentials are read from local config files at runtime and never copied into the knowledge base, memory, or logs.",
 why="Prevents secret leakage through the very system meant to help you.",
 pre="None.",
 data="Atlassian .jira_config ; ~/pka/config/.bitbucket_config (chmod 600).",
 steps=[
   "Confirm config file perms:  ls -l ~/pka/config/.bitbucket_config",
   "Grep the knowledge base/logs for a token fragment to ensure it is NOT stored:  grep -ri 'Bearer ' ~/pka/data 2>/dev/null | head",
 ],
 accept=[
   "Credential files are chmod 600 and outside any synced/cloud folder.",
   "No token value is found inside data/ or logs.",
   "Collectors read creds at runtime only.",
   "(Action item) The previously-leaked Atlassian token is rotated.",
 ]),

dict(id="I5", area="I. Data Integrity & Security", feature="Never restart the daemon mid-call",
 desc="Operational rule: the capture daemon is only restarted when the heartbeat state is IDLE, never during a live meeting, to avoid dropping a transcript.",
 why="A mid-call restart would lose an entire meeting, the one thing PKA must not do.",
 pre="Knowledge of A6 heartbeat.",
 data="data/daemon_heartbeat.json.",
 steps=[
   "Before any daemon restart, run the heartbeat check (A6).",
   "Only proceed if state = IDLE and meeting_live = false.",
 ],
 accept=[
   "You can confirm IDLE state before restarting.",
   "No restart procedure in the runbook restarts the daemon without the IDLE check.",
   "During a call, the safe action is to wait, not restart.",
 ]),
]


# ----------------------------------------------------------------- helpers
def areas():
    """Ordered list of functional areas as they first appear in TESTS."""
    out = []
    for t in TESTS:
        if t["area"] not in out:
            out.append(t["area"])
    return out


def by_area():
    """OrderedDict area -> [tests]."""
    import collections
    d = collections.OrderedDict()
    for t in TESTS:
        d.setdefault(t["area"], []).append(t)
    return d


def counts():
    return {"tests": len(TESTS), "areas": len(areas()), "version": VERSION,
            "last_updated": LAST_UPDATED}
