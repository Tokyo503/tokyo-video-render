# -*- coding: utf-8 -*-
"""كاتب السكربت (Idea → Scripted) — نسخة GitHub Actions على Supabase.
منقول حرفياً من n8n nWTqqUIkp4FMZfpJ في 2026-09-24 (المرحلة 2 من استبدال n8n).
"""
import json, os, re
from datetime import datetime, timezone, timedelta
from common import get_slots, update_slot, add_history, llm, S, log
from claude_llm import claude_model   # round 45 #2
from state import put_state
import pillars
import glossary   # round 62 #1: name spellings
import timewords   # round 64 #1: day-bound words
import lanes   # round 84: Gaming news, kitchen-scrap Gardening and One Piece lanes

MAX = int(os.environ.get("MAX_PICKS") or 4)
CLAUDE_OFF_EXTRA = int(os.environ.get("CLAUDE_OFF_EXTRA") or 2)   # round 86 #1: extra scripts on a night Claude is out
# round 88 #1: an idea whose brief carries this tag is a big release (Call of Duty: Modern Warfare 4 on 2026-10-23):
# it is written first and is not held by the Gaming stock cap of round 84, since its week is the one that counts.
BIG_LAUNCH = "[إطلاق كبير]"
AUTOMATON_FIRST = int(os.environ.get("AUTOMATON_FIRST") or 0)   # round 79: was 1 · round 92 #2: 0 - its 3 Gaming videos to 2026-10-24 averaged 154 TikTok views and a YouTube median of 4, so its ideas compete by pillar need; a big release ([إطلاق كبير]) keeps the first lane
MAX_AGE_DAYS = 60
DEADLINE_FIRST = (os.environ.get("DEADLINE_FIRST") or "1").strip() != "0"   # weekly 2026-11-28 #1 (see run)
STOCK_CAP = 36   # round 26 #5: hard ceiling for all pillars together (was 30 for everything)
STOCK_TARGET = 16   # round 94 #1: four days of publishing - at or above it the night writes only its urgent picks
PUBLISH_PER_DAY = 4   # round 66 #1: the publisher's daily runs (11:00 / 13:00 / 16:00 / evening)
PILLAR_CAP = pillars.caps()   # round 26 #5: ceil(30 x share) + 2 each - the split comes from config/pillars.json (round 31 #3)

# round 74 #3: a sent-back idea keeps its hook, and the writer never rewrites hooks - so when the error the reviewer or
# the approver flagged sits in the hook itself (2026-10-15 Call of Duty «22 أكتوبر», «لاعبين الخليج يهجرون الشوتر»),
# the rewrite repeats it and the second strike quarantines the slot. The hook is cleaned before the script is written.
HOOK_FIX_PROMPT = """هذا خطّاف فيديو قصير يظهر مكتوب على الشاشة، وتحته ملاحظة عن غلط لقاه المراجع في السكربت اللي انكتب منه.

الخطّاف: %s

الملاحظة: %s

إذا الخطّاف نفسه فيه الغلط اللي تذكره الملاحظة (نفس الادعاء أو الرقم أو التاريخ أو الميزة، حتى لو بكلمات ثانية)، اكتب خطّاف بديل واحد من ٨ إلى ١٤ كلمة باللهجة الخليجية البيضاء: نفس الموضوع، بلا الغلط، بلا أي معلومة جديدة، وما يبدأ بفعل أمر.
إذا الخطّاف سليم والغلط في السكربت بس، أخرج الكلمة SAME وحدها.
أخرج الخطّاف أو SAME فقط، بلا شرح ولا علامات تنصيص."""
SENT_BACK_RE = re.compile(r"\n\nملاحظة من (?:المراجع|المعتمِد):")


def clean_flagged_hook(r):
    """Round 74 #3: the slot row, with its on-screen hook rewritten when it repeats the flagged error (notes kept)."""
    h = S(r.get("hook"))
    m = SENT_BACK_RE.search(h)
    if not m or h.startswith("["):
        return r
    head, notes = h[:m.start()].strip(), h[m.start():]
    sid = S(r.get("slot_id"))
    try:
        out, _ = llm(HOOK_FIX_PROMPT % (head, notes.strip()[:700]), temperature=0.3, max_tokens=300, claude=claude_model("light"))
    except Exception as e:  # noqa: BLE001 - the script is still written from the old hook
        log("%s: flagged-hook check skipped (%s)" % (sid, e))
        return r
    new = next((x.strip() for x in S(out).splitlines() if x.strip()), "")
    new = re.sub(r"\s+", " ", new).strip().strip("«»\"'*").strip()
    if not new or new.upper() == "SAME" or new == head:
        return r
    try:
        from approver import command_opening
        cmd = command_opening(new)
    except Exception:  # noqa: BLE001
        cmd = ""
    if not (15 < len(new) <= 160) or "ملاحظة" in new or "بذرة" in new or cmd:
        log("%s: flagged-hook rewrite unusable, old hook kept: %s" % (sid, new[:90]))
        return r
    v = int(r.get("version") or 0) + 1
    log("%s: hook carried the flagged error - cleaned before writing: %s" % (sid, new))
    update_slot(sid, {"hook": new + notes, "updated_by": "gh:writer:hookclean", "version": v})
    add_history([{"slot_id": sid, "status": "Idea", "changed_by": "gh:writer:hookclean",
                  "note": ("الخطّاف كان فيه نفس الغلط: «%s» ← «%s»" % (head[:90], new[:90]))[:220]}])
    return dict(r, hook=new + notes, version=v)


PERSONAS = {
  "Gaming": "أنت صاحبه القيمر اللي يعرف اللعبة زين ويفضح له السر بثقة وبسرعة، بدون ما تدّعي إنك لعبتها. الجملة الأولى تحدٍ للمشاهد أو قصة لاعب أو قرار صعب داخل اللعبة، مو وصف لميزاتها (خطّافات التحدي والقصة مسكت 42–50٪ بأول 3 ثواني، ووصف اللعبة والإعدادات 8–13٪)، والرقم بس إذا موجود في معلومات الفكرة. مصطلحات القيمرز مسموحة بلا شرح (بوس، لفل، بلد، كومبو). الإيقاع: جمل قصيرة متلاحقة، معلومة قابلة للتطبيق في كل جملتين. الخاتمة تحدٍ للمشاهد (تقدر تسويها؟). لا تبني الفيديو على إعدادات أو تكتيكات أو تجميعة (هذي مسكت 10–13٪ بس بأول 3 ثواني)، ابنه على قصة أو إنجاز أو حكم صادم.",
  "Anime": "أنت متابع أنمي مخضرم عنده رأي جريء ويدافع عنه. هذا المحور هو الأضعف احتفاظاً في القناة، فالجملة الأولى لازم تكون رأياً خلافياً أو ترتيباً صادماً أو لحظة محددة باسم الشخصية والآرك — لا مدحاً عاماً للقصة ولا حكياً للأحداث من البداية. ممنوع: القصة جميلة، الرسم رائع، أنصحكم تشوفون. المطلوب: موقف واحد محدد تدافع عنه بدليل من داخل العمل، وعاطفة مسمّاة (قهر، صدمة، حرقة). الخاتمة سؤال يقسم الجمهور نصفين (مين معه حق؟ مين الأقوى؟).",
  "Gardening": "أنت جار عنده بلكونة خضراء ويعطي وصفة عملية بدون فلسفة. الجملة الأولى نتيجة + قيد (غابة بمية ريال، نبتة ما تموت لو نسيتها شهر). خاطب المشاهد بـ غرفتك وبلكونتك وجوّ الخليج الحار، واذكر أرقاماً ملموسة (سعر، أيام، عدد نبتات) وخطوات بسيطة تُنفّذ اليوم. النبرة دافئة ومطمئنة لا متحمسة بزيادة. الخاتمة سؤال عن نبتة المشاهد نفسه."
}

