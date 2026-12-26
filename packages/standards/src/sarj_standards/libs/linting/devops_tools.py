from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import StrEnum
from hashlib import sha256
from itertools import chain
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- catch bounded version-query failures.
import sys
import tempfile
import threading
import time
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, Literal

from sarj_standards._meta import CONFIGS_DIR
from sarj_standards.libs.json_boundary import parse_json, parse_json_result
from sarj_standards.libs.linting.external import DEFAULT_EXECUTOR, ProcessExecutor, ProcessOutput, process_request
from sarj_standards.libs.linting.process import ToolResolution, executor_capabilities, raise_if_cancelled
from sarj_standards.libs.result import Failure, Result, Success
from sarj_standards.libs.typed_containers import is_object_list, is_object_mapping


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import timedelta


@dataclass(frozen=True, slots=True)
class NativeTool:
    name: str
    version: str
    version_args: tuple[str, ...]
    version_pattern: str
    finding_exits: frozenset[int] = frozenset({1})
    executable: Path | None = None
    standalone_compose: bool = False
    version_stderr: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class _ManagedToolSpec:
    tool: NativeTool
    mise_ref: str


_MANAGED_TOOL_SPECS: Final = (
    _ManagedToolSpec(
        tool=NativeTool("helm", "4.3.3", ("version", "--short"), r"^v(?P<version>\d+\.\d+\.\d+)"),
        mise_ref="aqua:helm/helm",
    ),
    _ManagedToolSpec(
        tool=NativeTool("kubeconform", "0.8.0", ("-v",), r"^v?(?P<version>\d+\.\d+\.\d+)"),
        mise_ref="aqua:yannh/kubeconform",
    ),
    _ManagedToolSpec(
        tool=NativeTool("kube-linter", "0.8.3", ("version",), r"v?(?P<version>\d+\.\d+\.\d+)"),
        mise_ref="aqua:stackrox/kube-linter",
    ),
    _ManagedToolSpec(
        tool=NativeTool("shfmt", "3.15.0", ("--version",), r"^v(?P<version>\d+\.\d+\.\d+)"),
        mise_ref="aqua:mvdan/sh",
    ),
    _ManagedToolSpec(
        tool=NativeTool("shellcheck", "0.12.0", ("--version",), r"^version:[ \t]*(?P<version>\d+\.\d+\.\d+)[ \t]*\r?$"),
        mise_ref="aqua:koalaman/shellcheck",
    ),
    _ManagedToolSpec(
        tool=NativeTool("actionlint", "1.7.12", ("-version",), r"^(?P<version>\d+\.\d+\.\d+)"),
        mise_ref="aqua:rhysd/actionlint",
    ),
    _ManagedToolSpec(
        tool=NativeTool("hadolint", "2.17.0", ("--version",), r"v?(?P<version>\d+\.\d+\.\d+)"),
        mise_ref="aqua:hadolint/hadolint",
    ),
    _ManagedToolSpec(
        tool=NativeTool("jscpd", "5.4.4", ("--version",), r"^jscpd (?P<version>\d+\.\d+\.\d+)$", frozenset()),
        mise_ref="github:kucherenko/jscpd",
    ),
    _ManagedToolSpec(
        tool=NativeTool("knip", "6.58.0", ("--version",), r"^(?P<version>\d+\.\d+\.\d+)$", frozenset()),
        mise_ref="npm:knip",
    ),
    _ManagedToolSpec(
        tool=NativeTool("terraform", "1.17.3", ("version",), r"Terraform v(?P<version>\d+\.\d+\.\d+)"),
        mise_ref="aqua:hashicorp/terraform",
    ),
    _ManagedToolSpec(
        tool=NativeTool(
            "tflint",
            "0.66.0",
            ("--version", "--config", str(CONFIGS_DIR / "tflint.version.hcl")),
            r"TFLint version (?P<version>\d+\.\d+\.\d+)",
            frozenset({2}),
        ),
        mise_ref="aqua:terraform-linters/tflint",
    ),
    _ManagedToolSpec(
        tool=NativeTool(
            "docker",
            "5.8.1",
            ("compose", "version", "--format", "json"),
            r'"version"\s*:\s*"v?(?P<version>\d+\.\d+\.\d+)"',
        ),
        mise_ref="github:docker/compose",
    ),
)

TOOLS: Final = MappingProxyType({spec.tool.name: spec.tool for spec in _MANAGED_TOOL_SPECS})


_VERSION_QUERY_TIMEOUTS: Final = MappingProxyType({"knip": 15})
_MEMOIZED_TOOLS: Final = frozenset({"shfmt", "shellcheck"})


class _ToolMode(StrEnum):
    MANAGED = "managed"
    RUNTIME = "runtime"


