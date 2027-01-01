from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from typing import Final

import pytest

from sarj_standards_bootstrap import out_of_memory
from sarj_standards_bootstrap.out_of_memory import out_of_memory_kills, repeat_note


pytestmark = pytest.mark.skipif(os.name != "posix", reason="only Linux counts kills for lack of memory")

_LAUNCHER: Final = """\
from pathlib import Path
import sys
from sarj_standards_bootstrap import cli, out_of_memory
out_of_memory.KERNEL_COUNTERS = Path('counters')
cli.REPEAT_AFTER_SECONDS = float(sys.argv[1])
raise SystemExit(cli.main(sys.argv[2:]))
"""
_SIGNALS_ITSELF_BEFORE_THE_SECOND_START: Final = """\
from pathlib import Path
import os, signal, subprocess
class Popen(subprocess.Popen):
    def __init__(self, *arguments, **options):
        if Path('runs').exists():
            os.kill(os.getpid(), signal.SIGTERM)
        super().__init__(*arguments, **options)
subprocess.Popen = Popen
"""
_CHECK: Final = """\
#!/bin/sh
case "$*" in *--tools-only*) exit 2;; esac
echo run >> runs
run=$(($(wc -l < runs)))
echo "output $run"
"""
_KILLED_FOR_MEMORY: Final = "echo 'oom_kill 4' > counters; kill -9 $$\n"
_KILLED_BY_SOMEBODY: Final = "kill -9 $$\n"
_REPEATS: Final = "The same check starts once more"
_NOT_JUDGED: Final = "Not checked: the check was killed by SIGKILL"


@dataclass(frozen=True, slots=True)
class _Finished:
    status: int
    stdout: str
    stderr: str
    outputs: tuple[str, ...]

    @property
    def runs(self) -> int:
        return len(self.outputs)


