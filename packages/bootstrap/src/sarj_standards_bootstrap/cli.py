from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import platform as platform_module
import re
import secrets
import shutil
import signal
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- Windows cannot replace the current process; cold cache provisioning runs fixed uv argv.
import sys
import time
import tomllib
from typing import TYPE_CHECKING, Final, NoReturn, Self, TypeIs

from sarj_standards_bootstrap.admission import JSON_PARSER, QueueFullError, check_slot
from sarj_standards_bootstrap.edited_files import EditedFilesCheck, EditedFilesError
from sarj_standards_bootstrap.leftovers import RUN_MARKER, end_workers_without_a_check
from sarj_standards_bootstrap.out_of_memory import out_of_memory_kills, repeat_note
from sarj_standards_bootstrap.stopped_commit import tell_the_other_hook_jobs


if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence


MANIFEST_NAME: Final = ".sarj-standards.toml"
SUPPORTED_MANIFEST_SCHEMAS: Final = frozenset({3, 4})
TOOL_PYTHON: Final = "3.15.3"
_PYTHON315_BUNDLE: Final = (8, 40, 0)
_PYTHON_DOWNLOADS: Final = "https://raw.githubusercontent.com/astral-sh/uv/5fa93ac02c84eea0a6dd6eb672562b94d79a75a6/crates/uv-python-managed/download-metadata.json"
_VERSION: Final = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\Z")
_QUEUE_FULL_EXIT: Final = 75
_MISSING_TOOLS_EXIT: Final = 69
_REFUSED_INPUT_EXIT: Final = 2
_SIGNAL_EXIT_BASE: Final = 128
_OWN_INTERRUPT_SECONDS: Final = 5
_INTERRUPT_POLL_SECONDS: Final = 0.5
_KILLED_EXITS: Final = frozenset({134, 137, 139, 143})
REPEAT_AFTER_SECONDS: Final = 10
_TOOLS_ONLY: Final = "--tools-only"
_STAGED: Final = "--staged"
_WHOLE_COMMIT_OPTIONS: Final = frozenset({_STAGED, "--fix", "--trust-repository-code"})
_TOOL_CHECK_STOP_SECONDS: Final = 2
_CACHE_SCHEMA: Final = 1
_FIRST_FREE_DESCRIPTOR: Final = 3
_READY_STAMP: Final = ".sarj-ready.json"
_ENV_KEY_DIGEST_CHARS: Final = 12
_MAX_CACHED_ENVS: Final = 4
_TOUCH_INTERVAL_SECONDS: Final = 3600
_PRUNE_GRACE_SECONDS: Final = 3600
_CACHE_POLICY_ENV_VARS: Final = (
    "PIP_EXTRA_INDEX_URL",
    "PIP_INDEX_URL",
    "UV_CACHE_DIR",
    "UV_DEFAULT_INDEX",
    "UV_EXCLUDE_NEWER",
    "UV_EXTRA_INDEX_URL",
    "UV_FIND_LINKS",
    "UV_INDEX",
    "UV_INDEX_URL",
    "UV_NO_INDEX",
    "UV_PRERELEASE",
    "UV_PYTHON_INSTALL_DIR",
    "UV_PYTHON_PREFERENCE",
    "UV_RESOLUTION",
)


class BootstrapError(ValueError):  # sarj-noqa: SARJ542 -- Preserve the bootstrap CLI failure protocol.
    pass


class MissingToolsError(Exception):  # sarj-noqa: SARJ542 -- Leaves the queue wait from inside its polling callback.
    pass


@dataclass(frozen=True, slots=True)
class ParsedArguments:
    root: Path | None
    forwarded: tuple[str, ...]


def explicit_root(arguments: Sequence[str], *, cwd: Path) -> ParsedArguments:
    root: Path | None = None
    forwarded: list[str] = []
    index = 0
    while index < len(arguments):  # sarj-noqa: SARJ533 -- Resolve the checkout before loading its pinned CLI.
        argument = arguments[index]
        if argument == "--":
            forwarded.extend(arguments[index:])
            break
        if argument == "--root":
            if root is not None:
                message = "--root may be specified only once"
                raise BootstrapError(message)
            index += 1
            if index >= len(arguments):
                message = "--root requires a directory"
                raise BootstrapError(message)
            root = (cwd / arguments[index]).resolve()
        elif argument.startswith("--root="):
            if root is not None:
                message = "--root may be specified only once"
                raise BootstrapError(message)
            value = argument.partition("=")[2]
            if not value:
                message = "--root requires a directory"
                raise BootstrapError(message)
            root = (cwd / value).resolve()
        else:
            forwarded.append(argument)
        index += 1
    return ParsedArguments(root, tuple(forwarded))


