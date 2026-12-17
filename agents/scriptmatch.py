# -*- coding: utf-8 -*-
"""Tokyo 503 — stage 5: hook/script match audit on Actions.

Verbatim port of the n8n workflow «Ops — تدقيق تطابق الخطّاف والسكربت» (mAg6z0Vdd5rKTMbj):
every slot in the production pipeline (Scripted / Approved / Produced / Scheduled) is judged by Gemini
with the same prompt, then
  HOOK=MISMATCH            -> the script is about another subject: the slot goes back to Idea, emptied
                              (script, narration, titles, video, claim), so the writer rewrites it from its hook.
  TITLE=MISMATCH / garbage -> title, hashtags, on-screen text and thumbnail concept are cleared only.
Writes go to Supabase with version + 1 and updated_by gh:scriptmatch:<hook|title>; the n8n sync pulls them
(it allows gh:scriptmatch:hook to move an unpublished slot back, published ones are never touched).
The result key t2-scriptmatch goes to the ops-state bucket (from-gh/t2-scriptmatch.json).
DRY_RUN=1 (default for manual runs) judges and prints the plan without writing anything.
"""
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

SUPA = "https://ghornzlhvqnzbijagvwy.supabase.co"
KEY = os.environ.get("SUPABASE_SERVICE_KEY", "").strip()
GEMINI_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
FREE = os.environ.get("FREE_TEXT", "").strip() == "1"   # free judge chain (agents/free_llm.py), no paid key
MODEL = os.environ.get("SCRIPTMATCH_MODEL", "gemini-3-flash-preview").strip()
DRY = os.environ.get("DRY_RUN", "1").strip() != "0"
LIMIT = int(os.environ.get("MAX_SLOTS", "0") or 0)
PIPELINE = ("Scripted", "Approved", "Produced", "Scheduled")
# 2026-12-17: a title MISMATCH on a slot whose video is already made (Produced / Scheduled) is judged once more and
# cleared only if the second verdict agrees: the free judge called F4's sound Warzone title a mismatch and the
# publisher then refused the slot (no title). Garbage titles are still cleared at once. Off by default.
CONFIRM = os.environ.get("SCRIPTMATCH_CONFIRM", "").strip() == "1"
RENDERED = ("Produced", "Scheduled")
RIYADH = dt.timezone(dt.timedelta(hours=3))

PROMPT = """السكربت هو المرجع. أجب عن سؤالين:
HOOK: هل الخطّاف عن نفس موضوع السكربت (نفس اللعبة أو الأنمي أو موضوع الزراعة)؟ خطّاف عام لا يسمّي عملاً لكنه ينطبق على السكربت = MATCH.
TITLE: افحص العنوان والهاشتاقات بحثاً عن اسم عمل أو شخص فقط: اسم لعبة، أو أنمي/مانجا، أو شخصية خيالية، أو شخص حقيقي. إن وُجد اسم عمل أو شخصية لا يظهر في السكربت لا حرفياً ولا بصيغة أخرى لنفس الاسم (قراند = جتا = GTA، إلدن رينج = إلدن رينغ = Elden Ring، البوتس = البوثوس) فالجواب MISMATCH. اسم شخص حقيقي غير مذكور في السكربت = MISMATCH دائماً.
لا يُحسب أبداً ولا يُسبّب MISMATCH: اسم القناة (Tokyo، طوكيو، Tokyo_Channel)، أسماء المدن والدول والمناطق (الرياض، جدة، السعودية، الخليج، الحجاز)، الشركات والمنصات والأجهزة (سوني، PS5، اكس بوكس، Steam، نينتندو، PC، يوتيوب، تيك توك، Shorts)، الأوصاف العامة والأنواع (أنمي، قيمنق، جيمنج، زراعة، نباتات، تكتيك، استراتيجية، شونين)، والكلمات الدعائية (اكسبلور، توصيات، تحدي). إن كانا فارغين أجب MATCH.
أخرج سطراً واحداً بهذا الشكل حرفياً ولا شيء غيره:
HOOK=MATCH TITLE=MATCH
(استبدل MATCH بـ MISMATCH حيث يلزم)

الخطّاف: {hook}
العنوان: {title}
الهاشتاقات: {hashtags}

السكربت: {script}"""

GARBAGE_TITLE = re.compile(r"\bwait\b|selection:|^\s*\*|\n", re.IGNORECASE)


def s(v):
    return "" if v is None else str(v).strip()


def http(method, url, body=None, headers=None, timeout=60):
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        text = resp.read().decode("utf-8")
    return json.loads(text) if text.strip() else None


