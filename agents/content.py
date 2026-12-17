# -*- coding: utf-8 -*-
"""Tokyo 503 — stage 5: publish-text fixers on Actions.

JOB=textfill  : port of «إكمال بيانات النشر الناقصة» (NOYfOOPn0kPQNqF4) — a slot with a script but no title_seo or no
                hashtags can never be published; Gemini fills only the missing parts (title / hashtags / CTA) from the
                script, nearest-to-publish first, max 10. Writes t2-textfill.
JOB=optimizer : port of «Publish Optimizer» (1y1m9b4a5cLSc66j) — Scripted/Approved/Produced/Scheduled with a script
                > 100 chars and an empty title or hashtags: SEO title, thumbnail concept, on-screen text, hashtags (max 8).
JOB=planner   : port of «مخطّط النشر» (lj2WmVLgyXKOtUyP) — up to 4 Produced slots with a title and no scheduled_at get a
                publish time for tomorrow from Gemini (HH:mm Riyadh, fallback 21:00) and status Scheduled. Same order as the
                publisher (publish-rule): new-look renders first, then the backlog, oldest id first; degraded renders held.
Every write bumps version and sets updated_by gh:<job>, so the n8n sync pulls it (texts and status through PULL_FIELDS,
thumbnail_concept / onscreen_text / scheduled_at / owner through the sync's extra fields).
DRY_RUN=1 (default) calls Gemini and writes nothing.
"""
import datetime as dt, hashlib, json, os, re
from common import get_slots, update_slot, llm, S, log, DRY_RUN
from claude_llm import claude_model   # round 46 #5: text fill + optimiser on Claude Haiku 5.5 (Gemini fallback)
LIGHT = claude_model("light")
from state import put_state, read_state

clean = lambda v: re.sub(r'^["\'«»“”*\s]+|["\'«»“”*\s]+$', "", S(v))
# weekly #24 (2026-11-03, approved by the owner): the model sometimes echoed the prompt's part label into a field - one title
# went out as «عنوان محسّن: EA Sports FC: ...» - so a leading part number and part label are stripped as well (text fill
# and optimiser both go through clean).
LABEL = re.compile(r"^\s*(?:\d+\s*[).]\s*)?(?:(?:عنوان(?:\s+محس\u0651?ن)?(?:\s+للبحث)?|العنوان|مفهوم\s+المصغرة|النص\s+على\s+الشاشة|الهاشتاقات|الدعوة)\s*[:\uff1a\-\u2014]\s*)?")
_strip_quotes = clean
clean = lambda v: _strip_quotes(LABEL.sub("", _strip_quotes(v), count=1))


def live():
    return [r for r in get_slots() if S(r.get("slot_id")) and not S(r.get("slot_id")).startswith("probe-")]


# ---------------- textfill ----------------
FILL_PROMPT = """أنت محرر نشر لقناة عربية قصيرة اسمها Tokyo، جمهورها ١٦-٣٥ في الخليج.

أمامك سكربت فيديو جاهز. اكتب له بيانات النشر الناقصة، معتمداً على السكربت وحده ولا تخترع معلومة ليست فيه.

المحور: %s
الخطّاف: %s
السكربت:
%s

اكتب ثلاثة أجزاء مفصولة بالرمز ||| حرفياً، بلا مقدمة ولا شرح:

الجزء الأول — العنوان:
سطر واحد بالعربية الفصحى المبسّطة، من ٣٥ إلى ٦٠ حرفاً، يذكر اسم العمل الوارد في السكربت ويصف الزاوية المحددة. بلا رموز تعبيرية وبلا علامات تنصيص وبلا هاشتاقات. هذا عنوان يوتيوب لا خطّاف.

الجزء الثاني — الهاشتاقات:
من ستة إلى ثمانية وسوم مفصولة بمسافات، كل وسم يبدأ بـ# وبلا مسافات داخله (استعمل الشرطة السفلية). اخلط العربي والإنجليزي، واذكر اسم العمل في وسم منها.

الجزء الثالث — دعوة التفاعل:
سطر واحد قصير يدعو للمتابعة أو التعليق، بلا رموز تعبيرية.

الشكل الحرفي: العنوان|||الهاشتاقات|||الدعوة"""


# round 42 #3: YouTube reach test. YouTube gives 10-45 views a video against 250-550 on Facebook and its views come from
# search, so half the new titles (by a hash independent of the other splits) carry the work's official English name in
# brackets after the Arabic name - Arabic stays first (the 3 Latin-first titles did worse). Switch: title_experiment in
# config/experiments.json; the Monday digest compares YouTube views by whether the title carries the bracketed name.
FILL_TITLE_END = "هذا عنوان يوتيوب لا خطّاف."
OPT_TITLE_END = "اسم العمل المذكور في السكربت في أول 25 حرفاً."
TITLE_EN_RULE = " واكتب بعد اسم العمل بالعربي اسمه الرسمي بالإنجليزي بين قوسين، مثل: فروست بانك 2 (Frostpunk 2): ...، والعنوان كله 75 حرفاً فأقل."


