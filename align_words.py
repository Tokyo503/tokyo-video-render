#!/usr/bin/env python3
"""Align the known narration text to the synthesized voice track.

Usage: align_words.py voice.mp3 "narration text" words.json

The script text is the source of truth for what is shown on screen; only the
TIMINGS come from speech recognition. faster-whisper transcribes the audio with
word timestamps, the recognised words are sequence-matched to the script words
(after Arabic normalisation), and any script word without a match is
interpolated between its nearest matched neighbours. The output is a JSON list
of {word, start, end} in script order.

Exit code is non-zero on any failure so the caller can fall back to the
character-weight timing in make_subs.py; a broken aligner must never break a
render.
"""
import json
import os
import re
import sys
import time
from difflib import SequenceMatcher

audio_path, narration, out_path = sys.argv[1], sys.argv[2], sys.argv[3]

# `or` rather than a default arg: an unset GitHub repo variable arrives as "".
MODEL = os.environ.get("ALIGN_MODEL") or "small"
DEVICE = os.environ.get("ALIGN_DEVICE") or "cpu"
COMPUTE = os.environ.get("ALIGN_COMPUTE") or "int8"
MIN_MATCH_RATIO = float(os.environ.get("ALIGN_MIN_MATCH") or "0.55")

DIACRITICS = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")
PUNCT = re.compile(r"[^\w\u0600-\u06FF]+")


def normalize(word: str) -> str:
    w = DIACRITICS.sub("", word)
    w = PUNCT.sub("", w)
    w = re.sub("[إأآٱ]", "ا", w)
    w = w.replace("ة", "ه").replace("ى", "ي").replace("ؤ", "و").replace("ئ", "ي")
    return w.lower()


script_words = [w for w in narration.split() if w]
if not script_words:
    raise SystemExit("empty narration")

t0 = time.time()
from faster_whisper import WhisperModel  # imported late so a missing package fails cleanly

model = WhisperModel(MODEL, device=DEVICE, compute_type=COMPUTE)
script_norm = [normalize(w) for w in script_words]


def decoded_audio(path):
    """Round 109: decode with ffmpeg ourselves (16 kHz mono float32), so faster-whisper never calls av.open().
    av 19 removed av.open(metadata_errors=) that faster-whisper 1.2.1 passes - the reason av is pinned at 18.1.x (18.1.1: 18.1.0 was yanked) and
    deps-canary-latest has been red since 2026-11-01. Falls back to the path (old behaviour) if ffmpeg fails."""
    import subprocess
    try:
        import numpy as np
        pcm = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", path, "-ac", "1", "-ar", "16000",
                              "-f", "s16le", "-"], capture_output=True, timeout=300, check=True).stdout
        if len(pcm) >= 3200:
            return np.frombuffer(pcm, np.int16).astype(np.float32) / 32768.0
    except Exception as e:  # noqa: BLE001 - fall back to letting faster-whisper decode
        print("ffmpeg decode failed (%s) - faster-whisper decodes the file itself" % type(e).__name__)
    return path


AUDIO = decoded_audio(audio_path)


def transcribe(**opts):
    """Return the recognised words as (normalised, start, end) plus the language probability."""
    segments, info = model.transcribe(
        AUDIO,
        language="ar",
        word_timestamps=True,
        beam_size=5,
        temperature=0.0,
        condition_on_previous_text=False,
        **opts,
    )
    words = []
    for seg in segments:
        for w in seg.words or []:
            if w.word and w.word.strip():
                words.append((normalize(w.word), float(w.start), float(w.end)))
    return words, info.language_probability


def align(heard):
    """Match recognised words to the script; return (timings, matched count)."""
    timings = [None] * len(script_words)
    matcher = SequenceMatcher(a=script_norm, b=[h[0] for h in heard], autojunk=False)
    matched = 0
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal" or (tag == "replace" and (i2 - i1) == (j2 - j1)):
            # Equal-length "replace" blocks are treated as spelling mismatches.
            for k in range(i2 - i1):
                timings[i1 + k] = (heard[j1 + k][1], heard[j1 + k][2])
                matched += 1
    return timings, matched


# Never feed the script itself as initial_prompt: whisper treats the prompt as
# text it has already emitted and may skip most of the audio (seen in production:
# 6 words heard out of 47). Instead try a plain pass first, then a VAD-gated pass.
ATTEMPTS = [
    ("plain", dict(vad_filter=False)),
    ("vad", dict(vad_filter=True, vad_parameters=dict(min_silence_duration_ms=250, speech_pad_ms=300))),
]
heard, timings, matched, ratio = [], [], 0, 0.0
for label, opts in ATTEMPTS:
    heard, lang_prob = transcribe(**opts)
    timings, matched = align(heard) if heard else ([None] * len(script_words), 0)
    ratio = matched / len(script_words)
    print(f"whisper[{label}]: model={MODEL} lang_prob={lang_prob:.2f} heard={len(heard)} words "
          f"matched={matched}/{len(script_words)} ({ratio:.0%}) in {time.time() - t0:.1f}s")
    if ratio >= MIN_MATCH_RATIO:
        break

print(f"alignment: {matched}/{len(script_words)} script words matched ({ratio:.0%})")
if not heard:
    raise SystemExit("no words recognised")
if ratio < MIN_MATCH_RATIO:
    raise SystemExit("match ratio below threshold; refusing to emit unreliable timings")

audio_end = max(h[2] for h in heard)

# Interpolate gaps: spread unmatched words evenly between the neighbouring
# matched anchors (or between 0 / audio_end at the edges).
i = 0
n = len(timings)
while i < n:
    if timings[i] is not None:
        i += 1
        continue
    j = i
    while j < n and timings[j] is None:
        j += 1
    left = timings[i - 1][1] if i > 0 else 0.0
    right = timings[j][0] if j < n else audio_end
    if right <= left:
        right = left + 0.25 * (j - i)
    span = (right - left) / (j - i)
    for k in range(i, j):
        timings[k] = (left + (k - i) * span, left + (k - i + 1) * span)
    i = j

# Enforce monotonic, non-overlapping, minimum-length words.
MIN_WORD = 0.12
cursor = 0.0
words = []
for word, (start, end) in zip(script_words, timings):
    start = max(start, cursor)
    end = max(end, start + MIN_WORD)
    words.append({"word": word, "start": round(start, 3), "end": round(end, 3)})
    cursor = end

with open(out_path, "w", encoding="utf-8") as fh:
    json.dump(words, fh, ensure_ascii=False)

print(f"wrote {len(words)} timed words; first={words[0]} last={words[-1]}")
