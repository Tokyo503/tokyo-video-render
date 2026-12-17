# -*- coding: utf-8 -*-
"""Round 110 — YouTube straight from the channel's own Google sign-in (free YouTube Data API), instead of Zernio.

The switch is public.publish_config key 'yt_direct' = 'on'; anything else (or an unreadable switch) keeps the current
path. The publisher calls post() first for the YouTube leg; any failure (no sign-in, quota, HTTP error) returns a non-2xx
code and the publisher falls through to Zernio, then Upload-Post, exactly as before, so a direct-upload problem can never
burn a video. t2-ytdirect reports the last attempt.

Upload: videos.insert with uploadType=resumable (two requests: start the session, PUT the bytes). The answer is shaped
like the other legs' ({"video_id": ..., "url": "https://youtu.be/..."}) so publisher.yt_id() reads it unchanged.
Cost: videos.insert is 1600 quota units of the default 10000 a day (about 6 uploads); the channel publishes 4.
The first comment (the engage question) is posted with commentThreads.insert (50 units), else through Zernio's inbox
(round 113), and never fails the upload.
Tokens: youtube.access_token() (refresh token in Supabase Vault, masked in logs). Nothing secret is returned or logged.
"""
import json, time, urllib.error, urllib.request

from common import S, sb, log

UPLOAD = "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status"
API = "https://www.googleapis.com/youtube/v3/"
_SWITCH = []


def switch_on():
    """publish_config 'yt_direct' = 'on'. Read once per run; unsure = keep the current path."""
    if not _SWITCH:
        try:
            rows = sb("GET", "publish_config?select=value&key=eq.yt_direct") or []
            _SWITCH.append(S((rows[0] if rows else {}).get("value")).strip().lower() == "on")
        except Exception as e:  # noqa: BLE001
            log("  yt_direct switch unreadable (%s) - current path" % type(e).__name__)
            _SWITCH.append(False)
    return _SWITCH[0]


def _auth():
    """Bearer header from the channel's own sign-in; None (never an exit) when it cannot be had."""
    try:
        import youtube
        return youtube.access_token()
    except SystemExit as e:   # youtube.access_token() exits on a missing/refused token - here that only means "fall back"
        log("  yt_direct: no sign-in (%s) - falling back" % S(e)[:160])
    except Exception as e:  # noqa: BLE001
        log("  yt_direct: sign-in failed (%s) - falling back" % type(e).__name__)
    return None


def metadata(fields):
    """The Upload-Post field list the publisher already builds -> the videos.insert body (+ the first comment)."""
    one = {}
    tags = []
    for k, v in fields:
        if k == "tags[]":
            tags.append(S(v))
        else:
            one.setdefault(k, S(v))
    body = {"snippet": {"title": one.get("title", "")[:100], "description": one.get("description", "")[:5000],
                        "categoryId": one.get("categoryId") or "20", "defaultLanguage": one.get("defaultLanguage") or "ar",
                        "tags": tags[:30]},
            "status": {"privacyStatus": one.get("privacyStatus") or "public",
                       "selfDeclaredMadeForKids": one.get("selfDeclaredMadeForKids", "false") == "true",
                       "containsSyntheticMedia": one.get("containsSyntheticMedia", "true") == "true",
                       "embeddable": one.get("embeddable", "true") == "true"}}
    return body, one.get("first_comment", "")


def _req(url, method, headers, data=None, timeout=600):
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, dict(r.headers), r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers or {}), e.read().decode("utf-8", "replace")


def _reason(txt):
    try:
        err = (json.loads(txt) or {}).get("error") or {}
        return S((err.get("errors") or [{}])[0].get("reason") or err.get("status") or err.get("message"))[:80]
    except Exception:  # noqa: BLE001
        return S(txt)[:80]


