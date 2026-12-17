#!/usr/bin/env python3
"""Fail closed when workflow privilege, secret, or artifact boundaries drift."""

from __future__ import annotations

import re
import sys
from pathlib import Path


ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
WORKFLOWS = ROOT / ".github" / "workflows"
FAILURES: list[str] = []


def read(relative: str) -> str:
    path = ROOT / relative
    if not path.is_file():
        FAILURES.append(f"missing required file: {relative}")
        return ""
    return path.read_text(encoding="utf-8")


def workflow_paths() -> list[Path]:
    return sorted({*WORKFLOWS.glob("*.yml"), *WORKFLOWS.glob("*.yaml")})


def require(condition: bool, message: str) -> None:
    if not condition:
        FAILURES.append(message)


def job_block(workflow: str, job_name: str) -> str:
    text = read(workflow)
    lines = text.splitlines(keepends=True)
    try:
        jobs_index = next(i for i, line in enumerate(lines) if line.rstrip() == "jobs:")
    except StopIteration:
        FAILURES.append(f"{workflow}: missing jobs section")
        return ""

    headers: list[tuple[int, str]] = []
    for index in range(jobs_index + 1, len(lines)):
        match = re.fullmatch(r"  ([A-Za-z0-9_-]+):\s*", lines[index].rstrip("\n"))
        if match:
            headers.append((index, match.group(1)))

    for position, (start, name) in enumerate(headers):
        if name != job_name:
            continue
        end = headers[position + 1][0] if position + 1 < len(headers) else len(lines)
        return "".join(lines[start:end])

    FAILURES.append(f"{workflow}: missing job {job_name}")
    return ""


def top_level_before_jobs(workflow: str) -> str:
    text = read(workflow)
    return text.split("\njobs:\n", 1)[0]


def step_blocks(job: str) -> list[str]:
    lines = job.splitlines(keepends=True)
    starts = [i for i, line in enumerate(lines) if re.match(r"^      - (?:name:|uses:)", line)]
    blocks: list[str] = []
    for position, start in enumerate(starts):
        end = starts[position + 1] if position + 1 < len(starts) else len(lines)
        blocks.append("".join(lines[start:end]))
    return blocks


def named_step(job: str, name: str) -> str:
    prefix = f"      - name: {name}\n"
    for step in step_blocks(job):
        if step.startswith(prefix):
            return step
    FAILURES.append(f"missing workflow step: {name}")
    return ""


def config_value(step: str, key: str) -> str | None:
    match = re.search(rf"^\s+{re.escape(key)}:\s*(.*?)\s*$", step, re.MULTILINE)
    return match.group(1) if match else None


def artifact_paths(step: str) -> list[str]:
    lines = step.splitlines()
    for index, line in enumerate(lines):
        match = re.match(r"^(\s*)path:\s*(.*)$", line)
        if not match:
            continue
        indent = len(match.group(1))
        value = match.group(2).strip()
        if value != "|":
            return [value]
        paths: list[str] = []
        for candidate in lines[index + 1 :]:
            candidate_indent = len(candidate) - len(candidate.lstrip(" "))
            if candidate.strip() and candidate_indent <= indent:
                break
            if candidate.strip():
                paths.append(candidate.strip())
        return paths
    return []


def require_permissions(workflow: str, job_name: str, level: str) -> str:
    block = job_block(workflow, job_name)
    if level == "none":
        require("\n    permissions: {}\n" in block, f"{workflow}:{job_name} must have permissions: {{}}")
    else:
        snippet = f"\n    permissions:\n      contents: {level}\n"
        require(snippet in block, f"{workflow}:{job_name} must have contents: {level}")
    return block


def require_terms(block: str, label: str, required: tuple[str, ...], forbidden: tuple[str, ...]) -> None:
    for term in required:
        require(term in block, f"{label}: missing required boundary term {term}")
    for term in forbidden:
        require(term not in block, f"{label}: forbidden boundary term {term}")


