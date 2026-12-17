# -*- coding: utf-8 -*-
"""Tokyo 503 - round 36: the weekly scout.

Standing rule from the owner (2026-10-06, «ثبت قاعدة بحث كل اسبوع عن اضافات تفيدني في مشروع انتاج المحتوى»).
Once a week Gemini, grounded on Google Search, looks for news from the last ~10 days that could help this pipeline:
price changes and retirements of the tools the fleet already uses (these come first, as warnings), new platform
features an automated publisher can use, cheaper or better models, and Gulf audience moments for the writer.
Every item must carry a web source; items without one are dropped, and a source whose site never appeared in the
search results is marked unconfirmed. The result goes to ops_state `t2-scout` (Claude reads it when the next round
is drawn up) and to one e-mail. This agent changes nothing in the fleet.
Manual runs are dry (print only) unless dry_run=0.
"""
import datetime as dt, json, os, re, urllib.error, urllib.parse, urllib.request
from common import _gpost, _count_gemini, _req, sb, S, log, DRY_RUN
import claude_llm   # round 45 #5
from state import put_state, read_state

URL = "https://generativelanguage.googleapis.com/v1beta/models/gemini-3-flash-preview:generateContent?key="
MAX_AGE_DAYS = 21
# round 37 #5: one grounded search per category - a single combined search left one checkable item (2026-10-06)
FOCUS = ["warnings about the exact tools above: prices, quotas, shutdown dates, breaking changes.",
         "new features of YouTube Shorts, TikTok, Instagram Reels or Facebook Reels.",
         "new or cheaper models and tools for this pipeline: Arabic Gulf TTS, image or short video generation, captions, retention analysis.",
         "Gulf / Saudi moments in the next two weeks: game or anime releases, events in Riyadh, the planting season."]
DEBUG = {}
UA = "Mozilla/5.0 (compatible; tokyo503-scout/1.0)"
# round 38: GameSpot and similar news sites answer a bot with 403 - one retry as an ordinary browser
BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0 Safari/537.36"
WEAK = ("youtube.com", "youtu.be", "tiktok.com", "instagram.com", "facebook.com", "x.com", "twitter.com", "reddit.com")   # opinions, not sources
IMAGE = re.compile(r"(?i)(/_next/image|\.(jpe?g|png|gif|webp)(\?|$))")

