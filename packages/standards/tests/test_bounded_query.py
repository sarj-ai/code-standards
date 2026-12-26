from __future__ import annotations

from datetime import timedelta
import os
import platform
import subprocess
import sys
import time
from typing import TYPE_CHECKING

import pytest

from sarj_standards.libs.linting.bounded_query import QueueClock, run_bounded_query


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


_SECOND = 1_000_000_000
_BURN_FOREVER = "while True: pass"
_CLONE_CALLS = {"x86_64": 56, "aarch64": 220}
_BLOCK_THEN = """
import ctypes, os, signal, time
SIGCHLD, CLONE_VFORK = 17, 0x4000
signal.signal(SIGCHLD, signal.SIG_IGN)
for _ in range({blocks}):
    child = ctypes.CDLL(None).syscall({clone}, CLONE_VFORK | SIGCHLD, 0, 0, 0, 0)
    if child == 0:
        time.sleep(2.5 / {blocks})
        os._exit(0)
    assert child > 0
    busy_until = time.process_time() + 0.6 / {blocks}
    while time.process_time() < busy_until: pass
print('finished', flush=True)
{then}
"""
_BURN_AT_LOW_PRIORITY = "import os, time\nos.nice(10)\nwhile time.process_time() < 0.3: pass\nprint('finished')"


def _thread(proc: Path, *, running: float, waiting: float, state: str) -> None:
    task = proc / "7" / "task" / "7"
    task.mkdir(parents=True, exist_ok=True)
    (task / "schedstat").write_text(f"{int(running * _SECOND)} {int(waiting * _SECOND)} 1\n", encoding="ascii")
    (task / "stat").write_text(f"7 (a) R (b)) {state} 1 1\n", encoding="ascii")


@pytest.mark.parametrize(
    ("state", "expected"),
    [pytest.param("R", 9, id="queued for a CPU"), pytest.param("S", 2, id="asleep"), pytest.param("D", 9, id="disk")],
)
def test_a_wait_counts_before_the_kernel_records_it(tmp_path: Path, state: str, expected: float) -> None:
    clock = QueueClock.start(7, 100.0, proc=tmp_path)
    _thread(tmp_path, running=1, waiting=2, state=state)
    clock.waited(103.0)

    assert clock.waited(110.0).total_seconds() == pytest.approx(expected)


def test_a_wait_the_kernel_records_later_is_counted_once(tmp_path: Path) -> None:
    clock = QueueClock.start(7, 100.0, proc=tmp_path)
    _thread(tmp_path, running=1, waiting=2, state="R")
    clock.waited(103.0)
    clock.waited(110.0)
    _thread(tmp_path, running=2, waiting=9, state="R")

    assert clock.waited(111.0).total_seconds() == pytest.approx(9)


def test_time_blocked_on_the_disk_is_told_from_sleep_and_cpu_time(tmp_path: Path) -> None:
    clock = QueueClock.start(7, 100.0, proc=tmp_path)
    waited = timedelta(0)
    for second, state in enumerate("DRRDSRDRRS" * 2, start=1):
        _thread(tmp_path, running=0.3 * second, waiting=0.2 * second, state=state)
        waited = clock.waited(100.0 + second)

    assert waited.total_seconds() == pytest.approx(0.2 * 20 + 0.5 * 20 * 6 / 10)


@pytest.mark.parametrize("state", ["S", "T", "Z", ""], ids=["asleep", "stopped", "exited", "unreadable"])
def test_time_after_a_disk_wait_is_not_left_out(tmp_path: Path, state: str) -> None:
    clock = QueueClock.start(7, 100.0, proc=tmp_path)
    _thread(tmp_path, running=0, waiting=0, state="D")
    clock.waited(101.0)
    _thread(tmp_path, running=0, waiting=0, state=state)
    clock.waited(110.0)

    assert clock.waited(120.0).total_seconds() == pytest.approx(1)


def test_a_system_without_scheduler_statistics_reports_no_waiting(tmp_path: Path) -> None:
    assert QueueClock.start(7, 100.0, proc=tmp_path).waited(110.0) == timedelta(0)


def _run(
    code: str, *, stdin: bytes | None = None, wall: timedelta = timedelta(minutes=1)
) -> subprocess.CompletedProcess[bytes]:
    return run_bounded_query(
        (sys.executable, "-c", code), environment={}, stdin=stdin, limit=timedelta(seconds=1), wall_limit=wall
    )


@pytest.fixture
def crowded_cpu() -> Iterator[None]:
    if sys.platform != "linux":
        pytest.skip("needs Linux scheduler statistics and CPU affinity")
    allowed = os.sched_getaffinity(0)
    os.sched_setaffinity(0, {min(allowed)})
    rivals = [subprocess.Popen((sys.executable, "-c", _BURN_FOREVER), start_new_session=True) for _ in range(5)]
    try:
        yield
    finally:
        os.sched_setaffinity(0, allowed)
        for rival in rivals:
            rival.kill()
            rival.wait()


@pytest.mark.usefixtures("crowded_cpu")
def test_a_short_query_that_gets_no_cpu_still_answers() -> None:
    with pytest.raises(subprocess.TimeoutExpired):
        subprocess.run(
            (sys.executable, "-c", _BURN_AT_LOW_PRIORITY), env={}, capture_output=True, check=True, timeout=1
        )

    assert _run(_BURN_AT_LOW_PRIORITY).stdout == b"finished\n"


def _block_then(then: str, *, blocks: int) -> str:
    clone = _CLONE_CALLS.get(platform.machine())
    if sys.platform != "linux" or clone is None:
        pytest.skip("needs the Linux clone call to block a process like a disk read does")
    return _BLOCK_THEN.format(clone=clone, blocks=blocks, then=then)


@pytest.mark.parametrize("blocks", [1, 250], ids=["one long wait", "many short waits"])
def test_a_query_that_waits_for_the_disk_still_answers(blocks: int) -> None:
    assert _run(_block_then("pass", blocks=blocks)).stdout == b"finished\n"


@pytest.mark.parametrize(
    "hang",
    ["time.sleep(30)", "os.kill(os.getpid(), 19)", "if os.fork() == 0: time.sleep(12)"],
    ids=["asleep", "stopped", "exited with a child that holds the output"],
)
def test_a_query_that_hangs_after_waiting_for_the_disk_is_stopped(hang: str) -> None:
    code = _block_then(hang, blocks=1)
    started = time.monotonic()

    with pytest.raises(subprocess.TimeoutExpired):
        _run(code)

    assert time.monotonic() - started < 10


@pytest.mark.parametrize("code", ["import time; time.sleep(30)", _BURN_FOREVER], ids=["hung", "endless"])
def test_a_query_that_never_answers_is_stopped(code: str) -> None:
    started = time.monotonic()

    with pytest.raises(subprocess.TimeoutExpired):
        _run(code, wall=timedelta(seconds=3))

    assert time.monotonic() - started < 10


def test_a_query_keeps_input_output_and_exit_code() -> None:
    echo = "import sys, time; time.sleep(0.4); sys.stdout.buffer.write(sys.stdin.buffer.read()); sys.exit('no')"

    answer = _run(echo, stdin=b"\xff\0" * 200_000)

    assert (answer.returncode, answer.stdout, answer.stderr.strip()) == (1, b"\xff\0" * 200_000, b"no")
