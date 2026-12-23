from collections.abc import Callable, Generator, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from enum import StrEnum
from functools import partial
import hashlib
import os
from pathlib import Path
import platform
import shutil
import stat
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- fixed-argument node version probe for cache key.
import sys
import threading
from typing import Final

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from sarj_standards.libs.adoption import devops, doctor
from sarj_standards.libs.adoption.lifecycle import Command, execute
from sarj_standards.libs.repository import hooks


_NPM_CI_ARGV: Final = ("npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund")
_PARALLEL_PREFIXES: Final = frozenset({("uv", "sync"), ("npm", "ci")})
_STAMP_NAME: Final = ".sarj-npm-ci-key"
_COMPLETE_MARKER: Final = ".complete"
_CACHE_SCHEMA: Final = "v1"
_KEY_PREFIX_LENGTH: Final = 24
_MAX_CACHE_ENTRIES: Final = 12
_MAX_SETUP_WORKERS: Final = 4
_WRITE_BITS: Final = stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH
_FALSY: Final = frozenset({"", "0", "false", "no", "off"})

type CommandRunner = Callable[[Iterable[Command]], int]


class _LockMode(StrEnum):
    SHARED_BLOCKING = "shared-blocking"
    EXCLUSIVE_NONBLOCKING = "exclusive-nonblocking"


