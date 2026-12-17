# -*- coding: utf-8 -*-
"""Tokyo 503 — stage 5: seed maintenance on Actions (Wednesday + Saturday).

JOB=recycle : port of «تدوير الأفكار القديمة» (hCrNSS36V1o6H3jH) — Idea older than 60 days → a new
              «بذرة آلية — تحتاج مراجعة» seed with a fresh angle (-R<n>), original → Blocked. Max 6 per run.
JOB=convert : port of «محوّل البذور إلى خطّافات» (eZ44wvXhFHeSgpq9) — seeds → hooks through Gemini (max 15, games
              first), anime seeds whose season AniList reports FINISHED/CANCELLED are marked, duplicates marked.
JOB=cycle   : recycle then convert (the scheduled run; a same-day repeat steps aside unless FORCE=1).
Writes go to Supabase with version + 1 and updated_by gh:* so the n8n sync pulls them; new slots are created with
updated_by gh:recycle-old and the sync inserts them into n8n. production_brief is a GitHub-owned field.
Not ported: deleting recycled originals 30 days after blocking (they stay Blocked; Supabase keeps them anyway).
DRY_RUN=1 (default) reads everything, calls Gemini for the plan, and writes nothing.
"""
import datetime as dt, json, os, re
from common import get_slots, update_slot, add_history, sb, llm, _req, _avoid_sync_window, S, log, DRY_RUN
from claude_llm import claude_model   # round 46 #5: seed converter on Claude Haiku 5.5 (Gemini fallback)
import pillars
from state import read_state, put_state
from approver import month_name, command_opening, command_anywhere   # round 32 #3 | round 53 #1 | round 91 #5


def garden_stale(p):
    """Round 32 #3: a seasonal gardening seed («فكرة موسمية مولّدة لشهر سبتمبر») expires with its month, so the daily
    gardening top-up writes this month's ideas instead of the writer voicing last month's advice."""
    if p.get("pillar") != "Gardening":
        return False
    m = re.search(r"لشهر\s+(\S+)", p.get("memo") or "")
    return bool(m) and m.group(1).strip(" .،") != month_name()

RIYADH = dt.timezone(dt.timedelta(hours=3))
FORCE = os.environ.get("FORCE", "0") == "1"
SEED = "بذرة آلية — تحتاج مراجعة"
TOPUP_FLOOR = 4   # round 26 #1: a pillar with fewer ideas than this gets seeds converted the same day
IDEA_POOL = 75    # round 54 #1: and a pillar below its share of a 75-idea pool (Anime 40% = 30) is short too


def ts_of(slot_id):
    m = re.match(r"^(\d{4})-(\d{2})(?:-(\d{2}))?", S(slot_id))
    if not m: return 0
    return dt.datetime(int(m.group(1)), int(m.group(2)), int(m.group(3) or 1), tzinfo=dt.timezone.utc).timestamp()


def age_of(slot_id):
    t = ts_of(slot_id)
    return (dt.datetime.now(dt.timezone.utc).timestamp() - t) / 86400 if t else 9999


def stamp():
    return dt.datetime.now(RIYADH).strftime("%Y-%m-%d-%H%M")


