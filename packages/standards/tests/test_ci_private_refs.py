from __future__ import annotations

import itertools
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys

from pydantic import BaseModel, Field, NonNegativeInt
import pytest

from sarj_standards.libs.yaml_boundary import parse_yaml


REPOSITORY = Path(__file__).resolve().parents[3]
POLICY = '[policy]\ntokens = ["fixture-only"]\n'


class _Step(BaseModel):
    name: str = ""
    run: str | None = None


class _Job(BaseModel):
    if_expr: str | None = Field(default=None, alias="if")
    steps: tuple[_Step, ...]


class _PullRequestTarget(BaseModel):
    types: tuple[str, ...]


class _Triggers(BaseModel):
    pull_request_target: _PullRequestTarget


class _Workflow(BaseModel):
    triggers: _Triggers = Field(alias="on")
    jobs: dict[str, _Job]


class _Scan(BaseModel):
    argv: list[str]
    mode: NonNegativeInt
    policy: str
    has_secret_env: bool = False
    message_mode: NonNegativeInt | None = None
    message_text: str | None = None


def _load_workflow() -> _Workflow:
    source = (REPOSITORY / ".github/workflows/private-refs.yml").read_text(encoding="utf-8")
    return _Workflow.model_validate(parse_yaml(re.sub(r"(?m)^on:", '"on":', source, count=1)))


def _scan_command() -> tuple[str, ...]:
    workflow = _load_workflow()
    step = next(step for step in workflow.jobs["scan"].steps if step.name == "Scan private references")
    assert step.run is not None
    return tuple(shlex.split(step.run))


def _write_fake_scanner(tmp_path: Path, *, scanner_status: int) -> Path:
    scripts = tmp_path / "trusted/.github/scripts"
    scripts.mkdir(parents=True)
    (scripts / "ci-private-refs.sh").write_bytes((REPOSITORY / ".github/scripts/ci-private-refs.sh").read_bytes())
    scanner = tmp_path / "trusted/packages/standards/.venv/bin/code-standards"
    scanner.parent.mkdir(parents=True)
    scanner.write_text(
        f"#!{sys.executable}\n"
        "import json, os, pathlib, stat, sys\n"
        "policy = pathlib.Path(sys.argv[sys.argv.index('--private-refs-file') + 1])\n"
        "payload = {\n"
        "    'argv': sys.argv[1:],\n"
        "    'mode': stat.S_IMODE(policy.stat().st_mode),\n"
        "    'policy': policy.read_text(encoding='utf-8'),\n"
        "    'has_secret_env': 'PRIVATE_REFS_TOML' in os.environ,\n"
        "}\n"
        "if '--text-file' in sys.argv:\n"
        "    message = pathlib.Path(sys.argv[sys.argv.index('--text-file') + 1])\n"
        "    payload['message_mode'] = stat.S_IMODE(message.stat().st_mode)\n"
        "    payload['message_text'] = message.read_text(encoding='utf-8')\n"
        "pathlib.Path('scan.json').write_text(json.dumps(payload), encoding='utf-8')\n"
        f"sys.exit({scanner_status})\n",
        encoding="utf-8",
    )
    scanner.chmod(0o755)
    candidate = tmp_path / "candidate/packages/standards/.venv/bin/code-standards"
    candidate.parent.mkdir(parents=True)
    candidate.write_text("#!/bin/sh\nexit 99\n", encoding="utf-8")
    candidate.chmod(0o755)
    temporary = tmp_path / "runner"
    temporary.mkdir()
    return temporary


def test_private_refs_workflow_rescans_open_pull_request_edits() -> None:
    workflow = _load_workflow()
    assert "edited" in workflow.triggers.pull_request_target.types
    assert workflow.jobs["scan"].if_expr == (
        "github.event_name != 'pull_request_target' || github.event.pull_request.state == 'open'"
    )


@pytest.mark.parametrize("scanner_status", [pytest.param(0, id="success"), pytest.param(17, id="scanner-failure")])
def test_private_scan_uses_trusted_scanner_and_removes_private_policy(tmp_path: Path, scanner_status: int) -> None:
    temporary = _write_fake_scanner(tmp_path, scanner_status=scanner_status)

    result = subprocess.run(
        _scan_command(),
        cwd=tmp_path,
        env={
            "PATH": "/usr/bin:/bin",
            "RUNNER_TEMP": str(temporary),
            "PRIVATE_REFS_TOML": POLICY,
            "BASE_SHA": "a" * 40,
            "HEAD_SHA": "b" * 40,
        },
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )

    assert result.returncode == scanner_status
    scan = _Scan.model_validate_json((tmp_path / "scan.json").read_text(encoding="utf-8"))
    assert scan == _Scan(
        argv=[
            "--root",
            "candidate",
            "maintain",
            "check",
            "--policy-root",
            "trusted",
            "--private-refs-file",
            str(temporary / "private-refs.toml"),
            "--only",
            "private-refs",
            "--commits",
            f"{'a' * 40}..{'b' * 40}",
        ],
        mode=0o600,
        policy=POLICY,
        has_secret_env=False,
    )
    assert list(temporary.iterdir()) == []
    assert POLICY not in result.stdout + result.stderr


