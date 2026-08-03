#!/usr/bin/env python3
"""
PKA Capture Health Watchdog — closes the "silent sign-out" gap.

The daemon only captures if the Workspace Teams window (:9222) is signed in. If it
silently signs out, no meeting is detected and the 45s caption-silence alarm
never fires (because "signed out" looks like "no meeting"). This watchdog checks,
during working hours, that capture is actually ARMED, and raises a macOS
notification if it isn't — so you're never unknowingly un-captured.

Checks (during active hours only):
  1. com.pka.daemon is running
  2. :9222 CDP is reachable
  3. the Workspace Teams page is signed IN (no login redirect / degraded banner)

Run periodically via launchd (com.pka.capture-health, every ~10 min).
Notifications are rate-limited (only on state change, or every 30 min while bad).
"""
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # src/
from utils.active_hours import ActiveHours  # noqa: E402

PORT = 9222
STATE = Path.home() / "pka" / "data" / "health_state.json"
LOG = Path.home() / "Library" / "Logs" / "pka" / "capture-health.log"
RENOTIFY_SECONDS = 30 * 60

SIGNED_OUT_MARKERS = ["sign in to your account", "we need you to sign in again",
                      "chats are temporarily unavailable", "reduced_capabilities"]


def log(m):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a") as f:
        f.write(f"[{datetime.now().isoformat(timespec='seconds')}] {m}\n")


def notify(title, msg):
    try:
        subprocess.run(["osascript", "-e",
                        f'display notification "{msg}" with title "{title}" sound name "Basso"'],
                       timeout=10)
    except Exception:
        pass


def daemon_running():
    try:
        out = subprocess.run(["launchctl", "list"], capture_output=True, text=True, timeout=8).stdout
        for line in out.splitlines():
            if "com.pka.daemon" in line and not line.strip().startswith("-"):
                return True
        # also accept if listed with a PID in col 1
        return any("com.pka.daemon" in l and l.split("\t")[0].strip().isdigit() for l in out.splitlines())
    except Exception:
        return False


def teams_status():
    """Return ARMED | SIGNED_OUT | NO_TEAMS | CDP_DOWN using Playwright on :9222."""
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        return "PLAYWRIGHT_MISSING"
    try:
        with sync_playwright() as pw:
            b = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{PORT}", timeout=8000)
            pages = [p for c in b.contexts for p in c.pages if "teams" in (p.url or "")]
            real = [p for p in pages if "login.microsoftonline" not in (p.url or "")
                    and "serviceworker" not in (p.url or "") and "worker" not in (p.url or "")]
            if not pages:
                return "NO_TEAMS"
            # any login redirect among teams pages?
            if any("login.microsoftonline" in (p.url or "") for p in pages) and not real:
                return "SIGNED_OUT"
            for p in real or pages:
                try:
                    body = (p.inner_text("body") or "").lower()[:6000]
                    title = (p.title() or "").lower()
                except Exception:
                    continue
                if "sign in to your account" in title:
                    return "SIGNED_OUT"
                if any(m in body for m in SIGNED_OUT_MARKERS):
                    return "SIGNED_OUT"
                return "ARMED"
            return "NO_TEAMS"
    except Exception as e:
        log(f"cdp error: {e}")
        return "CDP_DOWN"


def capture_stalled():
    """True if a meeting is LIVE on :9222 but the daemon hasn't written captions
    recently (the monitor went blind — e.g. its page got closed). Uses ONLY an
    existing page (never new_page/close — that churn is what disrupts capture)."""
    import time as _t
    tdir = Path.home() / "pka" / "data" / "live_transcripts"
    files = [f for f in tdir.glob("*.json") if "clean" not in f.name]
    last_capture_age = (_t.time() - max(f.stat().st_mtime for f in files)) if files else 1e9
    meeting = False
    try:
        from playwright.sync_api import sync_playwright
        IN_MEETING = ('()=>!!document.querySelector(\'[data-tid="closed-captions-v2-items-renderer"],'
                      '[data-tid="closed-caption-renderer-wrapper"],[data-tid="closed-caption-text"]\')')
        with sync_playwright() as pw:
            b = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{PORT}", timeout=8000)
            for p in [pg for c in b.contexts for pg in c.pages if "teams" in (pg.url or "")]:
                try:
                    if p.evaluate(IN_MEETING):
                        meeting = True
                        break
                except Exception:
                    continue
            # NOTE: deliberately do NOT create or close any page.
    except Exception:
        return None   # can't determine — don't act
    return meeting and last_capture_age > 90   # live meeting, >90s no capture → blind


