#!/usr/bin/env python3
"""Tokyo 503 free cloud runner (2026-12-17): runs the fleet's own workflow files with nektos/act (MIT) while GitHub
Actions is not available (billing lock, minutes used up).

Work comes from the Supabase table act_queue (ops/act-runner/act_queue.sql):
  * every clock_fire() (58 pg_cron jobs) is copied there by a trigger while clock_config act_runner = '1';
  * agents on this runner run with ACT_QUEUE=1, so their GitHub dispatch calls (render, n8n-alert, ...) land there too;
  * the 3 cron lines inside workflow files are added here, once per minute, with a dedupe key.
Oracle (ACT_MIN_AGE=0) is the primary; the Hugging Face Space (ACT_MIN_AGE=180) only takes rows the primary left for
3 minutes. Nothing runs unless clock_config act_runner = '1' (off by default).

Config (environment):
  ACT_HOST          name written into act_queue.claimed_by (oracle / hf)
  ACT_MIN_AGE       seconds a row must wait before this host may take it (0 primary, 180 backup)
  ACT_MAX_PARALLEL  runs at once (default 3)
  ACT_REPO_DIR      local checkout of Tokyo503/tokyo-video-render, refreshed before each run
  ACT_SECRET_FILE   KEY=VALUE file with the repository secrets (+ GITHUB_TOKEN); chmod 600, never in git
  ACT_VAR_FILE      KEY=VALUE file with the repository variables
  ACT_PING_URL      optional: URL the primary opens every 6 h so the backup Space never falls asleep
  ACT_PING_TOKEN    optional: Hugging Face read token for that URL (the Space is private)
  ACT_HTTP_PORT     optional: answer health checks on this port (the Space needs 7860)
  --from-env        build the secret / variable files from this process's environment (Hugging Face Space secrets)
"""
import glob, json, os, re, shutil, socket, subprocess, sys, threading, time, urllib.error, urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

import yaml

HOST = os.environ.get("ACT_HOST", "oracle")
MIN_AGE = int(os.environ.get("ACT_MIN_AGE", "0"))
MAX_PAR = int(os.environ.get("ACT_MAX_PARALLEL", "3"))
REPO_DIR = os.environ.get("ACT_REPO_DIR", "/opt/tokyo-act/repo")
SECRET_FILE = os.environ.get("ACT_SECRET_FILE", "/etc/tokyo-act/secrets.env")
VAR_FILE = os.environ.get("ACT_VAR_FILE", "/etc/tokyo-act/vars.env")
WORK = os.environ.get("ACT_WORK_DIR", "/var/tmp/tokyo-act")
PING_URL = os.environ.get("ACT_PING_URL", "")
SB_URL = os.environ.get("ACT_SUPABASE_URL", "https://ghornzlhvqnzbijagvwy.supabase.co")
REPO_URL = "https://github.com/Tokyo503/tokyo-video-render.git"
ACT = os.environ.get("ACT_BIN", "act")
RUN_TIMEOUT = 6 * 3600
LABELS = ["ubuntu-latest", "ubuntu-slim", "ubuntu-24.04", "self-hosted"]

state = {"started": time.time(), "running": {}, "done": 0, "last_error": ""}
repo_lock = threading.Lock()   # parallel runs share one checkout: refresh and clone one at a time


def log(msg):
    print("%s [%s] %s" % (datetime.now(timezone.utc).strftime("%H:%M:%S"), HOST, msg), flush=True)


def read_env_file(path):
    out = {}
    try:
        for line in open(path, encoding="utf-8"):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    except FileNotFoundError:
        pass
    return out


def sb(method, path, body=None, prefer=None):
    key = read_env_file(SECRET_FILE).get("SUPABASE_SERVICE_KEY", "")
    if not key:
        raise RuntimeError("SUPABASE_SERVICE_KEY missing in %s" % SECRET_FILE)
    h = {"apikey": key, "Authorization": "Bearer " + key, "Content-Type": "application/json"}
    if prefer:
        h["Prefer"] = prefer
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(SB_URL + "/rest/v1/" + path, data=data, method=method, headers=h)
    with urllib.request.urlopen(req, timeout=30) as r:
        txt = r.read().decode("utf-8", "replace")
    return json.loads(txt) if txt.strip() else None


