# -*- coding: utf-8 -*-
"""Tokyo 503 — stage 5: the n8n guards on Actions, moved in batches. Each writes its t2-* key through the ops-state
bridge (from-gh/<key>.json), so the n8n guard reader and the daily summary keep seeing it.

JOB=flow        : port of «حارس التدفق» (izFvCNzYQ9AydBQ4) — inventory (Scripted/Approved/Produced) and published counts
                  against yesterday's (flow-prev): STALL when both froze, PUBLISH-STALL when stock moves but publishing
                  stopped. Reads Supabase live instead of the 04:00 snapshot. Steps aside if flow-prev was written today
                  (a second run the same day would compare today with itself and cry STALL).
JOB=publishable : port of «حارس القابلية للنشر» (Tf0EhXgmBH4Mvl8h) — with the publisher's own rule (publish-rule key):
                  rendered slots the publisher will never pick (BLOCKED), degraded renders held for a re-render,
                  and pre-render slots missing a field the publisher needs (WARN).
JOB=gap         : port of «حارس فجوة الرندر والنشر» (1mGGRkDgtpnTnAzN) — ready-to-publish backlog above 15 = GAP-HIGH.
JOB=morning     : flow + publishable + gap (the scheduled run). DRY_RUN=1 (default) writes nothing.

Batch 2 (2026-09-26) — read Supabase live instead of the n8n slots table or its 12:00 snapshot:
JOB=runway      : port of «حارس مدرج Approved» (wWOyaqtZRAOlWxsm) — Approved without a video / 4 renders a day; under 2 days = RUNWAY-LOW.
JOB=content     : port of «راصد المحتوى المبتور» (Ww7QpjHkf70lksKX) — pre-render slots with a malformed or too-short script/hook/caption/hashtags.
JOB=slots       : port of «حارس اتساق البيانات» (6SNSAnFmFeIhYgpz) — published link without Published, Produced without a video, Scheduled stuck
                  a week (scheduled_at; Supabase has no last_checked). SMC drift / ungoverned are impossible with one store and are dropped.
JOB=midday      : runway + content + slots — 13:30, dispatched by the n8n clock only (a late run after the 14:15 render would read a short runway).
JOB=callback    : port of «حارس وصول الـ callback» (cpxwYUZzhDjGC9q9) — every slot fired today has a video or a released claim.
JOB=voice       : port of «حارس الصوت الفعلي» (E0Bfl1Eo2OfVP3jd) — planned Edge voices (gh:dispatch notes) against the voice the render
                  actually used (gh:render:result notes), with the switch from config/experiments.json like the dispatcher.
JOB=afternoon   : callback + voice — 15:00 by the clock, 16:00 GitHub backup (safe to repeat).

Batch 3 (2026-09-27):
JOB=preflight   : port of «Preflight الإنتاج» (b0zT31Yaio0FV0ff) — Gemini answers, a Gemini image model exists, the store has
                  rows, render.yml is present → PASSED / DEGRADED / BLOCKED in the `latest` key (the guard reader counts on it).
JOB=snapshot    : port of «لقطة Slots» (qxyAfADwQU6NQDIt) — the same compact slots-snapshot shape, now from Supabase; refuses to
                  write a snapshot under half the previous one.
JOB=pulse       : port of «نبض الخط» (uvA74RvMWgzgfOT2) — unpublished count per stage; Scripted+Approved ≥ 30 = WRITER-GATE-CLOSED.
JOB=pullback    : port of «سحب من العلن» (AnxojIbgoKTmw3Qu) — a Quarantined slot with a live published link; PULLBACK-NEEDED
                  fails the run (red = e-mail) after every other job of the group has written its key.
JOB=night       : preflight + snapshot + pulse — 01:30 by the clock, 02:30 GitHub backup (safe to repeat).
JOB=midday      : now runway + content + slots + snapshot + keys + pullback.
JOB=keys        : port of «حارس المفاتيح والوعود» (qOLzAiIwUdfGkvk8) — every slot id an ops_state key points at exists
                  (t2-orphans), and every one-way write claim (approver approval, TikTok/Facebook link) really landed (t2-writecheck).
JOB=render      : port of «حارس تشغيلات GitHub» (TEe1ruub8xdULwKi) — the last render.yml run; a failure within 26 h = RENDER-FAIL.
JOB=verify      : port of «GitHub Verification Guardian» (jIHXduJ0ZVrnEFPZ) — failed runs in this repo over 25 h, except n8n-alert.yml
                  (it fails on purpose to send mail) and manual dry runs. The vault repo is not reachable from here (deploy key only).
JOB=morning     : now flow + publishable + gap + verify + render; JOB=afternoon: callback + voice + render.
JOB=geminiquota : port of «حارس حصة Gemini» (xGn5hvcZ6JRglLiJ) — a one-word call every 4 h with the GitHub key; the first exhaustion
                  of each quota day (resets 10:00 Riyadh) is logged in t2-geminiquota.
JOB=copyright   : port of «تدقيق حقوق النشر» (qnNhmxcKIBRFIqiJ) — Monday: Gemini audits the newest 25 Scripted/Approved scripts,
                  narration first; ✅ only when nothing is found. t2-copyright keeps the report.
JOB=reader      : port of «قارئ الحرّاس» (EsI4OKdAKjcquyd5) — 14:00: judges every key (verdict + freshness window), re-checks
                  t2-slots / t2-orphans accusations on the live table, counts writer-gate days; READER_LIVE=1 files the GitHub
                  Issue, e-mails through n8n-alert and writes guards-latest + Known-Issues to the vault. READER_LIVE=0 (shadow)
                  only writes guards-brief so the brief can be compared with n8n's before n8n's is switched off.
"""
import datetime as dt, json, os, re, urllib.parse
from common import get_slots, sb, S, log, DRY_RUN, _gemini, _req, llm, update_slot, add_history
import pillars
from state import read_state, put_state

RIYADH = dt.timezone(dt.timedelta(hours=3))
NOW = dt.datetime.now(RIYADH)
FORCE = os.environ.get("FORCE", "0") == "1"


