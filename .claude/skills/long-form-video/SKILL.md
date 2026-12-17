---
name: "Long-Form Video"
description: "Make a 5–8 minute 16:9 Arabic Tokyo 503 video (any pillar) end to end on free tools: plan.json script, edge-tts Saudi voice, SDXS AI stills on CPU (Blender fallback), stable-ts word-timed captions, Ken Burns assembly with HarfBuzz captions, ducked music, two-pass -14 LUFS, SRT, QA, Arabic report. Use when the owner asks for «مقطع طويل» / «مقاطع طويله» / a YouTube long video, or to redo one."
---

# Long-Form Video (5–8 min, 1920×1080)

Proven on 2026-12-16 (v2, SDXS + stable-ts): itachi 6:36 (27 scenes), gta6 5:37 (22) and garden 5:19 (21). Every scene was
aligned, loudness was -14.3/-14.4 LUFS, and there was no fake lettering on the contact sheets. Whole batch: images about 3 min,
align and assembly about 10 min. The v1 Blender batch took about 75 min.

## Run order that worked (copy this)
1. Write `plan.json` for each video, then run `voice.py`, which is fast and network-bound.
2. Make the **SDXS images one video after another** in the foreground (`timeout 400 … sdxs_images.py`). They share the CPU, so
   running them in parallel gains nothing.
3. Build a **contact sheet per video and look at it** before going on.
4. Run **align and assemble for all videos in parallel**, one subshell each `( align.py; assemble.py ) &`, then `wait`. Assembly
   (zoompan plus libx264) is the long part, about 7–10 min a video, and it overlaps well.
5. Run the whole step 4 with `run_in_background: true`. A foreground Bash call is cut at 600 s and moved to the background
   anyway. Wait for the completion notice, and never poll in a sleep loop.
6. QA (section 5), send, commit the SRTs, report.
- Redoing a video that was already sent: write it as `<slug>-long-v2.mp4`, overwrite `narration.srt` with the new SRT, and
  compare v1 and v2 in the report.
- Comparison images and contact sheets go in the scratchpad, **never under `studio/long/`**. Only mp4 and mp3 are git-ignored
  there, so a stray jpg trips the "untracked files" stop hook.
Scripts: `studio/scripts/long/`. Plans and text assets: `studio/long/<slug>/`. MP4 and MP3 files are git-ignored by
`studio/.gitignore`. They are sent to the owner, never committed.

## 0. Toolchain (once per container)
```bash
apt-get install -y blender fonts-noto-core ffmpeg      # Blender 4.0 from apt; Cycles on CPU
pip install edge-tts
# edge-tts behind the agent proxy fails TLS until the proxy CA is trusted by certifi:
cat /root/.ccr/ca-bundle.crt >> "$(python3 -c 'import certifi;print(certifi.where())')"
```

## 1. Script → `studio/long/<slug>/plan.json`
```json
{"title": "<gold hook title, shown 0.2–6 s>", "style": "<visual style line>",
 "scenes": [{"t": "<Gulf Arabic narration, 2–3 sentences>", "p": "<English image prompt, no text in image>"}]}
```
- 20–27 scenes ≈ 300–400 s of voice (edge-tts at +4% speaks about 14–15 s per scene).
- Order: **hook** (a shocking "imagine…" line), then promise, then background ×2–3, then main points (numbered), then a
  practical section or gameplay, then verdict, then CTA (follow + comment question).
- Gulf wording, the same as the shorts; facts must be checkable. No unreleased claims are presented as fact.
- Also write `kling-prompts.md` (one prompt per scene), so the owner can swap scenes for Kling/Hailuo clips by hand.

## 2. Voice
```bash
W=studio/raw/long/<slug>; mkdir -p $W && cp studio/long/<slug>/plan.json $W/
python3 studio/scripts/long/voice.py $W          # vo/NN.mp3, retries 4×, resumable
```

## 3. Visuals: SDXS AI stills (default), Blender as the fallback
Chosen by the `github-search` skill on 2026-12-16: about 3 s per image on 4 CPU cores, against 7–25 s per much simpler Blender still.
```bash
python3 -m venv ~/sd && ~/sd/bin/pip install -U "optimum-intel[openvino,diffusers]"   # optimum-intel 2.4 + openvino 2026.5 tested
python3 -m venv ~/st && ~/st/bin/pip install stable-ts==2.19.1 faster-whisper
SD_PY=~/sd/bin/python ST_PY=~/st/bin/python \
  studio/scripts/long/render.sh $W anime assets/music/anime.mp3 100 studio/long/<slug>/<slug>-long.mp4 2
```
- `sdxs_images.py`: model `rupeshs/sdxs-512-0.9-openvino` (OpenRAIL++, commercial OK), 1 step, 896×512, seed = base+i, then
  upscale and crop to 1920×1080 with light unsharp. The model downloads from Hugging Face once (reachable here; no token needed).
- Prompt = scene `p` + plan `style` + "no text, no letters, no watermark". **Always check a contact sheet before assembly**
  (`ffmpeg -pattern_type glob -i 'img/*.jpg' -vf scale=384:216,tile=6x5 -frames:v 1 sheet.jpg`): look for fake lettering
  and broken faces. Re-make a bad scene by deleting its `img/NN.jpg` and running again with another seed base.
- Known weak spot: close-up faces of several people (odd or too realistic). Prefer silhouettes, back views and wide shots in `p`.
- What each pillar looked like (2026-12-16):
  - garden: the most convincing (real balconies, pots, hands in soil);
  - gaming: strong neon, palm and car mood, but it is **not game footage**, so say so to the owner;
  - anime: a good red-moon and crow mood, with weaker faces.
