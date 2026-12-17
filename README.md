# tokyo-video-render

Free vertical-video render engine for the **Tokyo 503** channel.
Make.com sends a payload, GitHub Actions renders the video with FFmpeg, and the
finished MP4 is published to Releases and reported back to Make.

> Important: if this repository is **private**, release asset URLs are not public. The workflow now fails early by default in private repositories to avoid wasting render minutes and sending unreachable URLs to Make. Use one of these options:
>
> 1. make this render repository public, or
> 2. publish the MP4 to another public storage target, or
> 3. set repository variable `ALLOW_PRIVATE_RELEASE_URLS=true` only when your downstream system has authenticated GitHub access.

## Pipeline

```text
Airtable slot
   -> Gemini writes the narration
   -> Pixabay or explicit clip URLs supply footage
   -> repository_dispatch (event_type: render)
   -> Google Cloud TTS + FFmpeg here
   -> GitHub Release (mp4 + cover jpg)
   -> callback webhook -> Airtable + Slack / Make
```

The Arabize entry points use one shared reusable pipeline. Its build job has
`contents: read` and receives only Gemini/TTS credentials. It transfers exactly
`output.mp4`, `subtitles.srt`, `title.txt`, `description.txt`, and
`hashtags.txt` in a one-day artifact. A separate publishing job has
`contents: write` and receives only GitHub/Airtable/Make delivery credentials;
the failure notifier has no repository permissions.

## Output

| Property | Value |
| --- | --- |
| Resolution | 1080 x 1920 (9:16) |
| Frame rate | 30 fps |
| Video | H.264 high profile, CRF 21, faststart |
| Audio | AAC 192 kbps, loudness-normalised to -16 LUFS |
| Subtitles | Burned in, Noto Sans Arabic via libass; word-timed karaoke highlight from faster-whisper alignment, with weighted-timing fallback |
| Watermark | Tokyo 503 |

Arabic **must** be rendered with Noto Sans Arabic. Latin faces such as Arial do
not shape or join Arabic glyphs, which produces disconnected, unreadable text.

## Triggering

Dispatch from Make or any client with a GitHub token scoped to this repository:

```http
POST https://api.github.com/repos/Tokyo503/tokyo-video-render/dispatches
Authorization: Bearer <token with repo + workflow access>
Accept: application/vnd.github+json
Content-Type: application/json
```

```json
{
  "event_type": "render",
  "client_payload": {
    "hook": "...",
    "narration": "...",
    "query": "anime gaming abstract background",
    "vid1": "https://...",
    "vid2": "https://...",
    "vid3": "https://...",
    "img1": "https://...",
    "img2": "https://...",
    "img3": "https://...",
    "slot_id": "2026-07-TT-7",
    "record_id": "rec...",
    "music": ""
  }
}
```

A `204` response means the render was accepted. `music`, `query`, explicit `vid*`, and fallback `img*` fields are optional, but the workflow needs either usable clips from `query + PIXABAY_KEY`, explicit video URLs, or fallback images.

## Media URL safety

User-supplied video, image, and music URLs must use public HTTPS on port 443.
The downloader rejects credentials in URLs, local/private/link-local addresses,
unsafe redirects, and non-HTTPS schemes. It never logs URL paths or query
strings. Downloads are atomic and bounded to 200 MiB per render clip, 25 MiB
per fallback image, 50 MiB for music, and 512 MiB for an Arabize source video.

## Callback

Callbacks are disabled by default. After rotating the webhook, set repository
variable `ENABLE_MAKE_CALLBACK=true`. Only then does a successful workflow post
to `MAKE_WEBHOOK_URL`:

```json
{
  "ok": true,
  "event_id": "render:123456789:1:success",
  "video_url": "...",
  "thumb_url": "...",
  "slot_id": "...",
  "record_id": "...",
  "duration": "31.4",
  "size_mb": "5.33",
  "repository_private": "false",
  "run_url": "..."
}
```

When the same variable is enabled, failures post
`{"ok": false, "event_id": "render:123456789:1:failure", "error": "...", "run_url": "..."}`
so the fault surfaces in Make/Slack instead of failing silently. Arabize success
and failure callbacks use the same stable-key format with the `arabize:` prefix.
With the variable unset or false, neither callback step runs and the webhook
secret is not injected into those steps.

Enabled callbacks accept only official `https://hook.<region>.make.com/...`
endpoints without credentials, custom ports, fragments, or control characters.
Delivery uses bounded retries, discards response bodies, and requires a 2xx HTTP
status; an invalid endpoint or rejected delivery fails visibly. Every payload
also carries a stable `event_id` for deduplication within the same run attempt.

## Secrets and variables

