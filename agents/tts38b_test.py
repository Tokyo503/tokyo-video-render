# -*- coding: utf-8 -*-
"""Round 78 (2026-10-18): second TTS listening test - nothing published, nothing in the pipeline changed.

Round 77's takes on gemini-3.8-flash(-lite)-tts came out ~1.8x longer than the same narration on the current
gemini-3.1-flash-tts-preview. Google's speech-generation guide (updated 2026-10-12) explains it: Gemini 3.8 TTS treats the
text as a verbatim transcript, so the Saudi-delivery instruction render.sh puts in front of the narration was read aloud.
3.8 takes delivery directions only in speech_metadata.style (Interactions API), and asks that accents come from the voice
itself (Extended Voice Library / Voice design), not from style.

For one ready narration per pillar this makes, on the same text:
  now          gemini-3.1-flash-tts-preview, the exact request render.sh sends today (reference)
  lite         gemini-3.8-flash-lite-tts, Puck/Kore, transcript only, short delivery style in speech_metadata
  flash        gemini-3.8-flash-tts, same
  lib          gemini-3.8-flash-lite-tts, a Saudi/Gulf Arabic voice from the Extended Voice Library (if one exists)
Each take records seconds, words/second and its length against the reference; a take over 1.35x the reference is
flagged as probably reading extra text. mp3s go to the public bucket voice-test/<stamp>/, results to ops_state t2-tts38b
and a push to the owner's phone.
"""
import base64, json, os, subprocess, time, urllib.error, urllib.parse, urllib.request
from common import sb, S, log, SUPABASE_URL
from state import put_state

REL = "tts38b-" + time.strftime("%Y%m%d-%H%M", time.gmtime())
KEY = os.environ.get("GEMINI_API_KEY", "").strip()
API = "https://generativelanguage.googleapis.com/v1beta"
SAUDI = ("اقرأ النص التالي بلهجة سعودية عفوية (نجدية بيضاء) كأنك شاب سعودي يسولف مع ربعه، بحماس وإيقاع سريع "
         "مناسب لفيديو قصير، بدون أي تعليق إضافي:\n")   # render.sh, round 72 - only for the 3.1 reference take
STYLE = "casual and energetic, like chatting with friends, speaking rapidly"
VOICES = {"Anime": "Puck", "Gaming": "Puck", "Gardening": "Kore"}   # dispatcher.VOICES since 2026-10-17
LIB_GENDER = {"Anime": "male", "Gaming": "male", "Gardening": "female"}   # Puck is male, Kore female
NAMES = {"Anime": "أنمي", "Gaming": "ألعاب", "Gardening": "زراعة"}
LABEL = {"now": "الحالي 3.1", "lite": "3.8 Lite (Puck/Kore)", "flash": "3.8 Flash (Puck/Kore)", "lib": "3.8 Lite صوت سعودي من مكتبة قوقل"}
FLAG_RATIO = 1.35


def _post(url, body):
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json", "x-goog-api-key": KEY})
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise RuntimeError("HTTP %d %s" % (e.code, e.read().decode("utf-8", "replace")[:240]))


def find_audio(node):
    """Last {'type': 'audio', 'data': ...} block anywhere in an Interactions reply (steps[].content[] in REST)."""
    found = None
    if isinstance(node, dict):
        if node.get("type") == "audio" and isinstance(node.get("data"), str):
            found = node
        for v in node.values():
            f = find_audio(v)
            if f is not None:
                found = f
    elif isinstance(node, list):
        for v in node:
            f = find_audio(v)
            if f is not None:
                found = f
    return found


def to_mp3(raw, rate, out):
    """raw = headerless s16le PCM, or a WAV if the server ignored the requested mime type."""
    if raw[:4] == b"RIFF":
        with open("take.wav", "wb") as fh:
            fh.write(raw)
        src = ["-i", "take.wav"]
    else:
        with open("take.pcm", "wb") as fh:
            fh.write(raw)
        src = ["-f", "s16le", "-ar", str(rate), "-ac", "1", "-i", "take.pcm"]
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error"] + src + ["-c:a", "libmp3lame", "-b:a", "128k", out], check=True)
    p = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                        "default=noprint_wrappers=1:nokey=1", out], capture_output=True, text=True)
    return round(float(p.stdout.strip() or 0), 1)


