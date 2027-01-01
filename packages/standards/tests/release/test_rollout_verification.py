from __future__ import annotations

from dataclasses import replace
import json
import subprocess
import sys
from threading import Barrier
from typing import TYPE_CHECKING

import pytest

from sarj_standards.libs.adoption import transaction
from sarj_standards.libs.release import rollout


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from pydantic import JsonValue


@pytest.mark.parametrize("failed", ["", "prepare", "lint", "tests"])
@pytest.mark.parametrize("jobs", [1, 2])
def test_preparation_finishes_before_checks_and_each_failure_blocks(tmp_path: Path, failed: str, jobs: int) -> None:
    both_started = Barrier(2) if jobs == 2 else None
    calls: list[str] = []
    completed: list[str] = []

    class Runner:
        def run(
            self,
            command: Sequence[str],
            *,
            cwd: Path | None = None,
            check: bool = True,
            env: Mapping[str, str] | None = None,
        ) -> subprocess.CompletedProcess[str]:
            assert cwd == tmp_path
            assert not check
            assert env == {"SARJ_STANDARDS_BASE": "a" * 40}
            assert command[0] == "prefix"
            label = command[1]
            calls.append(label)
            if label != "prepare":
                assert "prepare" in completed
                if both_started is not None:
                    both_started.wait(timeout=5)
            completed.append(label)
            return subprocess.CompletedProcess(command, int(label == failed), f"{label} output", "")

    consumer = replace(
        rollout.Consumer("Example", "example/consumer", "main", ("prepare",)),
        verify_checks=(("lint",), ("tests",)),
        verify_jobs=jobs,
    )
    result = rollout.run_consumer_verification(
        consumer,
        tmp_path,
        Runner(),
        ("prefix",),
        environment={"SARJ_STANDARDS_BASE": "a" * 40},
    )
    assert bool(result.returncode) == bool(failed)
    assert calls[0] == "prepare"
    assert sorted(completed) == (["prepare"] if failed == "prepare" else ["lint", "prepare", "tests"])
    if failed in {"lint", "tests"}:
        assert f"{failed} output" in result.stdout


def test_existing_registry_command_runs_once_without_extra_checks(tmp_path: Path) -> None:
    class Runner:
        def run(
            self,
            command: Sequence[str],
            *,
            cwd: Path | None = None,
            check: bool = True,
            env: Mapping[str, str] | None = None,
        ) -> subprocess.CompletedProcess[str]:
            assert command == ("make", "check")
            assert cwd == tmp_path
            assert not check
            assert env == {}
            return subprocess.CompletedProcess(command, 0, "original output", "")

    result = rollout.run_consumer_verification(
        rollout.Consumer("Example", "example/consumer", "main", ("make", "check")),
        tmp_path,
        Runner(),
        (),
        environment={},
    )
    assert result.stdout == "original output"


def test_parallel_timeout_retains_context_and_collects_other_failures(tmp_path: Path) -> None:
    consumer = replace(
        rollout.Consumer("Example", "example/consumer", "main", (sys.executable, "-c", "print('ready')")),
        verify_checks=(
            (sys.executable, "-c", "import time; print('frontend test reached',flush=True); time.sleep(10)"),
            (sys.executable, "-c", "print('backend passed')"),
            (sys.executable, "-c", "import sys; sys.stderr.write('iac failure'); sys.exit(3)"),
        ),
    )
    result = rollout.run_consumer_verification(
        consumer, tmp_path, rollout.SubprocessRunner(command_timeout=0.5), (), environment={}
    )
    assert result.returncode == 1
    assert "verification command 1 failed (exit 124)" in result.stdout
    assert "frontend test reached" in result.stdout
    assert "0.5s command timeout" in result.stdout
    assert "verification command 3 failed (exit 3)" in result.stdout
    assert "iac failure" in result.stdout


@pytest.mark.parametrize("value", [True, 0, 3, 8, "2"])
def test_invalid_verification_worker_budget_is_rejected(tmp_path: Path, value: JsonValue) -> None:
    with pytest.raises(rollout.RolloutError, match="verify_jobs"):
        _consumer(
            tmp_path,
            {
                "name": "Example",
                "repository": "example/consumer",
                "branch": "main",
                "verify": ["true"],
                "verify_jobs": value,
            },
        )