Store these only in GitHub Actions secrets or variables. Do not commit them.
Google and Gemini API keys are sent only through the `X-Goog-Api-Key` request
header, never in URL query strings or diagnostic output.

| Name | Type | Purpose |
| --- | --- | --- |
| `GEMINI_API_KEY` | Secret | Gemini analysis for Arabize and narration generation where configured |
| `GOOGLE_TTS_KEY` | Secret | Google Cloud Text-to-Speech, restricted to that API only |
| `PIXABAY_KEY` | Secret | Pixabay video search when `query` is used |
| `AIRTABLE_TOKEN` | Secret | Optional Arabize record update; publishing job only |
| `MAKE_WEBHOOK_URL` | Secret | Make callback webhook |
| `ENABLE_MAKE_CALLBACK` | Repository variable | Enables Make callbacks only after webhook rotation; default must stay unset/false |
| `ALLOW_PRIVATE_RELEASE_URLS` | Repository variable | Optional escape hatch for private repositories; default should stay unset/false |
| `ENABLE_RELEASE_PRUNE` | Repository variable | Optional deletion of releases beyond the latest 30; default should stay unset/false |
| `CAPTION_ALIGN` | Repository variable | Set to `off` to skip word alignment; captions then use the weighted timing. Unset means on |
| `ALIGN_MODEL` | Repository variable | faster-whisper model size used for caption alignment; unset means `small` |
| `VISUALS_MODEL` | Repository variable | Pins the Gemini image model for generated stills; unset means the newest `gemini-*-flash-image` from ListModels |

Untrusted dispatch values are reduced or sanitized before logging. Raw provider
error bodies, upload headers, signed media paths, and query strings must not be
printed in GitHub Actions logs. Failure artifacts contain only GitHub run
metadata; prompts, model responses, request payloads, and subtitles are not
uploaded as debugging material.

All external GitHub Actions are pinned to full immutable commit SHAs. A
read-only workflow rejects moving tags or branch references, while Dependabot
checks GitHub Actions weekly and opens review-only update pull requests.
The same workflow also rejects privilege expansion, mixed build/delivery
secrets, unexpected artifact files, unsafe checkout credentials, and duplicated
Arabize callers whenever workflows or sensitive root scripts change.
It also runs offline behavioral regressions with mocked `gh`, `curl`, and
`sleep` commands for both Render and Arabize. These tests exercise exact release
metadata, bounded public-release reachability, Make URL and status handling,
Airtable requirements, stable event IDs, and deliberate policy mutations
without contacting any production service.

Both render pipelines separate privileges by job. Rendering and media download
run with `contents: read`; only the short publishing jobs receive
`contents: write`. Intended release files cross that boundary through one-day
internal artifacts. Provider keys remain in build jobs, while delivery secrets
are injected only into publishing or gated callback jobs.
Before a Render release is accepted, both downloaded files must be regular,
non-symlink, non-empty files. GitHub release metadata must then contain exactly
the expected MP4 and JPG in the uploaded state with matching byte sizes and
SHA-256 digests.
Arabize applies the same release check to exactly `output.mp4` and
`subtitles.srt`. If a sanitized `record_id` is supplied, its Airtable token is
required and the bounded PATCH must return 2xx; delivery errors are not reduced
to warnings.

## Release cleanup policy

By default, the workflow **does not delete old releases**. Release pruning only runs when the repository variable is set explicitly:

```text
ENABLE_RELEASE_PRUNE=true
```

Keep this disabled unless you intentionally want GitHub Actions to delete releases beyond the latest 30.

## Files

- `render.sh` — voice synthesis, FFmpeg composition, cover frame
- `arabize.sh` — shared read-only Arabize build engine
- `publish_arabize.sh` — release, optional Airtable update, and gated Make delivery
- `verify_security_boundaries.py` — executable least-privilege regression policy
- `test_security_regressions.py` — offline delivery and policy-mutation tests
- `safe_download.py` — bounded public-HTTPS media downloader
- `gen_visuals.py` — three original 9:16 stills generated from the narration (Gemini scene prompts + image model) when the dispatch sets `visuals=ai`; anime and game topics never show the work's own footage, and any failure falls back to stock clips
- `align_words.py` — faster-whisper word timings matched to the script text (timings only; any failure exits non-zero and the render falls back)
- `make_subs.py` — ASS subtitle track (hook + narration cues; per-word `\kf` karaoke when `words.json` exists, weighted timing otherwise)
- `.github/workflows/render.yml` — orchestration, publishing, callbacks
- `.github/workflows/arabize-pipeline.yml` — reusable least-privilege Arabize pipeline
- `.github/workflows/tarib.yml` — dispatch/manual caller for the shared pipeline
- `.github/workflows/arabize.yml` — legacy manual caller for the shared pipeline
