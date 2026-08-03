#!/usr/bin/env python3
"""
PKA Intervention Radar — the role-aware analyzer brain (local LLM).

Takes the heuristic candidate lines (questions / commitments / architecture /
process from extractor.py — already pre-filtered, so the LLM only sees what
matters) and enriches each, under User's roles, with:
    needs      : direct | indirect | none
    role       : which of his hats this triggers
    action     : reply | decide | review | escalate | document | track | fyi
    priority   : 1..5
    draft      : a short reply/answer in his voice (for reply/answer actions)

Runs on the Mac (Ollama). Batches messages per call for throughput. Writes
data/interventions.json (the store all Phase-1 dashboard panes read).

Usage on the Mac:
    ./.venv/bin/python src/insights/analyzer.py [--limit N] [--model llama3:8b] [--batch 8]
"""
import argparse
import json
import re
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # src/
from insights.extractor import extract  # noqa: E402

_BASE = Path(__file__).resolve().parents[2]
_OUT = _BASE / "data" / "interventions.json"
OLLAMA = "http://localhost:11434/api/generate"

ROLE_CONTEXT = (
    "User User is a Principal Enterprise Architect, Principal Engineer and "
    "Senior Director. He is the primary technical & architecture point of contact "
    "for EM, Backend, EM MarTech, EM Release Management and all EM teams; the escalation "
    "point for architect, tech-lead and developer issues; and the owner of policies, "
    "processes, practices and tech-delivery best practices."
)

SYS = (
    ROLE_CONTEXT + "\n\nFor EACH message below decide, from User's perspective, "
    "whether it needs him. Return a JSON object {\"items\":[...]} with one entry per "
    "message in order: {\"i\": <index>, \"needs\": \"direct|indirect|none\", "
    "\"role\": \"<which of his roles, short>\", \"action\": "
    "\"reply|decide|review|escalate|document|track|fyi\", \"priority\": <1-5>, "
    "\"draft\": \"<if action is reply/answer, a concise reply in his voice; else \\\"\\\">\"}. "
    "Be selective: most chatter is 'none'. Only 'direct' when he must personally act/decide/reply."
)


def _candidates(limit=None):
    ins = extract(classify_fn=None)
    seen, cands = set(), []
    for stream in ("questions_for_you", "architecture", "process", "follow_ups"):
        for it in ins.get(stream, []):
            key = (it.get("sender"), it.get("text"))
            if key in seen:
                continue
            seen.add(key)
            cands.append({**it, "stream": stream})
    cands.sort(key=lambda x: x.get("priority", 0), reverse=True)
    return cands[:limit] if limit else cands


def _llm(prompt, model, timeout=180):
    body = json.dumps({"model": model, "format": "json", "stream": False,
                       "prompt": prompt}).encode()
    req = urllib.request.Request(OLLAMA, body, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(json.loads(r.read())["response"])


def analyze(limit=None, model="llama3:8b", batch=8):
    cands = _candidates(limit)
    results = []
    for start in range(0, len(cands), batch):
        chunk = cands[start:start + batch]
        listing = "\n".join(
            f'[{i}] ({c.get("stream")}) {c.get("sender","?")} in '
            f'"{(c.get("chat") or "?")[:30]}": {c.get("text","")[:240]}'
            for i, c in enumerate(chunk))
        prompt = f"{SYS}\n\nMESSAGES:\n{listing}"
        try:
            out = _llm(prompt, model)
            items = {it.get("i"): it for it in out.get("items", [])}
        except Exception as e:
            print(f"  batch {start}: LLM error {e}")
            items = {}
        for i, c in enumerate(chunk):
            v = items.get(i, {})
            results.append({
                "sender": c.get("sender"), "chat": c.get("chat"),
                "timestamp": c.get("timestamp"), "text": c.get("text"),
                "stream": c.get("stream"),
                "needs": (v.get("needs") or "none").lower(),
                "role": v.get("role", ""),
                "action": (v.get("action") or "fyi").lower(),
                "priority": int(v.get("priority", c.get("priority", 1)) or 1),
                "draft": v.get("draft", ""),
            })
        print(f"  analyzed {min(start+batch,len(cands))}/{len(cands)}")
    # route into Phase-1 buckets
    actionable = [r for r in results if r["needs"] in ("direct", "indirect")]
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "model": model,
        "total_candidates": len(cands),
        "counts": {
            "direct": sum(1 for r in results if r["needs"] == "direct"),
            "indirect": sum(1 for r in results if r["needs"] == "indirect"),
            "none": sum(1 for r in results if r["needs"] == "none"),
        },
        "reply_radar": sorted([r for r in actionable if r["action"] == "reply"],
                              key=lambda x: x["priority"], reverse=True),
        "todos": sorted([r for r in actionable if r["action"] in
                         ("decide", "review", "escalate", "document", "track")],
                        key=lambda x: x["priority"], reverse=True),
        "questions": sorted([r for r in actionable if r["stream"] == "questions_for_you"],
                            key=lambda x: x["priority"], reverse=True),
        "all": results,
    }
    _OUT.write_text(json.dumps(payload, indent=2, default=str))
    print(f"\nwrote {_OUT}")
    print("counts:", json.dumps(payload["counts"]))
    return payload


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--model", default="llama3:8b")
    ap.add_argument("--batch", type=int, default=8)
    a = ap.parse_args()
    analyze(limit=a.limit, model=a.model, batch=a.batch)


if __name__ == "__main__":
    main()
