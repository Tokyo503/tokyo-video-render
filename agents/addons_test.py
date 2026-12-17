# -*- coding: utf-8 -*-
"""Round 99 (2026-11-01, «كلها»): one-off tests of three GitHub finds - nothing published, nothing in the pipeline changed.

  python3 addons_test.py align   ctc-forced-aligner vs the current align_words.py (faster-whisper), scored against
                                 edge-tts's own word boundaries (exact ground truth) on the narrations of ready videos
  python3 addons_test.py depth   DepthFlow 3D parallax on a still of a ready video, rendered on a CPU runner (no GPU)
  python3 addons_test.py silma   SILMA TTS v1 (open Fusha voice) reading three narrations, next to the channel's voice
  python3 addons_test.py habibi  Round 108: Habibi-TTS Saudi (SAU) voice reading three narrations, next to the channel's voice;
                                 both re-transcribed with faster-whisper and scored against the narration, plus the
                                 current video's loudness (LUFS) for the -14 vs -16 question
  python3 addons_test.py freetts 2026-11-26: the render's Gemini TTS on the no-billing key (GEMINI_FREE_API_KEY), 6 narrations
  python3 addons_test.py supertonic 2026-12-05: Supertonic 3 (MIT code, OpenRAIL-M model, ONNX on the CPU) reading three
                                 narrations in two built-in voices, next to the channel's voice, with the Whisper clarity score
  python3 addons_test.py freeimg 2026-11-27: the render's scene prompts drawn by Cloudflare's free FLUX.2 [klein] 4B, by Gemini
                                 image models on the no-billing key, and by today's fal FLUX [schnell], on one sheet per narration

Each writes ops_state t2-addons-<test> and a push with the links; media go to the public Supabase bucket voice-test.
"""
import asyncio, json, os, re, statistics, subprocess, sys, time, urllib.parse, urllib.request
from difflib import SequenceMatcher
from common import sb, S, log
try:
    from common import SUPABASE_URL
except ImportError:
    SUPABASE_URL = "https://ghornzlhvqnzbijagvwy.supabase.co"

REL = "addons-" + time.strftime("%Y%m%d-%H%M", time.gmtime())
REPO = os.environ.get("GITHUB_REPOSITORY", "Tokyo503/tokyo-video-render")
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PILLAR_AR = {"Anime": "أنمي", "Gaming": "ألعاب", "Gardening": "زراعة"}
DIAC = re.compile(r"[ؐ-ًؚ-ٰٟۖ-ۭـ]")


def norm(w):
    w = DIAC.sub("", S(w))
    w = re.sub(r"[^\w؀-ۿ]+", "", w)
    w = re.sub("[إأآٱ]", "ا", w)
    return w.replace("ة", "ه").replace("ى", "ي").replace("ؤ", "و").replace("ئ", "ي").lower()


def run(cmd, timeout=1800):
    log("$ " + " ".join(cmd)[:200])
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    tail = (r.stdout + "\n" + r.stderr).strip().splitlines()[-6:]
    for t in tail:
        log("   | " + t[:200])
    return r.returncode, "\n".join(tail)[-600:]


def slots(n, per_pillar=False):
    rows = sb("GET", "slots?select=slot_id,pillar,narration,video_url,status&status=in.(Scheduled,Published)"
                     "&video_url=not.is.null&narration=not.is.null&order=slot_id.desc&limit=60") or []
    rows = [r for r in rows if S(r.get("narration")) and "/releases/download/" in S(r.get("video_url"))]
    if not per_pillar:
        return rows[:n]
    out = []
    for p in ("Anime", "Gaming", "Gardening"):
        out += [r for r in rows if r.get("pillar") == p][:n]
    return out


def video(s, name):
    m = re.search(r"/releases/download/([^/]+)/([^/?#]+)", S(s["video_url"]))
    code, _ = run(["gh", "release", "download", m.group(1), "--repo", REPO, "--pattern",
                   urllib.parse.unquote(m.group(2)), "--output", name, "--clobber"], 300)
    if code or not os.path.exists(name):
        raise RuntimeError("download failed")
    return name


def upload(path, ctype):
    key = os.environ.get("SUPABASE_SERVICE_KEY", "")
    with open(path, "rb") as fh:
        req = urllib.request.Request("%s/storage/v1/object/voice-test/%s/%s" % (SUPABASE_URL, REL, os.path.basename(path)),
                                     data=fh.read(), method="POST",
                                     headers={"Authorization": "Bearer " + key, "apikey": key, "Content-Type": ctype,
                                              "x-upsert": "true"})
    with urllib.request.urlopen(req, timeout=300) as r:
        log("  uploaded %s (HTTP %d)" % (path, r.status))
    return "%s/storage/v1/object/public/voice-test/%s/%s" % (SUPABASE_URL, REL, os.path.basename(path))


def report(test, verdict, payload, title, body):
    from state import put_state
    payload.update({"release": REL, "runner": "github-actions addons_test.py %s (round 99)" % test})
    put_state("t2-addons-" + test, verdict, payload, needs_action="no", writer="gh:addons")
    try:
        sb("POST", "alerts", body=[{"kind": "test", "title": title, "body": body}], prefer="return=minimal")
    except Exception as e:  # noqa: BLE001
        log("push skipped: %s" % e)
    log("%s: %s %s" % (test, verdict, json.dumps(payload, ensure_ascii=False)[:600]))


