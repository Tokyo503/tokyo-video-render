# -*- coding: utf-8 -*-
"""Round 99 (2026-11-01) test workers - each runs inside its own virtualenv (see addons-test.yml), stdlib + that one library.

  python addons_workers.py ctc   <audio> <text> <out.json>   ctc-forced-aligner (MMS) word timings of a known text
  python addons_workers.py silma <text> <out.wav>             SILMA TTS v1 (Fusha, Apache-2.0) with its bundled reference voice
  python addons_workers.py habibi <text> <out.wav>            Habibi-TTS Specialized SAU (Saudi dialect, F5-TTS) with its
                                                              bundled Najdi reference voice (round 108)
"""
import json, os, sys, time


CTC_MODEL = "jonatasgrosman/wav2vec2-large-xlsr-53-arabic"   # Apache-2.0, native Arabic vocabulary (the package's
# default MMS aligner is CC-BY-NC 4.0 - not usable on a monetised channel)


def ctc(audio, text, out):
    t0 = time.time()
    try:
        import torch
        from ctc_forced_aligner import (load_audio, load_alignment_model, generate_emissions, preprocess_text,
                                        get_alignments, get_spans, postprocess_results)
    except ImportError:
        return ctc_cli(audio, text, out, t0)
    model, tok = load_alignment_model("cpu", model_path=CTC_MODEL, dtype=torch.float32)
    wave = load_audio(audio, model.dtype, model.device)
    emissions, stride = generate_emissions(model, wave, batch_size=4)
    tokens_starred, text_starred = preprocess_text(text, romanize=False, language="ara")
    segments, scores, blank = get_alignments(emissions, tokens_starred, tok)
    spans = get_spans(tokens_starred, segments, blank)
    words = postprocess_results(text_starred, spans, stride, scores)
    save(words, out, t0)


def save(words, out, t0):
    res = [{"word": w.get("text"), "start": float(w.get("start")), "end": float(w.get("end"))}
           for w in words if w.get("text") and "<star>" not in str(w.get("text"))]
    json.dump(res, open(out, "w", encoding="utf-8"), ensure_ascii=False)
    print("ctc: %d words in %.1fs" % (len(res), time.time() - t0))


def ctc_cli(audio, text, out, t0):
    """The PyPI build without the Python API: run its command line, then read the JSON it writes next to the audio."""
    import glob, subprocess
    txt = os.path.splitext(audio)[0] + ".ctc.txt"
    open(txt, "w", encoding="utf-8").write(text)
    before = set(glob.glob("*.json"))
    subprocess.run([os.path.join(os.path.dirname(sys.executable), "ctc-forced-aligner"), "--audio_path", audio,
                    "--text_path", txt, "--language", "ara", "--alignment_model", CTC_MODEL, "--device", "cpu"],
                   check=True)
    new = sorted(set(glob.glob("*.json")) - before - {out}, key=os.path.getmtime)
    if not new:
        raise SystemExit("ctc cli wrote no json")
    data = json.load(open(new[-1], encoding="utf-8"))
    save(data.get("segments") or [], out, t0)


REF_TEXT = "ويدقق النظر في القرآن الكريم وسائر الكتب السماوية ويتبع مسالك الرسل العظام عليهم الصلاة والسلام."


def silma_ref():
    """silma_tts is a namespace package (no __file__): look for its bundled Arabic reference voice on disk."""
    import glob, site
    import silma_tts
    roots = [p for p in list(getattr(silma_tts, "__path__", [])) if p] + list(site.getsitepackages())
    for r in roots:
        hits = sorted(glob.glob(os.path.join(r, "**", "ref_audio_samples", "*.wav"), recursive=True))
        ar = [h for h in hits if os.path.basename(h).lower().startswith("ar")] or hits
        if ar:
            return ar[0]
    raise SystemExit("no SILMA reference voice found")


def silma(text, out):
    from silma_tts.api import SilmaTTS
    ref = silma_ref()
    t0 = time.time()
    tts = SilmaTTS()
    tts.infer(ref_file=ref, ref_text=REF_TEXT if os.path.basename(ref).startswith("ar.ref") else None, gen_text=text,
              file_wave=out, seed=None, speed=1)
    print("silma: %s in %.1fs (ref %s)" % (out, time.time() - t0, os.path.basename(ref)))


HABIBI_REF_TEXT = "تكفى طمني انا اليوم ماني بنايم ولا هو بداخل عيني النوم الين اتطمن عليه."  # assets/README.md, Najdi.wav


def habibi(text, out):
    """Round 108: Saudi-dialect voice. The SAU checkpoint is CC-BY-NC-SA-4.0 - listening test only, not for monetised posts."""
    import subprocess
    import habibi_tts
    # namespace package (no __file__), like silma_tts: search its __path__ for the bundled reference voice
    roots = [p for p in list(getattr(habibi_tts, "__path__", [])) if p]
    ref = next((os.path.join(r, "assets", "Najdi.wav") for r in roots
                if os.path.exists(os.path.join(r, "assets", "Najdi.wav"))), "")
    if not ref:
        raise SystemExit("no Habibi Najdi reference voice found")
    t0 = time.time()
    outdir, name = os.path.dirname(os.path.abspath(out)), os.path.basename(out)
    subprocess.run([os.path.join(os.path.dirname(sys.executable), "habibi-tts_infer-cli"), "-m", "Specialized", "-d", "SAU",
                    "-r", ref, "-s", HABIBI_REF_TEXT, "-t", text, "--nfe_step", "32", "--remove_silence",
                    "--device", "cpu", "-o", outdir, "-w", name], check=True)
    if not os.path.exists(out):
        raise SystemExit("habibi wrote no audio")
    print("habibi: %s in %.1fs (ref Najdi.wav, model Specialized/SAU)" % (out, time.time() - t0))


def supertonic(text, out, voice="M1"):
    """2026-12-05 (the owner: «كلها»): Supertonic 3 (code MIT, model OpenRAIL-M), on-device ONNX on the CPU, lang ar.
    Model files come from the archived Hugging Face snapshot that the workflow downloads to SUPERTONIC_DIR."""
    from supertonic import TTS
    t0 = time.time()
    tts = TTS(model_dir=os.environ.get("SUPERTONIC_DIR", "/tmp/st-assets"), auto_download=False)
    wav, dur = tts.synthesize(text, voice_style=tts.get_voice_style(voice_name=voice), lang="ar", total_steps=10)
    tts.save_audio(wav, out)
    if not os.path.exists(out):
        raise SystemExit("supertonic wrote no audio")
    import numpy as np
    print("supertonic: %s voice %s, %.1f s of audio in %.1fs" % (out, voice, float(np.asarray(dur).sum()), time.time() - t0))


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "ctc":
        ctc(sys.argv[2], sys.argv[3], sys.argv[4])
    elif cmd == "silma":
        silma(sys.argv[2], sys.argv[3])
    elif cmd == "habibi":
        habibi(sys.argv[2], sys.argv[3])
    elif cmd == "supertonic":
        supertonic(sys.argv[2], sys.argv[3], *(sys.argv[4:5]))
    else:
        raise SystemExit("unknown worker: %s" % cmd)
