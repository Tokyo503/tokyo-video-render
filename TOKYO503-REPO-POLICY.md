# Tokyo503 Repository Safety Policy

This repository is part of the Tokyo503 automation system.

## Safety defaults

```yaml
no_secrets_in_repo: true
no_webhook_urls_in_docs: true
no_authorization_headers_in_logs: true
auto_delete: false
auto_publish_without_review: false
release_pruning_enabled_by_default: false
make_callback_enabled_by_default: false
dependency_auto_merge: false
make_api_write_mode: blocked
orchestration_live_mode: blocked
```

## Render repository rules

- Store `GOOGLE_TTS_KEY`, `PIXABAY_KEY`, and `MAKE_WEBHOOK_URL` only in GitHub Actions secrets.
- Do not commit API keys, webhook URLs, Authorization headers, or raw payloads.
- Send Google API keys only through `X-Goog-Api-Key`, never URL query strings.
- Sanitize untrusted dispatch values before logging and never print raw provider
  errors, upload headers, signed URL paths, or query strings.
- Failure artifacts may contain run metadata only. Never upload prompts, model
  responses, generated subtitles, request payloads, or provider response files
  as debug artifacts.
- Pin every external GitHub Action to a verified full 40-character commit SHA
  and retain a version comment for reviewability. Moving tags are not allowed.
- `verify_security_boundaries.py` must fail CI if permissions expand, build and
  delivery secrets mix, artifact allowlists drift, checkout credentials persist,
  or an Arabize caller duplicates the shared pipeline.
- Workflow Security must run the offline delivery regression suite with mocked
  GitHub, Airtable, and Make transports for both Render and Arabize. The suite
  must never receive secrets or contact production services, and must prove
  that weakened policy mutations are rejected.
- Dependabot may open weekly dependency pull requests, but must never merge them
  automatically or trigger render/publish workflows.
- The render build job must remain `contents: read`. Only the short publish job
  may receive `contents: write`; the failure notifier receives no repository
  permissions.
- Both Tarib and the legacy manual Arabize entry point must call the shared
  `arabize-pipeline.yml`; duplicated build/publish implementations are not
  allowed.
- The Arabize build job may receive Gemini/TTS secrets only and must remain
  `contents: read`. Its publish job may receive GitHub/Airtable/Make delivery
  credentials and `contents: write`; its failure notifier receives no
  repository permissions.
- Successful render media may cross jobs through a one-day internal artifact.
  It must contain intended release files only and must never include prompts,
  keys, request payloads, provider responses, or callback data.
- Render publishing must reject missing, empty, or symbolic-link artifacts and
  verify the exact MP4/JPG release-asset set by uploaded state, byte size, and
  GitHub SHA-256 digest.
- Enabled Make callbacks must use an approved regional `hook.<region>.make.com`
  HTTPS endpoint, bounded retries, discarded response bodies, and a required
  2xx status. Invalid or rejected delivery must fail visibly, and `event_id`
  must remain stable across retries within the same run attempt.
- Successful Arabize output may cross jobs only through a one-day internal
  artifact containing `output.mp4`, `subtitles.srt`, `title.txt`,
  `description.txt`, and `hashtags.txt`. Publishing scripts must be checked out
  independently from the repository and never executed from that artifact.
- Arabize publishing must reject missing, empty, or symbolic-link artifacts and
  verify exactly `output.mp4` and `subtitles.srt` by uploaded state, byte size,
  and GitHub SHA-256 digest before any downstream delivery.
- A supplied Arabize `record_id` makes its Airtable update mandatory: the token
  must be present, transport must use bounded HTTPS retries with discarded
  response bodies, and only a 2xx response is accepted.
- Route every user-supplied media URL through `safe_download.py`.
- Accept only public HTTPS URLs on port 443; block credentials, private/local
  addresses, unsafe redirects, unbounded downloads, and full-URL logging.
- Keep private-repository release URL behavior explicit:
  - public release URLs require a public repository or public storage target.
  - private repository release URLs require authenticated downstream access.
- Do not delete releases automatically unless the repository variable is explicitly set:

```text
ENABLE_RELEASE_PRUNE=true
```

## v7 Claude Playbooks Policy

This repository can consume v7 outputs only as reviewed render briefs or safe payload drafts created in the main vault.

Allowed references from `Tokyo503/Tokyo503`:

```text
vault/_system/playbooks/claude-productivity-stack-v7.md
vault/_system/playbooks/claude-code-combinations-v7.md
vault/_system/playbooks/agent-patterns-v7.md
vault/_system/templates/automation-scenario-prompt-template.md
vault/40-Content/Generated/
```

v7 cannot directly:

```yaml
auto_dispatch_render: false
auto_publish_video: false
auto_create_release_prune: false
auto_change_visibility: false
auto_write_secrets: false
external_mcp_without_review: false
```

Any v7-generated render job must pass the existing GitHub Actions workflow rules and must not contain secrets, webhook URLs, Authorization headers, or raw Make payloads.