def ts(v):
    try:
        d = dt.datetime.fromisoformat(S(v).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None


def payload(ops, key):
    try:
        return json.loads((ops.get(key) or {}).get("payload") or "{}") or {}
    except ValueError:
        return {}


def run_flow(rows, ops):
    prev_row = ops.get("flow-prev") or {}
    if S(prev_row.get("checked_at"))[:10] == NOW.strftime("%Y-%m-%d") and not FORCE:
        log("flow: flow-prev already written today (%s) — steps aside" % S(prev_row.get("checked_at"))); return
    reachable = len(rows) > 0
    inv = sum(1 for r in rows if S(r.get("status")) in ("Scripted", "Approved", "Produced"))
    pub = sum(1 for r in rows if S(r.get("published_url")) and not S(r.get("published_url")).startswith("pending-"))
    meta = sum(1 for r in rows if S(r.get("fb_url")) or S(r.get("ig_url")))   # round 58 #3: the Page / Instagram side
    prev = payload(ops, "flow-prev")
    has_prev = prev.get("inv") is not None and prev.get("pub") is not None
    verdict, notes = "FLOW-OK", []
    if not reachable:
        verdict = "FLOW-UNREACHABLE"
    elif has_prev:
        inv_same, pub_same = inv == int(prev["inv"]), pub == int(prev["pub"])
        # round 58 #3: while Upload-Post refuses for billing, YouTube stands still but the Page and Instagram go on - that is
        # the billing guard's alarm (t2-billing), not a stall. A real stall now reaches the brief (it was needs_action "no").
        meta_moved = prev.get("meta") is None or meta > int(prev["meta"])
        hold = "SUSPENDED" in S((ops.get("t2-billing") or {}).get("verdict"))
        if pub_same and hold and meta_moved:
            verdict = "PUBLISH-BILLING-HOLD"
            notes.append("يوتيوب وتيك توك ينتظرون سداد Upload-Post، وفيسبوك وانستقرام ماشيين (%s فيديو أمس)"
                         % ("+%d" % (meta - int(prev["meta"])) if prev.get("meta") is not None else "؟"))
        elif inv_same and pub_same:
            verdict = "STALL"; notes.append("لا المخزون تحرك ولا المنشور")
        elif pub_same:
            verdict = "PUBLISH-STALL"; notes.append("المخزون يتحرك والنشر واقف منذ أمس")
    log("flow: %s — inventory %d (was %s), published %d (was %s)" % (verdict, inv, prev.get("inv", "-"), pub, prev.get("pub", "-")))
    put_state("t2-flow", verdict, {"inv": inv, "pub": pub, "prev_inv": prev.get("inv", "لا يوجد"), "prev_pub": prev.get("pub", "لا يوجد"),
              "scanned": len(rows), "source": "supabase:slots (live)", "why": notes, "runner": "github-actions guards_ops.py (stage 5)",
              "next": "افحص بالترتيب: آخر تشغيلة للرندر، ثم مخرج كاتب السكربت، ثم مفتاح switch" if verdict in ("STALL", "PUBLISH-STALL") else "",
              "meta": meta, "prev_meta": prev.get("meta", "لا يوجد")},
              needs_action="yes" if verdict in ("STALL", "PUBLISH-STALL") else "no", writer="gh:guard-flow")
    if reachable:
        put_state("flow-prev", "FLOW-SNAPSHOT", {"inv": inv, "pub": pub, "meta": meta}, writer="gh:guard-flow")


def run_publishable(rows, ops):
    t = lambda r, k: S(r.get(k))
    FALLBACK = {"statuses": ["Produced", "Scheduled"], "required": ["video_url", "title_seo", "pillar"], "mustBeEmpty": ["published_url"]}
    rule, source, age = FALLBACK, "fallback", None
    p = payload(ops, "publish-rule")
    if isinstance(p.get("rule"), dict) and isinstance(p["rule"].get("statuses"), list) and isinstance(p["rule"].get("required"), list):
        rule, source = p["rule"], "publisher"
        try:
            c = dt.datetime.strptime(S((ops.get("publish-rule") or {}).get("checked_at"))[:16], "%Y-%m-%d %H:%M").replace(tzinfo=RIYADH)
            age = round((NOW - c).total_seconds() / 3600, 1)
        except ValueError:
            age = None
    required, empty, statuses = rule.get("required") or FALLBACK["required"], rule.get("mustBeEmpty") or FALLBACK["mustBeEmpty"], rule.get("statuses") or FALLBACK["statuses"]
    H = rule.get("holdDegraded")
    held = lambda r: bool(H) and ((t(r, "pillar") in H["fallbackPillars"] and t(r, "visuals_mode") == H["visualsFallback"]) or t(r, "caption_mode") == H["captionFallback"]) \
        and float(r.get("rerender_count") or 0) < H["maxRerenders"]
    unpublished = lambda r: all(not t(r, f) for f in empty)
    blocked, ready, held_list, warn = [], [], [], []
    for r in rows:
        if t(r, "status") in statuses and unpublished(r):
            miss = [f for f in required if not t(r, f)]
            if miss: blocked.append("%s (%s: %s)" % (r["slot_id"], t(r, "status"), " + ".join(miss)))
            elif held(r): held_list.append(r["slot_id"])
            else: ready.append(r["slot_id"])
        elif t(r, "status") in ("Approved", "Scripted") and unpublished(r):
            miss = [f for f in required if f != "video_url" and not t(r, f)]
            if miss: warn.append("%s (%s: %s)" % (r["slot_id"], t(r, "status"), " + ".join(miss)))
    pending = [r["slot_id"] for r in rows if t(r, "published_url").startswith("pending-")]
    verdict = "PUBLISHABLE-UNREACHABLE" if not rows else ("PUBLISHABLE-BLOCKED" if blocked else ("PUBLISHABLE-WARN" if warn else "PUBLISHABLE-OK"))
    log("publishable: %s — ready %d, held %d, blocked %d, warn %d (rule from %s)" % (verdict, len(ready), len(held_list), len(blocked), len(warn), source))
    put_state("t2-publishable", verdict, {"scanned": len(rows), "ready_for_publisher": len(ready), "held_for_rerender": len(held_list), "held": held_list[:25],
              "blocked_after_render": len(blocked), "blocked": blocked[:25], "warn_before_render": len(warn), "warn": warn[:25],
              "upload_post_pending": pending[:10], "rule_source": source, "rule_age_hours": age, "rule": rule,
              "note": "الشرط مقروء من الناشر نفسه — لا انحراف ممكن" if source == "publisher" else "الناشر لم ينشر عقده بعد — الحارس يستعمل نسخته الاحتياطية وقد تنحرف",
              "held_note": "المحجوز = رندر متدنٍ ينتظر إعادة رندر واحدة غداً — سليم، ليس عطلاً",
              "danger": "PUBLISHABLE-BLOCKED يعني فيديو رُندر فعلاً ولن يراه الناشر أبداً — عطل صامت لا يرفع خطأ",
              "runner": "github-actions guards_ops.py (stage 5)"}, writer="gh:guard-publishable")


def run_gap(rows, ops):
    now = dt.datetime.now(dt.timezone.utc)
    ready = [r for r in rows if S(r.get("status")) in ("Produced", "Scheduled") and S(r.get("video_url")) and not S(r.get("published_url"))]
    run_of = lambda r: int((re.search(r"/v-.*-(\d+)/", S(r.get("video_url"))) or [0, 0])[1] or 0)
    fresh = [r for r in ready if run_of(r) >= 87]
    legacy = [r for r in ready if run_of(r) < 87]
    within = lambda v: ts(v) is not None and (now - ts(v)).total_seconds() < 7 * 86400
    pub7 = sum(1 for r in rows if S(r.get("published_url")) and within(r.get("published_at")))
    ren7 = sum(1 for r in rows if S(r.get("video_url")) and within(r.get("render_submitted_at")))
    verdict = "GAP-HIGH" if len(ready) > 15 else "GAP-OK"
    log("gap: %s — backlog %d (new look %d, legacy %d), rendered 7d %d, published 7d %d" % (verdict, len(ready), len(fresh), len(legacy), ren7, pub7))
    put_state("t2-gap", verdict, {"backlog": len(ready), "new_look": len(fresh), "legacy": len(legacy), "legacy_days_to_clear": len(legacy), "limit": 15,
              "rendered_7d": ren7, "published_7d": pub7, "oldest": sorted(S(r["slot_id"]) for r in ready)[:5],
              "note": "GAP-HIGH = الجاهز للنشر تجاوز الحد — النشر لا يلحق الرندر أو تعطّل بلا خطأ",
              "look_note": "الحزمة الجديدة تُنشر نهاراً (ثلاث دفعات)، والمتراكم دفعة واحدة 21:00 — فـ legacy_days_to_clear هو عدد الأيام حتى ينتهي القديم",
              "runner": "github-actions guards_ops.py (stage 5)"},
              needs_action="yes" if verdict == "GAP-HIGH" else "no", writer="gh:guard-gap")


def riyadh_day(v):
    d = ts(v)
    return d.astimezone(RIYADH).strftime("%Y-%m-%d") if d else ""


def run_runway(rows, ops):
    RENDER_PER_DAY, LOW_DAYS = 4, 2
    t = lambda r, k: S(r.get(k))
    approved = [r for r in rows if t(r, "status") == "Approved" and not t(r, "video_url")]
    scripted = [r for r in rows if t(r, "status") == "Scripted"]
    by_p = lambda lst: " · ".join("%s %d" % (p, sum(1 for r in lst if t(r, "pillar") == p)) for p in ("Gaming", "Anime", "Gardening"))
    days = round(len(approved) / RENDER_PER_DAY, 1)
    low = days < LOW_DAYS
    verdict = "RUNWAY-UNREACHABLE" if not rows else ("RUNWAY-LOW" if low else "RUNWAY-OK")
    note = ("طابور Approved يكفي %s يوم فقط (%d سلوت) — الرندر اليومي سيقصر؛ المعتمِد يحتاج Scripted أكثر (%d الآن) أو الكاتب أبطأ من الرندر"
            % (days, len(approved), len(scripted))) if low else ("Approved %d = %s يوم رندر · خلفه Scripted %d" % (len(approved), days, len(scripted)))
    log("runway: %s — approved %d (%s days), scripted %d" % (verdict, len(approved), days, len(scripted)))
    put_state("t2-runway", verdict, {"approved": len(approved), "approved_by_pillar": by_p(approved), "scripted": len(scripted),
              "scripted_by_pillar": by_p(scripted), "days_of_render": days, "render_per_day": RENDER_PER_DAY, "low_threshold_days": LOW_DAYS,
              "note": note, "source": "supabase:slots (live)", "runner": "github-actions guards_ops.py (stage 5)"},
              needs_action="yes" if verdict != "RUNWAY-OK" else "no", writer="gh:guard-runway")


MARKS = (("###", "ترويسات ###"), ("**", "تنسيق **"), ("(00:", "توقيتات مشاهد"))


def marks(script):
    m = [label for tok, label in MARKS if tok in script]
    if script.startswith("إليك"):
        m.append("ديباجة النموذج")
    return m


def run_content(rows, ops):
    raw = lambda r, k: "" if r.get(k) is None else str(r.get(k))
    malformed, truncated = [], []
    for r in rows:
        st = S(r.get("status"))
        if st not in ("Scripted", "Approved", "Produced", "Scheduled") or S(r.get("video_url")) or S(r.get("render_id")):
            continue   # same scope as before: entered production, no render spent on it yet
        m = marks(raw(r, "script"))
        if m:
            malformed.append("%s (%s: %s)" % (r["slot_id"], st, "، ".join(m))); continue
        short = [n for n, k, lim in (("Hook", "hook", 25), ("Script", "script", 150), ("Caption", "caption", 25), ("Hashtags", "hashtags", 25))
                 if len(raw(r, k)) < lim]
        if short:
            truncated.append("%s (%s: %s)" % (r["slot_id"], st, "، ".join(short)))
    verdict = "CONTENT-UNREACHABLE" if not rows else ("CONTENT-MALFORMED" if malformed else ("CONTENT-TRUNCATED" if truncated else "CONTENT-OK"))
    log("content: %s — malformed %d, truncated %d, scanned %d" % (verdict, len(malformed), len(truncated), len(rows)))
    put_state("t2-content", verdict, {"count": len(malformed) + len(truncated), "malformed": len(malformed), "truncated": len(truncated),
              "scanned": len(rows), "snapshot_age_hours": 0, "source": "supabase:slots (live)",
              "thresholds": "Hook 25 · Script 150 · Caption 25 · Hashtags 25 · مشوّه = ### أو ** أو (00: أو يبدأ بـإليك",
              "note": "إبلاغ فقط. المشوّه أخطر من المبتور: التعليق الصوتي سيقرأ تعليمات التصوير",
              "slots": (malformed + truncated)[:25], "runner": "github-actions guards_ops.py (stage 5)"}, writer="gh:guard-content")


def run_slots(rows, ops):
    now = dt.datetime.now(dt.timezone.utc)
    older = lambda v: ts(v) is not None and (now - ts(v)).total_seconds() > 7 * 86400
    hits = []
    for r in rows:
        st = S(r.get("status"))
        if st == "Quarantined":
            continue
        pub, why = S(r.get("published_url")), []
        if pub and not pub.startswith("pending-") and st != "Published":
            why.append("published-url-without-published")   # pending-… is the YouTube upload still in flight (resolved by ytpending)
        if st == "Produced" and not S(r.get("video_url")):
            why.append("produced-without-video")
        if st == "Scheduled" and S(r.get("video_url")) and older(r.get("scheduled_at") or r.get("render_submitted_at")):
            why.append("scheduled-stuck-7d")
        if why:
            hits.append("%s (%s)" % (r["slot_id"], "+".join(why)))
    verdict = "SLOTS-UNREACHABLE" if not rows else ("SLOTS-INCONSISTENT" if hits else "SLOTS-CLEAR")
    log("slots: %s — %d suspects of %d" % (verdict, len(hits), len(rows)))
    put_state("t2-slots", verdict, {"count": len(hits), "drifted": 0, "ungoverned": 0, "ungoverned_slots": [], "scanned": len(rows),
              "snapshot_age_hours": 0, "source": "supabase:slots (live)",
              "checks": "published-url-without-published | produced-without-video | scheduled-stuck-7d (scheduled_at)",
              "dropped": "smc-drift و ungoverned-in-production صارا مستحيلين: الحالة لها مصدر واحد", "slots": hits[:25],
              "runner": "github-actions guards_ops.py (stage 5)"}, writer="gh:guard-slots")


def run_callback(rows, ops):
    today = NOW.strftime("%Y-%m-%d")
    fired = [r for r in rows if riyadh_day(r.get("render_submitted_at")) == today]
    done = [r for r in fired if S(r.get("video_url"))]
    released = [r for r in fired if not S(r.get("video_url")) and not S(r.get("render_id"))]
    missing = [r for r in fired if not S(r.get("video_url")) and S(r.get("render_id"))]
    verdict = "CALLBACK-NORENDER-OK" if not fired else ("CALLBACK-MISSING" if missing else "CALLBACK-OK")
    if not fired:
        note = "لا سلوت أُطلق للرندر اليوم"
    elif missing:
        note = "%d من %d أُطلق ولم يصل فيديو ولا تحرير حجز — راجع تشغيلة render.yml: %s" % (len(missing), len(fired), " , ".join(S(r["slot_id"]) for r in missing))
    else:
        note = "كل ما أُطلق اليوم (%d) وصله فيديو%s" % (len(fired), ("، و%d فشل وتحرّر حجزه" % len(released)) if released else "")
    log("callback: %s — fired %d, video %d, released %d, missing %d" % (verdict, len(fired), len(done), len(released), len(missing)))
    put_state("t2-callbackcheck", verdict, {"date": today, "launched": len(fired), "with_video": len(done),
              "failed_released": [S(r["slot_id"]) for r in released], "missing_callback": ["%s (%s)" % (S(r["slot_id"]), S(r.get("status"))) for r in missing],
              "note": note, "source": "supabase:slots (live) — render.yml يكتب نتيجته بنفسه منذ إطفاء callback n8n",
              "runner": "github-actions guards_ops.py (stage 5)"}, needs_action="yes" if missing else "no", writer="gh:guard-callback")


def run_captions(rows, ops):
    """الدور 22 #1: نسبة تراجع الكاريوكي في رندر اليوم. نصف الرندر أو أكثر بالترجمة الموزونة يعني أن محاذاة الكلمات
    انكسرت (مثل PyAV 19 في 2026-09-30) لا أن فيديو واحداً تعثّر — فيفشل التشغيل (بريد أحمر) في نفس اليوم."""
    today = NOW.strftime("%Y-%m-%d")
    done = [r for r in rows if riyadh_day(r.get("render_submitted_at")) == today and S(r.get("video_url"))]
    weighted = [S(r["slot_id"]) for r in done if S(r.get("caption_mode")) == "weighted"]
    if not done:
        verdict, note = "CAPTIONS-NORENDER-OK", "لا رندر مكتمل اليوم"
    elif len(done) >= 2 and len(weighted) * 2 >= len(done):
        verdict = "CAPTIONS-DEGRADED"
        note = ("%d من %d رندر اليوم رجعت للترجمة الموزونة — محاذاة الكلمات منكسرة غالباً (مكتبة تحدّثت أو CAPTION_ALIGN=off)؛ "
                "راجع خطوة Install caption aligner في render.yml" % (len(weighted), len(done)))
    else:
        verdict, note = "CAPTIONS-OK", "%d من %d بالكاريوكي" % (len(done) - len(weighted), len(done))
    log("captions: %s — rendered today %d, weighted %d" % (verdict, len(done), len(weighted)))
    put_state("t2-captionrate", verdict, {"date": today, "rendered": len(done), "weighted": weighted[:25], "note": note,
              "rule": "نصف رندر اليوم أو أكثر بالترجمة الموزونة (من رندرين فأكثر) = CAPTIONS-DEGRADED",
              "source": "supabase:slots (caption_mode)", "runner": "github-actions guards_ops.py (stage 5)"},
              needs_action="yes" if verdict == "CAPTIONS-DEGRADED" else "no", writer="gh:guard-captions")
    return verdict == "CAPTIONS-DEGRADED"


PILLAR_TARGET = dict(pillars.SPLIT)   # round 31 #3: from config/pillars.json
PILLAR_AR = {"Gaming": "ألعاب", "Anime": "أنمي", "Gardening": "زراعة"}


def pillar_mix(rows, now, days=7, limit=0.10, min_renders=10):
    """Round 25 #4: share of renders per pillar over the last `days` days (render_submitted_at) against 40/30/30.
    Pure. Returns (verdict, counts, shares, drift, line)."""
    since = now - dt.timedelta(days=days)
    counts = dict((p, 0) for p in PILLAR_TARGET)
    for r in rows:
        sub, p = ts(r.get("render_submitted_at")), S(r.get("pillar"))
        if sub is not None and since < sub <= now and p in counts:
            counts[p] += 1
    total = sum(counts.values())
    shares = dict((p, (counts[p] / total) if total else 0.0) for p in counts)
    drift = dict((p, shares[p] - PILLAR_TARGET[p]) for p in counts)
    line = "نسبة الركائز آخر %d أيام (%d رندر): " % (days, total) + "، ".join(
        "%s %d%% (الهدف %d%%)" % (PILLAR_AR[p], round(shares[p] * 100), round(PILLAR_TARGET[p] * 100)) for p in PILLAR_TARGET)
    if total < min_renders:
        verdict = "PILLARMIX-FEW-OK"
    elif any(abs(v) > limit for v in drift.values()):
        verdict = "PILLARMIX-DRIFT"
    else:
        verdict = "PILLARMIX-OK"
    return verdict, counts, shares, drift, line


SETTLE_DAYS = 7   # round 83 #2


def split_since(now, days=SETTLE_DAYS):
    """Round 83 #2: Riyadh midnight of the day the split in config/pillars.json was chosen, if that is under `days` ago."""
    try:
        with open(pillars.PATH, encoding="utf-8") as fh:
            d = dt.date.fromisoformat(S(json.load(fh).get("chosen"))[:10])
    except (OSError, ValueError, TypeError):
        return None
    start = dt.datetime.combine(d, dt.time(0, 0), RIYADH)
    return start if dt.timedelta(0) <= now - start < dt.timedelta(days=days) else None


def mix_settling(rows, now, since, drift, limit=0.10):
    """Round 83 #2: after the owner changes the split, the 7-day window still holds the old mix for a week - on 2026-10-19
    the guard cried DRIFT (Gaming 41%) at 13:31, before a single render had been made under the split chosen that
    morning. Inside the first week the question is whether the renders made since the change move every off-target
    pillar the right way: a short pillar at or above its target share, a long one at or below it. Pure.
    Returns (catching_up, counts since the change)."""
    counts = dict((p, 0) for p in PILLAR_TARGET)
    for r in rows:
        sub, p = ts(r.get("render_submitted_at")), S(r.get("pillar"))
        if sub is not None and since <= sub <= now and p in counts:
            counts[p] += 1
    total = sum(counts.values())
    if not total:
        return True, counts
    for p, d in drift.items():
        share = counts[p] / total
        if (d < -limit and share < PILLAR_TARGET[p]) or (d > limit and share > PILLAR_TARGET[p]):
            return False, counts
    return True, counts


def run_pillarmix(rows, ops):
    """Round 25 #4: daily pillar-mix line for the 14:00 brief (runs in the 13:30 midday group). A pillar more than 10
    points off its target over 7 days is PILLARMIX-DRIFT: the brief puts it on top, but it is not a red run - the writer,
    the seed converter and the dispatcher already steer toward the short pillar; this only shows whether they keep up."""
    verdict, counts, shares, drift, line = pillar_mix(rows, NOW)
    worst = max(drift, key=lambda p: abs(drift[p]))
    settle = None   # round 83 #2: first week after a split change - judged on the renders made since
    if verdict == "PILLARMIX-DRIFT":
        since = split_since(NOW)
        if since is not None:
            ok, since_counts = mix_settling(rows, NOW, since, drift)
            settle = {"since": since.date().isoformat(), "renders_since": since_counts, "catching_up": ok}
            if ok:
                verdict = "PILLARMIX-SETTLING-OK"
    note = line + ("" if verdict != "PILLARMIX-DRIFT" else " — أبعد ركيزة: %s بفرق %+d نقطة" % (PILLAR_AR[worst], round(drift[worst] * 100)))
    if settle:
        note += " — النسبة تغيّرت %s، والرندر من وقتها %s %s" % (settle["since"], "يعوّض" if settle["catching_up"] else "ما يعوّض",
                                                               json.dumps(settle["renders_since"], ensure_ascii=False))
    log("pillarmix: %s — %s" % (verdict, note))
    put_state("t2-pillarmix", verdict, {"counts": counts, "shares": dict((p, round(v, 3)) for p, v in shares.items()),
              "drift": dict((p, round(v, 3)) for p, v in drift.items()), "target": PILLAR_TARGET, "note": note, "settling": settle,
              "rule": "أي ركيزة تبعد أكثر من 10 نقاط عن " + pillars.LABEL + " في آخر 7 أيام (من 10 رندر فأكثر) = PILLARMIX-DRIFT",
              "source": "supabase:slots (render_submitted_at, pillar)", "runner": "github-actions guards_ops.py (round 25)"},
              needs_action="yes" if verdict == "PILLARMIX-DRIFT" else "no", writer="gh:guard-pillarmix")
    return False



def idea_pool(rows, today):
    """Round 26 #3: ideas the writer can use per pillar (same filter as writer.py: Idea, no script/video, hook > 25,
    not a seed, not marked, slot id not older than 60 days) plus seeds waiting for the converter. Pure."""
    ideas, seeds = dict((p, 0) for p in PILLAR_TARGET), dict((p, 0) for p in PILLAR_TARGET)
    for r in rows:
        p, h = S(r.get("pillar")), S(r.get("hook"))
        if p not in ideas or S(r.get("status")) != "Idea" or S(r.get("script")) or S(r.get("video_url")):
            continue
        if "بذرة آلية" in h:
            seeds[p] += 1; continue
        try:
            age = (today - dt.date.fromisoformat(S(r.get("slot_id"))[:10])).days
        except ValueError:
            age = 0
        if len(h) > 25 and not h.startswith("[") and age <= 60:
            ideas[p] += 1
    return ideas, seeds


def run_ideapool(rows, ops):
    """Round 26 #3: the 14:00 brief shows how many ideas each pillar has left. Fewer than 3 = IDEAPOOL-SHORT (top of the
    brief, not a red run): the daily top-up and the evergreen anime seeder refill it, this only shows whether they keep up."""
    ideas, seeds = idea_pool(rows, NOW.date())
    short = [p for p in ideas if ideas[p] < 3]
    verdict = "IDEAPOOL-SHORT" if short else "IDEAPOOL-OK"
    note = "أفكار جاهزة للكاتب: " + "، ".join("%s %d (+%d بذرة)" % (PILLAR_AR[p], ideas[p], seeds[p]) for p in ideas)
    if short:
        note += " — ناقصة: " + "، ".join(PILLAR_AR[p] for p in short)
    log("ideapool: %s — %s" % (verdict, note))
    put_state("t2-ideapool", verdict, {"ideas": ideas, "seeds": seeds, "short": short, "note": note,
              "rule": "أي ركيزة أفكارها الجاهزة أقل من 3 = IDEAPOOL-SHORT", "source": "supabase:slots (status Idea)",
              "runner": "github-actions guards_ops.py (round 26)"},
              needs_action="yes" if short else "no", writer="gh:guard-ideapool")
    return False


PUBLISH_HOURS = (9, 11, 13, 16)   # round 29 #2 · round 98 #2 (from 2026-10-28, was 11/13/16/21): the clock's t503-publish runs (Riyadh hours); the planner reads publisher.hours_for


def pub_plan(rows, now):
    """Round 29 #2: what each of the next four publish runs will take. Round 39 #1: worked out by the publisher's own
    pick() run by run (publisher.simulate) - due videos first, degraded renders held, and the 40/30/30 mix choosing the
    pillar. The old copy here only knew the due order, so on 2026-10-07 the plan said Gaming at 16:00/21:00 while the
    mix published Gardening and Anime. Pure."""
    import publisher
    runs = [dt.datetime(d.year, d.month, d.day, h, 0, tzinfo=RIYADH)
            for d in (now.date() + dt.timedelta(days=i) for i in range(3)) for h in publisher.hours_for(d)]   # round 54 #2
    runs = [g for g in runs if g > now][:4]
    at, extra = render_ahead(rows, now)
    if not extra:
        return publisher.simulate(rows, runs)
    # 2026-12-01: the same loop as publisher.simulate, but the daily render's picks join the pool from RENDER_READY on
    sim, out = [dict(r) for r in rows], []
    for g in runs:
        r, _ = publisher.pick(sim + (extra if g >= at else []), now=g, hour=g.astimezone(RIYADH).hour)
        out.append((g, r))
        if r is not None:
            r["status"], r["published_at"] = "Published", g.astimezone(dt.timezone.utc).isoformat()
    return out


RENDER_START, RENDER_READY = (14, 15), (14, 30)   # the daily render (clock 14:15 Riyadh) and when its videos are in


def render_ahead(rows, now, env=None):
    """2026-12-01: what the next daily render will add before the coming publish runs. The midday guard runs at 13:30,
    before the 14:15 render fills the 16:00 run and the next morning's three, so from 2026-11-24 to 11-30 every brief
    said PUBPLAN-GAP with all four runs empty while 4/4 videos still went out each day (11-30: 4 renders 14:17-14:19,
    16:00 published). The render's own pick (dispatcher.pick) decides which scripts it takes; each one counts as a ready
    video from RENDER_READY. Returns (time, rows); (None, []) when off (PUBPLAN_RENDER=0) or the dispatcher can't load."""
    env = os.environ if env is None else env
    if S(env.get("PUBPLAN_RENDER")) == "0":
        return None, []
    t = now.astimezone(RIYADH)
    day = t.date() if (t.hour, t.minute) < RENDER_START else t.date() + dt.timedelta(days=1)
    at = dt.datetime(day.year, day.month, day.day, RENDER_READY[0], RENDER_READY[1], tzinfo=RIYADH)
    try:
        import dispatcher
        picks = dispatcher.pick([dict(r) for r in rows])
    except Exception as e:  # noqa: BLE001 - the plan still works on what is already rendered
        log("pubplan: render preview skipped (%s)" % str(e)[:160])
        return None, []
    extra = []
    for r in picks:
        if r.get("_rerender"):
            continue   # a re-render replaces a video that is already counted
        x = dict(r, status="Produced", video_url="(render)", _from_render=True)
        x.pop("_rerender", None)
        extra.append(x)
    return at, extra


def run_pubplan(rows, ops):
    """Round 29 #2: the next four publish runs and what each takes. An empty run = PUBPLAN-GAP (top of the brief, not
    a red run) before it happens — on 2026-10-03 the 13:00 run found nothing due and no guard noticed."""
    lines, empty = [], []
    for g, r in pub_plan(rows, NOW):
        day = "" if g.date() == NOW.date() else (" بكرة" if g.date() == NOW.date() + dt.timedelta(days=1) else g.strftime(" %m-%d"))
        t = g.strftime("%H:%M") + day
        if r is None:
            empty.append(t)
            lines.append("%s ← فاضي" % t)
        else:
            lines.append("%s ← %s%s: %s" % (t, "من رندر 14:15 " if r.get("_from_render") else "",
                                            PILLAR_AR.get(S(r.get("pillar")), S(r.get("pillar"))),
                                            (S(r.get("title_seo")) or S(r.get("hook")))[:50]))
    verdict = "PUBPLAN-GAP" if empty else "PUBPLAN-OK"
    note = " · ".join(lines)
    log("pubplan: %s — %s" % (verdict, note))
    put_state("t2-pubplan", verdict, {"plan": lines, "empty": empty, "note": note,
              "rule": "الفيديوهات اللي بيطلعها رندر 14:15 (نفس اختيار الموزّع) تُحسب من 14:30؛ PUBPLAN_RENDER=0 يرجّع القديم · مواعيد النشر 9:00/11:00/13:00/16:00 (من 28 أكتوبر، الدور 98 #2؛ قبلها 11/13/16/21) وفيديو واحد كل موعد، بنفس اختيار الناشر: المستحق أول، ونسبة المحاور (config/pillars.json) لآخر 7 أيام تحدد المحور",
              "runner": "github-actions guards_ops.py (round 29)"},
              needs_action="yes" if empty else "no", writer="gh:guard-pubplan")
    return False


def load_experiments():
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "config", "experiments.json"), encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:  # noqa: BLE001 — same fallback as the dispatcher: unreadable = experiments OFF
        log("experiments.json unreadable (%s) — voice experiment treated as OFF" % e)
        return {}