# ---------------------------------------------------------------- 1) aligner A/B
async def _edge(text, mp3):
    import edge_tts
    c = edge_tts.Communicate(text, "ar-SA-HamedNeural", boundary="WordBoundary")
    marks = []
    with open(mp3, "wb") as fh:
        async for ch in c.stream():
            if ch["type"] == "audio":
                fh.write(ch["data"])
            elif ch["type"] == "WordBoundary":
                marks.append((S(ch.get("text")), ch["offset"] / 1e7))
    return marks


def errors(truth, got):
    """ms of start error for each ground-truth word matched (by normalised spelling, in order) in an aligner's output."""
    a, b = [norm(w) for w, _ in truth], [norm(w.get("word")) for w in got]
    out = []
    for tag, i1, i2, j1, j2 in SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                out.append(abs(truth[i1 + k][1] - float(got[j1 + k]["start"])) * 1000.0)
    return out


def summary(errs, fails, secs, n_words):
    if not errs:
        return {"ok": False, "fails": fails, "seconds": round(secs, 1)}
    return {"ok": True, "words_scored": len(errs), "coverage_pct": round(100.0 * len(errs) / max(n_words, 1), 1),
            "mean_ms": round(statistics.mean(errs)), "median_ms": round(statistics.median(errs)),
            "within_100ms_pct": round(100.0 * sum(e <= 100 for e in errs) / len(errs), 1),
            "fails": fails, "seconds": round(secs, 1)}


def test_align():
    rows = slots(8)
    res = {"whisper": [[], 0, 0.0], "ctc": [[], 0, 0.0]}
    n_words, done, ctc_note = 0, 0, ""
    for i, s in enumerate(rows):
        text = re.sub(r"\s+", " ", S(s["narration"])).strip()
        mp3 = "edge%d.mp3" % i
        try:
            truth = asyncio.run(_edge(text, mp3))
        except Exception as e:  # noqa: BLE001
            log("  edge-tts %s: %s" % (s["slot_id"], str(e)[:200]))
            continue
        if len(truth) < 5:
            log("  %s: only %d word boundaries - skipped" % (s["slot_id"], len(truth)))
            continue
        n_words += len(truth)
        done += 1
        for method, cmd in (("whisper", ["python3", os.path.join(ROOT, "align_words.py"), mp3, text, "w%d.json" % i]),
                            ("ctc", ["/tmp/ctc/bin/python", os.path.join(HERE, "addons_workers.py"), "ctc", mp3, text,
                                     "c%d.json" % i])):
            out = cmd[-1]
            t0 = time.time()
            code, tail = run(cmd, 900)
            res[method][2] += time.time() - t0
            if code or not os.path.exists(out):
                res[method][1] += 1
                if method == "ctc":
                    ctc_note = tail
                continue
            res[method][0] += errors(truth, json.load(open(out, encoding="utf-8")))
    w, c = summary(*res["whisper"], n_words), summary(*res["ctc"], n_words)
    better = c.get("ok") and (not w.get("ok") or c["mean_ms"] < w["mean_ms"])
    verdict = "ALIGN-CTC-BETTER" if better else ("ALIGN-WHISPER-BETTER" if w.get("ok") else "ALIGN-TEST-FAILED")

    def line(name, x):
        if not x.get("ok"):
            return "%s: فشل في كل العيّنات (%d)" % (name, x.get("fails", 0))
        return "%s: متوسط الخطأ %d ملّي ثانية · %s%% من الكلمات خطأها أقل من 0.1 ثانية · غطّى %s%% · فشل %d · %d ث" % (
            name, x["mean_ms"], x["within_100ms_pct"], x["coverage_pct"], x["fails"], x["seconds"])
    body = ("قارنت طريقتين لتوقيت كلمات الترجمة على %d سكربت حقيقي، والمرجع توقيت الصوت نفسه (edge-tts):\n%s\n%s\n\nالنتيجة: %s" % (
        done, line("الحالية (Whisper)", w), line("الجديدة (ctc-forced-aligner)", c),
        "الجديدة أدق" if better else "الحالية أدق أو الجديدة ما اشتغلت"))
    report("align", verdict, {"samples": done, "words": n_words, "whisper": w, "ctc": c, "ctc_error": ctc_note[-300:],
                              "rule": "اختبار بس: ما يتغير شي في الرندر لين يوافق صاحب المشروع"},
           "🎯 اختبار توقيت الترجمة", body)

