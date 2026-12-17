# Make Integration Runbook — tokyo-video-render

This repository receives render jobs from Make through `repository_dispatch`. Sending results back through `MAKE_WEBHOOK_URL` is disabled by default and requires repository variable `ENABLE_MAKE_CALLBACK=true` after webhook rotation.

## Required GitHub Actions secrets

Store these in GitHub Actions settings only. Do not commit them.

| Name | Required | Purpose |
|---|---:|---|
| `GEMINI_API_KEY` | for Arabize | Video analysis and Arabic transcript generation |
| `GOOGLE_TTS_KEY` | yes | Google Cloud Text-to-Speech |
| `AIRTABLE_TOKEN` | required when Arabize receives `record_id` | Arabize record update after successful publishing |
| `MAKE_WEBHOOK_URL` | only for callbacks | Make callback webhook; rotate before enabling |
| `PIXABAY_KEY` | optional | Pixabay video search when using `query` |

## Required repository variable for callbacks

Keep `ENABLE_MAKE_CALLBACK` unset or `false` until the webhook has been rotated.
Set it to `true` only after updating the GitHub Actions secret and disabling the
old webhook in Make.

## Repository visibility rule

If this repository is private, GitHub Release asset URLs are not public. The workflow fails early unless repository variable `ALLOW_PRIVATE_RELEASE_URLS=true` is set.

Use one of these safe options:

1. Make the render repository public if public MP4 URLs are required.
2. Upload MP4 to a public storage target after rendering.
3. Keep the repository private and ensure downstream access is authenticated before setting `ALLOW_PRIVATE_RELEASE_URLS=true`.

## Media URL rule

Every supplied `vid*`, `img*`, `music`, or Arabize `video_url` value must be a
public HTTPS URL on port 443. URLs containing credentials, resolving to local
or private networks, redirecting to unsafe targets, or exceeding the configured
size cap are rejected. Signed media URLs may be used, but their paths and query
strings must never be copied into logs, issues, or Make notes.

## Make dispatch payload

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

## Required Make steps

1. Build narration and hook.
2. Provide either:
   - `query` + `PIXABAY_KEY`, or
   - explicit `vid1..vid3`, or
   - fallback `img1..img3`.
3. Call GitHub repository dispatch.
4. After rotation, set `ENABLE_MAKE_CALLBACK=true` and wait for callback on `MAKE_WEBHOOK_URL`.
5. If an enabled callback returns `ok: false`, update Airtable/Slack/status with `error` and `run_url`.
6. Do not retry endlessly; use bounded retry only.

The callback URL must remain an official regional Make HTTPS endpoint in the
form `https://hook.<region>.make.com/...`. The workflow rejects credentials,
custom ports, fragments, whitespace/control characters, and non-2xx responses.
Response bodies are never written to logs or debug artifacts.
Use the callback payload's `event_id` as the Make deduplication key before any
Airtable, Slack, or publishing side effect. Render IDs start with `render:` and
Arabize IDs start with `arabize:`; both remain stable for one run attempt.

Before Arabize delivery starts, GitHub must report exactly `output.mp4` and
`subtitles.srt` in the uploaded state with byte sizes and SHA-256 digests that
match the local artifacts. If `record_id` is present, a missing Airtable token,
network failure, or non-2xx PATCH fails the publishing job visibly. Airtable and
Make response bodies are discarded.

## Failure handling

| Failure | Likely cause | Fix |
|---|---|---|
| Private repository guard failed | Release URLs unavailable to Make | Make repo public or configure authenticated downstream |
| voice synthesis failed | invalid or restricted `GOOGLE_TTS_KEY` | rotate/restrict key in GitHub Actions Secrets |
| no usable footage or images | no `query`, no valid videos, no fallback images | provide `vid*` or `img*` |
| callback not received | callback gate disabled or `MAKE_WEBHOOK_URL` missing/wrong | rotate/fix the secret, enable the gate, and retry one render |

## Safety

- Never put secrets in payload, README, logs, or Make notes.
- Send Google API keys only in `X-Goog-Api-Key`; never append them to URLs.
- Do not print raw provider errors, upload headers, signed URLs, or unsanitized dispatch values.
- Keep failure artifacts metadata-only; never attach prompts, provider responses,
  request payloads, or generated subtitles for debugging.
- Keep build jobs read-only and grant `contents: write` only to publishing
  jobs. The one-day render-transfer artifact may contain only the intended MP4
  and thumbnail; the Arabize transfer may contain only its MP4, SRT, title,
  description, and hashtag files.
- Keep Gemini/TTS keys in build jobs. Keep GitHub, Airtable, and Make delivery
  credentials in publishing or gated notification jobs; never combine both
  secret groups in one execution step.
- Never enable `ENABLE_MAKE_CALLBACK` before rotating the exposed webhook.
- Never bypass `safe_download.py` for user-supplied media URLs.
- Do not include payment data or private user data in render payload.
- Use bounded retries only.
- Treat an enabled callback with a missing/invalid secret or non-2xx response as
  a visible delivery failure; never suppress it with `|| true`.
