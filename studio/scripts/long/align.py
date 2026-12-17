#!/usr/bin/env python3
"""Word timings for every scene's narration with stable-ts (Whisper alignment against the known script text).

Writes vo/NN.words.json = [[word, start, end], ...]; assemble.py uses it for captions and falls back to character share
when a file is missing. Model: Whisper small, int8 on CPU (MIT), under 1 s per scene. Resumable.
usage (in a venv with `stable-ts faster-whisper`): align.py <work-dir with plan.json + vo/>
"""
import json, os, sys

import stable_whisper

d = sys.argv[1]
plan = json.load(open(os.path.join(d, "plan.json")))
model = stable_whisper.load_faster_whisper("small", device="cpu", compute_type="int8")
for i, s in enumerate(plan["scenes"]):
    out = os.path.join(d, "vo", "%02d.words.json" % i)
    if os.path.exists(out):
        continue
    try:
        r = model.align(os.path.join(d, "vo", "%02d.mp3" % i), s["t"], language="ar")
        words = [[w.word.strip(), round(w.start, 3), round(w.end, 3)] for seg in r.segments for w in seg.words if w.word.strip()]
    except Exception as e:  # a failed scene keeps the character-share timing
        print("scene %d align failed: %s" % (i, e)); continue
    json.dump(words, open(out, "w"), ensure_ascii=False)
    print("aligned %d: %d words" % (i, len(words)), flush=True)
