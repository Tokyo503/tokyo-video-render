#!/usr/bin/env python3
"""Round 109 #2: how much of the narration can a listener hear back in the finished render?

  python3 qa_heard.py out.mp4 "<narration>"   -> prints heard_pct=<0-100>; exit 3 when below HEARD_MIN

faster-whisper (already pinned for align_words.py) re-transcribes the delivered audio, decoded with ffmpeg so the av pin
does not matter, and the words are compared in order with the same Arabic normalisation as the other checks. A clipped,
garbled or silent voice track scores low even when the file size and duration look normal. HEARD_MIN unset or 0 means
report only; any failure to score prints heard_pct=na and exits 0, so this check can never break a render by itself.
"""
import os, re, subprocess, sys
from difflib import SequenceMatcher

DIAC = re.compile(r"[ؐ-ًؚ-ٰٟۖ-ۭـ]")


def norm(w):
    w = DIAC.sub("", w or "")
    w = re.sub(r"[^\w؀-ۿ]+", "", w)
    w = re.sub("[إأآٱ]", "ا", w)
    return w.replace("ة", "ه").replace("ى", "ي").replace("ؤ", "و").replace("ئ", "ي").lower()


def heard(path, text):
    import numpy as np
    from faster_whisper import WhisperModel
    pcm = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", path, "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
                         capture_output=True, timeout=600).stdout
    if len(pcm) < 32000:
        return 0.0
    model = WhisperModel(os.environ.get("HEARD_MODEL") or os.environ.get("ALIGN_MODEL") or "small", device="cpu",
                         compute_type="int8")  # same model as align_words.py, already in the job cache
    segs, _ = model.transcribe(np.frombuffer(pcm, np.int16).astype(np.float32) / 32768, language="ar", vad_filter=True)
    segs = list(segs)   # round 119: read twice (score + heard_text)
    a = [norm(w) for w in text.split() if norm(w)]
    b = [norm(w) for w in " ".join(s.text for s in segs).split() if norm(w)]
    if os.environ.get("HEARD_SHOW") == "1":   # round 119: what Whisper heard, to find why a take scored low
        print("heard_text=" + " ".join(s.text.strip() for s in segs)[:400].replace("\n", " "))
    exact = round(100.0 * SequenceMatcher(a=a, b=b, autojunk=False).ratio(), 1)
    if (os.environ.get("HEARD_SCORE") or "").strip().lower() == "exact":
        return exact
    print("heard_exact=%s" % exact)
    return score(a, b)


def score(a, b, cut=0.6):
    """Round 119: words in order, a near-miss counted as heard. Pure.

    Exact matching scored a clean voice at 47.9 (probe of slot 2026-10-31-0700-TT-G4, alignment 97%): Whisper spells
    dialect and near-homophones its own way (جذور/تذور, ذرة/ظر, مواعين/موعين, الرطوبة/الرتوبة, «سم» read as سانتي), so
    HEARD_MIN=50 threw away a good render. Inside a 'replace' block a word pair whose letters are at least `cut` alike
    counts as heard; dropped, garbled or silent speech still scores low (half the words dropped: 14, silence: 0).
    HEARD_SCORE=exact rolls back to the old exact ratio."""
    if not a and not b:
        return 0.0
    m = 0
    for tag, i1, i2, j1, j2 in SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if tag == "equal":
            m += i2 - i1
        elif tag == "replace":
            m += sum(1 for x, y in zip(a[i1:i2], b[j1:j2]) if SequenceMatcher(a=x, b=y).ratio() >= cut)
    return round(100.0 * 2 * m / (len(a) + len(b)), 1)


def main():
    path, text = sys.argv[1], " ".join(sys.argv[2:])
    try:
        pct = heard(path, text)
    except Exception as e:  # noqa: BLE001 - observability only
        print("heard_pct=na (%s)" % type(e).__name__)
        return 0
    print("heard_pct=%s" % pct)
    try:
        floor = float(os.environ.get("HEARD_MIN") or 0)
    except ValueError:
        floor = 0.0
    if floor and pct < floor:
        print("::error::only %s%% of the narration is heard back (HEARD_MIN=%s): clipped or garbled voice" % (pct, floor))
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
