#!/usr/bin/env python3
"""Turn the first generated still into a short motion clip (hook-motion experiment).

Usage: animate_hook.py still.jpg scenes.json out.mp4

Why: the first seconds decide whether a viewer stays (tiktok_hold3). On the motion
arm of the experiment the first of the three original stills from gen_visuals.py is
animated by an image-to-video model on fal.ai (Wan 2.5, 5 s, 480p by default); the
other two scenes stay stills. The source frame is our own generated image, so the
no-original-footage rule for anime and games still holds.

The clip is returned as a seamless 10 s forward+reverse loop at 1080x1920/30 fps with
no audio, ready to replace input 0 of the render. Any failure exits non-zero and
leaves no out file, so render.sh keeps the still; this script must never block a render.
Env: FAL_KEY (fal engine only), MOTION_MODEL, MOTION_RESOLUTION (480p|720p|1080p), MOTION_TIMEOUT.
Round 35 (2026-10-06, cost): MOTION_ENGINE=camera (default) makes the motion here with ffmpeg - a slow push-in with a
slight upward drift on the still, free - instead of 0.25$ of image-to-video on fal; MOTION_ENGINE=fal brings Wan back.
"""
import base64
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

still, scenes_path, out = sys.argv[1], sys.argv[2], sys.argv[3]
KEY = (os.environ.get("FAL_KEY") or "").strip()
MODEL = (os.environ.get("MOTION_MODEL") or "fal-ai/wan-25-preview/image-to-video").strip()
RES = (os.environ.get("MOTION_RESOLUTION") or "480p").strip()
TIMEOUT = float(os.environ.get("MOTION_TIMEOUT") or 420)
QUEUE = "https://queue.fal.run/"
ENGINE = (os.environ.get("MOTION_ENGINE") or "camera").strip().lower()

if ENGINE != "camera" and not KEY:
    raise SystemExit("FAL_KEY missing")
if not re.fullmatch(r"[a-z0-9-]+(/[a-z0-9._-]+){1,3}", MODEL):
    raise SystemExit("MOTION_MODEL rejected")
if RES not in ("480p", "720p", "1080p"):
    RES = "480p"
if not os.path.isfile(still) or os.path.getsize(still) < 20000:
    raise SystemExit("no usable still")


def ffmpeg(*args, timeout=240):
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *args], check=True, timeout=timeout)


