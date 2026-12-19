# Tokyo 503 — tokyo-video-render

## Language rule (owner instruction, always enforced)
- **Every message, summary or report sent to the owner is in Arabic (عربي).**
- **No exceptions:** this includes replies to scheduled tasks, check-ins, PR / CI notifications and any prompt written in English. The language of the prompt never decides the language of the reply; the owner always gets Arabic.
- Code, file names, commands, commit messages and PR descriptions stay in English.
- How to write them: the `arabic-owner-messages` skill (Gulf wording, summary line + table, numbers with source). A message sent in English by mistake is re-sent in Arabic at once.

## System check rule (owner instruction, always enforced)
- When the owner asks «فحص النظام» / «فحص النظام واصلاح الاخطاء», run the `system-check-fix` skill end to end: collect,
  classify every failure (intentional / healed / guard working / real fault), fix real faults at the root with a test or a
  probe render as proof, and report in Arabic. A fix is never "done" until the next production run shows it working.
- On the free cloud runner (owner instruction «جميع الخطوات الي سويتها ثبتها قاعدة ومهاره», 2026-12-18): collect from `act_queue`
  and `ops_state`, never from the locked Actions API; heal lost releases (`bad-tag`) back to `Approved` in SQL; check the site at
  `SITE_BASE`; prove each merged fix by re-queuing its job (`dry_run = "0"`) and reading both `act_queue.rc` and the guard verdict
  (skill section 1b).
- Publishing and owner-wait (owner instruction «جميع الخطوات الي سويتها ثبتها قاعدة ومهاره», 2026-12-19): `VERIFY-OWNER-WAIT` is not an
  alarm; read each failed publish leg's `*_err` reason; TikTok "not available on the Free plan" is fixed free by connecting TikTok in
  Zernio (proof: `zernio.yml action=health` + the next `TT-QUEUED`), never by a paid plan; YouTube `invalid_client` = the owner replaces
  both `YT_CLIENT_ID` and `YT_CLIENT_SECRET` from TV client 1; after a publish-path fix, check the next slot ~6 min after its time and
  report each platform (skill section 1b).

## GitHub search rule (owner instruction, always enforced)
- When the owner asks «ابحث في github» / «بديل مجاني» / for a tool, run the `github-search` skill: official repos only, license
  checked (non-commercial = test only), README and install script read before anything runs, shortlist tested in isolation
  against the current tool with the fleet's own measures, and an Arabic ranked table.
  A permissive tool with a non-commercial part is tested with that part swapped for a permissive one, on a real render still, with CPU
  seconds per output second written down; every result goes into the skill's Findings log by PR (2026-12-19). Nothing reaches production without a PR
  and an off-by-default repository variable.

## Long-form rule (owner instruction, 2026-12-16, always enforced)
- When the owner asks «مقطع طويل» / «مقاطع طويله» / for a 5–8 minute or YouTube long video, run the `long-form-video` skill end to
  end: plan.json script → edge-tts voice → SDXS AI stills on CPU (free; Blender is the fallback) + stable-ts word timings →
  contact-sheet check → `assemble.py` (captions with complex shaping, ducked music, two-pass -14 LUFS, SRT) → QA (duration, loudness, frame check) → send the MP4s,
  commit only the text assets, and report in Arabic, saying honestly what the visuals are.

## Actions fallback rule (owner instruction, 2026-12-17, always enforced)
- When GitHub Actions stops for the account (billing lock, minutes used up; every job "was not started") or the owner asks
  «بديل GitHub Actions» / «شغال سحابي», run the `actions-fallback` skill: read the check annotation first, comment once on
  each own PR that the block is not the PR's, test every change (act on a real workflow, cloud-shaped containers, a
  rolled-back SQL test, the setup script in a clean Ubuntu), and switch with `clock_config act_runner` / `live` — never
  both on. Oracle Always Free is the primary, a private Hugging Face Space the backup. Keys only through the owner's own
  settings, never in chat.
