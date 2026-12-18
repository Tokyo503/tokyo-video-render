#!/usr/bin/env python3
"""Build the ASS subtitle track for a Tokyo 503 short.

Usage: make_subs.py "narration" "hook" duration out.ass [words.json]

Environment (all optional):
  CALLOUT        a second on-screen line shown around the middle of the video
  CAPTION_STYLE  "fill" (default: spoken words stay yellow) or "current"
                 (only the word being spoken is yellow, then it returns to white)

The hook sits top-centre for the opening seconds; the narration is split into
short cues that respect sentence boundaries.

Two timing modes:
  * words.json present (from align_words.py): every cue starts and ends on the
    real speech timestamps, and each word carries a karaoke tag (\\kf) so it
    lights up in brand yellow exactly as it is spoken.
  * no words.json: the legacy behaviour — cues timed by character weight
    across the whole duration, no per-word highlight.

Arabic shaping, RTL ordering and karaoke fill direction are handled by libass
at render time (verified with libass 0.17: the fill runs right-to-left in
reading order), which is why the font must be Noto Sans Arabic.
"""
import datetime
import hashlib
import json
import os
import re
import sys

narration = sys.argv[1]
hook = sys.argv[2]
duration = float(sys.argv[3])
out_path = sys.argv[4]
words_path = sys.argv[5] if len(sys.argv) > 5 else ""
callout = " ".join((os.environ.get("CALLOUT") or "").split())
caption_style = (os.environ.get("CAPTION_STYLE") or "fill").strip().lower()
if caption_style not in ("fill", "current"):
    caption_style = "fill"

MAX_WORDS = 4
MIN_CUE = 0.85
HOOK_SECONDS = 4.6
CUE_HOLD = 0.18          # keep a karaoke cue visible briefly after its last word
CALLOUT_AT = 0.42        # fraction of the video where the mid-video callout appears
CALLOUT_MIN_DURATION = 12.0
YELLOW = "&H00D4FF&"
WHITE = "&HFFFFFF&"
SENTENCE_BREAK = re.compile(r"(?<=[\.\!\?\u061F\u060C،])\s+")
ENDS_SENTENCE = re.compile(r"[\.\!\?\u061F\u060C،]$")


def ts(seconds):
    seconds = max(seconds, 0)
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def build_cues(text):
    cues = []
    for sentence in SENTENCE_BREAK.split(text):
        words = [w for w in sentence.split() if w]
        for i in range(0, len(words), MAX_WORDS):
            chunk = words[i:i + MAX_WORDS]
            if chunk:
                cues.append(" ".join(chunk))
    # Fold a stranded one-word tail back into the previous cue.
    if len(cues) > 1 and len(cues[-1].split()) == 1:
        cues[-2] = f"{cues[-2]} {cues[-1]}"
        cues.pop()
    return cues


def group_timed_words(words):
    """Chunk timed words into cues of <= MAX_WORDS, breaking at sentence ends."""
    cues, current = [], []
    for w in words:
        current.append(w)
        if len(current) >= MAX_WORDS or ENDS_SENTENCE.search(w["word"]):
            cues.append(current)
            current = []
    if current:
        cues.append(current)
    if len(cues) > 1 and len(cues[-1]) == 1:
        cues[-2].extend(cues[-1])
        cues.pop()
    return cues


# weekly #19 (2026-11-02, approved by the owner): Encoding -1 on every style lets libass take each line's direction from
# its text. With Encoding 1 the paragraph ran left-to-right, so a hook or cue mixing Arabic with Latin letters or
# digits ("GTA 6", "PS5", "19 نوفمبر") came out with its words out of order; pure-Arabic lines look the same either way.
HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Sub,Noto Sans Arabic,70,&H00FFFFFF,&H000000FF,&H00000000,&H78000000,-1,0,0,0,100,100,0,0,1,5,3,2,80,80,430,-1
Style: Kara,Noto Sans Arabic,74,&H0000D4FF,&H00FFFFFF,&H00000000,&H78000000,-1,0,0,0,100,100,0,0,1,5,3,2,80,80,430,-1
Style: KaraCur,Noto Sans Arabic,74,&H00FFFFFF,&H00FFFFFF,&H00000000,&H78000000,-1,0,0,0,100,100,0,0,1,5,3,2,80,80,430,-1
Style: Hook,Noto Sans Arabic,84,&H0000D4FF,&H000000FF,&H00000000,&H78000000,-1,0,0,0,100,100,0,0,1,6,4,8,80,80,240,-1
Style: Promo,Noto Sans Arabic,66,&H0000D4FF,&H000000FF,&H00000000,&H78000000,-1,0,0,0,100,100,0,0,3,14,0,8,80,80,300,-1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

