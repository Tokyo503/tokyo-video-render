# -*- coding: utf-8 -*-
"""كاتب التعليق الصوتي (Scripted → narration) — نسخة GitHub Actions على Supabase.
منقول من n8n 6zdsNfFeySrJhHGj (المرحلة 2). يعمل بعد الكاتب في نفس الوظيفة.

Supabase ليس فيه عمود narration_for، لذلك القاعدة هنا: الكاتب يمسح narration عند كل سكربت جديد،
فالتعليق الفارغ = يحتاج كتابة. والمزامنة تحسب narration_for = بصمة السكربت عند السحب إلى n8n.
فشلان متتاليان على نفس نسخة السكربت (مسجّلان في slot_history) → يرجع السلوت للكاتب.
"""
import re, os, json, hashlib
from common import get_slots, update_slot, add_history, llm, S, sig, log, sb, DRY_RUN
from claude_llm import claude_model   # round 45 #2
NARR_MODEL = claude_model("narrator")   # Claude-arm scripts (text_ab=claude) get a Claude voice-over; Gemini as fallback
from state import put_state
import glossary   # round 62 #1: name spellings
from approver import DIRECTIVE, stale_month, month_name, first_sentence_ok, command_opening  # round 40 #1 first sentence | round 32 #2 month check | الدور 22 #3: نفس كاشف توجيه المشاهدة الذي يستعمله المعتمِد

CAP = 8

PROMPT = """أنت كاتب تعليق صوتي احترافي. حوّل السيناريو التالي إلى نص تعليق صوتي عربي واحد يُنطق بصوت عالٍ.
الشروط الإلزامية:
- من 40 إلى 50 كلمة بالضبط ولا تتجاوزها أبداً
- نص سردي بجمل قصيرة، كل جملة تنتهي بنقطة، بدون أي تنسيق آخر
- ممنوع تماماً: النجوم والشرطات والعناوين وأرقام التوقيت وعلامات الاقتباس والأقواس والرموز التعبيرية
- ممنوع ذكر المشاهد أو الوصف الإخراجي أو كلمة البصريات
- ممنوع توجيه المستمع لرؤية أي شيء: لا «شوفوا» ولا «لاحظوا» ولا «ركزوا» ولا «المشهد اللي قدامكم»؛ احكِ اللحظة سرداً مثل «اللحظة اللي ...»
- التزم بموضوع الخطّاف والسيناريو حرفياً؛ لا تكتب نصاً إعلانياً ولا تخترع موضوعاً
- الفيديو ينزل بعد كتابته بأيام: لا تربط أي إصدار أو حدث بـ«بكرة» أو «اليوم» أو «أمس» أو «هالأسبوع»؛ اذكر التاريخ كما ورد في السيناريو أو لا تحدد وقتاً
- إذا كان الخطّاف والسيناريو فارغين أو عن موضوعين مختلفين تماماً، أخرج الكلمة SKIP وحدها
- ابدأ مباشرة بالجملة الافتتاحية الجاذبة واختم بدعوة قصيرة للتفاعل
- الجملة الأولى عشر كلمات أو أقل وتنتهي بنقطة أو علامة استفهام: ادعاء محدد أو رقم أو نتيجة باللهجة الخليجية، مو أمر عام مثل «ودّع» أو «اكتشف» أو «اصنع»، وممنوع تبدأ بأي فعل أمر (جرّب، اقتل، حوّل، خلّ…) لأن الافتتاحية بفعل أمر مسكت تقريباً نص اللي تمسكه غيرها
{anime_rule}
- أخرج النص فقط بدون أي مقدمة أو شرح

الخطّاف: {hook}

السيناريو:
{script}"""

ANIME_RULE = "- قاعدة الأنمي الإلزامية: الجملة الأولى هي الادعاء الصادم نفسه في سبع كلمات أو أقل، بلا تمهيد ولا سؤال عام ولا ذكر للقناة ولا «هل تعرف»"
AD = re.compile("تواصل معنا|خدماتنا|علامتك التجارية|قصة نجاحك")
# leaked model scratch work (seen 2026-09-25): English self-talk or numbers glued to words
META = re.compile(r"(Count:|\bwords\b|Let me|Actually,|Final check|Final string|\d+[\u0621-\u064A])")

