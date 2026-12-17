# -*- coding: utf-8 -*-
"""Tokyo 503 — stage 5: weekly jobs on Actions.

JOB=digest   : port of the n8n weekly digest (GwCYN3pbE6qaRKBV, Monday 07:45) — one message on the mobile
               (n8n-alert e-mail) + vault/90-Logs/Reports/<date>-weekly-digest.md + ops_state t2-weekly.
JOB=snapshot : port of the n8n weekly tables backup (465opZwkP4SKffcI, Sunday 04:30) — slots (no long texts)
               and ops_state into vault/90-Logs/Metrics/<date>-slots.md / -ops-state.md.
Slots come from Supabase; voice / narration_for / duration_sec (n8n-only) from the sync's slots-extra.json;
ops_state from the bridge (agents/state.py). DRY_RUN=1 (default) prints and writes nothing. A scheduled run
steps aside when that job already ran today (the second cron is a backup for dropped GitHub schedules).
"""
import datetime as dt, json, math, os, re
from common import get_slots, _req, S, log, DRY_RUN, sb
from state import read_state, put_state, _get
import pillars
import fbblind   # round 87 #2: Facebook reels nobody could see count as not measured

RIYADH = dt.timezone(dt.timedelta(hours=3))
FORCE = os.environ.get("FORCE", "0") == "1"
PILLARS = ("Gaming", "Anime", "Gardening")


def num(v):
    if v is None or S(v) == "": return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def js(v):
    """A number as JavaScript prints it (12, 12.5)."""
    return str(int(v)) if v == int(v) else str(v)


jround = lambda x: int(math.floor(x + 0.5))   # Math.round


def ts(v):
    try:
        return dt.datetime.fromisoformat(S(v).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0


def payload_of(ops, key):
    try:
        return json.loads((ops.get(key) or {}).get("payload") or "{}") or {}
    except (TypeError, ValueError):
        return {}


def load():
    extra = (_get("slots-extra.gh.json") or {}).get("slots") or {}   # round 31 #8: Supabase copy only (agents/slots_extra.py) - n8n is gone
    rows = fbblind.clean(get_slots())   # round 87 #2
    for r in rows:
        x = extra.get(S(r["slot_id"])) or {}
        r["voice"] = x.get("voice")
        r["narration_for"] = x.get("narration_for")
        r["duration_sec"] = x.get("duration_sec")
    ops, age = read_state()
    log("loaded %d slots (%d with n8n extras), %d ops_state keys (mirror age %s h)"
        % (len(rows), len(extra), len(ops), "?" if age is None else "%.1f" % age))
    return rows, ops


def alert(title, body):
    tok = os.environ.get("GH_TOKEN", "")
    if not tok:
        log("  (no GH_TOKEN — e-mail skipped)"); return 0
    code, _ = _req("https://api.github.com/repos/Tokyo503/tokyo-video-render/dispatches", "POST",
                   {"Authorization": "Bearer " + tok, "Accept": "application/vnd.github+json", "Content-Type": "application/json"},
                   {"event_type": "n8n-alert", "client_payload": {"title": title, "body": body}})
    log("  e-mail dispatch -> HTTP %d" % code)
    return code


# الدور 23 #6: اشتراكات ثابتة بالدولار شهرياً — Upload-Post basic. اشتراك n8n يُضاف هنا متى عُرف مبلغه.
FIXED_MONTHLY_USD = {'Upload-Post': 0.0}   # 2026-10-24: free plan, kept only for TikTok retention analytics (was basic, 24$)
# round 33 #2: GitHub Actions in money - Linux 2-core list price since 2026-01-01, the Free plan's minutes, and the
# 25$ budget he set with «stop usage at limit» (past it GitHub stops every run, publishing and rendering included)
ACTIONS_USD_MIN, ACTIONS_FREE_MIN, ACTIONS_BUDGET_USD = 0.006, 2000, 25.0
# round 33 #1: these workflows run on the 1-core ubuntu-slim runner (0.002$/min) since this commit time; their minutes are
# counted as 2-core-equivalent (a third), so the estimate stays in money. Anything not listed is billed at the full rate.
SLIM_SINCE = '2026-10-05T13:43:00Z'
# (agent-publish, agent-dispatch, n8n-alert and agent-uploadpost went back to the full runner on 2026-10-06: slim start delays)
SLIM_WORKFLOWS = {'agent-beats.yml', 'agent-vault.yml', 'guards.yml',
                  'agent-guards-ops.yml', 'n8n-heartbeat.yml', 'agent-reader.yml', 'agent-content.yml', 'agent-motion.yml',
                  'agent-scriptmatch.yml', 'agent-privacy.yml', 'agent-freshness.yml', 'agent-analyzers.yml', 'agent-render-ops.yml',
                  'agent-seeds.yml', 'agent-seeders.yml', 'claude-patch.yml', 'workflow-security.yml', 'agent-youtube.yml',
                  'agent-learn.yml', 'agent-weekly.yml', 'agent-approver.yml', 'slim-probe.yml',
                  'agent-scout.yml'}   # round 38: the weekly scout runs slim too


def month_line(g, f, ops):
    # round 32 #6: the whole month in one line - Gemini at its daily rate, fal at the motion renders of the last 48 h
    # (about 0.25$ each), the fixed subscriptions, and GitHub Actions minutes past the free 2,000 at 0.006$ a minute
    # (round 33 #2; add_actions_minutes puts the freshly measured figure into this line once it has counted the runs).
    # List prices, not a bill; the n8n subscription was cancelled on 2026-10-06.
    try:
        gem = (num(g.get('rate_usd_day')) or 0) * 30
        fal = 30 * 4 * 0.018   # round 35: fal only draws the stills now (FLUX, ~0.018$ a render, 4 a day); the hook motion is free
        am = payload_of(ops, 't2-actions-minutes')
        proj = num(am.get('projected')) or 0
        gh = min(ACTIONS_BUDGET_USD, max(0.0, proj - ACTIONS_FREE_MIN) * ACTIONS_USD_MIN)
        if am.get('source') == 'github-billing':   # round 114 #1: GitHub's own bill, the free allowance already taken off
            gh = min(ACTIONS_BUDGET_USD, num(am.get('overage_usd')) or 0.0)
        fixed = sum(FIXED_MONTHLY_USD.values())
        return ('• الشهر كامل (تقدير): %.0f$ — Gemini %.0f$ · fal %.0f$ · %s %.0f$ · زيادة GitHub Actions %.0f$ (حد الصرف 25$) — n8n انلغى 6 أكتوبر'
                % (gem + fal + fixed + gh, gem, fal, ' + '.join(FIXED_MONTHLY_USD), fixed, gh))
    except Exception as e:  # noqa: BLE001 - the weekly cost keeps its other lines
        return '• الشهر كامل: تعذّر الحساب (%s)' % S(e)[:80]


def weekly_cost(ops):
    # الدور 23 #6: التكلفة التقديرية لآخر 7 أيام — تقدير بأسعار القائمة، لا فاتورة.
    g = payload_of(ops, 't2-gemini-budget')
    days = sorted(g.get('days') or [], key=lambda d: S(d.get('day')))[-7:]
    gem = sum(num(d.get('usd')) or 0 for d in days)
    fixed = sum(v * 7 / 30 for v in FIXED_MONTHLY_USD.values())
    f = payload_of(ops, 't2-fal')
    return chr(10).join([
        '• Gemini (الكتابة + صور الرندر وصوته): %.2f$ خلال %d يوم مسجّل · المعدل %s$ يومياً'
        % (gem, len(days), S(g.get('rate_usd_day')) or '—'),
        '• اشتراكات ثابتة (%s): %.2f$ للأسبوع' % (' + '.join(FIXED_MONTHLY_USD), fixed),
        '• fal (صور FLUX): الرصيد التقديري %s$ — يكفي نحو %s رندر'
        % (S(f.get('balance_usd')) or '—', S(f.get('videos_left')) or '—'),
        '• المجموع التقديري للأسبوع: %.2f$ (بدون fal)' % (gem + fixed),
        month_line(g, f, ops)])   # round 32 #6


def directive_week():
    # الدور 23 #5: توجيهات المشاهدة التي مسكها الراوي آخر 7 أيام (slot_history gh:narrator:directive).
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=7)).strftime('%Y-%m-%dT%H:%M:%SZ')
    try:
        rows = sb('GET', 'slot_history?select=note&changed_by=eq.gh:narrator:directive&changed_at=gte.%s&limit=1000' % since) or []
    except Exception as e:  # noqa: BLE001 — سطر الموجز لا يُسقط الموجز كله
        return '• تعذّرت قراءة سجل الراوي (%s)' % str(e)[:80]
    if not rows:
        return '• لم يمسك الراوي أي «شوفوا/لاحظوا» هذا الأسبوع'
    fixed = sum(1 for r in rows if S(r.get('note')).startswith('fixed'))
    return ('• مسك الراوي %d توجيه مشاهدة: %d أصلحتها المحاولة الثانية · %d رُفض نصها وأُعيد في الليلة التالية'
            % (len(rows), fixed, len(rows) - fixed))


