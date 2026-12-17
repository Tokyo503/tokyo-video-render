# -*- coding: utf-8 -*-
"""المعتمِد الآلي (Scripted → Approved) — نسخة GitHub Actions على Supabase.
منقول من n8n G5q7BYum6Zihdy6l (المرحلة 2). يعمل بعد التعليق الصوتي في نفس الوظيفة.
التعليق في Supabase صالح دائماً (المزامنة ترسل تعليق النسخة القديمة فارغاً)، فوجوده يكفي بدل البصمة.
فشل الفرز = لا شيء يتغير (يُعاد غداً). غموض الحكم على سلوت = حجر لا اعتماد.
"""
import json, os, re, urllib.parse
from common import get_slots, update_slot, add_history, llm, S, log, DRY_RUN, sb

STOCK_CAP = 30
BATCH = 10

PROMPT = """أنت بوابة امتثال وجودة آلية لقناة عربية على يوتيوب وتيك توك وفيسبوك. قرارك يُنفّذ آلياً بلا مراجعة بشرية.

حقيقة الإنتاج — اقرأها قبل أي حكم:
كل فيديو يُرندَر آلياً: صوت مولّد ينطق «المنطوق» حرفياً، فوق مرئيات لا تحمل أي مادة من العمل المذكور: للأنمي والألعاب صور أصلية مولّدة بالذكاء الاصطناعي (لا شخصيات ولا شعارات معروفة)، وللزراعة لقطات ستوك مرخّصة، مع موسيقى مرخّصة وتعليقات متزامنة. المولّد لا يستطيع أصلاً عرض أي لقطة من أنمي أو لعبة أو فيلم.
المنطوق هو ما يسمعه الجمهور — احكم عليه أولاً، ثم العنوان والكابشن والنص المرئي، والسكربت مرجع للسياق.

لكل سلوت أصدِر حكمين:

أولاً — الحقوق (risk):
**خطر (high):** المنطوق أو النص يوجّه إلى عرض لقطة أو مشهد من عمل محمي أو لا يُفهم إلا برؤيته («شوفوا هذا المشهد»، «اللقطة اللي قدامكم»)، أو يطلب موسيقى أو سينماتيك مملوكة، أو يعد بشيء لا يُنفّذ آلياً («اكتب كذا وبرسلك الرابط»)، أو ينسب كلاماً أو فعلاً لشخص حقيقي مسمّى بصيغة خبر مؤكد بلا أساس.
**ليس خطراً (none) — وهذا مهم:** الحديث عن أنمي أو لعبة مسمّاة بالكلام: قصة، رأي، مقارنة، ترتيب، تحليل شخصية، نظرية، نصيحة لعب، خبر. ذكر الأسماء تعليق ونقد مشروع، والمرئيات مولّدة لا تحمل شيئاً من العمل. الخطر في ما يطلب النص عرضه، لا في موضوعه. ووصف التجربة بصيغة سردية («تشوف خطتك تتنفذ قدام عينك»، «شاف أصحابه يموتون») سرد لا توجيه — ليس خطراً.

الإصلاح (fix): إذا كان الخطر الوحيد في سلوت جملةً في المنطوق توجّه المشاهد لرؤية لقطة أو مشهد («شوفوا المشهد هذا»، «اللقطة اللي قدامكم»)، فضع risk=high واكتب في fix المنطوق كاملاً بعد إعادة صياغة تلك الجملة وحدها سرداً بلا توجيه (مثال: «شوفوا المشهد اللي يموت فيه» ← «اللحظة اللي يموت فيها»)، بنفس اللهجة والمعنى وبعدد كلمات قريب جداً من الأصل، ولا تغيّر شيئاً آخر. في كل حالة أخرى — ومنها أي خطر آخر — اترك fix فارغاً.

ثانياً — التكرار (dup_of):
تحت «المنشور والمعتمد حديثاً» قائمة بما هو في القناة أو في طريقه إليها. إذا كان سلوت مرشح يعيد الفكرة نفسها لعنصر في القائمة — نفس الوعد أو النصيحة أو الادعاء بصياغة مختلفة (مثال: زراعة النعناع من عود في الماء مرتين، إعدادات تصويب كول أوف ديوتي مرتين) — ضع معرّف ذلك العنصر في dup_of. وكذلك إذا تكررت الفكرة بين مرشحَين في هذه الدفعة: اترك الأول بلا dup_of وضع معرّف الأول في dup_of الثاني.
ليس تكراراً: نفس اللعبة أو الأنمي بزاوية مختلفة فعلاً (شخصية أخرى، تحدٍ آخر، نظرية أخرى)، أو نفس النبتة بمشكلة مختلفة. عند الشك اترك dup_of فارغاً.

ثالثاً — الاختلاق (invented):
لكل مرشح «معلومات الفكرة» — مصدر الحقائق الجديدة. ضع invented=yes إذا ذكر المنطوق أو السكربت أو الكابشن أو العنوان حقيقة محددة قابلة للتحقق عن لعبة أو أنمي أو منتج حقيقي — رقماً أو نسبة أو سعراً أو تاريخاً أو ميزة أو تحديثاً أو مكاناً أو سلاحاً أو عنصراً مخفياً — بصيغة خبر مؤكد، وهي غير موجودة في معلومات الفكرة وليست معروفة على نطاق واسع عن عمل قديم ومشهور. أهم حالة: إذا بدأت معلومات الفكرة بـ «موسمي من» وفيها «[بذرة من الأوتوماتون» فاللعبة نزلت هذا الأسبوع ولم يلعبها أحد، وأي تفصيلة عنها غير مذكورة في معلومات الفكرة اختلاق.
ليس اختلاقاً: الرأي والانطباع، والنصيحة العامة، والسرد بصيغة التجربة الشخصية بلا أرقام أو أسرار محددة، والحقائق المعروفة عن عمل قديم ومشهور (أسماء الشخصيات الرئيسية، أن اللعبة صعبة). عند الشك اترك invented=no.
في invented_what اكتب التفصيلة المختلقة بأقل من 12 كلمة، أو اتركه فارغاً.

أخرج JSON خاماً فقط، بلا أي نص قبله أو بعده وبلا علامات ماركداون:
[{{"slot":"المعرّف","risk":"high|none","reason":"سبب بأقل من 12 كلمة","dup_of":"معرّف المكرّر أو فارغ","fix":"المنطوق بعد الإصلاح أو فارغ","invented":"yes|no","invented_what":"التفصيلة المختلقة أو فارغ"}}]

أدرج كل سلوت مرشح مرة واحدة. لا تخترع معرّفاً غير موجود.

المنشور والمعتمد حديثاً (معرّف | حالة | عنوان):
{recent}

المرشحون:
{block}"""

