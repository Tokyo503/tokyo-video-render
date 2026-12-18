# -*- coding: utf-8 -*-
"""Tokyo 503 — the last two YouTube jobs, moved off n8n (round 23 #8), on the channel's own Google sign-in.

JOB=retention  (port of n8n 0BIyCBrFeR3RUt4H, Saturday): YouTube Analytics per-video averageViewPercentage /
               averageViewDuration since 2026-01-01 -> Supabase slots.yt_avg_view_pct / yt_avg_view_sec (matched on
               youtube_video_id), then ops_state t2-ytretention = YTRET-OK. The sync treats both columns as GitHub-owned,
               so it copies them into n8n and never pushes n8n's values over them. No match at all ends red, writing nothing.
JOB=titles     (port of n8n 3HfgECquaVfZ9LPu, Monday): titles on the uploads playlist that still carry an old year
               (2024/2025) are cleaned and updated, keeping description, tags, category and languages. Uses the uploads
               playlist (1 quota unit a page), never search (100). Any failed update ends red.
Auth: refresh token in Supabase Vault (yt_refresh_token, written by yt_auth.py) read through the management API with
SUPABASE_ACCESS_TOKEN, exchanged with YT_CLIENT_ID / YT_CLIENT_SECRET (pasted the other way round is tolerated).
DRY_RUN=1 reads and prints, never writes.
"""
import datetime as dt, json, os, re, sys, urllib.error, urllib.parse, urllib.request
from common import SUPABASE_URL, S, log, DRY_RUN, site_base, SITE_DEFAULT
from state import put_state

JOB = (os.environ.get("JOB") or "retention").strip()
SB_KEY = os.environ.get("SUPABASE_SERVICE_KEY", "").strip()
SB_PAT = os.environ.get("SUPABASE_ACCESS_TOKEN", "").strip()
CID = os.environ.get("YT_CLIENT_ID", "").strip()
CSEC = os.environ.get("YT_CLIENT_SECRET", "").strip()
REF = "ghornzlhvqnzbijagvwy"
RIYADH = dt.timezone(dt.timedelta(hours=3))
YT = "https://www.googleapis.com/youtube/v3/"


def http(url, method="GET", headers=None, data=None):
    if isinstance(data, (dict, list)):
        data = json.dumps(data).encode("utf-8")
        headers = dict(headers or {}, **{"Content-Type": "application/json"})
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception as e:
        return 0, str(e)


def jload(txt, default=None):
    try:
        return json.loads(txt)
    except (ValueError, TypeError):
        return default


def access_token():
    global CID, CSEC
    if CID.startswith("GOCSPX") and CSEC.endswith(".apps.googleusercontent.com"):
        CID, CSEC = CSEC, CID
    if not (CID and CSEC):
        sys.exit("YT_CLIENT_ID / YT_CLIENT_SECRET missing")
    # round 34 #3: the refresh token comes through the service key (RPC public.yt_refresh_token, service_role only). The
    # Supabase personal access token this read it with (management API) answered 401 on 2026-10-06 - now only a fallback.
    code, txt = http(SUPABASE_URL + "/rest/v1/rpc/yt_refresh_token", "POST", sb_headers(), {})
    rt = S(jload(txt, "")) if code == 200 else ""
    if not rt and SB_PAT:
        code, txt = http("https://api.supabase.com/v1/projects/%s/database/query" % REF, "POST",
                         {"Authorization": "Bearer " + SB_PAT},
                         {"query": "select decrypted_secret from vault.decrypted_secrets where name = 'yt_refresh_token' limit 1"})
        rows = jload(txt, [])
        rt = S(rows[0].get("decrypted_secret")) if code in (200, 201) and isinstance(rows, list) and rows else ""
    if not rt:
        sys.exit("refresh token not readable from Supabase Vault (HTTP %d) — run yt-auth.yml again" % code)
    print("::add-mask::" + rt)
    code, txt = http("https://oauth2.googleapis.com/token", "POST", {"Content-Type": "application/x-www-form-urlencoded"},
                     urllib.parse.urlencode({"client_id": CID, "client_secret": CSEC, "refresh_token": rt,
                                             "grant_type": "refresh_token"}).encode())
    at = S((jload(txt, {}) or {}).get("access_token"))
    if code != 200 or not at:
        sys.exit("Google refused the refresh token (HTTP %d %s) — run yt-auth.yml again" % (code, S(txt)[:160]))
    print("::add-mask::" + at)
    return {"Authorization": "Bearer " + at}


def sb_headers():
    return {"apikey": SB_KEY, "Authorization": "Bearer " + SB_KEY}


