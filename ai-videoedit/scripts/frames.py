#!/usr/bin/env python3
"""Local frame sampling for ai-videoedit. Stdlib + ffmpeg/ffprobe only.

Subcommands
  scan <folder> [--work DIR] [--interval S] [--max-frames N] [--cols 4 --rows 4]
      Probe every video in <folder>, grab one small frame every S seconds
      (fast keyframe seeking, no full decode), drop near-identical and black
      frames locally, and tile the rest into labelled contact sheets.
      Writes <work>/manifest.json and <work>/sheets/<clip>/sheet_NNN.jpg
      plus a sheet_NNN.json mapping each cell to its timestamp.

  zoom <video> <start> <end> [--work DIR] [--step 0.5]
      Dense sheet for one window, used to pick exact in/out points.
      Writes <work>/zoom/<clip>_<start>-<end>.jpg (+ .json).

  ends --work DIR
      One row per clip: first ~1 s and last ~3 s. Writes <work>/ends/ends_NNN.jpg.

  cuts <proxy.mp4> <timeline.fcpxml> [--work DIR]
      One row per spine edit of a rendered preview (-0.4/+0.1/+0.3/+0.6 s),
      plus the last 2.5 s. Writes <work>/cutcheck/cuts_NNN.jpg.

Re-running scan skips clips whose sheets already exist (resumable).
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

VIDEO_EXT = {".mov", ".mp4", ".m4v", ".mts", ".m2ts", ".avi", ".mkv"}
CELL_W, CELL_H = 480, 270
THUMB_W, THUMB_H = 16, 9
FONT = next((f for f in [
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
    "/Library/Fonts/Arial.ttf",
] if os.path.exists(f)), None)


def die(msg):
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(1)


def need_tools():
    for t in ("ffmpeg", "ffprobe"):
        if not shutil.which(t):
            die(f"{t} not found. Install with: brew install ffmpeg")


_drawtext = None


def has_drawtext():
    global _drawtext
    if _drawtext is None:
        out = subprocess.run(["ffmpeg", "-hide_banner", "-filters"],
                             capture_output=True, text=True).stdout
        _drawtext = bool(FONT) and " drawtext " in out
    return _drawtext


def probe(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json",
                        "-show_format", "-show_streams", str(path)],
                       capture_output=True, text=True)
    if r.returncode != 0:
        return None
    d = json.loads(r.stdout)
    v = next((s for s in d.get("streams", []) if s.get("codec_type") == "video"), None)
    if not v:
        return None
    a = next((s for s in d.get("streams", []) if s.get("codec_type") == "audio"), None)
    fmt = d.get("format", {})
    num, den = (v.get("avg_frame_rate") or v.get("r_frame_rate") or "0/1").split("/")
    fps = float(num) / float(den) if float(den) else 0.0
    rot = 0
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = int(sd["rotation"])
    rot = rot or int((v.get("tags") or {}).get("rotate", 0))
    w, h = int(v.get("width", 0)), int(v.get("height", 0))
    if abs(rot) in (90, 270):
        w, h = h, w
    tags = fmt.get("tags") or {}
    return {
        "duration": float(fmt.get("duration") or v.get("duration") or 0),
        "fps": round(fps, 3),
        "width": w, "height": h,
        "codec": v.get("codec_name"),
        "hdr": v.get("color_transfer") in ("arib-std-b67", "smpte2084"),
        "has_audio": a is not None,
        "creation_time": tags.get("creation_time") or (v.get("tags") or {}).get("creation_time"),
        "make": tags.get("com.apple.quicktime.make") or tags.get("make"),
        "model": tags.get("com.apple.quicktime.model") or tags.get("model"),
    }


def tonemap(hdr):
    # HLG/PQ footage (iPhone Dolby Vision) looks washed out without this.
    if not hdr:
        return ""
    return ("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,"
            "tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p,")


def label(t):
    m, s = divmod(t, 60)
    h, m = divmod(int(m), 60)
    return f"{h}\\:{m:02d}\\:{s:04.1f}" if h else f"{m:02d}\\:{s:04.1f}"


def grab(video, t, out_jpg, hdr):
    """One frame at t -> labelled jpg cell + 16x9 gray thumbnail bytes."""
    base = (f"{tonemap(hdr)}scale={CELL_W}:{CELL_H}:force_original_aspect_ratio=decrease,"
            f"pad={CELL_W}:{CELL_H}:(ow-iw)/2:(oh-ih)/2")
    if has_drawtext():
        base += (f",drawtext=fontfile='{FONT}':text='{label(t)}':x=6:y=6:fontsize=22:"
                 "fontcolor=white:box=1:boxcolor=black@0.6:boxborderw=4")
    fc = f"[0:v]split=2[x][y];[x]{base}[a];[y]scale={THUMB_W}:{THUMB_H},format=gray[b]"
    cmd = ["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.3f}", "-i", str(video),
           "-filter_complex", fc,
           "-map", "[a]", "-frames:v", "1", "-q:v", "4", str(out_jpg),
           "-map", "[b]", "-frames:v", "1", "-f", "rawvideo", "-"]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0 and hdr:  # zscale missing -> retry without tonemap
        return grab(video, t, out_jpg, False)
    if r.returncode != 0 or not out_jpg.exists():
        return None
    return r.stdout[:THUMB_W * THUMB_H]


def tile(cells, out_jpg, cols, rows):
    lst = out_jpg.with_suffix(".txt")
    lst.write_text("".join(f"file '{c}'\n" for c in cells))
    r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0",
                        "-i", str(lst), "-vf", f"tile={cols}x{rows}:padding=4:color=black",
                        "-frames:v", "1", "-q:v", "4", str(out_jpg)], capture_output=True)
    lst.unlink(missing_ok=True)
    if r.returncode != 0:
        die(f"tiling failed: {r.stderr.decode()[-400:]}")


def sample(video, times, cell_dir, hdr, jobs=6):
    cell_dir.mkdir(parents=True, exist_ok=True)

    def one(i_t):
        i, t = i_t
        p = cell_dir / f"c{i:05d}.jpg"
        return t, p, grab(video, t, p, hdr)

    with ThreadPoolExecutor(jobs) as ex:
        return [r for r in ex.map(one, enumerate(times)) if r[2] is not None]


def filter_frames(frames, diff_thr, dark_thr):
    """Drop black frames and runs of near-identical frames (static camera)."""
    kept, dropped, prev = [], {"dark": 0, "static": 0}, None
    for t, p, thumb in frames:
        mean = sum(thumb) / len(thumb)
        if mean < dark_thr:
            dropped["dark"] += 1
            continue
        if prev is not None:
            diff = sum(abs(a - b) for a, b in zip(thumb, prev)) / len(thumb)
            if diff < diff_thr:
                dropped["static"] += 1
                continue
        kept.append((t, p))
        prev = thumb
    return kept, dropped


def write_sheets(kept, out_dir, prefix, cols, rows, meta=None):
    out_dir.mkdir(parents=True, exist_ok=True)
    per = cols * rows
    sheets = []
    for n in range(0, len(kept), per):
        chunk = kept[n:n + per]
        sheet = out_dir / f"{prefix}{n // per + 1:03d}.jpg"
        tile([p for _, p in chunk], sheet, cols, rows)
        cells = [{"cell": i + 1, "row": i // cols + 1, "col": i % cols + 1, "t": round(t, 2)}
                 for i, (t, _) in enumerate(chunk)]
        sheet.with_suffix(".json").write_text(json.dumps({**(meta or {}), "cells": cells}, indent=1))
        sheets.append(str(sheet))
    return sheets


def safe(name):
    return "".join(c if c.isalnum() or c in "-_." else "_" for c in name)


def cmd_scan(a):
    folder = Path(a.folder).expanduser().resolve()
    if not folder.is_dir():
        die(f"not a folder: {folder}")
    work = Path(a.work).expanduser().resolve() if a.work else folder / "_ai_videoedit"
    work.mkdir(parents=True, exist_ok=True)
    man_path = work / "manifest.json"
    manifest = json.loads(man_path.read_text()) if man_path.exists() else {"clips": {}}
    manifest.update({"folder": str(folder), "work": str(work)})

    videos = sorted(p for p in folder.rglob("*")
                    if p.suffix.lower() in VIDEO_EXT and work not in p.parents
                    and not p.name.startswith("."))
    if not videos:
        die(f"no video files in {folder}")

    for v in videos:
        key = safe(v.stem)
        entry = manifest["clips"].get(key)
        if entry and entry.get("sheets") and all(Path(s).exists() for s in entry["sheets"]):
            print(f"= {v.name}: cached ({len(entry['sheets'])} sheets)")
            continue
        info = probe(v)
        if not info or info["duration"] <= 0:
            print(f"! {v.name}: unreadable, skipped")
            continue
        dur = info["duration"]
        interval = a.interval or max(2.0, min(10.0, dur / a.max_frames))
        times = [t / 1000 for t in range(int(min(1.0, dur / 2) * 1000), int((dur - 0.2) * 1000),
                                          int(interval * 1000))] or [dur / 2]
        cells = work / "cells" / key
        frames = sample(v, times, cells, info["hdr"], a.jobs)
        kept, dropped = filter_frames(frames, a.diff, a.dark)
        sheets = write_sheets(kept, work / "sheets" / key, "sheet_", a.cols, a.rows,
                              {"clip": key, "path": str(v)})
        manifest["clips"][key] = {**info, "path": str(v), "interval": round(interval, 2),
                                  "sampled": len(frames), "kept": len(kept),
                                  "dropped": dropped, "sheets": sheets}
        man_path.write_text(json.dumps(manifest, indent=1))
        print(f"+ {v.name}: {dur/60:.1f} min, {info['width']}x{info['height']}@{info['fps']}"
              f"{' HDR' if info['hdr'] else ''}, every {interval:.1f}s -> "
              f"{len(kept)}/{len(frames)} frames kept, {len(sheets)} sheets")

    fps_votes = {}
    for c in manifest["clips"].values():
        fps_votes[c["fps"]] = fps_votes.get(c["fps"], 0) + c["duration"]
    manifest["timeline_fps"] = max(fps_votes, key=fps_votes.get) if fps_votes else 30
    manifest["total_minutes"] = round(sum(c["duration"] for c in manifest["clips"].values()) / 60, 1)
    manifest["total_sheets"] = sum(len(c["sheets"]) for c in manifest["clips"].values())
    man_path.write_text(json.dumps(manifest, indent=1))
    print(f"\nmanifest: {man_path}\n{len(manifest['clips'])} clips, {manifest['total_minutes']} min, "
          f"{manifest['total_sheets']} sheets, timeline fps {manifest['timeline_fps']}")


def cmd_zoom(a):
    video = Path(a.video).expanduser().resolve()
    info = probe(video) or die(f"unreadable: {video}")
    start, end = max(0.0, a.start), min(a.end, info["duration"] - 0.05)
    if end <= start:
        die("end must be after start")
    step = a.step
    n = int((end - start) / step) + 1
    if n > a.max_cells:  # keep one sheet's worth
        step = (end - start) / (a.max_cells - 1)
        n = a.max_cells
    times = [start + i * step for i in range(n)]
    work = Path(a.work).expanduser().resolve() if a.work else video.parent / "_ai_videoedit"
    tag = f"{safe(video.stem)}_{start:.1f}-{end:.1f}"
    frames = sample(video, times, work / "zoomcells" / tag, info["hdr"], a.jobs)
    kept = [(t, p) for t, p, _ in frames]
    cols = 5
    rows = -(-len(kept) // cols)
    sheets = write_sheets(kept, work / "zoom", tag + "_", cols, rows,
                          {"clip": safe(video.stem), "path": str(video), "step": round(step, 3)})
    for s in sheets:
        print(s)


def _sheet_rows(rows, out_dir, prefix, cols, per_sheet, jobs):
    """rows = [(clip, video, hdr, [t...])] -> sheets with one clip per row."""
    out_dir.mkdir(parents=True, exist_ok=True)
    sheets = []
    for n in range(0, len(rows), per_sheet):
        chunk, cells, meta = rows[n:n + per_sheet], [], []
        for r, (clip, video, hdr, times) in enumerate(chunk):
            got = {t: p for t, p, _ in sample(video, times, out_dir / "cells" / f"{prefix}{safe(clip)}", hdr, jobs)}
            for c, t in enumerate(times):
                p = got.get(t)
                if p is None:  # keep the grid aligned
                    p = out_dir / "cells" / "_blank.jpg"
                    if not p.exists():
                        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                                        f"color=black:s={CELL_W}x{CELL_H}", "-frames:v", "1", str(p)])
                cells.append(p)
                meta.append({"row": r + 1, "col": c + 1, "clip": clip, "t": round(t, 2)})
        sheet = out_dir / f"{prefix}{n // per_sheet + 1:03d}.jpg"
        tile(cells, sheet, cols, len(chunk))
        sheet.with_suffix(".json").write_text(json.dumps({"cells": meta}, indent=1))
        sheets.append(str(sheet))
    return sheets


def cmd_ends(a):
    """First ~1 s and last ~3 s of every clip: catches start/stop wobble,
    the camera being lowered, a hand or body entering frame at the end."""
    work = Path(a.work).expanduser().resolve()
    clips = json.loads((work / "manifest.json").read_text())["clips"]
    head, tail = [0.05, 0.5, 1.0], [3, 2.5, 2, 1.5, 1, 0.5, 0.15]
    rows = []
    for key, c in clips.items():
        d = c["duration"]
        times = sorted({round(min(max(0.0, t), d - 0.05), 2) for t in head + [d - x for x in tail]})
        rows.append((key, Path(c["path"]), c.get("hdr", False), times))
    for s in _sheet_rows(rows, work / "ends", "ends_", len(head) + len(tail), 6, a.jobs):
        print(s)


def cmd_cuts(a):
    """Frames around every spine edit of a rendered preview (proxy mp4), to
    check that transitions and trims only show clean picture."""
    import re
    from fractions import Fraction as F
    xml = Path(a.fcpxml).expanduser().read_text(encoding="utf-8")
    spine = re.search(r"<spine>(.*)</spine>", xml, re.S).group(1)
    # primary-storyline items only: connected clips carry lane= and local time
    offs = sorted({F(re.search(r'\boffset="([^"]+)"', t).group(1).rstrip("s"))
                   for t in re.findall(r'<(?:asset-clip|clip|video|ref-clip|gap|sync-clip|mc-clip)\b[^>]*>', spine)
                   if "lane=" not in t and "offset=" in t})
    proxy = Path(a.proxy).expanduser().resolve()
    info = probe(proxy) or die(f"unreadable: {proxy}")
    d = info["duration"]
    rows = []
    for o in offs:
        o = float(o)
        times = [round(min(max(0.0, o + x), d - 0.05), 2) for x in (-0.4, 0.1, 0.3, 0.6)]
        rows.append((f"cut_{o:07.2f}", proxy, False, times))
    rows.append(("end", proxy, False, [round(max(0.0, d - x), 2) for x in (2.5, 1.5, 0.6, 0.1)]))
    work = Path(a.work).expanduser().resolve() if a.work else proxy.parent
    for s in _sheet_rows(rows, work / "cutcheck", "cuts_", 4, 6, a.jobs):
        print(s)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan")
    s.add_argument("folder")
    s.add_argument("--work")
    s.add_argument("--interval", type=float, help="seconds between frames (default adaptive 2-10s)")
    s.add_argument("--max-frames", type=int, default=360, help="target frames per clip for adaptive interval")
    s.add_argument("--cols", type=int, default=4)
    s.add_argument("--rows", type=int, default=4)
    s.add_argument("--diff", type=float, default=3.0, help="mean 0-255 gray diff below which a frame counts as static")
    s.add_argument("--dark", type=float, default=12.0, help="mean luma below which a frame counts as black")
    s.add_argument("--jobs", type=int, default=6)
    s.set_defaults(fn=cmd_scan)
    z = sub.add_parser("zoom")
    z.add_argument("video")
    z.add_argument("start", type=float)
    z.add_argument("end", type=float)
    z.add_argument("--work")
    z.add_argument("--step", type=float, default=0.5)
    z.add_argument("--max-cells", type=int, default=20)
    z.add_argument("--jobs", type=int, default=6)
    z.set_defaults(fn=cmd_zoom)
    e = sub.add_parser("ends")
    e.add_argument("--work", required=True)
    e.add_argument("--jobs", type=int, default=6)
    e.set_defaults(fn=cmd_ends)
    c = sub.add_parser("cuts")
    c.add_argument("proxy")
    c.add_argument("fcpxml")
    c.add_argument("--work")
    c.add_argument("--jobs", type=int, default=6)
    c.set_defaults(fn=cmd_cuts)
    a = ap.parse_args()
    need_tools()
    a.fn(a)


if __name__ == "__main__":
    main()