def enabled():
    rows = sb("GET", "clock_config?select=value&key=eq.act_runner") or []
    return bool(rows) and rows[0].get("value") == "1"


# ---- the 3 cron lines that live inside workflow files ----
def _field(spec, val, lo, hi):
    for part in spec.split(","):
        step = 1
        if "/" in part:
            part, s = part.split("/", 1)
            step = int(s)
        if part == "*":
            a, b = lo, hi
        elif "-" in part:
            a, b = (int(x) for x in part.split("-", 1))
        else:
            a = int(part)
            b = hi if step > 1 else a
        if a <= val <= b and (val - a) % step == 0:
            return True
    return False


def cron_match(expr, t):
    m, h, dom, mon, dow = expr.split()
    day_ok_dom = _field(dom, t.day, 1, 31)
    wd = (t.weekday() + 1) % 7
    day_ok_dow = _field(dow, wd, 0, 6) or (wd == 0 and _field(dow, 7, 0, 7))
    day = (day_ok_dom or day_ok_dow) if (dom != "*" and dow != "*") else (day_ok_dom and day_ok_dow)
    return _field(m, t.minute, 0, 59) and _field(h, t.hour, 0, 23) and _field(mon, t.month, 1, 12) and day


def workflows():
    out = {}
    for f in sorted(glob.glob(os.path.join(REPO_DIR, ".github/workflows/*.yml"))):
        try:
            d = yaml.safe_load(open(f, encoding="utf-8")) or {}
        except Exception as e:
            log("skip %s: %s" % (os.path.basename(f), e))
            continue
        on = d.get(True, d.get("on")) or {}
        out[os.path.basename(f)] = on if isinstance(on, dict) else {k: None for k in (on if isinstance(on, list) else [on])}
    return out


def enqueue_schedules(t):
    for wf, on in workflows().items():
        for item in (on.get("schedule") or []):
            cron = item.get("cron", "")
            if cron and cron_match(cron, t):
                row = {"source": "cron", "event": "schedule", "workflow": wf, "payload": {"schedule": cron},
                       "dedupe": "cron:%s:%s:%s" % (wf, cron, t.strftime("%Y%m%d%H%M"))}
                sb("POST", "act_queue?on_conflict=dedupe", row, prefer="resolution=ignore-duplicates,return=minimal")
                log("cron %s (%s) queued" % (wf, cron))


# ---- running one queue row ----
def free_port():
    with socket.socket() as so:
        so.bind(("127.0.0.1", 0))
        return so.getsockname()[1]


def refresh_repo():
    with repo_lock:
        _refresh_repo()


def _refresh_repo():
    if not os.path.isdir(os.path.join(REPO_DIR, ".git")):
        subprocess.run(["git", "clone", "-q", "--depth", "1", REPO_URL, REPO_DIR], check=True)
    try:   # a network blip keeps the last good checkout instead of failing the run
        subprocess.run(["git", "-C", REPO_DIR, "fetch", "-q", "--depth", "1", "origin", "main"], check=True, timeout=120)
        subprocess.run(["git", "-C", REPO_DIR, "reset", "-q", "--hard", "FETCH_HEAD"], check=True)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
        log("repo refresh failed, using the current checkout: %s" % e)


def targets(row):
    """[(workflow file, act event, event json)] for one queue row."""
    ev, p = row["event"], row.get("payload") or {}
    if ev == "workflow_dispatch":
        return [(row["workflow"], ev, {"inputs": p.get("inputs") or {}, "ref": "refs/heads/main"})]
    if ev == "schedule":
        return [(row["workflow"], ev, {"schedule": p.get("schedule", "")})]
    out = []
    for wf, on in workflows().items():   # repository_dispatch: every workflow listening for this type
        if "repository_dispatch" in on:
            types = (on.get("repository_dispatch") or {}).get("types")
            if not types or p.get("action") in types:
                out.append((wf, ev, {"action": p.get("action"), "client_payload": p.get("client_payload") or {}}))
    return out