# Round 109 #4 (repository variable CAPTION_BOX=1, off by default): captions on a dark 25%-transparent box so they read
# on light and dark footage alike ("never white on light"). BorderStyle 3 paints the box in OutlineColour; Outline is
# the padding. The Hook line keeps its outline look.
if (os.environ.get("CAPTION_BOX") or "").strip() == "1":
    def _boxed(line):
        f = line.split(",")
        if line.startswith("Style: ") and f[0] in ("Style: Sub", "Style: Kara", "Style: KaraCur"):
            f[5], f[15], f[16], f[17] = "&H40101010", "3", "12", "0"
        return ",".join(f)
    HEADER = "\n".join(_boxed(l) for l in HEADER.split("\n"))

lines = [HEADER]

hook_clean = " ".join(hook.split())
HOOK_ANIM_FROM = "2026-11-17"   # weekly #18: starts after the DepthFlow A/B on scene 1 ends (2026-11-16)


def hook_anim_arm(slot_id):
    """Weekly #18 (2026-11-02, approved by the owner): animated-hook A/B. With hookanim_experiment ON in
    config/experiments.json, from HOOK_ANIM_FROM (Riyadh) half the renders - split by an md5 of the slot id,
    independent of the DepthFlow split - pop the hook in word by word; ALL = every render, OFF = none. Any problem
    reading the switch means the plain hook, so this can never block a render."""
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "config", "experiments.json"),
                  encoding="utf-8") as fh:
            switch = str(json.load(fh).get("hookanim_experiment") or "OFF").strip().upper()
    except Exception:  # noqa: BLE001 - no switch, no animation
        return False
    if switch == "ALL":
        return True
    today = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=3)).date().isoformat()
    if switch != "ON" or not slot_id or today < HOOK_ANIM_FROM:
        return False
    return hashlib.md5(slot_id.encode("utf-8")).hexdigest()[0] in "01234567"


def hook_pop(text):
    """Weekly #18: the hook pops in word by word in reading order (at most 90 ms apart, the line done in about a
    second) after a slight zoom-out. Needs the -1 Encoding of weekly #19, or libass lays mixed lines out of order."""
    words = text.split()
    step = min(90, int(900 / max(len(words), 1)))
    parts = []
    for i, w in enumerate(words):
        t = 120 + i * step
        parts.append(f"{{\\alpha&HFF&\\t({t},{t + 140},\\alpha&H00&)}}{w}")
    return "{\\fad(0,260)\\fscx114\\fscy114\\t(0,240,\\fscx100\\fscy100)}" + " ".join(parts)


hook_anim = bool(hook_clean) and hook_anim_arm((os.environ.get("SLOT_ID") or "").strip())
if hook_clean:
    hook_end = min(HOOK_SECONDS, duration)
    hook_text = hook_pop(hook_clean) if hook_anim else f"{{\\fad(220,260)}}{hook_clean}"
    lines.append(
        f"Dialogue: 0,{ts(0)},{ts(hook_end)},Hook,,0,0,0,,"
        f"{hook_text}\n"
    )
    if hook_anim:
        # read by render.sh, which marks motion_mode +hookpop so hold3 can be read by arm
        with open(out_path + ".hookpop", "w", encoding="utf-8") as fh:
            fh.write("pop\n")

# Mid-video callout (the slot's onscreen_text): a second attention hook where
# retention usually dips. Only when the video is long enough to clear the opening hook.
if callout and duration >= CALLOUT_MIN_DURATION:
    c_start = round(duration * CALLOUT_AT, 2)
    c_end = min(c_start + max(2.2, min(3.2, duration * 0.14)), duration - 0.5)
    if c_end > c_start:
        lines.append(
            f"Dialogue: 0,{ts(c_start)},{ts(c_end)},Hook,,0,0,0,,"
            f"{{\\fad(200,240)}}{callout}\n"
        )

POP = "{\\fad(90,90)\\fscx92\\fscy92\\t(0,140,\\fscx100\\fscy100)}"

timed = None
if words_path and os.path.isfile(words_path):
    try:
        with open(words_path, encoding="utf-8") as fh:
            timed = json.load(fh)
        ok = (
            isinstance(timed, list) and timed
            and all(isinstance(w.get("word"), str) and w["word"].strip()
                    and float(w["end"]) >= float(w["start"]) >= 0 for w in timed)
        )
        if not ok:
            print("words.json malformed; falling back to weighted timing")
            timed = None
    except Exception as exc:  # noqa: BLE001 - any problem means fallback
        print(f"words.json unreadable ({type(exc).__name__}); falling back")
        timed = None

