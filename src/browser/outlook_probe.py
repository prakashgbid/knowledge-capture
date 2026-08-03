#!/usr/bin/env python3
"""Outlook (OWA) DOM probe — opens outlook.office.com/mail in a BACKGROUND page on
the Workspace :9222 Chrome (same MS session as Teams, so logged-in) and dumps the
inbox structure so we can pin the email-list selectors. Non-blocking: uses
context.new_page(), never touches the user's visible window.
    ./.venv/bin/python src/browser/outlook_probe.py [port]"""
import asyncio, json, sys
from playwright.async_api import async_playwright

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 9222
URL = "https://outlook.office.com/mail/"

JS = r"""
() => {
  const signedOut = /sign in|pick an account|enter password/i.test(document.title + ' ' + (document.body.innerText||'').slice(0,400));
  // candidate message rows
  const rows = [...document.querySelectorAll('div[role="option"]')];
  const sample = rows.slice(0, 6).map(r => ({
    aria: (r.getAttribute('aria-label') || '').slice(0, 160),
    convid: r.getAttribute('data-convid') || r.getAttribute('data-conversation-id') || '',
    // sub-element probes
    sender: (r.querySelector('[title]') ? r.querySelector('[title]').getAttribute('title') : '') ,
    spans: [...r.querySelectorAll('span')].slice(0,5).map(s => (s.innerText||'').slice(0,40)).filter(Boolean)
  }));
  return JSON.stringify({
    url: location.href, title: document.title, signedOut,
    listboxes: document.querySelectorAll('div[role="listbox"]').length,
    optionRows: rows.length, sample,
    readingPane: !!document.querySelector('[aria-label="Message body"], div[role="document"]')
  });
}
"""

async def main():
    pw = await async_playwright().start()
    try:
        b = await pw.chromium.connect_over_cdp(f"http://127.0.0.1:{PORT}", timeout=8000)
        if not b.contexts:
            print("no context on", PORT); return
        ctx = b.contexts[0]
        page = await ctx.new_page()
        await page.goto(URL, wait_until="domcontentloaded", timeout=45000)
        await page.wait_for_timeout(12000)  # OWA is heavy
        res = json.loads(await page.evaluate(JS))
        print(json.dumps(res, indent=2)[:3000])
        await page.close()  # leave the user's window untouched
    finally:
        await pw.stop()

asyncio.run(main())