def retention(auth):
    today = dt.datetime.now(RIYADH).strftime("%Y-%m-%d")
    q = urllib.parse.urlencode({"ids": "channel==MINE", "startDate": "2026-01-01", "endDate": today,
                                "metrics": "views,averageViewDuration,averageViewPercentage", "dimensions": "video",
                                "sort": "-views", "maxResults": "200"})
    code, txt = http("https://youtubeanalytics.googleapis.com/v2/reports?" + q, "GET", auth)
    rows = (jload(txt, {}) or {}).get("rows") or []
    if code != 200:
        sys.exit("YouTube Analytics HTTP %d: %s" % (code, S(txt)[:200]))
    by_vid = {S(r[0]): (round(float(r[3]) * 100) / 100.0, float(r[2])) for r in rows if len(r) >= 4}
    code, txt = http(SUPABASE_URL + "/rest/v1/slots?select=slot_id,youtube_video_id,yt_avg_view_pct,yt_avg_view_sec"
                     "&youtube_video_id=not.is.null&limit=5000", "GET", sb_headers())
    slots = jload(txt, []) if code == 200 else None
    if slots is None:
        sys.exit("Supabase slots read HTTP %d: %s" % (code, S(txt)[:200]))
    matched, changed = [], []
    for s in slots:
        v = by_vid.get(S(s.get("youtube_video_id")))
        if not v or not S(s.get("slot_id")):
            continue
        matched.append(s["slot_id"])
        old_p, old_s = s.get("yt_avg_view_pct"), s.get("yt_avg_view_sec")
        if old_p is None or old_s is None or abs(float(old_p) - v[0]) > 0.005 or abs(float(old_s) - v[1]) > 0.5:
            changed.append((s["slot_id"], v[0], v[1], old_p, old_s))
    log("analytics reported %d videos · matched %d slots · changed %d" % (len(rows), len(matched), len(changed)))
    for c in changed[:8]:
        log("  %s: %s%% / %ss  (was %s / %s)" % c)
    if not matched:
        sys.exit("no YouTube video matched a slot — nothing written (t2-ytretention left to go stale)")
    failed = []
    if not DRY_RUN:
        for sid, pct, sec in [(c[0], c[1], c[2]) for c in changed]:
            code, txt = http(SUPABASE_URL + "/rest/v1/slots?slot_id=eq." + urllib.parse.quote(sid), "PATCH",
                             dict(sb_headers(), Prefer="return=minimal"), {"yt_avg_view_pct": pct, "yt_avg_view_sec": sec})
            if code >= 300 or code == 0:
                failed.append("%s HTTP %d" % (sid, code))
    put_state("t2-ytretention", "YTRET-OK" if not failed else "YTRET-FAIL", {
        "reported": len(rows), "matched": len(matched), "updated": len(changed) - len(failed), "failed": failed,
        "note": "احتفاظ يوتيوب لكل فيديو في yt_avg_view_pct/yt_avg_view_sec — من GitHub agent-youtube.yml (الدور 23)"},
        needs_action="yes" if failed else "no", writer="gh:youtube")
    if failed:
        sys.exit("%d Supabase updates failed" % len(failed))


def clean_title(t):
    f = re.sub(r"\s*(قبل|في|بـ?)\s*نهاية\s*20(24|25)", "", t)
    f = re.sub(r"\s*(لعام|لسنة|عام|سنة)\s*20(24|25)", "", f)
    f = re.sub(r"\s*\(?20(24|25)\)?", "", f)
    return re.sub(r"\s{2,}", " ", f).strip()


def titles(auth):
    code, txt = http(YT + "channels?part=contentDetails&mine=true", "GET", auth)
    items = (jload(txt, {}) or {}).get("items") or []
    if code != 200 or not items:
        sys.exit("channels.list HTTP %d: %s" % (code, S(txt)[:200]))
    uploads = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]
    videos, token = [], ""
    for _ in range(1):   # newest 50 uploads, as the n8n version did; older uploads are the retired English batch
        code, txt = http(YT + "playlistItems?part=snippet&maxResults=50&playlistId=" + uploads + ("&pageToken=" + token if token else ""), "GET", auth)
        j = jload(txt, {}) or {}
        if code != 200:
            sys.exit("playlistItems HTTP %d: %s" % (code, S(txt)[:200]))
        videos += j.get("items") or []
        token = S(j.get("nextPageToken"))
        if not token:
            break
    picks = []
    for it in videos:
        sn = it.get("snippet") or {}
        vid, t = S((sn.get("resourceId") or {}).get("videoId")), S(sn.get("title"))
        if not vid or not re.search(r"20(24|25)", t):
            continue
        new = clean_title(t)
        if len(new) < 10 or new == t:
            continue
        if not any(1536 <= ord(ch) <= 1791 for ch in t):   # Arabic titles only: the regex was written for them and mangles English ones
            continue
        picks.append((vid, t, new[:100]))
    log("uploads read %d · stale titles %d" % (len(videos), len(picks)))
    failed = []
    for vid, old, new in picks:
        log("  %s: %s  ->  %s" % (vid, old, new))
        if DRY_RUN:
            continue
        code, txt = http(YT + "videos?part=snippet&id=" + vid, "GET", auth)
        v = ((jload(txt, {}) or {}).get("items") or [None])[0]
        if code != 200 or not v:
            failed.append("%s read HTTP %d" % (vid, code))
            continue
        sn = v.get("snippet") or {}
        body = {"id": vid, "snippet": {"title": new, "description": sn.get("description") or "", "tags": sn.get("tags") or [],
                                       "categoryId": sn.get("categoryId") or "20"}}
        for k in ("defaultLanguage", "defaultAudioLanguage"):
            if sn.get(k):
                body["snippet"][k] = sn[k]
        code, txt = http(YT + "videos?part=snippet", "PUT", auth, body)
        if code != 200:
            failed.append("%s update HTTP %d %s" % (vid, code, S(txt)[:120]))
    if failed:
        log("FAILED: " + " | ".join(failed))
        sys.exit("%d title updates failed" % len(failed))


def authcheck():
    # round 24 #4: the Google sign-in still works and the two pages Google requires for the published app still answer.
    problems = []
    try:
        auth = access_token()
        code, txt = http(YT + 'channels?part=id&mine=true', 'GET', auth)
        if code != 200 or not (jload(txt, {}) or {}).get('items'):
            problems.append('channels.list HTTP %d' % code)
    except SystemExit as e:
        problems.append(S(e.code)[:200])
    for url in (site_base() + '/', site_base() + '/privacy.html'):   # 2026-12-18: SITE_BASE
        # Cloudflare Pages answers 403 to urllib's default User-Agent (the Groq trap again) and 308 .html -> pretty URL
        code, _ = http(url, headers={'User-Agent': 'tokyo-fleet/1.0'})
        if code != 200:
            problems.append('%s HTTP %d' % (url, code))
    verdict = 'YTAUTH-FAIL' if problems else 'YTAUTH-OK'
    log('authcheck: ' + verdict + (' — ' + ' | '.join(problems) if problems else ''))
    put_state('t2-ytauth', verdict, {'problems': problems,
              'note': 'ربط يوتيوب الخاص بالقناة (خزنة Supabase) وصفحتا الموقع اللتان يشترطهما Google — agent-youtube.yml يومياً 07:20'},
              needs_action='yes' if problems else 'no', writer='gh:youtube')
    if problems:
        sys.exit(1)