PROMPT = """You are the weekly scout for "Tokyo", an automated faceless short-form video channel in Arabic (Gulf
dialect) for a Gulf audience aged 16-35. Today is {today}.

The channel and its stack:
- Pillars: Gaming 40% (PS5/PC strategy and story games), Anime 35%, Home gardening 25% (Riyadh climate, balcony and
  indoor plants). Four vertical videos a day, about 23 seconds each, 1080x1920.
- GitHub Actions (private repo, Free plan plus paid overage, ubuntu-slim runners for light jobs) and Supabase (free
  tier, pg_cron as the scheduler).
- Text and voice: Gemini API, prepaid (gemini-3-flash-preview for the approver and as fallback; Gemini TTS voices Puck
  for Anime/Gaming and Kore for Gardening, with a gemini-3.8 flash TTS model as automatic fallback).
- Text: Claude API on credit the owner buys in the Anthropic Console (his Claude plan is Pro since 2026-10-23, so there is
  no monthly Max credit any more): Claude writes all scripts, Opus 5.5 the weekly learning brief and the second review,
  Haiku 5.5 the light jobs, and this scout runs on Sonnet 5.5 with web search; Gemini is the automatic fallback.
- Images: FLUX [schnell] on fal.ai, three stills per video, Gemini image models as fallback.
- Render: ffmpeg with a camera push-in on the first scene, faster-whisper small for word-timed karaoke captions.
- Publishing: Zernio API to YouTube Shorts and TikTok; the owner's own Meta app (Graph API) to Facebook Reels and
  Instagram Reels; Upload-Post stays on its free plan (since 2026-10-24) only for TikTok retention analytics; YouTube
  Data API through the owner's own OAuth app for metrics and titles; data in Supabase, jobs on GitHub Actions; notes go
  to an Obsidian vault.
- Rules: the owner works only from his phone and cannot do manual technical steps; the whole stack costs about
  35-50 USD a month and he wants it lower; no unofficial scrapers or anything against platform terms; never use
  copyrighted anime or game footage (AI-generated visuals only). Kwai has no upload API.
- Current problems: TikTok stops at about 150 views per video (only ~20% of viewers pass the first 3 seconds),
  YouTube Shorts get about 20 views per video and mostly from search, Gardening is the weakest pillar.

Use web search. Report only things published or announced in the last 10 days, and only if you found a concrete
source page for them. Look for, in this order:
1. Warnings: price changes, quota changes, retirements or breaking changes of the exact tools above (Gemini model
   or TTS pricing and shutdown dates, Claude API pricing or the Max-plan API credit, fal.ai or FLUX pricing, Upload-Post, GitHub Actions pricing or runners,
   Supabase free tier, YouTube / TikTok / Instagram / Facebook API changes).
2. New features of YouTube Shorts, TikTok, Instagram Reels or Facebook Reels that matter for reach or that an
   automated publisher can set through an API.
3. New or cheaper models and tools usable from GitHub Actions or an HTTP API that would improve this pipeline:
   Arabic TTS (Gulf dialect), image or short video generation, captions, hook and retention analysis.
4. Gulf / Saudi moments in the next two weeks the writer can use: game or anime releases, events in Riyadh, the
   planting season.
Skip rumors, anything older than 10 days, anything that needs a person to click in a web page every time, scrapers,
and anything that breaks platform terms.

Return ONLY a JSON object, no markdown fence:
{{"warnings": [ITEM, ...], "items": [ITEM, ...]}}
ITEM = {{"title": "short title in Arabic", "what": "one Arabic sentence: what changed",
  "why": "one Arabic sentence: why it helps or hurts THIS channel", "cost": "Arabic, e.g. ببلاش / حوالي 2$ بالشهر / غير معروف",
  "effort": "Claude" if it can be wired with code alone or "the owner" if the owner must do one step himself,
  (round 94 #4: before writing "the owner", check whether it is reachable through an account the fleet already has - fal.ai
  (search "fal.ai" plus the model name; any model hosted there runs on our key), the Gemini API, the Claude API, Zernio,
  his Meta app, Upload-Post, GitHub Actions or Supabase. If it is, write "Claude". "the owner" only for a new signup, a
  payment, or a click he must make in a console.)
  "date": "YYYY-MM-DD it was announced", "url": "the source page",
  "keyword": "a short exact phrase that appears on that page, e.g. the product, model or game name"}}
Every "url" must be a page you actually opened in the Google Search results - copy it, never build or guess one,
never an image link. At most 3 warnings and 6 items, the most useful first. Write the Arabic plainly, in a light Gulf tone.
Do not repeat these items from earlier weeks: {seen}
If nothing qualifies, return {{"warnings": [], "items": []}}."""


def previous():
    rows = sb("GET", "ops_state?state_key=eq.t2-scout&select=payload") or []
    try:
        old = json.loads(S(rows[0].get("payload"))) if rows else {}
    except ValueError:
        old = {}
    return [S(t) for t in (old.get("seen") or [])][-40:]


def gemini_targets(env=None):
    """[(url, label)] in the order to try. 2026-12-06: in free text mode (FREE_TEXT=1) the free key and the free model go first:
    the repository key's project has no billing, so gemini-3-flash-preview answers 429 and the Sunday scout failed on 12-06
    (SCOUT-FAIL, three 429s). The repository key stays the fallback. SCOUT_FREE_KEY=0 rolls back to the repository key only."""
    env = os.environ if env is None else env
    out = []
    free_key = S(env.get("GEMINI_FREE_API_KEY"))
    if S(env.get("FREE_TEXT")) == "1" and S(env.get("SCOUT_FREE_KEY")) != "0" and free_key:
        model = S(env.get("GEMINI_FREE_MODEL")) or "gemini-3.5-flash-lite"
        out.append((URL.replace("gemini-3-flash-preview", model) + free_key, "free key, " + model))
    key = S(env.get("GEMINI_API_KEY"))
    if key:
        out.append((URL + key, "repo key"))
    return out


