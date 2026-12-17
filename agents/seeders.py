# -*- coding: utf-8 -*-
"""Tokyo 503 — stage 5: the Saturday seeders on Actions (seeds = «بذرة آلية — تحتاج مراجعة» ideas that
agents/seeds.py turns into hooks at 09:05).

JOB=anime  : port of «بذور الأنمي» (iedZKArPKuvi5kBE) — AniList trending RELEASING TV/ONA, no Ecchi/Hentai/Mahou Shoujo,
             no kids' titles, max 2 per main genre, skips anything seeded or converted within 30 days, then the
             ANIME_SEASONAL_MAX most popular (round 97 #1: 2 a week).
JOB=steam  : port of «بذور الألعاب من Steam» (a4mHuIb5f4XvEduw) — top sellers / new releases / specials (cc=sa),
             games only, not already mentioned in any slot, max 2 per list, max 6. Writes t2-steamseeds.
JOB=garden : port of «بذور الزراعة» (G1DIVi636kaDAv8o) — Gemini proposes 4 seasonal Gulf gardening ideas that the
             channel hasn't covered. Zero valid ideas = the run fails (so the failure is seen).
JOB=games  : port of «بذور الألعاب (استراتيجية PS5)» (Isp1f4sbjomFbgZe) — up to 5 Shortlisted games with shorts_score ≥ 3
             from the PS5 catalog, each marked Scripted afterwards. The catalog lives in the ops-state bucket as games.json
             (first run falls back to agents/data/games.json in the repo); while both are empty it writes GAMES-WAIT-OK.
JOB=guard  : port of «حارس البذّارات» (gZ1obvJhjjKwuN6Z) — counts seeds created in the last two days (seed mark in the hook
             or the production brief), floor 8, judged on Saturdays only; writes t2-seeders. It runs right after the seeders,
             so a late seeding run can never produce a false SEEDERS-SHORT.
JOB=all    : anime + steam + garden + games, then guard (the scheduled run). Each seeder steps aside if it already created
             seeds today.
New slots go straight into Supabase (status Idea, updated_by gh:<seeder>, version 1); the n8n sync inserts them.
Every anime/Steam memo carries the learning loop's latest verdict, as before. DRY_RUN=1 (default) writes nothing.
"""
import datetime as dt, json, os, re
from common import get_slots, add_history, update_slot, sb, llm, _req, _avoid_sync_window, S, log, DRY_RUN, SUPABASE_URL
from state import read_state, put_state, _get, _h, BUCKET

RIYADH = dt.timezone(dt.timedelta(hours=3))
NOW = dt.datetime.now(RIYADH)
STAMP, MONTH, TODAY = NOW.strftime("%Y-%m-%d-%H%M"), NOW.strftime("%Y-%m"), NOW.strftime("%Y-%m-%d")
UA = {"User-Agent": "tokyo503-agents/1.0 (+https://github.com/Tokyo503)", "Accept": "application/json"}


def age_days(slot_id):
    m = re.match(r"^(\d{4})-(\d{2})(?:-(\d{2}))?", S(slot_id))
    if not m: return 9999
    ts = dt.datetime(int(m.group(1)), int(m.group(2)), int(m.group(3) or 1), tzinfo=dt.timezone.utc)
    return (dt.datetime.now(dt.timezone.utc) - ts).total_seconds() / 86400


def learn_tail(ops):
    ll = ops.get("learn-latest") or {}
    return "\n\n—— توجيه الأداء (آلي، من حلقة التعلّم — آخر تحديث %s):\n%s" % (S(ll.get("checked_at")) or "لا يوجد بعد", S(ll.get("verdict")) or "لا يوجد حكم بعد")


def already_today(rows, writer):
    return any(S(r.get("slot_id")).startswith(TODAY) and S(r.get("updated_by")) == writer for r in rows)


def create(seeds, pillar, writer, brief=""):
    """seeds: list of (slot_id, hook). Inserts into Supabase in one request."""
    body = [{"slot_id": sid, "status": "Idea", "pillar": pillar, "platform": "TikTok", "format": "short", "hook": hook,
             "month": MONTH, "owner": "unclaimed", "updated_by": writer, "version": 1} for sid, hook in seeds]
    if brief:   # round 96 #3: a timely idea carries its «موسمي من» date for the writer
        for b in body:
            b["production_brief"] = brief
    for sid, hook in seeds:
        log("  + %s  %s" % (sid, hook.split("\n")[0][:110]))
    if DRY_RUN or not body:
        if body: log("  [dry-run] would create %d slot(s)" % len(body))
        return
    _avoid_sync_window()
    sb("POST", "slots", body=body, prefer="return=minimal")
    add_history([{"slot_id": sid, "status": "Idea", "changed_by": writer, "note": json.dumps({"seed": pillar})} for sid, _ in seeds])


# ---------------- anime (AniList) ----------------
ANIME_Q = ("query { Page(page: 1, perPage: 50) { media(status_in: [RELEASING], type: ANIME, format_in: [TV, ONA], sort: TRENDING_DESC, isAdult: false) "
           "{ id title { romaji english } description(asHtml: false) format status seasonYear episodes averageScore popularity trending genres siteUrl "
           "studios(isMain: true) { nodes { name } } nextAiringEpisode { episode airingAt } } } }")
BLOCK = ("Ecchi", "Hentai", "Mahou Shoujo")
ANIME_SEASONAL_MAX = 2   # round 97 #1 (2026-10-27): the weekly trending-season seeds, most popular first
KIDS = re.compile(r"precure|pok[eé]mon|pocket monsters|beyblade|digimon|bandori|bang dream|aikatsu|pretty cure|shinkalion|yo-kai", re.I)


def synopsis(m, n=450):
    """Round 73 #3: AniList's own story summary (English), cleaned and cut, so the writer and both judges have the real
    plot instead of a genre list - most Anime send-backs were invented plots (2026-10-15 203490, 2026-10-17 212799). Pure."""
    s = re.sub(r"<[^>]+>", " ", S(m.get("description")))
    s = re.sub(r"[(\[](Source|Written by|Note)[^)\]]*[)\]]", " ", s, flags=re.I)
    s = re.sub(r"\s+", " ", s.replace("——", "—").replace("%", " percent")).strip()
    if len(s) > n:
        s = s[:n].rsplit(" ", 1)[0] + "…"
    return s


def story(m):
    s = synopsis(m)
    return (" — القصة حسب AniList (بالإنجليزية، للحقائق فقط): " + s) if len(s) > 40 else ""


