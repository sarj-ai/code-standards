from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import textwrap
from typing import TYPE_CHECKING, NamedTuple
import venv

import pytest
import yaml

from sarj_standards.libs.linting.devops_tools import MISE_REFS, TOOLS
from sarj_standards.libs.release.tags import RELEASE_TARGETS
from sarj_standards.libs.typed_containers import is_object_list, is_object_mapping


if TYPE_CHECKING:
    from collections.abc import Sequence

REPO_ROOT = Path(__file__).resolve().parents[4]


class _PreflightResult(NamedTuple):
    process: subprocess.CompletedProcess[str]
    output: str


def _release_tag_preflight_script() -> str:
    return _run("release-tags.yml", "preflight", "Detect tag or GitHub Release recovery")


def _job(filename: str, name: str) -> dict[str, object]:
    document: object = yaml.safe_load((REPO_ROOT / ".github/workflows" / filename).read_text())  # pyright: ignore[reportAny] -- narrow the workflow parser boundary.
    assert is_object_mapping(document)
    jobs = document["jobs"]
    assert is_object_mapping(jobs)
    job = jobs[name]
    assert is_object_mapping(job)
    return {key: value for key, value in job.items() if isinstance(key, str)}


def _concurrency_group(filename: str) -> str:
    document: object = yaml.safe_load((REPO_ROOT / ".github/workflows" / filename).read_text(encoding="utf-8"))  # pyright: ignore[reportAny] -- narrow the workflow parser boundary.
    assert is_object_mapping(document)
    concurrency = document["concurrency"]
    assert is_object_mapping(concurrency)
    group = concurrency["group"]
    assert isinstance(group, str)
    return group


def _steps(filename: str, name: str) -> list[dict[object, object]]:
    steps = _job(filename, name)["steps"]
    assert is_object_list(steps)
    return [step for step in steps if is_object_mapping(step)]


def _run(filename: str, job: str, step_name: str) -> str:
    step = next(step for step in _steps(filename, job) if step.get("name") == step_name)
    command = step["run"]
    assert isinstance(command, str)
    return command


def _checkout_scripts(root: Path) -> None:
    scripts = root / ".github/scripts"
    scripts.parent.mkdir()
    scripts.symlink_to(REPO_ROOT / ".github/scripts", target_is_directory=True)


def _write_executable(path: Path, source: str) -> None:
    path.write_text(textwrap.dedent(source).lstrip(), encoding="utf-8")
    path.chmod(0o755)


def _install_wheel_with_siblings(environment: Path, *, named: Sequence[str], published: Sequence[str]) -> None:
    venv.create(environment)
    site = next(environment.glob("lib/python*/site-packages"))
    for family in ("iac", "python", "sql"):
        rules = site / f"sarj_{family}_lint/rules"
        rules.mkdir(parents=True)
        (rules.parent / "__init__.py").touch()
        (rules / "__init__.py").touch()
    for family in published:
        (site / f"sarj_{family}_lint/rules/fixture_rule.py").touch()
    configs = site / "sarj_standards/configs"
    configs.mkdir(parents=True)
    (site / "sarj_standards/__init__.py").touch()
    inventory = [
        {
            "code": "SARJ001",
            "family": family,
            "id": "fixture-rule",
            "source": f"packages/{family}/src/sarj_{family}_lint/rules/fixture_rule.py",
        }
        for family in named
    ]
    (configs / "rule-inventory.v1.json").write_text(json.dumps({"rules": inventory}), encoding="utf-8")


def _run_release_tag_preflight(
    tmp_path: Path,
    *,
    git_mode: str = "existing",
    http_status: str = "200",
    malformed_manifest: bool = False,
) -> _PreflightResult:
    _checkout_scripts(tmp_path)
    versions = {
        "typescript": "1.0.0",
        "bootstrap": "1.5.0",
        "contracts": "1.0.0",
        "python": "2.0.0",
        "sql": "3.0.0",
        "iac": "4.0.0",
        "standards": "5.0.0",
        "tsconfig": "6.0.0",
    }
    for target, version in versions.items():
        package = tmp_path / "packages" / target
        package.mkdir(parents=True)
        if target in {"typescript", "tsconfig"}:
            value = "42" if malformed_manifest and target == "typescript" else f'{{"version":"{version}"}}'
            (package / "package.json").write_text(value, encoding="utf-8")
        else:
            value = (
                "version = 42\n"
                if malformed_manifest and target == "standards"
                else f'[project]\nversion = "{version}"\n'
            )
            (package / "pyproject.toml").write_text(value, encoding="utf-8")

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    (fake_bin / "python3").symlink_to(sys.executable)
    _write_executable(
        fake_bin / "uv",
        """
        #!/bin/sh
        case "$*" in
          "run --project packages/standards --frozen python .github/scripts/release-metadata.py standards-tag packages/standards/pyproject.toml")
            shift 5
            exec python3 "$@"
            ;;
          *"maintain release verify-tags --commit $TARGET_SHA") ;;
          *) exit 64 ;;
        esac
        case "$FAKE_GIT_MODE" in
          existing) exit 0 ;;
          missing) exit 1 ;;
          error) exit 2 ;;
          *) exit 64 ;;
        esac
        """,
    )
    _write_executable(
        fake_bin / "curl",
        """
        #!/bin/sh
        if [ "$FAKE_HTTP_STATUS" = transport-error ]; then
          exit 7
        fi
        printf '%s' "$FAKE_HTTP_STATUS"
        """,
    )
    _write_executable(
        fake_bin / "jq",
        """
        #!/bin/sh
        while [ "$#" -gt 0 ]; do
          if [ "$1" = value ]; then
            shift
            printf '%s\\n' "$1"
            exit 0
          fi
          shift
        done
        exit 64
        """,
    )

    runner_temp = tmp_path / "runner"
    runner_temp.mkdir()
    output = tmp_path / "github-output"
    env = {
        "PATH": f"{fake_bin}:/usr/bin:/bin",
        "FAKE_GIT_MODE": git_mode,
        "FAKE_HTTP_STATUS": http_status,
        "RUNNER_TEMP": str(runner_temp),
        "GITHUB_OUTPUT": str(output),
        "GH_TOKEN": "test-token",
        "TARGET_SHA": "a" * 40,
        "GITHUB_API_URL": "https://api.github.invalid",
        "GITHUB_REPOSITORY": "sarj-ai/code-standards",
    }
    result = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", _release_tag_preflight_script()],
        cwd=tmp_path,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    github_output = output.read_text(encoding="utf-8") if output.exists() else ""
    return _PreflightResult(result, github_output)