def supa(method, path, body=None, prefer="return=representation"):
    return http(method, SUPA + "/rest/v1/" + path, body, {
        "apikey": KEY, "Authorization": "Bearer " + KEY, "Content-Type": "application/json", "Prefer": prefer})


def outside_sync_window():
    # the n8n two-way sync runs at :50 (read, then upsert ~3 s later); never write inside that gap
    while 48 <= dt.datetime.now(dt.timezone.utc).minute <= 53:
        time.sleep(15)


def judge(slot):
    prompt = PROMPT.format(hook=slot["hook"], title=slot["title"], hashtags=slot["hashtags"], script=slot["script"])
    if FREE:
        # 2026-12-17: FREE_TEXT=1 -> the fleet's free judge chain (Groq gpt-oss-120b, then Cloudflare, then free Gemini),
        # the same one factcheck and the reviewer use; the paid GEMINI_API_KEY is never needed.
        import free_llm
        text, provider, err = free_llm.judge(prompt, max_tokens=1024)
        return s(text).strip().upper() if text else "ERROR " + err
    body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}], "generationConfig": {"temperature": 0}}
    url = "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent" % urllib.parse.quote(MODEL)
    last = ""
    for attempt in (1, 2, 3):
        try:
            data = http("POST", url, body, {"Content-Type": "application/json", "x-goog-api-key": GEMINI_KEY}, timeout=90)
            parts = (((data or {}).get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
            return " ".join(s(p.get("text")) for p in parts if not p.get("thought")).strip().upper()
        except urllib.error.HTTPError as e:
            last = "HTTP %s %s" % (e.code, e.read().decode("utf-8", "replace")[:160])
        except Exception as e:  # noqa: BLE001 — a failed judgment counts as unjudged, like the n8n node
            last = str(e)[:160]
        time.sleep(5)
    return "ERROR " + last


def decide(slots, verdicts):
    reset, title_only, unjudged, plan = [], [], [], []
    for sl, v in zip(slots, verdicts):
        if not sl["script"]:
            continue
        hm = re.search(r"HOOK\s*=\s*(MISMATCH|MATCH)", v)
        tm = re.search(r"TITLE\s*=\s*(MISMATCH|MATCH)", v)
        if not hm:
            unjudged.append(sl["slot"])
            continue
        if hm.group(1) == "MISMATCH":
            reset.append({"slot": sl["slot"], "status": sl["status"], "hook": sl["hook"][:60]})
            plan.append(("hook", sl))
            continue
        if (tm and tm.group(1) == "MISMATCH") or GARBAGE_TITLE.search(sl["title"]):
            title_only.append({"slot": sl["slot"], "title": sl["title"][:60]})
            plan.append(("title", sl))
    return reset, title_only, unjudged, plan


def confirm_titles(plan, title_only, judge_fn):
    """Second opinion for title-only clears on rendered slots; returns (plan, title_only, kept)."""
    kept, drop = [], set()
    for kind, sl in plan:
        if kind != "title" or sl["status"] not in RENDERED or GARBAGE_TITLE.search(sl["title"]):
            continue
        again = judge_fn(sl)
        tm = re.search(r"TITLE\s*=\s*(MISMATCH|MATCH)", again or "")
        if not (tm and tm.group(1) == "MISMATCH"):
            drop.add(sl["slot"])
            kept.append({"slot": sl["slot"], "second": (again or "")[:60]})
    plan = [(k, sl) for k, sl in plan if not (k == "title" and sl["slot"] in drop)]
    title_only = [x for x in title_only if x["slot"] not in drop]
    return plan, title_only, kept


def apply(kind, sl):
    """Version-guarded write; re-reads and retries if another writer moved the row."""
    for attempt in (1, 2, 3):
        outside_sync_window()
        rows = supa("GET", "slots?slot_id=eq.%s&select=status,version,published_url" % urllib.parse.quote(sl["slot"], safe=""))
        if not rows:
            return "missing"
        row = rows[0]
        if s(row.get("status")) not in PIPELINE:
            return "left-pipeline"
        if kind == "hook" and s(row.get("published_url")):
            return "skipped-published"
        v = int(row.get("version") or 0)
        if kind == "hook":
            body = {"status": "Idea", "script": None, "caption": None, "title_seo": None, "hashtags": None,
                    "thumbnail_concept": None, "onscreen_text": None, "narration": None, "video_url": None,
                    "render_id": None, "render_submitted_at": None, "lease_until": None}
        else:
            body = {"title_seo": None, "hashtags": None, "onscreen_text": None, "thumbnail_concept": None}
        body.update({"updated_by": "gh:scriptmatch:" + kind, "version": v + 1})
        done = supa("PATCH", "slots?slot_id=eq.%s&version=eq.%d" % (urllib.parse.quote(sl["slot"], safe=""), v), body)
        if done:
            try:
                supa("POST", "slot_history", [{"slot_id": sl["slot"], "status": "Idea" if kind == "hook" else s(row.get("status")),
                                               "changed_by": "gh:scriptmatch:" + kind,
                                               "note": json.dumps({"v": v + 1, "from": s(row.get("status"))}, ensure_ascii=False)}],
                     prefer="return=minimal")
            except Exception as e:  # noqa: BLE001 — history is best effort
                print("history not written for %s: %s" % (sl["slot"], str(e)[:120]))
            return "written"
        time.sleep(3)
    return "version-conflict"


def put_state(verdict, payload):
    # full-system check 2026-10-06: the shared writer (storage + the SQL mirror, both checked). This raw upload left the
    # mirror at 2026-10-04 although the 2026-10-05 run printed "written" - every other agent goes through state.put_state.
    import state
    state.put_state("t2-scriptmatch", verdict, payload, needs_action="no", writer="gh:scriptmatch")


def main():
    if not KEY or not (GEMINI_KEY or FREE):
        print("SUPABASE_SERVICE_KEY or GEMINI_API_KEY missing (or set FREE_TEXT=1 for the free judges)")
        return 2
    rows = supa("GET", "slots?select=slot_id,status,pillar,hook,script,title_seo,hashtags,video_url,version&limit=5000") or []
    slots = []
    for r in rows:
        sid = s(r.get("slot_id"))
        if not sid or sid.startswith("probe-") or s(r.get("status")) not in PIPELINE:
            continue
        slots.append({"slot": sid, "status": s(r.get("status")), "pillar": s(r.get("pillar")), "hook": s(r.get("hook")),
                      "script": s(r.get("script"))[:3000], "title": s(r.get("title_seo")), "hashtags": s(r.get("hashtags"))})
    slots.sort(key=lambda x: x["slot"])
    if LIMIT:
        slots = slots[:LIMIT]
    verdicts = [judge(sl) if sl["script"] else "" for sl in slots]
    reset, title_only, unjudged, plan = decide(slots, verdicts)
    kept = []
    if CONFIRM:
        plan, title_only, kept = confirm_titles(plan, title_only, judge)
        for k in kept:
            print("KEPT  title %-40s second verdict: %s" % (k["slot"], k["second"]))

    print("mode: %s · checked %d · reset-to-Idea %d · title-cleared %d · unjudged %d"
          % ("DRY RUN" if DRY else "LIVE", len(slots), len(reset), len(title_only), len(unjudged)))
    for sl, v in zip(slots, verdicts):
        print("  %-40s %-10s %s" % (sl["slot"], sl["status"], v[:60] if v else "(no script)"))
    for kind, sl in plan:
        print("PLAN %-5s %s" % (kind, sl["slot"]))
    if DRY:
        return 0

    results = {}
    for kind, sl in plan:
        results[sl["slot"]] = apply(kind, sl)
        print("WRITE %-5s %-40s %s" % (kind, sl["slot"], results[sl["slot"]]))
    written = sum(1 for v in results.values() if v == "written")
    failed = [k for k, v in results.items() if v == "version-conflict"]
    verdict = "SCRIPTMATCH-WRITE-FAIL" if failed else ("SCRIPTMATCH-FAIL" if len(unjudged) > len(slots) / 2 else "SCRIPTMATCH-OK")
    payload = {"checked": len(slots), "reset_to_idea": reset, "title_cleared": title_only, "title_kept": kept, "unjudged": unjudged,
               "written": written, "expected": len(plan), "skipped": {k: v for k, v in results.items() if v != "written"},
               "source": "github-actions agents/scriptmatch.py (المرحلة 5)",
               "rule": "سكربت يتكلم عن موضوع غير خطّافه يرجع Idea بسكربت فارغ فيعيد الكاتب كتابته من الخطّاف"}
    try:
        put_state(verdict, payload)
        print("ops-state: t2-scriptmatch = %s" % verdict)
    except Exception as e:  # noqa: BLE001
        print("ops-state: t2-scriptmatch not written: %s" % str(e)[:200])
    return 1 if verdict != "SCRIPTMATCH-OK" else 0


if __name__ == "__main__":
    sys.exit(main())
