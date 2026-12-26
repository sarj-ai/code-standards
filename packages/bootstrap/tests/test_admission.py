from __future__ import annotations

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import itertools
import json
import os
import re
import select
import signal
import subprocess
import sys
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from sarj_standards_bootstrap import admission, cli
from sarj_standards_bootstrap.admission import check_slot


if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path
    from typing import TextIO


if TYPE_CHECKING or os.name == "posix":
    import fcntl


pytestmark = pytest.mark.skipif(os.name != "posix", reason="POSIX exec/lock contract; Windows retains its launcher")
PROBE = """\
from pathlib import Path
import sys, time
if '--tools-only' in sys.argv:
    raise SystemExit(2)
Path('argv.txt').write_text(chr(0).join(sys.argv[1:]))
Path('started').touch()
while not Path('release').exists():
    time.sleep(0.01)
raise SystemExit(7)
"""
METADATA_PROBE = """\
from pathlib import Path
import fcntl, sys
import sarj_standards_bootstrap as bootstrap
original = fcntl.flock
def observe(handle, operation):
    try:
        return original(handle, operation)
    except BlockingIOError:
        if Path(handle.name).name == 'queue.lock':
            print('metadata contended', flush=True)
        raise
fcntl.flock = observe
raise SystemExit(bootstrap.main(('check',)))
"""


@pytest.fixture
def environment(tmp_path: Path) -> dict[str, str]:
    uvx = tmp_path / "uvx"
    uvx.write_text(f"#!{sys.executable}\n{PROBE}", encoding="utf-8")
    uvx.chmod(0o755)
    result = {
        key: value
        for key, value in os.environ.items()  # ruff: ignore[banned-api] -- preserve the test runner's Python path.
        if not key.startswith("SARJ_LOCAL_CHECK_")
    }
    result.update(CI="false", SARJ_LOCAL_CHECK_JOBS="1", SARJ_LOCAL_CHECK_STATE_DIR=str(tmp_path / "state"))
    result["PATH"] = f"{tmp_path}{os.pathsep}{result['PATH']}"
    return result


@contextmanager
def _launch(
    root: Path,
    environment: dict[str, str],
    *,
    command: str = "check",
    arguments: tuple[str, ...] = (),
    observe_metadata: bool = False,
) -> Generator[subprocess.Popen[str]]:
    root.mkdir()
    (root / ".sarj-standards.toml").write_text('schema = 4\nbundle = "9.8.7"\n', encoding="utf-8")
    with subprocess.Popen(
        [
            sys.executable,
            "-c",
            METADATA_PROBE
            if observe_metadata
            else f"import sarj_standards_bootstrap as b; raise SystemExit(b.main({(command, *arguments)!r}))",
        ],
        cwd=root,
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as process:
        try:
            yield process
        finally:
            if process.poll() is None:
                process.terminate()
            process.communicate(timeout=10)


def _started(root: Path) -> None:
    _appeared(root / "started")


def _appeared(path: Path) -> None:
    deadline = time.monotonic() + 10
    while not path.exists():
        if time.monotonic() >= deadline:
            pytest.fail("Pinned command did not start")
        time.sleep(0.01)


def _waiting(process: subprocess.Popen[str]) -> None:
    assert process.stderr is not None
    ready, _, _ = select.select([process.stderr], [], [], 10)
    assert ready, "Contended launcher did not report its wait"
    assert "waiting" in os.read(process.stderr.fileno(), 4096).decode()


@contextmanager
def _contended_metadata(
    tmp_path: Path, environment: dict[str, str], stage: str, *, timeout: float = 10
) -> Generator[subprocess.Popen[str]]:
    directory = tmp_path / "state"
    directory.mkdir()
    with ExitStack() as stack:
        queue = stack.enter_context((directory / "queue.lock").open("a+", encoding="utf-8"))
        if stage == "queue-position":
            slot = stack.enter_context((directory / "slot-0.lock").open("a+", encoding="utf-8"))
            fcntl.flock(slot, fcntl.LOCK_EX)
        else:
            fcntl.flock(queue, fcntl.LOCK_EX)
        options = {**environment, "SARJ_LOCAL_CHECK_WAIT_SECONDS": str(timeout)}
        process = stack.enter_context(_launch(tmp_path / "contended", options, observe_metadata=True))
        if stage == "queue-position":
            _waiting(process)
            fcntl.flock(queue, fcntl.LOCK_EX)
        yield process


def test_workspaces_share_the_slot_until_the_check_exits(tmp_path: Path, environment: dict[str, str]) -> None:
    first, second = tmp_path / "first", tmp_path / "second"
    with _launch(first, environment) as one:
        _started(first)
        with _launch(second, environment) as two:
            _waiting(two)
            assert not (second / "started").exists()
            (first / "release").touch()
            assert one.wait(timeout=10) == 7
            _started(second)
            (second / "release").touch()
            assert two.wait(timeout=10) == 7


@pytest.mark.parametrize(
    "arguments",
    [
        pytest.param(("--help",), id="long-help"),
        pytest.param(("-h",), id="short-help"),
        pytest.param(("src", "--help"), id="help-after-source"),
        pytest.param(("--help", "--", "file.py"), id="help-before-separator"),
    ],
)
def test_check_help_reaches_the_pinned_cli_while_capacity_is_full(
    tmp_path: Path, environment: dict[str, str], arguments: tuple[str, ...]
) -> None:
    first, second = tmp_path / "first", tmp_path / "second"
    with _launch(first, environment) as one:
        _started(first)
        with _launch(second, {**environment, "SARJ_LOCAL_CHECK_WAIT_SECONDS": "0"}, arguments=arguments) as two:
            (second / "release").touch()
            _, stderr = two.communicate(timeout=10)
            assert two.returncode == 7, stderr
            assert (second / "started").is_file()
            forwarded = (second / "argv.txt").read_text(encoding="utf-8").split(chr(0))
            assert forwarded[-len(arguments) - 1 :] == ["check", *arguments]
            assert one.poll() is None


def test_help_named_path_after_separator_still_requires_capacity(tmp_path: Path, environment: dict[str, str]) -> None:
    first, second = tmp_path / "first", tmp_path / "second"
    with _launch(first, environment):
        _started(first)
        with _launch(second, {**environment, "SARJ_LOCAL_CHECK_WAIT_SECONDS": "0"}, arguments=("--", "--help")) as two:
            _, stderr = two.communicate(timeout=10)
            assert two.returncode == 75, stderr
            assert "no shared slot" in stderr
            assert not (second / "started").exists()


def test_a_full_queue_says_the_code_was_not_judged(tmp_path: Path, environment: dict[str, str]) -> None:
    first, second = tmp_path / "first", tmp_path / "second"
    with _launch(first, environment):
        _started(first)
        with _launch(second, {**environment, "SARJ_LOCAL_CHECK_WAIT_SECONDS": "0"}) as two:
            _, stderr = two.communicate(timeout=10)
    assert two.returncode == 75, stderr
    assert "Not checked: the check queue was full, so your code was not judged. Run the same command again." in stderr
    assert "could not execute Standards" not in stderr
    assert not (second / "started").exists()
    assert "still counts" not in stderr


def test_a_full_queue_names_the_last_position_instead_of_the_lock(tmp_path: Path, environment: dict[str, str]) -> None:
    first, second = tmp_path / "first", tmp_path / "second"
    with _launch(first, environment):
        _started(first)
        with _launch(second, {**environment, "SARJ_LOCAL_CHECK_WAIT_SECONDS": "1.5"}) as two:
            _, stderr = two.communicate(timeout=10)
    assert two.returncode == 75, stderr
    assert "Within an hour, the time it waited still counts." in stderr
    assert "(waiting for one of 1 shared slot(s); queue position 1)" in stderr
    assert "metadata lock" not in stderr


def _answer_tool_checks(directory: Path, answer: str) -> None:
    uvx = directory / "uvx"
    script = f"""\
import sys
if '--tools-only' in sys.argv:
    from pathlib import Path
    Path('asked.txt').write_text(chr(0).join(sys.argv[sys.argv.index('check'):]))
    {answer}
"""
    uvx.write_text(f"#!{sys.executable}\n{script}{PROBE}", encoding="utf-8")


def test_missing_tools_end_the_wait_at_once(tmp_path: Path, environment: dict[str, str]) -> None:
    _answer_tool_checks(tmp_path, "print('Not checked: missing oxfmt', file=sys.stderr); raise SystemExit(69)")
    first, second = tmp_path / "first", tmp_path / "second"
    with _launch(first, environment):
        _started(first)
        with _launch(second, environment, arguments=("--staged", "--fix")) as two:
            _, stderr = two.communicate(timeout=10)
    assert two.returncode == 69, stderr
    assert stderr.endswith("Not checked: missing oxfmt\n")
    assert (second / "asked.txt").read_text(encoding="utf-8").split("\0") == [
        "check", "--tools-only", "--staged", "--fix",
    ]  # fmt: skip
    assert not (second / "started").exists()
    assert not list((tmp_path / "state").glob("wait-*"))


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param("raise SystemExit(0)", id="every-tool-present"),
        pytest.param("print('No such option: --tools-only', file=sys.stderr); raise SystemExit(2)", id="older-bundle"),
        pytest.param("raise SystemExit(1)", id="unexpected-answer"),
    ],
)
def test_any_other_answer_keeps_the_check_in_the_queue(
    tmp_path: Path, environment: dict[str, str], answer: str
) -> None:
    _answer_tool_checks(tmp_path, answer)
    first, second = tmp_path / "first", tmp_path / "second"
    with _launch(first, environment) as one:
        _started(first)
        with _launch(second, environment) as two:
            _appeared(second / "asked.txt")
            assert not (second / "started").exists()
            (first / "release").touch()
            assert one.wait(timeout=10) == 7
            _started(second)
            (second / "release").touch()
            _, stderr = two.communicate(timeout=10)
    assert two.returncode == 7
    assert "No such option" not in stderr


