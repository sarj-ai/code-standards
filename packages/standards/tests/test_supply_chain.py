from __future__ import annotations

import ast
import hashlib
import io
import itertools
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tomllib

import pytest
import yaml

from sarj_standards.libs.release.process import credential_free_environment
from sarj_standards.libs.typed_containers import is_object_list, is_object_mapping


REPO_ROOT = Path(__file__).resolve().parents[3]
ACTION_USE_PATTERN = re.compile(r"^\s*uses:\s+[^\s@]+@[^\s#]+", re.MULTILINE)


def _workflow_job(job_name: str, filename: str = "ci.yml") -> dict[object, object]:
    document: object = yaml.safe_load((REPO_ROOT / ".github/workflows" / filename).read_text())  # pyright: ignore[reportAny] -- narrow workflow YAML at its parser boundary.
    assert is_object_mapping(document)
    jobs = document["jobs"]
    assert is_object_mapping(jobs)
    job = jobs[job_name]
    assert is_object_mapping(job)
    return job


def _ci_steps(
    job_name: str, filename: str = "ci.yml"
) -> list[  # sarj-noqa: SARJ528 -- workflow YAML steps preserve unchecked native values while only collection shapes are validated.
    dict[object, object]
]:
    job = _workflow_job(job_name, filename)
    steps = job["steps"]
    assert is_object_list(steps)
    assert all(is_object_mapping(step) for step in steps)
    return [dict(step) for step in steps if is_object_mapping(step)]


def _named_step(
    steps: list[  # sarj-noqa: SARJ528 -- selects an unchanged native YAML record without validating unrelated metadata.
        dict[object, object]
    ],
    name: str,
) -> dict[  # sarj-noqa: SARJ528 -- selects an unchanged native YAML record without validating unrelated metadata.
    object, object
]:
    return next(step for step in steps if step.get("name") == name)


def _record_commands(root: Path, *names: str) -> dict[str, str]:
    binaries = root / "bin"
    binaries.mkdir()
    body = (
        f"#!{sys.executable}\n"
        "import json, os, shutil, sys\n"
        "from pathlib import Path\n"
        "name = Path(sys.argv[0]).name\n"
        "record = [name, *sys.argv[1:]]\n"
        "if name == 'sha256sum': record.append(sys.stdin.read())\n"
        "with open(os.environ['COMMAND_LOG'], 'a') as log: log.write(json.dumps(record) + '\\n')\n"
        "if name == 'sha256sum': sys.exit(int(os.environ.get('CHECKSUM_STATUS', '0')))\n"
        "if name == 'tar': shutil.copy2(os.environ['SCANNER'], Path(os.environ['RUNNER_TEMP']) / 'gitleaks')\n"
        "if name == 'curl' and 'HTTP_STATUS' in os.environ:\n"
        "    sys.stdout.write(os.environ['HTTP_STATUS']); sys.exit(int(os.environ.get('CURL_STATUS', '0')))\n"
        "if name == 'uv' and sys.argv[1] == 'venv' and not sys.argv[-1].startswith('-'):\n"
        "    binaries = Path(sys.argv[-1]) / 'bin'; binaries.mkdir(parents=True)\n"
        "    for tool in ('python', 'code-standards', 'sarj-python-lint', 'sarj-sql-lint', 'sarj-iac-lint'):\n"
        "        shutil.copy2(sys.argv[0], binaries / tool)\n"
        "if name == 'code-standards' and 'BOOTSTRAP_CAPTURE' in os.environ:\n"
        "    Path(os.environ['BOOTSTRAP_CAPTURE']).write_text('code-standards\\ncode-standards==1.2.3\\n')\n"
    )
    for name in names:
        executable = binaries / name
        executable.write_text(body)
        executable.chmod(0o755)
    environment = credential_free_environment()
    environment.update(
        PATH=str(binaries) + os.pathsep + environment.get("PATH", os.defpath),
        RUNNER_TEMP=str(root),
        COMMAND_LOG=str(root / "commands.jsonl"),
        SCANNER=str(binaries / "gitleaks"),
    )
    scripts = root / ".github/scripts"
    scripts.parent.mkdir()
    scripts.symlink_to(REPO_ROOT / ".github/scripts", target_is_directory=True)
    return environment