def run_anime(rows, ops):
    if already_today(rows, "gh:anime-seeder") and not DRY_RUN:
        log("anime: seeds already created today — steps aside"); return
    code, txt = _req("https://graphql.anilist.co", "POST", dict(UA, **{"Content-Type": "application/json"}), {"query": ANIME_Q, "variables": {}}, timeout=30)
    if code != 200:
        raise RuntimeError("AniList -> HTTP %s: %s" % (code, txt[:200]))
    media = ((json.loads(txt).get("data") or {}).get("Page") or {}).get("media") or []
    recent = set()
    for r in rows:
        if age_days(r.get("slot_id")) > 30: continue
        h = S(r.get("hook"))
        if "بذرة آلية" in h and "تحتاج مراجعة" not in h: continue
        m = re.search(r"anilist\.co/anime/(\d+)", h + " " + S(r.get("production_brief")))
        if m: recent.add(m.group(1))
    now = dt.datetime.now(dt.timezone.utc).timestamp()
    picked, per_genre, skipped_recent, skipped_kids = [], {}, 0, 0
    for m in media:
        if not m or m.get("status") != "RELEASING": continue
        a = m.get("nextAiringEpisode") or {}
        if not a.get("airingAt") or not (now - 14 * 86400 < a["airingAt"] < now + 7 * 86400): continue
        genres = m.get("genres") or []
        if any(g in BLOCK for g in genres): continue
        tt = m.get("title") or {}
        if KIDS.search(S(tt.get("romaji")) + " " + S(tt.get("english"))): skipped_kids += 1; continue
        if str(m.get("id")) in recent: skipped_recent += 1; continue
        key = genres[0] if genres else "other"
        if per_genre.get(key, 0) >= 2: continue
        per_genre[key] = per_genre.get(key, 0) + 1
        picked.append(m)
    # round 97 #1 (2026-10-27, approved by the owner): the most popular only (AniList popularity = people who list it).
    # 26 trending-season videos in the 30 days to 2026-10-27 averaged 23 YouTube views and none reached 200; famous
    # anime averaged 229, 4 of 15 above 200. The seeder runs once a week, so this is 2 a week.
    picked = sorted(picked, key=lambda m: -int(m.get("popularity") or 0))[:ANIME_SEASONAL_MAX]
    tail, seeds = learn_tail(ops), []
    for m in picked:
        tt, a = m.get("title") or {}, m["nextAiringEpisode"]
        studio = S((((m.get("studios") or {}).get("nodes") or [{}])[0] or {}).get("name"))
        when = dt.datetime.fromtimestamp(a["airingAt"], RIYADH)
        when_s = "%s %d %s %s" % (when.strftime("%A"), when.day, when.strftime("%B"), when.strftime("%H:%M"))
        brief = ("[بذرة آلية — تحتاج مراجعة] موسم يُعرض الآن ويتصدّر الرواج: %s (%s) — النوع: %s — الحلقة %s تنزل %s بتوقيت السعودية. استوديو: %s. المصدر: %s"
                 "\n\nملاحظة: العنوان بالإنجليزية من AniList — اكتب اسماً عربياً مألوفاً للجمهور الخليجي في الخطّاف.%s"
                 % (S(tt.get("english")) or S(tt.get("romaji")), S(tt.get("romaji")), ", ".join((m.get("genres") or [])[:3]), a.get("episode"),
                    when_s, studio, S(m.get("siteUrl")) + story(m), tail))   # round 73 #3
        seeds.append(("%s-TT-%s" % (STAMP, m["id"]), brief))
    log("anime: %d trending, %d picked (skipped: %d recent, %d kids)" % (len(media), len(seeds), skipped_recent, skipped_kids))
    create(seeds, "Anime", "gh:anime-seeder")


# ---------------- Steam ----------------
NOT_GAME = re.compile(r"^steam (frame|deck|controller|link|machine)\b|accessor|\bkit\b|soundtrack|\bdlc\b|\bdemo\b|season pass|\bupgrade\b|\bbundle\b|\bpack\b|playtest|\bost\b", re.I)


# round 92 #3 (2026-10-24, approved by the owner): 30 Steam ideas waited on 2026-10-24 and not one was published in the 30
# days before - most were small new releases (Pikabuu: Home at 6 USD). Only Saudi top sellers, or a new release /
# special with STEAM_BIG_MIN Steam reviews or more, become seeds; a Steam idea still waiting 30 days goes to the archive.
STEAM_BIG_MIN = 5000
STEAM_LOOKUPS = 12
_BIG = {}


def big_enough(appid):
    """Whether a Steam game has STEAM_BIG_MIN reviews (appdetails recommendations); unknown counts as small."""
    if appid in _BIG:
        return _BIG[appid]
    if len(_BIG) >= STEAM_LOOKUPS:
        return False
    n = 0
    try:
        code, txt = _req("https://store.steampowered.com/api/appdetails?appids=%s&cc=sa&l=english" % appid, "GET", UA, timeout=20)
        d = ((json.loads(txt) or {}).get(str(appid)) or {}) if code == 200 else {}
        n = int(((d.get("data") or {}).get("recommendations") or {}).get("total") or 0)
    except Exception as e:  # noqa: BLE001 - a failed lookup keeps the game out
        log("  steam appdetails %s failed: %s" % (appid, e))
    _BIG[appid] = n >= STEAM_BIG_MIN
    return _BIG[appid]


def expire_steam(rows):
    old = [r for r in rows if S(r.get("status")) == "Idea" and re.search(r"-TT-S\d+$", S(r.get("slot_id")))
           and age_days(r.get("slot_id")) > 30]
    for r in old:
        log("  steam idea %s waited over 30 days - archived" % r["slot_id"])
        if DRY_RUN:
            continue
        update_slot(r["slot_id"], {"status": "Blocked", "updated_by": "gh:steam-seeder:expire", "version": int(r.get("version") or 0) + 1})
        add_history([{"slot_id": r["slot_id"], "status": "Blocked", "changed_by": "gh:steam-seeder:expire",
                      "note": "الدور 92 #3: فكرة Steam انتظرت فوق 30 يوم وما انكتبت — رجعت للأرشيف"}])
    return len(old)