def load_state():
    try:
        return json.loads(STATE.read_text())
    except Exception:
        return {"status": None, "last_notified": 0}


def save_state(s):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(s))


def main():
    # Checks 24/7: meeting capture is now always-on (event-driven), so capture
    # should be ARMED at any hour and we alert whenever it isn't. (Was gated to
    # 8-20 ET; widened 2026-06-01 so after-hours calls aren't silently un-armed.)
    U = os.getuid()

    def restart_daemon(why):
        try:
            subprocess.run(["launchctl", "kickstart", "-k", f"gui/{U}/com.pka.daemon"], timeout=15)
            log(f"{why} -> auto-restarted com.pka.daemon")
        except Exception as e:
            log(f"daemon restart failed: {e}")

    # NOTE: This watchdog must NEVER open or close a Chrome window. The Workspace
    # capture Chrome is now the user's VISIBLE daily browser, so spawning windows
    # is disruptive (it caused a "window pops up every 2 min" loop). The daemon's
    # caption monitor already auto-reconnects (backoff up to 60s) the moment Chrome
    # is back, so when Chrome is closed we ONLY notify the user — we never relaunch.

    # HEARTBEAT-BASED HEALTH (no Chrome connection -> no page re-render / theme
    # flash). The daemon writes ~/pka/data/daemon_heartbeat.json every few seconds
    # with its live state. We only read that file + check the launchd job.
    def read_heartbeat():
        try:
            hb = json.loads((Path.home() / "pka" / "data" / "daemon_heartbeat.json").read_text())
            return hb
        except Exception:
            return None

    if not daemon_running():
        status = "DAEMON_DOWN"
        restart_daemon("DAEMON_DOWN")          # invisible: restart our own launchd job
    else:
        hb = read_heartbeat()
        if hb is None or (time.time() - hb.get("ts", 0)) > 90:
            # launchd says the job exists but it isn't updating the heartbeat ->
            # the daemon is hung. Kick it (invisible; touches no Chrome window).
            status = "DAEMON_HUNG"
            restart_daemon("HEARTBEAT_STALE")
        elif not hb.get("monitor_connected"):
            # Capture browser closed / not connected. Do NOT relaunch (no popup);
            # just alert. The daemon auto-reconnects when the browser is back.
            status = "CDP_DOWN"
        else:
            status = "ARMED"

    healthy = (status == "ARMED")
    st = load_state()
    now = time.time()
    log(f"status={status} healthy={healthy}")

    if not healthy:
        changed = st.get("status") != status
        stale = (now - st.get("last_notified", 0)) > RENOTIFY_SECONDS
        if changed or stale:
            msgs = {
                "SIGNED_OUT": "Workspace Teams (:9222) is signed out — meeting capture is OFF. Sign back in.",
                "NO_TEAMS": "No Workspace Teams window found on :9222 — capture is OFF.",
                "CDP_DOWN": "Capture browser is closed — open 'Workspace Capture Chrome' to resume meeting capture.",
                "DAEMON_DOWN": "PKA capture daemon isn't running — meeting capture is OFF.",
                "DAEMON_HUNG": "PKA capture daemon stopped responding — I auto-restarted it.",
                "PLAYWRIGHT_MISSING": "Capture health check can't run (Playwright missing in venv).",
                "CAPTURE_STALLED": "A meeting was live but capture had stalled — I auto-restarted the recorder.",
            }
            notify("PKA — capture is OFF", msgs.get(status, f"Capture not armed ({status})."))
            st["last_notified"] = now
    st["status"] = status
    save_state(st)


if __name__ == "__main__":
    main()
