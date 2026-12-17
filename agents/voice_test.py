# -*- coding: utf-8 -*-
"""Round 72 #1 (2026-10-16): a listening test of an open Arabic voice against the channel's current one - nothing
published, nothing in the pipeline changed.

The channel speaks with Gemini TTS (one prebuilt voice per pillar, render.sh). Of the open dialect voices found on GitHub /
Hugging Face only AudarAI's carry a licence that allows a monetised channel: Audar-TTS-V1-Flash (AudarAI Open License
v1.0, unrestricted commercial use) and Audar-TTS-V1-Turbo (AudarAI Community License v1.0: commercial use allowed for
small creators - under 50 staff, $2M revenue, 100k monthly users). Lahja SA (all rights reserved, MMS base) and NAMAA Saudi
TTS (CC-BY-NC) were left out.

For one ready video per pillar it writes three files: the current voice (the audio of the rendered video itself), Audar
Flash and Audar Turbo reading the same narration with Audar's free synthetic voice demo_male_1 (zero-shot reference, CPU
only via llama.cpp + NeuCodec). The files go to the public Supabase bucket voice-test/<stamp>/ so the owner can play them on his phone;
the links land in ops_state t2-voicetest and in a push notification.
"""
import json, os, re, subprocess, sys, time, urllib.parse, urllib.request
from common import sb, S, log
try:
    from common import SUPABASE_URL
except ImportError:
    SUPABASE_URL = "https://ghornzlhvqnzbijagvwy.supabase.co"

REL = "voice-test-" + time.strftime("%Y%m%d-%H%M", time.gmtime())
REPO = os.environ.get("GITHUB_REPOSITORY", "Tokyo503/tokyo-video-render")
REF_REPO = "audarai/Audar-TTS-V1-Turbo"
REF_WAV = "samples/demo_male_1_ar.wav"
REF_TEXT = "لا يمكنني الانتظار لأخبرك، لقد أنجزنا المشروع أخيراً بعد كلّ هذا التعب، وصدّقني، إنه أجمل شعورٍ على الإطلاق!"
MODELS = [("flash", "audarai/Audar-TTS-V1-Flash"), ("turbo", "audarai/Audar-TTS-V1-Turbo")]
PILLARS = [("Anime", "أنمي"), ("Gaming", "ألعاب"), ("Gardening", "زراعة")]


def run(cmd):
    log("$ " + " ".join(cmd)[:200])
    subprocess.run(cmd, check=True)


def pick_slots():
    """One ready (rendered, not yet published) video per pillar, with its narration."""
    out = []
    for p, _ar in PILLARS:
        rows = sb("GET", "slots?select=slot_id,pillar,narration,video_url&status=eq.Scheduled&pillar=eq.%s"
                         "&video_url=not.is.null&narration=not.is.null&order=slot_id.desc&limit=1" % p) or []
        if rows and S(rows[0].get("narration")) and S(rows[0].get("video_url")).startswith("https://"):
            out.append(rows[0])
    return out


def sentences(text):
    parts = [x.strip() for x in re.split(r"(?<=[\.\!\؟\?])\s+", S(text)) if x.strip()]
    return parts or [S(text)]


def gguf_path(repo):
    from huggingface_hub import hf_hub_download, list_repo_files
    files = [f for f in list_repo_files(repo) if f.endswith(".gguf")]
    pick = next((f for f in files if "Q8_0" in f), None) or next((f for f in files if "Q5_K_M" in f), None) or (files[0] if files else None)
    if not pick:
        raise SystemExit("no GGUF file in %s: %s" % (repo, files[:10]))
    return hf_hub_download(repo, pick), pick