# ---------------------------------------------------------------- 2) DepthFlow
def test_depth():
    rows = [r for r in slots(1, per_pillar=True) if r["pillar"] in ("Anime", "Gaming")][:2]
    items, notes = [], []
    for s in rows:
        p = s["pillar"]
        try:
            mp4 = video(s, "%s-src.mp4" % p)
        except Exception as e:  # noqa: BLE001
            notes.append("%s: %s" % (p, e))
            continue
        still = "%s-still.jpg" % p
        run(["ffmpeg", "-y", "-loglevel", "error", "-ss", "3", "-i", mp4, "-frames:v", "1", "-q:v", "2", still])
        out = "%s-depthflow.mp4" % p
        t0 = time.time()
        code, tail = run(["xvfb-run", "-a", "-s", "-screen 0 1920x1080x24", "/tmp/df/bin/depthflow", "input", "-i", still,
                          "main", "-o", out, "-w", "1080", "-h", "1920", "-t", "5"], 1500)
        if code or not os.path.exists(out):
            code, tail = run(["xvfb-run", "-a", "-s", "-screen 0 1920x1080x24", "/tmp/df/bin/depthflow", "input", "-i",
                              still, "main", "-o", out], 1500)
        secs = round(time.time() - t0)
        if code or not os.path.exists(out):
            notes.append("%s: depthflow failed - %s" % (p, tail[-250:]))
            continue
        items.append({"pillar": p, "slot": s["slot_id"], "seconds": secs, "still": upload(still, "image/jpeg"),
                      "clip": upload(out, "video/mp4")})
    verdict = "DEPTH-OK" if items else "DEPTH-FAILED"
    lines = ["%s: مقطع 5 ثواني خلص في %d ثانية\n  الصورة الأصلية %s\n  بعد الحركة %s" % (
        PILLAR_AR.get(i["pillar"], i["pillar"]), i["seconds"], i["still"], i["clip"]) for i in items]
    body = ("جربت حركة DepthFlow ثلاثية الأبعاد على لقطة من فيديو جاهز، على سيرفر بدون كرت شاشة:\n\n" + "\n\n".join(lines)
            if items else "DepthFlow ما اشتغل على سيرفر GitHub بدون كرت شاشة:\n" + "\n".join(notes))
    report("depth", verdict, {"items": items, "notes": notes,
                              "rule": "اختبار بس: اللقطة مأخوذة من فيديو جاهز (فيها نص الشاشة)؛ ما يتغير شي في الرندر"},
           "🌊 اختبار الحركة ثلاثية الأبعاد", body)


# ---------------------------------------------------------------- 3) SILMA TTS
def test_silma():
    rows = slots(1, per_pillar=True)
    items, notes = [], []
    for s in rows:
        p, text = s["pillar"], re.sub(r"\s+", " ", S(s["narration"])).strip()
        item = {"pillar": p, "slot": s["slot_id"], "narration": text[:300]}
        try:
            mp4 = video(s, "%s.mp4" % p)
            cur = "%s-current.mp3" % p
            run(["ffmpeg", "-y", "-loglevel", "error", "-i", mp4, "-vn", "-c:a", "libmp3lame", "-b:a", "128k", cur])
            item["current"] = upload(cur, "audio/mpeg")
        except Exception as e:  # noqa: BLE001
            notes.append("%s current: %s" % (p, e))
        wav, mp3 = "%s-silma.wav" % p, "%s-silma.mp3" % p
        t0 = time.time()
        code, tail = run(["/tmp/silma/bin/python", os.path.join(HERE, "addons_workers.py"), "silma", text, wav], 1500)
        if not code and os.path.exists(wav):
            run(["ffmpeg", "-y", "-loglevel", "error", "-i", wav, "-c:a", "libmp3lame", "-b:a", "128k", mp3])
            item["silma"], item["seconds"] = upload(mp3, "audio/mpeg"), round(time.time() - t0)
        else:
            notes.append("%s silma: %s" % (p, tail[-250:]))
        items.append(item)
    ok = [i for i in items if i.get("silma")]
    verdict = "SILMA-READY" if ok else "SILMA-FAILED"
    lines = ["%s:\n  الصوت الحالي %s\n  SILMA %s" % (PILLAR_AR.get(i["pillar"], i["pillar"]), i.get("current") or "—",
                                                     i.get("silma") or "—") for i in items]
    body = ("اسمع نفس السكربت بالصوت الحالي وبصوت SILMA المفتوح (فصحى، احتياط لو انقطع صوت Gemini):\n\n" + "\n\n".join(lines)
            if ok else "SILMA ما اشتغل:\n" + "\n".join(notes))
    report("silma", verdict, {"samples": items, "notes": notes, "license": "Apache-2.0",
                              "rule": "اختبار سماع بس: احتياط فصحى، ما يتغير شي في النشر"}, "🎧 اختبار صوت SILMA", body)


# ---------------------------------------------------------------- 4) Habibi-TTS (Saudi dialect), round 108
_WHISPER = []


def heard(audio, text):
    """% of the narration's words that faster-whisper hears back, in order (1.0 = every word clear)."""
    if not _WHISPER:
        from faster_whisper import WhisperModel
        _WHISPER.append(WhisperModel("small", device="cpu", compute_type="int8"))
    import numpy as np  # decode with ffmpeg ourselves: independent of the av version faster-whisper would use
    pcm = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", audio, "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
                         capture_output=True, timeout=600).stdout
    segs, _ = _WHISPER[0].transcribe(np.frombuffer(pcm, np.int16).astype(np.float32) / 32768, language="ar",
                                     vad_filter=True)
    a = [norm(w) for w in S(text).split() if norm(w)]
    b = [norm(w) for w in " ".join(x.text for x in segs).split() if norm(w)]
    return round(100.0 * SequenceMatcher(a=a, b=b, autojunk=False).ratio(), 1)


def lufs(path):
    r = subprocess.run(["ffmpeg", "-hide_banner", "-i", path, "-af", "ebur128", "-f", "null", "-"],
                       capture_output=True, text=True, timeout=600)
    m = re.findall(r"I:\s+(-?[\d.]+) LUFS", r.stderr)
    return float(m[-1]) if m else None


