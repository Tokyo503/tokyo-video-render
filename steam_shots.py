"""Round 57 #1 - Gaming test: three official Steam screenshots of the video's game as the stills (bg1..3.jpg) instead
of generated ones. Each becomes 1080x1920: the screenshot (its centre 4:3) sharp in the middle over a blurred, darkened
copy of itself, so the vertical crop and the camera move later cut nothing that matters.
Usage: steam_shots.py <appid> <out_dir>. Any failure exits non-zero and render.sh makes generated stills instead.
Games Steam marks for nudity / sexual content or 18+ are refused here too (the dispatcher already skips them)."""
import json, os, subprocess, sys, urllib.parse, urllib.request

FILTER = ("[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,gblur=sigma=30,eq=brightness=-0.15[bg];"
          "[0:v]crop=w='min(iw,ih*4/3)':h=ih,scale=900:-2[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2,format=yuvj420p")


def get(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": "tokyo-render/5"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def pick(shots):
    order = [i for i in (0, 2, 4, 1, 3, 5) if i < len(shots)][:3]
    return [shots[i] for i in order]


def allowed(url):
    u = urllib.parse.urlparse(url)
    host = (u.hostname or "").lower()
    return u.scheme == "https" and (host.endswith(".steamstatic.com") or host.endswith(".steampowered.com"))


def main(appid, out):
    if not appid.isdigit():
        raise SystemExit("bad appid %r" % appid)
    d = json.loads(get("https://store.steampowered.com/api/appdetails?"
                       + urllib.parse.urlencode({"appids": appid, "cc": "US", "l": "english"})).decode("utf-8", "replace"))
    x = d.get(appid) or {}
    data = x.get("data") if x.get("success") else None
    if not data:
        raise SystemExit("no store data for app %s" % appid)
    age = str(data.get("required_age") or "0").strip()
    ids = {int(i) for i in ((data.get("content_descriptors") or {}).get("ids") or []) if str(i).isdigit()}
    if (int(age) if age.isdigit() else 0) >= 18 or ids & {1, 3, 4}:
        raise SystemExit("refused: age %s, descriptors %s" % (age, sorted(ids)))
    shots = [str(s.get("path_full")) for s in data.get("screenshots") or [] if isinstance(s, dict) and s.get("path_full")]
    chosen = pick(shots)
    if len(chosen) < 3:
        raise SystemExit("only %d screenshots" % len(shots))
    for n, url in enumerate(chosen, 1):
        if not allowed(url):
            raise SystemExit("unexpected screenshot host: %s" % url[:80])
        raw = get(url, 60)
        if not 20000 <= len(raw) <= 15000000:
            raise SystemExit("screenshot %d: %d bytes" % (n, len(raw)))
        src, dst = os.path.join(out, "ss%d.jpg" % n), os.path.join(out, "bg%d.jpg" % n)
        with open(src, "wb") as fh:
            fh.write(raw)
        subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", src, "-filter_complex", FILTER,
                        "-frames:v", "1", "-q:v", "2", dst], check=True, timeout=120)
        os.remove(src)
        if os.path.getsize(dst) < 20000:
            raise SystemExit("composite %d too small" % n)
    print("steam screenshots ready: app %s (%s), %d of %d screenshots" % (appid, data.get("name"), len(chosen), len(shots)))


if __name__ == "__main__":
    main((sys.argv[1:2] or [""])[0].strip(), (sys.argv[2:3] or ["."])[0])
