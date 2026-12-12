#!/usr/bin/env python3
"""Add clean title cards (Basic Title) to the FCPXML, in place.

usage: add_titles.py <timeline.fcpxml> <work>/selections.json

The fcpxml MCP has no title action, so titles are written straight into the
FCPXML. They come from "titles" in selections.json:

  "titles": [
    {"at": "DJI_0101", "text": "Romsdalen", "sub": "Sommar i Norge", "duration": 5},
    {"at": "DJI_0104", "text": "Romsdalseggen"},
    ...
  ]

"at" is a SPINE CLIP NAME as fix_fcpxml.py prints it (repeats are "X b",
"X c"), so run this AFTER fix_fcpxml.py. Optional per title: "sub" (a
smaller second line), "delay" (s after the clip starts, default 1.0, which
also clears a 15-frame dissolve), "duration" (default 4.0).

Style: white Helvetica Neue Light with a soft shadow, lower left
(Position -520 -330 on a 1080p frame, scaled for other sizes), main line 72 pt
(90 pt when there is a subtitle line of 40 pt), and a 12-frame fade in/out
written as adjust-blend opacity keyframes. Each title is a connected clip on
lane 1 inside its spine clip, so it moves with that clip in Final Cut.

The preview proxy does not draw titles or opacity: say they are unverified.
Validate with the DTD afterwards (see SKILL.md step 5).
"""
import json
import re
import sys
from fractions import Fraction as F
from xml.sax.saxutils import escape

UID = ".../Titles.localized/Bumper:Opener.localized/Basic Title.localized/Basic Title.moti"


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    path, sel = sys.argv[1], sys.argv[2]
    x = open(path).read()
    titles = json.load(open(sel)).get("titles") or []
    if not titles:
        sys.exit("selections.json has no \"titles\"")
    if 'name="Basic Title"' in x and "<title " in x:
        sys.exit("titles already present: regenerate the fcpxml first (steps 4-5)")

    fd = re.search(r'<format [^>]*frameDuration="(\d+)/(\d+)s"[^>]*width="(\d+)"[^>]*height="(\d+)"', x)
    fps = F(int(fd.group(2)), int(fd.group(1))) if fd else F(25)
    w, h = (int(fd.group(3)), int(fd.group(4))) if fd else (1920, 1080)
    k = F(h, 1080)

    def ts(t):
        t = F(round(t * fps)) / fps
        return f"{t.numerator}/{t.denominator}s" if t.denominator != 1 else f"{t.numerator}s"

    def secs(s):
        return F(s.rstrip("s"))

    by_name = {t["at"]: t for t in titles}
    fade = F(12) / fps if fps >= 24 else F(1, 2)
    n, warn, seen = [0], [], set()

    def build(t, start, clipdur):
        n[0] += 1
        i = n[0]
        d, delay = F(str(t.get("duration", 4.0))), F(str(t.get("delay", 1.0)))
        if delay + d > clipdur:
            d = max(F(1), clipdur - delay)
            warn.append(f"{t['at']}: title shortened to {float(d):.1f}s to fit the clip")
        st = ('font="Helvetica Neue" fontFace="Light" shadowColor="0 0 0 0.55" '
              'shadowOffset="3 315" shadowBlurRadius="8" alignment="left"')
        sub = t.get("sub")
        big = round((90 if sub else 72) * k)
        txt = f'<text-style ref="ts{i}a">{escape(t["text"])}</text-style>'
        defs = (f'<text-style-def id="ts{i}a"><text-style {st} fontSize="{big}" '
                f'fontColor="1 1 1 1" kerning="2"/></text-style-def>')
        if sub:
            txt += f'<text-style ref="ts{i}b">&#10;{escape(sub)}</text-style>'
            defs += (f'<text-style-def id="ts{i}b"><text-style {st} fontSize="{round(40 * k)}" '
                     f'fontColor="1 1 1 0.9" kerning="1"/></text-style-def>')
        kf = (f'<keyframe time="0s" value="0"/><keyframe time="{ts(fade)}" value="1"/>'
              f'<keyframe time="{ts(d - fade)}" value="1"/><keyframe time="{ts(d)}" value="0"/>')
        pos = f"{round(-520 * k)} {round(-330 * k)}"
        return (f'\n                            <title ref="rTitle" lane="1" offset="{ts(start + delay)}" '
                f'name="{escape(t["text"], {chr(34): "&quot;"})}" start="0s" duration="{ts(d)}">'
                f'<param name="Position" key="9999/999166631/999166633/1/100/101" value="{pos}"/>'
                f'<text>{txt}</text>{defs}'
                f'<adjust-blend amount="1"><param name="amount"><keyframeAnimation>{kf}'
                f'</keyframeAnimation></param></adjust-blend></title>\n                        ')

    def rep(m):
        tag = m.group(0)
        name = re.search(r' name="([^"]+)"', tag).group(1)
        if name not in by_name or name in seen:
            return tag
        seen.add(name)
        start = secs(re.search(r' start="([^"]+)"', tag).group(1))
        dur = secs(re.search(r' duration="([^"]+)"', tag).group(1))
        return tag[:-2] + ">" + build(by_name[name], start, dur) + "</asset-clip>"

    x = re.sub(r"<asset-clip [^>]*/>", rep, x)
    for name in by_name:
        if name not in seen:
            warn.append(f"{name}: no spine clip with that name (use the names fix_fcpxml.py printed)")
    x = x.replace("    </resources>",
                  f'        <effect id="rTitle" name="Basic Title" uid="{UID}"/>\n    </resources>', 1)
    open(path, "w").write(x)
    print(f"ok: {n[0]} titles added")
    for w_ in warn:
        print("WARN", w_)


if __name__ == "__main__":
    main()
