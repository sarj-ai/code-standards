from __future__ import annotations

from contextlib import ExitStack, contextmanager, suppress
import os
import time
from typing import TYPE_CHECKING

import pytest

from sarj_standards_bootstrap.admission import QueueFullError, check_slot
from sarj_standards_bootstrap.kept_wait import KEPT_FOR_SECONDS, MAX_KEPT_WAIT_SECONDS, keep_wait, take_wait


if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from pathlib import Path


if TYPE_CHECKING or os.name == "posix":
    import fcntl


pytestmark = pytest.mark.skipif(os.name != "posix", reason="Windows has no check queue")
_REQUEST = "/work/one\0--staged"


def _environment(directory: Path, *, wait_seconds: float = 0) -> dict[str, str]:
    return {
        "SARJ_LOCAL_CHECK_JOBS": "1",
        "SARJ_LOCAL_CHECK_STATE_DIR": str(directory),
        "SARJ_LOCAL_CHECK_WAIT_SECONDS": str(wait_seconds),
    }


@contextmanager
def _lock(path: Path) -> Generator[None]:
    with path.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def _records(directory: Path) -> list[Path]:
    return list(directory.glob("waited-*"))


def _queue_position(directory: Path, request: str) -> str:
    with (
        _lock(directory / "slot-0.lock"),
        pytest.raises(QueueFullError) as stopped,
        check_slot(_environment(directory), request=request),
    ):
        pytest.fail("An occupied slot must not admit a check")
    return str(stopped.value).rpartition("queue position ")[2].rstrip(")")


@contextmanager
def _others_waiting(directory: Path, *ages: float) -> Generator[None]:
    with ExitStack() as stack:
        for number, age in enumerate(ages):
            queued_at = time.time_ns() - int(age * 1_000_000_000)
            stack.enter_context(_lock(directory / f"wait-{queued_at:020d}-{number:016x}.lock"))
        yield


def test_a_repeated_request_is_queued_by_the_time_it_already_waited(tmp_path: Path) -> None:
    with _others_waiting(tmp_path, 5000, 3000, 1000, 10):
        assert _queue_position(tmp_path, _REQUEST) == "5"
        assert keep_wait(tmp_path, _REQUEST, 3600)
        assert _queue_position(tmp_path, _REQUEST) == "2"


@pytest.mark.parametrize(
    "other",
    [pytest.param("/work/two\0--staged", id="other-worktree"), pytest.param("/work/one\0src", id="other-check")],
)
def test_another_request_gets_nothing_from_the_wait(tmp_path: Path, other: str) -> None:
    assert keep_wait(tmp_path, _REQUEST, 3600)
    with _others_waiting(tmp_path, 1000):
        assert _queue_position(tmp_path, other) == "2"
        assert _queue_position(tmp_path, _REQUEST) == "1"


def test_waits_add_up_over_several_full_queues(tmp_path: Path) -> None:
    assert keep_wait(tmp_path, _REQUEST, 100)
    with (
        _lock(tmp_path / "slot-0.lock"),
        pytest.raises(QueueFullError) as stopped,
        check_slot(_environment(tmp_path, wait_seconds=1.2), request=_REQUEST),
    ):
        pytest.fail("An occupied slot must not admit a check")
    assert stopped.value.wait_is_kept
    assert 101 <= take_wait(tmp_path, _REQUEST) < 110


def test_polling_without_waiting_earns_no_place(tmp_path: Path) -> None:
    for _ in range(3):
        _queue_position(tmp_path, _REQUEST)
    assert not _records(tmp_path)


def test_a_wait_counts_for_one_request_only(tmp_path: Path) -> None:
    assert keep_wait(tmp_path, _REQUEST, 3600)
    assert take_wait(tmp_path, _REQUEST) == 3600
    assert take_wait(tmp_path, _REQUEST) == 0


def test_an_admitted_check_keeps_nothing_even_when_it_fails(tmp_path: Path) -> None:
    assert keep_wait(tmp_path, _REQUEST, 3600)
    message = "the check itself failed"
    with pytest.raises(RuntimeError, match=message), check_slot(_environment(tmp_path), request=_REQUEST):
        raise RuntimeError(message)
    assert not _records(tmp_path)


def _stop_the_wait() -> None:
    message = "a staged file was edited"
    raise ValueError(message)


def _interrupt_the_wait() -> None:
    raise KeyboardInterrupt


@pytest.mark.parametrize(
    ("stop", "kept"),
    [pytest.param(_stop_the_wait, True, id="refused-input"), pytest.param(_interrupt_the_wait, False, id="cancelled")],
)
def test_a_wait_that_ends_early_is_kept_unless_the_author_cancelled_it(
    tmp_path: Path, stop: Callable[[], None], *, kept: bool
) -> None:
    assert keep_wait(tmp_path, _REQUEST, 100)
    with (
        _lock(tmp_path / "slot-0.lock"),
        suppress(ValueError, KeyboardInterrupt),
        check_slot(_environment(tmp_path, wait_seconds=60), while_waiting=stop, request=_REQUEST),
    ):
        pytest.fail("An occupied slot must not admit a check")
    assert bool(_records(tmp_path)) is kept
    assert not list(tmp_path.glob("wait-*"))


@pytest.mark.parametrize("content", ["", "soon", "nan", "inf", "-5"])
def test_a_damaged_record_counts_as_no_wait(tmp_path: Path, content: str) -> None:
    assert keep_wait(tmp_path, _REQUEST, 3600)
    (record,) = _records(tmp_path)
    record.write_text(content, encoding="utf-8")
    assert take_wait(tmp_path, _REQUEST) == 0


def test_a_huge_record_is_capped(tmp_path: Path) -> None:
    assert keep_wait(tmp_path, _REQUEST, 1e30)
    assert take_wait(tmp_path, _REQUEST) == MAX_KEPT_WAIT_SECONDS


@pytest.mark.parametrize("shift", [-KEPT_FOR_SECONDS - 60, 600], ids=["old", "future"])
def test_a_record_outside_its_hour_counts_as_no_wait_and_is_removed(tmp_path: Path, shift: int) -> None:
    assert keep_wait(tmp_path, _REQUEST, 3600)
    (record,) = _records(tmp_path)
    moment = time.time() + shift
    os.utime(record, (moment, moment))
    assert keep_wait(tmp_path, "/work/two\0--staged", 60)
    assert record not in _records(tmp_path)
    assert take_wait(tmp_path, _REQUEST) == 0


def test_a_record_that_cannot_be_written_is_not_promised(tmp_path: Path) -> None:
    assert not keep_wait(tmp_path / "missing", _REQUEST, 3600)