def ask(prompt):
    cm = claude_llm.claude_model("scout")
    if cm:   # round 45 #5: Claude with its own web search first; Gemini grounded on Google Search stays the fallback
        t, src, e = claude_llm.search(prompt, cm)
        DEBUG.update({"provider": cm, "claude_sources": len(src)})
        if t:
            log("scout: %s answered with %d search sources" % (cm, len(src)))
            return t, src, ""
        log("scout: %s gave no answer (%s) - Gemini fallback" % (cm, e))
    targets = gemini_targets()
    if not targets:
        return None, [], "no GEMINI_API_KEY"
    errors = []
    for url, label in targets:
        body = {"contents": [{"parts": [{"text": prompt}]}], "tools": [{"google_search": {}}],
                "generationConfig": {"temperature": 0.4, "maxOutputTokens": 8192, "thinkingConfig": {"thinkingLevel": "low"}}}
        code, txt = _gpost(url, body, 180)
        if code == 400:
            body["generationConfig"].pop("thinkingConfig", None)
            code, txt = _gpost(url, body, 180)
        if code == 200 and S(txt):
            DEBUG.update({"gemini": label})
            break
        errors.append("%s: HTTP %s %s" % (label, code, S(txt)[:160]))
        log("scout: Gemini %s answered HTTP %s - next key" % (label, code))
    else:
        return None, [], "; ".join(errors)
    try:
        resp = json.loads(txt)
        _count_gemini(resp.get("usageMetadata") or {})
        cand = resp["candidates"][0]
        text = "".join(p.get("text", "") for p in cand["content"]["parts"] if not p.get("thought"))
        gm = cand.get("groundingMetadata") or resp.get("groundingMetadata") or {}
        DEBUG.update({"candidate_keys": sorted(cand.keys()), "grounding_keys": sorted(gm.keys()),
                      "queries": (gm.get("webSearchQueries") or [])[:10]})
        chunks = gm.get("groundingChunks") or []
        sources = [{"title": S((c.get("web") or {}).get("title")), "uri": S((c.get("web") or {}).get("uri"))} for c in chunks if c.get("web")]
        return text, sources, ""
    except (ValueError, KeyError, IndexError, TypeError) as e:
        return None, [], "unreadable reply (%s)" % e


def parse(text):
    t = re.sub(r"^```(?:json)?|```$", "", S(text), flags=re.M).strip()
    a, b = t.find("{"), t.rfind("}")
    if a < 0 or b <= a:
        return None
    try:
        out = json.loads(t[a:b + 1])
    except ValueError:
        return None
    return out if isinstance(out, dict) else None


def host(u):
    try:
        h = urllib.parse.urlparse(S(u)).netloc.lower()
    except ValueError:
        return ""
    return h[4:] if h.startswith("www.") else h


def page_ok(url, keyword):
    """Round 36: Gemini 3 ran its searches (webSearchQueries) but sent no groundingChunks, so a source is checked by
    opening it: it must load as a web page, carry the item's keyword and mention 2026 - an invented link or an old
    thread fails. Returns (final url, "") or (None, reason)."""
    kw = S(keyword).lower()
    if len(kw) < 3:
        return None, "no keyword"
    raw, ctype, final, err = b"", "", url, ""
    for ua in (UA, BROWSER_UA):
        try:
            hdr = {"User-Agent": ua, "Accept": "text/html,application/xhtml+xml,*/*;q=0.8", "Accept-Language": "en-US,en;q=0.9,ar;q=0.8"}
            with urllib.request.urlopen(urllib.request.Request(url, headers=hdr), timeout=20) as r:
                ctype = S(r.headers.get("Content-Type")).lower()
                final = r.geturl()
                raw = r.read(1500000)
            err = ""
            break
        except urllib.error.HTTPError as e:
            err = "page did not open: %s" % S(e)[:80]
            if e.code not in (401, 403, 429):
                break   # only a refusal is worth a second try
        except Exception as e:  # noqa: BLE001 - any failure to open = not verified
            err = "page did not open: %s" % S(e)[:80]
            break
    if err:
        return None, err
    if "html" not in ctype and "text" not in ctype:
        return None, "not a page (%s)" % ctype[:40]
    txt = raw.decode("utf-8", "ignore").lower()
    if kw not in txt:
        return None, "keyword not on the page"
    if "2026" not in txt:
        return None, "page never mentions 2026"
    return final, ""


def clean(items, sources, limit, today):
    # round 36 (first dry run): items whose page never showed up in the search results are dropped, not just marked -
    # the model made up a YouTube link and offered an image file as a source
    seen_hosts = {S(s.get("title")).lower().removeprefix("www.") for s in sources}
    seen_uris = {S(s.get("uri")) for s in sources}
    out, used = [], set()
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        url, title = S(it.get("url")), S(it.get("title"))
        if not title or not url.startswith("http") or IMAGE.search(url):
            continue   # no source page - dropped
        if url in used or title in used:
            continue   # the same thing found by two searches
        used.update((url, title))
        try:
            age = (today - dt.date.fromisoformat(S(it.get("date"))[:10])).days
        except ValueError:
            age = None
        if age is not None and age > MAX_AGE_DAYS:
            continue   # old news
        h = host(url)
        by_search = url in seen_uris or (bool(h) and any(h == s or h.endswith("." + s) or s.endswith("." + h) for s in seen_hosts if s))
        final, why = (url, "") if by_search else page_ok(url, it.get("keyword"))
        if not final:
            log("  dropped (%s): %s | %s" % (why, title, url))
            continue
        if any(host(final) == w or host(final).endswith("." + w) for w in WEAK):
            log("  dropped (a social video or forum post is not a source): %s | %s" % (title, final))
            continue
        it["url"], it["confirmed"] = final, True
        it["effort"] = "Claude" if S(it.get("effort")).lower().startswith("claude") else "the owner"
        out.append({k: S(it.get(k)) if k != "confirmed" else it[k] for k in ("title", "what", "why", "cost", "effort", "date", "url", "confirmed")})
        if len(out) >= limit:
            break
    return out


