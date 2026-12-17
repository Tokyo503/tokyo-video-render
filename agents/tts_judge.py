# -*- coding: utf-8 -*-
"""Round 81 (2026-10-19): pick the Gemini 3.8 TTS model for the render without a human listening test.

Takes round 78's listening-test samples (ops_state t2-tts38b: per pillar, the same narration read by the current
gemini-3.1-flash-tts-preview, gemini-3.8-flash-lite-tts and gemini-3.8-flash-tts) and scores each take two ways:
  1. accuracy - Gemini transcribes the take; word error rate against the narration (normalised Arabic). Catches
     skipped / misread / extra words.
  2. blind ranking - the three takes of a pillar go to Gemini together under shuffled labels (it is never told which
     model made which) and it ranks them for a casual Saudi youth voice: natural Gulf dialect, energy, clarity, no
     robotic artefacts. Repeated twice with a different shuffle to damp position bias.
Writes ops_state t2-ttsjudge; publishes and changes nothing.
"""
import base64, json, os, random, re, time, urllib.error, urllib.request
from common import sb, S, log
from state import put_state

KEY = os.environ.get("GEMINI_API_KEY", "").strip()
MODELS = ["gemini-3-flash-preview", "gemini-3.5-flash"]   # common.GEMINI_MODEL / GEMINI_FALLBACK
TAKES = ("now", "lite", "flash")
DIAC = re.compile("[\u0617-\u061A\u064B-\u0652\u0670\u0640]")


def norm(t):
    t = DIAC.sub("", S(t))
    t = re.sub("[إأآٱ]", "ا", t).replace("ى", "ي").replace("ة", "ه").replace("ؤ", "و").replace("ئ", "ي")
    t = re.sub(r"[^\w\s]", " ", t)
    return t.split()


def wer(ref, hyp):
    r, h = norm(ref), norm(hyp)
    if not r:
        return None
    d = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        prev, d[0] = d[0], i
        for j in range(1, len(h) + 1):
            cur = d[j]
            d[j] = min(d[j] + 1, d[j - 1] + 1, prev + (r[i - 1] != h[j - 1]))
            prev = cur
    return round(d[len(h)] / len(r), 3)