# الدور 22 #3: تنبيه المحاولة الثانية حين يوجّه المنطوق المستمع لرؤية مشهد
GARDEN_RULE = '- قاعدة الزراعة الإلزامية (الأضعف في أول 3 ثواني على تيك توك، مراجعة 2026-10-03): الجملة الأولى هي النتيجة أو الخطأ الشائع نفسه في سبع كلمات أو أقل وفيها رقم أو مدة أو سعر، بلا تمهيد ولا «هل تعرف» ولا وصف هادئ. وتكون عن نبتة وحدة باسمها ونتيجتها برقم (مثل «عشرة أغصان ثوم من فص واحد»)، مو عدد أشياء أو قائمة (مو «ثلاث أصص تكفي» ولا «ثلاث تجهيزات»)'   # round 90 #4: 0.30 vs 0.12-0.18 at 3 s on TikTok (~7 videos) - review 2026-11-07
RETRY_NOTE = chr(10) * 2 + "تنبيه: نسختك السابقة وجّهت المستمع لرؤية مشهد أو لقطة. أعد كتابة النص كاملاً سرداً بلا «شوفوا» ولا «لاحظوا» ولا «المشهد اللي قدامكم»، بنفس الشروط أعلاه."
# round 52 #2: one more try when the narration opens with a command verb
COMMAND_NOTE = chr(10) * 2 + "تنبيه: نسختك السابقة بدأت بفعل أمر. أعد كتابة النص كاملاً بنفس الشروط أعلاه، وابدأ بحقيقة أو رقم أو نتيجة، مو بفعل أمر."
# round 40 #1: one more try when the first sentence runs on (the gate below counts it as a failure otherwise)
FIRST_NOTE = chr(10) * 2 + "تنبيه: نسختك السابقة بدأت بجملة طويلة بلا وقفة. أعد كتابة النص كاملاً بنفس الشروط أعلاه، وخل الجملة الأولى عشر كلمات أو أقل وتنتهي بنقطة."

LONG_RULE = '- من 40 إلى 50 كلمة بالضبط ولا تتجاوزها أبداً'
SHORT_RULE = '- من 25 إلى 30 كلمة بالضبط ولا تتجاوزها أبداً (نسخة قصيرة لتيك توك، حوالي 15 ثانية)'
# round 42 #4: Anime and Gardening renders averaged 24.9 / 25.5 s (Charon, Kore and the Edge fallbacks read slower than
# Fenrir) against the 22-24 s range that holds best on TikTok, so their normal arm is written shorter. Gaming keeps 40-50.
TIGHT_RULE = '- من 36 إلى 44 كلمة بالضبط ولا تتجاوزها أبداً'
TIGHT_PILLARS = ('Anime', 'Gardening')
# round 74 #2: Gardening (Kore, ~2.0 words/s) is held to its own 44-word ceiling - 46-50-word narrations rendered at 23-25 s,
# the 42-44-word ones at 20.5-22.3 s, and Gardening holds worst at 3 s on TikTok (19%).
# weekly 2026-11-29 #2 (approved by the owner, «كلها»): the round 88 length A/B (2026-10-24..11-06) was never read. Gardening's
# ~19 s arm beat its ~22 s arm on every measure - TikTok hold3 0.330 vs 0.288, median TikTok views 278 vs 196, YouTube
# average view 73% vs 60%, YouTube median views 671 vs 672 (11 vs 8 videos) - and Gardening holds worst at 3 s on TikTok
# (0.30 against Anime 0.44, 2026-10-28..11-27). Gardening voice-overs are now written at 32-38 words (~17-19 s).
# Anime's long arm won there (0.448 vs 0.407, 321 vs 185 TikTok views), so Anime and Gaming are unchanged.
# Repository variable GARDEN_SHORT=0 rolls back to the 36-44-word rule.
GARDEN_SHORT_RULE = '- من 32 إلى 38 كلمة بالضبط ولا تتجاوزها أبداً'
GARDEN_SHORT_RANGE = (28, 40)


def garden_short(pillar, env=None):
    env = os.environ if env is None else env
    return pillar == 'Gardening' and str(env.get('GARDEN_SHORT') or '1').strip() != '0'


QUESTION_RULE = '- (تجربة الافتتاحية) الجملة الأولى سؤال قصير، ثمان كلمات أو أقل، ينتهي بـ«؟» ويخلي المشاهد يبي يعرف الجواب، وبعده مباشرة الجواب أو القصة؛ مو «هل تعرف» ولا «تخيل»'


def month_rule():
    # round 32 #2: seasonal advice is voiced for the month it airs in, never for the month it was written in
    return chr(10) + "- الشهر الحالي %s: لا تربط النصيحة بشهر فات؛ إن ذكر الخطّاف أو السيناريو شهراً فات فقل «هالأيام» أو «هالموسم» بدله" % month_name()


