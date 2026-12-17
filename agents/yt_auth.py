# -*- coding: utf-8 -*-
"""Tokyo 503 — one-time YouTube sign-in for the GitHub agents (round 23 #8).

Google's device flow (OAuth for TVs and limited-input devices): no redirect page and no long code to copy back.
The job asks Google for a short user code and stores it with the link in the private ops-state bucket at
yt-auth/pending.json so it can be relayed to the owner, then polls until he approves at google.com/device with the
channel's Google account. The refresh token is never printed: once it is proven — channels.list mine=true must
return the expected channel (EXPECT_CHANNEL, default @tokyo_503) and a 7-day YouTube Analytics query is tried —
it goes straight into Supabase Vault as `yt_refresh_token` (management API, SUPABASE_ACCESS_TOKEN).
yt-auth/result.json records the channel and the checks, never the token. A wrong channel stores nothing.
Needs repo secrets YT_CLIENT_ID / YT_CLIENT_SECRET from his own Google Cloud OAuth client
(type "TVs and Limited Input devices"; app published "In production" so the token does not expire after 7 days).
Scope: youtube (device flow allows only youtube / youtube.readonly; YouTube Analytics accepts youtube).
"""
import datetime as dt, json, os, re, sys, time, urllib.error, urllib.parse, urllib.request
from common import SUPABASE_URL, S, log

CID = os.environ.get("YT_CLIENT_ID", "").strip()
CSEC = os.environ.get("YT_CLIENT_SECRET", "").strip()
SB_KEY = os.environ.get("SUPABASE_SERVICE_KEY", "").strip()
SB_PAT = os.environ.get("SUPABASE_ACCESS_TOKEN", "").strip()
EXPECT = (os.environ.get("EXPECT_CHANNEL", "") or "@tokyo_503").strip().lower()
REF = "ghornzlhvqnzbijagvwy"
SCOPE = "https://www.googleapis.com/auth/youtube"
FORM = {"Content-Type": "application/x-www-form-urlencoded"}
RIYADH = dt.timezone(dt.timedelta(hours=3))


def now():
    return dt.datetime.now(RIYADH).strftime("%Y-%m-%d %H:%M")


def http(url, method="GET", headers=None, data=None):
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception as e:  # network
        return 0, str(e)


def jload(txt):
    try:
        v = json.loads(txt or "{}")
        return v if isinstance(v, dict) else {}
    except ValueError:
        return {}


def put_obj(path, obj):
    h = {"apikey": SB_KEY, "Authorization": "Bearer " + SB_KEY, "Content-Type": "application/json",
         "x-upsert": "true", "cache-control": "max-age=0"}
    code, txt = http(SUPABASE_URL + "/storage/v1/object/ops-state/" + path, "POST", h,
                     json.dumps(obj, ensure_ascii=False).encode("utf-8"))
    if code >= 300 or code == 0:
        log("storage write %s -> HTTP %d %s" % (path, code, S(txt)[:150]))


def fail(status, msg, extra=None):
    out = {"status": status, "error": msg, "at": now()}
    out.update(extra or {})
    put_obj("yt-auth/result.json", out)
    put_obj("yt-auth/pending.json", {"status": status, "at": now()})
    log("YT-AUTH %s: %s" % (status, msg))
    sys.exit(1)