def compose_digest(rows, ops):
    now = dt.datetime.now(dt.timezone.utc).timestamp()
    WEEK = 7 * 86400
    t = lambda r, k: S(r.get(k))
    legacy = lambda i: bool(re.match(r"^ar-", i, re.I)) or "-AR-" in i
    live = [r for r in rows if not legacy(t(r, "slot_id"))]
    rendered = [r for r in rows if t(r, "video_url") and now - ts(r.get("render_submitted_at")) < WEEK]
    published = [r for r in rows if t(r, "published_url") and now - ts(r.get("published_at")) < WEEK]
    by_pillar = lambda lst: " · ".join("%s %d" % (p, sum(1 for r in lst if t(r, "pillar") == p)) for p in PILLARS)
    counts = {}
    for r in rows:
        s = t(r, "status") or "—"; counts[s] = counts.get(s, 0) + 1
    pos = lambda r, k: (num(r.get(k)) or 0) > 0
    measured = [r for r in live if t(r, "published_url") and pos(r, "tiktok_hold3")]
    ret_any = sum(1 for r in live if t(r, "published_url") and (pos(r, "tiktok_hold3") or pos(r, "yt_avg_view_pct")))
    top = sorted(measured, key=lambda r: num(r["tiktok_hold3"]), reverse=True)
    line = lambda r: "• %s — %s — hold3 %d٪، مشاهدات %s%s%s" % (
        t(r, "pillar"), (t(r, "title_seo") or t(r, "hook"))[:60], jround(num(r["tiktok_hold3"]) * 100),
        js(num(r.get("tiktok_views")) or 0), "، مولّد" if t(r, "visuals_mode") == "ai" else "",
        "، كاراوكي" if t(r, "caption_mode").startswith("karaoke") else "")
    best = "\n".join(line(r) for r in top[:3]) or "• لا قياسات بعد"
    worst = "\n".join(line(r) for r in list(reversed(top[-3:]))) or "• لا قياسات بعد"

    def avg(lst, f):
        xs = [num(r.get(f)) for r in lst if (num(r.get(f)) or 0) > 0]
        return jround(sum(xs) / len(xs)) if xs else None
    fb_rows = [r for r in live if pos(r, "fb_views")]
    ig_rows = [r for r in live if pos(r, "ig_views")]   # round 31 #2
    yt_rows = [r for r in live if pos(r, "yt_avg_view_pct")]
    dash = lambda v: "—" if v is None else str(v)
    reach = "\n".join("• %s: فيسبوك %s مشاهدة/ريل · انستقرام %s مشاهدة/ريل · يوتيوب %s٪ من الطول" % (
        p, dash(avg([r for r in fb_rows if t(r, "pillar") == p], "fb_views")),
        dash(avg([r for r in ig_rows if t(r, "pillar") == p], "ig_views")),
        dash(avg([r for r in yt_rows if t(r, "pillar") == p], "yt_avg_view_pct"))) for p in PILLARS)
    fb_total = js(sum(num(r["fb_views"]) for r in fb_rows)) if fb_rows else "0"
    ig_total = js(sum(num(r["ig_views"]) for r in ig_rows)) if ig_rows else "0"
    recycled = sum(1 for r in rows if "duplicate-recycle" in t(r, "updated_by"))
    held = payload_of(ops, "publish-rule").get("held_degraded") or []
    sig = lambda s: "%d:%s" % (len(S(s)), S(s)[:40])
    # narration_for is compared as stored (no trim): a fingerprint may end in a space (the 2026-09-25 bug)
    spoken = sum(1 for r in rendered if len(t(r, "narration")) > 60 and str(r.get("narration_for") or "") == sig(r.get("script")))
    governance = "\n".join(["• المنطوق المعتمَد: %d من %d رندر هذا الأسبوع (الباقي تعليق Gemini احتياطي)" % (spoken, len(rendered)),
                            "• مكرر أُعيد بزاوية جديدة: %d" % recycled,
                            "• محجوز لإعادة رندر: " + ("، ".join(held) if held else "لا شيء")])
    vab = payload_of(ops, "t2-captionab").get("voice_ab") or None
    try:   # round 32 #5: the voice switch the render reads (config/experiments.json), not n8n's frozen ops copy
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "config", "experiments.json"), encoding="utf-8") as fh:
            v_on = S((json.load(fh).get("voice_experiment") or {}).get("verdict")).upper() == "ON"
    except (OSError, ValueError):
        v_on = False
    wk_edge = sum(1 for r in rendered if S(r.get("voice")).startswith("edge-"))
    v_n = lambda k: ((((vab or {}).get("tiktok") or {}).get(k) or {}).get("n") or 0)
    voice_sec = "\n".join(["• المفتاح %s · رندر الأسبوع بالصوت الفعلي: Edge %d / Gemini %d" % ("ON" if v_on else "OFF", wk_edge, len(rendered) - wk_edge),
                           ("• منشور بقياسات تيك توك: Edge %s/10 · Gemini %s/10%s" % (v_n("edge"), v_n("gemini"),
                            (" — فرق hold3 (Edge−Gemini) %s" % vab.get("hold3_delta_edge_minus_gemini")) if vab.get("readable") else " — النتيجة لم تكتمل"))
                           if vab else "• لا تحليل بعد"])
    rec = payload_of(ops, "t2-recycle").get("recycled") or []
    mab = payload_of(ops, 't2-motionab')
    fal_p = payload_of(ops, 't2-fal')
    fal_v = S((ops.get('t2-fal') or {}).get('verdict')) or '—'
    motion_sec = chr(10).join([('• المفتاح %s · ' % (S(mab.get('switch')) or '—')) + (S(mab.get('summary')) or 'لا تحليل بعد'),
                               '• حارس fal: %s — %s' % (fal_v, S(fal_p.get('summary')) or 'لم يعمل بعد')])
    motion_sec += (chr(10) * 2 + '*التكلفة التقديرية للأسبوع*' + chr(10) + weekly_cost(ops)
                   + chr(10) * 2 + '*قاعدة الراوي (توجيه المشاهدة)*' + chr(10) + directive_week())
    rec_blocked = sum(1 for r in rows if "recycle-old" in t(r, "updated_by") and t(r, "status") == "Blocked")
    rec_hooks = sum(1 for r in rows if re.search(r"-R\d+$", t(r, "slot_id")) and "بذرة آلية" not in t(r, "hook"))
    recycle_sec = "\n".join(["• آخر دورة (%s): %d فكرة قديمة تحوّلت لبذور" % (S((ops.get("t2-recycle") or {}).get("checked_at")) or "—", len(rec)),
                             "• تراكمياً: %d بذرة مدوّرة صارت خطّافاً · %d أصل محجوب (يُحذف بعد 30 يوماً)" % (rec_hooks, rec_blocked)])
    ok_verdicts = {"PASSED", "ALL-ALIVE", "ALIVE", "MISS", "WRITER-GATE-CLOSED", "APPROVER-RAN", "TT-QUEUED", "FB-QUEUED", "RULE-PUBLISHED", "ON", "OFF"}
    exempt = {"switch", "flow-prev", "learn-latest", "publish-rule", "mirror-fieldmap", "t2-digest", "t2-ghprivacy", "t2-engine",
              "caption-experiment", "voice-experiment", "writer-gate-streak", "gh-audit", "t2-gate",
              "guards-brief"}   # round 52: the brief only repeats the other keys' bad verdicts
    bad_rows = []
    for k in ops:   # same order as the ops_state rows
        v = S(ops[k].get("verdict"))
        if v and not re.search(r"-(OK|CLEAR|CLEAN|IDLE|READY)$", v) and v not in ok_verdicts and k not in exempt and not re.match(r"^(sent-|thumb-)", k):
            bad_rows.append("• %s: %s" % (k, v))
    bad = "\n".join(bad_rows) or "• لا شيء — كل الحرّاس سليمون"
    new_look = sum(1 for r in rows if t(r, "visuals_mode") == "ai" or t(r, "caption_mode").startswith("karaoke"))
    decisions = []
    if counts.get("Quarantined", 0) > 5: decisions.append("• %d سلوت محجور — يستحق مراجعة أسباب الحجر" % counts["Quarantined"])
    if counts.get("Approved", 0) < 4: decisions.append("• طابور Approved تحت ٤ — الرندر اليومي سيقصر")
    if ret_any < 30: decisions.append("• حلقة التعلّم تنتظر ٣٠ فيديو باحتفاظ على تيك توك أو يوتيوب (الآن %d)" % ret_any)
    if v_on and vab and vab.get("readable"): decisions.append("• تجربة الصوت مقروءة — ثبّت الفائز وأطفئ voice-experiment")
    if mab.get('readable') and S(mab.get('switch')) == 'ON': decisions.append('• تجربة حركة الخطّاف مقروءة — قرّر: تعميم التحريك أو إطفاء motion_experiment')
    body = "\n".join(["*الأسبوع الماضي*", "رُندر: %d (%s)" % (len(rendered), by_pillar(rendered)),
                      "نُشر: %d (%s)" % (len(published), by_pillar(published)),
                      "بالشكل الجديد (كاراوكي/مرئيات مولّدة) تراكمياً: %d" % new_look, "",
                      "*الوصول بحسب الركيزة*", reach, "إجمالي مشاهدات فيسبوك: %s على %d ريل · انستقرام: %s على %d ريل" % (fb_total, len(fb_rows), ig_total, len(ig_rows)), "",
                      "*الطابور الآن*", " · ".join("%s %d" % (k, counts[k]) for k in sorted(counts)), "",
                      "*الحوكمة*", governance, "", "*تجربة الصوت السعودي*", voice_sec, '', '*تجربة حركة الخطّاف*', motion_sec, "",
                      "*تدوير الأفكار القديمة*", recycle_sec, "", "*الأفضل احتفاظاً على تيك توك (٣ ثوانٰ)*", best, "",
                      "*الأضعف*", worst, "", "*ما يحتاج نظرك*", bad, "\n".join(decisions), "",
                      "_موجز آلي من GitHub (agents/weekly.py) — الإثنين 07:45. الحرّاس اليوميون يراسلونك عند الخطر فقط._"])
    return "📊 موجز القناة الأسبوعي — Tokyo 503", add_actions_minutes(add_rules_check(add_claude(add_writer_quality(add_originality(add_automaton(add_title_ab(add_first_sentence(add_hook_ab(add_length_ab(add_hook_audit(add_gemini_agents(add_tt_hours(add_pillars(body, rows), rows)), rows), rows), rows), rows), rows), rows), rows), rows), rows), rows))[:9000]


def add_pillars(body, rows):
    # round 27 #6: the per-pillar median table of the 2026-10-03 review, now in every Monday digest, plus the reminder to
    # re-check 40/30/30 once Gardening has 15 measured videos. Any error leaves the digest as it was.
    try:
        import statistics as st
        ar = {'Gaming': 'ألعاب', 'Anime': 'أنمي', 'Gardening': 'زراعة'}
        pub = [r for r in rows if S(r.get('status')) == 'Published' and not S(r.get('slot_id')).lower().startswith('ar-')
               and '-AR-' not in S(r.get('slot_id'))]
        def med(p, k, scale=1.0):
            v = [num(r.get(k)) for r in pub if S(r.get('pillar')) == p and num(r.get(k)) is not None]
            return st.median(v) * scale if v else None
        show = lambda v, f: '—' if v is None else f % v
        lines = ['*أداء الركائز (الوسيط، كل المنشور)*']
        for p in PILLARS:
            n = sum(1 for r in pub if S(r.get('pillar')) == p)
            lines.append('%s (%d): تيك توك أول 3 ث %s · يوتيوب %s · فيسبوك %s · انستقرام %s' % (
                ar[p], n, show(med(p, 'tiktok_hold3', 100), '%d٪'), show(med(p, 'yt_avg_view_pct'), '%d٪'), show(med(p, 'fb_views'), '%d'),
                show(med(p, 'ig_views'), '%d')))
        gd = sum(1 for r in pub if S(r.get('pillar')) == 'Gardening'
                 and (num(r.get('tiktok_hold3')) is not None or num(r.get('yt_avg_view_pct')) is not None))
        lines.append(('• الزراعة وصلت %d فيديو بأرقام — حان وقت مراجعة نسبة ' + pillars.LABEL if gd >= 15
                      else '• مراجعة نسبة ' + pillars.LABEL + ' لما توصل الزراعة 15 فيديو بأرقام (الآن %d)') % gd)
        sec = chr(10).join(lines) + chr(10) * 2
        mark = '*تدوير الأفكار القديمة*'
        return body.replace(mark, sec + mark, 1) if mark in body else body + chr(10) * 2 + sec
    except Exception as e:  # noqa: BLE001
        log('weekly: pillar table skipped (%s)' % e)
        return body


