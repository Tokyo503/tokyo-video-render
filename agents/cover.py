# -*- coding: utf-8 -*-
"""Cover art for every Anime and Gaming video - 2026-11-04, the owner: «كل انمي ولا لعبه لازم تحط صوره الغلاف حقها».

resolve(slot, pillar) -> (url, how). The dispatcher appends "|cover:<url>" to the render's visuals value (the payload is
already at GitHub's 10-key limit, so no new key); render.sh shows the cover as a framed card over the hook's 4.6 s
(cover_card.py). "" = no card, and nothing here or in the render can stop a video.

Where the cover comes from:
  Anime  - AniList coverImage.extraLarge: the anilist.co link in the brief, else a search on the work's name.
  Gaming - Steam's vertical library capsule (600x900): the Steam link in the brief, else an exact-name store search.
  Either - when that finds nothing: the infobox image of the work's English Wikipedia article (box art / key visual),
           only from an article that carries the matching infobox (video game / animanga).
The work's name comes from one short LLM call on the title, hook and brief, which also says when a video is not about
one work (Boulevard World, a list of several games) - those get no card. Search hits must match the name, so a wrong
poster never goes up (Minecraft must not get Minecraft Dungeons' cover). Adult works never get a card (AniList isAdult or
Ecchi, Steam sexual-content descriptors).
"""
import json, re, urllib.parse
from common import S, llm, log, _req

UA = {"User-Agent": "tokyo503-cover/1 (github.com/Tokyo503)", "Accept": "application/json"}
ANILIST_ID = re.compile(r"anilist\.co/anime/(\d+)")
STEAM_ID = re.compile(r"store\.steampowered\.com/app/(\d{2,9})")
STEAM_SEXUAL = {1, 3, 4}   # same descriptors steamshots.py refuses
WIKI = "https://en.wikipedia.org/w/api.php?"
AL_FIELDS = "id title { romaji english } synonyms genres isAdult coverImage { extraLarge large }"

NAME_PROMPT = '''You label short videos of an Arabic YouTube/TikTok channel. Section: %s.
Title: %s
Hook: %s
Brief: %s

Is this video about ONE specific anime or ONE specific video game? Reply with JSON only, no other text:
{"kind": "anime" or "game" or "none", "name": "...", "wiki": "..."}
- name: the work's official title as AniList (anime) or Steam (game) lists it, in English or romaji. Keep a season or
  part only when the video is about that season ("Black Clover Season 2"); otherwise the main series ("One Piece",
  "Dragon Ball", "Minecraft").
- wiki: the exact title of the work's English Wikipedia article.
- A video about a place, an event, a festival, a release calendar, a list or comparison of several works, or a general
  topic is "none" with empty name and wiki.'''


def norm(s):
    return re.sub(r"[^a-z0-9]+", "", S(s).lower())


def same(name, titles):
    """The name matches one of the titles: equal, or one inside the other (both 4+ characters)."""
    n = norm(name)
    for t in titles:
        t = norm(t)
        if n and t and (n == t or (len(n) >= 4 and len(t) >= 4 and (n in t or t in n))):
            return True
    return False


def _json(code, txt):
    if code != 200:
        raise RuntimeError("HTTP %s: %s" % (code, S(txt)[:120]))
    return json.loads(txt or "{}")


# ---------------- the work's name ----------------
def work_of(slot, pillar):
    """(kind, name, wiki) - one LLM call; ("none", "", "") when the video is not about one anime or game."""
    prompt = NAME_PROMPT % (pillar, S(slot.get("title_seo")), S(slot.get("hook"))[:300],
                            re.sub(r"\s+", " ", S(slot.get("production_brief")))[:700])
    out, _ = llm(prompt, temperature=0.2, max_tokens=300)
    m = re.search(r"\{.*\}", S(out), re.S)
    d = json.loads(m.group(0)) if m else {}
    kind = S(d.get("kind")).lower()
    if kind not in ("anime", "game"):
        return "none", "", ""
    return kind, S(d.get("name"))[:120], S(d.get("wiki"))[:160]


# ---------------- anime: AniList ----------------
def _anilist(query, variables):
    code, txt = _req("https://graphql.anilist.co", "POST", dict(UA, **{"Content-Type": "application/json"}),
                     {"query": query, "variables": variables}, timeout=30)
    return _json(code, txt).get("data") or {}


def _al_ok(m):
    return isinstance(m, dict) and not m.get("isAdult") and "Ecchi" not in (m.get("genres") or [])


def _al_url(m):
    c = m.get("coverImage") or {}
    return S(c.get("extraLarge") or c.get("large"))


def anime_by_id(aid):
    m = (_anilist("query($id:Int){Media(id:$id,type:ANIME){%s}}" % AL_FIELDS, {"id": int(aid)}) or {}).get("Media")
    if not _al_ok(m) or not _al_url(m):
        return "", "AniList %s: no usable cover" % aid
    return _al_url(m), "AniList %s (%s)" % (aid, S((m.get("title") or {}).get("romaji")))


def anime_by_name(name):
    q = "query($s:String){Page(perPage:5){media(search:$s,type:ANIME,isAdult:false,sort:[SEARCH_MATCH,POPULARITY_DESC]){%s}}}"
    for m in ((_anilist(q % AL_FIELDS, {"s": name}).get("Page") or {}).get("media") or []):
        t = m.get("title") or {}
        if _al_ok(m) and _al_url(m) and same(name, [t.get("romaji"), t.get("english")] + list(m.get("synonyms") or [])):
            return _al_url(m), "AniList %s (%s)" % (m.get("id"), S(t.get("romaji")))
    return "", "AniList: nothing matching %r" % name