- Parallel (owner instruction «شغلها بالتوازي», 2026-12-17): on the fallback, work runs in parallel, never one at a time.
  The runner runs `ACT_MAX_PARALLEL` jobs at once (Hugging Face free 2, Oracle 3); after a fix, every failed run of that
  kind is re-queued together (all of today's renders, not one retry), and independent failures are diagnosed side by
  side from `act_queue.note`. A re-queue only touches slots that are back to `Approved`.
- Fix loop (owner instruction, 2026-12-17): every failure on the fallback goes through the skill's section 6c: root cause
  from `act_queue.note` → draft PR with a test → one billing-lock comment → owner merges → re-queue that job at once →
  proof from both `act_queue.rc` and the agent's `ops_state` verdict → heal any side effect of the run (a cleared title →
  `textfill`) → Arabic report. A paid-only path is switched to the free judges, never to a paid key; keys the owner makes
  (e.g. `VAULT_DEPLOY_KEY`) are generated on the owner's own computer, never by Claude.

## Free-only rule (owner instruction, 2026-11-26, always enforced)
- **Every project runs on free tiers.** No paid API top-up (Claude, Gemini, fal, ...) is proposed as the fix; the answer is a free
  provider, found with the `github-search` skill and switched in with the `tokyo-free-providers` skill.