def main():
    global CID, CSEC
    if not (CID and CSEC):
        fail("NO-CLIENT", "repo secrets YT_CLIENT_ID / YT_CLIENT_SECRET are missing")
    def shape(v):
        return '%d chars, %s' % (len(v), 'client-id shape' if v.endswith('.apps.googleusercontent.com') else ('secret shape' if v.startswith('GOCSPX') else 'unknown shape'))
    if CID.startswith('GOCSPX') and CSEC.endswith('.apps.googleusercontent.com'):
        CID, CSEC = CSEC, CID
        log('YT_CLIENT_ID and YT_CLIENT_SECRET were pasted the other way round: using them swapped')
    if not CID.endswith('.apps.googleusercontent.com'):
        fail('BAD-CLIENT-ID', 'YT_CLIENT_ID field: %s; YT_CLIENT_SECRET field: %s' % (shape(CID), shape(CSEC)))
    log('client id shape OK (%d chars); secret %s' % (len(CID), 'starts GOCSPX-' if CSEC.startswith('GOCSPX-') else 'has an unusual shape (%d chars)' % len(CSEC)))
    if not (SB_KEY and SB_PAT):
        fail("NO-SUPABASE", "SUPABASE_SERVICE_KEY / SUPABASE_ACCESS_TOKEN missing")

    code, txt = http("https://oauth2.googleapis.com/device/code", "POST", FORM,
                     urllib.parse.urlencode({"client_id": CID, "scope": SCOPE}).encode())
    d = jload(txt)
    for _ in range(8):  # a brand-new OAuth client can take minutes to reach Google's servers: retry invalid_client for up to ~8 min
        if not (code == 401 and 'invalid_client' in txt):
            break
        log('Google does not know this client yet (invalid_client), retrying in 60 s')
        time.sleep(60)
        code, txt = http('https://oauth2.googleapis.com/device/code', 'POST', FORM,
                         urllib.parse.urlencode({'client_id': CID, 'scope': SCOPE}).encode())
        d = jload(txt)
    if code != 200 or not d.get("device_code"):
        fail("DEVICE-CODE-FAIL", "HTTP %d: %s" % (code, S(txt)[:300]))
    link = S(d.get("verification_url") or d.get("verification_uri"))
    ucode = S(d.get("user_code"))
    interval = int(d.get("interval") or 5)
    expires = int(d.get("expires_in") or 1800)
    until = (dt.datetime.now(RIYADH) + dt.timedelta(seconds=expires)).strftime("%H:%M")
    put_obj("yt-auth/pending.json", {"status": "WAITING", "link": link, "code": ucode, "valid_until": until, "at": now()})
    log("OPEN %s  CODE %s  (valid until %s Riyadh)" % (link, ucode, until))
    summ = os.environ.get("GITHUB_STEP_SUMMARY")
    if summ:
        with open(summ, "a", encoding="utf-8") as f:
            f.write("## YouTube sign-in\n\nOpen %s and type **%s** (valid until %s).\n" % (link, ucode, until))

    deadline = time.time() + expires
    tok = {}
    while time.time() < deadline:
        time.sleep(interval)
        code, txt = http("https://oauth2.googleapis.com/token", "POST", FORM, urllib.parse.urlencode({
            "client_id": CID, "client_secret": CSEC, "device_code": d["device_code"],
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code"}).encode())
        j = jload(txt)
        if code == 200 and j.get("refresh_token"):
            tok = j
            break
        err = S(j.get("error"))
        if err == "authorization_pending":
            continue
        if err == "slow_down":
            interval += 5
            continue
        fail("DENIED" if err == "access_denied" else "TOKEN-FAIL", "HTTP %d %s" % (code, err or S(txt)[:200]))
    if not tok:
        fail("EXPIRED", "nobody approved within %d min" % (expires // 60))

    rt, at = S(tok["refresh_token"]), S(tok.get("access_token"))
    print("::add-mask::" + rt)
    if at:
        print("::add-mask::" + at)
    auth = {"Authorization": "Bearer " + at}

    code, txt = http("https://www.googleapis.com/youtube/v3/channels?part=snippet&mine=true", "GET", auth)
    items = jload(txt).get("items") or []
    if code != 200 or not items:
        fail("NO-CHANNEL", "channels.list HTTP %d: %s" % (code, S(txt)[:200]))
    sn = items[0].get("snippet") or {}
    ch = {"channel_id": S(items[0].get("id")), "channel_title": S(sn.get("title")), "handle": S(sn.get("customUrl"))}
    log("signed in as channel %s (%s, %s)" % (ch["channel_title"], ch["handle"], ch["channel_id"]))
    if ch["handle"].lower() != EXPECT:
        fail("WRONG-CHANNEL", "approved for %s, expected %s — nothing stored; run again and pick the channel's account" % (ch["handle"] or ch["channel_title"], EXPECT), ch)

    end = dt.date.today()
    start = end - dt.timedelta(days=7)
    code2, txt2 = http("https://youtubeanalytics.googleapis.com/v2/reports?ids=channel%3D%3DMINE&startDate=" + start.isoformat()
                       + "&endDate=" + end.isoformat() + "&metrics=views", "GET", auth)
    analytics_ok = code2 == 200
    log("YouTube Analytics test: HTTP %d%s" % (code2, "" if analytics_ok else " " + S(txt2)[:200]))

    if not re.match(r"^[A-Za-z0-9/_.\-]+$", rt):
        fail("TOKEN-FORMAT", "unexpected refresh-token characters — not stored", ch)
    sql = ("do $$ declare sid uuid; begin select id into sid from vault.secrets where name = 'yt_refresh_token'; "
           "if sid is null then perform vault.create_secret('%s', 'yt_refresh_token', 'YouTube OAuth refresh token, own Google app (round 23)'); "
           "else perform vault.update_secret(sid, '%s'); end if; end $$;") % (rt, rt)
    code3, txt3 = http("https://api.supabase.com/v1/projects/%s/database/query" % REF, "POST",
                       {"Authorization": "Bearer " + SB_PAT, "Content-Type": "application/json"},
                       json.dumps({"query": sql}).encode())
    if code3 >= 300 or code3 == 0:
        fail("VAULT-FAIL", "Supabase Vault write HTTP %d" % code3, ch)

    res = {"status": "OK", "analytics_ok": analytics_ok, "analytics_http": code2, "scope": S(tok.get("scope")),
           "vault_secret": "yt_refresh_token", "at": now()}
    res.update(ch)
    put_obj("yt-auth/result.json", res)
    put_obj("yt-auth/pending.json", {"status": "DONE", "at": now()})
    log("YT-AUTH OK — token stored in Supabase Vault as yt_refresh_token (analytics %s)" % ("OK" if analytics_ok else "NOT OK"))


if __name__ == "__main__":
    main()