def run_steam(rows, ops):
    if already_today(rows, "gh:steam-seeder") and not DRY_RUN:
        log("steam: seeds already created today — steps aside"); return
    expire_steam(rows)   # round 92 #3
    code, txt = _req("https://store.steampowered.com/api/featuredcategories?cc=sa&l=english", "GET", UA, timeout=20)
    body = {}
    try:
        body = json.loads(txt) if code == 200 else {}
    except ValueError:
        body = {}
    if code != 200 or not body.get("top_sellers"):
        log("steam: store API -> HTTP %s" % code)
        put_state("t2-steamseeds", "STEAMSEEDS-FAIL", {"created": 0, "reason": "steam http %s" % code,
                  "note": "steam http … = واجهة Steam لم ترد (حكم سيئ). nothing new = كل المرشحين سبق ذكرهم أو ليسوا ألعاباً (سليم)."}, writer="gh:steam-seeder")
        return
    existing = "\n".join(S(r.get("hook")).lower() + " " + S(r.get("title_seo")).lower() for r in rows)
    seen, out, skipped = set(), [], []
    for key, label in (("top_sellers", "الأكثر مبيعاً"), ("new_releases", "إصدار جديد"), ("specials", "عرض مخفّض")):
        for g in (body.get(key) or {}).get("items") or []:
            name = S(g.get("name"))
            if not name or name.lower() in seen: continue
            if g.get("type") != 0 or NOT_GAME.search(name): skipped.append(name); seen.add(name.lower()); continue
            if not (g.get("windows_available") or g.get("mac_available") or g.get("linux_available")): continue
            if name.lower() in existing: continue
            if key != "top_sellers" and not big_enough(g.get("id")):   # round 92 #3: small games stay out
                skipped.append(name + " (small)"); seen.add(name.lower()); continue
            seen.add(name.lower())
            price = ("%d %s" % (int(g["final_price"] / 100 + 0.5), S(g.get("currency")))) if g.get("final_price") is not None else ""
            out.append({"id": g.get("id"), "name": name, "label": label, "price": price, "discount": g.get("discount_percent") or 0,
                        "url": "https://store.steampowered.com/app/%s" % g.get("id")})
            if sum(1 for o in out if o["label"] == label) >= 2: break
        if len(out) >= 6: break
    out = out[:6]
    tail, seeds = learn_tail(ops), []
    for g in out:
        hook = ("[بذرة آلية — تحتاج مراجعة] Steam: %s — %s%s%s. المصدر: %s\n\nملاحظة: المحوّل يكتب الخطّاف بالعربية من زاوية لعب محددة، لا من السعر أو الخصم (يتغيّر).%s"
                % (g["name"], g["label"], (" (خصم %s٪)" % g["discount"]) if g["discount"] else "", ("، السعر " + g["price"]) if g["price"] else "", g["url"], tail))
        seeds.append(("%s-TT-S%s" % (STAMP, g["id"]), hook))
    log("steam: %d new game(s): %s" % (len(out), ", ".join(g["name"] for g in out)))
    create(seeds, "Gaming", "gh:steam-seeder")
    if out:
        put_state("t2-steamseeds", "STEAMSEEDS-OK", {"created": len(out), "games": [g["name"] for g in out], "reason": ""}, writer="gh:steam-seeder")
    else:
        put_state("t2-steamseeds", "STEAMSEEDS-EMPTY-OK", {"created": 0, "reason": "nothing new", "skipped": skipped[:10],
                  "note": "steam http … = واجهة Steam لم ترد (حكم سيئ). nothing new = كل المرشحين سبق ذكرهم أو ليسوا ألعاباً (سليم)."}, writer="gh:steam-seeder")


# ---------------- gardening (Gemini) ----------------
MONTHS = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]
# round 100 #1 (2026-10-30, approved by the owner): three of the four ideas are harvest vegetables in a bucket or pot (see
# lanes.VEG) - about 800 YouTube views a video against 44 for herbs and kitchen scraps; scraps only for the free fourth.
GARDEN_PROMPT = """أنت محرر أفكار لمحور الزراعة المنزلية في قناة Tokyo — فيديوهات قصيرة باللهجة الخليجية لجمهور ١٦-٣٥ في السعودية والخليج، يعيش أغلبه في شقق وبيوت ببلكونة أو حوش صغير.

الشهر الحالي: %s (والشهر القادم: %s). المناخ: حر وجاف أغلب السنة، رطوبة عالية على السواحل، شتاء معتدل قصير.

هذه مواضيع تناولتها القناة في الزراعة من قبل — ممنوع تكرار نفس النبتة بنفس الزاوية:
%s

اقترح 4 أفكار جديدة لفيديوهات قصيرة. شروط كل فكرة:
- نبتة أو ممارسة محددة باسمها، تناسب هذا الشهر تحديداً في الخليج (موسم زراعة، أو مشكلة موسمية، أو تحضير للشهر القادم).
- زاوية عملية بنتيجة ملموسة: رقم أو سعر أو مدة أو خطأ شائع — لا نصائح عامة.
- تنفع في بلكونة أو شباك أو حوش صغير، بتكلفة بسيطة.
- لا تكرر النعناع إلا بزاوية جديدة كلياً، ولا تكرر نفس الخضرة مرتين في نفس الدفعة.
- ثلاث أفكار من الأربع خضار تنحصد في سطل أو أصيص بالبلكونة: طماطم، خيار، فلفل، فراولة، باذنجان، كوسة، سبانخ، خس — بنتيجة الحصاد ومدته (في يوتيوب جاب هالنوع حوالي 800 مشاهدة للفيديو: فراولة 1030، سبانخ 1027، خيار 980، فلفل 974، مقابل 44 للأعشاب وبقايا المطبخ). الفكرة الرابعة حرة: عشبة أو بقايا مطبخ أو نبتة زينة.
- لا ادعاءات طبية.
- «ازرعها من بقايا مطبخك» (فص ثوم، جذور بصل أو كراث، رأس خس) تنفع للفكرة الرابعة بس، بنتيجة رقمية ومدة — تجيب في تيك توك أكثر شوي، بس في يوتيوب ما تعدت 101 مشاهدة.
- فكرتين من الأربع على الأقل بزاوية «بلكونة الرياض» أو وعاء ببلاش (جيك موية، كرتون حليب، علبة فاضية): مكان محدد في البيت (شمس الصبح، ظل جزئي، شباك المطبخ) بنتيجة رقمية — هذا النوع جاب أعلى مشاهدات الزراعة في يوتيوب عندنا (برج فراولة من جيك موية، وسبانخ البلكونة، ونباتات الوسم لبلكونة الرياض: كل واحد فوق 1000 مشاهدة). الفكرة الوحدة تقدر تجمع الشرطين.

أخرج JSON فقط بلا أي نص آخر وبلا علامات كود:
[{"plant":"اسم النبتة","angle":"الزاوية في جملة واحدة","why_now":"لماذا هذا الشهر"}]"""


def run_garden(rows, ops):
    if already_today(rows, "gh:garden-seeder") and not DRY_RUN:
        log("garden: seeds already created today — steps aside"); return
    month, nxt = MONTHS[NOW.month - 1], MONTHS[NOW.month % 12]
    garden = [r for r in rows if S(r.get("pillar")) == "Gardening"]
    lines = [re.sub(r"\s+", " ", S(r.get("hook")).split("\n")[0] + " " + S(r.get("production_brief")).split("\n")[0]).strip()[:160] for r in garden]
    covered = "\n".join("- " + x for x in [x for x in lines if x][:60])
    ideas = []
    for attempt in range(3):
        try:
            out, _ = llm(GARDEN_PROMPT % (month, nxt, covered), temperature=0.9)
            m = re.search(r"\[[\s\S]*\]", out)
            ideas = [x for x in (json.loads(m.group(0)) if m else []) if isinstance(x, dict) and S(x.get("plant")) and S(x.get("angle"))][:4]
        except (RuntimeError, ValueError) as e:
            log("  gemini attempt %d: %s" % (attempt + 1, e)); ideas = []
        if ideas: break
    if not ideas:
        raise SystemExit("بذّار الزراعة: Gemini لم يُرجع أفكاراً صالحة")
    seeds = [("%s-TT-G%d" % (STAMP, i), "[بذرة آلية — تحتاج مراجعة] زراعة: %s — الزاوية: %s — لماذا الآن: %s\n\nملاحظة: فكرة موسمية مولّدة لشهر %s — اكتب الخطّاف من النتيجة العملية لا من الوصف."
              % (S(x.get("plant")), S(x.get("angle")), S(x.get("why_now")), month)) for i, x in enumerate(ideas, 1)]
    log("garden: %d idea(s) for %s (%d gardening slots known, %d seeds pending)" % (len(seeds), month, len(garden),
        sum(1 for r in garden if S(r.get("status")) == "Idea" and "بذرة آلية — تحتاج مراجعة" in S(r.get("hook")))))
    create(seeds, "Gardening", "gh:garden-seeder")



