# -*- coding: utf-8 -*-
"""مُرسِل الرندر (Approved → render.yml) — نسخة GitHub Actions على Supabase.
منقول من n8n vVfxMPJDQT4SfZBZ (المرحلة 3): نفس اختيار السلوتات (4 مقاعد، إعادة رندر المتدني مرة واحدة،
مقعدان كحد أقصى)، نفس التعليق المعتمد أو الاحتياطي، نفس الأصوات وتجربة Edge، والقفل التفاؤلي قبل الإطلاق.
مفاتيح التجارب من config/experiments.json بدل ops_state في n8n.
التعليق في Supabase صالح لما بعد Scripted (المزامنة لا تفرّغ إلا تعليق Scripted القديم)، فوجوده يكفي.
"""
import hashlib, json, os, re, time
from datetime import datetime, timezone, timedelta
import common
from common import get_slots, sb, add_history, llm, S, log, DRY_RUN, _req
from narrator import PROMPT as NARR_PROMPT, ANIME_RULE, AD, META

CAP = 4
RERENDER_CAP = 2
EDGE_VOICE = "edge-ar-SA-HamedNeural"
VOICES = {"Gaming": "Puck", "Anime": "Puck", "Gardening": "Kore"}   # 2026-10-17: the owner's pick after the voice listening test (round 72); was Fenrir / Charon / Kore
REPO = os.environ.get("GITHUB_REPOSITORY", "Tokyo503/tokyo-video-render")

def load_experiments():
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "config", "experiments.json")
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception as e:
        log("experiments.json unreadable (%s) — both experiments OFF" % e)
        return {}

def ms(v):
    s = S(v)
    if not s: return None
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if d.tzinfo is None: d = d.replace(tzinfo=timezone.utc)
        return d.timestamp() * 1000
    except Exception:
        return None

def clean(s):
    return re.sub(r'["\\\r\n\t]+', " ", str(s or ""))

def pick(rows, now):
    L = lambda v: len(str(v or ""))
    text_ok = lambda r: L(r.get("script")) > 100 and L(r.get("hook")) > 15 and S(r.get("title_seo")) != "" \
                        and S(r.get("format")).lower() != "long-form"
    def lease_free(r):
        lease = ms(r.get("lease_until"))
        return not (lease is not None and lease > now)
    ok = []
    for r in rows:
        if S(r.get("video_url")): continue
        rid, sub = S(r.get("render_id")), ms(r.get("render_submitted_at"))
        if rid and not (sub is not None and sub < now - 24 * 3600000): continue
        if not lease_free(r) or not text_ok(r): continue
        if S(r.get("status")) in ("Approved", "Produced", "Scheduled"): ok.append(r)
    degraded = lambda r: (S(r.get("pillar")) in ("Anime", "Gaming") and S(r.get("visuals_mode")) == "stock-fallback") \
                         or S(r.get("caption_mode")) == "weighted"
    rer = []
    for r in rows:
        if not S(r.get("video_url")) or S(r.get("published_url")): continue
        if S(r.get("status")) not in ("Produced", "Scheduled"): continue
        if not degraded(r) or int(r.get("rerender_count") or 0) >= 1: continue
        sub = ms(r.get("render_submitted_at"))
        if sub is not None and sub > now - 20 * 3600000: continue
        if lease_free(r) and text_ok(r): rer.append(r)
    rer = sorted(rer, key=lambda r: str(r["slot_id"]))[:RERENDER_CAP]
    # round 38: a timely idea (production_brief "موسمي من ...": Riyadh Season, Edgerunners 2) renders before the older
    # stock so it reaches the feed in its week; the rest keeps the oldest-first order
    ok.sort(key=lambda r: (not S(r.get("production_brief")).startswith("موسمي من"), str(r["slot_id"])))
    return ([dict(r, _rerender=True) for r in rer] + ok)[:CAP]

def narration_for(r):
    """(text, source) — المعتمد إن وُجد، وإلا تعليق احتياطي بنفس موجّه كاتب التعليق وفحصه الصارم."""
    if len(S(r.get("narration"))) > 60:
        return S(r.get("narration")), "approved"
    prompt = NARR_PROMPT.format(anime_rule=ANIME_RULE if S(r.get("pillar")) == "Anime" else "",
                                hook=S(r.get("hook")), script=S(r.get("script")))
    try:
        txt, _ = llm(prompt, temperature=1.0, max_tokens=1024, thinking="low")
    except Exception as e:
        log("  %s: fallback narration failed (%s)" % (r["slot_id"], e)); return "", "render-fallback"
    return re.sub(r"\s+", " ", clean(txt)).strip(), "render-fallback"