def length_arm(slot_id):
    # 2026-10-03 TikTok length test: TikTok stops every video near 150 views because viewers watch ~3.5 s of ~25 s.
    # With config/experiments.json length_experiment = ON, half the new narrations (by a hash of the slot id that is
    # independent of the motion split) are written at 25-30 words (~15 s); the rest stay at 40-50. The render records
    # duration_sec, so the two arms can be compared on TikTok views / avg watch / hold3. Any error = normal length.
    try:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'config', 'experiments.json')
        with open(path, encoding='utf-8') as f:
            on = str(json.load(f).get('length_experiment', '')).upper() == 'ON'
    except Exception:  # noqa: BLE001
        return ''
    if not on:
        return ''
    return 'short' if int(hashlib.md5((str(slot_id) + ':length').encode('utf-8')).hexdigest(), 16) % 2 == 0 else ''


# round 88 #2: length A/B inside each pillar. In the three weeks to 2026-10-23 renders of 18-21 s held 0.34 of TikTok
# viewers past 3 s and 4.4 s of average watch, against 0.24 / 3.2 s at 21-24 s - but round 80's per-arm read of the old
# length test came out the other way, so it is tested, not switched: half the narrations at ~19 s, half at ~22 s
# (config/experiments.json length_ab, by a hash of the slot id). Each arm is logged in slot_history (gh:narrator:lenab).
AB_WORDS = {"short19": {"Gardening": (32, 36), "": (34, 40)}, "long22": {"Gardening": (42, 44), "": (46, 50)}}


def length_ab_arm(slot_id, pillar, today=None, cfg=None):
    """(prompt rule, lo, hi, arm name) or None. Pure when today and cfg are given."""
    try:
        if cfg is None:
            path = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'config', 'experiments.json')
            with open(path, encoding='utf-8') as f:
                cfg = json.load(f).get('length_ab') or {}
        if str(cfg.get('switch', '')).upper() != 'ON':
            return None
        import datetime as _dt
        d = today or (_dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(hours=3)).date().isoformat()
        if not (str(cfg.get('from') or '') <= d <= str(cfg.get('to') or '')):
            return None
    except Exception:  # noqa: BLE001 - no test
        return None
    name = 'short19' if int(hashlib.md5((str(slot_id) + ':len88').encode('utf-8')).hexdigest(), 16) % 2 == 0 else 'long22'
    lo, hi = AB_WORDS[name].get(pillar) or AB_WORDS[name][""]
    rule = '- من %d إلى %d كلمة بالضبط ولا تتجاوزها أبداً (تجربة الطول: حوالي %d ثانية)' % (lo, hi, 19 if name == 'short19' else 22)
    return rule, lo, hi, name


def hook_arm(slot_id, pillar):
    # round 37 #3: the question-opening test. On the 2026-10-06 TikTok read the three videos that opened with a question
    # held 41% past 3 s against ~24% for the rest - too few to act on, so half the new Gaming/Anime narrations (by a hash
    # independent of the length and motion splits) open with a short question. Gardening keeps its result-first rule.
    # The Monday digest reads the arms from the spoken narration. Any error = no test.
    if pillar not in ('Gaming', 'Anime'):
        return ''
    try:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'config', 'experiments.json')
        with open(path, encoding='utf-8') as f:
            on = str(json.load(f).get('hook_experiment', '')).upper() == 'ON'
    except Exception:  # noqa: BLE001
        return ''
    if not on:
        return ''
    return 'q' if int(hashlib.md5((str(slot_id) + ':hook').encode('utf-8')).hexdigest(), 16) % 2 == 0 else ''


# round 55 #1: half the narrations end with a two-option question about the video (switch ending_experiment). In the 14
# days to 2026-10-12 the 55 published videos drew one comment in total; the Monday digest compares comments and likes.
ENDING_RULE = "واختم بسؤال واحد من خيارين عن موضوع الفيديو نفسه يخلي المشاهد يكتب رأيه بالتعليقات، وهو آخر جملة وينتهي بـ«؟» (مثل: «إيتاتشي بطل ولا مجرم؟»)"


def ending_arm(slot_id):
    import json as _json, os as _os
    try:
        with open(_os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "config", "experiments.json"), encoding="utf-8") as f:
            if str(_json.load(f).get("ending_experiment", "")).upper() != "ON":
                return ""
    except Exception:  # noqa: BLE001 - unreadable = no test
        return ""
    return "q" if int(hashlib.md5((str(slot_id) + ":ending").encode("utf-8")).hexdigest(), 16) % 2 == 0 else ""


def clean(t):
    """نفس تنظيف المخرَج في main: حذف علامات الاقتباس والشرطة المائلة وتوحيد المسافات."""
    return " ".join(S(t).replace(chr(34), " ").replace(chr(92), " ").split())

