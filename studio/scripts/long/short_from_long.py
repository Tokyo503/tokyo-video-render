#!/usr/bin/env python3
"""Cut a vertical short out of a finished long-form work dir: picks scenes, reuses their voice and word timings.

usage: short_from_long.py <long work-dir> <new short work-dir> "<hook title>" <scene> [<scene> ...]
Then: VERTICAL=1 sdxs_images.py <short dir> <seed>  and  VERTICAL=1 assemble.py <short dir> <music> <out.mp4>
Aim for 3 scenes, 35-50 s; the first scene must open on a hook line.
"""
import json, os, shutil, sys

src, dst, title = sys.argv[1:4]
idx = [int(x) for x in sys.argv[4:]]
plan = json.load(open(os.path.join(src, "plan.json")))
os.makedirs(os.path.join(dst, "vo"), exist_ok=True)
for k, i in enumerate(idx):
    shutil.copy(os.path.join(src, "vo", "%02d.mp3" % i), os.path.join(dst, "vo", "%02d.mp3" % k))
    w = os.path.join(src, "vo", "%02d.words.json" % i)
    if os.path.exists(w):
        shutil.copy(w, os.path.join(dst, "vo", "%02d.words.json" % k))
json.dump({"title": title, "style": plan.get("style", "") + ", vertical composition",
           "scenes": [plan["scenes"][i] for i in idx], "from": {"long": os.path.basename(src.rstrip("/")), "scenes": idx}},
          open(os.path.join(dst, "plan.json"), "w"), ensure_ascii=False, indent=1)
print("short plan:", dst, idx)