- Trap: right after a container boot the first run once sat at 0 % CPU before scene 0. Run it in the foreground
  (`timeout 300 …`), and if it hangs, run it again. It is resumable.
- Old pins break: optimum-intel 1.21 does not see openvino 2026 ("requires the openvino library"). A static `reshape()` fails
  with CFG batch 2, so leave shapes dynamic and use guidance 0.
- Fallback: `VISUALS=blender` (or no `SD_PY`) renders the offline 3D stills with `blender_scene.py`: 1600×900 at 40 samples,
  then ffmpeg `hqdn3d`, because this Blender build has no OpenImageDenoise. Several videos can run in parallel (`nohup … &`,
  threads=2 each).

## 3b. Word timings
`align.py` (stable-ts, Whisper small int8, MIT) writes `vo/NN.words.json` in under 1 s per scene. `assemble.py` then shows each
caption line from its first spoken word (lines break at punctuation or about 38 characters). Without the file it falls back to
character share, which runs about 0.25 s early.

## 4. Assembly (`assemble.py`, called by render.sh)
- Per scene: zoompan Ken Burns that alternates zoom in and zoom out, 0.35 s fades and 0.35 s of padding after the voice.
- Captions: ASS, Noto Sans Arabic 54 on a dark box, `shaping=complex` (lam-alef is correct). Timed from `vo/NN.words.json`
  (section 3b) when present, otherwise by character share within the scene. A gold title on scene 0.
- The "Tokyo 503" watermark sits top right.
- Music: the pillar's Mixkit bed `assets/music/<pillar>.mp3`, looped, at volume 0.10, sidechain-ducked under the voice.
- Loudness: **two passes**. One-pass loudnorm only reached -15.2 LUFS; pass 2 measures and applies linearly, giving
  -14.4 ±0.3 LUFS at TP ≤ -1.1.
- It also writes `<out>.srt` next to the video (comma milliseconds) for YouTube or CapCut. Copy it to
  `studio/long/<slug>/narration.srt`.

## 5. QA before sending (all must pass)
```bash
f=studio/long/<slug>/<slug>-long.mp4
ffprobe -v error -show_entries format=duration -of csv=p=0 $f           # 300–480 s
ffmpeg -nostats -i $f -af ebur128=peak=true -f null - 2>&1 | grep -E "^\s+(I|Peak):" | tail -2   # -14 ±1, peak ≤ -1
ffmpeg -v error -y -ss 20 -i $f -frames:v 1 -vf scale=960:-2 /tmp/frame.jpg    # then look at it
```
In the frame, check that the Arabic letters are joined (not isolated), the caption is inside the frame, the watermark is
visible, and the image is not blown out or black.

## 6. Deliver
- `SendUserFile` with the three MP4s (`display: attach`).
- Commit only the text assets (`plan.json`, `kling-prompts.md`, `narration.srt`) on the working branch, then push and open a
  draft PR. Merge only when the owner says «ادمج».
- Write the Arabic report with the `arabic-owner-messages` skill: a table of video, length, scenes, LUFS and size. Be honest
  about what the visuals are (AI stills from a small CPU model: good wide shots, weaker faces; or simple 3D for Blender),
  and offer the upgrade of swapping key scenes for Kling/Hailuo clips made from `kling-prompts.md`.

## 7. YouTube package (with every long video)
`studio/long/<slug>/youtube.md` holds:
- a title with one emoji;
- a description: a hook line, then **chapters** (`0:00 …`) taken from the scene start times (sum of `vo/NN.mp3` + 0.35 s),
  grouped into about 10 chapters, then a comment question and a subscribe line;
- hashtags, tags, and "upload narration.srt as Arabic";
- a "check before publishing" line for any time-sensitive claim (release dates, fps).

Thumbnail `thumb.jpg` (1280×720, committed, about 300 KB):
1. Make 3 SDXS candidates per video from a punchy key-art prompt (seeds 7–9).
2. Pick one with a single clear subject.
3. Add the ASS text: line 1 Noto Sans Arabic 124 yellow, outline 9; line 2 white 96.
- Latin words in the title (`GTA 6`) go in a **Latin font (DejaVu Sans)** and are wrapped in U+200E. Otherwise the RTL base
  order shows "6 GTA" and the Arabic font draws the digit too small.

## 8. Shorts cut from the long video (2 per video)
```bash
python3 studio/scripts/long/short_from_long.py $W $SW "<hook title>" 12 13 14    # 3 scenes ≈ 40–50 s, reuses voice + word timings
VERTICAL=1 $SD_PY studio/scripts/long/sdxs_images.py $SW 500                    # 512×896 → 1080×1920
VERTICAL=1 python3 studio/scripts/long/assemble.py $SW assets/music/<pillar>.mp3 studio/long/shorts/<name>.mp4
```
- Pick scenes that open on a hook: the twist, the famous quote, "what to plant", "the biggest mistake". Run every short in
  parallel in the background.
- `VERTICAL=1` moves the captions up (MarginV 560), the title down (300) and the watermark down (y 160), so they stay clear
  of the TikTok/Shorts UI.
- Check the 3-image strip. A prompt that asks for faces (for example "smiling brother touching forehead") gives broken faces
  even with a new seed. **Rewrite `p` in the short's plan as a silhouette or back view** and run again.

## Later: fleet automation
Add this to the automated fleet only when GitHub Actions has minutes again (budget or self-hosted runner, `RUNNER` variable).
It goes behind an off-by-default repository variable, via a PR.