if timed:
    cues = group_timed_words(timed)
    for idx, cue in enumerate(cues):
        start = float(cue[0]["start"])
        last_end = float(cue[-1]["end"])
        next_start = float(cues[idx + 1][0]["start"]) if idx + 1 < len(cues) else duration
        end = min(max(last_end + CUE_HOLD, start + 0.3), next_start, duration)
        if end <= start:
            continue
        if caption_style == "current":
            # One event per word: the full cue text is drawn each time (so nothing
            # shifts), with only the spoken word coloured. The pop plays once per cue.
            for k, w in enumerate(cue):
                w_start = start if k == 0 else max(float(w["start"]), start)
                w_end = end if k + 1 >= len(cue) else max(float(cue[k + 1]["start"]), w_start + 0.08)
                if w_end <= w_start:
                    continue
                words_out = []
                for j, other in enumerate(cue):
                    if j == k:
                        words_out.append(f"{{\\c{YELLOW}}}{other['word']}{{\\c{WHITE}}}")
                    else:
                        words_out.append(other["word"])
                fx = POP if k == 0 else "{\\fad(0,90)}" if k + 1 >= len(cue) else ""
                lines.append(
                    f"Dialogue: 0,{ts(w_start)},{ts(w_end)},KaraCur,,0,0,0,,{fx}{' '.join(words_out)}\n"
                )
        else:
            parts = []
            for k, w in enumerate(cue):
                w_start = float(w["start"])
                # Each karaoke span runs until the next word begins, so the fill is continuous.
                w_next = float(cue[k + 1]["start"]) if k + 1 < len(cue) else float(w["end"])
                centis = max(int(round((w_next - w_start) * 100)), 8)
                parts.append(f"{{\\kf{centis}}}{w['word']}")
            lines.append(
                f"Dialogue: 0,{ts(start)},{ts(end)},Kara,,0,0,0,,{POP}{' '.join(parts)}\n"
            )
    mode = f"karaoke-{caption_style} ({len(timed)} timed words)"
else:
    cues = build_cues(" ".join(narration.split()))
    if not cues:
        cues = [" ".join(narration.split()) or "..."]

    weights = [max(len(c), 1) for c in cues]
    total_weight = sum(weights)

    # Give every cue at least MIN_CUE seconds when the audio allows it.
    spans = [duration * (w / total_weight) for w in weights]
    if duration >= MIN_CUE * len(cues):
        deficit = sum(MIN_CUE - s for s in spans if s < MIN_CUE)
        surplus_total = sum(s - MIN_CUE for s in spans if s > MIN_CUE)
        if deficit > 0 and surplus_total > 0:
            spans = [
                MIN_CUE if s < MIN_CUE
                else s - (s - MIN_CUE) * (deficit / surplus_total)
                for s in spans
            ]

    cursor = 0.0
    for cue, span in zip(cues, spans):
        start = cursor
        end = min(cursor + span, duration)
        if end <= start:
            continue
        lines.append(f"Dialogue: 0,{ts(start)},{ts(end)},Sub,,0,0,0,,{POP}{cue}\n")
        cursor = end
    mode = "weighted"

# 2026-12-05: Oasis Falcon end card on Gaming renders (render.sh sets GAME_PROMO_CARD=1 from the dispatcher's |promo
# flag; GAME_PROMO=0 rolls back). Top of the frame on a dark box for the last PROMO_SECONDS, clear of the captions at the
# bottom and of the hook (gone after HOOK_SECONDS). The link sits on its own line so its Latin text never mixes into
# the Arabic line. Short videos (< PROMO_MIN_DURATION) are left alone.
PROMO_SECONDS = 3.2
PROMO_MIN_DURATION = 12.0
# 2026-12-18: the site's host comes from SITE_BASE (repository variable; empty or not a bare https host = the old one)
_SITE = (os.environ.get("SITE_BASE") or "").strip().rstrip("/")
_SITE = _SITE[len("https://"):] if re.fullmatch(r"https://[a-z0-9.-]+\.[a-z]{2,}", _SITE) else "tokyo503.github.io"
PROMO_TEXT = "العب صقر الواحة مجاناً\\N{\\fs56\\c&HFFFFFF&}" + _SITE + "/play"
promo = (os.environ.get("GAME_PROMO_CARD") or "").strip() == "1" and duration >= PROMO_MIN_DURATION
if promo:
    lines.append(f"Dialogue: 1,{ts(duration - PROMO_SECONDS)},{ts(duration)},Promo,,0,0,0,,{{\\fad(250,0)}}{PROMO_TEXT}\n")

with open(out_path, "w", encoding="utf-8") as fh:
    fh.writelines(lines)

print(f"wrote {len(cues)} subtitle cues across {duration:.2f}s [{mode}]" + (" + callout" if callout and duration >= CALLOUT_MIN_DURATION else "") + (" + game promo" if promo else ""))
