#!/usr/bin/env python3
"""Offline regression tests for delivery behavior and its executable policy."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parent
PUBLISHER = ROOT / "publish_arabize.sh"
RENDER_WORKFLOW = ROOT / ".github" / "workflows" / "render.yml"

MOCK_COMMAND = r"""
#!/usr/bin/env python3
import hashlib
import json
import os
import sys
from pathlib import Path


name = Path(sys.argv[0]).name
args = sys.argv[1:]

if name == "sleep":
    raise SystemExit(0)

if name == "curl":
    if "-I" in args:
        required_pairs = (
            ("--proto", "=https"),
            ("--connect-timeout", "10"),
            ("--max-time", "30"),
            ("-o", "/dev/null"),
            ("-w", "%{http_code}"),
        )
        for flag, expected in required_pairs:
            try:
                position = args.index(flag)
            except ValueError:
                raise SystemExit(89)
            if position + 1 >= len(args) or args[position + 1] != expected:
                raise SystemExit(89)
        if "--tlsv1.2" not in args:
            raise SystemExit(89)
        Path(os.environ["MOCK_HEAD_SENTINEL"]).touch()
        print(os.environ.get("MOCK_HEAD_CODE", "200"), end="")
        raise SystemExit(int(os.environ.get("MOCK_HEAD_EXIT", "0")))

    required_pairs = (
        ("--proto", "=https"),
        ("--connect-timeout", "10"),
        ("--max-time", "45"),
        ("--retry", "2"),
        ("--retry-max-time", "90"),
        ("-o", "/dev/null"),
        ("-w", "%{http_code}"),
    )
    for flag, expected in required_pairs:
        try:
            position = args.index(flag)
        except ValueError:
            raise SystemExit(90)
        if position + 1 >= len(args) or args[position + 1] != expected:
            raise SystemExit(90)
    if "--tlsv1.2" not in args or "--retry-all-errors" in args:
        raise SystemExit(90)
    Path(os.environ["MOCK_CURL_SENTINEL"]).touch()
    print(os.environ.get("MOCK_CURL_CODE", "204"), end="")
    raise SystemExit(int(os.environ.get("MOCK_CURL_EXIT", "0")))

if name != "gh":
    raise SystemExit(91)

if args[:2] == ["release", "view"]:
    if "--json" in args:
        print("https://example.invalid/arabize-release")
        raise SystemExit(0)
    raise SystemExit(1)

if len(args) >= 2 and args[0] == "release" and args[1] in {"create", "upload", "edit"}:
    raise SystemExit(0)

if args[:1] != ["api"]:
    raise SystemExit(92)

mode = os.environ.get("GH_MODE", "valid")
if mode == "api_fail":
    raise SystemExit(1)

release_kind = os.environ.get("MOCK_RELEASE_KIND", "arabize")
if release_kind == "render":
    slot = os.environ["SAFE_SLOT"]
    video = Path.cwd() / f"{slot}.mp4"
    second = Path.cwd() / f"{slot}.jpg"
    video_name = f"{slot}.mp4"
    second_name = f"{slot}.jpg"
elif release_kind == "arabize":
    artifact_dir = Path(os.environ["ARTIFACT_SOURCE"])
    video = artifact_dir / "output.mp4"
    second = artifact_dir / "subtitles.srt"
    video_name = "output.mp4"
    second_name = "subtitles.srt"
else:
    raise SystemExit(94)

video_bytes = video.stat().st_size
second_bytes = second.stat().st_size
video_digest = "sha256:" + hashlib.sha256(video.read_bytes()).hexdigest()
second_digest = "sha256:" + hashlib.sha256(second.read_bytes()).hexdigest()

assets = [
    {
        "name": video_name,
        "state": "uploaded",
        "size": video_bytes,
        "digest": video_digest,
    },
    {
        "name": second_name,
        "state": "uploaded",
        "size": second_bytes,
        "digest": second_digest,
    },
]
if mode == "no_digest":
    for asset in assets:
        asset.pop("digest")
elif mode == "wrong_digest":
    assets[0]["digest"] = "sha256:0000"
elif mode == "wrong_size":
    assets[0]["size"] += 1
elif mode == "extra":
    assets.append(
        {"name": "extra.txt", "state": "uploaded", "size": 1, "digest": "sha256:00"}
    )
elif mode == "starter":
    assets[0]["state"] = "starter"
