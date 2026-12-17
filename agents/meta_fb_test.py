"""Round 43 — proves the Facebook Reels path end to end without publishing anything: the newest published video is
downloaded from its GitHub release, uploaded to the Page as a DRAFT (never public), its status is read, then the draft
is deleted. Writes ops_state t2-meta-fbtest. Manual only (meta-auth.yml, job=fbtest)."""
import json, time
from common import S, log, sb
from state import put_state
import meta_fb
import publisher as P


def main():
    rows = sb("GET", "slots?select=slot_id,video_url,caption,cta,hashtags,title_seo&status=eq.Published"
                     "&published_at=not.is.null&video_url=like.*download/v-*&order=published_at.desc&limit=1") or []
    if not rows:
        return put_state("t2-meta-fbtest", "FBTEST-NO-VIDEO", {"note": "no published slot with a video"}, writer="gh:meta-fbtest")
    r = rows[0]
    tag, asset, err = P.release_asset(S(r.get("video_url")))
    if err:
        return put_state("t2-meta-fbtest", "FBTEST-NO-ASSET", {"slot": r["slot_id"], "error": err}, needs_action="yes", writer="gh:meta-fbtest")
    video = P.download_asset(asset["id"])
    log("video %s: %.1f MB from %s" % (r["slot_id"], len(video) / 1e6, tag))
    code, txt = meta_fb.reel(video, "[test draft] " + P.texts(r)["fb_description"][:200], state="DRAFT")
    log("reel DRAFT -> HTTP %d %s" % (code, txt[:300]))
    res = json.loads(txt)
    out = {"slot": r["slot_id"], "mb": round(len(video) / 1e6, 1), "upload": res}
    if not res.get("success"):
        put_state("t2-meta-fbtest", "FBTEST-FAIL", out, needs_action="yes", writer="gh:meta-fbtest")
        raise SystemExit("draft upload failed")
    vid = res["video_id"]
    for _ in range(8):
        time.sleep(10)
        c, b = meta_fb.status(vid)
        st = b.get("status") or {}
        log("status: HTTP %d video=%s published=%s" % (c, S(st.get("video_status")), b.get("published")))
        if S(st.get("video_status")) in ("ready", "error"):
            break
    out["status"] = {"video_status": S((b.get("status") or {}).get("video_status")), "published": b.get("published")}
    c, b = meta_fb.delete(vid)
    log("delete draft -> HTTP %d %s" % (c, json.dumps(b)[:120]))
    out["deleted"] = bool(b.get("success")) if isinstance(b, dict) else False
    ok = out["status"]["video_status"] != "error" and out["status"]["published"] is not True
    put_state("t2-meta-fbtest", "FBTEST-OK" if ok else "FBTEST-FAIL", out, needs_action="no" if ok else "yes", writer="gh:meta-fbtest")
    log("fbtest: %s" % ("OK" if ok else "FAIL"))


if __name__ == "__main__":
    main()
