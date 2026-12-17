# -*- coding: utf-8 -*-
"""Tokyo 503 — competitor hook radar (round 75 #1, 2026-10-18).

Weekly, Saturday 08:30 Riyadh (Supabase clock -> agent-youtube.yml job=rivals), before the Saturday seed cycle.
The channel's own YouTube sign-in finds the most-viewed Arabic Shorts of the last 30 days for each pillar (search.list
order=viewCount, regionCode=SA, relevanceLanguage=ar, <= 90 s, Arabic title, our own channel left out, at most two per
channel). Gemini watches the first 4 seconds of each one (the public YouTube link, clipped) and returns the spoken hook,
the on-screen text and the hook type. The result is ops_state t2-rivals: per pillar the videos with their views, and
the hook types by median views. seeds.py gives the converter the top hooks of the pillar as style examples (style
only - never the topic or the wording); weekly.py prints one line on Monday.
Idea from github.com/thec0urier/reelscan (MIT), rebuilt on the fleet's own YouTube sign-in and Gemini - no scraping.
Quota: 8 x search.list (100 units) + 8 x videos.list + 1 x channels.list, about 810 of the 10,000 daily units, once a week.
A YouTube failure ends red; a Gemini failure keeps the video with its title only (RIVALS-NOVISION when none was seen).
"""
import datetime as dt, json, os, re, statistics, urllib.parse
from common import S, log, DRY_RUN, _gpost, _count_gemini, GEMINI_MODEL
from state import put_state
from youtube import http, jload, YT

# one plain word per search: OR lists with several words (second run 2026-10-18) brought back 0 anime and 1 gaming short
PILLAR_Q = {
    "Anime": ["انمي", "أنمي", "مانجا"],
    "Gaming": ["قيمنق", "قيمر", "بلايستيشن"],
    "Gardening": ["زراعة منزلية", "زراعة|نباتات منزلية"],
}
# 2026-10-18 first run: #انمي and #قيمنق tags ride on K-pop reactions, songs and sketches - Gemini also says what the
# video is about, and only videos really on the pillar's topic are kept (3 candidates looked at per kept video).
TOPIC = {"Anime": "anime", "Gaming": "gaming", "Gardening": "gardening"}
PER_PILLAR = 8
PER_CHANNEL = 2
MAX_SEC = 90
DAYS = 30
CLIP_END = "4s"
AR = re.compile(r"[\u0600-\u06FF]")
TYPE_AR = {"question": "سؤال", "challenge": "تحدي", "story": "قصة", "shock": "صدمة", "list": "قائمة",
           "tutorial": "شرح", "news": "خبر", "reaction": "ردة فعل", "other": "غيره"}
MODELS = [m for m in (os.environ.get("RIVALS_MODEL"), GEMINI_MODEL[0], "gemini-3.5-flash", "gemini-2.5-flash") if m]
VISION_PROMPT = (
    "These are the first 4 seconds of an Arabic YouTube Short. Return JSON only, no prose:\n"
    '{"spoken": "the exact Arabic words spoken in these seconds, or empty",\n'
    ' "onscreen": "the text written on screen in these seconds, or empty",\n'
    ' "type": "one of: question, challenge, story, shock, list, tutorial, news, reaction, other",\n'
    ' "topic": "what the whole video is mainly about: anime, gaming, gardening, or other",\n'
    ' "why": "one short Arabic sentence: what makes a viewer keep watching, or why not"}')


def iso_secs(d):
    """'PT1M5S' -> 65; None when the duration cannot be read. Pure."""
    m = re.match(r"^P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$", S(d))
    if not m or not any(m.groups()):
        return 0 if S(d) == "P0D" else None
    days, h, mi, s = (int(x or 0) for x in m.groups())
    return days * 86400 + h * 3600 + mi * 60 + s


def fmt(n):
    n = int(n or 0)
    return "%.1fM" % (n / 1e6) if n >= 1e6 else ("%dK" % round(n / 1e3) if n >= 1e3 else str(n))