# ---------------- anime evergreen (round 26 #2) ----------------
# On 2026-10-03 the writer found 0 anime ideas while anime was the pillar furthest below target: anime ideas came only
# from the AniList airing-trend list. When anime ideas + pending anime seeds drop below 6, Gemini proposes 4 evergreen
# angles (rankings, character comparisons, debated moments) as seeds; the seed converter turns them into hooks.
# Daily via the clock (JOB=evergreen) and in the Saturday all-run; steps aside when the pool is healthy or ran today.
ANIME_EVERGREEN_PROMPT = '''أنت محرر أفكار لمحور الأنمي في قناة Tokyo — فيديوهات قصيرة باللهجة الخليجية لجمهور ١٦-٣٥ في السعودية والخليج.
الفيديو تعليق صوتي فوق صور مولّدة أصلية؛ لا لقطات من أي أنمي، فالفكرة لازم تُفهم بالسماع وحده.

هذه مواضيع أنمي تناولتها القناة مؤخراً — ممنوع تكرار نفس العمل بنفس الزاوية:
%s

اقترح 6 أفكار جديدة «دائمة» لا تعتمد على موسم يُعرض الآن. شروط كل فكرة:
- عمل أنمي مشهور يعرفه الجمهور الخليجي (اسمه المألوف بالعربي أو الإنجليزي)، أو مقارنة بين عملين أو شخصيتين.
- زاوية تشد من أول جملة: رأي جدلي، ترتيب صادم، مقارنة قوة، لحظة محددة باسم الشخصية والآرك، أو خطأ شائع عند المشاهدين.
- بلا أنميات أطفال، وبلا محتوى للكبار، وبلا حرق نهايات أعمال تُعرض الآن.
- نوّع بين الشونين والسينين والأعمال الكلاسيكية.
أخرج مصفوفة JSON فقط بلا أي شرح، كل عنصر كائن فيه المفاتيح work و angle و why.'''
EVERGREEN_NOTE = chr(10) * 2 + 'ملاحظة: فكرة غير مرتبطة بموسم يُعرض — اكتب الخطّاف من الرأي أو الترتيب نفسه، يُفهم بالسماع.'


# round 54 #1 (2026-10-12): Anime became 40% of the split while its pool was the smallest (19 ideas + 2 seeds against
# 31/27 for Gaming/Gardening) - the evergreen top-up now keeps anime ideas + seeds at 30 (its share of a 75-idea pool),
# six angles a day until it gets there.
ANIME_MIN = 30
ANIME_FAMOUS_MIN = 18   # round 85 #2: famous / evergreen anime ideas + seeds kept waiting, whatever the trending count


def run_anime_evergreen(rows, ops):
    if already_today(rows, 'gh:anime-evergreen') and not DRY_RUN:
        log('anime-evergreen: seeds already created today - steps aside'); return
    anime = [r for r in rows if S(r.get('pillar')) == 'Anime']
    waiting = [r for r in anime if S(r.get('status')) == 'Idea' and not S(r.get('script')) and not S(r.get('video_url'))]
    ideas = [r for r in waiting if len(S(r.get('hook'))) > 25 and 'بذرة آلية' not in S(r.get('hook')) and not S(r.get('hook')).startswith('[')]
    seeds_pending = [r for r in waiting if 'بذرة آلية — تحتاج مراجعة' in S(r.get('hook'))]
    import lanes
    famous = [r for r in ideas + seeds_pending if lanes.is_famous_anime(r)]
    if len(ideas) + len(seeds_pending) >= ANIME_MIN and len(famous) >= ANIME_FAMOUS_MIN:   # round 54 #1: was 6 · round 85 #2
        log('anime-evergreen: pool healthy (%d ideas + %d seeds) - nothing to add' % (len(ideas), len(seeds_pending))); return
    lines = [' '.join(S(r.get('hook')).splitlines()[0].split())[:140] for r in anime if S(r.get('hook')).strip() and not S(r.get('hook')).startswith('[')]
    covered = chr(10).join('- ' + x for x in [x for x in lines if x][-60:])
    picked = []
    for attempt in range(3):
        try:
            out, _ = llm(ANIME_EVERGREEN_PROMPT % covered, temperature=0.9)
            a, b = out.find('['), out.rfind(']')
            data = json.loads(out[a:b + 1]) if a >= 0 and b > a else []
            picked = [x for x in data if isinstance(x, dict) and S(x.get('work')) and S(x.get('angle'))][:6]
        except (RuntimeError, ValueError) as e:
            log('  gemini attempt %d: %s' % (attempt + 1, e)); picked = []
        if picked: break
    if not picked:
        raise SystemExit('بذّار الأنمي الدائم: Gemini لم يُرجع أفكاراً صالحة')
    seeds = [('%s-TT-E%d' % (STAMP, i), '[بذرة آلية — تحتاج مراجعة] أنمي (فكرة دائمة): %s — الزاوية: %s — ليش يشد: %s' % (S(x.get('work')), S(x.get('angle')), S(x.get('why'))) + EVERGREEN_NOTE)
             for i, x in enumerate(picked, 1)]
    log('anime-evergreen: %d seed(s) (pool was %d ideas + %d seeds)' % (len(seeds), len(ideas), len(seeds_pending)))
    create(seeds, 'Anime', 'gh:anime-evergreen')


# ---------------- famous games evergreen (round 92 #1) ----------------
# Famous games lead Gaming three to one (agents/lanes.py), but on 2026-10-24 only 12 of 59 Gaming ideas were about one.
# Daily (JOB=evergreen) this keeps GAMES_FAMOUS_MIN famous-game ideas + seeds waiting, four angles a day at most; the
# 09:25 top-up converts them (-TT-F<n>) whatever the Gaming pool size.
GAMES_FAMOUS_MIN = 10
GAMES_EVERGREEN_PROMPT = '''أنت محرر أفكار لمحور الألعاب في قناة Tokyo — فيديوهات قصيرة باللهجة الخليجية لجمهور ١٦-٣٥ في السعودية والخليج.
الفيديو تعليق صوتي فوق صور مولّدة أصلية؛ لا لقطات من أي لعبة، فالفكرة لازم تُفهم بالسماع وحده.

هذه مواضيع ألعاب تناولتها القناة مؤخراً أو تنتظر — ممنوع تكرار نفس اللعبة بنفس الزاوية:
%s

اقترح 4 أفكار جديدة «دائمة» عن ألعاب مشهورة يعرفها الجمهور الخليجي (مثل ماين كرافت، كول أوف ديوتي، جي تي ايه، فورتنايت، EA FC، إلدن رينغ، زيلدا، بوكيمون، فاينل فانتسي، روبلوكس). شروط كل فكرة:
- لعبة مشهورة باسمها المألوف بالعربي أو الإنجليزي، والفكرة مو خبر نزول ولا مربوطة بتاريخ.
- زاوية تشد من أول جملة: تحدي، أو قصة لاعب، أو قرار صعب داخل اللعبة، أو سر يجهله أغلب اللاعبين، أو بناء بطابع سعودي في ماين كرافت.
- بلا أرقام ولا أسعار ولا تواريخ، وبلا إعدادات أو تجميعات أو قوائم نصايح.
أخرج مصفوفة JSON فقط بلا أي شرح، كل عنصر كائن فيه المفاتيح game و angle و why.'''
GAMES_EVERGREEN_NOTE = chr(10) * 2 + 'ملاحظة: فكرة دائمة عن لعبة مشهورة، مو خبر — اكتب الخطّاف من التحدي أو القصة نفسها، يُفهم بالسماع.'


