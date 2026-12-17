# -*- coding: utf-8 -*-
"""Tokyo 503 — stage 5: the learning loop on Actions (port of n8n FmMuFccfAzVStlGH, learner v8).

Weekly: published slots (legacy ar- batch excluded) → compact dataset with TikTok / YouTube / Facebook metrics,
voice and duration → Gemini brief (same prompt, threshold 30 videos with retention on TikTok or YouTube) →
ops_state `learn-latest` (bridge file from-gh/learn-latest.json; the n8n sync pulls it back so the seeders keep
reading it) + Obsidian 90-Logs/Reports/learning-latest.md and a dated archive + the weekly e-mail (n8n-alert).
voice / duration_sec live only in n8n slots, so they come from the sync's `slots-extra.json` in the ops-state bucket.
DRY_RUN=1 (default) calls Gemini and prints the brief but writes nothing. A scheduled run steps aside when
learn-latest is younger than 20 hours (the second Monday cron is a backup), unless FORCE=1.
"""
import datetime as dt, json, os, re
from common import get_slots, llm, _req, S, log, DRY_RUN
from claude_llm import claude_model   # round 45 #4
from state import read_state, put_state, _get
import pillars
import fbblind   # round 87 #2: Facebook reels nobody could see count as not measured

RIYADH = dt.timezone(dt.timedelta(hours=3))
FORCE = os.environ.get("FORCE", "0") == "1"


def num(v):
    if v is None or S(v) == "": return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def build_dataset():
    extra = (_get("slots-extra.gh.json") or {}).get("slots") or {}   # round 31 #8: Supabase copy only (agents/slots_extra.py) - n8n is gone
    legacy = lambda i: bool(re.match(r"^ar-", i, re.I)) or "-AR-" in i
    rows = [r for r in fbblind.clean(get_slots()) if S(r.get("status")) == "Published" and not legacy(S(r.get("slot_id")))]
    data = []
    for r in rows:
        x = extra.get(S(r["slot_id"])) or {}
        data.append({"slot": S(r["slot_id"]), "pillar": S(r.get("pillar")), "format": S(r.get("format")),
                     "visuals": S(r.get("visuals_mode")) or None, "captions": S(r.get("caption_mode")) or None,
                     "voice": S(x.get("voice")) or None, "duration_sec": num(x.get("duration_sec")),
                     "yt_views": num(r.get("views")), "yt_comments": num(r.get("comments")),
                     "yt_view_pct": num(r.get("yt_avg_view_pct")), "yt_view_sec": num(r.get("yt_avg_view_sec")),
                     "tt_views": num(r.get("tiktok_views")), "tt_avg_watch": num(r.get("tiktok_avg_watch")),
                     "tt_hold3": num(r.get("tiktok_hold3")), "fb_views": num(r.get("fb_views")), "fb_likes": num(r.get("fb_likes")),
                     "ig_views": num(r.get("ig_views")), "ig_likes": num(r.get("ig_likes")),   # round 31 #2
                     "on_tiktok": S(r.get("tiktok_url")) != "", "on_facebook": S(r.get("fb_url")) != "", "on_instagram": S(r.get("ig_url")) != "",
                     "hook": re.sub(r"\s+", " ", S(r.get("hook")))[:120]})
    key = lambda v: -1 if v is None else v
    data.sort(key=lambda d: (key(d["tt_views"]), key(d["yt_views"])), reverse=True)
    pos = lambda v: v is not None and v > 0
    st = {"rows": data, "total": len(data),   # round 95 #2: every published video - with only the top 50 by TikTok views, "what fails" was read off winners
          "nTt": sum(1 for d in data if pos(d["tt_views"])),
          "nYt": sum(1 for d in data if pos(d["yt_views"]) or pos(d["yt_view_pct"])),
          "nYtRet": sum(1 for d in data if pos(d["yt_view_pct"])),
          "nFb": sum(1 for d in data if pos(d["fb_views"])),
          "nIg": sum(1 for d in data if pos(d["ig_views"])),   # round 31 #2
          "nRet": sum(1 for d in data if pos(d["tt_hold3"]) or pos(d["yt_view_pct"])),
          "nDur": sum(1 for d in data if pos(d["duration_sec"])),
          "nEdge": sum(1 for d in data if S(d["voice"]).startswith("edge-")),
          "onTikTok": sum(1 for d in data if d["on_tiktok"]), "onFacebook": sum(1 for d in data if d["on_facebook"]),
          "onInstagram": sum(1 for d in data if d["on_instagram"]),
          "extra_slots": len(extra)}
    return st


def jnum(v):
    """Numbers as JavaScript's JSON.stringify writes them (12 not 12.0), so the prompt matches n8n's."""
    return int(v) if isinstance(v, float) and v == int(v) else v