RETIRE = re.compile(r"(إيقاف|ايقاف|يتوقف|توقف|انسحب|سحب|إلغاء|الغاء|إزالة|ازالة|retir|deprecat|shut ?down|discontinu|sunset|withdr)", re.I)


def live_models():
    """Round 46 #1: model ids our own keys can call right now -> {id: {name variants as written in news}}."""
    out = {}
    k = os.environ.get("GEMINI_API_KEY", "")
    if k:
        code, txt = _req("https://generativelanguage.googleapis.com/v1beta/models?pageSize=300", "GET", {"x-goog-api-key": k}, timeout=30)
        if code == 200:
            for m in json.loads(txt).get("models") or []:
                mid = S(m.get("name")).replace("models/", "")
                if mid.startswith("gemini-"):
                    c = re.sub(r"[-_]+", " ", mid[7:]).strip()
                    out[mid] = {x for x in (c, re.sub(r" (preview|latest)$", "", c)) if re.search(r"\d", x)}
    ak = os.environ.get("ANTHROPIC_API_KEY", "")
    if ak:
        code, txt = _req("https://api.anthropic.com/v1/models?limit=100", "GET",
                         {"x-api-key": ak, "anthropic-version": "2023-06-01"}, timeout=30)
        if code == 200:
            for m in json.loads(txt).get("data") or []:
                mm = re.match(r"claude-([a-z]+)-(\d+)(?:-(\d))?$", S(m.get("id")))
                if mm:
                    v = mm.group(2) + ("." + mm.group(3) if mm.group(3) else "")
                    out[S(m.get("id"))] = {"%s %s" % (mm.group(1), v), "%s %s" % (mm.group(1), v.replace(".", " "))}
    return {k2: v2 for k2, v2 in out.items() if v2}


def live_check(warns):
    """Round 46 #1: a warning that says a model is shut down / withdrawn, while every model it names is still listed for
    our keys today, leaves the warnings (it no longer turns the scout red) and is shown in the e-mail as a checked note.
    The 2026-10-11 dry run reported Gemini 3.5 Flash and 2.5-flash-image as gone; both were listed and answering.
    Warnings about prices, quotas or other tools are untouched. Any error keeps every warning as it was."""
    if not warns:
        return warns, []
    try:
        live = live_models()
    except Exception as e:  # noqa: BLE001
        log("scout: live model check skipped (%s)" % e)
        return warns, []
    if not live:
        return warns, []
    norm = lambda s: re.sub(r"\s+", " ", re.sub(r"[-_]+", " ", s.lower()))
    hit = lambda core, t: re.search(r"(?<![0-9a-z.])" + re.escape(core) + r"(?![0-9a-z.])", t)
    keep, checked = [], []
    for it in warns:
        head = " ".join(S(it.get(k)) for k in ("title", "what"))
        if not RETIRE.search(head):
            keep.append(it)
            continue
        t = norm(head + " " + S(it.get("why")))
        named = sorted(mid for mid, cores in live.items() if any(hit(c, t) for c in cores))
        if named:
            checked.append(dict(it, live_note="فحصته على الـAPI: موجود في قائمة الموديلات المتاحة لمفتاحنا اليوم (%s)" % "، ".join(named[:4])))
        else:
            keep.append(it)
    return keep, checked


# round 76 (2026-10-18): the standing rule now names GitHub («ثبت قاعدة بحث اسبوعي في GitHub»). Every Sunday the
# scout also searches GitHub itself on the fleet's topics - repos created in the last 30 days, and established ones pushed
# in the last week - and a model keeps at most 3 that would clearly help. Every repo looked at is remembered (gh_seen), so
# one repo is reported once. The GitHub search API allows 30 searches a minute; 20 searches are spaced 2.5 s apart.
GH_TOPICS = ["youtube shorts automation", "faceless video", "short video generator", "tiktok automation", "arabic tts",
             "text to speech", "video captions subtitles", "viral hooks", "content repurposing", "youtube mcp"]