# ---------------- recycle ----------------
def run_recycle(rows):
    LIMIT, AGE = 6, 60
    t = lambda r, k: S(r.get(k))
    old = [r for r in rows if t(r, "status") == "Idea" and not re.match(r"^ar-", t(r, "slot_id"), re.I) and "-AR-" not in t(r, "slot_id")
           and len(t(r, "hook")) > 15 and "بذرة آلية" not in t(r, "hook") and "[مكررة]" not in t(r, "hook") and ts_of(t(r, "slot_id")) and age_of(t(r, "slot_id")) > AGE]
    old = sorted(old, key=lambda r: age_of(r["slot_id"]), reverse=True)[:LIMIT]
    st, month = stamp(), dt.datetime.now(RIYADH).strftime("%Y-%m")
    done = []
    for i, r in enumerate(old, 1):
        new_id = "%s-%s-R%d" % (st, "YT" if t(r, "platform") == "YouTube" else "TT", i)
        seed = ("[بذرة آلية — تحتاج مراجعة] زاوية جديدة لفكرة قديمة (من %s، عمرها %d يوماً): %s\n\n"
                "اكتب خطّافاً بزاوية مختلفة تناسب الوقت الحالي — لا تكرر الصياغة القديمة، ولو فقد الموضوع مناسبته تماماً اختر زاوية دائمة منه."
                % (r["slot_id"], int(age_of(r["slot_id"]) + 0.5), t(r, "hook")[:400]))
        m = re.match(r"^\[مكررة — تشبه ([^\s،\]]+)[^\]]*\]\s*", t(r, "hook"))   # round 83 #3
        if m:
            # the writer marked this idea a duplicate of a made video; a plain "new angle" seed came back as the same
            # video 2 of 5 times (2026-10-20: Luffy vs Goku, dup of 2026-08-13-1631-YT-8), so the seed names that video
            orig = next((x for x in rows if t(x, "slot_id") == m.group(1)), {})
            title = (t(orig, "title_seo") or t(orig, "hook")).split("\n")[0][:120] or m.group(1)
            seed = ("[بذرة آلية — تحتاج مراجعة] زاوية جديدة لفكرة قديمة (من %s، عمرها %d يوماً)، ومختلفة تماماً عن فيديو موجود: «%s» (%s). "
                    "الموضوع الأصلي لهذه الفكرة: %s\n\n"
                    "اكتب خطّافاً بمشكلة أو نتيجة أو زاوية لم تُذكر في ذلك الفيديو وتناسب الوقت الحالي — لا تكرر وعده ولا الصياغة القديمة."
                    % (r["slot_id"], int(age_of(r["slot_id"]) + 0.5), title, m.group(1), t(r, "hook")[m.end():][:300]))
        log("  recycle %s (%d days) → %s" % (r["slot_id"], int(age_of(r["slot_id"])), new_id))
        if not DRY_RUN:
            _avoid_sync_window()
            sb("POST", "slots", body=[{"slot_id": new_id, "status": "Idea", "pillar": t(r, "pillar") or "Gaming", "platform": t(r, "platform") or "TikTok",
                                       "format": "short", "hook": seed, "month": month, "owner": "unclaimed", "updated_by": "gh:recycle-old", "version": 1}],
               prefer="return=minimal")
        update_slot(r["slot_id"], {"status": "Blocked", "updated_by": "gh:recycle-old → " + new_id, "version": int(r.get("version") or 0) + 1})
        add_history([{"slot_id": new_id, "status": "Idea", "changed_by": "gh:recycle-old", "note": json.dumps({"from": r["slot_id"]})},
                     {"slot_id": r["slot_id"], "status": "Blocked", "changed_by": "gh:recycle-old", "note": json.dumps({"to": new_id})}])
        done.append(r["slot_id"] + " → " + new_id)
    log("recycle: %d old idea(s) turned into seeds" % len(done))
    put_state("t2-recycle", "RECYCLE-OK", {"recycled": done, "note": "فكرة عمرها فوق 60 يوماً تحوّلت لبذرة بزاوية جديدة، والأصل Blocked",
              "runner": "github-actions seeds.py (stage 5)"}, writer="gh:recycle")


# ---------------- convert seeds → hooks ----------------
def rival_block(pillar):
    """Round 75 #1: the pillar's most-viewed Arabic Shorts hooks of the month (ops_state t2-rivals, youtube.py
    job=rivals) as style examples for the converter - never their topic or wording. "" when the radar has nothing."""
    import json
    from common import sb
    if not _RIVALS:
        ex = {}
        try:
            got = sb("GET", "ops_state?select=payload&state_key=eq.t2-rivals") or []
            ex = json.loads(S((got[0] if got else {}).get("payload")) or "{}").get("examples") or {}
        except Exception as e:  # noqa: BLE001 - the converter works without them
            log("  rival hooks skipped (%s)" % e)
        _RIVALS.append(ex if isinstance(ex, dict) else {})
    lines = [S(x) for x in (_RIVALS[0].get(pillar) or [])[:5] if S(x)]
    if not lines:
        return ""
    return ("\n- خطّافات نجحت هالشهر عند قنوات عربية في نفس المحور (مع مشاهداتها) — خذ منها نوع الشد والإيقاع بس، "
            "لا تنسخ موضوعها ولا كلماتها، والقواعد اللي تحت تغلبها:\n" + "\n".join("  • " + x for x in lines) + "\n")


