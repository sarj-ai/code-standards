from __future__ import annotations

from datetime import timedelta
from functools import lru_cache
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import stat
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- fixed-argument git and Lefthook calls are required.
import sys
import tempfile
from types import MappingProxyType
from typing import TYPE_CHECKING, Final

from sarj_standards.libs.adoption import hooks as adoption_hooks, transaction
from sarj_standards.libs.json_boundary import parse_json
from sarj_standards.libs.typed_containers import is_object_mapping


if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from importlib.metadata import Distribution


distribution: Callable[[str], Distribution] | None = None


_DIGEST_DISK_CACHE_SCHEMA: Final = 1
_DIGEST_DISK_CACHE_NAME: Final = "durable-binary-digests-v1.json"
_DIGEST_DISK_CACHE_MAX_ENTRIES: Final = 16
_DIGEST_DISK_CACHE_ENABLED = True
_DIGEST_DISK_CACHE_PATH: Path | None = None


_VERSION: Final = "2.3.2"
_CORE_HOOKS: Final = ("pre-commit", "pre-push", "commit-msg")
_LFS_POST_HOOKS: Final = ("post-checkout", "post-commit", "post-merge")
_DISCOVERY_TIMEOUT: Final = timedelta(seconds=5)
_ARCHITECTURES: Final = MappingProxyType({"aarch64": "arm64", "amd64": "x86_64"})
_EXPORT_ASSIGNMENT_PARTS: Final = 2
_UVX_PATH_MARKER: Final = "# sarj-standards: uvx-path"
_EMPTY_INDEX_MARKER: Final = "# sarj-standards: empty-index gate"
_PRECOMMIT_CALL: Final = 'call_lefthook run "pre-commit" --no-auto-install --no-stage-fixed "$@"'


def install(root: Path) -> int:
    if not any((root / name).is_file() for name in ("lefthook.yml", "lefthook.yaml")):
        msg = f"no Lefthook configuration found in {root}"
        raise ValueError(msg)
    binary = _binary("lefthook")
    uvx = shutil.which(
        "uvx",
        path=os.environ.get("PATH", ""),  # ruff: ignore[banned-api] — capture install-time path for GUI Git clients.
    )
    if uvx is None:
        msg = "uvx is required by the managed repository hook command"
        raise OSError(msg)
    native_binary = _native_binary()
    durable_binary = _hook_path(root, "pre-commit").parent / f".sarj-lefthook{native_binary.suffix}"
    hook_transaction = capture_transaction(root)
    try:
        _install_managed_hooks(root, binary, native_binary, durable_binary, Path(uvx))
    except BaseException as exc:
        if (rollback_error := hook_transaction.rollback().render()) is not None:
            msg = f"hook installation failed and rollback was incomplete: {rollback_error}"
            raise OSError(msg) from exc
        raise
    return 0


def _install_managed_hooks(
    root: Path,
    binary: Path,
    native_binary: Path,
    durable_binary: Path,
    uvx: Path,
) -> None:
    subprocess.run([str(binary), "install", "-f"], cwd=root, check=True)  # ruff: ignore[subprocess-without-shell-equals-true] -- pass the fixed executable as an argv sequence with shell execution disabled.
    configured = _configured_hooks(root, binary)
    hook_paths = [path for path in _hook_paths(root) if path.name in configured]
    if hook_paths:
        transaction.atomic_write_bytes(
            durable_binary.parent,
            durable_binary,
            native_binary.read_bytes(),
            mode=stat.S_IMODE(native_binary.stat(follow_symlinks=False).st_mode),
        )
        marker = f"export LEFTHOOK_BIN={shlex.quote(durable_binary.as_posix())}"
        uvx_path = f'export PATH={shlex.quote(uvx.parent.as_posix())}:"$PATH" {_UVX_PATH_MARKER}'
        for hook_path in hook_paths:
            lines = [
                line
                for line in hook_path.read_text(encoding="utf-8").splitlines()
                if "LEFTHOOK_BIN=" not in line and _UVX_PATH_MARKER not in line
            ]
            lines.insert(1, marker)
            lines.insert(2, uvx_path)
            contents = "\n".join(lines) + "\n"
            contents = _harden_managed_call(contents, hook_type=hook_path.name)
            if hook_path.name == "pre-commit":
                contents = _harden_precommit_entry(contents, root)
            transaction.atomic_write_text(hook_path.parent, hook_path, contents)
    subprocess.run([str(binary), "validate"], cwd=root, check=True)  # ruff: ignore[subprocess-without-shell-equals-true] -- pass the fixed executable as an argv sequence with shell execution disabled.
    subprocess.run([str(binary), "check-install"], cwd=root, check=True)  # ruff: ignore[subprocess-without-shell-equals-true] -- pass the fixed executable as an argv sequence with shell execution disabled.


