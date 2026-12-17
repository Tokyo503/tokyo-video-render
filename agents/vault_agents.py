# -*- coding: utf-8 -*-
"""Tokyo 503 — stage 5: Obsidian vault agents on Actions.

Port of the n8n workflows «مدخل Obsidian» (aB18prdLUT2GW2m6) and «ملاحظات الفيديوهات» (H5ivikx5l6y4adWW).
JOB=inbox   : vault/00-Inbox notes with `type: idea` become Idea slots in Supabase (updated_by gh:inbox),
              then each note is stamped `status: processed` + slot id — one commit.
JOB=notes   : every published video without a note gets vault/40-Content/Generated/<slot>.md (max 20).
JOB=refresh : Sunday — rewrite the notes of everything published in the last 60 days with fresh metrics (max 60).
JOB=all     : inbox then notes (used for dry runs).
Vault access: deploy key VAULT_DEPLOY_KEY (write, the vault repo only). Paths are limited to the same
allowlist as the n8n Obsidian writer v2. DRY_RUN=1 (default) prints the plan and writes nothing.
"""
import datetime as dt, json, os, re, subprocess, tempfile, urllib.parse
from common import sb, get_slots, add_history, S, log, DRY_RUN, _avoid_sync_window

# The vault is moving from Tokyo503/Tokyo503 (which becomes the public profile README repo) to the private
# Tokyo503/tokyo503-vault. The deploy key moves with the renamed repo, so try the new name first and fall back
# to the old one while the rename has not happened yet. VAULT_REPO pins one name if ever needed.
VAULT_REPOS = [r for r in [os.environ.get("VAULT_REPO", "").strip()] if r] or ["Tokyo503/tokyo503-vault", "Tokyo503/Tokyo503"]
VAULT_SSH_URLS = ["git@github.com:%s.git" % r for r in VAULT_REPOS]
VAULT_SSH = VAULT_SSH_URLS[0]
ALLOW = ["vault/90-Logs/Automation/", "vault/90-Logs/Reports/", "vault/90-Logs/Metrics/", "vault/00-Inbox/",
         "vault/40-Content/Generated/", "vault/_system/processed/", "vault/00-Dashboard/Tokyo503-Known-Issues.md"]
RIYADH = dt.timezone(dt.timedelta(hours=3))
now_r = lambda: dt.datetime.now(RIYADH)