def retitle(auth):
    # round 24 #7: set exact titles for given videos (RETITLE = JSON {videoId: new title}); description, tags,
    # category and languages are read back and kept. Only ids the channel owns can be updated by YouTube anyway.
    try:
        m = json.loads(os.environ.get('RETITLE') or '{}')
    except ValueError:
        sys.exit('RETITLE is not valid JSON')
    if not isinstance(m, dict) or not m:
        sys.exit('RETITLE is empty')
    failed, done = [], []
    for vid, new in m.items():
        vid, new = S(vid).strip(), S(new).strip()
        if not re.match('^[A-Za-z0-9_-]{11}$', vid) or not (5 <= len(new) <= 100):
            failed.append('%s bad id or title length %d' % (vid, len(new)))
            continue
        code, txt = http(YT + 'videos?part=snippet&id=' + vid, 'GET', auth)
        v = ((jload(txt, {}) or {}).get('items') or [None])[0]
        if code != 200 or not v:
            failed.append('%s read HTTP %d' % (vid, code))
            continue
        sn = v.get('snippet') or {}
        log('  %s: %s  ->  %s' % (vid, S(sn.get('title')), new))
        if DRY_RUN:
            continue
        body = {'id': vid, 'snippet': {'title': new, 'description': sn.get('description') or '', 'tags': sn.get('tags') or [],
                                       'categoryId': sn.get('categoryId') or '20'}}
        for k in ('defaultLanguage', 'defaultAudioLanguage'):
            if sn.get(k):
                body['snippet'][k] = sn[k]
        code, txt = http(YT + 'videos?part=snippet', 'PUT', auth, body)
        if code != 200:
            failed.append('%s update HTTP %d %s' % (vid, code, S(txt)[:120]))
        else:
            done.append(vid)
    log('retitle: %d updated, %d failed%s' % (len(done), len(failed), (' — ' + ' | '.join(failed)) if failed else ''))
    if failed:
        sys.exit(1)


# round 31 #6: old cases the weekly check reported and that nothing can change - the July Gaming video was deleted from
# YouTube before the GitHub fleet existed, and the legacy ar- batch is left out everywhere else too (learning,
# analysis). They are skipped; any other published video that stops being public still raises the issue.
VIS_IGNORE = {"2026-07-17-0600-TT-4"}


def visibility(auth):
    # round 28 #4 (weekly, Sunday 10:50 Riyadh): every published video is still public on YouTube. videos.list costs
    # one quota unit per 50 ids; an id YouTube no longer returns was deleted. Read-only on YouTube and on the slots.
    code, txt = http(SUPABASE_URL + "/rest/v1/slots?select=slot_id,pillar,youtube_video_id"
                     "&status=eq.Published&youtube_video_id=not.is.null&limit=5000", "GET", sb_headers())
    slots = jload(txt, []) if code == 200 else None
    if slots is None:
        sys.exit("Supabase slots read HTTP %d: %s" % (code, S(txt)[:200]))
    ids = sorted({S(s.get("youtube_video_id")) for s in slots if S(s.get("youtube_video_id"))})
    seen = {}
    for i in range(0, len(ids), 50):
        code, txt = http(YT + "videos?part=status&maxResults=50&id=" + ",".join(ids[i:i + 50]), "GET", auth)
        if code != 200:
            sys.exit("videos.list HTTP %d: %s" % (code, S(txt)[:200]))
        for it in (jload(txt, {}) or {}).get("items") or []:
            st = it.get("status") or {}
            seen[S(it.get("id"))] = (S(st.get("privacyStatus")), S(st.get("uploadStatus")),
                                     S(st.get("rejectionReason")) or S(st.get("failureReason")))
    problems = []
    ignored = []
    retired = []   # round 49: originals the publisher deleted on purpose after their -RR copy went out
    for s in sorted(slots, key=lambda r: S(r.get("slot_id"))):
        if S(s.get("slot_id")).startswith("ar-") or S(s.get("slot_id")) in VIS_IGNORE:   # round 31 #6
            ignored.append(S(s.get("slot_id"))); continue
        vid = S(s.get("youtube_video_id"))
        if not vid:   # round 49: gh:publish:retired-after-rr deletes the original from YouTube and blanks its id - by design, not a problem
            retired.append(S(s.get("slot_id"))); continue
        v = seen.get(vid)
        if v is None:
            issue = "deleted"
        elif v[0] != "public" or v[1] not in ("processed", "uploaded"):
            issue = "%s/%s%s" % (v[0] or "?", v[1] or "?", (" " + v[2]) if v[2] else "")
        else:
            continue
        problems.append({"slot": S(s.get("slot_id")), "pillar": S(s.get("pillar")), "video": vid, "issue": issue})
    verdict = "YT-VISIBLE-OK" if not problems else "YT-VISIBILITY-ISSUE"
    log("visibility: %s — %d videos checked, %d not public" % (verdict, len(ids), len(problems)))
    for p in problems[:20]:
        log("  %s %s %s" % (p["slot"], p["video"], p["issue"]))
    put_state("t2-ytvisibility", verdict, {
        "checked": len(ids), "not_public": len(problems), "problems": problems[:40], "ignored": ignored, "retired_after_rr": retired,
        "note": "أسبوعياً الأحد 10:50: كل فيديو منشور لازم يكون عاماً على يوتيوب. deleted = يوتيوب ما عاد يرجعه. قراءة فقط — ما يغيّر شي (الدور 28)"},
        needs_action="yes" if problems else "no", writer="gh:youtube")


