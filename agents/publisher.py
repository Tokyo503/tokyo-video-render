# -*- coding: utf-8 -*-
"""Tokyo 503 — stage 4: publisher on GitHub Actions (port of n8n UWMkCPwhxos3zdBa).

One slot per run, chosen by the same RULE as the n8n publisher: new-look renders (release run >= 87)
first at 11:00/13:00/16:00, legacy backlog first from 20:00, degraded renders held until one
re-render, a future scheduled_at is skipped, FIFO inside each layer.

Everything goes through Upload-Post (secret UPLOAD_POST_API_KEY, profile `default`):
  YouTube now (public, AI disclosure containsSyntheticMedia=true, tags[]),
  Facebook Reel scheduled +45 min, TikTok (is_ai_generated) scheduled +90 min.
The n8n stagger waited inside the run; here Upload-Post holds the schedule, so the job
takes minutes, not 90. The video is downloaded once and reused for the three uploads.

Store = Supabase `slots` (+ `slot_history` for markers and the run note).
Deliberate differences from n8n, each noted where it happens:
  * every slot write bumps `version` (the two-way sync only pulls gh:* rows with a higher version);
  * a release with no usable mp4 (missing or <= 1 MB) counts as a failed attempt — n8n stopped silently
    and re-picked the same slot every run;
  * the kill switch is `publish_switch` in agents/config.json (fail-closed: anything but "ON" = no publish);
  * sent-to-FB/TikTok markers live in slot_history (changed_by gh:publish:sent-fb / sent-tt).
DRY_RUN=1 (default) reads everything, checks the release, prints the plan and writes nothing.
"""
import json, os, re, time, uuid, urllib.parse, urllib.request, urllib.error, datetime as dt
from common import sb, get_slots, S, DRY_RUN, _req, _avoid_sync_window, log, add_history, site_base
import meta_fb   # round 43: Facebook straight to the Page with the owner's own Meta app (switch: publish_config meta_fb)
import zernio   # round 58: YouTube + TikTok through Zernio instead of the unpaid Upload-Post (switch: publish_config zernio)
import yt_direct   # round 110: YouTube straight from the channel's own sign-in, free (switch: publish_config yt_direct)
import tiktok_direct   # round 110: TikTok Content Posting API, free (switch: publish_config tiktok_direct)
import lanes   # round 84 #1: the newest Gaming news first

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
NOW = dt.datetime.now(dt.timezone.utc)
RIYADH = dt.timezone(dt.timedelta(hours=3))
REPO = os.environ.get("GITHUB_REPOSITORY", "Tokyo503/tokyo-video-render")
GH_TOKEN = os.environ.get("GH_TOKEN", "")
UP = "https://api.upload-post.com/api"
UP_KEY = os.environ.get("UPLOAD_POST_API_KEY", "")
UP_USER = "default"
FB_PAGE = "110491572147532"
POLL_SECONDS = int(os.environ.get("POLL_SECONDS") or 180)
# GitHub cron is best-effort (2026-09-25: two runs dropped, one 34 min late), so an n8n clock dispatches this
# workflow on time and the cron stays as a backup. Whichever fires second inside MIN_GAP_MIN steps aside.
MIN_GAP_MIN = int(os.environ.get("MIN_GAP_MIN") or 90)
FORCE = os.environ.get("FORCE", "0") == "1"
# round 57 #3: MODE=catchup is an extra YouTube/TikTok-only run (08:30 and 23:30 Riyadh, fired by pg_cron only while
# there is a backlog): it takes the oldest video Facebook already had, whatever its planned time, and sends no
# Facebook or Instagram.
MODE = os.environ.get("MODE", "").strip().lower()
# 2026-12-01 (the owner chose «انشره كفيديو إضافي»): a manual run can publish one named slot outside the schedule (the Oasis
# Falcon trailer). Only workflow_dispatch passes it; empty = the normal pick.
ONLY_SLOT = os.environ.get("ONLY_SLOT", "").strip()
# 2026-09-27: GitHub fired the 21:03 backup cron at 00:01 and, with the last publish 3 h old, it published a fifth video
# at midnight. A scheduled (backup) run now publishes only within LATE_LIMIT_MIN of one of the clock's slots; the clock's
# own runs (workflow_dispatch) and FORCE are unaffected.
SLOT_HOURS = (11, 13, 16, 21)
# round 98 #2 (2026-10-27, approved by the owner): from MORNING_FROM the evening publish moves to 09:00 - in the 30 days to
# 2026-10-27 the 27 evening publishes (19:00 / 21:00) averaged 22 YouTube views with none over 500, the 78 daytime ones
# 170 with 11 over 500, in every pillar (Facebook was the exception, higher in the evening). Read again after 14 days
# (2026-11-10); the clock's t503-publish runs at 09/11/13/16 Riyadh from the same day.
# round 105 #2 (2026-11-04, approved by the owner): that read compares YouTube by the upload's place in its Riyadh day, not
# by its hour (config/experiments.json morning_note) - the fourth upload averaged 22 views whatever its hour.
MORNING_FROM = "2026-10-28"
MORNING_HOURS = (9, 11, 13, 16)
DAY_FULL_FIRST = (os.environ.get("DAY_FULL_FIRST") or "Gaming").strip()   # weekly 2026-11-28 #3: the fourth video's pillar
YT_DAY_FULL = 3   # round 105 #1: from the day's fourth upload on, no Gardening and Anime first (see pick)
# round 54 #2: two weeks (13-26 Oct) of alternate days whose last publish moves from 21:00 to 19:00. Last 3 weeks the 11:00
# run held 27% of TikTok viewers past 3 s (187 views) and the 21:00 run 21% (147) - a comparison, not a test. Switch
# evening_experiment in config/experiments.json; every weekday lands once in each arm; the Monday digest reads it. The clock
# fires at 19:00 every day: on a normal day that run steps aside, on a test day the 21:00 run steps aside once it published.
EVENING_TEST = ("2026-10-13", "2026-10-26")
_EVE_END = []


def extend_end(start, end, stamps):
    """Round 56 #2 - pure: the planned last day pushed one day later for each distinct Riyadh day in stamps (publish runs
    held for an unpaid Upload-Post) that falls inside the test as it grows."""
    days = set()
    for s in stamps:
        try:
            d = dt.datetime.fromisoformat(S(s).replace("Z", "+00:00"))
        except ValueError:
            continue
        d = d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)
        days.add(d.astimezone(RIYADH).date().isoformat())
    e = dt.date.fromisoformat(end)
    for d in sorted(days):
        if start <= d <= e.isoformat():
            e += dt.timedelta(days=1)
    return e.isoformat()


def evening_end():
    """Round 56 #2: the evening test's last day. A day on which Upload-Post refused to publish for billing (from 2026-10-13
    YouTube, TikTok and Instagram stood still) does not count, so the test runs a day longer for each - every arm still
    gets its week. Read once per run from the publish notes; unreadable = the planned end."""
    if _EVE_END:
        return _EVE_END[0]
    end = EVENING_TEST[1]
    try:
        rows = sb("GET", "slot_history?select=changed_at&changed_by=eq.gh:publish&note=like.*UP-BILLING-HOLD*"
                         "&changed_at=gte.2026-10-12T21:00:00Z&limit=1000") or []
        end = extend_end(EVENING_TEST[0], EVENING_TEST[1], [x.get("changed_at") for x in rows if isinstance(x, dict)])
    except Exception as e:  # noqa: BLE001 - the planned end
        log("evening_end: %s" % str(e)[:200])
    _EVE_END.append(end)
    return end


def evening_day(d):
    try:
        with open(os.path.join(HERE, "..", "config", "experiments.json"), encoding="utf-8") as f:
            on = S(json.load(f).get("evening_experiment")).upper() == "ON"
    except Exception:  # noqa: BLE001 - unreadable = no test, the usual 21:00
        on = False
    return on and EVENING_TEST[0] <= d.isoformat() <= evening_end() and d.toordinal() % 2 == 0   # round 56 #2


# report 2026-11-27 (approved by the owner): from 2026-11-21 every Facebook Reel got 0-8 plays (before ~330), with the app
# Live, the Page clean in Account Quality and no code change. Test: on even days (Riyadh) of FB_EVENING_TEST the Page Reel
# is scheduled for FB_EVENING_HOUR instead of +45 min (Facebook was the one platform higher in the evening, round 98 #2);
# odd days stay +45 min. Rule written before: after 48 h, if the evening arm's median fb_views is >= 3x the other arm's
# with at least 5 Reels each, keep the evening; otherwise turn fb_evening_experiment OFF. Switch: config/experiments.json.
FB_EVENING_TEST = ("2026-11-28", "2026-12-11")
FB_EVENING_HOUR = 19


def fb_minutes(now=None):
    """Minutes from now to schedule the Page Reel: 45 as before, or up to FB_EVENING_HOUR on an evening-arm day. Pure
    apart from reading the switch."""
    now = now or dt.datetime.now(dt.timezone.utc)
    try:
        with open(os.path.join(HERE, "..", "config", "experiments.json"), encoding="utf-8") as f:
            on = S(json.load(f).get("fb_evening_experiment")).upper() == "ON"
    except Exception:  # noqa: BLE001 - unreadable = no test
        on = False
    loc = now.astimezone(RIYADH)
    d = loc.date()
    if not (on and FB_EVENING_TEST[0] <= d.isoformat() <= FB_EVENING_TEST[1] and d.toordinal() % 2 == 0):
        return 45
    at = loc.replace(hour=FB_EVENING_HOUR, minute=0, second=0, microsecond=0)
    m = int((at - loc).total_seconds() // 60)
    return m if m >= 45 else 45   # Meta needs >= 10 min; past 18:15 the Reel keeps the usual +45


# weekly 2026-11-29 #1 (approved by the owner, «كلها»): TikTok reach fell in one step on 2026-11-03 - every video ~450 views
# before (week of 10-26: median 469, 10 of 28 over 500) and ~150 after (weekly medians 120-174 since, none over 500 for
# three weeks) while the 3-second hold stayed 0.38 and no fleet change touched TikTok that day, so TikTok itself is
# holding the account back. The free lever on our side is volume: on odd Riyadh days from TT_LIGHT_TEST[0] to
# TT_LIGHT_TEST[1] only the day's first TT_LIGHT_PER_DAY videos go to TikTok (YouTube, Facebook and Instagram unchanged).
# Rule written before: compare the first two videos of each day in both arms (same slot order); if the light arm's
# median tiktok_views is >= 1.5x the full arm's with at least 5 days each, keep 2 a day; otherwise turn
# tt_light_experiment OFF. Switch: config/experiments.json tt_light_experiment.
TT_LIGHT_TEST = ("2026-12-01", "2026-12-14")
TT_LIGHT_PER_DAY = 2


def tt_light_day(now=None, on=None):
    """True on a light-arm day of the TikTok volume test. Pure when on is given."""
    now = now or dt.datetime.now(dt.timezone.utc)
    if on is None:
        try:
            with open(os.path.join(HERE, "..", "config", "experiments.json"), encoding="utf-8") as f:
                on = S(json.load(f).get("tt_light_experiment")).upper() == "ON"
        except Exception:  # noqa: BLE001 - unreadable = no test
            on = False
    d = now.astimezone(RIYADH).date()
    return bool(on) and TT_LIGHT_TEST[0] <= d.isoformat() <= TT_LIGHT_TEST[1] and d.toordinal() % 2 == 1


def tt_light_skip(rows, now=None, on=None):
    """True when this run's video stays off TikTok: a light-arm day and TT_LIGHT_PER_DAY videos already published today."""
    now = now or dt.datetime.now(dt.timezone.utc)
    if not tt_light_day(now, on):
        return False
    today = now.astimezone(RIYADH).date()
    done = 0
    for x in rows:
        if S(x.get("status")) != "Published":
            continue
        try:
            t = dt.datetime.fromisoformat(S(x.get("published_at")).replace("Z", "+00:00"))
        except ValueError:
            continue
        if (t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)).astimezone(RIYADH).date() == today:
            done += 1
    return done >= TT_LIGHT_PER_DAY