elif mode != "valid":
    raise SystemExit(93)

json.dump({"assets": assets}, sys.stdout)
"""


def install_mock_commands(test_root: Path) -> Path:
    bin_dir = test_root / "bin"
    bin_dir.mkdir()
    dispatcher = bin_dir / "mock-command"
    dispatcher.write_text(textwrap.dedent(MOCK_COMMAND).lstrip(), encoding="utf-8")
    dispatcher.chmod(0o755)
    for command in ("gh", "curl", "sleep"):
        (bin_dir / command).symlink_to(dispatcher)
    return bin_dir


def workflow_run_block(step_name: str) -> str:
    lines = RENDER_WORKFLOW.read_text(encoding="utf-8").splitlines()
    header = f"      - name: {step_name}"
    try:
        step_start = lines.index(header)
    except ValueError as error:
        raise AssertionError(f"missing render workflow step: {step_name}") from error

    run_start = None
    for index in range(step_start + 1, len(lines)):
        if lines[index].startswith("      - "):
            break
        if lines[index] == "        run: |":
            run_start = index + 1
            break
    if run_start is None:
        raise AssertionError(f"missing shell block for render workflow step: {step_name}")

    block: list[str] = []
    for line in lines[run_start:]:
        indentation = len(line) - len(line.lstrip(" "))
        if line.strip() and indentation < 10:
            break
        block.append(line[10:] if line else "")
    return "\n".join(block).rstrip() + "\n"


class PublishArabizeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="arabize-regression-")
        self.test_root = Path(self.temp.name)
        self.bin_dir = install_mock_commands(self.test_root)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def new_case(self) -> tuple[Path, Path]:
        case_dir = Path(tempfile.mkdtemp(prefix="case-", dir=self.test_root))
        artifact_dir = case_dir / "artifacts"
        artifact_dir.mkdir()
        (artifact_dir / "output.mp4").write_bytes(b"mock video bytes")
        (artifact_dir / "subtitles.srt").write_text(
            "1\n00:00:00,000 --> 00:00:01,000\nمرحبا\n",
            encoding="utf-8",
        )
        (artifact_dir / "title.txt").write_text("عنوان آمن\n", encoding="utf-8")
        (artifact_dir / "description.txt").write_text("وصف آمن\n", encoding="utf-8")
        (artifact_dir / "hashtags.txt").write_text("#اختبار\n", encoding="utf-8")
        return case_dir, artifact_dir

    def run_publish(
        self,
        case_dir: Path,
        artifact_dir: Path,
        *,
        gh_mode: str = "valid",
        record_id: str = "",
        airtable_token: str = "",
        make_enabled: str = "false",
        make_hook: str = "",
        curl_code: str = "204",
    ) -> subprocess.CompletedProcess[str]:
        sentinel = case_dir / "curl-called"
        sentinel.unlink(missing_ok=True)
        environment = os.environ.copy()
        environment.update(
            {
                "PATH": f"{self.bin_dir}{os.pathsep}{environment['PATH']}",
                "ARTIFACT_SOURCE": str(artifact_dir),
                "GH_MODE": gh_mode,
                "MOCK_CURL_CODE": curl_code,
                "MOCK_CURL_SENTINEL": str(sentinel),
                "GH_TOKEN": "mock-token",
                "GITHUB_REPOSITORY": "Tokyo503/tokyo-video-render",
                "GITHUB_RUN_NUMBER": "77",
                "GITHUB_RUN_ID": "9001",
                "GITHUB_RUN_ATTEMPT": "2",
                "SLOT_ID": "security-test",
                "RECORD_ID": record_id,
                "AIRTABLE_TOKEN": airtable_token,
                "ENABLE_MAKE_CALLBACK": make_enabled,
                "DELIVER_HOOK": make_hook,
            }
        )
        return subprocess.run(
            ["bash", str(PUBLISHER), str(artifact_dir)],
            cwd=case_dir,
            env=environment,
            text=True,
            capture_output=True,
            timeout=15,
            check=False,
        )

    def assert_success(self, result: subprocess.CompletedProcess[str]) -> None:
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def assert_failure(self, result: subprocess.CompletedProcess[str]) -> None:
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_exact_release_and_disabled_make(self) -> None:
        case_dir, artifact_dir = self.new_case()
        self.assert_success(self.run_publish(case_dir, artifact_dir))
        self.assertFalse((case_dir / "curl-called").exists())

    def test_release_metadata_must_match_exactly(self) -> None:
        for mode in ("no_digest", "wrong_digest", "wrong_size", "extra", "starter", "api_fail"):
            with self.subTest(mode=mode):
                case_dir, artifact_dir = self.new_case()
                self.assert_failure(self.run_publish(case_dir, artifact_dir, gh_mode=mode))

    def test_symlink_artifact_is_rejected(self) -> None:
        case_dir, artifact_dir = self.new_case()
        video = artifact_dir / "output.mp4"
        video.unlink()
        video.symlink_to("/etc/hosts")
        self.assert_failure(self.run_publish(case_dir, artifact_dir))

    def test_make_success_payload_has_stable_event_id(self) -> None:
        case_dir, artifact_dir = self.new_case()
        result = self.run_publish(
            case_dir,
            artifact_dir,
            make_enabled="true",
            make_hook="https://hook.eu1.make.com/secure-id",
        )
        self.assert_success(result)
        self.assertTrue((case_dir / "curl-called").exists())
        payload = json.loads((case_dir / "make-payload.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["event_id"], "arabize:9001:2:success")
        self.assertIs(payload["ok"], True)

    def test_invalid_make_urls_never_reach_curl(self) -> None:
        invalid_hooks = (
            "http://hook.eu1.make.com/id",
            "https://user@hook.eu1.make.com/id",
            "https://hook.eu1.make.com:444/id",
            "https://evil.example/id",
            "https://hook.eu1.make.com/",
            "https://hook.eu1.make.com/id#fragment",
            "https://hook.eu1.make.com/id with-space",
        )
        for hook in invalid_hooks:
            with self.subTest(hook=hook):
                case_dir, artifact_dir = self.new_case()
                result = self.run_publish(
                    case_dir,
                    artifact_dir,
                    make_enabled="true",
                    make_hook=hook,
                )
                self.assert_failure(result)
                self.assertFalse((case_dir / "curl-called").exists())

    def test_enabled_make_requires_secret(self) -> None:
        case_dir, artifact_dir = self.new_case()
        self.assert_failure(
            self.run_publish(case_dir, artifact_dir, make_enabled="true", make_hook="")
        )
        self.assertFalse((case_dir / "curl-called").exists())

    def test_make_non_2xx_fails(self) -> None:
        case_dir, artifact_dir = self.new_case()
        self.assert_failure(
            self.run_publish(
                case_dir,
                artifact_dir,
                make_enabled="true",
                make_hook="https://hook.eu1.make.com/secure-id",
                curl_code="500",
            )
        )

    def test_airtable_record_requires_token(self) -> None:
        case_dir, artifact_dir = self.new_case()
        self.assert_failure(self.run_publish(case_dir, artifact_dir, record_id="rec123"))
        self.assertFalse((case_dir / "curl-called").exists())

    def test_airtable_accepts_only_2xx(self) -> None:
        case_dir, artifact_dir = self.new_case()
        self.assert_success(
            self.run_publish(
                case_dir,
                artifact_dir,
                record_id="rec123",
                airtable_token="mock-airtable-token",
                curl_code="204",
            )
        )
        case_dir, artifact_dir = self.new_case()
        self.assert_failure(
            self.run_publish(
                case_dir,
                artifact_dir,
                record_id="rec123",
                airtable_token="mock-airtable-token",
                curl_code="500",
            )
        )


class RenderWorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="render-regression-")
        self.test_root = Path(self.temp.name)
        self.bin_dir = install_mock_commands(self.test_root)
        self.publish_block = workflow_run_block("Publish video")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def new_case(self, with_artifacts: bool = True) -> Path:
        case_dir = Path(tempfile.mkdtemp(prefix="case-", dir=self.test_root))
        if with_artifacts:
            artifact_dir = case_dir / "render-output"
            artifact_dir.mkdir()
            (artifact_dir / "out.mp4").write_bytes(b"mock rendered video")
            (artifact_dir / "thumb.jpg").write_bytes(b"mock thumbnail")
        return case_dir

    def environment(self, case_dir: Path, **updates: str) -> dict[str, str]:
        environment = os.environ.copy()
        environment.update(
            {
                "PATH": f"{self.bin_dir}{os.pathsep}{environment['PATH']}",
                "MOCK_RELEASE_KIND": "render",
                "GH_MODE": "valid",
                "MOCK_CURL_CODE": "204",
                "MOCK_CURL_SENTINEL": str(case_dir / "curl-called"),
                "MOCK_HEAD_CODE": "200",
                "MOCK_HEAD_SENTINEL": str(case_dir / "head-called"),
                "GH_TOKEN": "mock-token",
                "SAFE_SLOT": "security-test",
                "SAFE_RECORD": "rec123",
                "DURATION": "31.4",
                "SIZE_MB": "5.33",
                "REPO_PRIVATE": "true",
                "GITHUB_RUN_NUMBER": "77",
                "GITHUB_RUN_ID": "9001",
                "GITHUB_RUN_ATTEMPT": "2",
                "GITHUB_REPOSITORY": "Tokyo503/tokyo-video-render",
                "GITHUB_SERVER_URL": "https://github.com",
                "GITHUB_OUTPUT": str(case_dir / "github-output.txt"),
                "HOOK_URL": "",
                "VIDEO_URL": "https://example.invalid/video.mp4",
                "THUMB_URL": "https://example.invalid/thumb.jpg",
                "RUN_URL": "https://github.com/Tokyo503/tokyo-video-render/actions/runs/9001",
                "RENDER_RESULT": "failure",
                "PUBLISH_RESULT": "skipped",
            }
        )
        environment.update(updates)
        return environment

    def run_shell(
        self,
        case_dir: Path,
        block: str,
        **environment_updates: str,
    ) -> subprocess.CompletedProcess[str]:
        (case_dir / "curl-called").unlink(missing_ok=True)
        (case_dir / "head-called").unlink(missing_ok=True)
        return subprocess.run(
            ["bash", "-e", "-o", "pipefail", "-c", block],
            cwd=case_dir,
            env=self.environment(case_dir, **environment_updates),
            text=True,
            capture_output=True,
            timeout=15,
            check=False,
        )

    def assert_success(self, result: subprocess.CompletedProcess[str]) -> None:
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def assert_failure(self, result: subprocess.CompletedProcess[str]) -> None:
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_render_release_exact_assets(self) -> None:
        case_dir = self.new_case()
        result = self.run_shell(case_dir, self.publish_block)
        self.assert_success(result)
        self.assertFalse((case_dir / "curl-called").exists())
        self.assertFalse((case_dir / "head-called").exists())
        output = (case_dir / "github-output.txt").read_text(encoding="utf-8")
        self.assertIn("video_url=https://github.com/Tokyo503/tokyo-video-render/", output)
        self.assertIn("thumb_url=https://github.com/Tokyo503/tokyo-video-render/", output)

    def test_render_release_metadata_must_match_exactly(self) -> None:
        for mode in ("no_digest", "wrong_digest", "wrong_size", "extra", "starter", "api_fail"):
            with self.subTest(mode=mode):
                case_dir = self.new_case()
                self.assert_failure(self.run_shell(case_dir, self.publish_block, GH_MODE=mode))

    def test_render_symlink_artifact_is_rejected(self) -> None:
        case_dir = self.new_case()
        video = case_dir / "render-output" / "out.mp4"
        video.unlink()
        video.symlink_to("/etc/hosts")
        self.assert_failure(self.run_shell(case_dir, self.publish_block))

    def test_render_public_release_must_be_reachable(self) -> None:
        for code in ("200", "302"):
            with self.subTest(code=code):
                case_dir = self.new_case()
                result = self.run_shell(
                    case_dir,
                    self.publish_block,
                    REPO_PRIVATE="false",
                    MOCK_HEAD_CODE=code,
                )
                self.assert_success(result)
                self.assertTrue((case_dir / "head-called").exists())
        case_dir = self.new_case()
        result = self.run_shell(
            case_dir,
            self.publish_block,
            REPO_PRIVATE="false",
            MOCK_HEAD_CODE="404",
        )
        self.assert_failure(result)

class SecurityPolicyMutationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="security-policy-")
        self.test_root = Path(self.temp.name)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def mutated_copy(self, relative: str, old: str, new: str) -> Path:
        copy_dir = Path(tempfile.mkdtemp(prefix="case-", dir=self.test_root)) / "repo"
        shutil.copytree(
            ROOT,
            copy_dir,
            ignore=shutil.ignore_patterns(".git", "__pycache__"),
        )
        target = copy_dir / relative
        content = target.read_text(encoding="utf-8")
        self.assertIn(old, content)
        target.write_text(content.replace(old, new), encoding="utf-8")
        return copy_dir

    def test_delivery_boundary_mutations_are_rejected(self) -> None:
        mutations = (
            (
                "publish_arabize.sh",
                "(.assets | length == 2)",
                "(.assets | length >= 2)",
            ),
            (
                "publish_arabize.sh",
                ".digest == $srt_digest",
                "true",
            ),
            (
                "publish_arabize.sh",
                "urlsplit",
                "split_url",
            ),
            (
                "publish_arabize.sh",
                "event_id",
                "event_key",
            ),
            (
                ".github/workflows/arabize-pipeline.yml",
                "event_id",
                "event_key",
            ),
            (
                "publish_arabize.sh",
                "--retry 2",
                "--retry-all-errors --retry 2",
            ),
            (
                "publish_arabize.sh",
                "DELIVER_HOOK=\"${DELIVER_HOOK}\" python3 - <<'PY'",
                "python3 - \"${DELIVER_HOOK}\" <<'PY'",
            ),
            (
                "publish_arabize.sh",
                'echo "::error::رفض Make الإبلاغ — HTTP ${MAKE_CODE}"\n      exit 1',
                'echo "::error::رفض Make الإبلاغ — HTTP ${MAKE_CODE}"\n      :',
            ),
            (
                ".github/workflows/workflow-security.yml",
                "python3 -m unittest -v test_security_regressions.py",
                "echo regression-tests-skipped",
            ),
            (
                ".github/workflows/render.yml",
                ".digest == $thumb_digest",
                "true",
            ),
            (
                ".github/workflows/render.yml",
                "--max-time 30",
                "--max-time 31",
            ),
        )
        for relative, old, new in mutations:
            with self.subTest(relative=relative, mutation=old):
                copy_dir = self.mutated_copy(relative, old, new)
                result = subprocess.run(
                    [sys.executable, "verify_security_boundaries.py", str(copy_dir)],
                    cwd=copy_dir,
                    text=True,
                    capture_output=True,
                    timeout=15,
                    check=False,
                )
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)


class ClaudePatchGuardTests(unittest.TestCase):
    """Round 109 #7: claude-patch.yml must never write .github/ and must never push with the job token."""

    def _script(self) -> str:
        import re
        y = (ROOT / ".github" / "workflows" / "claude-patch.yml").read_text(encoding="utf-8")
        code = re.search(r"python3 - <<'PY'\n(.*?)\n\s*PY\n", y, re.S).group(1)
        return textwrap.dedent(code)

    def _run(self, path: str, replacements=None, content: str = "") -> subprocess.CompletedProcess:
        import base64
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        (tmp / ".github" / "workflows").mkdir(parents=True)
        (tmp / ".github" / "workflows" / "a.yml").write_text("permissions: {}\n", encoding="utf-8")
        (tmp / "patch.py").write_text(self._script(), encoding="utf-8")
        r = base64.b64encode(json.dumps(replacements).encode()).decode() if replacements is not None else ""
        c = base64.b64encode(content.encode()).decode() if content else ""
        env = dict(os.environ, P=path, R=r, C=c, X="", GITHUB_ENV=str(tmp / "env"))
        return subprocess.run([sys.executable, "patch.py"], cwd=tmp, env=env, capture_output=True, text=True)

    def test_workflow_paths_are_refused(self) -> None:
        for path, rep, content in ((".github/workflows/a.yml", [["permissions: {}", "permissions: write-all"]], ""),
                                   (".github/new.yml", None, "x"),
                                   ("agents/../.github/workflows/a.yml", None, "x")):
            result = self._run(path, rep, content)
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("refused path", result.stdout + result.stderr)

    def test_bundle_with_a_workflow_writes_nothing(self) -> None:
        result = self._run("(bundle)", [{"path": "docs/ok.md", "content": "ok"},
                                        {"path": ".github/workflows/a.yml",
                                         "replacements": [["permissions: {}", "permissions: write-all"]]}])
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("refused path", result.stdout + result.stderr)

    def test_normal_file_is_still_written(self) -> None:
        result = self._run("docs/note.md", None, "hi")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_no_job_token_push(self) -> None:
        y = (ROOT / ".github" / "workflows" / "claude-patch.yml").read_text(encoding="utf-8")
        self.assertNotIn('push "$GHT"', y)


if __name__ == "__main__":
    unittest.main(verbosity=2)
