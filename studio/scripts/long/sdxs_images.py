#!/usr/bin/env python3
"""AI stills for long-form scenes with SDXS-512 on CPU (OpenVINO), free and offline after the first model download.

Model: rupeshs/sdxs-512-0.9-openvino (OpenRAIL++, commercial use allowed). One step, about 3 s per 896x512 image on 4 cores.
Each scene's prompt `p` plus the plan's `style` line; the result is upscaled and centre-cropped to 1920x1080 as img/NN.jpg.
Resumable: existing img/NN.jpg files are kept.
usage (in a venv with `optimum-intel[openvino,diffusers]`): sdxs_images.py <work-dir with plan.json> [seed-base]
"""
import json, os, subprocess, sys, time

import torch
from optimum.intel import OVStableDiffusionPipeline

d = sys.argv[1]
base = int(sys.argv[2]) if len(sys.argv) > 2 else 0
plan = json.load(open(os.path.join(d, "plan.json")))
os.makedirs(os.path.join(d, "img"), exist_ok=True)
VERT = os.environ.get("VERTICAL") == "1"   # 512x896 -> 1080x1920 stills for shorts
GW, GH, OW, OH = (512, 896, 1080, 1920) if VERT else (896, 512, 1920, 1080)
pipe = OVStableDiffusionPipeline.from_pretrained("rupeshs/sdxs-512-0.9-openvino", ov_config={"CACHE_DIR": ""})
# words that pull the model away from fake lettering in the picture
tail = ", " + plan.get("style", "") + ", clean image, no text, no letters, no watermark, no logo"
for i, s in enumerate(plan["scenes"]):
    out = os.path.join(d, "img", "%02d.jpg" % i)
    if os.path.exists(out) and os.path.getsize(out) > 10000:
        continue
    t = time.time()
    img = pipe(prompt=s["p"] + tail, num_inference_steps=1, guidance_scale=0.0, width=GW, height=GH,
               generator=torch.Generator().manual_seed(base + i)).images[0]
    raw = os.path.join(d, "img", "raw.png")
    img.save(raw)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", raw, "-vf",
                    "scale=%d:%d:force_original_aspect_ratio=increase:flags=lanczos,crop=%d:%d,unsharp=5:5:0.6" % (OW, OH, OW, OH), "-q:v", "2", out], check=True)
    print("%s scene %d/%d done %.1fs" % (os.path.basename(d), i, len(plan["scenes"]) - 1, time.time() - t), flush=True)
if os.path.exists(os.path.join(d, "img", "raw.png")):
    os.remove(os.path.join(d, "img", "raw.png"))