def gemini(parts, want_json=False):
    body = {"contents": [{"role": "user", "parts": parts}], "generationConfig": {"temperature": 0.2}}
    if want_json:
        body["generationConfig"]["responseMimeType"] = "application/json"
    last = ""
    for m in MODELS:
        req = urllib.request.Request("https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent" % m,
                                     data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json", "x-goog-api-key": KEY})
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                d = json.load(r)
            return "".join(p.get("text", "") for p in d["candidates"][0]["content"]["parts"]), m
        except Exception as e:  # noqa: BLE001
            last = "%s: %s" % (m, e)
            log("  gemini %s failed: %s" % (m, e))
    raise RuntimeError(last)


def audio_part(url):
    with urllib.request.urlopen(url, timeout=60) as r:
        return {"inline_data": {"mime_type": "audio/mpeg", "data": base64.b64encode(r.read()).decode("ascii")}}


RANK = """هذي ثلاث تسجيلات لنفس النص العربي بأصوات آلية مختلفة، معلّمة {labels} بالترتيب.
القناة لشباب سعوديين وخليجيين (16-35)، والمطلوب صوت شاب سعودي عفوي يسولف مع ربعه بحماس.
قيّم كل تسجيل من 10 في: dialect (طبيعية اللهجة السعودية/الخليجية، مو فصحى ولا لكنة أجنبية)، energy (الحماس والحيوية)، clarity (وضوح الكلام)، natural (بدون تقطيع أو نبرة آلية أو أخطاء نطق).
ثم رتّبها من الأفضل للأسوأ. أخرج JSON فقط:
{{"scores": {{"{a}": {{"dialect":0,"energy":0,"clarity":0,"natural":0}}, ...}}, "ranking": ["الأفضل","...","الأسوأ"], "why": "سبب قصير"}}"""


def main():
    st = (sb("GET", "ops_state?select=payload&state_key=eq.t2-tts38b") or [{}])[0].get("payload") or {}
    if isinstance(st, str):
        st = json.loads(st)
    out, totals = [], {t: {"wer": [], "score": [], "first": 0, "rank_sum": 0} for t in TAKES}
    for s in st.get("samples") or []:
        pillar, slot = s.get("pillar"), s.get("slot")
        row = (sb("GET", "slots?select=narration&slot_id=eq.%s" % slot) or [{}])[0]
        ref = S(row.get("narration")) or S(s.get("narration"))
        takes = {t: s["takes"][t] for t in TAKES if (s.get("takes") or {}).get(t, {}).get("url")}
        item = {"pillar": pillar, "slot": slot, "words": len(norm(ref)), "takes": {}}
        parts = {}
        for t, v in takes.items():
            parts[t] = audio_part(v["url"])
            try:
                txt, m = gemini([parts[t], {"text": "اكتب الكلام المنطوق في هذا التسجيل حرفياً بالعربي، بدون تشكيل وبدون أي تعليق."}])
                w = wer(ref, txt)
            except Exception as e:  # noqa: BLE001
                txt, w = "", None
                log("  %s %s transcription failed: %s" % (pillar, t, e))
            item["takes"][t] = {"secs": v.get("secs"), "wer": w, "heard": txt[:400]}
            if w is not None:
                totals[t]["wer"].append(w)
            log("  %s %s: %.1f s, WER %s" % (pillar, t, v.get("secs") or 0, w))
            time.sleep(1)
        rounds = []
        for k in range(2):
            order = list(takes)
            random.Random("%s-%d" % (slot, k)).shuffle(order)
            labels = ["A", "B", "C"][:len(order)]
            lab = dict(zip(labels, order))
            try:
                txt, m = gemini([parts[t] for t in order] + [{"text": RANK.format(labels="، ".join(labels), a=labels[0])}], want_json=True)
                d = json.loads(txt[txt.find("{"):txt.rfind("}") + 1])
                ranking = [lab[x] for x in d.get("ranking") or [] if x in lab]
                scores = {lab[x]: v for x, v in (d.get("scores") or {}).items() if x in lab}
                rounds.append({"order": order, "ranking": ranking, "scores": scores, "why": S(d.get("why"))[:300]})
                for pos, t in enumerate(ranking):
                    totals[t]["rank_sum"] += pos + 1
                    if pos == 0:
                        totals[t]["first"] += 1
                for t, v in scores.items():
                    try:
                        totals[t]["score"].append(sum(float(v.get(c) or 0) for c in ("dialect", "energy", "clarity", "natural")) / 4)
                    except Exception:  # noqa: BLE001
                        pass
                log("  %s blind round %d: %s - %s" % (pillar, k + 1, ranking, S(d.get("why"))[:160]))
            except Exception as e:  # noqa: BLE001
                log("  %s blind round %d failed: %s" % (pillar, k + 1, e))
            time.sleep(1)
        item["blind"] = rounds
        out.append(item)
    summary = {t: {"wer_avg": round(sum(v["wer"]) / len(v["wer"]), 3) if v["wer"] else None,
                   "score_avg": round(sum(v["score"]) / len(v["score"]), 2) if v["score"] else None,
                   "ranked_first": v["first"], "rank_sum": v["rank_sum"]} for t, v in totals.items()}
    put_state("t2-ttsjudge", "TTSJUDGE-READY" if out else "TTSJUDGE-FAIL",
              {"summary": summary, "pillars": out,
               "rule": "دقة النطق (نسبة الخطأ في الكلمات مقابل النص) + ترتيب أعمى من Gemini مرتين بترتيب مختلف",
               "runner": "github-actions tts_judge.py (round 81)"}, needs_action="no", writer="gh:ttsjudge")
    log("summary: %s" % json.dumps(summary, ensure_ascii=False))
    if not out:
        raise SystemExit("no samples")


if __name__ == "__main__":
    main()