def call(url, body=None, timeout=60):
    req = urllib.request.Request(
        url,
        data=None if body is None else json.dumps(body).encode("utf-8"),
        method="GET" if body is None else "POST",
        headers={"Authorization": "Key " + KEY, "Content-Type": "application/json", "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def http_detail(exc):
    try:
        return exc.read()[:200].decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return ""


t0 = time.time()

# Round 99 #2 (2026-11-01, «2 نعم»): DepthFlow A/B on scene 1 for two weeks. With MOTION_DEPTH=ab the slot id picks
# the arm (md5 even = DepthFlow 3D parallax, odd = the usual camera push-in); render.sh adds "+depth" to motion_mode
# so hold3 can be compared by arm. DepthFlow (free, runs on the CPU runner under xvfb) is set up only on that arm and
# has an 11-minute budget; any failure falls back to the camera move below, so a render never loses its motion.
DEPTH_UNTIL = "2026-11-16"
DEPTH_BUDGET = 660


def depth_arm():
    import hashlib
    slot = (os.environ.get("SLOT_ID") or "").strip()
    if os.environ.get("MOTION_DEPTH") != "ab" or not slot or time.strftime("%Y-%m-%d", time.gmtime()) >= DEPTH_UNTIL:
        return False
    return int(hashlib.md5(slot.encode("utf-8")).hexdigest(), 16) % 2 == 0


def depthflow_loop():
    def sh(cmd, timeout):
        left = DEPTH_BUDGET - (time.time() - t0)
        if left < 30:
            raise RuntimeError("depthflow budget spent")
        subprocess.run(cmd, check=True, timeout=min(timeout, left), stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    pkgs = "xvfb libgl1 libgl1-mesa-dri libegl1 libglx-mesa0"
    sh(["bash", "-c", "sudo apt-get install -y -qq %s || (sudo apt-get update -qq && sudo apt-get install -y -qq %s)"
        % (pkgs, pkgs)], 300)
    venv = "/tmp/df"
    if not os.path.exists(venv + "/bin/depthflow"):
        sh(["python3", "-m", "venv", venv], 60)
        sh([venv + "/bin/pip", "install", "-q", "--disable-pip-version-check", "torch", "torchvision",
            "--index-url", "https://download.pytorch.org/whl/cpu"], 360)
        sh([venv + "/bin/pip", "install", "-q", "--disable-pip-version-check", "depthflow==1.0.1"], 240)
    raw = out + ".depth.mp4"
    xvfb = ["xvfb-run", "-a", "-s", "-screen 0 1920x1080x24", venv + "/bin/depthflow", "input", "-i", still, "main", "-o", raw]
    try:
        sh(xvfb + ["-w", "1080", "-h", "1920", "-t", "5"], 480)
    except subprocess.CalledProcessError:
        sh(xvfb, 480)
    if not os.path.isfile(raw) or os.path.getsize(raw) < 20000:
        raise RuntimeError("depthflow wrote no clip")
    tmp = out + ".part.mp4"
    ffmpeg("-i", raw, "-filter_complex",
           "[0:v]fps=30,scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,trim=end_frame=150,"
           "setpts=PTS-STARTPTS,setsar=1,format=yuv420p,split[a][b];[b]reverse[r];[a][r]concat=n=2:v=1:a=0[v]",
           "-map", "[v]", "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", tmp,
           timeout=300)
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                                "default=noprint_wrappers=1:nokey=1", tmp],
                               capture_output=True, text=True, check=True, timeout=30).stdout.strip() or 0)
    if dur < 3:
        os.remove(tmp)
        raise RuntimeError(f"depthflow loop only {dur:.1f}s")
    os.replace(tmp, out)
    with open(out + ".engine", "w", encoding="utf-8") as fh:
        fh.write("depthflow")
    print(f"hook motion ready: DepthFlow 3D parallax (CPU), loop {dur:.1f}s, {time.time() - t0:.0f}s total")


if ENGINE == "camera" and depth_arm():
    try:
        depthflow_loop()
        sys.exit(0)
    except Exception as exc:  # noqa: BLE001 - the camera move below still gives scene 1 its motion
        print(f"depthflow unavailable ({type(exc).__name__}: {str(exc)[:160]}); camera push-in instead")

if ENGINE == "camera":
    # round 35: same output as the fal path - a seamless 10 s forward+reverse loop, 1080x1920/30 fps, no audio
    tmp = out + ".part.mp4"
    ffmpeg("-i", still, "-filter_complex",
           "[0:v]scale=2160:3840:force_original_aspect_ratio=increase,crop=2160:3840,"
           "zoompan=z='min(1+0.0009*on,1.135)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)-on*0.35':d=150:s=1080x1920:fps=30,"
           "setsar=1,format=yuv420p,trim=end_frame=150,split[a][b];[b]reverse[r];[a][r]concat=n=2:v=1:a=0[v]",
           "-map", "[v]", "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", tmp,
           timeout=300)
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                                "default=noprint_wrappers=1:nokey=1", tmp],
                               capture_output=True, text=True, check=True, timeout=30).stdout.strip() or 0)
    if dur < 3:
        os.remove(tmp)
        raise SystemExit(f"camera loop only {dur:.1f}s")
    os.replace(tmp, out)
    print(f"hook motion ready: camera push-in (ffmpeg, no fal), loop {dur:.1f}s, {time.time() - t0:.0f}s total")
    sys.exit(0)

# --- 1. first frame: our own still, portrait, small enough for a data URI ---
ffmpeg("-i", still, "-vf", "scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280",
       "-frames:v", "1", "-q:v", "3", "motion_in.jpg", timeout=60)