PROMPT = """أنت محلّل أداء لقناة شورتس عربية موجّهة لجمهور خليجي 16-35. الركائز: {split_pct}.

تحت هذا السطر JSON للفيديوهات المنشورة، مرتّبة تنازلياً حسب مشاهدات تيك توك. الحقول:
slot · pillar · format · hook (مقتطع)
visuals = نوع المرئيات (ai مولّدة، stock لقطات، null قديم) · captions = أسلوب التعليق (karaoke-* متزامن، null قديم)
voice = الصوت الفعلي (edge-ar-SA-HamedNeural أو edge-ar-SA-ZariyahNeural أصوات سعودية من Edge، Fenrir/Charon/Kore أصوات Gemini، null قديم) · duration_sec = مدة الفيديو بالثواني (الهدف 18، null قديم)
tt_views · tt_avg_watch (ثوانٍ) · tt_hold3 (0-1 احتفاظ عند الثانية 3)
yt_views · yt_comments · yt_view_pct (بالمئة، قد تتجاوز 100) · yt_view_sec
fb_views · fb_likes (فيسبوك بلا احتفاظ) · ig_views · ig_likes (انستقرام ريلز، بلا احتفاظ) · on_tiktok / on_facebook / on_instagram
null = لم يُسحب — ليس صفراً، لا تدخله في متوسط.

قاعدة حاسمة: تيك توك ويوتيوب مصدرا احتفاظ معتمدان بالتساوي. فيسبوك وصول فقط. سمّ المنصة عند كل رقم، ولا تعمّم رقم منصة على أخرى.

العيّنة: {nRet} فيديو باحتفاظ (تيك توك {nTt}، يوتيوب {nYtRet})، {nFb} بمشاهدات فيسبوك، {nIg} بمشاهدات انستقرام، {nDur} بمدة مسجّلة، {nEdge} بصوت Edge، من {total} منشور.
اختر مخرجاً واحداً بالعربية الخليجية، بلا مقدمات، حسب nRet:

(أ) لا صفوف: سطر واحد: ما فيه منشور بعد - أبقِ {split}.
(ب) صفوف وnRet صفر: سطران: محجوب: {{عدد}} منشور بلا قياس / السبب المرجّح: لم تُسحب. أبقِ {split}.
(ج) nRet بين 1 و 29: لا أنماط. سطران: العيّنة تنمو: {{nRet}} باحتفاظ (تيك توك {{nTt}} · يوتيوب {{nYtRet}}) من 30. / أعلى ثلاثة: {{معرّف}} ({{رقم}} ومنصته) - رصد لا توصية. أبقِ {split}.
(د) nRet ≥ 30: موجز بأقل من 1000 حرف:
يفلح: ثلاث نقاط (زاوية، صيغة خطّاف، ركيزة، مرئيات، صوت) برقم ومنصة.
ما يفلح: ثلاث نقاط.
الاحتفاظ: سطران — تيك توك (tt_hold3، tt_avg_watch) ويوتيوب (yt_view_pct).
الصوت: سطر واحد — هل أصوات Edge (edge-*) تختلف في الاحتفاظ عن أصوات Gemini؟ قارن داخل الركيزة نفسها، وقل «لا تكفي العيّنة» إن كان أحد الطرفين أقل من 5.
المدة: سطر واحد — هل الفيديوهات الأقصر (duration_sec) تحتفظ أفضل؟ اذكر المدى الأفضل بالثواني، وقل «لا تكفي العيّنة» إن كان ذوو المدة المسجّلة أقل من 10.
الوصول: سطر واحد عن أي المنصات تجيب مشاهدات ولأي ركيزة.
الخلطة: سطر واحد يقترح نسب الركائز مقابل {split} بسبب من الأرقام.

وفي كل المخارج من (ب) إلى (د)، سطر أخير للتغطية:
التغطية: {onTikTok} في تيك توك، {onFacebook} في فيسبوك (منها {nFb} مقاسة)، {onInstagram} في انستقرام (منها {nIg} مقاسة)، {nYtRet} باحتفاظ يوتيوب، من {total} منشور.

قواعد صارمة: لا تخترع رقماً. لا تقتبس الخطّاف حرفياً. لا تستنتج نمطاً من عيّنة أقل من 30.

البيانات (كل الفيديوهات المنشورة، والحقل الغائب يعني ما انقاس أو ما ينطبق):
{rows}"""


def alert(title, body):
    tok = os.environ.get("GH_TOKEN", "")
    if not tok:
        log("  (no GH_TOKEN — e-mail skipped)"); return
    code, txt = _req("https://api.github.com/repos/Tokyo503/tokyo-video-render/dispatches", "POST",
                     {"Authorization": "Bearer " + tok, "Accept": "application/vnd.github+json", "Content-Type": "application/json"},
                     {"event_type": "n8n-alert", "client_payload": {"title": title, "body": body[:3000]}})
    log("  e-mail dispatch -> HTTP %d" % code)


