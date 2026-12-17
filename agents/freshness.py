# -*- coding: utf-8 -*-
"""Round 28 #6 — freshness check of old Approved scripts before render (13:45 Riyadh, before the 14:15 dispatch).

An Approved slot whose slot-id date is more than 21 days old is checked before it can be rendered (re-renders -RR
and the legacy ar- batch are skipped — they repeat videos that were already published):
  * Anime with a verifiable AniList id: AniList's current status goes to the judge, so a FINISHED season is never
    called "now airing".
  * Gemini gets today's date, the pillar, title, caption, hook, script and narration and answers JSON:
    stale (bool), reason, and the script/title/caption with ONLY the time-bound parts fixed.
Stale and a usable fix → back to Scripted with the fixed texts and an empty narration: tonight's narrator writes a new
voice-over and the approver judges it again (the normal path — nothing is rendered unchecked).
Stale without a usable fix → Blocked (text kept, reason in slot_history) — better unpublished than wrong.
Fresh → remembered in ops_state t2-freshness and not asked again for 14 days. At most MAX_CHECKS calls a run, oldest
first. Any Gemini/AniList failure leaves the slot unchanged. DRY_RUN=1 (manual default) only prints.
"""
import datetime as dt, json, os, re
from common import get_slots, update_slot, add_history, llm, _req, S, log, DRY_RUN, sb
from state import read_state, put_state

RIYADH = dt.timezone(dt.timedelta(hours=3))
TODAY = dt.datetime.now(RIYADH).date()
AGE_DAYS, RECHECK_DAYS = 21, 14
RETURN_MAX = 3   # round 93 #4
RETURN_BY = ("gh:reviewer:send-back", "gh:approver:invented", "gh:approver:stale-month", "gh:freshness:news",
             "gh:freshness:timewords", "gh:scriptmatch:hook")
PREDICT_DAYS = 14   # round 62 #2
PREDICT = re.compile(r"توقعاتي|توقعات|الحلقة (?:الجاية|القادمة)|الفصل (?:الجاي|القادم)|الموسم (?:الجاي|القادم)|الأسبوع (?:الجاي|القادم)"
                     r"|الشهر الجاي|بينزل|بتنزل|راح ينزل|بيعرض|بتعرض")
MONTH_WORDS = ("يناير", "فبراير", "مارس", "أبريل", "ابريل", "مايو", "يونيو", "يوليو", "أغسطس", "اغسطس", "سبتمبر", "أكتوبر",
               "اكتوبر", "نوفمبر", "ديسمبر")


def prediction(r):
    """Round 62 #2 - pure. (words, dated): the words that tie an unpublished slot to an upcoming episode / chapter /
    release, and whether the text also names a month (a dated release can be past within days). On 2026-10-15 a July
    «next One Piece episode» prediction had gone out in late September, and two ready Anime videos still said a second
    episode «بتنزل» on 9 / 10 October."""
    text = " ".join(S(r.get(k)) for k in ("hook", "title_seo", "script", "narration", "caption"))
    m = PREDICT.search(text)
    return (m.group(0) if m else ""), bool(m) and any(w in text for w in MONTH_WORDS)