def reachaudit(auth):
    # round 34 #3: why YouTube reaches almost no one (7-17 views a Short in the last two weeks, while TikTok gets ~140).
    # Read-only: the last 15 published videos straight from YouTube (status, kids flags, duration, real view count next to
    # the Upload-Post figure we store), the channel's own settings, and where the last 28 days of views came from
    # (traffic sources - the Shorts feed vs search vs outside). Writes t2-ytaudit; changes nothing on YouTube.
    code, txt = http(SUPABASE_URL + "/rest/v1/slots?select=slot_id,pillar,youtube_video_id,views,published_at"
                     "&status=eq.Published&youtube_video_id=not.is.null&order=published_at.desc.nullslast&limit=15", "GET", sb_headers())
    slots = jload(txt, []) if code == 200 else None
    if slots is None:
        sys.exit("Supabase slots read HTTP %d: %s" % (code, S(txt)[:200]))
    ids = [S(s.get("youtube_video_id")) for s in slots if S(s.get("youtube_video_id"))]
    items = {}
    if ids:
        code, txt = http(YT + "videos?part=status,snippet,statistics,contentDetails&id=" + ",".join(ids), "GET", auth)
        if code != 200:
            sys.exit("videos.list HTTP %d: %s" % (code, S(txt)[:200]))
        items = dict((S(it.get("id")), it) for it in ((jload(txt, {}) or {}).get("items") or []))
    videos, flags = [], {}

    def flag(k):
        flags[k] = flags.get(k, 0) + 1
    for s in slots:
        vid = S(s.get("youtube_video_id"))
        it = items.get(vid)
        if not it:
            videos.append({"slot": S(s.get("slot_id")), "video": vid, "issue": "not returned by YouTube"})
            flag("not_returned")
            continue
        st, sn = it.get("status") or {}, it.get("snippet") or {}
        sx, cd = it.get("statistics") or {}, it.get("contentDetails") or {}
        m = re.match(r"^PT(?:(\d+)M)?(?:(\d+)S)?$", S(cd.get("duration")))
        secs = (int(m.group(1) or 0) * 60 + int(m.group(2) or 0)) if m else None
        v = {"slot": S(s.get("slot_id")), "pillar": S(s.get("pillar")), "video": vid, "published": S(sn.get("publishedAt"))[:16],
             "yt_views": int(sx.get("viewCount") or 0), "our_views": s.get("views"), "likes": int(sx.get("likeCount") or 0),
             "privacy": S(st.get("privacyStatus")), "upload": S(st.get("uploadStatus")), "kids": st.get("madeForKids"),
             "kids_self": st.get("selfDeclaredMadeForKids"), "synthetic": st.get("containsSyntheticMedia"),
             "seconds": secs, "category": S(sn.get("categoryId")), "audio_lang": S(sn.get("defaultAudioLanguage")),
             "lang": S(sn.get("defaultLanguage")), "tags": len(sn.get("tags") or []), "title": S(sn.get("title"))[:80],
             "region_restriction": cd.get("regionRestriction") or {}}
        if v["privacy"] != "public":
            flag("not_public")
        if v["kids"]:
            flag("made_for_kids")
        if v["upload"] not in ("processed", "uploaded"):
            flag("upload_" + (v["upload"] or "unknown"))
        if v["region_restriction"]:
            flag("region_restricted")
        if secs is not None and secs > 180:
            flag("longer_than_a_short")
        videos.append(v)
    code, txt = http(YT + "channels?part=status,brandingSettings,statistics&mine=true", "GET", auth)
    ch = ((((jload(txt, {}) or {}).get("items")) or [{}])[0]) if code == 200 else {"http": code}
    cst, cbs, cstat = ch.get("status") or {}, (ch.get("brandingSettings") or {}).get("channel") or {}, ch.get("statistics") or {}
    channel = {"kids": cst.get("madeForKids"), "kids_self": cst.get("selfDeclaredMadeForKids"), "linked": cst.get("isLinked"),
               "privacy": S(cst.get("privacyStatus")), "country": S(cbs.get("country")), "lang": S(cbs.get("defaultLanguage")),
               "subscribers": cstat.get("subscriberCount"), "videos": cstat.get("videoCount"), "views": cstat.get("viewCount")}
    if channel["kids"]:
        flag("channel_made_for_kids")
    end = dt.datetime.now(RIYADH).date()
    start = end - dt.timedelta(days=28)

    def report(dim):
        q = urllib.parse.urlencode({"ids": "channel==MINE", "startDate": start.isoformat(), "endDate": end.isoformat(),
                                    "metrics": "views", "dimensions": dim, "sort": dim if dim == "day" else "-views"})
        code, txt = http("https://youtubeanalytics.googleapis.com/v2/reports?" + q, "GET", auth)
        if code != 200:
            return {"http": code, "error": S(txt)[:160]}
        return [[S(r[0]), int(r[1])] for r in ((jload(txt, {}) or {}).get("rows") or []) if len(r) >= 2]
    sources = report("insightTrafficSourceType")
    daily = report("day")
    views = sorted(v["yt_views"] for v in videos if "yt_views" in v)
    median = views[len(views) // 2] if views else None
    verdict = "YT-AUDIT-ISSUE" if flags else "YT-AUDIT-CLEAN"
    log("reachaudit: %s · flags %s · median YouTube views of the last %d = %s" % (verdict, flags, len(views), median))
    log("  traffic sources 28 d: %s" % json.dumps(sources, ensure_ascii=False))
    log("  channel: %s" % json.dumps(channel, ensure_ascii=False))
    for v in videos:
        log("  %s" % json.dumps(v, ensure_ascii=False))
    put_state("t2-ytaudit", verdict, {
        "flags": flags, "median_views_last": median, "channel": channel, "traffic_sources_28d": sources,
        "daily_views_28d": daily, "videos": videos,
        "note": "فحص وصول يوتيوب (الدور 34 #3): إعدادات آخر 15 فيديو من يوتيوب نفسه + إعدادات القناة + مصادر المشاهدات آخر 28 يوم. قراءة فقط — ما يغيّر شي"},
        needs_action="yes" if flags else "no", writer="gh:youtube")


ZERNIO_SINCE = "2026-10-14T23:00:00Z"   # the first YouTube post through Zernio (round 58, 2026-10-15 02:31 Riyadh)


def is_short(vid):
    """Round 60 #2: YouTube serves /shorts/<id> for a Short and redirects to /watch for anything else.
    True / False, or None when the page could not be read."""
    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None
    req = urllib.request.Request("https://www.youtube.com/shorts/" + vid,
                                 headers={"User-Agent": "Mozilla/5.0 (Linux; Android 14) Mobile", "Accept-Language": "en"})
    try:
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=30) as r:
            return r.status == 200
    except urllib.error.HTTPError as e:
        return False if 300 <= e.code < 400 else None
    except Exception:  # noqa: BLE001
        return None


