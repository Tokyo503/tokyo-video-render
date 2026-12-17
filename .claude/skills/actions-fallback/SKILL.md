---
name: actions-fallback
description: Keep the Tokyo 503 fleet running when GitHub Actions is down for the account (billing lock, minutes used up, outage) by running the fleet's own workflow files with nektos/act on free cloud machines - Oracle Always Free primary, private Hugging Face Space backup - fed by the Supabase act_queue. Covers diagnosis, setup, testing, switching on/off and rollback. Use when the owner says 'GitHub واقف', 'الحساب مقفل', 'بديل GitHub Actions', 'شغال سحابي', or every run ends "not started".
---

# Actions fallback (act cloud runner)

## 1. Diagnose first (never guess)
- Read the failed check's annotation: `gh api repos/<o>/<r>/check-runs/<id>/annotations --jq '.[].message'`.
  "The job was not started because your account is locked due to a billing issue" = **account lock**: every job on every
  repo stops, a self-hosted GitHub runner is blocked too, and a new repo does not help.
- The simplest fix is still the owner's billing page (failed payment → retry / new method / GitHub support). The
  fallback is for the time in between. Free-only rule: never propose a paid top-up.
- On a PR you own, a check that "was not started" is not the PR's fault: post **one** comment saying so, with the local
  checks you ran instead (`verify_security_boundaries.py`, `test_security_regressions.py`, agent tests). No second
  comment for the same cause.