def test_habibi():
    rows = slots(1, per_pillar=True)
    items, notes = [], []
    for s in rows:
        p, text = s["pillar"], re.sub(r"\s+", " ", S(s["narration"])).strip()
        item = {"pillar": p, "slot": s["slot_id"], "narration": text[:300]}
        try:
            mp4 = video(s, "%s.mp4" % p)
            item["current_lufs"] = lufs(mp4)
            cur = "%s-current.mp3" % p
            run(["ffmpeg", "-y", "-loglevel", "error", "-i", mp4, "-vn", "-c:a", "libmp3lame", "-b:a", "128k", cur])
            item["current"], item["current_heard_pct"] = upload(cur, "audio/mpeg"), heard(cur, text)
        except Exception as e:  # noqa: BLE001
            notes.append("%s current: %s" % (p, str(e)[:200]))
        wav, mp3 = "%s-habibi.wav" % p, "%s-habibi.mp3" % p
        t0 = time.time()
        code, tail = run(["/tmp/habibi/bin/python", os.path.join(HERE, "addons_workers.py"), "habibi", text, wav], 2400)
        if not code and os.path.exists(wav):
            run(["ffmpeg", "-y", "-loglevel", "error", "-i", wav, "-c:a", "libmp3lame", "-b:a", "128k", mp3])
            item["seconds"] = round(time.time() - t0)
            item["habibi"], item["habibi_heard_pct"] = upload(mp3, "audio/mpeg"), heard(mp3, text)
        else:
            notes.append("%s habibi: %s" % (p, tail[-250:]))
        items.append(item)
    ok = [i for i in items if i.get("habibi")]
    clearer = [i for i in ok if i.get("habibi_heard_pct", 0) > i.get("current_heard_pct", 101)]
    verdict = ("HABIBI-CLEARER" if ok and len(clearer) * 2 > len(ok) else "HABIBI-READY") if ok else "HABIBI-FAILED"

    def line(i):
        return ("%s:\n  الصوت الحالي %s (وضوح %s%% · %s LUFS)\n  Habibi السعودي %s (وضوح %s%% · %s ث)" % (
            PILLAR_AR.get(i["pillar"], i["pillar"]), i.get("current") or "—", i.get("current_heard_pct", "—"),
            i.get("current_lufs", "—"), i.get("habibi") or "—", i.get("habibi_heard_pct", "—"), i.get("seconds", "—")))
    body = ("اسمع نفس السكربت بالصوت الحالي وبصوت Habibi السعودي (نجدي). الوضوح = نسبة كلمات السكربت اللي سمعها Whisper:\n\n"
            + "\n\n".join(line(i) for i in items)
            + "\n\n⚠️ ترخيص نموذج SAU غير تجاري (CC-BY-NC-SA) — للسماع بس، ما ينفع لقناة مربحة."
            + "\nمعيار يوتيوب/تيك توك -14 LUFS، والرندر الحالي -16." if ok else "Habibi ما اشتغل:\n" + "\n".join(notes))
    report("habibi", verdict, {"samples": items, "notes": notes, "license": "code MIT; SAU checkpoint CC-BY-NC-SA-4.0",
                               "rule": "اختبار سماع بس: ترخيص غير تجاري، ما يتغير شي في الرندر أو النشر"},
           "🇸🇦 اختبار صوت Habibi السعودي", body)


# ---------------------------------------------------------------- 2026-12-05: Supertonic 3 as a free offline voice fallback
ST_VOICES = ("M1", "M3")


def test_supertonic():
    rows = slots(1, per_pillar=True)
    items, notes = [], []
    for s in rows:
        p, text = s["pillar"], re.sub(r"\s+", " ", S(s["narration"])).strip()
        item = {"pillar": p, "slot": s["slot_id"], "narration": text[:300], "voices": {}}
        try:
            mp4 = video(s, "%s.mp4" % p)
            cur = "%s-current.mp3" % p
            run(["ffmpeg", "-y", "-loglevel", "error", "-i", mp4, "-vn", "-c:a", "libmp3lame", "-b:a", "128k", cur])
            item["current"], item["current_heard_pct"] = upload(cur, "audio/mpeg"), heard(cur, text)
        except Exception as e:  # noqa: BLE001
            notes.append("%s current: %s" % (p, str(e)[:200]))
        for v in ST_VOICES:
            wav, mp3 = "%s-st-%s.wav" % (p, v), "%s-st-%s.mp3" % (p, v)
            t0 = time.time()
            code, tail = run(["/tmp/st/bin/python", os.path.join(HERE, "addons_workers.py"), "supertonic", text, wav, v], 900)
            if not code and os.path.exists(wav):
                run(["ffmpeg", "-y", "-loglevel", "error", "-i", wav, "-c:a", "libmp3lame", "-b:a", "128k", mp3])
                item["voices"][v] = {"url": upload(mp3, "audio/mpeg"), "heard_pct": heard(mp3, text),
                                     "seconds": round(time.time() - t0)}
            else:
                notes.append("%s %s: %s" % (p, v, tail[-250:]))
        items.append(item)
    ok = [i for i in items if i["voices"]]

    def best(i):
        return max((x["heard_pct"] for x in i["voices"].values()), default=0)
    close = [i for i in ok if best(i) >= i.get("current_heard_pct", 101) - 5]
    verdict = ("SUPERTONIC-CLEAR" if ok and len(close) * 2 > len(ok) else "SUPERTONIC-READY") if ok else "SUPERTONIC-FAILED"

    def line(i):
        return "%s:\n  الصوت الحالي %s (وضوح %s%%)\n" % (PILLAR_AR.get(i["pillar"], i["pillar"]), i.get("current") or "—",
                                                       i.get("current_heard_pct", "—")) + "\n".join(
            "  Supertonic %s %s (وضوح %s%% · %s ث)" % (v, x["url"], x["heard_pct"], x["seconds"]) for v, x in i["voices"].items())
    body = ("اسمع نفس السكربت بالصوت الحالي وبصوت Supertonic 3 (مجاني، يشتغل بدون إنترنت، احتياط لو رفض مفتاح Gemini).\n"
            "الوضوح = نسبة كلمات السكربت اللي سمعها Whisper:\n\n" + "\n\n".join(line(i) for i in items)
            if ok else "Supertonic ما اشتغل:\n" + "\n".join(notes))
    report("supertonic", verdict, {"samples": items, "notes": notes, "voices": list(ST_VOICES),
                                   "license": "code MIT; model OpenRAIL-M (commercial use allowed with use restrictions)",
                                   "rule": "اختبار سماع بس: ما يتغير شي في الرندر أو النشر"},
           "🗣️ اختبار صوت Supertonic المجاني", body)


