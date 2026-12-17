# -*- coding: utf-8 -*-
"""Round 84 (2026-10-20, approved by the owner): three content lanes, in one place. Pure, stdlib only.

#1 Gaming news - a timely Gaming idea (production_brief «موسمي من YYYY-MM-DD: ...») is news about a release. With the
   25% Gaming share one Gaming render goes out a day, and on 2026-10-20 nine Gaming videos waited while Hellraiser and
   Used Cars Simulator were set to publish 11 days after release. The newest news renders and publishes first inside
   Gaming (news_key), and an Approved news script still unrendered NEWS_DAYS after its date goes back to the writer for
   an undated angle (news_stale / NEWS_NOTE / unnews, used by freshness.py). The writer's Gaming cap is 4
   (config/pillars.json writer_caps).
#2 Gardening - «grow it from kitchen scraps» ideas: 335 TikTok views and 0.21 3-second hold against 139 / 0.16 for
   seasonal ones (5 vs 6 videos to 2026-10-20). At least one in every two Gardening scripts (lane_first, SCRAP_SHARE),
   and a seasonal Gardening idea keeps the timely first lane only when it names a dated event (timely_first).
#3 One Piece - 292 TikTok views, 0.43 hold, 6.7 s watch against 243 / 0.27 / 3.2 for other anime (4 vs 25 videos):
   one in every four Anime scripts (lane_first, ONEPIECE_SHARE); seeders.py keeps ONEPIECE_MIN ideas waiting.
"""
import datetime as dt
import re

NEWS_DAYS = 7
SCRAP_SHARE = 0.5
ONEPIECE_SHARE = 0.25
OPENS = re.compile(r"موسمي من (\d{4}-\d{2}-\d{2})")
SCRAP = re.compile(r"ثوم|بصل|كراث|فجل|طماطم|بقايا|مطبخ|فص |ثلاجت|علب|كوب موية|كوب ماء|نواة|بذور ال(?:ليمون|فلفل|بطيخ)")
EVENT = re.compile(r"موسم الرياض|موسم جدة|معرض|مهرجان|فعالية|سوق المزارعين|تقويم شهري")   # round 96 #3: the monthly planting calendar goes first on its day
ONEPIECE = re.compile(r"ون بيس|ون پيس|one piece|لوفي|زورو|سانجي|شانكس|أوهارا|اوهارا|اللحية البيضاء", re.I)
NEWS_NOTE = ("\n\nملاحظة من المعتمِد: هذا خبر نزول لعبة من %s وما انعرض لين صار قديم — اكتبه بزاوية ما ترتبط بتاريخ: "
             "تحدي، أو قصة لاعب، أو قرار صعب داخل اللعبة، بلا «نزلت» ولا «جديدة» ولا «وصلت».")


def S(v):
    return "" if v is None else str(v)


def text(r):
    return S(r.get("hook")).split("\n")[0] + " " + S(r.get("title_seo"))


def opens(r):
    m = OPENS.match(S(r.get("production_brief")))
    return m.group(1) if m else ""


def is_scrap(r):
    return bool(SCRAP.search(text(r)))


def is_onepiece(r):
    return bool(ONEPIECE.search(text(r)))


def timely_first(r):
    """A timely idea goes first - a seasonal Gardening one only when it names a dated event (round 84 #2)."""
    if not opens(r):
        return False
    if S(r.get("pillar")) == "Gardening":
        return bool(EVENT.search(text(r) + " " + S(r.get("production_brief"))))
    return True


def news_key(r):
    """Sort key inside a pillar: Gaming news newest first; 0 (order unchanged) for everything else."""
    o = opens(r)
    return -int(o.replace("-", "")) if (o and S(r.get("pillar")) == "Gaming") else 0