def history_today(changed_by):
    start = dt.datetime.combine(NOW.date(), dt.time(0, 0), RIYADH).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return sb("GET", "slot_history?select=slot_id,note,changed_at&changed_by=eq.%s&changed_at=gte.%s&order=changed_at.asc" % (changed_by, start)) or []


def note_of(h):
    try:
        return json.loads(h.get("note") or "{}") or {}
    except ValueError:
        return {}


def run_voice(rows, ops):
    today = NOW.strftime("%Y-%m-%d")
    on = S((load_experiments().get("voice_experiment") or {}).get("verdict")).upper() == "ON"
    pillar = {S(r["slot_id"]): S(r.get("pillar")) for r in rows}
    actual = {}
    for h in history_today("gh:render:result"):   # the latest result per slot wins
        actual[S(h["slot_id"])] = S(note_of(h).get("voice"))
    plan = {}
    for h in history_today("gh:dispatch"):
        n = note_of(h)
        if n.get("fired"):
            plan[S(h["slot_id"])] = S(n.get("voice_arm")) or "off"
    is_edge = lambda v: v.startswith("edge:") or v.startswith("edge-")
    planned = [s for s, arm in plan.items() if arm == "edge" and s in actual]
    kept = [s for s in planned if is_edge(actual[s])]
    fell = ["%s → %s" % (s, actual[s]) for s in planned if not is_edge(actual[s])]
    edge = sum(1 for v in actual.values() if is_edge(v))
    by_pillar = {}
    for s, v in actual.items():
        b = by_pillar.setdefault(pillar.get(s) or "?", {"edge": 0, "other": 0})
        b["edge" if is_edge(v) else "other"] += 1
    needs = "no"
    if not on:
        verdict, note = "VOICE-AB-OFF-OK", "التجربة مطفأة — لا فحص"
    elif not actual:
        verdict, note = "VOICE-AB-NORENDER-OK", "لا رندر ناجح اليوم حتى الآن"
    elif not plan:
        verdict, note = "VOICE-AB-NOPLAN-OK", "لا خطة من المرسِل اليوم — الفحص بالعدد فقط: %d Edge من %d" % (edge, len(actual))
    elif planned and not kept:
        verdict, needs = "VOICE-AB-SUSPECT", "yes"
        note = "كل سلوت خُطّط له Edge رجع لصوت Gemini (%s) — Edge يفشل في الرندر؛ راجع خطوة الصوت في سجل التشغيلة" % " , ".join(fell)
    elif fell:
        verdict, note = "VOICE-AB-PARTIAL-OK", "Edge رجع لـGemini في %d من %d (%s) — محسوب على Gemini بفضل تسجيل الصوت الفعلي" % (len(fell), len(planned), " , ".join(fell))
    else:
        verdict, note = "VOICE-AB-OK", "الخطة تطابق الفعلي: %d Edge مخطّط وكلها تكلمت بـEdge · %d Gemini" % (len(kept), len(actual) - edge)
    log("voice: %s — rendered %d, planned edge %d, kept %d" % (verdict, len(actual), len(planned), len(kept)))
    put_state("t2-voicecheck", verdict, {"date": today, "rendered": len(actual), "planned_edge": len(planned), "kept_edge": len(kept),
              "fell_back": fell, "by_pillar": by_pillar, "voices": ["%s → %s" % (s, v) for s, v in actual.items()], "note": note,
              "source": "supabase:slot_history (gh:dispatch + gh:render:result)", "runner": "github-actions guards_ops.py (stage 5)"},
              needs_action=needs, writer="gh:guard-voice")