_IMPATIENT_LAUNCHER = """\
import functools, sys
import sarj_standards_bootstrap as bootstrap
from sarj_standards_bootstrap import cli
cli.EditedFilesCheck = functools.partial(cli.EditedFilesCheck, interval=0.2, settled=0.5)
raise SystemExit(bootstrap.main(tuple(sys.argv[1:])))
"""


def _wait_beside_an_unstaged_edit(
    tmp_path: Path, environment: dict[str, str], *options: str
) -> subprocess.CompletedProcess[str]:
    without_hook = {name: value for name, value in environment.items() if not name.startswith("GIT_")}
    first, second = tmp_path / "first", tmp_path / "second"
    second.mkdir()
    (second / ".sarj-standards.toml").write_text('schema = 4\nbundle = "9.8.7"\n', encoding="utf-8")
    (second / "staged.py").write_text("one\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=second, env=without_hook, check=True)
    subprocess.run(["git", "add", "staged.py"], cwd=second, env=without_hook, check=True)
    (second / "staged.py").write_text("two\n", encoding="utf-8")
    with _launch(first, environment):
        _started(first)
        two = subprocess.run(
            [sys.executable, "-c", _IMPATIENT_LAUNCHER, "check", *options],
            cwd=second, env=without_hook, capture_output=True, text=True, check=False, timeout=20,
        )  # fmt: skip
    assert not (second / "started").exists()
    assert not list((tmp_path / "state").glob("wait-*"))
    return two


def test_an_unstaged_edit_ends_the_wait_of_a_commit_hook(tmp_path: Path, environment: dict[str, str]) -> None:
    two = _wait_beside_an_unstaged_edit(tmp_path, environment, "--staged", "--fix", "--trust-repository-code")
    assert two.returncode == 2, two.stderr
    assert "your code was not judged: staged.py." in two.stderr


def test_an_unstaged_edit_never_ends_the_wait_of_a_machine_reader(tmp_path: Path, environment: dict[str, str]) -> None:
    impatient = {**environment, "SARJ_LOCAL_CHECK_WAIT_SECONDS": "4"}
    two = _wait_beside_an_unstaged_edit(tmp_path, impatient, "--staged", "--format", "json")
    assert two.returncode == 75, two.stderr


@pytest.mark.parametrize(
    ("options", "whole_commit"),
    [
        pytest.param(("--staged",), True, id="staged"),
        pytest.param(("--staged", "--fix", "--trust-repository-code"), True, id="commit-hook"),
        pytest.param(("--staged", "--format", "json"), False, id="machine-output"),
        pytest.param(("--staged", "other.py"), False, id="named-file"),
        pytest.param(("--fix",), False, id="whole-tree"),
        pytest.param((), False, id="no-option"),
    ],
)
def test_only_a_text_check_of_the_whole_commit_looks_for_edits(options: tuple[str, ...], *, whole_commit: bool) -> None:
    assert cli.checks_whole_commit(options) is whole_commit


def test_a_slow_tool_check_never_delays_a_free_slot(tmp_path: Path, environment: dict[str, str]) -> None:
    _answer_tool_checks(tmp_path, "import time; time.sleep(60)")
    first, second = tmp_path / "first", tmp_path / "second"
    with _launch(first, environment) as one:
        _started(first)
        with _launch(second, environment) as two:
            _appeared(second / "asked.txt")
            released = time.monotonic()
            (first / "release").touch()
            assert one.wait(timeout=10) == 7
            _started(second)
            assert time.monotonic() - released < 10
            (second / "release").touch()
            assert two.wait(timeout=10) == 7


def test_a_free_slot_starts_the_check_without_asking_for_tools(tmp_path: Path, environment: dict[str, str]) -> None:
    _answer_tool_checks(tmp_path, "raise SystemExit(69)")
    root = tmp_path / "root"
    with _launch(root, environment) as process:
        _started(root)
        (root / "release").touch()
        assert process.wait(timeout=10) == 7
    assert not (root / "asked.txt").exists()


def test_a_tool_check_never_waits_for_a_slot(tmp_path: Path, environment: dict[str, str]) -> None:
    _answer_tool_checks(tmp_path, "raise SystemExit(69)")
    first, second = tmp_path / "first", tmp_path / "second"
    with _launch(first, environment):
        _started(first)
        with _launch(second, environment, arguments=("--tools-only",)) as two:
            assert two.wait(timeout=10) == 69


@pytest.mark.parametrize("command", ["check", "doctor"])
def test_ci_and_noncheck_commands_keep_their_existing_execution(
    tmp_path: Path, environment: dict[str, str], command: str
) -> None:
    first, second = tmp_path / "first", tmp_path / "second"
    with _launch(first, environment):
        _started(first)
        options = {"SARJ_LOCAL_CHECK_JOBS": "invalid"}
        if command == "check":
            options["CI"] = "true"
        with _launch(second, {**environment, **options}, command=command) as two:
            _started(second)
            (second / "release").touch()
            assert two.wait(timeout=10) == 7


def test_a_sibling_cannot_reuse_another_launchers_live_marker(tmp_path: Path, environment: dict[str, str]) -> None:
    first, second = tmp_path / "first", tmp_path / "second"
    with _launch(first, environment):
        _started(first)
        marker = (tmp_path / "state/slot-0.lock").read_text(encoding="utf-8")
        options = {"SARJ_LOCAL_CHECK_LEASE": marker, "SARJ_LOCAL_CHECK_WAIT_SECONDS": "0"}
        with _launch(second, {**environment, **options}) as two:
            _, stderr = two.communicate(timeout=10)
            assert two.returncode == 75
            assert "no shared slot" in stderr
            assert not (second / "started").exists()


def test_an_ancestor_reservation_survives_closed_child_descriptors(tmp_path: Path, environment: dict[str, str]) -> None:
    root = tmp_path / "nested"
    with check_slot(environment), _launch(root, {**environment, "SARJ_LOCAL_CHECK_WAIT_SECONDS": "0"}) as process:
        _started(root)
        (root / "release").touch()
        assert process.wait(timeout=10) == 7


def test_explicit_capacity_allows_two_commands(tmp_path: Path, environment: dict[str, str]) -> None:
    options = {**environment, "SARJ_LOCAL_CHECK_JOBS": "2"}
    first, second = tmp_path / "first", tmp_path / "second"
    with _launch(first, options), _launch(second, options):
        _started(first)
        _started(second)


def test_shared_capacity_change_reaches_an_existing_waiter(tmp_path: Path, environment: dict[str, str]) -> None:
    first, second = tmp_path / "first", tmp_path / "second"
    with _launch(first, {**environment, "SARJ_LOCAL_CHECK_JOBS": "1"}):
        _started(first)
        with _launch(second, {**environment, "SARJ_LOCAL_CHECK_JOBS": "1"}) as two:
            _waiting(two)
            (tmp_path / "state/capacity.json").write_text('{"slots": 2}', encoding="utf-8")
            _started(second)
            (second / "release").touch()
            assert two.wait(timeout=10) == 7


def test_capacity_reduction_waits_for_owners_above_the_new_limit(tmp_path: Path, environment: dict[str, str]) -> None:
    first, second, third, recovery = (tmp_path / name for name in ("first", "second", "third", "recovery"))
    options = {**environment, "SARJ_LOCAL_CHECK_JOBS": "2"}
    with _launch(first, options) as one:
        _started(first)
        with _launch(second, options) as two:
            _started(second)
            (tmp_path / "state/capacity.json").write_text('{"slots": 1}', encoding="utf-8")
            (first / "release").touch()
            assert one.wait(timeout=10) == 7
            with _launch(third, {**options, "SARJ_LOCAL_CHECK_WAIT_SECONDS": "0"}) as three:
                (third / "release").touch()
                _, stderr = three.communicate(timeout=10)
                assert three.returncode == 75, stderr
                assert "no shared slot" in stderr
                assert not (third / "started").exists()
                assert two.poll() is None
            (second / "release").touch()
            assert two.wait(timeout=10) == 7
            with _launch(recovery, {**options, "SARJ_LOCAL_CHECK_WAIT_SECONDS": "0"}) as recovered:
                _started(recovery)
                (recovery / "release").touch()
                assert recovered.wait(timeout=10) == 7


def test_a_temporary_slot_probe_cannot_validate_a_stale_ancestor_marker(
    tmp_path: Path, environment: dict[str, str]
) -> None:
    state = tmp_path / "state"
    state.mkdir()
    path = state / "slot-0.lock"
    marker = json.dumps({"path": str(path), "pid": os.getpid(), "token": "stale"})
    path.write_text(marker, encoding="utf-8")
    options = {**environment, "SARJ_LOCAL_CHECK_LEASE": marker, "SARJ_LOCAL_CHECK_WAIT_SECONDS": "0"}
    with (
        (state / "queue.lock").open("a+", encoding="utf-8") as metadata,
        path.open("r+", encoding="utf-8") as probe,
    ):
        fcntl.flock(metadata, fcntl.LOCK_EX)
        fcntl.flock(probe, fcntl.LOCK_EX)
        root = tmp_path / "stale-probe"
        with _launch(root, options) as process:
            (root / "release").touch()
            _, stderr = process.communicate(timeout=10)
            assert process.returncode == 75, stderr
            assert "admission metadata lock" in stderr
            assert not (root / "started").exists()


def test_fifo_waiters_and_a_crashed_waiter_cannot_block_following_work(
    tmp_path: Path, environment: dict[str, str]
) -> None:
    first, second, third = (tmp_path / name for name in ("first", "second", "third"))
    with _launch(first, environment) as one:
        _started(first)
        with _launch(second, environment) as two:
            _waiting(two)
            with _launch(third, environment) as three:
                assert three.stderr is not None
                ready, _, _ = select.select([three.stderr], [], [], 10)
                assert ready
                assert "queue position 2" in os.read(three.stderr.fileno(), 4096).decode()
                assert not (third / "started").exists()
                two.kill()
                two.wait(timeout=10)
                (first / "release").touch()
                assert one.wait(timeout=10) == 7
                _started(third)
                (third / "release").touch()
                assert three.wait(timeout=10) == 7


def test_invalid_shared_capacity_fails_before_execution(tmp_path: Path, environment: dict[str, str]) -> None:
    state = tmp_path / "state"
    state.mkdir()
    (state / "capacity.json").write_text('{"slots": true}', encoding="utf-8")
    root = tmp_path / "invalid"
    with _launch(root, environment) as process:
        _, stderr = process.communicate(timeout=10)
        assert process.returncode == 2, stderr
        assert "capacity.json" in stderr
        assert not (root / "started").exists()


@pytest.mark.parametrize("cache", ["", "relative-cache", "absolute"])
def test_invalid_cache_home_uses_the_shared_default(tmp_path: Path, environment: dict[str, str], cache: str) -> None:
    environment.pop("SARJ_LOCAL_CHECK_STATE_DIR")
    environment.pop("XDG_CACHE_HOME", None)
    environment["HOME"] = str(tmp_path / "home")
    first, second = tmp_path / "first", tmp_path / "second"
    with _launch(first, environment):
        _started(first)
        options = {
            "XDG_CACHE_HOME": str(tmp_path / "cache") if cache == "absolute" else cache,
            "SARJ_LOCAL_CHECK_WAIT_SECONDS": "0",
        }
        with _launch(second, {**environment, **options}) as two:
            if cache == "absolute":
                _started(second)
                (second / "release").touch()
                assert two.wait(timeout=10) == 7
            else:
                _, stderr = two.communicate(timeout=10)
                assert two.returncode == 75
                assert "no shared slot" in stderr
                assert not (second / "started").exists()


def test_cancelled_waiter_never_executes_and_terminated_owner_releases_the_slot(
    tmp_path: Path, environment: dict[str, str]
) -> None:
    first, second, third = (tmp_path / name for name in ("first", "second", "third"))
    with _launch(first, environment) as one:
        _started(first)
        with _launch(second, environment) as two:
            _waiting(two)
            two.send_signal(signal.SIGINT)
            assert two.wait(timeout=10) == 130
            assert not (second / "started").exists()
        one.terminate()
        one.wait(timeout=10)
        with _launch(third, environment):
            _started(third)


def test_an_unlocked_stale_marker_does_not_grant_admission(tmp_path: Path, environment: dict[str, str]) -> None:
    state = tmp_path / "state"
    state.mkdir()
    path = state / "slot-0.lock"
    marker = json.dumps({"path": str(path), "pid": os.getpid(), "token": "stale"})
    path.write_text(marker, encoding="utf-8")
    root = tmp_path / "fresh"
    with _launch(root, {**environment, "SARJ_LOCAL_CHECK_LEASE": marker}):
        _started(root)
        assert path.read_text(encoding="utf-8") != marker


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("SARJ_LOCAL_CHECK_JOBS", "0"),
        ("SARJ_LOCAL_CHECK_JOBS", "invalid"),
        ("SARJ_LOCAL_CHECK_WAIT_SECONDS", "-1"),
        ("SARJ_LOCAL_CHECK_WAIT_SECONDS", "nan"),
        ("SARJ_LOCAL_CHECK_WAIT_SECONDS", "inf"),
    ],
)
def test_invalid_capacity_fails_before_execution(
    tmp_path: Path, environment: dict[str, str], key: str, value: str
) -> None:
    root = tmp_path / "invalid"
    with _launch(root, {**environment, key: value}) as process:
        process.communicate(timeout=10)
        assert process.returncode == 2
        assert not (root / "started").exists()