def content_type(auth, vid, published):
    """Round 68 #1: how YouTube Analytics files a video's views - SHORTS, VIDEO_ON_DEMAND, ... (the type holding most of its
    views since publishing; dimension creatorContentType), or None while Analytics has no rows for it yet."""
    q = urllib.parse.urlencode({"ids": "channel==MINE", "startDate": published.date().isoformat(),
                                "endDate": dt.datetime.now(dt.timezone.utc).date().isoformat(), "metrics": "views",
                                "dimensions": "creatorContentType", "filters": "video==" + vid})
    code, txt = http("https://youtubeanalytics.googleapis.com/v2/reports?" + q, "GET", auth)
    if code != 200:
        log("  content type %s: HTTP %d %s" % (vid, code, S(txt)[:160]))
        return None
    rows = [r for r in ((jload(txt, {}) or {}).get("rows") or []) if isinstance(r, list) and len(r) >= 2]
    if not rows:
        return None
    return S(max(rows, key=lambda r: int(r[1] or 0))[0]).upper()


def two_day_views(auth, vid, published):
    """Views on the publish day and the day after (YouTube Analytics), or None when not readable."""
    d0 = published.date()
    q = urllib.parse.urlencode({"ids": "channel==MINE", "startDate": d0.isoformat(),
                                "endDate": (d0 + dt.timedelta(days=1)).isoformat(), "metrics": "views",
                                "dimensions": "day", "filters": "video==" + vid})
    code, txt = http("https://youtubeanalytics.googleapis.com/v2/reports?" + q, "GET", auth)
    if code != 200:
        return None
    return sum(int(r[1]) for r in ((jload(txt, {}) or {}).get("rows") or []) if len(r) >= 2)


def _med(xs):
    xs = sorted(xs)
    if not xs:
        return None
    m = len(xs) // 2
    return xs[m] if len(xs) % 2 else (xs[m - 1] + xs[m]) / 2.0


def zernio_verdict(z_views, base_views, issues):
    """Round 60 #2 - pure. Medians of the first two days' views, Zernio uploads against the last Upload-Post ones."""
    if issues:
        return "ZERNIO-YT-ISSUE", "yes"
    if len(z_views) < 5 or len(base_views) < 5:
        return "ZERNIO-YT-WAIT", "no"
    zm, bm = _med(z_views), _med(base_views)
    if bm >= 4 and zm < 0.5 * bm:
        return "ZERNIO-YT-LOWER", "yes"
    return "ZERNIO-YT-OK", "no"