- Fleet text is free since 2026-11-26 (PR #32): repository variable `FREE_TEXT=1` → Claude is never called, Gemini text uses the
  secret `GEMINI_FREE_API_KEY` (AI Studio project **without billing**, model `GEMINI_FREE_MODEL`, default `gemini-3.5-flash-lite`),
  Groq free (`GROQ_API_KEY`, `openai/gpt-oss-120b`) is the second provider and the judge. `FREE_REVIEWER=1` = the second reviewer runs
  on Groq too. Code: `agents/free_llm.py`. Rollback: delete `FREE_TEXT`.
- Known traps: the `t2-claude` balance is an **estimate** — the probe (`probe: "credit"`) is the truth; GitHub Models is retired
  (2026-08-09, answers a bare `OK`); Groq's Cloudflare refuses urllib's default User-Agent (403 `error code: 1010`); Groq free is
  8K tokens/minute (the judge waits 62 s once on a 429); free Gemini Flash-Lite approves everything, so it is never the judge.
- Test before switching: `agent-writer` dispatch input `free_text=1` with `dry_run=1` (and `review_only=1` for the judges alone).

## Read first
- `FLEET.md`: what each piece of the fleet is for, the daily schedule, and the rules that never break.
- `TOKYO503-REPO-POLICY.md`: safety defaults (no secrets, pinned actions, permission boundaries).
- Pillars: Gaming · Anime · Gardening; the split lives only in `config/pillars.json` (read it, never copy it here — the old 50/30/20 line went stale). Gulf audience, 16–35.

## Before any push
```bash
python3 verify_security_boundaries.py
python3 -m unittest test_security_regressions.py
(cd agents && python3 -m unittest test_agent_rules.py)
```
Pin every external action to a full commit SHA. Never widen workflow permissions or mix build/delivery secrets.
Production changes go through a pull request, with new behaviour behind a repository variable that is off by default.

## Render switches (repository variables, round 109)
| Variable | Default | Effect |
|---|---|---|
| `RENDER_LUFS` | -14 | loudness of the delivered mix (`-16` rolls back) |
| `HEARD_MIN` | unset (report only) | reject a render whose narration is heard back below this % (`qa_heard.py`) |
| `HEARD_SCORE` | fuzzy | round 119: a near-miss word (Whisper's own spelling of dialect) counts as heard; `exact` rolls back |
| `PUNCH_CUTS` | off | `1` = punch-in cut every 1.4 s inside each still |
| `CAPTION_BOX` | off | `1` = captions on a dark box |
| `CAPTION_SHAPING` | complex | HarfBuzz caption shaping (round 113, fixes the lam-alef box); `simple` rolls back |
| `METRICS_FRESH_DAYS` | unset (off) | `N` = daily TikTok/Facebook/Instagram/YouTube metrics only for posts of the last N days, full pass on Sundays (saves Actions minutes) |
| `VOICE_RECHECK` | off | `1` (with `HEARD_MIN`) = hear the voice back before the pictures; a take below `HEARD_MIN` gets one more take in another voice, the better one is kept (round 119) |
| `RUNNER` | unset (GitHub-hosted) | `self-hosted` = every job runs on the free self-hosted runner(s) set up with `ops/self-hosted-runner/setup.sh` (no Actions-minute limit; private repo only). Delete to go back (2026-12-15) |
| `FREE_TEXT` | unset (paid) | `1` = all fleet text on free tiers (free Gemini key + Groq), Claude never called (2026-11-26) |
| `FREE_TTS` | on (`1`) | 2026-11-27: render voice on the free Gemini key (same model and voice; paid key only if it refuses 403/429); `0` rolls back |
| `FREE_REVIEWER` | unset | `1` = the second reviewer also runs in free mode, on Groq (stricter than Opus: 9/13 sent back in the dry run) |
| `CF_JUDGE` | on when `CF_ACCOUNT_ID` + `CF_AI_TOKEN` are set | 2026-11-27: gpt-oss-120b on Cloudflare Workers AI's free plan is the second free judge (after Groq, before Gemini) for factcheck and the reviewer; `0` rolls back |
| `SCRIPTMATCH_CONFIRM` | off | 2026-12-17: `1` = a title MISMATCH on a Produced/Scheduled slot is judged a second time and the title is cleared only if both verdicts agree (the free judge wiped F4's sound title) |
| `SITE_BASE` | unset (`https://tokyo503.github.io`) | 2026-12-18: the public site's address after it left GitHub Pages (site repo private → Pages off), e.g. `https://tokyo503.pages.dev` on Cloudflare Pages: game links, site media, the promo card and the daily `t2-ytauth` page check follow it. Delete to roll back |
| `RELEASE_HEAL` | unset (report only) | 2026-12-18: `1` = the morning guard `t2-releases` sends a Produced/Scheduled slot whose release mp4 is gone (repo recreated 2026-12-17) back to `Approved` for a fresh render |
| `VERIFY_OWNER_WAIT` | on | 2026-12-18: `t2-verify` lists failures that wait on an owner key (YT client secret, `VAULT_DEPLOY_KEY`, `GH_ADMIN_TOKEN`, paid Gemini estimate) apart as `owner_wait`, verdict `VERIFY-OWNER-WAIT` without an alarm; `0` rolls back |
| `act_runner` (Supabase `clock_config`, not a repo variable) | `0` / absent | 2026-12-17: `1` (with `live = 0`) = the fleet runs on the free cloud runner (`ops/act-runner`: Oracle primary, Hugging Face backup) through `act_queue` while GitHub Actions is locked; agents there run with `ACT_QUEUE=1`. Rollback: `act_runner = 0`, `live = 1` |

## Free publishing legs (publish_config switches in Supabase, round 110 — all off by default)
| Key | Leg | Needs |
|---|---|---|
| `yt_direct` = `on` | YouTube Data API with the channel's own sign-in (free) — before Zernio/Upload-Post | nothing new (t2-ytauth checks the sign-in daily) |
| `tiktok_direct` = `on` | TikTok Content Posting API (free); posts at once, no +90 min | a TikTok developer app + `TIKTOK_CLIENT_KEY/SECRET/REFRESH_TOKEN`; private until TikTok audits the app |
| `meta_fb` / Instagram switch | Facebook / Instagram Graph API (already in the fleet since round 43/56) | — |
Every leg falls back to Zernio, then Upload-Post, on any failure. n8n Cloud was cancelled on 2026-10-06 (round 36); `FLEET.md`'s n8n lines predate that.

## One-off tests
`addons-test` (Actions → Run workflow): `align`, `depth`, `silma`, `habibi` (Saudi voice A/B). Results go to `ops_state t2-addons-<test>`.

## Studio (manual editing toolkit)
`studio/` holds the local editing tools: one-off shorts, remasters, channel analytics, beat-synced reels. The skills in `.claude/skills/` drive it: `video-editor-setup`, `video-style-from-references`, `channel-analytics`, `shorts-remaster`, `short-from-assets`, `ai-shorts-factory`, `beat-synced-reel`, `long-form-video` (5–8 min 16:9, scripts in `studio/scripts/long/`). Fleet maintenance: `system-check-fix` (full check + root-cause fixes), `actions-fallback` (fleet on free cloud machines with act while GitHub Actions is down). Owner messages: `arabic-owner-messages`. Finding tools: `github-search`. Media folders in `studio/` are git-ignored. The studio is not part of the automated fleet.