def prior_failures(ids):
    """عدد مرات الفشل السابقة لكل سلوت على نفس بصمة السكربت (من slot_history)."""
    if not ids:
        return {}
    rows = sb("GET", "slot_history?select=slot_id,note&changed_by=eq.gh:narrator:fail&slot_id=in.(%s)"
              % ",".join(ids)) or []
    out = {}
    for r in rows:
        out.setdefault(r.get("slot_id"), []).append(S(r.get("note")))
    return out

def heartbeat(verdict, saved, skipped, retry, back, note):
    """t2-narrator — the reader's daily heartbeat for this agent. 2026-09-27: the GitHub port never wrote it, so the key
    went stale two days after the n8n narrator stopped and the guard brief reported the narrator as dead."""
    put_state("t2-narrator", verdict, {"written": len(saved), "slots": saved, "skip": skipped, "retry": retry,
              "back_to_writer": back, "note": note, "runner": "github-actions narrator.py"},
              needs_action="yes" if verdict == "NARRATOR-FAIL" else "no", writer="gh:narrator")

def main():
    rows = get_slots()
    if not rows:
        log("store empty/unreachable — abort"); raise SystemExit(1)
    need = [r for r in rows if r.get("status") == "Scripted"
            and len(S(r.get("script"))) >= 150
            and S(r.get("format")).lower() != "long-form"
            and len(S(r.get("narration"))) <= 60]
    need.sort(key=lambda r: str(r["slot_id"]))
    need = need[:CAP]
    if not need:
        log("narrator idle: no Scripted slot waiting for narration")
        heartbeat("NARRATOR-IDLE", [], [], [], [], "لا سلوت Scripted ينتظر تعليقاً صوتياً"); return
    log("narrate: %s" % [r["slot_id"] for r in need])
    fails = prior_failures([str(r["slot_id"]) for r in need])

    saved, skipped, retry, back = [], [], [], []
    for r in need:
        sid, script, pillar = str(r["slot_id"]), S(r.get("script")), S(r.get("pillar"))
        mark = "sig:" + sig(script)
        prompt = PROMPT.format(anime_rule=ANIME_RULE if pillar == "Anime" else (GARDEN_RULE + month_rule() if pillar == "Gardening" else ""),
                               hook=S(r.get("hook")), script=script)
        arm = length_arm(sid)
        long_rule = TIGHT_RULE if pillar in TIGHT_PILLARS else LONG_RULE   # round 42 #4
        if garden_short(pillar):
            long_rule = GARDEN_SHORT_RULE   # weekly 2026-11-29 #2
        ab = None if arm == 'short' else length_ab_arm(sid, pillar)   # round 88 #2
        if ab:
            long_rule = ab[0]
            log('%s: length A/B - %s arm (%d-%d words)' % (sid, ab[3], ab[1], ab[2]))
            add_history([{"slot_id": sid, "status": "Scripted", "changed_by": "gh:narrator:lenab", "note": ab[3]}])
        if arm == 'short':
            prompt = prompt.replace(LONG_RULE, SHORT_RULE)
            log('%s: length test - short arm (25-30 words)' % sid)
        elif long_rule != LONG_RULE:
            prompt = prompt.replace(LONG_RULE, long_rule)
        if hook_arm(sid, pillar) == 'q':   # round 37 #3
            rule = SHORT_RULE if arm == 'short' else long_rule
            prompt = prompt.replace(rule, rule + chr(10) + QUESTION_RULE)
            log('%s: hook test - question opening' % sid)
        if ending_arm(sid) == 'q':   # round 55 #1
            prompt = prompt.replace("واختم بدعوة قصيرة للتفاعل", ENDING_RULE)
            log('%s: ending test - closing question' % sid)
        # round 62 #1: the name spellings · round 106 #1 (2026-11-04, approved by the owner): they move up to the end of the
        # rules, and the rules go to Claude as a cached block with the hook and script after them (same words)
        g = glossary.guide()
        i = prompt.find("\n\nالخطّاف: ")
        cache, prompt = ([prompt[:i] + g], prompt[i:]) if i > 0 else (None, prompt + g)
        cm = NARR_MODEL if S(r.get("text_ab")) == "claude" else None   # round 45 #2
        if cm:
            log("%s: text A/B - Claude arm (%s)" % (sid, cm))
        try:
            txt, provider = llm(prompt, temperature=1.0, max_tokens=1024, thinking="low", claude=cm, cache=cache)
        except Exception as e:
            txt, provider = "", "none"
            log("%s: provider chain failed (%s)" % (sid, e))
        n = re.sub(r"\s+", " ", re.sub(r'["\\\r\n\t]+', " ", txt)).strip()
        hit = DIRECTIVE.search(n)
        if hit and "SKIP" not in n:
            # الدور 22 #3: توجيه مشاهدة — محاولة ثانية واحدة بتنبيه صريح قبل الحكم
            log("%s: viewing directive (%s) — retry once" % (sid, hit.group(0)))
            try:
                txt, provider = llm(prompt + RETRY_NOTE, temperature=1.0, max_tokens=1024, thinking="low", claude=cm, cache=cache)
            except Exception as e:
                txt = ""
                log("%s: retry failed (%s)" % (sid, e))
            n = clean(txt) or n
            # الدور 23 #5: كل توجيه مُسك يُسجّل (fixed = المحاولة الثانية نظيفة، kept = بقي التوجيه فيُرفض) — يعدّه الموجز الأسبوعي
            add_history([{"slot_id": sid, "status": "Scripted", "changed_by": "gh:narrator:directive",
                          "note": ("kept: " if DIRECTIVE.search(n) else "fixed: ") + hit.group(0)}])
        if n and "SKIP" not in n and not first_sentence_ok(n):
            log("%s: first sentence too long - retry once (round 40 #1)" % sid)
            try:
                txt, provider = llm(prompt + FIRST_NOTE, temperature=1.0, max_tokens=1024, thinking="low", claude=cm, cache=cache)
                n = clean(txt) or n
            except Exception as e:
                log("%s: first-sentence retry failed (%s)" % (sid, e))
        if n and "SKIP" not in n and command_opening(n):   # round 52 #2
            log("%s: command-verb opening (%s) - retry once (round 52 #2)" % (sid, command_opening(n)))
            try:
                txt, provider = llm(prompt + COMMAND_NOTE, temperature=1.0, max_tokens=1024, thinking="low", claude=cm, cache=cache)
                n = clean(txt) or n
            except Exception as e:
                log("%s: command-opening retry failed (%s)" % (sid, e))
        skip = "SKIP" in n
        wc = len(n.split())
        ok = (not skip) and (not AD.search(n)) and len(n) > 60 and (20 <= wc <= 38 if arm == 'short' else (ab[1] - 4 <= wc <= ab[2] + 2) if ab else (GARDEN_SHORT_RANGE[0] <= wc <= GARDEN_SHORT_RANGE[1]) if garden_short(pillar) else 30 <= wc <= (44 if pillar == 'Gardening' else 46 if pillar in TIGHT_PILLARS else 52)) and not META.search(n) and not DIRECTIVE.search(n) and not stale_month({"pillar": pillar, "narration": n}) and first_sentence_ok(n) and not command_opening(n)   # round 52 #2 no command-verb opening | round 40 #1 short first sentence | round 36 #5: normal arm capped at 52 words (~22-23 s of voice; the TikTok hold falls past ~27 s)
        v = int(r.get("version") or 0) + 1
        if ok:
            update_slot(sid, {"narration": n, "updated_by": "gh:narrator", "version": v})
            add_history([{"slot_id": sid, "status": "Scripted", "changed_by": "gh:narrator", "note": mark}])
            saved.append(sid)
            log("  %s ok (%d words, %s): %s" % (sid, len(n.split(" ")), provider, n[:120]))
            continue
        # فشل: فشلان متتاليان على نفس نسخة السكربت → العلة في السكربت لا في النموذج، فيرجع للكاتب
        if mark in fails.get(sid, []):
            update_slot(sid, {"status": "Idea", "script": "", "narration": "",
                              "updated_by": "gh:narrator:back-to-writer", "version": v})
            add_history([{"slot_id": sid, "status": "Idea", "changed_by": "gh:narrator:back-to-writer", "note": mark}])
            back.append(sid)
        else:
            add_history([{"slot_id": sid, "status": "Scripted", "changed_by": "gh:narrator:fail", "note": mark}])
            (skipped if skip else retry).append(sid)
        log("  %s failed (skip=%s len=%d): %r" % (sid, skip, len(n), n[:120]))

    log("narrator done: saved=%s skip=%s retry=%s back_to_writer=%s (dry_run=%s)"
        % (saved, skipped, retry, back, DRY_RUN))
    failed = not saved and bool(retry or skipped)
    heartbeat("NARRATOR-FAIL" if failed else "NARRATOR-OK", saved, skipped, retry, back,
              "التعليق الصوتي يُكتب قبل المعتمِد فيُعتمد المنطوق نفسه. فشلان متتاليان على سلوت → يرجع للكاتب ليعيد صياغة السكربت")
    if failed:
        raise SystemExit(1)

if __name__ == "__main__":
    main()