def zerniocheck(auth):
    """Round 60 #2 (daily 12:20 Riyadh): since 2026-10-15 YouTube goes up through Zernio instead of Upload-Post. Every
    Zernio upload is checked on YouTube itself (public, processed, not made-for-kids, under 3 min, served as a Short),
    and once five have two full days of data their first-two-day views are compared with the last 12 Upload-Post
    uploads. Read-only: changes nothing on YouTube."""
    code, txt = http(SUPABASE_URL + "/rest/v1/slots?select=slot_id,pillar,youtube_video_id,published_at"
                     "&youtube_video_id=not.is.null&published_at=gte.2026-09-29T00:00:00Z&order=published_at.asc&limit=500",
                     "GET", sb_headers())
    slots = jload(txt, []) if code == 200 else None
    if slots is None:
        sys.exit("Supabase slots read HTTP %d: %s" % (code, S(txt)[:200]))
    now = dt.datetime.now(dt.timezone.utc)
    since = dt.datetime.fromisoformat(ZERNIO_SINCE.replace("Z", "+00:00"))

    def when(s):
        try:
            t = dt.datetime.fromisoformat(S(s.get("published_at")).replace("Z", "+00:00"))
            return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)
        except ValueError:
            return None
    rows = [(s, when(s)) for s in slots if when(s)]
    z = [(s, t) for s, t in rows if t >= since]
    base = [(s, t) for s, t in rows if t < since - dt.timedelta(hours=60)][-12:]   # 13-14 Oct: Upload-Post unpaid
    info = {}
    ids = [S(s["youtube_video_id"]) for s, _t in z]
    for i in range(0, len(ids), 50):
        c, t = http(YT + "videos?part=status,contentDetails&id=" + ",".join(ids[i:i + 50]), "GET", auth)
        if c != 200:
            sys.exit("videos.list HTTP %d: %s" % (c, S(t)[:200]))
        for it in (jload(t, {}) or {}).get("items") or []:
            info[S(it.get("id"))] = it
    # round 68 #1: whether YouTube counts a video as a Short comes from YouTube Analytics (creatorContentType); the
    # /shorts/ page check redirected every video when asked from GitHub's servers, so it never ran
    calib = [content_type(auth, S(s["youtube_video_id"]), t) for s, t in base[-2:]]   # two Upload-Post uploads, for comparison
    shorts_ok = any(x == "SHORTS" for x in calib)
    issues, videos, zv = [], [], []
    for s, t in z:
        vid = S(s["youtube_video_id"])
        it = info.get(vid) or {}
        st, cd = it.get("status") or {}, it.get("contentDetails") or {}
        m = re.match(r"^PT(?:(\d+)M)?(?:(\d+)S)?$", S(cd.get("duration")))
        secs = (int(m.group(1) or 0) * 60 + int(m.group(2) or 0)) if m else None
        ctype = content_type(auth, vid, t) if (now - t).total_seconds() > 1.5 * 86400 else None   # Analytics lags 1-2 days
        short = (ctype == "SHORTS") if ctype else None
        two = two_day_views(auth, vid, t) if (now - t).total_seconds() > 3.5 * 86400 else None
        v = {"slot": S(s.get("slot_id")), "video": vid, "privacy": S(st.get("privacyStatus")), "upload": S(st.get("uploadStatus")),
             "kids": st.get("madeForKids"), "seconds": secs, "short": short, "content_type": ctype, "views_2d": two}
        bad = []
        if not it:
            bad.append("YouTube ما يرجعه")
        else:
            if v["privacy"] != "public":
                bad.append("مو عام (%s)" % v["privacy"])
            if v["upload"] not in ("processed", "uploaded"):
                bad.append("حالة الرفع %s" % v["upload"])
            if v["kids"]:
                bad.append("معلّم للأطفال")
            if secs is not None and secs > 180:
                bad.append("أطول من 3 دقايق")
        if short is False:
            bad.append("ما ينعرض كشورت")
        if bad:
            issues.append({"slot": v["slot"], "video": vid, "issues": bad})
        if two is not None:
            zv.append(two)
        videos.append(v)
    bv = [x for x in (two_day_views(auth, S(s["youtube_video_id"]), t) for s, t in base) if x is not None]
    verdict, act = zernio_verdict(zv, bv, issues)
    payload = {"zernio": {"videos": len(z), "with_2d": len(zv), "median_2d": _med(zv)},
               "upload_post": {"videos": len(base), "with_2d": len(bv), "median_2d": _med(bv)},
               "shorts_check": "youtube-analytics creatorContentType · Upload-Post baseline %s%s" % (
                   calib, "" if shorts_ok else " (baseline not SHORTS either)"), "issues": issues, "videos": videos[-20:],
               "rule": "مشاهدات أول يومين لفيديوهات Zernio مقابل آخر 12 فيديو من Upload-Post؛ إنذار إذا وسيط Zernio أقل من النص بعد 5 فيديوهات، أو أي فيديو مو عام أو ما ينعرض كشورت",
               "runner": "github-actions youtube.py zerniocheck (round 60 #2)"}
    if verdict == "ZERNIO-YT-ISSUE":
        payload["fix"] = "فيديو نزل من Zernio فيه مشكلة على يوتيوب: " + " · ".join(
            "%s (%s)" % (i["slot"], "، ".join(i["issues"])) for i in issues[:3]) + ". قل لـClaude «يوتيوب» يشخّصه."
    elif verdict == "ZERNIO-YT-LOWER":
        payload["fix"] = ("فيديوهات يوتيوب من Zernio تجيب أقل من نص مشاهدات Upload-Post بأول يومين (%s مقابل %s). "
                          "قل لـClaude «يوتيوب» يقارن الإعدادات." % (_med(zv), _med(bv)))
    log("zerniocheck: %s · zernio %d videos (%d with 2 days, median %s) · upload-post median %s · shorts check %s · issues %d"
        % (verdict, len(z), len(zv), _med(zv), _med(bv), payload["shorts_check"], len(issues)))
    for v in videos[-10:]:
        log("  %s" % json.dumps(v, ensure_ascii=False))
    put_state("t2-zernio-yt", verdict, payload, needs_action=act, writer="gh:youtube")


def pillarsources(auth):
    # round 88 #3: Gardening Shorts got a YouTube median of 72 views in the two weeks to 2026-10-23, Anime 16 and Gaming 13,
    # while on TikTok Gardening was the weakest. Read-only: where each pillar's YouTube views of the last 30 days came from
    # (Shorts feed, search, browse, outside...), YouTube Analytics filtered by that pillar's own videos. Writes t2-ytsources.
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    code, txt = http(SUPABASE_URL + "/rest/v1/slots?select=pillar,youtube_video_id&status=eq.Published&youtube_video_id=not.is.null"
                     "&published_at=gte." + urllib.parse.quote(since, safe="") + "&limit=500", "GET", sb_headers())
    rows = jload(txt, []) if code == 200 else None
    if rows is None:
        sys.exit("Supabase slots read HTTP %d: %s" % (code, S(txt)[:200]))
    end = dt.datetime.now(RIYADH).date()
    start = end - dt.timedelta(days=30)
    out = {}
    for p in ("Anime", "Gaming", "Gardening"):
        vids = [S(r.get("youtube_video_id")) for r in rows if S(r.get("pillar")) == p and S(r.get("youtube_video_id"))]
        if not vids:
            continue
        totals, err = {}, None
        for i in range(0, len(vids), 200):
            q = urllib.parse.urlencode({"ids": "channel==MINE", "startDate": start.isoformat(), "endDate": end.isoformat(),
                                        "metrics": "views", "dimensions": "insightTrafficSourceType",
                                        "filters": "video==" + ",".join(vids[i:i + 200])})
            code, txt = http("https://youtubeanalytics.googleapis.com/v2/reports?" + q, "GET", auth)
            if code != 200:
                err = {"http": code, "error": S(txt)[:160]}
                break
            for row in ((jload(txt, {}) or {}).get("rows") or []):
                if len(row) >= 2:
                    totals[S(row[0])] = totals.get(S(row[0]), 0) + int(row[1])
        n = sum(totals.values())
        out[p] = err or {"videos": len(vids), "views": n,
                         "sources": sorted(([k, v, round(100.0 * v / n, 1) if n else 0.0] for k, v in totals.items()), key=lambda x: -x[1])}
    search = dict((p, next((s[2] for s in (out[p].get("sources") or []) if s[0] == "YT_SEARCH"), 0.0)) for p in out)
    log("pillarsources: %s" % json.dumps(out, ensure_ascii=False))
    put_state("t2-ytsources", "YTSOURCES-READ-OK", {"window_days": 30, "by_pillar": out, "search_share_pct": search,
              "note": "مصادر مشاهدات يوتيوب لكل ركيزة آخر 30 يوم (الدور 88 #3) — قراءة فقط. YT_SEARCH = البحث، SHORTS = صفحة الشورتس"},
              needs_action="no", writer="gh:youtube")