def run_preflight(rows, ops):
    real = [r for r in rows if not S(r.get("slot_id")).startswith("probe-")]
    try:
        g = "OK" if _gemini("اكتب كلمة واحدة: تم", 0.2, 64, "low") else "FAIL"
    except Exception as e:  # noqa: BLE001 — a dead key is exactly what this check reports
        log("preflight: gemini error %s" % e); g = "FAIL"
    key = os.environ.get("GEMINI_API_KEY", "")
    image_models, im_status = [], 0
    if key:
        im_status, txt = _req("https://generativelanguage.googleapis.com/v1beta/models?pageSize=200", "GET", {"x-goog-api-key": key}, timeout=30)
        if im_status == 200:
            try:
                for m in json.loads(txt).get("models") or []:
                    n = S(m.get("name")).replace("models/", "")
                    if "image" in n and "gemini" in n and "embedding" not in n and "generateContent" in (m.get("supportedGenerationMethods") or []):
                        image_models.append(n)
            except ValueError:
                im_status = 0
    i = ("OK" if image_models else "FAIL") if im_status == 200 else "UNKNOWN"
    # round 46 #2: the text model and its fallback must both be listed, and the fallback must answer - the round-37 switch
    # to the fallback is only worth something if the fallback is alive (the 2026-10-11 scout wrongly said 3.5 Flash left)
    from common import GEMINI_MODEL, GEMINI_FALLBACK
    text_models = {}
    if im_status == 200:
        try:
            listed = {S(m.get("name")).replace("models/", "") for m in (json.loads(txt).get("models") or [])}
            for mname in dict.fromkeys([GEMINI_MODEL[0], GEMINI_FALLBACK]):
                text_models[mname] = "LISTED" if mname in listed else "MISSING"
            if text_models.get(GEMINI_FALLBACK) == "LISTED":
                fc, _ = _req("https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent" % GEMINI_FALLBACK, "POST",
                             {"x-goog-api-key": key, "Content-Type": "application/json"},
                             {"contents": [{"parts": [{"text": "اكتب كلمة واحدة: تم"}]}], "generationConfig": {"maxOutputTokens": 256}}, 60)
                text_models[GEMINI_FALLBACK] = "OK" if fc == 200 else "HTTP %s" % fc
        except Exception as e:  # noqa: BLE001 - the check reports, it never stops the preflight
            log("preflight: text model check failed (%s)" % e)
    tm = "FAIL" if any(v not in ("OK", "LISTED") for v in text_models.values()) else "OK"
    a = "OK" if real else "FAIL"
    h = "OK" if os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".github", "workflows", "render.yml")) else "FAIL"
    verdict = "BLOCKED" if g != "OK" or a != "OK" else ("PASSED" if h == "OK" and i != "FAIL" and tm != "FAIL" else "DEGRADED")
    backlog = sum(1 for r in real if S(r.get("status")) == "Approved")
    published = sum(1 for r in real if S(r.get("published_url")) and not S(r.get("published_url")).startswith("pending-"))
    image = next((n for n in image_models if "flash-image" in n), image_models[0] if image_models else "")
    log("preflight: %s — gemini %s, image %s (%s), store %s (%d rows), github %s" % (verdict, g, i, image or "-", a, len(real), h))
    put_state("latest", verdict, {"gemini": g, "store": a, "github": h, "http_status": 200 if h == "OK" else 0, "image_model": i,
              "image_model_name": image, "text_models": text_models, "rows": len(real), "backlog": backlog, "published": published, "folders": None,
              "store_name": "supabase:slots", "runner": "github-actions guards_ops.py (stage 5)",
              "rule": "Gemini أو المخزن فاشل = BLOCKED · render.yml غائب أو نموذج الصور غائب أو نموذج النص/احتياطه غائب = DEGRADED"},
              needs_action="no" if verdict == "PASSED" else "yes", writer="gh:preflight")


def mal_marks(script):
    m = [tok for tok in ("###", "**", "(00:") if tok in script]
    if script.startswith("إليك"):
        m.append("إليك")
    return m


def run_snapshot(rows, ops):
    raw = lambda r, k: "" if r.get(k) is None else str(r.get(k))
    slots = [{"i": raw(r, "airtable_id"), "s": raw(r, "slot_id"), "st": raw(r, "status"), "sn": raw(r, "status"), "dr": "",
              "pl": raw(r, "pillar"), "pf": raw(r, "platform"), "vid": raw(r, "video_url"), "pub": raw(r, "published_url"),
              "tt": raw(r, "tiktok_url"), "fb": raw(r, "fb_url"), "ti": len(raw(r, "title_seo")), "ha": len(raw(r, "hashtags")),
              "ca": len(raw(r, "caption")), "sc": len(raw(r, "script")), "ho": len(raw(r, "hook")), "mal": mal_marks(raw(r, "script")),
              "rid": raw(r, "render_id"), "rsa": raw(r, "render_submitted_at"), "lea": raw(r, "lease_until"), "sch": raw(r, "scheduled_at"),
              "own": raw(r, "owner"), "ub": raw(r, "updated_by"), "ver": r.get("version"), "att": r.get("publish_attempts"),
              "chk": raw(r, "synced_at")} for r in rows]
    counts = {}
    for s in slots:
        counts[s["st"] or "blank"] = counts.get(s["st"] or "blank", 0) + 1
    try:
        prev_total = int(payload_of(ops.get("slots-snapshot")).get("total") or 0)
    except (ValueError, TypeError):
        prev_total = 0
    floor = prev_total // 2 if prev_total else 0
    if not slots or len(slots) < floor:
        log("snapshot: refused — %d slots against %d before (floor %d)" % (len(slots), prev_total, floor))
        put_state("slots-snapshot-status", "SNAPSHOT-FAIL", {"total": len(slots), "prevTotal": prev_total, "kept": "slots-snapshot",
                  "why": "المخزن فارغ" if not slots else "اللقطة الجديدة أصغر من نصف السابقة — يُشتبه في فقد بيانات"},
                  needs_action="yes", writer="gh:snapshot")
        return
    payload = {"taken_at": NOW.strftime("%Y-%m-%d %H:%M"), "source": "supabase:slots", "total": len(slots), "counts": counts, "slots": slots}
    log("snapshot: %d slots %s" % (len(slots), json.dumps(counts, ensure_ascii=False)))
    put_state("slots-snapshot", "SNAPSHOT-OK", payload, writer="gh:snapshot")
    put_state("slots-snapshot-status", "SNAPSHOT-OK", {"total": len(slots), "prevTotal": prev_total,
              "note": "فرع النجاح يمسح فشلاً سابقاً", "runner": "github-actions guards_ops.py (stage 5)"}, writer="gh:snapshot")


def run_pulse(rows, ops):
    un = [r for r in rows if S(r.get("status")) != "Published"]
    c = lambda st: sum(1 for r in un if S(r.get("status")) == st)
    stock = c("Scripted") + c("Approved")
    verdict = "PULSE-FAIL" if not rows else ("WRITER-GATE-CLOSED" if stock >= 30 else "PULSE-OK")
    log("pulse: %s — idea %d, scripted %d, approved %d, produced %d, scheduled %d" % (verdict, c("Idea"), c("Scripted"), c("Approved"), c("Produced"), c("Scheduled")))
    put_state("t2-pulse", verdict, {"idea": c("Idea"), "scripted": c("Scripted"), "approved": c("Approved"), "produced": c("Produced"),
              "scheduled": c("Scheduled"), "stock": stock, "gate": "30", "unpublished": len(un), "scanned": len(rows),
              "snapshot_age_hours": 0, "source": "supabase:slots (live)", "runner": "github-actions guards_ops.py (stage 5)"},
              writer="gh:guard-pulse")


def run_pullback(rows, ops):
    targets = []
    for r in rows:
        url = S(r.get("published_url"))
        if S(r.get("status")) != "Quarantined" or not url or url.startswith("pending-") or "sealed" in S(r.get("updated_by")):
            continue
        vid = S(r.get("youtube_video_id")) or url.split("?")[0].rstrip("/").split("/")[-1]
        if vid:
            targets.append({"slot": S(r["slot_id"]), "url": url, "vid": vid})
    targets = targets[:10]
    verdict = "PULLBACK-NEEDED" if targets else "PULLBACK-CLEAR"
    log("pullback: %s — %d exposed" % (verdict, len(targets)))
    put_state("t2-pullback", verdict, {"count": len(targets), "targets": targets,
              "rule": "سلوت Quarantined له رابط منشور ولم يُختم — محتوى محجور ما زال ظاهراً",
              "manual": "السحب لا يحدث آلياً — قل لـClaude «اسحبها» ليحوّلها إلى private",
              "danger": "PULLBACK-NEEDED يعني أن محتوى محجوراً ما زال مرئياً للجمهور الآن", "source": "supabase:slots (live)",
              "runner": "github-actions guards_ops.py (stage 5)"}, needs_action="yes" if targets else "no", writer="gh:guard-pullback")
    return bool(targets)


def payload_of(v):
    p = (v or {}).get("payload")
    if isinstance(p, dict):
        return p
    try:
        p = json.loads(p or "{}")
    except (ValueError, TypeError):
        return {}
    return p if isinstance(p, dict) else {}


# legitimate rollbacks: another guard sent the slot back on purpose (hook/script mismatch, render skip, approver duplicate recycle, owner)
# round 49: the approver's own send-backs (invented details, risk quarantine) and Claude's round edits count as deliberate too
ROLLBACK = ("n8n:scriptmatch", "n8n:render:skip", "gh:scriptmatch", "gh:render:skip", "gh:approver:duplicate", "claude:",
            "gh:approver:invented", "gh:approver:risk", "gh:claude-r", "gh:reviewer")   # round 50 #3
ORDER = ["Idea", "Scripted", "Approved", "Produced", "Scheduled", "Published"]


def recent_rollback(slot_id, hours=36):
    """Round 58: the newest deliberate send-back in the slot's recent history ('' if none, or if an approval came after it).
    A later non-status write (text fill, seed hooks) overwrites slots.updated_by, so updated_by alone can hide a real rollback."""
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        rows = sb("GET", "slot_history?select=changed_by,changed_at&slot_id=eq.%s&changed_at=gte.%s&order=changed_at.desc&limit=30"
                  % (slot_id, since)) or []
    except Exception as e:  # noqa: BLE001 - no history means no excuse
        log("  rollback lookup failed for %s: %s" % (slot_id, e))
        return ""
    for h in rows:
        c = S(h.get("changed_by"))
        if c in ("gh:approver", "n8n:approver", "gh:reviewer:ok"):
            return ""   # approved again after the last send-back: the claim stands on its own
        if c.startswith(ROLLBACK):
            return c
    return ""


def run_keys(rows, ops):
    refs, claims = [], []

    def add(key, val):
        if val is None:
            return
        s = str(val).strip()
        if not s or "=" in s or s.startswith("http"):
            return
        s = re.sub(r"\s*\(.*\)\s*$", "", s)
        if len(s) >= 8 and re.search(r"[0-9]", s) and not s.startswith("probe-"):   # round 58: Claude's test renders are not slots
            refs.append((key, s))

    for key, v in ops.items():
        if key == "slots-snapshot":   # data, not claims
            continue
        p, verdict = payload_of(v), S((v or {}).get("verdict"))
        add(key, p.get("slot")); add(key, p.get("airtable"))
        for s in p.get("slots") if isinstance(p.get("slots"), list) else []:
            if isinstance(s, str):
                add(key, s)
        # one-way claims only: a later re-render legitimately undoes an unstick or a pullback
        if key == "t2-approver" and isinstance(p.get("decisions"), list):
            for d in p["decisions"]:
                if isinstance(d, dict) and d.get("slot") and S(d.get("risk")) == "none":
                    add(key, d["slot"]); claims.append((key, S(d["slot"]), "status", "approved"))
        if key == "t2-tiktok" and verdict == "TT-OK" and p.get("airtable"):
            claims.append((key, S(p["airtable"]), "tiktok_url", "nonempty"))
        if key == "t2-facebook" and verdict == "FB-OK" and p.get("airtable"):
            claims.append((key, S(p["airtable"]), "fb_url", "nonempty"))
    by_id = {}
    for r in rows:
        f = {"status": S(r.get("status")), "tiktok_url": S(r.get("tiktok_url")), "fb_url": S(r.get("fb_url")), "by": S(r.get("updated_by"))}
        for ident in (S(r.get("slot_id")), S(r.get("airtable_id"))):
            if ident:
                by_id[ident] = f
    orphans, seen = [], set()
    for key, s in refs:
        if s not in by_id and (key, s) not in seen:
            seen.add((key, s)); orphans.append("%s → %s" % (key, s))
    mismatches, rollbacks, verified = [], [], 0
    for key, s, field, expect in claims:
        f = by_id.get(s)
        if not f:
            continue   # a missing slot is the orphan check's business
        verified += 1
        if expect == "approved":
            bad = (ORDER.index(f["status"]) if f["status"] in ORDER else -1) < ORDER.index("Approved")
            why = "ادّعى الاعتماد والحالة %s" % (f["status"] or "فارغة")
        else:
            bad = not f[field]
            why = "ادّعى كتابة %s والحقل فارغ" % field
        by = f["by"]
        if bad and not by.startswith(ROLLBACK):
            by = recent_rollback(s) or by   # round 58
        if bad and by.startswith(ROLLBACK):
            rollbacks.append("%s ← %s" % (s, by))
        elif bad:
            mismatches.append("%s → %s: %s" % (key, s, why))
    checked = len({s for _, s in refs} | {c[1] for c in claims})
    reach = bool(rows) and bool(ops)
    verdict = "ORPHAN-CHECK-UNREACHABLE" if not reach else ("ORPHAN-KEYS" if orphans else "KEYS-OK")
    wverdict = "WRITE-CHECK-UNREACHABLE" if not reach else ("WRITE-MISMATCH" if mismatches else "WRITE-OK")
    log("keys: %s (%d refs checked, %d orphans) · %s (%d claimed, %d verified, %d mismatches, %d rollbacks)"
        % (verdict, checked, len(orphans), wverdict, len(claims), verified, len(mismatches), len(rollbacks)))
    for line in orphans[:10] + mismatches[:10] + rollbacks[:10]:
        log("  · " + line)
    put_state("t2-orphans", verdict, {"checked": checked, "orphans": orphans[:30], "source": "supabase:slots (live)",
              "note": "مفتاح حالة يشير إلى سلوت غير موجود في slots — إما السجل حُذف أو السلسلة عملت على معرّف لم يُحفظ",
              "runner": "github-actions guards_ops.py (stage 5)"}, needs_action="yes" if orphans else "no", writer="gh:guard-keys")
    put_state("t2-writecheck", wverdict, {"claimed": len(claims), "verified": verified, "mismatches": mismatches[:30],
              "legit_rollbacks": rollbacks[:30], "not_yet_visible": [], "source": "supabase:slots (live)",
              "rule": "يقارن ما ادّعت العقدة أنها كتبته بما في slots فعلاً — عقدة تعلن نجاحاً وهي فاشلة تُكشف هنا",
              "scope": "الادّعاءات أحادية الاتجاه فقط: اعتماد المعتمِد، وروابط تيك توك وفيسبوك. التراجع المتعمّد من حارس آخر يُسجّل ولا يُعدّ مخالفة",
              "runner": "github-actions guards_ops.py (stage 5)"}, needs_action="yes" if mismatches else "no", writer="gh:guard-keys")


