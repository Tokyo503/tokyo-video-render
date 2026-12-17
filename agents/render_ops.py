# -*- coding: utf-8 -*-
"""Tokyo 503 — stage 5: render housekeeping on Actions (the render group, moved piece by piece).

JOB=unstick : port of «فكّ علوق رندر GitHub» (MfRadzEwPyNUJdc4) — a slot whose render_id starts with gh-, has no video
              and was submitted more than 24 h ago gets render_id / render_submitted_at / lease_until cleared and owner
              unclaimed, so the dispatcher picks it again. Max 5 per run. Writes t2-unstick.
JOB=rerender_old : port of «إعادة رندر القديمة بمرئيات مولّدة» (2sldjMANqGjx0vrT) — the two most-viewed published Anime/Gaming
              videos rendered with stock visuals are copied as new «<slot>-RR» slots in Approved (same hook, script, narration,
              title, hashtags), so the dispatcher re-renders them with generated visuals and the publisher posts them as new
              videos. Gardening stays stock by policy. The done list lives in the rerender-old key.
Writes bump version with updated_by gh:render:unstick — the same gh:render: prefix render.yml uses when it frees a failed
claim, so the n8n sync carries the cleared render fields back to n8n. DRY_RUN=1 (default) writes nothing.
"""
import datetime as dt, json, os, re
from common import get_slots, update_slot, sb, add_history, _avoid_sync_window, S, log, DRY_RUN
from state import put_state, read_state


def parse(ts):
    try:
        d = dt.datetime.fromisoformat(S(ts).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None


def run_unstick():
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=24)
    rows = [r for r in get_slots() if S(r.get("slot_id")) and not S(r.get("slot_id")).startswith("probe-")]
    stuck = [r for r in rows if S(r.get("render_id")).startswith("gh-") and not S(r.get("video_url"))
             and parse(r.get("render_submitted_at")) and parse(r.get("render_submitted_at")) < cutoff][:5]
    freed = []
    for r in stuck:
        log("  %s — render %s submitted %s, no video → freed" % (r["slot_id"], S(r.get("render_id")), S(r.get("render_submitted_at"))))
        update_slot(r["slot_id"], {"render_id": "", "render_submitted_at": None, "lease_until": None, "owner": "unclaimed",
                                   "updated_by": "gh:render:unstick", "version": int(float(r.get("version") or 0)) + 1})
        freed.append({"slot": r["slot_id"], "pillar": S(r.get("pillar")), "render_id": S(r.get("render_id")), "submitted": S(r.get("render_submitted_at"))})
    verdict = "UNSTUCK" if freed else "UNSTICK-CLEAR"
    log("unstick: %s — %d freed (%d slots scanned)" % (verdict, len(freed), len(rows)))
    put_state("t2-unstick", verdict, {"count": len(freed), "cleared_fields": "render_id · lease_until · render_submitted_at",
              "rule": "dispatch انطلق وختم السجل لكن مضى أكثر من 24 ساعة بلا فيديو",
              "escalation": "لو تكرر يومياً فإن render.yml في tokyo-video-render لا يعمل فعلياً — راجع دقائق Actions",
              "freed": freed, "runner": "github-actions render_ops.py (stage 5)"}, writer="gh:unstick")


def run_rerender_old():
    # round 96 #1 (2026-10-26): retired - every stock-visual original was re-done by 2026-10-09 (left 0), and the seven
    # -RR copies, posted with the same hook, lost TikTok's first-3-second hold 7 of 7 (0.41 -> 0.13 at worst). The rule
    # from here on: a video that goes out again gets a new hook and a new first sentence - never the same hook on TikTok.
    # The clock job t503-rerender-old is switched off; RERENDER_OLD_ON=1 would bring the old copy-as-is behaviour back.
    if os.environ.get("RERENDER_OLD_ON", "0") != "1":
        log("rerender_old: retired (round 96 #1) - nothing queued")
        return
    ops, _ = read_state()
    try:
        done = (json.loads((ops.get("rerender-old") or {}).get("payload") or "{}") or {}).get("originals") or []
    except ValueError:
        done = []
    rows = get_slots()
    ids = {S(r.get("slot_id")) for r in rows}
    cands = [r for r in rows if S(r.get("status")) == "Published" and S(r.get("published_url")) and S(r.get("pillar")) in ("Anime", "Gaming")
             and S(r.get("visuals_mode")) not in ("ai", "steam") and len(S(r.get("script"))) > 200 and not S(r.get("slot_id")).startswith("probe-")
             and not re.match(r"^ar-", S(r.get("slot_id")), re.I) and "-AR-" not in S(r.get("slot_id")) and not S(r.get("slot_id")).endswith("-RR")
             and S(r.get("slot_id")) not in done and S(r.get("slot_id")) + "-RR" not in ids]
    cands.sort(key=lambda r: -float(r.get("views") or 0))   # the most-watched first — they deserve the better picture
    month = dt.datetime.now(dt.timezone(dt.timedelta(hours=3))).strftime("%Y-%m")
    picked = cands[:2]
    for r in picked:
        new_id = S(r["slot_id"]) + "-RR"
        views = int(float(r.get("views") or 0))
        row = {"slot_id": new_id, "status": "Approved", "pillar": S(r.get("pillar")), "platform": S(r.get("platform")), "format": "short",
               "month": month, "hook": S(r.get("hook")), "script": S(r.get("script")), "caption": S(r.get("caption")),
               "title_seo": S(r.get("title_seo")), "hashtags": S(r.get("hashtags")), "cta": S(r.get("cta")), "narration": S(r.get("narration")),
               "onscreen_text": S(r.get("onscreen_text")), "owner": "unclaimed", "updated_by": "gh:rerender-old", "version": 1,
               "production_brief": "إعادة رندر بمرئيات مولّدة لفيديو منشور بستوك: %s (%s) — %d مشاهدة وقت النسخ" % (r["slot_id"], S(r.get("published_url")), views)}
        log("  %s (%s, %d views) → %s Approved" % (r["slot_id"], S(r.get("pillar")), views, new_id))
        if not DRY_RUN:
            _avoid_sync_window()
            sb("POST", "slots", body=[row], prefer="return=minimal")
            add_history([{"slot_id": new_id, "status": "Approved", "changed_by": "gh:rerender-old", "note": json.dumps({"from": r["slot_id"], "views": views})}])
    originals = list(dict.fromkeys(done + [S(r["slot_id"]) for r in picked]))
    verdict = "RERENDER-QUEUED-OK" if picked else "RERENDER-DONE-OK"
    log("rerender_old: %s — %d candidate(s), %d copied, %d done so far" % (verdict, len(cands), len(picked), len(originals)))
    put_state("rerender-old", verdict, {"originals": originals, "last": [S(r["slot_id"]) for r in picked], "left": max(0, len(cands) - len(picked)),
              "note": "فيديوهات ستوك منشورة نُسخت كسلوتات -RR لإعادة الرندر بمرئيات مولّدة (اثنان يومياً 13:00)",
              "runner": "github-actions render_ops.py (stage 5)"}, writer="gh:rerender-old")


if __name__ == "__main__":
    job = S(os.environ.get("JOB")) or "unstick"
    log("render_ops job=%s dry_run=%s" % (job, DRY_RUN))
    {"unstick": run_unstick, "rerender_old": run_rerender_old}[job]()
