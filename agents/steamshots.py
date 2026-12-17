"""Round 57 #1 - which Steam game a Gaming slot is about, for the screenshot test.

On TikTok the Gaming videos made with generated stills held 20% of viewers past 3 s (30 videos) against 41% for the
older ones (15 videos, the same kind of titles - Elden Ring, FIFA, Manor Lords, Balatro). Half the Gaming renders now
use three official Steam screenshots of the game instead (switch steamshots_experiment). The app id comes from the
seed's Steam link when there is one, else from a store search on the game's English name (the Latin part of the title,
or a few Arabic names). Games Steam marks for nudity / sexual content or 18+ are refused: they keep generated stills.
"""
import json, re, urllib.parse, urllib.request
from common import S

# Arabic names the titles use for games whose Steam name is not in the title itself. Only exact games: a sequel that is
# not on Steam (GTA 6) must not borrow another game's screenshots, so "قراند 5" and not "قراند".
ALIASES = (("إلدن رينج", "ELDEN RING"), ("إلدن رينغ", "ELDEN RING"), ("الدن رينج", "ELDEN RING"),
           ("قراند 5", "Grand Theft Auto V"), ("جي تي أي 5", "Grand Theft Auto V"),
           ("بالدرز غيت 3", "Baldur's Gate 3"), ("بالدرز جيت 3", "Baldur's Gate 3"),
           ("فروست بانك 2", "Frostpunk 2"), ("مانور لوردز", "Manor Lords"), ("بالاترو", "Balatro"),
           ("سايبربانك", "Cyberpunk 2077"), ("ريد ديد ريدمبشن 2", "Red Dead Redemption 2"),
           ("هولو نايت", "Hollow Knight"), ("ستاردو فالي", "Stardew Valley"),
           ("سيتيز سكايلاينز 2", "Cities: Skylines II"), ("أبيكس", "Apex Legends"))
BLOCKED = {1, 3, 4}   # Steam content descriptors: some / adult-only / frequent nudity or sexual content
LATIN = re.compile(r"[A-Za-z][A-Za-z0-9:'\u2019&!.\- ]*[A-Za-z0-9!]")


def _get(url, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": "tokyo503/1"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace") or "{}")


def appid_from_brief(text):
    m = re.search(r"store\.steampowered\.com/app/(\d{2,9})", S(text))
    return m.group(1) if m else ""


def game_term(title):
    t = S(title)
    for ar, en in ALIASES:
        if ar in t:
            return en
    runs = [x.strip(" :-.") for x in LATIN.findall(t)]
    runs = [x for x in runs if len(re.sub(r"[^A-Za-z]", "", x)) >= 3]
    return max(runs, key=len) if runs else ""


def norm(s):
    return re.sub(r"[^a-z0-9]+", "", S(s).lower())


def match(term, items):
    nt = norm(term)
    if not nt:
        return ""
    names = [(S(i.get("id")), norm(i.get("name"))) for i in items if isinstance(i, dict)]
    for test in (lambda nn: nn == nt, lambda nn: nn.startswith(nt),
                 lambda nn: len(nn) >= 5 and nt.startswith(nn), lambda nn: len(nt) >= 8 and nt in nn):
        for i, nn in names:
            if i.isdigit() and nn and test(nn):
                return i
    return ""


def safe(data):
    """(ok, why) - pure."""
    age = S((data or {}).get("required_age"))
    age = int(age) if age.isdigit() else 0
    ids = set(int(i) for i in (((data or {}).get("content_descriptors") or {}).get("ids") or []) if S(i).isdigit())
    shots = [s for s in ((data or {}).get("screenshots") or []) if isinstance(s, dict) and s.get("path_full")]
    if age >= 18:
        return False, "Steam age %d" % age
    if ids & BLOCKED:
        return False, "Steam content descriptors %s" % sorted(ids & BLOCKED)
    if len(shots) < 3:
        return False, "%d screenshots" % len(shots)
    return True, ""


def resolve(slot):
    """(appid, how) or ("", why not)."""
    appid, how = appid_from_brief(slot.get("production_brief")), "seed link"
    if not appid:
        # round 90 #3: an Arabic-only title (كول أوف ديوتي, 2026-10-19) found no name - the brief usually carries the English one
        term = game_term(slot.get("title_seo")) or game_term(slot.get("hook")) or game_term(slot.get("production_brief"))
        if not term:
            return "", "no game name in the title"
        d = _get("https://store.steampowered.com/api/storesearch/?" + urllib.parse.urlencode({"term": term, "l": "english", "cc": "US"}))
        appid, how = match(term, (d.get("items") or [])[:8]), "search %r" % term
        if not appid:
            return "", "not found on Steam (%s)" % term
    d = _get("https://store.steampowered.com/api/appdetails?" + urllib.parse.urlencode({"appids": appid, "cc": "US", "l": "english"}))
    x = d.get(str(appid)) or {}
    data = x.get("data") if x.get("success") else None
    if not data:
        return "", "app %s: no store data" % appid
    ok, why = safe(data)
    full = S((data.get("fullgame") or {}).get("appid") if isinstance(data.get("fullgame"), dict) else "")
    if not ok and full.isdigit() and full != str(appid) and "screenshots" in why:
        # round 90 #3: a fresh DLC (DayZ Badlands, 2026-10-23) had one screenshot - its base game shows the same world
        d2 = _get("https://store.steampowered.com/api/appdetails?" + urllib.parse.urlencode({"appids": full, "cc": "US", "l": "english"}))
        x2 = d2.get(full) or {}
        data2 = x2.get("data") if x2.get("success") else None
        if data2:
            ok2, why2 = safe(data2)
            if ok2:
                return full, "%s: %s (base game of the DLC %s)" % (how, S(data2.get("name")), S(data.get("name")))
            why = "%s; base game %s: %s" % (why, full, why2)
    return (appid, "%s: %s" % (how, S(data.get("name")))) if ok else ("", "app %s: %s" % (appid, why))