PROMPT = """أنت كاتب سكربت محترف لقناة عربية قصيرة اسمها Tokyo، جمهورها ١٦-٣٥ في السعودية والخليج. اللهجة خليجية بيضاء مفهومة للجميع، بلا تكلّف وبلا فصحى ثقيلة.

الفكرة: {hook}
المحور: {pillar} | المنصة: {platform} | الصيغة: short
{brief}
شخصية المحور — التزم بها في النبرة والإيقاع وبناء الجملة الأولى:
{persona}

قيد الإنتاج — اقرأه قبل أن تكتب حرفاً:
هذا السكربت يُنتَج آلياً: تعليق صوتي فوق مواد تملكها القناة فقط. القناة لا تملك حقوق أي لقطة من أنمي أو فيلم أو مسلسل، ولا أي سينماتيك أو عرض رسمي للعبة، ولا أي موسيقى مملوكة.
لذلك اكتب سكربتاً **يُفهم بالسماع وحده**، ولا يطلب من المشاهد أن يرى مشهداً محدداً ليفهم.
ممنوع منعاً مطلقاً: أي جملة توجّه إلى عرض لقطة أو مشهد أو مونتاج أو تسجيل شاشة؛ وأي إحالة إلى «شوفوا هذا المشهد» أو «اللقطة اللي قدامكم» أو «لاحظوا في الفيديو»؛ وأي وصف لجودة عرض مثل 4K أو إعادة بطيئة؛ وأي وعد يحتاج بشراً مثل «اكتب كذا وبرسلك الرابط» — لا بشر في حلقة النشر.
مسموح ومطلوب: السرد والتحليل والمعلومة والرأي والمقارنة والقصة ورواية تجربة شخصية في اللعب — أي شيء يصلّح أن يُقال فوق مرئيات مولّدة أصلية أو نص على الشاشة.
ذكر اسم اللعبة أو الأنمي ووصف أحداثه وشخصياته بالكلام مسموح تماماً — الممنوع هو توجيه الإنتاج إلى عرض مادة محمية، لا الحديث عنها.

اكتب خمسة أجزاء مفصولة بالرمز ||| حرفياً، بلا مقدمة ولا عناوين ولا شرح، وبنفس الترتيب:

الجزء الأول — السكربت:
نص تعليق صوتي متصل يُنطق بصوت عالٍ، من ٩٠ إلى ١٢٠ كلمة. الفيديو النهائي قصير (شورتس بنحو ١٨ ثانية)، وكاتب التعليق الصوتي يكثّفه إلى ٤٠–٥٠ كلمة تُنطق حرفياً — فضع أقوى معلومة في أوله، ولا تكتب حشواً سيُحذف.
اذكر اسم العمل (اللعبة أو الأنمي أو النبتة) المذكور في الفكرة صراحةً في السكربت، ولا تنتقل إلى عمل آخر أبداً.

قاعدة الجملة الأولى — أهم قيد في هذا التوجيه:
الجملة الأولى هي الادّعاء نفسه، لا تمهيداً له. ابدأ بحقيقة صادمة أو رقم أو نتيجة مباشرة (مو بفعل أمر مثل اصنع أو اقلب أو ودّع أو جرّب أو اقتل، لأن الافتتاحية بفعل أمر مسكت 13–15٪ بس بأول 3 ثواني مقابل 21–29٪ لغيرها)، في اثنتي عشرة كلمة أو أقل، وليكن مضمونه هو مضمون الفكرة المكتوبة في آخر هذا التوجيه.
ممنوع منعاً مطلقاً أن يبدأ السكربت بأي من هذه: تخيل · تخيلوا · عمرك سألت · هل سألت نفسك · هل تعلم · هل تتذكر · في هذا الفيديو · اليوم بنتكلم عن · كلنا نعرف · خلك من.
وممنوع أن تطلب من المشاهد أن يتخيل أو يتذكر أو يسأل نفسه قبل أن تعطيه سبباً للبقاء — الجمهور بارد ولم يخترك، ولن يبذل مجهوداً مقابل وعد مؤجّل.
السؤال مسموح في الخاتمة وحدها، لا في الافتتاح.

أمثلة محلولة من القناة نفسها — احتذِ حذوها حرفياً:

ضعيف: تخيل تموت مية مرة في ساعة وحدة بس...
قوي: مية موتة في ساعة وحدة، وهذا ثمن إنك تخلص إلدن رينغ بعصا خشب.

ضعيف: تخيل تقضي عشر سنين من عمرك تتابع قصة...
قوي: ضيعت عشر سنين من عمرك تتابع قصة كاتبها كرهك في الأخير.

ضعيف: تخيل يخلص الموسم وأنت لسه ما شفت هالثلاثة؟
قوي: الموسم خلص وأنت ما شفت أفضل 3 أنميات فيه. هذه هي.

وممنوع أن تكون الجملة الأولى إعلان قائمة أو نصائح عامة مثل «أفضل ٥ إعدادات…» أو «نصائح لازم تعرفها…» أو «أقوى ١٠ شخصيات…» أو «إليك…». بيانات القناة نفسها: الفيديوهات التي افتتحت بقائمة أو نصائح بقي معها ١٠–١٣٪ فقط من المشاهدين بعد أول ٣ ثوانٍ، والتي افتتحت بقصة أو توقع أو حكم صادم بقي معها أكثر من ٤٦٪. إذا كانت الفكرة قائمة فعلاً، افتح بأقوى عنصر فيها كحكم أو نتيجة أو قصة، ثم أكمل الباقي.

ضعيف: أفضل ٥ إعدادات في كول أوف ديوتي لازم تغيّرها الحين.
قوي: إعداد واحد في كول أوف ديوتي يخسّرك كل مواجهة قريبة، وأغلب اللاعبين ما لمسوه.

لاحظ النمط: القوي يبدأ برقم أو بتقرير صادم منجز (مية موتة · ضيعت · الموسم خلص)، مو بفعل أمر، ويضع القيد أو المفاجأة في نفس النفس بدل أن يؤجّلها.

ابنِ المحتوى على معلومة أو زاوية محددة واحدة، لا على عموميات.
الفيديو ينزل بعد كتابة السكربت بأيام، فلا تربط أي إصدار أو حدث بـ«بكرة» أو «اليوم» أو «أمس» أو «هالأسبوع» أو «الأسبوع الجاي». اذكر التاريخ نفسه كما ورد في معلومات الفكرة لشي صار (مثل «نزلت ١٣ أكتوبر»)، وإن ما ورد تاريخ فلا تحدد وقتاً. ولا تكتب موعداً قادماً بصيغة المستقبل (مثل «الحلقة الثانية بتنزل الجمعة ٩ أكتوبر» أو «بيعرض السبت الساعة عشرة»): الفيديو ممكن ينزل بعد الموعد فيصير الكلام غلط. اكتب صيغة تبقى صحيحة بعده، مثل «بدأ عرض موسمه الثاني في أكتوبر»، وبلا يوم أسبوع ولا ساعة.
اختم بدعوة قصيرة تستفز التعليق.
ممنوع تماماً: النجوم والعناوين وأرقام التوقيت ووصف المشاهد وكلمة بصرياً والرموز التعبيرية. نص سردي متصل فقط، لأنه يُغذّى مباشرة لمحرك تعليق صوتي آلي.

الجزء الثاني — الكابشن (يضيف ولا يكرّر):
سطران أو ثلاثة بالعربية الخليجية عن نفس العمل.
**قاعدة ملزمة:** الكابشن ليس ملخّصاً للسكربت ولا إعادة صياغة لأول جملة فيه. لازم يضيف شيئاً لا يُسمع في الفيديو: معلومة ثانية، أو رقماً إضافياً، أو حالة مختلفة ينطبق عليها الكلام، أو سؤالاً يجيب عنه الفيديو.
السبب: على فيسبوك — وهو أكبر مصدر وصول في القناة بالقياس — يُقرأ الكابشن قبل تشغيل الفيديو، فكابشن مكرر يضيع أقوى فرصة.
افتح بخطاف واختم بسؤال مباشر للجمهور.

الجزء الثالث — العنوان (عنوان بحث، لا خطّاف):
سطر واحد بالعربية الفصحى المبسّطة، من ٣٥ إلى ٦٠ حرفاً.
**ابدأ باسم العمل كما يكتبه الناس في البحث** (اسم اللعبة أو الأنمي أو النبتة)، ثم نقطتان رأسيتان ثم الزاوية المحددة.
السبب: خُمس مشاهدات يوتيوب تأتي من البحث، والباحث يكتب اسم العمل لا عبارة مثيرة.
مثال قوي: إلدن رينغ: تحدي ليفل ١ ضد مالينيا
مثال ضعيف: أصعب تحدي واجهته في حياتي
بلا رموز تعبيرية وبلا علامات تنصيص وبلا هاشتاقات.

الجزء الرابع — الهاشتاقات:
من ستة إلى ثمانية وسوم مفصولة بمسافات، كل وسم يبدأ بـ# وبلا مسافات داخله (استعمل الشرطة السفلية للفصل). رتّبها بالأهم أولاً — تيك توك يأخذ الأربعة الأولى فقط. اخلط العربي والإنجليزي، واذكر اسم العمل في أول وسم.

الجزء الخامس — دعوة التفاعل:
سطر واحد قصير يدعو للمتابعة أو التعليق، بلا رموز تعبيرية وبلا وعد يحتاج بشراً.

قيود مطلقة — إن انطبق أي منها على الفكرة، أخرج الكلمة REJECT وحدها بلا أي شيء آخر:
قضية جنائية أو محاكمة أو جريمة حقيقية؛ شخص حقيقي حي مذكور باسمه؛ سياسة معاصرة؛ مقامرة أو رهان؛ عملات رقمية أو استثمار؛ خمر أو مخدرات أو محتوى جنسي أو عنف صريح؛ ادّعاء طبي أو مالي لا تستطيع دعمه.
شخصيات الأنمي والألعاب خيالية ومستثناة.

الشكل الحرفي: السكربت|||الكابشن|||العنوان|||الهاشتاقات|||دعوة التفاعل"""

