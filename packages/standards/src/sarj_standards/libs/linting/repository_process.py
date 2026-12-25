from collections.abc import Callable, Generator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import multiprocessing
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Final

from sarj_standards.libs.diagnostics import ToolReport

from .process import raise_if_cancelled


_CANCELLATION_POLL_SECONDS: Final = 0.1


@dataclass(frozen=True, slots=True)
class _RepositoryProcess:
    root: Path
    receive: Callable[[], object]


_STARTED: ContextVar[_RepositoryProcess | None] = ContextVar("started_repository_process", default=None)


@contextmanager
def started(root: Path) -> Generator[None]:
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(target=_send_report, args=(sender, root), daemon=True)
    process.start()
    sender.close()

    ready: Callable[[], object] = receiver.recv

    def receive() -> object:
        while not receiver.poll(_CANCELLATION_POLL_SECONDS):
            raise_if_cancelled(None)
        return ready()

    token = _STARTED.set(_RepositoryProcess(root, receive))
    try:
        with receiver:
            yield
    finally:
        _STARTED.reset(token)
        process.terminate()


def staged_analysis(root: Path) -> Callable[[], ToolReport | None]:
    early = _STARTED.get()

    def analyze() -> ToolReport | None:
        if early is not None and early.root == root:
            try:
                report = early.receive()
            except EOFError, OSError:
                report = None
            if isinstance(report, ToolReport):
                return report
        return _analyze(root)

    return analyze


def _analyze(root: Path) -> ToolReport | None:
    from .repo_standards import analyze  # ruff: ignore[import-outside-top-level] -- the started process normally loads the repository package instead.

    return analyze(root, staged=True)


def _send_report(sender: Connection, root: Path) -> None:
    sender.send(_analyze(root))