@pytest.mark.parametrize(
    "value",
    ["true", ["true"], [[]], [[1]], [[""]], [["true"]] * 17],
    ids=("scalar", "flat", "empty", "number", "blank", "too-many"),
)
def test_invalid_independent_commands_are_rejected(tmp_path: Path, value: JsonValue) -> None:
    with pytest.raises(rollout.RolloutError, match="verify_checks"):
        _consumer(
            tmp_path,
            {
                "name": "Example",
                "repository": "example/consumer",
                "branch": "main",
                "verify": ["true"],
                "verify_checks": value,
            },
        )


def test_registry_preserves_argv_and_serial_debugging(tmp_path: Path) -> None:
    consumer = _consumer(
        tmp_path,
        {
            "name": "Example",
            "repository": "example/consumer",
            "branch": "main",
            "verify": ["prepare"],
            "verify_checks": [["lint", "path with spaces"], ["test"]],
            "verify_jobs": 1,
            "verify_metadata": ["metadata", "path with spaces"],
        },
    )
    assert consumer.verify_checks == (("lint", "path with spaces"), ("test",))
    assert consumer.verify_jobs == 1
    assert consumer.verify_metadata == ("metadata", "path with spaces")


@pytest.mark.parametrize(
    "value",
    [True, 3, "check", [""], [1], [["check"]]],
    ids=("boolean", "integer", "string", "empty-argument", "nonstring-argument", "nested-command"),
)
def test_invalid_metadata_command_is_rejected(tmp_path: Path, value: JsonValue) -> None:
    with pytest.raises(rollout.RolloutError, match="verify_metadata"):
        _consumer(
            tmp_path,
            {
                "name": "Example",
                "repository": "example/consumer",
                "branch": "main",
                "verify": ["full"],
                "verify_metadata": value,
            },
        )


def _consumer(root: Path, entry: dict[str, JsonValue]) -> rollout.Consumer:
    path = root / "registry.toml"
    path.write_text(
        "schema = 1\n[[consumer]]\n" + "\n".join(f"{key} = {json.dumps(value)}" for key, value in entry.items()) + "\n"
    )
    return rollout.load_registry(path)[0]


def test_consumer_timings_are_bounded_and_preserve_machine_stdout(capsys: pytest.CaptureFixture[str]) -> None:
    consumer = rollout.Consumer("Example", "example/consumer", "main", ("true",))
    timings = "\n".join(f"[verify] pnpm lint:{index}: 2.34s (exit 0)" for index in range(100))
    rollout.report_consumer_timings(
        consumer,
        "unstructured secret\n[verify] pnpm evil;command: 1s (exit 0)\n"
        f"[verify] pnpm bad\x1b[31m: 1s (exit 0)\n{timings}",
    )
    output = capsys.readouterr()
    assert not output.out
    assert len(output.err.splitlines()) == 32
    assert "pnpm lint:0: 2.34s" in output.err
    assert "pnpm lint:31: 2.34s" in output.err
    assert "secret" not in output.err
    assert "evil" not in output.err
    assert "\x1b" not in output.err


@pytest.mark.parametrize(
    ("stdout", "stderr"),
    [
        ("stdout diagnostic Ω", "stderr diagnostic 文"),
        ("stdout diagnostic Ω", "stderr diagnostic 文\n" * 1000),
        ("stdout diagnostic Ω\n" * 1000, "stderr diagnostic 文"),
        ("stdout diagnostic Ω\n" * 1000, "stderr diagnostic 文\n" * 1000),
    ],
)
def test_verification_detail_preserves_both_output_streams(stdout: str, stderr: str) -> None:
    result = subprocess.CompletedProcess(("verify",), 1, stdout, stderr)
    detail = rollout.verification_detail(result)
    assert "stdout diagnostic Ω" in detail
    assert "stderr diagnostic 文" in detail
    assert len(detail) <= 4000


_BLOCKING = "app/models.py:42:5: error SARJ611 Use Decimal: warning signs are not enough. [sarj-python-lint]"