GH_PICK_PROMPT = """You pick GitHub repositories for "Tokyo", an automated faceless Arabic (Gulf) short-video channel: anime,
gaming and home-gardening Shorts for TikTok, YouTube, Instagram and Facebook. The fleet runs on GitHub Actions (Python),
Supabase, Gemini (text, TTS voices, video understanding), Claude (writer and reviewers), FLUX images on fal.ai, ffmpeg
rendering, and Zernio / Upload-Post for publishing. It already has seed scouts (AniList, Steam, PlayStation Store), a writer
and two reviewers, Arabic TTS, burned-in captions, a competitor hook radar and weekly analytics.

Below are this week's candidate repositories (JSON). Keep AT MOST 3 that would clearly improve this fleet: better hooks or
retention, Arabic voice or caption quality, cheaper or more reliable rendering, publishing reach, analytics. Skip toys,
thin wrappers of paid SaaS, anything that needs a GUI or a desktop, anything the fleet already does as well, and anything
without an open license. An empty list is the right answer when nothing qualifies. A candidate whose repo starts with
"atlas:" is an Arabic AI model from the Arabic AI Atlas (stars = Hugging Face likes); keep one only if it is a Gulf-dialect
voice or speech-to-text clearly better than what the fleet uses, with a license that allows a monetised channel.

Return JSON only:
{"picks": [{"repo": "owner/name exactly as given", "title": "short Arabic title", "what": "one Arabic sentence: what it is",
"why": "one Arabic sentence: what it would improve in our fleet, concretely", "effort": "Claude or the owner"}]}

Candidates:
%s"""


def previous_gh():
    rows = sb("GET", "ops_state?state_key=eq.t2-scout&select=payload") or []
    try:
        old = json.loads(S(rows[0].get("payload"))) if rows else {}
    except ValueError:
        old = {}
    return [S(t) for t in (old.get("gh_seen") or [])][-400:]


def gh_search(q):
    tok = os.environ.get("GH_TOKEN", "")
    h = {"Accept": "application/vnd.github+json", "User-Agent": "tokyo503-scout"}
    if tok:
        h["Authorization"] = "Bearer " + tok
    url = "https://api.github.com/search/repositories?" + urllib.parse.urlencode(
        {"q": q, "sort": "stars", "order": "desc", "per_page": 10})
    try:
        code, txt = _req(url, "GET", h)
    except OSError as e:
        log("  github search failed (%s): %s" % (q, e))
        return []
    if code != 200:
        log("  github search HTTP %d (%s): %s" % (code, q, S(txt)[:120]))
        return []
    try:
        return json.loads(txt).get("items") or []
    except ValueError:
        return []


def gh_candidates(items, seen):
    """Search hits -> {full_name: row}; seen, archived and forked repos left out. Pure."""
    out = {}
    for it in items:
        name = S(it.get("full_name"))
        if not name or name in seen or it.get("archived") or it.get("fork") or name in out:
            continue
        out[name] = {"repo": name, "url": S(it.get("html_url")), "stars": int(it.get("stargazers_count") or 0),
                     "desc": S(it.get("description"))[:200], "created": S(it.get("created_at"))[:10],
                     "pushed": S(it.get("pushed_at"))[:10], "lang": S(it.get("language")),
                     "license": S((it.get("license") or {}).get("spdx_id"))}
    return out


def gh_keep(picks, cands):
    """The model's picks, only repos that really were candidates, at most 3, with their real link and stars. Pure."""
    out = []
    for p in picks if isinstance(picks, list) else []:
        c = cands.get(S((p or {}).get("repo")))
        if not c or any(o["repo"] == c["repo"] for o in out):
            continue
        out.append({"repo": c["repo"], "url": c["url"], "stars": c["stars"], "license": c["license"],
                    "title": S(p.get("title"))[:80] or c["repo"], "what": S(p.get("what"))[:220],
                    "why": S(p.get("why"))[:220], "effort": "Claude" if S(p.get("effort")).lower().startswith("claude") else "the owner"})
        if len(out) >= 3:
            break
    return out


# 2026-11-01 (round 99 #3): the Arabic AI Atlas (h9-tec/arabic-ai-atlas, MIT, rebuilt nightly) lists ~3,300 Arabic AI
# models and tools with their dialects. Each Sunday its Gulf-dialect voices (TTS) and speech-to-text (ASR) not reported
# before join the GitHub candidates (at most 8, newest first); their "stars" are Hugging Face likes. Never fails the scout.
ATLAS = "https://raw.githubusercontent.com/h9-tec/arabic-ai-atlas/main/dist/atlas.json"