if __name__ == "__main__":
    log("learner dry_run=%s force=%s" % (DRY_RUN, FORCE))
    keys, age = read_state()
    last = S((keys.get("learn-latest") or {}).get("checked_at"))
    log("learn-latest last written %s (mirror age %s h)" % (last or "never", "?" if age is None else "%.1f" % age))
    if last and not FORCE and not DRY_RUN:
        t = dt.datetime.strptime(last, "%Y-%m-%d %H:%M").replace(tzinfo=RIYADH)
        if dt.datetime.now(RIYADH) - t < dt.timedelta(hours=20):
            log("learn-latest is younger than 20 hours — this run steps aside (backup cron or repeat)."); raise SystemExit(0)
    st = build_dataset()
    log("dataset: total=%(total)d nRet=%(nRet)d nTt=%(nTt)d nYt=%(nYt)d nYtRet=%(nYtRet)d nFb=%(nFb)d nDur=%(nDur)d nEdge=%(nEdge)d "
        "onTikTok=%(onTikTok)d onFacebook=%(onFacebook)d (voice/duration from %(extra_slots)d n8n slots)" % st)
    rows = [{k: jnum(v) for k, v in r.items() if v is not None and v != ""} for r in st["rows"]]   # round 95 #2: empty fields left out
    prompt = PROMPT.format(split=pillars.LABEL, split_pct=pillars.PCT, rows=json.dumps(rows, ensure_ascii=False, separators=(",", ":")),
                           **{k: st[k] for k in ("nRet", "nTt", "nYtRet", "nFb", "nDur", "nEdge", "total", "onTikTok", "onFacebook", "nIg", "onInstagram")})
    # round 49 #3: the owner's notes from Instagram's Edits assistant (ops_state ig-edits-notes, written by Claude from his
    # screenshots) join the prompt as context while under 10 days old - the tool's opinion, not measured data
    try:
        ig = keys.get("ig-edits-notes") or {}
        ig_at = S(ig.get("checked_at"))
        pl = ig.get("payload")
        pl = json.loads(pl) if isinstance(pl, str) and pl.strip() else (pl if isinstance(pl, dict) else {})
        notes = S(pl.get("notes"))
        if notes and ig_at and dt.datetime.now(RIYADH) - dt.datetime.strptime(ig_at, "%Y-%m-%d %H:%M").replace(tzinfo=RIYADH) < dt.timedelta(days=10):
            prompt += ("\n\nملاحظات مساعد Edits داخل انستقرام (نقلها صاحب القناة من التطبيق بتاريخ %s — رأي الأداة وليست أرقام مقاسة، "
                       "استخدمها كسياق فقط): %s" % (ig_at, notes[:1500]))
            log("learner: Instagram Edits notes from %s added to the prompt" % ig_at)
    except Exception as e:  # noqa: BLE001
        log("learner: Instagram Edits notes skipped (%s)" % e)
    text, provider = llm(prompt, temperature=1.0, max_tokens=16384, timeout=300, claude=claude_model("learner"))   # round 95 #2: with all rows Opus stopped at 4096 (max_tokens) and Gemini answered   # round 45 #4: Opus 5.5, Gemini fallback
    log("---- brief (%s, %d chars) ----\n%s\n----" % (provider, len(text), text))
    payload = {"gemini": "learner v8", "store": "supabase:slots", "runner": "github-actions learner.py (stage 5)",
               "provider": provider, "sample": st["total"], "retention_any": st["nRet"], "tt_measured": st["nTt"],
               "yt_measured": st["nYt"], "yt_retention": st["nYtRet"], "fb_measured": st["nFb"], "ig_measured": st["nIg"],
               "threshold_rule": "30 فيديو باحتفاظ على تيك توك أو يوتيوب (الدور 15)"}
    put_state("learn-latest", text, payload, writer="gh:learner")
    d = dt.datetime.now(RIYADH).strftime("%Y-%m-%d")
    note = ("---\ntype: learning-brief\ndate: %s\nsample: %d\nretention_any: %d\nsource: github-actions agents/learner.py\n"
            "tags: [tokyo503, learning]\n---\n\n# رؤية حلقة التعلّم — %s\n\n%s\n\n---\nالعيّنة: %d منشور · باحتفاظ: %d "
            "(تيك توك %d، يوتيوب %d) · العتبة 30\n") % (d, st["total"], st["nRet"], d, text, st["total"], st["nRet"], st["nTt"], st["nYtRet"])
    if DRY_RUN:
        log("  [dry-run] would write vault 90-Logs/Reports/learning-latest.md + %s-learning-brief.md and send the e-mail" % d)
    else:
        from vault_agents import Vault
        v = Vault()
        v.put("vault/90-Logs/Reports/learning-latest.md", note, "[gh] learning brief " + d)
        v.put("vault/90-Logs/Reports/%s-learning-brief.md" % d, note, "[gh] learning brief archive " + d)
        v.commit_push()
        alert("🧠 حلقة التعلّم — الأسبوع (%d منشور)" % st["total"], text)