def run_games_evergreen(rows, ops):
    if already_today(rows, 'gh:games-evergreen') and not DRY_RUN:
        log('games-evergreen: seeds already created today - steps aside'); return
    import lanes
    games = [r for r in rows if S(r.get('pillar')) == 'Gaming']
    waiting = [r for r in games if S(r.get('status')) == 'Idea' and not S(r.get('script')) and not S(r.get('video_url'))]
    famous = [r for r in waiting if lanes.is_famous_game(r)]
    if len(famous) >= GAMES_FAMOUS_MIN:
        log('games-evergreen: %d famous-game ideas/seeds waiting - nothing to add' % len(famous)); return
    lines = [' '.join(S(r.get('hook')).splitlines()[0].split())[:140] for r in games if S(r.get('hook')).strip() and not S(r.get('hook')).startswith('[')]
    covered = chr(10).join('- ' + x for x in [x for x in lines if x][-60:])
    picked = []
    for attempt in range(3):
        try:
            out, _ = llm(GAMES_EVERGREEN_PROMPT % covered, temperature=0.9)
            a, b = out.find('['), out.rfind(']')
            data = json.loads(out[a:b + 1]) if a >= 0 and b > a else []
            picked = [x for x in data if isinstance(x, dict) and S(x.get('game')) and S(x.get('angle'))][:4]
        except (RuntimeError, ValueError) as e:
            log('  games-evergreen attempt %d: %s' % (attempt + 1, e)); picked = []
        if picked: break
    if not picked:
        raise SystemExit('بذّار الألعاب المشهورة: ما رجعت أفكار صالحة')
    seeds = [('%s-TT-F%d' % (STAMP, i), '[بذرة آلية — تحتاج مراجعة] ألعاب (لعبة مشهورة): %s — الزاوية: %s — ليش يشد: %s'
              % (S(x.get('game')), S(x.get('angle')), S(x.get('why'))) + GAMES_EVERGREEN_NOTE) for i, x in enumerate(picked, 1)]
    log('games-evergreen: %d seed(s) (famous waiting was %d)' % (len(seeds), len(famous)))
    create(seeds, 'Gaming', 'gh:games-evergreen')


# ---------------- One Piece lane (round 84 #3) ----------------
# One Piece: 292 TikTok views, 0.43 3-second hold and 6.7 s watch against 243 / 0.27 / 3.2 for other anime (4 vs 25
# videos to 2026-10-20). The writer leads Anime with a One Piece idea while it is under a quarter of the recent Anime
# scripts (agents/lanes.py); this keeps ONEPIECE_MIN One Piece ideas or seeds waiting, three angles a day at most.
ONEPIECE_MIN = 3
ONEPIECE_PROMPT = """أنت محرر أفكار لمحور الأنمي في قناة Tokyo — فيديوهات قصيرة باللهجة الخليجية لجمهور ١٦-٣٥ في السعودية والخليج.
الفيديو تعليق صوتي فوق صور مولّدة أصلية؛ لا لقطات من الأنمي، فالفكرة لازم تُفهم بالسماع وحده.
ون بيس أقوى أنمي في القناة: يمسك المشاهد أول ٣ ثواني أكثر من أي أنمي ثاني. هذه زوايا ون بيس تناولتها القناة أو تنتظر — ممنوع تكرارها:
%s

اقترح 3 أفكار ون بيس جديدة. شروط كل فكرة:
- لحظة أو قرار أو شخصية محددة باسمها وباسم الآرك (مثل أوهارا، إنيس لوبي، مارينفورد، وانو، إيغ هيد)، من أحداث صارت فعلاً في الأنمي.
- زاوية تشد من أول جملة: رأي جدلي، أو ترتيب صادم، أو لحظة يختلف عليها الفانز.
- بلا أرقام حلقات ولا تواريخ عرض، وبلا حرق أحداث ما انعرضت في الأنمي.
أخرج مصفوفة JSON فقط بلا أي شرح، كل عنصر كائن فيه المفاتيح arc و angle و why."""


def run_onepiece(rows, ops):
    if already_today(rows, "gh:onepiece-seeder") and not DRY_RUN:
        log("onepiece: seeds already created today - steps aside"); return
    import lanes
    op = [r for r in rows if S(r.get("pillar")) == "Anime" and lanes.ONEPIECE.search(S(r.get("hook")) + " " + S(r.get("title_seo")))]
    waiting = [r for r in op if S(r.get("status")) == "Idea" and not S(r.get("script")) and not S(r.get("video_url"))
               and "[مكررة" not in S(r.get("hook")) and "مختلفة تماماً عن فيديو موجود" not in S(r.get("hook"))   # round 85 #3: sent back as a duplicate
               and ("تحتاج مراجعة" in S(r.get("hook")) or not S(r.get("hook")).startswith("["))]
    if len(waiting) >= ONEPIECE_MIN:
        log("onepiece: %d One Piece idea(s) waiting - nothing to add" % len(waiting)); return
    covered = "\n".join("- " + " ".join(S(r.get("hook")).splitlines()[0].split())[:140] for r in op if S(r.get("hook")).strip()) or "(لا شيء)"
    fact = ""
    try:   # AniList's own summary as the fact line (no anilist.co link: the converter would judge the series' airing status)
        code, txt = _req("https://graphql.anilist.co", "POST", dict(UA, **{"Content-Type": "application/json"}),
                         {"query": "query { Media(id: 21, type: ANIME) { description(asHtml: false) } }", "variables": {}}, timeout=30)
        if code == 200:
            fact = story((json.loads(txt).get("data") or {}).get("Media") or {})
    except Exception as e:  # noqa: BLE001 - the seed is still useful without it
        log("  onepiece: AniList summary skipped (%s)" % e)
    picked = []
    for attempt in range(3):
        try:
            out, _ = llm(ONEPIECE_PROMPT % covered, temperature=0.9)
            a, b = out.find("["), out.rfind("]")
            data = json.loads(out[a:b + 1]) if a >= 0 and b > a else []
            picked = [x for x in data if isinstance(x, dict) and S(x.get("arc")) and S(x.get("angle"))][:3]
        except (RuntimeError, ValueError) as e:
            log("  onepiece attempt %d: %s" % (attempt + 1, e)); picked = []
        if picked: break
    if not picked:
        raise SystemExit("بذّار ون بيس: ما رجعت أفكار صالحة")
    seeds = [("%s-TT-OP%d" % (STAMP, i), "[بذرة آلية — تحتاج مراجعة] أنمي (ون بيس، فكرة دائمة): ون بيس — الآرك: %s — الزاوية: %s — ليش يشد: %s%s"
              % (S(x.get("arc")), S(x.get("angle")), S(x.get("why")), fact) + EVERGREEN_NOTE) for i, x in enumerate(picked, 1)]
    log("onepiece: %d seed(s) (%d One Piece idea(s) were waiting)" % (len(seeds), len(waiting)))
    create(seeds, "Anime", "gh:onepiece-seeder")


