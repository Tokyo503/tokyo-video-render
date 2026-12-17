# -*- coding: utf-8 -*-
"""Round 77 (2026-10-18): listening test before the TTS model switch - nothing published, nothing in the pipeline changed.

Google's deprecations page lists both TTS models the render uses (gemini-3.1-flash-tts-preview, and the fallback
gemini-2.5-flash-preview-tts) with gemini-3.8-flash-tts / gemini-3.8-flash-lite-tts as replacements, and 22 October 2026
on the page. For one ready video per pillar this reads the same narration with the same voice (Puck for Anime and
Gaming, Kore for Gardening) and the same casual Saudi prompt render.sh uses, on the current model and on both new ones.
The mp3s go to the public Supabase bucket voice-test/<stamp>/ (playable on the phone); links and each take's length
land in ops_state t2-tts38 and a push notification.
"""
import base64, json, os, subprocess, time, urllib.error, urllib.request
from common import sb, S, log, SUPABASE_URL
from state import put_state

REL = "tts38-" + time.strftime("%Y%m%d-%H%M", time.gmtime())
SAUDI = ("اقرأ النص التالي بلهجة سعودية عفوية (نجدية بيضاء) كأنك شاب سعودي يسولف مع ربعه، بحماس وإيقاع سريع "
         "مناسب لفيديو قصير، بدون أي تعليق إضافي:\n")   # render.sh, round 72
VOICES = {"Anime": "Puck", "Gaming": "Puck", "Gardening": "Kore"}   # dispatcher.VOICES since 2026-10-17
NAMES = {"Anime": "أنمي", "Gaming": "ألعاب", "Gardening": "زراعة"}
MODELS = [("now", "gemini-3.1-flash-tts-preview"), ("38", "gemini-3.8-flash-tts"), ("38lite", "gemini-3.8-flash-lite-tts")]
LABEL = {"now": "الحالي 3.1", "38": "الجديد 3.8 Flash", "38lite": "الجديد 3.8 Flash-Lite"}


def pick(pillar):
    rows = sb("GET", "slots?select=slot_id,narration&status=in.(Scheduled,Approved)&pillar=eq.%s"
                     "&narration=not.is.null&order=slot_id.desc&limit=1" % pillar) or []
    return rows[0] if rows and S(rows[0].get("narration")) else None


def take(model, text, voice, out):
    """One take -> (mp3 path, seconds). Raises with the HTTP error text when the model refuses."""
    body = {"contents": [{"role": "user", "parts": [{"text": SAUDI + text}]}],
            "generationConfig": {"responseModalities": ["AUDIO"],
                                 "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}}}}
    req = urllib.request.Request("https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent" % model,
                                 data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json",
                                          "x-goog-api-key": os.environ.get("GEMINI_API_KEY", "").strip()})
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        raise RuntimeError("HTTP %d %s" % (e.code, e.read().decode("utf-8", "replace")[:200]))
    inline = data["candidates"][0]["content"]["parts"][0]["inlineData"]
    rate = 24000
    for tok in (inline.get("mimeType") or "").split(";"):
        if tok.strip().startswith("rate="):
            rate = int(tok.strip()[5:])
    pcm = base64.b64decode(inline["data"])
    with open("take.pcm", "wb") as fh:
        fh.write(pcm)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "s16le", "-ar", str(rate), "-ac", "1", "-i", "take.pcm",
                    "-c:a", "libmp3lame", "-b:a", "128k", out], check=True)
    return out, round(len(pcm) / (2.0 * rate), 1)


def main():
    key = os.environ.get("SUPABASE_SERVICE_KEY", "")
    base = "%s/storage/v1/object/public/voice-test/%s/" % (SUPABASE_URL, REL)
    rows, lines, made = [], [], 0
    for pillar, voice in VOICES.items():
        s = pick(pillar)
        if not s:
            log("%s: no ready narration" % pillar)
            continue
        item = {"pillar": pillar, "voice": voice, "slot": s["slot_id"], "narration": S(s["narration"])[:300], "takes": {}}
        for tag, model in MODELS:
            f = "%s-%s.mp3" % (pillar, tag)
            try:
                path, secs = take(model, S(s["narration"]), voice, f)
                with open(path, "rb") as fh:
                    req = urllib.request.Request("%s/storage/v1/object/voice-test/%s/%s" % (SUPABASE_URL, REL, f),
                                                 data=fh.read(), method="POST",
                                                 headers={"Authorization": "Bearer " + key, "apikey": key,
                                                          "Content-Type": "audio/mpeg", "x-upsert": "true"})
                with urllib.request.urlopen(req, timeout=120) as r:
                    log("  %s %s: %.1f s, uploaded (HTTP %d)" % (pillar, model, secs, r.status))
                item["takes"][tag] = {"model": model, "url": base + f, "secs": secs}
                made += 1
            except Exception as e:  # noqa: BLE001 - one refused model must not stop the other takes
                log("  %s %s: %s" % (pillar, model, str(e)[:220]))
                item["takes"][tag] = {"model": model, "error": str(e)[:220]}
            time.sleep(2)
        rows.append(item)
        lines.append("%s (%s):\n%s" % (NAMES[pillar], voice, "\n".join(
            "  %s: %s" % (LABEL[t], ("%s (%.1f ث)" % (v["url"], v["secs"])) if v.get("url") else "ما اشتغل — " + v["error"][:80])
            for t, v in item["takes"].items())))
    verdict = "TTS38-READY" if made else "TTS38-FAIL"
    put_state("t2-tts38", verdict, {"release": REL, "samples": rows,
              "rule": "اختبار سماع قبل تحويل الصوت: نفس النص ونفس الصوت ونفس الإلقاء السعودي على الموديل الحالي والموديلين الجدد",
              "runner": "github-actions tts38_test.py (round 77)"}, needs_action="no", writer="gh:tts38")
    if made:
        try:
            sb("POST", "alerts", body=[{"kind": "test", "title": "🎧 الصوت على الموديل الجديد جاهز",
                                        "body": "نفس الفيديو بنفس الصوت، الموديل الحالي ضد الجديد (اضغط الرابط):\n\n" + "\n\n".join(lines)}],
               prefer="return=minimal")
        except Exception as e:  # noqa: BLE001
            log("push skipped: %s" % e)
    log("%s: %d takes · %s" % (verdict, made, json.dumps(rows, ensure_ascii=False)[:900]))
    if not made:
        raise SystemExit("no take made")


if __name__ == "__main__":
    main()
