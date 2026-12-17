"""Round 43 — Facebook/Instagram publishing moves from Upload-Post to the owner's own Meta app (step 1: sign-in).

Input: repo secret META_USER_TOKEN — a long-lived User token from the owner's Meta app (Graph API Explorer → Access Token
Debugger → «Extend Access Token»). A Page token read with a long-lived User token never expires, so this job:
  1. checks the User token and the permissions it carries,
  2. finds the Tokyo Page and its linked Instagram professional account,
  3. stores the Page token + ids in Supabase Vault (meta_page_token / meta_page_id / meta_ig_id) via meta_vault_put,
  4. writes ops_state t2-meta (READY / what is missing).
Tokens are never printed. DRY_RUN=1 (default for manual runs) checks everything and stores nothing.
"""
import json, os, re, sys, time, urllib.parse
from common import SUPABASE_URL, SB_KEY, _req, S, log, DRY_RUN
from state import put_state

GRAPH = "https://graph.facebook.com/v25.0"
TOKEN = S(os.environ.get("META_USER_TOKEN"))
PAGE_HINT = S(os.environ.get("META_PAGE_HINT"))          # optional: part of the Page name or its id
IG_HINT = S(os.environ.get("META_IG_HINT")) or "tokyo50398"
NEED = ["pages_show_list", "pages_read_engagement", "pages_manage_posts", "instagram_basic", "instagram_content_publish"]


def g(path, params=None, token=None):
    q = dict(params or {}); q["access_token"] = token or TOKEN
    code, txt = _req(GRAPH + "/" + path.lstrip("/") + "?" + urllib.parse.urlencode(q), "GET", {})
    try:
        body = json.loads(txt)
    except ValueError:
        body = {"raw": txt[:200]}
    if code != 200:
        err = (body.get("error") or {}) if isinstance(body, dict) else {}
        raise RuntimeError("Graph %s -> HTTP %d: %s" % (path.split("?")[0], code, S(err.get("message")) or txt[:200]))
    return body


def vault_put(name, value):
    if DRY_RUN:
        log("  [dry-run] would store %s in Supabase Vault" % name); return
    h = {"apikey": SB_KEY, "Authorization": "Bearer " + SB_KEY, "Content-Type": "application/json"}
    code, txt = _req(SUPABASE_URL + "/rest/v1/rpc/meta_vault_put", "POST", h, {"p_name": name, "p_secret": value})
    if code >= 300:
        raise RuntimeError("vault put %s -> HTTP %d: %s" % (name, code, txt[:200]))
    log("  stored %s in Supabase Vault" % name)


def finish(verdict, payload, bad=True):
    put_state("t2-meta", verdict, payload, needs_action="yes" if bad else "no", writer="gh:meta-auth")
    log("meta-auth: %s" % verdict)
    if bad and not DRY_RUN:
        sys.exit(1)


def main():
    if not TOKEN:
        return finish("META-NO-TOKEN", {"fix": "أضف سر المستودع META_USER_TOKEN (توكن المستخدم الطويل من تطبيق Meta)"})
    me = g("me", {"fields": "id,name"})
    log("user: %s (%s)" % (S(me.get("name")), S(me.get("id"))))
    perms = {S(p.get("permission")): S(p.get("status")) for p in (g("me/permissions").get("data") or [])}
    granted = sorted(k for k, v in perms.items() if v == "granted")
    missing = [p for p in NEED if perms.get(p) != "granted"]
    log("permissions granted: %s" % ", ".join(granted))
    if missing:
        log("permissions MISSING: %s" % ", ".join(missing))
    # how long the User token lives (a short-lived one would give a Page token that dies in about an hour)
    dbg = (g("debug_token", {"input_token": TOKEN}).get("data") or {})
    exp = int(dbg.get("expires_at") or 0)
    hours_left = None if exp == 0 else round((exp - time.time()) / 3600, 1)
    log("user token: %s" % ("never expires" if exp == 0 else "expires in %s h" % hours_left))
    pages = g("me/accounts", {"fields": "id,name,access_token,tasks,instagram_business_account{id,username}", "limit": "50"}).get("data") or []
    log("pages: %s" % "; ".join("%s (%s)%s" % (S(p.get("name")), S(p.get("id")),
        " + IG @%s" % S((p.get("instagram_business_account") or {}).get("username")) if p.get("instagram_business_account") else "") for p in pages))
    pick = None
    if PAGE_HINT:
        pick = next((p for p in pages if PAGE_HINT in (S(p.get("id")), ) or PAGE_HINT.lower() in S(p.get("name")).lower()), None)
    if not pick:
        pick = next((p for p in pages if S((p.get("instagram_business_account") or {}).get("username")).lower() == IG_HINT.lower()), None)
    if not pick:
        named = [p for p in pages if re.search(r"tokyo|طوكيو|توكيو", S(p.get("name")), re.I)]
        pick = named[0] if len(named) == 1 else None
    if not pick and len(pages) == 1:
        pick = pages[0]
    base = {"user": S(me.get("name")), "granted": granted, "missing": missing,
            "user_token_hours_left": hours_left, "pages": [S(p.get("name")) for p in pages]}
    if not pick:
        return finish("META-NO-PAGE", dict(base, fix="ما لقيت صفحة تيوكيو بين الصفحات اللي سمحت لها في نافذة الدخول — أعد Generate Token واختر الصفحة"))
    ig = pick.get("instagram_business_account") or {}
    ptoken = S(pick.get("access_token"))
    pdbg = (g("debug_token", {"input_token": ptoken}).get("data") or {})
    pexp = int(pdbg.get("expires_at") or 0)
    out = dict(base, page_id=S(pick.get("id")), page_name=S(pick.get("name")), page_tasks=pick.get("tasks") or [],
               ig_id=S(ig.get("id")), ig_username=S(ig.get("username")),
               page_token_expires=("never" if pexp == 0 else "in %s h" % round((pexp - time.time()) / 3600, 1)),
               source="graph.facebook.com v25.0", runner="github-actions meta_auth.py (round 43)")
    log("page: %s (%s) · instagram: %s · page token %s" % (out["page_name"], out["page_id"],
        ("@" + out["ig_username"]) if out["ig_id"] else "NOT LINKED", out["page_token_expires"]))
    if pexp != 0:
        return finish("META-TOKEN-SHORT", dict(out, fix="التوكن قصير — افتح Access Token Debugger واضغط Extend Access Token ثم حدّث META_USER_TOKEN"))
    if missing:
        return finish("META-PERMS-MISSING", dict(out, fix="ناقص صلاحيات: " + ", ".join(missing) + " — أعد Generate Token مع إضافتها"))
    vault_put("meta_page_token", ptoken)
    vault_put("meta_page_id", out["page_id"])
    if out["ig_id"]:
        vault_put("meta_ig_id", out["ig_id"])
    if not out["ig_id"]:
        # Facebook is complete on its own; Instagram waits until the account is linked to the Page (2026-10-10: the
        # link was refused by a temporary Instagram action block), so this is not an alarm
        return finish("META-FB-READY", dict(out, note="فيسبوك جاهز؛ انستقرام ينتظر ربط الحساب بصفحة " + out["page_name"]), bad=False)
    finish("META-READY", out, bad=False)


if __name__ == "__main__":
    log("meta_auth dry_run=%s" % DRY_RUN)
    main()