def hours_for(d):
    """The publish runs of date d (Riyadh hours) - the planner, the guards' preview and minutes_late use it."""
    if d.isoformat() >= MORNING_FROM:   # round 98 #2
        return MORNING_HOURS
    return (11, 13, 16, 19) if evening_day(d) else SLOT_HOURS
LATE_LIMIT_MIN = int(os.environ.get("LATE_LIMIT_MIN") or 60)
EVENT = os.environ.get("GITHUB_EVENT_NAME", "")

def minutes_late(now=None):
    t = (now or NOW).astimezone(RIYADH)
    past = [t.replace(hour=h, minute=0, second=0, microsecond=0) for h in hours_for(t.date())]
    y = t - dt.timedelta(days=1)
    past = [p for p in past if p <= t] or [y.replace(hour=hours_for(y.date())[-1], minute=0, second=0, microsecond=0)]
    return int((t - max(past)).total_seconds() // 60)

# ---- the publish contract (verbatim from n8n «Pick Publishable Slot») ----
RULE = {
    "statuses": ["Produced", "Scheduled"],
    "required": ["video_url", "title_seo", "pillar"],
    "mustBeEmpty": ["published_url"],
    "excludePrefix": "probe-",
    "respectSchedule": True,
    "newLookMinRun": 87,
    "legacyFirstFromHour": 20,
    "holdDegraded": {"fallbackPillars": ["Anime", "Gaming"], "visualsFallback": "stock-fallback",
                     "captionFallback": "weighted", "maxRerenders": 1},
}

def when(r):
    t = S(r.get("scheduled_at"))
    if not t:
        return None
    try:
        d = dt.datetime.fromisoformat(t.replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)

def run_of(r):
    m = re.search(r"/download/v-.*?-(\d+)/", S(r.get("video_url")))
    return int(m.group(1)) if m else 0

def degraded(r):
    H = RULE["holdDegraded"]
    return (S(r.get("pillar")) in H["fallbackPillars"] and S(r.get("visuals_mode")) == H["visualsFallback"]) \
        or S(r.get("caption_mode")) == H["captionFallback"]

def held(r):
    return degraded(r) and int(float(r.get("rerender_count") or 0)) < RULE["holdDegraded"]["maxRerenders"]

def pick(rows, now=None, hour=None, due_by=None, mix_rows=None, youtube=True):
    # round 58 #1: due_by moves only the "is it due" line (the mix window stays on now); mix_rows replaces the rows the
    # 7-day mix is counted on (the Facebook-only pick counts what the Page got, not what YouTube got)
    now = now or NOW
    hour = NOW.astimezone(RIYADH).hour if hour is None else hour
    eligible = [r for r in rows
                if S(r.get("status")) in RULE["statuses"]
                and not S(r.get("slot_id")).startswith(RULE["excludePrefix"])
                and all(S(r.get(f)) for f in RULE["required"])
                and all(not S(r.get(f)) for f in RULE["mustBeEmpty"])]
    held_list = [S(r["slot_id"]) for r in eligible if held(r)]
    today = now.astimezone(RIYADH).date()
    old_news = [S(r.get("slot_id")) for r in eligible if lanes.news_too_old(r, today)]   # round 91 #3
    cand = [r for r in eligible if not held(r) and S(r.get("slot_id")) not in old_news]
    not_yet = [r for r in cand if RULE["respectSchedule"] and when(r) is not None and when(r) > (due_by or now)]
    ready = [r for r in cand if r not in not_yet]
    def fifo(lst):
        due = sorted([r for r in lst if when(r) is not None], key=lambda r: (when(r), S(r.get("slot_id"))))
        undated = sorted([r for r in lst if when(r) is None], key=lambda r: (lanes.news_key(r), S(r.get("slot_id"))))   # round 84 #1
        return due + undated
    fresh = fifo([r for r in ready if run_of(r) >= RULE["newLookMinRun"]])
    legacy = fifo([r for r in ready if run_of(r) < RULE["newLookMinRun"]])
    legacy_first = hour >= RULE["legacyFirstFromHour"]
    queue = legacy + fresh if legacy_first else fresh + legacy
    # round 34 #1: the publishing mix follows his split (config/pillars.json, 40/30/30). From the layer that goes first,
    # the next video comes from the pillar furthest below its share of the last 7 days' publishes (the first of that
    # pillar in the usual due-date order). In the week to 2026-10-05 the plain order gave 16 Gaming / 7 Anime / 4 Gardening.
    mix = {}
    try:
        import pillars
        share = dict(pillars.SPLIT)
        since = now - dt.timedelta(days=7)
        seen = dict((p, 0) for p in share)
        for x in (rows if mix_rows is None else mix_rows):
            if S(x.get("status")) != "Published" or S(x.get("pillar")) not in seen:
                continue
            try:
                d = dt.datetime.fromisoformat(S(x.get("published_at")).replace("Z", "+00:00"))
            except ValueError:
                continue
            if (d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)) >= since:
                seen[S(x.get("pillar"))] += 1
        total = sum(seen.values()) + 1
        gap = dict((p, share[p] * total - seen[p]) for p in share)
        head = (legacy if legacy_first else fresh) or queue
        mix = {"last7": seen, "gap": dict((p, round(v, 1)) for p, v in gap.items())}
        for p in sorted(gap, key=lambda p: -gap[p]):
            first = next((x for x in head if S(x.get("pillar")) == p), None)
            if first is not None:
                queue = [first] + [x for x in queue if x is not first]
                mix["pillar"] = p
                break
    except Exception as e:  # noqa: BLE001 - the mix is a preference; the plain order still publishes
        mix = {"error": str(e)[:160]}
    # round 99 #1 (2026-10-30, approved by the owner): a big release in its first lanes.LAUNCH_DAYS days goes first, whatever
    # the mix; a deadline video (below) still goes ahead of it
    launch = next((x for x in queue if lanes.launch_fresh(x, today)), None)
    if launch is not None and launch is not queue[0]:
        queue = [launch] + [x for x in queue if x is not launch]
        mix["launch"] = S(launch.get("slot_id"))
    # round 97 #2 (2026-10-27, approved by the owner): an event video in its last lanes.DEADLINE_DAYS before «آخر موعد نشر»
    # goes first, whatever the mix - after that day news_too_old already keeps it out
    near = next((x for x in queue if lanes.deadline_near(x, today)), None)
    if near is not None and near is not queue[0]:
        queue = [near] + [x for x in queue if x is not near]
        mix["deadline"] = S(near.get("slot_id"))
    # round 105 #1 (2026-11-04, approved by the owner): from 2026-10-15 (Zernio) to 2026-11-02 the day's fourth YouTube
    # upload averaged 22 views (16 of 18 under 50) against 397 for the first three (17 of 54 under 50), in every pillar,
    # while TikTok (380) and Facebook (102) held - the 16:00 run averaged 360 as the third upload and 21 as the fourth.
    # Once YT_DAY_FULL videos went out today, Gardening (median 858 YouTube views in the first three) waits for the next
    # morning and Anime (median 27 there, TikTok's strongest) goes first; a due launch / deadline video keeps its place.
    # The split is untouched - the 7-day mix above still decides the pillar at every other run. Facebook-only picks
    # (fb_next) pass youtube=False.
    if youtube and queue:
        def _riyadh_day(x):
            try:
                d = dt.datetime.fromisoformat(S(x.get("published_at")).replace("Z", "+00:00"))
            except ValueError:
                return None
            return (d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)).astimezone(RIYADH).date()
        done_today = sum(1 for x in rows if S(x.get("status")) == "Published" and _riyadh_day(x) == today)
        if done_today >= YT_DAY_FULL:
            keep = [x for x in queue if S(x.get("pillar")) != "Gardening"]
            urgent = bool(keep) and keep[0] is queue[0] and S(queue[0].get("slot_id")) in (mix.get("launch"), mix.get("deadline"))
            # weekly report 2026-11-28 #3 (approved by the owner): the fourth video now leads with Gaming (TikTok 30-day
            # median 164 / mean 336 against Anime 153 / 211), Anime when no Gaming video is ready. DAY_FULL_FIRST=Anime rolls back.
            anime = None
            if not urgent:
                for _lead in (DAY_FULL_FIRST, "Anime"):
                    anime = next((x for x in keep if S(x.get("pillar")) == _lead), None)
                    if anime is not None:
                        break
            if anime is not None:
                keep = [anime] + [x for x in keep if x is not anime]
            mix["day_full"] = {"published_today": done_today, "gardening_left": len(queue) - len(keep),
                               "first": S(keep[0].get("slot_id")) if keep else ""}
            queue = keep
    info = {"queue_depth": len(queue), "fresh_depth": len(fresh), "legacy_depth": len(legacy),
            "not_yet_due": len(not_yet), "layer": "legacy-first" if legacy_first else "fresh-first",
            "held_degraded": held_list, "old_news": old_news, "next5": [S(r["slot_id"]) for r in queue[:5]], "mix": mix}
    return (queue[0] if queue else None), info


def simulate(rows, runs, replan=False):
    """Round 39 #1: what the next publish runs will really take - pick() once per run on a copy of the rows, each pick
    counted as published at that run so the 40/30/30 mix moves the way it will. replan=True first clears the times of
    everything still waiting: the planner uses it to put the times on the publisher's own order. On 2026-10-07 the
    plan said Gaming at 16:00 and 21:00 while the mix rule published Gardening and Anime, leaving two past times."""
    sim = [dict(r) for r in rows]
    if replan:
        for r in sim:
            if S(r.get("status")) in RULE["statuses"] and not S(r.get("published_url")):
                r["scheduled_at"] = ""
    out = []
    for g in runs:
        r, _ = pick(sim, now=g, hour=g.astimezone(RIYADH).hour)
        out.append((g, r))
        if r is not None:
            r["status"], r["published_at"] = "Published", g.astimezone(dt.timezone.utc).isoformat()
    return out


# ---- texts per platform (verbatim from n8n «Parse Release Tag») ----
# round 55 #2: the channel's own first comment under every video - the video's closing question when its narration has one
# (the ending test), else a short question for the pillar. YouTube and Instagram take it through Upload-Post
# (first_comment); the Facebook Reel is scheduled +45 min on the Page, so fb_comments() adds it once the Reel is live.
ENGAGE_Q = {"Anime": "وش رأيك أنت؟ تتفق ولا لا؟ 👇", "Gaming": "جربتها؟ قول لنا وش صار معك 👇",
            "Gardening": "زرعتها قبل؟ قول لنا وش صار معك 👇"}