@dataclass(frozen=True, slots=True)
class _Launcher:
    root: Path

    def start(self, script: str, *arguments: str, pause: float = 0, before: str = "") -> subprocess.Popen[str]:
        uvx = self.root / "uvx"
        uvx.write_text(f"{_CHECK}{script}", encoding="utf-8")
        uvx.chmod(0o755)
        environment = {
            name: value
            for name, value in os.environ.items()  # ruff: ignore[banned-api] -- preserve the test runner's Python path.
            if not name.startswith("SARJ_LOCAL_CHECK_")
        }
        environment.update(CI="false", SARJ_LOCAL_CHECK_STATE_DIR=str(self.root / "state"), UV_NO_CACHE="1")
        environment["PATH"] = f"{self.root}{os.pathsep}{environment['PATH']}"
        return subprocess.Popen(
            [sys.executable, "-c", f"{before}{_LAUNCHER}", str(pause), "check", *arguments],
            cwd=self.root,
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    def runs(self) -> tuple[str, ...]:
        return tuple((self.root / "runs").read_text(encoding="utf-8").splitlines())

    def finish(self, script: str, *arguments: str) -> _Finished:
        with self.start(script, *arguments) as process:
            stdout, stderr = process.communicate(timeout=20)
        return _Finished(process.returncode, stdout, stderr, self.runs())


@pytest.fixture
def launcher(tmp_path: Path) -> _Launcher:
    (tmp_path / ".sarj-standards.toml").write_text('schema = 4\nbundle = "9.8.7"\n', encoding="utf-8")
    (tmp_path / "counters").write_text("nr_free_pages 12\noom_kill 3\n", encoding="utf-8")
    return _Launcher(tmp_path)


@pytest.mark.parametrize("answer", [0, 1, 2])
def test_a_check_killed_for_memory_runs_once_more_and_the_second_answer_counts(
    launcher: _Launcher, answer: int
) -> None:
    finished = launcher.finish(f'[ "$run" -gt 1 ] || {{ {_KILLED_FOR_MEMORY}}}\nexit {answer}\n')

    assert (finished.status, finished.runs) == (answer, 2)
    assert finished.stdout == "output 1\noutput 2\n"
    assert _REPEATS in finished.stderr
    assert _NOT_JUDGED not in finished.stderr


def test_a_check_killed_twice_fails_and_says_that_nothing_was_judged(launcher: _Launcher) -> None:
    finished = launcher.finish(_KILLED_FOR_MEMORY)

    assert (finished.status, finished.runs) == (137, 2)
    assert finished.stderr.count(_NOT_JUDGED) == 1


@pytest.mark.parametrize(
    ("arguments", "expects_previous_run"),
    [
        pytest.param(("--trust-repository-code",), True, id="trusted"),
        pytest.param((), False, id="safe"),
        pytest.param(("--", "--trust-repository-code"), False, id="positional"),
    ],
)
def test_only_a_trusted_retry_names_the_killed_attempt(
    launcher: _Launcher, arguments: tuple[str, ...], *, expects_previous_run: bool
) -> None:
    script = (
        'if [ "$run" -eq 1 ]; then\n'
        '  [ -z "$SARJ_STANDARDS_RETRY_OF" ] || exit 2\n'
        '  echo "$SARJ_STANDARDS_RUN" > first-run\n'
        f"  {_KILLED_FOR_MEMORY}"
        "fi\n"
        'printf "%s" "$SARJ_STANDARDS_RETRY_OF" > retry-of\n'
        '[ "$SARJ_STANDARDS_RUN" != "$(cat first-run)" ]\n'
    )

    finished = launcher.finish(script, *arguments)

    assert (finished.status, finished.runs) == (0, 2)
    first = (launcher.root / "first-run").read_text(encoding="utf-8").strip()
    assert len(first) == 16
    assert (launcher.root / "retry-of").read_text(encoding="utf-8") == (first if expects_previous_run else "")


def test_a_check_that_reports_the_kill_as_a_status_is_repeated_too(launcher: _Launcher) -> None:
    finished = launcher.finish("[ \"$run\" -gt 1 ] && exit 0\necho 'oom_kill 4' > counters; exit 137\n")

    assert (finished.status, finished.runs) == (0, 2)


@pytest.mark.parametrize(
    "script",
    [
        pytest.param(_KILLED_BY_SOMEBODY, id="no process was killed for memory"),
        pytest.param("rm counters; kill -9 $$\n", id="the counter is gone"),
        pytest.param("echo 'oom_kill 4' > counters; exit 143\n", id="another signal"),
    ],
)
def test_other_ends_are_not_repeated(launcher: _Launcher, script: str) -> None:
    finished = launcher.finish(script)

    assert (finished.status > 128, finished.runs) == (True, 1)
    assert "Not checked: " in finished.stderr
    assert _REPEATS not in finished.stderr


@pytest.mark.parametrize("answer", [0, 1])
def test_a_finished_check_is_not_repeated_when_another_process_was_killed(launcher: _Launcher, answer: int) -> None:
    finished = launcher.finish(f"echo 'oom_kill 4' > counters; exit {answer}\n")

    assert (finished.status, finished.runs, finished.stderr) == (answer, 1, "")


def test_a_report_for_a_program_is_never_written_twice(launcher: _Launcher) -> None:
    finished = launcher.finish(_KILLED_FOR_MEMORY, "--format", "json")

    assert (finished.status, finished.runs) == (137, 1)


def test_a_signal_during_the_pause_ends_the_launcher_without_a_second_run(launcher: _Launcher) -> None:
    with launcher.start(_KILLED_FOR_MEMORY, pause=30) as process:
        assert process.stderr is not None
        assert _REPEATS in process.stderr.readline()
        started = time.monotonic()
        process.send_signal(signal.SIGTERM)
        process.wait(timeout=10)

    assert process.returncode == -signal.SIGTERM
    assert time.monotonic() - started < 5
    assert launcher.runs() == ("run",)


def test_a_signal_just_before_the_second_start_still_stops_the_second_run(launcher: _Launcher) -> None:
    script = f'[ "$run" -gt 1 ] && exec sleep 15\n{_KILLED_FOR_MEMORY}'
    with launcher.start(script, before=_SIGNALS_ITSELF_BEFORE_THE_SECOND_START) as process:
        process.communicate(timeout=10)

    assert process.returncode == -signal.SIGTERM


def test_a_check_that_was_told_to_stop_is_not_repeated(launcher: _Launcher) -> None:
    finished = launcher.finish(f"trap '' TERM; kill -TERM $PPID; sleep 1; {_KILLED_FOR_MEMORY}")

    assert (finished.status, finished.runs) == (137, 1)


def test_the_second_run_starts_only_after_the_pause(launcher: _Launcher) -> None:
    started = time.monotonic()
    with launcher.start(f'[ "$run" -gt 1 ] && exit 0\n{_KILLED_FOR_MEMORY}', pause=2) as process:
        process.communicate(timeout=20)

    assert process.returncode == 0
    assert time.monotonic() - started >= 2


def test_the_queue_slot_stays_taken_during_the_second_run(launcher: _Launcher) -> None:
    import fcntl  # ruff: ignore[import-outside-top-level] -- POSIX locks only.

    script = (
        f'[ "$run" -gt 1 ] || {{ {_KILLED_FOR_MEMORY}}}\ntouch second; while [ ! -e release ]; do sleep 0.05; done\n'
    )
    with launcher.start(script) as process:
        deadline = time.monotonic() + 10
        while not (launcher.root / "second").exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        with (launcher.root / "state/slot-0.lock").open("a+", encoding="utf-8") as slot:
            with pytest.raises(BlockingIOError):
                fcntl.flock(slot, fcntl.LOCK_EX | fcntl.LOCK_NB)
            (launcher.root / "release").touch()
            process.communicate(timeout=10)
            fcntl.flock(slot, fcntl.LOCK_EX | fcntl.LOCK_NB)


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        ((), True),
        (("--staged", "--fix", "--trust-repository-code"), True),
        (("--trust-repository-code", "--", "src"), True),
        (("--fix", "src"), False),
        (("--fix", "--", "--staged"), False),
        (("--", "--format"), True),
        (("--format", "sarif"), False),
        (("--format=json",), False),
    ],
)
def test_only_a_check_whose_repeat_hides_nothing_is_repeated(options: tuple[str, ...], *, expected: bool) -> None:
    assert (repeat_note(options) is not None) is expected