def audar_voices(slots):
    """{(slot_id, tier): mp3 path} - every narration read by both Audar tiers with the same reference voice."""
    import numpy as np, soundfile as sf, torch
    from huggingface_hub import hf_hub_download
    from llama_cpp import Llama
    import neucodec as NC
    ref = hf_hub_download(REF_REPO, REF_WAV)
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", ref, "-ac", "1", "-ar", "16000", "ref16.wav"])
    # neuphonic/neucodec became a gated repo on Hugging Face (401 without an accepted licence and a token), so the
    # codec is tried from Audar's own copy first, then the distilled NeuCodec, then the gated original
    codec, ref_codes, codec_name = None, None, ""
    for name, cls in (("audarai/audar-codec", "NeuCodec"), ("neuphonic/distill-neucodec", "DistillNeuCodec"),
                      ("neuphonic/neucodec", "NeuCodec")):
        try:
            c = getattr(NC, cls).from_pretrained(name).eval()
            ref_codes = c.encode_code("ref16.wav").squeeze().tolist()
            codec, codec_name = c, name
            log("  codec: %s" % name)
            break
        except Exception as e:  # noqa: BLE001
            log("  codec %s failed: %s" % (name, str(e)[:240]))
    if codec is None:   # no Hugging Face token with NeuCodec's licence accepted yet: the Gemini takes still go out
        return {}, {"codec": "unavailable (neuphonic/neucodec is gated: needs HF_TOKEN)"}
    ref_tokens = "".join("<|speech_%d|>" % c for c in ref_codes)
    out, notes = {}, {"codec": codec_name}
    for tier, repo in MODELS:
        try:
            path, fname = gguf_path(repo)
            llm = Llama(model_path=path, n_ctx=8192, n_gpu_layers=0, n_threads=os.cpu_count() or 4, verbose=False)
            end = llm.tokenize(b"<|TARGET_CODES_END|>", add_bos=False, special=True)[0]
            notes[tier] = fname
        except Exception as e:  # noqa: BLE001
            notes[tier] = "load failed: %s" % str(e)[:200]
            log("  %s: %s" % (tier, notes[tier]))
            continue
        for s in slots:
            t0, waves = time.time(), []
            for chunk in sentences(s["narration"]):
                prompt = ("user: Convert the text to speech:"
                          "<|REF_TEXT_START|>%s<|REF_TEXT_END|>"
                          "<|REF_SPEECH_START|>%s<|REF_SPEECH_END|>"
                          "<|TARGET_TEXT_START|>%s<|TARGET_TEXT_END|>"
                          "\nassistant:<|TARGET_CODES_START|>") % (REF_TEXT, ref_tokens, chunk)
                toks = llm.tokenize(prompt.encode("utf-8"), add_bos=False, special=True)
                ids = []
                for tid in llm.generate(toks, temp=0.7, top_k=40, top_p=0.9, repeat_penalty=1.1):
                    if tid == end or len(ids) >= 2048:
                        break
                    ids.append(tid)
                txt = "".join(llm.detokenize([t], special=True).decode("utf-8", "ignore") for t in ids)
                codes = [int(x) for x in re.findall(r"<\|speech_(\d+)\|>", txt)]
                if codes:
                    with torch.no_grad():
                        w = codec.decode_code(torch.tensor(codes)[None, None, :]).cpu().numpy()[0, 0, :]
                    waves.append(w)
                    waves.append(np.zeros(int(24000 * 0.18), dtype=w.dtype))   # a short breath between sentences
            if not waves:
                log("  %s %s: no audio" % (tier, s["slot_id"]))
                continue
            wav = "%s-%s.wav" % (s["pillar"], tier)
            sf.write(wav, np.concatenate(waves), 24000)
            mp3 = "%s-%s.mp3" % (s["pillar"], tier)
            run(["ffmpeg", "-y", "-loglevel", "error", "-i", wav, "-c:a", "libmp3lame", "-b:a", "128k", mp3])
            out[(s["slot_id"], tier)] = mp3
            log("  %s %s: %.0f s of audio in %.0f s" % (tier, s["slot_id"], sum(len(x) for x in waves) / 24000.0, time.time() - t0))
        del llm
    return out, notes


def current_voice(s):
    """The channel's voice as it is: the audio track of the rendered video (a release asset of this private repo, so
    fetched with gh, which carries the job's token)."""
    mp4 = "%s.mp4" % s["pillar"]
    m = re.search(r"/releases/download/([^/]+)/([^/?#]+)", S(s["video_url"]))
    if not m:
        raise RuntimeError("not a release asset: %s" % S(s["video_url"])[:120])
    run(["gh", "release", "download", m.group(1), "--repo", REPO, "--pattern", urllib.parse.unquote(m.group(2)),
         "--output", mp4, "--clobber"])
    mp3 = "%s-current.mp3" % s["pillar"]
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", mp4, "-vn", "-c:a", "libmp3lame", "-b:a", "128k", mp3])
    return mp3


SAUDI = ("اقرأ النص التالي بلهجة سعودية عفوية (نجدية بيضاء) كأنك شاب سعودي يسولف مع ربعه، بحماس وإيقاع سريع "
         "مناسب لفيديو قصير، بدون أي تعليق إضافي:\n")
VOICE_NOW = {"Gaming": "Fenrir", "Anime": "Charon", "Gardening": "Kore"}     # dispatcher.VOICES
VOICE_ALT = {"Gaming": "Puck", "Anime": "Puck", "Gardening": "Aoede"}