def _configured_hooks(root: Path, binary: Path) -> frozenset[str]:
    completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- pass the fixed executable as an argv sequence with shell execution disabled.
        [str(binary), "dump", "--format", "json"],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
        timeout=_DISCOVERY_TIMEOUT.total_seconds(),
    )
    configuration = parse_json(completed.stdout)
    if not is_object_mapping(configuration):
        msg = "Lefthook resolved configuration must be a JSON object"
        raise ValueError(msg)
    configured = frozenset(name for name in configuration if isinstance(name, str))
    return configured.difference(_LFS_POST_HOOKS) if configuration.get("remotes") else configured


def _harden_precommit_entry(contents: str, root: Path) -> str:
    expected = empty_index_gate(root) + _PRECOMMIT_CALL
    if contents.count(_EMPTY_INDEX_MARKER) == 1 and expected in contents:
        return contents
    if _EMPTY_INDEX_MARKER in contents or contents.count(_PRECOMMIT_CALL) != 1:
        msg = "installed Lefthook hook has no unique pre-commit entry point"
        raise OSError(msg)
    return contents.replace(_PRECOMMIT_CALL, expected, 1)


def managed_hook_call(hook_type: str) -> str:
    if hook_type == "pre-commit":
        return _PRECOMMIT_CALL
    return f'call_lefthook run "{hook_type}" --no-auto-install "$@"'


def _harden_managed_call(contents: str, *, hook_type: str) -> str:
    expected = managed_hook_call(hook_type)
    candidates: tuple[str, ...] = (f'call_lefthook run "{hook_type}" "$@"',)
    if hook_type == "pre-commit":
        candidates += ('call_lefthook run "pre-commit" --no-auto-install "$@"',)
    if sum(contents.count(call) for call in (expected, *candidates)) != 1:
        msg = f"installed Lefthook hook has no unique {hook_type} entry point"
        raise OSError(msg)
    if expected in contents:
        return contents
    if (matched := next((call for call in candidates if call in contents), None)) is None:
        msg = f"installed Lefthook hook has no unique {hook_type} entry point"
        raise OSError(msg)
    return contents.replace(matched, expected, 1)


def capture_transaction(root: Path) -> transaction.FileTransaction:
    hooks_dir = _hook_path(root, "pre-commit").parent
    transaction.validate_targets(hooks_dir, _hook_transaction_targets(hooks_dir, frozenset()))
    configured = _configured_hooks(root, _binary("lefthook"))
    paths = _hook_transaction_targets(hooks_dir, configured)
    transaction.validate_targets(hooks_dir, paths)
    return transaction.FileTransaction.capture(hooks_dir, paths)


def _hook_transaction_targets(hooks_dir: Path, configured: frozenset[str]) -> tuple[Path, ...]:
    post_hooks = tuple(name for name in _LFS_POST_HOOKS if name in configured)
    return (
        *(hooks_dir / name for hook in _CORE_HOOKS for name in (hook, f"{hook}.legacy")),
        *(hooks_dir / name for hook in post_hooks for name in (hook, f"{hook}.legacy", f"{hook}.old")),
        hooks_dir / ".sarj-lefthook",
        hooks_dir / ".sarj-lefthook.exe",
    )


def run(argv: list[str] | None = None) -> int:
    try:
        root = Path(_git(Path.cwd(), "rev-parse", "--show-toplevel").strip())
        binary = _binary("lefthook")
        if _installed_version(binary) != _VERSION:
            sys.stderr.write(f"error: lefthook {_VERSION} is required; reinstall code-standards\n")
            return 2
        return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- pass the fixed executable as an argv sequence with shell execution disabled.
            [str(binary), *(sys.argv[1:] if argv is None else argv)],  # sarj-noqa: SARJ533 -- native hook forwarding
            cwd=root,
            check=False,
        ).returncode
    except (OSError, subprocess.SubprocessError) as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2


def is_durable_binary(path: Path) -> bool:
    try:
        expected = _native_binary()
        path_stat = path.stat(follow_symlinks=False)
        if not stat.S_ISREG(path_stat.st_mode) or not os.access(path, os.X_OK):
            return False
        expected_stat = expected.stat(follow_symlinks=False)
        if path_stat.st_size != expected_stat.st_size:
            return False
        return _sha256_with_stat(path, path_stat) == _sha256_with_stat(expected, expected_stat)
    except OSError:
        return False