def add_tt_hours(body, rows):
    # round 28 #7: read-only — TikTok results by the Riyadh hour the post went out (90 min after YouTube since
    # 2026-09-25, same time before). Nothing in the schedule changes from this. Any error leaves the digest as it was.
    try:
        import statistics as st
        buckets = (('قبل 13', 0, 13), ('13–17', 13, 17), ('17–21', 17, 21), ('21 وبعد', 21, 24))
        got = dict((b[0], []) for b in buckets)
        cut = dt.datetime(2026, 9, 25, tzinfo=dt.timezone.utc)
        for r in rows:
            h3, pa = num(r.get('tiktok_hold3')), S(r.get('published_at'))
            if h3 is None or not pa:
                continue
            t = dt.datetime.fromisoformat(pa.replace('Z', '+00:00'))
            if t.tzinfo is None:
                t = t.replace(tzinfo=dt.timezone.utc)
            if t >= cut:
                t += dt.timedelta(minutes=90)
            hr = t.astimezone(RIYADH).hour
            for name, lo, hi in buckets:
                if lo <= hr < hi:
                    got[name].append((num(r.get('tiktok_views')), h3))
                    break
        lines = ['*تيك توك حسب ساعة النشر (الوسيط، للقراءة فقط)*']
        for name, _, _ in buckets:
            v = got[name]
            if not v:
                continue
            views = [x[0] for x in v if x[0] is not None]
            lines.append('%s (%d): مشاهدات %s · أول 3 ث %d٪' % (
                name, len(v), '%d' % st.median(views) if views else '—', round(st.median([x[1] for x in v]) * 100)))
        if len(lines) == 1:
            return body
        sec = chr(10).join(lines) + chr(10) * 2
        mark = '*تدوير الأفكار القديمة*'
        return body.replace(mark, sec + mark, 1) if mark in body else body + chr(10) * 2 + sec
    except Exception as e:  # noqa: BLE001
        log('weekly: TikTok hours skipped (%s)' % e)
        return body


def add_gemini_agents(body):
    # round 29 #6: who spends the Gemini balance over the last 7 days — text agents from usage/gemini/<day>/*.json at
    # list prices, renders (pictures + voice) at spend.RENDER_AVG each. An estimate. Any error leaves the digest as it was.
    try:
        import spend
        tot = {}
        today = dt.datetime.now(RIYADH).date()
        for i in range(1, 8):
            day = (today - dt.timedelta(days=i)).isoformat()
            for o in spend._list('usage/gemini/%s/' % day) or []:
                name = S(o.get('name'))
                if not name.endswith('.json'):
                    continue
                u = _get('usage/gemini/%s/%s' % (day, name)) or {}
                wf = S(u.get('workflow')) or name.rsplit('-', 1)[0]
                c = tot.setdefault(wf, [0, 0.0])
                c[0] += int(u.get('calls') or 0)
                c[1] += spend.file_cost(u)   # round 47 #2; 2026-11-26: free-key files cost 0
        iso = lambda d: dt.datetime.combine(d, dt.time(), RIYADH).astimezone(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        r_usd, renders = spend.render_cost(iso(today - dt.timedelta(days=7)), iso(today))
        if renders and r_usd:   # round 47 #2: from 2026-10-11 renders log their own usage (shown as render)
            tot['الرندر (صور + صوت)'] = [renders, r_usd]
        if not tot:
            return body
        all_usd = sum(v[1] for v in tot.values()) or 1e-9
        lines = ['*صرف Gemini آخر 7 أيام لكل وكيل (تقدير بأسعار القائمة)*']
        for wf, (n, usd) in sorted(tot.items(), key=lambda kv: -kv[1][1])[:8]:
            lines.append('%s: %.2f$ (%d٪) · %d %s' % (wf.replace('agent-', ''), usd, round(100 * usd / all_usd), n,
                                                      'رندر' if wf.startswith('الرندر') else 'نداء'))
        lines.append('المجموع: %.2f$' % all_usd)
        sec = chr(10).join(lines) + chr(10) * 2
        mark = '*تدوير الأفكار القديمة*'
        return body.replace(mark, sec + mark, 1) if mark in body else body + chr(10) * 2 + sec
    except Exception as e:  # noqa: BLE001
        log('weekly: Gemini by agent skipped (%s)' % e)
        return body


def add_hook_audit(body, rows):
    # round 29 #7: read-only — what the TikTok openings that keep viewers do differently. Top 10 vs bottom 10 published
    # videos by tiktok_hold3 (first 3 seconds); their hooks go to Gemini for 3 short observations (one call a week).
    # Nothing in the writer changes from this. Any error leaves the digest as it was.
    try:
        m = [r for r in rows if S(r.get('status')) == 'Published' and num(r.get('tiktok_hold3')) is not None and S(r.get('hook'))]
        if len(m) < 20:
            return body
        m.sort(key=lambda r: num(r.get('tiktok_hold3')), reverse=True)
        fmt = lambda r: '- (%d٪ · %s) %s' % (round(num(r.get('tiktok_hold3')) * 100), {'Anime': 'أنمي', 'Gaming': 'ألعاب', 'Gardening': 'زراعة'}.get(S(r.get('pillar')), S(r.get('pillar'))), S(r.get('hook')).split(chr(10))[0][:140])
        top, low = m[:10], m[-10:]
        from common import llm
        from claude_llm import claude_model   # round 46 #5
        p = ('هذي افتتاحيات (خطّافات) فيديوهات قصيرة لقناة خليجية ركائزها ثلاث كلها من صلب موضوعها (أنمي وألعاب وزراعة منزلية)، مع نسبة اللي كمّلوا أول 3 ثواني على تيك توك.\n'
             'الأعلى بقاءً:\n%s\n\nالأقل بقاءً:\n%s\n\n'
             'اكتب 3 ملاحظات قصيرة جداً بالعربي، سطر لكل ملاحظة يبدأ بـ «• »: وش يميّز الأعلى عن الأقل في أول جملة؟ '
             'ملاحظات ملموسة (الطول، سؤال، رقم، اسم لعبة أو أنمي، فعل أمر…) بدون مقدمة ولا خاتمة.') % (
            chr(10).join(fmt(r) for r in top), chr(10).join(fmt(r) for r in low))
        txt, _ = llm(p, temperature=0.3, max_tokens=800, timeout=90, claude=claude_model('light'))
        notes = [l.strip() for l in S(txt).splitlines() if l.strip().startswith('•')][:3]
        if not notes:
            return body
        med = lambda xs: sorted(xs)[len(xs) // 2]
        sec = '*أول 3 ثواني في تيك توك (للقراءة فقط)*\nأعلى 10: %d٪ · أقل 10: %d٪\n%s\n\n' % (
            round(med([num(r.get('tiktok_hold3')) for r in top]) * 100),
            round(med([num(r.get('tiktok_hold3')) for r in low]) * 100), chr(10).join(notes))
        mark = '*تدوير الأفكار القديمة*'
        return body.replace(mark, sec + mark, 1) if mark in body else body + chr(10) * 2 + sec
    except Exception as e:  # noqa: BLE001
        log('weekly: hook audit skipped (%s)' % e)
        return body


def add_length_ab(body, rows):
    # round 33 #7: the TikTok length test (config/experiments.json length_experiment, ON since 2026-10-03) had no
    # reading. Arms by the spoken narration: up to 34 words = short (written at 25-30, ~15 s), more = normal (40-50);
    # only renders from 2026-10-03 on, so older content does not dilute the normal arm. Decision at 10 measured each.
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'config', 'experiments.json'), encoding='utf-8') as fh:
            sw = S(json.load(fh).get('length_experiment') or 'OFF').upper()
        arms = {'short': [], 'normal': []}
        for r in rows:
            if S(r.get('render_submitted_at'))[:10] < '2026-10-03' or num(r.get('duration_sec')) is None:
                continue
            n = len(S(r.get('narration')).split())
            if n < 10:
                continue
            arms['short' if n <= 34 else 'normal'].append(r)

        def med(xs):
            xs = sorted(x for x in xs if x is not None)
            return xs[len(xs) // 2] if xs else None
        lines = ['• المفتاح %s · القرار بعد 10 فيديو بقياس تيك توك لكل جهة' % sw]
        for k, label in (('short', 'قصير (25-30 كلمة)'), ('normal', 'عادي (40-50 كلمة)')):
            rs = arms[k]
            tt = [r for r in rs if num(r.get('tiktok_hold3')) is not None]
            h3 = med([num(r.get('tiktok_hold3')) for r in tt])
            aw = med([num(r.get('tiktok_avg_watch')) for r in tt])
            du = med([num(r.get('duration_sec')) for r in rs])
            lines.append('• %s: %d رندر · %d بقياس تيك توك · المدة %s ث · أول 3 ث %s · متوسط مشاهدة %s ث' % (
                label, len(rs), len(tt), ('%.1f' % du) if du is not None else '—',
                ('%d٪' % round(h3 * 100)) if h3 is not None else '—', ('%.1f' % aw) if aw is not None else '—'))
        sec = '*تجربة طول الفيديو*' + chr(10) + chr(10).join(lines) + chr(10) * 2
        mark = '*التكلفة التقديرية للأسبوع*'
        return body.replace(mark, sec + mark, 1) if mark in body else body + chr(10) * 2 + sec
    except Exception as e:  # noqa: BLE001 - the digest keeps its other sections
        log('weekly: length test skipped (%s)' % e)
        return body


def add_hook_ab(body, rows):
    # round 37 #3: the question-opening test (config/experiments.json hook_experiment, ON since 2026-10-06): half the new
    # Gaming/Anime narrations open with a short question. Arms by the spoken narration: a «؟» in the first 60 characters
    # = question; Gaming/Anime renders from 2026-10-07 on (stock written before the test counts as it opens).
    # Decision at 10 measured each.
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'config', 'experiments.json'), encoding='utf-8') as fh:
            sw = S(json.load(fh).get('hook_experiment') or 'OFF').upper()
        arms = {'q': [], 'plain': []}
        for r in rows:
            if S(r.get('pillar')) not in ('Gaming', 'Anime') or S(r.get('render_submitted_at'))[:10] < '2026-10-07':
                continue
            n = S(r.get('narration'))
            if len(n.split()) < 10:
                continue
            arms['q' if '؟' in n[:60] else 'plain'].append(r)

        def med(xs):
            xs = sorted(x for x in xs if x is not None)
            return xs[len(xs) // 2] if xs else None
        lines = ['• المفتاح %s · الألعاب والأنمي فقط · القرار بعد 10 فيديو بقياس تيك توك لكل جهة' % sw]
        for k, label in (('q', 'تبدأ بسؤال'), ('plain', 'تبدأ عادي')):
            rs = arms[k]
            tt = [r for r in rs if num(r.get('tiktok_hold3')) is not None]
            h3 = med([num(r.get('tiktok_hold3')) for r in tt])
            aw = med([num(r.get('tiktok_avg_watch')) for r in tt])
            lines.append('• %s: %d رندر · %d بقياس تيك توك · أول 3 ث %s · متوسط مشاهدة %s ث' % (
                label, len(rs), len(tt), ('%d٪' % round(h3 * 100)) if h3 is not None else '—',
                ('%.1f' % aw) if aw is not None else '—'))
        sec = '*تجربة الافتتاحية بسؤال*' + chr(10) + chr(10).join(lines) + chr(10) * 2
        mark = '*التكلفة التقديرية للأسبوع*'
        return body.replace(mark, sec + mark, 1) if mark in body else body + chr(10) * 2 + sec
    except Exception as e:  # noqa: BLE001 - the digest keeps its other sections
        log('weekly: hook test skipped (%s)' % e)
        return body


def _median(xs):
    xs = sorted(x for x in xs if x is not None)
    return xs[len(xs) // 2] if xs else None


def add_first_sentence(body, rows):
    # round 42 #5 (reads round 40 #1): the TikTok hold3 fell from ~0.35 (19-27 Sep) to ~0.20 when the narrator's openings
    # turned into long run-on sentences; since 2026-10-08 the first sentence is <=10 words and ends with a stop. Arms by
    # the spoken narration itself (approver.first_sentence_ok), published in the last 28 days with a TikTok reading.
    try:
        from approver import first_sentence_ok
        now = dt.datetime.now(dt.timezone.utc).timestamp()
        arms = {'short': [], 'long': []}
        for r in rows:
            n = S(r.get('narration'))
            if len(n.split()) < 10 or num(r.get('tiktok_hold3')) is None or not S(r.get('published_url')):
                continue
            if now - ts(r.get('published_at')) > 28 * 86400:
                continue
            arms['short' if first_sentence_ok(n) else 'long'].append(r)
        lines = ['• آخر 28 يوم بقياس تيك توك · القاعدة شغّالة من 2026-10-08']
        for k, label in (('short', 'جملة أولى قصيرة'), ('long', 'جملة أولى طويلة')):
            rs = arms[k]
            h3 = _median([num(r.get('tiktok_hold3')) for r in rs])
            aw = _median([num(r.get('tiktok_avg_watch')) for r in rs])
            lines.append('• %s: %d فيديو · أول 3 ث %s · متوسط مشاهدة %s ث' % (
                label, len(rs), ('%d٪' % round(h3 * 100)) if h3 is not None else '—',
                ('%.1f' % aw) if aw is not None else '—'))
        sec = '*الجملة الأولى (إصلاح الدور 40)*' + chr(10) + chr(10).join(lines) + chr(10) * 2
        mark = '*التكلفة التقديرية للأسبوع*'
        return body.replace(mark, sec + mark, 1) if mark in body else body + chr(10) * 2 + sec
    except Exception as e:  # noqa: BLE001 - the digest keeps its other sections
        log('weekly: first-sentence read skipped (%s)' % e)
        return body


def add_title_ab(body, rows):
    # round 42 #3: YouTube title test (config/experiments.json title_experiment, ON since 2026-10-09). Arms by the title
    # itself - a bracketed Latin name = with the English name. Videos published from 2026-10-10 and at least 3 days old.
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'config', 'experiments.json'), encoding='utf-8') as fh:
            sw = S(json.load(fh).get('title_experiment') or 'OFF').upper()
        now = dt.datetime.now(dt.timezone.utc).timestamp()
        arms = {'en': [], 'ar': []}
        for r in rows:
            if not S(r.get('published_url')) or S(r.get('published_at'))[:10] < '2026-10-10':
                continue
            if now - ts(r.get('published_at')) < 3 * 86400:
                continue
            arms['en' if re.search(r'\([^)]*[A-Za-z][^)]*\)', S(r.get('title_seo'))) else 'ar'].append(r)
        lines = ['• المفتاح %s · يوتيوب فقط · فيديوهات عمرها 3 أيام فأكثر · القرار بعد 10 لكل جهة' % sw]
        for k, label in (('en', 'فيه الاسم الإنجليزي'), ('ar', 'عربي فقط')):
            rs = arms[k]
            v = _median([num(r.get('views')) for r in rs])
            p = _median([num(r.get('yt_avg_view_pct')) for r in rs])
            lines.append('• %s: %d فيديو · مشاهدات يوتيوب %s · نسبة المشاهدة %s' % (
                label, len(rs), ('%d' % v) if v is not None else '—', ('%d٪' % round(p)) if p is not None else '—'))
        sec = '*تجربة عنوان يوتيوب*' + chr(10) + chr(10).join(lines) + chr(10) * 2
        mark = '*التكلفة التقديرية للأسبوع*'
        return body.replace(mark, sec + mark, 1) if mark in body else body + chr(10) * 2 + sec
    except Exception as e:  # noqa: BLE001 - the digest keeps its other sections
        log('weekly: title test skipped (%s)' % e)
        return body