def title_arm(slot_id):
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "config", "experiments.json"), encoding="utf-8") as fh:
            if str(json.load(fh).get("title_experiment", "")).upper() != "ON":
                return ""
    except Exception:  # noqa: BLE001 - no switch file = no test
        return ""
    return "en" if int(hashlib.md5((str(slot_id) + ":title").encode("utf-8")).hexdigest(), 16) % 2 == 0 else ""


def title_rule(r, tmpl, end):
    # the rule goes in before the % formatting; it holds no % sign
    return tmpl.replace(end, end + TITLE_EN_RULE, 1) if title_arm(r.get("slot_id")) == "en" else tmpl


def run_textfill():
    rows = live()
    rank = {"Scheduled": 0, "Produced": 1, "Approved": 2, "Scripted": 3}
    gaps = [r for r in rows if len(S(r.get("script"))) > 100 and not S(r.get("published_url"))
            and S(r.get("status")) not in ("Published", "Quarantined", "Blocked") and (not S(r.get("title_seo")) or not S(r.get("hashtags")))]
    gaps.sort(key=lambda r: (rank.get(S(r.get("status")), 9), S(r["slot_id"])))
    picks = gaps[:10]
    if not picks:
        log("textfill: no gaps (%d slots)" % len(rows))
        put_state("t2-textfill", "TEXTFILL-CLEAR", {"filled": 0, "remaining_gaps": 0, "scanned": len(rows)}, writer="gh:textfill"); return
    filled, failed, fallbacks = 0, [], []
    for r in picks:
        need_title, need_tags = not S(r.get("title_seo")), not S(r.get("hashtags"))
        try:
            raw, _ = llm(title_rule(r, FILL_PROMPT, FILL_TITLE_END) % (S(r.get("pillar")), S(r.get("hook")), S(r.get("script"))[:2000]), temperature=0.8, claude=LIGHT)
        except RuntimeError as e:
            log("  gemini failed for %s: %s" % (r["slot_id"], e)); raw = ""
        parts = raw.split("|||")
        title = clean(parts[0]) if need_title else S(r.get("title_seo"))
        tags = clean(parts[1] if len(parts) > 1 else "") if need_tags else S(r.get("hashtags"))
        cta = clean(parts[2] if len(parts) > 2 else "") or S(r.get("cta"))
        fb = False
        if len(title) < 10:
            title = re.sub(r"\s+", " ", S(r.get("hook")).split(chr(10) * 2)[0]).strip()[:80]   # round 52: never the send-back note; fb = bool(title)
        if len(title) < 10:
            failed.append(r["slot_id"]); continue
        if fb: fallbacks.append(r["slot_id"])
        log("  %s [%s] → %s | %s" % (r["slot_id"], S(r.get("status")), title[:60], tags[:60]))
        update_slot(r["slot_id"], {"title_seo": title, "hashtags": tags, "cta": cta, "updated_by": "gh:textfill", "version": int(r.get("version") or 0) + 1})
        filled += 1
    verdict = "TEXTFILL-PARTIAL" if failed else "TEXTFILL-OK"
    log("textfill: %s — %d filled, %d failed, %d gaps" % (verdict, filled, len(failed), len(gaps)))
    put_state("t2-textfill", verdict, {"filled": filled, "failed": failed, "hook_fallback_titles": fallbacks,
              "remaining_gaps": max(0, len(gaps) - filled), "runner": "github-actions content.py (stage 5)",
              "rule": "سلوت له سكربت وبلا عنوان لا يراه الناشر أبداً — هذا السير يغلق تلك الفجوة يومياً"}, writer="gh:textfill")


