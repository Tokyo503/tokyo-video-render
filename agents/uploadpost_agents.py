# -*- coding: utf-8 -*-
"""Tokyo 503 — stage 5: the three Upload-Post readers on Actions.

JOB=publog    : port of «قارئ سجل النشر» (7a9pGlXzwls5uCTu) — Upload-Post history → tiktok_url / fb_url on the slot
                (match by request_id gh-<yt|fb|tt>-<slot>-<time>, then YouTube id, then title, then the saved post URL).
JOB=ttmetrics : port of «مقاييس تيك توك» (7gWvyST4bv1HOHzB) — tiktok_views / tiktok_avg_watch / tiktok_hold3.
JOB=fbmetrics : port of «مقاييس فيسبوك» (05KKOVIkxI9yQYug) — fb_views / fb_likes.
JOB=ytpending : port of «حلّ رفع يوتيوب المعلّق» (kys0myycC35EXkwq) — published_url = pending-upload-post:<request>:
                a YouTube id → Published; Upload-Post completed without YouTube success → back to the queue with
                publish_attempts + 1 (Blocked at 3); still processing → left for the next run. Writes t2-yt-pending.
JOB=auto      : morning (before 12:00 Riyadh) = publog + ttmetrics + fbmetrics on odd days; evening = publog.
JOB=ytmetrics : port of «YouTube Metrics Importer» (52VyGJMOrcmQaEaQ), Saturday 10:30 — views / comments for every published
                YouTube video through Upload-Post post-analytics (works for videos Upload-Post did not upload, too), so no
                YouTube OAuth and no YouTube API quota. views / comments are GitHub-owned fields in the n8n sync from now on.
JOB=retire    : port of «حذف الأصل بعد البديل (-RR)» (AEJ0qcEiCBolnohz), daily 12:00 — once a -RR replacement has been
                Published for 48 h, the stock original is removed from YouTube through Upload-Post posts/unpublish (no YouTube
                OAuth). The original row stays Published without youtube_video_id, updated_by gh:publish:retired-after-rr with a
                higher version so the n8n sync pulls the cleared id instead of pushing the old one back. 404 = already gone, same
                treatment. At most 5 a day. Writes t2-retire.
Field ownership: these fields (the seven below plus views / comments) are written straight into Supabase WITHOUT touching version / updated_by;
the n8n sync treats them as GitHub-owned (never pushes over them, pulls them into n8n when they differ).
Heartbeats t2-match / t2-tiktok / t2-facebook / t2-ttmetrics / t2-fbmetrics go through the ops-state bridge.
Unknown values are left as they are (never blanked). DRY_RUN=1 (default) reads everything and writes nothing.
"""
import datetime as dt, json, os, re, time, urllib.parse
from common import get_slots, update_slot, add_history, _req, S, log, DRY_RUN, sb  # noqa: F401
from state import put_state
import meta_fb   # round 44 #1: Facebook Reel numbers straight from the Page

RIYADH = dt.timezone(dt.timedelta(hours=3))
UP = "https://api.upload-post.com/api/uploadposts/"


def up_get(path):
    key = os.environ.get("UPLOAD_POST_API_KEY", "")
    if not key:
        raise RuntimeError("UPLOAD_POST_API_KEY missing")
    code, txt = _req(UP + path, "GET", {"Authorization": "Apikey " + key, "Accept": "application/json"})
    try:
        return code, json.loads(txt) if txt.strip() else {}
    except ValueError:
        return code, {"raw": txt[:200]}


def live_slots():
    return [r for r in get_slots() if not S(r.get("slot_id")).startswith("probe-")]


# Round 113: GitHub Actions minutes. The morning auto run re-measured every post ever published (177 TikTok + 181
# Facebook = 12-15 min a day) and ytmetrics every YouTube video (6.5 min a day), although a post older than a few weeks
# hardly moves. Repository variable METRICS_FRESH_DAYS=N (unset/0 = off, every post every day as before) measures only
# posts published in the last N days, plus every post once a week on FULL_PASS_WEEKDAY (Sunday, Riyadh) so the Monday
# digest and the weekly analyzers still read fresh totals for the whole catalogue. A row with no published_at is kept.
FULL_PASS_WEEKDAY = 6   # Monday = 0


def fresh_days():
    try:
        return max(int(S(os.environ.get("METRICS_FRESH_DAYS")) or 0), 0)
    except ValueError:
        return 0


def lean(targets, label, now=None, days=None):
    """targets = [(slot_row, platform_id)] -> the ones to measure on this run. Pure apart from the log line."""
    days = fresh_days() if days is None else days
    now = now or dt.datetime.now(RIYADH)
    if not days or now.astimezone(RIYADH).weekday() == FULL_PASS_WEEKDAY:
        return targets
    cut = now - dt.timedelta(days=days)
    keep = []
    for r, pid in targets:
        try:
            ts = dt.datetime.fromisoformat(S(r.get("published_at")).replace("Z", "+00:00"))
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=dt.timezone.utc)
        except ValueError:
            keep.append((r, pid)); continue
        if ts >= cut:
            keep.append((r, pid))
    log("%s: METRICS_FRESH_DAYS=%d - measuring %d of %d (full pass on Sundays)" % (label, days, len(keep), len(targets)))
    return keep


# ---------------- publish log → tiktok_url / fb_url ----------------
def yt_key(url, vid):
    if S(vid): return S(vid)
    m = re.search(r"[?&]v=([A-Za-z0-9_-]+)", S(url))
    if m: return m.group(1)
    return S(url).split("?")[0].rstrip("/").split("/")[-1]


def ref_keys(url):
    u = S(url)
    if not u: return []
    m = re.search(r"(\d{15,})", u)
    return [u] + ([m.group(1)] if m else [])