def post(fields, video):
    """(code, txt) like the other legs. 2xx only with a video id; anything else = fall back."""
    auth = _auth()
    if not auth:
        return 503, json.dumps({"success": False, "error": "no YouTube sign-in"})
    body, first_comment = metadata(fields)
    h = dict(auth, **{"Content-Type": "application/json; charset=UTF-8", "X-Upload-Content-Type": "video/mp4",
                      "X-Upload-Content-Length": str(len(video))})
    code, hdr, txt = _req(UPLOAD, "POST", h, json.dumps(body, ensure_ascii=False).encode("utf-8"), timeout=60)
    loc = hdr.get("Location") or hdr.get("location")
    if code != 200 or not loc:
        return (code if code >= 400 else 502), json.dumps({"success": False, "error": "start %d %s" % (code, _reason(txt))})
    code, _, txt = _req(loc, "PUT", dict(auth, **{"Content-Type": "video/mp4"}), video)
    try:
        vid = S((json.loads(txt) or {}).get("id"))
    except Exception:  # noqa: BLE001
        vid = ""
    if not (200 <= code < 300 and len(vid) == 11):
        return (code if code >= 400 else 502), json.dumps({"success": False, "error": "upload %d %s" % (code, _reason(txt))})
    if first_comment:
        c, _, t = _req(API + "commentThreads?part=snippet", "POST",
                       dict(auth, **{"Content-Type": "application/json; charset=UTF-8"}),
                       json.dumps({"snippet": {"videoId": vid, "topLevelComment": {"snippet": {
                           "textOriginal": first_comment[:9000]}}}}, ensure_ascii=False).encode("utf-8"), timeout=60)
        log("  yt_direct first comment HTTP %d%s" % (c, "" if c < 300 else " " + _reason(t)))
        if c >= 300:
            zernio_comment(vid, first_comment)
    return 200, json.dumps({"success": True, "platform": "youtube", "via": "yt_direct", "video_id": vid,
                            "request_id": "ytdirect:" + vid,
                            "url": "https://youtu.be/" + vid})


def zernio_comment(vid, text):
    """Round 113: commentThreads.insert needs youtube.force-ssl, which the channel's TV / limited-input sign-in cannot
    get (403 insufficientPermissions on every direct upload since 2026-11-06), so the first comment that Zernio and
    Upload-Post used to add went missing. Post it through Zernio's inbox instead, the route comments.py already uses
    for YouTube replies, only while publish_config zernio is on. Logged; never raises, never fails the upload."""
    try:
        import zernio as Z
        if not (Z.KEY and Z.switch_on()):
            log("  yt_direct first comment via Zernio: skipped (Zernio off)")
            return False
        acc = Z.account_id("youtube")
        if not acc:
            log("  yt_direct first comment via Zernio: no YouTube account in Zernio")
            return False
        code, b = Z._call("/inbox/comments/" + vid, "POST", {"accountId": acc, "message": text[:9000]},
                          timeout=60, idem="tokyo503-first-" + vid)
        ok = 200 <= code < 300 and isinstance(b, dict) and b.get("success") is not False and not b.get("error")
        log("  yt_direct first comment via Zernio HTTP %d%s" % (code, "" if ok else " " + json.dumps(b, ensure_ascii=False)[:160]))
        return ok
    except Exception as e:  # noqa: BLE001
        log("  yt_direct first comment via Zernio failed: %s" % str(e)[:120])
        return False


def report(ok, detail=""):
    """ops_state t2-ytdirect: the last direct upload, so a broken sign-in shows in the brief instead of hiding behind
    the silent fallback."""
    try:
        from state import put_state
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        put_state("t2-ytdirect", "YTDIRECT-OK" if ok else "YTDIRECT-FALLBACK",
                  {"last_ok" if ok else "last_fail": stamp, "detail": S(detail)[:200],
                   "rule": "publish_config yt_direct=on: YouTube Data API first, Zernio/Upload-Post on any failure"},
                  needs_action="no" if ok else "yes", writer="gh:yt-direct")
    except Exception as e:  # noqa: BLE001
        log("  t2-ytdirect not written: %s" % e)