def take_31(text, voice, out):
    data = _post("%s/models/gemini-3.1-flash-tts-preview:generateContent" % API, {
        "contents": [{"role": "user", "parts": [{"text": SAUDI + text}]}],
        "generationConfig": {"responseModalities": ["AUDIO"],
                             "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}}}})
    inline = data["candidates"][0]["content"]["parts"][0]["inlineData"]
    rate = 24000
    for tok in (inline.get("mimeType") or "").split(";"):
        if tok.strip().startswith("rate="):
            rate = int(tok.strip()[5:])
    return to_mp3(base64.b64decode(inline["data"]), rate, out)


def take_38(model, text, voice, style, out):
    content = {"type": "text", "text": text}
    if style:
        content["annotations"] = [{"type": "speech_metadata", "style": style}]
    data = _post("%s/interactions" % API, {
        "model": model,
        "input": [{"type": "user_input", "content": [content]}],
        "response_format": {"type": "audio", "mime_type": "audio/l16", "sample_rate": 24000},
        "generation_config": {"speech_config": [{"voice": voice}]}})
    a = find_audio(data)
    if not a:
        raise RuntimeError("no audio in reply: %s" % json.dumps(data, ensure_ascii=False)[:240])
    return to_mp3(base64.b64decode(a["data"]), 24000, out)


def library_voices():
    """Arabic voices in the Extended Voice Library, Gulf/Saudi first. Returns (list, note)."""
    seen, out = set(), []
    queries = [{"language_code": c} for c in ("ar-SA", "ar-AE", "ar-KW", "ar-QA", "ar-BH", "ar-OM", "ar-XA", "ar")] + \
              [{"search": s} for s in ("Saudi", "Gulf", "Khaleeji", "Arabic")]
    for q in queries:
        q = dict(q, page_size=200)
        url = "%s/voices?%s" % (API, urllib.parse.urlencode(q))
        req = urllib.request.Request(url, headers={"x-goog-api-key": KEY})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                data = json.load(r)
        except urllib.error.HTTPError as e:
            log("voices %s: HTTP %d %s" % (q, e.code, e.read().decode("utf-8", "replace")[:160]))
            continue
        except Exception as e:  # noqa: BLE001
            log("voices %s: %s" % (q, e))
            continue
        for v in data.get("voices") or []:
            vid = v.get("id") or v.get("name")
            if not vid or vid in seen:
                continue
            seen.add(vid)
            out.append({k: v.get(k) for k in ("id", "name", "display_name", "language_code", "region_code", "accent",
                                              "gender", "pitch", "persona", "description", "type")})
    def rank(v):
        blob = json.dumps(v, ensure_ascii=False).lower()
        lang = (v.get("language_code") or "").lower()
        if "saudi" in blob or "najd" in blob or lang == "ar-sa":
            return 0
        if any(w in blob for w in ("gulf", "khaleej", "emirati", "kuwait", "qatar", "bahrain")) or lang in ("ar-ae", "ar-kw", "ar-qa", "ar-bh"):
            return 1
        return 2 if lang.startswith("ar") or "arabic" in blob else 3
    out = [v for v in out if rank(v) < 3]
    out.sort(key=rank)
    return out


def pick(pillar):
    rows = sb("GET", "slots?select=slot_id,narration&status=in.(Scheduled,Approved)&pillar=eq.%s"
                     "&narration=not.is.null&order=slot_id.desc&limit=1" % pillar) or []
    return rows[0] if rows and S(rows[0].get("narration")) else None


def upload(path, name):
    key = os.environ.get("SUPABASE_SERVICE_KEY", "")
    with open(path, "rb") as fh:
        req = urllib.request.Request("%s/storage/v1/object/voice-test/%s/%s" % (SUPABASE_URL, REL, name),
                                     data=fh.read(), method="POST",
                                     headers={"Authorization": "Bearer " + key, "apikey": key,
                                              "Content-Type": "audio/mpeg", "x-upsert": "true"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.status


def main():
    base = "%s/storage/v1/object/public/voice-test/%s/" % (SUPABASE_URL, REL)
    lib = library_voices()
    log("library: %d Arabic voices; top: %s" % (len(lib), json.dumps(lib[:8], ensure_ascii=False)[:900]))
    rows, lines, made, flagged = [], [], 0, 0
    for pillar, voice in VOICES.items():
        s = pick(pillar)
        if not s:
            log("%s: no ready narration" % pillar)
            continue
        text = S(s["narration"])
        words = len(text.split())
        libv = next((v for v in lib if (v.get("gender") or "").lower() == LIB_GENDER[pillar]), None)
        plan = [("now", lambda f: take_31(text, voice, f)),
                ("lite", lambda f: take_38("gemini-3.8-flash-lite-tts", text, voice, STYLE, f)),
                ("flash", lambda f: take_38("gemini-3.8-flash-tts", text, voice, STYLE, f))]
        if libv:
            plan.append(("lib", lambda f, vid=(libv.get("id") or libv.get("name")): take_38("gemini-3.8-flash-lite-tts", text, vid, STYLE, f)))
        item = {"pillar": pillar, "voice": voice, "slot": s["slot_id"], "words": words, "narration": text[:300],
                "library_voice": libv, "takes": {}}
        ref = None
        for tag, fn in plan:
            f = "%s-%s.mp3" % (pillar, tag)
            try:
                secs = fn(f)
                st = upload(f, f)
                ratio = round(secs / ref, 2) if ref else 1.0
                if tag == "now":
                    ref = secs or None
                flag = ratio > FLAG_RATIO
                flagged += int(flag)
                item["takes"][tag] = {"url": base + f, "secs": secs, "wps": round(words / secs, 2) if secs else None,
                                      "vs_now": ratio, "suspect_extra_text": flag}
                made += 1
                log("  %s %s: %.1f s, %.2f w/s, x%.2f vs now%s (upload %d)" % (pillar, tag, secs, words / max(secs, 0.1),
                                                                             ratio, "  <-- SUSPECT" if flag else "", st))
            except Exception as e:  # noqa: BLE001 - one refused take must not stop the others
                log("  %s %s: %s" % (pillar, tag, str(e)[:240]))
                item["takes"][tag] = {"error": str(e)[:240]}
            time.sleep(2)
        rows.append(item)
        lines.append("%s (%d كلمة):\n%s" % (NAMES[pillar], words, "\n".join(
            "  %s: %s" % (LABEL[t], ("%s (%.1f ث%s)" % (v["url"], v["secs"], " ⚠️ أطول من اللازم" if v.get("suspect_extra_text") else ""))
                          if v.get("url") else "ما اشتغل — " + v["error"][:80])
            for t, v in item["takes"].items())))
    verdict = "TTS38B-READY" if made else "TTS38B-FAIL"
    put_state("t2-tts38b", verdict, {"release": REL, "style": STYLE, "samples": rows, "flagged": flagged,
              "library_arabic_voices": lib[:40],
              "rule": "اختبار سماع ثاني: النص حرفي، والإلقاء في speech_metadata.style بدل ما يكون مكتوب قبل النص",
              "runner": "github-actions tts38b_test.py (round 78)"}, needs_action="no", writer="gh:tts38b")
    if made:
        try:
            sb("POST", "alerts", body=[{"kind": "test", "title": "🎧 عينات الصوت الجديد (مصححة)",
                                        "body": "نفس النص، والأمر ما عاد يُقرأ بصوت عالي:\n\n" + "\n\n".join(lines)}],
               prefer="return=minimal")
        except Exception as e:  # noqa: BLE001
            log("push skipped: %s" % e)
    log("%s: %d takes, %d flagged · %s" % (verdict, made, flagged, json.dumps(rows, ensure_ascii=False)[:1200]))
    if not made:
        raise SystemExit("no take made")


if __name__ == "__main__":
    main()