def reseed(r):
    """Round 63 #2: a «next episode» slot blocked for a passed date comes back as a seed on the same show, with an angle
    that needs no air date (the seed converter turns it into a hook, like the old-idea recycler). New slot id or ''."""
    try:
        from common import sb
        sid = S(r.get("slot_id"))
        new_id = "%s-%s-RF%s" % (dt.datetime.now(RIYADH).strftime("%Y-%m-%d-%H%M"),
                                  "YT" if S(r.get("platform")) == "YouTube" else "TT", sid[-4:])
        seed = ("[بذرة آلية — تحتاج مراجعة] زاوية جديدة لفكرة انحجبت (من %s): %s\n\n"
                "انحجبت لأنها ربطت الفيديو بموعد حلقة فات. اكتب خطّافاً عن نفس العمل بزاوية ما تعتمد على أي موعد عرض "
                "(القصة، الشخصيات، ليش يستاهل المشاهدة) — بلا يوم ولا تاريخ ولا «الحلقة الجاية»." % (sid, S(r.get("hook"))[:400]))
        if DRY_RUN:
            log("  [dry-run] would seed %s from %s" % (new_id, sid))
            return new_id
        row = {"slot_id": new_id, "status": "Idea", "pillar": S(r.get("pillar")) or "Anime", "platform": S(r.get("platform")) or "TikTok",
               "format": "short", "hook": seed, "month": dt.datetime.now(RIYADH).strftime("%Y-%m"), "owner": "unclaimed",
               "updated_by": "gh:freshness:reseed", "version": 1}
        if S(r.get("production_brief")):
            row["production_brief"] = S(r.get("production_brief"))
        sb("POST", "slots", body=[row], prefer="return=minimal")
        add_history([{"slot_id": new_id, "status": "Idea", "changed_by": "gh:freshness:reseed", "note": json.dumps({"from": sid})}])
        log("  %s: seeded again as %s" % (sid, new_id))
        return new_id
    except Exception as e:  # noqa: BLE001 - the block itself stands
        log("  reseed of %s failed: %s" % (S(r.get("slot_id")), str(e)[:160]))
        return ""


def predict_due(r):
    """Round 62 #2 - pure. A prediction is judged once its idea is PREDICT_DAYS old, or 3 days when it names a date."""
    words, dated = prediction(r)
    age = age_of(r.get("slot_id"))
    return bool(words) and age is not None and age > (3 if dated else PREDICT_DAYS)
MAX_CHECKS = int(S(os.environ.get("MAX_CHECKS")) or "8")
AR = {"Gaming": "ألعاب", "Anime": "أنمي", "Gardening": "زراعة"}

PROMPT = """أنت مدقّق «حداثة» لسكربت فيديو قصير (يوتيوب شورتس وتيك توك) لقناة خليجية. تاريخ اليوم: {today}.
السكربت انكتب قبل {age} يوم وما انتشر للحين. الركيزة: {pillar}.{anilist}{predict}
السؤال الوحيد: هل فيه كلام مربوط بوقت صار غالباً غير صحيح اليوم؟ أمثلة: «يُعرض الآن/الموسم الحالي» لموسم انتهى،
«تحديث جديد/نزل توه/هالأسبوع/لفترة محدودة/خصم حالياً/الموسم الجاي» لشي فات وقته، أو سنة/تاريخ قديم.
لا تحكم على الجودة ولا الأسلوب. المعلومة العامة اللي ما تتغير مو مشكلة. إذا ما تعرف، اعتبره سليم.
أجب بـ JSON فقط بدون أي نص قبله أو بعده:
{{"stale": true أو false, "reason": "سبب قصير بالعربي",
 "script": "إذا stale: نفس السكربت حرفياً مع تعديل الأجزاء المربوطة بالوقت فقط بأقل تغيير؛ وإلا نص فاضي",
 "title": "إذا احتاج العنوان تعديل نفس القاعدة؛ وإلا نص فاضي", "caption": "نفس القاعدة للوصف؛ وإلا نص فاضي"}}

العنوان: {title}
الوصف: {caption}
الخطّاف: {hook}
السكربت:
{script}
التعليق الصوتي:
{narration}"""


def age_of(sid):
    try:
        return (TODAY - dt.date.fromisoformat(S(sid)[:10])).days
    except ValueError:
        return None


