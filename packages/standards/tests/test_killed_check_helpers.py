from functools import partial
import multiprocessing
import os
from pathlib import Path
import time
from typing import TYPE_CHECKING

import pytest

from sarj_standards import api
from sarj_standards.libs.linting import repository_process


if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from multiprocessing.connection import Connection


def _work_for_a_minute(root: Path) -> None:
    import fcntl  # ruff: ignore[import-outside-top-level] -- POSIX locks only.

    with (root / "alive").open("wb") as alive:
        fcntl.flock(alive, fcntl.LOCK_EX)
        (root / "started").touch()
        time.sleep(60)


def _send_late(_sender: Connection, root: Path) -> None:
    _work_for_a_minute(root)


def _report_late(root: Path, _paths: Sequence[str], *, revision: Mapping[Path, bytes]) -> api.AnalysisReport:
    _work_for_a_minute(root)
    raise AssertionError(revision)


def _check_with_started_helper(root: Path) -> None:
    with repository_process._running(  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- the real helpers finish too soon to be interrupted.
        _send_late, root
    ):
        time.sleep(60)


def _check_with_base_speculation(root: Path) -> None:
    speculation = api._Speculation.start(  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- the speculation boundary has no public seam.
        root, partial(_report_late, root), {"changed.py": b""}
    )
    speculation.take({"changed.py": b""})


def _ends(alive: Path) -> bool:
    import fcntl  # ruff: ignore[import-outside-top-level] -- POSIX locks only.

    deadline = time.monotonic() + 30
    with alive.open("rb") as lock:
        while time.monotonic() < deadline:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                time.sleep(0.05)
            else:
                return True
    return False


@pytest.mark.skipif(os.name != "posix", reason="Windows has no kill that a process cannot see")
@pytest.mark.parametrize("check", [_check_with_started_helper, _check_with_base_speculation])
def test_a_helper_ends_when_its_check_is_killed(tmp_path: Path, check: Callable[[Path], None]) -> None:
    process = multiprocessing.get_context("spawn").Process(target=check, args=(tmp_path,))
    process.start()
    while not (tmp_path / "started").exists() and process.is_alive():
        time.sleep(0.05)
    process.kill()
    process.join()

    assert _ends(tmp_path / "alive")