def test_stfallback():
    """2026-12-05: the render's own voice block (the python heredoc inside synth_voice in render.sh, run as is) with no
    Gemini / Google key and SILMA off, so it must end on the Supertonic fallback. Proves the production path end to end."""
    src = open(os.path.join(ROOT, "render.sh"), encoding="utf-8").read()
    m = re.search(r"python3 - \"\$NARRATION\" <<'PY'\n(.*?)\nPY\n", src, re.S)
    with open("/tmp/voice_block.py", "w", encoding="utf-8") as fh:
        fh.write(m.group(1))
    items, notes = [], []
    for s in slots(1, per_pillar=True):
        p, text = s["pillar"], re.sub(r"\s+", " ", S(s["narration"])).strip()
        env = {k: v for k, v in os.environ.items()
               if k not in ("GEMINI_API_KEY", "GEMINI_FREE_API_KEY", "GOOGLE_TTS_KEY", "GITHUB_OUTPUT")}
        env.update({"SILMA_FALLBACK": "0", "SUPERTONIC_FALLBACK": "1", "GITHUB_WORKSPACE": ROOT, "VOICE": ""})
        work = "/tmp/stf-" + p
        os.makedirs(work, exist_ok=True)
        t0 = time.time()
        r = subprocess.run([sys.executable, "/tmp/voice_block.py", text], cwd=work, env=env, capture_output=True,
                           text=True, timeout=1200)
        out = (r.stdout + r.stderr)[-800:]
        mode = (re.findall(r"voice_mode=(\S+)", r.stdout) or [""])[-1]
        item = {"pillar": p, "slot": s["slot_id"], "voice_mode": mode, "exit": r.returncode, "seconds": round(time.time() - t0)}
        mp3 = os.path.join(work, "voice.mp3")
        if r.returncode == 0 and os.path.exists(mp3):
            dst = "%s-stfallback.mp3" % p
            subprocess.run(["cp", mp3, dst], check=True)
            item["url"], item["heard_pct"] = upload(dst, "audio/mpeg"), heard(dst, text)
        else:
            notes.append("%s: %s" % (p, out[-300:]))
        items.append(item)
    ok = [i for i in items if i["voice_mode"].startswith("supertonic:") and i.get("url")]
    verdict = "STFALLBACK-OK" if items and len(ok) == len(items) else "STFALLBACK-FAILED"
    body = "مسار الرندر نفسه بدون مفاتيح صوت: %d من %d انتهت على Supertonic.\n\n" % (len(ok), len(items)) + "\n".join(
        "%s: %s (وضوح %s%% · %s ث)" % (PILLAR_AR.get(i["pillar"], i["pillar"]), i.get("url") or i["voice_mode"] or "فشل",
                                      i.get("heard_pct", "—"), i["seconds"]) for i in items)
    report("stfallback", verdict, {"samples": items, "notes": notes, "rule": "اختبار بس: ما يتغير شي في الرندر أو النشر"},
           "🗣️ اختبار الصوت الاحتياطي Supertonic في مسار الرندر", body)


# ---------------------------------------------------------------- round 118 #2: hearing models vs Whisper small
GEMINI_GEN = "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent"
LITE_PROMPT = "Transcribe this Arabic speech verbatim, word for word, in Arabic script. Return only the transcription."


def gemini_text(model, mp3, prompt=None):
    """(transcript, note). Round 118 #2: inline mp3 to generateContent; Google's forum reports gemini-3.5-transcribe
    answering empty on REST, so an empty reply is recorded as a note, never as a zero score."""
    import base64
    with open(mp3, "rb") as fh:
        parts = [{"inlineData": {"mimeType": "audio/mp3", "data": base64.b64encode(fh.read()).decode("ascii")}}]
    body = {"contents": [{"role": "user", "parts": parts + ([{"text": prompt}] if prompt else [])}]}
    if prompt:
        body["generationConfig"] = {"temperature": 0}
    req = urllib.request.Request(GEMINI_GEN % model, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json",
                                          "x-goog-api-key": os.environ.get("GEMINI_API_KEY", "")})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            d = json.loads(r.read().decode("utf-8", "replace") or "{}")
    except urllib.error.HTTPError as e:
        return "", "HTTP %d %s" % (e.code, e.read().decode("utf-8", "replace")[:200])
    except Exception as e:  # noqa: BLE001
        return "", str(e)[:200]
    text = " ".join(S(p.get("text")) for c in d.get("candidates") or [] for p in (c.get("content") or {}).get("parts") or [])
    return text.strip(), "" if text.strip() else "empty reply %s" % json.dumps(d.get("usageMetadata") or {})[:160]