def news_stale(r, today):
    o = opens(r)
    if not o or S(r.get("pillar")) != "Gaming":
        return False
    if deadline_left(r, today) is not None:   # round 97 #2: an event idea keeps its tag until its own last day
        return False
    try:
        return (today - dt.date.fromisoformat(o)).days >= NEWS_DAYS
    except ValueError:
        return False


def unnews(brief):
    """The brief without its «موسمي من» tag, so the idea is no longer timely (no first lane, no second expiry)."""
    return OPENS.sub(lambda m: "خبر قديم من " + m.group(1), S(brief), count=1)


def recent(rows, pillar, now, days=14):
    """The pillar's scripts in the pipeline plus what it published in the last `days` days."""
    out = []
    for r in rows:
        if S(r.get("pillar")) != pillar:
            continue
        st = S(r.get("status"))
        if st in ("Scripted", "Approved", "Produced", "Scheduled"):
            out.append(r)
        elif st == "Published":
            try:
                d = dt.datetime.fromisoformat(S(r.get("published_at")).replace("Z", "+00:00"))
            except ValueError:
                continue
            if d.tzinfo is None:
                d = d.replace(tzinfo=dt.timezone.utc)
            if (now - d).days < days:
                out.append(r)
    return out


def lane_first(pool, rows_recent, test, share):
    """The pool with its first idea passing `test` moved to the front while that kind holds under `share` of
    rows_recent; otherwise the pool unchanged. Pure."""
    n = len(rows_recent)
    if n and sum(1 for r in rows_recent if test(r)) / float(n) >= share:
        return list(pool)
    first = next((r for r in pool if test(r)), None)
    return list(pool) if first is None else [first] + [r for r in pool if r is not first]


# round 85 #2 (2026-10-20, approved by the owner): Anime from famous works and evergreen angles held viewers longer than
# the AniList trending-season seeds - 4.6 s average TikTok watch, 358 Facebook views and 59% YouTube retention against
# 3.2 s / 130 / 43% (17 vs 19 videos since 2026-09-20). At least half of the Anime scripts come from famous works.
FAMOUS_SHARE = 0.75   # round 89 #4 (2026-10-24): three famous to one trending. YouTube to 2026-10-24: Dragon Ball 1134,
# One Piece (Ohara) 275, Conan 128 views against 0-31 for most trending-season seeds; TikTok 439-598 against 400-480
FAMOUS_PER = 3
# weekly report 2026-11-27 #3 (approved by the owner): the writer reads only famous works (and the night's YouTube-search idea)
# until this date, then the 3-to-1 weave above returns - re-read YouTube by famous/niche before extending it.
FAMOUS_ONLY_UNTIL = dt.datetime(2027, 1, 1, tzinfo=dt.timezone.utc)
TRENDING = re.compile(r"موسم يُعرض الآن")
TRENDING_ID = re.compile(r"-TT-\d{4,7}$")


def is_trending_anime(r):
    """An AniList trending-season seed: its brief or seed hook says «موسم يُعرض الآن», or its id ends in the AniList id."""
    return bool(TRENDING.search(S(r.get("production_brief")) + " " + S(r.get("hook")))) or bool(TRENDING_ID.search(S(r.get("slot_id"))))


def is_famous_anime(r):
    return not is_trending_anime(r)


# round 91 #3 (2026-10-24, approved by the owner): a finished Gaming release-news video is not published more than
# RENDERED_NEWS_DAYS after its date - the publisher skips it and freshness.py takes it out of the queue (Blocked).
RENDERED_NEWS_DAYS = 14

