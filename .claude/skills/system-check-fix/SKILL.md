---
name: "System Check and Fix"
description: "Full check of the Tokyo 503 fleet (GitHub Actions runs, guard verdicts, publishes, renders, Supabase security) followed by root-cause fixes of whatever is broken, proven on a probe render or a test, and an Arabic report. Use when the owner says 'فحص النظام' or 'فحص النظام واصلاح الاخطاء', or after a merge that changes rendering or publishing."
---

# System Check and Fix

Repo `Tokyo503/tokyo-video-render`, Supabase project `ghornzlhvqnzbijagvwy`. The read-only balance and token review lives in
the account skill `tokyo-fleet-health`; this skill adds the run-level check and the fixes.

## 1. Collect (read only)
1. **Failed runs, last 48 h.** Page `gh api -X GET "repos/Tokyo503/tokyo-video-render/actions/runs?per_page=100&page=N&created=>=<UTC>"`
   (numeric-ID pagination links are refused by the proxy; page by hand). Group by workflow file; list every non-success run.
2. **Guards.** `ops_state` (columns `state_key, verdict, needs_action, payload, updated_at`): `needs_action='yes'` and any verdict
   matching FAIL|DEGRAD|STALE|GAP|ERROR|UNREACH|HIGH|LOW|MISS|EMPTY|BLOCK|FALLBACK|EXPIR. Read `payload` before judging.
3. **Pipeline.** `slots` grouped by status; Blocked rows created in the last 4 days; the next `Scheduled` times; `t2-gap`, `t2-pubplan`.
4. **Today's publishes.** `agent-publish.yml` logs: `youtube POST HTTP`, `first comment`, `tt POST`, `fb POST` lines (which leg, any fallback).
5. **Today's renders.** `render.yml` logs: `heard_pct=`, `alignment:`, `render rejected`, `last apt output`. Download one mp4 through
   REST (`gh api -H "Accept: application/octet-stream" repos/.../releases/assets/<id>`), measure `ebur128` (about -14 LUFS) and crop
   the caption band (`crop=1080:180:0:1370`) on frames whose words contain «لا» to catch shaping regressions.
6. **Supabase security.** `get_advisors(type=security)`; any SECURITY DEFINER function executable by `anon` is a real finding.
7. **Who else is working.** `git log origin/main -15` and open PRs: a numbered round from another session that is already fixing
   something is reported, not touched.

## 2. Classify each failure
- **Intentional** (`n8n-alert.yml` fails on purpose to send the e-mail digest) or **one-off tests** (probes, `addons-test`): report only.
- **Already healed** (a later run of the same slot or workflow succeeded, or a merged PR fixed it): report with the healing run.
- **Guard working as designed** (e.g. `claude-patch` refusing a `.github/` path): report what it blocked and whether that change landed another way.
- **Real fault**: root-cause it from the log. "Flake" is not a root cause; if the log hides the cause, adding the logging is part of the fix.

## 3. Fix
- Code: branch from `origin/main`, smallest change, new behaviour behind a repository variable that is off by default
  (a bug fix may default on when it keeps a rollback variable). Run before pushing:
  `python3 verify_security_boundaries.py`, `python3 -m unittest test_security_regressions.py`,
  `(cd agents && python3 -m unittest test_agent_rules.py)` plus the tests of the files touched; add a test for the fix.
- Render path changes are proven by a probe render from the branch (`render.yml` workflow_dispatch, `slot_id` starting `probe-`,
  which the publisher ignores) before the PR is opened.
- Database: permission tightening and similar small fixes through `apply_migration` with a descriptive name; check afterwards that
  pg_cron jobs and writers still work (`cron.job_run_details`, the role that runs the job).
- Never: secrets in chat or code, widened workflow permissions, unpinned actions, force-push, merging (the owner merges),
  touching what another session is fixing.

## 4. Report (Arabic, one message)
**الخلاصة** in one line, then tables: `القسم | الحالة`, then each failure with its class (مقصود / انحل / الحماية اشتغلت / عطل حقيقي ← الإصلاح),
then what was fixed with its proof (run id, test, measured number), then anything that needs the owner with the exact path and button.
After a fix is merged, schedule a check of the next production run and report its numbers.
