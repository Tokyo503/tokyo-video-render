# -*- coding: utf-8 -*-
"""2026-12-05 (approved by the owner, "كلها", item 5: English for the videos to reach a bigger audience on YouTube).

Every recently published video gets an English version of its title and description as a YouTube *localization*
(videos.update part=localizations), so viewers whose YouTube is in English see an English title and description, and
English search can find it. The Arabic title stays the default for everyone else. No re-upload, no new video.
Translation runs on the free text chain (common.llm: free Gemini, then Groq, then Cloudflare with FREE_TEXT=1).

English captions (a translated subtitle track) are built from the slot's narration in the same call and uploaded with
captions.insert ONLY when the channel's sign-in carries the youtube.force-ssl permission. The current sign-in (device
flow, "TVs and limited input") can only hold the youtube scope, so today captions are skipped and reported as
needs-sign-in; nothing is spent trying. Once a sign-in with force-ssl is stored, captions start on their own.

Runs inside the daily 07:20 Riyadh agent-youtube authcheck run (no extra runner), and manually with job=english.
Quota (10,000 units/day, uploads take 1,600 each): videos.list 1 unit per 50 ids, videos.update 50, captions.insert 400.
At most MAX_UPDATES localizations and MAX_CAPTIONS caption tracks per run; a video already holding an English
localization is skipped (read back from YouTube, so a repeat run does nothing).
Rollback: repository variable YT_ENGLISH=0. Window: YT_EN_DAYS (default 3; a larger number backfills older videos).
ops_state t2-yten reports each run.
Caption sign-in (2026-12-05): a separate Desktop OAuth client + refresh token with youtube.force-ssl in Supabase Vault
(RPC public.yt_caption_auth, service role only), so the upload sign-in is never touched.
"""
import datetime as dt, json, os, re, urllib.parse, uuid

from common import S, log, sb, DRY_RUN

YT = "https://www.googleapis.com/youtube/v3/"
CAP_UPLOAD = "https://www.googleapis.com/upload/youtube/v3/captions?part=snippet&uploadType=multipart"
FORCE_SSL = "https://www.googleapis.com/auth/youtube.force-ssl"
MAX_UPDATES = 12
MAX_CAPTIONS = 4
ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


def enabled(env=None):
    """On unless the repository variable YT_ENGLISH is 0."""
    return S((env if env is not None else os.environ).get("YT_ENGLISH")).strip() != "0"


def days(env=None):
    try:
        return max(1, min(120, int(S((env if env is not None else os.environ).get("YT_EN_DAYS")).strip() or 3)))
    except ValueError:
        return 3


def iso_seconds(d):
    """ISO 8601 duration (PT1M5S) -> seconds."""
    m = re.match(r"^P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?$", S(d))
    if not m:
        return 0.0
    dd, h, mi, s = m.groups()
    return int(dd or 0) * 86400 + int(h or 0) * 3600 + int(mi or 0) * 60 + float(s or 0)


def sentences(text):
    return [p.strip() for p in re.split(r"(?<=[.!؟?…])\s+", " ".join(S(text).split())) if p.strip()]


def prompt(title, description, lines):
    return ("Translate this Arabic YouTube Short (channel Tokyo 503: gaming, anime, gardening; Gulf Arabic audience) "
            "into natural, catchy English for English-speaking viewers.\n"
            "Rules:\n"
            "- title: max 95 characters, keep the hook, keep official English names of games/anime/plants, no emojis added.\n"
            "- description: translate line by line; keep every URL, @handle and line break exactly; translate hashtags "
            "into English hashtags (#gaming stays #gaming).\n"
            "- lines: one English subtitle line for EACH Arabic narration line, same count (%d), same order, short.\n"
            "Answer with JSON only: {\"title\": \"...\", \"description\": \"...\", \"lines\": [\"...\"]}\n\n"
            "TITLE:\n%s\n\nDESCRIPTION:\n%s\n\nNARRATION LINES:\n%s\n"
            % (len(lines), title, description, "\n".join("%d. %s" % (i + 1, l) for i, l in enumerate(lines)) or "(none)"))