@pytest.mark.parametrize("stage", ["registration", "queue-position"])
def test_metadata_contention_honors_the_admission_deadline(
    tmp_path: Path, environment: dict[str, str], stage: str
) -> None:
    with _contended_metadata(tmp_path, environment, stage, timeout=0.5) as process:
        _, stderr = process.communicate(timeout=10)
        assert process.returncode == 75, stderr
        assert "within 0.5s" in stderr
        assert "waiting for admission metadata lock" in stderr
        assert stderr.count("Local checks: waiting") <= 1
        assert ("; last queue position 1)" in stderr) is (stage == "queue-position")
        assert not (tmp_path / "contended/started").exists()
    assert not list((tmp_path / "state").glob("wait-*.lock"))


@pytest.mark.parametrize("stage", ["registration", "queue-position"])
def test_metadata_wait_remains_interruptible_and_cleans_its_ticket(
    tmp_path: Path, environment: dict[str, str], stage: str
) -> None:
    with _contended_metadata(tmp_path, environment, stage) as process:
        assert process.stdout is not None
        ready, _, _ = select.select([process.stdout], [], [], 10)
        assert ready, "Metadata contention was not observed"
        assert "metadata contended" in os.read(process.stdout.fileno(), 4096).decode()
        process.send_signal(signal.SIGINT)
        assert process.wait(timeout=10) == 130
        assert not (tmp_path / "contended/started").exists()
    assert not list((tmp_path / "state").glob("wait-*.lock"))


