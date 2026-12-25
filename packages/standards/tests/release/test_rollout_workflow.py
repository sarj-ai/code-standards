from __future__ import annotations

import ast
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import TYPE_CHECKING, TypeGuard

from pydantic import RootModel
import pytest
import yaml

from sarj_standards.libs.release.process import credential_free_environment
from sarj_standards.libs.typed_containers import is_object_mapping


if TYPE_CHECKING:
    from collections.abc import Sequence


REPO_ROOT = Path(__file__).resolve().parents[4]
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "standards-rollout.yml"


def _is_object(value: object) -> TypeGuard[dict[str, object]]:
    return is_object_mapping(value) and all(isinstance(key, str) for key in value)


def _is_array(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def _load_yaml(path: Path) -> object:
    parsed: object = yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)  # pyright: ignore[reportAny] -- PyYAML BaseLoader preserves workflow scalars as strings for the assertions below.
    return parsed


def _workflow() -> dict[str, object]:
    parsed = _load_yaml(WORKFLOW)
    assert _is_object(parsed)
    return parsed


def _rendered_workflow() -> str:
    values: list[str] = []

    def collect(
        value: object,  # sarj-noqa: SARJ528 -- Traverse raw native YAML nodes.
    ) -> None:
        if isinstance(value, str):
            values.append(value)
        elif _is_array(value):
            for item in value:
                collect(item)
        elif _is_object(value):
            for key, item in value.items():
                values.append(key)
                collect(item)

    collect(_workflow())
    return "\n".join(values)


def _controller_literals() -> frozenset[str]:
    tree = ast.parse(
        (REPO_ROOT / "packages/standards/src/sarj_standards/libs/release/rollout.py").read_text(encoding="utf-8")
    )
    return frozenset(
        node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, str)
    )


def test_rollout_is_downstream_of_release_and_reconciles_every_four_hours() -> None:
    workflow = _workflow()
    trigger = workflow.get("on")
    assert _is_object(trigger)

    assert set(trigger) == {"schedule", "workflow_dispatch"}
    assert trigger["schedule"] == [{"cron": "37 */4 * * *"}]
    dispatch = trigger["workflow_dispatch"]
    assert _is_object(dispatch)
    inputs = dispatch["inputs"]
    assert _is_object(inputs)
    version = inputs["version"]
    assert _is_object(version)
    assert version["required"] == "true"
    rendered = _rendered_workflow()
    assert "github.event.workflow_run" not in rendered
    release = _load_yaml(REPO_ROOT / ".github/workflows/release.yml")
    assert _is_object(release)
    release_trigger = release.get("on")
    assert _is_object(release_trigger)
    assert "workflow_run" not in release_trigger


def test_rollout_worker_uses_validated_per_consumer_hosts_with_the_existing_default() -> None:
    workflow = _workflow()
    jobs = workflow["jobs"]
    assert _is_object(jobs)
    job = jobs["rollout"]
    assert _is_object(job)

    assert job["runs-on"] == "${{ matrix.consumer.workflow_runner || 'ubuntu-latest' }}"
    assert "workflow_runner" in _controller_literals()


def test_rollout_token_is_installation_scoped_and_never_persisted_by_checkout() -> None:
    workflow = _rendered_workflow()
    controller_literals = _controller_literals()

    assert "persist-credentials\nfalse" in workflow
    assert "STANDARDS_ROLLOUT_APP_ID" in workflow
    assert "STANDARDS_ROLLOUT_APP_PRIVATE_KEY" in workflow
    assert "STANDARDS_ROLLOUT_REGISTRY_TOML" in workflow
    assert "permission-issues" not in workflow
    assert "permission-contents\nwrite" in workflow
    assert "permission-pull-requests\nwrite" in workflow
    assert "permission-workflows\nwrite" in workflow
    assert "issues\nwrite" in workflow
    assert "git push" not in workflow
    assert {"GH_TOKEN", "GITHUB_TOKEN"}.issubset(controller_literals)
    assert "STANDARDS_ROLLOUT_" in controller_literals


@pytest.mark.parametrize("job_name", ["plan", "rollout", "report"])
def test_only_the_consumer_write_token_is_repository_scoped(job_name: str) -> None:
    jobs = _workflow()["jobs"]
    assert _is_object(jobs)
    job = jobs[job_name]
    assert _is_object(job)
    steps = job["steps"]
    assert _is_array(steps)
    token = next(step for step in steps if _is_object(step) and step.get("id") == "app-token")
    assert _is_object(token)
    inputs = token["with"]
    assert _is_object(inputs)
    assert inputs.get("repositories") == (
        "${{ steps.token-scope.outputs.repository }}" if job_name == "rollout" else None
    )


@pytest.mark.parametrize(
    ("consumer", "repository"),
    [
        ("example/app@main", "app"),
        ("example/app@feature/with@sign", "app"),
        ("", None),
        ("example/app", None),
        ("example/app@", None),
        ("example/@main", None),
        ("other/app@main", None),
        ("example/app,another@main", None),
        ("example/app\nrepository=another@main", None),
    ],
)
def test_rollout_token_selection_cannot_fall_back_to_the_installation(
    tmp_path: Path, consumer: str, repository: str | None
) -> None:
    output = tmp_path / "outputs"
    environment = {
        **credential_free_environment(),
        "CONSUMER": consumer,
        "GITHUB_REPOSITORY_OWNER": "example",
        "GITHUB_OUTPUT": str(output),
    }
    result = _run_rollout("rollout-token-repository.sh", environment)
    assert result.returncode == (0 if repository is not None else 1)
    if repository is None:
        assert not output.exists()
    else:
        assert output.read_text(encoding="utf-8") == f"repository={repository}\n"