def claude_balance(monthly):
    # 2026-10-26: since 2026-10-23 Claude runs on credit bought in the Console (Pro plan, no monthly grant), so the digest
    # shows what t2-claude says is left instead of a fixed monthly figure
    try:
        p = (read_state()[0].get('t2-claude') or {}).get('payload') or {}
        p = p if isinstance(p, dict) else json.loads(p)
        if p.get('balance_usd') is not None:
            return 'الرصيد المتبقي %.2f$ (يكفي نحو %d يوم)' % (float(p['balance_usd']), round(float(p.get('days_left') or 0)))
    except Exception as e:  # noqa: BLE001 - fall back to the old line
        log('weekly: claude balance skipped (%s)' % e)
    return 'الرصيد الشهري %s$' % monthly


def add_claude(body, rows):
    # round 45 #2 + #6: the script-text A/B (config/experiments.json claude_text; column text_ab written from 2026-10-11,
    # Claude Sonnet 5.5 vs Gemini balanced inside each pillar, the approver on Gemini for both) and what the Claude API
    # credit paid for in the last 7 days (usage/claude/<day>/*.json at list prices - an estimate). Decision at 10 measured
    # videos per arm in a pillar. Any error leaves the digest as it was.
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'config', 'experiments.json'), encoding='utf-8') as fh:
            c = json.load(fh).get('claude_text') or {}
        ar = {'Gaming': 'الألعاب', 'Anime': 'الأنمي', 'Gardening': 'الزراعة'}
        lines = ['• المفتاح %s · سكربت + تعليق صوتي · المعتمِد Gemini للجهتين · القرار بعد 10 فيديو بقياس تيك توك لكل جهة في المحور'
                 % S(c.get('switch') or 'OFF').upper()]
        for p in PILLARS:
            cells = []
            for k, label in (('claude', 'Claude'), ('gemini', 'Gemini')):
                rs = [r for r in rows if S(r.get('pillar')) == p and S(r.get('text_ab')) == k]
                pub = [r for r in rs if S(r.get('published_url'))]
                h3 = _median([num(r.get('tiktok_hold3')) for r in pub])
                yv = _median([num(r.get('yt_avg_view_pct')) for r in pub])
                n3 = sum(1 for r in pub if num(r.get('tiktok_hold3')) is not None)
                cells.append('%s %d سكربت/%d منشور، أول 3 ث %s (%d مقاس)، يوتيوب %s' % (
                    label, len(rs), len(pub), ('%d٪' % round(h3 * 100)) if h3 is not None else '—', n3,
                    ('%d٪' % round(yv)) if yv is not None else '—'))
            lines.append('• %s: %s' % (ar.get(p, p), ' | '.join(cells)))
        sec = '*تجربة نص Claude مقابل Gemini*' + chr(10) + chr(10).join(lines) + chr(10) * 2
        import spend
        today = dt.datetime.now(RIYADH).date()
        by, calls = {}, 0
        for i in range(1, 8):
            d = spend.claude_day((today - dt.timedelta(days=i)).isoformat())
            calls += d['calls']
            for a, u in d['by_agent'].items():
                by[a] = by.get(a, 0.0) + u
        if by or calls:
            sec += ('*صرف رصيد Claude آخر 7 أيام (تقدير بأسعار القائمة)*' + chr(10)
                    + chr(10).join('%s: %.2f$' % (a, u) for a, u in sorted(by.items(), key=lambda kv: -kv[1])[:6]) + chr(10)
                    + 'المجموع: %.2f$ · %d نداء · %s' % (sum(by.values()), calls, claude_balance(S(c.get('credit_usd') or 100)))
                    + chr(10) * 2)
        mark = '*التكلفة التقديرية للأسبوع*'
        return body.replace(mark, sec + mark, 1) if mark in body else body + chr(10) * 2 + sec
    except Exception as e:  # noqa: BLE001 - the digest keeps its other sections
        log('weekly: Claude section skipped (%s)' % e)
        return body


def steam_line(rows):
    # round 57 #1: Gaming renders from 2026-10-14 - official Steam screenshots against generated stills
    try:
        def arm(mode):
            lst = [r for r in rows if S(r.get("status")) == "Published" and S(r.get("pillar")) == "Gaming"
                   and S(r.get("visuals_mode")) == mode and S(r.get("render_submitted_at"))[:10] >= "2026-10-14"]
            h = [num(r.get("tiktok_hold3")) for r in lst if num(r.get("tiktok_hold3")) is not None]
            fb = [num(r.get("fb_views")) for r in lst if num(r.get("fb_views")) is not None]
            return "%d فيديو، أول 3 ث %s، فيسبوك %s" % (len(lst), ("%d٪" % round(100 * sum(h) / len(h))) if h else "—",
                                                       ("%d" % round(sum(fb) / len(fb))) if fb else "—")
        return "• تجربة صور Steam للألعاب (من 14 أكتوبر، القرار بعد 10 لكل جهة): صور اللعبة %s · صور مولّدة %s" % (arm("steam"), arm("ai"))
    except Exception as e:  # noqa: BLE001
        return "• تجربة صور Steam: تعذّرت القراءة (%s)" % str(e)[:80]