# ---------------- gardening top-up (round 31 #5) ----------------
# With 40/30/30 Gardening takes 30% of the writer's picks, but its seasonal seeder ran only in the Saturday all-run, so
# its ideas ran low mid-week (8 ready on 2026-10-04). Same rule as the anime evergreen: when gardening ideas + pending
# gardening seeds drop below GARDEN_MIN, the seasonal Gemini gardening seeder also runs that day (daily via the clock,
# JOB=evergreen at 09:10, before the 09:25 seed top-up converts the new seeds).
GARDEN_MIN = 8   # round 95 #3: Gardening is 30% of the split now


def run_garden_topup(rows, ops):
    garden = [r for r in rows if S(r.get('pillar')) == 'Gardening']
    waiting = [r for r in garden if S(r.get('status')) == 'Idea' and not S(r.get('script')) and not S(r.get('video_url'))]
    ideas = [r for r in waiting if len(S(r.get('hook'))) > 25 and 'بذرة آلية' not in S(r.get('hook')) and not S(r.get('hook')).startswith('[')]
    seeds_pending = [r for r in waiting if 'بذرة آلية — تحتاج مراجعة' in S(r.get('hook'))]
    if len(ideas) + len(seeds_pending) >= GARDEN_MIN:
        log('garden-topup: pool healthy (%d ideas + %d seeds) - nothing to add' % (len(ideas), len(seeds_pending))); return
    log('garden-topup: pool low (%d ideas + %d seeds < %d) - running the seasonal gardening seeder'
        % (len(ideas), len(seeds_pending), GARDEN_MIN))
    run_garden(rows, ops)


# ---------------- search-term seeds (round 90 #2) ----------------
# 73% of the Anime YouTube views of the 30 days to 2026-10-23 came from search, and the terms (youtube.py searchterms,
# ops_state yt-searchterms) were mostly works the channel covered once - المحقق كونان 26 + كونان 24, هجوم العمالقة,
# طوكيو ريفنجرز, سولو ليفلينج - with no second idea waiting. A work whose video brought SEARCH_MIN search views or more
# and has nothing in the pipeline gets one new-angle seed (daily in JOB=evergreen), SEARCH_PER_DAY a day at most.
SEARCH_MIN, SEARCH_PER_DAY = 5, 3
GENERIC = {"انمي", "انمى", "مانجا", "ملخص", "اريد", "افضل", "قصه", "حلقه"}   # generic search words never name a work (normalised)
PIPE = ("Idea", "Scripted", "Approved", "Produced", "Scheduled")


def search_groups(payload, rows, pillar="Anime", min_views=SEARCH_MIN):
    """[(views, label, terms, slot)] - the Anime search terms grouped by the video they led to, best first. Pure."""
    by_id = dict((S(r.get("slot_id")), r) for r in rows)
    groups = {}
    for t in (((payload or {}).get("by_pillar") or {}).get(pillar) or []):
        if not isinstance(t, dict) or not S(t.get("term")).strip() or not t.get("videos"):
            continue
        g = groups.setdefault(S(t["videos"][0]), {"views": 0, "terms": []})
        g["views"] += int(t.get("views") or 0)
        g["terms"].append(S(t.get("term")).strip())
    out = [(g["views"], g["terms"][0], g["terms"], by_id[sid]) for sid, g in groups.items()
           if sid in by_id and g["views"] >= min_views]
    out.sort(key=lambda x: (-x[0], S(x[3].get("slot_id"))))
    return out


def _norm_ar(s):
    s = re.sub("[\u064b-\u0652\u0640]", "", S(s).lower())
    return re.sub("[\u0625\u0623\u0622]", "\u0627", s).replace("\u0629", "\u0647").replace("\u0649", "\u064a")


def in_pipeline(terms, rows, pillar="Anime"):
    """True when an Anime slot still in the pipeline, or seeded here in the last 14 days, names one of the terms. Pure."""
    keys = [k for k in (_norm_ar(t) for t in terms) if len(k.replace(" ", "")) >= 4 and k not in GENERIC]
    for r in rows:
        if S(r.get("pillar")) != pillar:
            continue
        live = S(r.get("status")) in PIPE and not S(r.get("published_url"))
        if not live and not (S(r.get("updated_by")).startswith("gh:search-seeder") and age_days(r.get("slot_id")) <= 14):
            continue
        text = _norm_ar(" ".join(S(r.get(k)) for k in ("hook", "title_seo", "production_brief")))
        if any(k in text for k in keys):
            return True
    return False


def run_search_seeds(rows, ops):
    if already_today(rows, "gh:search-seeder") and not DRY_RUN:
        log("search-seeds: seeds already created today - steps aside"); return
    p = (ops.get("yt-searchterms") or {}).get("payload")
    try:
        p = json.loads(p) if isinstance(p, str) and p.strip() else (p if isinstance(p, dict) else {})
    except ValueError:
        p = {}
    groups = search_groups(p, rows)
    seeds = []
    taken = []
    for views, label, terms, r in groups:
        if len(seeds) >= SEARCH_PER_DAY:
            break
        title = (S(r.get("title_seo")) or S(r.get("hook")).split("\n")[0])[:90]
        # the work's name as the video title spells it - search terms can be misspelt («هوجوم العاماليقا 1», dry run
        # 2026-10-24), and two videos of one work (هجوم العمالقة / نهاية هجوم العمالقة) give one seed, not two
        head = title.split(":")[0].strip() if ":" in title else ""
        label = head if 3 <= len(head) <= 40 else label
        nl = _norm_ar(label)
        if any(t in nl or nl in t for t in taken):
            log("  search-seeds: %s - same work as a seed made in this run" % label); continue
        if in_pipeline([label] + terms, rows):
            log("  search-seeds: %s (%d search views) already has an idea waiting" % (label, views)); continue
        taken.append(nl)
        seeds.append(("%s-TT-Q%d" % (STAMP, len(seeds) + 1),
                      "[بذرة آلية — تحتاج مراجعة] أنمي (فكرة دائمة): %s — الزاوية: زاوية جديدة غير اللي في فيديو «%s» — "
                      "ليش يشد: الناس يبحثون عنه في يوتيوب (%d مشاهدة جت من البحث آخر 30 يوم، أكثر كلمة «%s»)"
                      % (label, title, views, label) + EVERGREEN_NOTE))
    log("search-seeds: %d seed(s) from %d searched work(s)" % (len(seeds), len(groups)))
    create(seeds, "Anime", "gh:search-seeder")


# ---------------- Gardening search-term seeds (round 96 #2) ----------------
# 28% of Gardening's YouTube views (726 in the 30 days to 2026-10-23) came from search - الزراعة المائية, إكليل الجبل,
# زراعة الثوم, الباذنجان من البذور, البصل الأخضر. Same rule as the Anime search seeds with smaller numbers: a plant video
# whose search terms brought SEARCH_MIN_GARDEN views (only terms about gardening or that plant count - other channels'
# names do not) and has nothing in the pipeline gets one new-angle seed, SEARCH_PER_DAY_GARDEN a day at most.
SEARCH_MIN_GARDEN, SEARCH_PER_DAY_GARDEN = 3, 2
GARDEN_WORDS = re.compile("زراع|نبات|نبته|بذور|بذر|شتل|سماد|تربه|مائيه|بلكون|حديق")


