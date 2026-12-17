# -*- coding: utf-8 -*-
"""Round 50 #3: a second, independent read of every approved script before it is rendered - Claude Opus 5.5.

The Gemini approver stays the judge. This reviewer only catches clear errors the approver let through:
  leaked   - a line meant for the writer, or production backstage, spoken to the viewer
             (2026-10-12: «هذا خبر مو تقييم، لأن ما أحد لعبها للحين» went through the approver)
  false    - a claim that is plainly wrong or contradicts the idea's facts
  invented - a specific checkable fact (number, date, price, episode, feature...) that is not in the idea's facts
Heavy MSA / awkward wording is only reported (payload + digest line), never sent back.
A clear error sends the slot back to the writer once with a note (like the approver's invented guard); a second
send-back quarantines it. Each approved narration is reviewed once (slot_history gh:reviewer:* after the last
gh:narrator entry). Claude off / out of credit / no usable answer = nothing changes (the approver's verdict stands).
Runs as the last step of agent-writer.yml (after the approver). DRY_RUN=1 prints the verdicts and writes nothing.
"""
import json, os, re, urllib.parse
from datetime import datetime, timezone, timedelta
from common import get_slots, update_slot, add_history, sb, S, log, DRY_RUN
from claude_llm import claude_model, call
import free_llm   # 2026-11-26: free text mode
from state import put_state

MODEL = claude_model("reviewer")
REVIEW_MAX = int(os.environ.get("REVIEW_MAX") or 30)
BATCH = 5
RIYADH = timezone(timedelta(hours=3))
KINDS = ("leaked", "false", "invented")

PROMPT = """أنت مراجع ثاني لسكربتات قناة شورتس عربية خليجية (ألعاب، أنمي، زراعة منزلية). كل سلوت تحت اعتمده محكّم آخر، وشغلك تصطاد بس الأخطاء الواضحة اللي فاتته قبل ما يتحول لفيديو:

١. leaked — جملة في المنطوق أو الخطّاف أو الكابشن أو العنوان موجهة للكاتب أو تكشف كواليس الإنتاج بدل ما تكلّم المشاهد، مثل «هذا خبر مو تقييم» أو «حسب المعلومات المتوفرة» أو «كنموذج لغوي» أو نص تعليمات، أو كلام عن مصدر الفكرة أو تصحيحه ما يفهمه المشاهد مثل «صفحة Steam كانت تعرض تاريخ غلط».
٢. false — كلام غلط واضح أو يناقض «الحقائق المرفقة»، مثل القول إن لعبة نازلة ما أحد لعبها، أو تاريخ يخالف الحقائق.
٣. invented — حقيقة محددة قابلة للتحقق (رقم، نسبة، سعر، تاريخ، رقم حلقة، ميزة، تحديث، مكان) عن لعبة أو أنمي أو منتج حقيقي، مو موجودة في الحقائق المرفقة ومو معروفة على نطاق واسع. في الزراعة: النصيحة العامة المعروفة مقبولة، أما رقم محدد مشكوك فيه ومو في الحقائق فهو invented.

مو خطأ: الرأي، الأسلوب، اللهجة، دعوة التعليق، النصيحة العامة، والحقائق المشهورة عن عمل قديم معروف (أسماء الشخصيات الرئيسية مثلاً)، وجملة صادقة في الكابشن بس إن القناة ما جرّبت اللعبة للحين (مثل «ما جرّبناها للحين، فهذا خبر إصدار مو مراجعة») — هذي شفافية مقصودة؛ أما نفس الكلام في المنطوق فهو leaked. عند الشك: ok.
في style اكتب ملاحظة أسلوب قصيرة لو المنطوق فيه فصحى ثقيلة أو تركيب ركيك (مثال: «المزاج المنكوب»)، وإلا اتركه فارغ — هذي ملاحظة للتقرير بس.
«الخطّاف على الشاشة» ينكتب على الفيديو أول 4 ثواني، فاحكم عليه بنفس القواعد الثلاث. في where اكتب hook لو الغلط في الخطّاف بس، وtext لو الغلط في المنطوق أو الكابشن أو العنوان (حتى لو الخطّاف فيه نفس الغلط). ولو الخطّاف فيه الغلط، اكتب في hook_fix خطّاف بديل من ٨ إلى ١٤ كلمة باللهجة الخليجية البيضاء: نفس الموضوع، بلا الغلط، بلا أي معلومة مو موجودة في الحقائق المرفقة أو المنطوق، وما يبدأ بفعل أمر. غير كذا اترك hook_fix فارغ.

أخرج JSON خام فقط، بلا أي نص قبله أو بعده وبلا ماركداون:
[{"slot":"المعرّف","verdict":"ok|fix","kind":"leaked|false|invented أو فارغ","quote":"النص الغلط حرفياً بأقل من 15 كلمة أو فارغ","why":"السبب بأقل من 15 كلمة أو فارغ","style":"ملاحظة أسلوب أو فارغ","where":"hook|text أو فارغ","hook_fix":"خطّاف بديل أو فارغ"}]
أدرج كل سلوت مرة وحدة، ولا تخترع معرّف.

السلوتات:
%s"""