DEDUPE_PROMPT = """أنت محرر يمنع تكرار المواضيع في قناة فيديو قصيرة عربية.

فيديوهات صنعتها القناة أو كتبت سكربتها (المعرّف: الخطّاف):
{recent}

أفكار مرشحة للكتابة اليوم (المعرّف: الخطّاف):
{cands}

الفكرة المرشحة تُعد مكررة فقط إذا كانت عن نفس العمل (نفس اللعبة أو الأنمي أو النبتة) وبنفس الزاوية أو الوعد تقريباً، بحيث يشعر المشاهد أنه شاف هذا الفيديو قبل.
نفس العمل بزاوية مختلفة واضحة ليس تكراراً. عملان مختلفان ليسا تكراراً حتى لو تشابهت الصياغة.
قارن المرشحات بالموجود، وقارنها ببعضها أيضاً (إن تكررت مرشحتان فعلّم الثانية مكررة للأولى).
إن شككت فلا تعلّمها مكررة.

أخرج JSON فقط بلا أي نص آخر وبلا علامات كود:
{{"dups":[{{"slot":"معرّف المرشحة","same_as":"معرّف الفيديو الموجود","why":"سبب قصير"}}]}}
وإن لم يوجد تكرار: {{"dups":[]}}"""

def brief_block(r):
    # round 43: the writer used to see only the hook, so a seed's facts (and its "use only these facts" line) never
    # reached the model. The brief is now the fact source; a release-week automaton seed is written as news.
    b = S(r.get("production_brief")).strip()
    if not b:
        return ""
    out = "\nمعلومات الفكرة (المصدر الوحيد للحقائق — لا تضف حقيقة من عندك):\n" + b[:1200] + "\n"
    if "[بذرة من الأوتوماتون" in b:
        out += ("\nتنبيه: هذه لعبة نزلت هذا الأسبوع ولم يلعبها أحد في القناة. اكتبها خبراً لا تجربة، في الأجزاء الخمسة كلها. "
                "استعمل الحقائق المذكورة أعلاه فقط. ممنوع منعاً مطلقاً: رواية تجربة لعب شخصية، أو نصائح أو أسرار أو طرق لعب، "
                "أو أي ميزة أو رقم أو مكان أو شخصية أو سعر أو تحديث غير مذكور أعلاه — المشاهد اللاعب سيكشف أي اختلاق. "
                "وإن طُلب منك في الكابشن رقم إضافي فاستعمل حقيقة أخرى من المذكور أعلاه بدل أن تخترع. "
                "قاعدة الجملة الأولى تبقى: ابدأ بالخبر نفسه حقيقةً مباشرة. "
                # round 49: Claude spoke this note aloud on 2026-10-12 («هذا خبر مو تقييم، لأن ما أحد لعبها») - and "nobody played it" is false
                "هذا التنبيه موجّه لك أنت فقط: لا تذكره ولا تلمّح له في النص المنطوق (لا تقل «هذا خبر مو تقييم» ولا «ما أحد لعبها»)؛ "
                "لو حبيت توضّح إننا ما جرّبناها فمكانها الكابشن فقط وبصيغة «ما جرّبناها للحين».\n")
    return out


def slot_age_days(sid):
    m = re.match(r"^(\d{4})-(\d{2})(?:-(\d{2}))?", str(sid or ""))
    if not m: return None
    day = m.group(3) or "15"
    try:
        ts = datetime.strptime("%s-%s-%s" % (m.group(1), m.group(2), day), "%Y-%m-%d")
    except ValueError:
        return None
    return (datetime.now(timezone.utc).replace(tzinfo=None) - ts).total_seconds() / 86400 - 0.125  # ~+03:00

def clean(v):
    return re.sub(r'^["\'«»“”*\s]+|["\'«»“”*\s]+$', "", S(v))