def ig_method_line(rows):
    # round 57 #2: Instagram Reels from his Meta app (from 2026-10-14) against the ones Upload-Post sent
    try:
        hist = sb("GET", "slot_history?select=slot_id,note&changed_by=eq.gh:publish:sent-ig&changed_at=gte.2026-09-30T00:00:00Z&limit=500") or []
        how = dict((S(h.get("slot_id")), "meta" if "meta-graph" in S(h.get("note")) else "up") for h in hist if isinstance(h, dict))
        by = dict((S(r.get("slot_id")), r) for r in rows)

        def side(k):
            v = [num(by[s].get("ig_views")) for s, m in how.items() if m == k and s in by and num(by[s].get("ig_views")) is not None]
            return "%d ريل، %s مشاهدة للريل، %d بصفر" % (len(v), ("%d" % round(sum(v) / len(v))) if v else "—", sum(1 for x in v if x == 0))
        per = sb("GET", "publish_config?select=value&key=eq.ig_per_day") or []   # round 60 #1
        n = "2" if S((per[0] if per else {}).get("value")) == "2" else "1"
        return "• انستقرام: من تطبيقك (من 14 أكتوبر) %s · عن طريق Upload-Post %s · الحين %s ريل باليوم" % (side("meta"), side("up"), n)
    except Exception as e:  # noqa: BLE001
        return "• انستقرام حسب طريقة النشر: تعذّرت القراءة (%s)" % str(e)[:80]


def first_comment_line():
    # round 58 #5: the channel's own first comment (round 55 #2) over the last 7 days - Facebook and Instagram from his Meta
    # app (gh:publish:fb-comment / ig-comment). YouTube's rides inside the Upload-Post post and TikTok's API has none.
    try:
        since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
        out = []
        for which, name in (("fb", "فيسبوك"), ("ig", "انستقرام")):
            h = sb("GET", "slot_history?select=note&changed_by=eq.gh:publish:%s-comment&changed_at=gte.%s&limit=500"
                   % (which, since)) or []
            ok = sum(1 for x in h if isinstance(x, dict) and '"ok": true' in S(x.get("note")))
            out.append("%s %d من %d" % (name, ok, len(h)))
        return "• أول تعليق من القناة (آخر 7 أيام، نزل من المحاولات): " + " · ".join(out)
    except Exception as e:  # noqa: BLE001
        return "• أول تعليق من القناة: تعذّرت القراءة (%s)" % str(e)[:80]


def viewer_comments_line(rows):
    # round 60 #3: viewers' comments over the last 7 days - what the reply agent (agents/comments.py) saw and did on
    # Facebook, Instagram and YouTube, plus TikTok's comment count (its API gives the number, never the text).
    try:
        since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=7)
        got = sb("GET", "ops_state?select=payload&state_key=in.(comment-replies,t2-comments,tt-comments)") or []
        pl = [json.loads(S(g.get("payload")) or "{}") for g in got]
        items = next((p.get("items") for p in pl if isinstance(p.get("items"), list)), []) or []
        owner = next((p.get("for_owner", p.get("for_sahan")) for p in pl if "for_owner" in p or "for_sahan" in p), []) or []  # for_sahan: rows written before 2026-12-17
        tt = next((p.get("by_slot") for p in pl if isinstance(p.get("by_slot"), dict)), {}) or {}
        week = [i for i in items if ts(i.get("decided")) >= since.timestamp()]
        out = []
        for k, name in (("facebook", "فيسبوك"), ("instagram", "انستقرام"), ("youtube", "يوتيوب")):
            w = [i for i in week if i.get("platform") == k]
            out.append("%s %d (رد %d، ترك %d)" % (name, len(w), sum(1 for i in w if i.get("posted")),
                                                  sum(1 for i in w if i.get("action") == "skip")))
        recent = set(S(r.get("slot_id")) for r in rows if ts(r.get("published_at")) >= since.timestamp())
        out.append("تيك توك %d تعليق على فيديوهات الأسبوع (العدد بس)" % sum(int(v) for s, v in tt.items() if s in recent))
        why = {}
        for i in week:
            if i.get("action") == "skip" and S(i.get("why")):
                why[S(i.get("why"))[:40]] = why.get(S(i.get("why"))[:40], 0) + 1
        tail = (" · أسباب الترك: " + "، ".join("%s ×%d" % kv for kv in sorted(why.items(), key=lambda kv: -kv[1])[:3])) if why else ""
        tail += (" · %d حساس (رد عليه Claude)" % len(owner)) if owner else ""   # round 69: nothing waits for the owner
        return "• تعليقات المشاهدين (آخر 7 أيام): " + " · ".join(out) + tail
    except Exception as e:  # noqa: BLE001
        return "• تعليقات المشاهدين: تعذّرت القراءة (%s)" % str(e)[:80]


def rivals_line():
    # round 75 #1: the competitor hook radar (youtube.py job=rivals, Saturday 08:30) - the hook types that drew the most
    # views on the month's most-viewed Arabic Shorts, per pillar (our own types are in the hook section above)
    def short(n):
        n = int(n or 0)
        return "%.1fM" % (n / 1e6) if n >= 1e6 else ("%dK" % round(n / 1e3) if n >= 1e3 else str(n))
    try:
        got = sb("GET", "ops_state?select=payload,checked_at&state_key=eq.t2-rivals") or []
        p = json.loads(S((got[0] if got else {}).get("payload")) or "{}")
        ar = {"Anime": "الأنمي", "Gaming": "الألعاب", "Gardening": "الزراعة"}
        parts = []
        for pl in ("Anime", "Gaming", "Gardening"):
            bt = ((p.get("pillars") or {}).get(pl) or {}).get("by_type") or {}
            top = sorted(bt.items(), key=lambda kv: -int((kv[1] or {}).get("median_views") or 0))[:2]
            if top:
                parts.append("%s: %s" % (ar[pl], "، ".join("%s %s" % (k, short((v or {}).get("median_views"))) for k, v in top)))
        if not parts:
            return "• خطّافات المنافسين (يوتيوب): ما فيه بيانات للحين"
        return "• أنجح خطّافات المنافسين (يوتيوب، آخر 30 يوم، وسيط المشاهدات): " + " · ".join(parts)
    except Exception as e:  # noqa: BLE001
        return "• خطّافات المنافسين: تعذّرت القراءة (%s)" % str(e)[:80]


def besttime_line():
    # round 71 #2: Zernio's best posting hours from this account's own posts (zernio.py besttime, Monday 06:05)
    try:
        got = sb("GET", "ops_state?select=payload,checked_at&state_key=eq.t2-besttime") or []
        p = json.loads(S((got[0] if got else {}).get("payload")) or "{}")
        parts = []
        for k, name in (("tiktok", "تيك توك"), ("youtube", "يوتيوب")):
            top = (p.get("platforms") or {}).get(k) or []
            if top:
                parts.append("%s: %s" % (name, "، ".join("%s %02d:00" % (r.get("day"), int(r.get("hour_riyadh") or 0)) for r in top[:3])))
        if not parts:
            return "• أفضل أوقات النشر (Zernio): ما فيه بيانات كافية للحين"
        return "• أفضل أوقات النشر (Zernio، من منشوراتك): " + " · ".join(parts) + " · أوقاتنا: " + S(p.get("our_hours"))
    except Exception as e:  # noqa: BLE001
        return "• أفضل أوقات النشر: تعذّرت القراءة (%s)" % str(e)[:80]


def ending_line(rows):
    # round 55 #1: the ending test - videos published from 2026-10-14 whose narration closes with the question against the
    # other arm: comments (all platforms) and Facebook + Instagram likes per video. Pure.
    import hashlib, re as _re
    arms = {"q": [], "": []}
    for r in rows:
        if S(r.get("status")) != "Published" or S(r.get("published_at"))[:10] < "2026-10-14":
            continue
        sid = S(r.get("slot_id"))
        a = "q" if int(hashlib.md5((sid + ":ending").encode("utf-8")).hexdigest(), 16) % 2 == 0 else ""
        if a == "q" and not _re.search("؟[^.؟]{0,30}\\.?\\s*$", S(r.get("narration"))):
            continue   # narrated before the test began
        arms[a].append(r)

    def side(lst):
        if not lst:
            return "0 فيديو"
        cm = sum(num(r.get("comments")) or 0 for r in lst)
        lk = sum((num(r.get("fb_likes")) or 0) + (num(r.get("ig_likes")) or 0) for r in lst)
        return "%d فيديو، %d تعليق، %.1f لايك للفيديو" % (len(lst), cm, lk / len(lst))
    return "• تجربة نهاية الفيديو بسؤال (من 14 أكتوبر): بسؤال %s · بدون %s" % (side(arms["q"]), side(arms[""]))


def evening_line(rows, side):
    # round 54 #2: the 19:00 / 21:00 evening test (13-26 Oct) - the published videos of each arm, TikTok first 3 s and views
    tz = dt.timezone(dt.timedelta(hours=3))
    arms = {19: [], 21: []}
    try:   # round 56 #2: the test runs a day longer for each day an unpaid Upload-Post held publishing
        from publisher import evening_end
        end = evening_end()
    except Exception:  # noqa: BLE001
        end = "2026-10-26"
    for r in rows:
        if S(r.get("status")) != "Published" or num(r.get("tiktok_hold3")) is None:
            continue
        try:
            d = dt.datetime.fromisoformat(S(r.get("published_at")).replace("Z", "+00:00")).astimezone(tz)
        except ValueError:
            continue
        if "2026-10-13" <= d.date().isoformat() <= end and d.hour in (19, 20, 21, 22):
            arms[19 if d.hour < 21 else 21].append(r)

    def views(lst):
        v = [num(r.get("tiktok_views")) for r in lst if num(r.get("tiktok_views")) is not None]
        return ("%d" % round(sum(v) / len(v))) if v else "—"
    return "• تجربة المساء (13-26 أكتوبر): 7 المغرب %s، مشاهدات تيك توك %s · 9 الليل %s، مشاهدات %s" % (
        side(arms[19]), views(arms[19]), side(arms[21]), views(arms[21])) + (
        "" if end == "2026-10-26" else " · تمدّدت لين %s بعدد أيام توقف Upload-Post" % end)