NOTE_RE = re.compile(r"\s*\n\s*\n\s*(ملاحظة|تنبيه)[^\n]*?:.*$", re.S)   # same cut as dispatcher.screen_hook


def screen_hook(s):
    """Round 73 #1: the hook as the viewer reads it on screen for the first 4.6 s (send-back notes cut). Pure."""
    return NOTE_RE.sub("", S(s)).strip()


def block(r):
    return "\n".join([
        "=== %s (%s)" % (S(r.get("slot_id")), S(r.get("pillar"))),
        "الحقائق المرفقة: %s" % (S(r.get("production_brief"))[:1200] or "لا يوجد — فكرة عامة"),
        "العنوان: %s" % S(r.get("title_seo"))[:200],
        "الخطّاف على الشاشة: %s" % screen_hook(r.get("hook"))[:240],   # round 73 #1: it was never reviewed
        "المنطوق: %s" % S(r.get("narration"))[:1500],
        "الكابشن: %s" % S(r.get("caption"))[:800],
    ])


def parse(txt, ids):
    """The model's JSON array -> {slot: verdict dict}, only for the ids that were sent. Pure."""
    t = re.sub(r"^\s*```(?:json)?|```\s*$", "", S(txt).strip(), flags=re.M)
    a, b = t.find("["), t.rfind("]")
    if a < 0 or b <= a:
        return {}
    try:
        arr = json.loads(t[a:b + 1])
    except ValueError:
        return {}
    out = {}
    for d in arr if isinstance(arr, list) else []:
        if not isinstance(d, dict):
            continue
        sid = S(d.get("slot"))
        if sid not in ids:
            continue
        v = S(d.get("verdict")).lower()
        k = S(d.get("kind")).lower()
        out[sid] = {"verdict": "fix" if (v == "fix" and k in KINDS) else "ok", "kind": k if k in KINDS else "",
                    "quote": S(d.get("quote"))[:160], "why": S(d.get("why"))[:160], "style": S(d.get("style"))[:160],
                    "where": "hook" if S(d.get("where")).strip().lower() == "hook" else "text",   # round 73 #1
                    "hook_fix": S(d.get("hook_fix")).strip()[:240]}
    return out


def to_review(rows, hist):
    """Approved slots whose current narration has no gh:reviewer:* entry after the last gh:narrator entry. Pure."""
    last_narr, last_rev = {}, {}
    for h in hist:
        sid, by, at = S(h.get("slot_id")), S(h.get("changed_by")), S(h.get("changed_at"))
        if by.startswith("gh:narrator"):
            last_narr[sid] = max(last_narr.get(sid, ""), at)
        elif by.startswith("gh:reviewer"):
            last_rev[sid] = max(last_rev.get(sid, ""), at)
    out = []
    for r in sorted(rows, key=lambda x: S(x.get("slot_id"))):
        sid = S(r.get("slot_id"))
        if S(r.get("status")) != "Approved" or len(S(r.get("narration"))) < 40:
            continue
        if last_rev.get(sid) and last_rev[sid] >= last_narr.get(sid, ""):
            continue
        out.append(r)
    return out


def arm_tag(r):
    """Round 51 #2: which writer wrote the reviewed script (text A/B arm; empty = before the experiment, Gemini)."""
    a = S(r.get("text_ab"))
    return " [arm=%s]" % (a if a in ("claude", "gemini") else "")


PHRASE = re.compile(r"«([^»]{2,40})»")