def searchterms(auth):
    # round 89 #3 (2026-10-24): 73% of the Anime YouTube views of the 30 days to 2026-10-23 came from search (Gaming and
    # Gardening ~28%). Read-only: the search terms that brought viewers to each pillar's videos of the last 30 days
    # (YouTube Analytics insightTrafficSourceDetail under YT_SEARCH, one call per video, top 25 each), summed per pillar
    # -> ops_state yt-searchterms, which writer.search_guide shows the Anime writer. Sunday 09:40 Riyadh on the clock.
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    code, txt = http(SUPABASE_URL + "/rest/v1/slots?select=slot_id,pillar,youtube_video_id&status=eq.Published"
                     "&youtube_video_id=not.is.null&published_at=gte." + urllib.parse.quote(since, safe="") + "&limit=500",
                     "GET", sb_headers())
    rows = jload(txt, []) if code == 200 else None
    if rows is None:
        sys.exit("Supabase slots read HTTP %d: %s" % (code, S(txt)[:200]))
    end = dt.datetime.now(RIYADH).date()
    start = end - dt.timedelta(days=30)
    by, vids_n, errors, calls = {}, {}, [], 0
    for r in rows:
        p, vid, sid = S(r.get("pillar")), S(r.get("youtube_video_id")).strip(), S(r.get("slot_id"))
        if p not in ("Anime", "Gaming", "Gardening") or not vid:
            continue
        vids_n[p] = vids_n.get(p, 0) + 1
        q = urllib.parse.urlencode({"ids": "channel==MINE", "startDate": start.isoformat(), "endDate": end.isoformat(),
                                    "metrics": "views", "dimensions": "insightTrafficSourceDetail",
                                    "filters": "video==%s;insightTrafficSourceType==YT_SEARCH" % vid,
                                    "sort": "-views", "maxResults": "25"})
        calls += 1
        code, txt = http("https://youtubeanalytics.googleapis.com/v2/reports?" + q, "GET", auth)
        if code != 200:
            errors.append({"slot": sid, "http": code, "error": S(txt)[:160]})
            if len(errors) >= 3 and not by:
                break
            continue
        for row in ((jload(txt, {}) or {}).get("rows") or []):
            if len(row) >= 2 and S(row[0]).strip():
                t = re.sub(r"\s+", " ", S(row[0]).strip().lower())
                d = by.setdefault(p, {}).setdefault(t, {"term": t, "views": 0, "videos": []})
                d["views"] += int(row[1] or 0)
                if sid not in d["videos"]:
                    d["videos"].append(sid)
    out = {}
    for p, v in by.items():
        out[p] = sorted(v.values(), key=lambda x: (-x["views"], x["term"]))[:40]
        for t in out[p]:
            t["videos"] = t["videos"][:5]
    verdict = "YTSEARCH-FAIL" if errors and not by else "YTSEARCH-READ-OK"
    log("searchterms: %d calls, %s" % (calls, json.dumps(dict((p, [(t["term"], t["views"]) for t in out[p][:10]]) for p in out),
                                                          ensure_ascii=False)))
    if errors:
        log("searchterms errors: %s" % json.dumps(errors[:3], ensure_ascii=False))
    put_state("yt-searchterms", verdict, {"window_days": 30, "videos": vids_n, "calls": calls, "by_pillar": out,
              "errors": errors[:5], "note": "كلمات البحث اللي جابت مشاهدين لفيديوهات كل ركيزة في يوتيوب آخر 30 يوم "
              "(الدور 89 #3) — كاتب الأنمي يكتب اسم الأنمي في العنوان بنفس صيغة البحث"},
              needs_action="no", writer="gh:youtube")
    if verdict == "YTSEARCH-FAIL":
        sys.exit("searchterms: every YouTube Analytics call failed: %s" % errors[:1])


def thumbtest(auth):
    # round 118 #1 (2026-11-06, approved by the owner): since 2026-11-03 thumbnails.set takes custom thumbnails for Shorts.
    # One test on ONE published Gaming Short (THUMB_SLOT, default the EA SPORTS FC Short; Cyberpunk 2077's capsule is refused
    # by cover.py for Steam's sexual-content descriptors): the official Steam cover the
    # render already uses (cover.steam_capsule) becomes its thumbnail. YouTube's answer goes to ops_state t2-thumbtest
    # (403 = the channel may not use custom thumbnails yet). Nothing else is changed.
    import cover
    sid = S(os.environ.get("THUMB_SLOT")) or "2026-09-26-0700-TT-S4080220"
    code, txt = http(SUPABASE_URL + "/rest/v1/slots?select=slot_id,youtube_video_id&slot_id=eq." + urllib.parse.quote(sid),
                     "GET", sb_headers())
    rows = (jload(txt, []) or []) if code == 200 else []
    vid = S((rows[0] if rows else {}).get("youtube_video_id"))
    m = re.search(r"-S(\d{2,9})$", sid)
    out = {"slot": sid, "video": vid}
    url, note = cover.steam_capsule(m.group(1)) if vid and m else ("", "no YouTube id or Steam app id for this slot")
    out.update({"cover": url, "cover_note": note})
    img, ctype = b"", "image/jpeg"
    for u in ([url.replace("library_600x900.jpg", "library_600x900_2x.jpg"), url] if url else []):
        try:
            req = urllib.request.Request(u, headers={"User-Agent": "tokyo503-cover/1 (github.com/Tokyo503)"})
            with urllib.request.urlopen(req, timeout=60) as r:
                img, ctype = r.read(), S(r.headers.get("Content-Type")).split(";")[0] or "image/jpeg"
            out.update({"cover": u, "bytes": len(img), "content_type": ctype})
            break
        except Exception as e:  # noqa: BLE001 - try the 1x capsule next
            out["download_error"] = str(e)[:160]
    if not img:
        put_state("t2-thumbtest", "THUMBTEST-SKIPPED", out, needs_action="no", writer="gh:youtube")
        return log("thumbtest: skipped %s" % json.dumps(out, ensure_ascii=False))
    if DRY_RUN:
        return log("thumbtest (dry): would set %s" % json.dumps(out, ensure_ascii=False))
    code, txt = http("https://www.googleapis.com/upload/youtube/v3/thumbnails/set?uploadType=media&videoId=" + vid, "POST",
                     dict(auth, **{"Content-Type": ctype}), img)
    out.update({"http": code, "reply": S(txt)[:500]})
    verdict = "THUMBTEST-OK" if code == 200 else ("THUMBTEST-NOT-ALLOWED" if code == 403 else "THUMBTEST-FAIL")
    put_state("t2-thumbtest", verdict, out, needs_action="no", writer="gh:youtube")
    log("thumbtest: %s %s" % (verdict, json.dumps(out, ensure_ascii=False)[:600]))


