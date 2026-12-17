"""Round 43 — Facebook Reels straight to the Page with the owner's own Meta app (replaces the Upload-Post Facebook leg).

The never-expiring Page token and the Page id live in Supabase Vault (meta_page_token / meta_page_id, written by
meta_auth.py) and are read with the service key through meta_vault_get. Tokens never appear in logs or return values.
The switch is public.publish_config key 'meta_fb' = 'on'; anything else (or an unreadable switch) keeps Upload-Post.

Reels API, three steps: start (gets a video id) → upload the bytes to rupload.facebook.com → finish with the
description and a state: SCHEDULED (+45 min, as Upload-Post did), PUBLISHED, or DRAFT (used by the test only).
"""
import json, os, time, urllib.error, urllib.parse, urllib.request
from common import sb, S, log, _req

GRAPH = "https://graph.facebook.com/v25.0/"
RUPLOAD = "https://rupload.facebook.com/video-upload/v25.0/"


def secret(name):
    return S(sb("POST", "rpc/meta_vault_get", {"p_name": name}))


def switch_on():
    try:
        rows = sb("GET", "publish_config?select=value&key=eq.meta_fb") or []
        return S((rows[0] if rows else {}).get("value")).lower() == "on"
    except Exception as e:  # noqa: BLE001 - unsure = keep the proven path
        log("  meta_fb switch unreadable (%s) - Facebook stays on Upload-Post" % str(e)[:120])
        return False


def _err(b):
    e = (b.get("error") or {}) if isinstance(b, dict) else {}
    return (S(e.get("message")) or json.dumps(b, ensure_ascii=False))[:240]


def _graph(path, params, method="POST"):
    code, txt = _req(GRAPH + path + "?" + urllib.parse.urlencode(params), method, {}, None, timeout=120)
    try:
        body = json.loads(txt) if txt.strip() else {}
    except ValueError:
        body = {"raw": txt[:200]}
    return code, body


def reel(video, description, state="SCHEDULED", minutes=45):
    """Returns (http_code, json_text) like up_post, so the publisher can treat both the same way."""
    token, page = secret("meta_page_token"), secret("meta_page_id")
    if not token or not page:
        return 500, json.dumps({"success": False, "error": "meta token / page id missing in Supabase Vault"})
    c, b = _graph(page + "/video_reels", {"upload_phase": "start", "access_token": token})
    vid = S(b.get("video_id"))
    if c != 200 or not vid:
        return c or 500, json.dumps({"success": False, "stage": "start", "error": _err(b)}, ensure_ascii=False)
    req = urllib.request.Request(RUPLOAD + vid, data=video, method="POST",
                                 headers={"Authorization": "OAuth " + token, "offset": "0", "file_size": str(len(video))})
    try:
        with urllib.request.urlopen(req, timeout=300) as resp:
            uc, up = resp.getcode(), json.loads(resp.read().decode("utf-8", "replace") or "{}")
    except urllib.error.HTTPError as e:
        uc = e.code
        try:
            up = json.loads(e.read().decode("utf-8", "replace") or "{}")
        except ValueError:
            up = {}
    if uc != 200 or not up.get("success"):
        return uc or 500, json.dumps({"success": False, "stage": "upload", "video_id": vid, "error": _err(up)}, ensure_ascii=False)
    p = {"upload_phase": "finish", "video_id": vid, "video_state": state, "description": description, "access_token": token}
    when = None
    if state == "SCHEDULED":
        when = int(time.time()) + minutes * 60
        p["scheduled_publish_time"] = str(when)
    c, b = _graph(page + "/video_reels", p)
    if c != 200 or not b.get("success"):
        return c or 500, json.dumps({"success": False, "stage": "finish", "video_id": vid, "error": _err(b)}, ensure_ascii=False)
    return 200, json.dumps({"success": True, "via": "meta-graph", "video_id": vid, "state": state,
                            "scheduled_for": when, "url": "https://www.facebook.com/reel/" + vid})


def status(video_id):
    c, b = _graph(video_id, {"fields": "status,published", "access_token": secret("meta_page_token")}, "GET")
    return c, b


# round 44 #1: Reel numbers straight from the Page, for reels Upload-Post cannot measure (the ones posted directly).
# Each metric is asked for on its own, because one name the API does not know fails the whole request.
REEL_METRICS = ("fb_reels_total_plays", "blue_reels_play_count", "post_impressions_unique", "post_video_avg_time_watched")


