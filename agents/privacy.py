# -*- coding: utf-8 -*-
"""Tokyo 503 — GitHub privacy rule on GitHub (round 23 #8).

Port of n8n Ot3D52B6Q15xnu8Q (itself ported from Make 5722597). Every PUBLIC repository the account
owns that is not a fork is switched to private; forks (other people's projects) are the only exception.
Writes ops_state t2-ghprivacy with the same verdicts as the n8n version:
  PRIVACY-OK / PRIVACY-BREACH (targets found; payload says which were flipped) / PRIVACY-UNREACHABLE.

Token: GH_ADMIN_TOKEN = the fine-grained PAT (All repositories, Administration read/write).
Reachability is proven, not assumed: the listing must include this private render repo, otherwise a token
that only sees some repositories would report PRIVACY-OK on a partial view (the n8n bug of 2026-09-30).
DRY_RUN=1 lists and reports, never flips and never writes. Unreachable API or a failed flip exits 1,
so a scheduled run ends red and GitHub's failure e-mail is the alert.
"""
import json, os, sys
from common import _req, S, log, DRY_RUN
from state import put_state

TOKEN = os.environ.get("GH_ADMIN_TOKEN", "").strip()
API = "https://api.github.com"
PROOF_REPO = "Tokyo503/tokyo-video-render"   # private; must be visible or the view is partial
KEY = "t2-ghprivacy"
PAGES_REPO = 'tokyo503.github.io'   # exception, see main()


def gh(path, method="GET", body=None):
    h = {"Authorization": "Bearer " + TOKEN, "Accept": "application/vnd.github+json",
         "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "tokyo503-privacy"}
    if body is not None:
        h["Content-Type"] = "application/json"
    return _req(API + path, method, h, body)


def list_owned():
    """All repos the account owns (any visibility). Returns (repos, error)."""
    if not TOKEN:
        return [], "GH_ADMIN_TOKEN missing"
    repos = []
    for page in range(1, 11):
        code, txt = gh("/user/repos?affiliation=owner&per_page=100&page=%d" % page)
        if code != 200:
            return repos, "list HTTP %d: %s" % (code, S(txt)[:200])
        try:
            batch = json.loads(txt or "[]")
        except ValueError:
            return repos, "list returned non-JSON: %s" % S(txt)[:120]
        if not isinstance(batch, list):
            return repos, "list returned %s" % type(batch).__name__
        repos += batch
        if len(batch) < 100:
            break
    names = [S(r.get("full_name")) for r in repos]
    if PROOF_REPO not in names:
        return repos, "token sees %d repos but not %s — partial view (needs All repositories)" % (len(repos), PROOF_REPO)
    return repos, ""


def main():
    repos, err = list_owned()
    public = [r for r in repos if r.get("private") is False]
    # round 23 #8 (2026-10-01): the one allowed public repo is the GitHub Pages site tokyo503.github.io, which must stay
    # public to serve the homepage + privacy policy Google requires before the YouTube sign-in app can be published.
    targets = [r for r in public if r.get('fork') is not True and S(r.get('name')).lower() != PAGES_REPO]
    pages = [S(r.get('full_name')) for r in public if S(r.get('name')).lower() == PAGES_REPO]
    forks = [S(r.get("full_name")) for r in public if r.get("fork") is True]
    log("owned repos seen: %d · public: %d · targets: %d · public forks skipped: %d" % (len(repos), len(public), len(targets), len(forks)))

    flipped, failed = [], []
    if not err:
        for r in targets:
            name = S(r.get("full_name"))
            if DRY_RUN:
                log("  [dry-run] would switch %s to private" % name)
                continue
            code, txt = gh("/repos/" + name, "PATCH", {"private": True})
            ok = False
            try:
                ok = code == 200 and json.loads(txt or "{}").get("private") is True
            except ValueError:
                ok = False
            (flipped if ok else failed).append(name if ok else "%s (HTTP %d: %s)" % (name, code, S(txt)[:120]))
            log("  %s %s" % ("switched to private:" if ok else "FLIP FAILED:", name))

    verdict = "PRIVACY-UNREACHABLE" if err else ("PRIVACY-BREACH" if targets else "PRIVACY-OK")
    payload = {
        "owned_seen": len(repos), "public_owned": len(public), "to_flip": len(targets),
        "targets": [{"repo": S(r.get("full_name")), "created": S(r.get("created_at")), "stars": r.get("stargazers_count")} for r in targets],
        "flipped": flipped, "failed": failed, "skipped_forks": forks, "allowed_pages": pages, "error": err,
        "rule": "كل مستودع عام تملكه وليس fork يُحوَّل إلى خاص — بلا قائمة استثناء",
        "warning": "لو أردت مستودعاً عاماً عمداً، عطّل هذا الحارس أولاً",
        "home": "GitHub agent-privacy.yml (منقول من n8n Ot3D52B6Q15xnu8Q في الدور 23)",
    }
    log("PRIVACY verdict=%s flipped=%d failed=%d%s" % (verdict, len(flipped), len(failed), (" error=" + err) if err else ""))
    put_state(KEY, verdict, payload, needs_action="yes" if (err or failed) else "no", writer="gh:privacy")
    if (err or failed) and not DRY_RUN:
        sys.exit(1)


if __name__ == "__main__":
    main()