def test_registration_error_removes_its_new_ticket(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    original = fcntl.flock

    def fail_ticket(handle: int | TextIO, operation: int) -> None:
        if operation == fcntl.LOCK_EX:
            message = "fixture ticket lock failure"
            raise OSError(message)
        original(handle, operation)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- The native flock boundary must fail after creating a real owned ticket.
        fcntl, "flock", fail_ticket
    )
    with (
        pytest.raises(OSError, match="fixture ticket lock failure"),
        check_slot({"SARJ_LOCAL_CHECK_STATE_DIR": str(tmp_path)}),
    ):
        pytest.fail("Failed registration must not admit a check")
    assert not list(tmp_path.glob("wait-*.lock"))


@dataclass(slots=True)
class _Clock:
    now: float = 0.0


def test_short_metadata_contentions_share_the_report_cadence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    clock = _Clock()
    with (
        (tmp_path / "queue.lock").open("a+", encoding="utf-8") as held,
        (tmp_path / "slot-0.lock").open("a+", encoding="utf-8") as occupied,
    ):
        fcntl.flock(held, fcntl.LOCK_EX)
        fcntl.flock(occupied, fcntl.LOCK_EX)
        queue_states = itertools.cycle((fcntl.LOCK_UN, fcntl.LOCK_EX))

        def release_after_poll(seconds: float) -> None:
            clock.now += seconds
            fcntl.flock(held, next(queue_states))
            if clock.now >= 1:
                fcntl.flock(occupied, fcntl.LOCK_UN)

        monkeypatch.setattr(  # sarj-noqa: SARJ445 -- Isolate native polling while releasing real lock contention.
            admission,
            "time",
            SimpleNamespace(monotonic=lambda: clock.now, sleep=release_after_poll, time_ns=time.time_ns),
        )
        with check_slot(
            {
                "SARJ_LOCAL_CHECK_JOBS": "1",
                "SARJ_LOCAL_CHECK_STATE_DIR": str(tmp_path),
                "SARJ_LOCAL_CHECK_WAIT_SECONDS": "10",
            }
        ):
            assert clock.now >= 1
    assert capsys.readouterr().err.count("waiting for admission metadata lock") == 1


