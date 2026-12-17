"""Round 44 #1 — reads the numbers of the newest Facebook reel straight from the Page (meta_fb.insights), to learn
which Reel metrics this API version answers. Read-only. Writes ops_state t2-meta-fbinsights. Manual (meta-auth.yml,
job=insights)."""
import re
from common import S, log, sb
from state import put_state
import meta_fb


def main():
    rows = sb("GET", "slots?select=slot_id,fb_url,fb_views,fb_likes&fb_url=not.is.null&published_at=not.is.null"
                     "&order=published_at.desc&limit=3") or []
    results = []
    for r in rows:
        m = re.search(r"(\d{8,})/?(?:\?.*)?$", S(r.get("fb_url")))
        if not m:
            continue
        got = meta_fb.insights(m.group(1))
        log("%s reel %s: views=%s likes=%s (upload-post had views=%s likes=%s) raw=%s errors=%s" % (
            r["slot_id"], m.group(1), got["views"], got["likes"], r.get("fb_views"), r.get("fb_likes"), got["raw"], got["errors"]))
        results.append({"slot": r["slot_id"], "reel": m.group(1), "graph": got,
                        "upload_post": {"views": r.get("fb_views"), "likes": r.get("fb_likes")}})
    ok = any(isinstance(x["graph"]["views"], (int, float)) for x in results)
    put_state("t2-meta-fbinsights", "FBINSIGHTS-OK" if ok else "FBINSIGHTS-NONE", {"reels": results},
              needs_action="no", writer="gh:meta-fbinsights")


if __name__ == "__main__":
    main()
