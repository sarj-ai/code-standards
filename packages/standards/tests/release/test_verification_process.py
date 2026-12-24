from __future__ import annotations

from dataclasses import replace
import os
from pathlib import Path
from selectors import DefaultSelector
import signal
import subprocess
import sys
import time
from typing import TYPE_CHECKING, override

import pytest

from sarj_standards.libs.release import rollout, verification_process
from sarj_standards.libs.release.verification_process import BaseWatch
from sarj_standards.libs.result import Failure, Result, Success


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from selectors import SelectorKey


pytestmark = pytest.mark.skipif(os.name != "posix", reason="verification process groups require POSIX")


@pytest.fixture
def rewritten_base_history(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    executable = tmp_path_factory.mktemp("bin") / "gh"
    executable.write_text('#!/bin/sh\necho \'{"status": "diverged", "files": []}\'\n')
    executable.chmod(0o755)
    monkeypatch.setenv("PATH", str(executable.parent), prepend=os.pathsep)


@pytest.mark.parametrize("available", [True, False])
def test_stable_or_unavailable_base_runs_preparation_and_every_check(tmp_path: Path, available: bool) -> None:
    def command(name: str, code: int = 0) -> tuple[str, ...]:
        return (
            sys.executable,
            "-c",
            (
                f"import os,time; from pathlib import Path; assert 'GH_TOKEN' not in os.environ; "
                f"Path({str(tmp_path / name)!r}).touch(); time.sleep(.08); print({name!r}); raise SystemExit({code})"
            ),
        )

    consumer = replace(
        rollout.Consumer("Example", "example/consumer", "main", command("prepare")),
        verify_checks=(command("backend"), command("iac failed", 3)),
        verify_jobs=2,
    )
    reads: list[str] = []

    def read_base() -> str | None:
        reads.append("read")
        return "a" * 40 if available else None

    with BaseWatch("a" * 40, read_base, 2, poll_interval=0.01) as runner:
        result = rollout.run_consumer_verification(consumer, tmp_path, runner, (), environment={})
    assert reads
    assert runner.moved_to is None
    assert result.returncode == 1
    assert "iac failed" in result.stdout
    assert all((tmp_path / name).is_file() for name in ("prepare", "backend", "iac failed"))


def test_base_move_stops_owned_child_and_preserves_unrelated_process(tmp_path: Path) -> None:
    pid_file = tmp_path / "child.pid"
    ready = tmp_path / "ready"
    script = (
        "import signal,subprocess,sys,time; from pathlib import Path; "
        "child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)']); "
        "signal.signal(signal.SIGTERM,lambda *_:sys.exit(child.wait())); "
        f"Path({str(pid_file)!r}).write_text(str(child.pid)); "
        f"Path({str(ready)!r}).touch(); print('candidate started',flush=True); time.sleep(30)"
    )
    unrelated = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        with BaseWatch("a" * 40, lambda: "b" * 40 if ready.exists() else "a" * 40, 5, poll_interval=0.02) as runner:
            result = runner.run((sys.executable, "-c", script), check=False, env={})
        assert result.returncode == 125
        assert runner.moved_to == "b" * 40
        assert "candidate started" in result.stdout
        assert "verification cancelled" in result.stderr
        with pytest.raises(ProcessLookupError):
            os.kill(int(pid_file.read_text()), 0)
        assert unrelated.poll() is None
    finally:
        unrelated.terminate()
        unrelated.wait(timeout=5)


@pytest.mark.usefixtures("rewritten_base_history")
def test_stale_candidate_exits_before_amending_or_publishing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ready = tmp_path / "ready"
    finished = tmp_path / "finished"
    repo = tmp_path / "repo"
    repo.mkdir()
    script = (
        f"from pathlib import Path; import time; Path({str(ready)!r}).touch(); "
        f"print('verification reached',flush=True); time.sleep(10); Path({str(finished)!r}).touch()"
    )
    consumer = rollout.Consumer("Example", "example/consumer", "main", (sys.executable, "-c", script))

    def read_base(_consumer: rollout.Consumer, _runner: rollout.CommandRunner) -> Result[str, str]:
        return Success("b" * 40 if ready.exists() else "a" * 40)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- supplies deterministic remote ref evidence while real verification subprocesses run.
        rollout, "live_consumer_base_sha", read_base
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- shortens the polling cadence without replacing process termination or verification.
        rollout, "BASE_WATCH_POLL_SECONDS", 0.02
    )
    with pytest.raises(rollout.ConsumerBaseMovedError, match="cancelled stale verification") as caught:
        rollout._verify_rollout_patch(  # pyright: ignore[reportPrivateUsage] # ruff: ignore[private-member-access] -- exercises the complete transaction phase to prove cancellation precedes amendment.
            consumer,
            repo,
            rollout.SubprocessRunner(command_timeout=5),
            "8.38.13",
            (),
            environment={},
            base_sha="a" * 40,
            baseline_path=None,
            expected_baseline=None,
            consumer_baselines={},
            allowed_workflow_paths=frozenset(),
            allowed_baseline_paths=frozenset(),
            allowed_paths=frozenset(),
        )
    # The empty directory makes accidental amendment or push fail.
    assert "verification reached" in str(caught.value)
    assert not finished.exists()
    assert list(repo.iterdir()) == []


