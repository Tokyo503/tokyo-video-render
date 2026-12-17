#!/usr/bin/env python3
"""Tokyo 503 — guards on GitHub Actions (stage 1 of leaving n8n).

Reads the `slots` table in Supabase (the durable store) and runs the read-only
guards that today live in n8n. Any alarm makes the job fail, which is the
existing alert channel (GitHub failure e-mail). The report also lands in the
job summary. No writes anywhere.
"""
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

URL = os.environ.get("SUPABASE_URL", "https://ghornzlhvqnzbijagvwy.supabase.co").rstrip("/")
KEY = os.environ.get("SUPABASE_SERVICE_KEY", "").strip()
RIYADH = timezone(timedelta(hours=3))
NOW = datetime.now(RIYADH)


def fetch(table, select="*", limit=5000):
    q = urllib.parse.urlencode({"select": select, "limit": limit})
    req = urllib.request.Request(
        f"{URL}/rest/v1/{table}?{q}",
        headers={"apikey": KEY, "Authorization": f"Bearer {KEY}", "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.load(resp)


def s(v):
    return "" if v is None else str(v).strip()


def ts(v):
    v = s(v)
    if not v:
        return None
    try:
        d = datetime.fromisoformat(v.replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def guard_runway(rows):
    approved = [r for r in rows if s(r.get("status")) == "Approved" and not s(r.get("video_url"))]
    scripted = [r for r in rows if s(r.get("status")) == "Scripted"]
    days = round(len(approved) / 4, 1)
    ok = days >= 2
    return ok, f"مدرج Approved: {len(approved)} = {days} يوم رندر · Scripted {len(scripted)}"


def guard_slots(rows):
    bad = []
    cut = NOW - timedelta(days=7)
    for r in rows:
        sid = s(r.get("slot_id"))
        if not sid or sid.startswith("probe-"):
            continue
        st, pub, vid = s(r.get("status")), s(r.get("published_url")), s(r.get("video_url"))
        if pub and st != "Published" and not pub.startswith("pending-upload-post"):
            bad.append(f"{sid} (published-url-without-published)")
        if st == "Produced" and not vid:
            bad.append(f"{sid} (produced-without-video)")
        when = ts(r.get("scheduled_at"))
        if st == "Scheduled" and not pub and when and when < cut:
            bad.append(f"{sid} (scheduled-stuck-7d)")
    return not bad, ("سلوتات متسقة" if not bad else "سلوتات غير متسقة: " + " ، ".join(bad[:8]))


def guard_callback(rows):
    today = NOW.strftime("%Y-%m-%d")
    launched = [r for r in rows if s(r.get("render_submitted_at")).startswith(today)]
    if NOW.hour < 15:
        return True, "قبل 15:00 — لا فحص callback بعد"
    missing = [s(r["slot_id"]) for r in launched if not s(r.get("video_url")) and s(r.get("render_id"))]
    return not missing, (f"callback: {len(launched)} أُطلق، الكل وصله فيديو" if not missing else "رندر بلا callback: " + " ، ".join(missing))


def newest_agent_write():
    q = urllib.parse.urlencode({"select": "changed_at,changed_by", "order": "changed_at.desc", "limit": 1})
    req = urllib.request.Request(
        f"{URL}/rest/v1/slot_history?{q}",
        headers={"apikey": KEY, "Authorization": f"Bearer {KEY}", "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        got = json.load(resp)
    return (ts(got[0].get("changed_at")), s(got[0].get("changed_by"))) if got else (None, "")


def guard_freshness(rows):
    # round 36 #1: n8n is gone (sync off 2026-10-05, subscription cancelled 2026-10-06), so freshness = the newest change
    # any GitHub agent wrote into slot_history (writer 00:15, publishes 11:00-21:00, render 14:15 - never more than ~14 h apart)
    latest, who = newest_agent_write()
    if not latest:
        return False, "Supabase: slot_history فاضي — ما فيه أي كتابة من الوكلاء"
    age = (datetime.now(timezone.utc) - latest).total_seconds() / 3600
    return age <= 26, f"آخر كتابة وكيل في Supabase قبل {age:.1f} ساعة ({who}) — الحد 26"


GEMINI_PROBE_URL = "https://generativelanguage.googleapis.com/v1beta/models/gemini-3-flash-preview:generateContent"


def gemini_probe_target():
    """(url, key, label). 2026-12-05: in free text mode (FREE_TEXT=1) the fleet writes on GEMINI_FREE_API_KEY with the free
    Flash-Lite model, so the stage-1 guard probes that pair, like the geminiquota probe since 2026-11-29. Before, it probed the
    paid key on gemini-3-flash-preview (free tier ~20 requests/day, shared with the day's renders) and its 429 turned the 15:00
    run red on 12-05. GEMINI_GUARD_FREE=0 rolls back to the old probe."""
    free = os.environ.get("FREE_TEXT", "").strip() == "1" and os.environ.get("GEMINI_GUARD_FREE", "").strip() != "0"
    free_key = os.environ.get("GEMINI_FREE_API_KEY", "").strip()
    if free and free_key:
        model = os.environ.get("GEMINI_FREE_MODEL", "").strip() or "gemini-3.5-flash-lite"
        return GEMINI_PROBE_URL.replace("gemini-3-flash-preview", model), free_key, f"Gemini (المفتاح المجاني، {model})"
    return GEMINI_PROBE_URL, os.environ.get("GEMINI_API_KEY", "").strip(), "Gemini (مفتاح المستودع)"


def guard_gemini():
    url, key, label = gemini_probe_target()
    if not key:
        return True, "Gemini: لا مفتاح في الأسرار — لا فحص"
    body = json.dumps({"contents": [{"parts": [{"text": "أجب بكلمة واحدة: جاهز"}]}]}).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", "x-goog-api-key": key}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.load(resp)
        text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
        return True, f"{label}: يرد — {text[:20]}"
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:200]
        return False, f"{label}: HTTP {e.code} — {detail}"
    except Exception as e:  # noqa: BLE001
        return False, f"{label}: {e}"


def main():
    if not KEY:
        print("SUPABASE_SERVICE_KEY missing — add it under Settings → Secrets → Actions")
        return 2
    rows = fetch("slots")
    results = [("مزامنة", *guard_freshness(rows)), ("المدرج", *guard_runway(rows)), ("الاتساق", *guard_slots(rows)), ("الـ callback", *guard_callback(rows)), ("Gemini", *guard_gemini())]
    alarm = [r for r in results if not r[1]]
    lines = [f"# حرّاس Actions — {NOW.strftime('%Y-%m-%d %H:%M')} الرياض", "", f"صفوف slots: {len(rows)}", ""]
    for name, ok, msg in results:
        lines.append(f"- {'🟢' if ok else '🔴'} **{name}** — {msg}")
    report = "\n".join(lines)
    print(report)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(report + "\n")
    return 1 if alarm else 0


if __name__ == "__main__":
    sys.exit(main())
