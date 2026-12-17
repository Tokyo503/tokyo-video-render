# -*- coding: utf-8 -*-
"""Tokyo 503 — stage 3: render dispatcher on GitHub Actions (port of n8n vVfxMPJDQT4SfZBZ).

Reads Supabase `slots`, picks up to 4 renderable slots (degraded re-renders first, max 2),
decides narration / voice / music / visuals / caption style exactly like the n8n dispatcher,
then (only when DRY_RUN=0) claims each slot with an optimistic version lock and fires the
`render` repository_dispatch, 20 s apart. DRY_RUN=1 (default) only prints the plan so it can
be compared against the n8n run before the cutover.

The voice / caption experiment switches are read from config/experiments.json (round 33 #5), the
same file the analysers, guards and weekly digest read, so changing an experiment is a commit.
"""
import json, os, re, time, urllib.parse, datetime as dt
from common import sb, get_slots, llm, S, sig, DRY_RUN, _req, _avoid_sync_window, log, add_history
import pillars
import lanes   # round 84 #1/#2
from approver import DIRECTIVE  # round 25 #2: the same viewing-directive detector the approver and narrator use

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
# round 33 #5: the experiment switches live in ONE file, config/experiments.json - the analysers, guards, weekly digest,
# motion and length tests already read it there, while this dispatcher still read stale copies in agents/config.json
# (so the caption A/B the analyser switched ON on 2026-10-05 never reached the render). Unreadable = experiments OFF.
try:
    _EXP = json.load(open(os.path.join(HERE, "..", "config", "experiments.json"), encoding="utf-8"))
except (OSError, ValueError):
    _EXP = {}
_VE = _EXP.get("voice_experiment") if isinstance(_EXP.get("voice_experiment"), dict) else {"verdict": _EXP.get("voice_experiment")}
CFG["voice_experiment"] = S(_VE.get("verdict")).upper() == "ON"
CFG["edge_by_pillar"] = _VE.get("edge_by_pillar") or {}
CFG["caption_experiment"] = S(_EXP.get("caption_experiment")).upper() == "ON"
NOW = dt.datetime.now(dt.timezone.utc)
REPO = os.environ.get("GITHUB_REPOSITORY", "Tokyo503/tokyo-video-render")
GH_TOKEN = os.environ.get("GH_TOKEN", "")
MAX_PICKS = max(1, min(4, int(os.environ.get("MAX_PICKS") or 4)))  # supervised manual runs can fire fewer

