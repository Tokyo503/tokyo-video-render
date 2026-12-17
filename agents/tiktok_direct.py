# -*- coding: utf-8 -*-
"""Round 110 — TikTok through the official, free Content Posting API (Direct Post), instead of Zernio / Upload-Post.

Off by default: public.publish_config key 'tiktok_direct' = 'on' turns it on. Anything else, a missing app/token or any
failure returns a non-2xx answer and the publisher falls back to Zernio / Upload-Post as before.

What the owner has to do once (cannot be automated):
  1. developers.tiktok.com -> create an app, add the Content Posting API with Direct Post, scope video.publish,
     redirect URI https://tokyo503.github.io/ (the site Google already checks).
  2. Authorise the channel once and store three Actions secrets: TIKTOK_CLIENT_KEY, TIKTOK_CLIENT_SECRET,
     TIKTOK_REFRESH_TOKEN (valid 365 days; refreshed here into a 24 h access token on every run).
  3. Until TikTok audits the app, posts are forced to SELF_ONLY (private). The module reads the allowed privacy levels
     from creator_info and uses PUBLIC_TO_EVERYONE only when TikTok offers it.
Difference from Upload-Post: the API has no scheduling, so TikTok goes out when the leg runs (no +90 min delay).
Flow: creator_info/query -> video/init (FILE_UPLOAD, one chunk) -> PUT bytes -> status/fetch. Nothing secret is logged.
"""
import json, os, time, urllib.error, urllib.parse, urllib.request

from common import S, sb, log

API = "https://open.tiktokapis.com/v2/"
_SWITCH = []
MAX_ONE_CHUNK = 64 * 1024 * 1024   # TikTok: a single chunk up to 64 MB (the renders are ~3-8 MB)


def switch_on():
    if not _SWITCH:
        try:
            rows = sb("GET", "publish_config?select=value&key=eq.tiktok_direct") or []
            _SWITCH.append(S((rows[0] if rows else {}).get("value")).strip().lower() == "on")
        except Exception as e:  # noqa: BLE001
            log("  tiktok_direct switch unreadable (%s) - current path" % type(e).__name__)
            _SWITCH.append(False)
    return _SWITCH[0]


def _req(url, method, headers, data=None, timeout=300):
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def _json(txt):
    try:
        return json.loads(txt) or {}
    except Exception:  # noqa: BLE001
        return {}


def _err(txt):
    e = (_json(txt).get("error") or {})
    return S(e.get("code") or e.get("message") or txt)[:80]


def access_token():
    """24 h access token from the stored refresh token; '' when the app is not set up yet."""
    key, sec, rt = (S(os.environ.get(k)) for k in ("TIKTOK_CLIENT_KEY", "TIKTOK_CLIENT_SECRET", "TIKTOK_REFRESH_TOKEN"))
    if not (key and sec and rt):
        return ""
    code, txt = _req(API + "oauth/token/", "POST", {"Content-Type": "application/x-www-form-urlencoded"},
                     urllib.parse.urlencode({"client_key": key, "client_secret": sec, "grant_type": "refresh_token",
                                             "refresh_token": rt}).encode(), timeout=60)
    at = S(_json(txt).get("access_token"))
    if code == 200 and at:
        print("::add-mask::" + at)
        return at
    log("  tiktok_direct: token refresh HTTP %d %s" % (code, _err(txt)))
    return ""


def caption(fields):
    one = {}
    for k, v in fields:
        one.setdefault(k, S(v))
    return (one.get("tiktok_title") or one.get("description") or one.get("title") or "")[:2200], \
        one.get("is_ai_generated", "true") == "true"


def post(fields, video, wait_s=180):
    """(code, txt). 2xx only once TikTok reports PUBLISH_COMPLETE (or accepted processing with a publish id)."""
    at = access_token()
    if not at:
        return 503, json.dumps({"success": False, "error": "TikTok app/token not set up"})
    if len(video) > MAX_ONE_CHUNK:
        return 413, json.dumps({"success": False, "error": "video over one chunk"})
    h = {"Authorization": "Bearer " + at, "Content-Type": "application/json; charset=UTF-8"}
    code, txt = _req(API + "post/publish/creator_info/query/", "POST", h, b"{}", timeout=60)
    info = _json(txt).get("data") or {}
    if code != 200 or not info:
        return (code if code >= 400 else 502), json.dumps({"success": False, "error": "creator_info %d %s" % (code, _err(txt))})
    levels = info.get("privacy_level_options") or ["SELF_ONLY"]
    privacy = "PUBLIC_TO_EVERYONE" if "PUBLIC_TO_EVERYONE" in levels else "SELF_ONLY"
    text, aigc = caption(fields)
    body = {"post_info": {"title": text, "privacy_level": privacy, "disable_duet": False, "disable_comment": False,
                          "disable_stitch": False, "video_cover_timestamp_ms": 1000, "is_aigc": aigc},
            "source_info": {"source": "FILE_UPLOAD", "video_size": len(video), "chunk_size": len(video),
                            "total_chunk_count": 1}}
    code, txt = _req(API + "post/publish/video/init/", "POST", h, json.dumps(body, ensure_ascii=False).encode("utf-8"),
                     timeout=60)
    data = _json(txt).get("data") or {}
    pid, url = S(data.get("publish_id")), S(data.get("upload_url"))
    if code != 200 or not (pid and url):
        return (code if code >= 400 else 502), json.dumps({"success": False, "error": "init %d %s" % (code, _err(txt))})
    code, txt = _req(url, "PUT", {"Content-Type": "video/mp4",
                                  "Content-Range": "bytes 0-%d/%d" % (len(video) - 1, len(video))}, video)
    if not 200 <= code < 300:
        return (code if code >= 400 else 502), json.dumps({"success": False, "error": "upload %d" % code})
    status, waited = "", 0
    while waited <= wait_s:
        c, t = _req(API + "post/publish/status/fetch/", "POST", h, json.dumps({"publish_id": pid}).encode(), timeout=60)
        status = S((_json(t).get("data") or {}).get("status"))
        if status in ("PUBLISH_COMPLETE", "FAILED"):
            break
        time.sleep(15); waited += 15
    if status == "FAILED":
        return 502, json.dumps({"success": False, "error": "TikTok processing FAILED", "publish_id": pid})
    return 200, json.dumps({"success": True, "platform": "tiktok", "via": "tiktok_direct", "privacy": privacy,
                            "status": status or "PROCESSING", "request_id": "ttdirect:" + pid})


def report(ok, detail=""):
    try:
        from state import put_state
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        put_state("t2-ttdirect", "TTDIRECT-OK" if ok else "TTDIRECT-FALLBACK",
                  {"last_ok" if ok else "last_fail": stamp, "detail": S(detail)[:200],
                   "rule": "publish_config tiktok_direct=on: TikTok Content Posting API first, Zernio/Upload-Post on any failure"},
                  needs_action="no" if ok else "yes", writer="gh:tiktok-direct")
    except Exception as e:  # noqa: BLE001
        log("  t2-ttdirect not written: %s" % e)