def test_a_long_wait_reports_less_often_but_at_least_every_five_minutes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    clock = _Clock()

    def advance(seconds: float) -> None:
        clock.now += seconds

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- A fake clock turns a quarter hour of real polling into milliseconds.
        admission, "time", SimpleNamespace(monotonic=lambda: clock.now, sleep=advance, time_ns=time.time_ns)
    )
    with (tmp_path / "slot-0.lock").open("a+", encoding="utf-8") as occupied:
        fcntl.flock(occupied, fcntl.LOCK_EX)
        with (
            pytest.raises(TimeoutError),
            check_slot(
                {
                    "SARJ_LOCAL_CHECK_JOBS": "1",
                    "SARJ_LOCAL_CHECK_STATE_DIR": str(tmp_path),
                    "SARJ_LOCAL_CHECK_WAIT_SECONDS": "1000",
                }
            ),
        ):
            pytest.fail("An occupied slot must not admit a check")
    reported = re.findall(r"queue position 1 \((\d+)\.\d+s elapsed\)", capsys.readouterr().err)
    assert reported == ["0", "15", "30", "60", "120", "240", "480", "780"]


def test_zero_budget_still_admits_a_free_slot_and_removes_its_ticket(
    tmp_path: Path, environment: dict[str, str]
) -> None:
    root = tmp_path / "zero-budget"
    with _launch(root, {**environment, "SARJ_LOCAL_CHECK_WAIT_SECONDS": "0"}) as process:
        _started(root)
        assert not list((tmp_path / "state").glob("wait-*.lock"))
        (root / "release").touch()
        assert process.wait(timeout=10) == 7


def test_expired_positive_budget_does_not_admit_even_when_metadata_is_free(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = iter([0.0, 1.0])
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- Isolate the consumer's clock while exercising real admission locks.
        admission, "time", SimpleNamespace(monotonic=lambda: next(clock, 1.0), sleep=time.sleep, time_ns=time.time_ns)
    )
    with (
        pytest.raises(TimeoutError, match=r"within 0\.5s"),
        check_slot({"SARJ_LOCAL_CHECK_STATE_DIR": str(tmp_path), "SARJ_LOCAL_CHECK_WAIT_SECONDS": "0.5"}),
    ):
        pytest.fail("Expired admission budget admitted a check")
    assert not list(tmp_path.glob("wait-*.lock"))


def test_budget_expiring_during_metadata_scan_does_not_acquire_a_free_slot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = _Clock()
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- Isolate the consumer's clock while exercising real admission locks.
        admission, "time", SimpleNamespace(monotonic=lambda: clock.now, sleep=time.sleep, time_ns=time.time_ns)
    )
    original = fcntl.flock

    def expire_during_metadata(handle: int | TextIO, operation: int) -> None:
        original(handle, operation)
        if operation == fcntl.LOCK_EX | fcntl.LOCK_NB and list(tmp_path.glob("wait-*.lock")):
            clock.now = 1

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- Advance native time at the real metadata-lock acquisition boundary.
        fcntl, "flock", expire_during_metadata
    )
    with (
        pytest.raises(TimeoutError, match=r"within 0\.5s"),
        check_slot({"SARJ_LOCAL_CHECK_STATE_DIR": str(tmp_path), "SARJ_LOCAL_CHECK_WAIT_SECONDS": "0.5"}),
    ):
        pytest.fail("Metadata scan exhausted the budget before slot acquisition")
    assert not list(tmp_path.glob("wait-*.lock"))


def test_budget_expiring_at_an_occupied_slot_does_not_acquire_a_later_free_slot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = _Clock()
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- Isolate the consumer's clock while exercising real admission locks.
        admission, "time", SimpleNamespace(monotonic=lambda: clock.now, sleep=time.sleep, time_ns=time.time_ns)
    )
    original = fcntl.flock

    def expire_after_occupied_slot(handle: int | TextIO, operation: int) -> None:
        try:
            original(handle, operation)
        except BlockingIOError:
            clock.now = 1
            raise

    with (tmp_path / "slot-0.lock").open("a+", encoding="utf-8") as occupied:
        fcntl.flock(occupied, fcntl.LOCK_EX)
        monkeypatch.setattr(  # sarj-noqa: SARJ445 -- The real occupied-slot syscall must consume the remaining deadline.
            fcntl, "flock", expire_after_occupied_slot
        )
        with (
            pytest.raises(TimeoutError, match=r"within 0\.5s"),
            check_slot(
                {
                    "SARJ_LOCAL_CHECK_STATE_DIR": str(tmp_path),
                    "SARJ_LOCAL_CHECK_WAIT_SECONDS": "0.5",
                    "SARJ_LOCAL_CHECK_JOBS": "2",
                }
            ),
        ):
            pytest.fail("Occupied slot exhausted the budget before the next free slot")
    assert not (tmp_path / "slot-1.lock").exists()
    assert not list(tmp_path.glob("wait-*.lock"))


@pytest.mark.parametrize(
    ("cpus", "memory_gib", "expected"),
    [(2, 8, 1), (8, 15.5, 1), (32, 31, 2), (16, 62, 2), (32, 62, 4), (128, 512, 4), (32, 23.9, 1)],
)
def test_default_capacity_follows_cpus_and_memory(cpus: int, memory_gib: float, expected: int) -> None:
    assert admission.default_slots(cpus, int(memory_gib * 2**30)) == expected


def test_unset_capacity_admits_with_the_host_default(environment: dict[str, str]) -> None:
    options = {key: value for key, value in environment.items() if key != "SARJ_LOCAL_CHECK_JOBS"}
    with check_slot(options):
        assert options["SARJ_LOCAL_CHECK_JOBS"] == str(admission.host_default_slots())


def test_shared_capacity_file_overrides_the_host_default(tmp_path: Path, environment: dict[str, str]) -> None:
    (tmp_path / "state").mkdir()
    (tmp_path / "state/capacity.json").write_text('{"slots": 3}', encoding="utf-8")
    options = {key: value for key, value in environment.items() if key != "SARJ_LOCAL_CHECK_JOBS"}
    with check_slot(options):
        assert options["SARJ_LOCAL_CHECK_JOBS"] == "3"


@dataclass(frozen=True, slots=True, kw_only=True)
class _PsiSample:
    cpu10: float = 1.0
    cpu60: float = 2.0
    io10: float = 0.5
    io60: float = 1.0
    mem10: float = 0.1
    mem60: float = 0.2


def _write_psi(psi_dir: Path, sample: _PsiSample = _PsiSample()) -> None:
    psi_dir.mkdir(parents=True, exist_ok=True)
    (psi_dir / "cpu").write_text(
        f"some avg10={sample.cpu10:.2f} avg60={sample.cpu60:.2f} avg300=1.00 total=0\n", encoding="utf-8"
    )
    (psi_dir / "io").write_text(
        f"full avg10={sample.io10:.2f} avg60={sample.io60:.2f} avg300=1.00 total=0\n", encoding="utf-8"
    )
    (psi_dir / "memory").write_text(
        f"full avg10={sample.mem10:.2f} avg60={sample.mem60:.2f} avg300=1.00 total=0\n", encoding="utf-8"
    )


@dataclass(frozen=True, slots=True)
class _BurstFixture:
    state: Path
    psi: Path


