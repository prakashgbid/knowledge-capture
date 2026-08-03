#!/usr/bin/env python3
"""
PKA — Chrome Profile Manager  (profile-aware control + testing)

Why this exists
---------------
There are THREE Chrome profiles on this Mac and TWO Teams logins. Testing and
capture must always hit the RIGHT app on the RIGHT profile:

  * personal ("User User")  — OFF LIMITS. Never launched/attached/scraped.
  * Workspace   ("Workspace")          — Workspace Teams (CALLS + chat) + Outlook. :9222
  * ecs      ("ECS")             — ECS Teams (CHAT ONLY) + Jira/Confluence/
                                    Bitbucket/CI-CD.                         :9222

This utility reads config/chrome_profiles.yaml (the single source of truth) and
provides one clean interface to:
    status       — what's running, on which port, signed-in or not
    open         — open an app on its CORRECT profile (real CDP page)
    test         — health-check one app on its profile
    test-all     — health-check every app on every work profile
    discover     — read Chrome's Local State and confirm dir -> display name

It refuses, by construction, to operate on any profile with debug:false.

Runtime model: each work profile is a separate Chrome instance with its own
--user-data-dir and --remote-debugging-port. We attach over CDP. If the port is
down, we run that profile's launch script and wait for the endpoint.

CLI
---
    python profile_manager.py status
    python profile_manager.py open Workspace teams
    python profile_manager.py test ecs jira
    python profile_manager.py test-all
    python profile_manager.py discover
    python profile_manager.py validate     # offline: registry + scripts sanity
"""

import argparse
import asyncio
import json
import os
import sys
import urllib.request
from pathlib import Path
from typing import Optional

import yaml

_BASE_DIR = Path(__file__).resolve().parents[2]          # ~/pka
_REGISTRY = _BASE_DIR / "config" / "chrome_profiles.yaml"


# --------------------------------------------------------------------------- #
# Registry
# --------------------------------------------------------------------------- #
def _expand(p: str) -> str:
    return os.path.expanduser(p) if p else p


def load_registry() -> dict:
    with open(_REGISTRY) as f:
        return yaml.safe_load(f)


def get_profile(reg: dict, name: str) -> dict:
    profiles = reg.get("profiles", {})
    if name not in profiles:
        raise SystemExit(f"Unknown profile '{name}'. Known: {', '.join(profiles)}")
    return profiles[name]


def assert_drivable(name: str, prof: dict):
    """Hard guard: PKA must never touch a non-debug (personal) profile."""
    if not prof.get("debug", False):
        raise SystemExit(
            f"Refusing to operate on profile '{name}' ({prof.get('display_name')}). "
            f"It is marked debug:false (personal / off-limits)."
        )


def get_app(prof: dict, app: str) -> dict:
    apps = prof.get("apps", {})
    if app not in apps:
        raise SystemExit(f"Profile has no app '{app}'. Known: {', '.join(apps) or '(none)'}")
    return apps[app]


# --------------------------------------------------------------------------- #
# CDP endpoint helpers (no Chrome control — just liveness)
# --------------------------------------------------------------------------- #
def cdp_alive(port: int, timeout: float = 2.0) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def ensure_running(name: str, prof: dict, wait: int = 15) -> bool:
    """If the profile's debug Chrome is down, run its launch script and wait."""
    assert_drivable(name, prof)
    port = prof["debug_port"]
    if cdp_alive(port):
        return True
    script = _expand(prof.get("launch_script", ""))
    if not script or not os.path.exists(script):
        print(f"  [{name}] :{port} down and no launch script at {script}")
        return False
    print(f"  [{name}] :{port} down — launching via {script}")
    os.system(f'"{script}" >/dev/null 2>&1 &')
    import time
    for _ in range(wait):
        time.sleep(1)
        if cdp_alive(port):
            print(f"  [{name}] :{port} up")
            return True
    print(f"  [{name}] :{port} still down after {wait}s")
    return False


# --------------------------------------------------------------------------- #
# Local State discovery (dir -> display name)
# --------------------------------------------------------------------------- #
def discover_profiles(reg: dict) -> dict:
    path = _expand(reg.get("chrome_local_state", ""))
    out = {}
    try:
        with open(path) as f:
            cache = json.load(f).get("profile", {}).get("info_cache", {})
        for d, info in cache.items():
            out[d] = info.get("name") or info.get("shortcut_name") or "?"
    except Exception as e:
        print(f"  (could not read Local State: {e})")
    return out


# --------------------------------------------------------------------------- #
# Playwright-backed open / test
# --------------------------------------------------------------------------- #
async def _page_for(port: int):
    from playwright.async_api import async_playwright
    pw = await async_playwright().start()
    browser = await pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}", timeout=10000)
    ctxs = browser.contexts
    if not ctxs:
        await pw.stop()
        raise RuntimeError("no browser context on this port")
    page = await ctxs[0].new_page()
    return pw, browser, page


