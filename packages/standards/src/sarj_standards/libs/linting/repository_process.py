from contextlib import contextmanager, nullcontext, suppress
from contextvars import ContextVar
from dataclasses import dataclass
import multiprocessing
from pathlib import Path
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- only names the errors of read-only Git queries.
from typing import TYPE_CHECKING, Final

from .process import raise_if_cancelled


if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from multiprocessing.connection import Connection

    from sarj_standards.libs.diagnostics import ToolReport


_CONTRACT_PATH: Final = ".sarj-terraform-guards.json"
_CANCELLATION_POLL_SECONDS: Final = 0.1
_PROVEN: Final = "proven"


@dataclass(frozen=True, slots=True)
class _StartedChecks:
    root: Path
    repository: Callable[[], object]
    guards: Callable[[], object] | None


_STARTED: ContextVar[_StartedChecks | None] = ContextVar("started_staged_checks", default=None)


@contextmanager
def started(root: Path) -> Generator[None]:
    has_guards = (root / _CONTRACT_PATH).is_file()
    with (
        _running(_send_report, root) as repository,
        _running(_send_guard_proof, root) if has_guards else nullcontext() as guards,
        _STARTED.set(_StartedChecks(root, repository, guards)),
    ):
        yield


@contextmanager
def _running(send: Callable[[Connection, Path], None], root: Path) -> Generator[Callable[[], object]]:
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(target=send, args=(sender, root), daemon=True)
    process.start()
    sender.close()

    ready: Callable[[], object] = receiver.recv

    def receive() -> object:
        while not receiver.poll(_CANCELLATION_POLL_SECONDS):
            raise_if_cancelled(None)
        return ready()

    try:
        with receiver:
            yield receive
    finally:
        process.terminate()


def staged_analysis(root: Path) -> Callable[[], ToolReport | None]:
    early = _STARTED.get()

    def analyze() -> ToolReport | None:
        if early is not None and early.root == root:
            from sarj_standards.libs.diagnostics import ToolReport  # ruff: ignore[import-outside-top-level] -- defer diagnostics import until an early repository result is collected.

            try:
                report = early.repository()
            except EOFError, OSError:
                report = None
            if isinstance(report, ToolReport):
                return report
        return _analyze(root)

    return analyze


def with_started_checks[T](analyze: Callable[[], T]) -> Callable[[], T]:
    early = _STARTED.get()

    def analyze_with_started_checks() -> T:
        with _STARTED.set(early):
            return analyze()

    return analyze_with_started_checks


def has_guard_proof(root: Path) -> bool:
    early = _STARTED.get()
    if early is None or early.root != root or early.guards is None:
        return False
    try:
        return early.guards() == _PROVEN
    except EOFError, OSError:
        return False


def _analyze(root: Path) -> ToolReport | None:
    from .repo_standards import analyze  # ruff: ignore[import-outside-top-level] -- the started process normally loads the repository package instead.

    return analyze(root, staged=True)


def _send_report(sender: Connection, root: Path) -> None:
    sender.send(_analyze(root))


def _send_guard_proof(sender: Connection, root: Path) -> None:
    from .iac_guard_contracts import CoreIAC  # ruff: ignore[import-outside-top-level] -- load guard proof machinery only inside the spawned child process.

    with suppress(OSError, ValueError, TypeError, subprocess.SubprocessError):
        CoreIAC(root, staged=True).prepare()
        sender.send(_PROVEN)