def find_root(start: Path) -> Path:
    current = start.resolve()
    for candidate in (current, *current.parents):
        if (candidate / MANIFEST_NAME).is_file():
            return candidate
    message = f"no {MANIFEST_NAME} found at or above {current}"
    raise BootstrapError(message)


def table(value: object) -> Mapping[str, object]:
    if not _is_object_mapping(value):
        message = f"{MANIFEST_NAME} must contain a TOML table"
        raise BootstrapError(message)
    entries: dict[str, object] = {}
    for key, item in value.items():
        if isinstance(key, str):
            entries[key] = item  # ruff: ignore[manual-dict-comprehension] — pyright needs explicit narrowing.
    return entries


def _is_object_mapping(value: object) -> TypeIs[dict[object, object]]:
    return isinstance(value, dict)


def bundle(root: Path) -> str:
    manifest = root / MANIFEST_NAME
    try:
        with manifest.open("rb") as stream:
            document: object = tomllib.load(stream)
    except FileNotFoundError as exc:
        message = f"{manifest} does not exist"
        raise BootstrapError(message) from exc
    except OSError as exc:
        message = f"cannot read {manifest}: {exc}"
        raise BootstrapError(message) from exc
    except tomllib.TOMLDecodeError as exc:
        message = f"{manifest} is not valid TOML: {exc}"
        raise BootstrapError(message) from exc
    data = table(document)
    schema = data.get("schema")
    if schema not in SUPPORTED_MANIFEST_SCHEMAS:
        supported = ", ".join(str(value) for value in sorted(SUPPORTED_MANIFEST_SCHEMAS))
        message = f"{manifest} schema must be one of {supported}; got {schema!r}"
        raise BootstrapError(message)
    selected_bundle = data.get("bundle")
    if not isinstance(selected_bundle, str) or _VERSION.fullmatch(selected_bundle) is None:
        message = f"{manifest} bundle must be one exact canonical X.Y.Z release"
        raise BootstrapError(message)
    return selected_bundle


def _python_version(selected_bundle: str) -> str:
    return TOOL_PYTHON if tuple(int(part) for part in selected_bundle.split(".")) >= _PYTHON315_BUNDLE else "3.14"


def command(uvx: str, root: Path, selected_bundle: str, arguments: Sequence[str]) -> tuple[str, ...]:
    return (
        uvx,
        "--no-config",
        "--isolated",
        "--python",
        _python_version(selected_bundle),
        "--from",
        f"code-standards=={selected_bundle}",
        "code-standards",
        "--root",
        str(root),
        *arguments,
    )


def execute(exact_command: Sequence[str], environment: Mapping[str, str], *, platform: str = os.name) -> NoReturn:
    arguments = tuple(exact_command)
    if platform == "nt":
        completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed argv; no consumer shell.
            arguments,
            env=environment,
            check=False,
            shell=False,
        )
        raise SystemExit(completed.returncode)
    os.execvpe(  # ruff: ignore[start-process-with-no-shell] -- POSIX replacement preserves signals and exit status.
        arguments[0],
        arguments,
        dict(environment),
    )