def gh_api(path):
    code, txt = _req("https://api.github.com/repos/%s/%s" % (os.environ.get("GITHUB_REPOSITORY", "Tokyo503/tokyo-video-render"), path), "GET",
                     {"Authorization": "Bearer " + os.environ.get("GH_TOKEN", ""), "Accept": "application/vnd.github+json"}, timeout=30)
    try:
        return code, (json.loads(txt) if code == 200 else {})
    except ValueError:
        return code, {}


def act_runs(since, fetch=None):
    """2026-12-18: on the free cloud runner (ACT_QUEUE=1) GitHub Actions runs are all "not started" (billing lock), so
    t2-render / t2-verify read the finished act_queue rows instead, shaped like Actions runs. None = the read failed."""
    try:
        rows = (fetch or sb)("GET", "act_queue?select=id,at,workflow,event,payload,rc,note&finished_at=not.is.null&at=gte.%s"
                             "&order=at.desc&limit=500" % since)
    except Exception as e:  # noqa: BLE001
        log("act_queue read failed: %s" % e)
        return None
    if not isinstance(rows, list):
        return None
    out = []
    for r in rows:
        pl = r.get("payload") if isinstance(r.get("payload"), dict) else {}
        wf = S(r.get("workflow")) or ("render.yml" if S(pl.get("action")) == "render" else "dispatch-" + (S(pl.get("action")) or "unknown"))
        dry = S(r.get("event")) == "workflow_dispatch" and S((pl.get("inputs") or {}).get("dry_run")) == "1"
        # each render is its own slot, so its run name carries the slot: a later good render of the same slot heals it
        cp = pl.get("client_payload") if isinstance(pl.get("client_payload"), dict) else (pl.get("inputs") or {})
        name = wf + (":" + S(cp.get("slot_id")) if wf == "render.yml" and S(cp.get("slot_id")) else "")
        out.append({"path": ".github/workflows/" + wf, "name": name, "conclusion": "success" if r.get("rc") == 0 else "failure",
                    "created_at": S(r.get("at")), "html_url": "act_queue #%s" % r.get("id"), "run_number": r.get("id"),
                    "event": S(r.get("event")), "display_title": wf + (" (dry)" if dry else ""), "note": S(r.get("note"))})
    return out


def on_act():
    return os.environ.get("ACT_QUEUE") == "1"


def run_render(rows, ops):
    if on_act():   # 2026-12-18: the free cloud runner's own record, not the locked Actions
        act = act_runs((dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ"))
        runs = None if act is None else [r for r in act if r["path"].endswith("/render.yml")][:1]
    else:
        code, body = gh_api("actions/workflows/render.yml/runs?per_page=1")
        runs = body.get("workflow_runs") if code == 200 else None
    run = runs[0] if runs else None
    age = None
    if run and run.get("created_at"):
        age = (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(S(run["created_at"]).replace("Z", "+00:00"))).total_seconds() / 3600
    fresh = age is not None and age <= 26
    verdict = ("RENDER-UNREACHABLE" if runs is None else "RENDER-NO-RUNS" if not run
               else "RENDER-FAIL" if run.get("conclusion") == "failure" and fresh else "RENDER-OK")
    log("render: %s — run %s %s (%s h ago)" % (verdict, run and run.get("run_number"), run and run.get("conclusion"), age is None and "?" or round(age)))
    put_state("t2-render", verdict, {"run": run and run.get("run_number"), "conclusion": run and run.get("conclusion"),
              "created_at": run and run.get("created_at"), "age_hours": None if age is None else round(age),
              "freshness": "FRESH" if fresh else "STALE", "url": run and run.get("html_url") or "",
              "note": "الإنذار مشروط بأن يكون الفشل خلال 26 ساعة — فشل قديم مجمّد لا يُنذر. عند الفشل يبقى السلوت Scripted ويُعاد التقاطه",
              "runner": ("act_queue (free cloud runner)" if on_act() else "github-actions") + " guards_ops.py (stage 5)"}, needs_action="yes" if verdict != "RENDER-OK" else "no", writer="gh:guard-render")
    # round 36 #5: length watch - the learner found the TikTok hold falls past ~27 s and the best band is 22-24 s; the
    # narrator now caps the normal arm at 52 words (~22-23 s of voice), so a render over 25 s in the last 26 h is flagged
    now = dt.datetime.now(dt.timezone.utc)
    recent, long_ = [], []
    for r in rows or []:
        try:
            when = dt.datetime.fromisoformat(S(r.get("render_submitted_at")).replace("Z", "+00:00"))
            secs = float(S(r.get("duration_sec")) or 0)
        except (ValueError, TypeError):
            continue
        if secs <= 0 or (now - when).total_seconds() > 26 * 3600:
            continue
        recent.append(secs)
        if secs > 25:
            long_.append("%s %.1fs %s" % (S(r.get("slot_id")), secs, S(r.get("voice"))))
    lverdict = "LENGTH-LONG" if long_ else "LENGTH-OK"
    log("length: %s - %d renders in 26 h, %d over 25 s" % (lverdict, len(recent), len(long_)))
    put_state("t2-length", lverdict, {"renders_26h": len(recent), "max_sec": max(recent) if recent else None,
              "over_25s": long_[:10], "rule": "رندر أطول من 25 ثانية خلال آخر 26 ساعة = LENGTH-LONG (الأفضل 22-24، والاحتفاظ يطيح بعد 27)",
              "runner": "github-actions guards_ops.py (round 36 #5)"}, needs_action="no", writer="gh:guard-length")
    # round 53 #3: the on-screen hook the dispatcher actually sent (the "hook" in its gh:dispatch notes, last 26 h) must never
    # carry a writer note («ملاحظة من المعتمِد/المراجع») - on 2026-10-12 one video was rendered with the whole note on screen
    try:
        since = (now - dt.timedelta(hours=26)).strftime("%Y-%m-%dT%H:%M:%SZ")
        notes = sb("GET", "slot_history?select=slot_id,note&changed_by=eq.gh:dispatch&changed_at=gte.%s&limit=200" % since) or []
        sent, leaks = 0, []
        for h in notes if isinstance(notes, list) else []:
            try:
                d = json.loads(S(h.get("note")) or "{}")
            except ValueError:
                continue
            if not isinstance(d, dict) or "hook" not in d:
                continue
            sent += 1
            if re.search(r"(ملاحظة|تنبيه)[^:]{0,30}:", S(d.get("hook"))):
                leaks.append(S(h.get("slot_id")))
        hverdict = "HOOKNOTE-LEAK" if leaks else "HOOKNOTE-OK"
        log("hooknote: %s - %d hooks sent in 26 h, %d with a note" % (hverdict, sent, len(leaks)))
        put_state("t2-hooknote", hverdict, {"checked_26h": sent, "leaks": leaks[:10],
                  "rule": "خطّاف الشاشة اللي أرسله الموزّع آخر 26 ساعة ما يحمل ملاحظة للكاتب (ملاحظة من المعتمِد/المراجع)",
                  "runner": "github-actions guards_ops.py (round 53 #3)"}, needs_action="yes" if leaks else "no", writer="gh:guard-hooknote")
    except Exception as e:  # noqa: BLE001 - the other render checks already ran
        log("hooknote check skipped: %s" % e)


# الدور 22 #7: تشغيلات تفشل عمداً لترسل البريد — إنذارها يصل بنفسه وبمفتاحه، فعدّها «أعطال» يضاعف الإنذار.
DELIBERATE = (".github/workflows/n8n-alert.yml", ".github/workflows/guards.yml", ".github/workflows/agent-guards-ops.yml")
# round 31 #7: Claude's own read / write tooling - a failed read or a refused patch is Claude's to look at, not a
# production fault, so it does not turn t2-verify red (a failed publish / render / guard still does)
CLAUDE_TOOLS = (".github/workflows/claude-read.yml", ".github/workflows/claude-patch.yml")


# 2026-12-18: failures whose cause is a key or setting only the owner can give. They stay listed (owner_wait) but no longer
# count as new faults every day; the guard that owns each cause (t2-ytauth, t2-ghprivacy, ...) keeps its own alarm.
# Rollback: VERIFY_OWNER_WAIT=0.
OWNER_WAIT = (
    (r"YTAUTH-FAIL|invalid_client", "ربط يوتيوب: YT_CLIENT_ID / YT_CLIENT_SECRET من TV client 1 (t2-ytauth)"),
    (r"VAULT_DEPLOY_KEY missing", "مفتاح VAULT_DEPLOY_KEY غير مضاف (اختياري، يصنعه المالك)"),
    (r"GH_ADMIN_TOKEN missing", "GH_ADMIN_TOKEN غير مضاف عمداً (t2-ghprivacy)"),
    (r"GEMINI-BUDGET-LOW", "تقدير رصيد Gemini المدفوع منخفض؛ النص على المفتاح المجاني (t2-gemini-budget)"),
)


def owner_wait(run):
    """The Arabic reason when this failed run waits on the owner, else None."""
    if os.environ.get("VERIFY_OWNER_WAIT", "1") == "0":
        return None
    note = S(run.get("note"))
    return next((why for pat, why in OWNER_WAIT if re.search(pat, note)), None)


def run_verify(rows, ops):
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=25)).strftime("%Y-%m-%dT%H:%M:%SZ")
    act = act_runs(since) if on_act() else None   # 2026-12-18: the free cloud runner's own record
    if on_act():
        ok = act is not None
        all_runs = [r for r in act or [] if r["conclusion"] == "failure"]
    else:
        code, body = gh_api("actions/runs?status=failure&per_page=50&created=%3E%3D" + since)
        ok = code == 200 and isinstance(body.get("total_count"), int)
        all_runs = body.get("workflow_runs") or [] if ok else []
    dry = lambda r: r.get("event") == "workflow_dispatch" and "(dry)" in S(r.get("display_title"))
    failed = [r for r in all_runs if r.get("path") not in DELIBERATE + CLAUDE_TOOLS and not dry(r)]
    # round 36 #3: a failure that a later successful run of the same workflow + run name has already healed is history,
    # not a fault (2026-10-06: two slim-runner stalls and a first-run audit failure kept the brief red for a day after
    # their reruns had passed). render.yml is never healed this way - each render is a different slot.
    wins = {}
    for p in sorted({S(r.get("path")) for r in failed if on_act() or S(r.get("path")) != ".github/workflows/render.yml"}):
        if on_act():
            wins[p] = [r for r in act or [] if r["path"] == p and r["conclusion"] == "success"]
            continue
        c2, b2 = gh_api("actions/workflows/%s/runs?status=success&per_page=50&created=%%3E%%3D%s" % (p.rsplit("/", 1)[-1], since))
        wins[p] = (b2.get("workflow_runs") or []) if c2 == 200 else []
    healed = [r for r in failed if any(S(w.get("name")) == S(r.get("name")) and S(w.get("created_at")) > S(r.get("created_at"))
                                       for w in wins.get(S(r.get("path")), []))]
    waiting = [r for r in failed if r not in healed and owner_wait(r)]
    real = [r for r in failed if r not in healed and r not in waiting]
    verdict = "VERIFY-FAIL" if not ok else ("VERIFY-RUNS-FAILED" if real else ("VERIFY-OWNER-WAIT" if waiting else "VERIFY-OK"))
    log("verify: %s — %s real failures in 25 h (%d alert mails, %d dry runs ignored)" % (verdict, len(real) if ok else "??",
        sum(1 for r in all_runs if r.get("path") in DELIBERATE), sum(1 for r in all_runs if dry(r))))
    put_state("t2-verify", verdict, {"vault_failures": None, "render_failures": len(real) if ok else "??",
              "alert_emails_sent": sum(1 for r in all_runs if r.get("path") in DELIBERATE), "dry_runs_ignored": sum(1 for r in all_runs if dry(r)),
              "window_hours": 25, "healed": ["%s %s" % (S(r.get("name")), S(r.get("html_url"))) for r in healed][:30], "runs": ["%s %s" % (S(r.get("name")), S(r.get("html_url"))) for r in real][:30],
              "owner_wait": sorted({"%s — %s" % (S(r.get("name")), owner_wait(r)) for r in waiting}), "owner_wait_runs": len(waiting),
              "excluded": "n8n-alert.yml — يفشل عمداً ليرسل البريد؛ والتشغيل التجريبي اليدوي (dry) لأنه لا يكتب شيئاً",
              "vault": "مستودع Tokyo503/Tokyo503 لا يُفحص من هنا (مفتاح نشر فقط، بلا صلاحية Actions)",
              "principle": "VERIFY-FAIL يعني أن الفحص لم يُنفَّذ — وهذا ليس طمأنة", "runner": ("act_queue (free cloud runner)" if on_act() else "github-actions") + " guards_ops.py (stage 5)"},
              needs_action="yes" if verdict in ("VERIFY-FAIL", "VERIFY-RUNS-FAILED") else "no", writer="gh:guard-verify")


GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/gemini-3-flash-preview:generateContent"


def probe_target():
    """(url, key, key name). 2026-11-29: in free text mode the agents write on GEMINI_FREE_API_KEY with the free model;
    the probe checked only the paid key, so a 402 on the free key (prepay spent) went unseen for a day."""
    import free_llm
    if free_llm.on() and os.environ.get("GEMINI_FREE_API_KEY", "").strip():
        model = free_llm.gemini_model("gemini-3-flash-preview")
        return (GEMINI_URL.replace("gemini-3-flash-preview", model), os.environ["GEMINI_FREE_API_KEY"].strip(),
                "GEMINI_FREE_API_KEY (%s) - the key the writer, approver and narrator use in free mode" % model)
    return GEMINI_URL, os.environ.get("GEMINI_API_KEY", ""), "GEMINI_API_KEY (GitHub — the key the writer, approver and narrator use)"


def gemini_raw(prompt, temperature):
    """One direct Gemini call (key in a header) → (http code, text, first 300 chars of the raw reply)."""
    body = {"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"temperature": temperature, "maxOutputTokens": 8192}}
    url, key, _ = probe_target()
    try:
        code, txt = _req(url, "POST", {"Content-Type": "application/json", "x-goog-api-key": key}, body, timeout=120)
    except Exception as e:  # noqa: BLE001 — a network error is a probe result like any other
        return 0, "", str(e)[:300]
    text = ""
    if code == 200:
        try:
            cand = json.loads(txt)["candidates"][0]
            text = "".join(p.get("text", "") for p in cand["content"]["parts"] if not p.get("thought")).strip()
        except (ValueError, KeyError, IndexError, TypeError):
            text = ""
    return code, text, txt[:300]


def run_geminiquota(rows, ops):
    code, text, raw = gemini_raw("أجب بكلمة واحدة: جاهز", 0)
    exhausted = not text and (code in (402, 429) or bool(re.search(r"payment|quota|resource.?exhausted", raw, re.I)))
    retired = code == 404   # round 37 #1: the preview model was shut down - agents and render fall back on their own
    other = not text and not exhausted and not retired
    stamp, qday = NOW.strftime("%Y-%m-%d %H:%M"), (NOW - dt.timedelta(hours=10)).strftime("%Y-%m-%d")   # the quota day resets 10:00 Riyadh
    prev = payload_of(ops.get("t2-geminiquota"))
    days = prev.get("log") if isinstance(prev.get("log"), list) else []
    if not days or not isinstance(days[-1], dict) or days[-1].get("day") != qday:
        days.append({"day": qday, "first_exhausted_at": None, "probes": []})
    today = days[-1]
    today.setdefault("probes", []).append(stamp[11:] + ("✗" if exhausted else "?" if other else "✓"))
    if exhausted and not today.get("first_exhausted_at"):
        today["first_exhausted_at"] = stamp
    verdict = "GEMINI-MODEL-RETIRED" if retired else ("GEMINIQUOTA-EXHAUSTED" if exhausted else ("GEMINIQUOTA-ERROR" if other else "GEMINIQUOTA-OK"))
    log("geminiquota: %s — HTTP %s%s" % (verdict, code, "" if text else " " + raw[:120]))
    put_state("t2-geminiquota", verdict, {"exhausted": exhausted, "http": code, "error": None if text else raw[:120], "last_probe": stamp,
              "quota_day": qday, "log": days[-7:], "key": probe_target()[2],
              "note": "نسخة Gemini التجريبية انوقفت (HTTP 404) — الوكلاء والرندر تحولوا لحالهم للنسخة الثابتة، وClaude يثبّت البديل" if retired else ("حصة Gemini نفدت — الكاتب/المعتمِد/المنطوق تفشل حتى 10:00" if exhausted else ("Gemini يرد بخطأ غير الحصة" if other else "Gemini متاح")),
              "runner": "github-actions guards_ops.py (stage 5)"}, needs_action="yes" if (exhausted or other or retired) else "no", writer="gh:guard-geminiquota")


COPYRIGHT_PROMPT = """أنت مدقّق امتثال لحقوق النشر في قناة محتوى عربية على TikTok وYouTube.

حقيقة الإنتاج — اقرأها قبل أي حكم:
كل فيديو يُرندَر آلياً بطريقة واحدة ثابتة: تعليق صوتي مولّد فوق صور أصلية مولّدة بالذكاء الاصطناعي (للأنمي والألعاب) أو لقطات ستوك مرخّصة (للزراعة)، مع نص على الشاشة. المولّد لا يستطيع أصلاً عرض أي لقطة من أنمي أو لعبة أو فيلم — لا يوجد مسار لذلك. فالخطر ليس في موضوع السكربت بل في ما يطلب السكربت نفسه عرضه أو يعد به.

تحت هذا السطر صفوف خطة محتوى. كل صف يحتوي سكربت فيديو ووصفاً وعنواناً.

مهمتك: ارصد الصفوف التي **توجّه صراحةً** إلى عرض مواد مرئية محمية بحقوق النشر لا يملكها صاحب القناة، أو لا تُفهم إلا برؤيتها.

مؤشرات الخطر (أمثلة لا حصر):
- جملة توجّه المشاهد أو الإنتاج إلى لقطة أو مشهد من عمل محمي («شوفوا هذا المشهد»، «اللقطة اللي قدامكم»، «عرض لقطة الذروة»، «مونتاج سريع لمشاهد»)
- طلب عرض سينماتيك أو تريلر أو مادة ترويجية رسمية من الناشر
- ذكر جودة مثل 4K أو إعادة بطيئة مقترنة بمحتوى طرف ثالث
- استخدام موسيقى أو أغانٍ مسمّاة مملوكة لجهة أخرى

وارصد أيضاً: **وعود لا يمكن الوفاء بها آلياً** — مثل «اكتب كلمة كذا وبرسلك الرابط» — لأن لا بشر في حلقة النشر.

**ليس خطراً أبداً** — وهذا ثلثا محتوى القناة:
- سكربت عن أنمي مسمّى يُروى بالكلام: قصة، رأي، مقارنة، ترتيب، تحليل شخصية، خبر موسم. ذكر اسم الأنمي وشخصياته وأحداثه تعليق مشروع والتنفيذ صور أصلية.
- سكربت عن لعبة تجارية مسمّاة، ولو وصف جلسة لعب أو ثغرة أو فخاخاً أو استعراض قدرات — طالما لا يطلب سينماتيكاً رسمياً أو تريلراً.
- رسوم أو صور أصلية أو مولّدة، تحليل نصي، تغطية أخبار، زراعة منزلية، أو وصف بلا عرض بصري.

**قاعدة حاسمة — العبرة بما يصل للمشاهد:**
- احكم على «المنطوق» أولاً، ثم العنوان والكابشن والنص على الشاشة. السكربت مرجع سياقي طويل لا يُنطق كله: إن كان المنطوق موجوداً وخالياً من التوجيه فالصف سليم ولو ورد في السكربت ما يوهم بغير ذلك.
- وصف تجربة أو حدث بصيغة سردية ليس توجيهاً: «تشوف خطتك تتنفذ قدام عينك»، «تشوف أصحابك ينذبحون قدام عينك»، «شاهد البطل أصحابه يموتون»، «استمتع برؤية الزحمة تتبخر». هذا كلام يصف ما يعيشه اللاعب أو الشخصية ولا يطلب عرض لقطة — لا ترصده.
- لا ترصد إلا جملة **تأمر المشاهد أو المونتاج** بعرض لقطة أو مشهد محدد من العمل («شوفوا المشهد هذا»، «ركّزوا في اللقطة»، «اللقطة اللي قدامكم»). عند الشك: سليم.

المخرج:
- سطر عنوان مع إيموجي وعدد الصفوف المرصودة من إجمالي المفحوصة.
- لكل صف مرصود: Slot ID + درجة الخطر (عالٍ/متوسط) + سطر واحد يشرح السبب بإيجاز.
- لا تقتبس السكربت حرفياً — اشرح بأسلوبك وبأقل من 15 كلمة.
- إن لم يُرصد شيء: اكتب سطراً واحداً «✅ ما فيه مخاطر حقوق في الصفوف المقبلة في الطابور» ولا تزد.
- إن كانت البيانات فارغة تماماً: اكتب «✅ لا سكربت جديد منذ الأسبوع الماضي — لا شيء ليُدقّق».
- ممنوع منعاً باتاً استخدام الرمز ✅ إن رصدت أي مخالفة — هذا الرمز يعني السلامة التامة وحدها وتُبنى عليه قرارات آلية.
- بالعربية الخليجية، بلا مقدمات أو خواتيم، بلا headers أو جداول.

لا تخترع Slot ID غير موجود في البيانات.

البيانات:
{block}"""


def copyright_review(top, text):
    """الدور 22 #5: المدقق رصد شيئاً — المعتمِد يعيد الحكم بقواعده على الصفوف المرصودة وحدها. ما يراه سليماً يُبرّأ،
    وما خطره الوحيد توجيه مشاهدة في منطوق لم يُرندر بعد يُعاد صياغته، وما يتفق عليه الاثنان وحده يصل إليك.
    فشل الرأي الثاني = يبقى تقرير المدقق كما هو."""
    import approver
    flagged = [r for r in top if S(r.get("slot_id")) and S(r.get("slot_id")) in text]
    if not flagged:
        return None
    block = "\n\n---\n\n".join(
        "SLOT: %s\nالعنوان: %s || المنطوق (يُقال حرفياً في الفيديو): %s || السكربت: %s || الكابشن: %s || النص المرئي: %s"
        % (r["slot_id"], S(r.get("title_seo")), S(r.get("narration"))[:600], S(r.get("script"))[:2000],
           S(r.get("caption"))[:300], S(r.get("onscreen_text"))[:200]) for r in flagged)
    try:
        txt, _ = llm(approver.PROMPT.format(recent="(لا شيء)", block=block), temperature=0, max_tokens=24576, timeout=240)
        parsed = json.loads(txt.replace("```json", "").replace("```", "").strip())
        by_id = {S(p.get("slot")): p for p in parsed if isinstance(p, dict)}
    except Exception as e:  # noqa: BLE001 — no second opinion: the audit report stands as it is
        log("copyright: second opinion failed (%s)" % e)
        return None
    cleared, rephrased, confirmed = [], [], []
    for r in flagged:
        sid = S(r["slot_id"])
        p = by_id.get(sid) or {}
        risk = S(p.get("risk")).lower()
        if risk == "none":
            cleared.append(sid); continue
        fx = approver.fixed_narration(r, p) if risk else ""
        if fx and not S(r.get("video_url")):
            v = int(r.get("version") or 0) + 1
            update_slot(sid, {"narration": fx, "updated_by": "gh:approver:rephrased", "version": v})
            add_history([{"slot_id": sid, "status": S(r.get("status")), "changed_by": "gh:approver:rephrased",
                          "note": ("المدقق الأسبوعي: أُعيدت صياغة توجيه المشاهدة — " + S(p.get("reason")))[:120]}])
            rephrased.append(sid); continue
        confirmed.append({"slot": sid, "reason": S(p.get("reason")) or "لم يحكم عليه المعتمِد"})
    return {"flagged": len(flagged), "cleared": cleared, "rephrased": rephrased, "confirmed": confirmed}


def run_copyright(rows, ops):
    recs = [r for r in rows if S(r.get("status")) in ("Scripted", "Approved") and len(S(r.get("script"))) > 100]
    recs.sort(key=lambda r: (S(r.get("synced_at")), S(r.get("slot_id"))), reverse=True)
    top = recs[:25]
    with_narr = sum(1 for r in top if len(S(r.get("narration"))) > 60)
    block = "\n\n---\n\n".join("\n".join([
        "Slot ID: " + (S(r.get("slot_id")) or "-"), "Status: " + (S(r.get("status")) or "-"),
        "المنطوق (يُقال حرفياً في الفيديو — احكم عليه أولاً): " + (S(r.get("narration")) if len(S(r.get("narration"))) > 60 else "(لم يُكتب بعد — احكم على السكربت)")[:700],
        "Title: " + (S(r.get("title_seo")) or "-"), "On-screen: " + (S(r.get("onscreen_text")) or "-")[:300],
        "Caption: " + (S(r.get("caption")) or "-")[:400], "Script (مرجع سياقي، قد لا يُنطق كله): " + (S(r.get("script")) or "-")[:2000]]) for r in top)
    text, provider = "", ""
    if top:
        code, text, raw = gemini_raw(COPYRIGHT_PROMPT.replace("{block}", block), 0)
        provider = "gemini" if text else ""
        if not text:
            log("copyright: gemini HTTP %s — falling back to the provider chain" % code)
            try:
                text, provider = llm(COPYRIGHT_PROMPT.replace("{block}", block), temperature=0, max_tokens=2048)
                text = S(text)
            except RuntimeError as e:
                log("copyright: provider chain failed: %s" % e)
    verdict = ("COPYRIGHT-UNREACHABLE" if not rows else "COPYRIGHT-NO-DATA" if not top else "COPYRIGHT-DEGRADED" if len(text) <= 10
               else "COPYRIGHT-CLEAR" if "✅" in text else "COPYRIGHT-FOUND")
    log("copyright: %s — %d audited (%d with narration) of %d in the queue, via %s" % (verdict, len(top), with_narr, len(recs), provider or "-"))
    for line in text.splitlines()[:12]:
        log("  | " + line)
    review = copyright_review(top, text) if verdict == "COPYRIGHT-FOUND" else None
    if review is not None:
        log("copyright: second opinion %s" % json.dumps(review, ensure_ascii=False)[:400])
        if not review["confirmed"]:
            verdict = "COPYRIGHT-REVIEWED-CLEAR"
    put_state("t2-copyright", verdict, {"audited": len(top), "with_narration": with_narr, "queue": len(recs), "provider": provider,
              "store": "supabase:slots", "scope": "كل طابور Scripted/Approved ذي سكربت، سقف 25 الأحدث؛ الحكم على المنطوق أولاً",
              "warning": "COPYRIGHT-DEGRADED يعني أن السكربتات ستدخل الرندر بلا تدقيق", "report": text[:1500], "review": review,
              "runner": "github-actions guards_ops.py (stage 5)"},
              needs_action="no" if verdict in ("COPYRIGHT-CLEAR", "COPYRIGHT-NO-DATA", "COPYRIGHT-REVIEWED-CLEAR") else "yes", writer="gh:guard-copyright")


# ---------------- reader: one daily brief from every guard key (port of n8n EsI4OKdAKjcquyd5) ----------------
READER_LIVE = os.environ.get("READER_LIVE", "0") == "1"   # 0 = shadow: compute + write guards-brief only
R_OK_SUFFIX = ("-OK", "-CLEAR", "-IDLE")
R_OK_EXACT = {"PASSED", "ALL-ALIVE", "ALIVE", "MISS", "WRITER-GATE-CLOSED", "APPROVER-RAN", "TT-QUEUED", "FB-QUEUED", "RULE-PUBLISHED"}
# config / retired keys are not judged and are not heartbeats
R_SKIP = {"flow-prev", "switch", "learn-latest", "t2-digest", "t2-ghprivacy", "t2-engine", "publish-rule", "mirror-fieldmap",
          "caption-experiment", "voice-experiment", "publish-night-via-uploadpost", "t2-gate", "gh-audit", "writer-gate-streak",
          "t2-mirror", "t2-textbackfill", "t2-games-import", "t2-quotareset", "t2-ytquota", "guards-brief",
          # 2026-10-16: one-off checks written once by a manual run - not heartbeats (t2-ytaudit was named a stalled
          # heartbeat every day from 2026-10-14, eight days after round 34's one-time YouTube reach audit)
          "t2-ytaudit", "t2-meta", "t2-meta-fbtest", "t2-meta-igtest", "t2-meta-fbinsights", "t2-zernio-playlists",
          "t2-zernio-accounts", "t2-uploadpost-exit", "t2-billing",   # 2026-10-24: one-offs - round 58's Zernio probe
          # (t2-zernio-health is the daily check) and Upload-Post's move to the free plan (done 2026-10-24)
          "t2-tts38", "t2-tts38b", "t2-voicetest",   # 2026-10-26: the round 72/77/78 listening tests, written once - not heartbeats
          "t2-ttsjudge",   # 2026-10-27: round 81's voice judge, written once on 2026-10-19 - not a heartbeat (was flagged stale every day)
          "t2-export",   # 2026-11-02: one-off project export (repo-export.yml)
          "t2-music",   # round 102 #1: the Lyria music beds are made once a month (1st, 08:10 Riyadh)
          "t2-addons-align", "t2-addons-depth", "t2-addons-silma",   # round 99: one-off tests of GitHub finds
          "t2-ytsources",   # 2026-11-01: round 88 #3's one-time YouTube traffic-source read (2026-10-23) - not a heartbeat
          "t2-gameseed",   # round 98 #1: the PS5-catalog seeder left the weekly run - no longer written every week
          "t2-thumbtest",   # round 118 #1: one YouTube custom-thumbnail test on 2026-11-06 - not a heartbeat
          "rerender-old"}   # round 96 #1: retired 2026-10-26 - nothing left to re-render
# 2026-11-30: every addons-test.yml run (CLAUDE.md "One-off tests") writes t2-addons-<test> once, so all of them are one-offs;
# habibi and transcribe were named stalled heartbeats every day from 2026-11-08 and turned the publish digest red
R_SKIP_PREFIXES = ("sent-", "thumb-", "t2-addons-")
R_PUBLISH = {"t2-tiktok", "t2-facebook", "t2-match", "t2-approver", "t2-tiktok-send", "t2-facebook-send"}
R_DAILY = {"latest", "t2-unstick", "t2-render", "t2-pullback", "t2-verify", "t2-writer", "t2-scriptmatch", "t2-flow",
           "slots-snapshot", "t2-textfill", "t2-publishable", "t2-narrator", "t2-supabase", "t2-gap", "t2-ttmetrics", "t2-voicecheck",
           "t2-runway", "t2-callbackcheck", "obsidian-inbox", "obsidian-notes", "t2-retire", "t2-geminiquota", "t2-fal", "t2-gemini-budget", "t2-claude", "t2-captionrate", "t2-pillarmix", "t2-ideapool", "t2-pubplan", "t2-instagram"}
R_TWO_DAY = {"t2-pulse", "t2-slots", "t2-content", "t2-orphans", "t2-writecheck", "t2-insight", "t2-drift", "t2-fbmetrics", "t2-igmetrics"}
R_EVENT_PREFIXES = ("publish-fail-", "t2-yt-pending", "t2-rendercb", "t2-captions-fail", "t2-visuals-fail")
R_WEEKLY_H, R_EVENT_H, R_RENDER_STALL_H = 192, 24, 36
R_N8N_OFF = dt.date(2026, 10, 5)   # round 29 #4: the n8n sync is switched off — keys only n8n wrote retire, not go stale


def r_age(s):
    try:
        t = dt.datetime.strptime(S(s)[:16], "%Y-%m-%d %H:%M").replace(tzinfo=RIYADH)
    except ValueError:
        return None
    return (NOW - t).total_seconds() / 3600


def r_healthy(verdict, flag):
    flag = S(flag).lower()
    if flag == "no":
        return True
    if flag == "yes":
        return False
    return verdict in R_OK_EXACT or any(len(verdict) > len(s) and verdict.endswith(s) for s in R_OK_SUFFIX)


def r_detail(p, verdict):
    for k in ("blocked", "orphans", "slots"):
        if isinstance(p.get(k), list) and p[k]:
            return " → " + " , ".join(str(x) for x in p[k][:5])
    if isinstance(p.get("mismatches"), list) and p["mismatches"]:
        return " → " + json.dumps(p["mismatches"][:3], ensure_ascii=False)
    if isinstance(p.get("why"), list) and p["why"]:
        return " → " + " , ".join(str(x) for x in p["why"])
    if p.get("backlog") is not None:
        return " → مخزون %s من الحد %s" % (p.get("backlog"), p.get("limit"))
    if isinstance(p.get("retry"), list) and p["retry"]:
        return " → retry " + " , ".join(str(x) for x in p["retry"][:5])
    if p.get("fix"):
        return " → " + S(p["fix"])
    if p.get("note") and re.search(r"SUSPECT|PENDING|STUCK|MISSING|LOW|EXHAUSTED", verdict):
        return " → " + S(p["note"])[:160]
    if p.get("count") is not None:
        return " → عدد %s" % p["count"]
    if p.get("status"):
        return " → HTTP %s %s" % (p["status"], S(p.get("airtable")))
    return ""


def r_recheck(key, p, by_slot, by_any):
    """Re-check t2-slots / t2-orphans accusations against the live table before alarming."""
    older7 = lambda v: ts(v) is not None and (dt.datetime.now(dt.timezone.utc) - ts(v)).total_seconds() > 7 * 86400

    def still(entry):
        m = re.match(r"^(\S+)\s*\(([^)]+)\)", S(entry))
        if not m:
            return True
        s = by_slot.get(m.group(1))
        if not s:
            return True
        st, pub, vid = S(s.get("status")), S(s.get("published_url")), S(s.get("video_url"))
        for why in m.group(2).split("+"):
            why = why.strip()
            if why == "scheduled-stuck-7d" and st == "Scheduled" and vid and not pub and older7(s.get("scheduled_at") or s.get("render_submitted_at")):
                return True
            if why == "produced-without-video" and st == "Produced" and not vid:
                return True
            if why == "published-url-without-published" and pub and not pub.startswith("pending-") and st != "Published":
                return True
            if why not in ("scheduled-stuck-7d", "produced-without-video", "published-url-without-published"):
                return True
        return False

    if key == "t2-slots" and isinstance(p.get("slots"), list) and p["slots"]:
        return "slots", [x for x in p["slots"] if still(x)], len(p["slots"])
    if key == "t2-orphans" and isinstance(p.get("orphans"), list) and p["orphans"]:
        return "orphans", [x for x in p["orphans"] if S(x).split("→")[-1].strip() not in by_any], len(p["orphans"])
    return None


def publish_switch():
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json"), encoding="utf-8") as f:
            return S(json.load(f).get("publish_switch")).upper() or "غير موجود"
    except (OSError, ValueError):
        return "غير موجود"


def reader_brief(rows, ops):
    by_slot = {S(r.get("slot_id")): r for r in rows if S(r.get("slot_id"))}
    by_any = set(by_slot) | {S(r.get("airtable_id")) for r in rows if S(r.get("airtable_id"))}
    switch = publish_switch()
    publishing = switch == "ON"
    bad, stale, fine = [], [], []
    for key in sorted(ops):
        v = ops[key] or {}
        if not key or key in R_SKIP or key.startswith(R_SKIP_PREFIXES):
            continue
        if NOW.date() >= R_N8N_OFF and not S(v.get("writer")).startswith(("gh:", "claude:")):   # round 104 #3: + Claude's marks
            continue
        verdict, age, flag = S(v.get("verdict")), r_age(v.get("checked_at")), v.get("needs_action")
        p = payload_of(v)
        if key.startswith(R_EVENT_PREFIXES):
            if age is not None and age <= R_EVENT_H and verdict and not r_healthy(verdict, flag):
                bad.append("%s: %s → %s%s%s — %s" % (key, verdict, S(p.get("airtable") or p.get("slot") or p.get("error")),
                           " (%s)" % p["github"] if p.get("github") else "", " [%s]" % p["mode"] if p.get("mode") else "", S(v.get("checked_at"))))
            continue
        is_pub = key in R_PUBLISH
        if is_pub and not publishing:
            continue
        limit = 30 if key in R_DAILY else (54 if key in R_TWO_DAY else R_WEEKLY_H)
        if not is_pub and (age is None or age > limit):
            stale.append("%s — آخر كتابة %s (%s)" % (key, S(v.get("checked_at")) or "غير معروفة", verdict))
            continue
        if key == "t2-render" and publishing and isinstance(p.get("age_hours"), (int, float)) and p["age_hours"] > R_RENDER_STALL_H:
            bad.append("t2-render: RENDER-STALLED → آخر تشغيلة render.yml قبل %s ساعة — الرندر اليومي لم يُطلق" % p["age_hours"])
            continue
        if verdict and not r_healthy(verdict, flag):
            rc = r_recheck(key, p, by_slot, by_any) if rows else None
            if rc and not rc[1]:
                fine.append("%s: %s ← انحل منذ الفحص (%d)" % (key, verdict, rc[2])); continue
            if rc:
                p = dict(p, **{rc[0]: rc[1]})
            bad.append("%s: %s%s" % (key, verdict, r_detail(p, verdict)))
        elif verdict:
            fine.append("%s: %s" % (key, verdict))
    streak = int(float(payload_of(ops.get("writer-gate-streak")).get("streak") or 0))
    closed_now = S((ops.get("t2-writer") or {}).get("verdict")) == "WRITER-GATE-CLOSED"
    streak = streak + 1 if closed_now else 0
    if streak >= 2:
        bad.append("t2-writer: WRITER-GATE-CLOSED منذ %d أيام متتالية — المخزون ممتلئ والكاتب متوقف؛ النشر أبطأ من الكتابة" % streak)
    lines = []
    if bad:
        lines += ["**أحكام سيئة:**", "- " + "\n- ".join(bad)]
    if stale:
        lines += ["**نبضات متوقفة:**", "- " + "\n- ".join(stale)]
    if fine:
        lines.append("سليم: " + " · ".join(fine))
    lines.append("مفتاح النشر (agents/config.json): " + switch + ("" if publishing else " — مفاتيح النشر مستثناة من التقييم ما دام مغلقاً"))
    return {"alarm": bool(bad or stale), "bad": len(bad), "stale": len(stale), "switch": switch, "streak": streak,
            "closed_now": closed_now, "report": "\n".join(lines), "bad_lines": bad, "stale_lines": stale}


def gh_write(method, path, body):
    code, txt = _req("https://api.github.com/repos/%s/%s" % (os.environ.get("GITHUB_REPOSITORY", "Tokyo503/tokyo-video-render"), path), method,
                     {"Authorization": "Bearer " + os.environ.get("GH_TOKEN", ""), "Accept": "application/vnd.github+json",
                      "Content-Type": "application/json"}, body, timeout=30)
    return code, txt


def reader_vault(b, stamp):
    from vault_agents import Vault   # needs VAULT_DEPLOY_KEY; only the live reader writes the vault
    day, status = stamp[:10], ("🔴 إنذار (%d سيئ، %d متوقف)" % (b["bad"], b["stale"]) if b["alarm"] else "🟢 سليم")
    src = "github-actions guards_ops.py reader"
    content = ("---\ntype: guards-daily\ndate: %s\nalarm: %s\nsource: %s\ntags: [tokyo503, guards]\n---\n\n# موجز الحرّاس — %s\n\n"
               "**الحالة:** %s\n\n%s\n" % (day, "true" if b["alarm"] else "false", src, stamp, status, b["report"]))
    open_part = "\n".join(l for l in b["report"].split("\n") if not l.startswith("سليم:") and not l.startswith("مفتاح النشر")).strip()
    known = ("---\ntype: known-issues\nupdated: %s\nalarm: %s\nopen: %d\nsource: %s\ntags: [tokyo503, dashboard]\n---\n\n"
             "# Tokyo503 — المشاكل المفتوحة\n\n**آخر فحص:** %s · **الحالة:** %s\n\n%s\n\nيُحدّث آلياً كل يوم 14:00 من قارئ الحرّاس. "
             "التفاصيل اليومية في [[guards-latest]].\n" % (stamp, "true" if b["alarm"] else "false", b["bad"] + b["stale"], src, stamp, status,
                                                          open_part or "لا شيء مفتوح — كل الحرّاس سليمون."))
    v = Vault()
    v.put("vault/90-Logs/Automation/guards-latest.md", content, "[gh] guards " + stamp)
    v.put("vault/00-Dashboard/Tokyo503-Known-Issues.md", known, "[gh] known issues " + stamp)
    if b["alarm"]:
        v.put("vault/90-Logs/Automation/%s-guards-alarm.md" % day, content, "[gh] guards alarm " + stamp)
    return v.commit_push()


def run_reader(rows, ops):
    stamp = NOW.strftime("%Y-%m-%d %H:%M")
    prev = ops.get("guards-brief") or {}
    if READER_LIVE and not FORCE and S(prev.get("checked_at"))[:10] == stamp[:10] and payload_of(prev).get("live"):
        log("reader: today's brief already went out (%s) — steps aside" % S(prev.get("checked_at"))); return
    b = reader_brief(rows, ops)
    log("reader: %s — %d bad, %d stale, gate streak %d, switch %s, mode %s"
        % ("ALARM" if b["alarm"] else "OK", b["bad"], b["stale"], b["streak"], b["switch"], "live" if READER_LIVE else "shadow"))
    for line in b["bad_lines"] + b["stale_lines"]:
        log("  · " + line)
    title = "🛡️ موجز الحرّاس — %d حكم سيئ و%d نبضة متوقفة" % (b["bad"], b["stale"])
    done = {"issue": None, "email": None, "vault": None}
    if READER_LIVE:
        put_state("writer-gate-streak", "GATE-STUCK" if b["streak"] >= 2 else "GATE-STREAK-OK",
                  {"streak": b["streak"], "closed_now": b["closed_now"], "note": "عداد أيام WRITER-GATE-CLOSED المتتالية — يكتبه قارئ الحرّاس وينذر عند 2"},
                  writer="gh:reader")
        if b["alarm"] and not DRY_RUN:
            code, txt = gh_write("GET", "issues?state=open&per_page=100", None)
            try:
                open_ = [i for i in json.loads(txt) if isinstance(i, dict) and not i.get("pull_request") and "موجز الحرّاس" in S(i.get("title"))] if code == 200 else []
            except ValueError:
                open_ = []
            body = b["report"] + "\n\nوقت الفحص: %s\n\nصدر آلياً من قارئ الحرّاس على GitHub. يُغلق يدوياً بعد المعالجة؛ لا يُفتح موجز جديد ما دام هذا مفتوحاً." % stamp
            if open_:
                done["issue"] = gh_write("POST", "issues/%s/comments" % open_[0]["number"], {"body": "**" + title + "**\n\n" + body})[0]
            else:
                done["issue"] = gh_write("POST", "issues", {"title": title, "body": body})[0]
            done["email"] = gh_write("POST", "dispatches", {"event_type": "n8n-alert", "client_payload": {"title": title, "body": b["report"][:3000]}})[0]
            log("reader: issue HTTP %s, e-mail dispatch HTTP %s" % (done["issue"], done["email"]))
        try:
            done["vault"] = reader_vault(b, stamp)
        except Exception as e:  # noqa: BLE001 — the brief still goes out by mail; the vault note is a copy
            log("reader: vault write failed: %s" % e); done["vault"] = "failed: %s" % str(e)[:120]
    put_state("guards-brief", "BRIEF-ALARM" if b["alarm"] else "BRIEF-OK",
              {"live": READER_LIVE, "bad": b["bad"], "stale": b["stale"], "switch": b["switch"], "gate_streak": b["streak"],
               "report": b["report"][:6000], "delivered": done, "runner": "github-actions guards_ops.py reader (stage 5)"},
              needs_action="no", writer="gh:reader")


META_WARN_DAYS = 14   # weekly #17


def run_metaaccess(rows, ops):
    """Weekly #17 (2026-11-02, approved by the owner): the page token behind Facebook / Instagram never expires, but Meta's
    data access does (data_access_expires_at was 2027-01-12 on 2026-11-02). After that date his Meta app can no longer
    publish until he renews his consent, so the morning run reads the date and raises the alarm 14 days before."""
    import urllib.parse
    import meta_fb
    code, d = 0, {}
    try:
        tok = meta_fb.secret("meta_page_token")
        code, txt = _req("https://graph.facebook.com/v25.0/debug_token?" + urllib.parse.urlencode(
            {"input_token": tok, "access_token": tok}), "GET", {}, None, timeout=30)
        d = (json.loads(txt) or {}).get("data") or {} if code == 200 else {}
    except Exception as e:  # noqa: BLE001
        log("metaaccess read failed: %s" % str(e)[:160])
    exp = int(d.get("data_access_expires_at") or 0)
    days = (dt.datetime.fromtimestamp(exp, dt.timezone.utc) - dt.datetime.now(dt.timezone.utc)).days if exp else None
    if code == 200 and not d.get("is_valid"):
        verdict = "META-ACCESS-INVALID"
    elif days is not None and days <= META_WARN_DAYS:
        verdict = "META-ACCESS-EXPIRING"
    elif days is None:
        verdict = "META-ACCESS-UNKNOWN"
    else:
        verdict = "META-ACCESS-OK"
    alarm = verdict in ("META-ACCESS-INVALID", "META-ACCESS-EXPIRING")
    p = {"valid": bool(d.get("is_valid")), "http": code, "days_left": days, "warn_days": META_WARN_DAYS,
         "data_access_expires": dt.datetime.fromtimestamp(exp, dt.timezone.utc).strftime("%Y-%m-%d") if exp else None,
         "note": "مفتاح الصفحة ما ينتهي، لكن صلاحية وصول تطبيق Meta للبيانات تنتهي في التاريخ أعلاه؛ بعده يوقف نشر فيسبوك وانستقرام",
         "runner": "github-actions guards_ops.py metaaccess (weekly #17)"}
    if alarm:
        p["fix"] = ("صلاحية تطبيق Meta (فيسبوك وانستقرام) تنتهي بعد %s يوم. قل لـClaude «جدّد صلاحية Meta» ويعطيك الرابط والزر."
                    % days if days is not None else "مفتاح Meta غير صالح. قل لـClaude «جدّد صلاحية Meta» ويعطيك الرابط والزر.")
    log("metaaccess: %s - %s days left (%s)" % (verdict, days, p["data_access_expires"]))
    put_state("t2-metaaccess", verdict, p, needs_action="yes" if alarm else "no", writer="gh:guard-metaaccess")
    return alarm


RELEASE_RE = re.compile(r"^https://github\.com/[^/]+/[^/]+/releases/download/([^/]+)/[^/]+$")


def run_releases(rows, ops):
    """2026-12-18: the repo was recreated on 2026-12-17 and its old releases went with it, so a Produced/Scheduled slot can
    point at an mp4 that no longer exists (OP3 ended Blocked "bad-tag"). Check each slot's release tag; with RELEASE_HEAL=1
    a lost one goes back to Approved for a fresh render. Off by default (report only)."""
    heal = os.environ.get("RELEASE_HEAL") == "1"
    lost, checked, errors = [], 0, []
    for r in rows:
        if S(r.get("status")) not in ("Produced", "Scheduled"):
            continue
        m = RELEASE_RE.match(S(r.get("video_url")))
        if not m:
            continue
        checked += 1
        code, _ = gh_api("releases/tags/" + urllib.parse.quote(m.group(1), safe=""))
        if code == 404:
            lost.append(r)
        elif code != 200:
            errors.append("%s HTTP %s" % (S(r.get("slot_id")), code))
    healed = []
    if heal:
        for r in lost:
            sid = S(r.get("slot_id"))
            update_slot(sid, {"status": "Approved", "video_url": None, "scheduled_at": None, "render_id": None,
                              "render_submitted_at": None, "updated_by": "gh:render:lost-release"})
            add_history([{"slot_id": sid, "changed_by": "gh:guard-releases", "status": "Approved",
                          "note": "release %s missing (repo recreated) - back to Approved for a fresh render"
                                  % RELEASE_RE.match(S(r.get("video_url"))).group(1)}])
            healed.append(sid)
    verdict = ("RELEASES-FAIL" if errors and not lost else "RELEASES-OK" if not lost
               else "RELEASES-HEALED" if heal else "RELEASES-LOST")
    log("releases: %s - %d checked, %d lost, %d healed, %d errors" % (verdict, checked, len(lost), len(healed), len(errors)))
    put_state("t2-releases", verdict, {"checked": checked, "lost": [S(r.get("slot_id")) for r in lost][:30], "healed": healed[:30],
              "errors": errors[:10], "heal_switch": "RELEASE_HEAL=1" if heal else "off (report only)",
              "fix": "" if not lost or heal else "ملف الفيديو ضايع؛ RELEASE_HEAL=1 يرجّع الحلقة Approved لريندر جديد",
              "runner": ("act_queue (free cloud runner)" if on_act() else "github-actions") + " guards_ops.py releases"},
              needs_action="yes" if verdict in ("RELEASES-LOST", "RELEASES-FAIL") else "no", writer="gh:guard-releases")


JOBS = {"flow": run_flow, "publishable": run_publishable, "gap": run_gap, "runway": run_runway, "content": run_content,
        "slots": run_slots, "callback": run_callback, "voice": run_voice, "preflight": run_preflight, "snapshot": run_snapshot,
        "pulse": run_pulse, "pullback": run_pullback, "keys": run_keys, "render": run_render, "verify": run_verify,
        "geminiquota": run_geminiquota, "copyright": run_copyright, "reader": run_reader, "captions": run_captions,
        "pillarmix": run_pillarmix, "ideapool": run_ideapool, "pubplan": run_pubplan, "metaaccess": run_metaaccess,
        "releases": run_releases}
GROUPS = {"morning": ["flow", "publishable", "gap", "verify", "render", "pubplan", "metaaccess", "releases"],   # weekly #17: + metaaccess
          "midday": ["runway", "content", "slots", "snapshot", "keys", "pullback", "pillarmix", "ideapool", "pubplan"],
          "afternoon": ["callback", "voice", "render", "captions"], "night": ["preflight", "snapshot", "pulse"]}

if __name__ == "__main__":
    job = S(os.environ.get("JOB")) or "morning"
    log("guards_ops job=%s dry_run=%s force=%s (Riyadh %s)" % (job, DRY_RUN, FORCE, NOW.strftime("%Y-%m-%d %H:%M")))
    names = GROUPS.get(job) or [job]
    unknown = [j for j in names if j not in JOBS]
    if unknown:
        raise SystemExit("unknown job: %s" % ", ".join(unknown))
    rows = [r for r in get_slots() if S(r.get("slot_id")) and not S(r.get("slot_id")).startswith("probe-")]
    ops, _ = read_state()
    alarms = [j for j in names if JOBS[j](rows, ops) is True]
    if alarms and not DRY_RUN:
        raise SystemExit("alarm raised by: %s (keys written; see the log)" % ", ".join(alarms))