def patch_if_version(slot_id, version, fields):
    """قفل تفاؤلي: يكتب فقط إن بقي رقم النسخة كما قرأناه — وإلا [] (سبقنا أحد)."""
    common._avoid_sync_window()
    path = "slots?slot_id=eq.%s&version=eq.%d" % (slot_id, version)
    return sb("PATCH", path, body=fields, prefer="return=representation") or []

def main():
    # round 44 #5: retired. This early port of the n8n dispatcher drifted from the live one (no pillar mix, its own filters)
    # and twice received rules meant for the live dispatcher (rounds 21 and 38). The only render dispatcher is
    # dispatcher.py (agent-dispatch.yml, 14:15 Riyadh on the Supabase clock); agent-render.yml is manual-only and stops here.
    raise SystemExit("render_dispatch.py is retired (round 44) - the live render dispatcher is dispatcher.py")
    now = time.time() * 1000
    exp = load_experiments()
    voice_cfg = exp.get("voice_experiment") or {}
    voice_ab = S(voice_cfg.get("verdict")).upper() == "ON"
    edge_by_pillar = voice_cfg.get("edge_by_pillar") or {}
    caption_ab = S(exp.get("caption_experiment")).upper() == "ON"
    motion_ab = S(exp.get("motion_experiment")).upper() == "ON"
    # الدور 21: إيقاف تلقائي — إن قال حارس fal إن الحركة تسقط للصورة الثابتة (FAL-FAIL) لا نطلب حركة حتى يعود سليماً،
    # كي لا تُحسب فيديوهات ثابتة على الجهة المتحركة. نقرأ مفتاح الحارس مباشرة من ops-state (أحدث من مرآة المزامنة).
    if motion_ab:
        try:
            from state import _get
            fal_v = S((_get("from-gh/t2-fal.json") or {}).get("verdict"))
        except Exception:
            fal_v = ""
        if fal_v == "FAL-FAIL":
            motion_ab = False
            log("motion experiment paused this batch: t2-fal = FAL-FAIL (fal refused or timed out)")

    rows = get_slots()
    if not rows:
        log("store empty/unreachable — abort"); raise SystemExit(1)
    picked = pick(rows, now)
    if not picked:
        log("nothing renderable (%d slots read)" % len(rows)); return
    log("picked: %s (voice_ab=%s caption_ab=%s dry_run=%s)" %
        ([("RR:" if r.get("_rerender") else "") + r["slot_id"] for r in picked], voice_ab, caption_ab, DRY_RUN))

    day = int(now // 86400000)
    batch, dispatched, failed, skipped, lost = [], [], [], [], []
    for r in picked:
        sid, pillar = str(r["slot_id"]), S(r.get("pillar"))
        narration, source = narration_for(r)
        wc = len(narration.split())
        valid = len(narration) > 60 and "SKIP" not in narration and not AD.search(narration) \
                and (source == "approved" or (30 <= wc <= 60 and not META.search(narration)))
        if not valid:
            if "SKIP" in narration:
                log("  %s: narration SKIP → back to writer" % sid)
                if not DRY_RUN:
                    common.update_slot(sid, {"status": "Idea", "script": "", "caption": "", "thumbnail_concept": "",
                                             "title_seo": "", "narration": "", "updated_by": "gh:render:skip",
                                             "version": int(r.get("version") or 0) + 1})
                    add_history([{"slot_id": sid, "status": "Idea", "changed_by": "gh:render:skip", "note": "narration SKIP"}])
                skipped.append(sid)
            else:
                log("  %s: NARRATION-FAIL (%s, %d chars) — stays, retried next run" % (sid, source, len(narration)))
                failed.append(sid)
            continue

        voice, arm = VOICES.get(pillar, ""), ""
        if voice_ab:
            same = [str(x["slot_id"]) for x in picked if S(x.get("pillar")) == pillar]
            idx = max(0, same.index(sid)) if sid in same else 0
            arm = "edge" if (idx + day) % 2 == 0 else "gemini"
            if arm == "edge":
                custom = S(edge_by_pillar.get(pillar))
                voice = custom if re.match(r"^edge-ar-[A-Z]{2}-[A-Za-z]{2,30}Neural$", custom) else EDGE_VOICE
        caption_style = ""
        if caption_ab:
            m = re.search(r"(\d)\D*$", sid)
            caption_style = "current" if (m and int(m.group(1)) % 2 == 1) else "fill"
        # تجربة حركة الخطّاف: نصف سلوتات الأنمي/الألعاب تُحرَّك صورتها الأولى على fal.ai. التقسيم ببصمة المعرّف
        # لا برقمه الأخير، حتى لا يتطابق مع تقسيم تجربة التعليق.
        motion = ""
        if motion_ab and pillar in ("Anime", "Gaming", "Gardening"):   # round 26 #7, same as dispatcher.py
            motion = "hook" if int(hashlib.md5(sid.encode("utf-8")).hexdigest(), 16) % 2 == 0 else ""
        payload = {
            "hook": clean(r.get("hook")), "narration": clean(narration), "query": pillar + " cinematic",
            "slot_id": sid, "record_id": S(r.get("airtable_id")),
            "callout": re.sub(r"\s+", " ", clean(r.get("onscreen_text"))).strip()[:60],
            "visuals": ("ai" if pillar in ("Anime", "Gaming", "Gardening") else "")
                       + ("|promo" if pillar == "Gaming" and S(os.environ.get("GAME_PROMO")) != "0" else ""),   # round 25 #7 + 2026-12-05 end card, same as dispatcher.py
            "music": ("asset:" + pillar.lower()) if pillar in ("Anime", "Gaming", "Gardening") else "",
            "voice": voice, "caption_style": caption_style, "motion": motion,
        }
        batch.append({"slot": sid, "pillar": pillar, "voice": voice, "voice_arm": arm or "off",
                      "narration_source": source, "narration_len": len(narration),
                      "rerender": bool(r.get("_rerender")), "caption_style": caption_style or "vars-default",
                      "motion": motion or "off"})
        log("  %s | %s | voice=%s (%s) | narration=%s %dw | %s" % (sid, pillar, voice, arm or "off", source, wc,
                                                                   payload["narration"][:70]))
        if DRY_RUN:
            continue

        # قفل تفاؤلي: أعد القراءة، اكتب الحجز بشرط النسخة، ثم أطلق
        cur = (sb("GET", "slots?select=version,rerender_count,status&slot_id=eq.%s" % sid) or [{}])[0]
        v = int(cur.get("version") or 0)
        rer = bool(r.get("_rerender"))
        claim = {"render_id": "gh-" + sid,
                 "render_submitted_at": datetime.now(timezone.utc).isoformat(),
                 "lease_until": (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat(),
                 "owner": "gh:render", "updated_by": "gh:render:rerender-degraded" if rer else "gh:render",
                 "version": v + 1,
                 "rerender_count": int(cur.get("rerender_count") or 0) + (1 if rer else 0)}
        if rer:
            claim.update({"status": "Approved", "scheduled_at": None, "video_url": None})
        if not patch_if_version(sid, v, claim):
            log("  %s: version moved under us — skipped (lost race)" % sid); lost.append(sid); continue
        add_history([{"slot_id": sid, "status": claim.get("status") or S(cur.get("status")),
                      "changed_by": claim["updated_by"], "note": "claim v%d" % (v + 1)}])
        code, txt = _req("https://api.github.com/repos/%s/dispatches" % REPO, "POST",
                         {"Authorization": "Bearer " + os.environ.get("GH_TOKEN", ""),
                          "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2026-03-10"},
                         {"event_type": "render", "client_payload": payload})
        if code != 204:
            log("  %s: dispatch rejected HTTP %d %s — lease released" % (sid, code, txt[:160]))
            patch_if_version(sid, v + 1, {"render_id": "", "lease_until": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),
                                          "updated_by": "gh:render:dispatch-failed", "version": v + 2})
            failed.append(sid); continue
        dispatched.append(sid)
        time.sleep(20)  # تباعد 20ث حتى لا تضرب أربعة رندرات حدّ Gemini للصور معاً

    log("RENDER-BATCH " + json.dumps({"batch": batch, "voice_ab": voice_ab, "caption_ab": caption_ab, "motion_ab": motion_ab}, ensure_ascii=False))
    log("render dispatch done: dispatched=%s narration_fail=%s skip=%s lost_race=%s (dry_run=%s)"
        % (dispatched, failed, skipped, lost, DRY_RUN))
    if picked and not dispatched and not DRY_RUN and (failed or lost):
        raise SystemExit(1)

if __name__ == "__main__":
    main()