def require_delivery_guards(block: str, label: str, status_variable: str) -> None:
    for required in (
        "urlsplit",
        r"hook\.[A-Za-z0-9-]+\.make\.com",
        "not any(",
        "not parsed.fragment",
        status_variable,
        "event_id",
        "--proto '=https'",
        "--tlsv1.2",
        "--connect-timeout 10",
        "--max-time 45",
        "--retry 2",
        "--retry-max-time 90",
        "-o /dev/null",
    ):
        require(required in block, f"{label}: missing delivery guard {required}")
    require(
        "|| true" not in block and "continue-on-error: true" not in block,
        f"{label}: callback errors must not be ignored",
    )
    require(
        "--retry-all-errors" not in block,
        f"{label}: non-transient HTTP errors must not be retried",
    )
    for forbidden in ('python3 - "${DELIVER_HOOK}"', 'python3 - "$DELIVER_HOOK"'):
        require(forbidden not in block, f"{label}: webhook secret must not be passed in process arguments")
    accepted_status = re.compile(
        rf"if \[\[ [^\n]*{re.escape(status_variable)}[^\n]*\^2\[0-9\]\[0-9\]\$[^\n]*\]\]; then\n"
        rf"\s+[^\n]+\n\s*else\n\s+[^\n]+\n\s+exit 1\n\s+fi"
    )
    require(
        bool(accepted_status.search(block)),
        f"{label}: non-2xx responses must exit with failure",
    )


def check_external_actions() -> None:
    full_sha = re.compile(r"^[0-9a-fA-F]{40}$")
    uses_line = re.compile(r"^\s*(?:-\s*)?uses:\s*([^#\s]+)")
    checked = 0
    for path in workflow_paths():
        text = path.read_text(encoding="utf-8")
        require("secrets: inherit" not in text, f"{path.name}: secrets: inherit is forbidden")
        for line_number, line in enumerate(text.splitlines(), start=1):
            match = uses_line.match(line)
            if not match:
                continue
            reference = match.group(1)
            if reference.startswith("./") or reference.startswith("docker://"):
                continue
            checked += 1
            if "@" not in reference or not full_sha.fullmatch(reference.rsplit("@", 1)[1]):
                FAILURES.append(f"{path.name}:{line_number}: external action must use a full SHA")

        for step in re.split(r"(?=^      - (?:name:|uses:))", text, flags=re.MULTILINE):
            if "uses: actions/checkout@" in step:
                require(
                    "persist-credentials: false" in step,
                    f"{path.name}: every checkout must disable persisted credentials",
                )
    require(checked > 0, "no external actions were checked")


def check_artifacts(render_job: str, arabize_build: str) -> None:
    render_transfer = named_step(render_job, "Transfer reviewed render output")
    require(config_value(render_transfer, "retention-days") == "1", "render artifact retention must be one day")
    require(artifact_paths(render_transfer) == ["out.mp4", "thumb.jpg"], "render artifact allowlist changed")

    arabize_transfer = named_step(arabize_build, "Transfer intended Arabize output")
    require(config_value(arabize_transfer, "retention-days") == "1", "Arabize artifact retention must be one day")
    require(
        artifact_paths(arabize_transfer)
        == ["output.mp4", "subtitles.srt", "title.txt", "description.txt", "hashtags.txt"],
        "Arabize artifact allowlist changed",
    )

    debug = named_step(arabize_build, "Store safe build diagnostic")
    require(config_value(debug, "retention-days") == "3", "safe diagnostic retention must be three days")
    require(artifact_paths(debug) == ["debug-safe-build.txt"], "safe diagnostic must remain metadata-only")

    raw_files = {
        "response.json",
        "payload.txt",
        "file_info.json",
        "request.json",
        "upload_headers.txt",
        "airtable-payload.json",
        "make-payload.json",
        "make-failure-payload.json",
        "payload.json",
        "fail.json",
        "release-check.json",
        "gh_err.txt",
    }
    for workflow_path in workflow_paths():
        text = workflow_path.read_text(encoding="utf-8")
        for step in re.split(r"(?=^      - (?:name:|uses:))", text, flags=re.MULTILINE):
            if "uses: actions/upload-artifact@" not in step:
                continue
            for uploaded in artifact_paths(step):
                require(Path(uploaded).name not in raw_files, f"{workflow_path.name}: raw file uploaded: {uploaded}")


def check_wrappers() -> None:
    for workflow in (".github/workflows/tarib.yml", ".github/workflows/arabize.yml"):
        prefix = top_level_before_jobs(workflow)
        require("permissions:\n  contents: write" in prefix, f"{workflow}: caller must allow publish write access")
        block = require_permissions(workflow, "arabize", "write")
        require("uses: ./.github/workflows/arabize-pipeline.yml" in block, f"{workflow}: must call shared pipeline")
        require("runs-on:" not in block and "\n    steps:" not in block, f"{workflow}: caller must remain thin")
        for secret in ("GEMINI_API_KEY", "GOOGLE_TTS_KEY", "AIRTABLE_TOKEN", "MAKE_WEBHOOK_URL"):
            require(secret in block, f"{workflow}: explicit secret map missing {secret}")


