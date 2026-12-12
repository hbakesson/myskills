#!/usr/bin/env python3
"""Post-process the FCPXML written by fcpxml `generate import_edl_json`.

usage: fix_fcpxml.py <timeline.fcpxml> <work>/manifest.json
                     [--dissolve "NAME:FRAMES" ...] [--fade-in FRAMES]
                     [--fade-out FRAMES] [--keep-format]

Fixes, in place:
  1. Asset durations. import_edl_json writes each asset's duration as the last
     second the edit uses, so every clip appears to have NO media after its
     out-point and validate_timeline reports "tail has 0f" for any transition.
     They are reset to the real media length from manifest.json.
  2. Timeline format. import_edl_json authors a 1920x1080 sequence even for 4K
     footage. The format is set to the footage's resolution at the manifest's
     timeline_fps (skip with --keep-format).
  3. Unique clip names. Several shots from one source all get the source name,
     and edit add_transition addresses clips by name, so it can only ever hit
     the first. Repeats become "C0446 b", "C0446 c", ...
  4. Cross dissolves (optional). --dissolve "C0450:15" puts a 15-frame dissolve
     before the spine clip named C0450 (names after step 3). Written the same
     way edit add_transition writes them: transition offset = the cut, and the
     dissolve consumes FRAMES of the OUTGOING clip's media after its out-point.
     So that much clean footage must exist after the previous shot's out-point.
     Durations are whole frames (12/25s, never 1/2s = 12.5 frames).
  5. Fade from / to black (optional). --fade-in 25 puts Final Cut's
     "Dissolves > Fade To Color" transition (colour black, its default) at the
     very start of the spine, so the film fades up from black; --fade-out 38
     puts one after the last clip, so it fades to black. They overlap the first
     and last clip themselves, so no extra media is needed.

Prints the sequence duration in seconds (use it to size a music bed, etc.).
Run validate_timeline afterwards.
"""
import json
import re
import sys
from fractions import Fraction as F

DISSOLVE_UID = "FxPlug:4731E73A-8DAC-4113-9A30-AE85B1761265"
FADE_COLOR_UID = "FxPlug:F779C565-486D-4633-8035-0374B4DB8F5C"   # Dissolves > Fade To Color