def parse(txt, n_lines):
    """The model's JSON -> (title, description, lines) or None when unusable."""
    m = re.search(r"\{.*\}", S(txt), re.S)
    try:
        j = json.loads(m.group(0)) if m else None
    except ValueError:
        j = None
    if not isinstance(j, dict):
        return None
    title = " ".join(S(j.get("title")).split())[:100]
    desc = S(j.get("description")).strip()[:5000]
    lines = [" ".join(S(x).split()) for x in (j.get("lines") or []) if S(x).strip()]
    if len(title) < 5 or re.search(r"[؀-ۿ]", title):   # an untranslated title is worse than none
        return None
    if re.search(r"[؀-ۿ]", desc):
        desc = ""
    if n_lines and len(lines) != n_lines:
        lines = []
    return title, desc, lines


def stamp(t):
    t = max(0.0, t)
    ms = int(round(t * 1000))
    return "%02d:%02d:%02d,%03d" % (ms // 3600000, ms // 60000 % 60, ms // 1000 % 60, ms % 1000)


def srt(lines, duration, start=0.3, tail=0.4):
    """English SRT spread over the video by character weight (the render's own fallback timing in make_subs.py)."""
    lines = [l for l in lines if l]
    end_all = max(start + 1.0, duration - tail)
    if not lines or duration < 2:
        return ""
    weights = [max(len(l), 8) for l in lines]
    total, t, out = float(sum(weights)), start, []
    for i, (l, w) in enumerate(zip(lines, weights)):
        e = end_all if i == len(lines) - 1 else t + (end_all - start) * w / total
        out.append("%d\n%s --> %s\n%s\n" % (i + 1, stamp(t), stamp(e - 0.05), l))
        t = e
    return "\n".join(out)


def localized_body(video, en_title, en_desc):
    """videos.update body: the current snippet kept as it is (Arabic default) plus the English localization."""
    sn = video.get("snippet") or {}
    body = {"id": video["id"],
            "snippet": {"title": sn.get("title") or "", "description": sn.get("description") or "",
                        "tags": sn.get("tags") or [], "categoryId": sn.get("categoryId") or "20",
                        "defaultLanguage": sn.get("defaultLanguage") or "ar"},
            "localizations": dict(video.get("localizations") or {})}
    if sn.get("defaultAudioLanguage"):
        body["snippet"]["defaultAudioLanguage"] = sn["defaultAudioLanguage"]
    body["localizations"]["en"] = {"title": en_title, "description": en_desc or sn.get("description") or ""}
    return body


def caption_request(vid, text):
    """multipart/related body for captions.insert -> (content_type, bytes)."""
    b = "tokyo503-" + uuid.uuid4().hex
    meta = json.dumps({"snippet": {"videoId": vid, "language": "en", "name": "English", "isDraft": False}})
    data = ("--%s\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n%s\r\n--%s\r\nContent-Type: application/octet-stream"
            "\r\n\r\n%s\r\n--%s--\r\n" % (b, meta, b, text, b)).encode("utf-8")
    return "multipart/related; boundary=" + b, data


def has_force_ssl(http, auth):
    """True when the access token carries youtube.force-ssl (tokeninfo costs no quota)."""
    tok = S(auth.get("Authorization")).replace("Bearer ", "", 1)
    code, txt = http("https://oauth2.googleapis.com/tokeninfo?access_token=" + urllib.parse.quote(tok))
    try:
        return code == 200 and FORCE_SSL in S(json.loads(txt).get("scope")).split()
    except ValueError:
        return False


def caption_auth(http):
    """2026-12-05 (the owner chose captions): a second sign-in that holds youtube.force-ssl, kept apart from the upload
    sign-in. Its Desktop OAuth client and refresh token live in Supabase Vault, read through the service-role RPC
    public.yt_caption_auth(). None (captions skipped) when it is missing, refused, or lacks the scope."""
    try:
        j = sb("POST", "rpc/yt_caption_auth", {}) or {}
    except Exception as e:  # noqa: BLE001
        log("yt_english: caption sign-in unreadable (%s)" % str(e)[:120])
        return None
    cid, csec, rt = (S(j.get(k)).strip() for k in ("client_id", "client_secret", "refresh_token"))
    if not (cid and csec and rt):
        return None
    print("::add-mask::" + rt)
    code, txt = http("https://oauth2.googleapis.com/token", "POST", {"Content-Type": "application/x-www-form-urlencoded"},
                     urllib.parse.urlencode({"client_id": cid, "client_secret": csec, "refresh_token": rt,
                                             "grant_type": "refresh_token"}).encode())
    try:
        at = S(json.loads(txt).get("access_token")) if code == 200 else ""
    except ValueError:
        at = ""
    if not at:
        log("yt_english: caption sign-in refused (HTTP %d)" % code)
        return None
    print("::add-mask::" + at)
    auth = {"Authorization": "Bearer " + at}
    return auth if has_force_ssl(http, auth) else None


REDIRECT = "http://127.0.0.1:8765"
EXPECT_CHANNEL = "@tokyo_503"


def store_caption_sign_in(http, code):
    """job=captionauth: the one-time code from the consent page -> refresh token, checked (force-ssl scope and the
    channel @tokyo_503) and stored straight into Vault through public.yt_caption_store. The token is never printed.
    Returns a short verdict string."""
    try:
        j = sb("POST", "rpc/yt_caption_auth", {}) or {}
    except Exception as e:  # noqa: BLE001
        return "client unreadable (%s)" % str(e)[:80]
    cid, csec = S(j.get("client_id")).strip(), S(j.get("client_secret")).strip()
    if not (cid and csec and S(code).strip()):
        return "client or code missing"
    c, txt = http("https://oauth2.googleapis.com/token", "POST", {"Content-Type": "application/x-www-form-urlencoded"},
                  urllib.parse.urlencode({"code": S(code).strip(), "client_id": cid, "client_secret": csec,
                                          "redirect_uri": REDIRECT, "grant_type": "authorization_code"}).encode())
    try:
        tok = json.loads(txt) if c == 200 else {}
    except ValueError:
        tok = {}
    rt, at = S(tok.get("refresh_token")), S(tok.get("access_token"))
    if not (rt and at):
        return "Google refused the code (HTTP %d)" % c
    print("::add-mask::" + rt)
    print("::add-mask::" + at)
    auth = {"Authorization": "Bearer " + at}
    if not has_force_ssl(http, auth):
        return "token lacks youtube.force-ssl"
    c, txt = http(YT + "channels?part=snippet&mine=true", "GET", auth)
    try:
        handle = S(((json.loads(txt).get("items") or [{}])[0].get("snippet") or {}).get("customUrl")).lower()
    except (ValueError, AttributeError):
        handle = ""
    if handle != EXPECT_CHANNEL:
        return "wrong channel %r - nothing stored" % handle
    if DRY_RUN:
        return "OK (dry run, not stored)"
    return "OK stored" if sb("POST", "rpc/yt_caption_store", {"p_token": rt}) is True else "store failed"


def captioned_before():
    """Video ids that already got an English caption track, kept in t2-yten (captioned_all; older payloads: captioned)."""
    try:
        rows = sb("GET", "ops_state?select=payload&state_key=eq.t2-yten") or []
        p = json.loads(S((rows[0] if rows else {}).get("payload")) or "{}")
        return [S(x) for x in (p.get("captioned_all") or p.get("captioned") or [])]
    except Exception as e:  # noqa: BLE001
        log("yt_english: earlier captions unreadable (%s)" % str(e)[:120])
        return []


def slots(n_days, now=None):
    since = ((now or dt.datetime.now(dt.timezone.utc)) - dt.timedelta(days=n_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    rows = sb("GET", "slots?select=slot_id,pillar,title_seo,narration,youtube_video_id,published_at"
                     "&status=eq.Published&youtube_video_id=not.is.null&published_at=gte." + since
                     + "&order=published_at.desc&limit=200") or []
    return [r for r in rows if ID_RE.match(S(r.get("youtube_video_id")).strip())]


def run(auth, http, llm, put_state, env=None):
    """Localize (and caption, when allowed) recent videos. Never raises: a failure is reported, not fatal."""
    if not enabled(env):
        log("yt_english: YT_ENGLISH=0 - skipped")
        return {"skipped": True}
    n_days = days(env)
    try:
        rows = slots(n_days)
    except Exception as e:  # noqa: BLE001
        log("yt_english: slots unreadable (%s)" % str(e)[:160])
        return {"error": "slots"}
    by_id = {S(r["youtube_video_id"]).strip(): r for r in rows}
    videos = []
    ids = list(by_id)
    for i in range(0, len(ids), 50):
        code, txt = http(YT + "videos?part=snippet,localizations,contentDetails&id=" + ",".join(ids[i:i + 50]), "GET", auth)
        if code != 200:
            log("yt_english: videos.list HTTP %d %s" % (code, S(txt)[:160]))
            break
        videos += (json.loads(txt) or {}).get("items") or []
    todo = [v for v in videos if "en" not in (v.get("localizations") or {})]
    cap_auth = auth if has_force_ssl(http, auth) else caption_auth(http)
    caps = bool(cap_auth)
    had = captioned_before()
    # a video localized while captions were capped (MAX_CAPTIONS) or off gets its English track on a later run
    cap_todo = [v for v in videos if caps and v not in todo and v["id"] not in had] if caps else []
    log("yt_english: %d published in %d days, %d on YouTube, %d without English, %d still without captions; captions %s"
        % (len(rows), n_days, len(videos), len(todo), len(cap_todo), "allowed" if caps else "need a sign-in with force-ssl"))
    done, failed, captioned, samples = [], [], [], []
    for v in todo[:MAX_UPDATES] + cap_todo[:MAX_CAPTIONS]:
        vid, sn = v["id"], v.get("snippet") or {}
        caption_only = v in cap_todo
        if caption_only and len(captioned) >= MAX_CAPTIONS:
            break
        lines = sentences(by_id.get(vid, {}).get("narration"))[:40]
        try:
            txt, provider = llm(prompt(S(sn.get("title")), S(sn.get("description")), lines), 0.3, 4096)
        except Exception as e:  # noqa: BLE001
            failed.append("%s translate %s" % (vid, str(e)[:80]))
            continue
        got = parse(txt, len(lines))
        if not got:
            failed.append("%s bad translation" % vid)
            continue
        en_title, en_desc, en_lines = got
        log("  %s [%s] %s  ->  %s" % (vid, provider, S(sn.get("title"))[:60], en_title))
        if len(samples) < 3:
            samples.append({"id": vid, "ar": S(sn.get("title"))[:100], "en": en_title, "lines": en_lines[:3]})
        if DRY_RUN:
            (captioned if caption_only else done).append(vid)
            continue
        if not caption_only:
            code, out = http(YT + "videos?part=snippet,localizations", "PUT", auth, localized_body(v, en_title, en_desc))
            if code != 200:
                failed.append("%s update HTTP %d %s" % (vid, code, S(out)[:100]))
                if code == 403 and "quota" in S(out).lower():
                    break
                continue
            done.append(vid)
        body = srt(en_lines, iso_seconds((v.get("contentDetails") or {}).get("duration")))
        if caps and body and len(captioned) < MAX_CAPTIONS:
            ctype, data = caption_request(vid, body)
            code, out = http(CAP_UPLOAD, "POST", dict(cap_auth, **{"Content-Type": ctype}), data)
            if code in (200, 201):
                captioned.append(vid)
            else:
                failed.append("%s captions HTTP %d %s" % (vid, code, S(out)[:100]))
    verdict = ("YTEN-FAIL" if failed and not (done or captioned) else "YTEN-OK")
    payload = {"days": n_days, "published": len(rows), "without_en": len(todo), "localized": done, "captioned": captioned,
               "captioned_all": ([] if DRY_RUN else captioned) + [x for x in had if x not in captioned][:300],
               "failed": failed, "captions": "on" if caps else "needs-sign-in (youtube.force-ssl)", "samples": samples,
               "dry_run": bool(DRY_RUN),
               "note": "عنوان ووصف إنجليزي لكل فيديو يوتيوب (2026-12-05). الرجوع: متغير YT_ENGLISH=0"}
    try:
        if DRY_RUN:
            # a dry run writes nothing on YouTube but leaves its samples in t2-yten-dry (run logs are not readable
            # from Supabase, so this is how a translation is checked before going live)
            import state
            was, state.DRY_RUN = state.DRY_RUN, False
            try:
                state.put_state("t2-yten-dry", verdict, payload, needs_action="no", writer="gh:youtube")
            finally:
                state.DRY_RUN = was
        else:
            put_state("t2-yten", verdict, payload, needs_action="yes" if verdict == "YTEN-FAIL" else "no", writer="gh:youtube")
    except Exception as e:  # noqa: BLE001
        log("  t2-yten not written: %s" % e)
    log("yt_english: %s localized %d, captioned %d, failed %d" % (verdict, len(done), len(captioned), len(failed)))
    return payload