# round 93 #6 (2026-10-25, approved by the owner): the famous-games lane writes Steam seeds three or four weeks old, and
# their sale price reached the caption (Cyberpunk 2077 «خصم 70٪، 69 ريال» from a 22-day-old seed). A Steam seed older
# than PRICE_DAYS loses its price, discount and «new / bestseller» label before the writer sees it (freshness.py,
# daily). Pure.
PRICE_DAYS = 7
STEAM_PRICE = re.compile(r"(Steam: [^\n—]+?) — [^\n(،]+?(?:\s*\(خصم[^)\n]*\))?\s*[،,]\s*السعر\s*[\d٠-٩.,]+\s*(?:SAR|ريال)\.?")
PRICE_NOTE = ("\n\nملاحظة (الدور 93 #6): البذرة قديمة، فانشال منها السعر والخصم ووصف «جديدة» و«الأكثر مبيعاً» — لا تذكر "
              "أي سعر أو خصم أو عرض، ولا إنها جديدة.")


def unprice(brief):
    b = S(brief)
    if "الدور 93 #6" in b:
        return b
    out = STEAM_PRICE.sub(lambda m: m.group(1) + ".", b, count=1)
    return b if out == b else out + PRICE_NOTE


def news_too_old(r, today):
    left = deadline_left(r, today)
    if left is not None:   # round 97 #2: an event idea leaves the queue after its own last day, in any pillar
        return left < 0
    o = opens(r)
    if not o or S(r.get("pillar")) != "Gaming":
        return False
    try:
        return (today - dt.date.fromisoformat(o)).days > RENDERED_NEWS_DAYS
    except ValueError:
        return False


# round 97 #2 (2026-10-27, approved by the owner): an event idea carries «آخر موعد نشر YYYY-MM-DD» in its brief. TCG Con
# Arabia (Riyadh, 6-7 Nov) sat Approved and unrendered while Gaming was over its share, and round 84 #1 would have sent
# it back as stale news on 1 Nov. In its last DEADLINE_DAYS it renders first (dispatcher.py, even with its pillar full)
# and publishes first (publisher.py, whatever the mix); it is not sent back before that day, and after it it is not
# published and leaves the queue (news_too_old, freshness.py). Pure.
DEADLINE = re.compile(r"آخر موعد نشر (\d{4}-\d{2}-\d{2})")
DEADLINE_DAYS = 6


def deadline_date(r):
    m = DEADLINE.search(S(r.get("production_brief")))
    return m.group(1) if m else ""


def deadline_left(r, today):
    """Days from `today` to the idea's last publish day; None without one."""
    d = deadline_date(r)
    if not d:
        return None
    try:
        return (dt.date.fromisoformat(d) - today).days
    except ValueError:
        return None


def deadline_near(r, today):
    left = deadline_left(r, today)
    return left is not None and 0 <= left <= DEADLINE_DAYS


def deadline_passed(r, today):
    left = deadline_left(r, today)
    return left is not None and left < 0


# round 99 #1 (2026-10-30, approved by the owner): a big release ([إطلاق كبير]) publishes first in its first LAUNCH_DAYS days
# after its «موسمي من» date. The writer (round 88 #1) and the dispatcher already put it first, the publisher's pillar mix
# did not: The Wolf Among Us Remastered (out 29 Oct) was rendered that day and planned for 31 Oct 11:00. A deadline video
# (above) still goes ahead of it. Pure.
LAUNCH_TAG = "[إطلاق كبير]"
LAUNCH_DAYS = 2


def launch_fresh(r, today):
    """True for a big-release idea from its «موسمي من» day to LAUNCH_DAYS days after it."""
    if LAUNCH_TAG not in S(r.get("production_brief")):
        return False
    o = opens(r)
    if not o:
        return False
    try:
        return 0 <= (today - dt.date.fromisoformat(o)).days <= LAUNCH_DAYS
    except ValueError:
        return False


# round 99 #2 (2026-10-30, approved by the owner): 73% of Anime YouTube views come from search, and the famous works split
# in two - Dragon Ball 1138, One Piece 1018/288/235, Naruto 579, Bleach 336 against Death Note 8, Vinland Saga 5,
# Hunter x Hunter 4, while those weak ones still made 384-495 on TikTok (nobody searches them on YouTube). Conan is the
# top Anime search term (yt-searchterms). Inside the famous Anime ideas: PROVEN_PER from these works, then one other.
# Small sample (12 videos) - read again on 2026-11-13. Pure.
PROVEN = re.compile(r"دراغون بول|دراجون بول|dragon ball|ون بيس|ون پيس|one piece|ناروتو|naruto|بليتش|bleach|كونان|conan", re.I)
PROVEN_PER = 2