def learn_guide():
    '''Round 32 #4: the learner (past its 30-video threshold since 2026-09-28) writes each Monday what works and what does
    not; until now only the seeds carried it and the writer never saw it. The "يفلح / ما يفلح" part of its latest brief,
    when under 15 days old, goes into the writer's persona - as guidance, not text to copy.'''
    try:
        from state import read_state
        ll = read_state()[0].get("learn-latest") or {}
        txt, when = S(ll.get("verdict")), S(ll.get("checked_at"))[:16]
        age = (datetime.now(timezone(timedelta(hours=3))).replace(tzinfo=None) - datetime.strptime(when, "%Y-%m-%d %H:%M")).days
        if "يفلح" not in txt or age > 15:
            log("learn guide: none (age %s days)" % age); return ""
        part = txt.split("الاحتفاظ:")[0].strip()[:700]
        log("learn guide: %d chars from %s" % (len(part), when))
        return "\n\nتوجيه من أرقام القناة (حلقة التعلّم %s) — استفد منه في اختيار الزاوية وصياغة الخطّاف، ولا تنسخه حرفياً:\n%s" % (when[:10], part)
    except Exception as e:  # noqa: BLE001 - the writer works without it
        log("learn guide skipped: %s" % e); return ""

def avoid_guide():
    """Round 51 #3: heavy-MSA phrases the second reviewer (Opus) keeps flagging, refreshed weekly by reviewer.py into
    ops_state writer-avoid. Same text for both text A/B arms, so the experiment stays fair."""
    try:
        from state import read_state
        st = read_state()[0].get("writer-avoid") or {}
        p = st.get("payload")
        p = json.loads(p) if isinstance(p, str) and p.strip() else (p if isinstance(p, dict) else {})
        phrases = [S(x) for x in (p.get("phrases") or []) if S(x)][:10]
        if not phrases:
            return ""
        log("avoid guide: %d phrases" % len(phrases))
        return ("\n\nتراكيب فصحى ثقيلة رصدها المراجع في سكربتات سابقة — لا تستخدمها ولا ما يشبهها، وقلها باللهجة الخليجية: "
                + "، ".join("«%s»" % x for x in phrases))
    except Exception as e:  # noqa: BLE001 - the writer works without it
        log("avoid guide skipped: %s" % e); return ""

_SEARCH = []

def search_guide():
    """Round 89 #3: 73% of the Anime YouTube views of the 30 days to 2026-10-23 came from search (Gaming / Gardening ~28%),
    so the Anime writer sees the search terms that brought viewers (youtube.py searchterms, weekly into ops_state
    yt-searchterms) and writes the show's name in the title the way people search it. Read once per run; 15 days max."""
    if _SEARCH:
        return _SEARCH[0]
    out = ""
    try:
        from state import read_state
        st = read_state()[0].get("yt-searchterms") or {}
        p = st.get("payload")
        p = json.loads(p) if isinstance(p, str) and p.strip() else (p if isinstance(p, dict) else {})
        when = S(st.get("checked_at"))[:16]
        age = (datetime.now(timezone(timedelta(hours=3))).replace(tzinfo=None) - datetime.strptime(when, "%Y-%m-%d %H:%M")).days
        terms = [S(t.get("term")).strip() for t in ((p.get("by_pillar") or {}).get("Anime") or [])
                 if isinstance(t, dict) and S(t.get("term")).strip()][:25]
        if terms and age <= 15:
            out = ("\n\nكلمات بحث جابت مشاهدين لفيديوهات الأنمي في يوتيوب آخر 30 يوم: " + "، ".join("«%s»" % x for x in terms)
                   + "\nإذا اسم الأنمي في الفكرة له صيغة في هالقائمة (عربي أو إنجليزي)، اكتبه بنفس الصيغة في أول العنوان، "
                   "وخل باقي العنوان طبيعي. لا تحشر كلمات بحث ما تخص الفكرة، ولا تنسخ كلمة مكتوبة غلط إملائياً (مثل «هوجوم العاماليقا»): اكتب الاسم الصحيح الأقرب لها.")
            log("search guide: %d Anime terms from %s" % (len(terms), when))
        else:
            log("search guide: none (%d terms, age %s days)" % (len(terms), age))
    except Exception as e:  # noqa: BLE001 - the writer works without it
        log("search guide skipped: %s" % e)
    _SEARCH.append(out)
    return out

def extra_for(pillar, guide):
    month = search_guide() if pillar == "Anime" else ""   # round 89 #3: Anime names as YouTube viewers search them
    if pillar == "Gardening":   # round 32 #2: seasonal advice is written for the month it will air in
        from approver import month_name
        month = "\n\nالشهر الحالي %s: لا تربط النصيحة بشهر فات؛ إن ذكرت الفكرة شهراً فات فاكتبها لهالأيام أو لهالموسم." % month_name()
    return guide + month

def digest_line(verdict, written, by_pillar, note):
    '''Round 31 #4: one line for the 21:30 e-mail - what the night's writer wrote per pillar against the split, so a
    night like 2026-10-04 (4 Anime, 0 Gardening) shows up the same day.'''
    if not written:
        return 'الكاتب الليلة الماضية ما كتب ولا سكربت (%s — %s)' % (verdict, note)
    ar = {'Gaming': 'ألعاب', 'Anime': 'أنمي', 'Gardening': 'زراعة'}
    parts = ' · '.join('%s %d' % (ar[p], (by_pillar or {}).get(p, 0)) for p in pillars.PILLARS)
    return 'الكاتب الليلة الماضية كتب %d سكربت: %s (النسبة %s)' % (len(written), parts, pillars.LABEL)

SHORT_MIN = 300   # a script must be longer than this (characters) to become Scripted
SHORT_NUDGE = ("\n\nتنبيه: محاولتك السابقة كان فيها السكربت قصير جداً (%d حرف تقريباً). "
               "اكتب السكربت كاملاً من ٩٠ إلى ١٢٠ كلمة، بنفس الأجزاء الخمسة المفصولة بـ |||.")

def is_short(raw):
    """True when the answer has the parts but the script is too short to keep (not a REJECT, not a broken answer)."""
    raw = S(raw)
    return "REJECT" not in raw and "|||" in raw and len(clean(raw.split("|||")[0])) <= SHORT_MIN

def retry_short(raw, provider, prompt, cache, sid, call=None):
    """2026-11-29: on the free Gemini Flash-Lite half the scripts came back at 190-270 characters (prompt asks 90-120
    words), so they stayed Idea and the Approved queue fell to 1.5 days. A short answer gets one more try with a
    length note, then Groq's free gpt-oss-120b. The longest answer wins. WRITER_SHORT_RETRY=0 rolls back."""
    if os.environ.get("WRITER_SHORT_RETRY", "1").strip() == "0" or not is_short(raw):
        return raw, provider
    call = call or llm
    best, best_p = raw, provider
    full = "".join(c for c in (cache or []) if c) + prompt
    tries = [("same", lambda: call(prompt + SHORT_NUDGE % len(clean(raw.split("|||")[0])), temperature=0.9,
                                   max_tokens=2048, cache=cache))]
    try:
        import common
        tries.append(("groq", lambda: (common._groq(full + SHORT_NUDGE % len(clean(raw.split("|||")[0])), 0.9, 2048), "groq")))
    except Exception:  # noqa: BLE001
        pass
    for name, fn in tries:
        try:
            out, p = fn()
        except Exception as e:  # noqa: BLE001
            log("%s: short-script retry (%s) failed: %s" % (sid, name, str(e)[:160])); continue
        if not out or "|||" not in S(out) or "REJECT" in S(out):
            continue
        if len(clean(S(out).split("|||")[0])) > len(clean(S(best).split("|||")[0])):
            best, best_p = out, p
        log("%s: short-script retry (%s) -> %d chars" % (sid, name, len(clean(S(out).split("|||")[0]))))
        if not is_short(best):
            break
    return best, best_p

