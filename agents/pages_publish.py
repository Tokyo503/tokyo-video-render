"""Round 44 #7 — publishes site/pages/* from this repo to the public GitHub Pages repo Tokyo503/Tokyo503.github.io
(homepage, privacy policy, terms of service that the YouTube API compliance audit asks for). That repo is the one public
exception to the privacy rule (round 23). Only files that differ are written. DRY_RUN=1 (default) only compares."""
import base64, json, os, sys, urllib.error, urllib.request

REPO = "Tokyo503/Tokyo503.github.io"
TOKEN = os.environ.get("PAGES_TOKEN", "")
DRY_RUN = os.environ.get("DRY_RUN", "1") != "0"
SITE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "site", "pages")


def api(method, path, body=None):
    req = urllib.request.Request("https://api.github.com/repos/%s/%s" % (REPO, path), method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": "Bearer " + TOKEN, "Accept": "application/vnd.github+json",
                                          "Content-Type": "application/json", "User-Agent": "tokyo503-pages"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.getcode(), json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {}


def main():
    if not TOKEN:
        sys.exit("PAGES_TOKEN missing")
    failed = 0
    for name in sorted(os.listdir(SITE)):
        new = open(os.path.join(SITE, name), "rb").read()
        code, cur = api("GET", "contents/" + name)
        old = base64.b64decode(cur.get("content", "")) if code == 200 else None
        if old == new:
            print("unchanged  %s" % name); continue
        if DRY_RUN:
            print("would %s %s (%d bytes)" % ("update" if code == 200 else "create", name, len(new))); continue
        body = {"message": "round 44 #7: %s for the YouTube API compliance audit" % name,
                "content": base64.b64encode(new).decode()}
        if code == 200:
            body["sha"] = cur.get("sha")
        c2, res = api("PUT", "contents/" + name, body)
        ok = c2 in (200, 201)
        print("%s %s -> HTTP %d %s" % ("published" if ok else "FAILED", name, c2, "" if ok else res.get("message", "")))
        failed += 0 if ok else 1
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