def refresh_avoid(now):
    """Round 51 #3: once a week, the heavy-MSA phrases the reviewer noted in the last 14 days (short ones, most frequent
    first) become ops_state writer-avoid, which the writer adds to its instructions for both arms."""
    try:
        from state import read_state
        cur = read_state()[0].get("writer-avoid") or {}
        last = S(cur.get("checked_at"))[:16]
        if last and datetime.now(RIYADH).replace(tzinfo=None) - datetime.strptime(last, "%Y-%m-%d %H:%M") < timedelta(days=7):
            return
        since = (datetime.now(timezone.utc) - timedelta(days=14)).strftime("%Y-%m-%dT%H:%M:%S")
        hist = sb("GET", "slot_history?select=note&changed_by=eq.gh:reviewer:ok&changed_at=gt." + since + "&limit=5000") or []
        cnt = {}
        for h in hist:
            note = S(h.get("note"))
            if "أسلوب:" not in note:
                continue
            for ph in PHRASE.findall(note.split("أسلوب:", 1)[1]):
                ph = ph.strip()
                if 1 <= len(ph.split()) <= 4:
                    cnt[ph] = cnt.get(ph, 0) + 1
        top = [p for p, _ in sorted(cnt.items(), key=lambda kv: (-kv[1], kv[0]))][:10]
        put_state("writer-avoid", "AVOID-OK", {"phrases": top, "from_notes": len(hist), "at": now,
                  "rule": "أقصر التراكيب الفصحى (4 كلمات فأقل) اللي رصدها المراجع آخر 14 يوم — تنضاف لتعليمات الكاتب للكاتبين",
                  "runner": "github-actions reviewer.py (round 51 #3)"}, needs_action="no", writer="gh:reviewer")
        log("writer avoid list refreshed: %s" % "، ".join(top))
    except Exception as e:  # noqa: BLE001 - the review itself already happened
        log("writer avoid list skipped: %s" % e)


def usable_hook_fix(d):
    """Round 73 #1: the reviewer's replacement on-screen hook, or "" when missing or against the hook rules. Pure."""
    raw = S(d.get("hook_fix")).strip()
    h = re.sub(r"\s+", " ", raw).strip().strip("«»\"'*").strip()
    if "\n" in raw or not (15 < len(h) <= 160) or "ملاحظة" in h or "بذرة" in h:
        return ""
    try:
        # round 53 #1: no command verb on screen; 2026-11-26: any clause, the same check the approver gives a hook
        from approver import command_anywhere
        if command_anywhere(h):
            return ""
    except Exception:  # noqa: BLE001 - without the check the reviewer's fix still beats the flagged hook
        pass
    return h


def fix_hook_in_place(r, d, lines):
    """Round 73 #1: only the on-screen hook was wrong - the reviewed voice-over is fine, so the hook is replaced and the
    slot stays Approved (no rewrite, no quarantine). 2026-10-17: 2026-10-03-1243-TT-212799 kept the flagged claim
    on screen because the writer rewrites the script but never the hook."""
    sid = S(r.get("slot_id"))
    h = usable_hook_fix(d)
    what = ("%s: «%s» — %s" % (d["kind"], d["quote"], d["why"]))[:150]
    update_slot(sid, {"hook": h, "updated_by": "gh:reviewer:hookfix", "version": int(r.get("version") or 0) + 1})
    add_history([{"slot_id": sid, "status": "Approved", "changed_by": "gh:reviewer:hookfix",
                  "note": ("الخطّاف انصلح بمكانه (%s) ← %s" % (what, h))[:220] + arm_tag(r)}])
    lines.append("%s خطّافه انصلح بمكانه: %s" % (sid, h))


def send_back(r, d, lines):
    sid = S(r.get("slot_id"))
    what = ("%s: «%s» — %s" % (d["kind"], d["quote"], d["why"]))[:200]
    prior = sb("GET", "slot_history?select=id&changed_by=eq.gh:reviewer:send-back&slot_id=eq." + urllib.parse.quote(sid, safe="")) or []
    v = int(r.get("version") or 0) + 1
    if prior:
        update_slot(sid, {"status": "Quarantined", "updated_by": "gh:reviewer:again", "version": v})
        add_history([{"slot_id": sid, "status": "Quarantined", "changed_by": "gh:reviewer:again", "note": ("خطأ للمرة الثانية: " + what)[:220] + arm_tag(r)}])
        lines.append("%s انحجز (خطأ للمرة الثانية): %s" % (sid, what))
        return "quarantined"
    hook = usable_hook_fix(d) or re.sub(r"\n\nملاحظة من (المعتمِد|المراجع):.*$", "", S(r.get("hook")), flags=re.S)   # round 73 #1: a flagged hook goes back already fixed
    hook = "%s\n\nملاحظة من المراجع: السكربت السابق فيه خطأ («%s» — %s). اكتبه من جديد بدونه، وكلّم المشاهد بس." % (
        hook[:240], d["quote"][:100], d["why"][:100])
    update_slot(sid, {"status": "Idea", "hook": hook, "script": "", "caption": "", "hashtags": "", "title_seo": "",
                      "narration": "", "updated_by": "gh:reviewer:send-back", "version": v})
    add_history([{"slot_id": sid, "status": "Idea", "changed_by": "gh:reviewer:send-back", "note": what[:220] + arm_tag(r)}])
    lines.append("%s رجع للكاتب: %s" % (sid, what))
    return "sent_back"