def check_script_boundaries() -> None:
    builder = read("arabize.sh")
    publisher = read("publish_arabize.sh")
    for forbidden in (
        "AIRTABLE_TOKEN",
        "DELIVER_HOOK",
        "MAKE_WEBHOOK_URL",
        "GH_TOKEN",
        "gh release",
        "api.airtable.com",
        "make.com",
    ):
        require(forbidden not in builder, f"arabize.sh must remain build-only: found {forbidden}")
    for forbidden in (
        "GEMINI_API_KEY",
        "GOOGLE_TTS_KEY",
        "PIXABAY_KEY",
        "generativelanguage.googleapis.com",
        "texttospeech.googleapis.com",
    ):
        require(forbidden not in publisher, f"publish_arabize.sh must remain delivery-only: found {forbidden}")

    for required in (
        '[ -L "${artifact_path}" ]',
        "sha256sum",
        "gh api",
        "GITHUB_REPOSITORY",
        "X-GitHub-Api-Version: 2026-03-10",
        '(.assets | length == 2)',
        '.state == "uploaded"',
        ".size == $video_size",
        ".size == $srt_size",
        ".digest == $video_digest",
        ".digest == $srt_digest",
    ):
        require(required in publisher, f"Arabize publish: missing exact release verification {required}")
    require("ASSET_NAMES=" not in publisher, "Arabize publish: name-only release verification is forbidden")

    make_marker = 'echo "::group::إبلاغ Make للتسليم"'
    require(make_marker in publisher, "Arabize success callback: missing delivery section")
    validator_prefix = publisher.split('if [ ! -d "${ARTIFACT_DIR}" ]', 1)[0]
    make_callback = validator_prefix + (publisher.split(make_marker, 1)[1] if make_marker in publisher else "")
    require_delivery_guards(make_callback, "Arabize success callback", "MAKE_CODE")
    require("char.isspace()" in make_callback, "Arabize success callback: whitespace validation is required")
    require(
        'DELIVER_HOOK="${DELIVER_HOOK}" python3 - <<\'PY\'' in make_callback,
        "Arabize success callback: webhook validation must read the secret from the environment",
    )
    for required in (
        'if [ -n "${SAFE_RECORD_ID}" ]; then',
        'if [ -z "${AIRTABLE_TOKEN}" ]; then',
        "AIRTABLE_CODE",
        "https://api.airtable.com/",
        "--proto '=https'",
        "--tlsv1.2",
        "--connect-timeout 10",
        "--max-time 45",
        "--retry 2",
        "--retry-max-time 90",
        "رفض Airtable",
    ):
        require(required in publisher, f"Arabize Airtable update: missing delivery guard {required}")
    require(
        bool(
            re.search(
                r'if \[\[ "\$\{AIRTABLE_CODE\}" =~ \^2\[0-9\]\[0-9\]\$ \]\]; then\n'
                r'\s+[^\n]+\n\s*else\n\s+[^\n]+\n\s+exit 1\n\s+fi',
                publisher,
            )
        ),
        "Arabize Airtable update: non-2xx responses must exit with failure",
    )

    google_query_key = re.compile(
        r"(?:generativelanguage|texttospeech)\.googleapis\.com[^\s\"']*[?&](?:key|api_key)=",
        re.IGNORECASE,
    )
    for path in sorted(ROOT.glob("*.sh")) + sorted(ROOT.glob("*.py")):
        require(
            not google_query_key.search(path.read_text(encoding="utf-8")),
            f"{path.name}: Google key found in URL query",
        )


