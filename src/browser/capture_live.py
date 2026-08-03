#!/usr/bin/env python3
"""Live meeting caption capture via CDP — validates the fixed v2 selectors and
persists the current meeting's captions to sources.db (table meeting_captions).
Run on the Mac during a meeting:  ./.venv/bin/python src/browser/capture_live.py [port]"""
import asyncio, json, sys, sqlite3, hashlib
from datetime import datetime, timezone
from pathlib import Path
from playwright.async_api import async_playwright

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 9222
DB = Path(__file__).resolve().parents[2] / "data" / "sources.db"

JS = r"""
() => {
  const inMeeting = !!document.querySelector(
    '[data-tid="closed-captions-v2-items-renderer"],[data-tid="closed-caption-renderer-wrapper"],[data-tid="closed-caption-text"]');
  // Query the caption TEXT spans directly (robust: not all are nested under
  // an items-renderer), then resolve the speaker from the closest item.
  const spans = [...document.querySelectorAll('[data-tid="closed-caption-text"]')];
  const caps = spans.map(s => {
    const t = (s.innerText || '').trim();
    const item = s.closest('[data-tid="closed-captions-v2-items-renderer"]');
    let a = '';
    if (item) {
      const av = item.querySelector('[aria-label]') || item.querySelector('img[alt]');
      a = (av && (av.getAttribute('aria-label') || av.getAttribute('alt')) || '').trim();
      if (!a) a = ((item.innerText||'').replace(t,'').trim().split('\n')[0] || '').trim();
    }
    return { speaker: a, text: t, mri: item ? (item.getAttribute('data-person-mri')||'') : '' };
  }).filter(c => c.text);
  const itemCount = document.querySelectorAll('[data-tid="closed-captions-v2-items-renderer"]').length;
  return JSON.stringify({ inMeeting, title: document.title, itemCount, count: caps.length, caps });
}
"""

def store(title, caps):
    con = sqlite3.connect(str(DB))
    con.execute("""CREATE TABLE IF NOT EXISTS meeting_captions(
        id TEXT PRIMARY KEY, meeting TEXT, speaker TEXT, text TEXT, captured_at TEXT)""")
    now = datetime.now(timezone.utc).isoformat()
    new = 0
    for c in caps:
        h = hashlib.sha256(f"{title}|{c['speaker']}|{c['text']}".encode()).hexdigest()[:24]
        cur = con.execute("INSERT OR IGNORE INTO meeting_captions VALUES (?,?,?,?,?)",
                          (h, title, c["speaker"], c["text"], now))
        new += cur.rowcount
    con.commit()
    total = con.execute("SELECT COUNT(*) FROM meeting_captions").fetchone()[0]
    con.close()
    return new, total

async def main():
    pw = await async_playwright().start()
    try:
        b = await pw.chromium.connect_over_cdp(f"http://127.0.0.1:{PORT}", timeout=8000)
        pages = [p for c in b.contexts for p in c.pages if "teams.microsoft.com" in (p.url or "")]
        if not pages:
            print("no teams page on", PORT); return
        # poll a few times to accumulate scrolling captions
        seen = {}
        title = ""
        for _ in range(6):
            for p in pages:
                try:
                    r = json.loads(await p.evaluate(JS))
                    title = r.get("title", title)
                    for c in r.get("caps", []):
                        seen[(c["speaker"], c["text"])] = c
                    print(f"inMeeting={r.get('inMeeting')} items={r.get('itemCount')} captions_visible={r.get('count')}")
                except Exception as e:
                    print("probe err", e)
            await asyncio.sleep(5)
        caps = list(seen.values())
        new, total = store(title, caps)
        print(f"\nMEETING: {title}")
        print(f"captured {len(caps)} unique caption lines this run; +{new} new -> meeting_captions has {total}")
        for c in caps[:8]:
            print(f"  {c['speaker']}: {c['text'][:80]}")
    finally:
        await pw.stop()

asyncio.run(main())
