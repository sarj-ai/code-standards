from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import secrets
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- inspect only the caller's parent chain.
import sys
import time
from typing import TYPE_CHECKING, Final

from sarj_standards_bootstrap.kept_wait import keep_wait, take_wait


if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Generator, Sequence
    from typing import TextIO


MAX_SLOTS: Final = 64
MAX_DEFAULT_SLOTS: Final = 4
CPUS_PER_SLOT: Final = 8
MEMORY_GIB_PER_SLOT: Final = 12
_BYTES_PER_GIB: Final = 1_073_741_824
_BYTES_PER_KIB: Final = 1024
_BYTES_PER_MIB: Final = 1024 * 1024
_NS_PER_SECOND: Final = 1_000_000_000
HEAVY_SLOT_PREFIX: Final = "slot-"
FAST_SLOT_PREFIX: Final = "fast-slot-"
BURST_SLOT_PREFIX: Final = "burst-slot-"
_REUSABLE_PREFIXES: Final = (HEAVY_SLOT_PREFIX, FAST_SLOT_PREFIX, BURST_SLOT_PREFIX)
_GIT_OPTIONS_WITH_VALUE: Final = frozenset(
    {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env", "--super-prefix"}
)
FIRST_REPORT_SECONDS: Final = 15
MAX_REPORT_SECONDS: Final = 300
BURST_SETTLE_SECONDS: Final = 20.0
BURST_MIN_AVAILABLE_MIB: Final = 4096
PRESSURE_DIRECTORY: Final = Path("/proc/pressure")
LEASE_ENV: Final = "SARJ_LOCAL_CHECK_LEASE"
JSON_PARSER: Callable[[str], dict[str, object] | list[object] | str | int | float | bool | None] = json.loads


class QueueFullError(TimeoutError):
    wait_is_kept: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class PressureLimit:
    resource: str
    kind: str
    avg60: float
    avg10: float


PRESSURE_LIMITS: Final[tuple[PressureLimit, ...]] = (
    PressureLimit(resource="cpu", kind="some", avg60=25.0, avg10=35.0),
    PressureLimit(resource="io", kind="full", avg60=10.0, avg10=15.0),
    PressureLimit(resource="memory", kind="full", avg60=5.0, avg10=10.0),
)


@dataclass(frozen=True, slots=True)
class _Capacity:
    regular: int
    fast: int
    burst: int


@dataclass(frozen=True, slots=True, kw_only=True)
class _Process:
    parent: int
    arguments: tuple[str, ...]


@dataclass(slots=True)
class Wait:
    started: float
    timeout: float
    next_report: float = 0
    earlier: float = 0
    description: str | None = None
    position: int | None = None

    def total(self) -> float:
        return self.earlier + time.monotonic() - self.started


@contextmanager
def check_slot(
    environment: dict[str, str], *, while_waiting: Callable[[], None] | None = None, request: str = ""
) -> Generator[None]:
    if os.name != "posix" or environment.get("CI", "").lower() in {"true", "1"}:
        yield
        return
    slots = int(environment.get("SARJ_LOCAL_CHECK_JOBS", str(host_default_slots())))
    timeout = float(environment.get("SARJ_LOCAL_CHECK_WAIT_SECONDS", "3600"))
    if slots < 1 or not math.isfinite(timeout) or timeout < 0:
        message = "local check slots must be positive; wait timeout must be finite and nonnegative"
        raise ValueError(message)
    cache = Path(environment.get("XDG_CACHE_HOME", ""))
    if not cache.is_absolute():
        cache = Path.home() / ".cache"
    directory = Path(environment.get("SARJ_LOCAL_CHECK_STATE_DIR", str(cache / "sarj" / "local-checks"))).resolve()
    wait = Wait(started=time.monotonic(), timeout=timeout)
    if _inherited_lease(directory, environment.get(LEASE_ENV), wait):
        yield
        return
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    fast = _hook_job()
    with _registered_waiter(directory, wait, fast=fast, request=request) as ticket_path:
        yield from _wait_for_slot(
            directory, slots, environment, wait, ticket_path, fast=fast, while_waiting=while_waiting
        )


def _wait_for_slot(
    directory: Path,
    slots: int,
    environment: dict[str, str],
    wait: Wait,
    ticket_path: Path,
    *,
    fast: bool,
    while_waiting: Callable[[], None] | None,
) -> Generator[None]:
    while True:
        with ExitStack() as stack:
            with (directory / "queue.lock").open("a+", encoding="utf-8") as registration:
                _lock_queue(registration, wait)
                policy = _capacity(directory, slots)
                position = _live_queue_position(directory, ticket_path, matcher=_is_heavy_ticket)
                wait.position = position
                handle = _claim_available_slot(
                    stack, directory, policy, wait, ticket_path=ticket_path, position=position, fast=fast
                )
                if handle is not None:
                    _activate_lease(handle, ticket_path, directory, policy.regular, environment)
            if handle is not None:
                yield
                return
        if while_waiting is not None:
            while_waiting()
        _pause(wait, f"one of {policy.regular} shared slot(s); queue position {position}")


def _claim_available_slot(
    stack: ExitStack,
    directory: Path,
    policy: _Capacity,
    wait: Wait,
    *,
    ticket_path: Path,
    position: int,
    fast: bool,
) -> TextIO | None:
    heavy_handle = _try_claim_slot(stack, directory, HEAVY_SLOT_PREFIX, policy.regular, wait) if position == 1 else None
    if heavy_handle is not None:
        return heavy_handle
    fast_handle = (
        _try_claim_slot(stack, directory, FAST_SLOT_PREFIX, policy.fast, wait)
        if fast and policy.fast > 0 and _live_queue_position(directory, ticket_path, matcher=_is_fast_ticket) == 1
        else None
    )
    if fast_handle is not None:
        return fast_handle
    if position == 1 and policy.burst > 0 and _burst_headroom_allows(directory):
        return _try_claim_slot(stack, directory, BURST_SLOT_PREFIX, policy.burst, wait)
    return None


def _try_claim_slot(
    stack: ExitStack,
    directory: Path,
    prefix: str,
    capacity: int,
    wait: Wait,
) -> TextIO | None:
    import fcntl  # ruff: ignore[import-outside-top-level] -- POSIX admission path only.

    if _occupied_slots(directory, prefix) >= capacity:
        return None
    for slot in range(capacity):
        if wait.timeout > 0 and time.monotonic() - wait.started >= wait.timeout:
            _pause(wait, "shared slot")
        handle = stack.enter_context((directory / f"{prefix}{slot}.lock").open("a+", encoding="utf-8"))
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            continue
        return handle
    return None


def _activate_lease(
    handle: TextIO,
    ticket_path: Path,
    directory: Path,
    capacity: int,
    environment: dict[str, str],
) -> None:
    import fcntl  # ruff: ignore[import-outside-top-level] -- POSIX admission path only.

    marker = json.dumps({"path": str(Path(handle.name)), "pid": os.getpid(), "token": secrets.token_hex(16)})
    handle.seek(0)
    handle.truncate()
    handle.write(marker)
    handle.flush()
    ticket_path.unlink(missing_ok=True)
    environment["SARJ_LOCAL_CHECK_JOBS"] = str(capacity)
    environment[LEASE_ENV] = marker
    environment["SARJ_LOCAL_CHECK_STATE_DIR"] = str(directory)
    flags = fcntl.fcntl(handle, fcntl.F_GETFD)
    fcntl.fcntl(handle, fcntl.F_SETFD, flags & ~fcntl.FD_CLOEXEC)


def _pause(wait: Wait, description: str) -> None:
    now = time.monotonic()
    wait.description = description
    if now >= wait.next_report:
        sys.stderr.write(f"Local checks: waiting for {description} ({now - wait.started:.2f}s elapsed).\n")
        sys.stderr.flush()
        wait.next_report = now + _doubling_report_delay(now - wait.started)
    remaining = wait.timeout - (now - wait.started)
    if remaining <= 0:
        position = f"; last queue position {wait.position}" if wait.position and "position" not in description else ""
        message = (
            f"local checks: no shared slot became free within {wait.timeout:g}s (waiting for {description}{position})"
        )
        raise QueueFullError(message)
    time.sleep(min(0.25, remaining))


def _doubling_report_delay(elapsed: float) -> float:
    return min(MAX_REPORT_SECONDS, max(FIRST_REPORT_SECONDS, elapsed))


def _lock_queue(registration: TextIO, wait: Wait) -> None:
    import fcntl  # ruff: ignore[import-outside-top-level] -- POSIX admission path only.

    while True:
        if wait.timeout > 0 and time.monotonic() - wait.started >= wait.timeout:
            _pause(wait, wait.description or "admission metadata lock")
        try:
            fcntl.flock(registration, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            _pause(wait, "admission metadata lock")
        else:
            return


@contextmanager
def _registered_waiter(directory: Path, wait: Wait, *, fast: bool = False, request: str = "") -> Generator[Path]:
    import fcntl  # ruff: ignore[import-outside-top-level] -- POSIX admission path only.

    fast_suffix = "-fast" if fast else ""
    arrived_at = time.time_ns()
    with ExitStack() as stack:
        with (directory / "queue.lock").open("a+", encoding="utf-8") as registration:
            _lock_queue(registration, wait)
            wait.earlier = take_wait(directory, request)
            queued_at = arrived_at - int(wait.earlier * _NS_PER_SECOND)
            path = directory / f"wait-{queued_at:020d}-{secrets.token_hex(8)}{fast_suffix}.lock"
            handle = stack.enter_context(path.open("x", encoding="utf-8"))
            stack.callback(path.unlink, missing_ok=True)
            fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield path
        except Exception as exc:
            if path.exists() and keep_wait(directory, request, wait.total()) and isinstance(exc, QueueFullError):
                exc.wait_is_kept = True
            raise


def default_slots(cpus: int, memory_bytes: int) -> int:
    return max(1, min(MAX_DEFAULT_SLOTS, cpus // CPUS_PER_SLOT, memory_bytes // _BYTES_PER_GIB // MEMORY_GIB_PER_SLOT))


def host_default_slots() -> int:
    cpus = (len(os.sched_getaffinity(0)) if sys.platform == "linux" else os.cpu_count()) or 1
    return default_slots(cpus, os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE"))


def _capacity(directory: Path, slots: int) -> _Capacity:
    policy = directory / "capacity.json"
    try:
        value = JSON_PARSER(policy.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return _Capacity(regular=slots, fast=0, burst=0)
    entries = value if isinstance(value, dict) else {}
    regular = entries.get("slots")
    if isinstance(regular, bool) or not isinstance(regular, int) or not 1 <= regular <= MAX_SLOTS:
        message = f"capacity.json must contain an integer slots value from 1 to {MAX_SLOTS}."
        raise ValueError(message)
    fast = entries.get("fast_slots", 0)
    if isinstance(fast, bool) or not isinstance(fast, int) or not 0 <= fast <= MAX_SLOTS:
        message = f"capacity.json fast_slots must be an integer from 0 to {MAX_SLOTS}."
        raise ValueError(message)
    burst = entries.get("burst_slots", 0)
    if isinstance(burst, bool) or not isinstance(burst, int) or not 0 <= burst <= MAX_SLOTS:
        message = f"capacity.json burst_slots must be an integer from 0 to {MAX_SLOTS}."
        raise ValueError(message)
    return _Capacity(regular=regular, fast=fast, burst=burst)


def _burst_headroom_allows(directory: Path) -> bool:
    if sys.platform != "linux":
        return False
    settle_cutoff = time.time_ns() / _NS_PER_SECOND - BURST_SETTLE_SECONDS
    for path in directory.glob(f"{BURST_SLOT_PREFIX}*.lock"):
        with suppress(OSError):
            if path.stat().st_mtime > settle_cutoff:
                return False
    try:
        available = _available_memory_bytes()
    except OSError, ValueError:
        return False
    if available is None or available < BURST_MIN_AVAILABLE_MIB * _BYTES_PER_MIB:
        return False
    return all(_pressure_within(PRESSURE_DIRECTORY / limit.resource, limit) for limit in PRESSURE_LIMITS)


def _available_memory_bytes() -> int | None:
    for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
        if line.startswith("MemAvailable:"):
            match line.split():
                case [_, raw_kib, *_] if raw_kib.isascii() and raw_kib.isdigit():
                    return int(raw_kib) * _BYTES_PER_KIB
                case _:
                    return None
    return None


def _pressure_within(path: Path, limit: PressureLimit) -> bool:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError, ValueError:
        return False
    for line in lines:
        match line.split():
            case [line_kind, raw_avg10, raw_avg60, *_] if (
                line_kind == limit.kind and raw_avg10.startswith("avg10=") and raw_avg60.startswith("avg60=")
            ):
                try:
                    avg10 = float(raw_avg10.removeprefix("avg10="))
                    avg60 = float(raw_avg60.removeprefix("avg60="))
                except ValueError:
                    return False
                return (
                    math.isfinite(avg10)
                    and math.isfinite(avg60)
                    and 0.0 <= avg60 < limit.avg60
                    and 0.0 <= avg10 < limit.avg10
                )
            case _:
                continue
    return False


def _hook_job() -> bool:
    return sys.platform == "linux" and _running_git({"commit", "push"}) is not None


def running_commit() -> int | None:
    return _running_git({"commit"})


def _running_git(subcommands: Collection[str]) -> int | None:
    pid = os.getppid()
    seen: set[int] = set()
    while pid > 1 and pid not in seen:
        seen.add(pid)
        try:
            process = _linux_process(pid) if sys.platform == "linux" else _listed_process(pid)
        except OSError, ValueError, IndexError, subprocess.SubprocessError:
            return None
        if _git_subcommand(process.arguments) in subcommands:
            return pid
        pid = process.parent
    return None


def _linux_process(pid: int) -> _Process:
    arguments = Path(f"/proc/{pid}/cmdline").read_bytes().decode(errors="replace").split("\0")
    fields = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="surrogateescape").rpartition(")")[2].split()
    return _Process(parent=int(fields[1]), arguments=tuple(arguments))


def _listed_process(pid: int) -> _Process:
    listed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed executable and numeric PID.
        ["/bin/ps", "-ww", "-o", "ppid=,args=", "-p", str(pid)],
        capture_output=True,
        text=True,
        errors="replace",
        check=True,
        timeout=5,
    )
    parent, *arguments = listed.stdout.split()
    return _Process(parent=int(parent), arguments=tuple(arguments))


def _git_subcommand(argv: Sequence[str]) -> str:
    if not argv or Path(argv[0]).name != "git":
        return ""
    words = iter(argv[1:])
    for word in words:
        if word in _GIT_OPTIONS_WITH_VALUE:
            next(words, None)
        elif not word.startswith("-"):
            return word
    return ""


def _slot_index(name: str, prefix: str) -> int | None:
    if not name.startswith(prefix) or not name.endswith(".lock"):
        return None
    raw_index = name[len(prefix) : -len(".lock")]
    return int(raw_index) if raw_index.isascii() and raw_index.isdigit() else None


def _occupied_slots(directory: Path, prefix: str) -> int:
    import fcntl  # ruff: ignore[import-outside-top-level] -- POSIX admission path only.

    occupied = 0
    for path in directory.glob(f"{prefix}*.lock"):
        if _slot_index(path.name, prefix) is None:
            continue
        with path.open("r+", encoding="utf-8") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                occupied += 1
    return occupied


def _is_heavy_ticket(name: str) -> bool:
    return "-light-" not in name


def _is_fast_ticket(name: str) -> bool:
    return _is_heavy_ticket(name) and name.endswith("-fast.lock")


def _live_queue_position(
    directory: Path,
    ticket_path: Path,
    *,
    matcher: Callable[[str], bool],
) -> int:
    position = 1
    for path in sorted(directory.glob("wait-*.lock")):
        if path.name >= ticket_path.name:
            break
        if matcher(path.name) and _ticket_is_live(path):
            position += 1
    return position


def _ticket_is_live(path: Path) -> bool:
    import fcntl  # ruff: ignore[import-outside-top-level] -- POSIX admission path only.

    try:
        handle = path.open("r+", encoding="utf-8")
    except FileNotFoundError:
        return False
    with handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        path.unlink(missing_ok=True)
    return False


def _inherited_lease(directory: Path, marker: str | None, wait: Wait) -> bool:
    if not marker:
        return False
    try:
        return _held_ancestor(directory, marker, wait)
    except OSError, ValueError, subprocess.TimeoutExpired:
        return False


def _held_ancestor(directory: Path, marker: str, wait: Wait) -> bool:
    import fcntl  # ruff: ignore[import-outside-top-level] -- called only by the POSIX reservation.

    lease = JSON_PARSER(marker)
    if not isinstance(lease, dict):
        return False
    raw_path, pid = lease.get("path"), lease.get("pid")
    if not isinstance(raw_path, str) or not isinstance(pid, int) or pid <= 1:
        return False
    path = Path(raw_path)
    if (
        path.parent != directory
        or not any(_slot_index(path.name, prefix) is not None for prefix in _REUSABLE_PREFIXES)
        or not _is_ancestor(pid)
    ):
        return False
    with (directory / "queue.lock").open("a+", encoding="utf-8") as registration:
        _lock_queue(registration, wait)
        with path.open("r+", encoding="utf-8") as handle:
            if handle.read(4096) != marker:
                return False
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            fcntl.flock(handle, fcntl.LOCK_UN)
        return False


def _is_ancestor(pid: int) -> bool:
    current = os.getppid()
    seen: set[int] = set()
    while current > 1 and current not in seen:
        if current == pid:
            return True
        seen.add(current)
        parent = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed executable and numeric PID.
            ["/bin/ps", "-o", "ppid=", "-p", str(current)], capture_output=True, text=True, check=False, timeout=5
        )
        if parent.returncode or not parent.stdout.strip().isdecimal():
            return False
        current = int(parent.stdout.strip())
    return current == pid