def gardening_line(rows):
    # round 91 #6 (2026-10-24, approved by the owner): Gardening held the fewest TikTok viewers past 3 s (21% against 35% for
    # Anime, 14 days to 2026-10-23); round 90 made its first sentence name one plant from the renders of 2026-10-25 on.
    # Those renders against the 30 days of renders before them.
    try:
        since = "2026-10-25"
        start = (dt.date(2026, 10, 25) - dt.timedelta(days=30)).isoformat()
        g = [r for r in rows if S(r.get("pillar")) == "Gardening" and S(r.get("status")) == "Published"
             and num(r.get("tiktok_hold3")) is not None]
        after = [r for r in g if S(r.get("render_submitted_at"))[:10] >= since]
        before = [r for r in g if start <= S(r.get("render_submitted_at"))[:10] < since]

        def side(lst):
            if not lst:
                return "ما فيه فيديو مقاس للحين"
            h = [num(r.get("tiktok_hold3")) for r in lst]
            w = [num(r.get("tiktok_avg_watch")) for r in lst if num(r.get("tiktok_avg_watch")) is not None]
            return "%d فيديو، أول 3 ث %d٪، متوسط المشاهدة %s ث" % (
                len(lst), round(100 * sum(h) / len(h)), ("%.1f" % (sum(w) / len(w))) if w else "—")
        return "• أول جملة في الزراعة (نبتة وحدة، الدور 90): من %s ← %s · الـ30 يوم قبلها ← %s" % (since, side(after), side(before))
    except Exception as e:  # noqa: BLE001 - one line, never the whole digest
        return "• أول جملة في الزراعة: تعذّر الحساب (%s)" % str(e)[:80]


def meta_reach_line(rows):
    # round 94 #3 (2026-10-25, approved by the owner): Reels from his Meta app either reach about 100-400 people or nobody -
    # Facebook since the app went live (2026-10-23): 3 of 8 reached 96-218 and 5 got 0-3, the numbers read from Facebook
    # itself; Instagram: 6 of 25 since 10-04. Read only: Reels a day old or more in the last 14 days, reached (50+)
    # against zero (under 5), side by side on what we control - publish hour, pillar, length, hashtags, caption length.
    try:
        now = dt.datetime.now(dt.timezone.utc).timestamp()
        live = dt.datetime(2026, 10, 23, 8, 20, tzinfo=dt.timezone.utc).timestamp()
        ar = {"Anime": "أنمي", "Gaming": "ألعاب", "Gardening": "زراعة"}
        out = []
        for col, name, start in (("fb_views", "فيسبوك", max(live, now - 14 * 86400)), ("ig_views", "انستقرام", now - 14 * 86400)):
            lst = []
            for r in rows:
                t, v = ts(r.get("published_at")), num(r.get(col))
                if S(r.get("status")) == "Published" and v is not None and start <= t <= now - 86400:
                    lst.append((r, t, v))
            hit = [x for x in lst if x[2] >= 50]
            zero = [x for x in lst if x[2] < 5]

            def feat(xs):
                if not xs:
                    return "—"
                hours = sorted(set(dt.datetime.fromtimestamp(x[1], RIYADH).hour for x in xs))
                ps = "، ".join("%s %d" % (ar[p], n) for p, n in
                              ((p, sum(1 for x in xs if S(x[0].get("pillar")) == p)) for p in PILLARS) if n)
                d = [num(x[0].get("duration_sec")) for x in xs if num(x[0].get("duration_sec")) is not None]
                tags = [len(re.findall(r"#\w", S(x[0].get("hashtags")))) for x in xs]
                cap = [len(S(x[0].get("caption"))) for x in xs]
                return "الساعات %s · %s · المدة %s ث · هاشتاقات %.1f · الوصف %d حرف" % (
                    "/".join(str(h) for h in hours), ps or "—", ("%.1f" % (sum(d) / len(d))) if d else "—",
                    sum(tags) / float(len(tags)), round(sum(cap) / float(len(cap))))
            out.append("• %s (الدور 94 #3): وصلت %d من %d ← %s | صفر %d ← %s" % (
                name, len(hit), len(lst), feat(hit), len(zero), feat(zero)))
        return chr(10).join(out)
    except Exception as e:  # noqa: BLE001 - one line, never the whole digest
        return "• وصول ريلز ميتا: تعذّر الحساب (%s)" % str(e)[:80]


def yt_position_line(rows):
    # round 105 #3 (2026-11-04, approved by the owner): from 2026-10-15 to 2026-11-02 the day's fourth YouTube upload averaged
    # 22 views (16 of 18 under 50) against 397 for the first three; round 105 #1 keeps Gardening out of it and puts Anime
    # first. YouTube views by the upload's place in its Riyadh day - last 14 days, videos 48 h old or more.
    try:
        now = dt.datetime.now(dt.timezone.utc).timestamp()
        ar = {"Anime": "أنمي", "Gaming": "ألعاب", "Gardening": "زراعة"}
        pub = sorted([(ts(r.get("published_at")), r) for r in rows if S(r.get("status")) == "Published"
                      and S(r.get("youtube_video_id")) and ts(r.get("published_at"))], key=lambda x: x[0])
        seen, by = {}, {}
        for t, r in pub:
            day = dt.datetime.fromtimestamp(t, RIYADH).date()
            seen[day] = seen.get(day, 0) + 1
            if now - 14 * 86400 <= t <= now - 2 * 86400:
                by.setdefault(min(seen[day], 4), []).append(r)
        names = {1: "الأول", 2: "الثاني", 3: "الثالث", 4: "الرابع وبعده"}
        cells = []
        for k in (1, 2, 3, 4):
            lst = by.get(k, [])
            v = [num(r.get("views")) or 0 for r in lst]
            cell = "%s %d فيديو، متوسط %s، تحت 50: %d" % (names[k], len(v), round(sum(v) / len(v)) if v else "—",
                                                          sum(1 for x in v if x < 50))
            if k == 4 and lst:
                cell += " (%s)" % "، ".join("%s %d" % (ar[p], n) for p, n in
                                            ((p, sum(1 for r in lst if S(r.get("pillar")) == p)) for p in PILLARS) if n)
            cells.append(cell)
        return "• يوتيوب حسب ترتيب الرفع باليوم (الدور 105 #3، آخر 14 يوم): " + " · ".join(cells)
    except Exception as e:  # noqa: BLE001 - one line, never the whole digest
        return "• يوتيوب حسب ترتيب الرفع: تعذّر الحساب (%s)" % str(e)[:80]


def add_rules_check(body, rows):
    # round 53 #2: did the round-52 rules help? TikTok first 3 seconds of the published videos whose spoken opening / on-screen
    # hook starts with a command verb against the rest, how many renders since 2026-10-12 still carry one (should be 0),
    # and the pillar split of the renders since the 35/40/25 change.
    try:
        from approver import command_opening
        since = "2026-10-12"
        hk = lambda r: S(r.get("hook")).split(chr(10) * 2)[0]
        pub = [r for r in rows if S(r.get("status")) == "Published" and num(r.get("tiktok_hold3")) is not None]

        def side(lst):
            h = [num(r.get("tiktok_hold3")) for r in lst]
            return "%d فيديو، أول 3 ث %s" % (len(h), ("%d٪" % round(100 * sum(h) / len(h))) if h else "—")
        nar_c = [r for r in pub if command_opening(S(r.get("narration")))]
        hook_c = [r for r in pub if command_opening(hk(r))]
        new = [r for r in rows if S(r.get("video_url")) and S(r.get("render_submitted_at"))[:10] >= since]
        new_c = sum(1 for r in new if command_opening(S(r.get("narration"))) or command_opening(hk(r)))
        counts = dict((p, sum(1 for r in new if S(r.get("pillar")) == p)) for p in pillars.SPLIT)
        tot = sum(counts.values())
        mix = " · ".join("%s %d٪ (الهدف %d٪)" % (p, round(100.0 * counts[p] / tot) if tot else 0, round(100 * pillars.SPLIT[p]))
                         for p in pillars.SPLIT)
        lines = ["*قواعد الدور 52: هل فادت؟*",
                 "• الصوت يبدأ بفعل أمر: %s · غيره: %s" % (side(nar_c), side([r for r in pub if r not in nar_c])),
                 "• خطّاف الشاشة يبدأ بفعل أمر: %s · غيره: %s" % (side(hook_c), side([r for r in pub if r not in hook_c])),
                 "• من %s: %d رندر، منها %d فيها فعل أمر (المفروض صفر)" % (since, len(new), new_c),
                 "• نسب الرندر من %s (%d رندر): %s" % (since, tot, mix)]
        lines.append(evening_line(rows, side))   # round 54 #2
        lines.append(ending_line(rows))   # round 55 #1
        lines.append(first_comment_line())   # round 58 #5
        lines.append(viewer_comments_line(rows))   # round 60 #3
        lines.append(besttime_line())   # round 71 #2
        lines.append(rivals_line())   # round 75 #1
        lines.append(steam_line(rows))   # round 57 #1
        lines.append(ig_method_line(rows))   # round 57 #2
        lines.append(gardening_line(rows))   # round 91 #6
        lines.append(meta_reach_line(rows))   # round 94 #3
        lines.append(yt_position_line(rows))   # round 105 #3
        sec = chr(10).join(lines) + chr(10) * 2
        mark = "*التكلفة التقديرية للأسبوع*"
        return body.replace(mark, sec + mark, 1) if mark in body else body + chr(10) * 2 + sec
    except Exception as e:  # noqa: BLE001 - the digest keeps its other sections
        log("weekly: rules check skipped (%s)" % e)
        return body