def engage_q(r):
    parts = [p.strip() for p in re.split(r"(?<=[.!؟?])\s+", S(r.get("narration"))) if p.strip()]
    for p in reversed(parts[-2:]):
        if p.endswith(("؟", "?")) and 10 <= len(p) <= 140:
            return p
    return ENGAGE_Q.get(S(r.get("pillar")), "وش رأيك؟ اكتبه في التعليقات 👇")


# 2026-12-01 (the owner chose it): Oasis Falcon had 0 real visits because nothing pointed to it. Gaming videos get one line
# with the game's link in the YouTube description only (TikTok/Facebook/Instagram captions are untouched, so the running
# TikTok and Facebook experiments are not affected). Repository variable GAME_LINK=0 rolls back.
GAME_URL = site_base() + "/oasis-falcon/?ref=yt"   # 2026-12-05: ?ref= tells YouTube visits apart; 2026-12-18: SITE_BASE
GAME_LINE = "🦅 العب «صقر الواحة» مجاناً من الجوال: " + GAME_URL


# 2026-12-05 (the owner approved): the best Oasis Falcon score of the last 7 days goes under the game line, as a challenge.
# Score only, never the player's name (names are typed by players and would land in the channel's own descriptions).
# Read with the game's public publishable key (the same one the game page ships; RLS hides moderated rows). No score,
# or any error, = no line. Repository variable GAME_TOP=0 rolls back.
BOARD_URL = "https://zlfaqmcvjwevnaxftjoh.supabase.co"
BOARD_KEY = "sb_publishable_fbhUcGGnRZmjd3oZBdr55g_joNbTJ9U"
_WEEK_TOP = {}


def week_top(env=None, fetch=None, now=None):
    env = os.environ if env is None else env
    if S(env.get("GAME_TOP")) == "0":
        return 0
    if "v" in _WEEK_TOP and fetch is None:
        return _WEEK_TOP["v"]
    now = now or dt.datetime.now(dt.timezone.utc)
    since = (now - dt.timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    url = BOARD_URL + "/rest/v1/scores?select=score&order=score.desc&limit=1&created_at=gte." + since
    best = 0
    try:
        code, txt = (fetch or _req)(url, "GET", {"apikey": BOARD_KEY, "Accept": "application/json"})
        rows = json.loads(txt) if code == 200 else []
        best = int(rows[0]["score"]) if rows and int(rows[0].get("score") or 0) > 0 else 0
    except Exception as e:  # noqa: BLE001 - a missing challenge line never blocks a publish
        log("week_top skipped: %s" % e)
    if fetch is None:
        _WEEK_TOP["v"] = best
    return best


def game_line(r, env=None, top=None):
    env = os.environ if env is None else env
    if S(env.get("GAME_LINK")) == "0" or S(r.get("pillar")) != "Gaming":
        return ""
    best = week_top(env) if top is None else top
    if best > 0:
        return GAME_LINE + "\n🏆 أعلى نتيجة في آخر 7 أيام: {:,} نقطة، تقدر تتعداها؟".format(best)
    return GAME_LINE


def texts(r):
    hashtags = S(r.get("hashtags"))
    cta = str(r.get("cta") or "")
    caption = str(r.get("caption") or "")
    yt_only = re.search(r"اشترك|الجرس|القناة|subscribe", cta, re.I) is not None
    social_cta = "وش رأيك؟ اكتبه في التعليقات" if (not cta or yt_only) else cta
    tag_list = [x for x in hashtags.split() if x.startswith("#")]
    return {
        "title": str(r.get("title_seo") or ""),
        "description": "\n\n".join(x for x in [caption, cta, game_line(r), hashtags] if x),
        "tt_description": "\n\n".join(x for x in [search_lead(r, caption), social_cta, " ".join(tag_list[:4])] if x),
        "fb_description": "\n\n".join(x for x in [search_lead(r, caption), social_cta] if x),
        "yt_tags": [t for t in hashtags.replace("#", "").split() if t],
        "caption": caption, "cta": cta, "hashtags": hashtags, "engage_q": engage_q(r),
    }

# ---- GitHub release asset ----
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None

def gh_get_json(path):
    code, txt = _req("https://api.github.com/repos/%s/%s" % (REPO, path), "GET",
                     {"Authorization": "Bearer " + GH_TOKEN, "Accept": "application/vnd.github+json"})
    return code, (json.loads(txt) if code == 200 and txt.strip() else {})

# 2026-12-01: an extra video made outside the render (the Oasis Falcon trailer) lives on the public site, not in a render
# release; only this one https prefix is fetched directly, everything else still needs a GitHub release.
SITE_MEDIA = site_base() + "/media/"   # 2026-12-18: SITE_BASE


def site_asset(video_url, head=None):
    """(tag, asset, err) for a SITE_MEDIA mp4: asset id "direct:<url>" (download_asset fetches it), size from a HEAD."""
    if not video_url.endswith(".mp4") or ".." in video_url[len(SITE_MEDIA):]:
        return "site", None, "no-usable-mp4"
    try:
        size = int((head or _head_size)(video_url) or 0)
    except Exception as e:  # noqa: BLE001
        return "site", None, "site-http %s" % str(e)[:80]
    if size <= 1000000:
        return "site", None, "no-usable-mp4"
    return "site", {"id": "direct:" + video_url, "size": size}, ""


def _head_size(url):
    # 2026-12-18: Cloudflare Pages (SITE_BASE) answers 403 to urllib's default User-Agent
    with urllib.request.urlopen(urllib.request.Request(url, method="HEAD", headers={"User-Agent": "tokyo-fleet/1.0"}), timeout=60) as resp:
        size = resp.headers.get("Content-Length")
    if size:
        return size
    # Cloudflare Pages sends no Content-Length on a HEAD (and ignores Range): count the bytes of a GET, capped at 200 MB
    n = 0
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "tokyo-fleet/1.0"}), timeout=300) as resp:
        while n <= 200 * 1024 * 1024:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            n += len(chunk)
    return n


def release_asset(video_url):
    if video_url.startswith(SITE_MEDIA):
        return site_asset(video_url)
    tag = (video_url.split("/download/", 1)[1] if "/download/" in video_url else "").split("/")[0]
    if not tag:
        return tag, None, "no-tag"
    code, rel = gh_get_json("releases/tags/" + urllib.parse.quote(tag, safe=""))
    if code == 404:
        return tag, None, "bad-tag"
    if code != 200:
        return tag, None, "release-http-%d" % code
    video = next((a for a in rel.get("assets") or [] if a.get("content_type") == "video/mp4"), None)
    if not video or int(video.get("size") or 0) <= 1000000:
        return tag, None, "no-usable-mp4"
    return tag, video, ""

def download_asset(asset_id):
    if str(asset_id).startswith("direct:" + SITE_MEDIA):   # 2026-12-01: see site_asset
        with urllib.request.urlopen(urllib.request.Request(str(asset_id)[len("direct:"):], headers={"User-Agent": "tokyo-fleet/1.0"}), timeout=300) as resp:
            return resp.read()
    # GitHub answers with a 302 to a signed storage URL; the token must NOT follow it there.
    opener = urllib.request.build_opener(_NoRedirect)
    req = urllib.request.Request("https://api.github.com/repos/%s/releases/assets/%s" % (REPO, asset_id),
                                 headers={"Authorization": "Bearer " + GH_TOKEN, "Accept": "application/octet-stream"})
    try:
        with opener.open(req, timeout=120) as resp:
            return resp.read()
    except urllib.error.HTTPError as e:
        if e.code not in (301, 302, 303, 307, 308):
            raise
        loc = e.headers.get("Location")
    with urllib.request.urlopen(urllib.request.Request(loc), timeout=300) as resp:
        return resp.read()

# ---- Upload-Post ----
def up_post(fields, video):
    # round 58: YouTube and TikTok go through Zernio when publish_config 'zernio' = 'on'. Any Zernio failure falls through
    # to Upload-Post below (while Upload-Post is unpaid that is a billing hold, which counts no attempt), so a Zernio
    # problem can never burn a video; t2-zernio reports it.
    plat = next((S(v) for k, v in fields if k == "platform[]"), "")
    if plat == "youtube" and yt_direct.switch_on():
        # round 110: the free YouTube Data API first; any failure falls through to Zernio / Upload-Post below
        try:
            code, txt = yt_direct.post(fields, video)
            if 200 <= code < 300 and not up_failed(txt):
                yt_direct.report(True)
                return code, txt
            log("  yt_direct refused (HTTP %d %s) - falling back" % (code, txt[:200]))
            yt_direct.report(False, "HTTP %d %s" % (code, txt[:200]))
        except Exception as e:  # noqa: BLE001
            log("  yt_direct failed (%s) - falling back" % str(e)[:200])
            yt_direct.report(False, str(e)[:200])
    if plat == "tiktok" and tiktok_direct.switch_on():
        # round 110: the official TikTok API first (posts at once - the API cannot schedule); any failure falls through
        try:
            code, txt = tiktok_direct.post(fields, video)
            if 200 <= code < 300 and not up_failed(txt):
                tiktok_direct.report(True)
                return code, txt
            log("  tiktok_direct refused (HTTP %d %s) - falling back" % (code, txt[:200]))
            tiktok_direct.report(False, "HTTP %d %s" % (code, txt[:200]))
        except Exception as e:  # noqa: BLE001
            log("  tiktok_direct failed (%s) - falling back" % str(e)[:200])
            tiktok_direct.report(False, str(e)[:200])
    if plat in ("youtube", "tiktok") and zernio.switch_on():
        try:
            code, txt = zernio.post(fields, video)
            if 200 <= code < 300 and not up_failed(txt):
                zernio.report(True, plat)
                return code, txt
            log("  zernio %s refused (HTTP %d %s) - falling back to Upload-Post" % (plat, code, txt[:200]))
            zernio.report(False, plat, "HTTP %d %s" % (code, txt[:200]))
        except Exception as e:  # noqa: BLE001
            log("  zernio %s failed (%s) - falling back to Upload-Post" % (plat, str(e)[:200]))
            zernio.report(False, plat, str(e)[:200])
    boundary = uuid.uuid4().hex
    parts = []
    for k, v in fields:
        parts.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n" % (boundary, k)).encode("utf-8")
                     + str(v).encode("utf-8") + b"\r\n")
    parts.append(("--%s\r\nContent-Disposition: form-data; name=\"video\"; filename=\"video.mp4\"\r\n"
                  "Content-Type: video/mp4\r\n\r\n" % boundary).encode("utf-8") + video + b"\r\n")
    body = b"".join(parts) + ("--%s--\r\n" % boundary).encode("utf-8")
    req = urllib.request.Request(UP + "/upload", data=body, method="POST", headers={
        "Authorization": "Apikey " + UP_KEY, "Content-Type": "multipart/form-data; boundary=" + boundary})
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            return resp.getcode(), resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")

def up_status(request_id):
    if request_id.startswith("zernio:"):   # round 58: a post that went through Zernio
        return zernio.status(request_id[len("zernio:"):])
    if request_id.startswith("ytdirect:"):   # round 110: a direct YouTube upload already carries its video id
        return 200, json.dumps({"success": True, "video_id": request_id[len("ytdirect:"):]})
    code, txt = _req(UP + "/uploadposts/status?request_id=" + urllib.parse.quote(request_id, safe=""),
                     "GET", {"Authorization": "Apikey " + UP_KEY})
    return code, txt