def ig_check(every):
    """Round 31 #1: Instagram is confirmed like TikTok / Facebook. Every Reel the publisher sent in the last 30 h
    (slot_history gh:publish:sent-ig) must come back in the Upload-Post history with a link (ig_url) within 3 h.
    Writes t2-instagram, with the line the 21:30 e-mail prints."""
    now = dt.datetime.now(dt.timezone.utc)
    since = (now - dt.timedelta(hours=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    sent = sb("GET", "slot_history?select=slot_id,changed_at&changed_by=eq.gh:publish:sent-ig&changed_at=gte.%s"
                     "&order=changed_at.asc&limit=200" % since) or []
    by = dict((S(r.get("slot_id")), r) for r in every)
    seen, ok, wait, missing = set(), [], [], []
    for h in sent:
        sid = S(h.get("slot_id"))
        if not sid or sid in seen:
            continue
        seen.add(sid)
        r = by.get(sid) or {}
        at = dt.datetime.fromisoformat(S(h.get("changed_at")).replace("Z", "+00:00"))
        if at.tzinfo is None:
            at = at.replace(tzinfo=dt.timezone.utc)
        age = (now - at).total_seconds() / 3600
        item = {"slot": sid, "title": S(r.get("title_seo"))[:60], "sent_h_ago": round(age, 1), "url": S(r.get("ig_url"))}
        (ok if item["url"] else wait if age < 3 else missing).append(item)
    verdict = "IG-MISSING" if missing else ("IG-OK" if ok else "IG-IDLE")
    total = len(ok) + len(wait) + len(missing)
    if not total:
        line = "انستقرام: ما انرسل له شي آخر 30 ساعة"
    else:
        line = "انستقرام: %d من %d ريلز آخر 30 ساعة تأكد نشرها" % (len(ok), total)
        if wait:
            line += " · %d بالانتظار (أقل من 3 ساعات)" % len(wait)
        if missing:
            line += " · ما تأكد: " + "، ".join(x["title"] or x["slot"] for x in missing[:4])
    log("instagram: %s - %s" % (verdict, line))
    put_state("t2-instagram", verdict, {"confirmed": ok, "waiting": wait, "missing": missing, "digest_line": line,
              "rule": "كل ريلز ينرسل لانستقرام لازم يرجع له رابط في سجل Upload-Post خلال 3 ساعات",
              "runner": "github-actions uploadpost_agents.py (round 31)"},
              needs_action="yes" if missing else "no", writer="gh:publog")


# ---------------- round 44 #3: failed uploads ----------------
# Upload-Post writes a history row only when it actually attempts an upload, with success true/false and, on failure,
# error_message / failure_stage. A failed TikTok/Facebook/Instagram row used to be skipped (no post id) and the video
# simply never got that link (2026-09-26-0700-TT-G1, TikTok, 7 Oct). Now each failure is recorded once in slot_history,
# a TikTok failure is re-sent ONCE automatically, and t2-upfail stays red while a failed video still has no link.
FAIL_FIELD = {"tiktok": "tiktok_url", "facebook": "fb_url", "instagram": "ig_url"}


def _markers(slot_id):
    rows = sb("GET", "slot_history?select=changed_by,note&slot_id=eq." + urllib.parse.quote(slot_id, safe="")) or []
    return {S(x.get("changed_by")): S(x.get("note")) for x in rows}


def resend_tiktok(slot_id):
    import publisher as P   # its release download + Upload-Post helpers; GH_TOKEN comes from the workflow
    rows = sb("GET", "slots?select=*&slot_id=eq." + urllib.parse.quote(slot_id, safe="")) or []
    if not rows:
        return "no-slot"
    r = rows[0]
    tag, asset, err = P.release_asset(S(r.get("video_url")))
    if err:
        return "release " + err
    code, txt = P.up_post(P.tt_fields(P.texts(r), slot_id), P.download_asset(asset["id"]))
    return "RESENT" if 200 <= code < 300 and not P.up_failed(txt) else "RESEND-FAIL HTTP %d %s" % (code, txt[:120])


def handle_fails(fails, by_slot):
    open_fails, retrying = [], []
    seen = {}
    for f in fails:
        m0 = re.match(r"^gh-(?:yt|fb|tt|ig)-(.+)-\d{12}$", f["request_id"])
        k0 = ((m0.group(1) if m0 else ""), f["platform"])
        seen[k0] = seen.get(k0, 0) + 1
    for f in fails:
        m = re.match(r"^gh-(?:yt|fb|tt|ig)-(.+)-\d{12}$", f["request_id"])
        sid = m.group(1) if m else ""
        rec = by_slot.get(sid)
        if not rec or S(rec.get(FAIL_FIELD[f["platform"]])):
            continue   # unknown slot, or the link arrived after all (a later attempt worked)
        f["slot"] = sid
        got = _markers(sid)
        tag = "gh:publog:failed-" + f["platform"]
        if tag not in got:
            log("  FAILED %s upload for %s: %s (%s)" % (f["platform"], sid, f["error"], f["stage"]))
            if not DRY_RUN:
                add_history([{"slot_id": sid, "status": S(rec.get("status")), "changed_by": tag, "note": json.dumps(f, ensure_ascii=False)}])
        if f["platform"] == "tiktok" and "gh:publog:retry-tt" in got and "RESEND-" in got["gh:publog:retry-tt"]:
            f["retry"] = "earlier re-send could not be sent"   # remembered from the retry note: stays an alarm
            f["retry"] = "RESEND-" + f["retry"]
        if f["platform"] == "tiktok" and "gh:publog:retry-tt" not in got:
            if DRY_RUN:
                f["retry"] = "would re-send"
            else:
                try:
                    f["retry"] = resend_tiktok(sid)
                except Exception as e:  # noqa: BLE001
                    f["retry"] = "RESEND-ERROR " + str(e)[:120]
                add_history([{"slot_id": sid, "status": S(rec.get("status")), "changed_by": "gh:publog:retry-tt",
                              "note": json.dumps({"retry": f["retry"], "first_error": f["error"]}, ensure_ascii=False)}])
            log("  TikTok re-send for %s: %s" % (sid, f.get("retry")))
        # calm while the one re-send is on its way; an alarm only for Facebook/Instagram, a second TikTok failure,
        # or a re-send that could not even be sent
        if f["platform"] == "tiktok" and seen.get((sid, "tiktok"), 0) < 2 and not S(f.get("retry")).startswith("RESEND-"):
            retrying.append(f)
        else:
            open_fails.append(f)
    if open_fails:
        verdict, note = "UPLOAD-FAILED", "رفع فشل عند Upload-Post والفيديو ما له رابط — تيك توك انعاد إرساله مرة وفشل، أو فيسبوك/انستقرام فشل"
    elif retrying:
        verdict, note = "UPLOAD-RETRYING", "رفع تيك توك فشل مرة وانعاد إرساله تلقائياً — ننتظر نزوله"
    else:
        verdict, note = "UPFAIL-OK", "ما فيه رفع فاشل بلا رابط في آخر 20 سجل"
    put_state("t2-upfail", verdict, {"open": open_fails[:10], "retrying": retrying[:10], "note": note,
              "runner": "github-actions uploadpost_agents.py (round 44 #3)"}, needs_action="yes" if open_fails else "no", writer="gh:publog")


def run_publog():
    code, body = up_get("history?limit=20")   # the API refuses limit > 20
    if code != 200:
        raise RuntimeError("Upload-Post history -> HTTP %d: %s" % (code, json.dumps(body)[:200]))
    root = body.get("data") if isinstance(body.get("data"), dict) and "history" in body["data"] else body
    hist = root.get("history") if isinstance(root.get("history"), list) else []
    yt_by_title = {}
    for h in hist:
        if S(h.get("platform")) == "youtube" and S(h.get("platform_post_id")):
            yt_by_title.setdefault(S(h.get("post_title")), S(h.get("platform_post_id")))
    every = sorted(live_slots(), key=lambda r: S(r["slot_id"]), reverse=True)
    rows = [r for r in every if S(r.get("status")) == "Published"]
    by_slot, by_yt, by_title, by_ref = {}, {}, {}, {}
    # the request id and the saved post URL are exact, so they also match a slot whose YouTube upload is still pending
    # (Facebook/TikTok went out, YouTube failed): its links are recorded instead of being reported as unmatched
    for r in every:
        by_slot[S(r["slot_id"])] = r
        for x in ref_keys(r.get("tiktok_url")) + ref_keys(r.get("fb_url")) + ref_keys(r.get("ig_url")): by_ref.setdefault(x, r)
    for r in rows:
        by_yt.setdefault(yt_key(r.get("published_url"), r.get("youtube_video_id")), r)
        if S(r.get("title_seo")): by_title.setdefault(S(r["title_seo"]), r)
    considered = unmatched = already = 0
    unmatched_rows, written = [], {"tiktok": None, "facebook": None, "instagram": None}
    fails = []   # round 44 #3
    for h in hist:
        platform, post_id = S(h.get("platform")), S(h.get("platform_post_id"))
        if platform in FAIL_FIELD and h.get("success") is False:   # round 44 #3: an explicit failure, not a pending post
            fails.append({"platform": platform, "request_id": S(h.get("request_id")), "error": S(h.get("error_message"))[:200],
                          "stage": S(h.get("failure_stage")), "code": S(h.get("error_code")), "at": S(h.get("upload_timestamp"))})
        if platform not in ("tiktok", "facebook", "instagram") or not post_id: continue
        considered += 1
        title, post_url = S(h.get("post_title")), S(h.get("post_url"))
        m = re.match(r"^gh-(?:yt|fb|tt|ig)-(.+)-\d{12}$", S(h.get("request_id")))
        rid_slot, yt_id = (m.group(1) if m else ""), yt_by_title.get(title, "")
        rec, how = None, ""
        if rid_slot and rid_slot in by_slot: rec, how = by_slot[rid_slot], "request-id"
        elif yt_id and yt_id in by_yt: rec, how = by_yt[yt_id], "youtube-id"
        elif title in by_title: rec, how = by_title[title], "title"
        else:
            for x in ref_keys(post_url) + [post_id]:
                if x in by_ref: rec, how = by_ref[x], "post-url"; break
        if not rec:
            unmatched += 1; unmatched_rows.append({"platform": platform, "title": title, "post_url": post_url}); continue
        if how == "post-url": already += 1
        field = {"tiktok": "tiktok_url", "facebook": "fb_url", "instagram": "ig_url"}[platform]   # round 31 #1: + Instagram
        if S(rec.get(field)) or not post_url: continue
        log("  %s %s → %s (%s)" % (platform, post_url, rec["slot_id"], how))
        fields = {field: post_url}
        if platform == "instagram":
            fields["ig_post_id"] = post_id   # round 31 #2: post-analytics needs the media id, not the link
        update_slot(rec["slot_id"], fields)
        rec.update(fields)
        written[platform] = {"url": post_url, "slot": rec["slot_id"]}
    log("publog: %d history rows, %d TikTok/Facebook considered, %d unmatched, %d already written"
        % (len(hist), considered, unmatched, already))
    if written["tiktok"]:
        put_state("t2-tiktok", "TT-OK", {"gemini": "publish-tt", "github": written["tiktok"]["url"], "airtable": written["tiktok"]["slot"]}, writer="gh:publog")
    if written["facebook"]:
        put_state("t2-facebook", "FB-OK", {"gemini": "publish-fb", "github": written["facebook"]["url"], "airtable": written["facebook"]["slot"]}, writer="gh:publog")
    handle_fails(fails, by_slot)   # round 44 #3
    ig_check(every)   # round 31 #1: every Reel sent to Instagram must come back with a link
    if unmatched:
        u = unmatched_rows[-1]
        put_state("t2-match", "MATCH-FAIL", {"gemini": "publish-match", "github": u["platform"], "airtable": u["title"], "post_url": u["post_url"],
                  "unmatched": unmatched_rows[:10], "why": "لا سلوت بنفس معرّف الطلب ولا معرّف يوتيوب ولا العنوان ولا يحمل رابط المنشور — إما رُفع يدوياً من خارج الأسطول، أو العنوان تغيّر ولم يُكتب الرابط قبل ذلك"}, writer="gh:publog")
    else:
        put_state("t2-match", "MATCH-OK", {"gemini": "publish-match", "considered": considered, "unmatched": 0, "already_written": already,
                  "history_rows": len(hist), "note": "كل منشور تيك توك/فيسبوك في السجل له سلوت — بالمعرّف أو العنوان أو الرابط المحفوظ"}, writer="gh:publog")


def run_uphist():
    """round 44 #3 probe (read-only): the field names and status values of Upload-Post's last 20 history rows, so a
    failed TikTok/Facebook upload can be told apart from one that is only waiting for its scheduled time."""
    code, body = up_get("history?limit=20")
    root = body.get("data") if isinstance(body.get("data"), dict) and "history" in body["data"] else body
    hist = root.get("history") if isinstance(root.get("history"), list) else []
    log("uphist: HTTP %d, %d rows, keys: %s" % (code, len(hist), ", ".join(sorted({k for h in hist for k in h}))))
    for h in hist:
        brief = {k: (v if isinstance(v, (int, float, bool, type(None))) else str(v)[:90])
                 for k, v in h.items() if k not in ("post_title", "description", "caption", "title")}
        log("  " + json.dumps(brief, ensure_ascii=False)[:700])


# ---------------- pending YouTube uploads ----------------
YT_ID = re.compile(r"(?:youtu\.be/|watch\?v=|shorts/)([A-Za-z0-9_-]{11})")
YT_ID2 = re.compile(r'"(?:video_id|platform_post_id)"\s*:\s*"([A-Za-z0-9_-]{11})"')


def run_ytpending():
    rows = [r for r in live_slots() if S(r.get("published_url")).startswith("pending-upload-post:")]
    if not rows:
        log("ytpending: nothing pending")
        put_state("t2-yt-pending", "YT-PENDING-CLEAR", {"pending": 0}, writer="gh:yt-pending"); return
    pub, retry, wait = [], [], []
    for r in rows:
        sid = r["slot_id"]
        rid = S(r["published_url"]).split(":", 1)[1].strip()
        code, body = up_get("status?request_id=" + urllib.parse.quote(rid, safe=""))
        body = body if isinstance(body, dict) else {}
        results = body.get("results") if isinstance(body.get("results"), list) else []
        yt = next((x for x in results if S(x.get("platform")).lower() == "youtube"), None)
        txt = json.dumps(yt if yt is not None else body, ensure_ascii=False)
        m = YT_ID.search(txt) or YT_ID2.search(txt)
        vid, v = (m.group(1) if m else ""), int(float(r.get("version") or 0)) + 1
        if vid:
            log("  %s → Published https://youtu.be/%s" % (sid, vid))
            update_slot(sid, {"status": "Published", "published_url": "https://youtu.be/" + vid, "youtube_video_id": vid,
                              "published_at": dt.datetime.now(dt.timezone.utc).isoformat(), "owner": "unclaimed",
                              "updated_by": "gh:publish:yt-pending", "version": v})
            pub.append(sid)
        elif S(body.get("status")) == "completed" and (yt is None or yt.get("success") is False):
            nxt = int(float(r.get("publish_attempts") or 0)) + 1
            fields = {"published_url": "", "publish_attempts": nxt, "updated_by": "gh:publish:yt-pending:requeue", "version": v}
            if nxt >= 3:
                fields.update({"status": "Blocked", "owner": "unclaimed", "updated_by": "gh:publish:blocked-attempts"})
            log("  %s → %s (attempt %d)" % (sid, "Blocked" if nxt >= 3 else "back to the queue", nxt))
            update_slot(sid, fields)
            retry.append({"slot": sid, "attempt": nxt})
        else:
            log("  %s still processing on Upload-Post (%s, HTTP %s)" % (sid, S(body.get("status")) or "unknown", code))
            wait.append({"slot": sid, "up": S(body.get("status")) or "unknown"})
    put_state("t2-yt-pending", "YT-PENDING" if wait else "YT-PENDING-CLEAR", {"resolved": pub, "requeued": retry, "still_pending": wait,
              "runner": "github-actions uploadpost_agents.py (stage 5)",
              "note": "السلوت الذي يُحسم هنا نُشر على يوتيوب فقط — فرعا فيسبوك وتيك توك لا يُعاد إطلاقهما له. retry يعني أن Upload-Post أكمل بلا نجاح يوتيوب فرجع السلوت للطابور بعدّاد +1"},
              writer="gh:yt-pending")


# ---------------- metrics ----------------
def run_ttmetrics():
    targets = []
    for r in live_slots():
        tid = S(r.get("tiktok_url")).split("?")[0].rstrip("/").split("/")[-1]
        if re.match(r"^[0-9]{10,}$", tid): targets.append((r, tid))
    targets = lean(targets, "ttmetrics")
    measured, failed, top, written = 0, [], [], 0
    tt_comments = {}   # round 60 #3
    for i, (r, tid) in enumerate(targets):
        if i and i % 5 == 0: time.sleep(2)
        code, body = up_get("post-analytics?platform=tiktok&user=default&platform_post_id=" + urllib.parse.quote(tid))
        m = (((body.get("platforms") or {}).get("tiktok") or {}).get("post_metrics")) if isinstance(body, dict) else None
        if not isinstance(m, dict) or not isinstance(m.get("views"), (int, float)):
            failed.append(r["slot_id"]); continue
        hold3 = None
        for p in m.get("retention") or []:
            if str(p.get("second")) == "3" and isinstance(p.get("percentage"), (int, float)): hold3 = p["percentage"]; break
        avg = m.get("average_time_watched") if isinstance(m.get("average_time_watched"), (int, float)) else None
        fields = {"tiktok_views": m["views"]}
        if isinstance(m.get("comments"), (int, float)):
            tt_comments[r["slot_id"]] = int(m["comments"])   # round 60 #3: TikTok comment counts for the Monday digest
        if avg is not None: fields["tiktok_avg_watch"] = avg
        if hold3 is not None: fields["tiktok_hold3"] = hold3
        measured += 1
        update_slot(r["slot_id"], fields); written += 1
        fyp = next((x.get("percentage") for x in (m.get("impression_sources") or []) if x.get("impression_source") == "For You"), None)
        top.append({"slot": r["slot_id"], "pillar": S(r.get("pillar")), "views": m["views"], "avg": avg, "hold3": hold3, "fyp": fyp})
    top.sort(key=lambda x: x["views"], reverse=True)
    log("ttmetrics: %d posts, %d measured, %d failed" % (len(targets), measured, len(failed)))
    verdict = "TT-METRICS-DEGRADED" if measured == 0 else "TT-METRICS-OK"
    put_state("t2-ttmetrics", verdict, {"measured": measured, "written": written, "failed": failed, "top": top[:5], "store": "supabase:slots",
              "runner": "github-actions uploadpost_agents.py (stage 5)", "fields": "tiktok_views · tiktok_avg_watch (ث) · tiktok_hold3 (نسبة 0-1)"}, writer="gh:ttmetrics")
    if tt_comments:   # round 60 #3: TikTok's API never gives the comment text, only this count
        put_state("tt-comments", "TT-COMMENTS", {"by_slot": tt_comments,
                  "at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}, writer="gh:ttmetrics")


def run_fbmetrics():
    targets = []
    for r in live_slots():
        m = re.search(r"(\d{8,})/?(?:\?.*)?$", S(r.get("fb_url")))
        if m: targets.append((r, m.group(1)))
    targets = lean(targets, "fbmetrics")
    ups, failed = [], []
    for i, (r, fid) in enumerate(targets):
        if i and i % 5 == 0: time.sleep(6)
        # round 44 #1: the Page's own numbers first (reels posted directly are unknown to Upload-Post, and this also
        # gives the average watch time); Upload-Post's post-analytics stays as the fallback
        g, avg = None, None
        try:
            g = meta_fb.insights(fid)
        except Exception as e:  # noqa: BLE001
            log("  graph insights %s: %s" % (fid, str(e)[:120]))
        if g and isinstance(g.get("views"), (int, float)):
            m = {"views": g["views"], "likes": g.get("likes")}
            avg = (g.get("raw") or {}).get("post_video_avg_time_watched")
        else:
            code, body = up_get("post-analytics?platform=facebook&user=default&platform_post_id=" + urllib.parse.quote(fid))
            m = (((body.get("platforms") or {}).get("facebook") or {}).get("post_metrics")) if isinstance(body, dict) else None
        if not isinstance(m, dict) or not isinstance(m.get("views"), (int, float)):
            failed.append(r["slot_id"]); continue
        fields = {"fb_views": m["views"]}
        if isinstance(m.get("likes"), (int, float)): fields["fb_likes"] = m["likes"]
        if isinstance(avg, (int, float)): fields["fb_avg_watch_sec"] = round(avg / 1000.0, 2)
        update_slot(r["slot_id"], fields)
        ups.append({"slotId": r["slot_id"], "views": m["views"], "likes": fields.get("fb_likes")})
    log("fbmetrics: %d reels, %d measured, %d failed" % (len(targets), len(ups), len(failed)))
    put_state("t2-fbmetrics", "FB-METRICS-OK", {"fields": "fb_views · fb_likes · fb_avg_watch_sec (أرقام الصفحة نفسها من Graph API، وUpload-Post احتياط — الدور 44)",
              "measured": len(ups), "failed": failed[:20], "failed_count": len(failed),
              "top": sorted(ups, key=lambda x: x["views"], reverse=True)[:5], "runner": "github-actions uploadpost_agents.py (stage 5)"}, writer="gh:fbmetrics")


SKIP_MIN_VIEWS = 20   # dry run 2026-11-29: Reels with 0-1 views answer reels_skip_rate 0, which dragged Anime/Gaming to 0 %


def skip_summary(skips):
    """Median Instagram skip rate (% of views gone in the first 3 s) overall and per pillar; lower is better."""
    def med(v):
        v = sorted(v)
        return round((v[len(v) // 2] + v[(len(v) - 1) // 2]) / 2.0, 1) if v else None
    by = {}
    for p, v, _ in skips:
        by.setdefault(p, []).append(v)
    return {"n": len(skips), "median": med([v for _, v, _ in skips]),
            "by_pillar": dict((p, {"n": len(v), "median": med(v)}) for p, v in sorted(by.items())),
            "by_slot": dict((sid, v) for _, v, sid in skips)}


def run_igmetrics():
    """Round 31 #2: Instagram Reels views / likes through the same Upload-Post post-analytics as Facebook, by the media
    id publog saves (ig_post_id). If Upload-Post has no Instagram numbers the key says IG-METRICS-NONE and keeps the
    first answer it got, so it is plain whether Upload-Post supports it. Nothing is blanked."""
    targets = lean([(r, S(r.get("ig_post_id"))) for r in live_slots() if S(r.get("ig_post_id"))], "igmetrics")
    ups, failed, sample = [], [], None
    skips, extra_err, extra_errs = [], None, 0
    for i, (r, pid) in enumerate(targets):
        if i and i % 5 == 0: time.sleep(6)
        code, body = up_get("post-analytics?platform=instagram&user=default&platform_post_id=" + urllib.parse.quote(pid))
        m = (((body.get("platforms") or {}).get("instagram") or {}).get("post_metrics")) if isinstance(body, dict) else None
        views = None
        if isinstance(m, dict):
            views = next((m[k] for k in ("views", "plays", "video_views") if isinstance(m.get(k), (int, float))), None)
        if views is None:   # round 56 #3: Graph insights - Reels posted straight from his Meta app, or Upload-Post silent
            try:
                g = meta_fb.ig_insights(pid)
                if isinstance(g.get("views"), (int, float)):
                    m, views = dict(g.get("raw") or {}), g["views"]
            except Exception as e:  # noqa: BLE001
                log("  ig insights %s: %s" % (pid, str(e)[:120]))
        if views is None:
            failed.append(r["slot_id"])
            if sample is None:
                sample = {"slot": r["slot_id"], "http": code, "body": json.dumps(body, ensure_ascii=False)[:400]}
            continue
        fields = {"ig_views": views}
        if isinstance(m.get("likes"), (int, float)): fields["ig_likes"] = m["likes"]
        ex = meta_fb.ig_extra(pid)   # 2026-11-29 scout: Instagram's own skip rate (first 3 s), reposts, crossposted views
        if ex.get("_error"):
            extra_errs += 1
            if extra_err is None:
                extra_err = {"slot": r["slot_id"], "error": ex["_error"]}
        m = dict(m); m.update((k, v) for k, v in ex.items() if isinstance(v, (int, float)))
        # kept in t2-igmetrics, not slots (no schema change); a Reel under SKIP_MIN_VIEWS views reads 0 % and means nothing
        if isinstance(ex.get("reels_skip_rate"), (int, float)) and views >= SKIP_MIN_VIEWS:
            skips.append((S(r.get("pillar")) or "?", round(float(ex["reels_skip_rate"]), 2), r["slot_id"]))
        update_slot(r["slot_id"], fields)
        ups.append({"slotId": r["slot_id"], "views": views, "likes": fields.get("ig_likes"),
                    "metrics": dict((k, m[k]) for k in sorted(m) if isinstance(m[k], (int, float)))})   # round 34 #2: reach, impressions... too
    verdict = "IG-METRICS-OK" if ups or not targets else "IG-METRICS-NONE"
    sk = skip_summary(skips)
    log("igmetrics skip rate: %d reels, median %s, by pillar %s, %d reels with a refused metric%s" % (
        sk["n"], sk["median"], json.dumps(sk["by_pillar"]), extra_errs,
        (" - first: %s" % json.dumps(extra_err, ensure_ascii=False)) if extra_err else ""))
    log("igmetrics: %s - %d reels, %d measured, %d failed%s" % (verdict, len(targets), len(ups), len(failed),
        (" - first failure %s" % json.dumps(sample, ensure_ascii=False)) if sample else ""))
    put_state("t2-igmetrics", verdict, {"fields": "ig_views · ig_likes (Upload-Post post-analytics)", "measured": len(ups),
              "failed": failed[:20], "failed_count": len(failed), "first_failure": sample,
              "skip_rate": sk, "skip_error": extra_err,
              "top": sorted(ups, key=lambda x: x["views"], reverse=True)[:20],
              "runner": "github-actions uploadpost_agents.py (round 31)"}, needs_action="no", writer="gh:igmetrics")


def run_ytmetrics():
    targets = []
    for r in live_slots():
        url = S(r.get("published_url"))
        if not url or url.startswith(("pending-", "probe-")):
            continue
        if RETIRED in S(r.get("updated_by")) or S(r.get("production_brief")).startswith("حُذف من يوتيوب"):
            continue   # the stock original was removed after its -RR replacement — nothing left to measure
        vid = yt_key(url, r.get("youtube_video_id"))
        if re.match(r"^[A-Za-z0-9_-]{11}$", vid):
            targets.append((r, vid))
    targets = lean(targets, "ytmetrics")
    ups, failed = [], []
    for i, (r, vid) in enumerate(targets):
        if i and i % 5 == 0: time.sleep(6)   # Upload-Post allows 60 requests a minute
        code, body = up_get("post-analytics?platform=youtube&user=default&platform_post_id=" + urllib.parse.quote(vid))
        m = (((body.get("platforms") or {}).get("youtube") or {}).get("post_metrics")) if isinstance(body, dict) else None
        if not isinstance(m, dict) or not isinstance(m.get("views"), (int, float)):
            failed.append(r["slot_id"]); continue
        fields = {"views": m["views"]}
        if isinstance(m.get("comments"), (int, float)): fields["comments"] = m["comments"]
        prev = r.get("views")
        update_slot(r["slot_id"], fields)
        ups.append({"slot": r["slot_id"], "pillar": S(r.get("pillar")), "views": m["views"], "likes": m.get("likes"),
                    "delta": (m["views"] - float(prev)) if prev not in (None, "") else None})
    log("ytmetrics: %d published videos, %d measured, %d failed" % (len(targets), len(ups), len(failed)))
    verdict = "YT-METRICS-OK" if ups else ("YT-METRICS-EMPTY" if not targets else "YT-METRICS-UNREACHABLE")
    put_state("t2-youtube", verdict, {"reachable": bool(ups) or not targets, "requested": len(targets), "matched": len(ups),
              "missing": failed[:10], "store": "supabase:slots", "snapshot": sorted(ups, key=lambda x: -x["views"]),
              "source": "Upload-Post post-analytics — بلا صلاحية يوتيوب ولا حصة YouTube API",
              "runner": "github-actions uploadpost_agents.py (stage 5)"}, writer="gh:ytmetrics")


# ---------------- retire the stock original after its -RR replacement ----------------
RETIRED = "retired-after-rr"


def up_post(path, body):
    key = os.environ.get("UPLOAD_POST_API_KEY", "")
    if not key:
        raise RuntimeError("UPLOAD_POST_API_KEY missing")
    code, txt = _req(UP + path, "POST", {"Authorization": "Apikey " + key, "Content-Type": "application/json", "Accept": "application/json"}, body)
    try:
        return code, json.loads(txt) if txt.strip() else {}
    except ValueError:
        return code, {"raw": txt[:200]}


def parse_ts(v):
    try:
        t = dt.datetime.fromisoformat(S(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def run_retire():
    rows = live_slots()
    by_id = {S(r["slot_id"]): r for r in rows}
    cut = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=48)
    picks = []
    for rr in rows:
        sid = S(rr["slot_id"])
        if not sid.endswith("-RR") or S(rr.get("status")) != "Published" or not S(rr.get("youtube_video_id")):
            continue
        pub = parse_ts(rr.get("published_at"))
        if not pub or pub > cut:
            continue
        orig = by_id.get(sid[:-3])
        if not orig or S(orig.get("status")) != "Published" or not S(orig.get("youtube_video_id")) or RETIRED in S(orig.get("updated_by")):
            continue
        picks.append((orig, rr))
    retired, failed = [], []
    for orig, rr in picks[:5]:
        vid, oid = S(orig["youtube_video_id"]), S(orig["slot_id"])
        if DRY_RUN:
            log("  [dry-run] would remove YouTube %s (%s) — replaced by %s" % (vid, oid, rr["slot_id"]))
            retired.append({"slot": oid, "video": vid, "replacement": rr["slot_id"], "http": None}); continue
        code, body = up_post("posts/unpublish", {"platform": "youtube", "user": "default", "post_id": vid})
        if not (200 <= code < 300 or code == 404):
            log("  %s: unpublish %s → HTTP %s %s" % (oid, vid, code, json.dumps(body, ensure_ascii=False)[:160]))
            failed.append({"slot": oid, "video": vid, "http": code, "error": json.dumps(body, ensure_ascii=False)[:200]}); continue
        note = "حُذف من يوتيوب بعد نشر البديل %s (%s)%s" % (rr["slot_id"], S(rr.get("published_url")), " — كان محذوفاً أصلاً" if code == 404 else "")
        v = int(float(orig.get("version") or 0)) + 1
        update_slot(oid, {"youtube_video_id": "", "production_brief": note, "updated_by": "gh:publish:" + RETIRED, "version": v})
        add_history([{"slot_id": oid, "status": "Published", "changed_by": "gh:publish:" + RETIRED, "note": note}])
        log("  %s: YouTube %s removed (HTTP %s), replaced by %s" % (oid, vid, code, rr["slot_id"]))
        retired.append({"slot": oid, "video": vid, "replacement": rr["slot_id"], "http": code})
    log("retire: %d eligible, %d retired, %d failed" % (len(picks), len(retired), len(failed)))
    verdict = "RETIRE-FAIL" if failed and not retired else "RETIRE-OK"
    put_state("t2-retire", verdict, {"eligible": len(picks), "retired": [x["slot"] for x in retired], "details": retired, "failed": failed,
              "limit": 5, "rule": "بديل -RR منشور من 48 ساعة ← أصله بالستوك يُحذف من يوتيوب ويبقى صفه Published بلا معرّف فيديو",
              "via": "Upload-Post posts/unpublish — بلا صلاحية يوتيوب", "runner": "github-actions uploadpost_agents.py (stage 5)"},
              needs_action="yes" if failed else "no", writer="gh:retire")


IG_GATE_SINCE = "2026-10-14T03:00:00Z"   # his Meta app took Instagram over on 2026-10-14 (round 56 #3)


def gate_decision(readings, current, reverted):
    """Round 60 #1 - pure. readings: one per Reel (its first read 24 h+ after sending), oldest first:
    {slot, nth (its place that Riyadh day), meta (sent by his Meta app), reach}. Returns (Reels a day, reason).
    One a day goes to two once the last three Meta-app Reels all reached people; two goes back to one (for good) as soon
    as a day's second Reel reaches nobody - the 4-5 Oct pattern round 34 #2 was built on."""
    meta = [r for r in readings if r.get("meta") and isinstance(r.get("reach"), (int, float))]
    if current >= 2:
        bad = [r for r in meta if int(r.get("nth") or 1) >= 2 and r["reach"] == 0]
        if bad:
            return 1, "ريل اليوم الثاني (%s) ما وصل لأحد، فرجعنا لريل واحد باليوم" % bad[-1]["slot"]
        return 2, ""
    if reverted:
        return 1, ""
    last3 = meta[-3:]
    if len(last3) == 3 and all(r["reach"] > 0 for r in last3):
        return 2, "آخر 3 ريلات من تطبيقك كلها وصلت (%s حساب)، فصار ريلين باليوم" % "، ".join(str(int(r["reach"])) for r in last3)
    return 1, ""


def ig_gate(items):
    """Round 60 #1: keeps each Meta-app Reel's first 24 h+ reach (ops_state ig-gate) and moves publish_config ig_per_day
    by gate_decision. Never raises."""
    try:
        rows = sb("GET", "ops_state?select=payload&state_key=eq.ig-gate") or []
        st = json.loads(S((rows[0] if rows else {}).get("payload")) or "{}") or {}
        readings = dict((S(r.get("slot")), r) for r in (st.get("reels") or []) if isinstance(r, dict) and S(r.get("slot")))
        hist = sb("GET", "slot_history?select=slot_id,changed_at,note&changed_by=eq.gh:publish:sent-ig&changed_at=gte.%s"
                         "&order=changed_at.asc&limit=300" % IG_GATE_SINCE) or []
        place, per_day = {}, {}
        for h in hist if isinstance(hist, list) else []:
            at = parse_ts(h.get("changed_at"))
            if at is None:
                continue
            day = at.astimezone(RIYADH).date().isoformat()
            per_day[day] = per_day.get(day, 0) + 1
            place[S(h.get("slot_id"))] = (day, per_day[day], "meta-graph" in S(h.get("note")), at)
        for it in items:
            sid = S(it.get("slot"))
            if sid in readings or sid not in place or not isinstance(it.get("reach"), (int, float)):
                continue
            day, k, meta, at = place[sid]
            readings[sid] = {"slot": sid, "at": at.strftime("%Y-%m-%dT%H:%M:%SZ"), "day": day, "nth": k, "meta": meta,
                             "reach": it["reach"], "hours": it.get("hours")}
        ordered = sorted(readings.values(), key=lambda r: S(r.get("at")))[-40:]
        cur = sb("GET", "publish_config?select=value&key=eq.ig_per_day") or []
        current = 2 if S((cur[0] if cur else {}).get("value")) == "2" else 1
        new, why = gate_decision(ordered, current, bool(st.get("reverted")))
        reverted = bool(st.get("reverted")) or (current == 2 and new == 1)
        if new != current and not DRY_RUN:
            sb("POST", "publish_config?on_conflict=key", body={"key": "ig_per_day", "value": str(new),
               "note": "round 60 #1 Instagram reach gate: " + why}, prefer="resolution=merge-duplicates,return=minimal")
        log("ig gate: %d Reels on record, %d a day -> %d %s" % (len(ordered), current, new, why))
        put_state("ig-gate", "IG-GATE-%d" % new, {
            "per_day": new, "reverted": reverted, "changed": why or S(st.get("changed")), "reels": ordered,
            "rule": "ريل واحد باليوم يصير ريلين إذا آخر 3 ريلات من تطبيقك وصلت كلها، ويرجع واحد للأبد إذا ريل اليوم الثاني ما وصل لأحد",
            "runner": "github-actions uploadpost_agents.py igreach (round 60 #1)"}, needs_action="no", writer="gh:igreach")
        return ordered   # round 70 #1: the record feeds the zero-reach streak and the evening test
    except Exception as e:  # noqa: BLE001
        log("ig gate skipped: %s" % str(e)[:200])
        return []


ZERO_STREAK = 5   # round 70 #1
ZERO_REACH_MAX = 5   # weekly #9 (2026-11-02, approved by the owner): a Reel that reached 5 accounts or fewer counts as
# reaching nobody - on 2026-10-30 one Reel reached 1 account, which broke a run of five dead Reels, so no alarm fired


def _dead(v):
    """Weekly #9 - pure. True when a reach reading is a number at or under ZERO_REACH_MAX."""
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v <= ZERO_REACH_MAX


def zero_streak(readings, items):
    """Round 70 #1 - pure. How many Reels in a row, newest last, reached nobody (a fresher read in items wins)."""
    fresh = dict((S(i.get("slot")), i.get("reach")) for i in items or [])
    n = 0
    for r in reversed(readings or []):
        if _dead(fresh.get(S(r.get("slot")), r.get("reach"))):
            n += 1
        else:
            break
    return n


IG_AB_FROM = "2026-10-24"   # round 87 #4: Reels before this went out while his Meta app was unpublished


def time_test(readings, since=IG_AB_FROM):
    """Round 70 #2 - pure. Each recorded Reel's reach by the Riyadh hour it went out: evening (18:00 on) or earlier."""
    out = {"evening": [], "day": []}
    for r in readings or []:
        t = parse_ts(r.get("at"))
        if t is None or not isinstance(r.get("reach"), (int, float)):
            continue
        t = t.astimezone(RIYADH)
        if t.date().isoformat() < since:   # round 87 #4
            continue
        out["evening" if t.hour >= 18 else "day"].append({"slot": S(r.get("slot")), "reach": r.get("reach"),
                                                          "at": t.strftime("%m-%d %H:%M")})
    return out


def reach_verdict(items):
    """Round 57 #2 - pure. items: [{slot, method, hours, reach, views}] for Reels sent 24-60 h ago."""
    zero = [i for i in items if _dead(i.get("reach"))]
    return ("IG-ZERO-REACH" if zero else ("IG-REACH-OK" if items else "IG-REACH-IDLE")), zero


def run_igreach():
    """Round 57 #2: in the week to 2026-10-14 five of the last seven Instagram Reels reached exactly nobody (0 views,
    0 accounts). Every Reel sent 24-60 h ago is read from Instagram itself (Graph insights through his Meta app); one
    that still reached 0 accounts makes t2-igreach red, naming how it went out (his Meta app or Upload-Post), so the two
    ways can be told apart. Never raises: the other upload-post jobs run after it."""
    try:
        now = dt.datetime.now(dt.timezone.utc)
        since = (now - dt.timedelta(hours=60)).strftime("%Y-%m-%dT%H:%M:%SZ")
        sent = sb("GET", "slot_history?select=slot_id,changed_at,note&changed_by=eq.gh:publish:sent-ig&changed_at=gte.%s"
                         "&order=changed_at.asc&limit=50" % since) or []
        items, waiting, no_id = [], 0, []
        for h in sent if isinstance(sent, list) else []:
            sid = S(h.get("slot_id"))
            at = dt.datetime.fromisoformat(S(h.get("changed_at")).replace("Z", "+00:00"))
            at = at if at.tzinfo else at.replace(tzinfo=dt.timezone.utc)
            hours = (now - at).total_seconds() / 3600
            if hours < 24:
                waiting += 1
                continue
            row = (sb("GET", "slots?select=slot_id,title_seo,ig_post_id&slot_id=eq." + urllib.parse.quote(sid, safe="")) or [{}])[0]
            pid = S(row.get("ig_post_id"))
            method = "تطبيقك" if "meta-graph" in S(h.get("note")) else "Upload-Post"
            if not pid:
                no_id.append(sid)
                continue
            g = meta_fb.ig_insights(pid)
            raw = g.get("raw") or {}
            items.append({"slot": sid, "title": S(row.get("title_seo"))[:60], "method": method, "hours": round(hours),
                          "reach": raw.get("reach"), "views": raw.get("views")})
        verdict, zero = reach_verdict(items)
        readings = ig_gate(items) or []   # round 60 #1 · round 70 #1: its record of every Reel's reach, oldest first
        streak = zero_streak(readings, items)
        alarm = streak >= ZERO_STREAK
        if zero and not alarm:
            verdict = "IG-REACH-MIXED"   # round 70 #1: a Reel at 0 is normal for this account (status page clean, 2026-10-16)
        payload = {"checked": items, "waiting_under_24h": waiting, "no_media_id": no_id[:10], "zero_streak": streak,
                   "time_test": time_test(readings),
                   "rule": "كل ريل انستقرام عمره 24-60 ساعة يُقرأ وصوله من انستقرام نفسه؛ الإنذار بس إذا %d ريلات ورا بعض وصلت %d حسابات أو أقل (حالة الحساب كانت سليمة 16 أكتوبر)" % (ZERO_STREAK, ZERO_REACH_MAX),
                   "runner": "github-actions uploadpost_agents.py igreach (round 57 #2 · round 70)"}
        if alarm:
            payload["fix"] = ("آخر %d ريلات ورا بعض ما وصلت لأكثر من %d حسابات بعد يوم كامل. افتح انستقرام ← الإعدادات ← «حالة الحساب» وصوّرها لـClaude." % (streak, ZERO_REACH_MAX))
        log("igreach: %s - %d checked, %d zero, zero streak %d, %d under 24 h" % (verdict, len(items), len(zero), streak, waiting))
        put_state("t2-igreach", verdict, payload, needs_action="yes" if alarm else "no", writer="gh:igreach")
    except Exception as e:  # noqa: BLE001
        log("igreach skipped: %s" % str(e)[:200])


if __name__ == "__main__":
    job = S(os.environ.get("JOB")) or "auto"
    now = dt.datetime.now(RIYADH)
    log("uploadpost job=%s dry_run=%s (Riyadh %s)" % (job, DRY_RUN, now.strftime("%Y-%m-%d %H:%M")))
    if job == "auto":
        # round 90 #1: Facebook numbers every morning (was odd days) - the Reel re-post gate and t2-fbreach read them
        jobs = ["publog", "ttmetrics", "fbmetrics"] + (["igmetrics"] if now.day % 2 == 1 else []) if now.hour < 12 else ["publog"]
        jobs.insert(0, "igreach")   # round 57 #2: never raises, so it can go first
    elif job == "all":
        jobs = ["publog", "ttmetrics", "fbmetrics", "igmetrics", "ytpending", "ytmetrics", "retire"]
    else:
        jobs = [job]
    for j in jobs:
        {"publog": run_publog, "ttmetrics": run_ttmetrics, "fbmetrics": run_fbmetrics, "igmetrics": run_igmetrics, "ytpending": run_ytpending,
         "ytmetrics": run_ytmetrics, "retire": run_retire, "uphist": run_uphist, "igreach": run_igreach}[j]()