def insights(video_id):
    token = secret("meta_page_token")
    out, errors = {}, {}
    for name in REEL_METRICS:
        c, b = _graph(video_id + "/video_insights", {"metric": name, "access_token": token}, "GET")
        vals = ((b.get("data") or [{}])[0].get("values") or [{}]) if c == 200 and b.get("data") else []
        v = vals[0].get("value") if vals else None
        if isinstance(v, (int, float)):
            out[name] = v
        else:
            errors[name] = _err(b) if c != 200 else "no value"
    c, b = _graph(video_id, {"fields": "likes.summary(true).limit(0),comments.summary(true).limit(0)", "access_token": token}, "GET")
    if c == 200:
        out["likes"] = ((b.get("likes") or {}).get("summary") or {}).get("total_count")
        out["comments"] = ((b.get("comments") or {}).get("summary") or {}).get("total_count")
    else:
        errors["likes"] = _err(b)
    plays = out.get("fb_reels_total_plays", out.get("blue_reels_play_count"))
    return {"views": plays, "likes": out.get("likes"), "raw": out, "errors": errors}


def comment(video_id, message):
    """Round 55 #2: a comment as the Page under its own Reel (pages_manage_engagement)."""
    return _graph(S(video_id) + "/comments", {"message": message, "access_token": secret("meta_page_token")})


# ---------------- round 56 #3: Instagram straight from his Meta app ----------------
# tokyo50398 was linked to the channel's Facebook Page on 2026-10-14, so the Page token publishes to it (instagram_content_publish).
# Reels API with a resumable upload (the release videos are private, so Instagram cannot fetch a URL): container ->
# bytes to rupload.facebook.com -> wait for FINISHED -> media_publish. The API has no scheduling: a Reel goes out at once.
IG_RUPLOAD = "https://rupload.facebook.com/ig-api-upload/v25.0/"
IG_METRICS = "views,reach,likes,comments,saved,shares,ig_reels_avg_watch_time"
_IG_SW = []


def ig_switch_on():
    """publish_config key 'meta_ig' = 'on' and the Instagram id in Vault (meta_ig_id, stored by meta_auth). Anything else,
    or an unreadable switch, keeps Instagram on Upload-Post. Read once per run."""
    if _IG_SW:
        return _IG_SW[0]
    on = False
    try:
        rows = sb("GET", "publish_config?select=value&key=eq.meta_ig") or []
        on = S((rows[0] if rows else {}).get("value")).lower() == "on" and bool(secret("meta_ig_id"))
    except Exception as e:  # noqa: BLE001 - unsure = keep the proven path
        log("  meta_ig switch unreadable (%s) - Instagram stays on Upload-Post" % str(e)[:120])
    _IG_SW.append(on)
    return on


def ig_reel(video, caption, publish=True, wait_s=240, trial=False):
    """Returns (http_code, json_text) like up_post. publish=False stops at a processed container (the test)."""
    token, ig = secret("meta_page_token"), secret("meta_ig_id")
    if not token or not ig:
        return 500, json.dumps({"success": False, "error": "meta token / instagram id missing in Supabase Vault"})
    params = {"media_type": "REELS", "upload_type": "resumable", "caption": caption, "share_to_feed": "true",
              "access_token": token}
    if trial:   # round 117 #1 (2026-11-06, approved by the owner): a Trial Reel - shown to non-followers first, and Instagram
        # graduates it to everyone when it does well with them (SS_PERFORMANCE). A trial is not shared to the feed.
        params.pop("share_to_feed")
        params["trial_params"] = json.dumps({"graduation_strategy": "SS_PERFORMANCE"})
    c, b = _graph(ig + "/media", params)
    if trial and (c != 200 or not S(b.get("id"))):   # the trial arm never costs the Reel: refused -> a normal Reel
        log("  ig trial container refused (HTTP %d %s) - a normal Reel instead" % (c, S(_err(b))[:160]))
        params.pop("trial_params", None)
        params["share_to_feed"] = "true"
        trial = False
        c, b = _graph(ig + "/media", params)
    cid = S(b.get("id"))
    if c != 200 or not cid:
        return c or 500, json.dumps({"success": False, "stage": "container", "error": _err(b)}, ensure_ascii=False)
    req = urllib.request.Request(IG_RUPLOAD + cid, data=video, method="POST",
                                 headers={"Authorization": "OAuth " + token, "offset": "0", "file_size": str(len(video))})
    try:
        with urllib.request.urlopen(req, timeout=300) as resp:
            uc, up = resp.getcode(), json.loads(resp.read().decode("utf-8", "replace") or "{}")
    except urllib.error.HTTPError as e:
        uc = e.code
        try:
            up = json.loads(e.read().decode("utf-8", "replace") or "{}")
        except ValueError:
            up = {}
    if uc != 200 or not up.get("success"):
        return uc or 500, json.dumps({"success": False, "stage": "upload", "container": cid, "error": _err(up)}, ensure_ascii=False)
    st, waited, b = "", 0, {}
    while waited < wait_s:
        time.sleep(10)
        waited += 10
        c, b = _graph(cid, {"fields": "status_code,status", "access_token": token}, "GET")
        st = S(b.get("status_code")) if c == 200 else ""
        if st in ("FINISHED", "ERROR", "EXPIRED"):
            break
    if st != "FINISHED":
        return 500, json.dumps({"success": False, "stage": "processing", "container": cid, "status": st or "TIMEOUT",
                                "error": S(b.get("status")) or _err(b), "waited_s": waited}, ensure_ascii=False)
    if not publish:
        return 200, json.dumps({"success": True, "via": "meta-graph", "container": cid, "status": st, "published": False,
                                "waited_s": waited})
    c, b = _graph(ig + "/media_publish", {"creation_id": cid, "access_token": token})
    mid = S(b.get("id"))
    if c != 200 or not mid:
        return c or 500, json.dumps({"success": False, "stage": "publish", "container": cid, "error": _err(b)}, ensure_ascii=False)
    c, b = _graph(mid, {"fields": "permalink", "access_token": token}, "GET")
    url = S(b.get("permalink")) if c == 200 else ""
    return 200, json.dumps({"success": True, "via": "meta-graph", "media_id": mid,
                            "url": url or "https://www.instagram.com/tokyo50398/", "trial": bool(trial)})   # round 117 #1