YT_ID = re.compile(r"(?:youtu\.be/|watch\?v=|shorts/)([A-Za-z0-9_-]{11})")
YT_ID2 = re.compile(r"\"video_id\"\s*:\s*\"([A-Za-z0-9_-]{11})\"")
def yt_id(txt):
    m = YT_ID.search(txt or "") or YT_ID2.search(txt or "")
    return m.group(1) if m else ""

def up_failed(txt):
    t = (txt or "").lower()
    return bool(re.search(r"\"success\"\s*:\s*false", t)) or bool(re.search(r"\"status\"\s*:\s*\"(failed|error)\"", t))

def yt_status_failed(txt):
    """A status poll counts as failed only when Upload-Post has finished the request and its YouTube result is an explicit
    failure (or the whole request failed). 2026-09-27: up_failed() matched any "success": false in the status body, which
    Upload-Post returns for a result that is still processing — the 11:00 and 13:00 runs of 2026-09-26 called a queued upload
    failed, retried it, and the same video went up on YouTube three times. Still processing → the slot is parked as pending."""
    try:
        b = json.loads(txt or "{}")
    except ValueError:
        return False
    if not isinstance(b, dict):
        return False
    st = S(b.get("status")).lower()
    res = b.get("results") if isinstance(b.get("results"), list) else []
    yt = next((x for x in res if isinstance(x, dict) and S(x.get("platform")).lower() == "youtube"), None)
    if st in ("failed", "error"):
        return True
    return st == "completed" and (yt is None or yt.get("success") is False)