def anilist_status(cands):
    """{slot_id: 'FINISHED (ended 2026-9-24)'} — only when the AniList title or link really appears in the slot."""
    ids = {}
    for r in cands:
        if S(r.get("pillar")) != "Anime":
            continue
        txt = S(r.get("production_brief")) + " " + S(r.get("hook"))
        m = re.search(r"anilist\.co/anime/(\d+)", txt) or re.match(r"^\d{4}-\d{2}-\d{2}-\d{4}-TT-(\d{4,7})$", S(r.get("slot_id")))
        if m:
            ids[int(m.group(1))] = r
    if not ids:
        return {}
    q = "query ($ids: [Int]) { Page(perPage: 50) { media(id_in: $ids, type: ANIME) { id status title { romaji english } endDate { year month day } } } }"
    try:
        code, txt = _req("https://graphql.anilist.co", "POST", {"Content-Type": "application/json", "Accept": "application/json"},
                         {"query": q, "variables": {"ids": list(ids)[:50]}})
        media = (((json.loads(txt).get("data") or {}).get("Page") or {}).get("media") or []) if code == 200 else []
    except Exception as e:  # noqa: BLE001
        log("AniList unreachable (%s) — judged without it" % e)
        return {}
    out = {}
    for m in media:
        r = ids.get(m.get("id"))
        if not r:
            continue
        blob = (S(r.get("production_brief")) + " " + S(r.get("hook")) + " " + S(r.get("script"))).lower()
        names = [S((m.get("title") or {}).get(k)).lower() for k in ("romaji", "english")]
        if ("anilist.co/anime/%s" % m.get("id")) in blob or any(len(n) >= 4 and n in blob for n in names):
            e = m.get("endDate") or {}
            out[S(r.get("slot_id"))] = S(m.get("status")) + (" (ended %s-%s-%s)" % (e.get("year"), e.get("month"), e.get("day")) if e.get("year") else "")
    return out


def judge(r, age, al, pred=""):
    extra = ("\nحالة الأنمي في AniList الآن: %s" % al) if al else ""
    pw = ("\nانتبه: هذا كلام عن حدث قادم («%s»). إذا الحلقة أو الفصل أو الإصدار المقصود غالباً صار قبل اليوم، أو التاريخ "
          "المذكور فات، فهو stale: عدّله لصيغة ما تعتمد على إنه لسا ما صار." % pred) if pred else ""   # round 62 #2
    p = PROMPT.format(today=TODAY.isoformat(), age=age, pillar=AR.get(S(r.get("pillar")), S(r.get("pillar"))), anilist=extra, predict=pw,
                      title=S(r.get("title_seo"))[:200], caption=S(r.get("caption"))[:600], hook=S(r.get("hook"))[:300],
                      script=S(r.get("script"))[:3000], narration=S(r.get("narration"))[:1200])
    txt, _ = llm(p, temperature=0, max_tokens=4096, timeout=120)
    t = S(txt).replace("```json", "").replace("```", "").strip()
    a, b = t.find("{"), t.rfind("}")
    v = json.loads(t[a:b + 1])
    if not isinstance(v, dict) or not isinstance(v.get("stale"), bool):
        raise ValueError("bad verdict shape")
    return v


def usable(old, new, lo=0.7, hi=1.3, floor=0):
    old, new = S(old), S(new)
    return bool(new) and new != old and len(new) >= floor and lo * len(old) <= len(new) <= hi * len(old)


