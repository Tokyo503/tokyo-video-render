"""2026-11-04 (the owner: «كل انمي ولا لعبه لازم تحط صوره الغلاف حقها») - the official cover of the video's anime or game
as a framed card. The dispatcher finds the cover (agents/cover.py) and appends |cover:<url> to VISUALS; render.sh shows
the card in the middle of the frame over the hook's first 4.6 s, under the hook text and the captions.
Usage: cover_card.py <url> <out.png>. Downloads only from the hosts agents/cover.py uses (AniList, Steam, Wikimedia),
then fits the cover inside 744x618 (a 2:3 poster comes out about 412x618) with a 6 px brand-yellow frame.
Any failure exits non-zero and render.sh renders the video without the card, exactly as before."""
import os, subprocess, sys, urllib.parse, urllib.request

HOSTS = ("anilist.co", "steamstatic.com", "steampowered.com", "wikimedia.org")
CARD = ("scale=744:618:force_original_aspect_ratio=decrease:flags=lanczos,"
        "pad=iw+12:ih+12:6:6:color=0xFFD400,format=rgba")


def allowed(url):
    u = urllib.parse.urlparse(url)
    host = (u.hostname or "").lower()
    return u.scheme == "https" and any(host == h or host.endswith("." + h) for h in HOSTS)


def main(url, out):
    if not allowed(url):
        raise SystemExit("cover host not allowed: %s" % url[:100])
    req = urllib.request.Request(url, headers={"User-Agent": "tokyo503-render/5 (cover card; github.com/Tokyo503)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        if not allowed(r.geturl()):
            raise SystemExit("cover redirected off the allowed hosts: %s" % r.geturl()[:100])
        raw = r.read(15000001)
    if not 3000 <= len(raw) <= 15000000:
        raise SystemExit("cover: %d bytes" % len(raw))
    src = out + ".src"
    with open(src, "wb") as fh:
        fh.write(raw)
    try:
        subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", src, "-vf", CARD,
                        "-frames:v", "1", out], check=True, timeout=60)
    finally:
        os.remove(src)
    if os.path.getsize(out) < 2000:
        raise SystemExit("cover card too small")
    print("cover card ready: %s" % url[:140])


if __name__ == "__main__":
    main((sys.argv[1:2] or [""])[0].strip(), (sys.argv[2:3] or ["cover.png"])[0])