def add_writer_quality(body, rows):
    # round 51 #2: the writer A/B judged on quality too - the second reviewer's verdicts of the last 7 days per writer
    # (send-backs = clear errors; style = heavy-MSA notes). The arm comes from the reviewer's [arm=...] tag, else text_ab.
    try:
        since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%S")
        hist = sb("GET", "slot_history?select=slot_id,changed_by,note&changed_by=like.gh:reviewer*&changed_at=gt." + since + "&limit=5000") or []
        if not hist:
            return body
        arm_of = {S(r.get("slot_id")): S(r.get("text_ab")) for r in rows}
        names = {"claude": "Claude", "gemini": "Gemini", "": "قبل التجربة (Gemini)"}
        stat = {}
        for h in hist:
            note, by = S(h.get("note")), S(h.get("changed_by"))
            m = re.search(r"\[arm=(\w*)\]", note)
            arm = m.group(1) if m else arm_of.get(S(h.get("slot_id")), "")
            arm = arm if arm in ("claude", "gemini") else ""
            s = stat.setdefault(arm, {"n": 0, "back": 0, "style": 0})
            s["n"] += 1
            if by in ("gh:reviewer:send-back", "gh:reviewer:again"):
                s["back"] += 1
            if "أسلوب:" in note:
                s["style"] += 1
        lines = ["• %s: راجع %d · رجّع %d (%d%%) · ملاحظات فصحى %d" % (names[a], s["n"], s["back"], round(100.0 * s["back"] / s["n"]), s["style"])
                 for a, s in ((a, stat.get(a)) for a in ("claude", "gemini", "")) if s and s["n"]]
        sec = "*جودة الكاتبين (المراجع الثاني، آخر 7 أيام)*" + chr(10) + chr(10).join(lines) + chr(10) * 2
        mark = "*التكلفة التقديرية للأسبوع*"
        return body.replace(mark, sec + mark, 1) if mark in body else body + chr(10) * 2 + sec
    except Exception as e:  # noqa: BLE001 - the digest keeps its other sections
        log("weekly: writer quality section skipped (%s)" % e)
        return body


def add_originality(body, rows):
    # round 49 #2: YouTube cut the reach of Shorts that repeat one template (Oct 2026). Read-only watch over the last 21
    # days: openings sharing their first two words, titles sharing their first two words, near-identical openings (first
    # six words), and how many videos still carry stock visuals. Flags when the writer needs a no-repeat rule.
    try:
        now = dt.datetime.now(dt.timezone.utc).timestamp()

        def recent(r):
            t = ts(r.get('published_at')) or ts(r.get('render_submitted_at'))
            return bool(t) and now - t <= 21 * 86400

        def words(s, n):
            return ' '.join(re.sub(r'[^\w\s]', ' ', S(s)).split()[:n])
        rs = [r for r in rows if len(S(r.get('narration')).split()) > 5 and recent(r)]
        op, ti, near = {}, {}, {}
        for r in rs:
            op.setdefault(words(r.get('narration'), 2), []).append(r)
            near.setdefault(words(r.get('narration'), 6), []).append(r)
            if S(r.get('title_seo')):
                ti.setdefault(words(r.get('title_seo'), 2), []).append(r)
        rep_op = sorted(((k, len(v)) for k, v in op.items() if k and len(v) >= 2), key=lambda x: -x[1])
        rep_ti = sorted(((k, len(v)) for k, v in ti.items() if k and len(v) >= 3), key=lambda x: -x[1])
        n_near = sum(len(v) for k, v in near.items() if k and len(v) >= 2)
        vids = [r for r in rs if S(r.get('video_url'))]
        stock = [r for r in vids if S(r.get('visuals_mode')) == 'stock']
        lines = ['• %d سكربت آخر 21 يوم' % len(rs),
                 '• افتتاحيات تتكرر (أول كلمتين): ' + ('، '.join('«%s» ×%d' % x for x in rep_op[:4]) if rep_op else 'ولا وحدة'),
                 '• عناوين بنفس البداية (3 فأكثر): ' + ('، '.join('«%s» ×%d' % x for x in rep_ti[:4]) if rep_ti else 'ولا وحدة'),
                 '• افتتاحيات شبه متطابقة (أول 6 كلمات): %d' % n_near,
                 '• صور ستوك بدل المولّدة: %d من %d فيديو' % (len(stock), len(vids))]
        flag = len(rep_op) >= 3 or n_near > 0 or (len(vids) > 0 and len(stock) * 5 > len(vids))
        lines.append('• الحكم: ' + ('⚠️ فيه تكرار — يستاهل قاعدة منع تكرار في الكاتب' if flag else 'سليم، ما فيه قالب مكرر'))
        sec = '*أصالة المحتوى (يوتيوب يقلل وصول المكرر)*' + chr(10) + chr(10).join(lines) + chr(10) * 2
        mark = '*التكلفة التقديرية للأسبوع*'
        return body.replace(mark, sec + mark, 1) if mark in body else body + chr(10) * 2 + sec
    except Exception as e:  # noqa: BLE001 - the digest keeps its other sections
        log('weekly: originality section skipped (%s)' % e)
        return body


def add_automaton(body, rows):
    # round 44 #6: is the Conway automaton worth keeping? Its game-release videos (slot ids ...-TT-AU<n>) against the
    # other Gaming videos published since its first one, all at least 3 days old. Decide after 6 measured automaton videos.
    try:
        now = dt.datetime.now(dt.timezone.utc).timestamp()
        pub = [r for r in rows if S(r.get('published_url')) and S(r.get('published_at'))
               and now - ts(r.get('published_at')) >= 3 * 86400]
        au = [r for r in pub if re.search(r'-TT-AU\d+$', S(r.get('slot_id')))]
        since = min((S(r.get('published_at'))[:10] for r in au), default='')
        au_ids = {S(r.get('slot_id')) for r in au}
        other = [r for r in pub if S(r.get('pillar')) == 'Gaming' and S(r.get('slot_id')) not in au_ids
                 and (not since or S(r.get('published_at'))[:10] >= since)]
        try:
            ideas = sb('GET', 'automaton_ideas?select=status') or []
        except Exception:  # noqa: BLE001
            ideas = []
        cnt = {}
        for i in ideas:
            cnt[S(i.get('status'))] = cnt.get(S(i.get('status')), 0) + 1

        def med(rs, k, pct=False):
            v = _median([num(r.get(k)) for r in rs])
            return '—' if v is None else (('%d٪' % round(v)) if pct else '%d' % v)
        lines = ['• أفكار الأوتوماتون: %d وصلت · %d انتقلت للإنتاج · %d انرفضت' % (len(ideas), cnt.get('promoted', 0), cnt.get('rejected', 0))]
        for label, rs in (('فيديوهات الأوتوماتون', au), ('باقي Gaming بنفس الفترة', other)):
            lines.append('• %s: %d · يوتيوب %s مشاهدة (نسبة %s) · فيسبوك %s · تيك توك %s' % (
                label, len(rs), med(rs, 'views'), med(rs, 'yt_avg_view_pct', True), med(rs, 'fb_views'), med(rs, 'tiktok_views')))
        lines.append('• القرار بعد 6 فيديوهات مقاسة من الأوتوماتون (الحين %d)' % len(au))
        sec = '*هل الأوتوماتون يستاهل؟*' + chr(10) + chr(10).join(lines) + chr(10) * 2
        mark = '*التكلفة التقديرية للأسبوع*'
        return body.replace(mark, sec + mark, 1) if mark in body else body + chr(10) * 2 + sec
    except Exception as e:  # noqa: BLE001 - the digest keeps its other sections
        log('weekly: automaton section skipped (%s)' % e)
        return body


def exact_billing(now, days_in):
    # round 114 #1 (2026-11-06, approved by the owner): the month in GitHub's own bill (t2-actions-billing, written each
    # morning at 10:25 UTC by the Supabase guard guard_actions_billing), or None when it is missing, failed, from another
    # month or older than 30 h - then the run-list estimate stays. The rest of the month runs at the mean of the last 7
    # full days (heavy test days included); the free 2,000 minutes come off in money - at this month's runner mix while
    # GitHub still discounts everything, and as the discount GitHub actually gave once the bill turns positive.
    try:
        ops, _ = read_state()
        row = ops.get('t2-actions-billing') or {}
        b = payload_of(ops, 't2-actions-billing')
        # 2026-12-17: the guard also writes -WARN (>= 1,700 min) and -BLOCKED (free minutes gone, $0 budget); both carry a
        # good bill, only -FAIL means it was not read
        if S(row.get('verdict')) not in ('ACTIONS-BILLING-OK', 'ACTIONS-BILLING-WARN', 'ACTIONS-BILLING-BLOCKED') \
                or S(b.get('month')) != now.strftime('%Y-%m'):
            return None
        at = dt.datetime.fromisoformat(S(b.get('fetched_at')).replace('Z', '+00:00'))
        if now - at > dt.timedelta(hours=30):
            return None
        today = now.date().isoformat()
        days = sorted(b.get('by_day') or [], key=lambda d: S(d.get('day')))
        full = [num(d.get('gross')) or 0.0 for d in days if S(d.get('day')) < today][-7:]
        tot = b.get('totals') or {}
        gross, disc, net, used = [num(tot.get(k)) or 0.0 for k in ('gross', 'discount', 'net', 'minutes')]
        if not full or used <= 0:
            return None
        rate = sum(full) / len(full)
        today_gross = sum(num(d.get('gross')) or 0.0 for d in days if S(d.get('day')) == today)
        month_gross = gross + max(0.0, rate * (days_in - now.day + 1) - today_gross)
        free = disc if net > 0.005 else max(disc, ACTIONS_FREE_MIN * gross / used)
        month_net = max(0.0, month_gross - free)
        stop_day = 0
        if month_net > ACTIONS_BUDGET_USD:
            need = ACTIONS_BUDGET_USD + free - (gross - today_gross)   # gross still to spend from the start of today
            stop_day = min(days_in, now.day + (int(need / rate) if rate > 0 and need > 0 else 0))
        return {'minutes': int(used), 'gross': round(gross, 2), 'net': round(net, 2), 'rate_usd_day': round(rate, 2),
                'days_used': len(full), 'month_gross': round(month_gross, 2), 'free_usd': round(free, 2),
                'month_net': round(month_net, 2), 'stop_day': stop_day, 'fetched_at': S(b.get('fetched_at'))}
    except Exception as e:  # noqa: BLE001 - the estimate stays
        log('weekly: exact Actions bill skipped (%s)' % e)
        return None