## v7.2 ChatGPT Claude Bridge Policy

This repository may consume ChatGPT/Claude bridge outputs only as reviewed render briefs created in the main vault.

Allowed bridge references from `Tokyo503/Tokyo503`:

```text
vault/_system/bridges/chatgpt-claude-bridge-v7-2.md
vault/_system/rules/dual-model-safety.md
vault/_system/templates/dual-model-prompt-template.md
vault/40-Content/Generated/bridge-dual-model-content-review.md
vault/90-Logs/Reports/bridge-chatgpt-claude-readiness.md
```

Bridge outputs cannot directly trigger rendering or publishing:

```yaml
bridge_auto_dispatch_render: false
bridge_auto_publish_video: false
bridge_live_api_call_from_render_repo: false
openai_key_in_repo: false
anthropic_key_in_repo: false
log_authorization_header: false
log_x_api_key_header: false
raw_payload_logging: false
raw_debug_artifacts: false
```

Any render job derived from ChatGPT/Claude bridge output must be reviewed first and must not include provider keys, webhook URLs, raw prompt payloads, or model response bodies.

## v8.6 Make + GitHub Audit Policy

This repository participates in v8.6 as a checked GitHub repository, not as a live Make execution target.

```yaml
release: v8.6-make-github-audit-repair
role: render_engine
main_vault_source: Tokyo503/Tokyo503
policy_status: updated
allowed_v8_outputs:
  - reviewed_render_brief
  - render_payload_qa_report
  - safe_documentation_update
  - repository_review_report
blocked_v8_actions:
  - auto_dispatch_render
  - auto_publish_video
  - render_dispatch_without_review
  - openai_key_storage
  - anthropic_key_storage
  - make_webhook_in_markdown
  - raw_payload_logging
  - raw_debug_artifacts
  - change_repository_visibility
  - change_github_permissions
  - release_pruning_without_variable
  - make_api_write_mode
  - orchestration_live_mode
```

## v9.0 Universal Skills Application

This repository receives the universal skills layer from the main vault as policy only.

```yaml
release: v9.0-skills-universal-application
main_vault_source: Tokyo503/Tokyo503
applied_skill_packs:
  - github-skills-v8-7
  - make-skills-v8-8
  - obsidian-skills-v8-9
allowed_v9_outputs:
  - render_payload_qa_report
  - github_policy_audit_report
  - make_spec_audit_report
  - obsidian_linked_report_index
  - safe_documentation_update
  - repair_proposal
blocked_v9_actions:
  - live_render_dispatch
  - auto_publish_video
  - write_or_rotate_secrets
  - write_webhook_url_to_markdown
  - raw_payload_logging
  - change_repository_visibility
  - change_github_permissions
  - branch_protection_changes
  - delete_releases
  - release_pruning_without_variable
  - make_api_write_mode
  - orchestration_live_mode
  - A5_agent_execution
  - A6_autonomous_execution
```

## Allowed automation

```text
render video
publish release assets
notify Make callback
write safe logs
```

## Blocked without explicit review

```text
delete releases
change repository visibility
change secrets
change Make webhook
external publishing beyond the configured callback
v7 auto-install or MCP connection
v7 auto-dispatch without approval
ChatGPT Claude bridge auto-dispatch
ChatGPT Claude bridge live API call
OpenAI or Anthropic key storage
v8 agent live execution
v8.6 render dispatch without approval
v9 live skills execution
```

## Visuals and AI rules (2026-09-22)

- **Generated visuals rule (owner decision, standing):** any anime or game whose material is copyrighted is rendered with AI-generated visuals, never with the work's own footage. The dispatcher sends `visuals=ai` for Anime and Gaming slots; `gen_visuals.py` makes three original stills per script; Gardening keeps licensed stock. Stock is the automatic fallback and `visuals_mode` records what happened (release notes, n8n callback, `t2-visuals-fail`).
- **Copyright screening judges the script, not the subject:** naming an anime or game is commentary; risk means the script itself asks to show protected footage, owned music, or promises human action. Applies to the approver and the weekly audit.
- **Captions:** word-timed karaoke via `align_words.py` (faster-whisper); weighted timing is the fallback; `caption_mode` is recorded the same way as `visuals_mode`. Never pass the script text as whisper `initial_prompt` (it skips audio).
- **Music beds:** `assets/music/<pillar>.mp3` (Mixkit Stock Music Free License, see `assets/music/README.md`); the dispatcher sends `music=asset:<pillar>`; `render.sh` accepts the `asset:` form without any download.
- **n8n Gemini nodes must carry an explicit credential** (`Google Gemini(PaLM) Api account`, id `tBPfGSFW2kf4TyB5`). Nodes left without one silently run on n8n gateway credits, which ran out on 2026-09-21 (HTTP 402) and would have blocked the whole content chain. Preflight checks Gemini daily at 01:30 and closes the gates on failure.
- **Render Callback stage guard:** a callback for an unknown `slot_id` is rejected, never upserted (test renders must not create ghost `Produced` rows).
