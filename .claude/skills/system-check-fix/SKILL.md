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

## 1b. When the fleet runs on the free cloud runner (`clock_config act_runner = 1`, round of 2026-12-18)
GitHub Actions is billing-locked, so every Actions run is "not started" and the Actions API says nothing true. Collect from Supabase instead:
- **Runs:** `act_queue` finished in the last 48 h, grouped by `coalesce(workflow, 'render:'||payload->>'action')`, with `rc` and `note`
  (`select id, at, workflow, payload->'client_payload'->>'slot_id', rc, left(note,200) from act_queue where at > now()-interval '48 hours' and rc <> 0`).
  A render (`workflow` null, `payload.action = 'render'`) is healed by a later `rc = 0` row of the same `client_payload.slot_id`.
- **Guards:** `t2-render` and `t2-verify` read `act_queue` when `ACT_QUEUE=1` (PR #21). If either says RENDER-NO-RUNS or counts dozens of
  "render failures", the guard is reading Actions again: that is the fault, not the renders.
- **Lost releases:** the repo was recreated on 2026-12-17, so releases older than that are gone. For every Produced/Scheduled slot check
  its release tag exists (`gh api repos/.../releases/tags/<tag>`). A missing one (render verdict `bad-tag`) is healed in SQL: status
  `Approved`, `video_url`, `scheduled_at`, `render_id`, `render_submitted_at` null, `updated_by 'gh:render:lost-release'`, plus a
  `slot_history` row by `claude:system-check`; skip a slot whose «آخر موعد نشر» has passed (the dispatcher skips it anyway).
- **Public site:** the site repo is private, so it lives on Cloudflare Pages (`SITE_BASE`, PR #20). Check `<SITE_BASE>/`, `/privacy`,
  `/terms` with a User-Agent (Cloudflare answers 403 to urllib's default) and follow the 308 from `.html`.
- **Proof after a merge:** re-queue the job on the runner with `dry_run = "0"` (`insert into act_queue ... 'retry:<job>:'||to_char(now(),'YYYYMMDDHH24MI')`),
  wait about 5 min, then read both `act_queue.rc` and the guard's `ops_state` verdict. A fix is proven only by both.
- **Known classes on the runner (2026-12-18):** `n8n-alert` fails on purpose; `agent-privacy` needs `GH_ADMIN_TOKEN` (left out on purpose);
  `agent-vault` needs `VAULT_DEPLOY_KEY` (optional, owner makes it); `agent-motion` GEMINI-BUDGET-LOW is the paid estimate, ignored under
  `FREE_TEXT`; `agent-youtube` "client secret is invalid" / `invalid_client` = the secret does not belong to the client ID: the owner
  replaces **both** `YT_CLIENT_ID` and `YT_CLIENT_SECRET` from the same **TV client 1** (if it still fails, redo the device-flow sign-in);
  Zernio `accounts: []` = the owner reconnects TikTok/YouTube there. These are reported as owner actions, never "fixed" by Claude.
- **Owner-wait is not an alarm (PR #23/#24):** `t2-verify` = `VERIFY-OWNER-WAIT` with `needs_action = no` means every failure left waits on
  an owner key (`owner_wait_runs` lists them). Only `VERIFY-FAIL` / `VERIFY-RUNS-FAILED` are real. `t2-releases` checks the release of
  every Produced/Scheduled slot each morning (`RELEASES-LOST` → heal as above, or `RELEASE_HEAL=1` does it).
- **Publish legs:** read the `gh:publish` row in `slot_history` and the slot's `published_url` / `fb_url` / `ig_url`. A failed leg carries
  its reason (`tt_err`, `fb_err`, `ig_err`, PR #23). `TT-FAIL` "TikTok uploads are not available on the Free plan" = Upload-Post's free
  plan; the free fix is TikTok connected in **Zernio** (Zernio is tried first), proved by `zernio.yml` `action=health` (ZERNIO-HEALTH-OK
  listing tiktok) and the next publish showing `TT-QUEUED`. Never propose Upload-Post's paid plan.
- **Watch the next publish:** after any publish-path fix, `send_later` a check about 6 min after the next slot's `scheduled_at` and
  report each platform (YT link, TT/FB/IG queued or the `*_err` reason) in Arabic.
- **CI on own PRs** is red only from the lock: read the annotation (`check-runs/<id>/annotations`), post one comment saying so, no more.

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