def test_lint_config_release_waits_for_typescript_and_preflights_registry() -> None:
    workflow = (REPO_ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    lint_config_job = workflow.split("  publish-standards:", 1)[1].split("  build-tsconfig:", 1)[0]

    assert "- publish-typescript" in lint_config_job
    assert "- publish-bootstrap" in lint_config_job
    assert "needs.publish-bootstrap.result == 'success'" in lint_config_job
    assert "maintain release verify-publications" in lint_config_job


def test_standards_publication_requires_a_consumer_lint_run_isolated_from_the_publisher() -> None:
    publication = _job("release.yml", "publish-standards")
    consumer = _job("release.yml", "consumer-config-standards")

    assert is_object_list(publication["needs"])
    assert "consumer-config-standards" in publication["needs"]
    assert "needs.consumer-config-standards.result == 'success'" in str(publication["if"])
    assert is_object_list(consumer["needs"])
    assert "publish-typescript" in consumer["needs"]
    assert consumer["permissions"] == {"contents": "read"}
    assert "environment" not in consumer
    python_setup = next(
        step for step in _steps("release.yml", "consumer-config-standards") if "setup-uv" in str(step.get("uses"))
    )
    assert is_object_mapping(python_setup["with"])
    assert python_setup["with"]["enable-cache"] is False


@pytest.mark.parametrize("oxlint_status", [0, 1], ids=("config-loads", "published-plugin-lacks-a-rule"))
def test_consumer_lint_config_uses_registry_packages_and_reports_oxlint(tmp_path: Path, oxlint_status: int) -> None:
    binaries = tmp_path / "bin"
    binaries.mkdir()
    _write_executable(binaries / "code-standards", '#!/bin/sh\nprintf "%s\\n" "$*" > "$RECORDS/setup"\n')
    _write_executable(
        binaries / "npm",
        """
        #!/bin/sh
        printf "%s\\n" "$*" > "$RECORDS/npm"
        mkdir -p node_modules/.bin
        cp "$RECORDS/bin/oxlint" node_modules/.bin/oxlint
        """,
    )
    _write_executable(binaries / "oxlint", '#!/bin/sh\ntest -f "$1/greeting.ts" && exit "$OXLINT_STATUS"\nexit 64\n')

    completed = subprocess.run(
        (
            "bash",
            str(REPO_ROOT / ".github/scripts/release-consumer-lint-config.sh"),
            str(binaries / "code-standards"),
        ),
        env={
            "PATH": f"{binaries}:/usr/bin:/bin",
            "TMPDIR": str(tmp_path),
            "RECORDS": str(tmp_path),
            "OXLINT_STATUS": str(oxlint_status),
        },
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )

    assert completed.returncode == oxlint_status, completed.stderr
    assert (tmp_path / "setup").read_text().endswith("setup --no-install\n")
    assert (tmp_path / "npm").read_text().startswith("install --ignore-scripts --prefer-online")


@pytest.mark.parametrize(
    ("named", "published", "error"),
    [
        (("iac", "python", "sql"), ("iac", "python", "sql"), ""),
        (("iac", "python", "sql"), ("python", "sql"), "published sarj_iac_lint has no fixture-rule (SARJ001)"),
        (("iac", "python", "sql"), ("iac", "sql"), "published sarj_python_lint has no fixture-rule (SARJ001)"),
        (("iac", "python", "sql"), ("iac", "python"), "published sarj_sql_lint has no fixture-rule (SARJ001)"),
        (("iac", "python"), ("iac", "python", "sql"), "names no rules for some linter packages"),
    ],
    ids=["complete", "iac-behind", "python-behind", "sql-behind", "incomplete-inventory"],
)
def test_release_stops_when_a_published_linter_lacks_a_rule_of_the_wheel(
    tmp_path: Path, named: Sequence[str], published: Sequence[str], error: str
) -> None:
    _install_wheel_with_siblings(tmp_path / "standards-wheel", named=named, published=published)

    completed = subprocess.run(
        (
            "bash",
            "-euo",
            "pipefail",
            "-c",
            _run(
                "release.yml", "consumer-config-standards", "Require every rule of the wheel in its published siblings"
            ),
        ),
        cwd=REPO_ROOT / "packages/standards",
        env={"PATH": "/usr/bin:/bin", "RUNNER_TEMP": str(tmp_path)},
        check=False,
        capture_output=True,
        text=True,
        timeout=20,
    )

    output = completed.stdout + completed.stderr
    assert (completed.returncode != 0, error in output) == (bool(error), True), output


@pytest.mark.parametrize("filename", ["release.yml", "release-tags.yml"])
def test_publication_and_tag_recovery_require_security_at_exact_revision(filename: str) -> None:
    job = _job(filename, "release-safety")
    assert job["permissions"] == {"actions": "read", "contents": "read"}
    steps = _steps(filename, "release-safety")
    checkout_index, checkout = next(
        (index, step) for index, step in enumerate(steps) if str(step.get("uses", "")).startswith("actions/checkout@")
    )
    gate_index, gate = next((index, step) for index, step in enumerate(steps) if "run" in step)
    assert checkout_index < gate_index
    revision = "${{ github.sha }}" if filename == "release.yml" else "${{ github.event.workflow_run.head_sha }}"
    assert checkout["with"] == {"ref": revision, "persist-credentials": False}
    branch = "${{ github.ref_name }}" if filename == "release.yml" else "${{ github.event.workflow_run.head_branch }}"
    assert gate["env"] == {"GH_TOKEN": "${{ github.token }}", "TARGET_SHA": revision, "TARGET_BRANCH": branch}


def test_release_tags_registry_visible_packages_at_the_published_commit() -> None:
    release = (REPO_ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    workflow = (REPO_ROOT / ".github/workflows/release-tags.yml").read_text(encoding="utf-8")

    assert "contents: write" not in release  # sarj-noqa: SARJ402 -- workflow text is the release-policy contract
    assert "workflow_run:" in workflow  # sarj-noqa: SARJ402 -- workflow text is the release-policy contract
    assert (
        "github.event.workflow_run.conclusion == 'success'" in workflow
    )  # sarj-noqa: SARJ402 -- workflow text is the release-policy contract
    assert (
        "github.event.workflow_run.head_branch == 'main'" in workflow
    )  # sarj-noqa: SARJ402 -- workflow text is the release-policy contract
    assert (
        "github.event.workflow_run.head_repository.full_name == github.repository" in workflow
    )  # sarj-noqa: SARJ402 -- workflow text is the release-policy contract
    assert "contents: write" in workflow  # sarj-noqa: SARJ402 -- workflow text is the release-policy contract
    assert "\n  preflight:\n" in workflow  # sarj-noqa: SARJ402 -- workflow text is the release-policy contract
    assert (
        "\n  release-safety:\n    needs: preflight\n" in workflow
    )  # sarj-noqa: SARJ402 -- workflow text is the release-policy contract
    assert (
        "\n  tag:\n    needs: [preflight, release-safety]\n" in workflow
    )  # sarj-noqa: SARJ402 -- workflow text is the release-policy contract
    assert (
        "needs.preflight.outputs.recovery == 'true'" in workflow
    )  # sarj-noqa: SARJ402 -- workflow text is the release-policy contract
    assert (
        "needs.release-safety.result == 'success'" in workflow
    )  # sarj-noqa: SARJ402 -- workflow text is the release-policy contract
    assert (
        "maintain release create-tags typescript bootstrap contracts python sql iac standards tsconfig" in workflow
    )  # sarj-noqa: SARJ402 -- workflow text is the release-policy contract
    assert '--commit "$PUBLISHED_SHA"' in workflow  # sarj-noqa: SARJ402 -- workflow text is the release-policy contract


def test_failed_release_tags_from_its_own_commit_on_main_only() -> None:
    job = _job("release-tags.yml", "tag-published")

    assert str(job["if"]).split(" && ") == [
        "github.event.workflow_run.conclusion == 'failure'",
        "github.event.workflow_run.head_branch == 'main'",
        "github.event.workflow_run.head_repository.full_name == github.repository",
    ]
    assert job["permissions"] == {"actions": "read", "contents": "write"}
    assert _steps("release-tags.yml", "tag-published")[-1]["env"] == {
        "GH_TOKEN": "${{ github.token }}",
        "RELEASE_RUN_ID": "${{ github.event.workflow_run.id }}",
        "RELEASE_RUN_ATTEMPT": "${{ github.event.workflow_run.run_attempt }}",
        "PUBLISHED_SHA": "${{ github.event.workflow_run.head_sha }}",
    }


def test_every_publish_job_is_named_after_its_release_target() -> None:
    document: object = yaml.safe_load((REPO_ROOT / ".github/workflows/release.yml").read_text())  # pyright: ignore[reportAny] -- narrow the workflow parser boundary.
    assert is_object_mapping(document)
    jobs = document["jobs"]
    assert is_object_mapping(jobs)
    published = {str(name).removeprefix("publish-") for name in jobs if str(name).startswith("publish-")}

    assert published == set(RELEASE_TARGETS)
    assert all("name" not in _job("release.yml", f"publish-{target}") for target in published)


@pytest.mark.parametrize(
    ("conclusions", "unlisted", "tagged"),
    [
        ({"publish-python": "success", "publish-iac": "success", "publish-standards": "failure"}, "", "python iac"),
        ({"publish-python": "success", "publish-iac": "success"}, "python", "python iac"),
        ({"build-python": "success", "publish-python": "failure", "publish-sql": "skipped"}, "", ""),
        ({"publish-python": "cancelled", "release-safety": "success"}, "", ""),
    ],
    ids=("siblings-of-a-failure", "one-package-stays-unlisted", "failed-publication", "cancelled-publication"),
)
def test_failed_release_tags_each_package_whose_publish_job_succeeded(
    tmp_path: Path, conclusions: dict[str, str], unlisted: str, tagged: str
) -> None:
    binaries = tmp_path / "bin"
    binaries.mkdir()
    jobs = [{"name": name, "conclusion": conclusion} for name, conclusion in conclusions.items()]
    (tmp_path / "jobs.json").write_text(json.dumps({"total_count": len(jobs), "jobs": jobs}), encoding="utf-8")
    _write_executable(binaries / "gh", '#!/bin/sh\nprintf "%s\\n" "$@" > gh-called\ncat jobs.json\n')
    _write_executable(
        binaries / "uv",
        '#!/bin/sh\necho "$*" >> uv-called\ncase "$*" in *"create-tags $UNLISTED "*) exit 1 ;; esac\n',
    )

    completed = subprocess.run(
        ("bash", str(REPO_ROOT / ".github/scripts/release-tag-published.sh")),
        cwd=tmp_path,
        env={
            "PATH": f"{binaries}:/usr/bin:/bin",
            "GITHUB_REPOSITORY": "sarj-ai/code-standards",
            "RELEASE_RUN_ID": "12",
            "RELEASE_RUN_ATTEMPT": "3",
            "PUBLISHED_SHA": "publish-sha",
            "UNLISTED": unlisted,
        },
        check=False,
        timeout=10,
    )

    assert completed.returncode == int(bool(unlisted))
    assert "repos/sarj-ai/code-standards/actions/runs/12/attempts/3/jobs" in (tmp_path / "gh-called").read_text()
    called = tmp_path / "uv-called"
    commands = called.read_text().splitlines() if called.exists() else []
    assert [command.split("create-tags ")[1] for command in commands] == [
        f"{target} --commit publish-sha --attempts 40 --delay-seconds 15" for target in tagged.split()
    ]


@pytest.mark.parametrize(
    ("unreadable", "published"),
    [
        ("none", " --published iac=second --published standards=first"),
        ("jobs-8.json", " --published standards=first"),
        ("runs.json", ""),
    ],
)
def test_release_detection_learns_what_the_last_finished_releases_published(
    tmp_path: Path, unreadable: str, published: str
) -> None:
    binaries = tmp_path / "bin"
    scripts = tmp_path / ".github/scripts"
    binaries.mkdir()
    scripts.mkdir(parents=True)
    runs = [
        {"id": 9, "head_sha": "replaced", "conclusion": "cancelled"},
        {"id": 8, "head_sha": "second", "conclusion": "failure"},
        {"id": 7, "head_sha": "first", "conclusion": "success"},
    ]
    jobs = {
        8: {"publish-iac": "success", "publish-standards": "failure", "build-python": "success"},
        7: {"publish-standards": "success", "publish-sql": "skipped"},
    }
    (tmp_path / "runs.json").write_text(json.dumps({"workflow_runs": runs}), encoding="utf-8")
    for run, conclusions in jobs.items():
        listed = [{"name": name, "conclusion": conclusion} for name, conclusion in conclusions.items()]
        (tmp_path / f"jobs-{run}.json").write_text(json.dumps({"jobs": listed}), encoding="utf-8")
    _write_executable(
        binaries / "gh",
        """
        #!/usr/bin/env bash
        case "$*" in
          *branch=main*) source=runs.json ;;
          *runs/8/jobs*) source=jobs-8.json ;;
          *runs/7/jobs*) source=jobs-7.json ;;
          *) exit 1 ;;
        esac
        [ "$source" != "$UNREADABLE" ] || { echo '{"message": "Server Error"}'; exit 1; }
        jq -r "${@: -1}" "$source"
        """,
    )
    _write_executable(scripts / "release-python.sh", '#!/bin/sh\nprintf "%s\\n" "$*" > detect-called\n')

    subprocess.run(
        ("bash", str(REPO_ROOT / ".github/scripts/release-detect.sh")),
        cwd=tmp_path,
        env={
            "PATH": f"{binaries}:/usr/bin:/bin",
            "GITHUB_REPOSITORY": "sarj-ai/code-standards",
            "GITHUB_REF_NAME": "main",
            "GITHUB_OUTPUT": "outputs",
            "UNREADABLE": unreadable,
            "BEFORE": "before",
            "AFTER": "after",
        },
        check=True,
        timeout=10,
    )

    called = (tmp_path / "detect-called").read_text().strip()
    assert called.endswith(f"--github-output outputs{published}")


@pytest.mark.parametrize(
    ("message", "failures", "installs", "exit_code"),
    [
        ("Because there is no version of sarj-rule-contracts==0.13.0", 2, 3, 0),
        ("Because there is no version of typer==99.0.0", 2, 1, 1),
        ("Because there is no version of sarj-rule-contracts==0.13.0", 99, 33, 1),
    ],
    ids=("sibling-appears-late", "other-package-is-missing", "sibling-never-appears"),
)
def test_smoke_install_waits_only_for_a_sibling_that_the_index_omits(
    tmp_path: Path, message: str, failures: int, installs: int, exit_code: int
) -> None:
    binaries = tmp_path / "bin"
    environment = tmp_path / "contracts-wheel/bin"
    binaries.mkdir()
    environment.mkdir(parents=True)
    _write_executable(binaries / "sleep", "#!/bin/sh\n")
    _write_executable(environment / "python", "#!/bin/sh\n")
    _write_executable(
        binaries / "uv",
        """
        #!/bin/sh
        [ "$1" = pip ] || exit 0
        echo install >> installs
        [ "$(wc -l < installs)" -gt "$FAILURES" ] && exit 0
        echo "$MESSAGE" >&2
        exit 1
        """,
    )

    completed = subprocess.run(
        ("bash", str(REPO_ROOT / ".github/scripts/release-smoke-distribution.sh"), "contracts", "wheel"),
        cwd=tmp_path,
        env={
            "PATH": f"{binaries}:/usr/bin:/bin",
            "RUNNER_TEMP": str(tmp_path),
            "MESSAGE": message,
            "FAILURES": str(failures),
        },
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )

    assert completed.returncode == exit_code
    assert len((tmp_path / "installs").read_text().splitlines()) == installs
    assert message in completed.stderr


def test_maintenance_uses_its_successful_publisher_identity_and_never_rolls_out() -> None:
    preflight = _steps("release-tags.yml", "preflight")
    lane_index, lane = next((index, step) for index, step in enumerate(preflight) if step.get("id") == "lane")
    recovery_index = next(index for index, step in enumerate(preflight) if step.get("id") == "recovery")
    assert lane_index < recovery_index
    assert lane["env"] == {
        "SOURCE_REF": "refs/heads/${{ github.event.workflow_run.head_branch }}",
        "SOURCE_SHA": "${{ github.event.workflow_run.head_sha }}",
        "CONTROLLER_SHA": "${{ github.workflow_sha }}",
    }
    dispatch = _job("release-tags.yml", "dispatch-rollout")
    assert "needs.preflight.outputs.lane == 'main'" in str(dispatch["if"])
    tag_steps = _steps("release-tags.yml", "tag")
    maintenance = next(step for step in tag_steps if step.get("name") == "Create only the maintenance Standards tag")
    assert maintenance["if"] == "needs.preflight.outputs.lane == 'standards-maintenance'"
    assert maintenance["env"] == {"PUBLISHED_SHA": "${{ github.event.workflow_run.head_sha }}"}
    assert 'create-tags standards --commit "$PUBLISHED_SHA"' in str(maintenance["run"])
    publish = next(step for step in tag_steps if step.get("name") == "Publish the Standards GitHub Release")
    assert publish["env"] == {
        "GH_TOKEN": "${{ github.token }}",
        "RELEASE_LANE": "${{ needs.preflight.outputs.lane }}",
        "STANDARDS_TAG": "${{ needs.preflight.outputs.standards_tag }}",
        "PUBLISHED_SHA": "${{ github.event.workflow_run.head_sha }}",
    }


@pytest.mark.parametrize(
    ("lane", "status", "exit_code", "create"),
    [
        pytest.param("main", "200", 0, False, id="main-existing"),
        pytest.param("standards-maintenance", "200", 0, False, id="maintenance-existing"),
        pytest.param("main", "404", 0, True, id="main-create"),
        pytest.param("standards-maintenance", "404", 0, True, id="maintenance-create"),
        pytest.param("main", "403", 1, False, id="main-forbidden"),
        pytest.param("standards-maintenance", "403", 1, False, id="maintenance-forbidden"),
        pytest.param("main", "500", 1, False, id="main-server-error"),
        pytest.param("standards-maintenance", "500", 1, False, id="maintenance-server-error"),
        pytest.param("main", "transport-error", 7, False, id="main-transport-error"),
        pytest.param("standards-maintenance", "transport-error", 7, False, id="maintenance-transport-error"),
        pytest.param(None, "404", 2, False, id="missing-lane"),
        pytest.param("", "404", 2, False, id="empty-lane"),
        pytest.param("preview", "404", 2, False, id="unknown-lane"),
    ],
)
def test_github_release_creation_preserves_main_latest(
    tmp_path: Path, *, lane: str | None, status: str, exit_code: int, create: bool
) -> None:
    binaries = tmp_path / "bin"
    binaries.mkdir()
    _write_executable(binaries / "jq", '#!/bin/sh\nprintf "%s\\n" "$4"\n')
    _write_executable(binaries / "gh", '#!/bin/sh\nprintf "%s\\n" "$@" > "$GH_CALLED"\n')
    _write_executable(
        binaries / "curl",
        '#!/bin/sh\n: > "$HTTP_CALLED"\n[ "$FAKE_HTTP_STATUS" != transport-error ] || exit 7\nprintf "%s" "$FAKE_HTTP_STATUS"\n',
    )
    called = tmp_path / "http-called"
    created = tmp_path / "gh-called"
    tag = "standards-v8.101.3" if lane == "standards-maintenance" else "standards-v8.109.1"
    environment = {
        "PATH": f"{binaries}:/usr/bin:/bin",
        "FAKE_HTTP_STATUS": status,
        "HTTP_CALLED": str(called),
        "GH_CALLED": str(created),
        "STANDARDS_TAG": tag,
        "GH_TOKEN": "test-token",
        "GITHUB_API_URL": "https://api.github.invalid",
        "GITHUB_REPOSITORY": "sarj-ai/code-standards",
    }
    if lane is not None:
        environment["RELEASE_LANE"] = lane
    completed = subprocess.run(
        ("bash", str(REPO_ROOT / ".github/scripts/release-github-release.sh")),
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    assert completed.returncode == exit_code
    assert called.exists() is (lane in {"main", "standards-maintenance"})
    expected = [
        "release",
        "create",
        tag,
        "--verify-tag",
        "--generate-notes",
        "--title",
        f"Standards {tag.removeprefix('standards-v')}",
    ]
    if lane == "standards-maintenance":
        expected.append("--latest=false")
    assert created.exists() is create
    assert (created.read_text().splitlines() if created.exists() else []) == (expected if create else [])


def test_maintenance_publication_keeps_fresh_build_and_prevents_sibling_publication() -> None:
    detect = _steps("release.yml", "detect")
    lane_index = next(index for index, step in enumerate(detect) if step.get("id") == "lane")
    targets_index = next(index for index, step in enumerate(detect) if step.get("id") == "c")
    guard_index, guard = next(
        (index, step)
        for index, step in enumerate(detect)
        if step.get("name") == "Reject maintenance sibling publication"
    )
    assert lane_index < targets_index < guard_index
    assert guard["if"] == "steps.lane.outputs.lane == 'standards-maintenance'"
    build = _steps("release.yml", "build-standards")
    reuse = next(step for step in build if step.get("id") == "reuse")
    assert reuse["if"] == "needs.detect.outputs.lane == 'main'"
    for name in [
        "Build package and exact local dependency wheels",
        "Build the plugin for native Oxlint integration tests",
        "Install locked documentation formatters",
        "Install the manifest formatter",
        "Install the pinned native tool bootstrap",
        "Install and attest integration native tools",
        "Test against the built wheel",
        "Smoke test the source distribution",
    ]:
        step = next(step for step in build if step.get("name") == name)
        assert step["if"] == "steps.reuse.outputs.reused != 'true'"
    names = [step.get("name") for step in build]
    assert names.index("Install the rule authoring parser") < names.index(
        "Build the plugin for native Oxlint integration tests"
    )
    assert names.index("Build the plugin for native Oxlint integration tests") < names.index(
        "Test against the built wheel"
    )
    assert names.index("Install the manifest formatter") < names.index("Test against the built wheel")
    publish = _job("release.yml", "publish-standards")
    assert publish["environment"] == "pypi-standards-release"
    assert publish["permissions"] == {"contents": "read", "id-token": "write"}


def test_python_release_runs_the_complete_ci_suite_before_building() -> None:
    release_test = _run("release.yml", "build-python", "Test the complete Python linter suite")
    ci_commands = [step.get("run") for step in _steps("ci.yml", "python")]
    assert 'bash ../../.github/scripts/ci-python-tests.sh "$EVENT_NAME" "$BASE_SHA" "$HEAD_SHA"' in ci_commands
    selector = (REPO_ROOT / ".github/scripts/ci-python-tests.sh").read_text(encoding="utf-8").splitlines()
    assert f'  {release_test} "$@" || status=$?' in selector
    assert selector[selector.index('if [[ "$event" != pull_request ]]; then') + 2] == "  run_tests_beside_typecheck"
    release_commands = [step.get("run") for step in _steps("release.yml", "build-python")]
    assert release_commands.index(release_test) < release_commands.index("uv build")


@pytest.mark.parametrize(
    ("workflow", "job"),
    [
        ("ci.yml", "package-tests"),
        ("ci.yml", "python-compatibility"),
        ("native-verify.yml", "verify"),
        ("release.yml", "build-standards"),
    ],
)
def test_native_plugin_attestation_fetch_uses_the_workflow_token(workflow: str, job: str) -> None:
    step = next(
        step
        for step in _steps(workflow, job)
        if "sarj_standards.libs.release.native_test_setup" in str(step.get("run", ""))
    )
    assert is_object_mapping(environment := step.get("env"))
    assert environment["GITHUB_TOKEN"] == "${{ github.token }}"


_KUBE_LINTER = f".local/share/mise/installs/{re.sub(r'[:/]', '-', MISE_REFS['kube-linter'])}/{TOOLS['kube-linter'].version}/kube-linter"
_KUBE_LINTER_CHECK = REPO_ROOT / ".github/scripts/ci-check-cached-kube-linter.sh"


@pytest.mark.parametrize("job", ["package-tests", "python-compatibility"])
def test_cached_kube_linter_is_checked_before_the_native_tools_are_installed(job: str) -> None:
    steps = _steps("ci.yml", job)
    names = [step.get("name") for step in steps]
    first = names.index("Cache kube-linter")
    assert names[first + 1 : first + 3] == [
        "Check the cached kube-linter",
        "Install and attest integration native tools",
    ]
    assert is_object_mapping(options := steps[first]["with"])
    assert options["path"] == f"~/{_KUBE_LINTER}"
    assert f"hashFiles('.github/scripts/{_KUBE_LINTER_CHECK.name}')" in str(options["key"])


@pytest.mark.parametrize(
    ("cached", "kept"), [(b"pinned", True), (b"other", False), (None, False)], ids=("same", "changed", "absent")
)
def test_only_the_pinned_kube_linter_survives_the_cache_check(
    tmp_path: Path, cached: bytes | None, *, kept: bool
) -> None:
    script = re.sub(r"\b[0-9a-f]{64}\b", hashlib.sha256(b"pinned").hexdigest(), _KUBE_LINTER_CHECK.read_text())
    binary = tmp_path / _KUBE_LINTER
    if cached is not None:
        binary.parent.mkdir(parents=True)
        binary.write_bytes(cached)
    subprocess.run(("bash", "-c", script), env={"HOME": str(tmp_path), "PATH": os.defpath}, check=True, timeout=30)
    assert binary.parent.exists() is kept


def test_native_verify_phases_run_every_make_verify_target_once() -> None:
    recipe = (REPO_ROOT / "Makefile").read_text(encoding="utf-8").split("\nverify:\n")[1].split("\n\n")[0]
    tail = (REPO_ROOT / ".github/scripts/make-verify-tail.sh").read_text(encoding="utf-8")
    strategy = _job("native-verify.yml", "verify")["strategy"]
    assert is_object_mapping(strategy)
    matrix = strategy["matrix"]
    assert is_object_mapping(matrix)
    phases = matrix["include"]
    assert is_object_list(phases)
    standards = next(phase for phase in phases if is_object_mapping(phase) and phase["phase"] == "standards tests")
    assert str(standards["run"]).startswith("TEST_JOBS=4 make ")
    commands = "\n".join(str(phase["run"]) for phase in phases if is_object_mapping(phase))

    assert sorted(_make_targets(commands)) == sorted(
        _make_targets(recipe.replace("$(MAKE)", "make")) + _make_targets(tail.replace('"$@"', "make"))
    )
    assert _job("native-verify.yml", "complete")["needs"] == "verify"
    assert _run("native-verify.yml", "complete", "Require every phase") == 'test "$RESULT" = success'


def _make_targets(text: str) -> list[str]:
    lines = [line.strip() for line in text.splitlines()]
    return [
        word
        for line in lines
        for word in line.partition("make --no-print-directory ")[2].split()
        if not word.startswith("-") and word != '"$target"'
    ] + [line.removeprefix("target=") for line in lines if line.startswith("target=verify-")]


@pytest.mark.parametrize(("failures", "status"), [(0, 0), (2, 0), (3, 1)])
def test_consumer_signature_audit_retries_transient_registry_failures(
    tmp_path: Path, failures: int, status: int
) -> None:
    assert _run("release.yml", "build-typescript", "Verify registry signatures for the consumer dependencies") == (
        'bash "$GITHUB_WORKSPACE/.github/scripts/release-audit-npm-signatures.sh"'
    )
    bin_directory = tmp_path / "bin"
    bin_directory.mkdir()
    attempts = tmp_path / "attempts"
    _write_executable(
        bin_directory / "npm",
        f"""
        #!/usr/bin/env bash
        echo "$*" >>"{attempts}"
        (( $(wc -l <"{attempts}") > {failures} ))
        """,
    )
    _write_executable(bin_directory / "sleep", "#!/usr/bin/env bash\n")
    result = subprocess.run(
        ("bash", str(REPO_ROOT / ".github/scripts/release-audit-npm-signatures.sh")),
        env={"PATH": f"{bin_directory}:/usr/bin:/bin", "RUNNER_TEMP": str(tmp_path)},
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == status
    assert attempts.read_text().splitlines() == [
        f"audit signatures --prefer-online --cache {tmp_path}/npm-consumer-cache"
    ] * min(failures + 1, 3)


def test_wheel_integration_installs_locked_documentation_formatters_before_testing() -> None:
    names = [step.get("name") for step in _steps("release.yml", "build-standards")]
    assert names.index("Install locked documentation formatters") < names.index("Test against the built wheel")
    assert _run("release.yml", "build-standards", "Install locked documentation formatters") == (
        "npm --prefix ../../apps/docs ci --ignore-scripts --no-audit --no-fund"
    )


def test_iac_release_installs_pinned_terraform_before_mandatory_semantic_tests() -> None:
    steps = _steps("release.yml", "build-iac")
    install_index, install = next(
        (index, step) for index, step in enumerate(steps) if step.get("name") == "Install pinned Terraform CLI"
    )
    test_index = next(index for index, step in enumerate(steps) if step.get("run") == "uv run pytest -q")

    assert install_index < test_index
    assert install["env"] == {
        "TERRAFORM_SHA256": "c020da3e2b9e6ab1484119034bfe4233aa2b1669fc10e2455edded020ccd0510",
        "TERRAFORM_VERSION": "1.17.3",
    }
    assert install["run"] == "bash ../../.github/scripts/ci-install-terraform.sh"
    assert "if" not in install
    assert "continue-on-error" not in install
    assert "if" not in steps[test_index]
    assert "continue-on-error" not in steps[test_index]
    assert _job("release.yml", "build-iac")["defaults"] == {"run": {"working-directory": "packages/iac"}}


def test_tsconfig_release_publishes_verified_registry_artifacts() -> None:
    workflow = (REPO_ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    tsconfig_publish = workflow.split("  publish-tsconfig:", 1)[1]

    assert "needs.build-tsconfig.outputs.artifact_sha256" in tsconfig_publish
    assert "verify_registry_publication.py npm" in tsconfig_publish
    assert "--publish" in tsconfig_publish
    assert "--environment npm-tsconfig-release" in tsconfig_publish


def test_typescript_release_verifies_its_own_registry_artifact() -> None:
    workflow = (REPO_ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    publish = workflow.split("  publish-typescript:", 1)[1].split("  build-bootstrap:", 1)[0]

    assert "needs.build-typescript.outputs.artifact_sha256" in publish
    assert "verify_registry_publication.py npm" in publish
    assert "--publish" in publish
    assert "--environment npm-typescript-release" in publish
    assert "needs.build-design" not in publish
    assert "@sarj/design" not in publish


def test_npm_release_reconciles_without_republishing() -> None:
    workflow = (REPO_ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    typescript_publish = workflow.split("  publish-typescript:", 1)[1].split("  build-bootstrap:", 1)[0]
    tsconfig_publish = workflow.split("  publish-tsconfig:", 1)[1]

    assert "schedule:" in workflow  # sarj-noqa: SARJ402 -- workflow text is the release-policy contract
    assert "cron: '17 * * * *'" in workflow  # sarj-noqa: SARJ402 -- workflow text is the release-policy contract
    assert (  # sarj-noqa: SARJ402 -- workflow text is the release-policy contract
        "BEFORE: ${{ github.event.before || github.sha }}" in workflow
    )
    assert "run: npm publish" not in workflow  # sarj-noqa: SARJ402 -- workflow text is the release-policy contract
    for publisher in (typescript_publish, tsconfig_publish):
        assert (  # sarj-noqa: SARJ402 -- workflow text is the release-policy contract
            "timeout-minutes: 45" in publisher
        )
        assert (  # sarj-noqa: SARJ402 -- workflow text is the release-policy contract
            "verify_registry_publication.py npm" in publisher
        )
        assert "--publish" in publisher  # sarj-noqa: SARJ402 -- workflow text is the release-policy contract


def test_npm_tag_recovery_checks_full_history_against_the_current_commit() -> None:
    workflow = (REPO_ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")

    assert (  # sarj-noqa: SARJ402 -- workflow text is the release-policy contract
        workflow.count("fetch-depth: 0") >= 9
    )
    assert (  # sarj-noqa: SARJ402 -- workflow text is the release-policy contract
        workflow.count("EXPECTED_COMMIT: ${{ github.sha }}") == 2
    )


def test_every_pypi_publish_job_fetches_its_verifier_before_it_downloads_or_uploads() -> None:
    document: object = yaml.safe_load((REPO_ROOT / ".github/workflows/release.yml").read_text())  # pyright: ignore[reportAny] -- narrow the workflow parser boundary.
    assert is_object_mapping(document)
    jobs = document["jobs"]
    assert is_object_mapping(jobs)
    orders: dict[str, list[str]] = {}
    markers = {
        "verify_registry_publication.py prepare-pypi": "fetch",
        "actions/download-artifact@": "download",
        "pypa/gh-action-pypi-publish@": "upload",
        "verify_registry_publication.py pypi": "verify",
    }
    for job in filter(lambda name: isinstance(name, str), jobs):
        steps = [f"{step.get('uses', '')} {step.get('run', '')}" for step in _steps("release.yml", str(job))]
        order = [label for step in steps for marker, label in markers.items() if marker in step]
        if "upload" in order:
            orders[str(job)] = order

    assert orders == {
        f"publish-{target}": ["fetch", "download", "upload", "verify"]
        for target in ("bootstrap", "contracts", "python", "sql", "iac", "standards")
    }


@pytest.mark.parametrize("target", ["bootstrap", "contracts", "python", "sql", "iac", "standards"])
def test_a_failed_verifier_fetch_stops_the_pypi_publish_job(target: str) -> None:
    step = next(step for step in _steps("release.yml", f"publish-{target}") if "prepare-pypi" in str(step.get("run")))

    assert step == {
        "name": "Fetch the PyPI verifier before anything is uploaded",
        "run": "uv run --script .github/scripts/verify_registry_publication.py prepare-pypi",
    }


def test_every_pypi_publish_job_verifies_exact_bytes_and_attestations() -> None:
    workflow = (REPO_ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")

    assert (  # sarj-noqa: SARJ402 -- workflow text is the release-policy contract
        workflow.count("verify_registry_publication.py pypi") == 6
    )
    assert (
        workflow.count("skip-existing: true") == 6
    )  # sarj-noqa: SARJ402 -- workflow text is the release-policy contract
    for project, environment in (
        ("sarj-standards-bootstrap", "pypi-bootstrap-release"),
        ("sarj-rule-contracts", "pypi-contracts-release"),
        ("sarj-python-lint", "pypi-python-release"),
        ("sarj-sql-lint", "pypi-sql-release"),
        ("sarj-iac-lint", "pypi-iac-release"),
    ):
        assert (
            f"--dist verified-dist --project {project}" in workflow
        )  # sarj-noqa: SARJ402 -- workflow text is the publisher contract
        assert (
            f"--environment {environment}" in workflow
        )  # sarj-noqa: SARJ402 -- workflow text is the publisher contract
    assert (
        "--project code-standards --project sarj-standards" in workflow
    )  # sarj-noqa: SARJ402 -- workflow text is the publisher contract
    assert (  # sarj-noqa: SARJ402 -- verifier text is the pinned supply-chain contract
        "pypi-attestations==0.0.32"
        in (REPO_ROOT / ".github/scripts/verify_registry_publication.py").read_text(encoding="utf-8")
    )


@pytest.mark.parametrize(
    ("git_mode", "http_status", "expected_recovery"),
    [
        ("existing", "200", "false"),
        ("missing", "200", "true"),
        ("existing", "404", "true"),
    ],
)
def test_release_tag_preflight_classifies_only_confirmed_recovery(
    tmp_path: Path,
    git_mode: str,
    http_status: str,
    expected_recovery: str,
) -> None:
    result, output = _run_release_tag_preflight(
        tmp_path,
        git_mode=git_mode,
        http_status=http_status,
    )

    assert result.returncode == 0, result.stderr
    assert f"recovery={expected_recovery}\n" in output
    assert "standards_tag=standards-v5.0.0\n" in output


@pytest.mark.parametrize(
    ("git_mode", "http_status"),
    [
        ("error", "200"),
        ("existing", "403"),
        ("existing", "500"),
        ("existing", "transport-error"),
    ],
)
def test_release_tag_preflight_fails_closed_on_operational_errors(
    tmp_path: Path,
    git_mode: str,
    http_status: str,
) -> None:
    result, output = _run_release_tag_preflight(
        tmp_path,
        git_mode=git_mode,
        http_status=http_status,
    )

    assert result.returncode != 0
    assert not output


def test_release_tag_preflight_rejects_malformed_manifest(tmp_path: Path) -> None:
    result, output = _run_release_tag_preflight(tmp_path, malformed_manifest=True)

    assert result.returncode != 0
    assert not output


@pytest.mark.parametrize("filename", ["release.yml", "release-tags.yml"])
@pytest.mark.parametrize(
    "terminal",
    [
        None,
        "success",
        "failure",
        "cancelled",
        "skipped",
        "package-success",
        "package-failure",
        "package-pending",
        "package-duplicate",
        "package-skipped",
        "package-rerun",
        "package-missing",
        "package-list-growing",
    ],
)
def test_release_fallback_requires_successful_terminal_ci(tmp_path: Path, filename: str, terminal: str | None) -> None:
    _checkout_scripts(tmp_path)
    jobs = [{"name": "Detect affected checks", "status": "completed", "conclusion": "success"}]
    if terminal is not None and terminal.startswith("package-"):
        package = {"name": "CI packages", "status": "completed", "conclusion": "success"}
        match terminal:
            case "package-failure":
                package["conclusion"] = "failure"
            case "package-pending":
                package["status"] = "in_progress"
                package["conclusion"] = ""
            case "package-skipped":
                package["conclusion"] = "skipped"
            case _:
                pass
        if terminal != "package-missing":
            jobs.append(package)
        if terminal == "package-duplicate":
            jobs.append(package)
        jobs.extend(
            (
                {
                    "name": "CI complete",
                    "status": "completed",
                    "conclusion": "success"
                    if terminal in {"package-failure", "package-pending", "package-duplicate", "package-skipped"}
                    else "failure",
                },
                {"name": "npm-audit (apps/docs)", "status": "completed", "conclusion": "failure"},
            )
        )
    elif terminal is not None:
        jobs.append({"name": "CI complete", "status": "completed", "conclusion": terminal})
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    list_grows = terminal == "package-list-growing"
    _write_executable(fake_bin / "sleep", f"#!/bin/sh\nexit {0 if list_grows else 99}\n")
    _write_executable(
        fake_bin / "gh",
        f"""
        #!{sys.executable}
        import json, os, sys
        with open(os.environ['CALLS'], 'a') as log:
            log.write(json.dumps(sys.argv[1:]) + '\\n')
        endpoint = sys.argv[4]
        if endpoint.endswith('/jobs'):
            document = json.loads(os.environ['JOBS'])
            if {list_grows} and open(os.environ['CALLS']).read().count('/jobs') == 1:
                document['total_count'] += 1
            print(json.dumps(document))
        elif '/workflows/' in endpoint:
            run = {{'head_sha': os.environ['TARGET_SHA'], 'head_branch': os.environ['TARGET_BRANCH'], 'event': 'push', 'path': '.github/workflows/' + endpoint.split('/workflows/')[1].split('/')[0], 'head_repository': {{'full_name': os.environ['GITHUB_REPOSITORY']}}, 'id': 42, 'run_attempt': 1, 'conclusion': json.loads(os.environ['RUN_CONCLUSION']) if '/ci.yml/' in endpoint else 'success'}}
            wrong_sha = {{**run, 'head_sha': 'b' * 40, 'conclusion': 'success'}}
            wrong_repo = {{**run, 'head_repository': {{'full_name': 'untrusted/repo'}}, 'conclusion': 'success'}}
            print(json.dumps({{'workflow_runs': [wrong_sha, wrong_repo, run]}}))
        else:
            print(json.dumps({{'head_sha': os.environ['TARGET_SHA'], 'head_branch': os.environ['TARGET_BRANCH'], 'event': 'push', 'path': '.github/workflows/ci.yml', 'head_repository': {{'full_name': os.environ['GITHUB_REPOSITORY']}}, 'id': 42, 'run_attempt': int(os.environ['FINAL_ATTEMPT']), 'conclusion': json.loads(os.environ['RUN_CONCLUSION'])}}))
        """,
    )
    process = subprocess.run(
        (
            "bash",
            "-euo",
            "pipefail",
            "-c",
            _run(filename, "release-safety", "Require successful checks for this exact revision"),
        ),
        cwd=tmp_path,
        env={
            "PATH": f"{fake_bin}:/usr/bin:/bin",
            "JOBS": json.dumps({"total_count": len(jobs), "jobs": jobs}),
            "TARGET_SHA": "a" * 40,
            "TARGET_BRANCH": "main",
            "GITHUB_REPOSITORY": "example/repo",
            "CALLS": str(tmp_path / "calls.jsonl"),
            "RUN_CONCLUSION": json.dumps(
                "failure" if terminal is not None and terminal.startswith("package-") else None
            ),
            "FINAL_ATTEMPT": "2" if terminal == "package-rerun" else "1",
        },
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    assert (process.returncode == 0) is (terminal in {"success", "package-success", "package-list-growing"}), (
        process.stderr
    )
    assert ("waiting for the complete job list" in process.stdout) is list_grows
    calls = (tmp_path / "calls.jsonl").read_text().splitlines()
    expected = [
        [
            "api",
            "--method",
            "GET",
            f"repos/example/repo/actions/workflows/{workflow}/runs",
            "-f",
            "head_sha=" + "a" * 40,
            "-f",
            "event=push",
            "-f",
            "per_page=10",
        ]
        for workflow in ("repo-ci.yml", "private-refs.yml", "ci.yml")
    ]
    if list_grows:
        expected.append(expected[-1])
    jobs_call = ["api", "--method", "GET", "repos/example/repo/actions/runs/42/attempts/1/jobs", "-f", "per_page=100"]
    expected[3:3] = [jobs_call]
    if list_grows:
        expected.append(jobs_call)
    if terminal in {"success", "package-success", "package-rerun", "package-list-growing"}:
        expected.append(["api", "--method", "GET", "repos/example/repo/actions/runs/42"])
    assert [json.loads(call) for call in calls] == expected


def test_checks_a_release_requires_are_grouped_by_the_pushed_commit() -> None:
    required: list[str] = re.findall(
        r"'([\w-]+\.yml)\|", (REPO_ROOT / ".github/scripts/release-require-checks.sh").read_text(encoding="utf-8")
    )
    assert len(required) == 3
    assert [filename for filename in required if "github.sha" not in _concurrency_group(filename)] == []


def test_package_qualification_preserves_non_documentation_prerequisites() -> None:
    full = _job("ci.yml", "complete")
    packages = _job("ci.yml", "packages-complete")
    full_needs = full["needs"]
    package_needs = packages["needs"]
    assert is_object_list(full_needs)
    assert is_object_list(package_needs)
    assert set(package_needs) == set(full_needs) - {
        "docs-build",
        "docs-deploy",
        "npm-audit",
        "packages-complete",
        "python-compatibility",
        "codeql",
        "standards",
    }
    assert packages["if"] == "always()"
    standards = str(_steps("ci.yml", "standards")[-1]["if"]).removeprefix("needs.changes.result != 'success' || ")
    assert str(_steps("ci.yml", "packages-complete")[-1]["if"]).endswith(
        f"(needs.changes.outputs.standards != 'false' && ({standards}))"
    )
    assert "ci-record-analysis.sh" not in json.dumps(packages)
    assert _job("ci.yml", "docs-deploy")["needs"] == ["docs-build", "npm-audit"]


class _LaneCheckout(NamedTuple):
    root: Path
    legacy_sha: str
    controller_sha: str
    runner_temp: Path
    binaries: Path


def _lane_git(root: Path, *arguments: str) -> str:
    return subprocess.run(
        (
            "git",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            *arguments,
        ),
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    ).stdout.strip()


@pytest.fixture
def lane_checkout(tmp_path: Path) -> _LaneCheckout:
    root = tmp_path / "publisher"
    root.mkdir()
    _lane_git(root, "init", "--quiet")
    (root / "publication.txt").write_text("older main publication\n")
    _lane_git(root, "add", ".")
    _lane_git(root, "commit", "--quiet", "-m", "older main without the lane helper")
    legacy_sha = _lane_git(root, "rev-parse", "HEAD")
    helper = root / ".github/scripts/release_lane.py"
    helper.parent.mkdir(parents=True)
    helper.write_bytes((REPO_ROOT / ".github/scripts/release_lane.py").read_bytes())
    _lane_git(root, "add", ".")
    _lane_git(root, "commit", "--quiet", "-m", "trusted workflow controller")
    controller_sha = _lane_git(root, "rev-parse", "HEAD")
    _lane_git(root, "checkout", "--quiet", "--detach", legacy_sha)
    runner_temp = tmp_path / "runner-temp"
    runner_temp.mkdir()
    binaries = tmp_path / "bin"
    binaries.mkdir()
    _write_executable(
        binaries / "uv",
        """
        #!/bin/sh
        [ "$1" = run ] && [ "$2" = --script ] || exit 64
        shift 2
        exec "$FIXTURE_PYTHON" "$@"
        """,
    )
    return _LaneCheckout(root, legacy_sha, controller_sha, runner_temp, binaries)


@pytest.mark.parametrize(
    ("scenario", "source_ref", "expected_status"),
    [
        ("legacy-main", "refs/heads/main", 0),
        ("current-main", "refs/heads/main", 0),
        ("untrusted-maintenance-helper", "refs/heads/maintenance/standards-8.101", 2),
        ("wrong-source-sha", "refs/heads/main", 2),
        ("missing-maintenance-helper", "refs/heads/maintenance/standards-8.101", 2),
        ("missing-feature-helper", "refs/heads/feature/release", 2),
        ("missing-controller", "refs/heads/main", 128),
        ("symbolic-controller", "refs/heads/main", 1),
        ("maintenance-source", "refs/heads/maintenance/standards-8.101", 2),
        ("feature-source", "refs/heads/feature/release", 2),
    ],
)
def test_tag_lane_runs_the_yaml_step_against_the_exact_publisher_checkout(
    lane_checkout: _LaneCheckout, scenario: str, source_ref: str, expected_status: int
) -> None:
    source_helper = scenario in {"current-main", "maintenance-source", "feature-source", "untrusted-maintenance-helper"}
    source_sha = lane_checkout.controller_sha if source_helper else lane_checkout.legacy_sha
    if source_helper:
        _lane_git(lane_checkout.root, "checkout", "--quiet", "--detach", source_sha)
    if scenario == "untrusted-maintenance-helper":
        helper = lane_checkout.root / ".github/scripts/release_lane.py"
        helper.write_text("from pathlib import Path\nPath('untrusted-helper-executed').touch()\n")
        _lane_git(lane_checkout.root, "add", ".")
        _lane_git(lane_checkout.root, "commit", "--quiet", "-m", "untrusted candidate helper")
        source_sha = _lane_git(lane_checkout.root, "rev-parse", "HEAD")
    controller_sha = lane_checkout.controller_sha
    if scenario == "missing-controller":
        controller_sha = "b" * 40
    elif scenario == "symbolic-controller":
        controller_sha = "HEAD"
    if scenario == "wrong-source-sha":
        source_sha = "a" * 40
    output = lane_checkout.runner_temp / "github-output"
    result = subprocess.run(
        (
            "bash",
            "-euo",
            "pipefail",
            "-c",
            _run("release-tags.yml", "preflight", "Validate the successful publisher's exact source lane"),
        ),
        cwd=lane_checkout.root,
        env={
            "PATH": f"{lane_checkout.binaries}:/usr/bin:/bin",
            "FIXTURE_PYTHON": sys.executable,
            "SOURCE_REF": source_ref,
            "SOURCE_SHA": source_sha,
            "CONTROLLER_SHA": controller_sha,
            "RUNNER_TEMP": str(lane_checkout.runner_temp),
            "GITHUB_OUTPUT": str(output),
        },
        check=False,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == expected_status, result.stderr
    assert (lane_checkout.root / ".github/scripts/release_lane.py").exists() is source_helper
    assert not _lane_git(lane_checkout.root, "status", "--porcelain=v1")
    if expected_status == 0:
        assert output.read_text() == "lane=main\n"
        assert f"publication at {source_sha}" in result.stdout
    else:
        assert not output.exists()
    materialized = lane_checkout.runner_temp / "release-lane-controller.py"
    assert not (lane_checkout.root / "untrusted-helper-executed").exists()
    if scenario not in {"missing-controller", "symbolic-controller"}:
        assert materialized.is_file()
        assert materialized.read_bytes() == (REPO_ROOT / ".github/scripts/release_lane.py").read_bytes()
    elif scenario == "symbolic-controller":
        assert not materialized.exists()
