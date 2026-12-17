# -*- coding: utf-8 -*-
"""Tokyo 503 — stage 5: the analysers on Actions (ports of four n8n workflows).

JOB=insights : «Weekly Performance Insights» (qFzyaKNcAOJW8s4U) → t2-analyst (Gemini only when the sample reaches 30).
JOB=captionab: «محلّل تجربة أسلوب التعليق» (ZCiIoHSdRgvGRXm6) → t2-captionab, and caption-experiment=ON once fill has 10.
JOB=weekly   : insights + captionab (Monday; a same-day repeat steps aside unless FORCE=1).
JOB=pace     : «سرعة النطق المقاسة لكل صوت» (6pJPSCd9WfBG7eml) → voice-pace.
JOB=brief    : «موجز الأداء وفحص الانحراف» (72SmZbeuBCMmaa75) → t2-insight + t2-drift (from t2-analyst and slots-snapshot).
Slots from Supabase; voice / duration_sec (n8n-only) from the sync's slots-extra.json; ops_state through the bridge
(agents/state.py) — keys are written to from-gh/<key>.json and the sync pulls them into n8n. DRY_RUN=1 writes nothing.
"""
import datetime as dt, json, math, os, re
from common import get_slots, llm, S, log, DRY_RUN
from claude_llm import claude_model   # round 48 #3
from state import read_state, put_state, _get
import pillars
import fbblind   # round 87 #2: Facebook reels nobody could see count as not measured

RIYADH = dt.timezone(dt.timedelta(hours=3))
FORCE = os.environ.get("FORCE", "0") == "1"
PILLARS = ("Gaming", "Anime", "Gardening")
jround = lambda x, q=1: math.floor(x * q + 0.5) / q     # Math.round(x*q)/q


def num(v):
    if v is None or S(v) == "": return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def jnum(v):
    if isinstance(v, float) and v == int(v): return int(v)
    return v


legacy = lambda i: bool(re.match(r"^ar-", i, re.I)) or "-AR-" in i


def load():
    extra = (_get("slots-extra.gh.json") or {}).get("slots") or {}   # round 31 #8: Supabase copy only (agents/slots_extra.py) - n8n is gone
    rows = fbblind.clean(get_slots())   # round 87 #2
    for r in rows:
        x = extra.get(S(r["slot_id"])) or {}
        r["voice"], r["duration_sec"] = x.get("voice"), x.get("duration_sec")
    ops, age = read_state()
    log("loaded %d slots (%d with n8n extras), %d ops_state keys (mirror age %s h)"
        % (len(rows), len(extra), len(ops), "?" if age is None else "%.1f" % age))
    return rows, ops


def payload_of(ops, key):
    try:
        return json.loads((ops.get(key) or {}).get("payload") or "{}") or {}
    except (TypeError, ValueError):
        return {}


