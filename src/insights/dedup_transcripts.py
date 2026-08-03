#!/usr/bin/env python3
"""
Transcript dedup — collapses Teams' incremental caption refinements.

Teams finalizes a live caption over several updates, so the same utterance lands
as a few near-duplicate consecutive segments ("Yeah because until we have the so"
→ "Yeah, because until we have the. So this is technically"). This keeps the most
complete version of each progressive group and drops the partials.

Non-destructive: writes <file>.clean.json (and a combined summary). Never edits
the original. Run on the Mac:  ./.venv/bin/python src/insights/dedup_transcripts.py [file|--all]
"""
import json
import re
import sys
from pathlib import Path

TDIR = Path.home() / "pka" / "data" / "live_transcripts"


def _norm(t):
    return re.sub(r"[^a-z0-9 ]", "", (t or "").lower()).strip()


def _segs(d):
    return d.get("segments") or d.get("transcript") or []


def dedup_segments(segs):
    """Collapse consecutive same-speaker progressive refinements + exact dups."""
    out = []
    for s in segs:
        spk = s.get("speaker") or ""
        txt = (s.get("text") or "").strip()
        if not txt:
            continue
        n = _norm(txt)
        if not n:
            continue
        if out:
            ps, pn = out[-1]["_spk"], out[-1]["_norm"]
            # same speaker AND one text is a prefix/extension of the other → same
            # utterance being refined: keep the longer (more complete) one.
            if ps == spk and (n.startswith(pn) or pn.startswith(n) or pn in n or n in pn):
                if len(n) >= len(pn):
                    out[-1] = {**s, "_spk": spk, "_norm": n}
                continue
            # exact duplicate anywhere-adjacent
            if pn == n:
                continue
        out.append({**s, "_spk": spk, "_norm": n})
    for o in out:
        o.pop("_spk", None); o.pop("_norm", None)
    return out


def process(path: Path):
    d = json.loads(path.read_text())
    segs = _segs(d)
    cleaned = dedup_segments(segs)
    key = "segments" if "segments" in d else ("transcript" if "transcript" in d else "segments")
    d[key] = cleaned
    d["deduped"] = True
    out = path.with_suffix(".clean.json")
    out.write_text(json.dumps(d, indent=2, default=str))
    return len(segs), len(cleaned), out


def main():
    arg = sys.argv[1] if len(sys.argv) > 1 else "--all"
    files = sorted(TDIR.glob("*.json")) if arg == "--all" else [Path(arg)]
    files = [f for f in files if not f.name.endswith(".clean.json")]
    tot_in = tot_out = 0
    for f in files:
        try:
            i, o, out = process(f)
            tot_in += i; tot_out += o
            if i != o:
                print(f"{f.name}: {i} -> {o}  (-{i-o})  => {out.name}")
        except Exception as e:
            print(f"{f.name}: ERR {e}")
    print(f"\nTOTAL: {tot_in} -> {tot_out} segments ({tot_in-tot_out} duplicates removed across {len(files)} files)")


if __name__ == "__main__":
    main()