def test_release_tags_dispatches_rollout_from_the_immutable_release_tag() -> None:
    workflow = _load_yaml(REPO_ROOT / ".github/workflows/release-tags.yml")
    assert _is_object(workflow)
    jobs = workflow.get("jobs")
    assert _is_object(jobs)
    dispatch = jobs.get("dispatch-rollout")
    assert _is_object(dispatch)
    permissions = dispatch.get("permissions")
    assert _is_object(permissions)
    assert permissions.get("actions") == "write"
    assert permissions.get("contents") == "read"
    assert dispatch.get("needs") == ["preflight", "release-safety", "tag"]
    condition = dispatch.get("if")
    assert isinstance(condition, str)
    assert "needs.preflight.outputs.recovery == 'false'" in condition
    assert "needs.release-safety.result == 'success'" in condition
    assert "needs.tag.result == 'success'" in condition
    steps = dispatch.get("steps")
    assert _is_array(steps)
    assert len(steps) == 3
    harden = steps[0]
    assert _is_object(harden)
    assert harden.get("uses") == "step-security/harden-runner@2729a7c62761011636927c1fdd6ae297c79cf96c"
    checkout = steps[1]
    assert _is_object(checkout)
    assert checkout["uses"] == "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1"
    options = checkout["with"]
    assert _is_object(options)
    assert options["ref"] == "${{ github.sha }}"
    assert options["persist-credentials"] == "false"
    step = steps[2]
    assert _is_object(step)
    command = step.get("run")
    assert isinstance(command, str)
    assert command == "bash .github/scripts/dispatch-standards-rollout.sh"
    command = _release_dispatch_command()
    assert 'version="${STANDARDS_TAG#standards-v}"' in command
    assert "gh workflow run standards-rollout.yml" in command
    assert '--repo "$GITHUB_REPOSITORY"' in command
    assert '--ref "standards-v$upgrade"' in command
    assert '-f version="$upgrade"' in command


@pytest.mark.parametrize(
    ("state", "finished", "dispatch"),
    [
        ("in_progress", False, False),
        ("pending", False, False),
        ("waiting", False, False),
        ("requested", False, False),
        ("queued", False, False),
        ("in_progress", True, True),
        ("", False, True),
    ],
)
@pytest.mark.parametrize("event", ["schedule", "workflow_dispatch"])
def test_publication_preserves_active_controllers_without_duplicate_dispatch(
    tmp_path: Path, state: str, finished: bool, dispatch: bool, event: str
) -> None:
    records = [{"databaseId": 17, "status": state, "event": event, "attempt": 1}] if state else []
    jobs = {
        "total_count": 2,
        "jobs": [
            {"name": "plan", "status": "completed"},
            {"name": "report", "status": "completed" if finished else "in_progress"},
        ],
    }
    recorder = _rollout_recorder(
        tmp_path,
        ACTIVE_RUNS=json.dumps(records),
        ROLLOUT_JOBS=json.dumps(jobs),
        STANDARDS_TAG="standards-v8.40.0",
    )

    recorder.environment.update(_dispatch_step_environment("e" * 40))
    result = _run_rollout("dispatch-standards-rollout.sh", recorder.environment)

    assert result.returncode == 0, result.stderr
    commands = _recorded_commands(recorder.commands)
    mutations = [command for command in commands if command[:3] == ["gh", "workflow", "run"]]
    assert bool(mutations) is dispatch
    assert not any(command[:3] == ["gh", "run", "cancel"] for command in commands)
    if dispatch:
        assert mutations[0][mutations[0].index("--ref") + 1] == "standards-v8.39.0"
        assert mutations[0][-4:] == ["-f", "version=8.39.0", "-f", "preserve_baselines=true"]
    concurrency = _workflow()["concurrency"]
    assert _is_object(concurrency)
    assert concurrency["cancel-in-progress"] == "false"