class Vault:
    def __init__(self):
        key = os.environ.get("VAULT_DEPLOY_KEY", "")
        if not key.strip():
            raise RuntimeError("VAULT_DEPLOY_KEY missing")
        tmp = tempfile.mkdtemp(prefix="vault-")
        kp = os.path.join(tmp, "id_vault")
        with open(kp, "w") as f:
            f.write(key.strip() + "\n")
        os.chmod(kp, 0o600)
        self.env = dict(os.environ, GIT_SSH_COMMAND="ssh -i %s -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new" % kp)
        self.dir = os.path.join(tmp, "repo")
        last = None
        for url in VAULT_SSH_URLS:
            try:
                self.git("clone", "--depth", "1", "--branch", "main", url, self.dir, cwd=tmp)
                log("vault: using %s" % url)
                break
            except RuntimeError as e:
                last = e
                log("vault: %s not reachable, trying the next name" % url)
        else:
            raise last
        self.git("config", "user.name", "Tokyo503 agents")
        self.git("config", "user.email", "tokyo503-agents@users.noreply.github.com")
        self.staged, self.msgs = [], []
        log("vault: cloned main @ %s" % self.git("rev-parse", "--short", "HEAD").strip())

    def git(self, *args, cwd=None):
        r = subprocess.run(("git",) + args, cwd=cwd or self.dir, env=self.env, capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError("git %s failed: %s" % (args[0], (r.stderr or r.stdout)[-400:]))
        return r.stdout

    def abs(self, rel): return os.path.join(self.dir, rel)
    def exists(self, rel): return os.path.isfile(self.abs(rel))

    def read(self, rel):
        with open(self.abs(rel), encoding="utf-8") as f:
            return f.read()

    def listdir(self, rel):
        p = self.abs(rel)
        return sorted(os.listdir(p)) if os.path.isdir(p) else []

    def put(self, rel, content, msg):
        rel = S(rel)
        if not rel or not any(rel == a or rel.startswith(a) for a in ALLOW):
            raise RuntimeError("path outside the allowlist: " + rel)
        if ".." in rel or not rel.endswith(".md"):
            raise RuntimeError("bad path: " + rel)
        if len(content.strip()) < 20:
            raise RuntimeError("empty content: " + rel)
        os.makedirs(os.path.dirname(self.abs(rel)), exist_ok=True)
        with open(self.abs(rel), "w", encoding="utf-8") as f:
            f.write(content)
        self.staged.append(rel); self.msgs.append(msg)

    def commit_push(self):
        if not self.staged:
            return None
        self.git("add", "--", *self.staged)
        changed = [l for l in self.git("status", "--porcelain", "--", *self.staged).splitlines() if l.strip()]
        if not changed:
            log("vault: nothing changed"); return None
        m = self.msgs
        message = m[0] if len(m) == 1 else "[gh] %d files: %s%s" % (
            len(m), " · ".join(x.replace("[gh] ", "") for x in m[:5]), " …" if len(m) > 5 else "")
        if DRY_RUN:
            log("  [dry-run] would commit %d changed file(s): %s" % (len(changed), message)); return "dry-run"
        self.git("commit", "-q", "-m", message)
        for attempt in range(3):
            try:
                self.git("push", "-q", "origin", "HEAD:main"); break
            except RuntimeError:
                if attempt == 2: raise
                self.git("fetch", "-q", "--depth", "50", "origin", "main"); self.git("rebase", "-q", "origin/main")
        sha = self.git("rev-parse", "--short", "HEAD").strip()
        log("vault: pushed %s (%d file(s))" % (sha, len(changed)))
        return sha


# ---------------- inbox: Obsidian idea → Idea slot ----------------
PILLAR = {"gaming": "Gaming", "anime": "Anime", "gardening": "Gardening", "ألعاب": "Gaming", "العاب": "Gaming",
          "أنمي": "Anime", "انمي": "Anime", "زراعة": "Gardening", "الزراعة": "Gardening"}
INBOX = "vault/00-Inbox"


def parse_note(text, name):
    text = text.replace("\r\n", "\n")
    m = re.match(r"^---\n([\s\S]*?)\n---\n?([\s\S]*)$", text)
    fm, body = {}, text
    if m:
        for l in m.group(1).split("\n"):
            k = re.match(r"^([A-Za-z_\u0600-\u06FF]+):\s*(.*)$", l)
            if k:
                fm[k.group(1).lower()] = re.sub(r"^[\"']|[\"']$", "", S(k.group(2)))
        body = m.group(2)
    typ = S(fm.get("type"))
    is_idea = bool(re.match(r"^idea$", typ, re.I)) or typ == "فكرة" or S(fm.get("النوع")) == "فكرة"
    st = S(fm.get("status"))
    if not is_idea or re.match(r"^processed$", st, re.I) or st in ("معالج", "معالجة"):
        return {"skip": "not-idea" if not is_idea else "processed"}
    lines = [l.strip() for l in body.split("\n") if l.strip()]
    heading = next((l for l in lines if l.startswith("#")), None)
    hook = S(fm.get("hook") or fm.get("الخطاف") or fm.get("الخطّاف")
             or (re.sub(r"^#+\s*", "", heading) if heading else (lines[0] if lines else re.sub(r"\.md$", "", name, flags=re.I))))[:200]
    if len(hook) < 8:
        return {"skip": "hook-too-short"}
    pk = S(fm.get("pillar") or fm.get("الركيزة"))
    pillar = PILLAR.get(pk.lower()) or PILLAR.get(pk) or "Gaming"
    platform = "YouTube" if re.search(r"youtube|يوتيوب", S(fm.get("platform") or fm.get("المنصة")), re.I) else "TikTok"
    brief = "\n".join(l for l in lines if l != heading)[:4000]
    return {"skip": None, "hook": hook, "pillar": pillar, "platform": platform, "brief": brief,
            "fm_lines": [l for l in m.group(1).split("\n") if not re.match(r"^status:", l)], "body": body}


def run_inbox(v):
    names = [n for n in v.listdir(INBOX) if n.lower().endswith(".md")]
    now = now_r()
    stamp, month, at = now.strftime("%Y-%m-%d-%H%M"), now.strftime("%Y-%m"), now.strftime("%Y-%m-%d %H:%M")
    ideas, skipped = [], {}
    for name in names:
        p = parse_note(v.read(INBOX + "/" + name), name)
        if p["skip"]:
            skipped[p["skip"]] = skipped.get(p["skip"], 0) + 1; continue
        p["path"] = INBOX + "/" + name
        ideas.append(p)
        if len(ideas) >= 10: break
    log("inbox: %d note(s), %d new idea(s), skipped %s" % (len(names), len(ideas), json.dumps(skipped, ensure_ascii=False)))
    rows, hist = [], []
    for n, p in enumerate(ideas, 1):
        prefix = "من Obsidian: " + p["path"] + "\n"
        existing = sb("GET", "slots?select=slot_id,hook&production_brief=like." +
                      urllib.parse.quote(prefix.replace("\n", "") + "*", safe="")) or []
        same = [e for e in existing if S(e.get("hook")) == p["hook"]]
        if same:
            p["slot"] = same[0]["slot_id"]
            log("  %s — already a slot (%s), stamping only" % (p["path"], p["slot"]))
        else:
            p["slot"] = "%s-%s-O%d" % (stamp, "YT" if p["platform"] == "YouTube" else "TT", n)
            rows.append({"slot_id": p["slot"], "status": "Idea", "pillar": p["pillar"], "platform": p["platform"],
                         "format": "short", "hook": p["hook"], "production_brief": prefix + "\n" + p["brief"],
                         "month": month, "owner": "unclaimed", "updated_by": "gh:inbox", "version": 1})
            hist.append({"slot_id": p["slot"], "status": "Idea", "changed_by": "gh:inbox",
                         "note": json.dumps({"from": p["path"]}, ensure_ascii=False)})
            log("  %s → %s [%s/%s] %s" % (p["path"], p["slot"], p["pillar"], p["platform"], p["hook"][:80]))
    if rows:
        if DRY_RUN:
            log("  [dry-run] would insert %d Idea slot(s)" % len(rows))
        else:
            _avoid_sync_window()
            sb("POST", "slots", body=rows, prefer="return=minimal")
            add_history(hist)
    for p in ideas:
        stamped = "---\n" + "\n".join(p["fm_lines"]) + '\nstatus: processed\nslot: "%s"\nprocessed_at: %s\n---\n' % (p["slot"], at) + p["body"]
        v.put(p["path"], stamped, "[gh] idea → slot " + p["slot"])
    v.commit_push()
    return len(rows)


# ---------------- notes: one Markdown note per published video ----------------
def fmt(x):
    if x is None or S(x) == "": return ""
    try:
        f = float(x)
    except (TypeError, ValueError):
        return ""
    return str(int(f)) if f == int(f) else str(f)


def voices():
    """Last voice per slot from the GitHub dispatcher/render notes (Supabase has no voice column)."""
    out = {}
    try:
        q = "slot_history?select=slot_id,note&or=(changed_by.eq.gh:dispatch,changed_by.like.gh:render*)&order=changed_at.asc&limit=10000"
        for h in sb("GET", q) or []:
            try:
                o = json.loads(h.get("note") or "{}")
            except Exception:
                continue
            if isinstance(o, dict) and S(o.get("voice")):
                out[S(h.get("slot_id"))] = S(o.get("voice"))
    except Exception as e:
        log("  voices unavailable: %s" % e)
    return out


def build_note(r, voice, as_of):
    t = lambda k: S(r.get(k))
    title = t("title_seo") or t("hook")
    fm = ["---", "type: video", 'slot: "%s"' % t("slot_id"), 'title: "%s"' % title.replace('"', '\\"')[:120],
          "pillar: " + t("pillar"), "platform: " + t("platform"), "published: " + t("published_at")[:10],
          "youtube: " + t("published_url"), "tiktok: " + t("tiktok_url"), "facebook: " + t("fb_url"), "instagram: " + t("ig_url"),
          "voice: " + voice, "captions: " + t("caption_mode"), "visuals: " + t("visuals_mode"),
          "yt_views: " + fmt(r.get("views")), "yt_view_pct: " + fmt(r.get("yt_avg_view_pct")),
          "tt_views: " + fmt(r.get("tiktok_views")), "tt_hold3: " + fmt(r.get("tiktok_hold3")),
          "fb_views: " + fmt(r.get("fb_views")), "ig_views: " + fmt(r.get("ig_views")), "metrics_as_of: " + as_of,
          "tags: [tokyo503, video, " + t("pillar").lower() + "]", "---", ""]
    links = ["- يوتيوب: " + t("published_url")] + (["- تيك توك: " + t("tiktok_url")] if t("tiktok_url") else []) \
        + (["- فيسبوك: " + t("fb_url")] if t("fb_url") else []) + (["- انستقرام: " + t("ig_url")] if t("ig_url") else []) + (["- ملف الرندر: " + t("video_url")] if t("video_url") else [])
    body = "# %s\n\n## الخطّاف\n%s\n\n## السكربت\n%s\n\n## الكابشن\n%s\n\n## الهاشتاقات\n%s\n\n## الروابط\n%s\n" % (
        title[:120], t("hook"), t("script"), t("caption"), t("hashtags"), "\n".join(links))
    return "\n".join(fm) + body


def run_notes(v, refresh):
    rows = [r for r in get_slots() if S(r.get("status")) == "Published" and S(r.get("published_url"))]
    cut = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=60)).isoformat()
    path = lambda r: "vault/40-Content/Generated/%s.md" % S(r["slot_id"])
    if refresh:
        pick = [r for r in rows if S(r.get("published_at")) > cut]
    else:
        pick = [r for r in rows if not v.exists(path(r))]
    pick.sort(key=lambda r: S(r.get("published_at")), reverse=True)
    pick = pick[:60 if refresh else 20]
    log("notes (%s): %d published, %d to write" % ("refresh" if refresh else "new", len(rows), len(pick)))
    vs, as_of = voices(), now_r().strftime("%Y-%m-%d")
    for r in pick:
        v.put(path(r), build_note(r, vs.get(S(r["slot_id"]), ""), as_of),
              ("[gh] metrics refresh " if refresh else "[gh] video note ") + S(r["slot_id"]))
    v.commit_push()
    return len(pick)


