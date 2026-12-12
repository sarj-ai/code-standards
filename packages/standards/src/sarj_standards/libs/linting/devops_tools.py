from __future__ import annotations

from dataclasses import dataclass, field, replace
from itertools import chain
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- catch bounded version-query failures.
import sys
import threading
import time
from types import MappingProxyType
from typing import TYPE_CHECKING, Final

from sarj_standards._meta import CONFIGS_DIR
from sarj_standards.libs.json_boundary import parse_json, parse_json_result
from sarj_standards.libs.linting.external import DEFAULT_EXECUTOR, ProcessExecutor, ProcessOutput, process_request
from sarj_standards.libs.linting.process import ToolResolution, executor_capabilities, raise_if_cancelled
from sarj_standards.libs.result import Failure, Success
from sarj_standards.libs.typed_containers import is_object_mapping


if TYPE_CHECKING:
    from collections.abc import Sequence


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
        tool=NativeTool("shfmt", "3.14.1", ("--version",), r"^v(?P<version>\d+\.\d+\.\d+)"),
        mise_ref="aqua:mvdan/sh",
    ),
    _ManagedToolSpec(
        tool=NativeTool("shellcheck", "0.11.0", ("--version",), r"^version:[ \t]*(?P<version>\d+\.\d+\.\d+)[ \t]*\r?$"),
        mise_ref="aqua:koalaman/shellcheck",
    ),
    _ManagedToolSpec(
        tool=NativeTool("actionlint", "1.7.12", ("-version",), r"^(?P<version>\d+\.\d+\.\d+)"),
        mise_ref="aqua:rhysd/actionlint",
    ),
    _ManagedToolSpec(
        tool=NativeTool("hadolint", "2.15.1", ("--version",), r"v?(?P<version>\d+\.\d+\.\d+)"),
        mise_ref="aqua:hadolint/hadolint",
    ),
    _ManagedToolSpec(
        tool=NativeTool("jscpd", "5.4.3", ("--version",), r"^jscpd (?P<version>\d+\.\d+\.\d+)$", frozenset()),
        mise_ref="github:kucherenko/jscpd",
    ),
    _ManagedToolSpec(
        tool=NativeTool("knip", "6.55.0", ("--version",), r"^(?P<version>\d+\.\d+\.\d+)$", frozenset()),
        mise_ref="npm:knip",
    ),
    _ManagedToolSpec(
        tool=NativeTool("terraform", "1.17.2", ("version",), r"Terraform v(?P<version>\d+\.\d+\.\d+)"),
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


@dataclass(frozen=True, slots=True, kw_only=True)
class _LocalToolKey:
    tool: NativeTool
    managed: bool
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
class _Attested:
    tool: NativeTool
    identity: _ExecutableIdentity | None


@dataclass(frozen=True, slots=True, kw_only=True)
class _MiseInstall:
    tool: NativeTool
    owned: bool


@dataclass(slots=True)
class _AttestationSlot:
    lock: threading.Lock = field(default_factory=threading.Lock)
    generation: int = 0
    outcome: _Attested | Exception | None = None


_CANCELLATION_POLL_SECONDS: Final = 0.05
_LOCAL_ATTESTATIONS_LOCK: Final = threading.Lock()
_LOCAL_ATTESTATIONS: Final[dict[_LocalToolKey, _AttestationSlot]] = {}


class NativeToolError(ValueError):
    pass


class NativeToolMissingError(NativeToolError):
    pass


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
    return _installed_tool(tool, root=root, runner=runner, managed=True)


def checked_runtime_tool(tool: NativeTool, *, root: Path, runner: ProcessExecutor = DEFAULT_EXECUTOR) -> NativeTool:
    return _installed_tool(tool, root=root, runner=runner, managed=False)


def _installed_tool(tool: NativeTool, *, root: Path, runner: ProcessExecutor, managed: bool) -> NativeTool:
    if runner is not DEFAULT_EXECUTOR or tool.name not in _MEMOIZED_TOOLS:
        return _resolved_tool(tool, root=root, runner=runner, managed=managed).tool
    bound = _version_query_seconds(tool)
    deadline = time.monotonic() + bound
    key = _LocalToolKey(
        tool=tool,
        managed=managed,
        cwd=Path.cwd(),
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
                _raise_if_abandoned(tool, bound=bound, deadline=deadline)
                try:
                    attested = _resolved_tool(tool, root=root, runner=runner, managed=managed)
                except Exception as error:
                    slot.outcome = error
                    slot.generation += 1
                    raise
                slot.outcome = attested
                slot.generation += 1
                return attested.tool
    finally:
        if acquired:
            slot.lock.release()
    _raise_if_abandoned(tool, bound=bound, deadline=deadline)
    return _resolved_tool(tool, root=root, runner=runner, managed=managed).tool


def _raise_if_abandoned(tool: NativeTool, *, bound: float, deadline: float) -> None:
    raise_if_cancelled(None)
    if time.monotonic() >= deadline:
        msg = f"{tool.name} query timed out after {bound} seconds"
        raise NativeToolError(msg)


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


def _resolved_tool(tool: NativeTool, *, root: Path, runner: ProcessExecutor, managed: bool) -> _Attested:
    if executor_capabilities(runner).tool_resolution is ToolResolution.PROVIDED:
        return _attest(tool, root=root, runner=runner)
    adjacent = shutil.which(tool.name, path=str(Path(sys.executable).parent))
    candidates = dict.fromkeys((adjacent, shutil.which(tool.name)))
    first_error: OSError | NativeToolError | None = None
    for candidate in candidates:
        if candidate is None:
            continue
        try:
            executable = Path(candidate).resolve(strict=True)
            return _attest(replace(tool, executable=executable), root=root, runner=runner)
        except (OSError, NativeToolError) as error:
            if first_error is None:
                first_error = error
    if not managed:
        if first_error is not None:
            raise first_error
        message = f"{tool.name} is missing; run prepared validation in its matching installed runtime"
        raise NativeToolMissingError(message)
    try:
        installed = _mise_tool(tool, root=root, runner=runner)
    except NativeToolMissingError:
        if first_error is not None:
            raise first_error from None
        raise
    return _attest(installed.tool, root=root, runner=runner, version_pinned=installed.owned)


def _attest(tool: NativeTool, *, root: Path, runner: ProcessExecutor, version_pinned: bool = False) -> _Attested:
    before = _executable_identity(tool.executable)
    output = _version_output(
        _argv(tool, tool.version_args),
        root=root,
        runner=runner,
        timeout_seconds=_version_query_seconds(tool),
    )
    actual = _version(tool, output.stderr if tool.version_stderr else output.stdout)
    if output.returncode or actual != tool.version:
        msg = f"{tool.name} {actual} is installed; exact version {tool.version} is required"
        raise NativeToolError(msg)
    if _executable_identity(tool.executable) != before:
        msg = f"{tool.name} changed during its version query; attest it again"
        raise NativeToolError(msg)
    cacheable = version_pinned and before is not None and before.inode != 0
    return _Attested(tool=tool, identity=before if cacheable else None)


def _version_query_seconds(tool: NativeTool) -> float:
    return float(_VERSION_QUERY_TIMEOUTS.get(tool.name, 5))


def _version_output(
    argv: Sequence[str], *, root: Path, runner: ProcessExecutor, timeout_seconds: float = 5
) -> ProcessOutput:
    try:
        return runner.run(process_request(argv, cwd=root, timeout_seconds=timeout_seconds))
    except subprocess.TimeoutExpired as error:
        msg = f"{Path(argv[0]).name} query timed out after {error.timeout} seconds"
        raise NativeToolError(msg) from error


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
    mise = shutil.which("mise")
    if mise is None:
        msg = f"{tool.name} {tool.version} is missing; run explicit setup to install pinned native tools"
        raise NativeToolMissingError(msg)
    output = _version_output(
        (mise, "--no-config", "--no-env", "--no-hooks", "where", f"{MISE_REFS[tool.name]}@{tool.version}"),
        root=root,
        runner=runner,
    )
    lines = output.stdout.strip().splitlines()
    if output.returncode:
        msg = f"mise has no installed {tool.name} {tool.version}; run explicit setup"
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
    return _MiseInstall(
        tool=replace(tool, executable=resolved, standalone_compose=tool.name == "docker"), owned=mise_owned
    )


def _argv(tool: NativeTool, args: tuple[str, ...]) -> tuple[str, ...]:
    prefix = str(tool.executable) if tool.executable is not None else tool.name
    arguments = args[1:] if tool.standalone_compose and args[:1] == ("compose",) else args
    return (prefix, *arguments)


def invoke(
    tool: NativeTool, args: tuple[str, ...], *, root: Path, runner: ProcessExecutor = DEFAULT_EXECUTOR
) -> ProcessOutput:
    output = runner.run(process_request(_argv(tool, args), cwd=root))
    if output.returncode not in {0, *tool.finding_exits}:
        msg = f"{tool.name} failed with exit {output.returncode}: {output.stderr.strip()}"
        raise NativeToolError(msg)
    return output
