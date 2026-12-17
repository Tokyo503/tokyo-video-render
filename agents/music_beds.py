# -*- coding: utf-8 -*-
"""Round 102 #1 (2026-11-02, «كلها»): a fresh background-music bed per pillar every month, made with Lyria 3.5.

Until now every video used one of three fixed Mixkit tracks (assets/music/<pillar>.mp3, ~190 videos on the same three
beds). On the 1st of each month this asks Lyria 3.5 (Gemini API, GA 2026-09-03, about 0.08$ a song - about 0.24$ a
month) for one instrumental bed per pillar, trims it to a 45 s loopable bed, normalises the loudness, and replaces
assets/music/<pillar>.mp3 (render.sh mixes it at 0.09 under the voice and loops it as before). The Mixkit originals are
kept once as assets/music/<pillar>-mixkit.mp3. A bed that fails any check (too short, silent) keeps last month's bed.
The new beds also go to the public voice-test bucket and a push, so the owner can listen. Lyria audio carries Google's
SynthID watermark.
"""
import base64, json, os, subprocess, sys, time, urllib.error, urllib.request
from common import sb, S, log
try:
    from common import SUPABASE_URL
except ImportError:
    SUPABASE_URL = "https://ghornzlhvqnzbijagvwy.supabase.co"

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
MUSIC = os.path.join(ROOT, "assets", "music")
MONTH = time.strftime("%Y-%m", time.gmtime())
DRY = os.environ.get("DRY_RUN", "0") == "1"
PROMPTS = {
    "anime": "Instrumental only, absolutely no vocals or voices. A lo-fi hip hop beat with soft koto plucks and warm "
             "electric piano, relaxed but moving forward, around 85 BPM, about one minute long, a steady loopable "
             "groove with no intro build-up and no big ending.",
    "gaming": "Instrumental only, absolutely no vocals or voices. An energetic synthwave track with punchy drums and "
              "bright arpeggiated synths, video-game adventure mood, around 110 BPM, about one minute long, a steady "
              "loopable groove with no intro build-up and no big ending.",
    "gardening": "Instrumental only, absolutely no vocals or voices. Warm acoustic ambient music with a light oud melody, "
                 "soft hand percussion and gentle guitar, calm and bright like a sunny balcony morning, around 90 BPM, "
                 "about one minute long, a steady loopable groove with no intro build-up and no big ending.",
}
NAMES = {"anime": "أنمي", "gaming": "ألعاب", "gardening": "زراعة"}


def lyria(prompt):
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    body = {"model": "lyria-3.5", "input": prompt, "response_format": {"type": "audio"}}
    req = urllib.request.Request("https://generativelanguage.googleapis.com/v1beta/interactions",
                                 data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json", "x-goog-api-key": key})
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        raise RuntimeError("lyria HTTP %d %s" % (e.code, e.read()[:200].decode("utf-8", "replace")))
    for step in data.get("steps") or []:
        if step.get("type") != "model_output":
            continue
        for c in step.get("content") or []:
            if c.get("type") == "audio" and c.get("data"):
                return base64.b64decode(c["data"])
    raise RuntimeError("lyria: no audio in the reply (%s)" % json.dumps(data)[:200])


def secs(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                          "default=noprint_wrappers=1:nokey=1", path], capture_output=True, text=True, timeout=30).stdout
    return float(out.strip() or 0)


def peak_db(path):
    r = subprocess.run(["ffmpeg", "-hide_banner", "-i", path, "-af", "volumedetect", "-f", "null", "-"],
                       capture_output=True, text=True, timeout=120)
    for line in r.stderr.splitlines():
        if "max_volume:" in line:
            return float(line.split("max_volume:")[1].split("dB")[0])
    return -99.0


def bed(pillar):
    raw = "lyria-%s.bin" % pillar
    with open(raw, "wb") as fh:
        fh.write(lyria(PROMPTS[pillar]))
    total = secs(raw)
    if total < 30:
        raise RuntimeError("only %.0f s of music" % total)
    start = 4.0 if total >= 60 else 0.0   # skip the first bars (often a sparse intro)
    out = "%s-%s.mp3" % (pillar, MONTH)
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", str(start), "-t", "45", "-i", raw,
                    "-af", "loudnorm=I=-16:TP=-1.5:LRA=11,afade=t=in:st=0:d=0.5,afade=t=out:st=44:d=1",
                    "-ar", "44100", "-ac", "2", "-c:a", "libmp3lame", "-b:a", "160k", out], check=True, timeout=180)
    if secs(out) < 30 or peak_db(out) < -30:
        raise RuntimeError("bed failed the checks (length / silence)")
    return out