def gemini_take(text, voice, out):
    """One Gemini TTS take (the model render.sh uses) -> mp3."""
    import base64
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    body = {"contents": [{"role": "user", "parts": [{"text": SAUDI + text}]}],
            "generationConfig": {"responseModalities": ["AUDIO"],
                                 "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}}}}
    for model in ("gemini-3.1-flash-tts-preview", "gemini-2.5-flash-preview-tts"):
        req = urllib.request.Request("https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent" % model,
                                     data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json", "x-goog-api-key": key})
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                data = json.load(r)
            break
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
    inline = data["candidates"][0]["content"]["parts"][0]["inlineData"]
    rate = 24000
    for tok in (inline.get("mimeType") or "").split(";"):
        if tok.strip().startswith("rate="):
            rate = int(tok.strip()[5:])
    with open("take.pcm", "wb") as fh:
        fh.write(base64.b64decode(inline["data"]))
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "s16le", "-ar", str(rate), "-ac", "1", "-i", "take.pcm",
         "-c:a", "libmp3lame", "-b:a", "128k", out])
    return out


def gemini_voices(slots):
    """Round 72 (option 2): the same Gemini voice asked for a casual Saudi delivery, and a second Gemini voice."""
    out = {}
    for s in slots:
        p = s["pillar"]
        for tier, voice in (("gemini-saudi", VOICE_NOW.get(p, "Charon")), ("gemini-alt", VOICE_ALT.get(p, "Puck"))):
            try:
                out[(s["slot_id"], tier)] = gemini_take(S(s["narration"]), voice, "%s-%s.mp3" % (p, tier))
            except Exception as e:  # noqa: BLE001
                log("  %s %s: %s" % (tier, s["slot_id"], str(e)[:200]))
            time.sleep(2)
    return out


def main():
    from state import put_state
    slots = pick_slots()
    if not slots:
        raise SystemExit("no ready video with a narration")
    log("voice test on %s" % [s["slot_id"] for s in slots])
    files, rows = [], []
    for s in slots:
        try:
            files.append(current_voice(s))
        except Exception as e:  # noqa: BLE001
            log("  current voice of %s: %s" % (s["slot_id"], e))
    files += list(gemini_voices(slots).values())
    audar, notes = audar_voices(slots)
    files += list(audar.values())
    files = [f for f in files if os.path.exists(f)]
    if not files:
        raise SystemExit("no audio made")
    # the repo is private, so the files go to the public Supabase bucket voice-test (playable on his phone)
    key = os.environ.get("SUPABASE_SERVICE_KEY", "")
    for f in files:
        with open(f, "rb") as fh:
            req = urllib.request.Request("%s/storage/v1/object/voice-test/%s/%s" % (SUPABASE_URL, REL, f), data=fh.read(),
                                         method="POST", headers={"Authorization": "Bearer " + key, "apikey": key,
                                                                 "Content-Type": "audio/mpeg", "x-upsert": "true"})
        with urllib.request.urlopen(req, timeout=120) as r:
            log("  uploaded %s (HTTP %d)" % (f, r.status))
    base = "%s/storage/v1/object/public/voice-test/%s/" % (SUPABASE_URL, REL)
    names = dict(PILLARS)
    lines = []
    for s in slots:
        p = s["pillar"]
        item = {"pillar": p, "slot": s["slot_id"], "narration": S(s["narration"])[:300]}
        for tier in ("current", "gemini-saudi", "gemini-alt", "flash", "turbo"):
            f = "%s-%s.mp3" % (p, tier)
            item[tier] = base + f if f in files else ""
        rows.append(item)
        lines.append("%s:\n  الحالي %s\n  Gemini بلهجة سعودية %s\n  Gemini صوت ثاني %s\n  Audar Flash %s\n  Audar Turbo %s" % (
            names.get(p, p), item["current"] or "—", item["gemini-saudi"] or "—", item["gemini-alt"] or "—",
            item["flash"] or "—", item["turbo"] or "—"))
    put_state("t2-voicetest", "VOICETEST-READY", {
        "release": REL, "samples": rows, "models": notes,
        "licenses": {"flash": "AudarAI Open License v1.0 (unrestricted commercial)",
                     "turbo": "AudarAI Community License v1.0 (commercial OK under 50 staff / $2M revenue / 100k MAU)"},
        "rule": "اختبار سماع بس: نفس النص بالصوت الحالي وبصوتين Audar؛ ما يتغير شي بالنشر",
        "runner": "github-actions voice_test.py (round 72 #1)"}, needs_action="no", writer="gh:voicetest")
    try:
        sb("POST", "alerts", body=[{"kind": "test", "title": "🎧 اختبار الأصوات جاهز",
                                    "body": "اسمع نفس الفيديو بأكثر من صوت (اضغط الرابط):\n\n" + "\n\n".join(lines)}],
           prefer="return=minimal")
    except Exception as e:  # noqa: BLE001
        log("push skipped: %s" % e)
    log("done: %s" % json.dumps(rows, ensure_ascii=False)[:800])


if __name__ == "__main__":
    main()