def garden_search_groups(payload, rows):
    """Round 96 #2: the Gardening search groups, terms about something else left out. Pure."""
    by_id = dict((S(r.get("slot_id")), r) for r in rows)
    groups = {}
    for t in (((payload or {}).get("by_pillar") or {}).get("Gardening") or []):
        if not isinstance(t, dict) or not S(t.get("term")).strip() or not t.get("videos"):
            continue
        sid = S(t["videos"][0])
        r = by_id.get(sid)
        if not r:
            continue
        title = (S(r.get("title_seo")) or S(r.get("hook")).split("\n")[0])[:90]
        head = _norm_ar(title.split(":")[0].strip()) if ":" in title else ""
        term = _norm_ar(t.get("term"))
        bare = head[2:] if head.startswith("ال") else head
        if not (GARDEN_WORDS.search(term) or (len(bare) >= 3 and bare in term)):
            continue
        g = groups.setdefault(sid, {"views": 0, "terms": []})
        g["views"] += int(t.get("views") or 0)
        g["terms"].append(S(t.get("term")).strip())
    out = [(g["views"], g["terms"][0], g["terms"], by_id[sid]) for sid, g in groups.items() if g["views"] >= SEARCH_MIN_GARDEN]
    out.sort(key=lambda x: (-x[0], S(x[3].get("slot_id"))))
    return out


def run_search_seeds_garden(rows, ops):
    if already_today(rows, "gh:search-seeder-garden") and not DRY_RUN:
        log("garden search-seeds: seeds already created today - steps aside"); return
    p = (ops.get("yt-searchterms") or {}).get("payload")
    try:
        p = json.loads(p) if isinstance(p, str) and p.strip() else (p if isinstance(p, dict) else {})
    except ValueError:
        p = {}
    groups = garden_search_groups(p, rows)
    seeds, taken = [], []
    for views, top, terms, r in groups:
        if len(seeds) >= SEARCH_PER_DAY_GARDEN:
            break
        title = (S(r.get("title_seo")) or S(r.get("hook")).split("\n")[0])[:90]
        head = title.split(":")[0].strip() if ":" in title else ""
        label = head if 3 <= len(head) <= 40 else top
        nl = _norm_ar(label)
        if any(t in nl or nl in t for t in taken):
            continue
        if in_pipeline([label] + terms, rows, "Gardening"):
            log("  garden search-seeds: %s (%d search views) already has an idea waiting" % (label, views)); continue
        taken.append(nl)
        seeds.append(("%s-TT-GQ%d" % (STAMP, len(seeds) + 1),
                      "[بذرة آلية — تحتاج مراجعة] زراعة: %s — الزاوية: زاوية عملية جديدة لبلكونة الرياض غير اللي في فيديو «%s» — "
                      "ليش يشد: الناس يبحثون عنه في يوتيوب (%d مشاهدة جت من البحث آخر 30 يوم، أكثر كلمة «%s»)"
                      % (label, title, views, top)))
    log("garden search-seeds: %d seed(s) from %d searched plant video(s)" % (len(seeds), len(groups)))
    create(seeds, "Gardening", "gh:search-seeder-garden")


# ---------------- monthly planting calendar (round 96 #3) ----------------
# «ماذا نزرع في شهر 10» brought YouTube search views. From the 20th, one Gardening idea for next month's planting calendar
# on a Riyadh balcony, held by the writer until the 1st (production_brief «موسمي من <1st>»; lanes.EVENT puts it first).
# round 99 (2026-10-30): it also carries «آخر موعد نشر <1st + 6>», so the dispatcher renders it and the publisher puts it
# first on the 1st (lanes.DEADLINE) - November's had none and would have waited behind the planned queue to the 2nd-3rd.
def run_month_calendar(rows, ops):
    if NOW.day < 20:
        log("month-calendar: before the 20th - nothing yet"); return
    first = (NOW.date().replace(day=1) + dt.timedelta(days=32)).replace(day=1)
    tag = "تقويم شهري %s" % first.strftime("%Y-%m")
    if any(tag in S(r.get("production_brief")) for r in rows):
        log("month-calendar: %s already queued" % tag); return
    name = MONTHS[first.month - 1]
    hook = ("وش تزرع في %s في بلكونة الرياض؟ نبتتين أو ثلاث تناسب جو %s تحديداً، ولكل وحدة الوعاء والمكان والشمس "
            "والمدة لين الحصاد." % (name, name))
    create([("%s-TT-CAL%s" % (STAMP, first.strftime("%m")), hook)], "Gardening", "gh:month-calendar",
           brief="موسمي من %s — %s (الدور 96 #3): فيديو أول الشهر عن زراعة %s في بلكونة الرياض\n\nآخر موعد نشر %s (الدور 99: ينرندر وينزل يوم 1 أول شي)" % (first.isoformat(), tag, name, (first + dt.timedelta(days=6)).isoformat()))


def run_evergreen(rows, ops):
    """Round 31 #5: the daily JOB=evergreen tops up both pools that run dry between Saturdays - anime, then gardening.
    The Saturday all-run uses anime_evergreen alone, because its own garden step already runs the gardening seeder."""
    failed = []
    for name, fn in (('anime-evergreen', run_anime_evergreen), ('onepiece', run_onepiece), ('garden-topup', run_garden_topup), ('search-seeds', run_search_seeds), ('games-evergreen', run_games_evergreen), ('garden-search-seeds', run_search_seeds_garden), ('month-calendar', run_month_calendar)):   # round 96 #2 #3   # round 84 #3 · round 90 #2 · round 92 #1
        try:
            fn(rows, ops)
        except (RuntimeError, SystemExit) as e:   # one pool failing must not stop the other
            log('!! %s failed: %s' % (name, e)); failed.append(name)
    if failed:
        raise SystemExit('evergreen failed: ' + ', '.join(failed))


# ---------------- PS5 strategy games (catalog) ----------------
def load_catalog():
    cat = _get("games.json")
    if isinstance(cat, dict) and isinstance(cat.get("games"), list):
        return cat["games"], "bucket"
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "games.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return (data.get("games") if isinstance(data, dict) else data) or [], "repo"
    return [], "none"


def save_catalog(games):
    if DRY_RUN:
        log("  [dry-run] would save games.json (%d games)" % len(games)); return
    code, txt = _req(SUPABASE_URL + "/storage/v1/object/" + BUCKET + "/games.json", "POST",
                     _h({"Content-Type": "application/json", "x-upsert": "true", "cache-control": "max-age=0"}),
                     {"updated_at": NOW.strftime("%Y-%m-%d %H:%M"), "games": games})
    if code >= 300:
        raise RuntimeError("storage PUT games.json -> HTTP %d: %s" % (code, txt[:200]))