def is_proven_anime(r):
    return bool(PROVEN.search(text(r) + " " + S(r.get("production_brief"))))


def proven_first(pool, famous=None):
    """The famous ideas reordered PROVEN_PER proven works then one other, each kind keeping its own order; every other
    idea keeps its place."""
    famous = famous or is_famous_anime
    order = iter(weave([r for r in pool if famous(r)], is_proven_anime, PROVEN_PER, True))
    return [next(order) if famous(r) else r for r in pool]


# round 91 #2 (2026-10-24, approved by the owner): Anime ideas from the YouTube search terms (seeders.py, -TT-Q<n>, three a
# day) - 73% of Anime YouTube views come from search, and famous works win it (Dragon Ball 1138, One Piece 962, Conan
# 128 against 0-13 for trending-season seeds). The first one waiting goes to the front of the Anime pool every night.
SEARCH_ID = re.compile(r"-TT-Q\d+$")


def is_search(r):
    return bool(SEARCH_ID.search(S(r.get("slot_id"))))


def search_first(pool):
    return lane_first(pool, [], is_search, 1.0)


def alternate(pool, test, test_first=True):
    """The pool interleaved: ideas passing `test` and the rest in turns, each kind keeping its own order. Pure."""
    a, b = [r for r in pool if test(r)], [r for r in pool if not test(r)]
    if not test_first:
        a, b = b, a
    out = []
    for i in range(max(len(a), len(b))):
        out.extend(x[i] for x in (a, b) if i < len(x))
    return out


def weave(pool, test, per=FAMOUS_PER, test_first=True):
    """Round 89 #4: `per` ideas passing `test`, then one of the rest, and again - each kind keeping its own order; with
    test_first False one of the rest opens. Nothing dropped when a kind runs out. Pure."""
    a, b = [r for r in pool if test(r)], [r for r in pool if not test(r)]
    out, i, j = [], 0, 0
    if not test_first and b:
        out.append(b[0]); j = 1
    while i < len(a) or j < len(b):
        out.extend(a[i:i + per]); i += per
        if j < len(b):
            out.append(b[j]); j += 1
    return out


# round 92 #1 (2026-10-24, approved by the owner): famous games lead Gaming the way famous works lead Anime - three famous
# to one other. To 2026-10-24 (30 days): Final Fantasy 566 TikTok / 250 YouTube, Call of Duty 515 / 201, Minecraft with
# Saudi heritage 1147 on YouTube, against a YouTube median of 4-7 for automaton / PS5-catalog games. Not a hard law
# (Shadow Gambit, not famous, reached 1006). The «(لعبة مشهورة)» mark of seeders.py's famous-games seeds counts too.
FAMOUS_GAME = re.compile(
    r"ماين ?كرافت|minecraft|كول أوف ديوتي|كول اوف ديوتي|call of duty|modern warfare|warzone|وارزون|جي ?تي ?[اإ]ي|\bgta\b|"
    r"grand theft auto|فورت ?نايت|fortnite|فيفا|\bfifa\b|\bea ?(?:sports )?fc\b|[إا]لدن رينغ|elden ring|زيلدا|zelda|ماريو|\bmario\b|"
    r"بوكيمون|pok[eé]mon|روبلوكس|roblox|فالورانت|valorant|ببجي|pubg|ريد ديد|red dead|فاينا?ل فانت|final fantasy|"
    r"[أا]بيكس|apex legends|ريزدنت|resident evil|god of war|غود [اأ]وف وار|سبايدر ?مان|spider-?man|assassin'?s creed|"
    r"[أا]ساسنز|witcher|ويتشر|cyberpunk|سايبر ?بانك|overwatch|[أا]وفرواتش|league of legends|counter-?strike|\bcs2\b|"
    r"rocket league|روكت ليق|clash of clans|clash royale|كلاش|street fighter|ستريت فايتر|tekken|تيكن|mortal kombat|"
    r"gran turismo|forza|فورزا|the last of us|ذا لاست [اأ]وف|\bhalo\b|diablo|ديابلو|monster hunter|مونستر هنتر|sonic|سونيك|"
    r"dark souls|دارك سولز|sekiro|سيكيرو|hogwarts|هوغورتس|baldur'?s gate|skyrim|سكايرم|fallout|metal gear|silent hill|"
    r"among us|terraria|تيراريا|stardew|hollow knight|\(لعبة مشهورة\)", re.I)
