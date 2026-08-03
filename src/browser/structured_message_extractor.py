#!/usr/bin/env python3
"""STRUCTURED Teams message extractor (conversational-intelligence Phase 1).

Replaces the legacy position-heuristic + innerText-blob approach. For each
[data-tid="chat-pane-message"] bubble it extracts a structured record:

    {author, sent_at (ISO, real per-message time), body (quote removed),
     reply_to: {author, sent_at_text, preview} | None,
     mentions: [names], order}

Key DOM facts (validated against live Teams v2, 2026-06):
  - author lives on the message GROUP, found by climbing ancestors to the
    nearest [data-tid="message-author-name"] (NOT inside the bubble).
  - real per-message time is a time[datetime] in the group header.
  - a reply embeds the quoted original in [data-tid="quoted-reply-card"] with
    sub-parts quoted-reply-timestamp / quoted-reply-preview-content. Removing
    that card from a clone yields the true body.

This module only EXTRACTS (read-only). It does not click, send, or mutate."""

# JS evaluated on the Teams page. Returns a list of structured message dicts in
# DOM (chronological) order.
STRUCTURED_EXTRACT_JS = r"""
() => {
  const results = [];
  const msgs = document.querySelectorAll('[data-tid="chat-pane-message"]');
  let order = 0;
  msgs.forEach(m => {
    // --- author + real timestamp from the enclosing message group ---
    let author = null, sentAt = null;
    let n = m, hops = 0;
    while (n && hops < 8) {
      if (!author && n.querySelector) {
        const a = n.querySelector('[data-tid="message-author-name"]');
        if (a) author = (a.innerText || '').trim();
      }
      if (!sentAt && n.querySelector) {
        const t = n.querySelector('time[datetime]');
        if (t) sentAt = t.getAttribute('datetime');
      }
      if (author && sentAt) break;
      n = n.parentElement; hops++;
    }

    // --- quoted reply (reply_to) ---
    let replyTo = null;
    const card = m.querySelector('[data-tid="quoted-reply-card"]');
    if (card) {
      const tsEl = card.querySelector('[data-tid="quoted-reply-timestamp"]');
      const prevEl = card.querySelector('[data-tid="quoted-reply-preview-content"]');
      const ts = tsEl ? (tsEl.innerText || '').trim() : null;
      const preview = prevEl ? (prevEl.innerText || '').trim() : null;
      // author = the card's leading text before the timestamp line
      let qAuthor = null;
      const raw = (card.innerText || '').trim();
      if (raw) {
        const line0 = raw.split('\n')[0].trim();
        qAuthor = line0 || null;
      }
      replyTo = {author: qAuthor, sent_at_text: ts, preview: preview};
    }

    // --- body: clone, strip the quoted card + action buttons, read text ---
    const clone = m.cloneNode(true);
    clone.querySelectorAll('[data-tid="quoted-reply-card"]').forEach(e => e.remove());
    clone.querySelectorAll('[data-tid="message-actions-menu-hidden-button"]').forEach(e => e.remove());
    const body = (clone.innerText || '').replace(/[ \t]+\n/g, '\n').replace(/\n{3,}/g, '\n\n').trim();

    // --- mentions (best-effort across known Teams shapes) ---
    const mset = new Set();
    const mSelectors = ['[data-tid="mention-part"]', 'span[data-mention-id]',
                        'span[class*="mention" i]', '[itemtype*="Person"]'];
    for (const s of mSelectors) {
      m.querySelectorAll(s).forEach(e => {
        const t = (e.innerText || '').replace(/^@/, '').trim();
        if (t && t.length < 60) mset.add(t);
      });
    }

    results.push({
      order: order++,
      author: author,
      sent_at: sentAt,
      body: body,
      reply_to: replyTo,
      mentions: [...mset]
    });
  });
  return results;
}
"""


def normalize(records):
    """Light post-processing of the JS records: drop empties, coerce types."""
    out = []
    for r in records or []:
        body = (r.get("body") or "").strip()
        if not body and not r.get("reply_to"):
            continue
        out.append({
            "order": r.get("order"),
            "author": (r.get("author") or "").strip() or None,
            "sent_at": r.get("sent_at"),            # ISO 8601 (UTC, Z) or None
            "body": body,
            "reply_to": r.get("reply_to"),          # {author, sent_at_text, preview} | None
            "mentions": r.get("mentions") or [],
        })
    return out


def extract_structured(page):
    """Run the structured extractor on a Playwright page; return normalized list."""
    raw = page.evaluate(STRUCTURED_EXTRACT_JS)
    return normalize(raw)
