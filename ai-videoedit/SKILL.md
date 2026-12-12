---
name: ai-videoedit
description: Turn a folder of raw video files (4K holiday/vacation footage from iPhone, GoPro or camera) into a highlight film on an editable Final Cut Pro timeline. Claude samples frames locally with ffmpeg, judges scenes visually in two passes (coarse scan, then dense zoom for exact in/out points), measures camera shake, picks and orders the best sequences to a target length (or keeps everything except the bad parts), and builds the timeline through the local fcpxml MCP server. Use whenever the user gives a folder or path of video clips and wants a highlight reel, holiday film, "semesterfilm", montage, best-of, "pick the best parts" or "remove the bad/shaky parts", even if they don't mention Final Cut or say "ai_videoedit".
---

# ai-videoedit: folder of clips → highlight film in Final Cut Pro

Input: a path to a folder of video files, plus (optional) target length, title, mood or things the user especially wants included. Talk to the user in their language (often Swedish).

Done means: a timeline is in Final Cut Pro (push_to_fcp says "Imported into Final Cut Pro", or `list_fcp_libraries` shows the project afterwards), or you have said plainly why it is not. Also report the edl/fcpxml paths, the total length, and a short list of the chosen shots.

## Why it is built this way

Claude cannot watch a video file. It can look at pictures. So a local script pulls small frames out of the clips and tiles 16 of them into one **contact sheet**. One sheet costs about as much as a single image, which is what lets an hour of footage fit inside a Claude Pro budget. The local script also drops black frames and runs of near-identical frames (a GoPro sitting on a table) before Claude sees anything. Pass 1 decides *what* is worth keeping. Pass 2 zooms in only on those moments to decide *exactly where* to cut. Shake cannot be judged reliably from stills, so a second local script measures it numerically. The cut list then goes to the fcpxml MCP as an `edl.json`. The MCP authors a real FCPXML that references the original 4K files, so nothing is re-encoded and the edit stays fully adjustable in Final Cut.

Scripts: `<skill>` below = `~/.claude/skills/ai-videoedit`. Run them with `python3` (shake.py needs numpy, see step 3b).

## 0. Preflight

- `which ffmpeg ffprobe`: if they are missing, ask the user's OK to run `brew install ffmpeg` (Homebrew's build includes zscale for iPhone HDR tone-mapping).
- Confirm the folder exists and holds video files. List durations (`ffprobe`) so you know how much material there is.
- **Pick the mode** from what the user says:
  - *Highlight* (default): a target length. If none was given, choose one and say it: about 3–5 min per hour of material, capped at 15 min. For very little material (under ~15 min) that rule gives something uselessly short. Choose roughly a third to half instead.
  - *Keep everything good* ("ta bara bort dåliga sekvenser", "only remove the bad parts", "make it as good as possible"): there is no target. Keep every usable second, and remove only what is bad: shake, blur, the lens covered by a body or sweater, whip pans, start/stop wobble, accidental clips under ~1 s. Each shot can then be long (20–45 s is fine). build_edl.py's "long for a highlight" WARNs are expected.
  Ask only if something is truly ambiguous. Don't hold up the scan with questions.
- **Ask about music, always, once**: "Ska jag lägga in musik? Har du ett eget spår, eller ska jag leta upp fri musik i en viss stil (t.ex. klassiskt, lugnt, Peer Gynt-känsla)?" Ask it while the scan runs in the background, so it costs no time. The answer is used in step 5.4. "Nej" means no music, and don't ask again.
- Work dir: the fcpxml server refuses output paths outside `FCP_PROJECTS_DIR` (here `~/Movies`). If the footage is not under `~/Movies` (a NAS mount like `/mnt/synology/...`, an external drive), use `--work ~/Movies/<name>/_ai_videoedit` from the start.

## 1. Scan (local, no Claude tokens)

```bash
python3 <skill>/scripts/frames.py scan "<folder>" --work "<work>"
```

