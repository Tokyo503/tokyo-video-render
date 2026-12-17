"""Round 58 (Upload-Post replacement): YouTube + TikTok through Zernio (zernio.com), free for two connected accounts.

the owner's Upload-Post subscription went unpaid on 2026-10-13: YouTube and TikTok stopped while Facebook and Instagram went
on through his own Meta app. Zernio takes those two platforms. The video is uploaded once per run (presigned URL, then a
PUT of the bytes), then one post per platform. The publisher reaches it through up_post() when publish_config key
'zernio' = 'on'; any Zernio failure falls back to Upload-Post, so a problem here never burns a video's attempts.
Replies are shaped like Upload-Post's (success / status / request_id "zernio:<post id>" / url) so the publisher's
existing checks (up_failed, yt_id, up_status polling, resolve_pending) work unchanged.

  python3 zernio.py probe          - the connected accounts into ops_state t2-zernio-accounts (no posting)
  python3 zernio.py post <slot>    - the supervised first post: one slot to YouTube + TikTok now, recorded like the
                                     publisher records it (published fields, sent-tt marker)
"""
import hashlib, json, os, sys, time, urllib.error, urllib.parse, urllib.request
from common import sb, S, log

BASE = "https://zernio.com/api/v1"
KEY = os.environ.get("ZERNIO_API_KEY", "")
_ACC, _MEDIA, _SW = {}, {}, []


def _call(path, method="GET", body=None, timeout=180, idem=""):
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    h = {"Authorization": "Bearer " + KEY, "Content-Type": "application/json", "Accept": "application/json",
         "User-Agent": "tokyo503-publisher"}
    if idem:
        h["Idempotency-Key"] = idem   # a retried create never posts twice
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=h)
    for attempt in range(3):   # 2026-11-01: a dropped connection (Errno 104) is retried - it failed the 07:40 comments run
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                code, txt = r.getcode(), r.read().decode("utf-8", "replace")
            break
        except urllib.error.HTTPError as e:
            code, txt = e.code, e.read().decode("utf-8", "replace")
            break
        except (urllib.error.URLError, ConnectionError, TimeoutError) as e:
            if attempt == 2 or (method != "GET" and not idem):   # a create without an idempotency key is never re-sent
                raise
            log("  zernio %s %s: %s - retry %d" % (method, path[:60], str(e)[:100], attempt + 1))
            time.sleep(5 * (attempt + 1))
    try:
        return code, json.loads(txt or "{}")
    except ValueError:
        return code, {"error": txt[:500]}


def switch_on():
    """publish_config key 'zernio' = 'on' and a key in the environment. Read once per run; unsure = Upload-Post."""
    if _SW:
        return _SW[0]
    on = False
    if KEY:
        try:
            rows = sb("GET", "publish_config?select=value&key=eq.zernio") or []
            on = S((rows[0] if rows else {}).get("value")).lower() == "on"
        except Exception as e:  # noqa: BLE001 - unsure = keep the proven path
            log("  zernio switch unreadable (%s) - YouTube/TikTok stay on Upload-Post" % str(e)[:120])
    _SW.append(on)
    return on


def accounts():
    code, b = _call("/accounts")
    lst = b.get("accounts") if isinstance(b, dict) else b
    return code, [a for a in (lst if isinstance(lst, list) else []) if isinstance(a, dict)], b


def account_id(platform):
    if platform not in _ACC:
        _ACC[platform] = ""
        _code, lst, _b = accounts()
        for a in lst:
            if S(a.get("platform")).lower() == platform and a.get("isActive", True) is not False:
                _ACC[platform] = S(a.get("_id") or a.get("id"))
                break
    return _ACC[platform]


