# -*- coding: utf-8 -*-
"""Tokyo 503 — ops_state bridge for GitHub agents (stage 5).

The ops_state table lives in n8n. Every sync (every 2h at :50) uploads it whole to the private Supabase
Storage bucket `ops-state` as `_all.json`. GitHub agents read it here. Keys a GitHub agent owns are written
to `from-gh/<key>.json` — one file per key, so two agents never overwrite each other — and read_state()
overlays them on the mirror when they are newer. (Pulling from-gh/* back into n8n comes with the first
agent that writes a key there.) DRY_RUN=1 never writes.
"""
import datetime as dt, json, re
from common import SUPABASE_URL, SB_KEY, _req, S, log, DRY_RUN

BUCKET = "ops-state"
RIYADH = dt.timezone(dt.timedelta(hours=3))
FIELDS = ("verdict", "needs_action", "checked_at", "payload")


def _h(extra=None):
    if not SB_KEY:
        raise RuntimeError("SUPABASE_SERVICE_KEY missing")
    h = {"apikey": SB_KEY, "Authorization": "Bearer " + SB_KEY}
    h.update(extra or {})
    return h


def _get(path):
    code, txt = _req(SUPABASE_URL + "/storage/v1/object/" + BUCKET + "/" + path, "GET", _h())
    if code == 200:
        return json.loads(txt)
    if code in (400, 404) and "not" in txt.lower():   # Supabase answers 400 "Object not found" for a missing file
        return None
    raise RuntimeError("storage GET %s -> HTTP %d: %s" % (path, code, txt[:200]))


def _list(prefix):
    code, txt = _req(SUPABASE_URL + "/storage/v1/object/list/" + BUCKET, "POST",
                     _h({"Content-Type": "application/json"}), {"prefix": prefix, "limit": 1000, "offset": 0})
    if code != 200:
        raise RuntimeError("storage list %s -> HTTP %d: %s" % (prefix, code, txt[:200]))
    return json.loads(txt) or []


OVERLAY_WRITERS = ("gh:sql-", "claude:")   # rows written straight into the SQL table, never mirrored from a file


def sql_read_on(env=None):
    """2026-12-04: STATE_SQL_READ (repository variable) - unset/1 = read the mirrored SQL table first, 0 = rollback."""
    import os
    return S((env if env is not None else os.environ).get("STATE_SQL_READ")) != "0"


def _sql_mirror_rows(env=None):
    """{state_key: row} from public.ops_state, or {} (then every key is read from its file, as before).

    Every put_state() writes the file and then mirrors the same body into the SQL table (_mirror). Reading ~120 files one
    by one took 45-80 s at the start of every guard / heartbeat run, so most of each run's billed minutes went on it."""
    if not sql_read_on(env):
        return {}
    try:
        code, txt = _req(SUPABASE_URL + "/rest/v1/ops_state?select=state_key,verdict,needs_action,checked_at,payload,writer,updated_at",
                         "GET", _h())
        if code != 200:
            log("  read_state: SQL mirror skipped (HTTP %d), reading files" % code)
            return {}
        return {S(r.get("state_key")): r for r in (json.loads(txt) or []) if S(r.get("state_key"))}
    except Exception as e:  # noqa: BLE001 - the files are still there
        log("  read_state: SQL mirror skipped (%s), reading files" % e)
        return {}


def _ts(v):
    try:
        return dt.datetime.fromisoformat(S(v).replace("Z", "+00:00"))
    except ValueError:
        return None


def _fresh_mirror(row, obj):
    """The SQL row stands in for the file only when it is the file's own mirror: written by a file writer and not older
    than the file (a failed mirror leaves the row behind, so that key is read from its file)."""
    if not row or S(row.get("writer")).startswith(OVERLAY_WRITERS):
        return None
    sql_t, file_t = _ts(row.get("updated_at")), _ts(obj.get("updated_at") or (obj.get("metadata") or {}).get("lastModified"))
    if sql_t is None or file_t is None or sql_t.tzinfo is None or file_t.tzinfo is None:
        return None
    if sql_t < file_t - dt.timedelta(seconds=2):
        return None
    return {"state_key": S(row.get("state_key")), "verdict": row.get("verdict") or "", "needs_action": row.get("needs_action") or "",
            "checked_at": row.get("checked_at") or "", "payload": row.get("payload") or "", "writer": S(row.get("writer"))}