def has_durable_environment(path: Path) -> bool:
    try:
        contents = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    binary_markers = tuple(re.finditer(r"(?m)^export LEFTHOOK_BIN=(?P<value>.+)$", contents))
    lines = contents.splitlines()
    path_markers = tuple(
        line for line in lines if line.endswith(f" {_UVX_PATH_MARKER}") and line.startswith("export PATH=")
    )
    if len(binary_markers) != 1 or len(path_markers) != 1:
        return False
    try:
        binary_values = shlex.split(binary_markers[0].group("value"))
        path_values = shlex.split(path_markers[0].removesuffix(f" {_UVX_PATH_MARKER}"))
    except ValueError:
        return False
    if len(binary_values) != 1 or len(path_values) != _EXPORT_ASSIGNMENT_PARTS or path_values[0] != "export":
        return False
    durable = Path(binary_values[0])
    assignment = path_values[1]
    if not assignment.startswith("PATH=") or not assignment.endswith(":$PATH"):
        return False
    return (
        durable.parent == path.parent
        and durable.name in {".sarj-lefthook", ".sarj-lefthook.exe"}
        and is_durable_binary(durable)
        and _has_managed_uvx_environment_lines(lines)
        and contents.count(managed_hook_call(path.name.removesuffix(".legacy"))) == 1
        and (path.name.removesuffix(".legacy") != "pre-commit" or _has_empty_index_gate(contents))
    )


def empty_index_gate(root: Path | None = None, *, command: str | None = None) -> str:
    selected_command = adoption_hooks.canonical_staged_command(root) if command is None else command
    return (
        f"{_EMPTY_INDEX_MARKER}\n"
        "git diff --cached --quiet --exit-code\n"
        "SARJ_STANDARDS_INDEX_STATUS=$?\n"
        'case "$SARJ_STANDARDS_INDEX_STATUS" in\n'
        f'  0) {selected_command} || exit "$?" ;;\n'
        "  1) ;;\n"
        '  *) exit "$SARJ_STANDARDS_INDEX_STATUS" ;;\n'
        "esac\n"
    )


def _has_empty_index_gate(contents: str) -> bool:
    return contents.count(_EMPTY_INDEX_MARKER) == 1 and any(
        f"{gate}{_PRECOMMIT_CALL}" in contents
        for gate in (empty_index_gate(), empty_index_gate(command=adoption_hooks.SOURCE_STAGED_COMMAND))
    )


def has_managed_uvx_environment(path: Path) -> bool:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return False
    return _has_managed_uvx_environment_lines(lines)


def _has_managed_uvx_environment_lines(lines: Sequence[str]) -> bool:
    markers = tuple(line for line in lines if line.startswith("export PATH=") and line.endswith(f" {_UVX_PATH_MARKER}"))
    if len(markers) != 1:
        return False
    try:
        values = shlex.split(markers[0].removesuffix(f" {_UVX_PATH_MARKER}"))
    except ValueError:
        return False
    if len(values) != _EXPORT_ASSIGNMENT_PARTS or values[0] != "export":
        return False
    assignment = values[1]
    if not assignment.startswith("PATH=") or not assignment.endswith(":$PATH"):
        return False
    directory = Path(assignment.removeprefix("PATH=").removesuffix(":$PATH"))
    uvx_names = ("uvx.exe",) if platform.system() == "Windows" else ("uvx",)
    return any((directory / name).is_file() and os.access(directory / name, os.X_OK) for name in uvx_names)


def _sha256(path: Path) -> bytes:
    return _sha256_with_stat(path, path.stat(follow_symlinks=False))


def _sha256_with_stat(path: Path, file_stat: os.stat_result) -> bytes:
    key = (
        str(path),
        file_stat.st_dev,
        file_stat.st_ino,
        file_stat.st_mtime_ns,
        file_stat.st_ctime_ns,
        file_stat.st_size,
    )
    return _cached_sha256(path, key)


@lru_cache(maxsize=16)
def _cached_sha256(path: Path, key: tuple[str, int, int, int, int, int]) -> bytes:
    if (disk_hit := _read_digest_disk_cache(key)) is not None:
        return disk_hit
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").digest()
    _write_digest_disk_cache(key, digest)
    return digest


def _digest_cache_path() -> Path | None:
    if not _DIGEST_DISK_CACHE_ENABLED:
        return None
    if _DIGEST_DISK_CACHE_PATH is not None:
        return _DIGEST_DISK_CACHE_PATH
    xdg = os.environ.get("XDG_CACHE_HOME", "").strip()  # ruff: ignore[banned-api] -- honor standard user cache location for read-only binary digests.
    if xdg:
        return Path(xdg) / "sarj-standards" / _DIGEST_DISK_CACHE_NAME
    try:
        return Path.home() / ".cache" / "sarj-standards" / _DIGEST_DISK_CACHE_NAME
    except RuntimeError:
        return None