def heard_score(text, got):
    """Same score as heard(): % of the narration's words found back in order."""
    a = [norm(w) for w in S(text).split() if norm(w)]
    b = [norm(w) for w in S(got).split() if norm(w)]
    return round(100.0 * SequenceMatcher(a=a, b=b, autojunk=False).ratio(), 1)


def test_transcribe():
    """Round 118 #2 (2026-11-06, approved by the owner): the heard-back check scores clarity with Whisper small, which an open
    benchmark (echonova arabic-asr-benchmark) puts far behind Gemini 3.5 Transcribe on Arabic. On the last 10 narrations,
    the same score from Whisper small, Gemini 3.5 Transcribe and Gemini 3.5 Flash-Lite. Changes nothing in the render."""
    items, notes = [], []
    for s in slots(10):
        text = re.sub(r"\s+", " ", S(s["narration"])).strip()
        item = {"slot": s["slot_id"], "pillar": s.get("pillar")}
        try:
            mp4 = video(s, "t-%s.mp4" % s["slot_id"])
            mp3 = "t-%s.mp3" % s["slot_id"]
            run(["ffmpeg", "-y", "-loglevel", "error", "-i", mp4, "-vn", "-ac", "1", "-c:a", "libmp3lame", "-b:a", "64k", mp3])
            item["whisper_small"] = heard(mp3, text)
            for key, model, prompt in (("gemini_transcribe", "gemini-3.5-transcribe", None),
                                       ("gemini_flash_lite", "gemini-3.5-flash-lite", LITE_PROMPT)):
                got, note = gemini_text(model, mp3, prompt)
                item[key] = heard_score(text, got) if got else None
                if note:
                    item[key + "_note"] = note
        except Exception as e:  # noqa: BLE001
            notes.append("%s: %s" % (s["slot_id"], str(e)[:200]))
        items.append(item)

    def med(k):
        v = [i[k] for i in items if isinstance(i.get(k), (int, float))]
        return [round(statistics.median(v), 1) if v else None, len(v)]
    m = {k: med(k) for k in ("whisper_small", "gemini_transcribe", "gemini_flash_lite")}
    gem = [x for x in (m["gemini_transcribe"][0], m["gemini_flash_lite"][0]) if x is not None]
    w = m["whisper_small"][0]
    verdict = ("TRANSCRIBE-NONE" if not gem else
               "TRANSCRIBE-BETTER" if w is not None and max(gem) >= w + 10 else "TRANSCRIBE-SIMILAR")
    body = ("نسبة كلمات السكربت اللي سمعها كل نموذج (الوسيط، وبين القوسين عدد الفيديوهات):\n"
            "• Whisper small (الحالي في الرندر): %s%% (%s)\n• Gemini 3.5 Transcribe: %s%% (%s)\n• Gemini 3.5 Flash-Lite: %s%% (%s)"
            % tuple(x for k in ("whisper_small", "gemini_transcribe", "gemini_flash_lite") for x in m[k]))
    report("transcribe", verdict, {"samples": items, "notes": notes, "median": m,
                                   "rule": "اختبار بس: ما يتغير شي في الرندر. أعلى بـ 10 نقاط أو أكثر من Whisper = TRANSCRIBE-BETTER"},
           "🎧 اختبار نماذج السماع", body)


# ---------------------------------------------------------------- 2026-11-26: render voice on the free Gemini key
FREE_TTS_PROMPT = ("اقرأ النص التالي بلهجة سعودية عفوية (نجدية بيضاء) كأنك شاب سعودي يسولف مع ربعه، بحماس وإيقاع سريع "
                   "مناسب لفيديو قصير، بدون أي تعليق إضافي:\n")   # the render's own direction (render.sh gemini_tts)


def free_tts(text, voice, model, out_mp3):
    """(ok, http_code, seconds, note). One render voice through generateContent on GEMINI_FREE_API_KEY (no billing),
    with the same model, voice and Saudi direction as render.sh; L16 24 kHz PCM -> mp3."""
    import base64
    body = {"contents": [{"role": "user", "parts": [{"text": FREE_TTS_PROMPT + text}]}],
            "generationConfig": {"responseModalities": ["AUDIO"],
                                 "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}}}}
    req = urllib.request.Request(GEMINI_GEN % model, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json",
                                          "x-goog-api-key": os.environ.get("GEMINI_FREE_API_KEY", "")})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            d = json.loads(r.read().decode("utf-8", "replace") or "{}")
    except urllib.error.HTTPError as e:
        return False, e.code, round(time.time() - t0, 1), e.read().decode("utf-8", "replace")[:240]
    except Exception as e:  # noqa: BLE001
        return False, 0, round(time.time() - t0, 1), str(e)[:240]
    parts = [p for c in d.get("candidates") or [] for p in (c.get("content") or {}).get("parts") or []]
    data = [p["inlineData"]["data"] for p in parts if (p.get("inlineData") or {}).get("data")]
    if not data:
        return False, 200, round(time.time() - t0, 1), "no audio %s" % json.dumps(d.get("usageMetadata") or {})[:160]
    with open(out_mp3 + ".pcm", "wb") as fh:
        fh.write(base64.b64decode(data[-1]))
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "s16le", "-ar", "24000", "-ac", "1", "-i", out_mp3 + ".pcm",
         "-c:a", "libmp3lame", "-b:a", "128k", out_mp3])
    return os.path.exists(out_mp3), 200, round(time.time() - t0, 1), ""