async def open_app(name: str, prof: dict, app_name: str, app: dict, keep: bool = True) -> dict:
    assert_drivable(name, prof)
    if not ensure_running(name, prof):
        return {"ok": False, "reason": "debug Chrome not running"}
    port, url = prof["debug_port"], app["url"]
    pw = browser = page = None
    try:
        pw, browser, page = await _page_for(port)
        await page.goto(url, wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(2500)
        title = await page.title()
        cur = page.url
        body = ""
        try:
            body = (await page.inner_text("body"))[:4000]
        except Exception:
            pass
        result = _assess(app, cur, title, body)
        result.update({"profile": name, "app": app_name, "port": port, "url": cur, "title": title})
        if not keep:
            await page.close()
        return result
    except Exception as e:
        return {"ok": False, "reason": f"{type(e).__name__}: {e}", "profile": name, "app": app_name}
    finally:
        # Leave the page open when keep=True so the user can use it; always
        # detach Playwright/CDP cleanly (does not close Chrome).
        try:
            if browser:
                await browser.close()
        except Exception:
            pass
        try:
            if pw:
                await pw.stop()
        except Exception:
            pass


def _assess(app: dict, url: str, title: str, body: str) -> dict:
    """Decide PASS / NEEDS_SIGN_IN / SUSPECT from page signals."""
    blob = f"{title}\n{body}".lower()
    for marker in app.get("signed_out_markers", []):
        if marker.lower() in blob:
            return {"ok": False, "state": "NEEDS_SIGN_IN", "reason": f"matched '{marker}'"}
    login_hints = ["sign in", "log in", "enter password", "pick an account"]
    if any(h in blob for h in login_hints) and "teams" not in url and "office" not in url:
        return {"ok": False, "state": "MAYBE_LOGIN", "reason": "login-like page"}
    if not body.strip():
        return {"ok": False, "state": "EMPTY", "reason": "no body content rendered"}
    return {"ok": True, "state": "PASS", "reason": "loaded"}


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #
def cmd_status(reg: dict):
    print("Chrome profile status")
    print("=" * 50)
    for name, prof in reg.get("profiles", {}).items():
        if not prof.get("debug"):
            print(f"  {name:8} {prof.get('display_name','?'):16} — OFF LIMITS (personal)")
            continue
        port = prof["debug_port"]
        up = cdp_alive(port)
        apps = ", ".join(prof.get("apps", {}))
        print(f"  {name:8} {prof.get('display_name','?'):16} :{port} "
              f"{'UP ' if up else 'DOWN'}  apps: {apps}")


def cmd_discover(reg: dict):
    print("Chrome Local State — profile dir -> display name")
    print("=" * 50)
    found = discover_profiles(reg)
    for d, nm in found.items():
        print(f"  {d:12} -> {nm}")
    print("\nRegistry expects:")
    for name, prof in reg.get("profiles", {}).items():
        print(f"  {name:8} chrome_profile_dir={prof.get('chrome_profile_dir','?'):10} "
              f"({prof.get('display_name')})")


async def cmd_open(reg: dict, profile: str, app: str):
    prof = get_profile(reg, profile)
    assert_drivable(profile, prof)
    a = get_app(prof, app)
    print(f"Opening {app} on {profile} ({prof.get('display_name')}) ...")
    r = await open_app(profile, prof, app, a, keep=True)
    print(json.dumps(r, indent=2))


async def cmd_test(reg: dict, profile: str, app: str):
    prof = get_profile(reg, profile)
    assert_drivable(profile, prof)
    a = get_app(prof, app)
    r = await open_app(profile, prof, app, a, keep=False)
    mark = "✓" if r.get("ok") else "✗"
    print(f"{mark} {profile}/{app}: {r.get('state','ERR')} — {r.get('reason')}")
    return r


async def cmd_test_all(reg: dict):
    print("Profile-aware health test (correct app on correct profile)")
    print("=" * 60)
    results = []
    for name, prof in reg.get("profiles", {}).items():
        if not prof.get("debug"):
            continue
        for app_name, app in prof.get("apps", {}).items():
            r = await cmd_test(reg, name, app_name)
            results.append(r)
    ok = sum(1 for r in results if r.get("ok"))
    print("=" * 60)
    print(f"{ok}/{len(results)} healthy")
    return results


def cmd_validate(reg: dict):
    """Offline sanity: registry well-formed, launch scripts exist."""
    print("Validating registry (offline)")
    print("=" * 50)
    problems = 0
    for name, prof in reg.get("profiles", {}).items():
        if not prof.get("debug"):
            print(f"  {name}: personal / off-limits — OK")
            continue
        for key in ("debug_port", "user_data_dir", "launch_script", "apps"):
            if key not in prof:
                print(f"  ✗ {name}: missing '{key}'"); problems += 1
        script = _expand(prof.get("launch_script", ""))
        if script and not os.path.exists(script):
            print(f"  ✗ {name}: launch script not found: {script}"); problems += 1
        else:
            print(f"  ✓ {name}: :{prof.get('debug_port')} script ok, "
                  f"apps={list(prof.get('apps',{}))}")
    print("=" * 50)
    print("OK" if problems == 0 else f"{problems} problem(s)")
    return problems == 0


def main():
    ap = argparse.ArgumentParser(description="PKA Chrome profile manager")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("discover")
    sub.add_parser("validate")
    sub.add_parser("test-all")
    po = sub.add_parser("open");  po.add_argument("profile"); po.add_argument("app")
    pt = sub.add_parser("test");  pt.add_argument("profile"); pt.add_argument("app")
    args = ap.parse_args()

    reg = load_registry()
    if args.cmd == "status":
        cmd_status(reg)
    elif args.cmd == "discover":
        cmd_discover(reg)
    elif args.cmd == "validate":
        sys.exit(0 if cmd_validate(reg) else 1)
    elif args.cmd == "open":
        asyncio.run(cmd_open(reg, args.profile, args.app))
    elif args.cmd == "test":
        asyncio.run(cmd_test(reg, args.profile, args.app))
    elif args.cmd == "test-all":
        asyncio.run(cmd_test_all(reg))


if __name__ == "__main__":
    main()