This writes `manifest.json` (duration, fps, resolution, HDR, creation_time, camera model per clip) and `sheets/<clip>/sheet_NNN.jpg`, each with a `.json` that maps cell → timestamp. The sampling interval adapts: 2–10 s, about 360 frames per clip at most. Use `--interval 5` to force a fixed interval. The scan is resumable: clips that already have sheets are skipped. It takes a while on long 4K files, so run it in the background for big folders and tell the user roughly how long to expect.

If ffmpeg has no `drawtext` filter (some builds lack it), the cells carry **no timestamp label**. Read the times from the sheet's `.json`. At a fixed interval, cell *i* is `t = t0 + (i-1)·interval`.

Read the summary. Note the total sheets. If there are more than about 150, tell the user that the run uses a noticeable share of a Pro session, and offer to do it in batches (one day or subfolder at a time). The work is saved to disk, so a batch can resume in a later session.

## 2. Pass 1: coarse judgement

Process clips in chronological order (by `creation_time`, falling back to filename). For each clip, Read its sheets. Cells are numbered row-major (1–16). Judge them as an editor would:

- **Keep-worthy**: faces and expressions, people interacting, action peaks (a jump, a wave, a toast), strong landscapes or light (golden hour, a view opening up), establishing shots of new places, details that tell the story (food, signs, tickets).
- **Reject**: blur and shake, pocket or ground shots, the lens covered (often the camera person's own sweater or back when walking behind someone), empty transitions, near-duplicates of a better moment, accidental recordings.

After each clip, append its candidates to `<work>/candidates.json` right away. This saves the work if the session stops, so don't hold it in memory until the end:

```json
{"IMG_1234": [{"t0": 40, "t1": 55, "score": 4, "tags": ["barn", "pool", "action"], "note": "hopp i poolen, skratt"}]}
```

Scores: 5 = must have, 4 = strong, 3 = filler or b-roll, 2 or lower = leave out. `t0`/`t1` is a rough window from neighbouring cells. In keep-everything mode, note instead the *bad* windows per clip. Those are what pass 2 zooms on.

## 3. Pass 2: exact cuts

Highlight mode, budget first: target seconds ÷ about 4 s per shot gives a rough shot count. Take the best candidates (5s first, then 4s, using 3s for variety and transitions), aiming for about 1.3× the needed count so you have room to drop some. For each one, or in keep-everything mode around each bad window:

```bash
python3 <skill>/scripts/frames.py zoom "<video path>" <t0-2> <t1+2> --step 0.5 --work "<work>"
```

Also check every clip's start and end in one go. Camera start/stop wobble, a hand or body entering frame, and the camera being lowered all hide there:

```bash
python3 <skill>/scripts/frames.py ends --work "<work>"
```

Each row of the sheet is one clip: the frames at 0.05/0.5/1.0 s and at end−3 … end−0.15 s.

Read the sheets and choose `start`/`end`:

- Start on a stable, composed frame, never mid whip-pan. End before the camera swings away.
- Let action complete (the jump lands, the wave breaks). Length is usually 2–6 s, and up to about 10 s for something truly special or for scenery that needs to breathe.
- If audio matters (someone speaking or singing a birthday song), keep the whole phrase and say that it is a "keep audio" shot.
- When a bad stretch sits in the middle of a good take, split it into two shots. The jump between them gets a short dissolve in step 5, so leave clean footage after the first shot's out-point (see "transition tails" in step 5).

### 3b. Measure shake (always)

Stills hide shake. Measure it once the ranges are chosen, and also over whole clips in keep-everything mode:

```bash
python3 -m venv <scratch>/venv && <scratch>/venv/bin/pip install numpy   # once; macOS system python has no numpy
<scratch>/venv/bin/python <skill>/scripts/shake.py "<work>"            # the shots in selections.json
<scratch>/venv/bin/python <skill>/scripts/shake.py "<work>" --whole    # every clip, start to end
```

It prints the mean jitter per shot (% of frame width per frame) and every 0.5 s window at or above `--thr` (default 0.4). Tripod footage reads 0.0. A steady hand reads 0.1–0.2. A shot flagged `SHAKY` (mean ≥ 0.25, i.e. handheld wobble throughout) goes out when the user asked for shaky clips to be removed. A single `check` window means move the in/out point past it, or split around it. Confirm each flagged window visually with `zoom --step 0.25` before cutting, and tell the user which shots were dropped as shaky, so they can ask for one back (Final Cut's stabilization is the alternative). Re-run shake.py after changing selections: a trim can leave a jolt in the last half second.

## 4. Build the story

Order chronologically by default. A holiday film reads as a journey. Within that order:

- Open with a strong establishing or arrival shot and close on a calm, emotional or sunset shot.
- Alternate wide/close and calm/active. Avoid two consecutive shots from the same clip unless it's a sequence.
- Keep each day or location in balance so one long clip doesn't dominate.
- Highlight mode: land within ±10 % of the target.

Write `<work>/selections.json` (format in the build_edl.py docstring: `clip` = manifest key, source seconds, a `why` per shot), then:

```bash
python3 <skill>/scripts/build_edl.py "<work>/selections.json"
```

Fix any WARN lines that matter (overlaps, being off target) and re-run. Before a revision, keep the previous file (`selections_v1.json`).

## 5. Timeline in Final Cut via the fcpxml MCP

Every call is `<tool>` with `{"action": ..., "args": {...}}`. Each write returns a `sha256`. Pass it back as `expected_sha256` on the next write *to that same file*. For import_edl_json, the hash check applies to the input edl.json, so leave it out there.

1. `mcp__fcpxml__generate` `import_edl_json` with `{"filepath": "<work>/edl.json", "output_path": "<work>/<title>.fcpxml", "fps": <manifest.timeline_fps>, "name": "<title>"}`. If it reports missing media, stop and fix the paths. "Timecode not used … Sony XAVC" notes are expected and harmless: source seconds stay correct.
2. **Always** post-process the result. import_edl_json writes asset durations as the last second used (so every transition looks handle-less), a 1080p sequence for 4K footage, and identical names for shots from one source:
   ```bash
   python3 <skill>/scripts/fix_fcpxml.py "<work>/<title>.fcpxml" "<work>/manifest.json" \
       --dissolve "C0450:15" --dissolve "C0446 b:12" ... --fade-in 25 --fade-out 50
   ```
   It prints the spine clip names. Repeats of a source become `"<name> b"`, `"<name> c"`, and those are the names `--dissolve` takes. Use this instead of `edit add_transition`, which cannot address repeated names and refuses on the bogus handles. Then run `mcp__fcpxml__diagnose` `validate_timeline`.
   - **Always fade from and to black**: `--fade-in 25 --fade-out 50` puts Final Cut's own *Dissolves > Fade To Color* transition (black, `FxPlug:F779C565-486D-4633-8035-0374B4DB8F5C`) at the very start of the spine (1 s up from black) and after the last clip (2 s down to black). They overlap the first and last clip, so they need no extra media, and they show in the Transitions browser as normal, adjustable transitions. Keep the opening title's `delay` ≥ 1 s so it appears after the fade-up.
   - Dissolves: ~15 frames between days or locations, ~12 frames to hide a jump where a bad stretch was cut out of one take. Keep plain cuts between shots of one scene.
   - **Transition tails**: a dissolve here consumes its full length of the *outgoing* shot's media after its out-point. That media must exist (validate_timeline reports `tail needs Nf, has Mf`) and must be clean. If the cut-out sweater, blur or whip pan starts within ~0.5 s after the out-point, it shows ghosted through the dissolve, so pull the out-point earlier. A shot that ends at the end of its file, or a clip under ~2 s, gets plain cuts.
   - If you edit the FCPXML by hand, validate it against Final Cut's own DTD. Its path has spaces, which xmllint cannot resolve, so copy it first:
     `cp "/Applications/<Final Cut app>.app/Contents/Frameworks/Interchange.framework/Versions/A/Resources/FCPXMLv1_13.dtd" <scratch>/ && xmllint --noout --dtdvalid <scratch>/FCPXMLv1_13.dtd "<file>"`. Durations must be whole frames (`12/25s`, never `1/2s`). After a trim, every later spine offset shifts, so it is usually simpler to change selections.json and regenerate steps 4→5.
3. **Title cards** (when the user asks for text, titles or "textskyltar", or wants a "finished" film). The fcpxml MCP has no title action, so `add_titles.py` writes them into the FCPXML. Propose the texts first and get the user's OK on them. A good set is a film title with a subtitle on the opening shot, then one short card per new place or day (e.g. "Romsdalseggen", "Dag 2"), and the last location's name on the closing shot. Use names you can read in the footage (signs, buildings), and say which ones are guesses. Put them in `selections.json`:
   ```json
   "titles": [{"at": "DJI_0101", "text": "Romsdalen", "sub": "Sommar i Norge", "duration": 5},
              {"at": "DJI_0104", "text": "Romsdalseggen"}]
   ```
   `at` is a spine clip name as fix_fcpxml.py printed it. Optional fields are `sub`, `delay` (default 1.0 s, which clears a dissolve) and `duration` (default 4 s). Run the script after fix_fcpxml.py, then validate against the DTD (below) and run validate_timeline:
   ```bash
   python3 <skill>/scripts/add_titles.py "<work>/<title>.fcpxml" "<work>/selections.json"
   ```
   The style is white Helvetica Neue Light with a soft shadow, lower left, with a 12-frame fade in and out (adjust-blend opacity keyframes). It lands on lane 1 as a connected Basic Title, so it is fully editable in Final Cut. The script refuses a file that already has titles, so regenerate from step 1 after any change. Every re-run of steps 1–2 drops the titles, so re-run add_titles.py too. The proxy cannot show titles, so tell the user to check placement and size in Final Cut.
4. **Music** (as answered in preflight; if it was never asked, ask now before the preview render). The sources, in order of preference:
   - The user's own track: use it as it is.
   - A style or piece the user names ("som Peer Gynt"): look for a free recording of that piece or something in that style. Musopen recordings on Wikimedia Commons or IMSLP are a good source. Check the license on the file's page (Public domain, CC0 or CC BY). Ask the user's OK before downloading, and give the file name, source and size when you ask. Old compositions are free, but the recording usually is not, so never use a commercial recording. Save it to `<work>/music/`, and tell the user what credit to give in the end titles (e.g. CC BY: orchestra / Musopen).
   - Final Cut cannot read `.ogg`. Build a bed of exactly the sequence length (fix_fcpxml.py prints it) as AAC `.m4a` at 48 kHz. A track longer than the film is trimmed, with a 5 s fade-out. A shorter track crossfades (4 s) into its own opening again:
     ```bash
     ffmpeg -i in.ogg -i in.ogg -filter_complex "[1:a]atrim=0:<missing+4>,asetpts=PTS-STARTPTS[b];[0:a][b]acrossfade=d=4,atrim=0:<seq>,afade=t=in:d=0.5,afade=t=out:st=<seq-5>:d=5,aresample=48000[o]" -map "[o]" -c:a aac -b:a 256k <work>/music/<name>_bed.m4a
     ```
   - Attach it with `mcp__fcpxml__edit` `add_audio` (`{"filepath", "src", "output_path"}`; it spans the whole timeline as a connected clip with role music). Then lower the camera audio so it reads as ambience: add `<adjust-volume amount="-20dB"/>` as the first child of every spine `asset-clip` (not the music clip), and validate with the DTD. Measure the proxy's loudness after the render (`ffmpeg -i <proxy> -af ebur128=framelog=quiet -f null -`) and report it. You cannot hear the result, so ask the user to listen to the music, its loop point and the mix.
   - Music added after a version was already pushed goes out as `<title> v2`. Rename the project (name and a new uid) in the FCPXML.
   - `mcp__fcpxml__diagnose` `detect_beats` can then guide trims onto the beat.
5. Look before you ship: `mcp__fcpxml__preview` `preview_render` with `burn_in: true`. It often moves to the background on 4K/NAS media, so wait for its notification. A render that matches the current hash is what unlocks push. Then check every edit in the proxy on one or two sheets:
   ```bash
   python3 <skill>/scripts/frames.py cuts "<proxy.mp4 from the render>" "<timeline.fcpxml>" --work <scratch>
   ```
   One row per edit (−0.4/+0.1/+0.3/+0.6 s) plus the last 2.5 s. Look for ghosting of cut-out material in dissolves, a stray body at the frame edge on a first frame, and the camera swinging away at the end. The proxy does **not** draw titles or opacity keyframes (`adjust-blend`). Say those are unverified rather than claiming they look right.
6. Push: `mcp__fcpxml__deliver` `list_fcp_libraries`, then `push_to_fcp` with `library_location` (and `verify_timeout` ~180 for NAS media). Never guess the library: ask when several are open. If **no library exists at all**, create `~/Movies/<title>.fcpbundle` (nothing is overwritten; media stays linked, not copied) and say so. Never pass `confirm_unreviewed=true` yourself. For failures (Automation -1743, NOT VERIFIED, modal dialogs), read the MCP resource `skill://push-to-final-cut/SKILL.md` and follow it. Known quirks:
   - `allow_launch` can fail with an osascript error when the app has another name (e.g. "Final Cut Pro Creator Studio.app"). Launch it with `open -a "<name>"` (check `ls /Applications | grep -i final`), wait for the process, then push.
   - `ImportNotObservedError` after the timeout often just means the import of large NAS media took longer than verification. Run `list_fcp_libraries` before doing anything else. If the project is listed, it landed. Report both facts word for word, and don't retry the push (that would duplicate it).
   - Push a revision under a new project name (`<title> v2`). The earlier version stays for comparison, and a name collision would make verification meaningless.

## 6. Report

Give a short summary: the film's length vs target (or "everything usable kept") and the number of shots, then a table with columns # | clip | in–out | why. List what was removed and why (shaky, lens covered, whip pan), so the user can ask for something back. Add the paths to `selections.json`, `edl.json` and the `.fcpxml`, and the push result word for word. State plainly anything you could not check (titles, opacity, audio you cannot hear). Offer to iterate. Typical changes ("shorter", "more of the kids", "drop day 2", "calmer pace", "remove shaky clips") only need edits to `selections.json` followed by steps 3b–5 again. `candidates.json` already holds the alternatives, so no re-scan is needed.

## Footage notes

- **iPhone**: often HEVC 10-bit HDR (HLG/Dolby Vision). frames.py tone-maps for judging. Final Cut handles the originals. Portrait clips appear letterboxed in the sheets. Mention them, because they show pillarboxed on a 16:9 timeline.
- **GoPro**: long continuous takes with a lot of static or near-duplicate time, which the local filter removes. Watch for fisheye horizon tilt and water drops on the lens. `.LRV`/`.THM` proxies are ignored by the scan.
- **Sony XAVC (.MP4, C0001…)**: 4K 25p at a high bitrate (about 1 GB/min), so short clips are big files. Embedded timecode is ignored by import (correct for Final Cut). Clips under ~1.5 s are usually accidental presses. Mixing tripod shots and handheld walk-ins is common, which is exactly what shake.py separates.
- **Mixed frame rates**: the timeline uses the fps that covers the most footage (`manifest.timeline_fps`). 60 fps clips play at normal speed. Slow motion is a later Final Cut choice.