class _SignalRelay:
    def __init__(self) -> None:
        self._process: subprocess.Popen[bytes] | None = None
        self._waiting: list[int] = []
        self._interrupt_at: float | None = None
        self.sent: set[int] = set()

    def __call__(self, number: int, _frame: object) -> None:
        if self._process is None:
            self._waiting.append(number)
            return
        self.sent.add(number)
        if number == signal.SIGINT:
            if self._interrupt_at is None:
                self._interrupt_at = time.monotonic() + _OWN_INTERRUPT_SECONDS
            return
        self._process.send_signal(number)

    def attach(self, process: subprocess.Popen[bytes]) -> None:
        self._process = process
        for number in (*self._waiting, *self.sent):
            self(number, None)

    def pause(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while not self.sent and time.monotonic() < end:
            time.sleep(min(seconds, _INTERRUPT_POLL_SECONDS))

    def wait(self, process: subprocess.Popen[bytes]) -> int:
        while True:
            try:
                return process.wait(timeout=_INTERRUPT_POLL_SECONDS)
            except subprocess.TimeoutExpired:
                if self._interrupt_at is not None and time.monotonic() >= self._interrupt_at:
                    self._interrupt_at = None
                    process.send_signal(signal.SIGINT)


@dataclass(frozen=True, slots=True)
class _CheckAttempt:
    status: int
    run: str


def supervise(
    exact_command: Sequence[str],
    environment: Mapping[str, str],
    *,
    note_before_repeat: str | None = None,
    trusted: bool = False,
) -> NoReturn:
    if os.name != "posix":
        execute(exact_command, environment)
    relay = _SignalRelay()
    for number in (signal.SIGHUP, signal.SIGINT, signal.SIGQUIT, signal.SIGTERM, signal.SIGALRM):
        if signal.getsignal(number) is not signal.SIG_IGN:
            signal.signal(number, relay)
    signal.signal(signal.SIGCHLD, signal.SIG_DFL)
    kills_before = out_of_memory_kills() if note_before_repeat is not None else None
    attempt = _run_once(exact_command, environment, relay)
    if kills_before is not None and _ended_by(attempt.status) == signal.SIGKILL and not relay.sent:
        kills_after = out_of_memory_kills()
        if kills_after is not None and kills_after > kills_before:
            sys.stderr.write(
                "The machine ran out of memory and the check was killed before it finished, so your code is not judged "
                f"yet. {note_before_repeat}\n"
            )
            sys.stderr.flush()
            relay.pause(REPEAT_AFTER_SECONDS)
            if relay.sent:
                _end_by(next(iter(relay.sent)))
            attempt = _run_once(exact_command, environment, relay, retry_of=attempt.run if trusted else "")
    _exit_like(attempt.status, relay)


def _run_once(
    exact_command: Sequence[str], environment: Mapping[str, str], relay: _SignalRelay, *, retry_of: str = ""
) -> _CheckAttempt:
    run = secrets.token_hex(8)
    process = subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed argv; no consumer shell.
        tuple(exact_command),
        env={**environment, RUN_MARKER: run, "SARJ_STANDARDS_RETRY_OF": retry_of},
        close_fds=False,
        restore_signals=False,
    )
    relay.attach(process)
    status = relay.wait(process)
    if _ended_by(status) is not None:
        end_workers_without_a_check(run)
    return _CheckAttempt(status, run)


def _ended_by(status: int) -> int | None:
    if status < 0:
        return -status
    return status - _SIGNAL_EXIT_BASE if status in _KILLED_EXITS else None


def _end_by(number: int) -> NoReturn:
    signal.signal(number, signal.SIG_DFL)
    os.kill(os.getpid(), number)
    raise SystemExit(_SIGNAL_EXIT_BASE + number)


def _exit_like(status: int, relay: _SignalRelay) -> NoReturn:
    if (ended_by := _ended_by(status)) is None:
        raise SystemExit(status)
    if ended_by not in relay.sent:
        cause = "Often the machine ran out of memory. " if ended_by in {signal.SIGKILL, signal.SIGTERM} else ""
        sys.stderr.write(
            f"Not checked: the check was killed by {signal.Signals(ended_by).name} before it finished, so your code was "
            f"not judged and the output above is incomplete. {cause}Run the same command again.\n"
        )
        raise SystemExit(_SIGNAL_EXIT_BASE + ended_by)
    if status >= 0:
        raise SystemExit(status)
    _end_by(ended_by)


def run(arguments: Sequence[str], *, cwd: Path) -> NoReturn:
    parsed = explicit_root(arguments, cwd=cwd)
    explicit = parsed.root
    if explicit is not None:
        if not explicit.is_dir():
            message = f"--root {explicit} is not a directory"
            raise BootstrapError(message)
        root = explicit
    else:
        root = find_root(cwd)
    selected_bundle = bundle(root)
    if (uvx := shutil.which("uvx")) is None:
        message = "uvx is required; install uv and retry"
        raise BootstrapError(message)
    environment = os.environ.copy()  # ruff: ignore[banned-api] -- inherit registry, certificate, cache, proxy, and offline policy.
    environment.pop("SARJ_STANDARDS_RETRY_OF", None)
    if tuple(int(part) for part in selected_bundle.split(".")) >= _PYTHON315_BUNDLE:
        environment.setdefault("UV_PYTHON_DOWNLOADS_JSON_URL", _PYTHON_DOWNLOADS)
    exact_command = _cached_command(uvx, root, selected_bundle, parsed.forwarded, environment) or command(
        uvx, root, selected_bundle, parsed.forwarded
    )
    options = parsed.forwarded[: parsed.forwarded.index("--")] if "--" in parsed.forwarded else parsed.forwarded
    queued = parsed.forwarded[:1] == ("check",) and {"-h", "--help", _TOOLS_ONLY}.isdisjoint(options)
    launch = exact_command[: len(exact_command) - len(parsed.forwarded)]
    try:
        if queued:
            _run_after_waiting(
                root,
                launch,
                exact_command,
                parsed.forwarded[1:],
                environment,
                trusted="--trust-repository-code" in options,
            )
        execute(exact_command, environment)
    except MissingToolsError, EditedFilesError:
        if _STAGED in options:
            tell_the_other_hook_jobs(root, environment)
        raise
    except QueueFullError:
        raise
    except (OSError, ValueError) as exc:
        message = f"could not execute Standards {selected_bundle}: {exc}"
        raise BootstrapError(message) from exc