def _digest_cache_key_string(key: tuple[str, int, int, int, int, int]) -> str:
    return f"{key[0]}\0{key[1]}:{key[2]}:{key[3]}:{key[4]}:{key[5]}"


def _read_digest_disk_cache(key: tuple[str, int, int, int, int, int]) -> bytes | None:
    if (cache_path := _digest_cache_path()) is None:
        return None
    try:
        payload = parse_json(cache_path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    if not is_object_mapping(payload) or payload.get("schemaVersion") != _DIGEST_DISK_CACHE_SCHEMA:
        return None
    entries = payload.get("entries")
    if not is_object_mapping(entries):
        return None
    raw_hex = entries.get(_digest_cache_key_string(key))
    if not isinstance(raw_hex, str):
        return None
    try:
        return bytes.fromhex(raw_hex)
    except ValueError:
        return None


def _write_digest_disk_cache(key: tuple[str, int, int, int, int, int], digest: bytes) -> None:
    if (cache_path := _digest_cache_path()) is None:
        return
    entries: dict[str, str] = {}
    try:
        payload = parse_json(cache_path.read_text(encoding="utf-8"))
        if (
            is_object_mapping(payload)
            and payload.get("schemaVersion") == _DIGEST_DISK_CACHE_SCHEMA
            and is_object_mapping(raw_entries := payload.get("entries"))
        ):
            entries = {k: v for k, v in raw_entries.items() if isinstance(k, str) and isinstance(v, str)}
    except OSError, ValueError:
        pass
    cache_key = _digest_cache_key_string(key)
    entries.pop(cache_key, None)
    entries[cache_key] = digest.hex()
    while len(entries) > _DIGEST_DISK_CACHE_MAX_ENTRIES:
        entries.pop(next(iter(entries)), None)
    serialized = json.dumps({"schemaVersion": _DIGEST_DISK_CACHE_SCHEMA, "entries": entries}, separators=(",", ":"))
    tmp_path: Path | None = None
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            prefix=".durable-binary-digests-",
            suffix=".tmp",
            dir=cache_path.parent,
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(serialized)
        tmp_path.replace(cache_path)
    except OSError:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


def _binary(name: str) -> Path:
    executable = shutil.which(name, path=str(Path(sys.executable).parent))
    if executable is None:
        msg = f"{name} is missing from the code-standards environment"
        raise OSError(msg)
    return Path(executable)


def _native_binary() -> Path:
    system = platform.system().lower()
    machine = platform.machine().lower()
    architecture = _ARCHITECTURES.get(machine, machine)
    suffix = ".exe" if system == "windows" else ""
    relative_binary = f"bin/lefthook-{system}-{architecture}/lefthook{suffix}"
    if distribution is None:
        spec = importlib.util.find_spec("lefthook")
        if spec is not None and spec.submodule_search_locations:
            for location in spec.submodule_search_locations:
                candidate = Path(location) / relative_binary
                if candidate.is_file():
                    return candidate
    from importlib.metadata import (  # ruff: ignore[import-outside-top-level] -- defer importlib.metadata off doctor startup paths.
        PackageNotFoundError,
        distribution as metadata_distribution,
    )

    lookup = metadata_distribution if distribution is None else distribution
    try:
        installed = lookup("lefthook")
    except PackageNotFoundError as exc:
        msg = "native Lefthook distribution is missing from the code-standards environment"
        raise OSError(msg) from exc
    binary = Path(str(installed.locate_file(f"lefthook/{relative_binary}")))
    if not binary.is_file():
        msg = f"native Lefthook binary is missing from the code-standards environment: {binary}"
        raise OSError(msg)
    return binary


def _hook_paths(root: Path) -> list[Path]:
    return [path for hook_name in (*_CORE_HOOKS, *_LFS_POST_HOOKS) if (path := _hook_path(root, hook_name)).is_file()]


def _hook_path(root: Path, hook_name: str) -> Path:
    path = Path(_git(root, "rev-parse", "--git-path", f"hooks/{hook_name}").strip())
    return path if path.is_absolute() else root / path


def _installed_version(binary: Path) -> str | None:
    if not binary.is_file():
        return None
    completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- pass the fixed executable as an argv sequence with shell execution disabled.
        [str(binary), "version"], check=False, capture_output=True, text=True
    )
    return completed.stdout.strip().removeprefix("› ") if completed.returncode == 0 else None


def _git(root: Path, *args: str) -> str:
    executable = shutil.which("git")
    if executable is None:
        msg = "git is required to manage repository hooks"
        raise OSError(msg)
    return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- pass the fixed executable as an argv sequence with shell execution disabled.
        [executable, *args],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
        timeout=_DISCOVERY_TIMEOUT.total_seconds(),
    ).stdout