def upload(path):
    key = os.environ.get("SUPABASE_SERVICE_KEY", "")
    with open(path, "rb") as fh:
        req = urllib.request.Request("%s/storage/v1/object/voice-test/music-%s/%s" % (SUPABASE_URL, MONTH, path),
                                     data=fh.read(), method="POST",
                                     headers={"Authorization": "Bearer " + key, "apikey": key, "Content-Type": "audio/mpeg",
                                              "x-upsert": "true"})
    with urllib.request.urlopen(req, timeout=120) as r:
        log("  uploaded %s (HTTP %d)" % (path, r.status))
    return "%s/storage/v1/object/public/voice-test/music-%s/%s" % (SUPABASE_URL, MONTH, path)


def paid_off(env=None):
    """2026-12-01: Lyria is paid (about 0.24$ a month) and the Gemini key has no billing since 2026-11-29 (free-only rule),
    so on 12-01 all three beds came back 429 "limit: 0 ... Free Tier" and the run went red. Unless MUSIC_PAID=1 the job
    keeps the current beds (November's Lyria beds) without calling Lyria."""
    env = os.environ if env is None else env
    return S(env.get("MUSIC_PAID")) != "1"


def main():
    from state import put_state
    if paid_off():
        log("music: MUSIC-KEPT-FREE - Lyria is paid, the free-only rule keeps the current beds (MUSIC_PAID=1 calls it)")
        put_state("t2-music", "MUSIC-KEPT-FREE", {"month": MONTH, "made": [], "kept": sorted(PROMPTS),
                  "rule": "Lyria مدفوع، فالموسيقى الحالية تبقى (قاعدة المجاني فقط من 2026-11-26)؛ MUSIC_PAID=1 يرجّع التجديد الشهري",
                  "runner": "github-actions music_beds.py (round 102 #1, free-only 2026-12-01)"},
                  needs_action="no", writer="gh:music")
        return
    made, failed, links = {}, {}, {}
    for p in PROMPTS:
        try:
            made[p] = bed(p)
            log("  %s: %s (%.0f s)" % (p, made[p], secs(made[p])))
        except Exception as e:  # noqa: BLE001 - that pillar keeps last month's bed
            failed[p] = str(e)[:240]
            log("  %s: kept last month's bed - %s" % (p, failed[p]))
    changed = []
    for p, f in made.items():
        cur, keep = os.path.join(MUSIC, "%s.mp3" % p), os.path.join(MUSIC, "%s-mixkit.mp3" % p)
        if os.path.exists(cur) and not os.path.exists(keep):
            subprocess.run(["cp", cur, keep], check=True)
            changed.append(keep)
        if not DRY:
            subprocess.run(["cp", f, cur], check=True)
            changed.append(cur)
        try:
            links[p] = upload(f)
        except Exception as e:  # noqa: BLE001
            log("  upload %s: %s" % (p, e))
    with open(os.path.join(MUSIC, "beds.json"), "w", encoding="utf-8") as fh:
        json.dump({"month": MONTH, "source": "lyria-3.5 (Gemini API) - round 102 #1", "made": sorted(made),
                   "kept_previous": failed, "prompts": PROMPTS}, fh, ensure_ascii=False, indent=1)
    changed.append(os.path.join(MUSIC, "beds.json"))
    with open(os.environ.get("GITHUB_ENV", "/dev/null"), "a", encoding="utf-8") as fh:
        fh.write("MUSIC_CHANGED=%s\n" % " ".join(os.path.relpath(c, ROOT) for c in changed))
    verdict = "MUSIC-OK" if made and not failed else ("MUSIC-PARTIAL" if made else "MUSIC-FAILED")
    put_state("t2-music", verdict, {"month": MONTH, "made": sorted(made), "failed": failed, "links": links,
                                    "rule": "أول كل شهر موسيقى خلفية جديدة لكل ركيزة من Lyria 3.5؛ الفاشلة تبقى على موسيقى الشهر اللي قبل",
                                    "runner": "github-actions music_beds.py (round 102 #1)"},
              needs_action="no" if made else "yes", writer="gh:music")
    lines = ["%s: %s" % (NAMES[p], links.get(p, "—")) for p in made] + \
            ["%s: بقت على الموسيقى السابقة (%s)" % (NAMES[p], failed[p][:80]) for p in failed]
    try:
        sb("POST", "alerts", body=[{"kind": "test", "title": "🎵 موسيقى الخلفية الجديدة — %s" % MONTH,
                                    "body": "موسيقى هالشهر لكل ركيزة (اضغط واسمع):\n\n" + "\n".join(lines)}],
           prefer="return=minimal")
    except Exception as e:  # noqa: BLE001
        log("push skipped: %s" % e)
    log("music: %s" % verdict)
    if not made:
        sys.exit(1)


if __name__ == "__main__":
    main()