@pytest.mark.parametrize(
    "advisory",
    [
        "app/views.py:7:1: warning SARJ573 `LIMIT` does not say its unit. [sarj-python-lint]",
        "docs/check.ts: info repository/artifacts/example tracked file is prohibited [repo-standards]",
        "::warning file=app/views.py,line=7,col=1,title=sarj-python-lint/SARJ573::`LIMIT` does not say its unit.",
        "::notice title=repo-standards/example::docs/check.ts: tracked file is prohibited",
    ],
)
def test_long_failure_keeps_the_error_that_warnings_follow(advisory: str) -> None:
    output = f"{_BLOCKING}\n" + f"{advisory}\n" * 400 + "code-standards: 1 error(s), 400 warning(s)"

    detail = rollout.verification_detail(subprocess.CompletedProcess(("verify",), 1, output, "make: *** Error 1"))

    assert detail == f"{_BLOCKING}\ncode-standards: 1 error(s), 400 warning(s)\nmake: *** Error 1"


@pytest.mark.parametrize(
    "error",
    [
        "ValueError: warning threshold missing for [checkout]",
        "E   AssertionError: info logs missing for [checkout]",
        "error: warning SARJ573 is promoted to an error [lint]",
    ],
)
def test_long_failure_keeps_an_error_that_mentions_a_warning(error: str) -> None:
    output = "collected one item\n" * 400 + error

    detail = rollout.verification_detail(subprocess.CompletedProcess(("verify",), 1, output, ""))

    assert detail.endswith(error)


def test_short_failure_keeps_its_warnings() -> None:
    warning = "app/views.py:7:1: warning SARJ573 `LIMIT` does not say its unit. [sarj-python-lint]"

    detail = rollout.verification_detail(subprocess.CompletedProcess(("verify",), 1, f"{_BLOCKING}\n{warning}", ""))

    assert detail == f"{_BLOCKING}\n{warning}"


def test_long_failure_made_only_of_warnings_is_still_shown() -> None:
    warning = "app/views.py:7:1: warning SARJ573 `LIMIT` does not say its unit. [sarj-python-lint]"

    detail = rollout.verification_detail(subprocess.CompletedProcess(("verify",), 1, f"{warning}\n" * 400, ""))

    assert warning in detail
    assert len(detail) <= 4000


@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_failed_update_keeps_the_installer_error_that_long_drift_follows(stream: str) -> None:
    installer_error = "oxc-parser@0.164.0 was published within the minimumReleaseAge cutoff"
    plan = "update: package.json\n" * 400
    drift = f"{transaction.UPDATE_RESTORED}\n" + "error: doctor.version.pin\n" * 400
    error = subprocess.CalledProcessError(
        1,
        ("code-standards", "update"),
        output=plan + (installer_error if stream == "stdout" else ""),
        stderr=(f"{installer_error}\n" if stream == "stderr" else "") + drift,
    )

    detail = rollout.process_failure_detail(error)

    assert installer_error in detail
    assert detail.endswith(transaction.UPDATE_RESTORED)
    assert "doctor.version.pin" not in detail
    assert len(detail) <= 4000


@pytest.mark.parametrize("jobs", [1, 2])
def test_consumer_verification_retains_short_stdout_error_with_noisy_stderr(tmp_path: Path, jobs: int) -> None:
    diagnostic = "app/example.ts:42:7: error TS9999: required value missing"

    class Runner:
        def run(
            self,
            command: Sequence[str],
            *,
            cwd: Path | None = None,
            check: bool = True,
            env: Mapping[str, str] | None = None,
        ) -> subprocess.CompletedProcess[str]:
            assert cwd == tmp_path
            assert not check
            assert env == {}
            if command == ("prepare",):
                return subprocess.CompletedProcess(command, 0, "", "")
            return subprocess.CompletedProcess(command, 1, diagnostic, "SQL parser warning\n" * 1000)

    consumer = replace(
        rollout.Consumer("Example", "example/consumer", "main", ("prepare",)),
        verify_checks=(("lint",),),
        verify_jobs=jobs,
    )
    result = rollout.run_consumer_verification(consumer, tmp_path, Runner(), (), environment={})
    detail = rollout.verification_detail(result)
    assert result.returncode == 1
    assert diagnostic in detail
    assert "SQL parser warning" in detail
    assert len(detail) <= 4000
