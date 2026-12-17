# Free cloud runner (act) — primary on Oracle, backup on Hugging Face

Runs the fleet's own `.github/workflows/*.yml` with [nektos/act](https://github.com/nektos/act) (MIT) on free cloud
machines while GitHub Actions is unavailable (billing lock, minutes used up). Nothing changes on GitHub-hosted runs.

| Piece | What it does |
|---|---|
| `act_queue.sql` | Supabase table `act_queue` + `act_claim` / `act_finish` + a trigger that copies every `clock_fire()` into the queue while `clock_config act_runner = '1'` |
| `agents/common.py` | with `ACT_QUEUE=1` (set only by the runner) a GitHub dispatch call (render, n8n-alert, ...) is written to `act_queue` instead |
| `runner.py` | claims one row at a time, refreshes the repo, runs `act <event> -W <workflow>` on the machine itself (no Docker), reports `rc` back |
| `setup-oracle.sh` | primary: Oracle Cloud Always Free VM (Ubuntu 24.04, arm64 or x86_64), systemd service `tokyo-act` |
| `hf-space/` | backup: private Hugging Face Space (**Gradio** SDK, free — Docker Spaces are paid); takes only rows the primary left for 3 minutes |

## 1. Primary — Oracle Cloud Always Free
1. Sign up at oracle.com/cloud/free (the card is only checked, not charged). Create a VM: **Ubuntu 24.04**, shape
   **VM.Standard.A1.Flex** (Ampere, up to 4 OCPU / 24 GB is free). Keep the SSH key.
2. On the VM: `git clone https://github.com/Tokyo503/tokyo-video-render.git && sudo bash tokyo-video-render/ops/act-runner/setup-oracle.sh`
3. `sudo nano /etc/tokyo-act/secrets.env`, one `NAME=value` per line: the repository secrets
   (`SUPABASE_SERVICE_KEY`, `GEMINI_FREE_API_KEY`, `GROQ_API_KEY`, `CF_ACCOUNT_ID`, `CF_AI_TOKEN`, `YT_CLIENT_ID`,
   `YT_CLIENT_SECRET`, `ZERNIO_API_KEY`, `UPLOAD_POST_API_KEY`, ...) plus `GITHUB_TOKEN` = a fine-grained token for
   this repository only (Contents: read/write, for render releases).
4. `sudo nano /etc/tokyo-act/vars.env`: the repository variables (`FREE_TEXT=1`, `METRICS_FRESH_DAYS=14`, ...).
   Never `RUNNER`.
5. `sudo systemctl enable --now tokyo-act` and watch `journalctl -u tokyo-act -f` (it says `act_runner switch is off (idle)`).

## 2. Backup — Hugging Face Space (Gradio, free)
1. huggingface.co/new-space → SDK **Gradio**, template **Blank**, the **free** hardware, visibility **Private**.
   Do not pick Docker: it is marked paid.
2. Files → upload the 4 files of `hf-space/`: `app.py`, `requirements.txt`, `packages.txt`, `README.md`.
3. Settings → Variables and secrets: add the same secrets (as **secrets**) and variables as on Oracle.
   The page shows the runner's stage and last log lines (`act_runner switch is off (idle)` until switched on).
4. A free Space sleeps after 48 h without visits. On Oracle, in `/etc/tokyo-act/runner.env`:
   `ACT_PING_URL=https://<user>-<space>.hf.space` and `ACT_PING_TOKEN=<a Hugging Face read token>` (the Space is
   private). The primary opens it every 6 hours; the answer shows the backup's health (`running`, `done`, `last_error`).

## 2b. No Oracle? The Space as the primary (no card needed)
- Space Settings → Variables: `ACT_MIN_AGE=0` (it then takes rows at once, like Oracle would).
- Keep it awake without Oracle: make the Space **public** (the page shows only the runner's stage and run/done lines;
  secrets stay secret, the code is already public on GitHub), apply `space_keepalive.sql` once, then
  `insert into clock_config (key, value) values ('act_space_url', 'https://<user>-<space>.hf.space') on conflict (key) do update set value = excluded.value;`
  Supabase then opens it every 6 hours.

## 3. Switch on / off (Supabase SQL editor)
Once: run `act_queue.sql` (inert until the switch below).
```sql
-- ON (GitHub Actions locked): stop GitHub dispatches, start the queue
update public.clock_config set value = '0' where key = 'live';
insert into public.clock_config (key, value) values ('act_runner', '1')
  on conflict (key) do update set value = excluded.value;
-- OFF (GitHub Actions works again)
update public.clock_config set value = '0' where key = 'act_runner';
update public.clock_config set value = '1' where key = 'live';
```
Never leave both `live = 1` and `act_runner = 1`: every job would run twice.

## Check it
`select id, at, workflow, payload->>'action' act, claimed_by, rc, note from act_queue order by id desc limit 20;`
`rc = 0` = success; `claimed_by` says which machine ran it. Run logs stay 7 days in `/var/tmp/tokyo-act/logs` (Oracle).

## Limits
- Agents that read GitHub's own run list (e.g. the vault-run check in `beats.py`) see no new runs while the fleet is
  on act; their guard verdicts are expected to say so.
- Rows older than 6 hours are never started; a run is stopped after 6 hours.