def atlas_candidates(seen, limit=8):
    try:
        code, txt = _req(ATLAS, "GET", {"User-Agent": "tokyo503-scout"})
        rows = (json.loads(txt).get("entries") or []) if code == 200 else []
    except Exception as e:  # noqa: BLE001
        log("  atlas fetch failed: %s" % str(e)[:120])
        return {}
    out = []
    for e in rows if isinstance(rows, list) else []:
        if not isinstance(e, dict) or S(e.get("type")) not in ("tts", "asr"):
            continue
        d = e.get("dialects") or []
        if "gulf" not in [S(x).lower() for x in (d if isinstance(d, list) else [d])]:
            continue
        links = e.get("links") if isinstance(e.get("links"), dict) else {}
        url = S(links.get("github") or links.get("hf") or links.get("paper") or "")
        name = "atlas:" + S(e.get("id"))
        if name in seen or not url.startswith("https://") or not S(e.get("license")):
            continue
        m = e.get("metrics") if isinstance(e.get("metrics"), dict) else {}
        out.append({"repo": name, "url": url, "stars": int(m.get("likes") or 0),
                    "desc": ("[%s] %s" % (S(e.get("type")).upper(), S(e.get("notes"))))[:200], "created": S(e.get("year")),
                    "pushed": S(m.get("lastModified"))[:10], "lang": "", "license": S(e.get("license"))})
    out.sort(key=lambda r: r["pushed"], reverse=True)
    log("scout: atlas - %d Gulf voice / speech-to-text entries not seen before" % len(out))
    return {r["repo"]: r for r in out[:limit]}


def github_finds(today, seen):
    """-> (picks, number of candidates looked at, names to remember)."""
    import time
    from common import llm
    month, week = (today - dt.timedelta(days=30)).isoformat(), (today - dt.timedelta(days=7)).isoformat()
    hits = []
    for t in GH_TOPICS:
        for q in ("%s created:>=%s stars:>=15" % (t, month), "%s pushed:>=%s stars:>=300" % (t, week)):
            hits += gh_search(q)
            time.sleep(2.5)
    cands = gh_candidates(hits, set(seen))
    top = dict(sorted(cands.items(), key=lambda kv: -kv[1]["stars"])[:20])
    top.update(atlas_candidates(set(seen)))   # round 99 #3: Gulf-dialect voices / speech-to-text from the Arabic AI Atlas
    log("scout: github - %d hits, %d new candidates, %d sent to the model" % (len(hits), len(cands), len(top)))
    if not top:
        return [], 0, []
    try:
        text, _ = llm(GH_PICK_PROMPT % json.dumps(list(top.values()), ensure_ascii=False), temperature=0.3,
                      max_tokens=3000, claude=claude_llm.claude_model("scout"))
    except Exception as e:  # noqa: BLE001 - the web part of the scout still reports
        log("scout: github pick failed (%s)" % e)
        return [], len(top), []
    picks = gh_keep((parse(text) or {}).get("picks"), top)
    for p in picks:
        log("  github pick: %s (%d stars) - %s" % (p["repo"], p["stars"], p["why"]))
    return picks, len(top), list(top)


# 2026-11-27 (scout round, approved by the owner): the fleet runs on free tiers only (Gemini free key, Groq, Cloudflare
# Workers AI). nejib1/Free-LLM (MIT) rebuilds FREE-TIER-CHANGELOG.md every night from each provider's own pricing page;
# an entry from the last FREE_WATCH_DAYS that ends a provider we use (⛔) or drops one of our models (➖) becomes a
# warning, so a free tier that closes is known on Sunday instead of when the fleet stops writing.
FREE_CHANGELOG = "https://raw.githubusercontent.com/nejib1/Free-LLM/main/FREE-TIER-CHANGELOG.md"
FREE_CHANGELOG_PAGE = "https://github.com/nejib1/Free-LLM/blob/main/FREE-TIER-CHANGELOG.md"
FREE_WATCH_DAYS = 10
FREE_PROVIDERS = {"groq": "Groq", "google ai studio": "مفتاح Gemini المجاني", "cloudflare": "Cloudflare Workers AI"}
FREE_MODELS = ("gemini 3.5 flash-lite", "gemini-3.5-flash-lite", "gpt-oss-120b", "gpt oss 120b", "gpt-oss 120b",
               "flux.2 klein 4b", "flux-2-klein-4b", "flux 2 klein 4b")
_DAY = re.compile(r"^###\s+([A-Z][a-z]+ \d{1,2}, \d{4})\s*$")