with open("motion_in.jpg", "rb") as fh:
    data_uri = "data:image/jpeg;base64," + base64.b64encode(fh.read()).decode("ascii")

scene = ""
try:
    with open(scenes_path, encoding="utf-8") as fh:
        scene = str((json.load(fh) or [""])[0]).strip()[:900]
except Exception:  # noqa: BLE001 — the motion prompt works without the scene text
    scene = ""
prompt = ((scene + " ") if scene else "") + (
    "Bring this exact frame to life with subtle, natural motion: a slow cinematic camera push-in, "
    "gentle movement in hair, cloth, light, smoke and particles. One continuous shot, no cuts, "
    "no new characters, no text, no logos."
)
body = {
    "prompt": prompt[:1500],
    "image_url": data_uri,
    "resolution": RES,
    "duration": "5",
    "negative_prompt": "text, letters, subtitles, watermark, logo, scene cut, morphing face, extra limbs, flicker, low quality",
    "enable_prompt_expansion": False,
}

# --- 2. queue the job, poll, fetch the result -------------------------------
try:
    sub = call(QUEUE + MODEL, body, timeout=90)
except urllib.error.HTTPError as exc:
    raise SystemExit(f"submit HTTP {exc.code} {http_detail(exc)}")
status_url, response_url = str(sub.get("status_url") or ""), str(sub.get("response_url") or "")
if not (status_url.startswith(QUEUE) and response_url.startswith(QUEUE)):
    raise SystemExit("queue reply without fal status/response urls")
print(f"motion job queued: {MODEL} {RES} 5s (request {sub.get('request_id', '?')})")

state = ""
while True:
    if time.time() - t0 > TIMEOUT:
        raise SystemExit(f"timed out after {int(time.time() - t0)}s (last status {state or 'none'})")
    time.sleep(8)
    try:
        state = str(call(status_url, timeout=30).get("status") or "")
    except urllib.error.HTTPError as exc:
        if exc.code < 500:
            raise SystemExit(f"status HTTP {exc.code} {http_detail(exc)}")
        continue
    except Exception:  # noqa: BLE001 — transient network error, keep polling
        continue
    if state == "COMPLETED":
        break
    if state not in ("IN_QUEUE", "IN_PROGRESS"):
        raise SystemExit(f"unexpected status {state}")

try:
    res = call(response_url, timeout=60)
except urllib.error.HTTPError as exc:
    raise SystemExit(f"result HTTP {exc.code} {http_detail(exc)}")
video_url = str(((res or {}).get("video") or {}).get("url") or "")
if not video_url.startswith("https://"):
    raise SystemExit("no video url in the result")

# --- 3. download (no credentials sent), then normalise to a seamless loop ---
size = 0
with urllib.request.urlopen(urllib.request.Request(video_url, headers={"User-Agent": "tokyo-render/4"}), timeout=120) as resp, \
        open("motion_raw.mp4", "wb") as fh:
    while True:
        chunk = resp.read(1 << 20)
        if not chunk:
            break
        size += len(chunk)
        if size > 80 * 1024 * 1024:
            raise SystemExit("clip larger than 80 MB")
        fh.write(chunk)
if size < 20000:
    raise SystemExit("clip too small")

tmp = out + ".part.mp4"
ffmpeg("-i", "motion_raw.mp4", "-filter_complex",
       "[0:v]fps=30,scale=1080:1920:force_original_aspect_ratio=increase:flags=lanczos,crop=1080:1920,"
       "setsar=1,format=yuv420p,split[a][b];[b]reverse[r];[a][r]concat=n=2:v=1:a=0[v]",
       "-map", "[v]", "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", tmp)
dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                            "default=noprint_wrappers=1:nokey=1", tmp],
                           capture_output=True, text=True, check=True, timeout=30).stdout.strip() or 0)
if dur < 3:
    os.remove(tmp)
    raise SystemExit(f"normalised clip only {dur:.1f}s")
os.replace(tmp, out)
print(f"hook motion ready: {size} bytes from fal, loop {dur:.1f}s, {time.time() - t0:.0f}s total")