def _run_after_waiting(
    root: Path,
    launch: Sequence[str],
    exact_command: Sequence[str],
    options: Sequence[str],
    environment: dict[str, str],
    *,
    trusted: bool,
) -> NoReturn:
    with (
        _ToolCheck((*launch, "check", _TOOLS_ONLY, *options), environment.copy()) as tool_check,
        EditedFilesCheck(root, environment) as edited_files,
        check_slot(
            environment,
            while_waiting=_both(tool_check, edited_files) if checks_whole_commit(options) else tool_check,
            request="\0".join((str(root), str(Path.cwd()), *options)),
        ),
    ):
        tool_check.stop()
        edited_files.stop()
        supervise(
            exact_command,
            environment,
            note_before_repeat=repeat_note(options),
            trusted=trusted,
        )


def checks_whole_commit(options: Sequence[str]) -> bool:
    return _STAGED in options and _WHOLE_COMMIT_OPTIONS.issuperset(options)


def _both(first: Callable[[], None], second: Callable[[], None]) -> Callable[[], None]:
    def poll() -> None:
        first()
        second()

    return poll


class _ToolCheck:
    def __init__(self, command: Sequence[str], environment: Mapping[str, str]) -> None:
        self._command = tuple(command)
        self._environment = environment
        self._process: subprocess.Popen[bytes] | None = None
        self._finished = False

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_error: object) -> None:
        self.stop()

    def stop(self) -> None:
        self._finished = True
        if self._process is None or self._process.poll() is not None:
            return
        self._process.terminate()
        try:
            self._process.wait(timeout=_TOOL_CHECK_STOP_SECONDS)
        except subprocess.TimeoutExpired:
            self._process.kill()
            self._process.wait()

    def __call__(self) -> None:
        if self._finished:
            return
        if self._process is None:
            self._start()
            return
        if (status := self._process.poll()) is None:
            return
        self._finished = True
        if status == _MISSING_TOOLS_EXIT:
            _, message = self._process.communicate()
            raise MissingToolsError(message.decode("utf-8", errors="replace"))

    def _start(self) -> None:
        try:
            self._process = subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true] -- the same fixed argv as the check itself.
                self._command,
                env=self._environment,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
        except OSError, ValueError:
            self._finished = True


@dataclass(frozen=True, slots=True)
class _CachedEnvEntry:
    mtime: float
    path: Path


def _cached_command(
    uvx: str,
    root: Path,
    selected_bundle: str,
    arguments: Sequence[str],
    environment: dict[str, str],
) -> tuple[str, ...] | None:
    if not _cache_enabled(environment):
        return None
    python_version = _python_version(selected_bundle)
    env_dir = _cache_root(environment) / _env_key(selected_bundle, python_version, environment)
    uv = _sibling_uv(uvx)
    if uv is None and not env_dir.is_dir():
        return None
    _keep_env_until_this_process_ends(env_dir)
    executable = _verified_cached_executable(env_dir, selected_bundle, python_version)
    if executable is not None:
        _touch_stamp(env_dir)
    elif (
        uv is None or (executable := _provision_env(uv, env_dir, selected_bundle, python_version, environment)) is None
    ):
        return None
    _prepend_bin_to_path(executable.parent, environment)
    return (str(executable), "--root", str(root), *arguments)


def _cache_enabled(environment: Mapping[str, str]) -> bool:
    return os.name == "posix" and environment.get("UV_NO_CACHE", "").strip().lower() not in {"1", "true", "yes", "on"}


def _cache_root(environment: Mapping[str, str]) -> Path:
    cache = Path(environment.get("XDG_CACHE_HOME", ""))
    if not cache.is_absolute():
        cache = Path.home() / ".cache"
    return (cache / "sarj" / "standards-envs").resolve()