def pick(videos, own_channel, per_pillar=PER_PILLAR, per_channel=PER_CHANNEL):
    """Most-viewed Arabic Shorts first, our own channel out, at most per_channel each. Pure."""
    rows, seen = [], {}
    for v in sorted(videos, key=lambda v: -int(v.get("views") or 0)):
        sec = v.get("sec")
        if v.get("channel_id") == own_channel or sec is None or sec > MAX_SEC or sec < 5:
            continue
        if not AR.search(S(v.get("title"))):
            continue
        if seen.get(v["channel_id"], 0) >= per_channel:
            continue
        seen[v["channel_id"]] = seen.get(v["channel_id"], 0) + 1
        rows.append(v)
        if len(rows) >= per_pillar:
            break
    return rows


def parse_vision(text):
    """The model's JSON reply -> {spoken, onscreen, type, why}; {} when unreadable. Pure."""
    t = S(text)
    m = re.search(r"\{.*\}", t, re.S)
    try:
        d = json.loads(m.group(0) if m else t)
    except (ValueError, TypeError):
        return {}
    if not isinstance(d, dict):
        return {}
    typ = S(d.get("type")).lower().strip()
    return {"spoken": S(d.get("spoken"))[:200], "onscreen": S(d.get("onscreen"))[:200],
            "type": typ if typ in TYPE_AR else "other", "why": S(d.get("why"))[:160],
            "topic": S(d.get("topic")).lower().strip()}


def hook_text(v):
    return (S(v.get("spoken")) or S(v.get("onscreen")) or S(v.get("title")))[:140]


def by_type(rows):
    """{Arabic type label: {n, median_views}} over the videos Gemini saw. Pure."""
    groups = {}
    for v in rows:
        if v.get("type"):
            groups.setdefault(TYPE_AR[v["type"]], []).append(int(v.get("views") or 0))
    return {k: {"n": len(xs), "median_views": int(statistics.median(xs))} for k, xs in groups.items()}


def examples(rows, n=5):
    """Top hooks of the pillar as 'hook — views' lines. Reaction hooks and hooks under four words are left out: they
    ride on a face or a voice ("يا جماعة", "الله"), not on words a faceless channel can borrow (run of 2026-10-18). Pure."""
    usable = [v for v in rows if v.get("type") and v.get("type") != "reaction" and len(hook_text(v).split()) >= 4]
    return ["%s — %s مشاهدة" % (hook_text(v), fmt(v.get("views"))) for v in usable[:n]]


def yt_get(auth, path, params):
    code, txt = http(YT + path + "?" + urllib.parse.urlencode(params), "GET", auth)
    if code != 200:
        raise SystemExit("YouTube %s -> HTTP %d: %s" % (path, code, S(txt)[:200]))
    return jload(txt, {}) or {}


def candidates(auth, q, after):
    ids = [S((i.get("id") or {}).get("videoId")) for i in (yt_get(auth, "search", {
        "part": "snippet", "type": "video", "videoDuration": "short", "order": "viewCount", "q": q,
        "publishedAfter": after, "regionCode": "SA", "relevanceLanguage": "ar", "maxResults": 50}).get("items") or [])]
    ids = [i for i in ids if i]
    if not ids:
        return []
    out = []
    for it in yt_get(auth, "videos", {"part": "snippet,statistics,contentDetails", "id": ",".join(ids[:50])}).get("items") or []:
        sn, st = it.get("snippet") or {}, it.get("statistics") or {}
        out.append({"id": S(it.get("id")), "channel_id": S(sn.get("channelId")), "channel": S(sn.get("channelTitle"))[:60],
                    "title": S(sn.get("title"))[:140], "published": S(sn.get("publishedAt"))[:10],
                    "views": int(st.get("viewCount") or 0), "likes": int(st.get("likeCount") or 0),
                    "sec": iso_secs((it.get("contentDetails") or {}).get("duration"))})
    return out