def main() -> int:
    check_external_actions()

    render_prefix = top_level_before_jobs(".github/workflows/render.yml")
    arabize_prefix = top_level_before_jobs(".github/workflows/arabize-pipeline.yml")
    security_prefix = top_level_before_jobs(".github/workflows/workflow-security.yml")
    require("permissions:\n  contents: read" in render_prefix, "render workflow default must be contents: read")
    require("permissions:\n  contents: read" in arabize_prefix, "Arabize workflow default must be contents: read")
    require("permissions:\n  contents: read" in security_prefix, "security workflow default must be contents: read")
    for guarded_path in ('"*.sh"', '"*.py"', '"requirements*.txt"'):
        require(guarded_path in security_prefix, f"security workflow trigger missing {guarded_path}")
    require(
        "secrets." not in read(".github/workflows/workflow-security.yml"),
        "security workflow must not receive secrets",
    )

    render_build = require_permissions(".github/workflows/render.yml", "render", "read")
    render_publish = require_permissions(".github/workflows/render.yml", "publish", "write")
    arabize_build = require_permissions(".github/workflows/arabize-pipeline.yml", "build", "read")
    arabize_publish = require_permissions(".github/workflows/arabize-pipeline.yml", "publish", "write")
    arabize_notify = require_permissions(".github/workflows/arabize-pipeline.yml", "notify-failure", "none")

    provider_terms = ("GEMINI_API_KEY", "GOOGLE_TTS_KEY")
    delivery_terms = ("AIRTABLE_TOKEN", "MAKE_WEBHOOK_URL", "DELIVER_HOOK", "GH_TOKEN", "github.token")
    require_terms(render_build, "render build", provider_terms + ("PIXABAY_KEY",), delivery_terms)
    require_terms(
        render_publish,
        "render publish",
        ("GH_TOKEN",),
        provider_terms + ("PIXABAY_KEY", "AIRTABLE_TOKEN"),
    )
    require_terms(arabize_build, "Arabize build", provider_terms, delivery_terms + ("PIXABAY_KEY",))
    require_terms(
        arabize_publish,
        "Arabize publish",
        ("GH_TOKEN", "AIRTABLE_TOKEN", "MAKE_WEBHOOK_URL"),
        provider_terms + ("PIXABAY_KEY",),
    )
    require_terms(
        arabize_notify,
        "Arabize failure notifier",
        ("MAKE_WEBHOOK_URL",),
        provider_terms + ("PIXABAY_KEY", "AIRTABLE_TOKEN", "GH_TOKEN", "github.token"),
    )

    require("vars.ENABLE_MAKE_CALLBACK == 'true'" in arabize_publish, "Arabize delivery secret must remain gated")
    require("vars.ENABLE_MAKE_CALLBACK == 'true'" in arabize_notify, "Arabize failure callback must remain gated")
    require(
        "run: bash publish_arabize.sh arabize-output" in arabize_publish,
        "publisher must be checked out from the repository",
    )

    security_job = job_block(".github/workflows/workflow-security.yml", "immutable-actions")
    security_tests = named_step(security_job, "Run offline delivery regression tests")
    require(
        "python3 -m unittest -v test_security_regressions.py" in security_tests,
        "workflow security must run offline delivery regression tests",
    )
    offline_tests = read("test_security_regressions.py")
    for required in (
        "MOCK_COMMAND",
        "class PublishArabizeTests",
        "test_release_metadata_must_match_exactly",
        "test_invalid_make_urls_never_reach_curl",
        "test_airtable_accepts_only_2xx",
        "class RenderWorkflowTests",
        "test_render_release_metadata_must_match_exactly",
        "test_render_public_release_must_be_reachable",
        "class SecurityPolicyMutationTests",
        "test_delivery_boundary_mutations_are_rejected",
    ):
        require(required in offline_tests, f"offline delivery tests: missing required case {required}")

    arabize_failure_callback = named_step(arabize_notify, "Notify Make without provider details")
    require_delivery_guards(arabize_failure_callback, "Arabize failure callback", "CALLBACK_CODE")
    require(
        "char.isspace()" in arabize_failure_callback,
        "Arabize failure callback: whitespace validation is required",
    )

    render_publish_step = named_step(render_publish, "Publish video")
    for required in (
        '[ -L "$artifact_file" ]',
        "sha256sum",
        "gh api",
        "X-GitHub-Api-Version: 2026-03-10",
        '(.assets | length == 2)',
        '.state == "uploaded"',
        ".size == $video_size",
        ".size == $thumb_size",
        ".digest == $video_digest",
        ".digest == $thumb_digest",
        "--proto '=https'",
        "--tlsv1.2",
        "--connect-timeout 10",
        "--max-time 30",
        '-I "$VIDEO_URL"',
    ):
        require(required in render_publish_step, f"render publish: missing exact release verification {required}")

    require(
        're.sub(r"[^A-Za-z0-9_-]+", "-", values["SLOT_ID"])' in render_build,
        "render slot sanitizer must produce Git-valid identifiers",
    )
    require(
        're.sub(r"[^A-Za-z0-9_-]+", "-", os.environ.get("RAW_SLOT_ID", ""))' in arabize_build,
        "Arabize slot sanitizer must produce Git-valid identifiers",
    )

    check_artifacts(render_build, arabize_build)
    check_wrappers()
    check_script_boundaries()

    if FAILURES:
        print("workflow security boundary verification failed:", file=sys.stderr)
        for failure in FAILURES:
            print(f"- {failure}", file=sys.stderr)
        return 1

    print("verified workflow permissions, secret isolation, artifact allowlists, and script boundaries")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
