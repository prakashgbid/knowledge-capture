#!/usr/bin/env python3
"""Finite, trustable Teams login-state detector.

Distinguishes SIGNED-IN from SIGNED-OUT (and not-loaded / unreachable) for a
Teams Chrome profile, so the system can tell the difference between "connected,
no chats" and "Teams is signed out — sign in so I can collect chats".

Read-only DOM probe over CDP. Returns one of:
  logged_in   — Teams SPA loaded with the chat/channel tree + app shell
  logged_out  — redirected to a Microsoft login page, or a sign-in prompt is shown
  loading     — Teams host but app shell not ready yet (transient)
  unreachable — chrome error page / network failure (can't even reach login)
  no_tab      — no Teams tab open on this profile
  unknown     — couldn't probe
"""
import json
import sys
import time
import urllib.request

import websocket

_LOGIN_HOSTS = ("login.microsoftonline.com", "login.live.com",
                "login.microsoft.com", "login.windows.net", "msft.sts.microsoft.com")
_TEAMS_HOSTS = ("teams.microsoft.com", "teams.cloud.microsoft", "teams.live.com")

_SIGNAL_JS = r"""JSON.stringify({
  host: location.host,
  treeitems: document.querySelectorAll('[role="treeitem"]').length,
  appShell: !!(document.querySelector('[data-tid="search-box"],[placeholder*="Search"]')
            || /(\bChats\b|\bChannels\b|\bActivity\b|\bCopilot\b)/.test((document.body||{}).innerText||'')),
  // STRONG logged-out signals — checked BEFORE treeitems, because a signed-out
  // Teams still renders a cached/stale chat tree behind a "sign in again" overlay.
  signInPrompt: (() => {
    if (document.querySelector('input[type=email],input[name=loginfmt],#i0116')) return true;
    return [...document.querySelectorAll('button,a,input[type=submit]')].some(b =>
      /^\s*(sign in|sign-in|log in|pick an account|use another account|sign back in)\s*$/i
        .test((b.getAttribute('aria-label')||'')+(b.innerText||'')+(b.value||'')));
  })(),
  signinBanner: /sign in again|something went wrong|session (has )?expired|we need you to sign in|you('| a)?re not signed in|couldn.?t sign you in|request from your IT/i
      .test((document.body? (document.body.innerText||''):'').slice(0,4000))
})"""


def _http(port):
    return json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=4))


def _eval(ws_url, expr, timeout=7):
    ws = websocket.create_connection(ws_url, suppress_origin=True, timeout=timeout)
    try:
        ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate",
                            "params": {"expression": expr, "returnByValue": True}}))
        time.sleep(0.4)
        v = json.loads(ws.recv()).get("result", {}).get("result", {}).get("value")
        return json.loads(v) if v else None
    finally:
        ws.close()


def _classify_tab(url, title, ws_url):
    u = (url or "").lower()
    ti = (title or "").lower()
    if u.startswith("chrome-error") or "chromewebdata" in u:
        return "unreachable"
    # Any Microsoft / ADFS login page (incl. org ADFS like fs.example.com/adfs) =>
    # signed out / needs sign-in.
    if (any(h in u for h in _LOGIN_HOSTS) or any(h in ti for h in _LOGIN_HOSTS)
            or "/adfs/" in u or "/login" in u or ti.strip() == "sign in"):
        return "logged_out"
    if any(h in u for h in _TEAMS_HOSTS):
        try:
            sig = _eval(ws_url, _SIGNAL_JS)
        except Exception:
            return "unknown"
        if not sig:
            return "unknown"
        # Logged-out wins over a stale/cached shell: a signed-out Teams still shows
        # treeitems behind a "sign in again" banner + Sign in button.
        if sig.get("signInPrompt") or sig.get("signinBanner"):
            return "logged_out"
        if sig.get("appShell") or sig.get("treeitems", 0) > 0:
            return "logged_in"
        return "loading"
    return None  # not a teams/login tab


def login_state(port):
    """Aggregate verdict for a profile. logged_in wins if ANY teams tab is in."""
    try:
        tabs = _http(port)
    except Exception as e:
        return {"state": "unknown", "detail": f"no CDP on {port}: {e}", "port": port}
    verdicts = []
    for t in tabs:
        if t.get("type") != "page":
            continue
        u = (t.get("url") or "").lower()
        ti = (t.get("title") or "").lower()
        if not (any(h in u for h in _TEAMS_HOSTS) or any(h in u for h in _LOGIN_HOSTS)
                or "teams" in ti or any(h in ti for h in _LOGIN_HOSTS)
                or u.startswith("chrome-error")):
            continue
        v = _classify_tab(t.get("url"), t.get("title"), t.get("webSocketDebuggerUrl"))
        if v:
            verdicts.append(v)
    if not verdicts:
        return {"state": "no_tab", "detail": "no Teams tab open", "port": port}
    for pref in ("logged_in", "logged_out", "loading", "unreachable", "unknown"):
        if pref in verdicts:
            return {"state": pref, "detail": f"verdicts={verdicts}", "port": port}
    return {"state": "unknown", "detail": f"verdicts={verdicts}", "port": port}


def is_logged_in(port):
    return login_state(port).get("state") == "logged_in"


if __name__ == "__main__":
    ports = [int(a) for a in sys.argv[1:]] or [9222, 9223]
    for p in ports:
        print(p, "->", login_state(p))