@pytest.mark.usefixtures("rewritten_base_history")
def test_full_transaction_cancels_dependency_update_before_staging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ready = tmp_path / "update-started"
    finished = tmp_path / "update-finished"
    executable = tmp_path / "uvx"
    executable.write_text(
        f"#!{sys.executable}\nimport sys,time\nfrom pathlib import Path\n"
        "if sys.argv[-1] == '--version':\n    print('code-standards 8.38.15')\n"
        "else:\n"
        f"    Path({str(ready)!r}).touch()\n"
        "    print('dependency update started',flush=True)\n    time.sleep(10)\n"
        f"    Path({str(finished)!r}).touch()\n"
    )
    executable.chmod(0o755)
    calls: list[tuple[str, ...]] = []
    consumer = rollout.Consumer("Example", "example/consumer", "main", ("true",))

    class LocalRunner(rollout.SubprocessRunner):
        @override
        def run(
            self,
            command: Sequence[str],
            *,
            cwd: Path | None = None,
            check: bool = True,
            env: Mapping[str, str] | None = None,
        ) -> subprocess.CompletedProcess[str]:
            calls.append(tuple(command))
            if tuple(command[:3]) == ("gh", "repo", "clone"):
                Path(command[4]).mkdir()
                return subprocess.CompletedProcess(command, 0, "", "")
            if tuple(command) == ("git", "rev-parse", "HEAD"):
                return subprocess.CompletedProcess(command, 0, "a" * 40, "")
            return super().run(command, cwd=cwd, check=check, env=env)

    def missing_status(_consumer: rollout.Consumer, _version: str, _runner: rollout.CommandRunner) -> rollout.Outcome:
        return rollout.Outcome(consumer, rollout.RolloutMissing("managed rollout pull request absent"))

    def fresh_branch(
        _repo: Path, _version: str, _base_sha: str, _runner: rollout.CommandRunner
    ) -> rollout.BranchPreparation:
        return rollout.NewBranch("standards-rollout/current")

    def provisioned_tools(
        _repo: Path, _shim_directory: Path, _runner: rollout.CommandRunner, _environment: Mapping[str, str]
    ) -> rollout.ProvisionedTools:
        return rollout.ProvisionedTools({"PATH": str(tmp_path)}, ())

    def read_base(_consumer: rollout.Consumer, _runner: rollout.CommandRunner) -> Result[str, str]:
        return Success("b" * 40 if ready.exists() else "a" * 40)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- deterministic remote status; the actual update and cancellation run as subprocesses.
        rollout, "status_one", missing_status
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- branch preparation is outside the consumer process boundary under test.
        rollout, "prepare_branch", fresh_branch
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- avoids remote tool installations while the actual uvx argv invokes a local test executable.
        rollout, "provision_consumer_tools", provisioned_tools
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- supplies confirmed remote movement after dependency installation starts.
        rollout, "live_consumer_base_sha", read_base
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- accelerates only the polling interval.
        rollout, "BASE_WATCH_POLL_SECONDS", 0.01
    )
    with pytest.raises(rollout.ConsumerBaseMovedError, match="cancelled stale preparation") as caught:
        rollout.apply_one(consumer, "8.38.15", LocalRunner(5))
    assert "dependency update started" in str(caught.value)
    assert not finished.exists()
    assert not any(command[:2] in {("git", "add"), ("git", "push"), ("gh", "pr")} for command in calls)