def upload(video):
    """One presigned upload per video per run; the public URL is reused for the second platform."""
    h = hashlib.sha1(video).hexdigest()
    if h in _MEDIA:
        return _MEDIA[h]
    code, b = _call("/media/presign", "POST", {"filename": "tokyo503-%s.mp4" % h[:12], "contentType": "video/mp4",
                                               "size": len(video)})
    if code != 200 or not S(b.get("uploadUrl")):
        raise RuntimeError("presign HTTP %d %s" % (code, json.dumps(b, ensure_ascii=False)[:200]))
    put = urllib.request.Request(b["uploadUrl"], data=video, method="PUT", headers={"Content-Type": "video/mp4"})
    with urllib.request.urlopen(put, timeout=600) as r:
        if r.getcode() not in (200, 201, 204):
            raise RuntimeError("upload PUT HTTP %d" % r.getcode())
    _MEDIA[h] = S(b.get("publicUrl"))
    return _MEDIA[h]


def body_from_fields(fields, media_url):
    """The publisher's Upload-Post field list (yt_fields / tt_fields) as one Zernio post."""
    f, tags = {}, []
    for k, v in fields:
        if k == "tags[]":
            tags.append(S(v))
        else:
            f[k] = S(v)
    plat = f.get("platform[]", "")
    acc = account_id(plat)
    if not acc:
        raise RuntimeError("no connected %s account in Zernio" % plat)
    if plat == "youtube":
        psd = {"title": f.get("title", "")[:100], "visibility": f.get("privacyStatus") or "public",
               "madeForKids": f.get("selfDeclaredMadeForKids") == "true",
               "containsSyntheticMedia": f.get("containsSyntheticMedia") == "true",
               "categoryId": f.get("categoryId") or "20"}
        if f.get("first_comment"):
            psd["firstComment"] = f["first_comment"]   # round 55 #2: the channel's own first comment, pinned
        pl = playlist_for(psd["categoryId"])
        if pl:
            psd["playlistId"] = pl   # round 59 #4: the pillar's playlist (YouTube search brings most of the views)
        content = f.get("description") or f.get("title", "")
    elif plat == "tiktok":
        psd = {"privacy_level": "PUBLIC_TO_EVERYONE", "allow_comment": True, "allow_duet": True, "allow_stitch": True,
               "content_preview_confirmed": True, "express_consent_given": True,
               "video_made_with_ai": f.get("is_ai_generated") == "true"}   # round 10: AI label on TikTok
        content = (f.get("tiktok_title") or f.get("title", ""))[:2200]
    else:
        raise RuntimeError("zernio path is for youtube / tiktok only, not %r" % plat)
    body = {"content": content, "mediaItems": [{"url": media_url, "type": "video"}],
            "platforms": [{"platform": plat, "accountId": acc, "platformSpecificData": psd}]}
    if tags and plat == "youtube":
        body["tags"] = tags
    sched = f.get("scheduled_date", "")
    if sched:
        body["scheduledFor"] = sched.rstrip("Z")
        body["timezone"] = "UTC"
    else:
        body["publishNow"] = True
    return plat, body, f.get("request_id", "")


def reply_of(code, b, plat):
    """A Zernio create / get reply in the Upload-Post shape the publisher already reads."""
    p = b.get("post") if isinstance(b, dict) and isinstance(b.get("post"), dict) else {}
    e = next((x for x in (p.get("platforms") or []) if isinstance(x, dict) and S(x.get("platform")) == plat), {})
    st, pst = S(e.get("status")), S(p.get("status"))
    ok = 200 <= code < 300 and bool(p) and pst not in ("failed", "cancelled") and st not in ("failed", "cancelled")
    return ok, {"success": ok, "via": "zernio", "request_id": "zernio:" + S(p.get("_id")), "platform": plat,
                "status": "failed" if not ok else (st or pst), "url": S(e.get("platformPostUrl")),
                "error": S(e.get("errorMessage") or (b.get("error") if isinstance(b, dict) else ""))[:300]}


def post(fields, video):
    url = upload(video)
    plat, body, rid = body_from_fields(fields, url)
    code, b = _call("/posts", "POST", body, idem=rid)
    ok, rep = reply_of(code, b, plat)
    return (200 if ok else (code if code >= 400 else 502)), json.dumps(rep, ensure_ascii=False)