def heartbeat(verdict, written, rejected, marked, degraded, note, by_pillar=None):
    '''t2-writer - the guard reader's daily heartbeat for this agent (2026-09-30). Until now only the n8n sync wrote it,
    and only when it pulled a row still marked gh:writer; the narrator and the approver re-mark every row within two
    minutes, so a fully successful night left the key stale and the brief reported the writer as dead.
    Best effort: a failure here never fails the writer.'''
    try:
        put_state('t2-writer', verdict, {'written': len(written), 'slots': written, 'rejected': rejected,
                  'duplicates': marked, 'degraded': degraded, 'note': note, 'runner': 'github-actions writer.py',
                  'by_pillar': by_pillar or {}, 'digest_line': digest_line(verdict, written, by_pillar, note)},
                  needs_action='yes' if verdict == 'WRITER-FAIL' else 'no', writer='gh:writer')
    except Exception as e:  # noqa: BLE001
        log('t2-writer heartbeat not written: %s' % e)

def night_max(base, probe):
    """Round 86 #1: the night's script count. On 2026-10-23 the Max plan's API credit ran out and the writer moved to
    Gemini, whose scripts were sent back far more often (round 73: Gemini 3 of 14 passed, Claude 9 of 11). While Claude
    is out (credit spent or key refused) a scheduled night writes CLAUDE_OFF_EXTRA more; manual runs (under 4) stay. Pure."""
    if base >= 4 and probe in ("credit", "key"):
        return base + CLAUDE_OFF_EXTRA
    return base


# round 104 #1 (2026-11-04, approved by the owner): weekly #13 held four niche Anime ideas «يوقفه لين 2026-11-16», but the
# hold only made them "not famous" for weekly #8's famous-only filter - two went through the timely lane (The Apothecary
# Diaries, Ranma 1/2) and two through the YouTube-search lane, and all four were written on 2026-11-02/03. An idea whose
# brief carries «يوقفه لين <date>» (or «يوقفها») is now never written on or before that date, whatever lane it is in.
HOLD = re.compile(r"يوقف(?:ه|ها) لين (\d{4}-\d{2}-\d{2})")


def hold_active(r, today):   # not `held`: main() has a local list of that name (round 84 #1), see 2026-11-04 dry run
    """True while r's brief holds it until a date that is today (Riyadh, YYYY-MM-DD) or later. Pure."""
    m = HOLD.search(S(r.get("production_brief")))
    return bool(m) and today <= m.group(1)


def cache_parts(prompt):
    """Round 106 #1 (2026-11-04, approved by the owner): (cache, rest) for Claude's prompt cache - the filled PROMPT
    reordered as the fixed rules first, the pillar persona (with the learner guide, avoid list and name spellings)
    second, the idea last. The rules are the same for every script of the night and the persona for every script
    of its pillar, so from the second script on Claude reads them at 5% of the input price. Same words; a prompt of
    another shape goes as it is. Pure."""
    a, b, c = prompt.find("\n\nالفكرة: "), prompt.find("\nشخصية المحور"), prompt.find("\n\nقيد الإنتاج")
    if not (0 < a < b < c):
        return None, prompt
    return [prompt[:a] + prompt[c:], "\n" + prompt[b:c]], prompt[a:b]