## 2. How it works (already built, `ops/act-runner/`, PR #2)
| Piece | Role |
|---|---|
| `act_queue.sql` | `act_queue` table (RLS, no policies), `act_claim(host, min_age)` / `act_finish(id, rc, note)` for the service role only, trigger on `clock_log` that copies each `clock_fire()` while `clock_config act_runner = '1'` (retries skipped) |
| `agents/common.py` `_req` | with `ACT_QUEUE=1` a POST to `…/dispatches` or `…/actions/workflows/<wf>/dispatches` goes to `act_queue` (all agents' chained dispatches pass here); unset = untouched |
| `runner.py` | claims one row at a time, refreshes the repo under a lock, clones per run, runs `act <event> -W <wf> -P <label>=-self-hosted` (no Docker), `--secret-file`, `--var-file`, `--env ACT_QUEUE=1`, one artifact port per run, reports `rc`; enqueues the 3 cron lines inside workflow files with a dedupe key |
| `setup-oracle.sh` | primary: Ubuntu 24.04 (arm64 or x86_64), packages, act v0.2.99 via `go install`, user `tokyoact`, `/etc/tokyo-act/{secrets,vars,runner}.env` (640 root:tokyoact), systemd `tokyo-act`, root-owned sudo shim |
| `hf-space/` | backup: private **Gradio** Space (Docker Spaces are paid since 2026-12; never pick it). `app.py` installs act (release checksum) and Node v26 LTS (pinned sha256) into `~/bin`, then runs `runner.py --from-env` with `ACT_MIN_AGE=180`; apt packages come from `packages.txt`; the page shows stage + log tail |
| sudo shim | apt packages are preinstalled, so `sudo apt-get …` in workflows is skipped; anything else runs as the runner user |

Most of the fleet's timing is pg_cron → `clock_fire()` (58 jobs); only 3 crons live in workflow files. Check both
before assuming "the schedule" is in one place.

## 2b. Space as the primary (owner has no card / Oracle not set up)
Space variable `ACT_MIN_AGE=0`; the Space is kept awake by `space_keepalive.sql` (pg_cron every 6 h, inert until
`clock_config act_space_url` is set). A private Space answers only with a token: the owner makes a fine-grained READ
token for that Space alone on huggingface.co and stores it in Supabase Vault as `hf_space_token` (never in chat);
`act_ping_space()` reads it server side and sends it only to the `*.hf.space` URL. Tested in a rolled-back
transaction: no URL / a foreign URL queue nothing, the Space URL queues one request.

## 3. Switch on / off (Supabase SQL)
Once: apply `act_queue.sql` (inert). On: `live = '0'` then `act_runner = '1'`. Off: `act_runner = '0'` then `live = '1'`.
**Never both on** (every job would run twice). Watch: `select id, at, workflow, payload->>'action', claimed_by, rc, note
from act_queue order by id desc limit 20;`

## 4. What the owner does (never ask for keys in chat: «لا ترسل لي أي مفتاح سري»)
1. Oracle Cloud Always Free sign-up (card checked, not charged) → VM Ubuntu 24.04, VM.Standard.A1.Flex.
2. `sudo bash tokyo-video-render/ops/act-runner/setup-oracle.sh`, fill `/etc/tokyo-act/secrets.env` (repo secrets +
   `GITHUB_TOKEN` = fine-grained token, this repo only, Contents read/write) and `vars.env` (never `RUNNER`),
   `systemctl enable --now tokyo-act`.
3. Hugging Face: private Space, SDK **Gradio** (Blank, free hardware), upload the 4 files of `hf-space/` (browser translation **off** first: Chrome's auto-translate rewrote the pasted YAML keys and Hugging Face refused it), same
   secrets/variables as Space secrets. On Oracle `runner.env`: `ACT_PING_URL` + `ACT_PING_TOKEN` (HF read token) so the backup never sleeps (48 h).
4. `VAULT_DEPLOY_KEY` (agent-vault, Obsidian notes), made on the owner's own computer so the private key never passes
   through the chat: `ssh-keygen -t ed25519 -N "" -C tokyo-vault-deploy -f vault_deploy`; `vault_deploy.pub` goes to
   `Tokyo503/tokyo503-vault` → Settings → Deploy keys with **Allow write access**; the content of `vault_deploy` goes to
   the Space secret `VAULT_DEPLOY_KEY`; then both files are deleted. Never generate a key for the owner.

## 5. Testing recipe (all of it ran on 2026-12-17; repeat after any change)
- **act here:** github.com release downloads are refused for repos outside the session, so build it:
  `GOTOOLCHAIN=auto GOBIN=$PWD go install github.com/nektos/act@v0.2.99` (sum.golang.org verifies it).
  Start Docker if needed: `dockerd > <scratchpad>/dockerd.log 2>&1 &`; stop it (`pkill -x dockerd`) when done.
- **Real workflow:** `act schedule -W .github/workflows/workflow-security.yml -P ubuntu-slim=-self-hosted` (197 tests, ~12 s).
- **Cloud shapes:** the same job in `docker run --cpus N -m M` containers: Oracle 4 CPU, HF 2 CPU/16 GB, e2-micro
  0.5 CPU/1 GB, plus a 45 s 1080×1920 ffmpeg render (results: 32 s / 53 s / 226 s → e2-micro rejected).
  Sandbox trap: edge-tts/aiohttp use certifi, so append the sandbox proxy CA to `certifi.where()` in the test image
  (on a real VM this is not needed).
- **ARM:** `pip download --only-binary=:all: --platform manylinux_2_28_aarch64 --python-version 3.12 -r requirements-render.txt`.
- **End to end:** HF-shaped image (non-root, no Docker) + a stand-in PostgREST (`/rest/v1/rpc/act_claim`, `act_finish`,
  `clock_config`) with one row of each event type and a probe workflow that echoes `ACT_QUEUE`, `client_payload`,
  `vars`, `secrets != ''`. The fleet's own security guard will flag a probe workflow without `persist-credentials: false`
  - that is the guard working, not a runner bug.
- **SQL without touching production:** one `do $t$ … execute $sql$<act_queue.sql>$sql$; <tests>; raise exception 'RESULT %', res; end $t$;`
  through `execute_sql`; the exception rolls everything back. Then confirm `to_regclass('public.act_queue')` is null.
- **Gradio backup:** `python:3.10-bookworm` image, apt from `packages.txt`, `pip install gradio==6.33.1 pyyaml`, uid 1000,
  `python3 app.py` against the stand-in queue; expect HTTP 200 on 7860, `node --version` = v26.13.1, rows finished rc=0.
- **Setup script:** run `setup-oracle.sh` in a clean `ubuntu:24.04` container with a `systemctl` stub and a pre-cloned
  **committed** repo at `/opt/tokyo-act/repo` (uncommitted files do not survive the clone).

## 6. Bugs already found (do not reintroduce)
| Bug | Fix |
|---|---|
| parallel runs ran `git fetch/reset` on one checkout at once (index.lock) | `repo_lock` around refresh and per-run clone |
| act's artifact server is always port 34567 → second run dies "address already in use" | `--artifact-server-port <free port>` and a per-run artifact dir |
| a fetch blip at start killed the runner | refresh failure keeps the last good checkout |
| `ubuntu:24.04` already has uid 1000 (`ubuntu`), `useradd -u 1000` failed silently | `userdel -r ubuntu; useradd -m -u 1000 user` |
| sudo shim owned by the runner user (a run could rewrite it) | `install -o root -g root` |
| Ubuntu 24.04 / Debian ship Node 18; the pinned upload-artifact v7 / download-artifact v8 need newer | Node v26.13.1 LTS from nodejs.org, sha256 pinned in `setup-oracle.sh` and `app.py` |
| a new Gradio Space defaults to ZeroGPU, which stops with "No @spaces.GPU function detected" | pick **CPU basic · Free** in Space settings; `app.py` also defines a placeholder `@spaces.GPU` function |
| Hugging Face Docker SDK became paid | Gradio Space (`app.py` + `packages.txt`), tested in a python:3.10-bookworm, uid 1000 container |
| first live day: every render failed, `act_queue.note` said only "Job failed" | `runner.py` keeps the failed step + the 20 lines before it (secrets blanked); `act_finish` keeps 4000 chars (was 500, cut the excerpt) |
| Gradio Space runs Python 3.10; `requirements-render.txt` needs >= 3.11 (numpy 2.5, av 18) | `python_version: "3.12"` in the Space README (same as the GitHub runner); av 18.1.0 was yanked, now 18.1.1 |
| `n8n-heartbeat` raised "live=0" as a fault while the fallback carried the fleet | `clock_health` returns `act_runner`; the heartbeat accepts live=0 with act_runner=1 and flags both on |
| Space ffmpeg is 7.1 (python:3.12 image = Debian trixie), GitHub's is 6.1; the progress bar `drawbox w='iw*t/DUR'` overflows (`t` is drawbox's thickness, not time) and 7.1 rejects it ("Position, size or thickness out of range"). The `isnan(t)` try (#9) did not help | `w=iw`: the same full-width line 6.1 always drew (md5 equal). Compare ffmpeg versions first when a filter fails only on the Space |
| act 0.2.99 (the newest) artifact server rejects upload-artifact v7 ("unknown field mime_type"); renders were made and validated, then lost at the transfer | `render.yml`: under act (`env.ACT`) the render job copies `out.mp4`/`thumb.jpg` to `/tmp/act-handoff/<run_id>-<slot>` and the publish job takes them from there; the artifact steps run only on GitHub (`!env.ACT`). `arabize-pipeline.yml` still uses artifacts (same fix if it runs on the fallback) |
| every render on the Space came out `stock-fallback` even with Cloudflare set: `gen_visuals.py` exited at once without the paid `GEMINI_API_KEY`, and a refused free key then fell to an empty paid key | the free key alone passes; with no paid key a refused free key moves the scene prompts to `gemini-3.5-flash-lite` (Flash's free tier is ~20 a day), the model list uses the free key, paid image models are skipped; mocked: 3 Cloudflare stills, no empty-key call; the paid-key path is unchanged |
| two parallel runs ran `pip install` into the one system site-packages at once; the second died "Could not restore .../google/protobuf" (freetts, 2026-12-17) | `pip-lock-shim`, which `runner.py` (Space, at start) and `setup-oracle.sh` install as `pip`, `pip3`, `python3` in the bin next to act: every `pip install` / `python3 -m pip` waits for `/tmp/act-pip.lock`, other calls pass straight through (needs a Space restart) |
| missing Space secrets fail their jobs fast (vault 64 ms: `VAULT_DEPLOY_KEY`; scriptmatch: `GROQ_API_KEY`) | copy every secret the workflows read (`grep -rhoE 'secrets\.[A-Z0-9_]+' .github/workflows`) — not only the short list |
| `scriptmatch` stopped with "GEMINI_API_KEY missing" (the paid key) although `FREE_TEXT=1` | PR #13: under `FREE_TEXT=1` it judges with `free_llm.judge` (Groq → Cloudflare → free Gemini); any agent that still demands a paid key gets the same switch, never a paid key |
| the free judge can call a sound title MISMATCH (2026-12-17: F4's Warzone title, though Warzone is Call of Duty); `scriptmatch` then clears `title_seo` of a `Produced` slot and the publisher refuses a slot with no title | `textfill` (`agent-content.yml`, job `textfill`, nightly 23:40Z) refills it before the next planner run; to refill at once, queue `textfill` (6c) and check the slot has a title again |

## 6b. Run in parallel (owner rule, 2026-12-17)
- The runner claims up to `ACT_MAX_PARALLEL` rows at once (HF free 2 vCPU: 2; Oracle 4 OCPU: 3). Renders are the heavy
  jobs; do not go above 2 on the free Space.
- Read every failed row at once: `select id, coalesce(workflow,payload->>'action'), rc, note from act_queue where rc<>0
  and at > now()-interval '1 day'`; group by cause (the note names the failed step and the lines before it) and fix
  the causes side by side.
- After a fix is live, re-queue all failed runs of that kind together, only for slots back to `Approved`. First claim
  each slot the way the dispatcher does (`owner = gh:render`, `updated_by` starting `gh:render`); without the claim the
  render publishes the release but its "Record result in Supabase" step skips the slot ("not a GitHub claim") and it
  stays `Approved` with no `video_url` (2026-12-17: four renders had to be recorded by hand).
  ```sql
  with picked as (
    select distinct on (s.slot_id) s.slot_id, q.event, q.workflow, q.payload
    from act_queue q join slots s on s.slot_id = q.payload->'client_payload'->>'slot_id'
    where q.payload->>'action'='render' and q.rc<>0 and q.at > now()-interval '1 day' and s.status='Approved'
    order by s.slot_id, q.id desc),
  claimed as (
    update slots s set owner='gh:render', updated_by='gh:render:retry', version=s.version+1
    from picked p where s.slot_id=p.slot_id and s.status='Approved' returning s.slot_id)
  insert into act_queue(source,event,workflow,payload,dedupe)
  select 'manual-retry', p.event, p.workflow, p.payload, 'retry:'||p.slot_id||':'||to_char(now(),'YYYYMMDDHH24MI')
  from picked p join claimed c using (slot_id)
  on conflict do nothing;
  ```
- A render that published (release exists, `rc=0`) but left the slot `Approved`: check the URL answers 302, then set
  `status='Produced'`, `video_url`, `owner='unclaimed'`, `updated_by='gh:render:result'`, `version+1` with a
  `status='Approved' and video_url is null` guard - the same write the record step makes.
- A fix to the runner or the Space needs a Space restart (it loads `runner.py` once); a fix to workflow or render code
  does not (each run clones `main`).

## 6c. The fix loop (every step done on 2026-12-17; repeat it for each failure)
1. Read the failure from `act_queue` (columns: `id, at, source, event, workflow, payload, dedupe, claimed_by,
   claimed_at, finished_at, rc, note`; there is no `status` column): the note names the failed step and the lines before it.
2. Find the root cause (a missing secret, a paid-only path, a runner difference), never a retry loop.
3. Fix it in a draft PR with a test, run the local checks (`verify_security_boundaries.py`, `test_security_regressions.py`,
   `agents/test_agent_rules.py`, `agents/test_act_queue.py` and the new test), subscribe to the PR.
4. CI shows "not started": read the annotation (`gh api repos/<o>/<r>/check-runs/<id>/annotations`); if it is the
   billing lock, post ONE comment on the PR saying so, listing the local checks, with the Claude Code footer. Not again
   for the same head.
5. Tell the owner in Arabic that it is ready; merge only on «ادمج» (or the owner merges it).
6. After the merge, re-queue that job at once (each run clones `main`, no Space restart unless `runner.py` changed):
   ```sql
   -- copy an earlier row of the same job
   insert into act_queue(source,event,workflow,payload,dedupe)
   select 'manual-retry', event, workflow, payload, 'retry:<job>:'||to_char(now(),'YYYYMMDDHH24MI')
   from act_queue where id=<row> on conflict do nothing returning id;
   -- or a new workflow_dispatch
   insert into act_queue(source,event,workflow,payload,dedupe) values('manual-retry','workflow_dispatch',
     '<workflow>.yml','{"inputs":{"job":"<job>","dry_run":"0"}}'::jsonb,'retry:<job>:'||to_char(now(),'YYYYMMDDHH24MI'))
   on conflict do nothing returning id;
   ```
   Renders use the claim-first SQL in 6b instead.
7. Verify twice: the row has `rc=0` and `finished_at`, AND the agent's own verdict in `ops_state` changed (for example
   `t2-scriptmatch` = `SCRIPTMATCH-OK`). Read what the run changed (slots it wrote) and undo or heal side effects at once
   (F4's cleared title → `textfill`).
8. Report in Arabic: what broke, the root cause, the fix, the proof numbers, and what is left on the owner's side.

## 7. Limits to tell the owner
Agents that read GitHub's own run list see no new runs while the fleet is on act; rows older than 6 h never start;
a run is stopped after 6 h; CI checks on PRs stay "not started" until the lock is lifted.

## 8. Report (Arabic, `arabic-owner-messages`)
Summary line, a table of what was tested with numbers, what is left on the owner's side, and the switch state.
Merge only on the owner's explicit «ادمج».