def main():
    now = datetime.now(RIYADH).strftime("%Y-%m-%d %H:%M")
    # 2026-11-26: in free text mode the reviewer runs only with FREE_REVIEWER=1 - Groq sent back 9 of 13 in the dry run
    # where Opus sent back 8 of 65, so by default factcheck (which fixes, never rejects) is the free check
    if not MODEL and not (free_llm.on() and os.environ.get("FREE_REVIEWER", "").strip() == "1"):
        log("reviewer: Claude is off or the role is not configured - nothing reviewed")
        if not DRY_RUN:
            put_state("t2-reviewer", "REVIEWER-OFF-OK", {"note": "Claude مطفي أو ما له دور reviewer — ما انراجع شي، وحكم المعتمِد يمشي"},
                      needs_action="no", writer="gh:reviewer")
        return
    rows = get_slots()
    since = (datetime.now(timezone.utc) - timedelta(days=60)).strftime("%Y-%m-%dT%H:%M:%S")
    hist = sb("GET", "slot_history?select=slot_id,changed_by,changed_at&changed_at=gt." + since
              + "&or=(changed_by.like.gh:reviewer*,changed_by.like.gh:narrator*)&order=changed_at.asc&limit=20000") or []
    todo = to_review(rows, hist)[:REVIEW_MAX]
    log("reviewer (%s): %d approved narrations to review" % (MODEL or "free", len(todo)))
    ok, sent, quar, styles, unread, lines, hookfixed = [], [], [], [], [], [], []
    for i in range(0, len(todo), BATCH):
        batch = todo[i:i + BATCH]
        ids = {S(r.get("slot_id")) for r in batch}
        if MODEL:
            txt, _, err = call(PROMPT % "\n\n".join(block(r) for r in batch), MODEL, max_tokens=4096, timeout=240)
        else:   # 2026-11-26 (approved by the owner): free text mode - GitHub Models, then the free chain
            txt, _, err = free_llm.judge(PROMPT % "\n\n".join(block(r) for r in batch), max_tokens=4096, timeout=240)
        got = parse(txt, ids) if txt else {}
        if not got:
            log("  batch %s: no usable answer (%s) - left for the next run" % (sorted(ids), err or "unparsable"))
            unread.extend(sorted(ids)); continue
        for r in batch:
            sid = S(r.get("slot_id")); d = got.get(sid)
            if not d:
                unread.append(sid); continue
            if d["style"]:
                styles.append("%s: %s" % (sid, d["style"]))
            if d["verdict"] == "fix":
                log("  %s: FIX %s «%s» - %s" % (sid, d["kind"], d["quote"], d["why"]))
                if d["where"] == "hook" and usable_hook_fix(d):   # round 73 #1: only the on-screen hook was wrong
                    log("    -> hook fixed in place: %s" % usable_hook_fix(d))
                    if not DRY_RUN:
                        fix_hook_in_place(r, d, lines)
                    hookfixed.append(sid); continue
                res = send_back(r, d, lines) if not DRY_RUN else "dry"
                (quar if res == "quarantined" else sent).append(sid)
            else:
                log("  %s: ok%s" % (sid, (" (style: %s)" % d["style"]) if d["style"] else ""))
                ok.append(sid)
                add_history([{"slot_id": sid, "status": "Approved", "changed_by": "gh:reviewer:ok",
                              "note": ("مراجعة ثانية سليمة" + ((" — أسلوب: " + d["style"]) if d["style"] else ""))[:220] + arm_tag(r)}])
    digest = "المراجع الثاني (Opus): راجع %d سكربت · رجّع %d للكاتب · حجز %d%s" % (
        len(ok) + len(sent) + len(quar), len(sent), len(quar), (" · ملاحظات أسلوب %d" % len(styles)) if styles else "")
    if hookfixed:   # round 73 #1
        digest += " · صلّح %d خطّاف بمكانه" % len(hookfixed)
    log(digest)
    for l in lines:
        log("  " + l)
    if DRY_RUN:
        log("DRY RUN - nothing written"); return
    put_state("t2-reviewer", "REVIEWER-OK", {
        "at": now, "model": MODEL or "free", "reviewed": len(ok) + len(sent) + len(quar), "ok": len(ok), "sent_back": sent,
        "quarantined": quar, "hook_fixed": hookfixed, "unread": unread, "style_notes": styles[:20], "lines": lines[:20], "digest_line": digest,
        "rule": "يرجّع بس الأخطاء الواضحة: جملة موجهة للكاتب، كلام غلط، حقيقة محددة مو في معلومات الفكرة — مرة للكاتب، والثانية حجز",
        "runner": "github-actions reviewer.py (round 50 #3)"}, needs_action="no", writer="gh:reviewer")
    refresh_avoid(now)   # round 51 #3


if __name__ == "__main__":
    main()