def test_timeout_escalates_owned_group_and_retains_partial_output() -> None:
    script = (
        "import os,signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); "
        "os.write(1,b'x'*10000+b'last output'); os.write(2,b'last error\\xe2\\x82'); time.sleep(30)"
    )
    started = time.monotonic()
    with BaseWatch("a" * 40, lambda: None, 0.5, poll_interval=0.02) as runner:
        result = runner.run((sys.executable, "-c", script), check=False)
    assert 2 <= time.monotonic() - started < 5
    assert result.returncode == 124
    assert len(result.stdout) <= 4000
    assert "last output" in result.stdout
    assert "last error\ufffd" in result.stderr
    assert "0.5s command timeout" in result.stderr


@pytest.mark.parametrize("available", [True, False])
def test_preparation_completes_on_stable_or_unavailable_base(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, available: bool
) -> None:
    def read_base(_consumer: rollout.Consumer, _runner: rollout.CommandRunner) -> Result[str, str]:
        return (
            Success("a" * 40) if available else Failure("managed rollout current consumer base ref could not be read")
        )

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- supplies remote evidence while actual preparation subprocesses run.
        rollout, "live_consumer_base_sha", read_base
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- accelerates only the watcher cadence.
        rollout, "BASE_WATCH_POLL_SECONDS", 0.01
    )
    consumer = rollout.Consumer("Example", "example/consumer", "main", ("true",))
    with rollout.consumer_work_runner(
        consumer, rollout.SubprocessRunner(2), "a" * 40, phase="preparation", upgrade_paths=frozenset()
    ) as runner:
        result = runner.run((sys.executable, "-c", "import time; time.sleep(.05); print('prepared')"), cwd=tmp_path)
    assert result.returncode == 0
    assert result.stdout == "prepared\n"


@pytest.mark.usefixtures("rewritten_base_history")
def test_base_move_cancels_checked_preparation_and_classifies_pending(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ready = tmp_path / "ready"
    finished = tmp_path / "finished"

    def read_base(_consumer: rollout.Consumer, _runner: rollout.CommandRunner) -> Result[str, str]:
        return Success("b" * 40 if ready.exists() else "a" * 40)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- deterministic remote movement after the preparation process starts.
        rollout, "live_consumer_base_sha", read_base
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- accelerates only the watcher cadence.
        rollout, "BASE_WATCH_POLL_SECONDS", 0.01
    )
    consumer = rollout.Consumer("Example", "example/consumer", "main", ("true",))

    def prepare(selected: rollout.Consumer) -> rollout.Outcome:
        with rollout.consumer_work_runner(
            selected, rollout.SubprocessRunner(5), "a" * 40, phase="preparation", upgrade_paths=frozenset()
        ) as runner:
            runner.run(
                (
                    sys.executable,
                    "-c",
                    (
                        f"from pathlib import Path; import time; Path({str(ready)!r}).touch(); "
                        f"print('partial preparation',flush=True); time.sleep(10); Path({str(finished)!r}).touch()"
                    ),
                ),
                cwd=tmp_path,
            )
        pytest.fail("stale preparation continued to publication")

    result = rollout.consumer_outcome(consumer, prepare)
    assert result.state is rollout.OutcomeState.MISSING
    assert "cancelled stale preparation" in result.detail
    assert "partial preparation" in result.detail
    assert not finished.exists()


def test_initial_base_check_does_not_wait_for_poll_interval() -> None:
    with BaseWatch("a" * 40, lambda: "b" * 40, 2, poll_interval=60) as runner:
        result = runner.run((sys.executable, "-c", "import time; time.sleep(10)"), check=False)
    assert runner.moved_to == "b" * 40
    assert result.returncode == 125


def test_base_watcher_refuses_concurrent_and_completed_reentry() -> None:
    watcher = BaseWatch("a" * 40, lambda: None, 2)
    with watcher, pytest.raises(ValueError, match="entered once"), watcher:
        pytest.fail("a running watcher was entered twice")
    with pytest.raises(ValueError, match="entered once"), watcher:
        pytest.fail("a closed watcher was restarted")


def test_command_execution_remains_valid_without_a_background_watcher() -> None:
    watcher = BaseWatch("a" * 40, lambda: None, 2)
    result = watcher.run((sys.executable, "-c", "print('complete')"))
    assert result.returncode == 0
    assert result.stdout == "complete\n"
    assert watcher.moved_to is None