FAMOUS_GAME_SHARE = 0.75
FAMOUS_GAME_PER = 3


def is_famous_game(r):
    return bool(FAMOUS_GAME.search(text(r) + " " + S(r.get("production_brief"))[:300]))


# round 92 #4 (2026-10-24, approved by the owner): YouTube's Shorts feed carries Gardening (72% of its views) and rewards the
# local season - الوسم herbs for a Riyadh balcony 1017, spinach 991, strawberry tower 930 - while kitchen scraps win on
# TikTok (green onion 463, radish 421) but stay at 69-79 on YouTube. The two kinds take turns, the one with fewer recent
# scripts first; every other Gardening idea follows them.
LOCAL = re.compile(r"الوسم|الرياض|جدة|الدمام|الشرقية|الخليج|السعودي|نجد|الحجاز|الطائف|أبها|ابها|القصيم|موسم|الشتا|البرد|الخريف|الصيف|الحر[ ،.]|حرارة")


def is_local(r):
    return bool(LOCAL.search(text(r) + " " + S(r.get("production_brief"))[:300])) and not is_scrap(r)


def garden_turns(pool, rows_recent):
    loc = sum(1 for r in rows_recent if is_local(r))
    scr = sum(1 for r in rows_recent if is_scrap(r))
    first, second = (is_local, is_scrap) if loc <= scr else (is_scrap, is_local)
    a = [r for r in pool if first(r)]
    b = [r for r in pool if second(r) and not first(r)]
    ids = set(id(r) for r in a + b)
    out = []
    for i in range(max(len(a), len(b))):
        out.extend(x[i] for x in (a, b) if i < len(x))
    return out + [r for r in pool if id(r) not in ids]


# round 100 #1 (2026-10-30, approved by the owner): on YouTube (72% of Gardening's views come from the Shorts feed) harvest
# vegetables in a bucket or pot won by far - strawberry tower 1030, spinach 1027, cucumber 980, pepper 974 (about 800 a
# video, 4 of 5 above 500) against 44 for herbs and kitchen scraps (12 videos, none above 101) and a median of 51 for
# ornamentals. Two in every three Gardening scripts are harvest vegetables; the third is the rest in garden_turns' order
# (local season or kitchen scraps), so scraps drop from one in two to one in three at most. TikTok gave herbs a little
# more (291 against 209). A vegetable grown from a fridge or scrap stays out of the lane (cherry tomato from the fridge:
# 0 on YouTube). Pure.
VEG = re.compile(r"فراول|خيار|فلفل|طماطم|باذنجان|كوس[اةه]|سبانخ|\bخس\b")
FROM_SCRAPS = re.compile(r"بقايا|ثلاجت|من حبة|من فص")
VEG_PER = 2


def is_veg(r):
    t = text(r) + " " + S(r.get("production_brief"))[:200]
    return bool(VEG.search(t)) and not FROM_SCRAPS.search(t)