def free_tier_watch(today, text=None):
    """Warnings (same shape as clean()'s items) for free-tier changes that touch the fleet's free providers."""
    if text is None:
        try:
            code, text = _req(FREE_CHANGELOG, "GET", {"User-Agent": UA}, timeout=30)
        except Exception as e:  # noqa: BLE001 - the watch never stops the scout
            log("scout: free-tier changelog skipped (%s)" % e)
            return []
        if code != 200:
            log("scout: free-tier changelog HTTP %s" % code)
            return []
    out, day = [], None
    for raw in S(text).splitlines():
        m = _DAY.match(raw.strip())
        if m:
            try:
                day = dt.datetime.strptime(m.group(1), "%B %d, %Y").date()
            except ValueError:
                day = None
            continue
        ln = raw.strip()
        if day is None or (today - day).days > FREE_WATCH_DAYS or (today - day).days < 0:
            continue
        if not (ln.startswith("- ⛔") or ln.startswith("- ➖")):
            continue
        low = ln.lower()
        who = next((name for key, name in FREE_PROVIDERS.items() if key in low), None)
        if not who:
            continue
        if ln.startswith("- ➖") and not any(mdl in low for mdl in FREE_MODELS):
            continue   # a model we do not use left the free list
        plain = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", ln[2:]).replace("**", "").strip()
        ended = ln.startswith("- ⛔")
        out.append({"title": ("%s: انتهت الباقة المجانية" if ended else "%s: موديل نستخدمه طلع من المجاني") % who,
                    "what": plain[:300],
                    "why": "الأسطول كله على الباقات المجانية، فهذا ممكن يوقف الكتابة أو الصور لين نبدّل المزوّد (مهارة tokyo-free-providers).",
                    "cost": "مجاني", "effort": "Claude", "date": day.isoformat(), "url": FREE_CHANGELOG_PAGE,
                    "confirmed": True})
    return out[:3]


def gh_line(i, it):
    who = "Claude يسويها لحاله" if it["effort"] == "Claude" else "تحتاج خطوة منك"
    return "%d) %s\n%s %s\n⭐ %d · %s · %s\nالرابط: %s" % (i, it["title"], it["what"], it["why"], it["stars"],
                                                     it["license"] or "بدون رخصة واضحة", who, it["url"])


def line(i, it):
    who = "Claude يسويها لحاله" if it["effort"] == "Claude" else "تحتاج خطوة منك"
    src = it["url"]
    return "%d) %s\n%s %s\nالتكلفة: %s · %s\nالمصدر: %s" % (i, it["title"], it["what"], it["why"], it["cost"] or "غير معروفة", who, src)


def alert(title, body):
    tok = os.environ.get("GH_TOKEN", "")
    if not tok:
        log("  (no GH_TOKEN - e-mail skipped)")
        return 0
    code, _ = _req("https://api.github.com/repos/%s/dispatches" % (os.environ.get("GITHUB_REPOSITORY") or "Tokyo503/tokyo-video-render"), "POST",
                   {"Authorization": "Bearer " + tok, "Accept": "application/vnd.github+json", "Content-Type": "application/json"},
                   {"event_type": "n8n-alert", "client_payload": {"title": title, "body": body}})
    log("  e-mail dispatch -> HTTP %d" % code)
    return code