def test_reaped_leader_cannot_authorize_signalling_its_old_process_group(monkeypatch: pytest.MonkeyPatch) -> None:
    process = subprocess.Popen((sys.executable, "-c", "pass"), start_new_session=True)
    assert process.wait(timeout=5) == 0
    signals: list[tuple[int, int]] = []

    def record_signal(group: int, number: int) -> None:
        signals.append((group, number))

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- the real reaped Popen must prevent every later numeric group signal.
        os, "killpg", record_signal
    )
    verification_process._signal_group(process, signal.SIGKILL)  # ruff: ignore[private-member-access] # pyright: ignore[reportPrivateUsage] -- exercise the ownership guard after actual wait/reap.
    assert signals == []


def test_closed_base_watcher_refuses_new_commands_before_launch(tmp_path: Path) -> None:
    watcher = BaseWatch("a" * 40, lambda: None, 2)
    with watcher:
        pass
    launched = tmp_path / "launched"
    with pytest.raises(ValueError, match="closed"):
        watcher.run((sys.executable, "-c", f"from pathlib import Path; Path({str(launched)!r}).touch()"))
    assert not launched.exists()


@pytest.mark.parametrize("extra_bytes", [0, 16])
def test_capture_preserves_both_streams_at_or_below_combined_byte_limit(
    monkeypatch: pytest.MonkeyPatch, extra_bytes: int
) -> None:
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- splits real pipe reads to exercise UTF-8 and universal-newline decoder boundaries.
        verification_process, "_READ_CHUNK_BYTES", 1
    )
    stdout = "α\r\nZ\r".encode()
    stderr = "😀\r\nerror\r".encode() + b"\xe2\x82"
    script = f"import os; os.write(1,{stdout!r}); os.write(2,{stderr!r})"
    with BaseWatch("a" * 40, lambda: None, 5, max_capture_bytes=len(stdout) + len(stderr) + extra_bytes) as runner:
        result = runner.run((sys.executable, "-c", script), env={})
    assert result.returncode == 0
    assert result.stdout == "α\nZ\n"
    assert result.stderr == "😀\nerror\n�"


@pytest.mark.parametrize("check", [False, True])
def test_capture_preserves_native_nonzero_exit_and_check_semantics(check: bool) -> None:
    command = (sys.executable, "-c", "import os; os.write(1,b'out'); os.write(2,b'err'); raise SystemExit(7)")
    with BaseWatch("a" * 40, lambda: None, 5, max_capture_bytes=7) as runner:
        if check:
            with pytest.raises(subprocess.CalledProcessError) as caught:
                runner.run(command)
            result = caught.value
        else:
            result = runner.run(command, check=False)
    assert result.returncode == 7
    assert result.stdout == "out"
    assert result.stderr == "err"


@pytest.mark.parametrize("check", [False, True])
def test_combined_stream_overflow_is_a_checked_failure(check: bool) -> None:
    command = (sys.executable, "-c", "import os; os.write(1,b'a'*48); os.write(2,b'b'*48)")
    with BaseWatch("a" * 40, lambda: None, 5, max_capture_bytes=64) as runner:
        if check:
            with pytest.raises(subprocess.CalledProcessError) as caught:
                runner.run(command)
            result = caught.value
        else:
            result = runner.run(command, check=False)
    assert result.returncode == 123
    assert result.stdout == "a" * 48
    assert result.stderr == "b" * 48 + f"\n{sys.executable} exceeded the 64-byte combined output limit"


