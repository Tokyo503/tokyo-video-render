# -*- coding: utf-8 -*-
"""Round 80 #1 (2026-10-19): fact check between the narrator and the approver.

In the 14 days to 2026-10-19, 21 of the 30 scripts the approver and the second reviewer sent back were for a specific
claim that is not in the idea's facts (invented) and 9 for one that contradicts them (false) - Gaming 15 of them - so a
night's six scripts gave ~3 approved against four renders a day. This step reads each fresh narration (with its hook,
title and caption) against the same facts the reviewer uses (production_brief) and the same definitions, and rewrites
only what is unsupported: the claim is dropped or made general, nothing new is added, the rest stays word for word.
A rewrite that breaks the narrator's own rules (length, first sentence, no command opening, no viewer directions, no
past month) is not applied - the slot then goes on unchanged and the approver / reviewer judge it as before.
Claude unavailable = nothing changes. DRY_RUN=1 = log only. Heartbeat: ops_state t2-factcheck.
"""
import json, re, urllib.parse
from common import get_slots, update_slot, add_history, sb, S, log, DRY_RUN
from claude_llm import claude_model, call
import free_llm   # 2026-11-26: free text mode
from state import put_state
from approver import DIRECTIVE, stale_month, first_sentence_ok, command_opening

MODEL = claude_model("narrator")   # Sonnet 5.5 - the reviewer it prepares for is Opus
CAP = 12
META = re.compile(r"(Count:|\bwords\b|Let me|Actually,|Final check|Final string|\d+[\u0621-\u064A])")   # narrator.py

PROMPT = """أنت مدقق حقائق لقناة فيديوهات قصيرة عربية. بعدك مراجع صارم يرجّع أي سكربت فيه خطأ من نوعين:
- false: كلام غلط واضح أو يناقض «الحقائق المرفقة»، مثل تاريخ يخالف الحقائق.
- invented: حقيقة محددة قابلة للتحقق (رقم، نسبة، سعر، تاريخ، رقم حلقة، ميزة، آلية لعب، تحديث، مكان، وصف لمكان) عن لعبة أو أنمي أو منتج أو حدث حقيقي، مو موجودة في الحقائق المرفقة ومو معروفة على نطاق واسع. في الزراعة: النصيحة العامة المعروفة مقبولة، أما رقم أو مدة محددة مو في الحقائق فهي invented.
مو خطأ: الرأي، الأسلوب، اللهجة، دعوة التعليق، النصيحة العامة، والحقائق المشهورة عن عمل قديم معروف.
وصلّح بعد نوعين ما يصيدهم المراجع (الدور 89):
- dropped: «المنطوق» مختصر من «السكربت»، وانحذف منه شي قلب المعنى أو خلّاه غلط، مثل عنصر من قائمة (جهاز، منصة، شخصية) فصار الكلام يوحي إنه مو موجود، أو تغيّر الزمن فصار شي صار كأنه بيصير («نزلت» صارت «تنزل»). رجّع المحذوف بأقل كلمات من السكربت نفسه، واحذف كلمة زايدة ثانية لو تقدر عشان يبقى الطول تقريباً نفسه. الاختصار العادي اللي ما يغيّر المعنى مو خطأ.
- leaked: في الكابشن أو العنوان أو الخطّاف كلام عن مصادر الفكرة أو تصحيحاتها أو كواليس الإنتاج ما يفهمه المشاهد، مثل «صفحة Steam كانت تعرض تاريخ غلط» أو «حسب المدونة الرسمية». احذفه وخل الباقي.

مهمتك: لقط هذي الأخطاء قبل المراجع وصلّحها بأقل تعديل ممكن:
- احذف الادعاء غير المدعوم أو حوّله لصياغة عامة صحيحة تسندها الحقائق المرفقة. لا تضيف أي معلومة جديدة أبداً، إلا المحذوف من السكربت في حالة dropped.
- خل باقي النص حرفياً كما هو: نفس اللهجة الخليجية، نفس الجملة الأولى إن كانت سليمة، ونفس الطول تقريباً (فرق ثلاث كلمات بالكثير في المنطوق).
- لا تبدأ أي حقل بفعل أمر، ولا توجّه المستمع لرؤية شي.
- إذا ما فيه ولا خطأ، verdict = ok وخل الحقول فاضية.

أخرج JSON واحد فقط بدون أي شرح:
{{"verdict":"ok|fixed","claims":[{{"quote":"النص الغلط حرفياً بأقل من 15 كلمة","kind":"invented|false|dropped|leaked","field":"narration|hook|title|caption"}}],"narration":"المنطوق كامل بعد التصحيح أو فارغ","hook":"الخطّاف بعد التصحيح أو فارغ","title":"العنوان بعد التصحيح أو فارغ","caption":"الكابشن بعد التصحيح أو فارغ"}}

الحقائق المرفقة: {facts}
السكربت اللي انكتب منه المنطوق: {script}
العنوان: {title}
الخطّاف على الشاشة: {hook}
المنطوق: {narration}
الكابشن: {caption}"""
# round 106 #1 (2026-11-04, approved by the owner): the fixed instructions go to Claude as a cached block and the slot's
# own fields after them - HEAD + TAIL.format(...) is the same text PROMPT.format(...) gave
_HEAD, _TAIL = PROMPT.split("\n\nالحقائق المرفقة: ", 1)
HEAD = _HEAD.format() + "\n\n"
TAIL = "الحقائق المرفقة: " + _TAIL