def test_freetts():
    """2026-11-26 (the owner: «1», find a free render voice): the render's Gemini TTS is the last paid Gemini call. The same
    model, voice and direction on the no-billing key (GEMINI_FREE_API_KEY), on 6 recent narrations (2 per pillar), back
    to back like a render day. Scored with the render's own heard-back score next to the published voice. Changes nothing
    in the render."""
    model = os.environ.get("FREE_TTS_MODEL") or "gemini-3.1-flash-tts-preview"
    items, notes = [], []
    for s in slots(2, per_pillar=True):
        p, sid, text = s["pillar"], s["slot_id"], re.sub(r"\s+", " ", S(s["narration"])).strip()
        item = {"pillar": p, "slot": sid, "narration": text[:300]}
        try:
            mp4 = video(s, "%s.mp4" % sid)
            cur = "%s-current.mp3" % sid
            run(["ffmpeg", "-y", "-loglevel", "error", "-i", mp4, "-vn", "-c:a", "libmp3lame", "-b:a", "128k", cur])
            item["current"], item["current_heard_pct"] = upload(cur, "audio/mpeg"), heard(cur, text)
        except Exception as e:  # noqa: BLE001
            notes.append("%s current: %s" % (sid, str(e)[:200]))
        mp3 = "%s-free.mp3" % sid
        ok, code, secs, note = free_tts(text, "Puck", model, mp3)
        item.update({"http": code, "seconds": secs})
        if ok:
            item["free"], item["free_heard_pct"], item["free_lufs"] = upload(mp3, "audio/mpeg"), heard(mp3, text), lufs(mp3)
        else:
            item["note"] = note
            notes.append("%s free tts: HTTP %s %s" % (sid, code, note[:160]))
        items.append(item)
    ok = [i for i in items if i.get("free")]
    med = lambda k: round(statistics.median([i[k] for i in ok if isinstance(i.get(k), (int, float))]), 1) if ok else None
    cur_m, free_m = med("current_heard_pct"), med("free_heard_pct")
    if len(ok) < len(items):
        verdict = "FREETTS-QUOTA" if any(i.get("http") == 429 for i in items) else "FREETTS-FAILED"
    elif free_m is not None and cur_m is not None and free_m >= cur_m - 5:
        verdict = "FREETTS-OK"
    else:
        verdict = "FREETTS-WORSE"

    def line(i):
        return "%s %s:\n  الحالي %s (وضوح %s%%)\n  المجاني %s (وضوح %s%% · %s LUFS · %s ث · HTTP %s)" % (
            PILLAR_AR.get(i["pillar"], i["pillar"]), i["slot"], i.get("current") or "—", i.get("current_heard_pct", "—"),
            i.get("free") or "—", i.get("free_heard_pct", "—"), i.get("free_lufs", "—"), i.get("seconds", "—"), i.get("http"))
    body = ("صوت الرندر نفسه (%s، Puck، نفس توجيه اللهجة) بالمفتاح المجاني، %d من %d نجحت. الوسيط: الحالي %s%% · المجاني %s%%\n\n"
            % (model, len(ok), len(items), cur_m, free_m)) + "\n\n".join(line(i) for i in items)
    report("freetts", verdict, {"samples": items, "notes": notes, "model": model, "median_current": cur_m,
                                "median_free": free_m, "ok": len(ok), "tried": len(items),
                                "rule": "اختبار بس: ما يتغير شي في الرندر. FREETTS-OK = كلها نجحت ووسيط الوضوح ما نزل أكثر من 5 نقاط"},
           "🎙️ اختبار صوت الرندر المجاني", body)


FREEIMG_ENGINES = (("cf", "Cloudflare Klein 4B (مجاني)"), ("geminifree", "Gemini بالمفتاح المجاني"),
                   ("auto", "سلسلة الرندر الجديدة (مجاني أولاً)")) + \
    ((("fal", "fal FLUX schnell (الحالي)"),) if os.environ.get("FREEIMG_FAL", "1") != "0" else ())