@pytest.mark.parametrize("ignore_term", [False, True], ids=["default-term", "ignored-term"])
def test_overflow_drains_term_output_and_owned_child_but_preserves_unrelated_process(
    tmp_path: Path, ignore_term: bool
) -> None:
    pid_file = tmp_path / "overflow-child.pid"
    child_script = (
        "import os,signal,sys,time\n"
        "signal.signal(signal.SIGTERM,signal.SIG_DFL)\n"
        "with os.fdopen(int(sys.argv[1]),'wb') as ready:\n"
        "    ready.write(b'1')\n"
        "time.sleep(30)\n"
    )
    script = (
        "import os,signal,subprocess,sys,time\nfrom pathlib import Path\n"
        f"signal.signal(signal.SIGTERM,signal.SIG_IGN if {ignore_term!r} else signal.SIG_DFL)\n"
        "ready_read,ready_write=os.pipe()\n"
        "child=subprocess.Popen([sys.executable,'-c',"
        f"{child_script!r},str(ready_write)],pass_fds=(ready_write,))\n"
        "os.close(ready_write)\n"
        "with os.fdopen(ready_read,'rb') as ready:\n"
        "    assert ready.read(1)==b'1'\n"
        "def stop(*_):\n"
        "    child.wait()\n"
        "    os.write(1,b'z'*10000+b'term tail')\n"
        "    os.write(2,b'term error\\xe2\\x82')\n"
        "    raise SystemExit(0)\n"
        "signal.signal(signal.SIGTERM,stop)\n"
        f"Path({str(pid_file)!r}).write_text(str(child.pid))\n"
        "os.write(1,b'a'*65)\ntime.sleep(30)\n"
    )
    unrelated = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        with BaseWatch("a" * 40, lambda: None, 5, max_capture_bytes=64) as runner:
            result = runner.run((sys.executable, "-c", script), check=False, env={})
        assert result.returncode == 123
        assert len(result.stdout) <= 4000
        assert result.stdout.endswith("term tail")
        assert "term error�" in result.stderr
        assert "64-byte combined output limit" in result.stderr
        with pytest.raises(ProcessLookupError):
            os.kill(int(pid_file.read_text()), 0)
        assert unrelated.poll() is None
    finally:
        unrelated.terminate()
        unrelated.wait(timeout=5)


@pytest.mark.usefixtures("rewritten_base_history")
def test_confirmed_base_move_during_overflow_cleanup_still_wins_outer_reconciliation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    terminating = tmp_path / "terminating"
    observed = tmp_path / "observed"
    script = (
        "import os,signal,time\nfrom pathlib import Path\n"
        "def stop(*_):\n"
        f"    Path({str(terminating)!r}).touch()\n"
        "    deadline=time.monotonic()+3\n"
        f"    while not Path({str(observed)!r}).exists() and time.monotonic()<deadline:\n"
        "        time.sleep(.01)\n"
        "    raise SystemExit(0)\n"
        "signal.signal(signal.SIGTERM,stop)\nos.write(1,b'x'*65)\ntime.sleep(30)\n"
    )

    def read_base(_consumer: rollout.Consumer, _runner: rollout.CommandRunner) -> Result[str, str]:
        if terminating.exists():
            observed.touch()
            return Success("b" * 40)
        return Success("a" * 40)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- supplies confirmed base movement only after real overflow termination begins.
        rollout, "live_consumer_base_sha", read_base
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- accelerates only the watcher cadence while preserving real process cleanup.
        rollout, "BASE_WATCH_POLL_SECONDS", 0.01
    )
    consumer = rollout.Consumer("Example", "example/consumer", "main", ("true",))

    def verify_overflow_before_reconciliation() -> None:
        with rollout.consumer_work_runner(
            consumer, rollout.SubprocessRunner(5), "a" * 40, phase="verification", upgrade_paths=frozenset()
        ) as runner:
            assert isinstance(runner, BaseWatch)
            runner.max_capture_bytes = 64
            result = runner.run((sys.executable, "-c", script), check=False, env={})
            assert result.returncode == 123

    with pytest.raises(rollout.ConsumerBaseMovedError, match="cancelled stale verification"):
        verify_overflow_before_reconciliation()
    assert observed.is_file()


def test_observed_cancellation_precedes_timeout_and_output_limit_without_launching(tmp_path: Path) -> None:
    launched = tmp_path / "launched"
    script = f"from pathlib import Path; Path({str(launched)!r}).touch(); print('output')"
    runner = BaseWatch("a" * 40, lambda: None, 0, max_capture_bytes=1)
    runner.cancelled.set()
    result = runner.run((sys.executable, "-c", script), check=False)
    assert result.returncode == 125
    assert not launched.exists()


@pytest.mark.parametrize("limit", [0, -1])
def test_capture_limit_must_be_positive(limit: int) -> None:
    with pytest.raises(ValueError, match="max_capture_bytes must be positive"):
        BaseWatch("a" * 40, lambda: None, 5, max_capture_bytes=limit)


def test_capture_limit_rejects_boolean() -> None:
    with pytest.raises(TypeError, match="max_capture_bytes must be an integer"):
        BaseWatch("a" * 40, lambda: None, 5, max_capture_bytes=True)


@pytest.mark.parametrize("timeout", [float("nan"), float("inf"), float("-inf"), -1, True])
def test_command_timeout_rejects_unbounded_or_invalid_duration(timeout: float) -> None:
    with pytest.raises(ValueError, match="command_timeout must be finite and non-negative"):
        BaseWatch("a" * 40, lambda: None, timeout)