def test_the_note_explains_unstaged_fixes_of_the_first_run() -> None:
    assert "review and stage" in (repeat_note(("--staged", "--fix")) or "")
    assert "stage" not in (repeat_note(("--staged",)) or "stage")


@pytest.mark.parametrize("content", ["", "nr_free_pages 12\n", "oom_kill many\n", "oom_kill\n"])
def test_an_unreadable_counter_gives_no_number(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, content: str) -> None:
    counters = tmp_path / "counters"
    counters.write_text(content, encoding="utf-8")
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- the kernel owns the real file.
        out_of_memory, "KERNEL_COUNTERS", counters
    )

    assert out_of_memory_kills() is None


_POOL: Final = """\
from concurrent.futures import ProcessPoolExecutor
import multiprocessing, os, pathlib, signal, time
if __name__ == '__main__':
    pool = ProcessPoolExecutor(2, mp_context=multiprocessing.get_context('spawn'))
    pool.submit(abs, 1), pool.submit(time.sleep, 0.2)
    list(pool.map(abs, range(8)))
    pathlib.Path('workers').write_text(' '.join(map(str, pool._processes)))
    """
_KILL_THE_CHECK: Final = "os.kill(os.getpid(), signal.SIGKILL)\n"
_LEAVES_A_PROCESS: Final = "sleep 60 >/dev/null 2>&1 & echo $! > workers\n"
_only_linux: Final = pytest.mark.skipif(sys.platform != "linux", reason="only Linux shows whose workers are left")


def _check_with_workers(launcher: _Launcher, end: str) -> str:
    (launcher.root / "check.py").write_text(f"{_POOL}{end}", encoding="utf-8")
    return f"{sys.executable} check.py"


def _running(launcher: _Launcher) -> list[int]:
    return [int(number) for number in (launcher.root / "workers").read_text().split() if _is_running(int(number))]


def _is_running(number: int) -> bool:
    try:
        state = Path(f"/proc/{number}/stat").read_text(encoding="utf-8").rpartition(")")[2].split()[0]
    except FileNotFoundError:
        return False
    return state != "Z"


def _all_ended(launcher: _Launcher) -> bool:
    deadline = time.monotonic() + 5
    while _running(launcher) and time.monotonic() < deadline:
        time.sleep(0.05)
    return not _running(launcher)


@_only_linux
def test_the_workers_of_a_check_killed_for_memory_are_ended_and_the_second_answer_counts(launcher: _Launcher) -> None:
    check = _check_with_workers(launcher, f"pathlib.Path('counters').write_text('oom_kill 4'); {_KILL_THE_CHECK}")

    finished = launcher.finish(f'[ "$run" -gt 1 ] && exit 1\nexec {check}\n')

    assert (finished.status, finished.runs, _all_ended(launcher)) == (1, 2, True)


@_only_linux
def test_the_workers_of_a_check_killed_below_uvx_are_ended(launcher: _Launcher) -> None:
    finished = launcher.finish(f"{_check_with_workers(launcher, _KILL_THE_CHECK)}; exit 137\n")

    assert (finished.status, finished.runs, _all_ended(launcher)) == (137, 1, True)


@_only_linux
@pytest.mark.parametrize("hide", ["", "ctypes.CDLL(None).prctl(4, 0); "], ids=["readable", "unreadable"])
def test_workers_keep_running_while_their_check_does(launcher: _Launcher, hide: str) -> None:
    uses_its_workers_later = "time.sleep(2); list(pool.map(abs, range(8))); pathlib.Path('done').touch()\n"
    check = _check_with_workers(
        launcher, f"import ctypes; {hide}pathlib.Path('ready').touch(); {uses_its_workers_later}"
    )

    launcher.finish(f"{check} >/dev/null 2>&1 &\nwhile [ ! -e ready ]; do sleep 0.05; done; {_KILLED_BY_SOMEBODY}")

    deadline = time.monotonic() + 10
    while not (launcher.root / "done").exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert (launcher.root / "done").exists()


@_only_linux
@pytest.mark.parametrize("end", [_KILLED_BY_SOMEBODY, "exit 0\n"], ids=["killed", "finished"])
def test_other_background_processes_are_left_alone(launcher: _Launcher, end: str) -> None:
    launcher.finish(f"{_LEAVES_A_PROCESS}sleep 0.3; {end}")

    time.sleep(0.3)
    left = _running(launcher)
    for number in left:
        os.kill(number, signal.SIGKILL)
    assert len(left) == 1


@_only_linux
def test_a_python_without_process_descriptors_still_answers(launcher: _Launcher) -> None:
    with launcher.start(_KILLED_BY_SOMEBODY, before="import os; del os.pidfd_open\n") as process:
        _, stderr = process.communicate(timeout=20)

    assert (process.returncode, stderr.count(_NOT_JUDGED), "Traceback" in stderr) == (137, 1, False)