def vision(vid, key):
    """Gemini on the first seconds of a public YouTube video -> (fields, model or error)."""
    body = {"contents": [{"parts": [
        {"file_data": {"file_uri": "https://www.youtube.com/watch?v=" + vid},
         "video_metadata": {"start_offset": "0s", "end_offset": CLIP_END}},
        {"text": VISION_PROMPT}]}],
        "generationConfig": {"temperature": 0.2, "maxOutputTokens": 8192, "responseMimeType": "application/json"}}
    err = ""
    for model in MODELS:
        url = "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent?key=%s" % (model, key)
        try:
            code, txt = _gpost(url, body, 120)
        except OSError as e:
            err = "%s timeout (%s)" % (model, e)
            continue
        if code != 200:
            err = "%s HTTP %d %s" % (model, code, re.sub(r"\s+", " ", S(txt))[:140])
            continue
        resp = jload(txt, {}) or {}
        _count_gemini(resp.get("usageMetadata") or {})
        try:
            parts = resp["candidates"][0]["content"]["parts"]
        except (KeyError, IndexError, TypeError):
            err = "%s: empty answer" % model
            continue
        d = parse_vision("".join(p.get("text", "") for p in parts if not p.get("thought")))
        if d:
            if model != MODELS[0]:
                MODELS.remove(model)
                MODELS.insert(0, model)   # the model that can watch YouTube links goes first for the rest of the run
            return d, model
        err = "%s: unreadable JSON" % model
    return {}, err


def run(auth):
    key = os.environ.get("GEMINI_API_KEY", "")
    after = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    own = S(((yt_get(auth, "channels", {"part": "id", "mine": "true"}).get("items") or [{}])[0]).get("id"))
    out, seen_n, errors, used = {}, 0, [], ""
    for pillar, q in PILLAR_Q.items():
        merged = {}
        for one in q:   # several searches per pillar, the same video counted once
            for v in candidates(auth, one, after):
                merged.setdefault(v["id"], v)
        cands = pick(list(merged.values()), own, per_pillar=PER_PILLAR * 3)
        rows, off = [], 0
        log("%s: %d candidate shorts (q=%s)" % (pillar, len(cands), " / ".join(q)))
        for v in cands:
            if len(rows) >= PER_PILLAR:
                break
            d, how = vision(v["id"], key) if key else ({}, "GEMINI_API_KEY missing")
            if not d:
                errors.append("%s: %s" % (v["id"], how))   # unseen = topic unknown, so it is not kept
                continue
            v.update(d)
            seen_n += 1
            used = how
            if v.get("topic") != TOPIC[pillar]:
                off += 1
                log("  - %s off-topic (%s): %s" % (v["id"], v.get("topic") or "?", S(v.get("title"))[:70]))
                continue
            rows.append(v)
            log("  + %s %s views · %s · %s" % (v["id"], fmt(v["views"]), TYPE_AR.get(v.get("type"), "?"), hook_text(v)[:90]))
        out[pillar] = {"videos": rows, "by_type": by_type(rows), "off_topic": off}
    total = sum(len(p["videos"]) for p in out.values())
    verdict = "RIVALS-OK" if total >= 6 else ("RIVALS-THIN" if total else "RIVALS-EMPTY")
    payload = {"week": dt.date.today().isoformat(), "window_days": DAYS, "videos": total, "seen": seen_n, "model": used,
               "errors": errors[:8], "pillars": out, "examples": {p: examples(v["videos"]) for p, v in out.items()},
               "rule": "أكثر الشورتس العربية مشاهدة آخر 30 يوم لكل محور (يوتيوب) + Gemini يصنّف أول 4 ثواني؛ "
                       "محوّل البذور ياخذ أعلى 5 خطّافات كأمثلة أسلوب بس",
               "runner": "github-actions youtube.py job=rivals (round 75 #1)"}
    put_state("t2-rivals", verdict, payload, "yes" if verdict == "RIVALS-EMPTY" else "no", "gh:rivals")
    log("rivals: %s · %d on-topic videos kept · %d seen by Gemini (%s)%s" % (verdict, total, seen_n, used or "-", " · dry" if DRY_RUN else ""))
    if verdict == "RIVALS-EMPTY":
        raise SystemExit("no Arabic Shorts found for any pillar")
