"""Round 56 #3 - proves the Instagram Reels path without publishing anything: the newest published video is uploaded to
tokyo50398 as a Reel container (resumable upload) and processed to FINISHED, then left unpublished - Instagram drops an
unpublished container after 24 h. Writes ops_state t2-meta-igtest. Manual only (meta-auth.yml, job=igtest)."""
import json
from common import S, log, sb
from state import put_state
import meta_fb
import publisher as P


def main():
    rows = sb("GET", "slots?select=slot_id,video_url,caption,cta,hashtags,title_seo,pillar,narration&status=eq.Published"
                     "&published_at=not.is.null&video_url=like.*download/v-*&order=published_at.desc&limit=1") or []
    if not rows:
        return put_state("t2-meta-igtest", "IGTEST-NO-VIDEO", {"note": "no published slot with a video"}, writer="gh:meta-igtest")
    r = rows[0]
    tag, asset, err = P.release_asset(S(r.get("video_url")))
    if err:
        return put_state("t2-meta-igtest", "IGTEST-NO-ASSET", {"slot": r["slot_id"], "error": err}, needs_action="yes",
                         writer="gh:meta-igtest")
    video = P.download_asset(asset["id"])
    log("video %s: %.1f MB from %s" % (r["slot_id"], len(video) / 1e6, tag))
    code, txt = meta_fb.ig_reel(video, "[test] " + P.texts(r)["tt_description"][:200], publish=False)
    log("ig container -> HTTP %d %s" % (code, txt[:300]))
    res = json.loads(txt)
    ok = bool(res.get("success")) and res.get("status") == "FINISHED" and res.get("published") is False
    out = {"slot": r["slot_id"], "mb": round(len(video) / 1e6, 1), "result": res}
    put_state("t2-meta-igtest", "IGTEST-OK" if ok else "IGTEST-FAIL", out, needs_action="no" if ok else "yes",
              writer="gh:meta-igtest")
    log("igtest: %s" % ("OK" if ok else "FAIL"))
    if not ok:
        raise SystemExit("instagram container test failed")


if __name__ == "__main__":
    main()