# ---------------- daily: one-page status note (round 28 #8) ----------------
def run_daily(v):
    """Round 28 #8: 14:45 Riyadh — one Arabic page with today's render, publishing, alerts and whatever a guard flagged,
    readable on the phone without asking. Read-only on Supabase; writes vault/90-Logs/Reports/<date>-daily.md."""
    now = now_r()
    d = now.strftime("%Y-%m-%d")
    start = dt.datetime(now.year, now.month, now.day, tzinfo=RIYADH).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    q = lambda s: urllib.parse.quote(s, safe="")
    hist = sb("GET", "slot_history?select=slot_id,status,changed_by,changed_at&changed_at=gte.%s&order=changed_at.asc&limit=2000"
              % q(start)) or []
    slots = dict((S(r.get("slot_id")), r) for r in get_slots())
    ar = {"Gaming": "ألعاب", "Anime": "أنمي", "Gardening": "زراعة"}

    def name(sid):
        r = slots.get(sid) or {}
        return "%s — %s" % (ar.get(S(r.get("pillar")), S(r.get("pillar")) or "؟"), (S(r.get("title_seo")) or S(r.get("hook")))[:70] or sid)

    L = ["---", "type: daily-status", "date: %s" % d, "source: github-actions agents/vault_agents.py (round 28 #8)",
         "tags: [tokyo503, daily]", "---", "", "# حالة اليوم — %s" % d, "", "_كُتبت %s بتوقيت الرياض._" % now.strftime("%H:%M"), "",
         "## الرندر", ""]
    disp = {S(h.get("slot_id")) for h in hist if S(h.get("changed_by")) == "gh:dispatch"}
    last = {}
    for h in hist:
        if S(h.get("changed_by")).startswith("gh:render"):
            last[S(h.get("slot_id"))] = h
    if not disp and not last:
        L.append("- ما انرسل شي للرندر اليوم.")
    else:
        L.append("- انرسل للرندر: %d · رجعت نتيجته: %d" % (len(disp), len(last)))
        for sid, h in sorted(last.items()):
            r = slots.get(sid) or {}
            extra = " · ".join(x for x in (S(r.get("visuals_mode")), S(r.get("voice")),
                                           ("%s ث" % S(r.get("duration_sec"))) if S(r.get("duration_sec")) else "") if x)
            L.append("- %s: **%s**%s" % (name(sid), S(h.get("status")), (" (%s)" % extra) if extra else ""))
    L += ["", "## النشر", ""]
    pub = [S(h.get("slot_id")) for h in hist if S(h.get("changed_by")) == "gh:publish" and S(h.get("status")) == "Published"]
    if not pub:
        L.append("- ما انتشر شي للحين اليوم.")
    for sid in pub:
        L.append("- %s %s" % (name(sid), S((slots.get(sid) or {}).get("published_url"))))
    # round 30 #6: yesterday's videos with their first-day numbers (YouTube views 10:40 daily, TikTok 06:30/22:00)
    L += ["", "## فيديوهات أمس (أول 24 ساعة)", ""]
    y0 = (dt.datetime(now.year, now.month, now.day, tzinfo=RIYADH) - dt.timedelta(days=1)).astimezone(dt.timezone.utc)
    try:
        yh = sb("GET", "slot_history?select=slot_id&changed_by=eq.gh:publish&status=eq.Published&changed_at=gte.%s&changed_at=lt.%s"
                "&order=changed_at.asc" % (q(y0.strftime("%Y-%m-%dT%H:%M:%SZ")), q(start))) or []
    except Exception as e:  # noqa: BLE001
        yh = []
        L.append("- تعذّرت قراءة نشر أمس: %s" % S(e)[:120])
    ys = []
    for h in yh:
        if S(h.get("slot_id")) not in ys:
            ys.append(S(h.get("slot_id")))
    if not ys:
        L.append("- ما انتشر شي أمس.")

    def num_of(r, k, pct=False):
        try:
            v = float(S(r.get(k)))
            return "%d٪" % round(v * 100) if pct else "%d" % v
        except ValueError:
            return "—"
    for sid in ys:
        r = slots.get(sid) or {}
        L.append("- %s · يوتيوب %s · تيك توك %s · أول 3 ث %s · فيسبوك %s · انستقرام %s" % (name(sid), num_of(r, "views"), num_of(r, "tiktok_views"),
                                                              num_of(r, "tiktok_hold3", pct=True), num_of(r, "fb_views"), num_of(r, "ig_views")))   # round 32 #7
    L += ["", "## التنبيهات", ""]
    try:
        al = sb("GET", "alerts?select=at,title&kind=eq.alert&at=gte.%s&order=at.asc&limit=50" % q(start)) or []
        if not al:
            L.append("- ولا تنبيه اليوم.")
        for a in al:
            t = dt.datetime.fromisoformat(S(a.get("at")).replace("Z", "+00:00")).astimezone(RIYADH)
            L.append("- %s %s" % (t.strftime("%H:%M"), S(a.get("title"))[:120]))
    except Exception as e:  # noqa: BLE001
        L.append("- تعذّرت قراءة التنبيهات: %s" % S(e)[:120])
    L += ["", "## يحتاج انتباه (حسب الحرّاس)", ""]
    by = {}
    try:
        ops = sb("GET", "ops_state?select=state_key,verdict,needs_action,checked_at,payload&order=state_key.asc&limit=1000") or []
        by = dict((S(o.get("state_key")), o) for o in ops)
        flagged = [o for o in ops if S(o.get("needs_action")) == "yes"]
        if not flagged:
            L.append("- ولا شي.")
        for o in flagged:
            L.append("- %s: %s (%s)" % (S(o.get("state_key")), S(o.get("verdict")), S(o.get("checked_at"))))
    except Exception as e:  # noqa: BLE001
        L.append("- تعذّرت قراءة حالة الحرّاس: %s" % S(e)[:120])
    L += ["", "## المخزون والرصيد", ""]
    for key, label in (("t2-pubplan", "خطة النشر"), ("t2-ideapool", "الأفكار"), ("t2-runway", "السكربتات المعتمدة"), ("t2-gemini-budget", "Gemini")):
        o = by.get(key)
        if not o:
            continue
        try:
            p = json.loads(S(o.get("payload")) or "{}")
        except ValueError:
            p = {}
        p = p if isinstance(p, dict) else {}
        L.append("- %s: %s" % (label, S(p.get("note") or p.get("summary") or o.get("verdict"))[:220]))
    rel = "vault/90-Logs/Reports/%s-daily.md" % d
    log("daily: %s (%d lines)" % (rel, len(L)))
    if DRY_RUN:
        log("\n".join(L))
    v.put(rel, "\n".join(L) + "\n", "[gh] daily status " + d)
    v.commit_push()


if __name__ == "__main__":
    job = S(os.environ.get("JOB")) or "all"
    log("agent-vault job=%s dry_run=%s" % (job, DRY_RUN))
    if job == "state":   # self-test of the ops_state bridge (agents/state.py); needs no vault access
        import state
        state.selftest()
        raise SystemExit(0)
    v = Vault()
    if job in ("inbox", "all"):
        run_inbox(v)
    if job in ("notes", "all"):
        v.staged, v.msgs = [], []
        run_notes(v, refresh=False)
    if job == "refresh":
        run_notes(v, refresh=True)
    if job == "daily":   # round 28 #8: 14:45 Riyadh status page
        run_daily(v)