# ---------------- caption / visuals / voice A/B ----------------
def run_captionab(rows, ops):
    BASELINE_N = 10
    t = lambda r, k: S(r.get(k))
    try:   # round 32 #5: the switch the render actually reads (config/experiments.json), not n8n's frozen ops copy
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "config", "experiments.json"), encoding="utf-8") as fh:
            sw = S(json.load(fh).get("caption_experiment") or "OFF").upper()
    except (OSError, ValueError):
        sw = "OFF"
    rows = [r for r in rows if not legacy(t(r, "slot_id"))]
    published = [r for r in rows if t(r, "published_url")]
    with_metric = [r for r in published if (num(r.get("tiktok_hold3")) or 0) > 0]
    with_yt = [r for r in published if (num(r.get("yt_avg_view_pct")) or 0) > 0]
    measured = [r for r in with_metric if t(r, "caption_mode").startswith("karaoke-")]

    def mean(lst, f):
        xs = [num(r.get(f)) for r in lst if num(r.get(f)) is not None]
        return jnum(jround(sum(xs) / len(xs), 1000)) if xs else None

    def stats(lst):
        if not lst: return {"n": 0}
        return {"n": len(lst), "hold3": mean(lst, "tiktok_hold3"), "avg_watch": mean(lst, "tiktok_avg_watch"),
                "tiktok_views": mean(lst, "tiktok_views"), "yt_views": mean(lst, "views")}

    def yt_stats(lst):
        if not lst: return {"n": 0}
        return {"n": len(lst), "yt_view_pct": mean(lst, "yt_avg_view_pct"), "yt_view_sec": mean(lst, "yt_avg_view_sec"), "yt_views": mean(lst, "views")}
    fill = stats([r for r in measured if t(r, "caption_mode") == "karaoke-fill"])
    current = stats([r for r in measured if t(r, "caption_mode") == "karaoke-current"])
    rendered_current = sum(1 for r in rows if t(r, "caption_mode") == "karaoke-current")
    rendered_fill = sum(1 for r in rows if t(r, "caption_mode") == "karaoke-fill")
    is_ai = lambda r: t(r, "visuals_mode") == "ai"
    visuals_ai, visuals_stock = stats([r for r in with_metric if is_ai(r)]), stats([r for r in with_metric if not is_ai(r)])
    by_pillar = {p: stats([r for r in with_metric if t(r, "pillar") == p]) for p in PILLARS}
    legacy_caps = stats([r for r in with_metric if not t(r, "caption_mode").startswith("karaoke-")])
    yt = {"caption": {"fill": yt_stats([r for r in with_yt if t(r, "caption_mode") == "karaoke-fill"]),
                      "current": yt_stats([r for r in with_yt if t(r, "caption_mode") == "karaoke-current"]),
                      "legacy": yt_stats([r for r in with_yt if not t(r, "caption_mode").startswith("karaoke-")])},
          "visuals": {"ai": yt_stats([r for r in with_yt if is_ai(r)]), "stock_or_legacy": yt_stats([r for r in with_yt if not is_ai(r)])},
          "by_pillar": {p: yt_stats([r for r in with_yt if t(r, "pillar") == p]) for p in PILLARS}}
    a, s = yt["visuals"]["ai"].get("yt_view_pct"), yt["visuals"]["stock_or_legacy"].get("yt_view_pct")
    yt["visuals"]["view_pct_delta_ai_minus_stock"] = jnum(jround(a - s, 100)) if a is not None and s is not None else None
    yt["visuals"]["readable"] = yt["visuals"]["ai"]["n"] >= 5 and yt["visuals"]["stock_or_legacy"]["n"] >= 5
    verdict, flip_to, decision, note = "AB-BASELINE-OK", "", "", ""
    if sw != "ON":
        if fill["n"] >= BASELINE_N:
            flip_to, verdict, note = "ON", "AB-ARMED-OK", "قاعدة fill اكتملت (%d) — المفتاح يُقلب ON الآن." % fill["n"]
        else:
            note = "ما زلنا نجمع قاعدة fill: %d/%d." % (fill["n"], BASELINE_N)
    elif current["n"] < BASELINE_N:
        verdict = "AB-RUNNING-OK"
        note = "التجربة جارية: current %d/%d (مرندر %d)، fill %d." % (current["n"], BASELINE_N, rendered_current, fill["n"])
    else:
        verdict = "AB-RESULT-OK"
        d = jnum(jround(current["hold3"] - fill["hold3"], 1000)) if current.get("hold3") is not None and fill.get("hold3") is not None else None
        rel = abs(d / fill["hold3"]) if d is not None and fill.get("hold3") else 0
        decision = "undecided" if d is None else ("tie" if rel < 0.05 else ("current" if d > 0 else "fill"))
        note = "الفرق في hold3 (current − fill) = %s%s. القرار يدوي." % ("null" if d is None else d,
               " — تعادل" if decision == "tie" else (" — current أفضل" if decision == "current" else " — fill أفضل"))
    VOICE_START = "2026-09-23"
    in_win = lambda r: t(r, "render_submitted_at") >= VOICE_START and t(r, "voice") != ""
    edge = lambda r: t(r, "voice").startswith("edge-")
    vt, vy = [r for r in with_metric if in_win(r)], [r for r in with_yt if in_win(r)]
    arm_set = lambda lst: {"edge": stats([r for r in lst if edge(r)]), "gemini": stats([r for r in lst if not edge(r)])}
    voice_ab = {"start": VOICE_START,
                "rendered": {"edge": sum(1 for r in rows if in_win(r) and edge(r)), "gemini": sum(1 for r in rows if in_win(r) and not edge(r))},
                "tiktok": arm_set(vt), "youtube": {"edge": yt_stats([r for r in vy if edge(r)]), "gemini": yt_stats([r for r in vy if not edge(r)])},
                "by_pillar": {}}
    for p in PILLARS:
        sp = arm_set([r for r in vt if t(r, "pillar") == p])
        e, g = sp["edge"].get("hold3"), sp["gemini"].get("hold3")
        sp["hold3_delta"] = jnum(jround(e - g, 1000)) if e is not None and g is not None else None
        sp["readable"] = sp["edge"]["n"] >= 5 and sp["gemini"]["n"] >= 5
        sp["edge_voice"] = "ZariyahNeural" if p == "Gardening" else "HamedNeural"
        voice_ab["by_pillar"][p] = sp
    e, g = voice_ab["tiktok"]["edge"].get("hold3"), voice_ab["tiktok"]["gemini"].get("hold3")
    voice_ab["hold3_delta_edge_minus_gemini"] = jnum(jround(e - g, 1000)) if e is not None and g is not None else None
    e, g = voice_ab["youtube"]["edge"].get("yt_view_pct"), voice_ab["youtube"]["gemini"].get("yt_view_pct")
    voice_ab["yt_pct_delta_edge_minus_gemini"] = jnum(jround(e - g, 100)) if e is not None and g is not None else None
    voice_ab["readable"] = voice_ab["tiktok"]["edge"]["n"] >= 10 and voice_ab["tiktok"]["gemini"]["n"] >= 10
    voice_ab["note"] = ("مقروءة: فرق hold3 (Edge−Gemini) = %s — راجع by_pillar قبل القرار، ثم ثبّت الفائز لكل ركيزة." % voice_ab["hold3_delta_edge_minus_gemini"]
                        if voice_ab["readable"] else "نجمع: Edge %d/10، Gemini %d/10." % (voice_ab["tiktok"]["edge"]["n"], voice_ab["tiktok"]["gemini"]["n"]))
    voice_ab["caveat"] = "الذراع = الصوت الفعلي المسجّل من الرندر"
    a, s = visuals_ai.get("hold3"), visuals_stock.get("hold3")
    visuals = {"ai": visuals_ai, "stock_or_legacy": visuals_stock,
               "hold3_delta_ai_minus_stock": jnum(jround(a - s, 1000)) if a is not None and s is not None else None,
               "readable": visuals_ai["n"] >= 5 and visuals_stock["n"] >= 5}
    fb = [r for r in rows if (num(r.get("fb_views")) or 0) > 0]
    fbm = lambda lst: jnum(jround(sum(num(r["fb_views"]) for r in lst) / len(lst))) if lst else None
    facebook = {"n": len(fb), "views_mean": fbm(fb),
                "by_pillar": {p: {"n": sum(1 for r in fb if t(r, "pillar") == p), "views_mean": fbm([r for r in fb if t(r, "pillar") == p])} for p in PILLARS},
                "visuals": {"ai": {"n": sum(1 for r in fb if is_ai(r)), "views_mean": fbm([r for r in fb if is_ai(r)])},
                            "stock_or_legacy": {"n": sum(1 for r in fb if not is_ai(r)), "views_mean": fbm([r for r in fb if not is_ai(r)])}},
                "note": "فيسبوك مؤشر وصول فقط — بلا احتفاظ"}
    log("captionab: %s — %s (fill %d, current %d, measured %d; voice Edge %d / Gemini %d)"
        % (verdict, note, fill["n"], current["n"], len(measured), voice_ab["tiktok"]["edge"]["n"], voice_ab["tiktok"]["gemini"]["n"]))
    if flip_to == "ON":
        put_state("caption-experiment", "ON", {"note": "قُلب إلى ON آلياً من محلّل تجربة التعليق (GitHub) بعد اكتمال قاعدة fill (%d منشوراً). المولّد يرسل caption_style بالتناوب fill/current عبر الحمولة. لإيقاف التجربة: verdict=OFF." % fill["n"],
                  "set_by": "gh:caption-ab", "armed_at": dt.datetime.now(dt.timezone.utc).isoformat()}, writer="gh:caption-ab")
    put_state("t2-captionab", verdict, {"switch": "ON" if flip_to == "ON" else sw, "fill": fill, "current": current,
              "rendered": {"fill": rendered_fill, "current": rendered_current}, "decision": decision, "note": note, "measured": len(measured),
              "visuals": visuals, "by_pillar": by_pillar, "legacy_captions": legacy_caps, "youtube": yt, "voice_ab": voice_ab,
              "facebook": facebook}, writer="gh:caption-ab")