def _machine_tag() -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", platform_module.machine() or "unknown")


def _env_key(selected_bundle: str, python_version: str, environment: Mapping[str, str]) -> str:
    policy = tuple((name, environment[name]) for name in _CACHE_POLICY_ENV_VARS if name in environment)
    digest = hashlib.sha256(json.dumps(policy).encode("utf-8")).hexdigest()[:_ENV_KEY_DIGEST_CHARS]
    return f"v{_CACHE_SCHEMA}-{selected_bundle}-py{python_version}-{sys.platform}-{_machine_tag()}-{digest}"


def _has_pinned_dist_info(env_dir: Path, selected_bundle: str) -> bool:
    dist_info = f"code_standards-{selected_bundle}.dist-info"
    return any(
        (site / dist_info / "METADATA").is_file() and not (site / dist_info).is_symlink()
        for site in env_dir.glob("lib/python*/site-packages")
    )


def _verified_cached_executable(env_dir: Path, selected_bundle: str, python_version: str) -> Path | None:
    if env_dir.is_symlink() or not env_dir.is_dir():
        return None
    stamp = env_dir / _READY_STAMP
    if stamp.is_symlink() or not stamp.is_file():
        return None
    try:
        metadata = JSON_PARSER(stamp.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    if not _stamp_matches(metadata, selected_bundle, python_version):
        return None
    executable = env_dir / "bin" / "code-standards"
    if executable.is_symlink() or not executable.is_file() or not os.access(executable, os.X_OK):
        return None
    return executable if _has_pinned_dist_info(env_dir, selected_bundle) else None


def _stamp_matches(metadata: object, selected_bundle: str, python_version: str) -> bool:
    if not _is_object_mapping(metadata):
        return False
    expected: dict[object, object] = {
        "schema": _CACHE_SCHEMA,
        "bundle": selected_bundle,
        "python": python_version,
        "platform": sys.platform,
        "machine": _machine_tag(),
    }
    return all(metadata.get(key) == value for key, value in expected.items())


def _touch_stamp(env_dir: Path) -> None:
    stamp = env_dir / _READY_STAMP
    try:
        if time.time() - stamp.stat().st_mtime >= _TOUCH_INTERVAL_SECONDS:
            os.utime(stamp, None)
    except OSError:
        pass


def _open_in_use_lock(env_dir: Path) -> int:
    return os.open(env_dir.with_name(f"{env_dir.name}.in-use.lock"), os.O_RDONLY | os.O_CREAT, 0o644)


def _keep_env_until_this_process_ends(env_dir: Path) -> None:
    import fcntl  # ruff: ignore[import-outside-top-level] -- POSIX cache locking only.

    try:
        env_dir.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fcntl.flock(_clear_of_standard_streams(_open_in_use_lock(env_dir)), fcntl.LOCK_SH)
    except OSError:
        pass


def _clear_of_standard_streams(opened: int) -> int:
    import fcntl  # ruff: ignore[import-outside-top-level] -- POSIX cache locking only.

    try:
        return fcntl.fcntl(opened, fcntl.F_DUPFD, _FIRST_FREE_DESCRIPTOR)
    finally:
        os.close(opened)


def _sibling_uv(uvx: str) -> Path | None:
    candidate = Path(uvx).with_name("uv")
    return candidate if candidate.is_file() and os.access(candidate, os.X_OK) else None


def _provision_env(
    uv: Path,
    env_dir: Path,
    selected_bundle: str,
    python_version: str,
    environment: Mapping[str, str],
) -> Path | None:
    try:
        return _install_env(uv, env_dir, selected_bundle, python_version, environment)
    except OSError, subprocess.SubprocessError:
        return None


def _install_env(
    uv: Path,
    env_dir: Path,
    selected_bundle: str,
    python_version: str,
    environment: Mapping[str, str],
) -> Path | None:
    import fcntl  # ruff: ignore[import-outside-top-level] -- POSIX cache locking only.

    cache_root = env_dir.parent
    cache_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (cache_root / f"{env_dir.name}.lock").open("a+", encoding="utf-8") as lock_handle:
        fcntl.flock(lock_handle, fcntl.LOCK_EX)
        if (existing := _verified_cached_executable(env_dir, selected_bundle, python_version)) is not None:
            return existing
        shutil.rmtree(env_dir, ignore_errors=True)
        try:
            executable = _build_env(uv, env_dir, selected_bundle, python_version, environment)
        except OSError, subprocess.SubprocessError:
            shutil.rmtree(env_dir, ignore_errors=True)
            raise
        if executable is None:
            shutil.rmtree(env_dir, ignore_errors=True)
        else:
            _prune_old_envs(cache_root, env_dir)
        return executable


def _build_env(
    uv: Path,
    env_dir: Path,
    selected_bundle: str,
    python_version: str,
    environment: Mapping[str, str],
) -> Path | None:
    subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed uv argv; no consumer shell.
        (str(uv), "venv", "--no-config", "--python", python_version, "--clear", str(env_dir)),
        env=environment,
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        shell=False,
    )
    subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed uv argv; no consumer shell.
        (
            str(uv),
            "pip",
            "install",
            "--no-config",
            "--python",
            str(env_dir / "bin" / "python"),
            f"code-standards=={selected_bundle}",
        ),
        env=environment,
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        shell=False,
    )
    executable = env_dir / "bin" / "code-standards"
    if (
        executable.is_symlink()
        or not executable.is_file()
        or not os.access(executable, os.X_OK)
        or not _has_pinned_dist_info(env_dir, selected_bundle)
    ):
        return None
    _write_stamp(env_dir, selected_bundle, python_version)
    return executable