def read_state():
    """Return ({key: {verdict, needs_action, checked_at, payload[, writer]}}, mirror_age_hours or None)."""
    # round 32 #5: from the n8n switch-off (2026-10-05 10:00 Riyadh) n8n's frozen _all.json is no longer read - every
    # live key is a from-gh file, and the only two settings n8n alone held (voice / caption experiment) are read from
    # config/experiments.json by their users (weekly.py, analyzers.py). Before that moment nothing changes.
    off = dt.datetime.now(dt.timezone.utc) >= dt.datetime(2026, 10, 5, 7, 0, tzinfo=dt.timezone.utc)
    snap = {} if off else (_get("_all.json") or {})
    keys = {k: dict(v) for k, v in (snap.get("keys") or {}).items()}
    age = None
    if S(snap.get("generated_at")):
        t = dt.datetime.fromisoformat(S(snap["generated_at"]).replace("Z", "+00:00"))
        age = (dt.datetime.now(dt.timezone.utc) - t).total_seconds() / 3600
    sql_rows = _sql_mirror_rows()   # 2026-12-04: one request instead of ~120 file GETs (see _sql_mirror_rows)
    for o in _list("from-gh"):
        name = S(o.get("name"))
        if not o.get("id") or not name.endswith(".json"):   # folders come back with id = null
            continue
        v = _fresh_mirror(sql_rows.get(name[:-5]), o)
        if v is None:
            v = _get("from-gh/" + name)
        if not isinstance(v, dict):
            continue
        k = S(v.get("state_key")) or name[:-5]
        if S(v.get("checked_at")) >= S((keys.get(k) or {}).get("checked_at")):
            keys[k] = {f: v.get(f, "") for f in FIELDS}
            keys[k]["writer"] = S(v.get("writer"))
    # round 43: guards that run inside Supabase itself (pg_cron, writer "gh:sql-*": t2-billing, t2-platformlinks) can
    # only write the SQL table, not this bucket, so they are merged in here — otherwise the guard brief never sees them
    # round 104 #3 (2026-11-04, approved by the owner): so are the keys a Claude session marks by hand in the SQL table
    # (writer "claude:*", e.g. t2-scout SCOUT-CHECKED-OK on 2026-11-02) - the brief kept naming the bucket's older
    # SCOUT-WARN a bad verdict every day. Same rule: the newer checked_at wins, and a tie goes to the SQL row.
    try:
        code, txt = _req(SUPABASE_URL + "/rest/v1/ops_state?select=state_key,verdict,needs_action,checked_at,payload,writer"
                         "&or=(writer.like.%22gh:sql-*%22,writer.like.%22claude:*%22)", "GET", _h())   # round 104 #3
        if code == 200:
            for v in json.loads(txt) or []:
                k = S(v.get("state_key"))
                if k and S(v.get("checked_at")) >= S((keys.get(k) or {}).get("checked_at")):
                    keys[k] = {f: v.get(f, "") for f in FIELDS}
                    keys[k]["writer"] = S(v.get("writer"))
        else:
            log("  read_state: sql-guard keys skipped (HTTP %d)" % code)
    except Exception as e:  # noqa: BLE001 - the bucket keys still come back
        log("  read_state: sql-guard keys skipped (%s)" % e)
    return keys, age


def put_state(key, verdict, payload, needs_action="no", writer="gh:agent"):
    """Write one ops_state key owned by a GitHub agent (from-gh/<key>.json)."""
    if not re.match(r"^[A-Za-z0-9._-]+$", key or ""):
        raise ValueError("bad state key: %r" % key)
    body = {"state_key": key, "verdict": verdict, "needs_action": needs_action,
            "checked_at": dt.datetime.now(RIYADH).strftime("%Y-%m-%d %H:%M"),
            "payload": payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False),
            "writer": writer}
    if DRY_RUN:
        log("  [dry-run] would write ops_state %s = %s" % (key, verdict))
        return body
    code, txt = _req(SUPABASE_URL + "/storage/v1/object/" + BUCKET + "/from-gh/" + key + ".json", "POST",
                     _h({"Content-Type": "application/json", "x-upsert": "true", "cache-control": "max-age=0"}), body)
    if code >= 300:
        raise RuntimeError("storage PUT %s -> HTTP %d: %s" % (key, code, txt[:200]))
    _mirror(body)
    return body


def _mirror(body):
    """Round 28 #1: the same key is upserted into the SQL table public.ops_state, so Claude (Supabase connector) and
    future readers can query it without n8n or Storage. Best effort — never fails the agent that wrote the key."""
    try:
        row = dict((f, S(body.get(f))) for f in ("state_key", "verdict", "needs_action", "checked_at", "payload", "writer"))
        row["updated_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
        code, txt = _req(SUPABASE_URL + "/rest/v1/ops_state?on_conflict=state_key", "POST",
                         _h({"Content-Type": "application/json", "Prefer": "resolution=merge-duplicates,return=minimal"}), row)
        if code >= 300:
            log("  ops_state table mirror %s -> HTTP %d: %s" % (row["state_key"], code, txt[:160]))
    except Exception as e:  # noqa: BLE001
        log("  ops_state table mirror %s failed: %s" % (S(body.get("state_key")), e))


def mirror_all():
    """Round 28 #1 backfill (claude-read.yml kind=state): copy every from-gh/<key>.json into public.ops_state."""
    n = 0
    for o in _list("from-gh"):
        name = S(o.get("name"))
        if not o.get("id") or not name.endswith(".json"):
            continue
        v = _get("from-gh/" + name)
        if isinstance(v, dict):
            v.setdefault("state_key", name[:-5])
            _mirror(v)
            n += 1
    log("ops_state table: %d key(s) mirrored" % n)
    return n


def selftest():
    keys, age = read_state()
    log("ops_state bridge: %d keys, mirror age %s h" % (len(keys), "?" if age is None else "%.1f" % age))
    for k in ("latest", "learn-latest", "voice-experiment", "caption-experiment", "voice-pace", "obsidian-notes", "gh-clock"):
        v = keys.get(k) or {}
        log("  %-20s %-24s %s" % (k, S(v.get("verdict"))[:24], S(v.get("checked_at"))))
    if len(keys) < 10:
        raise SystemExit("ops_state mirror missing or too small")
    if age is not None and age > 6:
        raise SystemExit("ops_state mirror is %.1f h old — the n8n sync is not uploading it" % age)
