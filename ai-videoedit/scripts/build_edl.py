#!/usr/bin/env python3
"""selections.json -> edl.json for fcpxml `generate import_edl_json`.

selections.json (written by Claude after pass 2):
{
  "title": "Kreta 2026",
  "target_seconds": 300,
  "selections": [
    {"clip": "IMG_1234", "start": 12.5, "end": 18.0, "why": "barnen hoppar i poolen"},
    ...
  ]                                   # in timeline order
}
"clip" is the manifest key (file stem). Times are source seconds.

Validates against manifest.json (clip exists, clamps to duration, flags
too-short/too-long/overlapping picks), then writes edl.json beside it and
prints a summary with total length vs target.
"""
import json
import sys
from pathlib import Path

MIN_LEN, MAX_LEN = 1.0, 20.0


def main():
    if len(sys.argv) < 2:
        sys.exit("usage: build_edl.py <work>/selections.json [--out edl.json]")
    sel_path = Path(sys.argv[1]).expanduser().resolve()
    work = sel_path.parent
    manifest = json.loads((work / "manifest.json").read_text())
    clips = manifest["clips"]
    data = json.loads(sel_path.read_text())
    out = Path(sys.argv[sys.argv.index("--out") + 1]) if "--out" in sys.argv else work / "edl.json"

    sources, ranges, warn = {}, [], []
    used = {}
    for i, s in enumerate(data["selections"]):
        key = s["clip"]
        if key not in clips:
            sys.exit(f"selection {i}: unknown clip {key!r}. Known: {', '.join(sorted(clips))}")
        c = clips[key]
        start, end = max(0.0, float(s["start"])), min(float(s["end"]), c["duration"] - 0.05)
        if end - start < MIN_LEN:
            warn.append(f"#{i} {key} {start:.1f}-{end:.1f}: only {end-start:.1f}s, skipped")
            continue
        if end - start > MAX_LEN:
            warn.append(f"#{i} {key}: {end-start:.1f}s is long for a highlight; kept")
        for (a, b, j) in used.get(key, []):
            if start < b and end > a:
                warn.append(f"#{i} {key} {start:.1f}-{end:.1f} overlaps #{j} ({a:.1f}-{b:.1f})")
        used.setdefault(key, []).append((start, end, i))
        sources[key] = c["path"]
        ranges.append({"source": key, "start": round(start, 3), "end": round(end, 3)})

    if not ranges:
        sys.exit("no usable selections")
    out.write_text(json.dumps({"sources": sources, "ranges": ranges}, indent=1))
    total = sum(r["end"] - r["start"] for r in ranges)
    tgt = data.get("target_seconds")
    print(f"wrote {out}")
    print(f"{len(ranges)} clips from {len(sources)} source files, total {total/60:.1f} min"
          + (f" (target {tgt/60:.1f} min, {100*total/tgt:.0f}%)" if tgt else ""))
    print(f"timeline fps: {manifest.get('timeline_fps', 30)}")
    for w in warn:
        print("WARN", w)


if __name__ == "__main__":
    main()