def run_one(wf, event, payload, tag):
    run_dir = os.path.join(WORK, "runs", tag)
    shutil.rmtree(run_dir, ignore_errors=True)
    with repo_lock:
        subprocess.run(["git", "clone", "-q", "--depth", "1", "file://" + REPO_DIR, run_dir], check=True)
    subprocess.run(["git", "-C", run_dir, "remote", "set-url", "origin", REPO_URL], check=True)
    ev_file = os.path.join(WORK, "runs", tag + ".event.json")
    json.dump(payload, open(ev_file, "w"))
    cmd = [ACT, event, "-W", ".github/workflows/" + wf, "-e", ev_file,
           "--secret-file", SECRET_FILE, "--var-file", VAR_FILE,
           "--env", "ACT_QUEUE=1", "--env", "PIP_BREAK_SYSTEM_PACKAGES=1",
           "--artifact-server-path", os.path.join(WORK, "artifacts", tag),
           "--artifact-server-port", str(free_port())]   # parallel runs: one artifact server each
    for label in LABELS:
        cmd += ["-P", label + "=-self-hosted"]
    log_path = os.path.join(WORK, "logs", "%s.log" % tag)
    with open(log_path, "w") as lf:
        try:
            rc = subprocess.run(cmd, cwd=run_dir, stdout=lf, stderr=subprocess.STDOUT, timeout=RUN_TIMEOUT).returncode
        except subprocess.TimeoutExpired:
            rc = 124
    shutil.rmtree(run_dir, ignore_errors=True)
    shutil.rmtree(os.path.join(WORK, "artifacts", tag), ignore_errors=True)
    os.remove(ev_file)
    lines = open(log_path, errors="replace").read().splitlines()
    tail = [l.strip() for l in lines if "Job succeeded" in l or "Job failed" in l or l.startswith("Error:")]
    note = "%s rc=%d %s" % (wf, rc, " | ".join(tail[-3:]))
    if rc != 0:
        note += " || " + failure_excerpt(lines)
    return rc, note


def _secret_values():
    vals = []
    try:
        for line in open(SECRET_FILE, errors="replace"):
            v = line.partition("=")[2].strip().strip('"')
            if len(v) >= 4:
                vals.append(v)
    except OSError:
        pass
    return sorted(vals, key=len, reverse=True)


def failure_excerpt(lines, keep=20, limit=3000):
    """The failed step(s) and the output lines just before the first failure, so a failed run can be
    diagnosed from act_queue.note alone. act already masks secrets as ***; every secret value is also
    blanked here as a second guard."""
    def short(l):   # drop the "[workflow/job]" prefix and cap each line, so the excerpt fits act_finish's 4000 chars
        l = l.strip()
        if l.startswith("[") and "]" in l:
            l = l.split("]", 1)[1].strip()
        return l[:220]
    failed = [short(l) for l in lines if "Failure - " in l]
    first = next((i for i, l in enumerate(lines) if "Failure - " in l), len(lines))
    before = [short(l) for l in lines[max(0, first - keep):first] if l.strip()]
    head = "failed: %s | last output: " % ("; ".join(failed[:3]) or "-")
    body = " / ".join(before)
    for v in _secret_values():
        head, body = head.replace(v, "***"), body.replace(v, "***")
    return head[:600] + body[-(limit - min(len(head), 600)):]   # keep the lines nearest the failure


def handle(row, slots):
    rid = row["id"]
    state["running"][rid] = row.get("workflow") or (row.get("payload") or {}).get("action")
    rc_all, notes = 0, []
    try:
        refresh_repo()
        jobs = targets(row)
        if not jobs:
            rc_all, notes = 3, ["no workflow for %s %s" % (row["event"], row.get("payload"))]
        for i, (wf, event, payload) in enumerate(jobs):
            log("run #%d %s %s" % (rid, event, wf))
            rc, note = run_one(wf, event, payload, "%d-%d-%s" % (rid, i, wf.replace(".yml", "")))
            rc_all = rc_all or rc
            notes.append(note)
            log("done #%d %s" % (rid, note))
    except Exception as e:
        rc_all, notes = 2, ["runner error: %s" % e]
        log(notes[0])
    try:
        sb("POST", "rpc/act_finish", {"p_id": rid, "p_rc": rc_all, "p_note": HOST + ": " + " || ".join(notes)})
    except Exception as e:
        log("act_finish #%d failed: %s" % (rid, e))
    state["running"].pop(rid, None)
    state["done"] += 1
    slots.release()