def parse(txt):
    if not txt:
        return None
    a, b = txt.find("{"), txt.rfind("}")
    if a < 0 or b <= a:
        return None
    try:
        d = json.loads(txt[a:b + 1])
    except ValueError:
        return None
    if not isinstance(d, dict) or S(d.get("verdict")).lower() not in ("ok", "fixed"):
        return None
    return d


def narration_ok(new, old, pillar):
    """The narrator's own gates, plus: within 4 words of the original and never under 20."""
    wc, wo = len(new.split()), len(old.split())
    return (len(new) > 60 and wc >= 20 and abs(wc - wo) <= 4 and not META.search(new) and not DIRECTIVE.search(new)
            and not stale_month({"pillar": pillar, "narration": new}) and first_sentence_ok(new)
            and not command_opening(new))


def hook_ok(new):
    return 15 < len(new) <= 160 and "ملاحظة" not in new and "بذرة" not in new and not new.startswith("[") \
        and not command_opening(new) and not DIRECTIVE.search(new)


def side_ok(new, old):
    return bool(new) and (not old or 0.5 * len(old) <= len(new) <= 1.5 * len(old) + 20)


def plan(r, d):
    """Which fields of slot r the checker's reply d may change -> (changes, rejected field names). Pure."""
    changes, rejected = {}, []
    if S(d.get("verdict")).lower() != "fixed":
        return changes, rejected
    pillar = S(r.get("pillar"))
    n = re.sub(r"\s+", " ", S(d.get("narration"))).strip()
    if n and n != S(r.get("narration")).strip():
        (changes.__setitem__("narration", n) if narration_ok(n, S(r.get("narration")), pillar) else rejected.append("narration"))
    h = S(d.get("hook")).strip()
    if h and h != S(r.get("hook")).strip():
        (changes.__setitem__("hook", h) if hook_ok(h) else rejected.append("hook"))
    for key, field in (("title", "title_seo"), ("caption", "caption")):
        v = S(d.get(key)).strip()
        if v and v != S(r.get(field)).strip():
            (changes.__setitem__(field, v) if side_ok(v, S(r.get(field))) else rejected.append(key))
    return changes, rejected


def fresh(rows):
    """Scripted slots with a narration written after their last fact check."""
    cands = [r for r in rows if r.get("status") == "Scripted" and len(S(r.get("narration"))) > 60]
    if not cands:
        return []
    ids = ",".join(urllib.parse.quote('"%s"' % r["slot_id"], safe="") for r in cands)
    hist = sb("GET", "slot_history?select=slot_id,changed_by,changed_at&slot_id=in.(%s)"
                     "&or=(changed_by.eq.gh:narrator,changed_by.like.gh:factcheck*)&order=changed_at.asc" % ids) or []
    last_n, last_f = {}, {}
    for h in hist:
        (last_f if S(h.get("changed_by")).startswith("gh:factcheck") else last_n)[S(h.get("slot_id"))] = S(h.get("changed_at"))
    out = [r for r in cands if S(r["slot_id"]) not in last_f or last_n.get(S(r["slot_id"]), "") > last_f[S(r["slot_id"])]]
    out.sort(key=lambda r: str(r["slot_id"]))
    return out[:CAP]