# عبارات توجّه المشاهد إلى لقطة أو مشهد — الإصلاح المقبول يجب أن يخلو منها
DIRECTIVE = re.compile(r"(شوفوا|شوف|شاهدوا|لاحظوا|ركزوا|ركّزوا|تابعوا)\s+(على\s+|في\s+)?(هذا\s+|هذي\s+|هذه\s+|ذا\s+)?(ال)?(مشهد|لقطة|لقطه|مقطع)"
                       r"|(المشهد|اللقطة|اللقطه)\s+(اللي|الي)\s+(قدامكم|قدامك|تشوفونه|تشوفه)")

# Round 40 #1: on TikTok the first sentence decides the 3-second hold. From 2026-09-26 (the GitHub narrator) 29 of 39
# videos opened with one long run-on sentence with no stop: hold 0.195, against 0.26 for openings that end within 12
# words in the same weeks (and ~0.33 before, when nearly all did). The first sentence must end with . ! ? or ؟ within
# FIRST_MAX words. The narrator retries once on it; a narration that still breaks it here goes back to the narrator.
FIRST_MAX = 12


def first_sentence_ok(n):
    m = re.match(r"\s*([^.!?؟]*?)[.!?؟]", n or "")
    return bool(m) and 0 < len(m.group(1).split()) <= FIRST_MAX