# 2026-12-01 (the owner, "all permissions"): the Oasis Falcon link in the channel description, so the channel page sends people
# to the game. JOB=channellink, manual, dry unless dry_run=0. Only the description changes: the whole brandingSettings.channel
# block is sent back as read, so keywords/country/etc. stay. The old description is kept in ops_state t2-channellink
# (payload.before) for an exact rollback. A description that already has the link is left alone.
GAME_URL = site_base() + "/oasis-falcon/"   # 2026-12-18: SITE_BASE
GAME_DESC_LINE = "🦅 العب «صقر الواحة» مجاناً، لعبة من صنع القناة: " + GAME_URL


def with_game_link(desc):
    """The channel description with the game line appended once; None when it already has the link."""
    desc = S(desc)
    if GAME_URL.rstrip("/") in desc or (SITE_DEFAULT + "/oasis-falcon") in desc:   # a link from before the move counts too
        return None
    return (desc.rstrip() + "\n\n" if desc.strip() else "") + GAME_DESC_LINE


def channellink(auth):
    code, txt = http(YT + "channels?part=brandingSettings&mine=true", "GET", auth)
    items = (jload(txt, {}) or {}).get("items") or [] if code == 200 else []
    if not items:
        sys.exit("channels.list HTTP %d: %s" % (code, S(txt)[:200]))
    ch = items[0]
    bs = ch.get("brandingSettings") or {}
    channel = dict(bs.get("channel") or {})
    before = S(channel.get("description"))
    after = with_game_link(before)
    if after is None:
        log("channellink: the description already has the game link - nothing to do")
        return
    log("channellink: description %d -> %d chars; new last line: %s" % (len(before), len(after), GAME_DESC_LINE))
    if DRY_RUN:
        log("channellink: dry run - nothing written")
        return
    channel["description"] = after
    code, txt = http(YT + "channels?part=brandingSettings", "PUT", auth, {"id": ch.get("id"), "brandingSettings": {"channel": channel}})
    if code != 200:
        sys.exit("channels.update HTTP %d: %s" % (code, S(txt)[:300]))
    put_state("t2-channellink", "CHANNELLINK-SET", {"before": before, "after": after, "channel": S(ch.get("id")),
              "note": "رابط صقر الواحة في وصف القناة (2026-12-01). الرجوع: الوصف القديم في before"}, needs_action="no", writer="gh:youtube")
    log("channellink: done")


def english(auth):
    """agents/yt_english.py: English localization (+ captions once the sign-in allows them). Never fails the run."""
    import common, yt_english
    try:
        yt_english.run(auth, http, lambda p, t, m: common.llm(p, temperature=t, max_tokens=m, timeout=90), put_state)
    except Exception as e:  # noqa: BLE001
        log("yt_english failed: %s" % str(e)[:200])


def main():
    if JOB == 'authcheck':
        authcheck()
        # 2026-12-05 (the owner, item 5): English title/description on recent videos, inside this daily run (no extra runner)
        return english(access_token())
    if JOB == 'english':
        return english(access_token())
    if JOB == 'captionauth':   # 2026-12-05: one-time captions sign-in (code from the consent page, single use, ~10 min)
        import yt_english
        verdict = yt_english.store_caption_sign_in(http, os.environ.get('AUTH_CODE', ''))
        log('captionauth: ' + verdict)
        put_state('t2-ytcaptionauth', 'CAPAUTH-OK' if verdict.startswith('OK') else 'CAPAUTH-FAIL', {'result': verdict},
                  needs_action='no' if verdict.startswith('OK') else 'yes', writer='gh:youtube')
        if not verdict.startswith('OK'):
            sys.exit(1)
        return
    if JOB == 'retitle':
        return retitle(access_token())
    auth = access_token()
    log("youtube job=%s dry_run=%s" % (JOB, DRY_RUN))
    if JOB in ("retention", "all"):
        retention(auth)
    if JOB in ("titles", "all"):
        titles(auth)
    if JOB == "visibility":   # round 28 #4
        visibility(auth)
    if JOB == "reachaudit":   # round 34 #3
        reachaudit(auth)
    if JOB == "zerniocheck":   # round 60 #2
        zerniocheck(auth)
    if JOB == "rivals":   # round 75 #1: competitor hook radar (agents/rivals.py)
        import rivals
        rivals.run(auth)
    if JOB == "pillarsources":   # round 88 #3
        pillarsources(auth)
    if JOB == "searchterms":   # round 89 #3
        searchterms(auth)
    if JOB == "thumbtest":   # round 118 #1: one custom Shorts thumbnail from the official cover
        thumbtest(auth)
    if JOB == "channellink":   # 2026-12-01: Oasis Falcon link in the channel description
        channellink(auth)


if __name__ == "__main__":
    main()
