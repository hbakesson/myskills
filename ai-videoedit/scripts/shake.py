#!/usr/bin/env python3
"""Measure camera shake so shaky footage can be cut objectively.

usage: shake.py <work> [--whole] [--thr 0.4]

Decodes each range at 192x108 gray, 25 fps, estimates the global translation
between consecutive frames by phase correlation, and splits it into
  jit  high-frequency shake (motion minus its 7-frame moving average)
  pan  smooth camera movement
both in % of frame width per frame, reported per 0.5 s window.

Ranges: the shots in <work>/selections.json (default), or every whole clip in
<work>/manifest.json with --whole (use this in "remove only the bad parts" mode,
before choosing ranges).

Rough scale (Sony 4K, handheld vs tripod):
  0.0        tripod / locked off
  0.1-0.2    steady hand, fine
  0.3        visible handheld wobble (only matters if it lasts for seconds)
  >=0.5      shaky: cut it, or start/end the shot outside it
A whip pan shows as high `pan` and usually high `jit`; motion blur from it
must also be checked visually with frames.py zoom.

Writes <work>/shake.json and prints one line per range plus the windows
whose jit >= --thr. Needs numpy (not in the macOS system Python):
  python3 -m venv <scratch>/venv && <scratch>/venv/bin/pip install numpy
  <scratch>/venv/bin/python shake.py <work>
"""
import json
import subprocess
import sys
from pathlib import Path

try:
    import numpy as np
except ImportError:
    sys.exit("numpy missing. Create a venv: python3 -m venv <scratch>/venv && "
             "<scratch>/venv/bin/pip install numpy, then run this script with <scratch>/venv/bin/python")

W, H, FPS = 192, 108, 25


def frames(path, t0, t1):
    """Stream small gray frames (constant memory, fine for long GoPro takes)."""
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{t0:.3f}", "-i", str(path), "-t", f"{t1 - t0:.3f}",
           "-vf", f"scale={W}:{H},format=gray", "-r", str(FPS), "-f", "rawvideo", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    size = W * H
    while True:
        b = p.stdout.read(size)
        if len(b) < size:
            break
        yield np.frombuffer(b, np.uint8).reshape(H, W).astype(np.float32)
    p.wait()


def main():
    work = Path(sys.argv[1]).expanduser().resolve()
    whole = "--whole" in sys.argv
    thr = float(sys.argv[sys.argv.index("--thr") + 1]) if "--thr" in sys.argv else 0.4
    man = json.loads((work / "manifest.json").read_text())["clips"]
    if whole:
        ranges = [{"clip": k, "start": 0.0, "end": c["duration"]} for k, c in man.items()]
    else:
        ranges = json.loads((work / "selections.json").read_text())["selections"]

    win = np.outer(np.hanning(H), np.hanning(W)).astype(np.float32)
    out = []
    for i, r in enumerate(ranges):
        d, prev = [], None
        for fr in frames(man[r["clip"]]["path"], float(r["start"]), float(r["end"])):
            cur = np.fft.fft2(fr * win)
            if prev is None:
                prev = cur
                continue
            R, prev = cur * np.conj(prev), cur
            R /= np.abs(R) + 1e-9
            c = np.fft.ifft2(R).real
            y, x = np.unravel_index(np.argmax(c), c.shape)
            d.append((x - W if x > W // 2 else x, y - H if y > H // 2 else y))
        if len(d) < 2:
            continue
        d = np.array(d, float) * (100.0 / W)
        k = 7
        sm = np.vstack([np.convolve(d[:, j], np.ones(k) / k, mode="same") for j in range(2)]).T
        jit = np.linalg.norm(d - sm, axis=1)
        pan = np.linalg.norm(sm, axis=1)
        n = FPS // 2
        wins = [{"t0": round(float(r["start"]) + w0 / FPS, 2),
                 "t1": round(float(r["start"]) + min(w0 + n, len(jit)) / FPS, 2),
                 "jit": round(float(np.sqrt(np.mean(jit[w0:w0 + n] ** 2))), 2),
                 "pan": round(float(np.mean(pan[w0:w0 + n])), 2)} for w0 in range(0, len(jit), n)]
        mean = float(np.mean([w["jit"] for w in wins]))
        bad = [w for w in wins if w["jit"] >= thr]
        out.append({"i": i, "clip": r["clip"], "start": r["start"], "end": r["end"],
                    "mean_jit": round(mean, 2), "windows": wins})
        flag = "SHAKY" if mean >= 0.25 else ("check" if bad else "ok")
        print(f"#{i:2d} {r['clip']} {float(r['start']):6.2f}-{float(r['end']):6.2f}  mean {mean:.2f}  {flag}"
              + ("  >=thr: " + ", ".join(f"{w['t0']:.1f}-{w['t1']:.1f}({w['jit']})" for w in bad) if bad else ""),
              flush=True)
    (work / "shake.json").write_text(json.dumps(out, indent=0))
    print(f"\nwrote {work / 'shake.json'}")


if __name__ == "__main__":
    main()