def veg_first(pool):
    """Round 100 #1: VEG_PER harvest vegetables, then one of the rest, each kind keeping its own order."""
    return weave(pool, is_veg, VEG_PER, True)


# Daily development 2026-11-30 (the owner «كلها» on the backlog): the weekly report of 2026-11-28 found the same plants
# coming back in Gardening (garlic, spinach, lettuce, onion) while the approver's duplicate check runs on free
# Flash-Lite, which lets near repeats through. A Gardening idea whose plant already sits in the pipeline or was
# published in the last GARDEN_PLANT_DAYS days (default 30) goes to the back of the Gardening pool, so a fresh plant is
# written first; with no fresh plant left the repeat is still written (the stock never starves).
# Repository variable GARDEN_PLANT_DAYS=0 rolls back. Pure.
PLANTS = (
    ("ثوم", r"ثوم"), ("بصل", r"بصل"), ("كراث", r"كراث"), ("خس", r"\bخس\b|الخس\b"), ("سبانخ", r"سبانخ"),
    ("طماطم", r"طماطم|بندور"), ("خيار", r"خيار"), ("فلفل", r"فلفل"), ("باذنجان", r"باذنجان"), ("كوسة", r"كوس[اةه]"),
    ("فراولة", r"فراول"), ("زنجبيل", r"زنجبيل"), ("نعناع", r"نعناع|نعنع"), ("ريحان", r"ريحان"), ("بقدونس", r"بقدونس"),
    ("كزبرة", r"كزبر"), ("جرجير", r"جرجير"), ("فجل", r"فجل"), ("جزر", r"جزر"), ("بطاطس", r"بطاط"), ("ليمون", r"ليمون"),
    ("بطيخ", r"بطيخ|حبحب"), ("شمام", r"شمام"), ("صبار", r"صبار|صبّار"), ("بوتس", r"بوتس|بوثوس"), ("ألوفيرا", r"ألوفيرا|الوفيرا"),
    ("نخل", r"نخل|نخيل"), ("تين", r"\bتين\b|التين\b"), ("رمان", r"رمان"), ("ياسمين", r"ياسمين"), ("ورد", r"\bورد|جوري"),
    ("ملوخية", r"ملوخي"), ("بامية", r"بامي"), ("ذرة", r"ذرة|ذره"), ("أفوكادو", r"أفوكادو|افوكادو"), ("مانجو", r"مانج"),
    ("كرنب", r"ملفوف|كرنب"), ("بروكلي", r"بروكل"), ("زعتر", r"زعتر"), ("شبت", r"شبت"),
    ("حلبة", r"حلبة|حلبه"), ("بازلاء", r"بازلاء|بازيلا"), ("جهنمية", r"جهنمي|بوغانفيل"), ("كرفس", r"كرفس"),
    ("روزماري", r"إكليل الجبل|اكليل الجبل|روزماري"), ("لافندر", r"لافندر|خزامى"), ("أقحوان", r"أقحوان|اقحوان"),
    ("مشموم", r"مشموم"), ("جلد النمر", r"جلد النمر|سنسفيريا"), ("فل", r"\bفل\b"),
)
PLANT_RE = tuple((name, re.compile(rx)) for name, rx in PLANTS)


def garden_plant_days(env):
    try:
        return max(0, int(S(env.get("GARDEN_PLANT_DAYS")).strip() or "30"))
    except ValueError:
        return 30


def plants_of(r):
    """The plants a Gardening idea or script names (hook first line + SEO title)."""
    t = text(r)
    return {name for name, rx in PLANT_RE if rx.search(t)}


def garden_unrepeated(pool, rows_recent):
    """Ideas naming a plant from rows_recent go behind the others; each group keeps its order."""
    used = set()
    for r in rows_recent:
        used |= plants_of(r)
    fresh = [r for r in pool if not (plants_of(r) & used)]
    again = [r for r in pool if plants_of(r) & used]
    return fresh + again