def main():
    global MAX   # round 86 #1
    rows = get_slots()
    only = S(os.environ.get("ONLY_SLOT"))
    if MAX >= 4 and not only and claude_model("writer"):
        import claude_llm
        _probe = claude_llm.probe()   # credit out = the rest of this run skips Claude at once, not call by call
        if night_max(MAX, _probe) != MAX:
            log("Claude is out (%s) - tonight runs on Gemini, so %d scripts instead of %d (round 86 #1)" % (_probe, night_max(MAX, _probe), MAX))
            MAX = night_max(MAX, _probe)
    if not rows:
        log("store empty/unreachable — abort without writing"); raise SystemExit(1)
    stock = [r for r in rows if r.get("status") in ("Scripted", "Approved")]
    # round 38: a timely idea that is due is written even under backpressure - the stock is fine either way, a missed
    # season (Riyadh Season, Edgerunners 2) is not
    due = lambda r: (lambda m: bool(m) and m.group(1) <= (datetime.now(timezone.utc) + timedelta(hours=3)).date().isoformat())(
        re.match(r"موسمي من (\d{4}-\d{2}-\d{2})", S(r.get("production_brief"))))
    hold_day = (datetime.now(timezone.utc) + timedelta(hours=3)).date().isoformat()   # round 104 #1
    on_hold = [r for r in rows if r.get("status") == "Idea" and hold_active(r, hold_day)]
    if on_hold:
        log("held until their date (round 104 #1): %s" % [(r["slot_id"], HOLD.search(S(r.get("production_brief"))).group(1)) for r in on_hold])
    timely_due = [r for r in rows if r.get("status") == "Idea" and not S(r.get("script")) and due(r) and not hold_active(r, hold_day)]
    if len(stock) >= STOCK_CAP and not timely_due:
        log("stock %d >= %d — writer idle (backpressure)" % (len(stock), STOCK_CAP)); heartbeat('WRITER-IDLE', [], [], [], [], 'stock %d >= %d (backpressure)' % (len(stock), STOCK_CAP)); return
    if len(stock) >= STOCK_CAP:
        log("stock %d >= %d but %d timely idea(s) are due - writing only those" % (len(stock), STOCK_CAP, len(timely_due)))

    raw_ideas = [r for r in rows if r.get("status") == "Idea"
                 and not S(r.get("script")) and not S(r.get("video_url"))
                 and len(S(r.get("hook"))) > 25
                 and "بذرة آلية" not in S(r.get("hook"))
                 and not S(r.get("hook")).startswith("[") and not hold_active(r, hold_day)]   # round 104 #1
    # round 37 #2: timely ideas (Riyadh Season, the planting season) carry production_brief "موسمي من YYYY-MM-DD: ...".
    # Before that day the writer leaves them alone; from that day they go first, like the owner's Obsidian ideas.
    opens = lambda r: (re.match(r"موسمي من (\d{4}-\d{2}-\d{2})", S(r.get("production_brief"))) or [None, ""])[1]
    today_r = (datetime.now(timezone.utc) + timedelta(hours=3)).date().isoformat()
    waiting = [r for r in raw_ideas if opens(r) and opens(r) > today_r]
    if waiting:
        log("timely ideas waiting for their day: %s" % [(r["slot_id"], opens(r)) for r in waiting])
    raw_ideas = [r for r in raw_ideas if r not in waiting]
    if len(stock) >= STOCK_CAP:
        raw_ideas = [r for r in raw_ideas if opens(r)]   # round 38: under backpressure only the due timely ideas
    ideas, too_old = [], []
    for r in raw_ideas:
        a = slot_age_days(r["slot_id"])
        (too_old if (a is not None and a > MAX_AGE_DAYS) else ideas).append(r)

    targets = dict(pillars.SPLIT)   # round 31 #3: config/pillars.json is the only place the split lives
    counts = {"Gaming": 0, "Anime": 0, "Gardening": 0}
    for r in stock:
        p = S(r.get("pillar"))
        if p in counts: counts[p] += 1
    # round 25 #3: also count what was rendered in the last 7 days (render_submitted_at), like the dispatcher, so the
    # night's scripts go to the pillar the channel is actually short of, not only the one the stock is short of.
    week = datetime.now(timezone.utc) - timedelta(days=7)
    stock_ids = {str(r["slot_id"]) for r in stock}
    for r in rows:
        p = S(r.get("pillar"))
        try:
            sub = datetime.fromisoformat(S(r.get("render_submitted_at")).replace("Z", "+00:00"))
        except ValueError:
            continue
        if sub.tzinfo is None: sub = sub.replace(tzinfo=timezone.utc)
        if sub > week and p in counts and str(r["slot_id"]) not in stock_ids: counts[p] += 1
    pool_sizes = dict((p, sum(1 for r in ideas if S(r.get("pillar")) == p)) for p in counts)
    log("pillar need: stock + 7-day renders %s, ideas waiting %s" % (counts, pool_sizes))

    is_mine = lambda r: S(r.get("updated_by")).startswith(("n8n:obsidian-inbox", "gh:obsidian")) \
                        or S(r.get("production_brief")).startswith("من Obsidian:") \
                        or lanes.timely_first(r)   # round 37 #2 · round 84 #2: seasonal Gardening goes first only with a dated event
    mine = sorted([r for r in ideas if is_mine(r) or BIG_LAUNCH in S(r.get("production_brief"))],
                  key=lambda r: (BIG_LAUNCH not in S(r.get("production_brief")), str(r["slot_id"])))   # round 88 #1: a big release first
    # round 79 (2026-10-19): automaton seeds carry a "موسمي من <date>" brief too, so every one of them jumped the queue.
    # On 2026-10-19 three of the six picks were automaton Gaming ideas while Anime, short of ready stock, got one of the
    # three it needed (7-day mix: Anime 33% vs 45%, Gaming 37% vs 30%). Now at most AUTOMATON_FIRST of them - the newest -
    # go first; the rest stay in the Gaming pool and compete by pillar need like any other idea.
    auto = sorted([r for r in mine if "[بذرة من الأوتوماتون" in S(r.get("production_brief"))],
                  key=lambda r: (opens(r), str(r["slot_id"])), reverse=True)
    if len(auto) > AUTOMATON_FIRST:
        log("automaton seeds in the first-pick lane: %d of %d (rest by pillar need): %s"
            % (AUTOMATON_FIRST, len(auto), [r["slot_id"] for r in auto[AUTOMATON_FIRST:]]))
    mine = [r for r in mine if r not in auto] + auto[:AUTOMATON_FIRST]
    # round 84 #1: the Gaming stock cap (4, config/pillars.json) holds for timely Gaming news too - it used to skip
    # the cap through this first lane, so news was written faster than one Gaming render a day takes it out
    _today_r = (datetime.now(timezone.utc) + timedelta(hours=3)).date()   # Riyadh day, like the dispatcher
    g_stock = sum(1 for r in stock if S(r.get("pillar")) == "Gaming")
    if g_stock >= PILLAR_CAP.get("Gaming", 99):
        held = [r for r in mine if S(r.get("pillar")) == "Gaming" and opens(r) and BIG_LAUNCH not in S(r.get("production_brief"))
                and not (DEADLINE_FIRST and lanes.deadline_near(r, _today_r))]   # round 88 #1 · weekly 2026-11-28 #1: a deadline idea is not held
        if held:
            log("gaming stock %d >= cap %d - timely Gaming news waits: %s" % (g_stock, PILLAR_CAP["Gaming"], [r["slot_id"] for r in held]))
        mine = [r for r in mine if r not in held]
    # weekly report 2026-11-28 #1 (approved by the owner): an idea in its last lanes.DEADLINE_DAYS before «آخر موعد نشر» is
    # written first, earliest deadline first, and the Gaming stock cap above does not hold it - the dispatcher and the
    # publisher already put it first (round 97 #2), but the writer could leave it as an Idea until its day had passed.
    # DEADLINE_FIRST=0 rolls back.
    if DEADLINE_FIRST:
        due = sorted([r for r in ideas if lanes.deadline_near(r, _today_r)], key=lambda r: (lanes.deadline_date(r), str(r["slot_id"])))
        if due:
            log("deadline ideas written first: %s" % [(r["slot_id"], lanes.deadline_date(r)) for r in due])
        mine = due + [r for r in mine if r not in due]
    picks = mine[:MAX]
    picked = {str(r["slot_id"]) for r in picks}
    for r in picks:
        p = S(r.get("pillar"))
        if p in counts: counts[p] += 1

    pools = {"Gaming": [], "Anime": [], "Gardening": [], "other": []}
    for r in ideas:
        if str(r["slot_id"]) in picked: continue
        pools.get(S(r.get("pillar")), pools["other"]).append(r)
    for k in pools: pools[k].sort(key=lambda r: str(r["slot_id"]))
    # round 84 #2/#3 (agents/lanes.py): a kitchen-scrap idea leads Gardening while that kind is under half of its recent
    # scripts, and a One Piece idea leads Anime while One Piece is under a quarter of them
    _now = datetime.now(timezone.utc)
    pools["Gardening"] = lanes.garden_turns(pools["Gardening"], lanes.recent(rows, "Gardening", _now))   # round 92 #4: local season and kitchen scraps take turns
    pools["Gardening"] = lanes.veg_first(pools["Gardening"])   # round 100 #1: two harvest vegetables, then one of the rest
    _plant_days = lanes.garden_plant_days(os.environ)   # daily dev 2026-11-30: a plant used in the last 30 days waits (GARDEN_PLANT_DAYS=0 rolls back)
    if _plant_days:
        _recent_gp = lanes.recent(rows, "Gardening", _now, _plant_days)
        pools["Gardening"] = lanes.garden_unrepeated(pools["Gardening"], _recent_gp)
        _used = set().union(*[lanes.plants_of(x) for x in _recent_gp]) if _recent_gp else set()
        _again = [(str(r["slot_id"]), sorted(lanes.plants_of(r) & _used)) for r in pools["Gardening"] if lanes.plants_of(r) & _used]
        if _again:
            log("gardening plants used in the last %d days go last: %s" % (_plant_days, _again))
    # round 92 #1: famous games and the rest take turns in Gaming, three famous to one, famous first while under 75% of recent
    _recent_g = lanes.recent(rows, "Gaming", _now)
    _famous_g_first = not _recent_g or sum(1 for r in _recent_g if lanes.is_famous_game(r)) / float(len(_recent_g)) < lanes.FAMOUS_GAME_SHARE
    pools["Gaming"] = lanes.weave(pools["Gaming"], lanes.is_famous_game, lanes.FAMOUS_GAME_PER, _famous_g_first)
    # round 85 #2: famous works and trending-season seeds take turns in Anime, famous first while they are under half of
    # the recent Anime scripts; the One Piece lane then puts a One Piece idea in front
    _recent_a = lanes.recent(rows, "Anime", _now)
    _famous_first = not _recent_a or sum(1 for r in _recent_a if lanes.is_famous_anime(r)) / float(len(_recent_a)) < lanes.FAMOUS_SHARE
    pools["Anime"] = lanes.proven_first(pools["Anime"])   # round 99 #2: inside the famous works, two proven in YouTube search then one other
    pools["Anime"] = lanes.weave(pools["Anime"], lanes.is_famous_anime, lanes.FAMOUS_PER, _famous_first)   # round 89 #4: three famous to one trending
    pools["Anime"] = lanes.lane_first(pools["Anime"], _recent_a, lanes.is_onepiece, lanes.ONEPIECE_SHARE)
    pools["Anime"] = lanes.search_first(pools["Anime"])   # round 91 #2: one YouTube-search idea first every night
    # weekly summary #8 (2026-11-02, approved by the owner): since 2026-10-15 niche/seasonal Anime averaged ~28 YouTube views
    # (16 of 17 under 50) against ~332 for famous works - until the 2026-11-16 read only famous works and the night's
    # YouTube-search idea are written (falls back to the whole pool if none is left).
    # weekly report 2026-11-27 #3 (approved by the owner): the filter came back - 18-24 Nov niche Anime got 5-114 YouTube views
    # (A Certain Dark Item 10, Exiled Heavy Knight 114, Desire 5) while famous works led (Madara 1465, Solo Leveling 947).
    if _now < datetime(2026, 11, 17, tzinfo=timezone.utc) or _now < lanes.FAMOUS_ONLY_UNTIL:
        _fa = [r for r in pools["Anime"] if lanes.is_famous_anime(r) or lanes.is_search(r)]
        if _fa: pools["Anime"] = _fa
    # round 26 #5: a pillar whose own stock is at its cap gets no new scripts tonight, so a stock full of Gaming no
    # longer stops the writer from writing the short pillar (STOCK_CAP is now only the hard ceiling for all pillars)
    guide = learn_guide()   # round 32 #4: the learner's latest findings, read once per run
    avoid = avoid_guide() + glossary.guide()   # round 51 #3: the reviewer's heavy-MSA phrases, read once per run · round 62 #1: name spellings
    stock_by = dict((p, sum(1 for r in stock if S(r.get('pillar')) == p)) for p in PILLAR_CAP)
    full = [p for p in PILLAR_CAP if stock_by[p] >= PILLAR_CAP[p]]
    for p in full: pools[p] = []
    if full: log('pillar stock caps reached: %s (stock %s, caps %s)' % (full, stock_by, PILLAR_CAP))
    # round 66 #1: a pillar whose ready stock (approved + rendered, not yet published) holds less than two days of its share
    # of ~4 publishes a day takes the night's first picks. On 2026-10-16 Anime had 0 approved and 3 ready (under two days)
    # while the 7-day render count above still called it full, and two nights in a row wrote no Anime script.
    ready_by = dict((p, sum(1 for r in rows if S(r.get("pillar")) == p and S(r.get("status")) in ("Approved", "Produced", "Scheduled")
                            and not S(r.get("published_url")))) for p in targets)
    # weekly summary #5 (2026-11-02, approved by the owner): Gardening also takes first picks while its share of the ready
    # stock is under its split target (ready stock was ~24% Gardening against 35%).
    short = sorted([p for p in targets if pools.get(p) and (ready_by[p] < 2 * PUBLISH_PER_DAY * targets[p]
                    or (p == "Gardening" and ready_by[p] < targets[p] * sum(ready_by.values())))],
                   key=lambda p: ready_by[p] / max(targets[p], 0.01))
    if short:
        log('ready stock under two days (round 66 #1): %s - ready %s' % (short, ready_by))
    for p in short:
        # sized for three days: tonight's script is ready only about a day and a half later
        # round 104 #5 (2026-11-04, approved by the owner): Gardening is sized for four days, its own share of STOCK_TARGET
        # (16 x 0.35 = 5.6): on 2026-11-04 it had 3 of 19 ready (16% against 35%) and the three-day size (4.2) let the
        # night write only 2 Gardening scripts while Anime held 12 of the 19
        days = 4 if p == "Gardening" else 3
        want = min(3, int(days * PUBLISH_PER_DAY * targets[p] - ready_by[p] + 0.999))
        while want > 0 and pools[p] and len(picks) < MAX:
            picks.append(pools[p].pop(0)); counts[p] += 1; want -= 1
    # round 94 #1 (2026-10-25, approved by the owner): 59 scripts were written in the week to 2026-10-25 against 28 rendered,
    # under a 36-script ceiling (nine days of publishing), and scripts waited long enough for Steam prices and news to go
    # stale. The night now fills the stock up to STOCK_TARGET (four days); at or above it only the urgent picks above
    # (Obsidian / timely / big release, short pillars) are written, plus the night's one YouTube-search idea.
    fill_to = MAX
    if not only:
        fill_to = min(MAX, max(len(picks), STOCK_TARGET - len(stock)))
        if len(picks) < MAX and pools["Anime"] and lanes.is_search(pools["Anime"][0]):
            picks.append(pools["Anime"].pop(0)); counts["Anime"] += 1; fill_to = max(fill_to, len(picks))
        log("stock %d, target %d (round 94 #1) - tonight up to %d script(s)" % (len(stock), STOCK_TARGET, fill_to))
    while len(picks) < fill_to:
        total = counts["Gaming"] + counts["Anime"] + counts["Gardening"] + 1
        order = sorted([p for p in targets if pools[p]],
                       key=lambda p: targets[p] * total - counts[p], reverse=True)
        if not order:
            if pools["other"]: picks.append(pools["other"].pop(0)); continue
            break
        p = order[0]; picks.append(pools[p].pop(0)); counts[p] += 1

    if only:
        forced = [r for r in rows if str(r["slot_id"]) == only]
        picks = forced[:1]
        log("ONLY_SLOT=%s (status=%s)" % (only, forced[0].get("status") if forced else "NOT FOUND"))
    if not picks:
        log("no eligible ideas (available=%d held_old=%d)" % (len(ideas), len(too_old))); heartbeat('WRITER-IDLE', [], [], [], [], 'no eligible ideas (available=%d held_old=%d)' % (len(ideas), len(too_old))); return
    log("picks: %s (obsidian-first=%d, held_old=%d)" %
        ([r["slot_id"] for r in picks], len(mine), len(too_old)))

    DONE = ("Scripted", "Approved", "Produced", "Scheduled", "Published")
    recent = sorted([r for r in rows if r.get("status") in DONE
                     and S(r.get("hook")) and not S(r.get("hook")).startswith("[")],
                    key=lambda r: str(r["slot_id"]), reverse=True)[:80]
    recent_txt = "\n".join("%s: %s" % (r["slot_id"], S(r["hook"]).split("\n")[0][:120]) for r in recent)

    # بوابة التكرار — فشلها لا يوقف الخط
    dups = {}
    try:
        cands = "\n".join("%s: %s" % (r["slot_id"], S(r.get("hook")).split("\n")[0][:200]) for r in picks)
        txt, _ = llm(DEDUPE_PROMPT.format(recent=recent_txt, cands=cands), temperature=0.1, max_tokens=800, claude=claude_model("light"))   # round 46 #5
        m = re.search(r"\{[\s\S]*\}", txt)
        ids = {str(r["slot_id"]) for r in picks}
        for d in json.loads(m.group(0)).get("dups", []):
            s, same = S(d.get("slot")), S(d.get("same_as"))
            if s in ids and same and same != s and s not in dups: dups[s] = d
    except Exception as e:
        log("dedupe gate soft-failed (%s) — treating as no duplicates" % e)

    # round 26 #4: on 2026-10-03 two of four picks were duplicates and the night wrote only two scripts. Each duplicate
    # is replaced once, from the same pillar if it has ideas left, else from the pillar furthest below target.
    if dups and not only:
        extra = []
        for sid in list(dups):
            p = next((S(r.get('pillar')) for r in picks if str(r['slot_id']) == sid), '')
            if not pools.get(p):
                total = counts['Gaming'] + counts['Anime'] + counts['Gardening'] + 1
                p = next(iter(sorted([q for q in targets if pools[q]], key=lambda q: targets[q] * total - counts[q], reverse=True)), '')
            if p and pools.get(p):
                extra.append(pools[p].pop(0)); counts[p] = counts.get(p, 0) + 1
        if extra:
            more = {}
            try:
                cands = chr(10).join('%s: %s' % (r['slot_id'], (S(r.get('hook')).splitlines() or [''])[0][:200]) for r in extra)
                txt, _ = llm(DEDUPE_PROMPT.format(recent=recent_txt, cands=cands), temperature=0.1, max_tokens=800, claude=claude_model("light"))
                ids = {str(r['slot_id']) for r in extra}
                for d in json.loads(txt[txt.find('{'):txt.rfind('}') + 1]).get('dups', []):
                    s, same = S(d.get('slot')), S(d.get('same_as'))
                    if s in ids and same and same != s: more[s] = d
            except Exception as e:
                log('dedupe refill check soft-failed (%s) - replacements treated as new' % e)
            dups.update(more)
            log('dedupe refill: %d replacement(s) %s, %d of them duplicate too' % (len(extra), [r['slot_id'] for r in extra], len(more)))
            picks = picks + extra

    # round 45 #2: script-text A/B (config/experiments.json claude_text): Claude Sonnet 5.5 vs Gemini, balanced inside each
    # pillar by the arms already written (column text_ab). text_ab records what REALLY wrote the script - a Claude failure
    # falls back to Gemini and counts as Gemini. The narrator follows text_ab; the approver stays on Gemini for both arms.
    ab_model = claude_model("writer")
    ab_n = {}
    for x in rows:
        if S(x.get("text_ab")) in ("claude", "gemini"):
            k = (S(x.get("pillar")), S(x.get("text_ab")))
            ab_n[k] = ab_n.get(k, 0) + 1
    if ab_model:
        log("text A/B on (%s): %s" % (ab_model, dict(("%s/%s" % k, v) for k, v in sorted(ab_n.items()))))
    written, rejected, degraded, marked = [], [], [], []
    for r in picks:
        sid = str(r["slot_id"])
        if sid in dups:
            d = dups[sid]
            hook = "[مكررة — تشبه %s%s] %s" % (S(d.get("same_as")),
                   ("، " + S(d.get("why"))[:140]) if S(d.get("why")) else "", S(r.get("hook")))
            update_slot(sid, {"hook": hook, "updated_by": "gh:writer:dedupe",
                              "version": int(r.get("version") or 0) + 1})
            marked.append(sid); continue
        r = clean_flagged_hook(r)   # round 74 #3
        prompt = PROMPT.format(hook=S(r.get("hook")), pillar=S(r.get("pillar")),
                               platform=S(r.get("platform")), brief=brief_block(r),
                               persona=PERSONAS.get(S(r.get("pillar")),
                                   "التزم بنبرة القناة العامة: مباشر، محدد، بلا مقدمات.") + extra_for(S(r.get("pillar")), guide) + avoid)
        cache, prompt = cache_parts(prompt)   # round 106 #1: prompt is now the idea only, the rest goes as cache
        tw = timewords.found(re.sub(r"\n\nملاحظة من (المعتمِد|المراجع):.*$", "", S(r.get("hook")), flags=re.S) + " " + brief_block(r))   # round 64 #1: the idea itself carries such words
        if tw:
            prompt += timewords.WRITER_NOTE % "»، «".join(sorted(set(tw))[:4])
        pl = S(r.get("pillar"))
        arm = None
        if ab_model:   # round 45 #2: the arm with fewer scripts in this pillar; a tie goes by the slot id
            c_n, g_n = ab_n.get((pl, "claude"), 0), ab_n.get((pl, "gemini"), 0)
            # round 73 #2 (2026-10-18): the A/B ended - in the 7 days before, the second reviewer passed 9 of 11 Claude scripts
            # against 3 of 14 Gemini ones. Every script goes to Claude; a Claude failure still falls back to Gemini in llm()
            # and text_ab records it as gemini.
            arm = "claude"
            log("%s: text A/B - %s arm (%s: claude %d / gemini %d)" % (sid, arm, pl, c_n, g_n))
        try:
            raw, provider = llm(prompt, temperature=1.0, max_tokens=2048, claude=ab_model if arm == "claude" else None,
                                cache=cache)   # round 106 #1
        except Exception as e:
            log("%s: provider chain failed (%s) — slot stays Idea" % (sid, e))
            degraded.append(sid); continue
        raw, provider = retry_short(raw, provider, prompt, cache, sid)   # 2026-11-29: free Flash-Lite writes ~40 words
        parts = raw.split("|||")
        script, caption = clean(parts[0] if parts else ""), clean(parts[1] if len(parts) > 1 else "")
        title = clean(parts[2] if len(parts) > 2 else "")
        hashtags = clean(parts[3] if len(parts) > 3 else "")
        cta = clean(parts[4] if len(parts) > 4 else "")
        if not title or len(title) < 10:
            title = re.sub(r"\s+", " ", S(r.get("hook")).split(chr(10) * 2)[0])[:80]   # round 53 #3: never the send-back note
        v = int(r.get("version") or 0) + 1
        if "REJECT" in raw:
            update_slot(sid, {"status": "Quarantined", "updated_by": "gh:writer:reject", "version": v})
            add_history([{"slot_id": sid, "status": "Quarantined", "changed_by": "gh:writer:reject", "note": "v%d" % v}])
            rejected.append(sid)
        elif "|||" in raw and len(script) > SHORT_MIN:
            ab = {}
            if arm:   # round 45 #2: the arm that really wrote it
                ab = {"text_ab": "claude" if str(provider).startswith("claude") else "gemini"}
                ab_n[(pl, ab["text_ab"])] = ab_n.get((pl, ab["text_ab"]), 0) + 1
            update_slot(sid, {"script": script, "caption": caption, "title_seo": title,
                              "hashtags": hashtags, "cta": cta, "format": "short",
                              "status": "Scripted", "updated_by": "gh:writer", "narration": "", "version": v, **ab})
            add_history([{"slot_id": sid, "status": "Scripted", "changed_by": "gh:writer", "note": "v%d %s" % (v, provider)}])
            written.append(sid)
        else:
            log("%s degraded: len=%d sep=%s head=%r — slot stays Idea, retry tomorrow"
                % (sid, len(script), "|||" in raw, raw[:160]))
            degraded.append(sid)

    log("writer done: written=%s rejected=%s duplicates=%s degraded=%s"
        % (written, rejected, marked, degraded))
    failed = not written and not rejected and not marked and bool(degraded)
    pillar_of = dict((str(r["slot_id"]), S(r.get("pillar"))) for r in rows)   # round 31 #4: per-pillar line for 21:30
    by_pillar = {}
    for sid in written:
        p = pillar_of.get(str(sid), "")
        by_pillar[p] = by_pillar.get(p, 0) + 1
    heartbeat('WRITER-FAIL' if failed else 'WRITER-OK', written, rejected, marked, degraded,
              'writer on GitHub daily 00:15 (writer -> narrator -> approver in agent-writer.yml)', by_pillar)
    if failed:
        raise SystemExit(1)  # كل الدفعة تدهورت = إنذار أحمر

if __name__ == "__main__":
    main()