def main():
    rows = get_slots()
    ops, _ = read_state()
    prev = ops.get("t2-freshness") or {}
    try:
        checked = (json.loads(S(prev.get("payload")) or "{}") or {}).get("checked") or {}
    except ValueError:
        checked = {}
    pending = {S(r.get("slot_id")) for r in rows
               if S(r.get("status")) in ("Approved", "Produced", "Scheduled") and not S(r.get("published_url"))}   # round 62 #2
    checked = dict((k, d) for k, d in checked.items() if k in pending and age_of(d) is not None and age_of(d) <= RECHECK_DAYS)
    cands = [r for r in rows if S(r.get("slot_id")) in pending and not S(r.get("slot_id")).endswith("-RR")
             and not S(r.get("slot_id")).lower().startswith("ar-") and "-AR-" not in S(r.get("slot_id"))
             and ((S(r.get("status")) == "Approved" and (age_of(r.get("slot_id")) or 0) > AGE_DAYS) or predict_due(r))
             and (S(r.get("slot_id")) not in checked or prediction(r)[1])]   # a dated prediction is looked at every day
    cands.sort(key=lambda r: (not predict_due(r), S(r.get("slot_id"))))
    waiting = len(cands)
    cands = cands[:MAX_CHECKS]
    log("freshness: %d old Approved slot(s) due, checking %d (dry_run=%s)" % (waiting, len(cands), DRY_RUN))
    al = anilist_status(cands)
    fresh, sent_back, review, failed = [], [], [], []
    for r in cands:
        sid, age = S(r.get("slot_id")), age_of(r.get("slot_id"))
        try:
            v = judge(r, age, al.get(sid), prediction(r)[0])
        except Exception as e:  # noqa: BLE001
            log("  %s: judge failed (%s) — unchanged" % (sid, e)); failed.append(sid); continue
        if not v["stale"]:
            log("  %s: fresh" % sid); fresh.append(sid); checked[sid] = TODAY.isoformat(); continue
        reason = S(v.get("reason"))[:200]
        if not usable(r.get("script"), v.get("script"), floor=150):
            # no safe minimal fix: better not to publish it than to publish something wrong (Blocked keeps the text)
            log("  %s: STALE, no usable fix → Blocked (%s)" % (sid, reason))
            update_slot(sid, {"status": "Blocked", "updated_by": "gh:freshness", "version": int(r.get("version") or 0) + 1})
            add_history([{"slot_id": sid, "status": "Blocked", "changed_by": "gh:freshness", "note": ("قديم %d يوم بلا تعديل آمن: %s" % (age, reason))[:300]}])
            seeded = reseed(r) if prediction(r)[0] else ""   # round 63 #2
            review.append({"slot": sid, "pillar": S(r.get("pillar")), "age_days": age, "reason": reason, "seed": seeded}); continue
        fields = {"status": "Scripted", "script": S(v["script"]), "narration": "", "updated_by": "gh:freshness",
                  "version": int(r.get("version") or 0) + 1}
        if S(r.get("status")) != "Approved":   # round 62 #2: a ready video is re-voiced and rendered again
            fields.update({"video_url": None, "scheduled_at": None})
        if usable(r.get("title_seo"), v.get("title"), 0.5, 1.6, 10):
            fields["title_seo"] = S(v["title"])
        if usable(r.get("caption"), v.get("caption"), 0.5, 1.6, 25):
            fields["caption"] = S(v["caption"])
        log("  %s: STALE → back to Scripted (%s)%s" % (sid, reason, " [AniList %s]" % al[sid] if sid in al else ""))
        update_slot(sid, fields)
        add_history([{"slot_id": sid, "status": "Scripted", "changed_by": "gh:freshness", "note": ("قديم %d يوم: %s" % (age, reason))[:300]}])
        sent_back.append({"slot": sid, "pillar": S(r.get("pillar")), "age_days": age, "reason": reason, "anilist": al.get(sid, "")})
    # round 33 #6: finished but unpublished Gardening videos that still speak of a past month. On 2026-10-05 two
    # «رطوبة سبتمبر» videos sat Scheduled after the n8n sync undid their round-32 fix, and nothing looked at ready
    # videos (the approver and narrator only see scripts). The past-month words become «هالأيام» and the slot goes back
    # to Scripted without its video, so the narrator re-voices it and the approver re-judges it (its own stale-month
    # check bounces anything this missed) before the render picks it up again.
    month_back = []
    try:
        from approver import stale_month, month_now, MONTHS_AR, MONTH_NUM
        mn = month_now()
        words = []
        for back in (1, 2):
            i = (mn - 1 - back) % 12
            words += ["شهر " + MONTH_NUM[i]] + list(MONTHS_AR[i])
        for r in rows:
            if S(r.get("status")) not in ("Produced", "Scheduled") or S(r.get("published_url")):
                continue
            sm = stale_month(r)
            if not sm:
                continue
            sid = S(r.get("slot_id"))
            fields = {}
            for k in ("hook", "script", "caption", "title_seo"):
                txt = S(r.get(k))
                for w in words:
                    txt = txt.replace(w, "هالأيام")
                fields[k] = txt
            fields.update({"status": "Scripted", "narration": "", "video_url": None, "scheduled_at": None,
                           "updated_by": "gh:freshness:stale-month", "version": int(r.get("version") or 0) + 1})
            log("  %s: ready %s video speaks of %s (a past month) - back to Scripted for a new voice-over and render"
                % (sid, S(r.get("status")), sm))
            update_slot(sid, fields)
            add_history([{"slot_id": sid, "status": "Scripted", "changed_by": "gh:freshness:stale-month",
                          "note": "فيديو جاهز يذكر «%s» (شهر فات) — تبدّل بـ«هالأيام» ورجع للراوي وإعادة الرندر" % sm}])
            month_back.append({"slot": sid, "word": sm, "was": S(r.get("status"))})
    except Exception as e:  # noqa: BLE001 - the freshness check keeps its own result
        log("freshness: ready-video month check skipped (%s)" % e)
    # round 64 #1: an approved or ready video whose voice-over carries a word tied to the day of writing goes back to the
    # writer with a note (its video is dropped); the approver then judges the new script like any other
    timed = []
    try:
        import timewords
        touched = set(x.get("slot") for x in sent_back + review + month_back)
        for r in rows:
            sid = S(r.get("slot_id"))
            if (S(r.get("status")) not in ("Approved", "Produced", "Scheduled") or S(r.get("published_url")) or sid in touched
                    or sid.endswith("-RR") or sid.lower().startswith("ar-") or "-AR-" in sid):
                continue
            tw = timewords.found(S(r.get("narration")))
            if not tw:
                continue
            idea = re.sub(r"\n\nملاحظة من المعتمِد:.*$", "", S(r.get("hook")), flags=re.S)
            log("  %s: %s video says «%s» (tied to the day of writing) - back to the writer" % (sid, S(r.get("status")), tw[0]))
            update_slot(sid, {"status": "Idea", "hook": idea[:240] + timewords.NOTE % tw[0], "script": "", "caption": "",
                              "hashtags": "", "title_seo": "", "narration": "", "video_url": None, "scheduled_at": None,
                              "updated_by": "gh:freshness:timewords", "version": int(r.get("version") or 0) + 1})
            add_history([{"slot_id": sid, "status": "Idea", "changed_by": "gh:freshness:timewords",
                          "note": ("الدور 64 #1: الصوت فيه «%s» — رجع للكاتب" % tw[0])[:120]}])
            timed.append({"slot": sid, "word": tw[0], "was": S(r.get("status"))})
    except Exception as e:  # noqa: BLE001 - the freshness check keeps its own result
        log("freshness: day-bound word check skipped (%s)" % e)
    # round 84 #1: a Gaming release-news script still waiting for its render 7 days after its date goes back to the
    # writer for an angle that is not news (agents/lanes.py) - its brief loses the «موسمي من» tag so it competes like any idea
    stale_news = []
    try:
        import lanes
        touched = set(x.get("slot") for x in sent_back + review + month_back + timed)
        for r in rows:
            sid = S(r.get("slot_id"))
            if S(r.get("status")) != "Approved" or S(r.get("video_url")) or sid in touched or not lanes.news_stale(r, TODAY):
                continue
            o = lanes.opens(r)
            idea = re.sub(r"\n\nملاحظة من المعتمِد:.*$", "", S(r.get("hook")), flags=re.S)
            log("  %s: Gaming news from %s still unrendered - back to the writer for an undated angle" % (sid, o))
            update_slot(sid, {"status": "Idea", "hook": idea[:240] + lanes.NEWS_NOTE % o, "script": "", "caption": "",
                              "hashtags": "", "title_seo": "", "narration": "", "production_brief": lanes.unnews(r.get("production_brief")),
                              "updated_by": "gh:freshness:news", "version": int(r.get("version") or 0) + 1})
            add_history([{"slot_id": sid, "status": "Idea", "changed_by": "gh:freshness:news",
                          "note": ("الدور 84 #1: خبر لعبة من %s ما انعرض خلال 7 أيام — رجع للكاتب بزاوية بلا تاريخ" % o)[:120]}])
            stale_news.append({"slot": sid, "since": o})
    except Exception as e:  # noqa: BLE001 - the freshness check keeps its own result
        log("freshness: stale news check skipped (%s)" % e)
    # round 91 #3 (2026-10-24, approved by the owner): a finished Gaming release-news video still unpublished more than 14 days
    # after its date leaves the queue (Blocked, the video kept) - the publisher already skips it (lanes.news_too_old).
    # Round 84 #1 sent back only unrendered news; Hellraiser (8 Oct) and Used Cars Simulator (10 Oct) sat rendered.
    old_news = []
    try:
        import lanes
        touched = set(x.get("slot") for x in sent_back + review + month_back + timed + stale_news)
        for r in rows:
            sid = S(r.get("slot_id"))
            live = (S(r.get("status")) in ("Produced", "Scheduled")
                    or (S(r.get("status")) == "Approved" and lanes.deadline_left(r, TODAY) is not None))   # round 97 #2
            if (not live or S(r.get("published_url")) or sid in touched
                    or not lanes.news_too_old(r, TODAY)):
                continue
            o = lanes.opens(r)
            log("  %s: rendered Gaming news from %s still unpublished after %d days - out of the queue"
                % (sid, o, lanes.RENDERED_NEWS_DAYS))
            update_slot(sid, {"status": "Blocked", "updated_by": "gh:freshness:old-news", "version": int(r.get("version") or 0) + 1})
            add_history([{"slot_id": sid, "status": "Blocked", "changed_by": "gh:freshness:old-news",
                          "note": ("الدور 91 #3: خبر لعبة من %s جاهز وما انعرض خلال %d يوم — طلع من طابور النشر"
                                   % (o, lanes.RENDERED_NEWS_DAYS))[:160]}])
            old_news.append({"slot": sid, "since": o, "was": S(r.get("status"))})
    except Exception as e:  # noqa: BLE001 - the freshness check keeps its own result
        log("freshness: rendered old-news check skipped (%s)" % e)
    # round 91 #4 (2026-10-24, approved by the owner): the on-screen hook of an approved or ready video must not repeat what
    # the approver or the second reviewer sent the script back for. On 2026-10-24 Hellraiser's hook still said «Pinhead
    # راجع بصوته الأصلي» - the very claim the approver had rejected - and it was burnt into the video. The light model
    # reads the hook against the notes after it: a hook that repeats a rejected claim is rewritten without it (a ready
    # video goes back to Scripted for a new voice-over, approval and render); otherwise only the notes are dropped,
    # since the rewrite they asked for is done. No usable rewrite = Blocked (better unpublished than wrong).
    HOOKNOTE_PROMPT = (
        "هذا خطّاف يظهر مكتوب على الشاشة أول ثواني فيديو قصير لقناة Tokyo:\n%s\n\n"
        "وهذي ملاحظات المعتمِد والمراجع اللي رجّعوا فيها السكربت لأن فيه معلومة غلط أو مو موجودة في الحقائق:\n%s\n\n"
        "هل الخطّاف يكرر معلومة من المعلومات المرفوضة (نفس الادعاء أو الرقم أو الميزة أو التاريخ، ولو بصياغة ثانية)؟\n"
        "أجب JSON بس بدون شرح: {\"repeats\": true أو false, \"hook\": \"إذا repeats=true: الخطّاف بدون المعلومة المرفوضة، "
        "بنفس الأسلوب واللهجة، من 6 إلى 16 كلمة، بلا أي معلومة جديدة ولا فعل أمر. وإذا false: فاضي\"}")
    hook_notes = []
    try:
        from claude_llm import claude_model
        touched = set(x.get("slot") for x in sent_back + review + month_back + timed + stale_news + old_news)
        mark = "\n\nملاحظة من"
        for r in rows:
            sid, h = S(r.get("slot_id")), S(r.get("hook"))
            if (S(r.get("status")) not in ("Approved", "Produced", "Scheduled") or S(r.get("published_url")) or sid in touched
                    or mark not in h):
                continue
            head, notes = h.split(mark, 1)[0].strip(), h[h.index(mark):].strip()
            try:
                out, _ = llm(HOOKNOTE_PROMPT % (head, notes[:1500]), temperature=0.2, claude=claude_model("light"))
                m = re.search(r"\{[\s\S]*\}", out or "")
                v = json.loads(m.group(0)) if m else {}
            except (RuntimeError, ValueError) as e:
                log("  %s: hook-note check failed (%s) - unchanged" % (sid, e)); continue
            if not isinstance(v, dict) or not isinstance(v.get("repeats"), bool):
                log("  %s: hook-note check gave no verdict - unchanged" % sid); continue
            ready = S(r.get("status")) != "Approved"
            ver = int(r.get("version") or 0) + 1
            # round 94 #2 (2026-10-25, approved by the owner): on 2026-10-25 this check said «rewrite» twice and «keep» once in
            # three runs on the same ready coriander video, whose hook did not carry the rejected «100 riyals in 10 days».
            # A ready video now leaves the queue only when a second reading agrees; otherwise only the notes are dropped.
            if v["repeats"] and ready:
                try:
                    out2, _ = llm(HOOKNOTE_PROMPT % (head, notes[:1500]), temperature=0.2, claude=claude_model("light"))
                    m2 = re.search(r"\{[\s\S]*\}", out2 or "")
                    v2 = json.loads(m2.group(0)) if m2 else {}
                except (RuntimeError, ValueError):
                    v2 = {}
                if not (isinstance(v2, dict) and v2.get("repeats") is True):
                    log("  %s: hook-note readings split on a ready video - notes dropped, video kept (round 94 #2)" % sid)
                    v = {"repeats": False}
            if not v["repeats"]:
                fields, what = {"hook": head}, "notes-dropped"
                note = "الدور 91 #4: الخطّاف سليم — انشالت ملاحظات المعتمِد/المراجع بعد ما انعادت كتابة السكربت"
            else:
                new = re.sub(r'^[\"\'«»“”*\s]+|[\"\'«»“”*\s.]+$', "", S(v.get("hook")))
                if not (15 < len(new) <= 160 and "\n" not in new and "ملاحظة" not in new):
                    fields, what = {"status": "Blocked"}, "blocked"
                    note = "الدور 91 #4: الخطّاف يكرر معلومة رفضها المعتمِد/المراجع وما طلع بديل سليم: " + head
                else:
                    fields, what = {"hook": new}, "rewritten"
                    note = "الدور 91 #4: الخطّاف كان يكرر معلومة رفضها المعتمِد/المراجع، قبل: " + head
                    if ready:   # the old hook is burnt into the video: new voice-over, approval and render
                        fields.update({"status": "Scripted", "narration": "", "video_url": None, "scheduled_at": None})
            fields.update({"updated_by": "gh:freshness:hooknote", "version": ver})
            log("  %s: hook vs notes -> %s" % (sid, what))
            update_slot(sid, fields)
            add_history([{"slot_id": sid, "status": fields.get("status") or S(r.get("status")),
                          "changed_by": "gh:freshness:hooknote", "note": note[:240]}])
            hook_notes.append({"slot": sid, "result": what, "was": head[:100], "now": S(fields.get("hook"))[:100]})
    except Exception as e:  # noqa: BLE001 - the freshness check keeps its own result
        log("freshness: hook-note check skipped (%s)" % e)
    # round 93 #6 (2026-10-25, approved by the owner): a Steam seed older than lanes.PRICE_DAYS loses its sale price before
    # the writer sees it (lanes.unprice).
    unpriced = []
    try:
        import lanes
        done = {x["slot"] for x in hook_notes}
        for r in rows:
            sid = S(r.get("slot_id"))
            if S(r.get("status")) != "Idea" or sid in done or (age_of(sid) or 0) <= lanes.PRICE_DAYS:
                continue
            new = lanes.unprice(r.get("production_brief"))
            if new == S(r.get("production_brief")):
                continue
            update_slot(sid, {"production_brief": new, "updated_by": "gh:freshness:unprice",
                              "version": int(float(r.get("version") or 0)) + 1})
            unpriced.append(sid)
        if unpriced:
            log("  unprice: %d Steam seed(s) older than %d days lost their price: %s" % (len(unpriced), lanes.PRICE_DAYS, unpriced[:10]))
    except Exception as e:  # noqa: BLE001 - the freshness check keeps its own result
        log("freshness: unprice skipped (%s)" % e)
    # round 93 #4 (2026-10-25, approved by the owner): an idea sent back to the writer RETURN_MAX times is archived (Blocked)
    # instead of being written again - each return costs a writer, narrator and approver pass (Feed the Cups: the
    # reviewer, then the stale-news check, and the hook fix failed on it). His own Obsidian ideas are left alone.
    archived = []
    try:
        hist = sb("GET", "slot_history?select=slot_id,changed_by&status=eq.Idea&changed_by=in.(%s)&limit=5000"
                  % ",".join(RETURN_BY)) or []
        n = {}
        for h in hist:
            n[S(h.get("slot_id"))] = n.get(S(h.get("slot_id")), 0) + 1
        due = {k for k, c in n.items() if c >= RETURN_MAX}
        if due:
            mine = {S(h.get("slot_id")) for h in (sb("GET", "slot_history?select=slot_id&changed_by=like.*inbox*&limit=5000") or [])}
            for r in get_slots():
                sid = S(r.get("slot_id"))
                if sid not in due or sid in mine or S(r.get("status")) != "Idea":
                    continue
                update_slot(sid, {"status": "Blocked", "updated_by": "gh:freshness:returns",
                                  "version": int(float(r.get("version") or 0)) + 1})
                add_history([{"slot_id": sid, "status": "Blocked", "changed_by": "gh:freshness:returns",
                              "note": "الدور 93 #4: رجعت للكاتب %d مرات — انأرشفت بدل ما تنكتب مرة ثانية" % n[sid]}])
                archived.append({"slot": sid, "returns": n[sid]})
                log("  %s: sent back to the writer %d times - archived (Blocked)" % (sid, n[sid]))
        log("  returns: %d idea(s) at %d+ returns, %d archived" % (len(due), RETURN_MAX, len(archived)))
    except Exception as e:  # noqa: BLE001
        log("freshness: returns check skipped (%s)" % e)
    verdict = "FRESHNESS-FAIL" if failed and not (fresh or sent_back or review) else "FRESHNESS-OK"
    note = "فحص %d سكربت معتمد عمره أكثر من %d يوم: %d سليم، %d رجع للراوي والمعتمِد، %d انحجب (بلا تعديل آمن)، %d تعذّر — باقي %d" % (
        len(cands), AGE_DAYS, len(fresh), len(sent_back), len(review), len(failed), max(0, waiting - len(cands)))
    if month_back:
        note += " · %d فيديو جاهز يذكر شهراً فات رجع للراوي وإعادة الرندر" % len(month_back)
    if timed:
        note += " · %d فيديو صوته فيه كلمة مربوطة بيوم الكتابة رجع للكاتب" % len(timed)
    if stale_news:
        note += " · %d خبر ألعاب ما انعرض خلال 7 أيام رجع للكاتب بزاوية بلا تاريخ" % len(stale_news)
    if old_news:   # round 91 #3
        note += " · %d فيديو خبر ألعاب جاهز عمره فوق 14 يوم طلع من طابور النشر" % len(old_news)
    if hook_notes:   # round 91 #4
        note += " · %d خطّاف فيه ملاحظات المعتمِد: %d انعادت كتابته، %d انحجب، %d انشالت ملاحظاته بس" % (
            len(hook_notes), sum(1 for x in hook_notes if x["result"] == "rewritten"),
            sum(1 for x in hook_notes if x["result"] == "blocked"), sum(1 for x in hook_notes if x["result"] == "notes-dropped"))
    if unpriced:   # round 93 #6
        note += " · %d بذرة Steam قديمة انشال منها السعر" % len(unpriced)
    if archived:   # round 93 #4
        note += " · %d فكرة رجعت للكاتب %d مرات وانأرشفت" % (len(archived), RETURN_MAX)
    log("freshness: %s — %s" % (verdict, note))
    put_state("t2-freshness", verdict, {"note": note, "sent_back": sent_back, "blocked": review, "failed": failed,
                                        "checked": checked, "month_back": month_back, "timed": timed, "stale_news": stale_news, "old_news": old_news, "hook_notes": hook_notes, "unpriced": unpriced, "archived": archived, "rule": "Approved أقدم من 21 يوم يُفحص قبل الرندر؛ السليم ما يُعاد فحصه 14 يوم؛ والفيديو غير المنشور اللي يتكلم عن حلقة/إصدار قادم يُفحص بعد 14 يوم من فكرته، أو 3 أيام إذا فيه تاريخ (الدور 62 #2)",
                                        "runner": "github-actions freshness.py (round 28 #6)"},
              needs_action="yes" if verdict == "FRESHNESS-FAIL" else "no", writer="gh:freshness")


if __name__ == "__main__":
    main()