def main():
    now = dt.datetime.now(dt.timezone(dt.timedelta(hours=3)))
    today = now.date()
    seen = previous()
    gh_seen = previous_gh()   # round 76
    base = PROMPT.format(today=today.isoformat(), seen=json.dumps(seen, ensure_ascii=False) if seen else "none")
    got, sources, texts, errs = None, [], [], []
    for i, focus in enumerate(FOCUS, 1):
        t, src, e = ask(base + "\n\nTHIS SEARCH covers only point %d: %s Return at most 3 warnings and 3 items." % (i, focus))
        texts.append(S(t))
        sources += src
        if e:
            errs.append("%d: %s" % (i, e))
        g = parse(t) if t else None
        log("scout: search %d -> %s" % (i, "no JSON (%s)" % e if g is None else "%d warnings, %d items" % (len(g.get("warnings") or []), len(g.get("items") or []))))
        if g is None:
            continue
        got = got or {"warnings": [], "items": []}
        for k in ("warnings", "items"):
            if isinstance(g.get(k), list):
                got[k] += g[k]
    text, err = "\n".join(texts), "; ".join(errs)
    gh, gh_n, gh_names = github_finds(today, gh_seen)   # round 76: the weekly GitHub search
    log("scout: grounding %s" % json.dumps(DEBUG, ensure_ascii=False))
    if got is not None and not sources:
        # Gemini 3 searched but sent no groundingChunks (seen 2026-10-06): every item is then checked by opening its page
        log("scout: no grounding chunks - each source page will be opened and checked")
    if got is None:
        log("scout: SCOUT-FAIL - %s %s" % (err, S(text)[:300]))
        if not DRY_RUN:
            put_state("t2-scout", "SCOUT-FAIL", {"error": err or "reply was not JSON", "reply": S(text)[:500], "seen": seen,
                      "github": gh, "gh_seen": (gh_seen + gh_names)[-400:],
                      "runner": "github-actions scout.py (round 36)"}, needs_action="no", writer="gh:scout")
        return
    warns = clean(got.get("warnings"), sources, 3, today)
    items = clean(got.get("items"), sources, 6, today)
    warns, checked = live_check(warns)   # round 46 #1
    warns += [w for w in free_tier_watch(today) if w["what"] not in {x.get("what") for x in warns}]   # 2026-11-27
    if checked:
        log("scout: %d warning(s) contradicted by the live API: %s" % (len(checked), [it["title"] for it in checked]))
    log("scout: %d warnings, %d items, %d search sources" % (len(warns), len(items), len(sources)))
    for it in warns + items:
        log("  - %s | %s | %s | %s" % (it["title"], it["date"], it["url"], "confirmed" if it["confirmed"] else "UNCONFIRMED"))
    verdict = "SCOUT-WARN" if warns else "SCOUT-OK"
    payload = {"week": today.isoformat(), "warnings": warns, "items": items, "sources": sources[:20], "checked_live": checked,
               "seen": (seen + [it["title"] for it in warns + items])[-40:],
               "github": gh, "github_checked": gh_n, "gh_seen": (gh_seen + gh_names)[-400:],   # round 76
               "rule": "قاعدة ثابتة من صاحب المشروع (2026-10-06): بحث كل أسبوع عن إضافات تفيد إنتاج المحتوى — Claude يقرأ هذا المفتاح أول كل دور",
               "runner": "github-actions scout.py (round 36)"}
    parts = []
    if warns:
        parts.append("⚠️ تنبيهات تمس أدواتنا:\n\n" + "\n\n".join(line(i + 1, it) for i, it in enumerate(warns)))
    if items:
        parts.append("💡 إضافات ممكن تفيدك:\n\n" + "\n\n".join(line(i + 1, it) for i, it in enumerate(items)))
    if gh:   # round 76: the weekly GitHub search
        parts.append("🐙 من GitHub هالأسبوع:\n\n" + "\n\n".join(gh_line(i + 1, it) for i, it in enumerate(gh)))
    if checked:   # round 46 #1
        parts.append("ℹ️ ذكرها البحث كتنبيه بس الفحص المباشر يقول الموديل شغّال اليوم (للعلم فقط):\n" +
                     "\n".join("• %s — %s" % (it["title"], it["live_note"]) for it in checked))
    if not parts:
        parts.append("ما لقيت هالأسبوع شي جديد له مصدر واضح ويفيد القناة.")
    body = "\n\n".join(parts) + "\n\nقل لـClaude «استمر» ويحطها لك اقتراحات في الدور الجاي، أو «نفّذ» مع الرقم."
    title = "🔎 بحث الأسبوع — %d إضافة%s" % (len(items) + len(gh), (" و%d تنبيه" % len(warns)) if warns else "")
    if DRY_RUN:
        log("DRY RUN - would write t2-scout=%s and send:\n%s\n%s" % (verdict, title, body))
        return
    put_state("t2-scout", verdict, payload, needs_action="yes" if warns else "no", writer="gh:scout")
    alert(title, body)


def ack(note):
    """Round 39 #3: once Claude has checked this week's warnings by hand and found they do not touch the fleet, the key
    turns SCOUT-CHECKED-OK so the daily brief stops showing it red until next Sunday's scout. The report stays as it
    was; the check is stored beside it (payload.checked). Dispatched with the ack input and dry_run=0; no search, no e-mail."""
    ops, _ = read_state()
    cur = ops.get("t2-scout") or {}
    if S(cur.get("verdict")) != "SCOUT-WARN":
        log("scout ack: t2-scout is %s - nothing to acknowledge" % (S(cur.get("verdict")) or "missing"))
        return
    try:
        payload = json.loads(cur.get("payload") or "{}") or {}
    except ValueError:
        payload = {}
    payload["checked"] = {"by": "Claude", "note": note[:600],
                          "at": dt.datetime.now(dt.timezone(dt.timedelta(hours=3))).strftime("%Y-%m-%d %H:%M")}
    if DRY_RUN:
        log("DRY RUN - would write t2-scout=SCOUT-CHECKED-OK: %s" % note)
        return
    put_state("t2-scout", "SCOUT-CHECKED-OK", payload, needs_action="no", writer="gh:scout-ack")
    log("scout ack: t2-scout -> SCOUT-CHECKED-OK")


if __name__ == "__main__":
    if S(os.environ.get("ACK")):
        ack(S(os.environ.get("ACK")))
    else:
        main()