def fmt(x):
    x = F(x)
    return f"{x.numerator}/{x.denominator}s" if x.denominator != 1 else f"{x.numerator}s"


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    path, manifest = sys.argv[1], json.load(open(sys.argv[2]))
    clips, fps = manifest["clips"], F(str(manifest.get("timeline_fps", 25))).limit_denominator(1001)
    frame = 1 / fps
    dissolves = {}
    for i, a in enumerate(sys.argv):
        if a == "--dissolve":
            name, n = sys.argv[i + 1].rsplit(":", 1)
            dissolves[name] = int(n)
    fade_in = int(sys.argv[sys.argv.index("--fade-in") + 1]) if "--fade-in" in sys.argv else 0
    fade_out = int(sys.argv[sys.argv.index("--fade-out") + 1]) if "--fade-out" in sys.argv else 0
    s = open(path, encoding="utf-8").read()

    # 1. real asset durations (whole frames, rounded down)
    def fix_asset(m):
        tag = m.group(0)
        name = re.search(r'name="([^"]+)"', tag).group(1)
        if name not in clips:
            return tag
        n = int(F(str(clips[name]["duration"])) / frame)
        return re.sub(r'duration="[^"]+"', f'duration="{fmt(n * frame)}"', tag, count=1)
    s = re.sub(r"<asset [^>]*>", fix_asset, s)

    # 2. sequence format = footage resolution
    if "--keep-format" not in sys.argv:
        res = {}
        for c in clips.values():
            res[(c["width"], c["height"])] = res.get((c["width"], c["height"]), 0) + c["duration"]
        w, h = max(res, key=res.get)
        fid = re.search(r'<sequence [^>]*format="([^"]+)"', s).group(1)
        s = re.sub(rf'<format id="{fid}"[^>]*/>',
                   f'<format id="{fid}" name="FFVideoFormat{h}p{round(float(fps))}" '
                   f'frameDuration="{fmt(frame)}" width="{w}" height="{h}"/>', s)

    # 3. unique spine clip names
    seen = {}
    def uniq(m):
        tag, name = m.group(0), m.group(1)
        seen[name] = seen.get(name, 0) + 1
        if seen[name] == 1:
            return tag
        return tag.replace(f'name="{name}"', f'name="{name} {chr(96 + seen[name])}"', 1)
    spine = re.search(r"<spine>.*</spine>", s, re.S)
    body = re.sub(r'<asset-clip [^>]*name="([^"]+)"[^>]*>', uniq, spine.group(0))

    # 4. dissolves
    if dissolves:
        if "Cross Dissolve" not in s[:spine.start()]:
            s = s.replace("</resources>", f'    <effect id="r_dissolve" name="Cross Dissolve" uid="{DISSOLVE_UID}"/>\n'
                                          "    </resources>", 1)
            spine = re.search(r"<spine>.*</spine>", s, re.S)
        ref = re.search(r'<effect id="([^"]+)" name="Cross Dissolve"', s).group(1)
        done = set()

        def add(m):
            ind, tag = m.group(1), m.group(2)
            name = re.search(r'name="([^"]+)"', tag).group(1)
            if name not in dissolves or name in done:
                return m.group(0)
            done.add(name)
            off = re.search(r'offset="([^"]+)"', tag).group(1)
            return (f'{ind}<transition name="Cross Dissolve" offset="{off}" duration="{fmt(dissolves[name] * frame)}">\n'
                    f'{ind}    <filter-video ref="{ref}" name="Cross Dissolve"/>\n{ind}</transition>\n{ind}{tag}')
        body = re.sub(r"(?m)^([ \t]*)(<asset-clip [^>]*>)", add, body)
        missing = set(dissolves) - done
        if missing:
            print("WARN no spine clip named: " + ", ".join(sorted(missing)), file=sys.stderr)

    # 5. fade from / to black with Fade To Color
    if fade_in or fade_out:
        if 'name="Fade To Color"' not in s[:spine.start()]:
            s = s.replace("</resources>", f'    <effect id="r_fadecolor" name="Fade To Color" uid="{FADE_COLOR_UID}"/>\n'
                                          "    </resources>", 1)
            spine = re.search(r"<spine>.*</spine>", s, re.S)
        ind = re.search(r"(?m)^([ \t]*)<asset-clip ", body).group(1)

        def fade(off, n):
            return (f'{ind}<transition name="Fade To Color" offset="{fmt(off)}" duration="{fmt(n * frame)}">\n'
                    f'{ind}    <filter-video ref="r_fadecolor" name="Fade To Color"/>\n{ind}</transition>\n')
        seq_end = F(re.search(r'<sequence [^>]*duration="([^"]+)"', s).group(1).rstrip("s"))
        if fade_in:
            body = re.sub(r"(?m)^([ \t]*)(?=<(asset-clip|transition) )", lambda m: fade(0, fade_in) + m.group(1), body, count=1)
        if fade_out:
            body = re.sub(r"\n([ \t]*)</spine>", lambda m: "\n" + fade(seq_end - fade_out * frame, fade_out).rstrip("\n")
                          + "\n" + m.group(1) + "</spine>", body, count=1)
    s = s[:spine.start()] + body + s[spine.end():]

    open(path, "w", encoding="utf-8").write(s)
    seq = re.search(r'<sequence [^>]*duration="([^"]+)"', s).group(1)
    names = re.findall(r'<asset-clip [^>]*name="([^"]+)"', body)
    print(f"ok: {len(names)} spine clips, {len(dissolves)} dissolves requested, "
          f"fade in {fade_in}f / out {fade_out}f, "
          f"sequence {float(F(seq.rstrip('s'))):.2f}s")
    print("spine:", ", ".join(names))


if __name__ == "__main__":
    main()