def status(post_id):
    """GET /v1/posts/{id} in the shape of Upload-Post's status reply (status completed/pending + results[])."""
    code, b = _call("/posts/" + urllib.parse.quote(post_id, safe=""))
    p = b.get("post") if isinstance(b, dict) and isinstance(b.get("post"), dict) else {}
    res = []
    for e in p.get("platforms") or []:
        st = S(e.get("status"))
        res.append({"platform": S(e.get("platform")), "url": S(e.get("platformPostUrl")),
                    "success": True if st == "published" else (False if st in ("failed", "cancelled") else None),
                    "error": S(e.get("errorMessage"))[:200]})
    done = S(p.get("status")) in ("published", "partial", "failed", "cancelled")
    return code, json.dumps({"status": "completed" if done else "pending", "results": res, "via": "zernio"},
                            ensure_ascii=False)


def report(ok, platform, detail=""):
    """ops_state t2-zernio: the last Zernio post, so a broken account shows in the guard brief instead of hiding behind
    the silent Upload-Post fallback."""
    try:
        from state import put_state
        if ok:
            put_state("t2-zernio", "ZERNIO-OK", {"last_ok": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                                "platform": platform}, needs_action="no", writer="gh:zernio")
        else:
            try:   # round 59 #3: every failure kept for the 22 Oct exit check (t2-zernio itself is overwritten)
                rows = sb("GET", "ops_state?select=payload&state_key=eq.zernio-fails") or []
                old = json.loads(S((rows[0] if rows else {}).get("payload")) or "{}").get("fails") or []
            except Exception:  # noqa: BLE001
                old = []
            put_state("zernio-fails", "ZERNIO-FAIL-LOG", {"fails": (old + [{"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                      "platform": platform, "error": S(detail)[:200]}])[-50:]}, needs_action="no", writer="gh:zernio")
            put_state("t2-zernio", "ZERNIO-FAIL", {"platform": platform, "error": S(detail)[:300],
                      "fix": "Zernio رفض النشر على %s وانرسل الفيديو لـUpload-Post احتياط. قل لـClaude «زيرنيو» يشخّصه." % platform},
                      needs_action="yes", writer="gh:zernio")
    except Exception as e:  # noqa: BLE001
        log("  zernio state not written: %s" % e)


PILLAR_OF_CATEGORY = {"1": "anime", "20": "gaming", "26": "gardening"}   # publisher.YT_CATEGORY, reversed
PLAYLISTS = {"anime": ("أنمي | طوكيو", "قصص وأسرار ونظريات الأنمي بالعربي، شورتس يومية من قناة طوكيو."),
             "gaming": ("ألعاب | طوكيو", "أخبار الألعاب وتجاربها وأسرارها بالعربي، شورتس يومية من قناة طوكيو."),
             "gardening": ("زراعة منزلية | طوكيو", "زراعة البلكونة والبيت في أجواء الخليج خطوة بخطوة، شورتس يومية من قناة طوكيو.")}
_PL = {}


def playlist_for(category_id):
    """Round 59 #4: the playlist id stored in publish_config yt_playlist_<pillar> ('' when none)."""
    pillar = PILLAR_OF_CATEGORY.get(S(category_id), "")
    if not pillar:
        return ""
    if pillar not in _PL:
        _PL[pillar] = ""
        try:
            rows = sb("GET", "publish_config?select=value&key=eq.yt_playlist_" + pillar) or []
            _PL[pillar] = S((rows[0] if rows else {}).get("value"))
        except Exception as e:  # noqa: BLE001 - no playlist never stops a publish
            log("  playlist for %s unreadable: %s" % (pillar, str(e)[:120]))
    return _PL[pillar]


def playlists():
    """Round 59 #4: one public playlist per pillar on tokyo_503 (found by title, else created), ids into publish_config."""
    from state import put_state
    acc = account_id("youtube")
    if not acc:
        raise SystemExit("no youtube account in Zernio")
    code, b = _call("/accounts/%s/youtube-playlists" % acc)
    have = dict((S(p.get("title")), S(p.get("id"))) for p in (b.get("playlists") or []) if isinstance(p, dict)) if isinstance(b, dict) else {}
    log("playlists HTTP %d: %s" % (code, json.dumps(have, ensure_ascii=False)))
    out = {}
    for pillar, (title, desc) in PLAYLISTS.items():
        pid = have.get(title, "")
        if not pid:
            c2, b2 = _call("/accounts/%s/youtube-playlists" % acc, "POST", {"title": title, "description": desc, "privacy": "public"},
                           idem="tokyo503-playlist-" + pillar)
            pid = S(((b2.get("playlist") or {}) if isinstance(b2, dict) else {}).get("id"))
            log("create %s HTTP %d %s" % (pillar, c2, pid or json.dumps(b2, ensure_ascii=False)[:200]))
        if pid:
            sb("POST", "publish_config?on_conflict=key", body={"key": "yt_playlist_" + pillar, "value": pid},
               prefer="resolution=merge-duplicates,return=minimal")
        out[pillar] = pid
    ok = all(out.values())
    put_state("t2-zernio-playlists", "PLAYLISTS-OK" if ok else "PLAYLISTS-MISSING", {"playlists": out},
              needs_action="no" if ok else "yes", writer="gh:zernio")
    if not ok:
        raise SystemExit("playlists missing: %s" % [k for k, v in out.items() if not v])


def health():
    """Round 59 #2: are the YouTube / TikTok connections alive (twice a day)? A token that expired or was revoked shows
    here, with the button to press, before a publish fails on it."""
    from state import put_state
    code, b = _call("/accounts/health")
    rows = []
    lst = (b.get("accounts") or b.get("data") or []) if isinstance(b, dict) else (b if isinstance(b, list) else [])
    if code == 200 and isinstance(lst, list) and lst:
        for a in lst:
            if not isinstance(a, dict):
                continue
            st = S(a.get("status") or a.get("health") or ("healthy" if a.get("healthy", True) else "unhealthy")).lower()
            rows.append({"platform": S(a.get("platform")), "name": S(a.get("username") or a.get("displayName") or a.get("name")),
                         "ok": st in ("healthy", "ok", "active", "connected", "valid") and a.get("isActive", True) is not False,
                         "status": st, "issues": S(a.get("issues") or a.get("error") or a.get("message"))[:200]})
    else:   # no health endpoint answer: fall back to the account list
        log("health HTTP %d keys %s - falling back to /accounts" % (code, sorted(b.keys()) if isinstance(b, dict) else type(b).__name__))
        c2, accs, _b = accounts()
        code = c2
        for a in accs:
            rows.append({"platform": S(a.get("platform")), "name": S(a.get("username") or a.get("displayName")),
                         "ok": a.get("isActive", True) is not False, "status": "active" if a.get("isActive", True) is not False else "inactive",
                         "issues": ""})
    mine = [r for r in rows if r["platform"] in ("youtube", "tiktok")]
    missing = sorted({"youtube", "tiktok"} - set(r["platform"] for r in mine))
    bad = [r for r in mine if not r["ok"]] + [{"platform": p, "name": "", "status": "missing"} for p in missing]
    log("health HTTP %d: %s" % (code, json.dumps(mine, ensure_ascii=False)))
    names = "، ".join("%s %s" % ({"youtube": "يوتيوب", "tiktok": "تيك توك"}.get(r["platform"], r["platform"]), r.get("name") or "") for r in bad)
    put_state("t2-zernio-health", "ZERNIO-HEALTH-OK" if code == 200 and not bad else "ZERNIO-HEALTH-BAD",
              {"http": code, "accounts": mine, "bad": bad, "runner": "github-actions zernio.py health (round 59 #2)",
               **({"fix": "ربط %s في Zernio انقطع والنشر عليه بيوقف. افتح https://zernio.com/signin واضغط Accounts، وبعدها اضغط Reconnect جنب الحساب ووافق، وقل لـClaude «تم»." % names} if bad else {})},
              needs_action="yes" if bad or code != 200 else "no", writer="gh:zernio")


def probe():
    from state import put_state
    code, lst, b = accounts()
    acc = [{"platform": S(a.get("platform")), "id": S(a.get("_id") or a.get("id")),
            "name": S(a.get("username") or a.get("displayName") or a.get("name")),
            "active": a.get("isActive", True) is not False} for a in lst]
    log("accounts HTTP %d: %s" % (code, json.dumps(acc, ensure_ascii=False)))
    if not lst:
        log("raw keys: %s" % (sorted(b.keys()) if isinstance(b, dict) else type(b).__name__))
        if isinstance(b, dict) and b.get("error"):
            log("error: %s" % S(b.get("error"))[:300])
    have = set(x["platform"] for x in acc if x["active"])
    miss = sorted({"youtube", "tiktok"} - have)
    put_state("t2-zernio-accounts", "ZERNIO-ACCOUNTS-OK" if code == 200 and not miss else "ZERNIO-ACCOUNTS-MISSING",
              {"http": code, "accounts": acc, "missing": miss, "runner": "github-actions zernio.py probe (round 58)"},
              needs_action="no" if code == 200 and not miss else "yes", writer="gh:zernio")
    if code != 200 or miss:
        raise SystemExit("zernio accounts: HTTP %d, missing %s" % (code, miss))


def first_post(sid):
    """The supervised first post: one slot to YouTube + TikTok now, straight through Zernio (no fallback)."""
    import publisher as P
    rows = sb("GET", "slots?select=*&slot_id=eq." + urllib.parse.quote(sid, safe="")) or []
    if not rows:
        raise SystemExit("no slot " + sid)
    r = rows[0]
    T = P.texts(r)
    tag, asset, err = P.release_asset(S(r.get("video_url")))
    if err:
        raise SystemExit("release %s: %s" % (tag, err))
    video = P.download_asset(asset["id"])
    mk = P.markers(sid)
    if not S(r.get("published_url")).startswith("https://"):
        code, txt = post(P.yt_fields(r, T, P.rid("yt", sid)), video)
        log("youtube HTTP %d %s" % (code, txt[:400]))
        b = json.loads(txt)
        vid, waited = P.yt_id(txt), 0
        pid = S(b.get("request_id"))[len("zernio:"):]
        while b.get("success") and not vid and pid and waited < 300:
            time.sleep(15)
            waited += 15
            _c2, t2 = status(pid)
            vid = P.yt_id(t2)
            if P.yt_status_failed(t2):
                log("youtube failed: " + t2[:400])
                break
        if vid:
            P.write_slot(sid, P.published_fields(vid), "published")
            log("youtube published: https://youtu.be/" + vid)
        report(bool(vid), "youtube", "" if vid else txt[:200])
    if not mk["tt"] and not S(r.get("tiktok_url")):
        code, txt = post([x for x in P.tt_fields(T, sid) if x[0] != "scheduled_date"], video)
        log("tiktok HTTP %d %s" % (code, txt[:400]))
        ok = json.loads(txt).get("success") is True
        if ok:
            P.mark(sid, S(r.get("status")), "tt", {"http": code, "reply": txt[:300]})
        report(ok, "tiktok", "" if ok else txt[:200])


def _num(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def tt_numbers(b):
    """Round 71 #1 - pure. views / likes / comments / shares (and reach / impressions when there) out of Zernio's post
    analytics answer: a top-level 'analytics' object, or a per-platform list."""
    if not isinstance(b, dict):
        return {}
    cands = []
    for k in ("platformAnalytics", "platforms"):
        for p in b.get(k) or []:
            if isinstance(p, dict) and S(p.get("platform")).lower() == "tiktok":
                cands.append(p.get("analytics") if isinstance(p.get("analytics"), dict) else p)
    for k in ("analytics", "data", "metrics"):
        if isinstance(b.get(k), dict):
            cands.append(b[k])
    cands.append(b)
    for c in cands:
        out = dict((k, _num(c.get(k))) for k in ("views", "likes", "comments", "shares", "reach", "impressions"))
        if out.get("views") is not None:
            return out
    return {}


def zernio_tt_posts(days=30):
    """Round 71 #1: the TikTok posts Zernio made in the last `days`: [(slot_id, zernio post id)], newest first."""
    import re
    since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - days * 86400))
    rows = sb("GET", "slot_history?select=slot_id,note,changed_at&changed_by=eq.gh:publish:sent-tt&note=like.*zernio:*"
                     "&changed_at=gte.%s&order=changed_at.desc&limit=300" % since) or []
    out, seen = [], set()
    for r in rows if isinstance(rows, list) else []:
        m = re.search(r"zernio:([A-Za-z0-9]+)", S(r.get("note")))
        sid = S(r.get("slot_id"))
        if m and sid and sid not in seen:
            seen.add(sid)
            out.append((sid, m.group(1)))
    return out


def ttmetrics(probe_only=False):
    """Round 71 #1 (daily 06:50 Riyadh): the TikTok numbers of Zernio's posts straight from Zernio's analytics, so they
    no longer depend on Upload-Post. TikTok's public API gives views, likes, comments and shares only - the
    first-3-seconds hold and the average watch stay with Upload-Post's reader. Writes slots.tiktok_views, the
    comment counts into ops_state tt-comments, and t2-zttmetrics. `ttmetrics probe` prints the first answers, writes
    nothing."""
    posts = zernio_tt_posts()
    done, failed, shape = {}, [], None
    for sid, pid in posts:
        code, b = _call("/analytics?" + urllib.parse.urlencode({"postId": pid}), timeout=60)
        if shape is None:
            shape = {"http": code, "keys": sorted(b.keys()) if isinstance(b, dict) else type(b).__name__,
                     "sample": json.dumps(b, ensure_ascii=False)[:700]}
            log("analytics answer shape: %s" % json.dumps(shape, ensure_ascii=False))
        if code == 202:   # Zernio still syncing the post (e.g. TikTok scheduled +90 min): next run reads it
            continue
        if code != 200:
            failed.append({"slot": sid, "http": code,
                           "error": S((b or {}).get("error") if isinstance(b, dict) else b)[:120]})
            if code in (401, 402, 403):
                break   # not open on this plan: one answer says it for all
            continue
        n = tt_numbers(b)
        if n.get("views") is None:
            failed.append({"slot": sid, "http": code, "error": "no views in the answer"})
            continue
        done[sid] = n
        time.sleep(0.4)
        if probe_only and len(done) >= 3:
            break
    log("zernio ttmetrics: %d Zernio TikTok posts, %d read, %d failed" % (len(posts), len(done), len(failed)))
    for sid, n in list(done.items())[:6]:
        log("  %s %s" % (sid, json.dumps(n)))
    if probe_only:
        return
    from state import put_state
    written = 0
    for sid, n in done.items():
        try:
            sb("PATCH", "slots?slot_id=eq." + urllib.parse.quote(sid, safe=""), body={"tiktok_views": n["views"]},
               prefer="return=minimal")
            written += 1
        except Exception as e:  # noqa: BLE001
            failed.append({"slot": sid, "error": "write: " + str(e)[:100]})
    comments = dict((sid, n["comments"]) for sid, n in done.items() if n.get("comments") is not None)
    if comments:   # merged into the counts Upload-Post's reader keeps (round 60 #3)
        try:
            rows = sb("GET", "ops_state?select=payload&state_key=eq.tt-comments") or []
            by = (json.loads(S((rows[0] if rows else {}).get("payload")) or "{}") or {}).get("by_slot") or {}
        except Exception:  # noqa: BLE001
            by = {}
        by.update(comments)
        put_state("tt-comments", "TT-COMMENTS", {"by_slot": by, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                                 "zernio": True}, writer="gh:zernio")
    verdict = "ZTT-METRICS-OK" if done and not failed else ("ZTT-METRICS-PARTIAL" if done else "ZTT-METRICS-FAIL")
    put_state("t2-zttmetrics", verdict, {
        "posts": len(posts), "read": len(done), "written": written, "failed": failed[:10], "shape": shape,
        "has_retention": False,
        "rule": "أرقام تيك توك (مشاهدات، لايكات، تعليقات، مشاركات) لفيديوهات Zernio من Zernio نفسه؛ الاحتفاظ (أول 3 ثواني ومتوسط المشاهدة) للحين من Upload-Post بس",
        "runner": "github-actions zernio.py ttmetrics (round 71 #1)"}, needs_action="no", writer="gh:zernio")


DAYS_AR = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]


def riyadh_slot(day_of_week, hour_utc):
    """Round 71 #2 - pure. Zernio's (0=Monday, UTC hour) -> (Arabic weekday, Riyadh hour)."""
    h = hour_utc + 3
    return DAYS_AR[(day_of_week + (1 if h >= 24 else 0)) % 7], h % 24


def besttime():
    """Round 71 #2 (weekly, Monday 06:05 Riyadh): Zernio's best posting hours, worked out from this account's own posts
    (average engagement per weekday and hour), per platform, in Riyadh time, next to the hours the publisher uses.
    Writes t2-besttime; changes no schedule - a clear gap comes to the owner as a proposal."""
    from state import put_state
    out, notes = {}, {}
    for plat in ("tiktok", "youtube"):
        code, b = _call("/analytics/best-time?" + urllib.parse.urlencode({"platform": plat, "source": "late"}), timeout=60)
        if code != 200 or not isinstance(b, dict):
            notes[plat] = "HTTP %d %s" % (code, json.dumps(b, ensure_ascii=False)[:160] if b else "")
            continue
        rows = []
        for s in b.get("slots") or []:
            if not isinstance(s, dict) or _num(s.get("hour")) is None or _num(s.get("day_of_week")) is None:
                continue
            day, hour = riyadh_slot(_num(s.get("day_of_week")), _num(s.get("hour")))
            eng = s.get("avg_engagement")
            rows.append({"day": day, "hour_riyadh": hour, "avg_engagement": round(float(eng), 1) if isinstance(eng, (int, float)) else None,
                         "posts": _num(s.get("post_count"))})
        rows.sort(key=lambda r: -(r["avg_engagement"] or 0))
        out[plat] = rows[:8]
    log("besttime: %s · notes %s" % (json.dumps(out, ensure_ascii=False)[:600], json.dumps(notes, ensure_ascii=False)))
    put_state("t2-besttime", "BESTTIME-OK" if any(out.values()) else "BESTTIME-UNAVAILABLE", {
        "platforms": out, "notes": notes, "our_hours": "11:00 · 13:00 · 16:00 · 19:00 أو 21:00",
        "rule": "أفضل ساعات النشر من منشورات حسابك نفسه عبر Zernio (متوسط التفاعل لكل يوم وساعة)، بتوقيت الرياض؛ ما يغير أي موعد",
        "runner": "github-actions zernio.py besttime (round 71 #2)"}, needs_action="no", writer="gh:zernio")


if __name__ == "__main__":
    act = (sys.argv[1] if len(sys.argv) > 1 else "probe").strip().lower()
    if not KEY:
        raise SystemExit("ZERNIO_API_KEY is empty")
    if act == "probe":
        probe()
    elif act == "health":
        health()
    elif act == "playlists":
        playlists()
    elif act == "besttime":   # round 71 #2
        besttime()
    elif act == "ttmetrics":   # round 71 #1
        ttmetrics(probe_only=(len(sys.argv) > 2 and sys.argv[2].strip() == "probe"))
    elif act == "post" and len(sys.argv) > 2 and sys.argv[2].strip():
        first_post(sys.argv[2].strip())
    else:
        raise SystemExit("usage: zernio.py probe | health | playlists | ttmetrics [probe] | post <slot_id>")
