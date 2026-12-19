---
name: "GitHub Search"
description: "Find open-source tools on GitHub for a Tokyo 503 need (Arabic/Saudi TTS, speech alignment, video editing, free replacements for paid services), vet each candidate (license, activity, official repo, what it needs to run), test the shortlist in isolation, and report a ranked Arabic table. Use when the owner says 'ابحث في github', 'دور أداة', 'بديل مجاني', or asks to make a part of the project free."
---

# GitHub Search

## 1. Pin down the need
One line: what it must do, where it runs (GitHub Actions runner `ubuntu-latest`, CPU only, 35-min job; or the local studio), and the
hard limits (free, Arabic / Saudi dialect, commercial use allowed because the channel is monetised).

## 2. Search
- Repositories: `gh api -X GET search/repositories -f q='<terms> stars:>20 pushed:>2025-01-01' -f sort=stars -f per_page=20`
  (try English and Arabic terms: `saudi tts`, `arabic tts`, `arabic forced alignment`, `najdi`, `khaleeji`, ...).
- Code: `gh api -X GET search/code -f q='<api or file name> language:python'` to see who actually uses an API.
- The GitHub MCP `search_*` tools are not available; `gh` is used only for search. Page by hand (`-f page=N`); the proxy refuses
  numeric-ID pagination links. Read a repo's files with `gh api repos/<o>/<r>/contents/<path>` or the GitHub MCP read tools.
- Hugging Face models linked from a repo count as part of the candidate (check the model card's license too):
  `curl -s https://huggingface.co/api/models/<id>` → `cardData.license`. OpenRAIL++ / creativeml-openrail-m allow commercial
  use; check the **weights**, not just the code (ctc-forced-aligner's code is BSD but its MMS model is NC).
- Search traps (2026-12-16): a query with several words plus `stars:` / `pushed:` qualifiers often returns nothing, so use short
  queries (a tool name or two words) and filter afterwards. `gh api repos/<o>/<r>/readme` is refused for repos outside this
  session's scope, so read READMEs with `curl -sL https://raw.githubusercontent.com/<o>/<r>/main/README.md` (try `Readme.md`).

## 3. Vet every candidate (before anything is run)
| Check | Pass |
|---|---|
| Official repo | the author's own repo or the one the project's docs link; never a fork re-upload or a mirror |
| License | MIT / Apache-2.0 / BSD / MPL / CC-BY for production; GPL ok for a separate tool; **NC / non-commercial = test only, never production** |
| Activity | a commit or release in the last 12 months; open issues answered |
| Runs here | CPU-only, fits the runner's time and disk, wheels for the runner's Python (or a `uv` venv with a pinned Python) |
| Safety | README and install script read in full; no curl-pipe-shell, no binary blobs from unknown hosts, no telemetry that sends our data |
| Cost | free tier limits written down (requests/day, characters/month) |

## 4. Test the shortlist (max 3)
- Each in its own new directory/venv; pinned versions; run its own example first, then our real input (an actual narration or render).
- Measure against what we use now with the same yardstick the fleet uses: `heard_pct` (qa_heard.py), loudness (`ebur128`),
  alignment %, run time on the runner. In CI use the `addons-test` workflow (add a job, results to `ops_state t2-addons-<test>`).
- An external repo's code is never run unreviewed, and a candidate never touches production until the owner approves a PR
  with the new path behind a repository variable that is off by default.

- **A permissive repo with a non-commercial piece** (e.g. LivePortrait MIT + InsightFace research-only detector, 2026-12-19): move the
  NC weights out of the tree and swap that piece for a permissive one (MediaPipe, Apache-2.0) in the scratch clone, so the test is what
  production could legally run. Test on a real still from a render (`ffmpeg -ss <t> -i <release mp4> -frames:v 1`), not only the
  repo's demo, and write down CPU seconds per output second; a model that needs over ~10 s per second goes to ZeroGPU or is rejected.
- For anything visual, build a **side-by-side image (current vs candidate)** and send it to the owner with the report. Make it in
  the scratchpad, not in the repo.

## 5. Report (Arabic, per `arabic-owner-messages`)
**الخلاصة** in one line, then a ranked table:
`الأداة | الرابط | الرخصة (تجاري؟) | آخر تحديث | النتيجة مقابل الحالي | الوقت | التوصية`
Then why the winner wins, what it costs (zero or the free-tier limit), and the exact next step (PR, variable to switch on).
Rejected candidates get one line each with the reason (license, abandoned, GPU-only, worse result).

## Findings log (keep adding; do not search again for what is settled)
| Date | Need | Adopted | Rejected (why) |
|---|---|---|---|
| 2026-12-16 | long-form visuals and captions | SDXS-512 OpenVINO via optimum-intel (about 3 s per image on CPU, OpenRAIL++), stable-ts (MIT, word timings under 1 s per scene). Both are in the `long-form-video` skill | LCM-Dreamshaper (broke with the current transformers), ctc-forced-aligner (NC model), WhisperX (heavier, no gain), auto-editor (already covered), hotclip and ViralMint (AGPL), AI-Youtube-Shorts-Generator (needs an LLM key; retry later with the free Gemini key) |
| 2026-12-19 | face motion on stills (Blender-rig style, AI face animation) | nothing yet. Tested LivePortrait (KlingAIResearch, code and weights MIT) with its research-only InsightFace detector swapped for MediaPipe 0.10.21 (Apache-2.0): good on close-up human faces, but about 2 min of CPU per second of video (6m18s for 3.1 s on 4 cores), subtle motion on our wide shots, cartoon faces not detected. Retry only on ZeroGPU with close-up stills, behind an off-by-default variable | InsightFace buffalo_l (non-commercial weights) |
| 2026-12-17 | run the fleet's workflows while GitHub Actions is billing-locked | nektos/act v0.2.99 (MIT, built with `go install github.com/nektos/act@v0.2.99` because github.com release downloads are refused here). Real test: `act schedule -W .github/workflows/workflow-security.yml -P ubuntu-slim=catthehacker/ubuntu:act-latest` passed (197 agent tests) in 17 s. Host it on any free always-on machine with Docker + crontab; secrets in a chmod 600 `.secrets` file, never in the repo. act also runs with no Docker (`-P ubuntu-latest=-self-hosted`). Cloud profiles tested in resource-capped containers with the real `deps-canary` job (ffmpeg + faster-whisper + edge-tts + alignment, all passed) and a 45 s 1080x1920 render: Oracle Always Free shape (4 CPU) 59 s job / 32 s render, Hugging Face free Space shape (2 CPU, 16 GB, no Docker) 61 s / 53 s, GCP e2-micro shape (0.5 CPU, 1 GB) 94 s / 226 s (too slow for renders; real e2-micro sustains only 0.25 CPU). All render wheels exist for aarch64 (Oracle ARM). Side finding: `av==18.1.0` in requirements-render.txt is yanked on PyPI (double free), move to 18.1.1 | bahdotsh/wrkflw (MIT, younger, not tested: act already covers it), Woodpecker CI (Apache-2.0, needs its own server and every workflow rewritten), GitLab CI free (400 min/month, rewrite), Codeberg/Forgejo Actions (hosted runners need approval, same act engine), self-hosted GitHub runner (jobs are not started while the account is locked) |
