#!/usr/bin/env python3
"""One-shot live caption DOM probe — run on the Mac during a real meeting.
Connects to the debug Chrome on a CDP port, finds the Teams page, and reports
in-call state + any caption-like elements (to validate/discover selectors)."""
import asyncio, json, sys
from playwright.async_api import async_playwright

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 9222

PROBE_JS = r"""
() => {
  const all = [...document.querySelectorAll('*')];
  const cap = all.filter(e => {
    const t = ((e.getAttribute && e.getAttribute('data-tid')) || '') + ' ' +
              ((e.className && e.className.toString && e.className.toString()) || '');
    return /caption/i.test(t);
  }).slice(0, 30).map(e => ({
    tag: e.tagName,
    tid: e.getAttribute('data-tid'),
    cls: ((e.className||'').toString()).slice(0, 60),
    txt: (e.innerText || '').trim().slice(0, 120)
  }));
  const inCall = !!document.querySelector(
    '[data-tid="hangup-button"],[data-tid="toggle-mute"],[data-tid="call-roster-button"],[data-tid="calling-screen"]');
  // probe explicit known caption containers too
  const known = {};
  for (const sel of ['[data-tid="closed-caption-text"]','[data-tid="closed-caption-renderer"]',
                     '[data-tid="closed-captions-wrapper"]','[class*="closedCaption"]']) {
    known[sel] = document.querySelectorAll(sel).length;
  }
  return JSON.stringify({url: location.href, title: document.title, inCall,
                         capCount: cap.length, cap, known});
}
"""

async def main():
    pw = await async_playwright().start()
    try:
        b = await pw.chromium.connect_over_cdp(f"http://127.0.0.1:{PORT}", timeout=8000)
        pages = []
        for ctx in b.contexts:
            pages += ctx.pages
        teams = [p for p in pages if "teams.microsoft.com" in (p.url or "")]
        print(f"port {PORT}: {len(pages)} pages, {len(teams)} teams pages")
        for p in teams:
            try:
                res = await p.evaluate(PROBE_JS)
                print(json.dumps(json.loads(res), indent=2)[:3000])
            except Exception as e:
                print(f"  probe failed on {p.url[:50]}: {e}")
    finally:
        await pw.stop()

asyncio.run(main())