# ---- helpers for the Space ----
def files_from_env():
    """Hugging Face Space: secrets arrive as environment variables; write them to the files act reads."""
    names_s, names_v = set(["GITHUB_TOKEN"]), set()
    for f in glob.glob(os.path.join(REPO_DIR, ".github/workflows/*.yml")):
        txt = open(f, encoding="utf-8").read()
        names_s |= set(re.findall(r"secrets\.([A-Z0-9_]+)", txt))
        names_v |= set(re.findall(r"vars\.([A-Z0-9_]+)", txt))
    for path, names in ((SECRET_FILE, names_s), (VAR_FILE, names_v - {"RUNNER", "LIGHT_RUNNER"})):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            for n in sorted(names):
                if os.environ.get(n):
                    fh.write("%s=%s\n" % (n, os.environ[n]))


def install_pip_lock():
    """2026-12-17: parallel runs share one system site-packages; put pip-lock-shim (one pip install at a time) in the
    bin next to act, which is first on PATH. Done here so a Space restart picks it up without a new app.py."""
    if not os.path.isabs(ACT):
        return
    src = os.path.join(REPO_DIR, "ops/act-runner/pip-lock-shim")
    for name in ("pip", "pip3", "python3"):
        dst = os.path.join(os.path.dirname(ACT), name)
        shutil.copy(src, dst)
        os.chmod(dst, 0o755)


class Health(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"host": HOST, "up_s": int(time.time() - state["started"]), "running": state["running"],
                           "done": state["done"], "last_error": state["last_error"]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def main():
    for d in ("runs", "logs", "artifacts"):
        os.makedirs(os.path.join(WORK, d), exist_ok=True)
    refresh_repo()
    if "--from-env" in sys.argv:
        files_from_env()
        install_pip_lock()
    if os.environ.get("ACT_HTTP_PORT"):
        srv = HTTPServer(("0.0.0.0", int(os.environ["ACT_HTTP_PORT"])), Health)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    log("started: min_age=%ds parallel=%d repo=%s" % (MIN_AGE, MAX_PAR, REPO_DIR))
    slots = threading.Semaphore(MAX_PAR)
    last_minute, last_ping, was_on = None, 0, None
    while True:
        try:
            on = enabled()
            if on != was_on:
                log("act_runner switch is %s" % ("ON" if on else "off (idle)"))
                was_on = on
            now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
            if on and now != last_minute:
                last_minute = now
                enqueue_schedules(now)
            while on and slots.acquire(blocking=False):
                rows = sb("POST", "rpc/act_claim", {"p_host": HOST, "p_min_age_sec": MIN_AGE}) or []
                if not rows:
                    slots.release()
                    break
                threading.Thread(target=handle, args=(rows[0], slots), daemon=True).start()
            if PING_URL and time.time() - last_ping > 6 * 3600:
                last_ping = time.time()
                try:
                    tok = os.environ.get("ACT_PING_TOKEN", "")
                    req = urllib.request.Request(PING_URL, headers={"Authorization": "Bearer " + tok} if tok else {})
                    urllib.request.urlopen(req, timeout=30).read(100)
                except Exception as e:
                    log("ping backup failed: %s" % e)
            for f in glob.glob(os.path.join(WORK, "logs", "*.log")):   # keep 7 days of run logs
                if time.time() - os.path.getmtime(f) > 7 * 86400:
                    os.remove(f)
        except Exception as e:
            state["last_error"] = "%s %s" % (datetime.now(timezone.utc).isoformat()[:19], e)
            log("loop error: %s" % e)
        time.sleep(15)


if __name__ == "__main__":
    main()