def ts(v):
    v = S(v)
    if not v:
        return None
    try:
        d = dt.datetime.fromisoformat(v.replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None

def L(v):
    return len(str(v if v is not None else ""))

def text_ok(r):
    return L(r.get("script")) > 100 and L(r.get("hook")) > 15 and S(r.get("title_seo")) != "" \
        and S(r.get("format")).lower() != "long-form"

def lease_free(r):
    lease = ts(r.get("lease_until"))
    return not (lease is not None and lease > NOW)

def degraded(r):
    return (S(r.get("pillar")) in ("Anime", "Gaming") and S(r.get("visuals_mode")) == "stock-fallback") \
        or S(r.get("caption_mode")) == "weighted"

SHARE = dict(pillars.SPLIT)   # round 24 #3: the channel's pillar split - from config/pillars.json (round 31 #3)
READY_PER_DAY, READY_FULL_DAYS, READY_THIN_DAYS = 4, 4, 2   # round 85 #1: ~4 publishes a day; full at 4 days, thin under 2


def pick_cap(rerenders, env=None):
    """2026-12-02: a re-render of a held video (weighted captions / stock fallback) took one of the day's MAX_PICKS, so the
    day after a hold the render made 3 new videos for 4 publish runs: on 12-02 the 13:00 run had nothing (TGA1 held for
    weighted captions, re-rendered in the 14:15 batch). Re-renders now come on top of the day's picks. RERENDER_EXTRA=0
    rolls back; a supervised run with max_picks under 4 keeps its own cap."""
    env = os.environ if env is None else env
    if S(env.get("RERENDER_EXTRA")) == "0" or MAX_PICKS < 4:
        return MAX_PICKS
    return MAX_PICKS + max(0, min(2, rerenders))


def balanced(rows, rerender, ok):
    '''Round 24 #3: fill the day's batch from the pillar furthest below its 40/30/30 target, counting what was
    rendered in the last 7 days (render_submitted_at) plus the picks so far, at most 2 picks per pillar a day while
    another pillar can take one. Oldest slot first inside a pillar,
    degraded re-renders still first (max 2). Sorting the whole queue by slot_id starved Gardening: its ids are
    newer, so 1 of 24 renders in the week to 1 Oct was Gardening while its Approved share was 21%.'''
    week = NOW - dt.timedelta(days=7)
    done = dict((p, 0) for p in SHARE)
    for r in rows:
        sub, p = ts(r.get('render_submitted_at')), S(r.get('pillar'))
        if sub is not None and sub > week and p in done:
            done[p] += 1
    seen = dict(done)
    # round 26 #6: a pillar more than 10 points over its 7-day target (from 10 renders up) takes at most 1 render a day
    # while another pillar can take one (Gaming was 64% against 50% on 2026-10-02)
    tot = sum(seen.values())
    over = set(p for p in SHARE if tot >= 10 and float(seen.get(p, 0)) / tot - SHARE[p] > 0.10)
    # round 85 #1: ready videos (rendered, not yet published) per pillar, in days of its share of ~4 publishes a day. On
    # 2026-10-20 the batch went 2 Anime + 2 Gaming while Gaming held 5 ready videos (5 days) and Anime 2 (one day), with 2
    # Anime scripts left unrendered: the 2-a-day cap handed the rest to Gaming. Now a pillar with READY_FULL_DAYS or more
    # ready sits the day out, each pick goes to the pillar with the fewest ready days, and the thinnest one (under
    # READY_THIN_DAYS) is not held to 2 a day.
    ready = dict((p, 0) for p in SHARE)
    for r in rows:
        p = S(r.get('pillar'))
        if p in ready and S(r.get('video_url')) and not S(r.get('published_url')) and S(r.get('status')) in ('Produced', 'Scheduled'):
            ready[p] += 1
    days = lambda p, extra=0: (ready.get(p, 0) + extra) / max(READY_PER_DAY * SHARE.get(p, 0), 0.01)
    full = set(p for p in SHARE if days(p) >= READY_FULL_DAYS)
    in_pool = set(S(r.get('pillar')) for r in ok if S(r.get('pillar')) in SHARE) - full
    thin = min(in_pool, key=lambda p: days(p)) if in_pool else None
    if thin is not None and days(thin) >= READY_THIN_DAYS:
        thin = None
    log('  ready days %s%s%s' % (dict((p, round(days(p), 1)) for p in SHARE), (' - full, no render today: %s' % sorted(full)) if full else '',
                                 (' - thinnest, not capped at 2: %s' % thin) if thin else ''))
    picks = list(rerender[:2])
    cap = pick_cap(len(picks))
    for r in picks:
        p = S(r.get('pillar'))
        done[p] = done.get(p, 0) + 1
    batch = {}
    for r in picks:
        batch[S(r.get('pillar'))] = batch.get(S(r.get('pillar')), 0) + 1
    pool = [r for r in ok if S(r.get('pillar')) not in full]   # round 85 #1
    # round 88 #1: a big release's script (brief tagged "[إطلاق كبير]") renders on its first day Approved, even while its
    # pillar is full - Modern Warfare 4 came out on 2026-10-23 while Gaming held five ready videos
    for r in [x for x in ok if "[إطلاق كبير]" in S(x.get('production_brief')) and x not in picks][:1]:
        if len(picks) >= cap:
            break
        if r in pool:
            pool.remove(r)
        picks.append(r)
        p = S(r.get('pillar'))
        done[p] = done.get(p, 0) + 1
        batch[p] = batch.get(p, 0) + 1
        log('  big release first: %s (%s)' % (S(r.get('slot_id')), p))
    # round 97 #2 (2026-10-27, approved by the owner): an event idea in its last lanes.DEADLINE_DAYS before «آخر موعد نشر»
    # renders today, even while its pillar is full or over its share (TCG Con Arabia waited while Gaming was over)
    today_r = (NOW + dt.timedelta(hours=3)).date()
    for r in [x for x in ok if lanes.deadline_near(x, today_r) and x not in picks][:1]:
        if len(picks) >= cap:
            break
        if r in pool:
            pool.remove(r)
        picks.append(r)
        p = S(r.get('pillar'))
        done[p] = done.get(p, 0) + 1
        batch[p] = batch.get(p, 0) + 1
        log('  deadline first: %s (%s, publish by %s)' % (S(r.get('slot_id')), p, lanes.deadline_date(r)))
    # round 30 #5: a pillar with 10+ Approved scripts waiting gets one render a day even while it is over its target, so
    # its stock does not just age (2026-10-03: no Gaming render with 16 waiting, 13 of them older than 3 weeks)
    for p in sorted(set(S(r.get('pillar')) for r in pool), key=lambda p: -SHARE.get(p, 0)):
        waiting = [x for x in pool if S(x.get('pillar')) == p]
        if len(picks) >= cap or batch.get(p, 0) or len(waiting) < 10:
            continue
        pool.remove(waiting[0])
        picks.append(waiting[0])
        done[p] = done.get(p, 0) + 1
        batch[p] = batch.get(p, 0) + 1
        log('  stock floor: %s has %d Approved waiting -> one render today' % (p, len(waiting)))
    while len(picks) < cap and pool:
        total = sum(done.values()) + 1
        avail = sorted(set(S(r.get('pillar')) for r in pool), key=lambda p: -SHARE.get(p, 0))
        # at most 2 of the day's picks per pillar while another pillar can still take one: catch up over days, not in one day
        capped = [p for p in avail if (p == thin and days(p, batch.get(p, 0)) < READY_THIN_DAYS) or batch.get(p, 0) < (1 if p in over else 2)]
        avail = capped or avail
        # round 85 #1: the fewest ready days first; the 7-day mix gap breaks ties
        best = min(avail, key=lambda p: (round(days(p, batch.get(p, 0)), 3), -(SHARE.get(p, 0) * total - done.get(p, 0))))
        r = next(x for x in pool if S(x.get('pillar')) == best)
        pool.remove(r)
        picks.append(r)
        done[best] = done.get(best, 0) + 1
        batch[best] = batch.get(best, 0) + 1
    log('  pillar mix: last 7 days %s -> with this batch %s%s' % (seen, done, (' (over target, 1 a day: %s)' % sorted(over)) if over else ''))
    return picks[:cap]


def pick(rows):
    ok = []
    for r in rows:
        if S(r.get("video_url")):
            continue
        rid, sub = S(r.get("render_id")), ts(r.get("render_submitted_at"))
        if rid and not (sub is not None and sub < NOW - dt.timedelta(hours=24)):
            continue
        if not lease_free(r) or not text_ok(r):
            continue
        # 2026-09-30: a Scheduled slot without a video is a broken row, not render work - render.yml refuses to
        # record a result over Scheduled, so re-rendering it only burned a render (2026-08-13-1631-TT-2-RR, 09-29).
        if S(r.get("status")) in ("Approved", "Produced"):
            if lanes.deadline_passed(r, (NOW + dt.timedelta(hours=3)).date()):   # round 97 #2: its event is over
                continue
            ok.append(r)
    rerender = []
    for r in rows:
        if not S(r.get("video_url")) or S(r.get("published_url")):
            continue
        if S(r.get("status")) not in ("Produced", "Scheduled"):
            continue
        if not degraded(r) or int(float(r.get("rerender_count") or 0)) >= 1:
            continue
        sub = ts(r.get("render_submitted_at"))
        if sub is not None and sub > NOW - dt.timedelta(hours=20):
            continue
        if lease_free(r) and text_ok(r):
            rerender.append(dict(r, _rerender=True))
    rerender.sort(key=lambda r: S(r.get("slot_id")))
    # round 43: a timely idea (production_brief "موسمي من ...": Riyadh Season, Edgerunners 2, this week's game releases)
    # renders before the older stock. Round 38 put this rule only in render_dispatch.py, the 14:12 dry twin, so the live
    # dispatcher kept the plain oldest-first order; balanced() takes each pillar's picks in this order.
    # round 84: inside a pillar the newest Gaming news goes first, and a seasonal Gardening idea counts as timely only
    # with a dated event (agents/lanes.py)
    ok.sort(key=lambda r: (not lanes.timely_first(r), lanes.news_key(r), S(r.get("slot_id"))))
    return balanced(rows, rerender, ok)

NARRATION_PROMPT = (
    "أنت كاتب تعليق صوتي احترافي. حوّل السيناريو التالي إلى نص تعليق صوتي عربي واحد متصل يُنطق بصوت عالٍ.\n"
    "الشروط الإلزامية:\n- من 40 إلى 50 كلمة بالضبط ولا تتجاوزها أبداً\n- نص سردي متصل بدون أي تنسيق\n"
    "- ممنوع تماماً: النجوم والشرطات والعناوين وأرقام التوقيت وعلامات الاقتباس والأقواس والرموز التعبيرية\n"
    "- ممنوع ذكر المشاهد أو الوصف الإخراجي أو كلمة البصريات\n"
    "- التزم بموضوع الخطّاف والسيناريو حرفياً؛ لا تكتب نصاً إعلانياً ولا تخترع موضوعاً\n"
    "- إذا كان الخطّاف والسيناريو فارغين أو عن موضوعين مختلفين تماماً، أخرج الكلمة SKIP وحدها\n"
    "- ابدأ مباشرة بالجملة الافتتاحية الجاذبة واختم بدعوة قصيرة للتفاعل\n"
    "%s- أخرج النص فقط بدون أي مقدمة أو شرح\n\nالخطّاف: %s\n\nالسيناريو:\n%s")
ANIME_RULE = "- قاعدة الأنمي الإلزامية: الجملة الأولى هي الادعاء الصادم نفسه في سبع كلمات أو أقل، بلا تمهيد ولا سؤال عام ولا ذكر للقناة ولا «هل تعرف»\n"
AD_WORDS = re.compile(r"تواصل معنا|خدماتنا|علامتك التجارية|قصة نجاحك")
VOICES = {"Gaming": "Puck", "Anime": "Puck", "Gardening": "Kore"}   # 2026-10-17: the owner's pick after the voice listening test (round 72); was Fenrir / Charon / Kore
EDGE_RE = re.compile(r"^edge-ar-[A-Z]{2}-[A-Za-z]{2,30}Neural$")
RETRY_NOTE = chr(10) * 2 + "تنبيه: نسختك السابقة وجّهت المستمع لرؤية مشهد أو لقطة. أعد كتابة النص كاملاً سرداً بلا «شوفوا» ولا «لاحظوا» ولا «المشهد اللي قدامكم»، بنفس الشروط أعلاه."
# round 25 #7: generated stills for Gardening too (stock clips repeated across the mint videos); stock stays the fallback
AI_VISUALS = ("Anime", "Gaming", "Gardening")

def clean(s):
    return re.sub(r'["\\\r\n\t]+', " ", str(s or ""))

# round 52: the approver and the reviewer append their send-back note to the hook so the writer sees it
# ("\n\nملاحظة من المعتمِد: ..."), and make_subs.py shows the hook on screen for the first 4.6 s - on 2026-10-12 the
# rewritten 2026-10-10-0840-TT-AU1 was rendered with the whole note on screen. Only the hook itself may leave here.
NOTE_RE = re.compile(r"\s*\n\s*\n\s*(ملاحظة|تنبيه)[^\n]*?:.*$", re.S)


def screen_hook(s):
    return NOTE_RE.sub("", S(s))


# 2026-12-05: Oasis Falcon had no visitor since 12-02 - a Shorts description link can't be tapped. Gaming renders now
# end with a 3 s on-screen card "العب صقر الواحة مجاناً / tokyo503.github.io/play" (make_subs.py). The flag rides on
# VISUALS as |promo because the render payload is at GitHub's 10-key limit. Repository variable GAME_PROMO=0 rolls back.
def promo_tag(pillar, env=None):
    env = os.environ if env is None else env
    return "|promo" if pillar == "Gaming" and S(env.get("GAME_PROMO")) != "0" else ""


def visuals_for(slot, pillar):
    """Round 57 #1: half the Gaming renders (own hash salt, independent of the scenes test) use three official Steam
    screenshots of the game when it is on Steam and not marked for nudity / sexual content or 18+ (agents/steamshots.py);
    the rest, and any game not found, keep generated stills. Switch: steamshots_experiment in config/experiments.json.
    Any error = generated stills."""
    base = "ai" if pillar in AI_VISUALS else ""
    if pillar != "Gaming":
        return base
    try:
        import hashlib
        exp = json.load(open(os.path.join(HERE, "..", "config", "experiments.json"), encoding="utf-8"))
        if S(exp.get("steamshots_experiment")).upper() != "ON":
            return base
        sid = S(slot.get("slot_id"))
        if int(hashlib.md5((sid + ":steam").encode("utf-8")).hexdigest(), 16) % 2 != 0:
            return base
        import steamshots
        appid, why = steamshots.resolve(slot)
        log("  steam shots %s: %s" % (sid, ("app %s - %s" % (appid, why)) if appid else "generated stills - " + why))
        return ("steam:" + appid) if appid else base
    except Exception as e:  # noqa: BLE001 - the render never depends on the test
        log("  steam shots skipped for %s: %s" % (S(slot.get("slot_id")), str(e)[:160]))
        return base


def cover_for(slot, pillar):
    """2026-11-04 (the owner: «كل انمي ولا لعبه لازم تحط صوره الغلاف حقها»): the official cover of the anime or game the
    video is about (agents/cover.py); the render shows it as a card over the hook. "" = no card - never blocks a render."""
    if pillar not in ("Anime", "Gaming"):
        return ""
    try:
        import cover
        url, how = cover.resolve(slot, pillar)
        log("  cover %s: %s" % (S(slot.get("slot_id")), how))
        return url
    except Exception as e:  # noqa: BLE001 - the render never depends on the cover
        log("  cover skipped for %s: %s" % (S(slot.get("slot_id")), str(e)[:160]))
        return ""


def prepare(slot, picked):
    pillar = S(slot.get("pillar"))
    # Supabase has no narration_for column: the n8n sync only pushes a narration that matches the current
    # script (and the GitHub narrator writes it for the current script), so a stored narration IS the approved one.
    # If the column ever appears, the fingerprint check applies exactly as in n8n.
    has_fp = "narration_for" in slot
    approved = len(S(slot.get("narration"))) > 60 and (not has_fp or str(slot.get("narration_for") or "") == sig(slot.get("script")))
    if approved:
        narration, source, err = S(slot.get("narration")), "approved", ""
    else:
        prompt = NARRATION_PROMPT % (ANIME_RULE if pillar == "Anime" else "", screen_hook(slot.get("hook")), S(slot.get("script")))
        try:
            narration, _ = llm(prompt, temperature=1.0, max_tokens=1024)
            source, err = "render-fallback", ""
            # round 25 #2: a narration written here never met the approver (-RR copies, 2026-10-02), so it gets the
            # approver's viewing-directive check: one rewrite, and if it still directs the viewer the slot is not fired
            # (it stays Approved and gets a fresh narration tomorrow).
            hit = DIRECTIVE.search(clean(narration))
            if hit:
                log("  %s: fallback narration directs the viewer (%s) - rewriting once" % (S(slot.get("slot_id")), hit.group(0)))
                narration, _ = llm(prompt + RETRY_NOTE, temperature=1.0, max_tokens=1024)
                if DIRECTIVE.search(clean(narration)):
                    err = "directive"
        except Exception as e:  # noqa: BLE001
            narration, source, err = "", "render-fallback", str(e)[:160]
    voice = VOICES.get(pillar, "")
    arm = ""
    if CFG.get("voice_experiment"):
        same = [S(r.get("slot_id")) for r in picked if S(r.get("pillar")) == pillar]
        idx = max(0, same.index(S(slot.get("slot_id"))) if S(slot.get("slot_id")) in same else 0)
        day = int(NOW.timestamp() * 1000) // 86400000
        arm = "edge" if (idx + day) % 2 == 0 else "gemini"
        if arm == "edge":
            custom = S((CFG.get("edge_by_pillar") or {}).get(pillar))
            voice = custom if EDGE_RE.match(custom) else "edge-ar-SA-HamedNeural"
    style = ""
    if CFG.get("caption_experiment"):
        m = re.search(r"(\d)\D*$", S(slot.get("slot_id")))
        style = "current" if (m and int(m.group(1)) % 2 == 1) else "fill"
    nc = clean(narration)
    valid = len(narration) > 60 and "SKIP" not in nc and not AD_WORDS.search(nc) and err != "directive"
    return {
        "slot_id": S(slot.get("slot_id")), "record_id": S(slot.get("airtable_id")), "pillar": pillar,
        "hook": clean(screen_hook(slot.get("hook"))), "narration": nc, "narration_len": len(narration),
        "narration_source": source, "error": err, "valid": valid, "skip": "SKIP" in nc,
        "callout": re.sub(r"\s+", " ", clean(slot.get("onscreen_text"))).strip()[:60],
        "visuals": visuals_for(slot, pillar),   # round 57 #1
        "cover": cover_for(slot, pillar),   # 2026-11-04: every anime/game video carries its cover (agents/cover.py)
        "music": ("asset:" + pillar.lower()) if pillar in ("Anime", "Gaming", "Gardening") else "",
        "voice": voice, "voice_arm": arm or "off", "caption_style": style,
        "rerender": bool(slot.get("_rerender")), "version": int(float(slot.get("version") or 0)),
        "rerender_count": int(float(slot.get("rerender_count") or 0)),
    }

def claim(p):
    """Optimistic lock: PATCH only if the version is still the one we read."""
    _avoid_sync_window()
    stamp = NOW.isoformat()
    # Supabase has no last_checked / voice / dirty columns and PostgREST rejects the whole PATCH on an unknown
    # column, so the claim carries only real columns. The planned voice goes to slot_history (gh:dispatch note);
    # the voice actually used is recorded by the render callback.
    fields = {"render_id": "gh-" + p["slot_id"], "render_submitted_at": stamp,
              "lease_until": (NOW + dt.timedelta(hours=24)).isoformat(), "owner": "gh:render",
              "updated_by": "gh:render:rerender-degraded" if p["rerender"] else "gh:render",
              "version": p["version"] + 1}
    if p["rerender"]:
        fields.update({"rerender_count": p["rerender_count"] + 1, "status": "Approved", "scheduled_at": None, "video_url": None})
    q = "slots?slot_id=eq.%s&version=eq.%d" % (urllib.parse.quote(p["slot_id"], safe=""), p["version"])
    rows = sb("PATCH", q, body=fields, prefer="return=representation") or []
    return len(rows) == 1

def release(p):
    sb("PATCH", "slots?slot_id=eq." + urllib.parse.quote(p["slot_id"], safe=""),
       body={"render_id": "", "lease_until": (NOW - dt.timedelta(hours=1)).isoformat(),
             "owner": "unclaimed", "updated_by": "gh:render:dispatch-failed", "version": p["version"] + 2},
       prefer="return=minimal")

def back_to_writer(p):
    """Narration said SKIP (hook and script disagree): same as n8n's Return To Writer — back to Idea, texts cleared."""
    _avoid_sync_window()
    q = "slots?slot_id=eq.%s&version=eq.%d" % (urllib.parse.quote(p["slot_id"], safe=""), p["version"])
    rows = sb("PATCH", q, body={"status": "Idea", "script": "", "caption": "", "thumbnail_concept": "", "title_seo": "",
                                 "narration": "", "updated_by": "gh:render:skip", "version": p["version"] + 1},
              prefer="return=representation") or []
    log("  %s: narration said SKIP — %s" % (p["slot_id"], "back to the writer (Idea)" if rows else "version moved, left as is"))

def spend_brake():
    # round 27 #8: if yesterday's estimated spend (Gemini text + renders from spend.py, + 0.25 per fal motion render) was
    # more than twice the average of the 3 days before it, today's batch renders without motion and with stock visuals,
    # and t2-spendbrake puts it on top of the 14:00 brief. Any error = no brake: the render never depends on it.
    try:
        import spend, motion as fal
        from state import put_state
        rz = dt.timezone(dt.timedelta(hours=3))
        today = NOW.astimezone(rz).date()
        days = [(today - dt.timedelta(days=k)).strftime('%Y-%m-%d') for k in (1, 2, 3, 4)]
        start = dt.datetime.strptime(days[-1], '%Y-%m-%d').replace(tzinfo=rz).astimezone(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        motion_usd = {}
        for r in fal.render_results(start, 'asc'):
            if r['motion'] == 'hook' and r['at'] and r['at'] < fal.CAMERA_FROM:   # round 52: the push-in since 2026-10-06 is free
                d = dt.datetime.fromisoformat(r['at'].replace('Z', '+00:00')).astimezone(rz).strftime('%Y-%m-%d')
                motion_usd[d] = motion_usd.get(d, 0) + fal.COST_USD
        cost = [round(spend.day_cost(d)['usd'] + motion_usd.get(d, 0), 2) for d in days]
        base = round(sum(cost[1:]) / 3, 2)
        hit = base >= 0.2 and cost[0] > 2 * base
        note = 'صرف أمس %.2f$ مقابل متوسط %.2f$ للأيام الثلاثة قبله' % (cost[0], base)
        if not DRY_RUN:
            put_state('t2-spendbrake', 'SPENDBRAKE-ON' if hit else 'SPENDBRAKE-OK',
                      {'days': days, 'usd': cost, 'base': base, 'note': note + (' — رندر اليوم بلا حركة وبمقاطع جاهزة' if hit else ''),
                       'rule': 'صرف يوم أكثر من ضعف متوسط الأيام الثلاثة قبله (والمتوسط 0.20$ أو أكثر) = إيقاف الحركة والصور المولّدة لدفعة اليوم'},
                      needs_action='yes' if hit else 'no', writer='gh:dispatch')
        log('  spend brake: %s - %s' % ('ON' if hit else 'off', note))
        return hit
    except Exception as e:  # noqa: BLE001
        log('  spend brake skipped: %s' % e)
        return False


def motion_arm(p):
    '''Round 21: the hook-motion A/B lives here, in the live dispatcher (render_dispatch.py is only the 14:12 dry twin).
    config/experiments.json motion_experiment=ON -> half the Anime/Gaming slots by id hash (the same split as
    render_dispatch.py) get motion=hook, and render.yml animates scene 1 on fal.ai. Paused while the fal guard
    (ops-state from-gh/t2-fal.json) says FAL-FAIL. Any error means no motion: the render itself never depends on it.
    2026-09-30: re-applied - the 09-28 commit of this function never reached main (the patch tool was on a deleted
    GitHub credential), so no render asked for motion between 09-28 and 09-30.'''
    if p.get('brake'):
        return ''
    try:
        import hashlib
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'config', 'experiments.json')
        with open(path, encoding='utf-8') as f:
            exp = json.load(f)
        mode = S(exp.get('motion_experiment')).upper()
        on = mode in ('ON', 'ALL')   # round 52 #1: ALL = rolled out, every eligible render gets the free camera push-in
        if not on or S(p.get('pillar')) not in ('Anime', 'Gaming', 'Gardening'):   # round 26 #7: + Gardening (AI stills)
            return ''
        if mode == 'ALL':   # the push-in is ffmpeg in the render (round 35), so the fal guard does not pause it
            arm = 'hook'
            # round 52 #1b: Gaming scenes test - half the Gaming renders move all three scenes (own hash salt)
            if S(p.get('pillar')) == 'Gaming' and S(exp.get('scenes_experiment')).upper() == 'ON' \
                    and int(hashlib.md5((S(p['slot_id']) + ':scenes').encode('utf-8')).hexdigest(), 16) % 2 == 0:
                arm = 'all'
            log('  motion=%s for %s (rolled out)' % (arm, p['slot_id']))
            return arm
        from state import _get
        if S((_get('from-gh/t2-fal.json') or {}).get('verdict')) == 'FAL-FAIL':
            log('  motion paused for %s: t2-fal = FAL-FAIL' % p['slot_id'])
            return ''
        arm = 'hook' if int(hashlib.md5(S(p['slot_id']).encode('utf-8')).hexdigest(), 16) % 2 == 0 else ''
        if arm:
            log('  motion=hook for %s' % p['slot_id'])
        return arm
    except Exception as e:  # noqa: BLE001
        log('  motion skipped for %s: %s' % (p.get('slot_id'), e))
        return ''


def dispatch(p):
    payload = {"event_type": "render", "client_payload": {
        "hook": p["hook"], "narration": p["narration"], "query": p["pillar"] + " cinematic",
        "slot_id": p["slot_id"], "record_id": p["record_id"], "callout": p["callout"],
        "visuals": p["visuals"] + promo_tag(p["pillar"]) + (("|cover:" + p["cover"]) if p.get("cover") else ""), "music": p["music"], "voice": p["voice"], "caption_style": p["caption_style"], "motion": motion_arm(p)}}
    # 2026-10-01: GitHub refuses a client_payload with more than 10 top-level keys (HTTP 422). The motion key (09-30) made
    # it 11 and every render dispatch of 10-01 failed. render.yml reads each key as payload.get(key) or empty, so an empty
    # key can be left out; if 11 are still set, record_id goes (cosmetic since the n8n callback retired).
    cp = dict((k, v) for k, v in payload['client_payload'].items() if v not in ('', None))
    if len(cp) > 10:
        cp.pop('record_id', None)
    payload['client_payload'] = cp
    code, txt = _req("https://api.github.com/repos/%s/dispatches" % REPO, "POST",
                     {"Authorization": "Bearer " + GH_TOKEN, "Accept": "application/vnd.github+json",
                      "Content-Type": "application/json"}, payload)
    return code, txt[:200]

def main():
    rows = get_slots()
    only = S(os.environ.get("ONLY_SLOT"))
    if only:   # round 52: a supervised render of one named slot (e.g. after a fix) - skips the daily pick
        picked = [r for r in rows if S(r.get("slot_id")) == only and not S(r.get("video_url"))
                  and S(r.get("status")) in ("Approved", "Produced") and lease_free(r) and text_ok(r)][:1]
    else:
        picked = pick(rows)
    log("dispatcher: %d slots read, %d picked, DRY_RUN=%s" % (len(rows), len(picked), DRY_RUN))
    plan = [prepare(s, picked) for s in picked]
    if plan and spend_brake():   # round 27 #8
        for p in plan:
            p['visuals'], p['brake'] = '', True
    lines = ["# الرندر على GitHub — %s" % ("تجربة بلا إطلاق" if DRY_RUN else "إطلاق فعلي"), "",
             "| السلوت | الركيزة | المنطوق | الصوت | المرئيات | صالح |", "|---|---|---|---|---|---|"]
    for p in plan:
        lines.append("| %s | %s | %s (%d) | %s [%s] | %s | %s |" % (
            p["slot_id"], p["pillar"], p["narration_source"], p["narration_len"], p["voice"], p["voice_arm"],
            (p["visuals"] or "stock") + (" + غلاف" if p.get("cover") else ""), "✅" if p["valid"] else ("SKIP" if p["skip"] else "❌ " + p["error"])))
    fired = []
    if not DRY_RUN:
        for i, p in enumerate(plan):
            if not p["valid"]:
                if p["skip"]:
                    back_to_writer(p)
                continue
            if not claim(p):
                log("  %s: version changed — someone else got it, skipped" % p["slot_id"]); continue
            if fired:
                time.sleep(20)
            code, txt = dispatch(p)
            if code != 204:
                log("  %s: dispatch HTTP %d %s — lease released" % (p["slot_id"], code, txt)); release(p); continue
            fired.append(p["slot_id"])
        lines += ["", "أُطلق: %d — %s" % (len(fired), " ، ".join(fired))]
        # one note per planned slot, so the n8n sync can keep writing t2-narration (the daily batch record) as before
        try:
            _avoid_sync_window()
            add_history([{"slot_id": p["slot_id"], "status": "Approved", "changed_by": "gh:dispatch",
                          "note": json.dumps(dict({k: p[k] for k in ("pillar", "voice", "voice_arm", "narration_source", "narration_len",
                                                                  "rerender", "caption_style", "valid", "skip", "error", "hook")},
                                                  fired=p["slot_id"] in fired, cover=bool(p.get("cover"))), ensure_ascii=False)} for p in plan])
        except Exception as e:  # noqa: BLE001
            log("  dispatch notes not written: %s" % str(e)[:200])
    report = "\n".join(lines)
    print(report)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(report + "\n")
    print("PLAN_JSON=" + json.dumps([{k: p[k] for k in ("slot_id", "pillar", "narration_source", "voice", "voice_arm", "visuals", "music", "caption_style", "rerender", "valid", "cover")} for p in plan], ensure_ascii=False))

if __name__ == "__main__":
    main()