def run_games(rows, ops):
    if already_today(rows, "gh:game-seeder") and not DRY_RUN:
        log("games: seeds already created today — steps aside"); return
    games, source = load_catalog()
    games = [g for g in games if isinstance(g, dict) and S(g.get("airtable_id"))]
    fix = ("GAMES-WAIT-OK = الكتالوج لم يُستورد بعد (حد Airtable) — انتظار معروف لا عطل، وبذّار Steam يغطي الألعاب. "
           "GAMES-EMPTY = الكتالوج موجود لكن نفدت الألعاب المؤهلة — يحتاج إضافة")
    if not games:
        log("games: catalog empty (%s) — GAMES-WAIT-OK" % source)
        put_state("t2-gameseed", "GAMES-WAIT-OK", {"reason": "جدول games فارغ — لم يُستورد الكتالوج بعد", "rows_in_games_table": 0,
                  "store": "ops-state/games.json", "fix": fix}, writer="gh:game-seeder"); return
    num = lambda v: float(v) if S(v) not in ("", "None") else 0.0
    eligible = sorted([g for g in games if S(g.get("status")) == "Shortlisted" and num(g.get("shorts_score")) >= 3],
                      key=lambda g: -num(g.get("shorts_score")))[:5]
    if not eligible:
        log("games: %d in catalog, none Shortlisted with score >= 3 — GAMES-EMPTY" % len(games))
        put_state("t2-gameseed", "GAMES-EMPTY", {"reason": "لا توجد لعبة Shortlisted بتقييم 3 فأكثر — الكتالوج يحتاج إضافة",
                  "rows_in_games_table": len(games), "store": "ops-state/games.json", "fix": fix}, writer="gh:game-seeder"); return
    tail, seeds = learn_tail(ops), []
    for g in eligible:
        brief = ("[بذرة آلية — تحتاج مراجعة] لعبة استراتيجية على PS5: %s — النوع: %s. الزاوية: %s السعر التقريبي %s دولار (%s ريال). "
                 "تقييم الشورتس %s/5. تحقق من سعر المتجر السعودي وحالة PS Plus قبل التصوير.%s"
                 % (S(g.get("game")), S(g.get("genre_ar")), S(g.get("content_angle_ar")), S(g.get("price_usd")), S(g.get("price_sar")),
                    S(g.get("shorts_score")), tail))
        seeds.append(("%s-GM-%s" % (STAMP, S(g["airtable_id"])), brief))
    log("games: %d in catalog (%s), %d picked: %s" % (len(games), source, len(eligible), ", ".join(S(g.get("game")) for g in eligible)))
    create(seeds, "Gaming", "gh:game-seeder")
    picked = {S(g["airtable_id"]) for g in eligible}
    for g in games:
        if S(g.get("airtable_id")) in picked: g["status"] = "Scripted"
    save_catalog(games)
    put_state("t2-gameseed", "GAMES-OK", {"created": len(eligible), "games": [S(g.get("game")) for g in eligible],
              "left_eligible": sum(1 for g in games if S(g.get("status")) == "Shortlisted" and num(g.get("shorts_score")) >= 3),
              "rows_in_games_table": len(games), "store": "ops-state/games.json"}, writer="gh:game-seeder")


def run_guard(rows, ops):
    MARK, EXPECTED, FLOOR = "بذرة آلية", 14, 8
    rows = [r for r in get_slots() if S(r.get("slot_id")) and not S(r.get("slot_id")).startswith("probe-")]   # fresh, after seeding
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=2)
    def seed_time(sid):
        m = re.match(r"^(\d{4})-(\d{2})-(\d{2})-(\d{2})(\d{2})-", S(sid))
        return dt.datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4)), int(m.group(5)), tzinfo=RIYADH) if m else None
    recs = [r for r in rows if seed_time(r["slot_id"]) and seed_time(r["slot_id"]) >= since
            and (MARK in S(r.get("hook")) or MARK in S(r.get("production_brief")))]
    by_pillar = {}
    for r in recs:
        by_pillar[S(r.get("pillar")) or "بلا ركيزة"] = by_pillar.get(S(r.get("pillar")) or "بلا ركيزة", 0) + 1
    steam = sum(1 for r in recs if re.search(r"-TT-S\d+$", S(r["slot_id"])))
    judged = NOW.weekday() == 5   # Saturday
    verdict = "SEEDERS-UNREACHABLE" if not rows else ("SEEDERS-IDLE" if not judged else ("SEEDERS-SHORT" if len(recs) < FLOOR else "SEEDERS-OK"))
    log("guard: %s — %d seeds in 2 days %s (floor %d)" % (verdict, len(recs), json.dumps(by_pillar, ensure_ascii=False), FLOOR))
    put_state("t2-seeders", verdict, {"count": len(recs), "expected": EXPECTED, "floor": FLOOR, "judged": judged, "anime": by_pillar.get("Anime", 0),
              "games_total": by_pillar.get("Gaming", 0), "from_steam": steam, "by_pillar": by_pillar, "scanned": len(rows), "source": "supabase:slots",
              "expected_breakdown": "أنمي 8 + Steam 6 + PS5 5 (الأخير معطّل حتى يُستورد الكتالوج بعد تصفير حد Airtable)",
              "idle_rule": "SEEDERS-IDLE = الحكم لا يصحّ إلا صباح السبت بعد تشغيل البذّارات",
              "why": "بذّار رجع صفر نتائج يُسجّل نجاحاً — لا خطأ يُبحث عنه، ولذلك يُعدّ الإنتاج هنا من السلوتات نفسها",
              "impact": "مخزون الأفكار ينزل بلا بديل فيجوع الكاتب بعد أسابيع", "runner": "github-actions seeders.py (stage 5)"}, writer="gh:guard-seeders")


if __name__ == "__main__":
    job = S(os.environ.get("JOB")) or "all"
    log("seeders job=%s dry_run=%s (Riyadh %s)" % (job, DRY_RUN, NOW.strftime("%Y-%m-%d %H:%M")))
    rows = [r for r in get_slots() if not S(r.get("slot_id")).startswith("probe-")]
    ops, _ = read_state()
    # round 98 #1 (2026-10-27, approved by the owner): "games" (the PS5 strategy catalog) left the weekly run - 19 of its videos
    # in 45 days had a YouTube median of 8 views and 0.23 of TikTok viewers past 3 s (Gaming's lowest), and its last 17
    # ideas sat unwritten. JOB=games still runs it by hand.
    jobs = ["anime", "anime_evergreen", "onepiece", "steam", "garden", "guard"] if job == "all" else [job]   # round 84 #3: onepiece
    failed = []
    for j in jobs:
        try:
            {"anime": run_anime, "evergreen": run_evergreen, "anime_evergreen": run_anime_evergreen, "garden_topup": run_garden_topup, "onepiece": run_onepiece, "search_seeds": run_search_seeds, "search_seeds_garden": run_search_seeds_garden, "month_calendar": run_month_calendar, "games_evergreen": run_games_evergreen, "steam": run_steam, "garden": run_garden, "games": run_games, "guard": run_guard}[j](rows, ops)
        except (RuntimeError, SystemExit) as e:   # one seeder failing must not stop the others
            log("!! %s failed: %s" % (j, e)); failed.append(j)
    if failed:
        raise SystemExit("seeders failed: " + ", ".join(failed))