# Round 52 #2 (2026-10-12): openings that start with a command verb held about half - TikTok hold3 13-15% against
# 21-29% for the other openings of the same pillar. The narrator retries once; a narration that still opens with one
# goes back to the narrator like a run-on opening (round 40 #1).
COMMAND_WORDS = frozenset((
    "اصنع", "اقلب", "اقتني", "اقتن", "ودع", "جرب", "اكتشف", "تعلم", "ابدأ", "ابدا", "حول", "خل", "خلك", "خلي", "شوف",
    "اعرف", "استعد", "صمم", "خطط", "واجه", "اضمن", "تحمل", "ازرع", "جهز", "تخلص", "خفف", "العب", "امنع", "ضاعف", "وفر",
    "اربح", "اقتل", "احم", "احمي", "ادخل", "اختر", "استخدم", "استغل", "اسق", "اسقي", "قلل", "زود", "توقف", "انس", "انسى",
    "ركز", "تخيل", "اتبع", "احذر", "اكسر", "حضر", "اطبخ", "اغسل", "انقل", "ارجع", "طلع", "سو", "ابن",
    "امسح", "اهزم", "دمر", "اجمع", "احصل", "استمتع", "افتح", "اترك", "انتبه", "اطلق",
    "حدد", "اعد", "أعد", "طور", "اهرب", "انطلق", "اسمع", "شاهد",   # + the stock check of 2026-10-12
    "وظف", "ابحث", "اسأل", "اقرأ", "انضم", "اقفز", "اركض", "اهجم", "احسب", "خذ",   # round 93 #5: «وظّف لاعبينك» (EA FC 27) got past the list
    # 2026-11-26 (free-text night, approved by the owner): the free reviewer's hook fix «اختبر سقي ذاتي...» got past the list
    "اختبر", "جيب", "هات", "ادفع", "اشتر", "اشتري", "اطلب", "اكتب", "قارن", "راقب", "لاحظ", "تأكد"))   # not روح/سجل/تذكر: also nouns or plain verbs
TASHKEEL = re.compile("[\u064B-\u0652\u0640]")


def command_opening(n):
    """The command verb a narration opens with ('' when it does not). Pure."""
    words = [TASHKEEL.sub("", w).strip("«»\"'.,،!?؟:؛…()-") for w in (n or "").split()[:2]]
    if not words or not words[0]:
        return ""
    if words[0] in COMMAND_WORDS:
        return words[0]
    if words[0] == "لا" and len(words) > 1 and words[1].startswith("ت"):
        return "لا " + words[1]
    return ""


# Round 91 #5 (2026-10-24, approved by the owner): the on-screen hook is checked at every clause start, not only at its first
# word - «... Sonic! شوفوا الحزمة الجديدة» went out on 2026-10-24 with a command at its end. A plural (-وا) of a listed
# verb counts too. Words that are as often a preposition or a noun mid-sentence count at the opening only.
CLAUSE_SPLIT = re.compile(r"[!؟?.،,:؛…\n]+|\s[-–—]\s")
OPENING_ONLY = frozenset(("حول", "توقف", "خل"))


def command_anywhere(n):
    """The command verb the text opens with or that starts any later clause ('' when none). Pure."""
    for i, part in enumerate(CLAUSE_SPLIT.split(n or "")):
        first = TASHKEEL.sub("", (part.split() or [""])[0]).strip("«»\"'.,،!?؟:؛…()-")
        stem = first[:-2] if first.endswith("وا") and first[:-2] in COMMAND_WORDS else first
        cmd = command_opening(part) or (first if stem != first else "")
        if cmd and not (i and stem in OPENING_ONLY):
            return cmd
    return ""


# round 32 #2: seasonal gardening advice written in one month and published in the next told October viewers about
# «رطوبة سبتمبر». For Gardening only (a game or an anime may rightly name a past release month) the two months before
# the current one count as stale time words; the approver sends such a slot back to the idea pool as a seed for now.
MONTHS_AR = (("يناير",), ("فبراير",), ("مارس",), ("أبريل", "ابريل"), ("مايو",), ("يونيو",), ("يوليو",), ("أغسطس", "اغسطس"),
             ("سبتمبر",), ("أكتوبر", "اكتوبر"), ("نوفمبر",), ("ديسمبر",))