_RIVALS = []
# round 74 #1: in the 30 days to 2026-10-18 the six Gaming hooks holding best at 3 s on TikTok (42-50%) were a challenge
# or a player's story; the six worst (8-13%) described the game, its settings or ordered the viewer around.
GAMING_HOOK_RULE = ("\n- استثناء لمحور الألعاب يغلب القواعد اللي تحت: ابن الخطّاف تحدّي للمشاهد أو قصة لاعب أو قرار صعب داخل اللعبة "
                    "(مثل «تقدر تخلص إلدن رينج بسلاح بدائي بس؟»)، ويُسمح هنا بسؤال تحدّي قصير موجّه للمشاهد. ممنوع وصف ميزات "
                    "اللعبة أو الإعدادات أو التكتيك، وممنوع صيغة «أنا لعبت/جربت/دمرت» لأن القناة ما جربت اللعبة، وممنوع رقم مو في المذكّرة.\n")
HOOK_PROMPT = """أنت محرر خطّافات لقناة عربية قصيرة اسمها Tokyo، جمهورها ١٦-٣٥ في السعودية والخليج.

هذه مذكّرة إنتاج آلية، لا خطّاف:
%s

المحور: %s
%s
اكتب خطّافاً واحداً فقط: جملة واحدة باللهجة الخليجية البيضاء، من ٨ إلى ١٦ كلمة، تصلح أن تكون أول جملة في فيديو قصير.

قواعد إلزامية:
- الجملة هي الادّعاء نفسه: حقيقة صادمة منجزة أو رقم أو نتيجة، لا تمهيد ولا سؤال ولا وصف — وممنوع تبدأ بفعل أمر (اصنع، واجه، حدد، أعد، حوّل، جرّب…): الخطّافات اللي تبدأ بفعل أمر مسكت 20٪ بأول 3 ثواني مقابل 27٪ لغيرها.
- ممنوع أن تبدأ بـ: لعبة · أنمي · مسلسل · تخيل · هل تعلم · عمرك سألت · في هذا الفيديو · اليوم بنتكلم.
- ممنوع عبارة «بتقدم لك» أو «تقدم لك تجربة».
- ابنها على زاوية محددة من المذكّرة (آلية لعب، قرار صعب، مفارقة في القصة أو الفكرة).
- ممنوع ذكر رقم حلقة أو تاريخ عرض أو سعر أو اسم استوديو — الخطّاف يجب أن يبقى صالحاً بعد شهر.
- اسم اللعبة أو الأنمي مسموح مرة واحدة، وليس في أول الجملة.
- بلا علامات تنصيص ولا رموز تعبيرية ولا نجوم ولا شرح.

إن لم تستطع صياغة زاوية أصلية من المذكّرة لا تشبه الخطّافات السابقة، أخرج الكلمة NONE وحدها."""
WEAK = re.compile(r"^(لعبة|أنمي|مسلسل)\s|بتقدم لك|تقدم لك تجربة|^(تخيل|هل تعلم|عمرك سألت|في هذا الفيديو|اليوم بنتكلم)")


def key_of(txt):
    a = re.search(r"anilist\.co/anime/(\d+)", txt)
    if a: return "anime:" + a.group(1)
    g = re.search(r"(?:PS5|Steam):\s*(.+?)\s+—", txt)
    if g: return "game:" + g.group(1).lower().strip()
    return ""