def add_actions_minutes(body):
    # round 30 #7: GitHub Actions minutes this month — the repo is private, so the account's monthly allowance applies
    # (Free 2,000 / Pro 3,000). Estimated from the run list: each completed run's wall time rounded up to a minute, the
    # way a one-job run is billed. t2-actions-minutes asks for attention once the month is on course to pass 80 % of the
    # Free allowance. The exact figure: https://github.com/settings/billing/summary. Any error leaves the digest as it was.
    try:
        tok, repo = S(os.environ.get('GH_TOKEN')), S(os.environ.get('GITHUB_REPOSITORY')) or 'Tokyo503/tokyo-video-render'
        now = dt.datetime.now(dt.timezone.utc)
        first = now.date().replace(day=1)
        mins, runs, by, last24 = 0, 0, {}, 0.0
        for page in range(1, 41):
            code, txt = _req('https://api.github.com/repos/%s/actions/runs?status=completed&per_page=100&page=%d&created=%%3E%%3D%s'
                             % (repo, page, first.isoformat()), 'GET',
                             {'Authorization': 'Bearer ' + tok, 'Accept': 'application/vnd.github+json'}, None)
            if code != 200:
                raise RuntimeError('runs list HTTP %d' % code)
            items = (json.loads(txt) or {}).get('workflow_runs') or []
            for r in items:
                try:
                    a = dt.datetime.fromisoformat(S(r.get('run_started_at')).replace('Z', '+00:00'))
                    b = dt.datetime.fromisoformat(S(r.get('updated_at')).replace('Z', '+00:00'))
                except ValueError:
                    continue
                m = max(1, math.ceil((b - a).total_seconds() / 60.0))
                if S(r.get('created_at')) >= SLIM_SINCE and S(r.get('path')).split('@')[0].rsplit('/', 1)[-1] in SLIM_WORKFLOWS:
                    m = m / 3.0   # round 33 #1: slim runner, a third of the 2-core price
                mins += m
                if b >= now - dt.timedelta(hours=24):
                    last24 += m   # round 34 #5: the last 24 hours' pace
                runs += 1
                by[S(r.get('name'))] = by.get(S(r.get('name')), 0) + m
            if len(items) < 100:
                break
        days_in = (dt.date(first.year + first.month // 12, first.month % 12 + 1, 1) - first).days
        elapsed = max(1.0, (now - dt.datetime(first.year, first.month, first.day, tzinfo=dt.timezone.utc)).total_seconds() / 86400.0)
        # round 34 #5: the rest of the month at the last 24 hours' pace (minutes a day), not the month's average - the
        # average kept the early heavy days (patch sessions, all on the 2-core runner) in the forecast long after the
        # slim move cut the pace
        rate = last24 if elapsed >= 2 else mins / elapsed
        proj = int(mins + rate * max(0.0, days_in - elapsed))
        # round 33 #2: judged in money, not against the free 2,000 - he pays the overage up to his 25$ budget (stop usage
        # at limit), so the alarm is the budget running out, and the day GitHub would stop every run is shown
        over = max(0.0, proj - ACTIONS_FREE_MIN) * ACTIONS_USD_MIN
        cap_min = ACTIONS_FREE_MIN + ACTIONS_BUDGET_USD / ACTIONS_USD_MIN
        stop_day = int(elapsed + max(0.0, cap_min - mins) / rate) + 1 if rate > 0 and proj > cap_min else 0
        high = over > ACTIONS_BUDGET_USD * 0.8
        top = ' · '.join('%s %d' % (k, v) for k, v in sorted(by.items(), key=lambda kv: -kv[1])[:5])
        cost = 'زيادة تقديرية %.0f$ من حد %.0f$' % (over, ACTIONS_BUDGET_USD) + (
            ('، يوصل الحد ويوقف GitHub كل التشغيل يوم %d من الشهر' % stop_day) if stop_day else '')
        note = 'دقائق GitHub Actions هذا الشهر (تقدير): %d دقيقة من %d تشغيل، والمتوقع لآخر الشهر %d — %s. الأكثر: %s' % (
            mins, runs, proj, cost, top)
        # round 114 #1 (2026-11-06, approved by the owner): the verdict comes from GitHub's own bill when the Supabase guard
        # read it in the last 30 h (t2-actions-billing) - the run-list estimate above spread one heavy test day over the
        # whole month (ACTIONS-HIGH, «stops on the 29th» on 2026-11-06 while GitHub had billed 0$). The list still gives 'top'.
        ex = exact_billing(now, days_in)
        if ex:
            over, stop_day = ex['month_net'], ex['stop_day']
            high = over > ACTIONS_BUDGET_USD * 0.8
            cost = 'الفاتورة المتوقعة %.0f$ من حد %.0f$ (معدل آخر %d أيام كاملة %.2f$ باليوم قبل الخصم المجاني)' % (
                over, ACTIONS_BUDGET_USD, ex['days_used'], ex['rate_usd_day']) + (
                ('، يوصل الحد ويوقف GitHub كل التشغيل يوم %d من الشهر' % stop_day) if stop_day else '')
            note = 'دقائق GitHub Actions هذا الشهر (رقم GitHub): %d دقيقة، %.2f$ قبل الخصم المجاني و%.2f$ فعلي — %s. الأكثر (من قائمة التشغيل): %s' % (
                ex['minutes'], ex['gross'], ex['net'], cost, top)
        put_state('t2-actions-minutes', 'ACTIONS-HIGH' if high else 'ACTIONS-OK',
                  {'month_to_date': int(mins), 'runs': runs, 'projected': proj, 'overage_usd': round(over, 2), 'stop_day': stop_day,
                   'price_usd_min': ACTIONS_USD_MIN, 'budget_usd': ACTIONS_BUDGET_USD, 'top': by, 'note': note,
                   'exact': 'https://github.com/settings/billing/summary', 'runner': 'github-actions weekly.py (round 30 #7, round 33 #2)',
                   'source': 'github-billing' if ex else 'run-list-estimate', 'billing': ex or {}},   # round 114 #1
                  needs_action='yes' if high else 'no', writer='gh:weekly')
        sec = '*دقائق GitHub Actions (%s)*\nهذا الشهر %d دقيقة · %s%s\n\n' % (   # round 114 #1: GitHub's bill when there is one
            'رقم GitHub' if ex else 'تقدير', ex['minutes'] if ex else mins, cost if ex else 'المتوقع %d · %s' % (proj, cost), ' ⚠️' if high else '')
        m = re.search(r'• الشهر كامل \(تقدير\): (\d+)\$(.*?)زيادة GitHub Actions (\d+)\$', body)
        if m:   # the month line was written before the runs were counted - put the measured overage into it
            gh = min(over, ACTIONS_BUDGET_USD)
            body = body[:m.start()] + '• الشهر كامل (تقدير): %d$%sزيادة GitHub Actions %.0f$' % (
                int(m.group(1)) - int(m.group(3)) + int(round(gh)), m.group(2), gh) + body[m.end():]
        mark = '*تدوير الأفكار القديمة*'
        return body.replace(mark, sec + mark, 1) if mark in body else body + chr(10) * 2 + sec
    except Exception as e:  # noqa: BLE001
        log('weekly: Actions minutes skipped (%s)' % e)
        return body


def ran_today(ops, key):
    at = S((ops.get(key) or {}).get("checked_at"))
    return bool(at) and at[:10] == dt.datetime.now(RIYADH).strftime("%Y-%m-%d")


def run_digest(rows, ops):
    if ran_today(ops, "t2-weekly") and not FORCE and not DRY_RUN:
        log("t2-weekly already written today — this run steps aside."); return
    title, body = compose_digest(rows, ops)
    log("---- %s ----\n%s\n----" % (title, body))
    d = dt.datetime.now(RIYADH).strftime("%Y-%m-%d")
    content = "---\ntype: weekly-digest\ndate: %s\nsource: github-actions agents/weekly.py\ntags: [tokyo503, digest]\n---\n\n# موجز القناة الأسبوعي — %s\n\n%s\n" % (
        d, d, re.sub(r"\*([^*\n]+)\*", r"**\1**", body))
    if DRY_RUN:
        log("  [dry-run] would send the e-mail, write vault/90-Logs/Reports/%s-weekly-digest.md and t2-weekly" % d); return
    from vault_agents import Vault
    v = Vault()
    v.put("vault/90-Logs/Reports/%s-weekly-digest.md" % d, content, "[gh] weekly digest " + d)
    v.commit_push()
    code = alert(title, body)
    put_state("t2-weekly", "WEEKLY-OK" if code == 204 else "WEEKLY-FAIL",
              {"http": code, "note": "الموجز الأسبوعي أُرسل عبر قناة n8n-alert في GitHub (بريد) من agents/weekly.py. قراءة فقط."}, writer="gh:weekly")
    if code != 204:
        raise SystemExit("weekly digest e-mail dispatch failed: HTTP %d" % code)


def run_snapshot(rows, ops):
    d = dt.datetime.now(RIYADH).strftime("%Y-%m-%d")
    drop = {"script", "narration", "caption", "production_brief", "hashtags", "cta", "onscreen_text", "narration_rules"}
    lite = [{k: v for k, v in r.items() if k not in drop and v not in ("", None)} for r in rows]
    counts = {}
    for r in rows:
        s = S(r.get("status")) or "—"; counts[s] = counts.get(s, 0) + 1
    state = [dict({"state_key": k}, **v) for k, v in ops.items()]
    fm = lambda typ, n: "---\ntype: %s\ndate: %s\nrows: %d\nsource: github-actions weekly snapshot (Supabase + ops-state bridge)\ntags: [tokyo503, backup]\n---\n\n" % (typ, d, n)
    slots_md = (fm("slots-snapshot", len(lite)) + "# slots — %s\n\n" % d + "\n".join("- %s: %d" % (k, counts[k]) for k in sorted(counts))
                + "\n\n> النصوص الطويلة محذوفة من هذه النسخة؛ موجودة في 40-Content/Generated.\n\n```json\n"
                + json.dumps(lite, ensure_ascii=False, indent=1) + "\n```\n")
    state_md = fm("ops-state-snapshot", len(state)) + "# ops_state — %s\n\n```json\n" % d + json.dumps(state, ensure_ascii=False, indent=1) + "\n```\n"
    log("snapshot %s: %d slots (%s), %d ops_state keys" % (d, len(lite), ", ".join("%s %d" % (k, counts[k]) for k in sorted(counts)), len(state)))
    if len(lite) < 50 or len(state) < 10:
        raise SystemExit("snapshot too small — refusing to write a partial backup")
    from vault_agents import Vault
    v = Vault()
    if v.exists("vault/90-Logs/Metrics/%s-slots.md" % d) and not FORCE and not DRY_RUN:
        log("today's snapshot already exists — this run steps aside."); return
    v.put("vault/90-Logs/Metrics/%s-slots.md" % d, slots_md, "[gh] weekly slots snapshot " + d)
    v.put("vault/90-Logs/Metrics/%s-ops-state.md" % d, state_md, "[gh] weekly ops_state snapshot " + d)
    v.commit_push()


if __name__ == "__main__":
    job = S(os.environ.get("JOB")) or "digest"
    log("weekly job=%s dry_run=%s force=%s" % (job, DRY_RUN, FORCE))
    rows, ops = load()
    if job in ("digest", "all"):
        run_digest(rows, ops)
    if job in ("snapshot", "all"):
        run_snapshot(rows, ops)
    if job == "minutes":   # round 34 #5: daily recount (13:30 Riyadh) so the brief's GitHub-minutes alarm follows the real month
        add_actions_minutes("")