MONTH_NUM = ("واحد", "اثنين", "ثلاثة", "أربعة", "خمسة", "ستة", "سبعة", "ثمانية", "تسعة", "عشرة", "احدعش", "اثنعش")


def month_now():
    import datetime as _dt
    return _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=3))).month


def month_name(m=None):
    return MONTHS_AR[((m or month_now()) - 1) % 12][0]


def stale_month(r, m=None):
    """The past-month word a Gardening slot still speaks of (hook, script, narration, caption, title), or ""."""
    if S(r.get("pillar")) != "Gardening":
        return ""
    m = m or month_now()
    # round 79 (2026-10-19): the hook can carry this approver's own send-back note («احتجزها المعتمِد لأنها تذكر «سبتمبر»...»)
    # and the seed tag - instructions to the writer, not words the viewer hears; reading them would send the same idea back
    # every night (the Riyadh Season seeds RS1/RS2). A month inside a full dated citation ("27 سبتمبر 2026": the day a
    # source announced something) is a fact, not a stale season word, and no longer counts either.
    hook = re.sub(r"^\[بذرة آلية[^\]]*\]\s*", "", S(r.get("hook"))).split("\n\nملاحظة:")[0]
    text = " ".join([hook] + [S(r.get(k)) for k in ("script", "narration", "caption", "title_seo")])
    text = re.sub(r"\d{1,2}\s*(?:%s)\s*\d{4}" % "|".join(w for ws in MONTHS_AR for w in ws), " ", text)
    for back in (1, 2):
        i = (m - 1 - back) % 12
        for w in MONTHS_AR[i] + ("شهر " + MONTH_NUM[i],):
            if w in text:
                return w
    return ""


def dup_retire_after():
    """Fleet check 2026-11-28: how many duplicate recycles a slot gets before it is retired. Repository variable
    DUP_RETIRE, default 2; 0 rolls back to recycling forever."""
    try:
        return max(0, int(S(os.environ.get("DUP_RETIRE")) or "2"))
    except ValueError:
        return 2


def dup_recycles(slot_id):
    """How many times the approver already sent this slot back as a duplicate (slot_history). A failed lookup counts 0,
    so the slot is recycled as before."""
    try:
        rows = sb("GET", "slot_history?select=changed_by&slot_id=eq.%s&changed_by=eq.gh:approver:duplicate-recycle&limit=50"
                  % urllib.parse.quote(slot_id, safe="")) or []
        return len(rows)
    except Exception as e:  # noqa: BLE001 - never stop the approver on a history lookup
        log("  dup history lookup failed for %s: %s" % (slot_id, e))
        return 0


def fixed_narration(r, p):
    """منطوق أعاد المعتمِد صياغته حين يكون خطره الوحيد جملة توجيه للمشاهدة — يُقبل فقط إن بقي قريب الطول وخلا من التوجيه."""
    fx = re.sub(r"\s+", " ", S(p.get("fix"))).strip()
    old = S(r.get("narration"))
    if len(fx) <= 60 or not old or fx == old:
        return ""
    ow, nw = len(old.split()), len(fx.split())
    if not (0.8 * ow <= nw <= 1.2 * ow) or DIRECTIVE.search(fx):
        return ""
    return fx