def anilist_finished(ids):
    if not ids: return set(), True
    code, txt = _req("https://graphql.anilist.co", "POST", {"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "tokyo503-agents/1.0 (+https://github.com/Tokyo503)"},
                     {"query": "query ($ids: [Int]) { Page(perPage: 50) { media(id_in: $ids, type: ANIME) { id status endDate { year month day } } } }",
                      "variables": {"ids": ids}}, timeout=20)
    if code != 200: return set(), False
    try:
        media = json.loads(txt)["data"]["Page"]["media"] or []
    except Exception:
        return set(), False
    return {str(m.get("id")) for m in media if S(m.get("status")) in ("FINISHED", "CANCELLED")}, True


def run_convert(rows, short_only=False):
    MAX_CONVERT, SAFETY_DAYS, WIN, RECENT_DAYS, RECENT_N = 15, 180, {"anime": 30, "game": 60}, 60, 12
    t = lambda r, k: S(r.get(k))
    src = [r for r in rows if t(r, "status") == "Idea" and SEED in t(r, "hook")]
    if not src:
        log("convert: no seeds waiting")
        put_state("t2-seedhooks", "SEEDHOOKS-OK", {"converted": 0, "pending_seeds": 0}, writer="gh:seedhooks"); return
    prior, recent = {}, {}
    for r in rows:
        sid, h = t(r, "slot_id"), t(r, "hook")
        if not sid or not h or "بذرة آلية" in h: continue
        age = age_of(sid)
        k = key_of(t(r, "production_brief")) or key_of(h)
        if k:
            lim = WIN["anime"] if k.startswith("anime:") else WIN["game"]
            if age <= lim and (k not in prior or age < prior[k]["age"]): prior[k] = {"slot": sid, "age": int(age + 0.5)}
        line = h.split("\n")[0].strip()
        if age <= RECENT_DAYS and not line.startswith("[") and 20 <= len(line) <= 200:
            recent.setdefault(t(r, "pillar"), []).append((ts_of(sid), line))
    recent_text = {p: "\n".join("- " + x[1] for x in sorted(v, key=lambda x: -x[0])[:RECENT_N]) for p, v in recent.items()}
    ids = []
    for r in src:
        m = re.search(r"anilist\.co/anime/(\d+)", t(r, "hook"))
        if m and int(m.group(1)) not in ids: ids.append(int(m.group(1)))
    finished, anilist_ok = anilist_finished(ids[:50])
    plan = []
    for r in src:
        memo = t(r, "hook")
        a = re.search(r"anilist\.co/anime/(\d+)", memo)
        plan.append({"slot": r["slot_id"], "version": int(r.get("version") or 0), "ts": ts_of(r["slot_id"]), "age": int(age_of(r["slot_id"]) + 0.5),
                     "airing": bool(a), "anilist": a.group(1) if a else "", "pillar": t(r, "pillar"), "brief": t(r, "production_brief"),
                     "memo": memo, "core": memo.split("——")[0].strip(), "key": key_of(memo) or ("slot:" + r["slot_id"])})
    plan.sort(key=lambda p: -p["ts"])
    seen, uniques, dups, stale, prior_dups = set(), [], [], [], []
    for p in plan:
        if p["key"] in seen: dups.append(p); continue
        seen.add(p["key"])
        if p["key"] in prior: p["prior"] = prior[p["key"]]; prior_dups.append(p); continue
        (stale if (p["airing"] and (p["anilist"] in finished or p["age"] > SAFETY_DAYS)) or garden_stale(p) else uniques).append(p)
    # round 25 #3: convert seeds for the pillar the Idea pool is shortest of against 40/30/30 first. The fixed
    # Gaming-first order filled the 15-seed cap with Gaming, so the writer had few Anime/Gardening ideas to balance with.
    target = dict(pillars.SPLIT)   # round 31 #3: from config/pillars.json
    have = dict((k, 0) for k in target)
    for r in rows:
        h = t(r, "hook")
        if t(r, "status") == "Idea" and len(h) > 25 and SEED not in h and "بذرة آلية" not in h and not h.startswith("[") and t(r, "pillar") in have:
            have[t(r, "pillar")] += 1
    if short_only:
        # round 26 #1: the daily top-up converts only for pillars with fewer than TOPUP_FLOOR ideas waiting
        short = [k for k in target if have.get(k, 0) < max(TOPUP_FLOOR, round(IDEA_POOL * target[k]))]   # round 54 #1
        # round 90 follow-up: YouTube search-term seeds (-TT-Q<n>, written 09:10) convert every morning, not only when
        # their pillar is short - Anime is rarely short, so they waited for the Wed/Sat cycle and missed that night's writer
        uniques = [x for x in uniques if x["pillar"] in short or re.search(r"-TT-[QF]\d+$", x["slot"])]   # round 92 #1: famous-game seeds (-TT-F<n>) too
        log("topup: short pillars %s (ideas waiting %s), %d seed(s) for them" % (short, dict(have), len(uniques)))
        if not uniques:
            log("topup: nothing to convert"); return
    ordered, left = [], list(uniques)
    while left:
        total = sum(have.values()) + 1
        q = max(sorted(set(x["pillar"] for x in left)), key=lambda k: target.get(k, 0) * total - have.get(k, 0))
        x = next(y for y in left if y["pillar"] == q)
        left.remove(x); ordered.append(x); have[q] = have.get(q, 0) + 1
    uniques = ordered
    log("convert: idea pool by pillar incl. this batch %s" % dict((k, v) for k, v in have.items()))
    converts, later = uniques[:MAX_CONVERT], uniques[MAX_CONVERT:]
    updates, rep = [], {"converted": [], "failed": [], "weak": [], "duplicates": [], "prior": [], "stale": []}
    for p in converts:
        extra = ("\nخطّافات استخدمتها القناة مؤخراً في نفس المحور — لا تكرر زاويتها ولا صياغتها ولا فكرتها المركزية:\n" + recent_text[p["pillar"]] + "\n") if recent_text.get(p["pillar"]) else ""
        if p["pillar"] == "Gaming":   # round 74 #1
            extra += GAMING_HOOK_RULE
        extra += rival_block(p["pillar"])   # round 75 #1
        try:
            out, _ = llm(HOOK_PROMPT % (p["core"], p["pillar"], extra), temperature=0.9, claude=claude_model("light"))
        except RuntimeError as e:
            log("  gemini failed for %s: %s" % (p["slot"], e)); out = ""
        if (out or "").strip() in ("", "NONE") and claude_model("writer"):
            # round 73 #4: one NONE from the light model used to block a seed for good (6 of 15 on 2026-10-17, among them
            # Black Clover S2 and Aoashi S2) - the stronger writer model gets one more try first
            try:
                out, _ = llm(HOOK_PROMPT % (p["core"], p["pillar"], extra), temperature=0.9, claude=claude_model("writer"))
                rep.setdefault("retried", []).append({"slot": p["slot"], "got": (out or "").strip()[:80]})
            except RuntimeError as e:
                log("  retry failed for %s: %s" % (p["slot"], e)); out = ""
        txt = next((s.strip() for s in out.split("\n") if s.strip()), "")
        txt = re.sub(r'^["\'«»“”*\s]+|["\'«»“”*\s.]+$', "", txt)
        shape_ok = bool(txt) and txt != "NONE" and 25 < len(txt) <= 160 and "بذرة" not in txt
        weak = shape_ok and (bool(WEAK.search(txt)) or bool(command_anywhere(txt)))   # round 53 #1: a command-verb hook is weak
        if shape_ok and not weak:
            updates.append((p, txt, p["brief"] or p["core"])); rep["converted"].append({"slot": p["slot"], "hook": txt})
        elif weak:
            rep["weak"].append({"slot": p["slot"], "hook": txt})
        else:
            updates.append((p, p["memo"].replace("تحتاج مراجعة", "تعذّر التحويل", 1), p["brief"])); rep["failed"].append(p["slot"])
    for p in dups:
        updates.append((p, p["memo"].replace("تحتاج مراجعة", "مكررة، لا تُحوّل", 1), p["brief"])); rep["duplicates"].append(p["slot"])
    for p in prior_dups:
        updates.append((p, p["memo"].replace("تحتاج مراجعة", "مكررة — سبق تناولها في %s، لا تُحوّل" % p["prior"]["slot"], 1), p["brief"]))
        rep["prior"].append({"slot": p["slot"], "same_as": p["prior"]["slot"], "days_ago": p["prior"]["age"]})
    for p in stale:
        updates.append((p, p["memo"].replace("تحتاج مراجعة", "منتهية، لا تُحوّل", 1), p["brief"])); rep["stale"].append(p["slot"])
    for p, hook, brief in updates:
        log("  %s → %s" % (p["slot"], hook[:90]))
        # round 28 #5: a seed marked finished / duplicate / not convertible leaves the Idea list (Blocked; the reason stays
        # in the hook), so the idea pool counts only seeds that can still become ideas
        dead = "بذرة آلية" in hook and "تحتاج مراجعة" not in hook
        fields = {"hook": hook, "production_brief": brief, "updated_by": "gh:seedhooks", "version": p["version"] + 1}
        if dead:
            fields["status"] = "Blocked"
        update_slot(p["slot"], fields)
        if dead:
            add_history([{"slot_id": p["slot"], "status": "Blocked", "changed_by": "gh:seedhooks", "note": hook[:120]}])
    verdict = "SEEDHOOKS-DEGRADED" if not rep["converted"] and (rep["failed"] or rep["weak"]) else "SEEDHOOKS-OK"
    log("convert: %s — %d seeds, %d converted, %d weak, %d failed, %d dup, %d prior, %d finished, %d later (AniList %s)"
        % (verdict, len(src), len(rep["converted"]), len(rep["weak"]), len(rep["failed"]), len(rep["duplicates"]), len(rep["prior"]),
           len(rep["stale"]), len(later), "ok" if anilist_ok else "unreachable"))
    put_state("t2-seedhooks", verdict, {"converted": len(rep["converted"]), "weak_retry_next_run": rep["weak"], "failed": rep["failed"],
              "retried": rep.get("retried", []),   # round 73 #4
              "duplicates": len(rep["duplicates"]), "prior_duplicates": len(rep["prior"]), "prior_sample": rep["prior"][:5],
              "finished_seasons": len(rep["stale"]), "waiting_next_run": len(later), "anilist_reachable": anilist_ok, "sample": rep["converted"][:3],
              "runner": "github-actions seeds.py (stage 5)",
              "note": "يعمل الأربعاء والسبت. البذرة المكررة لموضوع حُوّل خلال 30 يوماً (أنمي) أو 60 (ألعاب) تُعلّم ولا تُحوّل. Gemini يرى آخر 12 خطّافاً من نفس المحور."},
              writer="gh:seedhooks")


# ---------------- round 53 #1: on-screen hooks that open with a command verb ----------------
# The hook sits on screen for the first 4.6 s. Published videos whose hook opened with a command verb held 20.5% of TikTok
# viewers past 3 s against 26.6% for the rest (2026-10-12, 21 vs 64 videos), and 35 of 100 queued hooks opened with one.
# Claude Haiku rewrites the hook itself (the same meaning and facts, opening with the fact / number / result); a writer
# note after it stays. His own Obsidian ideas and anything already rendered are left alone. Runs with cycle and topup.
FIX_PROMPT = """أنت محرر خطّافات لقناة عربية قصيرة اسمها Tokyo، جمهورها ١٦-٣٥ في السعودية والخليج.
هذا خطّاف يظهر مكتوب على الشاشة أول أربع ثواني، وفيه فعل أمر («%s»)، والخطّافات اللي فيها فعل أمر يمسك معها جمهور أقل:
%s
%s
أعد كتابته جملة واحدة باللهجة الخليجية البيضاء بنفس المعنى والمعلومة بالضبط، تبدأ بالحقيقة أو الرقم أو النتيجة نفسها، بلا فعل أمر في أي مكان فيها، ومو بسؤال.
- لا تضيف أي معلومة أو رقم أو ميزة مو موجودة في الخطّاف الأصلي.
- اسم اللعبة أو الأنمي أو النبتة يبقى كما هو إذا كان موجود.
- من ٦ إلى ١٦ كلمة، بلا علامات تنصيص ولا رموز تعبيرية ولا نجوم ولا شرح.
أخرج الخطّاف الجديد وحده."""
FIX_MAX = 40


def run_hookfix(rows):
    t = lambda r, k: S(r.get(k))
    try:   # his own Obsidian ideas keep his wording
        mine = {S(h.get("slot_id")) for h in (sb("GET", "slot_history?select=slot_id&changed_by=like.*inbox*&limit=5000") or [])}
    except Exception as e:  # noqa: BLE001 - without the list nothing is touched
        log("hookfix: inbox list unreadable (%s) - skipped" % e); return
    cand = []
    for r in rows:
        h = t(r, "hook")
        if t(r, "status") not in ("Idea", "Scripted", "Approved") or not h or h.startswith("[") or t(r, "video_url"):
            continue
        if t(r, "slot_id") in mine:
            continue
        head = h.split("\n\n")[0].strip()
        cmd = command_anywhere(head)   # round 91 #5: a command at any clause start, not only the opening
        if cmd:
            cand.append((r, head, h[len(h.split("\n\n")[0]):], cmd))
    fixed, failed = [], []
    for r, head, tail, cmd in cand[:FIX_MAX]:
        sid = t(r, "slot_id")
        ctx = ("السكربت للسياق فقط (لا تنقل منه أي معلومة جديدة): " + t(r, "script")[:300]) if t(r, "script") else ""
        try:
            out, _ = llm(FIX_PROMPT % (cmd, head, ctx), temperature=0.4, claude=claude_model("light"))
        except RuntimeError as e:
            log("  hookfix: model failed for %s: %s" % (sid, e)); out = ""
        txt = next((s.strip() for s in (out or "").split("\n") if s.strip()), "")
        txt = re.sub(r'^[\"\'«»“”*\s]+|[\"\'«»“”*\s.]+$', "", txt)
        ok = (bool(txt) and 15 < len(txt) <= 160 and not command_anywhere(txt) and "بذرة" not in txt and not WEAK.search(txt)
              and 0.5 * len(head) <= len(txt) <= 1.6 * len(head) + 20)
        if not ok:
            failed.append({"slot": sid, "was": head[:80], "got": txt[:80]}); continue
        fixed.append({"slot": sid, "status": t(r, "status"), "was": head[:100], "now": txt[:100]})
        log("  hookfix %s: %s -> %s" % (sid, head[:60], txt[:60]))
        if not DRY_RUN:
            update_slot(sid, {"hook": txt + tail, "updated_by": "gh:hookfix", "version": int(float(r.get("version") or 0)) + 1})
            add_history([{"slot_id": sid, "status": t(r, "status"), "changed_by": "gh:hookfix", "note": ("الدور 53 #1، قبل: " + head)[:240]}])
    if DRY_RUN:
        log("hookfix (dry): %d of %d would change" % (len(fixed), len(cand))); return
    put_state("t2-hookfix", "HOOKFIX-OK", {"candidates": len(cand), "fixed": len(fixed), "failed": failed[:10], "sample": fixed[:6],
              "left_next_run": max(0, len(cand) - FIX_MAX),
              "rule": "خطّاف الشاشة ما يبدأ بفعل أمر — Haiku يعيد صياغته بنفس المعنى (أفكارك من Obsidian ما تنلمس)",
              "runner": "github-actions seeds.py (round 53 #1)"}, needs_action="no", writer="gh:hookfix")


if __name__ == "__main__":
    job = S(os.environ.get("JOB")) or "cycle"
    log("seeds job=%s dry_run=%s force=%s" % (job, DRY_RUN, FORCE))
    if job == "cycle" and not FORCE and not DRY_RUN:
        ops, _ = read_state()
        if S((ops.get("t2-seedhooks") or {}).get("checked_at"))[:10] == dt.datetime.now(RIYADH).strftime("%Y-%m-%d"):
            log("t2-seedhooks already written today — this run steps aside."); raise SystemExit(0)
    rows = [r for r in get_slots() if not S(r.get("slot_id")).startswith("probe-")]
    if job in ("recycle", "cycle"):
        run_recycle(rows)
        if not DRY_RUN: rows = [r for r in get_slots() if not S(r.get("slot_id")).startswith("probe-")]
    if job in ("convert", "cycle"):
        run_convert(rows)
    if job == "topup":   # round 26 #1: daily, only for short pillars (Wed/Sat still run the full cycle)
        run_convert(rows, short_only=True)
    if job in ("cycle", "topup", "hookfix"):   # round 53 #1
        if not DRY_RUN and job != "hookfix":
            rows = [r for r in get_slots() if not S(r.get("slot_id")).startswith("probe-")]
        run_hookfix(rows)
