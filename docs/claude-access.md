# Claude's access paths (no n8n)

Written in round 29 (2026-10-03). Everything below runs from the Supabase connector (SQL) — nothing needs n8n.

## Read
- **Repo files**: `select net.http_get('https://api.github.com/repos/Tokyo503/tokyo-video-render/contents/<path>', headers := <vault gh_clock_token>)`,
  then `claude_tools.gh_text(rid)` (whole file) or `claude_tools.gh_lines(rid, pattern, context, lo, hi)` (numbered lines).
- **Run list**: `claude_tools.runs(rid)` on a `/actions/runs?...` response.
- **Run / job results**: `net.http_get` on `/actions/runs/<id>/jobs` gives every step and its conclusion - no Actions minutes.
- **Actions minutes (weekly #11, 2026-11-02, approved by the owner)**: read repo files and run results ONLY through the GitHub API
  above (0 minutes). Each `claude_tools.read('file'|'run', ...)` starts a claude-read job billed at 1 minute or more - about
  52 of the first 278 minutes of November. Keep `claude_tools.read` for job logs only (pg_net cannot follow the log download).
- **Job logs / run results / ops-state backfill**: `select claude_tools.read(kind, target, grep)` dispatches
  `.github/workflows/claude-read.yml`; the result lands in `public.claude_inbox` (kind = log | run | file | state).
- **Guard state**: `public.ops_state` (every `put_state` also upserts here — `agents/state.py`, round 28 #1).
- **Alerts**: `public.alerts` (every n8n-alert dispatch is stored; kind = alert | publish | digest).
- **Clock**: `public.clock_log` keeps GitHub's answer in `status_code` / `status_note` (job `clock-status`, every 15 min).

## Write
- **One file**: `select claude_tools.patch(path, message, replacements_b64, content_b64)` dispatches `claude-patch.yml`
  (exact-match replacements or a new file; fails closed; Workflow Security runs on the commit).
- **Several files**: insert rows into `claude_tools.patch_queue` (optional `not_before`); the `claude-patch-queue` cron sends
  one a minute, because claude-patch has one pending slot and GitHub cancels any extra pending run.
- Slots: SQL on `public.slots` with `updated_by = 'gh:<name>'`, `version + 1`, a `slot_history` row, and never between
  :47 and :54 UTC minutes while the n8n sync still runs (it stops on 2026-10-05).

## Housekeeping
- `claude-cleanup` (daily 04:10 Riyadh): `claude_inbox`, sent publish notices / old alerts and `clock_log` keep 30 days.
- Clock jobs are listed in `.github/workflows/supabase-clock.yml` (JOBS). A job added by SQL must also be added there,
  otherwise the next install removes it (only `t503-*` jobs are managed; `clock-*`, `claude-*`, `n8n-switch-off` are not).