class _PackageManifest(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    dependencies: Mapping[str, str] = Field(default_factory=dict)
    dev_dependencies: Mapping[str, str] = Field(default_factory=dict, alias="devDependencies")

    def required_names(self) -> tuple[str, ...]:
        return (*self.dependencies, *self.dev_dependencies)


@dataclass(frozen=True, slots=True)
class _CopyFrame:
    source: Path
    destination: Path
    is_root: bool


@dataclass(frozen=True, slots=True)
class _CacheEntryStat:
    mtime: float
    path: Path


@dataclass(frozen=True, slots=True)
class SetupPlan:
    root: Path
    commands: tuple[Command, ...]
    install_hooks: bool = True


def plan_setup(root: Path) -> SetupPlan:
    resolved = root.resolve()
    commands = (
        *devops.install_commands(resolved, doctor.authored_files(resolved)),
        *(
            Command("Python package", ("uv", "sync", "--frozen"), resolved / "packages" / name)
            for name in ("python", "sql", "iac", "standards")
        ),
        *(
            Command(label, _NPM_CI_ARGV, resolved / path)
            for label, path in (
                ("TypeScript package", "packages/typescript"),
                ("GitHub action parser", "packages/standards/src/sarj_standards/configs/action-parser"),
                ("Documentation site", "apps/docs"),
            )
        ),
    )
    return SetupPlan(resolved, install_hooks=True, commands=commands)


def apply_setup(plan: SetupPlan, *, runner: CommandRunner = execute) -> int:
    hook_status = hooks.install(plan.root) if plan.install_hooks else 0
    if hook_status:
        return hook_status
    prefix: list[Command] = []
    parallel: list[Command] = []
    suffix: list[Command] = []
    for command in plan.commands:
        if tuple(command.argv[:2]) in _PARALLEL_PREFIXES and not suffix:
            parallel.append(command)
        elif not parallel:
            prefix.append(command)
        else:
            suffix.append(command)
    if prefix:
        prefix_status = runner(prefix)
        if prefix_status:
            return prefix_status
    if parallel:
        parallel_status = _run_parallel_commands(parallel, runner)
        if parallel_status:
            return parallel_status
    return runner(suffix) if suffix else 0


def _run_parallel_commands(commands: list[Command], runner: CommandRunner) -> int:
    if len(commands) == 1:
        return _run_setup_command(commands[0], runner=runner)
    with ThreadPoolExecutor(max_workers=min(_MAX_SETUP_WORKERS, len(commands))) as pool:
        statuses = list(pool.map(partial(_run_setup_command, runner=runner), commands))
    return next((status for status in statuses if status), 0)


def _run_setup_command(command: Command, *, runner: CommandRunner) -> int:
    if tuple(command.argv) == _NPM_CI_ARGV and not command.environment and command.prepare is None:
        return _run_cached_npm_ci(command, runner)
    return runner((command,))


def _run_cached_npm_ci(command: Command, runner: CommandRunner) -> int:
    if not _cache_enabled() or (key := _npm_ci_key(command.cwd, tuple(command.argv))) is None:
        return runner((command,))
    if _is_local_node_modules_current(command.cwd, key) or _restore_from_cache(command.cwd, key):
        return 0
    status = runner((command,))
    if status != 0:
        return status
    with suppress(OSError):
        (command.cwd / "node_modules" / _STAMP_NAME).write_text(f"{key}\n", encoding="utf-8")
    _populate_cache(command.cwd, key)
    return 0


def _cache_enabled() -> bool:
    ci = os.environ.get("CI", "").strip().lower()  # ruff: ignore[banned-api] -- CI disables cross-worktree local setup cache.
    if ci not in _FALSY:
        return False
    override = os.environ.get("SARJ_SETUP_CACHE", "1").strip().lower()  # ruff: ignore[banned-api] -- explicit opt-out for local setup cache.
    if override in _FALSY:
        return False
    return not _has_npm_override_env()


def _has_npm_override_env() -> bool:
    for name, value in os.environ.items():  # ruff: ignore[banned-api] -- bypass cache when npm/Node env overrides install behavior.
        if not value:
            continue
        lower = name.lower()
        if lower == "node_env" or lower.startswith("npm_config_"):
            return True
    return False


def _npm_ci_key(cwd: Path, argv: tuple[str, ...]) -> str | None:
    try:
        lock_bytes = (cwd / "package-lock.json").read_bytes()
        manifest_bytes = (cwd / "package.json").read_bytes()
    except OSError:
        return None
    digest = hashlib.sha256()
    digest.update(f"{_CACHE_SCHEMA}\0{sys.platform}\0{platform.machine()}\0{_node_version()}\0".encode())
    digest.update("\0".join(argv).encode())
    digest.update(b"\0lock\0")
    digest.update(lock_bytes)
    digest.update(b"\0manifest\0")
    digest.update(manifest_bytes)
    return digest.hexdigest()


def _node_version() -> str:
    if (node := shutil.which("node")) is None:
        return "missing"
    try:
        completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed node version probe without shell.
            [node, "--version"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except OSError, subprocess.SubprocessError:
        return "unknown"
    return completed.stdout.strip() if completed.returncode == 0 else "unknown"


def _is_local_node_modules_current(cwd: Path, key: str) -> bool:
    node_modules = cwd / "node_modules"
    stamp = node_modules / _STAMP_NAME
    if not _is_node_modules_valid(node_modules, cwd / "package.json"):
        return False
    try:
        return stamp.read_text(encoding="utf-8").strip() == key
    except OSError, UnicodeDecodeError:
        return False


def _restore_from_cache(cwd: Path, key: str) -> bool:
    if sys.platform == "win32":
        return False
    try:
        return _restore_from_cache_posix(cwd, key)
    except OSError, UnicodeDecodeError:
        return False


def _restore_from_cache_posix(cwd: Path, key: str) -> bool:
    root = _cache_root()
    entry_name = f"{_CACHE_SCHEMA}-{key[:_KEY_PREFIX_LENGTH]}"
    entry = root / entry_name
    marker = entry / _COMPLETE_MARKER
    if not marker.is_file():
        return False
    token = f"{os.getpid()}.{threading.get_ident()}"
    staged = cwd / f".node_modules.sarj.{token}"
    backup = cwd / f".node_modules.old.{token}"
    target = cwd / "node_modules"
    with _lock_file(root / f"{entry_name}.lock", _LockMode.SHARED_BLOCKING) as acquired:
        if (
            not acquired
            or not _marker_matches(marker, key)
            or not (entry / "node_modules").is_dir()
            or not _hardlink_tree(source=entry / "node_modules", destination=staged, make_readonly=False)
        ):
            return False
        if not _is_node_modules_valid(staged, cwd / "package.json"):
            shutil.rmtree(staged, ignore_errors=True)
            return False
        try:
            _swap_directory(staged, target, backup, key)
        except OSError:
            shutil.rmtree(staged, ignore_errors=True)
            if backup.exists() and target.exists():
                shutil.rmtree(backup, ignore_errors=True)
            return False
        if backup.exists():
            shutil.rmtree(backup, ignore_errors=True)
        with suppress(OSError):
            marker.touch()
    return True


def _swap_directory(staged: Path, target: Path, backup: Path, key: str) -> None:
    (staged / _STAMP_NAME).write_text(f"{key}\n", encoding="utf-8")
    moved_existing = target.exists()
    if moved_existing:
        target.rename(backup)
    try:
        staged.rename(target)
    except OSError:
        if moved_existing and backup.exists() and not target.exists():
            with suppress(OSError):
                backup.rename(target)
        raise


def _populate_cache(cwd: Path, key: str) -> None:
    if sys.platform == "win32":
        return
    source = cwd / "node_modules"
    if not _is_node_modules_valid(source, cwd / "package.json"):
        return
    root = _cache_root()
    entry_name = f"{_CACHE_SCHEMA}-{key[:_KEY_PREFIX_LENGTH]}"
    entry = root / entry_name
    with suppress(OSError):
        with _lock_file(root / f"{entry_name}.lock", _LockMode.EXCLUSIVE_NONBLOCKING) as acquired:
            if not acquired or _marker_matches(entry / _COMPLETE_MARKER, key):
                return
            _populate_cache_locked(source, entry, key)
        _prune_cache(root)


def _populate_cache_locked(source: Path, entry: Path, key: str) -> None:
    entry.mkdir(parents=True, exist_ok=True)
    token = f"{os.getpid()}.{threading.get_ident()}"
    staged = entry / f"node_modules.tmp.{token}"
    cached_nm = entry / "node_modules"
    if cached_nm.exists():
        shutil.rmtree(cached_nm, ignore_errors=True)
    if not _hardlink_tree(
        source=source, destination=staged, skip_root_names=frozenset({_STAMP_NAME}), make_readonly=True
    ):
        return
    try:
        staged.rename(cached_nm)
        marker_tmp = entry / f".complete.tmp.{token}"
        marker_tmp.write_text(f"{key}\n", encoding="utf-8")
        marker_tmp.replace(entry / _COMPLETE_MARKER)
    except OSError:
        shutil.rmtree(staged, ignore_errors=True)
        raise


def _prune_cache(root: Path) -> None:
    completed: list[_CacheEntryStat] = []
    try:
        for child in root.iterdir():
            if not child.is_dir():
                continue
            marker = child / _COMPLETE_MARKER
            if marker.is_file():
                completed.append(_CacheEntryStat(mtime=marker.stat().st_mtime, path=child))
    except OSError:
        return
    if len(completed) <= _MAX_CACHE_ENTRIES:
        return
    completed.sort(key=lambda item: item.mtime)
    for victim in completed[: len(completed) - _MAX_CACHE_ENTRIES]:
        with _lock_file(root / f"{victim.path.name}.lock", _LockMode.EXCLUSIVE_NONBLOCKING) as acquired:
            if not acquired:
                continue
            try:
                (victim.path / _COMPLETE_MARKER).unlink(missing_ok=True)
            except OSError:
                continue
            shutil.rmtree(victim.path, ignore_errors=True)


def _is_node_modules_valid(node_modules: Path, manifest_file: Path) -> bool:
    if not (node_modules / ".package-lock.json").is_file():
        return False
    try:
        manifest = _PackageManifest.model_validate_json(manifest_file.read_text(encoding="utf-8"))
    except OSError, UnicodeDecodeError, ValidationError:
        return False
    names = manifest.required_names()
    if any(not name or ".." in name.split("/") for name in names):
        return False
    return all(node_modules.joinpath(*name.split("/")).exists() for name in names)


def _marker_matches(marker: Path, key: str) -> bool:
    try:
        return marker.is_file() and marker.read_text(encoding="utf-8").strip() == key
    except OSError, UnicodeDecodeError:
        return False


def _cache_root() -> Path:
    configured = os.environ.get("SARJ_SETUP_CACHE_DIR", "").strip()  # ruff: ignore[banned-api] -- explicit setup cache directory boundary.
    if configured:
        return Path(configured).expanduser()
    xdg = os.environ.get("XDG_CACHE_HOME", "").strip()  # ruff: ignore[banned-api] -- standard user cache directory for local setup artifacts.
    base = Path(xdg).expanduser() if xdg else Path.home() / ".cache"
    return base / "sarj" / "npm-ci-cache"


@contextmanager
def _lock_file(path: Path, mode: _LockMode) -> Generator[bool]:
    if sys.platform == "win32":
        yield False
        return
    try:
        import fcntl  # ruff: ignore[import-outside-top-level] -- fcntl is POSIX-only and unavailable on win32.
    except ImportError:
        yield False
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        flags = fcntl.LOCK_SH if mode is _LockMode.SHARED_BLOCKING else (fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            fcntl.flock(handle.fileno(), flags)
        except BlockingIOError, OSError:
            yield False
            return
        try:
            yield True
        finally:
            with suppress(OSError):
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _hardlink_tree(
    *,
    source: Path,
    destination: Path,
    skip_root_names: frozenset[str] = frozenset(),
    make_readonly: bool,
) -> bool:
    try:
        copied = _copy_hardlinked_tree(
            source=source, destination=destination, skip_root_names=skip_root_names, make_readonly=make_readonly
        )
    except OSError:
        shutil.rmtree(destination, ignore_errors=True)
        return False
    if not copied:
        shutil.rmtree(destination, ignore_errors=True)
    return copied


def _copy_hardlinked_tree(
    *,
    source: Path,
    destination: Path,
    skip_root_names: frozenset[str],
    make_readonly: bool,
) -> bool:
    destination.mkdir(parents=True, exist_ok=False)
    stack: list[_CopyFrame] = [_CopyFrame(source=source, destination=destination, is_root=True)]
    while stack:
        frame = stack.pop()
        with os.scandir(frame.source) as entries:
            for entry in entries:
                if frame.is_root and entry.name in skip_root_names:
                    continue
                if not _copy_entry(
                    entry,
                    frame.destination / entry.name,
                    is_root=frame.is_root,
                    stack=stack,
                    make_readonly=make_readonly,
                ):
                    return False
    return True


def _copy_entry(
    entry: os.DirEntry[str],
    dst_path: Path,
    *,
    is_root: bool,
    stack: list[_CopyFrame],
    make_readonly: bool,
) -> bool:
    src_path = Path(entry.path)
    if entry.is_symlink():
        target = src_path.readlink()
        if target.is_absolute():
            return False
        dst_path.symlink_to(target)
        return True
    if entry.is_dir(follow_symlinks=False):
        dst_path.mkdir()
        stack.append(_CopyFrame(source=src_path, destination=dst_path, is_root=False))
        return True
    if is_root and entry.name == ".package-lock.json":
        shutil.copy2(src_path, dst_path)
        return True
    os.link(src_path, dst_path)
    if make_readonly:
        mode = stat.S_IMODE(dst_path.stat().st_mode)
        if mode & _WRITE_BITS:
            dst_path.chmod(mode & ~_WRITE_BITS)
    return True