def ig_comment(media_id, message):
    """The channel's comment under its own Reel (instagram_manage_comments)."""
    return _graph(S(media_id) + "/comments", {"message": message, "access_token": secret("meta_page_token")})


def ig_insights(media_id):
    """One call: views, reach, likes, comments, saved, shares and the average watch (ms). Works for every Reel on the
    account, the Upload-Post ones too."""
    c, b = _graph(S(media_id) + "/insights", {"metric": IG_METRICS, "access_token": secret("meta_page_token")}, "GET")
    out = {}
    for d in (b.get("data") or []) if c == 200 and isinstance(b, dict) else []:
        v = ((d.get("values") or [{}])[0] or {}).get("value")
        if isinstance(v, (int, float)):
            out[S(d.get("name"))] = v
    return {"views": out.get("views"), "likes": out.get("likes"), "raw": out, "error": "" if c == 200 else _err(b)}


IG_EXTRA_METRICS = "reels_skip_rate,reposts"   # Meta 2025-12-03; crossposted_views / facebook_views answer 2207086 for our Reels (not crossposted)


def ig_extra(media_id):
    """Reels skip rate (% of views that left in the first 3 s, Instagram's own hold-3 mirror) and reposts. A separate call on purpose: if Meta refuses one of these names, the main ig_insights call above still works.
    If the call with all names is refused, each name is asked alone, so one refused name keeps the others.
    Numbers only; refusals land in "_error" as "metric: message". IG_EXTRA=0 turns it off."""
    if S(os.environ.get("IG_EXTRA", "1")) == "0":
        return {}

    def ask(metrics):
        try:
            c, b = _graph(S(media_id) + "/insights", {"metric": metrics, "access_token": secret("meta_page_token")}, "GET")
        except Exception as e:  # noqa: BLE001
            return {}, str(e)[:120]
        got = {}
        for d in (b.get("data") or []) if c == 200 and isinstance(b, dict) else []:
            v = ((d.get("values") or [{}])[0] or {}).get("value")
            if isinstance(v, (int, float)):
                got[S(d.get("name"))] = v
        if c == 200:
            return got, ""
        e = (b.get("error") or {}) if isinstance(b, dict) else {}
        return got, ("%s (code %s/%s)" % (_err(b), e.get("code"), e.get("error_subcode")))[:200]

    out, err = ask(IG_EXTRA_METRICS)
    if not err:
        return out
    errs = []
    for m in IG_EXTRA_METRICS.split(","):
        got, e = ask(m)
        out.update(got)
        if e:
            errs.append("%s: %s" % (m, e))
    if errs:
        out["_error"] = " | ".join(errs)[:400]
    return out


def delete(video_id):
    c, b = _graph(video_id, {"access_token": secret("meta_page_token")}, "DELETE")
    return c, b