# ---------------- games: Steam ----------------
def steam_capsule(appid):
    inp = json.dumps({"ids": [{"appid": int(appid)}], "context": {"language": "english", "country_code": "US"},
                      "data_request": {"include_assets": True}}, separators=(",", ":"))
    d = _json(*_req("https://api.steampowered.com/IStoreBrowseService/GetItems/v1/?"
                    + urllib.parse.urlencode({"input_json": inp}), headers=UA, timeout=25))
    it = ((d.get("response") or {}).get("store_items") or [{}])[0]
    if set(int(i) for i in (it.get("content_descriptorids") or []) if S(i).isdigit()) & STEAM_SEXUAL:
        return "", "Steam %s: sexual-content descriptors - no card" % appid
    a = it.get("assets") or {}
    fmt, cap = S(a.get("asset_url_format")), S(a.get("library_capsule") or a.get("header"))
    if not fmt or not cap or "${FILENAME}" not in fmt:
        return "", "Steam %s: no capsule" % appid
    return "https://shared.akamai.steamstatic.com/store_item_assets/" + fmt.replace("${FILENAME}", cap), \
        "Steam %s (%s)" % (appid, S(it.get("name")))


def game_by_name(name):
    d = _json(*_req("https://store.steampowered.com/api/storesearch/?"
                    + urllib.parse.urlencode({"term": name, "l": "english", "cc": "US"}), headers=UA, timeout=25))
    for it in (d.get("items") or [])[:10]:
        if S(it.get("type")) == "app" and norm(it.get("name")) == norm(name) and S(it.get("id")).isdigit():
            return steam_capsule(it.get("id"))
    return "", "Steam: no exact match for %r" % name


# ---------------- either: Wikipedia infobox image ----------------
IMAGE_RE = re.compile(r"^\s*\|\s*image\s*=\s*(?:\[\[)?(?:File:|Image:)?\s*([^|\]<\n{}]+?\.(?:png|jpe?g|gif|webp|svg))\s*(?:\||\]|<|$)",
                      re.I | re.M)


def _wiki_page(title, infobox):
    d = _json(*_req(WIKI + urllib.parse.urlencode({"action": "parse", "page": title, "prop": "wikitext", "section": 0,
                                                    "redirects": 1, "format": "json", "formatversion": 2}),
                    headers=UA, timeout=25))
    p = d.get("parse") or {}
    text = S(p.get("wikitext"))
    if not text or not re.search(r"\{\{\s*Infobox[ _]" + infobox, text, re.I):
        return "", S(p.get("title"))
    m = IMAGE_RE.search(text)
    if not m:
        return "", S(p.get("title"))
    f = _json(*_req(WIKI + urllib.parse.urlencode({"action": "query", "titles": "File:" + m.group(1).strip(),
                                                    "prop": "imageinfo", "iiprop": "url", "iiurlwidth": 600,
                                                    "format": "json", "formatversion": 2}), headers=UA, timeout=25))
    pages = (f.get("query") or {}).get("pages") or [{}]
    ii = (pages[0].get("imageinfo") or [{}])[0]
    url = S(ii.get("thumburl") or ii.get("url"))
    return (url if urllib.parse.urlparse(url).hostname == "upload.wikimedia.org" else ""), S(p.get("title"))


def wiki_cover(name, wiki, kind):
    infobox = "video game" if kind == "game" else "animanga"
    titles = [t for t in (wiki, name) if t]
    hits = _json(*_req(WIKI + urllib.parse.urlencode({"action": "query", "list": "search", "srlimit": 3, "format": "json",
                                                       "srsearch": "%s %s" % (name, "video game" if kind == "game" else "anime")}),
                       headers=UA, timeout=25))
    titles += [S(h.get("title")) for h in ((hits.get("query") or {}).get("search") or []) if same(name, [h.get("title")])]
    for t in dict.fromkeys(titles):
        try:
            url, page = _wiki_page(t, infobox)
        except Exception as e:  # noqa: BLE001 - a missing article is an error reply; try the next title
            log("    wikipedia %r: %s" % (t, str(e)[:80])); continue
        if url and same(name, [page]):
            return url, "Wikipedia %s" % page
    return "", "Wikipedia: no %s infobox image for %r" % (infobox, name)


# ---------------- entry ----------------
def resolve(slot, pillar):
    brief = S(slot.get("production_brief"))
    m = ANILIST_ID.search(brief)
    if pillar == "Anime" and m:
        url, how = anime_by_id(m.group(1))
        if url:
            return url, how
    m = STEAM_ID.search(brief)
    if pillar == "Gaming" and m:
        url, how = steam_capsule(m.group(1))
        if url:
            return url, how
    kind, name, wiki = work_of(slot, pillar)
    if kind == "none" or not name:
        return "", "not about one anime or game"
    url, how = anime_by_name(name) if kind == "anime" else game_by_name(name)
    if url:
        return url, how
    url2, how2 = wiki_cover(name, wiki, kind)
    return (url2, how2) if url2 else ("", "%s; %s" % (how, how2))