# ---------------- optimizer ----------------
OPT_PROMPT = """أنت خبير SEO للفيديو العربي على يوتيوب وتيكتوك، جمهورك 16-35 في الخليج.

المصدر الوحيد للحقيقة هو السكربت أدناه — هو ما سيسمعه المشاهد فعلاً. استخرج منه اسم العمل (اللعبة أو الأنمي أو النبتة) والشخصيات، وابنِ كل شيء عليه. إذا تعارض الخطّاف أو الوصف أو المصغرة الحالية مع السكربت، فالسكربت يفوز دائماً. ممنوع تماماً ذكر عمل أو شخصية لا تظهر في السكربت.

المنصة: %s | المحور: %s
السكربت: %s
الخطاف: %s
مفهوم المصغرة الحالي: %s
النص على الشاشة الحالي: %s

أخرج أربعة أجزاء مفصولة بـ ||| حرفياً، بلا مقدمة ولا ترقيم ولا علامات اقتباس ولا نجوم ولا شرح لتفكيرك:

1) عنوان محسّن للبحث — 60 حرفاً فأقل. اسم العمل المذكور في السكربت في أول 25 حرفاً.

2) مفهوم المصغرة — إن كان الحالي موجوداً ويطابق موضوع السكربت أعده حرفياً، وإلا ابتكر واحداً مطابقاً للسكربت في جملتين.

3) النص على الشاشة — إن كان الحالي موجوداً ويطابق السكربت أعده حرفياً، وإلا اكتب عبارة من 4 كلمات فأقل مطابقة للسكربت.

4) الهاشتاقات — من 6 إلى 8 وسوم في سطر واحد مفصولة بمسافات، كل واحدة تبدأ بـ #. اسم العمل المذكور في السكربت إلزامي، مع المحور ومصطلحات يبحث عنها الجمهور الخليجي. الوسوم العربية متعددة الكلمات توصل بشرطة سفلية."""
GARBAGE = re.compile(r"\bwait\b|selection:|^\s*\*", re.I | re.M)


def run_optimizer():
    rows = live()
    cand = [r for r in rows if S(r.get("status")) in ("Scripted", "Approved", "Produced", "Scheduled") and len(S(r.get("script"))) > 100
            and (not S(r.get("title_seo")) or not S(r.get("hashtags")))][:8]
    done = skipped = 0
    for r in cand:
        try:
            out, _ = llm(title_rule(r, OPT_PROMPT, OPT_TITLE_END) % (S(r.get("platform")), S(r.get("pillar")), S(r.get("script"))[:1200], S(r.get("hook")),
                                       S(r.get("thumbnail_concept")) or "لا يوجد", S(r.get("onscreen_text")) or "لا يوجد"), temperature=1.0, claude=LIGHT)
        except RuntimeError as e:
            log("  gemini failed for %s: %s" % (r["slot_id"], e)); skipped += 1; continue
        if "|||" not in out or GARBAGE.search(out):
            log("  %s: output not in 4 parts — skipped" % r["slot_id"]); skipped += 1; continue
        p = [clean(x) for x in out.split("|||")] + ["", "", "", ""]   # weekly #24: quotes and leaked part labels off
        fields = {"title_seo": p[0] or S(r.get("title_seo")), "thumbnail_concept": p[1] or S(r.get("thumbnail_concept")),
                  "onscreen_text": p[2] or S(r.get("onscreen_text")), "hashtags": p[3] or S(r.get("hashtags")),
                  "updated_by": "gh:optimizer", "version": int(r.get("version") or 0) + 1}
        log("  %s [%s] → %s | %s" % (r["slot_id"], S(r.get("status")), fields["title_seo"][:60], fields["hashtags"][:60]))
        update_slot(r["slot_id"], fields); done += 1
    log("optimizer: %d candidate(s), %d written, %d skipped" % (len(cand), done, skipped))


# ---------------- publish planner ----------------
PUBLISH_HOURS = (11, 13, 16, 21)   # round 29 #1: the clock's t503-publish runs (0 8,10,13,18 UTC = Riyadh hours)
PLAN_PROMPT = """أنت مخطّط توقيت نشر لقناة عربية قصيرة اسمها Tokyo، محاورها ثلاثة: الألعاب والأنمي والزراعة المنزلية. جمهورها في السعودية والخليج من ١٦ إلى ٣٥ سنة، بتوقيت الرياض.

عنوان المقطع: %s
الكابشن: %s

قرّر أفضل وقت نشر بتوقيت الرياض على مدار ٢٤ ساعة.

اعتبارات: ذروة الخليج بين ٢٠:٠٠ و٢٣:٠٠. محتوى الألعاب والأنمي أنسب في المساء المتأخر حين يفرغ الجمهور الشاب. محتوى الزراعة المنزلية أنسب في نهاية العصر قرب ١٧:٠٠. المقاطع القصيرة المفاجئة أنسب قرب ١٦:٠٠.

قيد إلزامي صارم: أخرج خمسة محارف فقط بصيغة HH:mm بأرقام إنجليزية، بلا أي شرح ولا مقدمة ولا نقطة ولا سطر جديد ولا أي رمز إضافي.
مثال للمخرج الصحيح: 21:30"""