@pytest.mark.parametrize(
    ("event_name", "title", "body", "expected"),
    [
        pytest.param(event_name, title, body, expected, id=f"{event_name}-{case_id}")
        for event_name, (case_id, title, body, expected) in itertools.product(
            ("pull_request_target", "pull_request"),
            (
                (
                    "metacharacters",
                    "fix(ci): handle $(touch pwn) `id` $PRIVATE_REFS_TOML",
                    "Body line 1\nBody line 2",
                    "fix(ci): handle $(touch pwn) `id` $PRIVATE_REFS_TOML\n\nBody line 1\nBody line 2\n",
                ),
                ("null-body", "fix(ci): empty body", None, "fix(ci): empty body\n\n\n"),
            ),
        )
    ],
)
def test_private_scan_extracts_pull_request_text_and_cleans_up(
    tmp_path: Path, event_name: str, title: str, body: str | None, expected: str
) -> None:
    temporary = _write_fake_scanner(tmp_path, scanner_status=1)
    event_file = tmp_path / "event.json"
    event_file.write_text(json.dumps({"pull_request": {"title": title, "body": body}}), encoding="utf-8")

    result = subprocess.run(
        _scan_command(),
        cwd=tmp_path,
        env={
            "PATH": "/usr/bin:/bin",
            "RUNNER_TEMP": str(temporary),
            "PRIVATE_REFS_TOML": POLICY,
            "BASE_SHA": "a" * 40,
            "HEAD_SHA": "b" * 40,
            "GITHUB_EVENT_NAME": event_name,
            "GITHUB_EVENT_PATH": str(event_file),
        },
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )

    assert result.returncode == 1
    scan = _Scan.model_validate_json((tmp_path / "scan.json").read_text(encoding="utf-8"))
    assert scan == _Scan(
        argv=[
            "--root",
            "candidate",
            "maintain",
            "check",
            "--policy-root",
            "trusted",
            "--private-refs-file",
            str(temporary / "private-refs.toml"),
            "--only",
            "private-refs",
            "--commits",
            f"{'a' * 40}..{'b' * 40}",
            "--text-file",
            str(temporary / "pull-request-message.txt"),
        ],
        mode=0o600,
        policy=POLICY,
        has_secret_env=False,
        message_mode=0o600,
        message_text=expected,
    )
    assert not (tmp_path / "pwn").exists()
    assert list(temporary.iterdir()) == []
    assert POLICY not in result.stdout + result.stderr


def test_private_scan_fails_closed_when_pull_request_event_path_is_missing(tmp_path: Path) -> None:
    temporary = _write_fake_scanner(tmp_path, scanner_status=0)

    result = subprocess.run(
        _scan_command(),
        cwd=tmp_path,
        env={
            "PATH": "/usr/bin:/bin",
            "RUNNER_TEMP": str(temporary),
            "PRIVATE_REFS_TOML": POLICY,
            "BASE_SHA": "a" * 40,
            "HEAD_SHA": "b" * 40,
            "GITHUB_EVENT_NAME": "pull_request_target",
        },
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )

    assert result.returncode != 0
    assert not (tmp_path / "scan.json").exists()
    assert list(temporary.iterdir()) == []
    assert POLICY not in result.stdout + result.stderr


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param("", id="empty-file"),
        pytest.param("   \n  ", id="whitespace-only"),
        pytest.param("null", id="null-json"),
        pytest.param("[]", id="array-json"),
        pytest.param(
            '{"pull_request":{"title":"ok","body":"ok"}}\n{"pull_request":{"title":"ok","body":"secret"}}',
            id="multi-document-json",
        ),
        pytest.param("{not-json", id="malformed-json"),
        pytest.param(json.dumps({"pull_request": {"body": "no title"}}), id="missing-title"),
        pytest.param(json.dumps({"pull_request": {"title": "ok", "body": 123}}), id="non-string-body"),
    ],
)
def test_private_scan_fails_closed_on_invalid_pull_request_event(tmp_path: Path, payload: str) -> None:
    temporary = _write_fake_scanner(tmp_path, scanner_status=0)
    event_file = tmp_path / "event.json"
    event_file.write_text(payload, encoding="utf-8")

    result = subprocess.run(
        _scan_command(),
        cwd=tmp_path,
        env={
            "PATH": "/usr/bin:/bin",
            "RUNNER_TEMP": str(temporary),
            "PRIVATE_REFS_TOML": POLICY,
            "BASE_SHA": "a" * 40,
            "HEAD_SHA": "b" * 40,
            "GITHUB_EVENT_NAME": "pull_request_target",
            "GITHUB_EVENT_PATH": str(event_file),
        },
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )

    assert result.returncode != 0
    assert not (tmp_path / "scan.json").exists()
    assert list(temporary.iterdir()) == []
    assert POLICY not in result.stdout + result.stderr


def test_private_scan_skips_pull_request_text_on_push(tmp_path: Path) -> None:
    temporary = _write_fake_scanner(tmp_path, scanner_status=0)

    result = subprocess.run(
        _scan_command(),
        cwd=tmp_path,
        env={
            "PATH": "/usr/bin:/bin",
            "RUNNER_TEMP": str(temporary),
            "PRIVATE_REFS_TOML": POLICY,
            "BASE_SHA": "a" * 40,
            "HEAD_SHA": "b" * 40,
            "GITHUB_EVENT_NAME": "push",
        },
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )

    assert result.returncode == 0
    scan = _Scan.model_validate_json((tmp_path / "scan.json").read_text(encoding="utf-8"))
    assert "--text-file" not in scan.argv
    assert list(temporary.iterdir()) == []


def test_private_scan_requires_policy_before_creating_secret_file(tmp_path: Path) -> None:
    result = subprocess.run(
        ("bash", str(REPOSITORY / ".github/scripts/ci-private-refs.sh")),
        cwd=tmp_path,
        env={"PATH": "/usr/bin:/bin", "RUNNER_TEMP": str(tmp_path), "PRIVATE_REFS_TOML": ""},
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )

    assert result.returncode == 1
    assert list(tmp_path.iterdir()) == []