def iso_in(minutes):
    return (NOW + dt.timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")

# 2026-10-03 review: every video went up as category 20 (Gaming), Anime and Gardening included, so YouTube suggested
# them to the wrong audience. Anime -> 1 (Film & Animation), Gardening -> 26 (Howto & Style), Gaming stays 20.
YT_CATEGORY = {'Gaming': '20', 'Anime': '1', 'Gardening': '26'}

def search_lead(r, caption):
    """Round 102 #2 (2026-11-02): TikTok (and Instagram / Facebook, which reuse these texts) rank a video on the words its
    caption opens with. The SEO title already carries the work's name in its first 25 characters, so it leads the
    caption unless the caption already opens with that name. YouTube keeps title + caption as before."""
    title = " ".join(str(r.get("title_seo") or "").split())
    if not title:
        return caption
    head = " ".join(title.split()[:2])
    if head and head in str(caption or "")[:80]:
        return caption
    return title + "\n" + caption if caption else title


def yt_fields(r, T, request_id):
    f = [("user", UP_USER), ("platform[]", "youtube"), ("title", T["title"]), ("description", T["description"]),
         ("categoryId", YT_CATEGORY.get(S(r.get("pillar")), "20")), ("privacyStatus", "public"), ("containsSyntheticMedia", "true"),
         ("selfDeclaredMadeForKids", "false"), ("embeddable", "true"), ("defaultLanguage", "ar"),
         ("async_upload", "true"), ("request_id", request_id)]
    return f + [("tags[]", t) for t in T["yt_tags"]] + ([("first_comment", T["engage_q"])] if T.get("engage_q") else [])   # round 55 #2

def rid(which, sid):
    # client request_id: the publish-log reader maps every Upload-Post history row back to its slot by it
    return "gh-%s-%s-%s" % (which, sid, NOW.strftime("%Y%m%d%H%M"))

def fb_fields(T, sid):
    return [("user", UP_USER), ("platform[]", "facebook"), ("facebook_page_id", FB_PAGE),
            ("facebook_media_type", "REELS"), ("title", T["title"]), ("description", T["fb_description"]),
            ("scheduled_date", iso_in(45)), ("request_id", rid("fb", sid))] + ([("first_comment", T["engage_q"])] if T.get("engage_q") else [])   # round 55 #2

def tt_fields(T, sid):
    # Upload-Post ignores `description` on TikTok video: the caption is tiktok_title (<= 2200), falling back to
    # title. Until 2026-09-25 TikTok got only the SEO title; now it gets caption + comment prompt + 4 hashtags.
    return [("user", UP_USER), ("platform[]", "tiktok"), ("title", T["title"]),
            ("tiktok_title", T["tt_description"][:2200]), ("description", T["tt_description"]),
            ("is_ai_generated", "true"), ("scheduled_date", iso_in(90)), ("request_id", rid("tt", sid))]

def ig_fields(T, sid):
    # round 30 #1: Instagram Reels through the same Upload-Post profile, 60 min after YouTube (caption = the TikTok text)
    return [("user", UP_USER), ("platform[]", "instagram"), ("title", T["title"]),
            ("instagram_title", T["tt_description"][:2200]), ("media_type", "REELS"), ("share_to_feed", "true"),
            ("scheduled_date", iso_in(60)), ("request_id", rid("ig", sid))] + ([("first_comment", T["engage_q"])] if T.get("engage_q") else [])   # round 55 #2

_IG = None

def ig_on():
    """Round 30 #1: Instagram goes out only once it is connected to the Upload-Post profile. Checked on every run, so
    connecting it in Upload-Post switches it on with no code change. Any error counts as off; FB/TikTok are untouched."""
    global _IG
    if _IG is None:
        def find(o, key):
            if isinstance(o, dict):
                if key in o:
                    return o[key]
                o = list(o.values())
            if isinstance(o, list):
                for v in o:
                    r = find(v, key)
                    if r is not None:
                        return r
            return None
        try:
            code, txt = _req(UP + "/uploadposts/users/" + urllib.parse.quote(UP_USER, safe=""), "GET",
                             {"Authorization": "Apikey " + UP_KEY})
            acc = find(json.loads(txt), "social_accounts") if code == 200 else None
            _IG = bool(isinstance(acc, dict) and acc.get("instagram"))
            log("  instagram connected in Upload-Post: %s (HTTP %d)" % (_IG, code))
        except Exception as e:  # noqa: BLE001
            log("  instagram check failed (%s) - skipped" % e)
            _IG = False
    return _IG

IG_PER_DAY = 1   # round 34 #2 default; round 60 #1: publish_config ig_per_day (1 or 2), set by the Instagram reach gate
_IGPD = []


def ig_per_day():
    """Round 60 #1: Reels a day from publish_config ig_per_day. uploadpost_agents.igreach raises it to 2 once three Reels
    in a row from his Meta app reached people, and puts it back to 1 if a day's second Reel reaches nobody. Unreadable or
    anything else = 1. Read once per run."""
    if not _IGPD:
        n = IG_PER_DAY
        try:
            rows = sb("GET", "publish_config?select=value&key=eq.ig_per_day") or []
            n = 2 if S((rows[0] if rows else {}).get("value")) == "2" else 1
        except Exception as e:  # noqa: BLE001
            log("  ig_per_day unreadable (%s) - one Reel a day" % str(e)[:120])
        _IGPD.append(n)
    return _IGPD[0]
# round 42 #7: in the first 11 Reels Anime averaged 58 views and Gardening 0 (small sample), so the day's one Reel goes
# to an Anime or Gaming video; the 21:00 run sends whatever it publishes if none went out yet. Review after two weeks.
# Round 91 #1 (2026-10-24, approved by the owner): the eight Anime Reels from 2026-10-08 on reached nobody (0-1 views each),
# while the only Reels that reached people since 10-14 were Gardening (198) and Gaming (149). The Reel goes to those two
# pillars only - the time tests included, and no any-pillar fallback from 20:00 - so an Anime-only day sends no Reel.
# weekly #12 (2026-11-02, approved by the owner): from 2026-10-24 three of six Gardening Reels reached ~100 accounts each
# while no Gaming Reel passed 13 - the day's Reel is Gardening only (an all-Anime/Gaming day sends no Reel).
IG_PILLARS = ("Gardening",)
IG_EVENING_TEST = ("2026-10-17", "2026-10-23")   # round 70 #2: a week in which the day's Reel goes out with the evening run
# round 87 #4: the evening week ran while his Meta app was still unpublished (Facebook reels from it reached nobody),
# so it is read again as an A/B inside one week: evening (18:00 on) on even days, daytime (before 18:00) on odd days.
IG_TIME_AB = ("2026-10-24", "2026-10-30")


def ig_turn_now(pillar, now=None):
    """Whether this run may carry the day's Instagram Reel. Round 42 #7: an Anime or Gaming video, or any pillar from
    20:00. Round 70 #2 (17-23 Oct, Riyadh): only the evening runs (18:00 on) carry it, any pillar - the one Reel from his
    Meta app that reached people went out at 21:00 and the two sent at 11:00 / 13:00 reached nobody (3 Reels, a weak
    sign, hence a one-week test; the igreach guard keeps the comparison in t2-igreach time_test)."""
    t = (now or NOW).astimezone(RIYADH)
    if S(pillar) not in IG_PILLARS:   # round 91 #1
        return False
    if IG_TIME_AB[0] <= t.date().isoformat() <= IG_TIME_AB[1] and t.date().isoformat() < MORNING_FROM:   # round 87 #4 · round 98 #2: no evening runs from MORNING_FROM, so the A/B closes on 2026-10-27 (4 days, 2 per arm)
        return (t.hour >= 18) if t.date().toordinal() % 2 == 0 else (t.hour < 18)
    if IG_EVENING_TEST[0] <= t.date().isoformat() <= IG_EVENING_TEST[1]:
        return t.hour >= 18
    return True   # round 91 #1: Gardening at any run (weekly #12) (checked above)

def ig_sent_today():
    """Round 34 #2: Instagram spreads only the first Reel of the day from this new account - on 4-5 Oct the 11:00 Reels
    reached 87 and 157 people and every later Reel those days reached 0-1. So one Reel a day (the first publish) until
    the account has a following. A failed check counts as "already sent", so it never floods the account."""
    start = NOW.astimezone(RIYADH).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(dt.timezone.utc)
    try:
        rows = sb("GET", "slot_history?select=slot_id&changed_by=eq.gh:publish:sent-ig&changed_at=gte."
                  + urllib.parse.quote(start.strftime("%Y-%m-%dT%H:%M:%SZ"), safe="")) or []
        return len(rows)
    except Exception as e:  # noqa: BLE001
        log("  instagram daily check failed (%s) - no Reel this run" % e)
        return 99   # round 60 #1: an unreadable count = the day is full, whatever ig_per_day says

# ---- store writes (every write bumps version so the sync pulls it) ----
def fresh_version(slot_id):
    rows = sb("GET", "slots?select=version&slot_id=eq." + urllib.parse.quote(slot_id, safe="")) or []
    return int(float((rows[0] if rows else {}).get("version") or 0))

def write_slot(slot_id, fields, why):
    if DRY_RUN:
        log("  [dry-run] would PATCH %s (%s): %s" % (slot_id, why, json.dumps(fields, ensure_ascii=False)[:600]))
        return
    _avoid_sync_window()
    fields = dict(fields, version=fresh_version(slot_id) + 1)
    sb("PATCH", "slots?slot_id=eq." + urllib.parse.quote(slot_id, safe=""), body=fields, prefer="return=minimal")

def markers(slot_id):
    rows = sb("GET", "slot_history?select=changed_by&slot_id=eq." + urllib.parse.quote(slot_id, safe="")) or []
    got = {S(x.get("changed_by")) for x in rows}
    return {"fb": any(c.endswith("sent-fb") for c in got), "tt": any(c.endswith("sent-tt") for c in got),
            "ig": any(c.endswith("sent-ig") for c in got)}

def mark(slot_id, status, which, note):
    if DRY_RUN:
        return
    _avoid_sync_window()
    add_history([{"slot_id": slot_id, "status": status, "changed_by": "gh:publish:sent-" + which,
                  "note": json.dumps(note, ensure_ascii=False)}])

def email(title, body):
    if DRY_RUN:
        log("  [dry-run] would e-mail: " + title)
        return
    code, _ = _req("https://api.github.com/repos/%s/dispatches" % REPO, "POST",
                   {"Authorization": "Bearer " + GH_TOKEN, "Accept": "application/vnd.github+json",
                    "Content-Type": "application/json"},
                   {"event_type": "n8n-alert", "client_payload": {"title": title, "body": body[:3000]}})
    log("  e-mail dispatch HTTP %d" % code)

def published_fields(vid):
    return {"status": "Published", "published_url": "https://youtu.be/" + vid, "youtube_video_id": vid,
            "published_at": dt.datetime.now(dt.timezone.utc).isoformat(), "owner": "unclaimed",
            "updated_by": "gh:publish"}

# ---- a hold left by an earlier run: YouTube still processing on Upload-Post ----
def fb_comments(rows, out):
    """Round 55 #2: the first comment under the Facebook Reels that went straight to the Page (scheduled +45 min) - added by
    a later run once the Reel is live, as the Page, once per Reel (marker gh:publish:fb-comment, kept even on a failure so
    it never repeats)."""
    if DRY_RUN:
        return
    since = (NOW - dt.timedelta(hours=26)).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        sent = sb("GET", "slot_history?select=slot_id,note&changed_by=eq.gh:publish:sent-fb&changed_at=gte.%s&limit=50" % since) or []
        done = set(S(h.get("slot_id")) for h in (sb("GET", "slot_history?select=slot_id&changed_by=eq.gh:publish:fb-comment"
                                                       "&changed_at=gte.%s&limit=200" % since) or []))
    except Exception as e:  # noqa: BLE001 - the publish itself goes on
        log("fb comments skipped: %s" % e); return
    by_id = dict((S(r.get("slot_id")), r) for r in rows)
    n = 0
    for h in sent if isinstance(sent, list) else []:
        sid = S(h.get("slot_id"))
        m = re.search(r"video_id\W+(\d{6,})", S(h.get("note")))
        if n >= 4 or sid in done or sid not in by_id or not m:
            continue
        done.add(sid)
        try:
            c, b = meta_fb.status(m.group(1))
            if not (c == 200 and isinstance(b, dict) and b.get("published") is True):
                continue
            q = texts(by_id[sid])["engage_q"]
            c2, b2 = meta_fb.comment(m.group(1), q)
        except Exception as e:  # noqa: BLE001
            log("  fb comment %s failed: %s" % (sid, e)); continue
        ok = c2 == 200 and isinstance(b2, dict) and bool(S(b2.get("id")))
        add_history([{"slot_id": sid, "status": S(by_id[sid].get("status")), "changed_by": "gh:publish:fb-comment",
                      "note": json.dumps({"http": c2, "ok": ok, "q": q[:120]}, ensure_ascii=False)}])
        out.append("| %s | تعليق فيسبوك | %s |" % (sid, "نزل" if ok else "فشل %s" % c2))
        n += 1


def published_note(T, vid, yt_rid, send_fb, send_tt, send_ig):
    """Round 65 #2: the publish notice names the road each platform really takes. Since round 58 YouTube and TikTok go
    through Zernio and Facebook / Instagram through the owner's Meta app, but the notice still said «عبر Upload-Post»."""
    yt_via = ("Zernio" if S(yt_rid).startswith("zernio:")
              else "YouTube API" if S(yt_rid).startswith("ytdirect:") else "Upload-Post")   # round 110
    others = []
    if send_fb:
        others.append("فيسبوك (%s)" % ("تطبيق Meta حقك" if meta_fb.switch_on() else "Upload-Post"))
    if send_tt:
        others.append("تيك توك (%s)" % ("Zernio" if zernio.switch_on() else "Upload-Post"))
    if send_ig:
        others.append("انستقرام (%s)" % ("تطبيق Meta حقك" if meta_fb.ig_switch_on() else "Upload-Post"))
    return ("نُشر علنياً على يوتيوب (عبر %s)\n%s\nhttps://youtu.be/%s" % (yt_via, T["title"], vid)
            + ("\n\nوبعده ينرسل آلياً: %s — لا ترفعها يدوياً." % "، ".join(others) if others else ""))


def zernio_links(rows, out):
    """Round 58: TikTok gives a post its public URL some minutes after publishing; a TikTok post sent through Zernio
    gets its tiktok_url here once Zernio has it, so the TikTok link check and metrics see the video."""
    if DRY_RUN or not zernio.KEY:
        return
    since = (NOW - dt.timedelta(hours=48)).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        sent = sb("GET", "slot_history?select=slot_id,note&changed_by=eq.gh:publish:sent-tt&changed_at=gte.%s&limit=50" % since) or []
    except Exception as e:  # noqa: BLE001 - the publish itself goes on
        log("zernio links skipped: %s" % e); return
    by_id = dict((S(r.get("slot_id")), r) for r in rows)
    n = 0
    for h in sent if isinstance(sent, list) else []:
        sid = S(h.get("slot_id"))
        m = re.search(r"zernio:([A-Za-z0-9]+)", S(h.get("note")))
        r = by_id.get(sid)
        if not m or not r or S(r.get("tiktok_url")) or n >= 6:
            continue
        n += 1
        try:
            _c, txt = zernio.status(m.group(1))
            res = json.loads(txt).get("results") or []
        except Exception as e:  # noqa: BLE001
            log("  zernio link %s: %s" % (sid, str(e)[:120])); continue
        tt = next((x for x in res if isinstance(x, dict) and S(x.get("platform")) == "tiktok"), {})
        if S(tt.get("url")):
            write_slot(sid, {"tiktok_url": S(tt["url"])}, "zernio-tt-link")
            out.append("| %s | رابط تيك توك (Zernio) | %s |" % (sid, S(tt["url"])))
        elif tt.get("success") is False:
            out.append("| %s | تيك توك عبر Zernio | فشل: %s |" % (sid, S(tt.get("error"))[:120]))


def resolve_pending(rows, out):
    for r in [x for x in rows if S(x.get("published_url")).startswith("pending-upload-post:")][:3]:
        req_id = S(r["published_url"]).split(":", 1)[1]
        code, txt = up_status(req_id)
        vid = yt_id(txt) if code == 200 else ""
        out.append("| %s | معلّق من تشغيل سابق | %s |" % (r["slot_id"], ("حُلّ: youtu.be/" + vid) if vid else ("ما زال معلّقاً (HTTP %d)" % code)))
        if vid:
            write_slot(r["slot_id"], published_fields(vid), "resolve-pending")

BILLING_RE = re.compile(r"payment|billing|subscription|past[ _-]?due|unpaid|insufficient funds|plan (?:has )?expired|upgrade your plan", re.I)


def up_billing(code, txt):
    """Round 48 #1: Upload-Post refusing a post because the subscription is unpaid - not this video's fault. A 2xx reply that
    only carries a billing warning is not a refusal (those are counted by the t2-billing guard)."""
    t = str(txt or "")[:3000]
    if code == 402:
        return True
    return (code >= 400 or up_failed(t)) and bool(BILLING_RE.search(t))


def meta_state(ok, detail=""):
    """Round 48: the direct Facebook leg reports itself, so a broken Meta app shows in the guard brief instead of hiding
    behind the silent Upload-Post fallback (2026-10-10 ~21:00 Riyadh the app stopped answering and nothing said so)."""
    try:
        from state import put_state
        if ok:
            put_state("t2-meta-direct", "META-DIRECT-OK", {"last_ok": NOW.isoformat()}, needs_action="no", writer="gh:publish")
        else:
            put_state("t2-meta-direct", "META-DIRECT-FAIL", {
                "error": str(detail)[:300], "at": NOW.isoformat(),
                "fix": "فيسبوك راجع يمر عبر Upload-Post لأن تطبيق Meta ما عاد يقبل الطلبات. قل لـClaude «ميتا» يشخّصه."},
                needs_action="yes", writer="gh:publish")
    except Exception as e:  # noqa: BLE001
        log("  meta state not written: %s" % e)


def fail_attempt(r, T, stage, detail, lines):
    nxt = int(float(r.get("publish_attempts") or 0)) + 1
    fields = {"publish_attempts": nxt, "updated_by": "gh:publish:attempt"}
    if nxt >= 3:
        fields.update({"status": "Blocked", "owner": "unclaimed", "updated_by": "gh:publish:blocked-attempts"})
    lines.append("- فشل %s (المحاولة %d/3): %s" % (stage, nxt, detail[:200]))
    write_slot(r["slot_id"], fields, "attempt")
    if nxt >= 3:
        email("⛔ حُجز بعد ثلاث محاولات — " + r["slot_id"],
              "فشل نشر هذا السلوت ثلاث مرات متتالية فنُقل إلى Blocked حتى لا يخنق الطابور.\n" + T["title"]
              + "\n\nقل لـClaude «السلوت المحجوز» ليشخّصه ويعيده.")
    return {"yt": "FAIL", "stage": stage, "attempt": nxt}

def minutes_since_last_publish(rows):
    stamps = []
    for x in rows:
        if S(x.get("status")) == "Published" and S(x.get("published_at")):
            try:
                d = dt.datetime.fromisoformat(S(x["published_at"]).replace("Z", "+00:00"))
                stamps.append(d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc))
            except ValueError:
                pass
    return int((NOW - max(stamps)).total_seconds() // 60) if stamps else None

def evening_skip(rows, now=None):
    """Round 54 #2: '' to go on, else why this run steps aside."""
    t = (now or NOW).astimezone(RIYADH)
    if t.hour in (19, 20) and not evening_day(t.date()):
        return "تشغيل 7 المغرب يشتغل بأيام تجربة المساء بس — اليوم موعد المساء 9 الليل."
    if t.hour >= 21 and evening_day(t.date()):
        g = minutes_since_last_publish(rows)
        if g is not None and g <= (t.hour - 19) * 60 + t.minute + 30:   # something went out from about 18:30
            return "يوم تجربة المساء: فيديو المساء نزل الساعة 7 — تشغيل 9 الليل يتنحّى."
    return ""


def catchup_pick(rows):
    """Round 57 #3: while Upload-Post refused for billing, Facebook went on (round 56) and YouTube/TikTok fell behind by
    up to four videos a day - and four renders a day keep the gap from ever closing on its own. A catch-up run picks the
    oldest video Facebook already had but YouTube has not, ignoring its planned time (the planner keeps pushing
    unpublished slots forward), by the publisher's own layers and mix."""
    try:
        hist = sb("GET", "slot_history?select=slot_id&changed_by=eq.gh:publish:sent-fb&changed_at=gte.%s&limit=1000"
                  % (NOW - dt.timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")) or []
    except Exception as e:  # noqa: BLE001
        log("catch-up: sent-fb markers unreadable (%s)" % str(e)[:120])
        hist = []
    fb_done = set(S(h.get("slot_id")) for h in hist if isinstance(h, dict))
    pool = [x for x in rows if S(x.get("fb_url")) or S(x.get("slot_id")) in fb_done]
    r, info = pick(pool, now=NOW + dt.timedelta(days=60))
    info["layer"] = "catchup/" + S(info.get("layer"))
    return r, info


def fb_mix_rows(rows):
    """Round 58 #1: the last 7 days as the Page saw them (sent-fb markers), so the Facebook-only pick keeps the pillar split
    instead of counting YouTube publishes that stopped with Upload-Post. None when the markers can't be read."""
    since = (NOW - dt.timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        hist = sb("GET", "slot_history?select=slot_id,changed_at&changed_by=eq.gh:publish:sent-fb&changed_at=gte.%s&limit=500"
                  % since) or []
    except Exception as e:  # noqa: BLE001
        log("  fb mix: sent-fb markers unreadable (%s)" % str(e)[:120])
        return None
    pil = dict((S(r.get("slot_id")), S(r.get("pillar"))) for r in rows)
    return [{"status": "Published", "pillar": pil.get(S(h.get("slot_id")), ""), "published_at": S(h.get("changed_at"))}
            for h in hist if isinstance(h, dict)]


def fb_next(rows, sid, anytime=False):
    """Round 56 #1: the next due video Facebook has not had yet, by the publisher's own pick (schedule, layers, mix),
    leaving out the slot this run already handles. None when nothing else is due.
    Round 58 #1: anytime=True (Upload-Post refusing for billing) ignores the planned time, like the catch-up pick, and
    weighs the mix on the Page's own week - on 2026-10-14 the Page got two Reels (both Gardening) while 15 finished
    videos waited behind planned times the planner keeps pushing forward."""
    if MODE == "catchup":   # round 57 #3: catch-up runs only clear the YouTube / TikTok backlog
        return None
    pool = [x for x in rows if S(x.get("slot_id")) != sid and not S(x.get("fb_url"))]
    mix_rows = fb_mix_rows(rows) if anytime else None
    for _ in range(4):
        r2, _info = (pick(pool, due_by=NOW + dt.timedelta(days=60), mix_rows=mix_rows, youtube=False) if anytime
                     else pick(pool, youtube=False))   # round 105 #1: a Facebook-only pick, not a YouTube upload
        if not r2:
            return None
        if not markers(r2["slot_id"])["fb"]:
            return r2
        pool = [x for x in pool if x is not r2]
    return None


def fb_advance(rows, sid, lines, outcome, anytime=False):
    """Round 56 #1: the picked video already went to Facebook but is still waiting for YouTube (Upload-Post refused for
    billing on 2026-10-13, so the same slot came back every run and the Page got one Reel a day instead of four). The run
    then sends the next due video straight to the Page; YouTube, TikTok and Instagram take the same videos in order once
    Upload-Post publishes again, and the sent-fb marker keeps Facebook from ever getting one twice. A failure only logs:
    no Upload-Post fallback, no attempt counted - the normal path sends that video later."""
    if MODE == "catchup":   # round 57 #3
        return
    r2 = fb_next(rows, sid, anytime)   # round 58 #1
    if not r2:
        lines.append("- فيسبوك: ما فيه فيديو ثاني مستحق ينزل بداله")
        outcome["fb_next"] = "-"
        return
    sid2 = r2["slot_id"]
    tag2, asset2, err2 = release_asset(S(r2.get("video_url")))
    if err2:
        lines.append("- فيسبوك (التالي %s): الإصدار %s غير صالح (%s)" % (sid2, tag2, err2))
        outcome["fb_next"] = "%s %s" % (sid2, err2)
        return
    try:
        video2 = download_asset(asset2["id"])
        T2 = texts(r2)
        c, t = meta_fb.reel(video2, T2["fb_description"], minutes=fb_minutes())   # report 2026-11-27
    except Exception as e:  # noqa: BLE001
        c, t = 0, str(e)[:200]
    ok = 200 <= c < 300 and not up_failed(t)
    if ok:
        write_slot(sid2, {"fb_url": json.loads(t)["url"]}, "fb-direct")
        meta_state(True)
        mark(sid2, S(r2.get("status")), "fb", {"http": c, "reply": t[:300], "advance_of": sid})
    else:
        log("  fb advance %s failed (HTTP %d %s)" % (sid2, c, t[:200]))
        meta_state(False, "HTTP %d %s" % (c, t[:200]))
    outcome["fb_next"] = "%s %s" % (sid2, "FB-QUEUED" if ok else "FB-FAIL")
    lines.append("- فيسبوك بدال الفيديو الواقف: %s %s" % (sid2, "جُدول ✅" if ok else "فشل HTTP %d" % c))
    if ok and anytime:
        ig_advance(r2, sid2, video2, T2, sid, lines, outcome)   # round 58 #1


def ig_advance(r2, sid2, video2, T2, sid, lines, outcome):
    """Round 58 #1: Instagram's one Reel a day follows the video Facebook advanced to. While Upload-Post refuses, every run
    picks the same stuck video, which already had its Reel (2026-10-14 21:01), so Instagram would stop for as long as
    YouTube does. Same rule as the normal path (Anime/Gaming, any pillar from 20:00, one a day); his Meta app only."""
    if not meta_fb.ig_switch_on() or markers(sid2)["ig"] or ig_sent_today() >= ig_per_day():
        return
    if not ig_turn_now(r2.get("pillar")):   # round 70 #2
        return
    try:
        c, t = meta_fb.ig_reel(video2, T2["tt_description"][:2200], trial=ig_trial_arm(sid2) == "trial")   # round 117 #1
    except Exception as e:  # noqa: BLE001
        c, t = 0, str(e)[:200]
    ok = 200 <= c < 300 and not up_failed(t)
    if ok:
        ig_done(sid2, t, T2, S(r2.get("status")))
        mark(sid2, S(r2.get("status")), "ig", {"http": c, "reply": t[:300], "advance_of": sid})
    else:
        log("  ig advance %s failed (HTTP %d %s)" % (sid2, c, t[:200]))
    outcome["ig_next"] = "%s %s" % (sid2, "IG-QUEUED" if ok else "IG-FAIL")
    lines.append("- انستقرام مع فيديو فيسبوك البديل: %s %s" % (sid2, "نزل ✅" if ok else "فشل HTTP %d" % c))


IG_COMMENT_TEST = ("2026-10-19", "2026-11-02")   # round 82 #3: Riyadh dates, inclusive


def ig_comment_arm(sid, today=None):
    """Round 82 #3: 12 of the 18 Reels measured in the three weeks to 2026-10-19 reached nobody (Instagram's own reach and
    views 0) while the same videos got 98-442 views on Facebook and 104-460 on TikTok; the Graph API shows every one of
    them as a Reel shared to the feed, boost-eligible, with no copyright match. Timing is already under test (the evening
    week to 2026-10-23) and the caption carries 4 hashtags, so the one switch left to test is the channel's own first
    comment. Inside the window, half the Reels (md5 of the slot id + ':igc' even) go out without it; compare reach by
    arm. Outside the window every Reel gets the comment as before."""
    import hashlib
    from datetime import datetime, timedelta, timezone
    d = today or datetime.now(timezone(timedelta(hours=3))).date().isoformat()
    if not (IG_COMMENT_TEST[0] <= d <= IG_COMMENT_TEST[1]):
        return "comment"
    return "none" if int(hashlib.md5((str(sid) + ":igc").encode("utf-8")).hexdigest(), 16) % 2 == 0 else "comment"


IG_TRIAL_TEST = ("2026-11-07", "2026-11-20")   # round 117 #1: Riyadh dates, inclusive


def ig_trial_arm(sid, today=None):
    """Round 117 #1 (2026-11-06, approved by the owner): Instagram Trial Reels. Inside the window, half the Reels (md5 of the
    slot id + ':igtrial' odd) go out as trials - shown to non-followers first and graduated by Instagram itself when they
    do well. config/experiments.json igtrial_experiment OFF stops it at once; the decision rule is igtrial_note there.
    Outside the window, or on any error, the Reel is normal."""
    import hashlib
    from datetime import datetime, timedelta, timezone
    try:
        d = today or datetime.now(timezone(timedelta(hours=3))).date().isoformat()
        if not (IG_TRIAL_TEST[0] <= d <= IG_TRIAL_TEST[1]):
            return "normal"
        with open(os.path.join(HERE, "..", "config", "experiments.json"), encoding="utf-8") as f:
            if S(json.load(f).get("igtrial_experiment")).upper() != "ON":
                return "normal"
        return "trial" if int(hashlib.md5((str(sid) + ":igtrial").encode("utf-8")).hexdigest(), 16) % 2 == 1 else "normal"
    except Exception as e:  # noqa: BLE001 - the test never stops a Reel
        log("  ig trial arm unreadable (%s) - a normal Reel" % str(e)[:120])
        return "normal"


def ig_done(sid, txt, T, status=""):
    """Round 56 #3: a Reel published straight to Instagram - its link and media id on the slot (the t2-instagram check
    reads ig_url, the metrics ig_post_id), then the channel's first comment under it (round 55 #2)."""
    b = json.loads(txt)
    write_slot(sid, {"ig_url": S(b.get("url")), "ig_post_id": S(b.get("media_id"))}, "ig-direct")
    if b.get("trial") and not DRY_RUN:   # round 117 #1: the readout counts only Reels that really went out as trials
        try:
            add_history([{"slot_id": sid, "status": status, "changed_by": "gh:publish:ig-trial",
                          "note": "تجربة الدور 117 #1: ريل تجريبي (غير المتابعين أولاً)"}])
        except Exception as e:  # noqa: BLE001
            log("  ig trial note not written: %s" % str(e)[:200])
    q = S(T.get("engage_q"))
    if q and ig_comment_arm(sid) == "none":   # round 82 #3
        log("  ig first comment skipped - comment test, no-comment arm")
        if not DRY_RUN:
            try:
                add_history([{"slot_id": sid, "status": status, "changed_by": "gh:publish:ig-nocomment",
                              "note": "تجربة الدور 82 #3: ريل بدون التعليق الأول"}])
            except Exception as e:  # noqa: BLE001
                log("  ig no-comment note not written: %s" % str(e)[:200])
        q = ""
    if q and not DRY_RUN:
        c, r = 0, {}
        try:
            c, r = meta_fb.ig_comment(b.get("media_id"), q)
            log("  ig first comment HTTP %d %s" % (c, json.dumps(r, ensure_ascii=False)[:120]))
        except Exception as e:  # noqa: BLE001 - the Reel itself is out
            log("  ig first comment failed: %s" % str(e)[:200])
        try:   # round 58 #5: on the slot's history like Facebook's (gh:publish:fb-comment), so the Monday digest counts it
            ok_c = 200 <= c < 300 and isinstance(r, dict) and bool(S(r.get("id")))
            add_history([{"slot_id": sid, "status": status, "changed_by": "gh:publish:ig-comment",
                          "note": json.dumps({"http": c, "ok": ok_c, "q": q[:120]}, ensure_ascii=False)}])
        except Exception as e:  # noqa: BLE001
            log("  ig comment note not written: %s" % str(e)[:200])


# ---- round 90 #1: Facebook re-post of the Reels nobody could see ----
# From 2026-10-10 to 2026-10-23 11:17 the Page's Reels went out through the Meta app while it was unpublished: the 39 of
# them in fb_blind had 109 plays between them on 2026-10-24, against a median of 255 a Reel before. Once Facebook reaches
# people again (REPOST_GATE_N Reels published after the app went live, a day old, median REPOST_GATE_MED plays or more),
# the best of them (most TikTok views, under REPOST_SEEN plays, no stale news, no day-bound words) goes to the Page again,
# alone, one a day (MODE=fbrepost, 18:00 Riyadh on the Supabase clock), REPOST_MAX in any REPOST_WINDOW_DAYS days (round 107 #1;
# was REPOST_MAX in all). The hidden copy is deleted and
# the slot gets the new link and leaves fb_blind, so its new numbers count. Writes t2-fbrepost.
REPOST_LIVE = dt.datetime(2026, 10, 23, 8, 20, tzinfo=dt.timezone.utc)
REPOST_MAX, REPOST_GATE_N, REPOST_GATE_MED, REPOST_SEEN = 10, 3, 50, 30
REPOST_WINDOW_DAYS = 30   # round 107 #1 (2026-11-04, approved by the owner): REPOST_MAX counts the last 30 days, not all time
REPOST_GATE_LAST = 6   # round 95 #1: the gate reads the newest Reels only - the first day after the app went live was all zeros


def _ts(v):
    try:
        d = dt.datetime.fromisoformat(S(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)


def repost_gate(rows, now):
    """(open, why) - Facebook reaches people again. Pure."""
    vals = sorted((_ts(r.get("published_at")), float(r.get("fb_views"))) for r in rows
                  if S(r.get("fb_url")) and r.get("fb_views") is not None and S(r.get("fb_views")) != ""
                  and _ts(r.get("published_at")) and REPOST_LIVE <= _ts(r.get("published_at")) <= now - dt.timedelta(hours=24))
    vals = sorted(v for _, v in vals[-REPOST_GATE_LAST:])   # round 95 #1: the newest REPOST_GATE_LAST Reels a day old
    n = len(vals)
    if n < REPOST_GATE_N:
        return False, "%d Reels a day old since the app went live (need %d)" % (n, REPOST_GATE_N)
    med = vals[n // 2] if n % 2 else (vals[n // 2 - 1] + vals[n // 2]) / 2.0
    return med >= REPOST_GATE_MED, "median %g plays on the last %d Reels a day old (gate %d)" % (med, n, REPOST_GATE_MED)


def late_low(rows, now):
    """Round 96 #4: Reels posted after the app went live that stayed under REPOST_SEEN plays two days on (2026-10-23/24:
    One Piece 2 and Itachi 0 on the Page while YouTube gave them 1017 and 549) join the hidden ones on the re-post list -
    the gate still makes sure the newest Reels reach people. Pure."""
    out = set()
    for r in rows:
        t, v = _ts(r.get("published_at")), r.get("fb_views")
        if (S(r.get("fb_url")) and v is not None and S(v) != "" and t and REPOST_LIVE <= t <= now - dt.timedelta(hours=48)
                and float(v) < REPOST_SEEN):
            out.add(S(r.get("slot_id")))
    return out


def repost_pick(rows, blind, done, today):
    """The best hidden Reel still worth showing, or None. Pure."""
    import timewords
    cands = []
    for r in rows:
        sid = S(r.get("slot_id"))
        if sid not in blind or sid in done or S(r.get("status")) != "Published" or not S(r.get("fb_url")) or not S(r.get("video_url")):
            continue
        if float(r.get("fb_views") or 0) >= REPOST_SEEN:
            continue
        o = lanes.opens(r)
        try:
            if o and (today - dt.date.fromisoformat(o)).days >= lanes.NEWS_DAYS:
                continue
        except ValueError:
            continue
        if timewords.found(" ".join(S(r.get(k)) for k in ("caption", "title_seo", "narration"))):
            continue
        cands.append(r)
    cands.sort(key=lambda r: (-float(r.get("tiktok_views") or 0), S(r.get("slot_id"))))
    return cands[0] if cands else None


def run_fb_repost():
    from state import put_state
    rows = get_slots()
    now = dt.datetime.now(dt.timezone.utc)
    st = {"done": [], "max": REPOST_MAX, "window_days": REPOST_WINDOW_DAYS, "runner": "github-actions publisher.py MODE=fbrepost (round 90 #1)"}

    def finish(verdict, why, needs="no"):
        st["why"] = why
        log("fb repost: %s - %s" % (verdict, why))
        if not DRY_RUN:
            put_state("t2-fbrepost", verdict, st, needs_action=needs, writer="gh:fb-repost")

    if S(CFG.get("publish_switch")).upper() != "ON" or not meta_fb.switch_on():
        return finish("FBREPOST-OFF", "publish switch or the Meta app switch is off")
    blind = set(S(x.get("slot_id")) for x in (sb("GET", "fb_blind?select=slot_id&limit=1000") or []))
    blind |= late_low(rows, now)   # round 96 #4: Reels after the app went live that stayed near zero
    hist = sb("GET", "slot_history?select=slot_id,changed_at&changed_by=eq.gh:fb-repost&limit=1000") or []
    done = set(S(h.get("slot_id")) for h in hist)
    st["done"] = sorted(done)
    # round 107 #1 (2026-11-04, approved by the owner): REPOST_MAX in the last REPOST_WINDOW_DAYS days instead of REPOST_MAX for
    # ever - the 10-for-ever list had 2 places left on 2026-11-04 (Naruto / Attack on Titan at 0 plays on the Page, ~470 on
    # TikTok), and any Reel Facebook hid after that would have stayed at zero. A Reel is still re-posted once at most.
    recent = [h for h in hist if (_ts(h.get("changed_at")) or REPOST_LIVE) > now - dt.timedelta(days=REPOST_WINDOW_DAYS)]
    st["window"] = "%d re-posted in the last %d days (max %d)" % (len(recent), REPOST_WINDOW_DAYS, REPOST_MAX)
    if len(recent) >= REPOST_MAX:
        return finish("FBREPOST-OK", "%d Reels re-posted in the last %d days - waits for the oldest to leave the window"
                      % (len(recent), REPOST_WINDOW_DAYS))
    today_r = now.astimezone(RIYADH).date()
    if any((_ts(h.get("changed_at")) or REPOST_LIVE).astimezone(RIYADH).date() == today_r for h in hist):
        return finish("FBREPOST-OK", "one Reel already re-posted today")
    ok, why = repost_gate(rows, now)
    st["gate"] = why
    if not ok:
        return finish("FBREPOST-WAIT", why)
    r = repost_pick(rows, blind, done, today_r)
    if not r:
        return finish("FBREPOST-DONE", "no hidden Reel left worth re-posting")
    sid, old = S(r.get("slot_id")), S(r.get("fb_url"))
    tag, asset, err = release_asset(S(r.get("video_url")))
    if err:
        return finish("FBREPOST-FAIL", "%s: release %s %s" % (sid, tag, err), "yes")
    if DRY_RUN:
        return finish("FBREPOST-OK", "dry run - would re-post %s (%s TikTok views) over %s" % (sid, r.get("tiktok_views"), old))
    try:
        c, t = meta_fb.reel(download_asset(asset["id"]), texts(r)["fb_description"])
    except Exception as e:  # noqa: BLE001
        c, t = 0, str(e)[:200]
    if not (200 <= c < 300) or up_failed(t):
        return finish("FBREPOST-FAIL", "%s: HTTP %d %s" % (sid, c, S(t)[:200]), "yes")
    new = json.loads(t)["url"]
    m = re.search(r"(\d{6,})/?$", old)
    try:
        dc, db = meta_fb.delete(m.group(1)) if m else (0, "no id in the old link")
    except Exception as e:  # noqa: BLE001 - the new Reel is out; the hidden copy can go by hand
        dc, db = 0, str(e)[:160]
    write_slot(sid, {"fb_url": new, "fb_views": None, "fb_likes": None, "fb_avg_watch_sec": None}, "fb-repost")
    sb("DELETE", "fb_blind?slot_id=eq." + urllib.parse.quote(sid, safe=""))
    add_history([{"slot_id": sid, "status": "Published", "changed_by": "gh:fb-repost",
                  "note": json.dumps({"old": old, "new": new, "old_deleted": dc == 200, "tiktok_views": r.get("tiktok_views")},
                                     ensure_ascii=False)}])
    st["done"] = sorted(done | {sid})
    finish("FBREPOST-OK", "%s re-posted (%s), hidden copy %s" % (
        sid, new, "deleted" if dc == 200 else "kept: HTTP %s %s" % (dc, S(db)[:120])))


def only_slot(rows, sid):
    """2026-12-01: the named slot when it meets the publish contract (RULE statuses, required fields, not yet published),
    else None - an extra video goes out on its own run and never takes a scheduled video's place."""
    for r in rows:
        if (S(r.get("slot_id")) == sid and S(r.get("status")) in RULE["statuses"]
                and all(S(r.get(f)) for f in RULE["required"]) and not any(S(r.get(f)) for f in RULE["mustBeEmpty"])):
            return r
    return None


def fail_reason(code, text):
    """Short, safe reason for a failed leg, kept in the run note: HTTP code + the reply's message, long tokens masked."""
    msg = S(text)
    try:
        j = json.loads(msg)
        if isinstance(j, dict):
            msg = S(j.get("message") or j.get("error") or j.get("detail") or msg)
    except Exception:  # noqa: BLE001
        pass
    msg = re.sub(r"[A-Za-z0-9_\-]{32,}", "…", re.sub(r"\s+", " ", msg)).strip()
    return ("HTTP %d %s" % (code, msg))[:200]


def main():
    if MODE == "fbrepost":   # round 90 #1
        return run_fb_repost()
    switch = S(CFG.get("publish_switch")).upper()
    rows = get_slots()
    r, info = catchup_pick(rows) if MODE == "catchup" else pick(rows)   # round 57 #3
    if ONLY_SLOT:
        r = only_slot(rows, ONLY_SLOT)
        info = dict(info, next5=[ONLY_SLOT], only_slot=ONLY_SLOT if r else ONLY_SLOT + " (not publishable)")
    lines = ["# الناشر على GitHub — %s" % ("تجربة بلا نشر" if DRY_RUN else "نشر فعلي"), "",
             "- مفتاح النشر (config.json publish_switch): %s" % (switch or "غير موجود"),
             "- الطبقة: %s — الطابور %d (جديد %d، متراكم %d، موعد لاحق %d، محجوز متدنٍ %d)" % (
                 info["layer"], info["queue_depth"], info["fresh_depth"], info["legacy_depth"],
                 info["not_yet_due"], len(info["held_degraded"])),
             "- أول خمسة: " + "، ".join(info["next5"]), ""]
    pend = []
    resolve_pending(rows, pend)
    fb_comments(rows, pend)   # round 55 #2
    zernio_links(rows, pend)   # round 58
    if pend:
        lines += ["| السلوت | الحالة | النتيجة |", "|---|---|---|"] + pend + [""]
    # rule travels in the run note so the n8n sync can keep writing the publish-rule contract the guards read
    outcome = {"pick": r and r["slot_id"], "switch": switch or "missing", **info, "rule": RULE}
    if MODE:
        outcome["mode"] = MODE   # round 57 #3
    gap = minutes_since_last_publish(rows)
    if r and switch != "ON" and not DRY_RUN:
        lines.append("المفتاح ليس ON — لا نشر (يفشل مغلقاً مثل n8n).")
    elif r and not DRY_RUN and not FORCE and MODE != "catchup" and evening_skip(rows):   # round 54 #2 · round 57 #3: catch-up runs are outside the test hours
        lines.append(evening_skip(rows))
        outcome["skipped"] = "evening-test"
    elif r and not DRY_RUN and not FORCE and EVENT == "schedule" and minutes_late() > LATE_LIMIT_MIN:
        lines.append("تشغيل احتياطي من جدولة GitHub متأخر %d دقيقة عن موعد النشر — يتنحّى حتى لا يُنشر فيديو خارج الجدول." % minutes_late())
        outcome["skipped"] = "late-backup %d" % minutes_late()
    elif r and not DRY_RUN and not FORCE and gap is not None and gap < MIN_GAP_MIN:
        lines.append("آخر نشر قبل %d دقيقة (أقل من %d) — هذا التشغيل يتنحّى حتى لا يتكرر النشر في نفس الموعد." % (gap, MIN_GAP_MIN))
        outcome["skipped"] = "min-gap %d" % gap
    elif r:
        T = texts(r)
        sid = r["slot_id"]
        lines += ["## السلوت: %s (%s، تشغيلة %d، محاولات %s)" % (sid, S(r.get("pillar")), run_of(r),
                                                                   r.get("publish_attempts") or 0),
                  "- العنوان: " + T["title"]]
        tag, asset, err = release_asset(S(r.get("video_url")))
        if err == "bad-tag":
            lines.append("- الوسم %s لا يطابق إصداراً ← Blocked" % tag)
            write_slot(sid, {"status": "Blocked", "owner": "unclaimed", "updated_by": "gh:publish:bad-tag"}, "bad-tag")
            outcome.update(yt="BAD-TAG")
        elif err:
            outcome.update(fail_attempt(r, T, "release", "%s (%s)" % (err, tag), lines))
        else:
            lines.append("- الإصدار %s: mp4 بحجم %.1f MB" % (tag, asset["size"] / 1e6))
            mk = markers(sid)
            send_fb = not mk["fb"] and not S(r.get("fb_url"))
            send_tt = not mk["tt"] and not S(r.get("tiktok_url"))
            if send_tt and MODE != "catchup" and tt_light_skip(rows):   # weekly 2026-11-29 #1: TikTok volume test
                send_tt = False
                outcome["tt_light"] = "skip"
                lines.append("- تيك توك: يوم التجربة الخفيفة — أول %d مقاطع بس تروح تيك توك اليوم" % TT_LIGHT_PER_DAY)
            ig_turn = ig_turn_now(r.get("pillar"))   # round 42 #7 · round 70 #2
            send_ig = MODE != "catchup" and not mk["ig"] and ig_turn and (meta_fb.ig_switch_on() or ig_on()) and ig_sent_today() < ig_per_day()   # round 30 #1 · round 34 #2: one Reel a day · round 56 #3
            lines.append("- يوتيوب: الآن | فيسبوك: %s | تيك توك: %s" % (
                "بعد 45 دقيقة" if send_fb else "أُرسل سابقاً", "بعد 90 دقيقة" if send_tt else "أُرسل سابقاً"))
            if DRY_RUN:
                log("PLAN_YT=" + json.dumps(yt_fields(r, T, "gh-yt-DRY"), ensure_ascii=False))
                if send_fb: log("PLAN_FB=" + json.dumps(fb_fields(T, sid), ensure_ascii=False))
                if send_tt: log("PLAN_TT=" + json.dumps(tt_fields(T, sid), ensure_ascii=False))
                outcome.update(yt="DRY", fb="DRY" if send_fb else "SKIP", tt="DRY" if send_tt else "SKIP")
                if not send_fb and meta_fb.switch_on():   # round 56 #1
                    r2 = fb_next(rows, sid)
                    log("PLAN_FB_NEXT=%s" % (r2["slot_id"] if r2 else "-"))
                    outcome["fb_next"] = (r2["slot_id"] if r2 else "-") + " DRY"
            else:
                try:
                    video = download_asset(asset["id"])
                except Exception as e:  # noqa: BLE001
                    video = None
                    outcome.update(fail_attempt(r, T, "download", str(e), lines))
                if video:
                    billing_hold = False   # round 48 #1
                    yt_rid = rid("yt", sid)
                    code, txt = up_post(yt_fields(r, T, yt_rid), video)
                    log("  youtube POST HTTP %d %s" % (code, txt[:300]))
                    vid = yt_id(txt) if code < 300 else ""
                    if up_billing(code, txt):
                        # round 48 #1: refused for an unpaid Upload-Post subscription. No attempt is counted (nothing goes to
                        # Blocked); Facebook still goes straight to the Page when the Meta app works; TikTok / Instagram wait;
                        # the next run tries YouTube again, so publishing resumes by itself once the owner has paid.
                        billing_hold = True
                        lines.append("- ⏸️ Upload-Post رافض الطلب بسبب الدفع (HTTP %d) — ما انحسبت محاولة، والفيديو ينتظر السداد" % code)
                        outcome.update(yt="UP-BILLING-HOLD", detail=txt[:200])
                        m_pay = re.search(r"https://invoice\.stripe\.com/[^\s\"'\\<>]+", txt or "")
                        if m_pay:   # round 58 #2: Upload-Post's own pay link, for the billing guard to hand to the owner
                            outcome["pay_url"] = m_pay.group(0).rstrip(".,)")
                    elif code >= 300 or up_failed(txt):
                        outcome.update(fail_attempt(r, T, "youtube", "HTTP %d %s" % (code, txt[:200]), lines))
                    else:
                        yt_rid = S((json.loads(txt) if txt.strip().startswith("{") else {}).get("request_id")) or yt_rid
                        waited = 0
                        while not vid and waited < POLL_SECONDS:
                            time.sleep(15); waited += 15
                            c2, t2 = up_status(yt_rid)
                            if c2 == 200 and yt_status_failed(t2):
                                break
                            vid = yt_id(t2) if c2 == 200 else ""
                        if vid:
                            write_slot(sid, published_fields(vid), "published")
                            lines.append("- ✅ يوتيوب: https://youtu.be/%s" % vid)
                            outcome.update(yt="YT-OK", video_id=vid)
                            email("✅ نُشر — " + sid, published_note(T, vid, yt_rid, send_fb, send_tt, send_ig))   # round 65 #2
                        elif (yt_status_failed(t2) if waited else up_failed(txt)):
                            outcome.update(fail_attempt(r, T, "youtube", "Upload-Post reported failure", lines))
                        else:
                            write_slot(sid, {"published_url": "pending-upload-post:" + yt_rid,
                                             "updated_by": "gh:publish:up-pending"}, "pending")
                            lines.append("- ⏳ يوتيوب ما زال يعالج بعد %d ثانية — محجوز بـ pending ويُحلّ في التشغيل الجاي" % waited)
                            outcome.update(yt="YT-PENDING", request_id=yt_rid)
                    for which, go, fields in (("fb", send_fb, fb_fields(T, sid)), ("tt", send_tt, tt_fields(T, sid)),
                                              ("ig", send_ig, ig_fields(T, sid))):
                        if not go:
                            outcome[which] = "SKIP"; continue
                        if billing_hold and not ((which == "fb" and meta_fb.switch_on())
                                                 or (which == "ig" and meta_fb.ig_switch_on())):   # round 56 #3: + Instagram
                            outcome[which] = "HOLD"; continue   # round 48 #1: waits for the Upload-Post payment
                        if which == "fb" and meta_fb.switch_on():
                            # round 43: Facebook goes straight to the Page (Reel scheduled +45 min, as before). On any
                            # failure the same video falls back to Upload-Post, so no video misses Facebook.
                            c3, t3 = meta_fb.reel(video, T["fb_description"], minutes=fb_minutes())   # report 2026-11-27
                            if not (200 <= c3 < 300) or up_failed(t3):
                                log("  fb direct failed (HTTP %d %s) - falling back to Upload-Post" % (c3, t3[:200]))
                                meta_state(False, "HTTP %d %s" % (c3, t3[:200]))
                                c3, t3 = up_post(fields, video)
                            else:
                                write_slot(sid, {"fb_url": json.loads(t3)["url"]}, "fb-direct")
                                meta_state(True)
                        elif which == "ig" and meta_fb.ig_switch_on():
                            # round 56 #3: Instagram straight to tokyo50398 with his Meta app, published at once (the API has
                            # no scheduling), then the first comment. On any failure the same video falls back to Upload-Post.
                            c3, t3 = meta_fb.ig_reel(video, T["tt_description"][:2200], trial=ig_trial_arm(sid) == "trial")   # round 117 #1
                            if not (200 <= c3 < 300) or up_failed(t3):
                                log("  ig direct failed (HTTP %d %s) - falling back to Upload-Post" % (c3, t3[:200]))
                                c3, t3 = up_post(fields, video)
                            else:
                                ig_done(sid, t3, T, S(r.get("status")))
                        else:
                            c3, t3 = up_post(fields, video)
                        ok = 200 <= c3 < 300 and not up_failed(t3)
                        log("  %s POST HTTP %d %s" % (which, c3, t3[:300]))
                        outcome[which] = ("%s-QUEUED" if ok else "%s-FAIL") % which.upper()
                        if not ok:   # 2026-12-18: the run note kept only TT-FAIL, so E2's TikTok failure had no cause
                            outcome[which + "_err"] = fail_reason(c3, t3)
                        lines.append("- %s: %s" % ({"fb": "فيسبوك", "tt": "تيك توك", "ig": "إنستقرام"}[which],
                                                  "جُدول ✅" if ok else "فشل HTTP %d — %s" % (c3, fail_reason(c3, t3)[:120])))
                        if ok:
                            mark(sid, S(r.get("status")), which, {"http": c3, "reply": t3[:300]})
                    if not send_fb and meta_fb.switch_on():   # round 56 #1
                        fb_advance(rows, sid, lines, outcome, anytime=billing_hold)   # round 58 #1
    else:
        lines.append("لا يوجد سلوت جاهز للنشر.")
    try:
        if not DRY_RUN and outcome.get("pick") and outcome.get("yt"):
            # one note per run, so the n8n sync can keep the t2-*-send / publish-fail keys the guards read
            _avoid_sync_window()
            add_history([{"slot_id": outcome["pick"], "changed_by": "gh:publish",
                          "status": "Published" if outcome.get("yt") == "YT-OK" else S(r.get("status")),
                          "note": json.dumps(outcome, ensure_ascii=False)}])
    except Exception as e:  # noqa: BLE001
        log("  run note not written: %s" % str(e)[:200])
    report = "\n".join(lines)
    print(report)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(report + "\n")
    print("OUTCOME_JSON=" + json.dumps(outcome, ensure_ascii=False))

if __name__ == "__main__":
    main()