def run_planner():
    ops, _ = read_state()
    try:
        R = (json.loads((ops.get("publish-rule") or {}).get("payload") or "{}") or {}).get("rule") or {}
    except ValueError:
        R = {}
    min_run = int(R.get("newLookMinRun", 87))
    H = R.get("holdDegraded") or {"fallbackPillars": ["Anime", "Gaming"], "visualsFallback": "stock-fallback", "captionFallback": "weighted", "maxRerenders": 1}
    degraded = lambda r: (S(r.get("pillar")) in H["fallbackPillars"] and S(r.get("visuals_mode")) == H["visualsFallback"]) or S(r.get("caption_mode")) == H["captionFallback"]
    held = lambda r: degraded(r) and int(float(r.get("rerender_count") or 0)) < int(H["maxRerenders"])
    run_of = lambda r: int((re.search(r"/download/v-.*?-(\d+)/", S(r.get("video_url"))) or [0, 0])[1] or 0)
    cand = [r for r in live() if S(r.get("status")) == "Produced" and S(r.get("title_seo")) and not S(r.get("scheduled_at"))
            and not S(r.get("published_url")) and not held(r)]
    fresh = sorted([r for r in cand if run_of(r) >= min_run], key=lambda r: S(r["slot_id"]))
    legacy = sorted([r for r in cand if run_of(r) < min_run], key=lambda r: S(r["slot_id"]))
    # round 29 #1: publish times sit on the publisher's own runs (PUBLISH_HOURS, one video a run).
    # round 39 #1: and in the publisher's own order - publisher.simulate runs its pick() once per run (degraded renders
    # held, new look first, the 40/30/30 mix of the last 7 days). The plain FIFO used here before disagreed with the mix:
    # on 2026-10-07 two Gaming videos were planned for 16:00/21:00, the publisher took Gardening and Anime, and both kept
    # a past time. Every waiting video gets a run, and the clock runs the planner again at 14:35 so the 14:15 renders
    # get theirs. No Gemini call.
    import publisher
    tz = dt.timezone(dt.timedelta(hours=3))
    start = dt.datetime.now(tz) + dt.timedelta(minutes=10)
    grid = [dt.datetime(d.year, d.month, d.day, h, 0, tzinfo=tz)
            for d in (start.date() + dt.timedelta(days=i) for i in range(14)) for h in publisher.hours_for(d)]   # round 54 #2
    free = [g for g in grid if g >= start]

    def when(r):
        try:
            t = dt.datetime.fromisoformat(S(r.get("scheduled_at")).replace("Z", "+00:00"))
            return (t if t.tzinfo else t.replace(tzinfo=tz)).astimezone(tz)
        except ValueError:
            return None
    rows = live()
    by_id = dict((S(r.get("slot_id")), r) for r in rows)
    waiting = [r for r in rows if S(r.get("status")) in ("Produced", "Scheduled") and not S(r.get("published_url"))]
    plan = [(g, s) for g, s in publisher.simulate(rows, free[:len(waiting)], replan=True) if s is not None]
    planned = set(S(s.get("slot_id")) for _, s in plan)
    new = moved = 0
    for g, s in plan:
        r = by_id[S(s.get("slot_id"))]
        if S(r.get("status")) == "Scheduled" and when(r) == g:
            continue
        log("  %s: %s → %s" % (r["slot_id"], when(r).strftime("%m-%d %H:%M") if when(r) else "no time", g.strftime("%m-%d %H:%M")))
        fields = {"scheduled_at": g.isoformat(), "updated_by": "gh:planner", "version": int(r.get("version") or 0) + 1}
        if S(r.get("status")) != "Scheduled":
            fields.update({"status": "Scheduled", "owner": "unclaimed"})
            new += 1
        else:
            moved += 1
        update_slot(r["slot_id"], fields)
    left = [S(r.get("slot_id")) for r in waiting if S(r.get("slot_id")) not in planned]
    log("planner: %d waiting (%d produced without a time: %d new-look, %d backlog), %d newly scheduled, %d moved, "
        "%d not plannable (held / missing fields) %s, on the runs %s"
        % (len(waiting), len(cand), len(fresh), len(legacy), new, moved, len(left), left[:6],
           "/".join("%02d:00" % h for h in PUBLISH_HOURS)))
    for g, s in plan[:4]:
        log("  plan %s <- %s: %s" % (g.strftime("%m-%d %H:%M"), S(s.get("pillar")), (S(s.get("title_seo")) or S(s.get("hook")))[:50]))


if __name__ == "__main__":
    job = S(os.environ.get("JOB")) or "textfill"
    log("content job=%s dry_run=%s" % (job, DRY_RUN))
    for j in (["textfill", "optimizer", "planner"] if job == "all" else [job]):
        {"textfill": run_textfill, "optimizer": run_optimizer, "planner": run_planner}[j]()