@pytest.mark.parametrize("interval", [float("nan"), float("inf"), float("-inf"), 0, -1, True])
def test_base_polling_rejects_unbounded_or_invalid_interval(interval: float) -> None:
    with pytest.raises(ValueError, match="poll_interval must be finite and positive"):
        BaseWatch("a" * 40, lambda: None, 5, poll_interval=interval)


def test_capture_setup_failure_closes_partial_selector_and_reaps_owned_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pid_file = tmp_path / "setup-child.pid"
    ready = tmp_path / "setup-ready"
    script = (
        "import os,signal,time\nfrom pathlib import Path\n"
        "signal.signal(signal.SIGTERM,signal.SIG_IGN)\n"
        f"Path({str(pid_file)!r}).write_text(str(os.getpid()))\n"
        f"Path({str(ready)!r}).touch()\n"
        "time.sleep(30)\n"
    )
    selector = DefaultSelector()
    register = selector.register
    close = selector.close
    registered: list[int] = []
    closed: list[bool] = []
    setup_error = OSError("capture registration failed")

    def register_then_fail(descriptor: int, events: int, data: None = None) -> SelectorKey:
        key = register(descriptor, events, data)
        registered.append(descriptor)
        if len(registered) == 2:
            deadline = time.monotonic() + 2
            while not ready.exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            assert ready.is_file()
            raise setup_error
        return key

    def close_selector() -> None:
        close()
        closed.append(True)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- fails setup after real pipe registrations to exercise partial-resource cleanup.
        selector, "register", register_then_fail
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- observes the actual selector close while preserving its native implementation.
        selector, "close", close_selector
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- supplies the real selector carrying the controlled registration failure.
        verification_process, "DefaultSelector", lambda: selector
    )
    unrelated = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        with (
            BaseWatch("a" * 40, lambda: None, 5) as runner,
            pytest.raises(OSError, match="capture registration failed") as caught,
        ):
            runner.run((sys.executable, "-c", script), env={})
        assert caught.value is setup_error
        assert len(registered) == 2
        assert closed == [True]
        with pytest.raises(ProcessLookupError):
            os.kill(int(pid_file.read_text()), 0)
        assert unrelated.poll() is None
    finally:
        unrelated.terminate()
        unrelated.wait(timeout=5)
        close()


def test_capture_read_failure_reaps_owned_process_before_its_finite_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pid_file = tmp_path / "read-child.pid"
    faulted = tmp_path / "read-fault"
    naturally_completed = tmp_path / "natural-completion"
    script = (
        "import os,signal,time\nfrom pathlib import Path\n"
        "signal.signal(signal.SIGTERM,signal.SIG_IGN)\n"
        f"Path({str(pid_file)!r}).write_text(str(os.getpid()))\n"
        "os.write(1,b'ready')\ndeadline=time.monotonic()+5\n"
        f"while not Path({str(faulted)!r}).exists() and time.monotonic()<deadline:\n"
        "    time.sleep(.01)\n"
        f"time.sleep(3)\nPath({str(naturally_completed)!r}).touch()\n"
    )
    selector = DefaultSelector()
    select = selector.select
    read_error = OSError("capture read failed")

    def select_then_fail(timeout: float | None = None) -> list[tuple[SelectorKey, int]]:
        ready = select(timeout)
        if ready:
            faulted.touch()
            raise read_error
        return ready

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- injects one capture I/O failure after real pipe readiness; process lifetime and cleanup remain native.
        selector, "select", select_then_fail
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- supplies the real selector with the controlled post-setup read failure.
        verification_process, "DefaultSelector", lambda: selector
    )
    unrelated = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(15)"])
    try:
        with (
            BaseWatch("a" * 40, lambda: None, 2) as runner,
            pytest.raises(OSError, match="capture read failed") as caught,
        ):
            runner.run((sys.executable, "-c", script), env={})
        assert caught.value is read_error
        assert faulted.is_file()
        # The finite fallback makes broken cleanup terminate without an orphan;
        # waiting for that fallback still violates capture-failure ownership.
        assert not naturally_completed.exists()
        with pytest.raises(ProcessLookupError):
            os.kill(int(pid_file.read_text()), 0)
        assert unrelated.poll() is None
    finally:
        unrelated.terminate()
        unrelated.wait(timeout=5)
        selector.close()