@pytest.mark.parametrize(
    ("created", "dispatched"),
    [
        (datetime(2026, 12, 7, 19, 13, 37, tzinfo=UTC), True),
        (datetime.now(UTC) - timedelta(hours=25), True),
        (datetime.now(UTC) - timedelta(hours=23), False),
    ],
    ids=["recorded-queued-without-jobs", "older-than-a-day", "within-a-day"],
)
def test_an_abandoned_run_does_not_hold_back_the_next_rollout(
    tmp_path: Path, created: datetime, *, dispatched: bool
) -> None:
    run = {
        "databaseId": 47_899_669_368,
        "status": "queued",
        "attempt": 1,
        "createdAt": created.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    recorder = _rollout_recorder(tmp_path, ACTIVE_RUNS=json.dumps([run]), STANDARDS_TAG="standards-v8.40.0")

    result = _run_rollout("dispatch-standards-rollout.sh", recorder.environment)

    assert result.returncode == 0, result.stderr
    commands = _recorded_commands(recorder.commands)
    assert any(command[:3] == ["gh", "workflow", "run"] for command in commands) is dispatched


@pytest.mark.parametrize("failure", ["list", "jobs"])
def test_publication_does_not_dispatch_when_running_job_metadata_is_unavailable(tmp_path: Path, failure: str) -> None:
    recorder = _rollout_recorder(
        tmp_path,
        ACTIVE_RUNS='[{"databaseId":17,"status":"in_progress","attempt":1}]',
        GH_LIST_STATUS="17" if failure == "list" else "0",
        GH_JOBS_STATUS="19" if failure == "jobs" else "0",
        STANDARDS_TAG="standards-v8.40.0",
    )

    assert _run_rollout("dispatch-standards-rollout.sh", recorder.environment).returncode != 0
    commands = _recorded_commands(recorder.commands)
    assert not any(command[:3] in (["gh", "run", "cancel"], ["gh", "workflow", "run"]) for command in commands)


def _release_dispatch_command() -> str:
    return (REPO_ROOT / ".github/scripts/dispatch-standards-rollout.sh").read_text(encoding="utf-8")


def _dispatch_step_environment(published: str) -> dict[str, str]:
    workflow = _load_yaml(REPO_ROOT / ".github/workflows/release-tags.yml")
    assert _is_object(workflow)
    jobs = workflow["jobs"]
    assert _is_object(jobs)
    dispatch = jobs["dispatch-rollout"]
    assert _is_object(dispatch)
    steps = dispatch["steps"]
    assert _is_array(steps)
    step = steps[-1]
    assert _is_object(step)
    step_environment = step["env"]
    assert _is_object(step_environment)
    context = {
        "${{ github.token }}": "fixture-token",
        "${{ needs.preflight.outputs.standards_tag }}": "standards-v8.40.0",
        "${{ github.event.workflow_run.head_sha }}": published,
    }
    environment: dict[str, str] = {}
    for name, expression in step_environment.items():
        assert isinstance(expression, str)
        environment[name] = context[expression]
    return environment


@dataclass(frozen=True)
class _RolloutRecorder:
    environment: dict[str, str]
    commands: Path


def _package_index(*versions: str, yanked: Sequence[str] = ()) -> str:
    return json.dumps({"releases": {version: [{"yanked": version in yanked}] for version in versions}})


def _rollout_recorder(tmp_path: Path, **values: str) -> _RolloutRecorder:
    commands = tmp_path / "commands.jsonl"
    binary = tmp_path / "bin"
    binary.mkdir()
    runner = binary / "runner"
    runner.write_text(
        f"#!{sys.executable}\n"
        r"""
import json
import os
from pathlib import Path
import sys
name = Path(sys.argv[0]).name
args = sys.argv[1:]
with Path(os.environ["RECORDS"]).open("a") as stream:
    stream.write(json.dumps([name, *args]) + "\n")
if name == "curl":
    print(os.environ.get("PACKAGE_INDEX", '{"releases": {}}'))
    sys.exit(int(os.environ.get("CURL_STATUS", "0")))
elif name == "uv":
    if "--github-output" in args:
        Path(args[args.index("--github-output") + 1]).write_text(os.environ.get("MATRIX_OUTPUT", "consumers=[]\n"))
    print("controller output")
    sys.exit(int(os.environ.get("UV_STATUS", "0")))
elif name == "gh" and args[:2] == ["issue", "list"]:
    print(os.environ.get("ISSUES", "[]"))
elif name == "gh" and args[:2] == ["run", "list"]:
    status = int(os.environ.get("GH_LIST_STATUS", "0"))
    if status:
        sys.exit(status)
    selected = args[args.index("--status") + 1]
    print(json.dumps([row for row in json.loads(os.environ.get("ACTIVE_RUNS", "[]")) if row["status"] == selected]))
elif name == "gh" and args[0] == "api" and "/git/ref/heads/" in args[1]:
    print(os.environ.get("BASE_SHA", "b" * 40))
    sys.exit(int(os.environ.get("GH_REF_STATUS", "0")))
elif name == "gh" and args[0] == "api" and "/git/matching-refs/" in args[1]:
    print(os.environ.get("ROLLOUT_SHA", "none"))
elif name == "gh" and args[0] == "api" and "/actions/artifacts?" in args[1]:
    print(os.environ.get("FAILED_RUN", ""))
elif name == "gh" and args[0] == "api" and "/jobs?" in args[1]:
    status = int(os.environ.get("GH_JOBS_STATUS", "0"))
    if status:
        sys.exit(status)
    print(os.environ.get("ROLLOUT_JOBS", "{}"))
elif name == "sha256sum" and "--check" not in args:
    from hashlib import sha256
    print(sha256(sys.stdin.buffer.read()).hexdigest() + "  -")
""",
        encoding="utf-8",
    )
    runner.chmod(0o755)
    for name in ("uv", "curl", "git", "gh", "sha256sum"):
        (binary / name).symlink_to(runner)
    output = tmp_path / "outputs"
    output.touch()
    summary = tmp_path / "summary"
    summary.touch()
    inherited = credential_free_environment()
    environment = {
        **inherited,
        "PATH": f"{binary}{os.pathsep}{inherited['PATH']}",
        "RECORDS": str(commands),
        "RUNNER_TEMP": str(tmp_path),
        "GITHUB_OUTPUT": str(output),
        "GITHUB_STEP_SUMMARY": str(summary),
        "GITHUB_REPOSITORY": "example/standards",
        "GITHUB_SERVER_URL": "https://github.com",
        "GITHUB_RUN_ID": "123",
        "GH_TOKEN": "fixture-token",
        "REGISTRY_TOML": "fixture registry\n",
        "VERSION": "8.39.0",
        "PACKAGE_INDEX": _package_index(*(f"8.{minor}.0" for minor in range(20, 40))),
        **values,
    }
    return _RolloutRecorder(environment=environment, commands=commands)


def _run_rollout(script: str, environment: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ("bash", str(REPO_ROOT / ".github/scripts" / script)),
        cwd=REPO_ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )


class _RecordedCommand(RootModel[list[str]]):
    pass


def _recorded_commands(path: Path) -> list[list[str]]:
    if not path.exists():
        return []
    return [_RecordedCommand.model_validate_json(line).root for line in path.read_text(encoding="utf-8").splitlines()]


@pytest.mark.parametrize(
    ("requested", "event", "expected", "status"),
    [
        ("8.38.4", "workflow_dispatch", "8.38.4", 0),
        ("", "schedule", "8.29.0", 0),
        ("", "workflow_dispatch", "", 2),
        ("bad; command", "workflow_dispatch", "", 2),
    ],
)
def test_rollout_version_looks_up_the_upgrade_release_only_for_the_schedule(
    tmp_path: Path, requested: str, event: str, expected: str, status: int
) -> None:
    recorder = _rollout_recorder(tmp_path, REQUESTED_VERSION=requested, EVENT_NAME=event)

    result = _run_rollout("rollout-version.sh", recorder.environment)

    assert result.returncode == status
    assert Path(recorder.environment["GITHUB_OUTPUT"]).read_text(encoding="utf-8") == (
        f"version={expected}\n" if expected else ""
    )
    assert [command[0] for command in _recorded_commands(recorder.commands)] == (
        ["curl"] if event == "schedule" else []
    )


@pytest.mark.parametrize(
    ("versions", "yanked", "expected"),
    [
        (("9.878.0", "9.879.0", "9.880.0"), (), "9.879.0"),
        (("9.869.0", "9.878.0", "9.879.0"), (), "9.869.0"),
        (("9.871.0", "9.876.0", "9.883.0"), (), "9.876.0"),
        (("9.878.0", "9.879.0", "9.880.0"), ("9.879.0",), "9.878.0"),
        (("9.879.0", "9.879.1", "9.880.0"), (), "9.879.1"),
        (("9.873.0", "9.874.0", "9.880.0"), (), "9.873.0"),
        (("9.869.0", "9.874.0", "9.880.0"), (), "9.869.0"),
        (("9.908.0", "9.909.0", "9.910.0"), (), "9.910.0"),
        (("9.908.0", "9.909.0", "9.910.0", "9.911.0"), (), "9.910.0"),
        (("9.908.0", "9.909.0", "9.910.0", "9.911.0"), ("9.910.0",), "9.908.0"),
        (("9.909.0", "9.910.0", "9.919.0", "9.920.0"), (), "9.919.0"),
        (("9.869.0", "9.879.0", "9.880.0"), ("9.879.0", "9.880.0"), "9.869.0"),
        (("9.999.0", "9.1000.0"), (), "9.999.0"),
        (("9.883.0", "10.0.0"), (), "9.883.0"),
    ],
    ids=[
        "finished",
        "unfinished",
        "gaps",
        "yanked-last",
        "patch",
        "broken",
        "only-broken-skips-the-group",
        "replacement-of-a-broken-upgrade",
        "replacement-stays-until-the-group-ends",
        "yanked-replacement",
        "next-group-follows-a-replacement",
        "only-yanked-skips-the-group",
        "numeric-order",
        "major",
    ],
)
def test_consumers_upgrade_to_the_newest_good_release_of_a_finished_group(
    tmp_path: Path, versions: Sequence[str], yanked: Sequence[str], expected: str
) -> None:
    recorder = _rollout_recorder(tmp_path, PACKAGE_INDEX=_package_index(*versions, yanked=yanked))

    result = _run_rollout("rollout-upgrade-release.sh", recorder.environment)

    assert (result.returncode, result.stdout) == (0, f"{expected}\n"), result.stderr


@pytest.mark.parametrize(
    "index",
    [
        {"PACKAGE_INDEX": '{"releases": {}}'},
        {"PACKAGE_INDEX": '{"releases": {"9.879.0": [{"yanked": false}]}}'},
        {"PACKAGE_INDEX": "not json"},
        {"CURL_STATUS": "22"},
    ],
    ids=["empty", "no-finished-group", "malformed", "unreachable"],
)
def test_a_schedule_without_an_upgrade_release_fails(tmp_path: Path, index: dict[str, str]) -> None:
    recorder = _rollout_recorder(tmp_path, REQUESTED_VERSION="", EVENT_NAME="schedule", **index)

    assert _run_rollout("rollout-version.sh", recorder.environment).returncode != 0
    assert not Path(recorder.environment["GITHUB_OUTPUT"]).read_text(encoding="utf-8")


@pytest.mark.parametrize("published", ["8.39.0", "8.41.0"])
def test_a_release_that_finishes_no_group_starts_no_rollout(tmp_path: Path, published: str) -> None:
    recorder = _rollout_recorder(
        tmp_path,
        STANDARDS_TAG=f"standards-v{published}",
        PACKAGE_INDEX=_package_index("8.29.0", "8.38.0", *(("8.40.0",) if published == "8.41.0" else ())),
    )

    result = _run_rollout("dispatch-standards-rollout.sh", recorder.environment)

    assert result.returncode == 0, result.stderr
    assert {command[0] for command in _recorded_commands(recorder.commands)} == {"curl"}


def test_a_scheduled_consumer_leg_runs_the_controller_of_the_release_it_applies() -> None:
    jobs = _workflow()["jobs"]
    assert _is_object(jobs)
    job = jobs["rollout"]
    assert _is_object(job)
    steps = job["steps"]
    assert _is_array(steps)
    options = {
        str(step["uses"]).partition("@")[0]: step["with"] for step in steps if _is_object(step) and "uses" in step
    }
    checkout = options["actions/checkout"]
    assert _is_object(checkout)
    assert checkout["ref"] == (
        "${{ github.event_name == 'schedule' && "
        "format('refs/tags/standards-v{0}', needs.plan.outputs.version) || github.sha }}"
    )
    setup_uv = options["astral-sh/setup-uv"]
    assert _is_object(setup_uv)
    assert setup_uv["version-file"] == "packages/standards/uv.toml"


@pytest.mark.parametrize("controller_status", [0, 17])
def test_rollout_plan_preserves_controller_status_matrix_and_private_registry(
    tmp_path: Path, controller_status: int
) -> None:
    recorder = _rollout_recorder(
        tmp_path, UV_STATUS=str(controller_status), MATRIX_OUTPUT='consumers=[{"identity":"example/app"}]\n'
    )
    environment = recorder.environment
    commands = recorder.commands
    result = _run_rollout("rollout-plan.sh", environment)
    assert result.returncode == 0
    output = Path(environment["GITHUB_OUTPUT"]).read_text(encoding="utf-8")
    assert (
        output
        == f"plan_status={controller_status}\nconsumers="
        + ('[{"identity":"example/app"}]' if controller_status == 0 else "[]")
        + "\n"
    )
    registry = tmp_path / "standards-rollout.toml"
    assert registry.read_text(encoding="utf-8") == environment["REGISTRY_TOML"]
    assert registry.stat().st_mode & 0o777 == 0o600
    assert (tmp_path / "standards-rollout.log").read_text(encoding="utf-8") == "controller output\n"
    assert _recorded_commands(commands) == [
        [
            "uv",
            "run",
            "--project",
            "packages/standards",
            "--frozen",
            "python",
            "-m",
            "sarj_standards.libs.release.rollout",
            "--registry",
            str(registry),
            "--jobs",
            "4",
            "--github-output",
            str(tmp_path / "rollout-plan.outputs"),
            "plan",
            "--version",
            environment["VERSION"],
        ]
    ]


@pytest.mark.parametrize("missing", ["GH_TOKEN", "REGISTRY_TOML"])
def test_rollout_plan_records_missing_configuration_without_invoking_controller(tmp_path: Path, missing: str) -> None:
    recorder = _rollout_recorder(tmp_path, **{missing: ""})
    environment = recorder.environment
    commands = recorder.commands
    assert _run_rollout("rollout-plan.sh", environment).returncode == 0
    assert Path(environment["GITHUB_OUTPUT"]).read_text(encoding="utf-8") == "plan_status=1\nconsumers=[]\n"
    assert _recorded_commands(commands) == []


@pytest.mark.parametrize(("event", "operation"), [("schedule", "reconcile"), ("workflow_dispatch", "apply")])
@pytest.mark.parametrize("controller_status", [0, 19])
def test_rollout_apply_uses_exact_consumer_and_preserves_failure(
    tmp_path: Path, event: str, operation: str, controller_status: int
) -> None:
    consumer = "example/app"
    recorder = _rollout_recorder(tmp_path, EVENT_NAME=event, CONSUMER=consumer, UV_STATUS=str(controller_status))
    environment = recorder.environment
    commands = recorder.commands
    assert _run_rollout("rollout-apply.sh", environment).returncode == controller_status
    assert (tmp_path / "standards-rollout.status").read_text(encoding="utf-8") == f"{controller_status}\n"
    recorded = _recorded_commands(commands)
    assert recorded[:3] == [
        ["gh", "auth", "setup-git"],
        ["git", "config", "--global", "user.name", "sarj-standards-rollout[bot]"],
        ["git", "config", "--global", "user.email", "sarj-standards-rollout[bot]@users.noreply.github.com"],
    ]
    assert recorded[3] == [
        "uv",
        "run",
        "--project",
        "packages/standards",
        "--frozen",
        "python",
        "-m",
        "sarj_standards.libs.release.rollout",
        "--registry",
        str(tmp_path / "standards-rollout.toml"),
        operation,
        "--version",
        environment["VERSION"],
        "--consumer",
        consumer,
        "--preserve-baselines",
    ]


@pytest.mark.parametrize("script", ["rollout-plan.sh", "rollout-apply.sh"])
@pytest.mark.parametrize("event", ["schedule", "workflow_dispatch"])
@pytest.mark.parametrize("requested", ["repository/artifacts/makefile-growth", "--help; $(touch unexpected)"])
def test_manual_rule_activation_is_one_literal_argument_and_schedules_preserve_defaults(
    tmp_path: Path, script: str, event: str, requested: str
) -> None:
    recorder = _rollout_recorder(
        tmp_path,
        EVENT_NAME=event,
        REQUESTED_REPOSITORY_RULE=requested,
        CONSUMER="example/app",
        MATRIX_OUTPUT="consumers=[]\n",
    )

    assert _run_rollout(script, recorder.environment).returncode == 0
    command = _recorded_commands(recorder.commands)[-1]
    selected = [argument for argument in command if argument.startswith("--enable-repository-rule")]
    assert selected == ([f"--enable-repository-rule={requested}"] if event == "workflow_dispatch" else [])
    assert not (tmp_path / "unexpected").exists()


@pytest.mark.parametrize(
    ("plan_status", "leg_status", "rollout_result", "fleet_status", "expected"),
    [
        (0, 0, "success", 0, "success"),
        (0, 0, "success", 1, "pending"),
        (0, 0, "failure", 0, "failure"),
        (0, 17, "success", 0, "failure"),
        (2, 0, "skipped", 0, "failure"),
        (0, 0, "success", 2, "failure"),
    ],
)
def test_rollout_report_combines_real_artifacts_and_controller_status(
    tmp_path: Path, *, plan_status: int, leg_status: int, rollout_result: str, fleet_status: int, expected: str
) -> None:
    recorder = _rollout_recorder(
        tmp_path,
        PLAN_STATUS=str(plan_status),
        CONSUMERS='[{"identity":"example/app"}]',
        ROLLOUT_RESULT=rollout_result,
        UV_STATUS=str(fleet_status),
    )
    environment = recorder.environment
    commands = recorder.commands
    directory = tmp_path / "rollout-logs" / "standards-rollout-log-consumer-0"
    directory.mkdir(parents=True)
    (directory / "standards-rollout.log").write_text("consumer output\n")
    (directory / "standards-rollout.status").write_text(f"{leg_status}\n")
    assert _run_rollout("rollout-report.sh", environment).returncode == 0
    assert (
        Path(environment["GITHUB_OUTPUT"]).read_text(encoding="utf-8")
        == f"result={expected}\noperation_status={max(plan_status, leg_status, int(rollout_result != 'success'))}\nstatus_status={fleet_status}\n"
    )
    assert (tmp_path / "standards-rollout.log").read_text(encoding="utf-8") == "consumer output\ncontroller output\n"
    assert _recorded_commands(commands) == [
        [
            "uv",
            "run",
            "--project",
            "packages/standards",
            "--frozen",
            "python",
            "-m",
            "sarj_standards.libs.release.rollout",
            "--registry",
            str(tmp_path / "standards-rollout.toml"),
            "--jobs",
            "4",
            "status",
            "--version",
            environment["VERSION"],
        ]
    ]


@pytest.mark.parametrize(
    ("result", "issue_state", "expected_operations"),
    [
        ("success", "OPEN", ["edit", "comment", "close"]),
        ("failure", "CLOSED", ["edit", "reopen"]),
        ("pending", "", ["create"]),
        ("success", "", []),
    ],
)
def test_rollout_publish_status_executes_durable_issue_transitions(
    tmp_path: Path, result: str, issue_state: str, expected_operations: list[str]
) -> None:
    title = "[Standards rollout] Upgrade status of every repository"
    issues = (
        [
            {"number": 42, "title": title, "state": issue_state},
            {"number": 7, "title": "[Standards rollout] 8.39.0", "state": "OPEN"},
        ]
        if issue_state
        else []
    )
    recorder = _rollout_recorder(
        tmp_path, RESULT=result, OPERATION_STATUS="0", STATUS_STATUS="0", ISSUES=json.dumps(issues)
    )
    environment = recorder.environment
    commands = recorder.commands
    (tmp_path / "standards-rollout.log").write_text("recorded controller output\n")
    assert _run_rollout("rollout-publish-status.sh", environment).returncode == 0
    recorded = _recorded_commands(commands)
    assert recorded[0] == [
        "gh",
        "issue",
        "list",
        "--repo",
        environment["GITHUB_REPOSITORY"],
        "--state",
        "all",
        "--search",
        f'"{title}" in:title',
        "--json",
        "number,title,state",
    ]
    assert [command[2] for command in recorded[1:]] == expected_operations
    body = (tmp_path / "standards-rollout-issue.md").read_text(encoding="utf-8")
    assert "recorded controller output" in body
    assert Path(environment["GITHUB_STEP_SUMMARY"]).read_text(encoding="utf-8") == body
    for command in recorded[1:]:
        assert command[command.index("--repo") + 1] == environment["GITHUB_REPOSITORY"]
        if command[2] in {"edit", "create"}:
            assert command[command.index("--body-file") + 1] == str(tmp_path / "standards-rollout-issue.md")


def test_rollout_report_rejects_invalid_consumer_json_before_querying_controller(tmp_path: Path) -> None:
    recorder = _rollout_recorder(tmp_path, PLAN_STATUS="0", CONSUMERS="invalid JSON", ROLLOUT_RESULT="success")
    environment = recorder.environment
    commands = recorder.commands
    result = _run_rollout("rollout-report.sh", environment)
    assert result.returncode != 0
    assert not Path(environment["GITHUB_OUTPUT"]).read_text(encoding="utf-8")
    assert _recorded_commands(commands) == []


@pytest.mark.parametrize("mode", ["true", "false"])
def test_rollout_apply_forwards_explicit_preservation_mode(tmp_path: Path, mode: str) -> None:
    recorder = _rollout_recorder(
        tmp_path, EVENT_NAME="workflow_dispatch", CONSUMER="example/app", PRESERVE_BASELINES=mode
    )

    assert _run_rollout("rollout-apply.sh", recorder.environment).returncode == 0
    commands = _recorded_commands(recorder.commands)
    controller = commands[-1]
    assert ("--preserve-baselines" in controller) is (mode == "true")


def test_rollout_apply_rejects_invalid_preservation_mode_before_authentication(tmp_path: Path) -> None:
    recorder = _rollout_recorder(
        tmp_path, EVENT_NAME="workflow_dispatch", CONSUMER="example/app", PRESERVE_BASELINES="unknown"
    )

    assert _run_rollout("rollout-apply.sh", recorder.environment).returncode == 2
    assert not _recorded_commands(recorder.commands)


def test_rollout_workflow_defaults_to_preservation_and_keeps_explicit_manual_choice() -> None:
    workflow = _workflow()
    events = workflow["on"]
    assert _is_object(events)
    dispatch = events["workflow_dispatch"]
    assert _is_object(dispatch)
    inputs = dispatch["inputs"]
    assert _is_object(inputs)
    preservation = inputs["preserve_baselines"]
    assert _is_object(preservation)
    assert preservation["type"] == "boolean"
    assert preservation["default"] == "true"
    jobs = workflow["jobs"]
    assert _is_object(jobs)
    job = jobs["rollout"]
    assert _is_object(job)
    steps = job["steps"]
    assert _is_array(steps)
    selected = [
        step
        for step in steps
        if _is_object(step) and step.get("name") == "Apply or reconcile the deterministic rollout"
    ]
    assert len(selected) == 1
    step = selected[0]
    assert _is_object(step)
    environment = step["env"]
    assert _is_object(environment)
    assert environment["PRESERVE_BASELINES"] == "${{ github.event_name == 'schedule' || inputs.preserve_baselines }}"


@pytest.mark.parametrize(
    "jobs",
    [
        '{"total_count":1,"jobs":[{"name":"plan","status":"completed"}]}',
        '{"total_count":3,"jobs":[{"name":"report","status":"completed"}]}',
        '{"total_count":2,"jobs":[{"name":"report","status":"completed"},{"name":"rollout","status":"in_progress"}]}',
    ],
)
def test_publication_requires_the_complete_current_attempt_and_terminal_report(tmp_path: Path, jobs: str) -> None:
    recorder = _rollout_recorder(
        tmp_path,
        ACTIVE_RUNS='[{"databaseId":17,"status":"in_progress","attempt":2}]',
        ROLLOUT_JOBS=jobs,
        STANDARDS_TAG="standards-v8.40.0",
    )

    assert _run_rollout("dispatch-standards-rollout.sh", recorder.environment).returncode == 0
    commands = _recorded_commands(recorder.commands)
    assert any("/attempts/2/jobs?" in command[-1] for command in commands)
    assert not any(command[:3] == ["gh", "workflow", "run"] for command in commands)


def test_publication_keeps_a_new_attempt_while_an_older_header_is_stale(tmp_path: Path) -> None:
    recorder = _rollout_recorder(
        tmp_path,
        ACTIVE_RUNS='[{"databaseId":17,"status":"in_progress","attempt":1},{"databaseId":17,"status":"queued","attempt":2}]',
        ROLLOUT_JOBS='{"total_count":1,"jobs":[{"name":"report","status":"completed"}]}',
        STANDARDS_TAG="standards-v8.40.0",
    )

    assert _run_rollout("dispatch-standards-rollout.sh", recorder.environment).returncode == 0
    commands = _recorded_commands(recorder.commands)
    assert not any(command[:3] == ["gh", "workflow", "run"] for command in commands)


@pytest.mark.parametrize(
    "runs",
    [
        '[{"databaseId":null,"status":"pending","attempt":1}]',
        '[{"databaseId":17,"status":"queued","attempt":0}]',
    ],
)
def test_publication_refuses_incomplete_run_identity(tmp_path: Path, runs: str) -> None:
    recorder = _rollout_recorder(tmp_path, ACTIVE_RUNS=runs, STANDARDS_TAG="standards-v8.40.0")

    assert _run_rollout("dispatch-standards-rollout.sh", recorder.environment).returncode != 0
    commands = _recorded_commands(recorder.commands)
    assert not any(command[:3] == ["gh", "workflow", "run"] for command in commands)


_FAILURE_KEY = r"standards-rollout-failure-[0-9a-f]{64}"


class _PlannedConsumers(RootModel[list[dict[str, str]]]):
    pass


def _planned(outputs: dict[str, str]) -> list[dict[str, str]]:
    return _PlannedConsumers.model_validate_json(outputs["consumers"]).root


@dataclass(frozen=True)
class _SkipResult:
    outputs: dict[str, str]
    commands: list[list[str]]
    log: str


def _unchanged_failures(tmp_path: Path, **values: str) -> _SkipResult:
    defaults = {
        "CONSUMERS": '[{"name":"App","identity":"example/app@main","workflow_runner":"fixture-runner"}]',
        "CONSUMER_TOKEN": "consumer-token",
        "ACTIONS_TOKEN": "actions-token",
        "BASE_SHA": "b" * 40,
        "CONTROLLER_SHA": "c" * 40,
        "EVENT_NAME": "schedule",
        "TRIGGERING_ACTOR": "someone",
        "PRESERVE_BASELINES": "true",
        "REQUESTED_REPOSITORY_RULE": "",
    }
    recorder = _rollout_recorder(tmp_path, **(defaults | values))
    result = _run_rollout("rollout-unchanged-failures.sh", recorder.environment)
    assert result.returncode == 0, result.stderr
    outputs = dict(
        line.split("=", 1)
        for line in Path(recorder.environment["GITHUB_OUTPUT"]).read_text(encoding="utf-8").splitlines()
    )
    log = tmp_path / "standards-rollout.log"
    return _SkipResult(
        outputs, _recorded_commands(recorder.commands), log.read_text(encoding="utf-8") if log.exists() else ""
    )


@pytest.mark.parametrize(
    ("event", "actor", "reused"),
    [
        ("schedule", "someone", True),
        ("workflow_dispatch", "github-actions[bot]", True),
        ("workflow_dispatch", "someone", False),
    ],
)
def test_only_automated_runs_skip_a_consumer_whose_identical_inputs_failed(
    tmp_path: Path, event: str, actor: str, *, reused: bool
) -> None:
    result = _unchanged_failures(tmp_path, EVENT_NAME=event, TRIGGERING_ACTOR=actor, FAILED_RUN="77")

    lookups = [
        command for command in result.commands if command[:2] == ["gh", "api"] and "/actions/artifacts?" in command[2]
    ]
    assert bool(lookups) is reused
    if reused:
        assert result.outputs == {"consumers": "[]", "skipped": '["App"]'}
        assert "example/app@main: skipped" in result.log
        assert "https://github.com/example/standards/actions/runs/77" in result.log
        assert re.fullmatch(
            rf"repos/example/standards/actions/artifacts\?name={_FAILURE_KEY}&per_page=1", lookups[0][2]
        )
    else:
        assert result.outputs["skipped"] == "[]"
        [consumer] = _planned(result.outputs)
        assert re.fullmatch(_FAILURE_KEY, consumer.pop("failure_key"))
        assert consumer == {"name": "App", "identity": "example/app@main", "workflow_runner": "fixture-runner"}
        assert not result.log


def test_consumers_without_a_recorded_failure_keep_their_matrix_entry_and_failure_key(tmp_path: Path) -> None:
    result = _unchanged_failures(tmp_path)

    assert result.outputs["skipped"] == "[]"
    [consumer] = _planned(result.outputs)
    assert re.fullmatch(_FAILURE_KEY, consumer["failure_key"])
    assert ["gh", "api", "repos/example/app/git/ref/heads/main", "--jq", ".object.sha"] in result.commands


@pytest.mark.parametrize(
    "values",
    [
        {"GH_REF_STATUS": "1"},
        {"BASE_SHA": "not-a-commit"},
        {"ROLLOUT_SHA": "unexpected"},
        {"CONSUMERS": '[{"name":"App","identity":"malformed"}]'},
    ],
)
def test_unknown_rollout_inputs_retry_the_consumer_without_recording_a_failure(
    tmp_path: Path, values: dict[str, str]
) -> None:
    result = _unchanged_failures(tmp_path, FAILED_RUN="77", **values)

    assert result.outputs["skipped"] == "[]"
    [consumer] = _planned(result.outputs)
    assert "failure_key" not in consumer
    assert not any("/actions/artifacts?" in argument for command in result.commands for argument in command)


def test_invalid_consumer_json_passes_the_plan_through(tmp_path: Path) -> None:
    result = _unchanged_failures(tmp_path, CONSUMERS="invalid JSON")

    assert result.outputs == {"consumers": "invalid JSON", "skipped": "[]"}
    assert not any(command[0] == "gh" for command in result.commands)


@pytest.mark.parametrize(
    "changed",
    [
        {"VERSION": "8.39.1"},
        {"CONTROLLER_SHA": "d" * 40},
        {"BASE_SHA": "e" * 40},
        {"ROLLOUT_SHA": "f" * 40},
        {"REGISTRY_TOML": "other registry\n"},
        {"PRESERVE_BASELINES": "false"},
        {"REQUESTED_REPOSITORY_RULE": "repository/artifacts/makefile-growth"},
    ],
)
def test_any_changed_rollout_input_produces_a_new_failure_key(tmp_path: Path, changed: dict[str, str]) -> None:
    (tmp_path / "baseline").mkdir()
    (tmp_path / "changed").mkdir()
    baseline = _unchanged_failures(tmp_path / "baseline").outputs
    candidate = _unchanged_failures(tmp_path / "changed", **changed).outputs

    assert _planned(baseline)[0]["failure_key"] != _planned(candidate)[0]["failure_key"]


def test_rollout_report_keeps_skipped_consumers_failing(tmp_path: Path) -> None:
    recorder = _rollout_recorder(
        tmp_path, PLAN_STATUS="0", CONSUMERS="[]", ROLLOUT_RESULT="skipped", SKIPPED='["App"]', UV_STATUS="1"
    )

    assert _run_rollout("rollout-report.sh", recorder.environment).returncode == 0
    assert (
        Path(recorder.environment["GITHUB_OUTPUT"]).read_text(encoding="utf-8")
        == "result=failure\noperation_status=1\nstatus_status=1\n"
    )


def test_only_controller_outcome_failures_record_their_inputs() -> None:
    jobs = _workflow()["jobs"]
    assert _is_object(jobs)
    plan = jobs["plan"]
    assert _is_object(plan)
    outputs = plan["outputs"]
    assert _is_object(outputs)
    assert outputs["consumers"] == "${{ steps.unchanged.outputs.consumers || steps.plan.outputs.consumers }}"
    plan_steps = plan["steps"]
    assert _is_array(plan_steps)
    [unchanged] = [step for step in plan_steps if _is_object(step) and step.get("id") == "unchanged"]
    assert _is_object(unchanged)
    assert unchanged["continue-on-error"] == "true"
    rollout = jobs["rollout"]
    assert _is_object(rollout)
    steps = rollout["steps"]
    assert _is_array(steps)
    [record] = [step for step in steps if _is_object(step) and step.get("name") == "Record the failed rollout inputs"]
    assert _is_object(record)
    condition = record["if"]
    assert isinstance(condition, str)
    assert "steps.apply.outputs.status == '1'" in condition
    assert "steps.app-token.outcome == 'success'" in condition
    options = record["with"]
    assert _is_object(options)
    assert options["name"] == "${{ matrix.consumer.failure_key }}"
    assert options["retention-days"] == "1"


@pytest.mark.parametrize(
    ("event", "requested", "expected"),
    [
        ("workflow_dispatch", "example/app@main", ["--consumer=example/app@main"]),
        ("workflow_dispatch", "", []),
        ("schedule", "example/app@main", []),
        ("workflow_dispatch", "--help; $(touch unexpected)", ["--consumer=--help; $(touch unexpected)"]),
    ],
)
def test_manual_dispatch_can_plan_one_consumer_and_schedules_plan_the_fleet(
    tmp_path: Path, event: str, requested: str, expected: list[str]
) -> None:
    recorder = _rollout_recorder(
        tmp_path, EVENT_NAME=event, REQUESTED_CONSUMER=requested, MATRIX_OUTPUT="consumers=[]\n"
    )

    assert _run_rollout("rollout-plan.sh", recorder.environment).returncode == 0
    command = _recorded_commands(recorder.commands)[-1]
    assert [argument for argument in command if argument.startswith("--consumer")] == expected
    assert not (tmp_path / "unexpected").exists()
    dispatch = _workflow()["on"]
    assert _is_object(dispatch)
    inputs = dispatch["workflow_dispatch"]
    assert _is_object(inputs)
    fields = inputs["inputs"]
    assert _is_object(fields)
    consumer = fields["consumer"]
    assert _is_object(consumer)
    assert consumer["required"] == "false"
    assert not consumer["default"]