def main():
    if not MODEL and not free_llm.on():
        log("factcheck: Claude off or not configured - nothing checked")
        put_state("t2-factcheck", "FACTCHECK-OFF", {"note": "Claude غير متاح — ما تم فحص شي"}, needs_action="no", writer="gh:factcheck")
        return
    rows = get_slots() or []
    todo = fresh(rows)
    log("factcheck: %d fresh narration(s): %s" % (len(todo), [r["slot_id"] for r in todo]))
    checked, fixed, clean, kept, failed, notes = 0, [], [], [], [], []
    for r in todo:
        sid = S(r["slot_id"])
        tail = TAIL.format(facts=S(r.get("production_brief"))[:1200] or "لا يوجد — فكرة عامة",
                           title=S(r.get("title_seo"))[:200], hook=S(r.get("hook"))[:240],
                           narration=S(r.get("narration"))[:1500], caption=S(r.get("caption"))[:800], script=S(r.get("script"))[:1500])
        if MODEL:
            txt, _, err = call(tail, MODEL, max_tokens=2048, timeout=180, cache=[HEAD])
        else:   # 2026-11-26 (approved by the owner): free text mode - GitHub Models, then the free chain; same words
            txt, _, err = free_llm.judge(HEAD + tail, max_tokens=2048, timeout=180)
        d = parse(txt)
        if not d:
            failed.append(sid); log("  %s: no usable answer (%s)" % (sid, err or "unparsed")); continue
        checked += 1
        claims = [c for c in (d.get("claims") or []) if isinstance(c, dict)]
        what = " · ".join("%s: «%s»" % (S(c.get("kind")), S(c.get("quote"))[:80]) for c in claims[:3])
        changes, rejected = plan(r, d)
        if not changes:
            (kept if claims else clean).append(sid)
            log("  %s: %s%s" % (sid, "ok" if not claims else "claims found but no usable rewrite - left for the approver",
                                (" [rejected: %s]" % ",".join(rejected)) if rejected else ""))
            if claims and not DRY_RUN:
                add_history([{"slot_id": sid, "status": "Scripted", "changed_by": "gh:factcheck:kept",
                              "note": ("لقيت ادعاء بلا سند بس التصحيح ما عدّى قواعد الراوي: " + what)[:480]}])
            elif not DRY_RUN:
                add_history([{"slot_id": sid, "status": "Scripted", "changed_by": "gh:factcheck", "note": "سليم"}])
            continue
        fixed.append(sid); notes.append({"slot": sid, "fields": sorted(changes), "claims": what})
        log("  %s: fixed %s - %s" % (sid, sorted(changes), what))
        if DRY_RUN:
            for k, v in changes.items():
                log("     %s -> %s" % (k, v[:200]))
            continue
        v = int(r.get("version") or 0) + 1
        update_slot(sid, dict(changes, updated_by="gh:factcheck", version=v))
        add_history([{"slot_id": sid, "status": "Scripted", "changed_by": "gh:factcheck:fixed",
                      "note": ("صحّحت %s: %s" % ("، ".join(sorted(changes)), what))[:480]}])
    verdict = "FACTCHECK-FAIL" if todo and not checked else "FACTCHECK-OK"
    put_state("t2-factcheck", verdict, {"checked": checked, "fixed": fixed, "clean": clean, "kept_for_approver": kept,
              "no_answer": failed, "fixes": notes, "dry_run": bool(DRY_RUN),
              "rule": "تدقيق الحقائق قبل المعتمِد: الادعاء اللي ما له سند في الحقائق ينشال أو ينصاغ عام، بدون إضافة شي جديد",
              "runner": "github-actions factcheck.py (round 80 #1)"},
              needs_action="no", writer="gh:factcheck")
    log("factcheck done: checked %d, fixed %d, clean %d, kept %d, no answer %d (dry_run=%s)"
        % (checked, len(fixed), len(clean), len(kept), len(failed), bool(DRY_RUN)))


if __name__ == "__main__":
    main()