def _write_stamp(env_dir: Path, selected_bundle: str, python_version: str) -> None:
    payload = json.dumps(
        {
            "schema": _CACHE_SCHEMA,
            "bundle": selected_bundle,
            "python": python_version,
            "platform": sys.platform,
            "machine": _machine_tag(),
        }
    )
    temporary = env_dir / f".sarj-ready-{os.getpid()}-{secrets.token_hex(6)}.tmp"
    try:
        temporary.write_text(payload, encoding="utf-8")
        temporary.replace(env_dir / _READY_STAMP)
    except OSError:
        temporary.unlink(missing_ok=True)
        raise


def _prune_old_envs(cache_root: Path, active: Path) -> None:
    now = time.time()
    entries: list[_CachedEnvEntry] = []
    try:
        candidates = tuple(cache_root.iterdir())
    except OSError:
        return
    for entry in candidates:
        if entry == active or entry.is_symlink() or not entry.is_dir() or not entry.name.startswith("v"):
            continue
        stamp = entry / _READY_STAMP
        try:
            mtime = stamp.stat().st_mtime if stamp.is_file() else entry.stat().st_mtime
        except OSError:
            continue
        entries.append(_CachedEnvEntry(mtime, entry))
    entries.sort(key=lambda item: item.mtime, reverse=True)
    for item in entries[max(0, _MAX_CACHED_ENVS - 1) :]:
        if now - item.mtime < _PRUNE_GRACE_SECONDS:
            continue
        try:
            _remove_unlocked_env(cache_root, item.path)
        except OSError:
            continue


def _remove_unlocked_env(cache_root: Path, entry: Path) -> None:
    import fcntl  # ruff: ignore[import-outside-top-level] -- POSIX cache pruning only.

    lock_path = cache_root / f"{entry.name}.lock"
    with lock_path.open("a+", encoding="utf-8") as install, os.fdopen(_open_in_use_lock(entry)) as in_use:
        try:
            fcntl.flock(install, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(in_use, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        shutil.rmtree(entry, ignore_errors=True)


def _prepend_bin_to_path(bin_dir: Path, environment: dict[str, str]) -> None:
    prefix = str(bin_dir)
    current = environment.get("PATH", "")
    environment["PATH"] = f"{prefix}{os.pathsep}{current}" if current else prefix


def main(argv: Sequence[str] | None = None) -> int:
    try:
        run(sys.argv[1:] if argv is None else argv, cwd=Path.cwd())  # sarj-noqa: SARJ533 -- pinned CLI forwarding
    except BootstrapError as exc:
        sys.stderr.write(f"code-standards bootstrap: {exc}\n")
        return 2
    except QueueFullError as exc:
        kept = " Within an hour, the time it waited still counts." if exc.wait_is_kept else ""
        sys.stderr.write(
            "Not checked: the check queue was full, so your code was not judged. "
            f"Run the same command again.{kept} ({exc})\n"
        )
        return _QUEUE_FULL_EXIT
    except MissingToolsError as exc:
        sys.stderr.write(str(exc))
        return _MISSING_TOOLS_EXIT
    except EditedFilesError as exc:
        sys.stderr.write(str(exc))
        return _REFUSED_INPUT_EXIT
    except KeyboardInterrupt:
        return 130
