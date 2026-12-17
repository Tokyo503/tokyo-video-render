# -*- coding: utf-8 -*-
"""Round 64 #1: words tied to the day a text was written.

A video goes out days after its script, so «هالأسبوع», «بكرة», «الليلة» or «يدخل الجمعة» are false by the time it is
seen. On 2026-10-16 an approved Gardening script said «الوسم يدخل الجمعة… جهّز هذي الثلاث قبل الجمعة» and a ready Gaming
video scheduled for the 18th said «صدرت ٩ أكتوبر، يعني طازجة هالأسبوع» - both from words already in their ideas, past
the writer's rule. Used by the writer (a warning when the idea carries such words), the approver (script → back to the
writer once, voice-over only → back to the narrator) and freshness (a ready video whose voice-over says one goes back
to the writer). Pure, stdlib only.
"""
import re

_AR = "\u0621-\u064A\u0671-\u06D3"   # Arabic letters only (the Arabic comma «،» is not a letter)
_DAY = r"(?:ال)?(?:جمعة|جمعه|سبت|أحد|احد|اثنين|إثنين|ثلاثاء|ثلاثا|أربعاء|اربعاء|خميس)"
_WORDS = (r"هال(?:أ|ا)سبوع|(?:ال)?(?:أ|ا)سبوع (?:الجاي|القادم|الماضي|اللي فات)|بكرة|بكره|الليلة|هالليلة|هالويكند"
          r"|الويكند (?:الجاي|هذا)|نهاية (?:هال(?:أ|ا)سبوع|ال(?:أ|ا)سبوع)|أمس|امس"
          r"|(?:يدخل|تدخل|يبدأ|يبدا|تبدأ|تبدا|ينزل|تنزل|قبل|بعد|هذا|هذي|هال)\s+" + _DAY
          + r"|" + _DAY + r"\s+(?:الجاي|القادم|الجاية|القادمة)")
# a whole word, optionally after the joined «و»/«ف»; nothing Arabic straight before or after (so «مبكرة», «الخامس» never match)
RELATIVE = re.compile(r"(?<![" + _AR + r"])[وف]?(" + _WORDS + r")(?![" + _AR + r"])")

NOTE = ("\n\nملاحظة من المعتمِد: السكربت السابق فيه كلمة مربوطة بيوم الكتابة («%s») والفيديو ينزل بعدها بأيام — اكتبه بلا "
        "«هالأسبوع» و«بكرة» و«الليلة» وأسماء الأيام؛ اذكر التاريخ نفسه لشي صار، أو لا تحدد وقتاً.")
WRITER_NOTE = ("\n\nانتبه: معلومات هالفكرة فيها كلمات مربوطة بيوم كتابتها («%s»). الفيديو ينزل بعدها بأيام، فلا تنقل هالكلمات "
               "ولا أي اسم يوم للسكربت: اذكر التاريخ نفسه لشي صار، أو لا تحدد وقتاً.")


def found(text):
    """The day-bound words in text, in order (without a joined «و»/«ف»)."""
    return [m.group(1) for m in RELATIVE.finditer(text or "")]