# ---------------- voice pace ----------------
def run_pace(rows, ops):
    ok = [r for r in rows if (num(r.get("duration_sec")) or 0) > 5 and len(S(r.get("narration"))) > 20 and S(r.get("voice"))]
    by = {}
    for r in ok:
        secs = num(r["duration_sec"]) - 1.5
        if secs <= 0: continue
        by.setdefault(S(r["voice"]), []).append(len(S(r["narration"]).split()) / secs)
    pace = {}
    for v, a in by.items():
        a.sort(); med = a[len(a) // 2]
        pace[v] = {"wps": jnum(jround(med, 100)), "n": len(a), "target_words_22s": int(jround(med * 20.5))}
    verdict = "PACE-OK" if ok else "PACE-NODATA-OK"
    log("pace: %s — %d samples, %s" % (verdict, len(ok), json.dumps(pace, ensure_ascii=False)))
    put_state("voice-pace", verdict, {"target_sec": 22, "samples": len(ok), "pace": pace,
              "note": "target_words_22s = الكلمات التي تعطي 22 ثانية بهذا الصوت (بعد خصم التلاشي). الدور 36 #5: الهدف 22 ثانية، وسقف كاتب المنطوق 52 كلمة"
              if ok else "لا مدد مسجّلة بعد — تبدأ من رندر 2026-09-24 14:15"}, writer="gh:pace")


# ---------------- weekly performance insights ----------------
INSIGHTS_PROMPT = """أنت محلّل أداء محتوى لقناة خليجية (Gaming/Anime/Gardening). حلّل هذه الفيديوهات المنشورة: أي ركيزة/صيغة/نوع خطّاف يحقق أعلى مشاهدات واحتفاظ؟ أعطِ 3 توصيات عملية موجزة بالعربي لتحسين المحتوى القادم.

تيك توك هي المنصة الأساسية للقناة، فإذا وجدت مشاهدات تيك توك فهي الإشارة الأولى ويوتيوب ثانوي، وسمّ المنصة صراحةً عند كل رقم تذكره. شرطة (-) تعني أن المقياس لم يُسحب بعد، لا أنه صفر — لا تدخلها في متوسط ولا تبنِ عليها حكماً.

اعتمد فقط على البيانات المرفقة، ولا تفترض أي شيء غير موجود فيها.

البيانات:
%s"""


def run_insights(rows, ops):
    MIN_SAMPLE = 30
    reachable = len(rows) > 0
    recs = [r for r in rows if S(r.get("status")) == "Published" and ((num(r.get("views")) or 0) > 0 or (num(r.get("tiktok_views")) or 0) > 0)]
    f = lambda v: "-" if v is None else str(jnum(v))
    lines = "\n".join("الركيزة %s | الصيغة %s | مشاهدات يوتيوب %s | مشاهدات تيك توك %s | احتفاظ ثانية 3 %s | متوسط المشاهدة %s | الخطّاف: %s" % (
        S(r.get("pillar")) or "-", S(r.get("format")) or "-", f(r.get("views")), f(r.get("tiktok_views")), f(r.get("tiktok_hold3")),
        f(r.get("tiktok_avg_watch")), re.sub(r"\s+", " ", S(r.get("hook")))[:120] or "-") for r in recs)
    enough = len(recs) >= MIN_SAMPLE and len(lines) > 120
    verdict, insight = "ANALYST-OK", ""
    if not reachable:
        verdict = "ANALYST-UNREACHABLE"
    elif not enough:   # small sample: no Gemini call at all (n8n called it and threw the answer away)
        verdict = "ANALYST-IDLE"
        insight = "العيّنة %d من %d اللازمة. لا توصيات قبل الوصول للعتبة — فيديو واحد ناجح في عيّنة صغيرة ضجيج لا نمط. الاستراتيجية باقية على %s." % (len(recs), MIN_SAMPLE, pillars.LABEL)
    else:
        try:
            insight, _ = llm(INSIGHTS_PROMPT % lines, temperature=1.0, max_tokens=4096, claude=claude_model("analyst"))   # round 48 #3: Opus 5.5, Gemini fallback
        except RuntimeError as e:
            log("  gemini failed: %s" % e); insight = ""
        if len(insight.strip()) <= 40: verdict = "ANALYST-DEGRADED"
    log("insights: %s — sample %d, block %d chars\n%s" % (verdict, len(recs), len(lines), insight))
    put_state("t2-analyst", verdict, {"sample": len(recs), "min_sample": MIN_SAMPLE, "store": "supabase:slots", "block_length": len(lines),
              "output_length": len(insight), "insight": insight[:900], "runner": "github-actions analyzers.py (stage 5)",
              "note": "ANALYST-IDLE = العيّنة دون 30 فلا توصيات، وهذا ليس عطلاً."}, writer="gh:analyst")
    ops["t2-analyst"] = {"verdict": verdict, "payload": json.dumps({"insight": insight[:900]}, ensure_ascii=False)}


# ---------------- performance brief + SMC drift ----------------
def run_brief(rows, ops):
    row = ops.get("t2-analyst")
    text = S(payload_of(ops, "t2-analyst").get("insight"))
    insight_verdict = "INSIGHT-UNREACHABLE" if not row else ("INSIGHT-OK" if len(text) > 40 else "INSIGHT-SILENT")
    snap = payload_of(ops, "slots-snapshot")
    reach = isinstance(snap.get("slots"), list)
    all_ = snap.get("slots") if reach else []
    age = None
    try:
        taken = dt.datetime.strptime(S(snap.get("taken_at"))[:16].replace("T", " "), "%Y-%m-%d %H:%M").replace(tzinfo=RIYADH)
        age = (dt.datetime.now(RIYADH) - taken).total_seconds() / 3600
    except ValueError:
        age = None
    drifted = [x for x in all_ if S(x.get("dr")) == "DRIFT"]
    drift_verdict = "DRIFT-UNREACHABLE" if not reach else ("DRIFT-SNAPSHOT-STALE" if age is None or age > 30 else ("DRIFT-FOUND" if drifted else "DRIFT-CLEAR"))
    log("brief: %s (%d chars) · %s (%d drifted of %d, snapshot %s h old)"
        % (insight_verdict, len(text), drift_verdict, len(drifted), len(all_), "?" if age is None else "%.1f" % age))
    put_state("t2-insight", insight_verdict, {"length": len(text), "source": "t2-analyst — المحلّل الأسبوعي، يُحدّث أسبوعياً فيتكرر النص حتى التحديث القادم",
              "analyst_verdict": S((row or {}).get("verdict")), "insight": text[:900]}, writer="gh:brief")
    put_state("t2-drift", drift_verdict, {"count": len(drifted), "scanned": len(all_), "snapshot_age_hours": None if age is None else jround(age, 10),
              "source": "slots-snapshot", "note": "انتقال حالة تجاوز عقد SMC أو سلوت شبح أنشأته أداة كتابة",
              "slots": [S(x.get("s")) for x in drifted if S(x.get("s"))][:25]}, writer="gh:brief")


if __name__ == "__main__":
    job = S(os.environ.get("JOB")) or "all"
    log("analyzers job=%s dry_run=%s force=%s" % (job, DRY_RUN, FORCE))
    rows, ops = load()
    if job == "weekly":
        at = S((ops.get("t2-analyst") or {}).get("checked_at"))
        if at[:10] == dt.datetime.now(RIYADH).strftime("%Y-%m-%d") and not FORCE and not DRY_RUN:
            log("t2-analyst already written today — this run steps aside."); raise SystemExit(0)
        jobs = ["insights", "captionab"]
    elif job == "all":
        jobs = ["insights", "captionab", "pace", "brief"]
    else:
        jobs = [job]
    for j in jobs:
        {"insights": run_insights, "captionab": run_captionab, "pace": run_pace, "brief": run_brief}[j](rows, ops)