def main():
    rows = get_slots()
    if not rows:
        log("store empty/unreachable — abort"); raise SystemExit(1)
    L = lambda v: len(S(v))
    stock = sum(1 for r in rows if r.get("status") == "Approved")
    if stock >= STOCK_CAP:
        log("approved stock %d >= %d — approver idle" % (stock, STOCK_CAP)); return
    # التعليق الموجود في Supabase صالح لنسخة السكربت الحالية (المزامنة تفرّغ القديم)
    cands = [r for r in rows if r.get("status") == "Scripted" and L(r.get("hook")) >= 25 and L(r.get("script")) >= 150
             and L(r.get("caption")) >= 25 and L(r.get("hashtags")) >= 25 and L(r.get("narration")) > 60]
    # round 40 #1: a narration whose first sentence runs past FIRST_MAX words goes back to the narrator (it stays Scripted
    # with an empty narration, and the narrator writes a new one with a short first sentence)
    for r in [r for r in cands if not first_sentence_ok(S(r.get("narration")))]:
        v = int(r.get("version") or 0) + 1
        update_slot(r["slot_id"], {"narration": "", "updated_by": "gh:approver:long-opening", "version": v})
        add_history([{"slot_id": r["slot_id"], "status": "Scripted", "changed_by": "gh:approver:long-opening",
                      "note": "الدور 40 #1: أول جملة أطول من %d كلمة بلا وقفة — رجع للراوي يكتب الصوت من جديد" % FIRST_MAX}])
        log("  %s: first sentence too long - narration cleared for the narrator" % r["slot_id"])
    cands = [r for r in cands if first_sentence_ok(S(r.get("narration")))]
    # round 62 #1: a misspelled name (config/glossary.json) is fixed in hook/script/caption/title and the voice-over goes
    # back to the narrator (it stays Scripted with an empty narration), so the wrong spelling is never spoken or shown
    import glossary
    for r in [r for r in cands if glossary.hits(" ".join(S(r.get(k)) for k in ("hook", "script", "narration", "caption", "title_seo")))]:
        found = glossary.hits(" ".join(S(r.get(k)) for k in ("hook", "script", "narration", "caption", "title_seo")))
        fields = dict((k, glossary.fix(S(r.get(k)))) for k in ("hook", "script", "caption", "title_seo") if S(r.get(k)))
        fields.update({"narration": "", "updated_by": "gh:approver:glossary", "version": int(r.get("version") or 0) + 1})
        update_slot(r["slot_id"], fields)
        add_history([{"slot_id": r["slot_id"], "status": "Scripted", "changed_by": "gh:approver:glossary",
                      "note": "الدور 62 #1: إملاء غلط (%s) — تصحّح بالنص ورجع للراوي يكتب الصوت من جديد" % "، ".join(found)}])
        log("  %s: misspelled name %s - texts fixed, narration cleared for the narrator" % (r["slot_id"], found))
    cands = [r for r in cands if not glossary.hits(" ".join(S(r.get(k)) for k in ("hook", "script", "narration", "caption", "title_seo")))]
    # round 64 #1: words tied to the day of writing (agents/timewords.py). In the script, caption or title = back to the
    # writer once with a note (again = quarantined); only in the voice-over = back to the narrator.
    import timewords
    # round 83: the on-screen hook too - its first line only, since the notes under it quote the words themselves. On
    # 2026-10-20 an approved Final Fantasy hook said «تنزل الخميس» over a clean script, and with the 50/25/25 split a
    # Gaming render can wait days for its turn. The note sends it to the writer, whose hook cleaner rewrites it.
    on_screen = lambda r: S(r.get("hook")).split("\n")[0]
    for r in [r for r in cands if timewords.found(" ".join([on_screen(r)] + [S(r.get(k)) for k in ("script", "caption", "title_seo", "narration")]))]:
        sid, v = r["slot_id"], int(r.get("version") or 0) + 1
        tw = timewords.found(" ".join([on_screen(r)] + [S(r.get(k)) for k in ("script", "caption", "title_seo")]))
        if not tw:
            update_slot(sid, {"narration": "", "updated_by": "gh:approver:timewords-voice", "version": v})
            add_history([{"slot_id": sid, "status": "Scripted", "changed_by": "gh:approver:timewords-voice",
                          "note": "الدور 64 #1: الصوت فيه «%s» (مربوطة بيوم الكتابة) — رجع للراوي" % timewords.found(S(r.get("narration")))[0]}])
            log("  %s: day-bound word in the voice-over - narration cleared for the narrator" % sid)
            continue
        prior = sb("GET", "slot_history?select=id&changed_by=eq.gh:approver:timewords&slot_id=eq." + urllib.parse.quote(sid, safe="")) or []
        if prior:
            update_slot(sid, {"status": "Quarantined", "updated_by": "gh:approver:timewords-again", "version": v})
            add_history([{"slot_id": sid, "status": "Quarantined", "changed_by": "gh:approver:timewords-again",
                          "note": ("الدور 64 #1: كلمة مربوطة بيوم الكتابة للمرة الثانية: " + tw[0])[:120]}])
            log("  %s: day-bound word again (%s) - quarantined" % (sid, tw[0]))
            continue
        idea = re.sub(r"\n\nملاحظة من المعتمِد:.*$", "", S(r.get("hook")), flags=re.S)
        update_slot(sid, {"status": "Idea", "hook": idea[:240] + timewords.NOTE % tw[0], "script": "", "caption": "", "hashtags": "",
                          "title_seo": "", "narration": "", "updated_by": "gh:approver:timewords", "version": v})
        add_history([{"slot_id": sid, "status": "Idea", "changed_by": "gh:approver:timewords",
                      "note": ("الدور 64 #1: كلمة مربوطة بيوم الكتابة: " + tw[0])[:120]}])
        log("  %s: day-bound word in the script (%s) - back to the writer once" % (sid, tw[0]))
    cands = [r for r in cands if not timewords.found(" ".join([on_screen(r)] + [S(r.get(k)) for k in ("script", "caption", "title_seo", "narration")]))]
    # round 52 #2: a narration that opens with a command verb goes back to the narrator the same way
    for r in [r for r in cands if command_opening(S(r.get("narration")))]:
        v = int(r.get("version") or 0) + 1
        update_slot(r["slot_id"], {"narration": "", "updated_by": "gh:approver:command-opening", "version": v})
        add_history([{"slot_id": r["slot_id"], "status": "Scripted", "changed_by": "gh:approver:command-opening",
                      "note": "الدور 52 #2: أول كلمة فعل أمر («%s») — رجع للراوي يكتب الصوت من جديد" % command_opening(S(r.get("narration")))}])
        log("  %s: command-verb opening - narration cleared for the narrator" % r["slot_id"])
    cands = [r for r in cands if not command_opening(S(r.get("narration")))]
    cands.sort(key=lambda r: str(r["slot_id"]))
    cands = cands[:BATCH]
    waiting = sum(1 for r in rows if r.get("status") == "Scripted" and L(r.get("narration")) <= 60)
    if not cands:
        log("no candidates (waiting for narration: %d)" % waiting); return

    POOL = ("Approved", "Produced", "Scheduled", "Published")
    recent_rows = sorted([r for r in rows if r.get("status") in POOL and not str(r["slot_id"]).startswith(("ar-", "probe-"))
                          and (S(r.get("title_seo")) or S(r.get("hook")))],
                         key=lambda r: str(r["slot_id"]), reverse=True)[:80]
    recent = "\n".join("%s | %s | %s" % (r["slot_id"], r["status"], (S(r.get("title_seo")) or S(r.get("hook")))[:110]) for r in recent_rows)
    block = "\n\n---\n\n".join(
        "SLOT: %s\nالعنوان: %s || المنطوق (يُقال حرفياً في الفيديو): %s || السكربت: %s || الكابشن: %s || النص المرئي: %s || معلومات الفكرة: %s"
        % (r["slot_id"], S(r.get("title_seo")), S(r.get("narration"))[:600], S(r.get("script"))[:2000],
           S(r.get("caption"))[:300], S(r.get("onscreen_text"))[:200], S(r.get("production_brief"))[:700] or "(لا شيء)") for r in cands)
    log("candidates: %s (stock %d, waiting narration %d)" % ([r["slot_id"] for r in cands], stock, waiting))

    parsed = None
    try:
        txt, provider = llm(PROMPT.format(recent=recent or "(لا شيء)", block=block), temperature=0, max_tokens=24576, timeout=240)
        parsed = json.loads(txt.replace("```json", "").replace("```", "").strip())
        if not isinstance(parsed, list): parsed = None
    except Exception as e:
        log("screen failed (%s) — nothing changes, retry next run" % e)
    if parsed is None:
        log("APPROVER-SCREEN-FAILED"); raise SystemExit(1)

    by_id = {str(p.get("slot")): p for p in parsed if isinstance(p, dict) and p.get("slot")}
    known = {str(r["slot_id"]) for r in recent_rows} | {str(r["slot_id"]) for r in cands}
    all_rows = {str(r["slot_id"]): r for r in rows}
    approve, quarantine, duplicate, unjudged = [], [], [], []
    stale = []   # round 32 #2: gardening slots that speak of a past month
    invented = []   # round 44 #4: specific claims that are not in the idea's facts
    rephrased = []   # خطره الوحيد توجيه مشاهدة في المنطوق — يُعاد صياغته ويُعتمد بدل الحجر
    for r in cands:
        sid = str(r["slot_id"]); p = by_id.get(sid)
        if not p or not p.get("risk"):
            unjudged.append(sid); quarantine.append(sid); continue
        if S(p.get("invented")).lower() == "yes":   # round 44 #4
            invented.append((sid, S(p.get("invented_what")) or S(p.get("reason")))); continue
        fx = ""
        if str(p["risk"]).lower() != "none":
            fx = fixed_narration(r, p)
            if not fx:
                quarantine.append(sid); continue
        d = S(p.get("dup_of"))
        if d and d != sid and d in known:
            duplicate.append((sid, d)); continue
        sm = stale_month(r)
        if sm:
            stale.append((sid, sm)); continue
        if fx:
            rephrased.append((sid, fx)); continue
        approve.append(sid)

    for sid in approve:
        v = int(all_rows[sid].get("version") or 0) + 1
        update_slot(sid, {"status": "Approved", "updated_by": "gh:approver", "version": v})
        add_history([{"slot_id": sid, "status": "Approved", "changed_by": "gh:approver", "note": "v%d" % v}])
    for sid in quarantine:
        v = int(all_rows[sid].get("version") or 0) + 1
        reason = S((by_id.get(sid) or {}).get("reason")) or "لم يحكم عليه الفرز"
        update_slot(sid, {"status": "Quarantined", "updated_by": "gh:approver:risk", "version": v})
        add_history([{"slot_id": sid, "status": "Quarantined", "changed_by": "gh:approver:risk", "note": reason[:120]}])
    for sid, fx in rephrased:
        v = int(all_rows[sid].get("version") or 0) + 1
        update_slot(sid, {"status": "Approved", "narration": fx, "updated_by": "gh:approver:rephrased", "version": v})
        add_history([{"slot_id": sid, "status": "Approved", "changed_by": "gh:approver:rephrased",
                      "note": ("أُعيدت صياغة توجيه المشاهدة: " + S((by_id.get(sid) or {}).get("reason")))[:120]}])
    retire_after = dup_retire_after()
    for sid, d in duplicate:
        me, orig = all_rows[sid], all_rows.get(d, {})
        n_before = dup_recycles(sid) if retire_after else 0
        if retire_after and n_before >= retire_after:
            # fleet check 2026-11-28 (asked by the owner, «استمر»): 4 of 5 scripts on 2026-11-27 were duplicates, and slots were
            # recycled up to 7 times on the same dup_of - each loop spent a writer pick on a topic the channel already has.
            # After DUP_RETIRE recycles (default 2, 0 = old endless recycling) the slot leaves the idea pool.
            v = int(me.get("version") or 0) + 1
            update_slot(sid, {"status": "Blocked", "updated_by": "gh:approver:duplicate-retired", "version": v})
            add_history([{"slot_id": sid, "status": "Blocked", "changed_by": "gh:approver:duplicate-retired",
                          "note": "dup_of %s - recycled %d times already, retired" % (d, n_before)}])
            log("  %s: duplicate of %s for the %d. time - retired (Blocked)" % (sid, d, n_before + 1))
            continue

        orig_title = S(orig.get("title_seo")) or S(orig.get("hook")) or d
        my_hook = re.sub(r"^\[بذرة آلية[^\]]*\]\s*", "", S(me.get("hook")))
        hook = ("[بذرة آلية — تحتاج مراجعة] زاوية مختلفة تماماً عن فيديو موجود: «%s» (%s). الموضوع الأصلي لهذه الفكرة: %s"
                "\n\nملاحظة: احتجزها المعتمِد كتكرار — اكتب خطّافاً بمشكلة أو نتيجة أو زاوية لم تُذكر في ذلك الفيديو."
                % (orig_title[:120], d, my_hook[:200]))
        v = int(me.get("version") or 0) + 1
        update_slot(sid, {"status": "Idea", "hook": hook, "script": "", "caption": "", "hashtags": "", "title_seo": "",
                          "narration": "", "updated_by": "gh:approver:duplicate-recycle", "version": v})
        add_history([{"slot_id": sid, "status": "Idea", "changed_by": "gh:approver:duplicate-recycle", "note": "dup_of " + d}])

    for sid, sm in stale:   # round 32 #2: back to the idea pool as a seed for this month
        me = all_rows[sid]
        my_hook = re.sub(r"^\[بذرة آلية[^\]]*\]\s*", "", S(me.get("hook")))
        hook = ("[بذرة آلية — تحتاج مراجعة] %s\n\nملاحظة: احتجزها المعتمِد لأنها تذكر «%s» وهو شهر فات — اكتب الخطّاف للشهر الحالي (%s) أو بصيغة «هالأيام»، بلا ذكر شهر فات."
                % (my_hook[:240], sm, month_name()))
        v = int(me.get("version") or 0) + 1
        update_slot(sid, {"status": "Idea", "hook": hook, "script": "", "caption": "", "hashtags": "", "title_seo": "",
                          "narration": "", "updated_by": "gh:approver:stale-month", "version": v})
        add_history([{"slot_id": sid, "status": "Idea", "changed_by": "gh:approver:stale-month", "note": "شهر فات: " + sm}])
        log("  %s: speaks of %s (a past month) - back to the idea pool as a seed for %s" % (sid, sm, month_name()))

    for sid, what in invented:   # round 44 #4: back to the writer once with a note; invented again = quarantine
        me = all_rows[sid]
        prior = sb("GET", "slot_history?select=id&changed_by=eq.gh:approver:invented&slot_id=eq." + urllib.parse.quote(sid, safe="")) or []
        v = int(me.get("version") or 0) + 1
        if prior:
            update_slot(sid, {"status": "Quarantined", "updated_by": "gh:approver:invented-again", "version": v})
            add_history([{"slot_id": sid, "status": "Quarantined", "changed_by": "gh:approver:invented-again", "note": ("اختلاق للمرة الثانية: " + what)[:120]}])
            log("  %s: invented again (%s) - quarantined" % (sid, what[:60]))
            continue
        my_hook = re.sub(r"\n\nملاحظة من المعتمِد:.*$", "", S(me.get("hook")), flags=re.S)
        hook = ("%s\n\nملاحظة من المعتمِد: السكربت السابق فيه تفصيلة مو موجودة في معلومات الفكرة («%s») — اكتبه بلا أي رقم أو ميزة أو مكان أو سعر مو مذكور فيها."
                % (my_hook[:240], what[:80]))
        update_slot(sid, {"status": "Idea", "hook": hook, "script": "", "caption": "", "hashtags": "", "title_seo": "",
                          "narration": "", "updated_by": "gh:approver:invented", "version": v})
        add_history([{"slot_id": sid, "status": "Idea", "changed_by": "gh:approver:invented", "note": ("تفصيلة مختلقة: " + what)[:120]}])
        log("  %s: invented detail (%s) - back to the writer once" % (sid, what[:60]))

    for r in cands:
        p = by_id.get(str(r["slot_id"])) or {}
        log("  %s | %s | risk=%s dup_of=%s | %s" % (r["slot_id"], S(r.get("pillar")), p.get("risk", "unjudged"),
                                                     S(p.get("dup_of")), S(p.get("reason"))[:80]))
    log("approver done: approved=%s rephrased=%s quarantined=%s duplicates=%s unjudged=%s (dry_run=%s)"
        % (approve, [s for s, _ in rephrased], quarantine, [d[0] for d in duplicate], unjudged, DRY_RUN))

if __name__ == "__main__":
    main()