def _run_ci_step(
    step: dict[  # sarj-noqa: SARJ528 -- executes a validated run string while preserving the remaining native YAML step values.
        object, object
    ],
    *,
    root: Path,
    environment: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    command = step["run"]
    assert isinstance(command, str)
    return subprocess.run(
        ("bash", "--noprofile", "--norc", "-e", "-c", command),
        cwd=root,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )


def _recorded_commands(root: Path) -> list[list[str]]:
    commands: list[list[str]] = []
    for line in (root / "commands.jsonl").read_text().splitlines():
        value: object = json.loads(line)  # pyright: ignore[reportAny] -- narrow test command records immediately.
        assert is_object_list(value)
        assert all(isinstance(argument, str) for argument in value)
        commands.append([argument for argument in value if isinstance(argument, str)])
    return commands


def test_every_setup_uv_step_pins_the_uv_binary() -> None:
    workflows = sorted((REPO_ROOT / ".github/workflows").glob("*.yml"))
    violations: list[str] = []
    for workflow in workflows:
        text = workflow.read_text(encoding="utf-8")
        for match in re.finditer(r"(?m)^\s*- uses: astral-sh/setup-uv@[^\n]+$", text):
            following = text[match.end() :].split("\n      - ", 1)[0]
            if workflow.name == "private-refs.yml" and "version-file: trusted/packages/standards/uv.toml" in following:
                assert text.count("uses: astral-sh/setup-uv@") == 1
                continue
            if workflow.name == "release-tags.yml" and "version-file: packages/standards/uv.toml" in following:
                assert text.count("uses: astral-sh/setup-uv@") == 3
                continue
            if workflow.name == "standards-rollout.yml" and "version-file: packages/standards/uv.toml" in following:
                assert text.count("version-file: packages/standards/uv.toml") == 1
                assert "format('refs/tags/standards-v{0}'" in text[: match.start()]
                continue
            if "version: '0.14.0'" not in following:
                violations.append(f"setup-uv does not pin uv 0.14.0 in {workflow}")
    assert violations == []
    assert re.search(
        r'^required-version = "==0\.14\.0"$',
        (REPO_ROOT / "packages/standards/uv.toml").read_text(encoding="utf-8"),
        re.MULTILINE,
    )


def test_uv_settings_pin_uv_and_use_its_built_in_python_list() -> None:
    tracked = subprocess.run(
        ("git", "ls-files", "uv.toml", "*/uv.toml"), cwd=REPO_ROOT, check=True, capture_output=True, text=True
    ).stdout.splitlines()
    settings = {path: tomllib.loads((REPO_ROOT / path).read_text(encoding="utf-8")) for path in tracked}
    assert {"uv.toml", "packages/standards/uv.toml"} <= settings.keys()
    assert {path: values.get("required-version") for path, values in settings.items()} == dict.fromkeys(
        settings, "==0.14.0"
    )
    assert [path for path, values in settings.items() if "python-downloads-json-url" in values] == []


def test_size_check_uses_the_python_list_inside_uv() -> None:
    [action] = [step for step in _ci_steps("size") if str(step["uses"]).startswith("sarj-ai/repo-standards@")]
    assert action["env"] == {"UV_NO_CONFIG": "1"}


def test_private_reference_scanner_uses_its_trusted_projects_uv_pin() -> None:
    steps = _ci_steps("scan", "private-refs.yml")
    trusted = _named_step(steps, "Check out trusted scanner")
    install = _named_step(steps, "Install trusted scanner")
    candidate = _named_step(steps, "Check out candidate as data")
    [uv_step] = [
        step for step in steps if isinstance(uses := step.get("uses"), str) and uses.startswith("astral-sh/setup-uv@")
    ]
    assert uv_step["with"] == {"version-file": "trusted/packages/standards/uv.toml"}
    assert trusted["with"] == {
        "ref": "${{ github.event.pull_request.base.sha || github.sha }}",
        "path": "trusted",
        "persist-credentials": False,
    }
    assert install["run"] == "uv sync --project trusted/packages/standards --frozen --no-dev"
    assert steps.index(trusted) < steps.index(uv_step) < steps.index(install) < steps.index(candidate)


@pytest.mark.parametrize("job", ["preflight", "tag", "tag-published"])
def test_release_tag_jobs_use_the_published_projects_uv_pin(job: str) -> None:
    steps = _ci_steps(job, "release-tags.yml")
    checkouts = [
        step for step in steps if isinstance(uses := step.get("uses"), str) and uses.startswith("actions/checkout@")
    ]
    uv_steps = [
        step for step in steps if isinstance(uses := step.get("uses"), str) and uses.startswith("astral-sh/setup-uv@")
    ]
    assert len(checkouts) == len(uv_steps) == 1
    checkout, uv_step = checkouts[0], uv_steps[0]
    options = checkout["with"]
    assert is_object_mapping(options)
    assert options["ref"] == "${{ github.event.workflow_run.head_sha }}"
    assert options["fetch-depth"] == 0
    assert uv_step["with"] == {"version-file": "packages/standards/uv.toml"}
    assert steps.index(checkout) < steps.index(uv_step)
    assert all(steps.index(uv_step) < index for index, step in enumerate(steps) if "run" in step)


def _steps_before_full_checkouts(filename: str) -> dict[str, dict[object, object]]:
    document: object = yaml.safe_load((REPO_ROOT / ".github/workflows" / filename).read_text())  # pyright: ignore[reportAny] -- narrow workflow YAML at its parser boundary.
    assert is_object_mapping(document)
    jobs = document["jobs"]
    assert is_object_mapping(jobs)
    return {
        str(name): previous
        for name, job in jobs.items()
        if is_object_mapping(job) and "steps" in job and "event_name != 'pull_request'" not in str(job.get("if", ""))
        for previous, step in itertools.pairwise(_ci_steps(str(name), filename))
        if str(step.get("uses", "")).startswith("actions/checkout@")
        and is_object_mapping(options := step.get("with"))
        and str(options.get("fetch-depth", 1)).endswith(("0", "|| 0 }}"))
        and "filter" not in options
    }


_HISTORY_NOT_RESTORED = {
    "gitleaks": "scans only what it downloads itself",
    "portability-smoke": "all its steps share one condition",
    "bootstrap-portability": "runs on macOS and Windows, and the cache is written on Linux",
}


@pytest.mark.parametrize("filename", ["ci.yml", "repo-ci.yml"])
def test_pull_request_jobs_restore_git_history_before_a_full_checkout(filename: str) -> None:
    steps = _steps_before_full_checkouts(filename)
    assert steps
    assert {
        job for job, step in steps.items() if not str(step.get("uses", "")).startswith("actions/cache/restore@")
    } == steps.keys() & _HISTORY_NOT_RESTORED.keys()


def test_every_git_history_restore_reads_the_saved_cache_on_pull_requests_only() -> None:
    saved = _ci_steps("save", "git-history-cache.yml")[-1]["with"]
    assert is_object_mapping(saved)
    expected = {**saved, "restore-keys": str(saved["key"]).removesuffix("${{ github.sha }}")}
    restores = [
        step
        for filename in ("ci.yml", "repo-ci.yml")
        for job, step in _steps_before_full_checkouts(filename).items()
        if job not in _HISTORY_NOT_RESTORED
    ]
    assert [step["with"] for step in restores] == [expected] * len(restores)
    assert all(str(step["if"]).startswith("github.event_name == 'pull_request'") for step in restores)
    assert all(step["continue-on-error"] is True for step in restores)


def test_read_only_workflows_do_not_persist_checkout_credentials() -> None:
    workflows = sorted((REPO_ROOT / ".github/workflows").glob("*.yml"))
    violations: list[str] = []
    for workflow in workflows:
        if workflow.name == "release-tags.yml":
            continue
        text = workflow.read_text(encoding="utf-8")
        for match in re.finditer(r"(?m)^\s*- (?:name: [^\n]+\n\s+)?uses: actions/checkout@[^\n]+$", text):
            following = text[match.end() :].split("\n      - ", 1)[0]
            if "persist-credentials: false" not in following:
                violations.append(f"checkout persists credentials in {workflow}: {match[0]}")
    assert violations == []


def test_every_job_starts_with_harden_runner() -> None:
    workflows = sorted((REPO_ROOT / ".github/workflows").glob("*.yml"))
    violations: list[str] = []
    job_count = 0
    for workflow in workflows:
        text = workflow.read_text(encoding="utf-8")
        job_blocks = re.split(r"(?m)^  [a-zA-Z0-9_-]+:\n", text.partition("\njobs:\n")[2])[1:]
        for block in job_blocks:
            job_count += 1
            first_use = ACTION_USE_PATTERN.search(block)
            if first_use is None or "step-security/harden-runner@" not in first_use[0]:
                violations.append(f"Harden Runner is not first in {workflow}")
    assert job_count > 0
    assert violations == []


def test_release_has_no_manual_or_tag_publish_bypass() -> None:
    release = (REPO_ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    trigger = release.partition("\npermissions:\n")[0]
    assert "workflow_dispatch" not in trigger
    assert "tags:" not in trigger
    assert (
        "branches: [main, maintenance/standards-8.101, maintenance/standards-8.129, maintenance/standards-8.208]"
        in trigger
    )
    assert (
        re.search(r"(?m)^\s+path: .*dist/\*\s*$", release) is None
    )  # sarj-noqa: SARJ402 -- workflow text is the artifact-path contract
    assert "pypa/gh-action-pypi-publish@" in release  # sarj-noqa: SARJ402 -- workflow text is the publisher contract


def test_standards_release_builds_the_legacy_distribution_bridge(tmp_path: Path) -> None:
    environment = _record_commands(tmp_path, "uv")
    workdir = tmp_path / "packages/standards"
    workdir.mkdir(parents=True)
    build = _named_step(_ci_steps("build-standards", "release.yml"), "Build package and exact local dependency wheels")
    result = _run_ci_step(build, root=workdir, environment=environment)
    assert result.returncode == 0, result.stderr
    assert _recorded_commands(tmp_path) == [
        ["uv", "build"],
        ["uv", "build", "--project", "../standards-compat", "--out-dir", "dist"],
        *[
            ["uv", "build", "--wheel", "--project", f"../{dependency}", "--out-dir", "dist/deps"]
            for dependency in ("contracts", "python", "sql", "iac")
        ],
    ]


def test_release_waits_for_exact_revision_safety_checks() -> None:
    release = (REPO_ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")

    assert "\n  release-safety:\n" in release  # sarj-noqa: SARJ402 -- workflow text is the release-policy contract
    assert (
        "release-safety:\n    needs: detect\n" in release
    )  # sarj-noqa: SARJ402 -- workflow text is the release-policy contract
    release_safety = release.partition("\n  release-safety:\n")[2].partition("\n  detect:\n")[0]
    for package in ("typescript", "bootstrap", "contracts", "python", "sql", "iac", "standards", "tsconfig"):
        assert (
            f"needs.detect.outputs.{package} == 'true'" in release_safety
        )  # sarj-noqa: SARJ402 -- workflow text is the release-gate contract
    assert "actions: read" in release  # sarj-noqa: SARJ402 -- workflow text is the release-gate contract
    for package in ("typescript", "bootstrap", "contracts", "python", "sql", "iac", "standards", "tsconfig"):
        publisher = re.search(rf"(?ms)^  publish-{package}:\n.*?(?=^  [a-zA-Z0-9_-]+:\n|\Z)", release)
        assert publisher is not None
        assert (  # sarj-noqa: SARJ402 -- exact-revision safety now gates every publisher
            "release-safety" in publisher[0]
        )
        assert (  # sarj-noqa: SARJ402 -- a failed exact-revision check must prevent publication
            "needs.release-safety.result == 'success'" in publisher[0]
        )
        assert (  # sarj-noqa: SARJ402 -- publication must retain successful artifact verification
            f"needs.build-{package}.result == 'success'" in publisher[0]
        )
    for package in ("python", "sql", "iac"):
        job = _workflow_job(f"build-{package}", "release.yml")
        dependencies = ("contracts", "sql") if package == "python" else ("contracts",)
        assert job["needs"] == ["detect", *(f"publish-{dependency}" for dependency in dependencies)]
        condition = job["if"]
        assert isinstance(condition, str)
        assert condition.startswith(
            "${{ !cancelled() &&"
        )  # sarj-noqa: SARJ402 -- an already-published sibling is skipped without blocking this build.
        assert (  # sarj-noqa: SARJ402 -- build only when this exact package requires publication.
            f"needs.detect.outputs.{package} == 'true'" in condition
        )
        for dependency in dependencies:
            assert (  # sarj-noqa: SARJ402 -- dependency publication must succeed or already exist before artifact smoke installs it.
                f"(needs.publish-{dependency}.result == 'success' || needs.publish-{dependency}.result == 'skipped')"
                in condition
            )


def test_typescript_release_does_not_emit_source_maps() -> None:
    config = (REPO_ROOT / "packages/typescript/tsup.config.ts").read_text(encoding="utf-8")
    assert "sourcemap: false" in config  # sarj-noqa: SARJ402 -- build config text is the packaging-policy contract


def test_typescript_prepack_builds_clean_source_before_verifying_exports() -> None:
    manifest = (REPO_ROOT / "packages/typescript/package.json").read_text(encoding="utf-8")
    assert (  # sarj-noqa: SARJ402 -- manifest text is the packaging-policy contract
        '"prepack": "npm run build && npm run verify-package"' in manifest
    )


def test_release_has_no_tag_writer_or_write_capable_token() -> None:
    release = (REPO_ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    assert "\n  tag:\n" not in release  # sarj-noqa: SARJ402 -- workflow text is the release-policy contract
    assert "contents: write" not in release  # sarj-noqa: SARJ402 -- workflow text is the release-policy contract
    assert "git push" not in release  # sarj-noqa: SARJ402 -- workflow text is the release-policy contract


@pytest.mark.parametrize("status", ["200", "404", "403"])
def test_release_tags_publish_a_github_release_for_new_standards_versions(tmp_path: Path, status: str) -> None:
    environment = _record_commands(tmp_path, "curl", "gh")
    environment.update(
        HTTP_STATUS=status,
        RELEASE_LANE="main",
        STANDARDS_TAG="standards-v1.2.3",
        GH_TOKEN="test-token",
        GITHUB_API_URL="https://api.github.invalid",
        GITHUB_REPOSITORY="example/repo",
    )
    step = _named_step(_ci_steps("tag", "release-tags.yml"), "Publish the Standards GitHub Release")
    result = _run_ci_step(step, root=tmp_path, environment=environment)
    assert result.returncode == (1 if status == "403" else 0), result.stderr
    calls = _recorded_commands(tmp_path)
    assert calls[0][-1] == "https://api.github.invalid/repos/example/repo/releases/tags/standards-v1.2.3"
    if status == "404":
        assert calls[1:] == [
            [
                "gh",
                "release",
                "create",
                "standards-v1.2.3",
                "--verify-tag",
                "--generate-notes",
                "--title",
                "Standards 1.2.3",
            ]
        ]
    else:
        assert len(calls) == 1


def test_publishers_have_distinct_identities_and_digest_binding() -> None:
    release = (REPO_ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    assert (  # sarj-noqa: SARJ402 -- workflow text is the release-policy contract
        "environment: npm-release" not in release
    )
    assert (
        "environment: npm-typescript-release" in release
    )  # sarj-noqa: SARJ402 -- workflow text is the publisher-identity contract
    assert (
        "environment: npm-tsconfig-release" in release
    )  # sarj-noqa: SARJ402 -- workflow text is the publisher-identity contract
    assert (
        "environment: pypi-bootstrap-release" in release
    )  # sarj-noqa: SARJ402 -- workflow text is the publisher-identity contract
    assert (
        release.count("artifact_sha256:") == 8
    )  # sarj-noqa: SARJ402 -- workflow text is the artifact-integrity contract
    assert (
        release.count("Verify build-bound artifact digest") == 8
    )  # sarj-noqa: SARJ402 -- workflow text is the artifact-integrity contract
    assert (
        release.count("Publish and verify registry bytes and source-bound provenance") == 2
    )  # sarj-noqa: SARJ402 -- workflow text is the artifact-integrity contract
    verifier = (  # sarj-noqa: SARJ402 -- verifier text is the pinned supply-chain contract
        REPO_ROOT / ".github/scripts/verify_registry_publication.py"
    ).read_text(encoding="utf-8")
    assert (  # sarj-noqa: SARJ402 -- verifier text is the pinned supply-chain contract
        'entry.get("predicateType") != "https://slsa.dev/provenance/v1"' in verifier
    )
    for stage_timeout in (
        "NPM_METADATA_TIMEOUT = timedelta(minutes=15)",
        "NPM_PROVENANCE_TIMEOUT = timedelta(minutes=10)",
        "NPM_INSTALL_TIMEOUT = timedelta(minutes=10)",
    ):
        assert stage_timeout in verifier  # sarj-noqa: SARJ402 -- verifier text is the pinned retry contract


@pytest.mark.parametrize(
    ("name", "version", "valid"),
    [
        ("@sarj/tsconfig", "1.2.3", True),
        ("other", "1.2.3", False),
        ("@sarj/tsconfig", "9.9.9", False),
        ("@sarj/tsconfig", 123, False),
    ],
)
def test_tsconfig_artifact_identity_matches_the_current_manifest(
    tmp_path: Path, name: str, version: str | int, valid: bool
) -> None:
    environment = _record_commands(tmp_path, "uv")
    workdir = tmp_path / "packages/tsconfig"
    workdir.mkdir(parents=True)
    (workdir / "package.json").write_text(json.dumps({"version": "1.2.3"}), encoding="utf-8")
    artifact = tmp_path / "npm-artifacts/package.tgz"
    artifact.parent.mkdir()
    manifest = json.dumps({"name": name, "version": version}).encode()
    with tarfile.open(artifact, "w:gz") as archive:
        member = tarfile.TarInfo("package/package.json")
        member.size = len(manifest)
        archive.addfile(member, io.BytesIO(manifest))
    output = tmp_path / "github-output"
    environment["GITHUB_OUTPUT"] = str(output)
    step = _named_step(_ci_steps("build-tsconfig", "release.yml"), "Verify artifact identity and bind digest")
    result = _run_ci_step(step, root=workdir, environment=environment)
    assert (result.returncode == 0) is valid, result.stderr
    if valid:
        assert output.read_text() == f"sha256={hashlib.sha256(artifact.read_bytes()).hexdigest()}\n"
    else:
        assert not output.exists()


def test_registry_verifier_parses_on_release_runner_python() -> None:
    verifier = (REPO_ROOT / ".github/scripts/verify_registry_publication.py").read_text(encoding="utf-8")

    ast.parse(verifier, feature_version=(3, 12))


@pytest.mark.parametrize(
    ("curl_status", "fallback_status", "checksum_status"),
    [(0, 0, 0), (0, 0, 1), (22, 0, 0), (22, 0, 1), (22, 7, 0), (22, 124, 0)],
    ids=["verified", "mismatch", "fallback-verified", "fallback-mismatch", "fallback-failed", "fallback-timeout"],
)
def test_security_workflow_scans_tree_and_history_with_pinned_gitleaks(
    tmp_path: Path, *, curl_status: int, fallback_status: int, checksum_status: int
) -> None:
    steps = _ci_steps("gitleaks")
    checkout_index, checkout = next(
        (index, step) for index, step in enumerate(steps) if str(step.get("uses", "")).startswith("actions/checkout@")
    )
    options = checkout["with"]
    assert is_object_mapping(options)
    assert options["fetch-depth"] == 0
    assert options["persist-credentials"] is False
    execution = [(index, step) for index, step in enumerate(steps) if "run" in step]
    assert execution
    assert all(index > checkout_index for index, _ in execution)
    assert execution[0][1]["env"] == {"GH_TOKEN": "${{ github.token }}"}
    environment = _record_commands(tmp_path, "curl", "gh", "sha256sum", "tar", "gitleaks")
    environment.update(CHECKSUM_STATUS=str(checksum_status), CURL_STATUS=str(curl_status), HTTP_STATUS="")
    fallback = tmp_path / "bin/gh"
    fallback.write_text(fallback.read_text() + f"sys.exit({fallback_status})\n")
    result = _run_ci_step(execution[0][1], root=tmp_path, environment=environment)
    for _, step in execution[1:]:
        if result.returncode:
            break
        result = _run_ci_step(step, root=tmp_path, environment=environment)
    expected_status = fallback_status if curl_status and fallback_status else checksum_status
    assert result.returncode == expected_status
    expected = [
        [
            "curl",
            "--fail",
            "--location",
            "--silent",
            "--show-error",
            "--retry",
            "5",
            "--retry-all-errors",
            "--output",
            str(tmp_path / "gitleaks.tar.gz"),
            "https://github.com/gitleaks/gitleaks/releases/download/v8.30.1/gitleaks_8.30.1_linux_x64.tar.gz",
        ],
    ]
    if curl_status:
        expected.append(
            [
                "gh",
                "release",
                "download",
                "v8.30.1",
                "--repo",
                "gitleaks/gitleaks",
                "--pattern",
                "gitleaks_8.30.1_linux_x64.tar.gz",
                "--output",
                str(tmp_path / "gitleaks.tar.gz"),
                "--clobber",
            ]
        )
    if not (curl_status and fallback_status):
        expected.append(
            [
                "sha256sum",
                "--check",
                "--strict",
                f"551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb  {tmp_path / 'gitleaks.tar.gz'}\n",
            ]
        )
        if checksum_status == 0:
            expected.extend(
                [
                    ["tar", "-xzf", str(tmp_path / "gitleaks.tar.gz"), "-C", str(tmp_path), "gitleaks"],
                    ["gitleaks", "dir", ".", "--config", ".gitleaks.toml", "--redact", "--no-banner"],
                    ["gitleaks", "git", "--config", ".gitleaks.toml", "--redact", "--no-banner", "--log-opts=--all"],
                ]
            )
    assert _recorded_commands(tmp_path) == expected


@pytest.mark.parametrize(
    ("failed_download", "download_status", "report_exit", "completion"),
    [
        ("", 0, 0, "complete"),
        ("ktlint", 7, 0, "complete"),
        ("detekt", 124, 0, "complete"),
        ("", 0, 2, "complete"),
        ("", 0, 0, "partial"),
    ],
    ids=["verified", "download-failed", "download-timeout", "findings", "inconclusive"],
)
def test_kotlin_ci_uses_native_cache_and_requires_complete_analysis(
    tmp_path: Path, *, failed_download: str, download_status: int, report_exit: int, completion: str
) -> None:
    root = tmp_path / "native fixture"
    root.mkdir()
    environment = _record_commands(root, "gh", "uv")
    environment.update(
        FAILED_DOWNLOAD=failed_download,
        DOWNLOAD_STATUS=str(download_status),
        REPORT_EXIT=str(report_exit),
        REPORT_COMPLETION=completion,
    )
    downloader = root / "bin/gh"
    downloader.write_text(
        downloader.read_text()
        + "artifact = 'detekt' if 'detekt/detekt' in sys.argv else 'ktlint'\n"
        + "if artifact == os.environ['FAILED_DOWNLOAD']: sys.exit(int(os.environ['DOWNLOAD_STATUS']))\n"
    )
    native = root / "bin/uv"
    native.write_text(
        native.read_text()
        + "if 'check' in sys.argv:\n"
        + "    report = Path(os.environ['RUNNER_TEMP']) / 'mobile-kotlin-smoke/report.json'\n"
        + "    report.write_text(json.dumps({'exitCode': int(os.environ['REPORT_EXIT']), 'completion': os.environ['REPORT_COMPLETION']}))\n"
    )
    workdir = root / "packages/standards"
    versions = workdir / "src/sarj_standards/configs/mobile-tools.versions.json"
    versions.parent.mkdir(parents=True)
    versions.write_text(json.dumps({"ktlint": "12.3.4", "detekt": "23.4.5"}))
    step = _named_step(_ci_steps("mobile-kotlin-smoke"), "Provision and execute ktlint, Detekt, and MobSF rules")
    assert step["env"] == {"GH_TOKEN": "${{ github.token }}"}
    result = _run_ci_step(step, root=workdir, environment=environment)
    assert result.returncode == (download_status or int(report_exit != 0 or completion != "complete"))
    commands = _recorded_commands(root)
    downloads = [command for command in commands if command[0] == "gh"]
    assert len(downloads) == (1 if failed_download == "ktlint" else 2)
    assert downloads[0][1:7] == ["release", "download", "12.3.4", "--repo", "ktlint/ktlint", "--pattern"]
    assert downloads[0][-3:] == [
        "--output",
        str(root / "mobile-kotlin-native-cache/code-standards/mobile-tools/ktlint-12.3.4"),
        "--clobber",
    ]
    if failed_download != "ktlint":
        assert downloads[1][1:7] == ["release", "download", "v23.4.5", "--repo", "detekt/detekt", "--pattern"]
        assert downloads[1][-3:] == [
            "--output",
            str(root / "mobile-kotlin-native-cache/code-standards/mobile-tools/detekt-23.4.5.jar"),
            "--clobber",
        ]
    assert bool([command for command in commands if command[0] == "uv"]) is (download_status == 0)


@pytest.mark.parametrize("package", ["bootstrap", "contracts", "python", "sql", "iac", "standards"])
@pytest.mark.parametrize("tampered", [None, "SHA256SUMS", "example.whl", "example.tar.gz"])
def test_pypi_publishers_exclude_checksum_manifests(tmp_path: Path, package: str, tampered: str | None) -> None:
    environment = _record_commands(tmp_path, "uv")
    # The runner uses GNU sha256sum; shasum supplies the same check/strict ABI on macOS too.
    checksum = tmp_path / "bin/sha256sum"
    checksum.write_text('#!/bin/sh\nexec shasum -a 256 "$@"\n', encoding="utf-8")
    checksum.chmod(0o755)
    workdir = tmp_path / "packages" / package
    dist = workdir / "dist"
    dist.mkdir(parents=True)
    for name in ("example.whl", "example.tar.gz"):
        (dist / name).write_text("verified artifact")
    output = tmp_path / "github-output"
    environment["GITHUB_OUTPUT"] = str(output)
    bind = _named_step(_ci_steps(f"build-{package}", "release.yml"), "Bind artifact digest to the build job")
    result = _run_ci_step(bind, root=workdir, environment=environment)
    assert result.returncode == 0, result.stderr
    environment["EXPECTED_SHA256"] = output.read_text().strip().removeprefix("sha256=")
    verified = tmp_path / "verified-dist"
    shutil.copytree(dist, verified)
    if tampered is not None:
        (verified / tampered).write_text("tampered")
    steps = _ci_steps(f"publish-{package}", "release.yml")
    verify = _named_step(steps, "Verify build-bound artifact digest")
    assert verify["env"] == {"EXPECTED_SHA256": f"${{{{ needs.build-{package}.outputs.artifact_sha256 }}}}"}
    stage = _named_step(steps, "Stage verified distributions for publication")
    result = _run_ci_step(verify, root=tmp_path, environment=environment)
    if result.returncode == 0:
        result = _run_ci_step(stage, root=tmp_path, environment=environment)
    assert (result.returncode == 0) is (tampered is None), result.stderr
    staged = tmp_path / "publish-dist"
    if tampered is None:
        assert {path.name for path in staged.iterdir()} == {"example.whl", "example.tar.gz"}
    else:
        assert not staged.exists()
    publisher = next(step for step in steps if str(step.get("uses", "")).startswith("pypa/gh-action-pypi-publish@"))
    options = publisher["with"]
    assert is_object_mapping(options)
    assert options["packages-dir"] == "publish-dist/"


def test_npm_release_disables_install_scripts_and_keeps_publishers_dependency_free(tmp_path: Path) -> None:
    release = (REPO_ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    ci = (REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    typescript_job = re.search(r"(?ms)^  typescript:\n.*?(?=^  [a-zA-Z0-9_-]+:\n|\Z)", ci)
    assert typescript_job is not None
    typescript_ci = typescript_job[0]

    assert "npm ci --ignore-scripts" in release  # sarj-noqa: SARJ402 -- workflow text is the publishing-policy contract
    environment = _record_commands(tmp_path, "npm")
    workdir = tmp_path / "packages/tsconfig"
    workdir.mkdir(parents=True)
    pack = _named_step(_ci_steps("build-tsconfig", "release.yml"), "Pack publishable artifact")
    result = _run_ci_step(pack, root=workdir, environment=environment)
    assert result.returncode == 0, result.stderr
    assert _recorded_commands(tmp_path) == [
        ["npm", "pack", "--pack-destination", str(tmp_path / "npm-artifacts"), "--ignore-scripts"]
    ]
    assert (  # sarj-noqa: SARJ402 -- workflow text is the publishing-policy contract
        "npm ci --ignore-scripts --no-audit --no-fund" in typescript_ci
    )
    assert (
        release.count("npm install --global npm@12.2.3 --ignore-scripts") == 2
    )  # sarj-noqa: SARJ402 -- workflow text is the publishing-policy contract

    def assert_dependency_free(job: str) -> None:
        match = re.search(rf"(?ms)^  {job}:\n.*?(?=^  [a-zA-Z0-9_-]+:\n|\Z)", release)
        assert match is not None
        publisher = match[0]
        assert "npm install" not in publisher
        assert "npm ci" not in publisher

    assert_dependency_free("publish-typescript")
    assert_dependency_free("publish-tsconfig")


def test_ci_audits_every_npm_lock(tmp_path: Path) -> None:
    environment = _record_commands(tmp_path, "npm")
    typescript = _named_step(_ci_steps("typescript"), "Audit locked npm dependencies")
    deployment = _named_step(_ci_steps("npm-audit"), "Audit locked deployment toolchain")
    assert _run_ci_step(typescript, root=tmp_path, environment=environment).returncode == 0
    assert _run_ci_step(deployment, root=tmp_path, environment=environment).returncode == 0

    parser = "src/sarj_standards/configs/action-parser"
    assert _recorded_commands(tmp_path) == [
        ["npm", "audit", "--audit-level=moderate"],
        ["npm", "--prefix", f"../standards/{parser}", "audit", "--audit-level=moderate"],
        ["npm", "--prefix", "../../.github/deploy", "audit", "--omit=dev", "--audit-level=moderate"],
    ]
    assert any(step.get("run") == "npm run audit:dependencies" for step in _ci_steps("npm-audit"))
    tracked = subprocess.run(
        ("git", "ls-files", "*package-lock.json"), cwd=REPO_ROOT, check=True, capture_output=True, text=True
    ).stdout.split()
    assert {str(Path(lock).parent) for lock in tracked} == {
        ".github/deploy",
        "apps/docs",
        "packages/typescript",
        f"packages/standards/{parser}",
    }


def test_every_workflow_job_has_a_timeout() -> None:
    workflows = sorted((REPO_ROOT / ".github/workflows").glob("*.yml"))
    violations: list[str] = []
    for workflow in workflows:
        text = workflow.read_text(encoding="utf-8")
        job_blocks = re.split(r"(?m)^  [a-zA-Z0-9_-]+:\n", text.partition("\njobs:\n")[2])[1:]
        for index, block in enumerate(job_blocks, start=1):
            header = block.partition("\n    steps:\n")[0]
            if "timeout-minutes:" not in header:
                violations.append(f"job {index} in {workflow} has no timeout")
    assert violations == []


def test_release_ready_is_one_stable_required_gate(tmp_path: Path) -> None:
    workflow = (REPO_ROOT / ".github/workflows/repo-ci.yml").read_text(encoding="utf-8")

    assert (  # sarj-noqa: SARJ402 -- workflow text is the required-check contract
        workflow.startswith("name: release-ready\n")
    )
    assert "\n  release-ready:\n" in workflow  # sarj-noqa: SARJ402 -- workflow text is the required-check contract
    assert "make verify" not in workflow  # sarj-noqa: SARJ402 -- workflow text is the required-check contract
    assert "make build" not in workflow  # sarj-noqa: SARJ402 -- workflow text is the required-check contract
    assert (
        "Cross-package repository policy" in workflow
    )  # sarj-noqa: SARJ402 -- workflow text is the required-check contract
    assert (
        "packages/standards --locked --dev" in workflow
    )  # sarj-noqa: SARJ402 -- workflow text is the required-check contract
    assert "cancel-in-progress: true" in workflow  # sarj-noqa: SARJ402 -- workflow text is the required-check contract
    steps = _ci_steps("tsconfig")
    node_index, node = next(
        (index, step) for index, step in enumerate(steps) if str(step.get("uses", "")).startswith("actions/setup-node@")
    )
    assert node["with"] == {"node-version": "24"}
    environment = _record_commands(tmp_path, "npm", "tsc")
    workdir = tmp_path / "packages/tsconfig"
    compiler = workdir / "node_modules/.bin/tsc"
    compiler.parent.mkdir(parents=True)
    compiler.symlink_to(tmp_path / "bin/tsc")
    smoke_index, smoke = next(
        (index, step)
        for index, step in enumerate(steps)
        if step.get("name") == "Smoke test — extend strict.json against a sample"
    )
    assert node_index < smoke_index
    result = _run_ci_step(smoke, root=workdir, environment=environment)
    assert result.returncode == 0, result.stderr
    assert _recorded_commands(tmp_path) == [
        ["npm", "install", "--ignore-scripts", "--no-audit", "--no-fund", "--save-dev", "typescript@7.1.2"],
        ["tsc", "--noEmit", "-p", "tsconfig.json"],
    ]


def _checkout_merge_after_a_release_stamp(root: Path, path: str, content: str) -> dict[str, str]:
    environment = {
        **credential_free_environment(),
        **dict.fromkeys(("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME"), "Test"),
        **dict.fromkeys(("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL"), "test@example.invalid"),
    }

    def git(*arguments: str) -> None:
        subprocess.run(("git", *arguments), cwd=root, env=environment, check=True, capture_output=True, timeout=30)

    def commit(name: str, text: str) -> None:
        (root / name).write_text(text, encoding="utf-8")
        git("add", name)
        git("commit", "--quiet", "--message", name)

    git("init", "--quiet", "--initial-branch=main")
    commit(".sarj-standards.toml", 'bundle = "1.0.0"\n')
    git("switch", "--quiet", "--create", "feature")
    commit(path, content)
    git("switch", "--quiet", "main")
    commit(".sarj-standards.toml", 'bundle = "1.0.1"\n')
    git("merge", "--quiet", "--no-ff", "--no-edit", "feature")
    return environment


@pytest.mark.parametrize(
    ("path", "content", "exit_code"), [("feature.py", "", 0), ("pyproject.toml", 'version = "1.0.1"\n', 1)]
)
def test_version_guard_judges_only_what_the_pull_request_itself_changes(
    tmp_path: Path, path: str, content: str, exit_code: int
) -> None:
    environment = _checkout_merge_after_a_release_stamp(tmp_path, path, content)
    script = tmp_path / ".github/scripts/ci-no-version-edits.sh"
    script.parent.mkdir(parents=True)
    shutil.copyfile(REPO_ROOT / ".github/scripts/ci-no-version-edits.sh", script)
    step = _named_step(
        _ci_steps("release-ready", "repo-ci.yml"), "Feature pull requests leave versions to the release stamp"
    )
    variables = step["env"]
    assert is_object_mapping(variables)
    environment |= {str(key): str(value) for key, value in variables.items()}

    result = _run_ci_step(step, root=tmp_path, environment=environment)

    assert result.returncode == exit_code, result.stderr


@pytest.mark.parametrize("name", ["Release causality", "New judgment rules start as warnings"])
def test_release_ready_compares_a_pull_request_with_the_main_it_was_merged_into(name: str) -> None:
    assert _named_step(_ci_steps("release-ready", "repo-ci.yml"), name)["env"] == {
        "BEFORE": "${{ github.event_name == 'pull_request' && 'HEAD^1' || github.event.before }}",
        "AFTER": "${{ github.sha }}",
    }


def test_warning_first_gate_prints_an_executable_command_for_each_rule() -> None:
    workflow = (REPO_ROOT / ".github/workflows/repo-ci.yml").read_text(encoding="utf-8")

    assert (  # sarj-noqa: SARJ402 -- workflow text is the author contract
        "maintain rules changes" in workflow
    )
    assert (  # sarj-noqa: SARJ402 -- exact remediation is the contract
        "--require-added-level warning" in workflow
    )
    assert (  # sarj-noqa: SARJ402 -- rollout advisory for error-level edits is the contract
        "--warn-error-level-changes" in workflow
    )
    assert "jq -r" not in workflow  # sarj-noqa: SARJ402 -- exact remediation shape is the author contract


def test_parallel_package_workflows_are_always_present_with_stable_contexts() -> None:
    workflow = (REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    trigger = workflow.partition("\npermissions:\n")[0]
    assert "paths:" not in trigger
    for job_name in (
        "bootstrap package",
        "python package",
        "typescript plugin (${{ matrix.node }})",
        "sql package",
        "iac package",
        "tsconfig package",
        "standards package",
    ):
        assert (
            f"name: {job_name}" in workflow
        )  # sarj-noqa: SARJ402 -- exact required check names are the merge contract


def test_standards_package_dogfoods_changed_files_on_pull_requests_and_full_scope_on_pushes() -> None:
    workflow = (REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")

    assert (  # sarj-noqa: SARJ402 -- explicit root is the push and audit full-scope contract
        "uv run code-standards --root ../.. check --trust-repository-code --jobs 2 .\n" in workflow
    )
    assert (  # sarj-noqa: SARJ402 -- no path argument selects the product's pull-request scope
        "uv run code-standards --root ../.. check --trust-repository-code --jobs 2\n" in workflow
    )


def test_local_hooks_leave_lint_type_and_test_verification_to_ci() -> None:
    lefthook = (REPO_ROOT / "lefthook.yml").read_text(encoding="utf-8")
    for command in ("make lint", "make dogfood", "make typecheck", "make verify"):
        assert f"run: {command}" not in lefthook
    assert "--only private-refs --commits" in lefthook.partition("\npre-push:\n")[2]


def test_documentation_deploy_is_revision_bound_self_verifying_and_single_site() -> None:
    workflow = (REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    verifier = (REPO_ROOT / "apps/docs/scripts/verify-deployment.ts").read_text(encoding="utf-8")

    assert (
        "branches: [main, maintenance/standards-8.101, maintenance/standards-8.129, maintenance/standards-8.208]"
        in workflow
    )  # sarj-noqa: SARJ402 -- workflow text is the deployment-policy contract
    assert _workflow_job("docs-deploy")["if"] == (
        "github.ref == 'refs/heads/main' && (github.event_name == 'push' || github.event_name == 'workflow_dispatch')"
    )
    assert (
        "github.event_name == 'push' || github.event_name == 'workflow_dispatch'" in workflow
    )  # sarj-noqa: SARJ402 -- workflow text is the deployment-policy contract
    assert (
        "WORKERS_CI_COMMIT_SHA: ${{ github.sha }}" in workflow
    )  # sarj-noqa: SARJ402 -- workflow text is the deployment-policy contract
    assert (
        "Verify production credentials" in workflow
    )  # sarj-noqa: SARJ402 -- workflow text is the deployment-policy contract
    assert (
        "actions/upload-artifact@" in workflow
    )  # sarj-noqa: SARJ402 -- workflow text is the deployment-policy contract
    assert (
        "actions/download-artifact@" in workflow
    )  # sarj-noqa: SARJ402 -- workflow text is the deployment-policy contract
    assert (
        "Verify deployed revision" in workflow
    )  # sarj-noqa: SARJ402 -- workflow text is the deployment-policy contract
    assert "npm run verify:deployment" in workflow  # sarj-noqa: SARJ402 -- deployment-policy contract
    assert "name: docs-ui-site" not in workflow  # sarj-noqa: SARJ402 -- standalone repository owns this deployment
    assert "Deploy documentation UI first" not in workflow  # sarj-noqa: SARJ402 -- prevent competing production writers
    assert re.search(
        r'assert\.equal\(\s*health\["commit"\],\s*expectedCommit\s*,', verifier
    )  # sarj-noqa: SARJ402 -- exact revision assertion arguments are the deployment contract; formatting is not.
    assert 'health["catalogSha256"]' in verifier  # sarj-noqa: SARJ402 -- deployment-policy contract
    assert "pagefind/pagefind.js" in verifier  # sarj-noqa: SARJ402 -- deployment-policy contract
    assert "wasm-unsafe-eval" in verifier  # sarj-noqa: SARJ402 -- deployment-policy contract


@pytest.mark.parametrize(
    ("package", "module", "executable"),
    [
        ("bootstrap", "sarj_standards_bootstrap", "code-standards"),
        ("contracts", "sarj_rule_contracts", None),
        ("python", "sarj_python_lint", "sarj-python-lint"),
        ("sql", "sarj_sql_lint", "sarj-sql-lint"),
        ("iac", "sarj_iac_lint", "sarj-iac-lint"),
    ],
)
@pytest.mark.parametrize("runtime", ["3.14", "3.15"])
def test_python_publishers_smoke_and_bind_wheels_and_sdists(
    tmp_path: Path, package: str, module: str, executable: str | None, runtime: str
) -> None:
    environment = _record_commands(tmp_path, "uv")
    environment["GITHUB_WORKSPACE"] = str(tmp_path)
    environment["STANDARDS_PYTHON"] = runtime
    workdir = tmp_path / "packages" / package
    dist = workdir / "dist"
    dist.mkdir(parents=True)
    for name in ("example.whl", "example.tar.gz"):
        (dist / name).write_text("artifact")
    steps = _ci_steps(f"build-{package}", "release.yml")
    for label in ("Smoke test the exact wheel", "Smoke test the source distribution"):
        step = _named_step(steps, label)
        result = _run_ci_step(step, root=workdir, environment=environment)
        assert result.returncode == 0, result.stderr
    calls = _recorded_commands(tmp_path)
    for format_name, suffix in (("wheel", "whl"), ("sdist", "tar.gz")):
        venv = str(tmp_path / f"{package}-{format_name}")
        assert ["uv", "venv", "--python", runtime, venv] in calls
        assert [
            "uv",
            "pip",
            "install",
            "--refresh",
            "--python",
            venv + "/bin/python",
            f"dist/example.{suffix}",
        ] in calls
    imports = [call for call in calls if call[0] == "python"]
    assert [call[-1] for call in imports] == [module] * (2 if package == "contracts" else 1)
    if executable is not None:
        cli_calls = [call for call in calls if call[0] == executable]
        expected_args = ["--root", str(tmp_path), "check"] if package == "bootstrap" else ["--help"]
        assert cli_calls == [[executable, *expected_args]] * 2


@pytest.mark.parametrize("package", ["typescript", "tsconfig"])
@pytest.mark.parametrize("state", ["intact", "tampered", "missing"])
def test_npm_publishers_verify_the_build_bound_tarball(tmp_path: Path, package: str, state: str) -> None:
    environment = _record_commands(tmp_path, "uv")
    checksum = tmp_path / "bin/sha256sum"
    checksum.write_text('#!/bin/sh\nexec shasum -a 256 "$@"\n', encoding="utf-8")
    checksum.chmod(0o755)
    workdir = tmp_path / "packages" / package
    workdir.mkdir(parents=True)
    (workdir / "package.json").write_text(json.dumps({"version": "1.2.3"}), encoding="utf-8")
    artifact = tmp_path / "npm-artifacts/package.tgz"
    artifact.parent.mkdir()
    name = "@sarj/tsconfig" if package == "tsconfig" else "@sarj/eslint-plugin"
    manifest = json.dumps({"name": name, "version": "1.2.3"}).encode()
    with tarfile.open(artifact, "w:gz") as archive:
        member = tarfile.TarInfo("package/package.json")
        member.size = len(manifest)
        archive.addfile(member, io.BytesIO(manifest))
    output = tmp_path / "github-output"
    environment["GITHUB_OUTPUT"] = str(output)
    label = (
        "Verify artifact identity and bind digest" if package == "tsconfig" else "Bind artifact digest to the build job"
    )
    bind = _named_step(_ci_steps(f"build-{package}", "release.yml"), label)
    result = _run_ci_step(bind, root=workdir, environment=environment)
    assert result.returncode == 0, result.stderr
    expected = hashlib.sha256(artifact.read_bytes()).hexdigest()
    assert output.read_text() == f"sha256={expected}\n"
    environment["EXPECTED_SHA256"] = expected
    if state == "tampered":
        artifact.write_bytes(artifact.read_bytes() + b"tampered")
    elif state == "missing":
        artifact.unlink()
    assert not (tmp_path / "verified-dist").exists()
    verify = _named_step(_ci_steps(f"publish-{package}", "release.yml"), "Verify build-bound artifact digest")
    assert verify["env"] == {"EXPECTED_SHA256": f"${{{{ needs.build-{package}.outputs.artifact_sha256 }}}}"}
    result = _run_ci_step(verify, root=tmp_path, environment=environment)
    assert (result.returncode == 0) is (state == "intact"), result.stderr
    if state == "intact":
        assert "package.tgz: OK" in result.stdout
    else:
        assert "package.tgz: FAILED" in result.stdout
