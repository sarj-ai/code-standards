from __future__ import annotations

from concurrent.futures import Future
from contextlib import suppress
from dataclasses import dataclass, replace
from itertools import chain
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- catch bounded version-query failures.
import sys
import threading
from types import MappingProxyType
from typing import TYPE_CHECKING, Final

from sarj_standards._meta import CONFIGS_DIR
from sarj_standards.libs.json_boundary import parse_json
from sarj_standards.libs.linting.external import DEFAULT_EXECUTOR, ProcessExecutor, ProcessOutput, process_request
from sarj_standards.libs.linting.process import (
    ProcessCancelledError,
    ToolResolution,
    current_cancellation,
    executor_capabilities,
    raise_if_cancelled,
)
from sarj_standards.libs.typed_containers import is_object_mapping


if TYPE_CHECKING:
    from collections.abc import Callable, Sequence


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
        tool=NativeTool("helm", "4.3.2", ("version", "--short"), r"^v(?P<version>\d+\.\d+\.\d+)"),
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
        tool=NativeTool("knip", "6.48.0", ("--version",), r"^(?P<version>\d+\.\d+\.\d+)$", frozenset()),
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
            "5.8.0",
            ("compose", "version", "--format", "json"),
            r'"version"\s*:\s*"v?(?P<version>\d+\.\d+\.\d+)"',
        ),
        mise_ref="github:docker/compose",
    ),
)

TOOLS: Final = MappingProxyType({spec.tool.name: spec.tool for spec in _MANAGED_TOOL_SPECS})


_VERSION_QUERY_TIMEOUTS: Final = MappingProxyType({"knip": 15})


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


@dataclass(frozen=True, slots=True, kw_only=True)
class _Attested:
    tool: NativeTool
    identity: _ExecutableIdentity | None


_CANCELLATION_POLL_SECONDS: Final = 0.05
_LOCAL_ATTESTATIONS_LOCK: Final = threading.Lock()
_LOCAL_ATTESTATIONS: Final[dict[_LocalToolKey, Future[_Attested]]] = {}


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
    if runner is not DEFAULT_EXECUTOR:
        return _resolved_tool(tool, root=root, runner=runner, managed=managed).tool
    key = _LocalToolKey(
        tool=tool,
        managed=managed,
        cwd=Path.cwd(),
        root=root,
        environment=tuple(chain.from_iterable(os.environ.items())),  # ruff: ignore[banned-api] -- resolution and the inherited probe environment both read it.
    )
    while True:
        claim: Future[_Attested] = Future()
        with _LOCAL_ATTESTATIONS_LOCK:
            shared = _LOCAL_ATTESTATIONS.setdefault(key, claim)
        if shared is claim:
            return _publish_attestation(
                key, claim, lambda: _resolved_tool(tool, root=root, runner=runner, managed=managed)
            )
        try:
            attested = _awaited_attestation(shared)
        except ProcessCancelledError:
            raise_if_cancelled(None)
            continue
        if attested.identity is None:
            return attested.tool
        with suppress(OSError):
            if _executable_identity(attested.tool.executable) == attested.identity:
                return attested.tool
        _forget_attestation(key, shared)


def _awaited_attestation(pending: Future[_Attested]) -> _Attested:
    cancellation = current_cancellation()
    while cancellation is not None and not pending.done():
        if cancellation.wait(_CANCELLATION_POLL_SECONDS):
            raise_if_cancelled(None)
    return pending.result()


def _publish_attestation(key: _LocalToolKey, claim: Future[_Attested], attest: Callable[[], _Attested]) -> NativeTool:
    try:
        attested = attest()
    except BaseException as error:
        _forget_attestation(key, claim)
        claim.set_exception(error)
        raise
    if attested.identity is None:
        _forget_attestation(key, claim)
    claim.set_result(attested)
    return attested.tool


def _forget_attestation(key: _LocalToolKey, attestation: Future[_Attested]) -> None:
    with _LOCAL_ATTESTATIONS_LOCK:
        if _LOCAL_ATTESTATIONS.get(key) is attestation:
            _LOCAL_ATTESTATIONS.pop(key)


def _executable_identity(executable: Path | None) -> _ExecutableIdentity | None:
    if executable is None:
        return None
    path = executable.resolve(strict=True)
    status = path.stat()
    return _ExecutableIdentity(
        path=path, device=status.st_dev, inode=status.st_ino, size=status.st_size, modified_ns=status.st_mtime_ns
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
    return _attest(installed, root=root, runner=runner)


def _attest(tool: NativeTool, *, root: Path, runner: ProcessExecutor) -> _Attested:
    before = _executable_identity(tool.executable)
    output = _version_output(
        _argv(tool, tool.version_args),
        root=root,
        runner=runner,
        timeout_seconds=_VERSION_QUERY_TIMEOUTS.get(tool.name, 5),
    )
    actual = _version(tool, output.stderr if tool.version_stderr else output.stdout)
    if output.returncode or actual != tool.version:
        msg = f"{tool.name} {actual} is installed; exact version {tool.version} is required"
        raise NativeToolError(msg)
    unchanged = before is not None and before.inode != 0 and _executable_identity(tool.executable) == before
    return _Attested(tool=tool, identity=before if unchanged else None)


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
        try:
            value = parse_json(source)
        except ValueError as error:
            message = "Compose version protocol must be one JSON object"
            raise NativeToolError(message) from error
        if not is_object_mapping(value) or set(value) != {"version"} or not isinstance(value.get("version"), str):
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


def _mise_tool(tool: NativeTool, *, root: Path, runner: ProcessExecutor) -> NativeTool:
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
    return replace(tool, executable=resolved, standalone_compose=tool.name == "docker")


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