def _setup_burst_fixture(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    burst_slots: int = 1,
    sample: _PsiSample = _PsiSample(),
    available_gib: int = 16,
) -> _BurstFixture:
    state, psi = tmp_path / "state", tmp_path / "psi"
    state.mkdir()
    _write_psi(psi, sample)
    (state / "capacity.json").write_text(json.dumps({"slots": 1, "burst_slots": burst_slots}), encoding="utf-8")
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- Point Linux PSI probes at a private fixture directory.
        admission, "PRESSURE_DIRECTORY", psi
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- Control available memory for deterministic burst gating.
        admission, "_available_memory_bytes", lambda: available_gib * 1024**3
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- Isolate burst admission from hook fast-lane detection.
        admission, "_hook_job", lambda: False
    )
    return _BurstFixture(state=state, psi=psi)


def test_hook_job_uses_fast_slot_while_non_hook_waits(
    tmp_path: Path, environment: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    state = tmp_path / "state"
    state.mkdir()
    (state / "capacity.json").write_text('{"slots": 1, "fast_slots": 1}', encoding="utf-8")
    with (state / "slot-0.lock").open("a+", encoding="utf-8") as occupied:
        fcntl.flock(occupied, fcntl.LOCK_EX)
        monkeypatch.setattr(  # sarj-noqa: SARJ445 -- Simulate a git commit hook ancestor without spawning git.
            admission, "_hook_job", lambda: True
        )
        hook_env = {**environment, "SARJ_LOCAL_CHECK_WAIT_SECONDS": "0"}
        with check_slot(hook_env):
            lease = admission.JSON_PARSER(hook_env["SARJ_LOCAL_CHECK_LEASE"])
            assert isinstance(lease, dict)
            assert lease["path"] == str(state / "fast-slot-0.lock")
        monkeypatch.setattr(  # sarj-noqa: SARJ445 -- Verify non-hook callers cannot consume fast slots.
            admission, "_hook_job", lambda: False
        )
        with (
            pytest.raises(TimeoutError, match="within 0s"),
            check_slot({**environment, "SARJ_LOCAL_CHECK_WAIT_SECONDS": "0"}),
        ):
            pytest.fail("Non-hook job must not claim a fast slot")


@pytest.mark.skipif(sys.platform != "linux", reason="Linux PSI burst headroom")
def test_burst_slot_admits_on_headroom_and_respects_settle_cooldown(
    tmp_path: Path, environment: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = _setup_burst_fixture(tmp_path, monkeypatch, burst_slots=2)
    with (fixture.state / "slot-0.lock").open("a+", encoding="utf-8") as occupied:
        fcntl.flock(occupied, fcntl.LOCK_EX)
        first_env = {**environment, "SARJ_LOCAL_CHECK_WAIT_SECONDS": "0"}
        with check_slot(first_env):
            lease = admission.JSON_PARSER(first_env["SARJ_LOCAL_CHECK_LEASE"])
            assert isinstance(lease, dict)
            assert lease["path"] == str(fixture.state / "burst-slot-0.lock")
            with (
                pytest.raises(TimeoutError, match="within 0s"),
                check_slot({**environment, "SARJ_LOCAL_CHECK_WAIT_SECONDS": "0"}),
            ):
                pytest.fail("Settle cooldown must block immediate second burst admission")


@pytest.mark.skipif(sys.platform != "linux", reason="Linux PSI burst headroom")
@pytest.mark.parametrize(
    ("sample", "available_gib"),
    [
        (_PsiSample(cpu10=10.0, cpu60=25.0), 16),
        (_PsiSample(cpu10=35.0, cpu60=10.0), 16),
        (_PsiSample(io10=5.0, io60=10.0), 16),
        (_PsiSample(io10=15.0, io60=2.0), 16),
        (_PsiSample(mem10=2.0, mem60=5.0), 16),
        (_PsiSample(mem10=10.0, mem60=1.0), 16),
        (_PsiSample(), 3),
    ],
)
def test_burst_refuses_when_pressure_or_memory_exceeds_bounds(
    tmp_path: Path,
    environment: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    sample: _PsiSample,
    available_gib: int,
) -> None:
    fixture = _setup_burst_fixture(tmp_path, monkeypatch, sample=sample, available_gib=available_gib)
    with (fixture.state / "slot-0.lock").open("a+", encoding="utf-8") as occupied:
        fcntl.flock(occupied, fcntl.LOCK_EX)
        with (
            pytest.raises(TimeoutError, match="within 0s"),
            check_slot({**environment, "SARJ_LOCAL_CHECK_WAIT_SECONDS": "0"}),
        ):
            pytest.fail("Burst admission must refuse when pressure or memory exceeds bounds")


@pytest.mark.skipif(sys.platform != "linux", reason="Linux PSI burst headroom")
@pytest.mark.parametrize(
    "corrupted",
    [
        pytest.param(b"some 1.0 1.0 total=0\n", id="missing-prefix"),
        pytest.param(b"some avg10=nan avg60=1.0 total=0\n", id="nan-value"),
        pytest.param(b"some avg10=-1.0 avg60=1.0 total=0\n", id="negative-value"),
        pytest.param(b"\xff\xfeinvalid", id="non-utf8"),
    ],
)
def test_burst_fails_closed_on_malformed_psi(
    tmp_path: Path,
    environment: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    corrupted: bytes,
) -> None:
    fixture = _setup_burst_fixture(tmp_path, monkeypatch)
    (fixture.psi / "cpu").write_bytes(corrupted)
    with (fixture.state / "slot-0.lock").open("a+", encoding="utf-8") as occupied:
        fcntl.flock(occupied, fcntl.LOCK_EX)
        with (
            pytest.raises(TimeoutError, match="within 0s"),
            check_slot({**environment, "SARJ_LOCAL_CHECK_WAIT_SECONDS": "0"}),
        ):
            pytest.fail("Burst admission must fail closed on malformed PSI")


@pytest.mark.skipif(sys.platform != "linux", reason="Linux PSI burst headroom")
def test_burst_fails_closed_on_missing_psi(
    tmp_path: Path, environment: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = _setup_burst_fixture(tmp_path, monkeypatch)
    (fixture.psi / "cpu").unlink()
    with (fixture.state / "slot-0.lock").open("a+", encoding="utf-8") as occupied:
        fcntl.flock(occupied, fcntl.LOCK_EX)
        with (
            pytest.raises(TimeoutError, match="within 0s"),
            check_slot({**environment, "SARJ_LOCAL_CHECK_WAIT_SECONDS": "0"}),
        ):
            pytest.fail("Burst admission must fail closed on missing PSI")


def test_light_slots_and_waiters_do_not_block_heavy_admission(tmp_path: Path, environment: dict[str, str]) -> None:
    state = tmp_path / "state"
    state.mkdir()
    with (
        (state / "slot-light-0.lock").open("a+", encoding="utf-8") as light_slot,
        (state / "wait-00000000000000000001-light-deadbeef.lock").open("a+", encoding="utf-8") as light_waiter,
    ):
        fcntl.flock(light_slot, fcntl.LOCK_EX)
        fcntl.flock(light_waiter, fcntl.LOCK_EX)
        options = {**environment, "SARJ_LOCAL_CHECK_WAIT_SECONDS": "0"}
        with check_slot(options):
            lease = admission.JSON_PARSER(options["SARJ_LOCAL_CHECK_LEASE"])
            assert isinstance(lease, dict)
            assert lease["path"] == str(state / "slot-0.lock")


@pytest.mark.parametrize("slot_name", ["fast-slot-0.lock", "burst-slot-0.lock"])
def test_inherited_lease_accepts_fast_and_burst_slots(
    tmp_path: Path, environment: dict[str, str], slot_name: str
) -> None:
    state = tmp_path / "state"
    state.mkdir()
    slot = state / slot_name
    marker = json.dumps({"path": str(slot), "pid": os.getppid(), "token": "tok"})
    with slot.open("w+", encoding="utf-8") as held, (state / "slot-0.lock").open("a+", encoding="utf-8") as occupied:
        held.write(marker)
        held.flush()
        fcntl.flock(held, fcntl.LOCK_EX)
        fcntl.flock(occupied, fcntl.LOCK_EX)
        with check_slot({**environment, "SARJ_LOCAL_CHECK_LEASE": marker, "SARJ_LOCAL_CHECK_WAIT_SECONDS": "0"}):
            pass


def test_inherited_lease_rejects_light_slot(tmp_path: Path, environment: dict[str, str]) -> None:
    state = tmp_path / "state"
    state.mkdir()
    light = state / "slot-light-0.lock"
    marker = json.dumps({"path": str(light), "pid": os.getppid(), "token": "tok"})
    with light.open("w+", encoding="utf-8") as held, (state / "slot-0.lock").open("a+", encoding="utf-8") as occupied:
        held.write(marker)
        held.flush()
        fcntl.flock(held, fcntl.LOCK_EX)
        fcntl.flock(occupied, fcntl.LOCK_EX)
        with (
            pytest.raises(TimeoutError, match="within 0s"),
            check_slot({**environment, "SARJ_LOCAL_CHECK_LEASE": marker, "SARJ_LOCAL_CHECK_WAIT_SECONDS": "0"}),
        ):
            pytest.fail("Light slot lease must not be reused as a heavy lease")


@pytest.mark.parametrize(
    ("key", "bad_value"),
    [
        ("fast_slots", True),
        ("fast_slots", -1),
        ("fast_slots", 65),
        ("burst_slots", True),
        ("burst_slots", -1),
        ("burst_slots", "2"),
    ],
)
def test_invalid_extra_capacity_fails_even_when_regular_slot_is_free(
    tmp_path: Path, environment: dict[str, str], key: str, bad_value: object
) -> None:
    state = tmp_path / "state"
    state.mkdir()
    (state / "capacity.json").write_text(json.dumps({"slots": 1, key: bad_value}), encoding="utf-8")
    with (
        pytest.raises(ValueError, match=f"capacity\\.json {key}"),
        check_slot({**environment, "SARJ_LOCAL_CHECK_WAIT_SECONDS": "0"}),
    ):
        pytest.fail("Invalid extra slot configuration must fail immediately")


@pytest.mark.skipif(sys.platform != "linux", reason="Linux PSI burst headroom")
def test_burst_slot_respects_fifo_queue_order(
    tmp_path: Path, environment: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = _setup_burst_fixture(tmp_path, monkeypatch, burst_slots=1)
    with (
        (fixture.state / "slot-0.lock").open("a+", encoding="utf-8") as occupied,
        (fixture.state / "wait-00000000000000000001-deadbeef.lock").open("a+", encoding="utf-8") as ahead,
    ):
        fcntl.flock(occupied, fcntl.LOCK_EX)
        fcntl.flock(ahead, fcntl.LOCK_EX)
        with (
            pytest.raises(TimeoutError, match="within 0s"),
            check_slot({**environment, "SARJ_LOCAL_CHECK_WAIT_SECONDS": "0"}),
        ):
            pytest.fail("Queued waiter behind an earlier heavy waiter must not burst ahead of FIFO")


def test_non_linux_disables_fast_hook_and_burst_headroom(
    tmp_path: Path, environment: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    state = tmp_path / "state"
    state.mkdir()
    (state / "capacity.json").write_text('{"slots": 1, "fast_slots": 1, "burst_slots": 1}', encoding="utf-8")
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- Exercise non-Linux fail-closed guard on a Linux test runner.
        sys, "platform", "darwin"
    )
    with (state / "slot-0.lock").open("a+", encoding="utf-8") as occupied:
        fcntl.flock(occupied, fcntl.LOCK_EX)
        with (
            pytest.raises(TimeoutError, match="within 0s"),
            check_slot({**environment, "SARJ_LOCAL_CHECK_WAIT_SECONDS": "0"}),
        ):
            pytest.fail("Non-Linux host must fail closed to regular slots")


_REPORTS_ITS_PID = """\
from pathlib import Path
import os
Path('pid.tmp').write_text(str(os.getpid()))
Path('pid.tmp').rename('pid')
"""


def _check_pid(root: Path) -> int:
    _appeared(root / "pid")
    return int((root / "pid").read_text(encoding="utf-8"))


@pytest.fixture
def reporting_environment(tmp_path: Path, environment: dict[str, str]) -> dict[str, str]:
    (tmp_path / "uvx").write_text(f"#!{sys.executable}\n{_REPORTS_ITS_PID}{PROBE}", encoding="utf-8")
    return environment


@pytest.mark.parametrize("name", ["SIGKILL", "SIGTERM", "SIGSEGV"])
def test_a_killed_check_says_the_code_was_not_judged(
    tmp_path: Path, reporting_environment: dict[str, str], name: str
) -> None:
    number = signal.Signals[name]
    first, second = tmp_path / "first", tmp_path / "second"
    with _launch(first, reporting_environment) as process:
        _started(first)
        os.kill(_check_pid(first), number)
        _, stderr = process.communicate(timeout=10)
        assert process.returncode == 128 + number
        assert f"Not checked: the check was killed by {name}" in stderr
        assert "your code was not judged" in stderr
        assert ("ran out of memory" in stderr) is (name != "SIGSEGV")
        with _launch(second, reporting_environment):
            _started(second)


@pytest.mark.parametrize("status", [134, 137, 139, 143])
def test_a_check_that_reports_its_own_kill_is_not_judged_either(
    tmp_path: Path, environment: dict[str, str], status: int
) -> None:
    (tmp_path / "uvx").write_text(f"#!/bin/sh\nexit {status}\n", encoding="utf-8")
    with _launch(tmp_path / "work", environment) as process:
        _, stderr = process.communicate(timeout=10)

    assert process.returncode == status
    assert "Not checked" in stderr


@pytest.mark.parametrize("status", [0, 1, 2])
def test_a_finished_check_keeps_its_own_answer(tmp_path: Path, environment: dict[str, str], status: int) -> None:
    (tmp_path / "uvx").write_text(f"#!/bin/sh\necho finding\nexit {status}\n", encoding="utf-8")
    with _launch(tmp_path / "work", environment) as process:
        stdout, stderr = process.communicate(timeout=10)

    assert (process.returncode, stdout, stderr) == (status, "finding\n", "")


def test_a_caller_that_ignores_child_exits_still_gets_the_real_answer(
    tmp_path: Path, environment: dict[str, str]
) -> None:
    (tmp_path / "uvx").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    root = tmp_path / "work"
    root.mkdir()
    (root / ".sarj-standards.toml").write_text('schema = 4\nbundle = "9.8.7"\n', encoding="utf-8")
    launcher = (
        "import signal; signal.signal(signal.SIGCHLD, signal.SIG_IGN); "
        "import sarj_standards_bootstrap as b; raise SystemExit(b.main(('check',)))"
    )
    completed = subprocess.run([sys.executable, "-c", launcher], cwd=root, env=environment, check=False)

    assert completed.returncode == 1


@pytest.mark.parametrize("name", ["SIGHUP", "SIGQUIT", "SIGTERM"])
def test_stopping_the_launcher_stops_the_check(
    tmp_path: Path, reporting_environment: dict[str, str], name: str
) -> None:
    number = signal.Signals[name]
    root = tmp_path / "work"
    with _launch(root, reporting_environment) as process:
        _started(root)
        check = _check_pid(root)
        process.send_signal(number)
        _, stderr = process.communicate(timeout=10)

    assert process.returncode == -number
    assert "Not checked" not in stderr
    with pytest.raises(ProcessLookupError):
        os.kill(check, 0)


def test_an_interrupted_launcher_interrupts_the_check(tmp_path: Path, reporting_environment: dict[str, str]) -> None:
    root = tmp_path / "work"
    with _launch(root, {**reporting_environment, "PYTHONUNBUFFERED": "1"}) as process:
        _started(root)
        check = _check_pid(root)
        process.send_signal(signal.SIGINT)
        _, stderr = process.communicate(timeout=10)

    assert process.returncode in {-signal.SIGINT, 130}
    assert "Not checked" not in stderr
    with pytest.raises(ProcessLookupError):
        os.kill(check, 0)


_PRINTS_A_LONG_TRACEBACK = """\
import sys
def report(*_):
    sys.stderr.write('x' * 5000)
sys.excepthook = report
"""


def _read_until_closed(terminal: int, *, deadline: float) -> bytes:
    output = bytearray()
    while select.select([terminal], [], [], max(0, deadline - time.monotonic()))[0]:
        try:
            part = os.read(terminal, 4096)
        except OSError:
            break
        if not part:
            break
        output += part
    return bytes(output)


def test_an_interrupt_in_a_terminal_reaches_the_check(tmp_path: Path, environment: dict[str, str]) -> None:
    import pty  # ruff: ignore[import-outside-top-level] -- POSIX terminal only.

    (tmp_path / "uvx").write_text(
        f"#!{sys.executable}\n{_REPORTS_ITS_PID}{_PRINTS_A_LONG_TRACEBACK}{PROBE}", encoding="utf-8"
    )
    root = tmp_path / "work"
    root.mkdir()
    (root / ".sarj-standards.toml").write_text('schema = 4\nbundle = "9.8.7"\n', encoding="utf-8")
    launcher = (
        f"import os; os.chdir({str(root)!r}); "
        "import sarj_standards_bootstrap as b; raise SystemExit(b.main(('check',)))"
    )
    pid, terminal = pty.fork()
    if pid == 0:
        os.execve(  # ruff: ignore[start-process-with-no-shell] -- the forked child owns the terminal; fixed argv.
            sys.executable, [sys.executable, "-c", launcher], environment
        )
    _started(root)
    os.kill(pid, signal.SIGINT)
    deadline = time.monotonic() + 10
    output = _read_until_closed(terminal, deadline=deadline)
    while (ended := os.waitpid(pid, os.WNOHANG)) == (0, 0) and time.monotonic() < deadline:
        time.sleep(0.01)
    (root / "release").touch()
    os.close(terminal)

    assert ended[0] == pid
    assert output.count(b"x") == 5000
    assert os.waitstatus_to_exitcode(ended[1]) in {-signal.SIGINT, 130}
    with pytest.raises(ProcessLookupError):
        os.kill(_check_pid(root), 0)


_COUNTS_INTERRUPTS = """\
from pathlib import Path
import signal, sys, time
if '--tools-only' in sys.argv:
    raise SystemExit(2)
seen = []
signal.signal(signal.SIGINT, lambda *_: seen.append(1))
Path('started').touch()
while not seen:
    time.sleep(0.01)
time.sleep(1)
raise SystemExit(len(seen))
"""


def test_an_interrupt_of_the_whole_group_reaches_the_check_once(tmp_path: Path, environment: dict[str, str]) -> None:
    (tmp_path / "uvx").write_text(f"#!{sys.executable}\n{_COUNTS_INTERRUPTS}", encoding="utf-8")
    root = tmp_path / "work"
    root.mkdir()
    (root / ".sarj-standards.toml").write_text('schema = 4\nbundle = "9.8.7"\n', encoding="utf-8")
    launcher = "import sarj_standards_bootstrap as b; raise SystemExit(b.main(('check',)))"
    with subprocess.Popen([sys.executable, "-c", launcher], cwd=root, env=environment, process_group=0) as process:
        _started(root)
        os.killpg(process.pid, signal.SIGINT)
        status = process.wait(timeout=10)

    assert status == 1


_IGNORES_INTERRUPTS = """\
from pathlib import Path
import signal, sys, time
if '--tools-only' in sys.argv:
    raise SystemExit(2)
signal.signal(signal.SIGINT, signal.SIG_IGN)
Path('started').touch()
time.sleep(6)
"""


def test_the_time_limit_of_the_caller_still_stops_the_check(tmp_path: Path, environment: dict[str, str]) -> None:
    (tmp_path / "uvx").write_text(f"#!{sys.executable}\n{_REPORTS_ITS_PID}{_IGNORES_INTERRUPTS}", encoding="utf-8")
    root = tmp_path / "work"
    with _launch(root, environment) as process:
        _started(root)
        check = _check_pid(root)
        process.send_signal(signal.SIGALRM)
        _, stderr = process.communicate(timeout=4)

    assert process.returncode == -signal.SIGALRM
    assert "Not checked" not in stderr
    with pytest.raises(ProcessLookupError):
        os.kill(check, 0)


def test_the_check_starts_with_the_signal_settings_of_the_launcher(tmp_path: Path, environment: dict[str, str]) -> None:
    (tmp_path / "uvx").write_text("#!/bin/sh\nkill -PIPE $$\nexit 5\n", encoding="utf-8")
    with _launch(tmp_path / "work", environment) as process:
        _, stderr = process.communicate(timeout=10)

    assert (process.returncode, stderr) == (5, "")