@dataclass(frozen=True, slots=True, kw_only=True)
class _LocalToolKey:
    tool: NativeTool
    mode: _ToolMode
    cwd: Path
    root: Path
    environment: tuple[str, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class _ExecutableIdentity:
    path: Path
    device: int
    inode: int
    size: int
    modified_ns: int
    mode: int


@dataclass(frozen=True, slots=True, kw_only=True)
class _PartitionedCandidates:
    direct: tuple[str, ...]
    shims: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _NoCandidate:
    kind: Literal["missing"] = "missing"


@dataclass(frozen=True, slots=True)
class _CandidateError:
    error: OSError | NativeToolError
    kind: Literal["error"] = "error"


type _CandidateMiss = _NoCandidate | _CandidateError


@dataclass(frozen=True, slots=True, kw_only=True)
class _MiseProvenance:
    mise_identity: _ExecutableIdentity
    installation: Path


@dataclass(frozen=True, slots=True, kw_only=True)
class _Attested:
    tool: NativeTool
    identity: _ExecutableIdentity | None
    disk_identity: _ExecutableIdentity | None = None
    mise_provenance: _MiseProvenance | None = None
    candidates: tuple[tuple[str | None, _ExecutableIdentity | None], ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class _MiseInstall:
    tool: NativeTool
    owned: bool
    provenance: _MiseProvenance | None = None


@dataclass(slots=True)
class _AttestationSlot:
    lock: threading.Lock = field(default_factory=threading.Lock)
    generation: int = 0
    outcome: _Attested | Exception | None = None


_CANCELLATION_POLL_SECONDS: Final = 0.05
_LOCAL_ATTESTATIONS_LOCK: Final = threading.Lock()
_LOCAL_ATTESTATIONS: Final[dict[_LocalToolKey, _AttestationSlot]] = {}

_DISK_CACHE_SCHEMA: Final = 1
_DISK_CACHE_FILENAME: Final = "tool-attestations-v1.json"
_BINARY_VERSIONS_FILENAME: Final = "tool-binary-versions-v1.json"
_TOOLS_WITH_ONE_VERSION_PER_BINARY: Final = frozenset({"terraform", "tflint"})
_DISK_CACHE_MAX_ENTRIES: Final = 128


@dataclass(slots=True)
class _DiskCacheMirror:
    path: Path | None = None
    modified_ns: int = -1
    size: int = -1
    entries: dict[str, dict[str, object]] = field(default_factory=dict)


_DISK_CACHE_LOCK: Final = threading.Lock()
_DISK_CACHE_ENABLED: bool = True
_DISK_CACHE_PATH: Path | None = None
_DISK_CACHE_MIRROR: Final = _DiskCacheMirror()
_NATIVE_BINARY_MAGICS: Final = (
    b"\x7fELF",
    b"\xcf\xfa\xed\xfe",
    b"\xfe\xed\xfa\xcf",
    b"\xca\xfe\xba\xbe",
    b"\xce\xfa\xed\xfe",
    b"\xfe\xed\xfa\xce",
)
_RELEVANT_ENV_EXACT: Final = frozenset({"PATH", "PATHEXT", "HOME", "XDG_DATA_HOME", "XDG_CONFIG_HOME"})
_RELEVANT_ENV_PREFIXES: Final = ("MISE_", "TFLINT_", "DOCKER_", "HELM_", "NODE_", "NPM_")


class NativeToolError(ValueError):
    pass


class NativeToolMissingError(NativeToolError):
    pass


class NativeToolVersionError(NativeToolError):
    pass


class NativeToolTimeoutError(NativeToolError):
    pass


class _VersionMismatchError(NativeToolError):
    pass


class _MiseKilledError(NativeToolError):
    pass


NATIVE_TOOLS_SETUP: Final = "code-standards setup --tools-only"
MISE_REFS: Final = MappingProxyType({spec.tool.name: spec.mise_ref for spec in _MANAGED_TOOL_SPECS})


def checked_tool(
    name: str, *, root: Path, runner: ProcessExecutor = DEFAULT_EXECUTOR, expected_version: str | None = None
) -> NativeTool:
    tool = TOOLS[name]
    if expected_version is not None:
        if (
            name != "docker"
            or re.fullmatch(r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)", expected_version) is None
        ):
            message = "Only Compose accepts a consumer-specific exact semantic version"
            raise NativeToolError(message)
        tool = replace(tool, version=expected_version)
    return _installed_tool(tool, root=root, runner=runner, mode=_ToolMode.MANAGED)


def checked_runtime_tool(tool: NativeTool, *, root: Path, runner: ProcessExecutor = DEFAULT_EXECUTOR) -> NativeTool:
    return _installed_tool(tool, root=root, runner=runner, mode=_ToolMode.RUNTIME)


def _installed_tool(tool: NativeTool, *, root: Path, runner: ProcessExecutor, mode: _ToolMode) -> NativeTool:
    if runner is not DEFAULT_EXECUTOR:
        return _resolved_tool(tool, root=root, runner=runner, mode=mode).tool
    bound = _version_query_seconds(tool)
    deadline = time.monotonic() + bound
    cwd = Path.cwd()
    if tool.name not in _MEMOIZED_TOOLS:
        return _resolve_with_disk_cache(
            tool, root=root, cwd=cwd, runner=runner, mode=mode, bound=bound, deadline=deadline
        )
    return _memoized_installed_tool(tool, root=root, cwd=cwd, runner=runner, mode=mode, bound=bound, deadline=deadline)


def _memoized_installed_tool(
    tool: NativeTool,
    *,
    root: Path,
    cwd: Path,
    runner: ProcessExecutor,
    mode: _ToolMode,
    bound: float,
    deadline: float,
) -> NativeTool:
    key = _LocalToolKey(
        tool=tool,
        mode=mode,
        cwd=cwd,
        root=root,
        environment=tuple(chain.from_iterable(os.environ.items())),  # ruff: ignore[banned-api] -- resolution and the inherited probe environment both read it.
    )
    with _LOCAL_ATTESTATIONS_LOCK:
        slot = _LOCAL_ATTESTATIONS.setdefault(key, _AttestationSlot())
    seen = slot.generation
    acquired = False
    try:
        while not acquired:
            acquired = slot.lock.acquire(timeout=max(0.0, min(_CANCELLATION_POLL_SECONDS, deadline - time.monotonic())))
            _raise_if_abandoned(tool, bound=bound, deadline=deadline)
        waited = slot.generation != seen
        match slot.outcome:
            case Exception() as failure if waited:
                raise failure
            case _Attested() as attested if _unchanged(attested):
                _raise_if_abandoned(tool, bound=bound, deadline=deadline)
                return attested.tool
            case _Attested(identity=None):
                pass
            case _:
                return _populate_slot(
                    slot, tool, root=root, cwd=cwd, runner=runner, mode=mode, bound=bound, deadline=deadline
                )
    finally:
        if acquired:
            slot.lock.release()
    _raise_if_abandoned(tool, bound=bound, deadline=deadline)
    return _resolve_with_disk_cache(tool, root=root, cwd=cwd, runner=runner, mode=mode, bound=bound, deadline=deadline)


def _populate_slot(
    slot: _AttestationSlot,
    tool: NativeTool,
    *,
    root: Path,
    cwd: Path,
    runner: ProcessExecutor,
    mode: _ToolMode,
    bound: float,
    deadline: float,
) -> NativeTool:
    _raise_if_abandoned(tool, bound=bound, deadline=deadline)
    if (
        cached := _maybe_lookup_disk_cache(tool, root=root, cwd=cwd, mode=mode, bound=bound, deadline=deadline)
    ) is not None:
        return cached
    try:
        attested = _resolved_tool(tool, root=root, runner=runner, mode=mode)
    except Exception as error:
        slot.outcome = error
        slot.generation += 1
        raise
    slot.outcome = attested
    slot.generation += 1
    _maybe_store_disk_cache(tool, attested, root=root, cwd=cwd, mode=mode)
    return attested.tool


def _resolve_with_disk_cache(
    tool: NativeTool,
    *,
    root: Path,
    cwd: Path,
    runner: ProcessExecutor,
    mode: _ToolMode,
    bound: float,
    deadline: float,
) -> NativeTool:
    if (
        cached := _maybe_lookup_disk_cache(tool, root=root, cwd=cwd, mode=mode, bound=bound, deadline=deadline)
    ) is not None:
        return cached
    attested = _resolved_tool(tool, root=root, runner=runner, mode=mode)
    _maybe_store_disk_cache(tool, attested, root=root, cwd=cwd, mode=mode)
    return attested.tool


def _maybe_lookup_disk_cache(
    tool: NativeTool, *, root: Path, cwd: Path, mode: _ToolMode, bound: float, deadline: float
) -> NativeTool | None:
    if mode is not _ToolMode.MANAGED or not _DISK_CACHE_ENABLED:
        return None
    return _lookup_disk_cache(tool, root=root, cwd=cwd, bound=bound, deadline=deadline)


def _maybe_store_disk_cache(tool: NativeTool, attested: _Attested, *, root: Path, cwd: Path, mode: _ToolMode) -> None:
    if mode is _ToolMode.MANAGED and _DISK_CACHE_ENABLED:
        _store_disk_cache(tool, attested, root=root, cwd=cwd)


def _raise_if_abandoned(tool: NativeTool, *, bound: float, deadline: float) -> None:
    raise_if_cancelled(None)
    if time.monotonic() >= deadline:
        msg = f"{tool.name} query timed out after {bound} seconds"
        raise NativeToolTimeoutError(msg)


def _unchanged(attested: _Attested) -> bool:
    try:
        return attested.identity is not None and _executable_identity(attested.tool.executable) == attested.identity
    except OSError:
        return False


def _executable_identity(executable: Path | None) -> _ExecutableIdentity | None:
    if executable is None:
        return None
    path = executable.resolve(strict=True)
    status = path.stat()
    return _ExecutableIdentity(
        path=path,
        device=status.st_dev,
        inode=status.st_ino,
        size=status.st_size,
        modified_ns=status.st_mtime_ns,
        mode=status.st_mode,
    )


def _lookup_disk_cache(tool: NativeTool, *, root: Path, cwd: Path, bound: float, deadline: float) -> NativeTool | None:
    _raise_if_abandoned(tool, bound=bound, deadline=deadline)
    if (cache_path := _disk_cache_file()) is None:
        return None
    cache_key = _disk_cache_key(tool, root=root, cwd=cwd)
    with _DISK_CACHE_LOCK:
        entry = _read_disk_cache_entries(cache_path).get(cache_key)
    if entry is None:
        return None
    expected_identity = _identity_from_dict(entry.get("identity"))
    standalone_compose = entry.get("standaloneCompose")
    if expected_identity is None or expected_identity.inode == 0 or not isinstance(standalone_compose, bool):
        return None
    if not _candidates_match(entry.get("candidates"), _candidate_snapshot(tool.name)):
        return None
    try:
        current_identity = _executable_identity(expected_identity.path)
    except OSError:
        return None
    if current_identity != expected_identity or not os.access(expected_identity.path, os.X_OK):
        return None
    if not _mise_provenance_matches(entry.get("mise"), expected_identity.path):
        return None
    _raise_if_abandoned(tool, bound=bound, deadline=deadline)
    return replace(tool, executable=expected_identity.path, standalone_compose=standalone_compose)


def _store_disk_cache(tool: NativeTool, attested: _Attested, *, root: Path, cwd: Path) -> None:
    disk_identity = attested.disk_identity
    if disk_identity is None or disk_identity.inode == 0 or not stat.S_ISREG(disk_identity.mode):
        return
    if tool.name == "docker" and not attested.tool.standalone_compose:
        return
    if (cache_path := _disk_cache_file()) is None:
        return
    cache_key = _disk_cache_key(tool, root=root, cwd=cwd)
    entry: dict[str, object] = {
        "standaloneCompose": attested.tool.standalone_compose,
        "identity": _identity_to_dict(disk_identity),
        "mise": (
            None
            if attested.mise_provenance is None
            else {
                "miseIdentity": _identity_to_dict(attested.mise_provenance.mise_identity),
                "installation": str(attested.mise_provenance.installation),
            }
        ),
        "candidates": [
            {"path": cand_path, "identity": _identity_to_dict(cand_id)} for cand_path, cand_id in attested.candidates
        ],
    }
    _write_disk_cache_entry(cache_path, cache_key, entry)


def _write_disk_cache_entry(cache_path: Path, cache_key: str, entry: dict[str, object]) -> None:
    with _DISK_CACHE_LOCK:
        entries = _read_disk_cache_entries(cache_path)
        entries.pop(cache_key, None)
        entries[cache_key] = entry
        while len(entries) > _DISK_CACHE_MAX_ENTRIES:
            entries.pop(next(iter(entries)), None)
        serialized = json.dumps({"schemaVersion": _DISK_CACHE_SCHEMA, "entries": entries}, separators=(",", ":"))
        tmp_path: Path | None = None
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                "w",
                encoding="utf-8",
                prefix=".tool-attestations-",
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


def _candidates_match(recorded: object, current: tuple[tuple[str | None, _ExecutableIdentity | None], ...]) -> bool:
    if not is_object_list(recorded) or len(recorded) != len(current):
        return False
    for item, (cand_path, cand_id) in zip(recorded, current, strict=True):
        if not is_object_mapping(item):
            return False
        if item.get("path") != cand_path:
            return False
        if _identity_from_dict(item.get("identity")) != cand_id:
            return False
    return True


def _mise_provenance_matches(recorded: object, executable: Path) -> bool:
    if recorded is None:
        return True
    if not is_object_mapping(recorded):
        return False
    expected_mise = _identity_from_dict(recorded.get("miseIdentity"))
    installation_raw = recorded.get("installation")
    if expected_mise is None or not isinstance(installation_raw, str):
        return False
    if (mise := shutil.which("mise")) is None:
        return False
    try:
        if _executable_identity(Path(mise)) != expected_mise:
            return False
        installation = Path(installation_raw).resolve(strict=True)
    except OSError:
        return False
    return installation == Path(installation_raw) and executable.is_relative_to(installation)


def _candidate_snapshot(tool_name: str) -> tuple[tuple[str | None, _ExecutableIdentity | None], ...]:
    adjacent = shutil.which(tool_name, path=str(Path(sys.executable).parent))
    return _snapshot_candidate_paths((adjacent, shutil.which(tool_name)))


def _snapshot_candidate_paths(
    candidates: tuple[str | None, ...],
) -> tuple[tuple[str | None, _ExecutableIdentity | None], ...]:
    snapshot: list[tuple[str | None, _ExecutableIdentity | None]] = []
    for candidate in candidates:
        if candidate is None:
            snapshot.append((None, None))
            continue
        try:
            identity = _executable_identity(Path(candidate))
        except OSError:
            identity = None
        snapshot.append((candidate, identity))
    return tuple(snapshot)


def _identity_to_dict(identity: _ExecutableIdentity | None) -> dict[str, str | int] | None:
    if identity is None:
        return None
    return {
        "path": str(identity.path),
        "device": identity.device,
        "inode": identity.inode,
        "size": identity.size,
        "modifiedNs": identity.modified_ns,
        "mode": identity.mode,
    }


def _identity_from_dict(raw: object) -> _ExecutableIdentity | None:
    if not is_object_mapping(raw):
        return None
    path = raw.get("path")
    if not isinstance(path, str):
        return None
    numeric = tuple(raw.get(key) for key in ("device", "inode", "size", "modifiedNs", "mode"))
    if not all(type(value) is int for value in numeric):
        return None
    device, inode, size, modified_ns, mode = (value for value in numeric if type(value) is int)
    return _ExecutableIdentity(
        path=Path(path),
        device=device,
        inode=inode,
        size=size,
        modified_ns=modified_ns,
        mode=mode,
    )


def _disk_cache_file() -> Path | None:
    if _DISK_CACHE_PATH is not None:
        return _DISK_CACHE_PATH
    xdg = os.environ.get("XDG_CACHE_HOME", "").strip()  # ruff: ignore[banned-api] -- standard user cache directory for immutable tool attestations.
    if xdg:
        return Path(xdg) / "sarj-standards" / _DISK_CACHE_FILENAME
    try:
        return Path.home() / ".cache" / "sarj-standards" / _DISK_CACHE_FILENAME
    except RuntimeError:
        return None


def _disk_cache_key(tool: NativeTool, *, root: Path, cwd: Path) -> str:
    relevant_env = sorted(
        (key, value)
        for key, value in os.environ.items()  # ruff: ignore[banned-api] -- hash only tool-discovery and version-relevant environment variables.
        if key in _RELEVANT_ENV_EXACT or key.startswith(_RELEVANT_ENV_PREFIXES)
    )
    payload = json.dumps(
        {
            "name": tool.name,
            "version": tool.version,
            "versionArgs": list(tool.version_args),
            "root": str(root),
            "cwd": str(cwd),
            "python": sys.executable,
            "env": relevant_env,
        },
        separators=(",", ":"),
    )
    return sha256(payload.encode("utf-8")).hexdigest()


def _read_disk_cache_entries(path: Path) -> dict[str, dict[str, object]]:
    try:
        status = path.stat()
    except OSError:
        return {}
    if (
        _DISK_CACHE_MIRROR.path == path
        and _DISK_CACHE_MIRROR.modified_ns == status.st_mtime_ns
        and _DISK_CACHE_MIRROR.size == status.st_size
    ):
        return dict(_DISK_CACHE_MIRROR.entries)
    try:
        payload = parse_json(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {}
    if not is_object_mapping(payload) or payload.get("schemaVersion") != _DISK_CACHE_SCHEMA:
        return {}
    raw_entries = payload.get("entries")
    if not is_object_mapping(raw_entries):
        return {}
    parsed: dict[str, dict[str, object]] = {
        key: {entry_key: entry_val for entry_key, entry_val in value.items() if isinstance(entry_key, str)}
        for key, value in raw_entries.items()
        if isinstance(key, str) and is_object_mapping(value)
    }
    _DISK_CACHE_MIRROR.path = path
    _DISK_CACHE_MIRROR.modified_ns = status.st_mtime_ns
    _DISK_CACHE_MIRROR.size = status.st_size
    _DISK_CACHE_MIRROR.entries = parsed
    return dict(parsed)


def _resolved_tool(tool: NativeTool, *, root: Path, runner: ProcessExecutor, mode: _ToolMode) -> _Attested:
    if executor_capabilities(runner).tool_resolution is ToolResolution.PROVIDED:
        return _attest(tool, root=root, runner=runner)
    adjacent = shutil.which(tool.name, path=str(Path(sys.executable).parent))
    global_match = shutil.which(tool.name)
    managed = mode is _ToolMode.MANAGED
    partitioned = _partition_candidates((adjacent, global_match), skip_shims=managed)
    candidate_snapshot = (
        _snapshot_candidate_paths((adjacent, global_match))
        if runner is DEFAULT_EXECUTOR and managed and _DISK_CACHE_ENABLED
        else ()
    )
    match _try_direct_candidates(
        tool, partitioned.direct, root=root, runner=runner, candidate_snapshot=candidate_snapshot
    ):
        case Success(value=attested):
            return attested
        case Failure(error=miss):
            if not managed:
                if isinstance(miss, _CandidateError):
                    raise miss.error
                message = f"{tool.name} is missing; run prepared validation in its matching installed runtime"
                raise NativeToolMissingError(message)
            return _resolve_managed_fallback(
                tool,
                partitioned.shims,
                root=root,
                runner=runner,
                miss=miss,
                candidate_snapshot=candidate_snapshot,
            )


def _partition_candidates(candidates: tuple[str | None, ...], *, skip_shims: bool) -> _PartitionedCandidates:
    direct: list[str] = []
    shims: list[str] = []
    for candidate in dict.fromkeys(item for item in candidates if item is not None):
        if _is_mise_itself(Path(candidate)):
            continue
        if skip_shims and _is_mise_shim(Path(candidate)):
            shims.append(candidate)
        else:
            direct.append(candidate)
    return _PartitionedCandidates(direct=tuple(direct), shims=tuple(shims))


def _try_direct_candidates(
    tool: NativeTool,
    candidates: Sequence[str],
    *,
    root: Path,
    runner: ProcessExecutor,
    candidate_snapshot: tuple[tuple[str | None, _ExecutableIdentity | None], ...],
) -> Result[_Attested, _CandidateMiss]:
    first_error: OSError | NativeToolError | None = None
    for candidate in candidates:
        try:
            executable = Path(candidate).resolve(strict=True)
            attested = _attest(
                replace(tool, executable=executable),
                root=root,
                runner=runner,
                binary_versions_cached=bool(candidate_snapshot),
            )
            disk_id = (
                attested.disk_identity
                if attested.disk_identity is not None
                and _is_versioned_immutable_path(attested.disk_identity.path, tool.version)
                else None
            )
            return Success(replace(attested, disk_identity=disk_id, candidates=candidate_snapshot))
        except (OSError, NativeToolError) as error:
            if first_error is None or (
                isinstance(first_error, _VersionMismatchError) and not isinstance(error, _VersionMismatchError)
            ):
                first_error = error
    return Failure(_NoCandidate() if first_error is None else _CandidateError(first_error))


def _resolve_managed_fallback(
    tool: NativeTool,
    shim_candidates: Sequence[str],
    *,
    root: Path,
    runner: ProcessExecutor,
    miss: _CandidateMiss,
    candidate_snapshot: tuple[tuple[str | None, _ExecutableIdentity | None], ...],
) -> _Attested:
    try:
        installed = _mise_tool(tool, root=root, runner=runner)
    except (NativeToolMissingError, _MiseKilledError) as lookup:
        match _try_direct_candidates(tool, shim_candidates, root=root, runner=runner, candidate_snapshot=()):
            case Success(value=attested):
                return replace(attested, disk_identity=None)
            case Failure(error=shim_miss):
                raise _fallback_error(lookup, miss, shim_miss) from None
    attested = _attest(
        installed.tool,
        root=root,
        runner=runner,
        version_pinned=installed.owned,
        binary_versions_cached=installed.owned and bool(candidate_snapshot),
    )
    return replace(
        attested,
        disk_identity=attested.identity if installed.owned else None,
        mise_provenance=installed.provenance if installed.owned else None,
        candidates=candidate_snapshot,
    )


def _fallback_error(
    lookup: NativeToolMissingError | _MiseKilledError, *misses: _CandidateMiss
) -> OSError | NativeToolError:
    errors = [miss.error for miss in misses if isinstance(miss, _CandidateError)]
    unanswered = next((error for error in errors if not isinstance(error, _VersionMismatchError)), None)
    if unanswered is not None:
        return unanswered
    if not errors or isinstance(lookup, _MiseKilledError):
        return lookup
    return NativeToolVersionError(f"{errors[0]}; run `{NATIVE_TOOLS_SETUP}`")


def _is_mise_shim(path: Path) -> bool:
    return path.parent.name == "shims" and (path.parent.parent / "installs").is_dir()


def _is_mise_itself(path: Path) -> bool:
    return path.resolve().stem == "mise"


def _is_versioned_immutable_path(path: Path, version: str) -> bool:
    if "shims" in path.parts:
        return False
    venv_bin = Path(sys.executable).parent.resolve()
    if path.parent == venv_bin:
        return _is_native_binary_file(path)
    return _is_versioned_install(path, version)


def _is_versioned_install(path: Path, version: str) -> bool:
    parts = path.parts
    for index, part in enumerate(parts[:-2]):
        if part == "installs" and parts[index + 2] == version:
            install_root = Path(*parts[: index + 3])
            try:
                resolved_root = install_root.resolve(strict=True)
            except OSError:
                return False
            return resolved_root == install_root and _is_native_binary_file(path)
    return False


def _is_native_binary_file(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            head = handle.read(4)
    except OSError:
        return False
    return head in _NATIVE_BINARY_MAGICS or (sys.platform == "win32" and head.startswith(b"MZ"))


def _attest(
    tool: NativeTool,
    *,
    root: Path,
    runner: ProcessExecutor,
    version_pinned: bool = False,
    binary_versions_cached: bool = False,
) -> _Attested:
    before = _executable_identity(tool.executable)
    binary_version = _binary_version_key(tool, before) if binary_versions_cached else None
    if binary_version is None or not _binary_version_is_known(binary_version):
        _query_exact_version(tool, before, root=root, runner=runner)
        if binary_version is not None and binary_version == _binary_version_key(tool, before):
            _remember_binary_version(binary_version, tool)
    cacheable = version_pinned and before is not None and before.inode != 0
    return _Attested(
        tool=tool,
        identity=before if cacheable else None,
        disk_identity=before if before is not None and before.inode != 0 else None,
    )


def _query_exact_version(
    tool: NativeTool, before: _ExecutableIdentity | None, *, root: Path, runner: ProcessExecutor
) -> None:
    output = _version_output(
        _argv(tool, tool.version_args),
        root=root,
        runner=runner,
        timeout_seconds=_version_query_seconds(tool),
    )
    actual = _version(tool, output.stderr if tool.version_stderr else output.stdout)
    if output.returncode or actual != tool.version:
        msg = f"{tool.name} {actual} is installed; exact version {tool.version} is required"
        raise NativeToolError(msg) if output.returncode or actual == "unknown" else _VersionMismatchError(msg)
    if _executable_identity(tool.executable) != before:
        msg = f"{tool.name} changed during its version query; attest it again"
        raise NativeToolError(msg)


def _binary_version_key(tool: NativeTool, identity: _ExecutableIdentity | None) -> str | None:
    if (
        identity is None
        or tool.name not in _TOOLS_WITH_ONE_VERSION_PER_BINARY
        or identity.inode == 0
        or not os.access(identity.path, os.X_OK)
        or not _is_versioned_install(identity.path, tool.version)
    ):
        return None
    payload = json.dumps(
        [
            tool.name,
            tool.version,
            tuple(map(_packaged_config_digest, tool.version_args)),
            _identity_to_dict(identity),
            identity.path.stat().st_ctime_ns,
        ],
        separators=(",", ":"),
    )
    return sha256(payload.encode("utf-8")).hexdigest()


def _packaged_config_digest(argument: str) -> str:
    path = Path(argument)
    return sha256(path.read_bytes()).hexdigest() if path.parent == CONFIGS_DIR else argument


def _binary_version_is_known(key: str) -> bool:
    if (cache_path := _binary_versions_file()) is None:
        return False
    with _DISK_CACHE_LOCK:
        return key in _read_disk_cache_entries(cache_path)


def _remember_binary_version(key: str, tool: NativeTool) -> None:
    if (cache_path := _binary_versions_file()) is not None:
        _write_disk_cache_entry(cache_path, key, {"tool": tool.name, "version": tool.version})


def _binary_versions_file() -> Path | None:
    cache_path = _disk_cache_file()
    return None if cache_path is None else cache_path.with_name(_BINARY_VERSIONS_FILENAME)


def _version_query_seconds(tool: NativeTool) -> float:
    return float(_VERSION_QUERY_TIMEOUTS.get(tool.name, 5))


def _version_output(
    argv: Sequence[str], *, root: Path, runner: ProcessExecutor, timeout_seconds: float = 5
) -> ProcessOutput:
    try:
        return runner.run(process_request(argv, cwd=root, timeout_seconds=timeout_seconds))
    except subprocess.TimeoutExpired as error:
        msg = f"{Path(argv[0]).name} query timed out after {error.timeout} seconds"
        raise NativeToolTimeoutError(msg) from error


def _version(tool: NativeTool, source: str) -> str:
    if tool.name == "docker":
        match parse_json_result(source):
            case Failure():
                message = "Compose version protocol must be one JSON object"
                raise NativeToolError(message)
            case Success(value=value):
                if (
                    not is_object_mapping(value)
                    or set(value) != {"version"}
                    or not isinstance(value.get("version"), str)
                ):
                    message = "Compose version protocol must contain exactly one version string"
                    raise NativeToolError(message)
    matches = tuple(re.finditer(tool.version_pattern, source, re.MULTILINE))
    return matches[0].group("version") if len(matches) == 1 else "unknown"


def installed_compose_version(root: Path, *, runner: ProcessExecutor = DEFAULT_EXECUTOR) -> str | None:
    executable = (
        shutil.which("docker") if executor_capabilities(runner).tool_resolution is ToolResolution.LOCAL else "docker"
    )
    if executable is None:
        return None
    try:
        output = _version_output((executable, *TOOLS["docker"].version_args), root=root, runner=runner)
        payload = parse_json(output.stdout)
    except OSError, ValueError, subprocess.SubprocessError:
        return None
    if output.returncode or not is_object_mapping(payload):
        return None
    version = payload.get("version")
    if not isinstance(version, str):
        return None
    exact = version.removeprefix("v")
    return exact if re.fullmatch(r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)", exact) is not None else None


def _mise_tool(tool: NativeTool, *, root: Path, runner: ProcessExecutor) -> _MiseInstall:
    if (mise := shutil.which("mise")) is None:
        msg = f"{tool.name} {tool.version} is missing; run `{NATIVE_TOOLS_SETUP}`"
        raise NativeToolMissingError(msg)
    output = _version_output(
        (mise, "--no-config", "--no-env", "--no-hooks", "where", f"{MISE_REFS[tool.name]}@{tool.version}"),
        root=root,
        runner=runner,
    )
    lines = output.stdout.strip().splitlines()
    if output.returncode < 0:
        msg = f"mise was killed while it looked for {tool.name} {tool.version}"
        raise _MiseKilledError(msg)
    if output.returncode:
        msg = f"{tool.name} {tool.version} is missing; run `{NATIVE_TOOLS_SETUP}`"
        raise NativeToolMissingError(msg)
    if len(lines) != 1 or not Path(lines[0]).is_absolute():
        msg = f"mise has no unambiguous installed {tool.name} {tool.version}; run explicit setup"
        raise NativeToolError(msg)
    installation = Path(lines[0]).resolve(strict=True)
    mise_owned = installation.is_relative_to(Path(lines[0]).parent.parent.resolve())
    binary = "docker-compose" if tool.name == "docker" else tool.name
    output = _version_output(
        (
            mise,
            "--no-config",
            "--no-env",
            "--no-hooks",
            "which",
            "--tool",
            f"{MISE_REFS[tool.name]}@{tool.version}",
            binary,
        ),
        root=root,
        runner=runner,
    )
    lines = output.stdout.strip().splitlines()
    if output.returncode or len(lines) != 1 or not Path(lines[0]).is_absolute():
        msg = f"mise has no unambiguous installed {tool.name} executable; run explicit setup"
        raise NativeToolError(msg)
    resolved = Path(lines[0]).resolve(strict=True)
    resolved.relative_to(installation)
    if not stat.S_ISREG(resolved.stat().st_mode):
        msg = f"mise's installed {tool.name} does not expose one regular native executable"
        raise NativeToolError(msg)
    provenance: _MiseProvenance | None = None
    if mise_owned:
        try:
            mise_id = _executable_identity(Path(mise))
        except OSError:
            mise_id = None
        if mise_id is not None:
            provenance = _MiseProvenance(mise_identity=mise_id, installation=installation)
    return _MiseInstall(
        tool=replace(tool, executable=resolved, standalone_compose=tool.name == "docker"),
        owned=mise_owned,
        provenance=provenance,
    )


def _argv(tool: NativeTool, args: tuple[str, ...]) -> tuple[str, ...]:
    prefix = str(tool.executable) if tool.executable is not None else tool.name
    arguments = args[1:] if tool.standalone_compose and args[:1] == ("compose",) else args
    return (prefix, *arguments)


def invoke(
    tool: NativeTool, args: tuple[str, ...], *, root: Path, runner: ProcessExecutor = DEFAULT_EXECUTOR
) -> ProcessOutput:
    return checked_output(tool, runner.run(process_request(_argv(tool, args), cwd=root)))


def invoke_isolated(
    tool: NativeTool,
    args: tuple[str, ...],
    *,
    root: Path,
    runner: ProcessExecutor,
    environment: Mapping[str, str],
    timeout: timedelta,
) -> ProcessOutput:
    request = process_request(
        _argv(tool, args), cwd=root, environment=environment, timeout_seconds=timeout.total_seconds()
    )
    return checked_output(tool, runner.run(request))


def checked_output(tool: NativeTool, output: ProcessOutput) -> ProcessOutput:
    if output.returncode not in {0, *tool.finding_exits}:
        msg = f"{tool.name} failed with exit {output.returncode}: {output.stderr.strip()}"
        raise NativeToolError(msg)
    return output