def test_freeimg():
    """2026-11-27 (the owner: everything free): fal FLUX [schnell] draws the render's three stills, the last paid piece. Scene
    prompts are written once per narration by gen_visuals.py itself (the render's own prompt writer), then the same three
    prompts go through each engine with VISUALS_PROMPTS + VISUALS_ONLY. Each engine's stills are uploaded with a sheet
    (engines as rows). Verdict FREEIMG-OK = Cloudflare drew every still; the look is judged by eye on the sheets."""
    gv = os.path.join(ROOT, "gen_visuals.py")
    hints = {"Anime": "Anime cinematic", "Gaming": "Gaming cinematic", "Gardening": "Gardening cinematic"}
    items, notes = [], []
    for s in slots(1, per_pillar=True):
        p, sid, text = s["pillar"], s["slot_id"], re.sub(r"\s+", " ", S(s["narration"])).strip()
        item = {"pillar": p, "slot": sid, "engines": {}}
        work = "fi-%s" % sid
        os.makedirs(work, exist_ok=True)
        env = dict(os.environ, VISUALS_ONLY="fal", FAL_KEY="")   # prompts only: no engine available -> exits after writing scenes.json
        subprocess.run(["python3", "-I", gv, text, hints.get(p, ""), work], capture_output=True, text=True, timeout=300, env=env)
        scenes = os.path.join(work, "scenes.json")
        if not os.path.exists(scenes):
            notes.append("%s: no scene prompts" % sid)
            continue
        rows = []
        for eng, _label in FREEIMG_ENGINES:
            d = os.path.join(work, eng)
            os.makedirs(d, exist_ok=True)
            e = dict(os.environ, VISUALS_PROMPTS=os.path.abspath(scenes),
                     VISUALS_ONLY={"geminifree": "gemini", "auto": ""}.get(eng, eng),
                     FREE_VISUALS="1", VISUALS_ENGINE="flux", KLEIN_AB="off", SLOT_ID="")
            if eng == "auto":
                e["GITHUB_WORKSPACE"] = os.path.abspath(d)   # the paid-usage log lands here: empty = nothing billed
            if eng == "geminifree":
                e["GEMINI_API_KEY"] = os.environ.get("GEMINI_FREE_API_KEY", "")
            t0 = time.time()
            r = subprocess.run(["python3", "-I", gv, text, hints.get(p, ""), d], capture_output=True, text=True, timeout=600, env=e)
            secs = round(time.time() - t0, 1)
            out = (r.stdout + "\n" + r.stderr).strip()
            for t in out.splitlines()[-8:]:
                log("   %s | %s" % (eng, t[:220]))
            stills = [os.path.join(d, "bg%d.jpg" % i) for i in (1, 2, 3)]
            ok = r.returncode == 0 and all(os.path.exists(x) for x in stills)
            info = {"ok": ok, "seconds": secs, "log": out.splitlines()[-1][:200] if out else ""}
            if eng == "auto":
                info["paid_gemini_calls"] = sum(1 for _ in open(os.path.join(d, "gemini_usage.jsonl"))) \
                    if os.path.exists(os.path.join(d, "gemini_usage.jsonl")) else 0
                info["paid_fal_stills"] = out.count("via fal:")
            if ok:
                rows.append(d)
                row = os.path.join(work, "%s-%s.jpg" % (sid, eng))
                run(["ffmpeg", "-y", "-loglevel", "error", "-i", stills[0], "-i", stills[1], "-i", stills[2], "-filter_complex",
                     "[0]scale=432:768:force_original_aspect_ratio=increase,crop=432:768[a];"
                     "[1]scale=432:768:force_original_aspect_ratio=increase,crop=432:768[b];"
                     "[2]scale=432:768:force_original_aspect_ratio=increase,crop=432:768[c];[a][b][c]hstack=3", row])
                if os.path.exists(row):
                    info["row"] = upload(row, "image/jpeg")
                info["size"] = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                                    "-of", "csv=p=0", stills[0]], 60)[1].strip()
            item["engines"][eng] = info
        with open(scenes, encoding="utf-8") as fh:
            item["prompts"] = [x[:200] for x in json.load(fh)]
        items.append(item)
    cf_ok = sum(1 for i in items if i["engines"].get("cf", {}).get("ok"))
    if not os.environ.get("CF_ACCOUNT_ID") or not os.environ.get("CF_AI_TOKEN"):
        verdict = "FREEIMG-NO-CF-KEY"
    elif items and cf_ok == len(items):
        verdict = "FREEIMG-OK"
    else:
        verdict = "FREEIMG-CF-FAILED"
    gem_ok = sum(1 for i in items if i["engines"].get("geminifree", {}).get("ok"))
    auto_free = [i for i in items if i["engines"].get("auto", {}).get("ok") and not i["engines"]["auto"].get("paid_fal_stills")
                 and not i["engines"]["auto"].get("paid_gemini_calls")]
    if items and len(auto_free) == len(items):
        verdict = "FREEIMG-OK"   # the render's own chain drew every still on free engines, nothing billed
    labels = dict(FREEIMG_ENGINES)

    def line(i):
        return "%s %s:\n" % (PILLAR_AR.get(i["pillar"], i["pillar"]), i["slot"]) + "\n".join(
            "  %s: %s" % (labels[k], v.get("row") or ("فشل · " + v.get("log", "")[:90])) for k, v in i["engines"].items())
    body = ("نفس برومبتات الرندر. السلسلة الجديدة مجانية بالكامل %d من %d · Gemini المجاني %d من %d · Cloudflare %d من %d\n\n"
            % (len(auto_free), len(items), gem_ok, len(items), cf_ok, len(items))) + "\n\n".join(line(i) for i in items)
    report("freeimg", verdict, {"samples": items, "notes": notes, "cf_ok": cf_ok, "gemini_free_ok": gem_ok,
                                "tried": len(items), "rule": "اختبار بس: ما يتغير شي في الرندر"},
           "🖼️ اختبار صور الرندر المجانية", body)


if __name__ == "__main__":
    {"align": test_align, "depth": test_depth, "silma": test_silma, "habibi": test_habibi,
     "supertonic": test_supertonic, "stfallback": test_stfallback, "transcribe": test_transcribe, "freetts": test_freetts, "freeimg": test_freeimg}[sys.argv[1]]()   # round 118 #2; 2026-11-26 freetts
