#!/usr/bin/env bash
# Tokyo 503 long-form: stills for every scene, word timings, then assemble. One call per video.
# usage: render.sh <work-dir with plan.json + vo/> <theme anime|gaming|garden> <music.mp3> <seed-base> <out.mp4> [threads]
# env:   VISUALS=sdxs (default; AI stills, needs SD_PY) | blender (offline 3D fallback)
#        SD_PY=<python of a venv with optimum-intel[openvino,diffusers]>, ST_PY=<python of a venv with stable-ts>
set -u
here=$(cd "$(dirname "$0")" && pwd)
d=$1; theme=$2; music=$3; base=$4; out=$5; th=${6:-2}
VISUALS=${VISUALS:-sdxs}
mkdir -p "$d/img" "$(dirname "$out")"
if [ "$VISUALS" = sdxs ] && [ -x "${SD_PY:-}" ]; then
  "$SD_PY" "$here/sdxs_images.py" "$d" "$base" || { echo "sdxs failed, falling back to blender"; VISUALS=blender; }
else
  VISUALS=blender
fi
if [ "$VISUALS" = blender ]; then
  n=$(python3 -c "import json,sys;print(len(json.load(open(sys.argv[1]))['scenes']))" "$d/plan.json")
  for i in $(seq 0 $((n-1))); do
    f=$(printf "%s/img/%02d.jpg" "$d" "$i"); [ -s "$f" ] && continue   # resumable: finished scenes are skipped
    blender -b -t "$th" -P "$here/blender_scene.py" -- "$theme" $((base+i)) "$d/img/raw.png" 1600 900 40 > /dev/null 2>&1
    # this Blender build has no OpenImageDenoise: denoise and upscale with ffmpeg
    ffmpeg -v error -y -i "$d/img/raw.png" -vf "hqdn3d=4:3:6:4,scale=1920:1080:flags=lanczos" -q:v 2 "$f"
    echo "$(basename "$d") scene $i/$((n-1)) done"
  done
  rm -f "$d/img/raw.png"
fi
# word-timed captions when stable-ts is available; assemble.py falls back to character share otherwise
[ -x "${ST_PY:-}" ] && "$ST_PY" "$here/align.py" "$d"
python3 "$here/assemble.py" "$d" "$music" "$out" && echo "$(basename "$d") VIDEO DONE"
