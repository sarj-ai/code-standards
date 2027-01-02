from __future__ import annotations

import base64
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import timedelta
from enum import StrEnum
from functools import partial
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- centralized argv-only adapter; shell is never enabled
import sys
import tempfile
import time
from time import monotonic
import tomllib
from types import MappingProxyType
from typing import TYPE_CHECKING, Annotated, ClassVar, Literal, NamedTuple, NewType, Protocol, TypeGuard, assert_never
from urllib.parse import quote

from packaging.version import InvalidVersion, Version
from pathspec import PathSpec
from pydantic import AliasPath, BaseModel, Field, PositiveInt, StringConstraints, ValidationError
from repo_standards.core.pull_request_body import missing_required_body_sections
from repo_standards.repository import (
    load_manifest as load_repository_manifest,
    parse_baseline_bytes as parse_repository_baseline,
)
import typer
import yaml
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode

from sarj_standards import __version__ as _controller_version
from sarj_standards.libs.adoption import (
    doctor as adoption_doctor,
    hooks as adoption_hooks,
    launcher,
    lifecycle as adoption_lifecycle,
    manifest as adoption_manifest,
    packagemanager as adoption_packagemanager,
    repository_baseline,
    scaffold as adoption_scaffold,
    transaction as adoption_transaction,
    typescript_migration,
    typescript_tooling,
    upgrade as adoption_upgrade,
    uvtool as adoption_uvtool,
)
from sarj_standards.libs.adoption.configs import (
    BIOME_CONFIG_NAMES,
    CONFIG_SPECS,
    LEGACY_ESLINT_CONFIG_NAMES,
    LEGACY_ESLINT_SUPPRESSIONS,
    MOBILE_COMPANION_CONFIGS,
    OXFMT_ENTRYPOINT,
    OXLINT_ENTRYPOINT,
    OXLINT_PRESET,
    OXLINT_SUPPRESSIONS,
)
from sarj_standards.libs.diagnostics import baseline as diagnostic_baseline
from sarj_standards.libs.filesystem import is_link_like
from sarj_standards.libs.json_boundary import parse_json, parse_json_documents, parse_unique_json
from sarj_standards.libs.linting import (
    directive_formatter,
    external as linting_external,
    native_byte_bridge,
    oxlint,
    oxlint_directives,
    process as linting_process,
    runner as linting_runner,
)
from sarj_standards.libs.linting.policy import Policy
from sarj_standards.libs.release import base_movement, metadata_verification, pull_approval, retirement
from sarj_standards.libs.release.verification_process import BaseWatch
from sarj_standards.libs.repository import ledger as rule_ledger, rule_catalog_artifact
from sarj_standards.libs.result import Failure, Result, Success
from sarj_standards.libs.rules import oxlint_ids
from sarj_standards.libs.typed_containers import is_object_mapping
from sarj_standards.libs.yaml_boundary import compose_yaml, mapping_items, parse_yaml, scalar_value, sequence_items


__run_by__ = ".github/scripts/rollout-apply.sh"

_FAILURE_PREVIEW_CHARS = 4_000
_ADVISORY_DIAGNOSTIC = re.compile(
    r"^(?:(?:[^\s:]+:\d+:\d+|[^\s:]+/[^\s:]+): (?:warning|info) \S+ .*\[[\w.-]+\]|::(?:warning|notice) .*)(?:\n|\Z)",
    re.MULTILINE,
)
_PORCELAIN_PATH_OFFSET = 3
_BINARY_PROBE_BYTES = 8_192


if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Generator, Sequence

    from pathspec.pattern import Pattern
    from pydantic import JsonValue


_BASELINE_PATH_WORD = "baseline"
_EXCLUSION_PATH_WORD = "exclusion"
_PROTECTED_PATH_WORDS = (_BASELINE_PATH_WORD, _EXCLUSION_PATH_WORD)
_NO_DIRECTIVE_REWRITES: Mapping[str, oxlint_directives.SourcePostimage] = MappingProxyType({})

DEFAULT_REGISTRY = Path(".sarj-standards-rollout.toml")
DEFAULT_WORKFLOW_RUNNER = "ubuntu-26.04"
WORKFLOW_RUNNERS = frozenset(
    {
        DEFAULT_WORKFLOW_RUNNER,
        "ubuntu-latest",
        "ubuntu-24.04",
        "blacksmith-2vcpu-ubuntu-2404",
        "blacksmith-4vcpu-ubuntu-2404",
        "blacksmith-16vcpu-ubuntu-2404",
    }
)
MAX_CONCURRENT_CONSUMERS = 16
BASE_WATCH_POLL_SECONDS = 10
MAX_REPORTED_UPGRADE_INPUTS = 5
MAX_CONSUMER_TIMINGS = 32
CONSUMER_TIMING = re.compile(r"^\[verify\] pnpm [A-Za-z0-9@:/._ -]{1,160}: [0-9]+(?:\.[0-9]+)?s \(exit [0-9]{1,3}\)$")
SUPPORTS_VERIFICATION_PROCESS_GROUPS = os.name == "posix"
SOURCE_REPOSITORY = "https://github.com/sarj-ai/code-standards.git"
VERSION_RE = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(?:[a-zA-Z0-9.-]+)?\Z")
BOT_COMMIT_PREFIX = "chore(standards): adopt "
MANIFEST = ".sarj-standards.toml"
LS_REMOTE_FIELDS = 2
COMMIT_WITH_PARENT_FIELDS = 2
_TREE_RECORD_FIELDS = 3
CLOSED_ROLLOUT_UNAVAILABLE = "closed managed rollout history is unavailable or incomplete; refusing automatic retry"
PORCELAIN_RECORD_MINIMUM = 4
MANAGED_TRAILER = "Standards-Rollout: managed/v1"
MANAGED_TREE_TRAILER_PREFIX = "Standards-Rollout-Tree: "
PR_MARKER_PREFIX = "<!-- sarj-standards-rollout:managed/v1"
DESIRED_MARKER_PREFIX = "<!-- sarj-standards-rollout:desired"
VERIFICATION_FAILED_MARKER = "<!-- sarj-standards-rollout:verification-failed -->"
VERIFICATION_FAILED_DETAIL = "consumer verification failed"
VERIFICATION_RETRY_DETAIL = f"{VERIFICATION_FAILED_DETAIL}; reconcile will retry this managed PR"
VERIFICATION_UNCHANGED_DETAIL = (
    f"{VERIFICATION_FAILED_DETAIL} for the current release, consumer base and controller; "
    "reconcile retries once one of them changes"
)
CONTROLLER_MARKER_PREFIX = "<!-- sarj-standards-rollout:controller"
SOURCE_SUFFIXES = frozenset(
    {".py", ".pyi", ".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs", ".go", ".rs", ".sql"}
)


@dataclass(slots=True)
class _CommandState:
    exit_code: int


@dataclass(slots=True)
class _ProgressState:
    phase: str = ""
    phase_started: float = 0.0


class RolloutChannel(StrEnum):
    CANARY = "canary"
    EARLY = "early"
    STABLE = "stable"


class RolloutCommand(StrEnum):
    VERIFY_RELEASE = "verify-release"
    APPLY = "apply"
    PLAN = "plan"
    RECONCILE = "reconcile"
    STATUS = "status"


ROLLOUT_CHANNELS = tuple(RolloutChannel)
BASELINE_ENGINE_BY_SOURCE = MappingProxyType(
    {
        "sarj-iac-lint": "iac",
        "sarj-python-lint": "python",
        "sarj-sql-lint": "sql",
        "sarj-text-lint": "text",
    }
)
MANAGED_WORKFLOW_PATHS = frozenset({".github/workflows/standards.yml", ".github/workflows/ci.yml"})
COMMIT_POLICY_WORKFLOW_PATH = ".github/workflows/commit-policy.yml"
MANAGED_ROLLOUT_NAMES = frozenset(
    {
        *adoption_packagemanager.AGE_GATE_POLICY_NAMES,
        ".basedpyright-strict.json",
        ".lefthook.yml",
        ".lefthook.yaml",
        ".markdownlint.yaml",
        ".pre-commit-config.yaml",
        ".pre-commit-config.yml",
        ".pyright-strict.json",
        ".ruff-strict.toml",
        ".taplo.toml",
        ".tool-versions",
        ".yamllint.yaml",
        "bun.lock",
        "doctor.config.json",
        *LEGACY_ESLINT_CONFIG_NAMES,
        OXFMT_ENTRYPOINT,
        "oxfmt.strict.mts",
        OXLINT_SUPPRESSIONS,
        OXLINT_ENTRYPOINT,
        OXLINT_PRESET,
        "package-lock.json",
        "package.json",
        "pnpm-lock.yaml",
        "pyproject.toml",
        "pyright.strict.json",
        "pyrightconfig.json",
        "syncpack.strict.mts",
        "uv.lock",
        "yarn.lock",
    }
)
DEFAULT_ALLOWED_ROLLOUT_PATHS = frozenset(
    {
        MANIFEST,
        ".gitattributes",
        ".repo-standards/repository.toml",
        ".shellcheckrc",
        "uv.lock",
        "eslint.config.mjs",
        "eslint.config.cjs",
        "eslint.config.ts",
        "eslint.config.mts",
        "eslint.config.cts",
        OXLINT_ENTRYPOINT,
        *MANAGED_WORKFLOW_PATHS,
    }
)
TYPESCRIPT_ROOT_ROLLOUT_NAMES = frozenset({*BIOME_CONFIG_NAMES, LEGACY_ESLINT_SUPPRESSIONS, "tsconfig.json"})
MAX_VERIFICATION_ATTEMPTS = 2
BASE_MANIFEST_READ_ATTEMPTS = 3
BASE_MANIFEST_READ_RETRY_DELAY = timedelta(seconds=1)
MISE_CONFIG_PATHS = (Path(".mise.toml"), Path("mise.toml"), Path(".tool-versions"), Path(".mise/config.toml"))
COREPACK_MANAGERS = frozenset({"pnpm", "yarn"})
WORKFLOW_TOOL_ACTIONS = MappingProxyType({"hashicorp/setup-terraform": ("terraform", "terraform_version")})
MANAGED_DELETIONS = frozenset({launcher.RETIRED_REPOSITORY_LAUNCHER.as_posix()})
RELEASE_VISIBILITY_ATTEMPTS = 7
RELEASE_VISIBILITY_DELAY = timedelta(seconds=10)
PUSHED_HEAD_VISIBILITY_ATTEMPTS = 6
PUSHED_HEAD_VISIBILITY_DELAY = timedelta(seconds=1)
SECONDARY_JAVASCRIPT_ROOT_EXCLUSIONS = frozenset(
    {
        ".cache",
        ".git",
        ".next",
        ".nox",
        ".pnpm",
        ".tox",
        ".turbo",
        ".venv",
        ".yarn",
        "build",
        "dist",
        "example",
        "examples",
        "fixture",
        "fixtures",
        "node_modules",
        "test",
        "testdata",
        "tests",
        "vendor",
        "venv",
    }
)
REPOSITORY_SCAN_EXCLUSIONS = SECONDARY_JAVASCRIPT_ROOT_EXCLUSIONS - {
    "example",
    "examples",
    "fixture",
    "fixtures",
    "test",
    "testdata",
    "tests",
}


class RolloutError(RuntimeError):
    pass


class ConsumerBaseMovedError(RolloutError):
    pass


def _require_success[T](result: Result[T, str]) -> T:
    match result:
        case Success(value):
            return value
        case Failure(error):
            raise RolloutError(error)


def is_object(value: object) -> TypeGuard[dict[str, object]]:
    return is_object_mapping(value) and all(isinstance(key, str) for key in value)


def is_array(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def required_text(table: Mapping[str, object], key: str) -> str:
    value = table.get(key)
    if not isinstance(value, str) or not value:
        msg = f"rollout registry field {key!r} must be a non-empty string"
        raise RolloutError(msg)
    return value


def optional_bool(table: Mapping[str, object], key: str) -> bool:
    value = table.get(key, False)
    if not isinstance(value, bool):
        msg = f"rollout registry field {key!r} must be a boolean"
        raise RolloutError(msg)
    return value


@dataclass
class RolloutArgs:
    registry: Path = DEFAULT_REGISTRY
    command: RolloutCommand | None = None
    version: str | None = None
    dry_run: bool = False
    channel: RolloutChannel = RolloutChannel.STABLE
    consumer: str | None = None
    jobs: int = 1
    command_timeout: float = 900
    github_output: Path | None = None
    enable_repository_rules: tuple[str, ...] = ()
    preserve_baselines: bool = False


@dataclass(frozen=True, slots=True)
class ExactVersion:
    value: str

    def __post_init__(self) -> None:
        validate_version(self.value)


@dataclass(frozen=True, slots=True)
class LatestVersion:
    pass


@dataclass(frozen=True, slots=True)
class ConsumerSelection:
    registry: Path
    channel: RolloutChannel
    consumer: str | None
    jobs: int


@dataclass(frozen=True, slots=True)
class VerifyPublishedRelease:
    kind: ClassVar[Literal["verify-release"]] = "verify-release"
    version: ExactVersion


@dataclass(frozen=True, slots=True)
class PlanRollout:
    kind: ClassVar[Literal["plan"]] = "plan"
    version: ExactVersion
    selection: ConsumerSelection
    enable_repository_rules: tuple[str, ...]
    github_output: Path | None


@dataclass(frozen=True, slots=True)
class InspectRollout:
    kind: ClassVar[Literal["status"]] = "status"
    version: ExactVersion
    selection: ConsumerSelection


@dataclass(frozen=True, slots=True)
class ApplyRollout:
    kind: ClassVar[Literal["apply"]] = "apply"
    version: ExactVersion
    selection: ConsumerSelection
    dry_run: bool
    preserve_baselines: bool
    enable_repository_rules: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ReconcileRollout:
    kind: ClassVar[Literal["reconcile"]] = "reconcile"
    version: ExactVersion | LatestVersion
    selection: ConsumerSelection
    dry_run: bool
    preserve_baselines: bool
    enable_repository_rules: ClassVar[tuple[str, ...]] = ()


type RolloutRequest = VerifyPublishedRelease | PlanRollout | InspectRollout | ApplyRollout | ReconcileRollout


def rollout_request(args: RolloutArgs) -> RolloutRequest:
    if type(args.jobs) is not int or not 1 <= args.jobs <= MAX_CONCURRENT_CONSUMERS:
        msg = "rollout jobs must be an integer within the consumer concurrency limit"
        raise RolloutError(msg)
    if isinstance(args.command_timeout, bool) or not math.isfinite(args.command_timeout) or args.command_timeout <= 0:
        msg = "rollout command timeout must be finite and positive"
        raise RolloutError(msg)
    selection = ConsumerSelection(args.registry, args.channel, args.consumer, args.jobs)
    if args.command is RolloutCommand.RECONCILE:
        if args.enable_repository_rules:
            msg = "reconcile cannot activate repository rules; use a reviewed plan or apply command"
            raise RolloutError(msg)
        version = LatestVersion() if args.version is None else ExactVersion(args.version)
        return ReconcileRollout(version, selection, args.dry_run, args.preserve_baselines)
    if args.command is None:
        msg = "rollout command is required"
        raise RolloutError(msg)
    if args.version is None:
        msg = f"{args.command.value} requires an exact published version"
        raise RolloutError(msg)
    exact = ExactVersion(args.version)
    match args.command:
        case RolloutCommand.VERIFY_RELEASE:
            return VerifyPublishedRelease(exact)
        case RolloutCommand.PLAN:
            return PlanRollout(exact, selection, args.enable_repository_rules, args.github_output)
        case RolloutCommand.STATUS:
            return InspectRollout(exact, selection)
        case RolloutCommand.APPLY:
            return ApplyRollout(exact, selection, args.dry_run, args.preserve_baselines, args.enable_repository_rules)
        case unreachable:
            assert_never(unreachable)


class CommandRunner(Protocol):
    def run(
        self,
        command: Sequence[str],
        *,
        cwd: Path | None = None,
        check: bool = True,
        env: Mapping[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]: ...


@dataclass(frozen=True)
class SubprocessRunner:
    command_timeout: float = 900

    def __post_init__(self) -> None:
        if (
            isinstance(self.command_timeout, bool)
            or not math.isfinite(self.command_timeout)
            or self.command_timeout <= 0
        ):
            msg = "rollout command timeout must be finite and positive"
            raise RolloutError(msg)

    def run(
        self,
        command: Sequence[str],
        *,
        cwd: Path | None = None,
        check: bool = True,
        env: Mapping[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- explicit argv; shell remains disabled
                list(command),
                cwd=cwd,
                check=check,
                text=True,
                capture_output=True,
                env=env,
                timeout=self.command_timeout,
            )
        except subprocess.TimeoutExpired as exc:
            msg = f"{command[0]} exceeded the {self.command_timeout:g}s command timeout"
            stdout = _timeout_output_tail(exc.stdout)
            stderr = _timeout_output_tail(exc.stderr)
            if not check:
                return subprocess.CompletedProcess(list(command), 124, stdout, f"{stderr}\n{msg}".strip())
            detail = "\n".join(value for value in (msg, stdout, stderr) if value)
            raise RolloutError(detail) from exc


def _timeout_output_tail(output: str | bytes | None) -> str:
    if isinstance(output, bytes):
        return output[-_FAILURE_PREVIEW_CHARS:].decode("utf-8", errors="replace")
    return output[-_FAILURE_PREVIEW_CHARS:] if output else ""


@dataclass(frozen=True)
class Consumer:
    name: str
    repository: str
    branch: str
    verify: tuple[str, ...]
    requires_approval: bool = False
    auto_merge: bool = False
    channel: RolloutChannel = RolloutChannel.STABLE
    baseline_rules: tuple[str, ...] = ()
    baseline_paths: tuple[str, ...] = ()
    baseline_update: tuple[str, ...] = ()
    partial_clone: bool = False
    single_branch: bool = False
    baseline_jobs: int = 2
    verify_checks: tuple[tuple[str, ...], ...] = ()
    verify_jobs: int = 2
    workflow_runner: str = DEFAULT_WORKFLOW_RUNNER
    verify_metadata: tuple[str, ...] = ()

    @property
    def identity(self) -> str:
        return f"{self.repository}@{self.branch}"


class OutcomeState(StrEnum):
    ALREADY_CURRENT = "already-current"
    BLOCKED = "blocked"
    ERROR = "error"
    MERGED = "merged"
    MISSING = "missing"
    PR_OPEN = "pr-open"
    WOULD_CREATE = "would-create"


PullRequestUrl = NewType("PullRequestUrl", str)


def pull_request_url(value: str) -> PullRequestUrl:
    if re.fullmatch(r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/pull/[1-9][0-9]*", value) is None:
        msg = "managed rollout PR has no valid GitHub pull-request URL"
        raise RolloutError(msg)
    return PullRequestUrl(value)


def known_pull_request_url(value: str) -> PullRequestUrl | None:
    return pull_request_url(value) if value else None


@dataclass(frozen=True, slots=True)
class AlreadyCurrent:
    state: ClassVar[Literal[OutcomeState.ALREADY_CURRENT]] = OutcomeState.ALREADY_CURRENT
    url: ClassVar[None] = None
    detail: ClassVar[str] = ""


@dataclass(frozen=True, slots=True)
class RolloutBlocked:
    state: ClassVar[Literal[OutcomeState.BLOCKED]] = OutcomeState.BLOCKED
    detail: str
    url: PullRequestUrl | None = None


@dataclass(frozen=True, slots=True)
class RolloutFailed:
    state: ClassVar[Literal[OutcomeState.ERROR]] = OutcomeState.ERROR
    url: ClassVar[None] = None
    detail: str


@dataclass(frozen=True, slots=True)
class RolloutMerged:
    state: ClassVar[Literal[OutcomeState.MERGED]] = OutcomeState.MERGED
    detail: ClassVar[str] = ""
    url: PullRequestUrl


@dataclass(frozen=True, slots=True)
class RolloutMissing:
    state: ClassVar[Literal[OutcomeState.MISSING]] = OutcomeState.MISSING
    detail: str
    url: PullRequestUrl | None = None


@dataclass(frozen=True, slots=True)
class PullRequestOpen:
    state: ClassVar[Literal[OutcomeState.PR_OPEN]] = OutcomeState.PR_OPEN
    detail: ClassVar[str] = ""
    url: PullRequestUrl


@dataclass(frozen=True, slots=True)
class WouldCreateBranch:
    state: ClassVar[Literal[OutcomeState.WOULD_CREATE]] = OutcomeState.WOULD_CREATE
    url: ClassVar[None] = None
    branch: str

    @property
    def detail(self) -> str:
        return self.branch


type RolloutResult = (
    AlreadyCurrent
    | RolloutBlocked
    | RolloutFailed
    | RolloutMerged
    | RolloutMissing
    | PullRequestOpen
    | WouldCreateBranch
)


@dataclass(frozen=True)
class Outcome:
    consumer: Consumer
    result: RolloutResult
    elapsed_seconds: float | None = None

    @property
    def state(self) -> OutcomeState:
        match self.result:
            case (
                AlreadyCurrent()
                | RolloutBlocked()
                | RolloutFailed()
                | RolloutMerged()
                | RolloutMissing()
                | PullRequestOpen()
                | WouldCreateBranch()
            ):
                return self.result.state
            case unreachable:
                assert_never(unreachable)

    @property
    def url(self) -> str:
        return self.result.url or ""

    @property
    def detail(self) -> str:
        return self.result.detail

    def as_dict(self) -> dict[str, str | float | None]:
        return {
            "name": self.consumer.name,
            "repository": self.consumer.repository,
            "branch": self.consumer.branch,
            "state": self.state.value,
            "url": self.url or None,
            "detail": self.detail or None,
            "elapsedSeconds": self.elapsed_seconds,
        }


@dataclass(frozen=True)
class Plan:
    source_sha: str
    outcomes: tuple[Outcome, ...]


@dataclass(frozen=True)
class NewBranch:
    kind: ClassVar[Literal["new"]] = "new"
    previous_sha: ClassVar[None] = None
    branch: str


@dataclass(frozen=True)
class ExistingManagedBranch:
    kind: ClassVar[Literal["existing-managed"]] = "existing-managed"
    branch: str
    previous_sha: str
    previous_tree: str
    previous_base: str


type BranchPreparation = NewBranch | ExistingManagedBranch


class ProvisionedTools(NamedTuple):
    environment: Mapping[str, str]
    command_prefix: tuple[str, ...]


class ReactDoctorPolicy(NamedTuple):
    config: bytes | None
    package_pin: str | None


def load_registry(path: Path) -> tuple[Consumer, ...]:
    with path.open("rb") as stream:
        parsed: object = tomllib.load(stream)
    if not is_object(parsed):
        msg = f"rollout registry must be a TOML table: {path}"
        raise RolloutError(msg)
    raw = parsed
    if raw.get("schema") != 1:
        msg = f"unsupported registry schema in {path}"
        raise RolloutError(msg)
    entries_value = raw.get("consumer")
    if not is_array(entries_value) or not entries_value:
        msg = "the rollout registry must contain at least one consumer"
        raise RolloutError(msg)
    consumers = [_registry_consumer(entry_value) for entry_value in entries_value]
    identities = tuple((item.repository, item.branch) for item in consumers)
    if len(set(identities)) != len(consumers):
        msg = "registry consumers must have unique repository and branch identities"
        raise RolloutError(msg)
    if sum(item.auto_merge for item in consumers) > 1:
        msg = "at most one consumer may enable rollout auto-merge"
        raise RolloutError(msg)
    return tuple(consumers)


def select_channel(consumers: Sequence[Consumer], channel: RolloutChannel) -> tuple[Consumer, ...]:
    ceiling = ROLLOUT_CHANNELS.index(channel)
    return tuple(item for item in consumers if ROLLOUT_CHANNELS.index(item.channel) <= ceiling)


def select_consumer(consumers: Sequence[Consumer], identity: str | None) -> tuple[Consumer, ...]:
    if identity is None:
        return tuple(consumers)
    selected = tuple(item for item in consumers if item.identity == identity)
    if not selected:
        msg = f"rollout consumer {identity!r} is not in the selected channel"
        raise RolloutError(msg)
    return selected


def validate_version(version: str) -> str:
    if not VERSION_RE.fullmatch(version):
        msg = f"invalid immutable version: {version!r}"
        raise RolloutError(msg)
    try:
        Version(version)
    except InvalidVersion as exc:
        msg = f"invalid immutable version: {version!r}"
        raise RolloutError(msg) from exc
    return version


def rollout_branch(version: str) -> str:
    validate_version(version)
    return "standards-rollout/current"


def pr_marker(consumer: Consumer, version: str) -> str:
    validate_version(version)
    return f"{PR_MARKER_PREFIX} repository={consumer.repository} base={consumer.branch} channel={consumer.channel} -->"


def desired_marker(version: str) -> str:
    return f"{DESIRED_MARKER_PREFIX}={validate_version(version)} -->"


def controller_marker() -> str | None:
    revision = os.environ.get("GITHUB_SHA", "")  # ruff: ignore[banned-api] — Actions names the controller revision.
    return f"{CONTROLLER_MARKER_PREFIX}={revision} -->" if re.fullmatch(r"[0-9a-f]{40}", revision) else None


def desired_version(body: str) -> str:
    markers = [line for line in body.splitlines() if DESIRED_MARKER_PREFIX in line]
    match = re.fullmatch(rf"{re.escape(DESIRED_MARKER_PREFIX)}=(.+) -->", markers[0]) if len(markers) == 1 else None
    if match is None:
        msg = "managed rollout PR must contain exactly one valid desired version marker"
        raise RolloutError(msg)
    try:
        return validate_version(match.group(1))
    except RolloutError as exc:
        msg = f"managed rollout PR desired version is invalid: {exc}"
        raise RolloutError(msg) from exc


ROLLOUT_DOWNGRADE_DETAIL = "refusing rollout downgrade"


def reject_rollout_downgrade(current: str, requested: str) -> None:
    if Version(validate_version(current)) > Version(validate_version(requested)):
        msg = f"{ROLLOUT_DOWNGRADE_DETAIL} from Standards {current} to {requested}"
        raise RolloutError(msg)


def includes_release(adopted: str | None, requested: str) -> bool:
    if adopted is None:
        return False
    try:
        return Version(adopted) >= Version(requested)
    except InvalidVersion:
        return False


def stdout(result: subprocess.CompletedProcess[str]) -> str:
    return (result.stdout or "").strip()


def json_result(result: subprocess.CompletedProcess[str]) -> Result[JsonValue, str]:
    rendered = stdout(result)
    try:
        parsed = parse_unique_json(rendered or "null")
    except ValueError:
        return Failure("command returned invalid or ambiguous JSON")
    return Success(parsed)


def verify_release(
    version: str,
    runner: CommandRunner,
    *,
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    version = validate_version(version)
    package: subprocess.CompletedProcess[str] | None = None
    for attempt in range(RELEASE_VISIBILITY_ATTEMPTS):
        package = runner.run(
            (
                "uvx",
                "--no-config",
                "--isolated",
                "--python",
                "3.14",
                "--refresh",
                "--from",
                f"code-standards=={version}",
                "code-standards",
                "--version",
            ),
            check=False,
        )
        match = re.fullmatch(r"code-standards\s+([0-9a-zA-Z.-]+)", stdout(package))
        if package.returncode == 0 and match is not None and match.group(1) == version:
            break
        if attempt + 1 < RELEASE_VISIBILITY_ATTEMPTS:
            sleep(RELEASE_VISIBILITY_DELAY.total_seconds())
    else:
        msg = f"PyPI artifact did not report version {version}"
        raise RolloutError(msg)
    return _published_tag_sha(version, runner, sleep=sleep)


def _published_tag_sha(version: str, runner: CommandRunner, *, sleep: Callable[[float], None]) -> str:
    tag = f"refs/tags/standards-v{version}"
    peeled = tag + "^{}"
    command = ("git", "ls-remote", SOURCE_REPOSITORY, tag, peeled)
    remote = runner.run(command)
    for _attempt in range(1, RELEASE_VISIBILITY_ATTEMPTS):
        if stdout(remote):
            break
        sys.stderr.write(f"Waiting for immutable Standards tag standards-v{version}\n")
        sleep(RELEASE_VISIBILITY_DELAY.total_seconds())
        remote = runner.run(command)
    refs = {
        fields[1]: fields[0] for line in stdout(remote).splitlines() if len(fields := line.split()) == LS_REMOTE_FIELDS
    }
    sha = refs.get(peeled)
    if (
        set(refs) != {tag, peeled}
        or sha is None
        or any(not re.fullmatch(r"[0-9a-f]{40}", ref) for ref in refs.values())
    ):
        msg = f"published tag standards-v{version} is absent or invalid"
        raise RolloutError(msg)
    return sha


def manifest_version(contents: str) -> str | None:
    try:
        parsed = tomllib.loads(contents)
    except tomllib.TOMLDecodeError:
        return None
    value = parsed.get("bundle", parsed.get("version"))
    return value if isinstance(value, str) else None


def base_manifest(
    consumer: Consumer,
    runner: CommandRunner,
    *,
    sleep: Callable[[float], None] = time.sleep,
) -> str | None:
    command = (
        "gh",
        "api",
        f"repos/{consumer.repository}/contents/{MANIFEST}",
        "--method",
        "GET",
        "-f",
        f"ref={consumer.branch}",
    )
    manifest_result: subprocess.CompletedProcess[str] | None = None
    failure_detail = ""
    failure_status = 0
    for attempt in range(BASE_MANIFEST_READ_ATTEMPTS):
        result = runner.run(command, check=False)
        if result.returncode == 0:
            manifest_result = result
            break
        failure_detail = "\n".join(value.strip() for value in (result.stdout, result.stderr) if value)
        failure_status = result.returncode
        if "HTTP 404" in failure_detail:
            return None
        if attempt + 1 < BASE_MANIFEST_READ_ATTEMPTS:
            sleep(BASE_MANIFEST_READ_RETRY_DELAY.total_seconds())
    if manifest_result is None:
        failure_detail = failure_detail or f"gh api exited with status {failure_status}"
        msg = f"{consumer.name}: could not read {consumer.branch} {MANIFEST}: {failure_detail}"
        raise RolloutError(msg)
    payload = _require_success(json_result(manifest_result))
    if not is_object(payload):
        return None
    content = payload.get("content")
    if not isinstance(content, str):
        return None
    try:
        return base64.b64decode(content, validate=False).decode()
    except ValueError, UnicodeDecodeError:
        return None


def pull_request(consumer: Consumer, version: str, runner: CommandRunner) -> dict[str, JsonValue] | None:
    result = runner.run(
        (
            "gh",
            "pr",
            "list",
            "--repo",
            consumer.repository,
            "--state",
            "open",
            "--head",
            rollout_branch(version),
            "--json",
            "number,state,mergedAt,url,headRefName,baseRefName,headRefOid,body,isCrossRepository,headRepository,headRepositoryOwner",
            "--limit",
            "2",
        )
    )
    payload = _require_success(json_result(result))
    if not isinstance(payload, list):
        msg = f"{consumer.name}: managed rollout PR lookup did not return an array"
        raise RolloutError(msg)
    if not payload:
        return None
    if len(payload) != 1:
        msg = f"{consumer.name}: multiple rollout PRs exist for {rollout_branch(version)}"
        raise RolloutError(msg)
    first = payload[0]
    if not isinstance(first, dict):
        msg = f"{consumer.name}: managed rollout PR lookup did not return a pull request"
        raise RolloutError(msg)
    return first


def pull_identity_matches(consumer: Consumer, version: str, pull: Mapping[str, object]) -> bool:
    return (
        pull.get("headRefName") == rollout_branch(version)
        and pull.get("baseRefName") == consumer.branch
        and pr_marker(consumer, version) in str(pull.get("body", ""))
    )


def same_repository_pull(consumer: Consumer, pull: Mapping[str, JsonValue]) -> bool:
    try:
        origin = _OpenPullOrigin.model_validate(pull, strict=True)
    except ValidationError:
        return False
    return (
        origin.is_cross_repository is False
        and f"{origin.owner_login}/{origin.repository_name}".casefold() == consumer.repository.casefold()
    )


type _NonEmptyStr = Annotated[str, StringConstraints(min_length=1)]


class _OpenPullOrigin(BaseModel, frozen=True):
    is_cross_repository: bool = Field(validation_alias="isCrossRepository")
    repository_name: _NonEmptyStr = Field(validation_alias=AliasPath("headRepository", "name"))
    owner_login: _NonEmptyStr = Field(validation_alias=AliasPath("headRepositoryOwner", "login"))


def closed_rollout_decline(consumer: Consumer, version: str, runner: CommandRunner) -> Outcome | None:
    head = quote(f"{consumer.repository.partition('/')[0]}:{rollout_branch(version)}", safe="")
    endpoint = f"repos/{consumer.repository}/pulls?state=closed&head={head}&base={quote(consumer.branch, safe='')}&per_page=100"
    try:
        result = runner.run(("gh", "api", "--method", "GET", "--paginate", endpoint), check=False)
        pages = parse_json_documents(stdout(result)) if result.returncode == 0 else None
        return _closed_history_decline(consumer, version, pages)
    except OSError, RolloutError, ValueError:
        return Outcome(consumer, RolloutBlocked(CLOSED_ROLLOUT_UNAVAILABLE))


def _closed_history_decline(consumer: Consumer, version: str, pages: JsonValue) -> Outcome | None:
    if not isinstance(pages, list) or not pages:
        raise RolloutError(CLOSED_ROLLOUT_UNAVAILABLE)
    for page in pages:
        if not isinstance(page, list):
            raise RolloutError(CLOSED_ROLLOUT_UNAVAILABLE)
        for pull in page:
            if (declined := _closed_pull_decline(consumer, version, pull)) is not None:
                return declined
    return None


def _closed_pull_decline(consumer: Consumer, version: str, pull: JsonValue) -> Outcome | None:
    if not isinstance(pull, dict):
        raise RolloutError(CLOSED_ROLLOUT_UNAVAILABLE)
    head, base = pull.get("head"), pull.get("base")
    repositories = (_closed_pull_repository(head), _closed_pull_repository(base))
    references = (_closed_pull_ref(head), _closed_pull_ref(base))
    if _closed_pull_has_foreign_reference(consumer, version, repositories, references):
        return None
    body_value = pull.get("body")
    body = body_value if isinstance(body_value, str) else ""
    if pr_marker(consumer, version) not in body:
        return None
    merged_at = pull.get("merged_at")
    if isinstance(merged_at, str) and merged_at:
        return None
    ownership = [line for line in body.splitlines() if PR_MARKER_PREFIX in line]
    if ownership != [pr_marker(consumer, version)]:
        raise RolloutError(CLOSED_ROLLOUT_UNAVAILABLE)
    if desired_version(body) != version:
        return None
    url = pull.get("html_url")
    if not isinstance(url, str) or not url:
        raise RolloutError(CLOSED_ROLLOUT_UNAVAILABLE)
    if (
        any(name is None for name in (*repositories, *references))
        or pull.get("state") != "closed"
        or "merged_at" not in pull
        or merged_at is not None
    ):
        raise RolloutError(CLOSED_ROLLOUT_UNAVAILABLE)
    return Outcome(
        consumer,
        RolloutBlocked(
            "managed rollout was closed without merging for this version; reopen that PR to retry",
            url=known_pull_request_url(url),
        ),
    )


def _closed_pull_has_foreign_reference(
    consumer: Consumer,
    version: str,
    repositories: tuple[str | None, str | None],
    references: tuple[str | None, str | None],
) -> bool:
    expected_references = (rollout_branch(version), consumer.branch)
    return any(name is not None and name.casefold() != consumer.repository.casefold() for name in repositories) or any(
        name is not None and name != expected for name, expected in zip(references, expected_references, strict=True)
    )


def _closed_pull_repository(reference: JsonValue) -> str | None:
    repository = reference.get("repo") if isinstance(reference, dict) else None
    name = repository.get("full_name") if isinstance(repository, dict) else None
    return name if isinstance(name, str) and name else None


def _closed_pull_ref(reference: JsonValue) -> str | None:
    name = reference.get("ref") if isinstance(reference, dict) else None
    return name if isinstance(name, str) and name else None


def live_consumer_base_sha(consumer: Consumer, runner: CommandRunner) -> Result[str, str]:
    ref = quote(f"heads/{consumer.branch}", safe="")
    result = runner.run(
        ("gh", "api", f"repos/{consumer.repository}/git/ref/{ref}"),
        check=False,
    )
    if result.returncode != 0:
        return Failure("managed rollout current consumer base ref could not be read")
    match json_result(result):
        case Failure():
            return Failure("managed rollout current consumer base ref is malformed")
        case Success(payload):
            target = payload.get("object") if is_object(payload) else None
    target_type = target.get("type") if is_object(target) else None
    sha = target.get("sha") if is_object(target) else None
    if target_type != "commit" or not isinstance(sha, str) or re.fullmatch(r"[0-9a-f]{40}", sha) is None:
        return Failure("managed rollout current consumer base ref has no valid commit SHA")
    return Success(sha)


def open_pull_commit_provenance(
    consumer: Consumer,
    pull: Mapping[str, object],
    runner: CommandRunner,
) -> Outcome | None:
    url = str(pull.get("url", ""))
    head_sha = pull.get("headRefOid")
    if not isinstance(head_sha, str) or re.fullmatch(r"[0-9a-f]{40}", head_sha) is None:
        return Outcome(
            consumer, RolloutBlocked("managed rollout PR has no valid head commit SHA", url=known_pull_request_url(url))
        )
    commit = runner.run(
        ("gh", "api", f"repos/{consumer.repository}/commits/{head_sha}"),
        check=False,
    )
    if commit.returncode != 0:
        return Outcome(
            consumer,
            RolloutBlocked("managed rollout commit provenance could not be read", url=known_pull_request_url(url)),
        )
    match json_result(commit):
        case Failure():
            return Outcome(
                consumer,
                RolloutBlocked("managed rollout commit provenance is malformed", url=known_pull_request_url(url)),
            )
        case Success(payload):
            parents_value = payload.get("parents") if is_object(payload) else None
    parents = parents_value if is_array(parents_value) else []
    parent_shas = tuple(sha for item in parents if is_object(item) and isinstance((sha := item.get("sha")), str))
    if len(parents) != 1 or len(parent_shas) != 1 or re.fullmatch(r"[0-9a-f]{40}", parent_shas[0]) is None:
        return Outcome(
            consumer,
            RolloutBlocked(
                "managed rollout head must be exactly one commit with one parent", url=known_pull_request_url(url)
            ),
        )
    commit_metadata = payload.get("commit") if is_object(payload) else None
    message = commit_metadata.get("message") if is_object(commit_metadata) else None
    tree = commit_metadata.get("tree") if is_object(commit_metadata) else None
    tree_sha = tree.get("sha") if is_object(tree) else None
    if not managed_tree_provenance_matches(message, tree_sha):
        return Outcome(
            consumer,
            RolloutBlocked("managed rollout commit tree provenance does not match", url=known_pull_request_url(url)),
        )
    return _live_base_provenance(consumer, runner, parent_sha=parent_shas[0], url=url)


def _live_base_provenance(consumer: Consumer, runner: CommandRunner, *, parent_sha: str, url: str) -> Outcome | None:
    match live_consumer_base_sha(consumer, runner):
        case Failure(error):
            return Outcome(consumer, RolloutBlocked(error, url=known_pull_request_url(url)))
        case Success(base_sha) if parent_sha != base_sha:
            return Outcome(
                consumer,
                RolloutMissing(
                    f"managed rollout commit parent {parent_sha} no longer matches current consumer base {base_sha}; "
                    "reconcile will refresh this managed PR",
                    url=known_pull_request_url(url),
                ),
            )
        case Success():
            return None


def pull_body_describes_head(pull: Mapping[str, object]) -> bool:
    return f"Head: `{pull.get('headRefOid')}`" in str(pull.get("body", ""))


def failed_verification_outcome(consumer: Consumer, pull: Mapping[str, object], runner: CommandRunner) -> Outcome:
    marker = controller_marker()
    unchanged = (
        marker is not None
        and marker in str(pull.get("body", ""))
        and pull_body_describes_head(pull)
        and open_pull_commit_provenance(consumer, pull, runner) is None
    )
    detail = VERIFICATION_UNCHANGED_DETAIL if unchanged else VERIFICATION_RETRY_DETAIL
    return Outcome(consumer, RolloutBlocked(detail, url=known_pull_request_url(str(pull.get("url", "")))))


def status_one(consumer: Consumer, version: str, runner: CommandRunner) -> Outcome:
    outcome = _managed_status(consumer, version, runner)
    unneeded_pull = outcome.url and (
        outcome.state is OutcomeState.MISSING
        or outcome.detail == VERIFICATION_RETRY_DETAIL
        or outcome.detail.startswith(ROLLOUT_DOWNGRADE_DETAIL)
    )
    if unneeded_pull and includes_release(manifest_version(base_manifest(consumer, runner) or ""), version):
        return Outcome(consumer, AlreadyCurrent())
    return outcome


def _managed_status(consumer: Consumer, version: str, runner: CommandRunner) -> Outcome:
    pull = pull_request(consumer, version, runner)
    if pull is None:
        adopted = manifest_version(base_manifest(consumer, runner) or "")
        if includes_release(adopted, version):
            return Outcome(consumer, AlreadyCurrent())
        if (declined := closed_rollout_decline(consumer, version, runner)) is not None:
            return declined
        return Outcome(consumer, RolloutMissing(f"base branch has {adopted or 'no readable manifest'}"))
    if not pull_identity_matches(consumer, version, pull):
        return Outcome(
            consumer,
            RolloutBlocked(
                "rollout PR ownership marker, head, or base does not match",
                url=known_pull_request_url(str(pull.get("url", ""))),
            ),
        )
    try:
        desired = desired_version(str(pull.get("body", "")))
        reject_rollout_downgrade(desired, version)
    except RolloutError as exc:
        return Outcome(consumer, RolloutBlocked(str(exc), url=known_pull_request_url(str(pull.get("url", "")))))
    if desired != version:
        if (declined := closed_rollout_decline(consumer, version, runner)) is not None:
            return declined
        return Outcome(
            consumer,
            RolloutMissing(
                "open managed PR targets an older Standards release",
                url=known_pull_request_url(str(pull.get("url", ""))),
            ),
        )
    if VERIFICATION_FAILED_MARKER in str(pull.get("body", "")):
        return failed_verification_outcome(consumer, pull, runner)
    if (
        pull.get("mergedAt") is None
        and (unsettled := _unsettled_provenance(consumer, version, pull, runner)) is not None
    ):
        return unsettled
    if pull.get("mergedAt") is None and not pull_body_describes_head(pull):
        return Outcome(
            consumer,
            RolloutMissing(
                "managed rollout PR body describes an older head; reconcile will rewrite it",
                url=known_pull_request_url(str(pull.get("url", ""))),
            ),
        )
    url = pull_request_url(str(pull.get("url", "")))
    result = RolloutMerged(url) if pull.get("mergedAt") else PullRequestOpen(url)
    return Outcome(consumer, result)


def _unsettled_provenance(
    consumer: Consumer, version: str, pull: Mapping[str, object], runner: CommandRunner
) -> Outcome | None:
    provenance = open_pull_commit_provenance(consumer, pull, runner)
    base_moved = provenance is not None and provenance.state is OutcomeState.MISSING
    if not base_moved or not _keeps_a_person_approval(consumer, pull, runner):
        return provenance
    adopted = includes_release(manifest_version(base_manifest(consumer, runner) or ""), version)
    return provenance if adopted else None


def _keeps_a_person_approval(consumer: Consumer, pull: Mapping[str, object], runner: CommandRunner) -> bool:
    endpoint = f"repos/{consumer.repository}/pulls/{pull.get('number')}"
    reviews = _github_text(
        f"{endpoint}/reviews?per_page={pull_approval.REVIEW_PAGE_SIZE}", pull_approval.REVIEW_PROJECTION, runner
    )
    approvers = pull_approval.unopposed_approvers(reviews, head_sha=str(pull.get("headRefOid")))
    kept = any(
        pull_approval.may_merge(
            _github_text(
                f"repos/{consumer.repository}/collaborators/{quote(login, safe='')}/permission",
                pull_approval.PERMISSION_PROJECTION,
                runner,
            )
        )
        for login in approvers
    ) and pull_approval.can_merge_without_a_new_base(
        pull_approval.settled_merge_state(
            lambda: _github_text(endpoint, pull_approval.MERGE_STATE_PROJECTION, runner), wait=time.sleep
        )
    )
    if kept:
        progress(consumer, f"keeping {endpoint}: a person approved its head, and a rebuild would drop the approval")
    return kept


def _github_text(endpoint: str, projection: str, runner: CommandRunner) -> str:
    response = runner.run(("gh", "api", endpoint, "--jq", projection), check=False)
    return response.stdout if response.returncode == 0 else ""


def status(version: str, consumers: Sequence[Consumer], runner: CommandRunner, *, jobs: int = 1) -> tuple[Outcome, ...]:
    validate_version(version)
    return map_consumers(consumers, lambda item: status_one(item, version, runner), jobs=jobs)


def consumer_outcome(consumer: Consumer, operation: Callable[[Consumer], Outcome]) -> Outcome:
    started = monotonic()
    try:
        outcome = operation(consumer)
    except ConsumerBaseMovedError as exc:
        outcome = Outcome(consumer, RolloutMissing(str(exc)))
    except subprocess.CalledProcessError as exc:
        outcome = Outcome(consumer, RolloutFailed(process_failure_detail(exc)))
    except (OSError, RolloutError) as exc:
        outcome = Outcome(consumer, RolloutFailed(str(exc)))
    return replace(outcome, elapsed_seconds=round(monotonic() - started, 3))


def map_consumers(
    consumers: Sequence[Consumer], operation: Callable[[Consumer], Outcome], *, jobs: int
) -> tuple[Outcome, ...]:
    if not 1 <= jobs <= MAX_CONCURRENT_CONSUMERS:
        msg = "rollout jobs must be between 1 and 16"
        raise RolloutError(msg)
    if jobs == 1 or len(consumers) <= 1:
        return tuple(consumer_outcome(item, operation) for item in consumers)

    def run_consumer(item: Consumer) -> Outcome:
        return consumer_outcome(item, operation)

    with ThreadPoolExecutor(max_workers=min(jobs, len(consumers)), thread_name_prefix="rollout") as pool:
        return tuple(pool.map(run_consumer, consumers))


def changed_paths(
    repo: Path, runner: CommandRunner, *, deletions: frozenset[str] = MANAGED_DELETIONS
) -> tuple[str, ...]:
    result = runner.run(("git", "status", "--porcelain=v1", "-z", "--untracked-files=all"), cwd=repo)
    fields = [field for field in (result.stdout or "").split("\0") if field]
    paths: list[str] = []
    index = 0
    while index < len(fields):
        record = fields[index]
        if len(record) < PORCELAIN_RECORD_MINIMUM:
            msg = "git returned an invalid porcelain status record"
            raise RolloutError(msg)
        state, path = record[:2], record[_PORCELAIN_PATH_OFFSET:]
        if "R" in state or ("D" in state and path not in deletions):
            msg = f"update may not delete or rename files: {path}"
            raise RolloutError(msg)
        paths.append(path)
        index += 2 if "R" in state or "C" in state else 1
    return tuple(paths)


def committed_paths(
    repo: Path, base: str, runner: CommandRunner, *, deletions: frozenset[str] = MANAGED_DELETIONS
) -> tuple[str, ...]:
    comparison = f"origin/{base}...HEAD"
    diff = ("git", "diff", "--no-renames", "--name-only", "-z")
    deleted = runner.run((*diff, "--diff-filter=D", comparison), cwd=repo).stdout or ""
    unsafe_deletions = tuple(path for path in deleted.split("\0") if path and path not in deletions)
    if unsafe_deletions:
        msg = f"rollout branch may not delete or rename files: {', '.join(unsafe_deletions)}"
        raise RolloutError(msg)
    changed = runner.run((*diff, comparison), cwd=repo).stdout or ""
    return tuple(path for path in changed.split("\0") if path)


def reject_git_metadata(
    repo: Path,
    paths: Sequence[str],
    runner: CommandRunner,
    *,
    comparison: str = "",
) -> None:
    diff_args = (comparison,) if comparison else ()
    summary = stdout(runner.run(("git", "diff", "--summary", *diff_args), cwd=repo))
    if "mode change" in summary or "create mode 120000" in summary:
        msg = "update may not change file modes or create symlinks"
        raise RolloutError(msg)
    numbers = stdout(runner.run(("git", "diff", "--numstat", *diff_args, "--", *paths), cwd=repo))
    if any(line.startswith("-\t-\t") for line in numbers.splitlines()):
        msg = "update may not add or modify binary files"
        raise RolloutError(msg)
    tracked_result = runner.run(("git", "ls-files", "-z", "--", *paths), cwd=repo)
    tracked_paths = frozenset((tracked_result.stdout or "").split("\0"))
    for relative in paths:
        candidate = repo / relative
        untracked_executable = (
            relative not in tracked_paths
            and candidate.exists()
            and bool(stat.S_IMODE(candidate.stat().st_mode) & stat.S_IXUSR)
        )
        if candidate.is_symlink() or untracked_executable:
            msg = f"update may not create symlinks or executable files: {relative}"
            raise RolloutError(msg)
        if candidate.is_file() and b"\0" in candidate.read_bytes()[:_BINARY_PROBE_BYTES]:
            msg = f"update may not add or modify binary files: {relative}"
            raise RolloutError(msg)


def native_bootstrap_rewrites(
    repo: Path,
    base_sha: str,
    paths: Sequence[str],
    runner: CommandRunner,
    *,
    version: str,
) -> dict[str, retirement.NativePinRewrite]:
    expected: dict[str, retirement.NativePinRewrite] = {}
    for relative, original in _tracked_native_bootstrap_blobs(repo, base_sha, paths, runner).items():
        match Path(relative).suffix:
            case ".sh":
                rewritten = launcher.rewrite_native_bootstrap_pin(original.contents, version=version)
            case ".py":
                rewritten = _rewrite_source_pins(original.contents, version=version)
            case _:
                rewritten = _rewrite_native_action_pin(original.contents, version=version)
        if rewritten is not None:
            expected[relative] = retirement.NativePinRewrite(rewritten, original.mode)
    return expected


def _rewrite_source_pins(source: bytes, *, version: str) -> bytes | None:
    installed = adoption_manifest.installed_versions()
    if installed.get("code-standards") != version:
        return None
    try:
        update = adoption_doctor.rewrite_version_pins(source.decode("utf-8"), installed)
    except UnicodeError:
        return None
    return update.contents.encode("utf-8") if update.packages else None


def _rewrite_native_action_pin(source: bytes, *, version: str) -> bytes | None:
    try:
        text = source.decode("utf-8")
        document = compose_yaml(text)
    except UnicodeError, yaml.YAMLError, RecursionError:
        return None
    runs = _yaml_member(document, "runs")
    using = _yaml_member(runs, "using")
    steps = _yaml_member(runs, "steps")
    if not isinstance(using, ScalarNode) or scalar_value(using) != "composite" or not isinstance(steps, SequenceNode):
        return None
    replacements: dict[tuple[int, int], str] = {}
    for step in sequence_items(steps):
        shell = _yaml_member(step, "shell")
        command = _yaml_member(step, "run")
        if not isinstance(shell, ScalarNode) or scalar_value(shell) != "bash" or not isinstance(command, ScalarNode):
            continue
        command_text = scalar_value(command)
        start, end = command.start_mark.index, command.end_mark.index
        if (
            command.style is not None
            or start < step.start_mark.index
            or end > step.end_mark.index
            or text[start:end] != command_text
        ):
            continue
        rewritten = launcher.rewrite_native_bootstrap_pin(command_text.encode("utf-8"), version=version)
        if rewritten is not None:
            replacements[start, end] = rewritten.decode("utf-8")
    for (start, end), replacement in sorted(replacements.items(), reverse=True):
        text = text[:start] + replacement + text[end:]
    return text.encode("utf-8") if replacements else None


def _yaml_member(node: Node | None, name: str) -> Node | None:
    if not isinstance(node, MappingNode):
        return None
    values = [value for key, value in mapping_items(node) if isinstance(key, ScalarNode) and scalar_value(key) == name]
    return values[0] if len(values) == 1 else None


def validate_rollout_native_pins(
    repo: Path,
    expected: Mapping[str, retirement.NativePinRewrite],
    runner: CommandRunner,
    *,
    revision: str = "",
) -> Result[frozenset[str], str]:
    try:
        permitted = retirement.validate_native_pins(repo, expected)
    except ValueError as exc:
        return Failure(str(exc))
    if revision and _tracked_native_bootstrap_blobs(repo, revision, tuple(expected), runner) != expected:
        return Failure("committed native bootstrap pin rewrite differs from the immutable-base expectation")
    return Success(permitted)


def prepare_unused_oxlint_directives(
    repo: Path,
    runner: CommandRunner,
    tool_prefix: tuple[str, ...],
    *,
    environment: Mapping[str, str],
    version: str,
    base_sha: str,
    preserve_baselines: bool = False,
    update_postimages: Mapping[str, bytes] = MappingProxyType({}),
    update_paths: Sequence[str] = (),
) -> Mapping[str, oxlint_directives.SourcePostimage]:
    if preserve_baselines:
        return _NO_DIRECTIVE_REWRITES
    adopted = adoption_manifest.load(repo)
    if adopted is None or adoption_lifecycle.TYPESCRIPT_CAPABILITY not in adopted.enabled_capabilities:
        return _NO_DIRECTIVE_REWRITES
    if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", base_sha) is None:
        msg = "unused directive cleanup requires the exact immutable consumer base"
        raise RolloutError(msg)
    native_environment = native_byte_bridge.child_environment(environment)
    selected = tuple(
        relative
        for relative in _tracked_files(repo, runner, native_environment)
        if oxlint.is_oxlint_source(Path(relative), include_config_sources=True)
    )
    run_native = _native_runner(runner, tool_prefix, native_environment)
    try:
        expected = oxlint_directives.plan(repo, selected, run=run_native, owned=update_paths)
    except (OSError, TypeError, ValueError) as exc:
        msg = f"canonical unused Oxlint directive cleanup is invalid: {exc}"
        raise RolloutError(msg) from exc
    if expected and version != _controller_version:
        msg = f"unused directive planning requires controller {version}; running {_controller_version}"
        raise RolloutError(msg)
    _require_update_postimages(expected, update_postimages)
    try:
        _validate_directive_tree(
            repo,
            {
                relative: (proof.before, proof.mode)
                for relative, proof in expected.items()
                if relative not in update_postimages
            },
            runner,
            revision=base_sha,
        )
        oxlint_directives.apply(repo, expected)
    except (OSError, TypeError, ValueError) as exc:
        msg = f"canonical unused Oxlint directive cleanup is invalid: {exc}"
        raise RolloutError(msg) from exc
    return expected


def _tracked_files(repo: Path, runner: CommandRunner, environment: Mapping[str, str]) -> tuple[str, ...]:
    listed = runner.run(
        ("git", "--no-optional-locks", "ls-files", "--cached", "-z"), cwd=repo, env=environment, check=False
    )
    if listed.returncode != 0:
        msg = "could not enumerate tracked consumer files"
        raise RolloutError(msg)
    return tuple(relative for relative in (listed.stdout or "").split("\0") if relative)


def _native_runner(
    runner: CommandRunner, tool_prefix: tuple[str, ...], environment: Mapping[str, str]
) -> Callable[[adoption_lifecycle.Command], subprocess.CompletedProcess[str]]:
    def run(command: adoption_lifecycle.Command) -> subprocess.CompletedProcess[str]:
        return runner.run((*tool_prefix, *command.argv), cwd=command.cwd, env=environment, check=False)

    return run


def _require_update_postimages(
    expected: Mapping[str, oxlint_directives.SourcePostimage], update_postimages: Mapping[str, bytes]
) -> None:
    if any(
        update_postimages[relative] != proof.before
        for relative, proof in expected.items()
        if relative in update_postimages
    ):
        msg = "canonical unused Oxlint directive cleanup does not start from the proven update postimage"
        raise RolloutError(msg)


class TypescriptMigration(NamedTuple):
    rewrites: Mapping[str, bytes] = MappingProxyType({})
    deletions: frozenset[str] = frozenset()
    formats: str | None = None
    regenerates_baseline: bool = False


def expected_typescript_migration(
    repo: Path, managed_paths: frozenset[str], *, target_version: str = _controller_version
) -> TypescriptMigration:
    adopted = load_consumer_manifest(repo, for_setup=True)
    if adopted is None or adoption_lifecycle.TYPESCRIPT_CAPABILITY not in adopted.enabled_capabilities:
        return TypescriptMigration()
    repository = repo.resolve()
    root = (repository / adopted.typescript_dest).resolve()
    try:
        migration = typescript_migration.plan(repository, root, adoption_doctor.authored_files(repository))
        seeding = typescript_tooling.plan_oxfmt_config(root)
    except (OSError, TypeError, ValueError) as exc:
        msg = f"could not plan the canonical TypeScript migration: {exc}"
        raise RolloutError(msg) from exc
    rewrites = {
        relative: contents.encode("utf-8")
        for path, contents in migration.writes
        if (relative := path.relative_to(repository).as_posix()) not in managed_paths
    }
    seeds_formatter = not (root / OXFMT_ENTRYPOINT).is_file()
    deletions = {path.relative_to(repository).as_posix() for path in (*migration.deletes, *seeding.deletes)}
    if (rewrites or deletions) and target_version != _controller_version:
        msg = (
            f"TypeScript migration planning requires controller {target_version}; running {_controller_version}. "
            "Run the rollout controller from the exact target bundle."
        )
        raise RolloutError(msg)
    return TypescriptMigration(
        MappingProxyType(rewrites),
        frozenset(deletions),
        root.relative_to(repository).as_posix() if seeds_formatter else None,
        regenerates_baseline=oxlint.oxlint_config(root) is None,
    )


def prove_typescript_migration(
    candidates: Sequence[str],
    expected: TypescriptMigration,
    *,
    read: Callable[[str], bytes],
    base: Callable[[Sequence[str]], Mapping[str, bytes]],
    format_source: Callable[[str, bytes], bytes],
) -> dict[str, bytes]:
    formats = expected.formats
    formatted = (
        tuple(
            relative
            for relative in candidates
            if relative not in expected.rewrites and (formats == "." or relative.startswith(f"{formats}/"))
        )
        if formats is not None
        else ()
    )
    preimages = {**base(formatted), **expected.rewrites}
    proved: dict[str, bytes] = {}
    for relative in candidates:
        preimage = preimages.get(relative)
        if preimage is None:
            continue
        current = read(relative)
        if current == preimage or (formats is not None and format_source(relative, preimage) == current):
            proved[relative] = current
    return proved


def validate_typescript_migration(
    repo: Path,
    proved: Mapping[str, bytes],
    directive_rewrites: Mapping[str, oxlint_directives.SourcePostimage] = _NO_DIRECTIVE_REWRITES,
    deletions: frozenset[str] = frozenset(),
) -> frozenset[str]:
    for relative, contents in proved.items():
        path = repo / relative
        directive = directive_rewrites.get(relative)
        expected = contents if directive is None else directive.after
        if path.is_symlink() or not path.is_file() or path.read_bytes() != expected:
            msg = f"source differs from its canonical TypeScript migration postimage: {relative}"
            raise RolloutError(msg)
    deleted = {relative for relative in deletions if not (repo / relative).exists(follow_symlinks=False)}
    return frozenset(proved) | deleted


def _prove_update_migration(
    repo: Path,
    expected: TypescriptMigration,
    *,
    worktree_paths: Sequence[str],
    allowed_paths: frozenset[str],
    runner: CommandRunner,
    tool_prefix: tuple[str, ...],
    environment: Mapping[str, str],
    base_sha: str,
) -> dict[str, bytes]:
    if expected.formats is not None and not (repo / expected.formats / OXFMT_ENTRYPOINT).is_file():
        expected = expected._replace(formats=None)
    candidates = tuple(
        relative
        for relative in worktree_paths
        if relative not in allowed_paths and relative not in expected.deletions and (repo / relative).is_file()
    )
    if not candidates:
        return {}
    native_environment = native_byte_bridge.child_environment(environment)
    tracked = frozenset((*_tracked_files(repo, runner, native_environment), *worktree_paths))
    runtimes: dict[Path, directive_formatter.RuntimeProof] = {}
    run_native = _native_runner(runner, tool_prefix, native_environment)

    def format_source(relative: str, source: bytes) -> bytes:
        owner = directive_formatter.select(
            repo.resolve(),
            relative,
            tracked,
            runtimes=runtimes,
            _node=lambda cwd: native_byte_bridge.resolve_node(cwd, run=run_native),
        )
        result = native_byte_bridge.run_bytes(owner.invocation, source, run=run_native)
        directive_formatter.validate(owner)
        if result.returncode != 0:
            msg = f"oxfmt could not format the base of {relative}"
            raise RolloutError(msg)
        return result.stdout

    try:
        return prove_typescript_migration(
            candidates,
            expected,
            read=lambda relative: (repo / relative).read_bytes(),
            base=lambda paths: {
                relative: rewrite.contents
                for relative, rewrite in _tracked_text_blobs(repo, base_sha, paths, runner).items()
            },
            format_source=format_source,
        )
    except (OSError, ValueError) as exc:
        msg = f"canonical TypeScript migration proof is invalid: {exc}"
        raise RolloutError(msg) from exc


def validate_rollout_directives(
    repo: Path,
    expected: Mapping[str, oxlint_directives.SourcePostimage],
    runner: CommandRunner,
    *,
    revision: str = "",
) -> Result[frozenset[str], str]:
    try:
        permitted = oxlint_directives.validate(repo, expected)
    except OSError, TypeError, ValueError:
        return Failure("source differs from its immutable native Oxlint directive postimage")
    if revision and permitted:
        _validate_directive_tree(
            repo,
            {relative: (proof.after, proof.mode) for relative, proof in expected.items()},
            runner,
            revision=revision,
        )
    return Success(permitted)


def _validate_directive_tree(
    repo: Path,
    expected: Mapping[str, tuple[bytes, int]],
    runner: CommandRunner,
    *,
    revision: str,
) -> None:
    if not expected:
        return
    if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}|HEAD", revision) is None:
        msg = "native directive proof requires an exact source revision"
        raise RolloutError(msg)
    tree = runner.run(
        (
            "git",
            "--literal-pathspecs",
            "--no-replace-objects",
            "ls-tree",
            "-r",
            "-z",
            revision,
            "--",
            *sorted(expected),
        ),
        cwd=repo,
    )
    observed: set[str] = set()
    for entry in (tree.stdout or "").split("\0"):
        if not entry:
            continue
        metadata, separator, relative = entry.partition("\t")
        fields = metadata.split()
        if not separator or len(fields) != _TREE_RECORD_FIELDS:
            msg = "committed directive tree record is malformed"
            raise RolloutError(msg)
        mode, kind, object_id = fields
        if relative not in expected or relative in observed:
            msg = "committed directive tree contains an unexpected or duplicate path"
            raise RolloutError(msg)
        contents, permission_mode = expected[relative]
        wanted_mode = "100755" if permission_mode & 0o111 else "100644"
        wanted_id = _directive_blob_identity(contents, object_id)
        if kind != "blob" or mode != wanted_mode or object_id != wanted_id:
            msg = f"committed source differs from its native directive postimage: {relative}"
            raise RolloutError(msg)
        observed.add(relative)
    if observed != expected.keys():
        msg = "committed directive postimage paths are missing"
        raise RolloutError(msg)


def _directive_blob_identity(contents: bytes, object_id: str) -> str:
    payload = b"blob " + str(len(contents)).encode("ascii") + b"\0" + contents
    if re.fullmatch(r"[0-9a-f]{40}", object_id) is not None:
        return hashlib.sha1(payload, usedforsecurity=False).hexdigest()
    if re.fullmatch(r"[0-9a-f]{64}", object_id) is not None:
        return hashlib.sha256(payload).hexdigest()
    msg = "committed directive object identity is invalid"
    raise RolloutError(msg)


def _tracked_native_bootstrap_blobs(
    repo: Path, revision: str, paths: Sequence[str], runner: CommandRunner
) -> dict[str, retirement.NativePinRewrite]:
    selected = tuple(
        path
        for path in paths
        if Path(path).suffix in {".py", ".sh"}
        or (path.startswith(".github/actions/") and Path(path).name in {"action.yml", "action.yaml"})
    )
    return _tracked_text_blobs(repo, revision, selected, runner)


def _tracked_text_blobs(
    repo: Path, revision: str, selected: Sequence[str], runner: CommandRunner
) -> dict[str, retirement.NativePinRewrite]:
    if not selected:
        return {}
    result = runner.run(("git", "--no-replace-objects", "ls-tree", "-r", "-z", revision, "--", *selected), cwd=repo)
    selected_paths = frozenset(selected)
    blobs: dict[str, retirement.NativePinRewrite] = {}
    for entry in (result.stdout or "").split("\0"):
        if not entry:
            continue
        metadata, relative = entry.split("\t", maxsplit=1)
        mode, kind, object_id = metadata.split()
        if relative not in selected_paths or mode not in {"100644", "100755"} or kind != "blob":
            continue
        try:
            contents = (
                runner.run(("git", "--no-replace-objects", "cat-file", "blob", object_id), cwd=repo).stdout or ""
            ).encode("utf-8")
        except UnicodeError:
            continue
        identity = hashlib.sha1(
            b"blob " + str(len(contents)).encode() + b"\0" + contents, usedforsecurity=False
        ).hexdigest()
        if b"\0" not in contents and identity == object_id:
            blobs[relative] = retirement.NativePinRewrite(contents, mode)
    return blobs


def reject_unsafe_diff(
    paths: Sequence[str],
    *,
    allowed_source_paths: frozenset[str] = frozenset(),
    allowed_workflow_paths: frozenset[str] = frozenset(),
    allowed_baseline_paths: frozenset[str] = frozenset(),
    allowed_paths: frozenset[str] = DEFAULT_ALLOWED_ROLLOUT_PATHS,
) -> None:
    if not paths:
        msg = "the update produced no changes but the base manifest is not current"
        raise RolloutError(msg)
    unsafe: list[str] = []
    for rendered in paths:
        path = Path(rendered)
        lowered = rendered.lower()
        workflow_is_unsafe = (
            rendered.startswith(".github/workflows/")
            and rendered not in MANAGED_WORKFLOW_PATHS
            and rendered not in allowed_workflow_paths
        )
        source_is_unsafe = (
            rendered not in allowed_source_paths and rendered not in allowed_paths and path.suffix in SOURCE_SUFFIXES
        )
        baseline_is_unsafe = _BASELINE_PATH_WORD in lowered and rendered not in allowed_baseline_paths
        path_is_unsafe = (
            rendered not in allowed_paths
            and rendered not in allowed_baseline_paths
            and rendered not in allowed_workflow_paths
            and rendered not in allowed_source_paths
        )
        if (
            workflow_is_unsafe
            or source_is_unsafe
            or baseline_is_unsafe
            or path_is_unsafe
            or _EXCLUSION_PATH_WORD in lowered
        ):
            unsafe.append(rendered)
    if unsafe:
        msg = "update touched protected paths: " + ", ".join(unsafe)
        raise RolloutError(msg)


def amend_safe_changes(
    repo: Path,
    runner: CommandRunner,
    *,
    version: str,
    allowed_workflow_paths: frozenset[str],
    allowed_baseline_paths: frozenset[str] = frozenset(),
    allowed_paths: frozenset[str] = DEFAULT_ALLOWED_ROLLOUT_PATHS,
    native_pin_rewrites: Mapping[str, retirement.NativePinRewrite] | None = None,
    directive_rewrites: Mapping[str, oxlint_directives.SourcePostimage] = _NO_DIRECTIVE_REWRITES,
) -> bool:
    native_paths = _require_success(validate_rollout_native_pins(repo, native_pin_rewrites or {}, runner))
    directive_paths = _require_success(validate_rollout_directives(repo, directive_rewrites, runner))
    paths = changed_paths(repo, runner)
    if not paths:
        return False
    reject_unsafe_diff(
        paths,
        allowed_source_paths=native_paths | directive_paths,
        allowed_workflow_paths=allowed_workflow_paths,
        allowed_baseline_paths=allowed_baseline_paths,
        allowed_paths=allowed_paths,
    )
    reject_git_metadata(repo, paths, runner)
    runner.run(("git", "add", "--", *paths), cwd=repo)
    message = managed_commit_message(version, staged_tree_sha(repo, runner))
    runner.run(
        ("git", "-c", "core.hooksPath=/dev/null", "commit", "--amend", "-m", message),
        cwd=repo,
    )
    _require_success(validate_rollout_directives(repo, directive_rewrites, runner, revision="HEAD"))
    return True


def remote_branch_sha(repo: Path, branch: str, runner: CommandRunner) -> str | None:
    result = runner.run(("git", "ls-remote", "--heads", "origin", branch), cwd=repo)
    fields = stdout(result).split()
    return fields[0] if len(fields) == LS_REMOTE_FIELDS else None


def force_with_lease(branch: str, previous_sha: str | None) -> str:
    return f"--force-with-lease=refs/heads/{branch}:{previous_sha or ''}"


def staged_tree_sha(repo: Path, runner: CommandRunner) -> str:
    tree_sha = stdout(runner.run(("git", "write-tree"), cwd=repo))
    if re.fullmatch(r"[0-9a-f]{40}", tree_sha) is None:
        msg = "generated rollout tree did not resolve to a full Git object ID"
        raise RolloutError(msg)
    return tree_sha


def managed_commit_message(version: str, tree_sha: str) -> str:
    validate_version(version)
    if re.fullmatch(r"[0-9a-f]{40}", tree_sha) is None:
        msg = "generated rollout tree provenance is not a full Git object ID"
        raise RolloutError(msg)
    return f"{BOT_COMMIT_PREFIX}{version}\n\n{MANAGED_TRAILER}\n{MANAGED_TREE_TRAILER_PREFIX}{tree_sha}"


def managed_tree_provenance_matches(message: object, tree_sha: object) -> bool:
    if not isinstance(message, str) or not isinstance(tree_sha, str):
        return False
    declared_trees = re.findall(
        rf"(?m)^{re.escape(MANAGED_TREE_TRAILER_PREFIX)}([0-9a-f]{{40}})$",
        message,
    )
    return message.startswith(BOT_COMMIT_PREFIX) and MANAGED_TRAILER in message and declared_trees == [tree_sha]


def base_movement_restart_reason(
    consumer: Consumer,
    expected_sha: str,
    live_sha: str,
    runner: CommandRunner,
    *,
    upgrade_paths: Collection[str],
) -> Result[str | None, str]:
    comparison = runner.run(
        (
            "gh",
            "api",
            f"repos/{consumer.repository}/compare/{expected_sha}...{live_sha}",
            "--jq",
            base_movement.COMPARE_PROJECTION,
        ),
        check=False,
    )
    if comparison.returncode != 0:
        return Failure("the changes between both bases could not be read")
    match base_movement.forward_changed_paths(comparison.stdout):
        case Failure(error):
            return Success(error)
        case Success(moved):
            touched = base_movement.paths_requiring_restart(
                moved, upgrade_paths=upgrade_paths, upgrade_names=MANAGED_ROLLOUT_NAMES | {MANIFEST}
            )
            return Success(
                f"it changed upgrade inputs: {', '.join(touched[:MAX_REPORTED_UPGRADE_INPUTS])}" if touched else None
            )


def _assert_base_movement_is_unrelated(
    consumer: Consumer,
    expected_sha: str,
    live_sha: str,
    runner: CommandRunner,
    *,
    phase: str,
    upgrade_paths: Collection[str],
) -> None:
    if live_sha == expected_sha:
        return
    match base_movement_restart_reason(consumer, expected_sha, live_sha, runner, upgrade_paths=upgrade_paths):
        case Success(reason) | Failure(reason):
            restart_reason = reason
    if restart_reason is None:
        progress(consumer, f"keeping base {expected_sha}: {live_sha} changed no upgrade input")
        return
    msg = (
        f"{consumer.name}: consumer base moved from {expected_sha} to {live_sha} {phase} verification; "
        f"{restart_reason}; reconcile will retry from the refreshed base"
    )
    raise ConsumerBaseMovedError(msg)


def assert_consumer_base_unchanged(
    repo: Path,
    consumer: Consumer,
    expected_sha: str,
    runner: CommandRunner,
    *,
    upgrade_paths: Collection[str],
) -> None:
    runner.run(("git", "fetch", "origin", consumer.branch), cwd=repo)
    live_sha = stdout(runner.run(("git", "rev-parse", "FETCH_HEAD"), cwd=repo))
    if re.fullmatch(r"[0-9a-f]{40}", live_sha) is None:
        msg = f"{consumer.name}: refreshed consumer base did not resolve to a full commit SHA"
        raise RolloutError(msg)
    _assert_base_movement_is_unrelated(
        consumer, expected_sha, live_sha, runner, phase="during", upgrade_paths=upgrade_paths
    )


def assert_consumer_base_current(
    consumer: Consumer, expected_sha: str, runner: CommandRunner, *, upgrade_paths: Collection[str]
) -> None:
    current_sha = _require_success(live_consumer_base_sha(consumer, runner))
    _assert_base_movement_is_unrelated(
        consumer, expected_sha, current_sha, runner, phase="before", upgrade_paths=upgrade_paths
    )


def unauthenticated_environment() -> dict[str, str]:
    environment = dict(os.environ)  # ruff: ignore[banned-api] — copy before scrubbing auth
    environment.pop("GH_TOKEN", None)
    environment.pop("GITHUB_TOKEN", None)
    inherited_virtual_env = environment.pop("VIRTUAL_ENV", None)
    environment.pop("UV_PROJECT_ENVIRONMENT", None)
    if inherited_virtual_env:
        virtual_bin = Path(inherited_virtual_env) / ("Scripts" if os.name == "nt" else "bin")
        environment["PATH"] = os.pathsep.join(
            entry for entry in environment.get("PATH", "").split(os.pathsep) if Path(entry) != virtual_bin
        )
    for name in tuple(environment):
        if name.startswith("STANDARDS_ROLLOUT_"):
            environment.pop(name)
    return environment


def consumer_verification_environment(environment: Mapping[str, str], base_sha: str) -> dict[str, str]:
    prepared = dict(environment)
    prepared["SARJ_STANDARDS_BASE"] = base_sha
    prepared.pop("SARJ_REACT_DOCTOR_BASE", None)
    return prepared


def authenticated_git_environment(environment: Mapping[str, str]) -> dict[str, str]:
    prepared = dict(environment)
    for name in ("GH_TOKEN", "GITHUB_TOKEN"):
        if value := os.environ.get(name):  # ruff: ignore[banned-api] — hookless Git transport only.
            prepared[name] = value
    return prepared


def assert_baseline_unchanged(path: Path | None, expected: bytes | None) -> None:
    if path is None:
        return
    if not path.is_file() or path.read_bytes() != expected:
        msg = f"consumer verification mutated controller-owned diagnostic baseline: {path}"
        raise RolloutError(msg)


def assert_baselines_unchanged(expected: Mapping[Path, bytes]) -> None:
    for path, contents in expected.items():
        assert_baseline_unchanged(path, contents)


def assert_preserved_baselines(repo: Path, expected: Mapping[Path, adoption_transaction.FileSnapshot]) -> None:
    if not expected:
        return
    paths = tuple(expected)
    adoption_transaction.validate_targets(repo, paths)
    current = adoption_transaction.FileTransaction.capture(
        repo, paths, mode=adoption_transaction.CaptureMode.EXPLICIT
    ).before
    if current != expected:
        msg = "consumer verification mutated controller-owned baseline bytes or metadata"
        raise RolloutError(msg)


@dataclass(frozen=True)
class PreservedBaselines:
    snapshots: Mapping[Path, adoption_transaction.FileSnapshot]
    refreshed: frozenset[str] = frozenset()


def refresh_preserved_provenance(
    repo: Path, expected: Mapping[Path, adoption_transaction.FileSnapshot], *, reviewed_next: bytes | None = None
) -> PreservedBaselines:
    if not expected:
        return PreservedBaselines(expected)
    paths = tuple(expected)
    adoption_transaction.validate_targets(repo, paths)
    current = adoption_transaction.FileTransaction.capture(
        repo, paths, mode=adoption_transaction.CaptureMode.EXPLICIT
    ).before
    diagnostic = _diagnostic_baseline_path(repo)
    for path, before in expected.items():
        after = current[path]
        if after != before and not (
            after.contents is not None
            and (before.contents is None or (before.mode, before.group) == (after.mode, after.group))
            and (
                (
                    path == diagnostic
                    and before.contents is not None
                    and diagnostic_baseline.provenance_only_change(before.contents, after.contents)
                )
                or (
                    path == repo / repository_baseline.PATH
                    and repository_baseline.compatible_policy_change(
                        repo, before.contents, after.contents, reviewed=reviewed_next
                    )
                )
            )
        ):
            msg = "consumer verification mutated controller-owned baseline bytes or metadata"
            raise RolloutError(msg)
    refreshed = frozenset(path.relative_to(repo).as_posix() for path in paths if current[path] != expected[path])
    return PreservedBaselines(current, refreshed)


def _diagnostic_baseline_path(repo: Path) -> Path | None:
    adopted = load_consumer_manifest(repo)
    return None if adopted is None or adopted.diagnostic_baseline is None else repo / adopted.diagnostic_baseline


def snapshot_consumer_baselines(
    repo: Path, consumer: Consumer, *, preserve_baselines: bool = True
) -> Mapping[Path, adoption_transaction.FileSnapshot]:
    if not preserve_baselines:
        return {}
    adopted = load_consumer_manifest(repo)
    names = {repository_baseline.PATH, *consumer.baseline_paths}
    if adopted is not None and adopted.diagnostic_baseline is not None:
        names.add(adopted.diagnostic_baseline)
    paths = tuple(repo / name for name in sorted(names))
    adoption_transaction.validate_targets(repo, paths)
    return adoption_transaction.FileTransaction.capture(
        repo, paths, mode=adoption_transaction.CaptureMode.EXPLICIT
    ).before


def repository_baseline_migration(
    repo: Path,
    before: bytes | None,
    previous_manifest: bytes | None = None,
    retired: frozenset[str] = frozenset(),
    *,
    reviewed_next: bytes | None = None,
) -> dict[Path, bytes]:
    path = repo / repository_baseline.PATH
    after = repository_baseline.read_optional(repo)
    if after is None:
        if before is not None:
            msg = "rollout removed the repository baseline"
            raise RolloutError(msg)
        return {}
    try:
        before = repository_baseline.upgrade_source(
            before, reviewed_next, target_policy_version=parse_repository_baseline(after).policy_version
        )
    except (TypeError, ValueError) as exc:
        msg = f"invalid repository baseline or {repository_baseline.NEXT_PATH}: {exc}"
        raise RolloutError(msg) from exc
    if before is None:
        msg = "rollout may not create a repository baseline"
        raise RolloutError(msg)
    try:
        target = parse_repository_baseline(after).policy_version
        manifest = (repo / ".repo-standards/repository.toml").read_bytes()
        if previous_manifest is not None:
            before = repository_baseline.rescope(before, previous_manifest, manifest, retired)
        expected = repository_baseline.migrate(before, manifest, target_policy_version=target, root=repo)
    except (OSError, TypeError, ValueError) as exc:
        msg = f"rollout repository baseline migration is not compatible: {exc}"
        raise RolloutError(msg) from exc
    if after != expected:
        msg = "rollout changed repository baseline fields beyond reviewed policy metadata"
        raise RolloutError(msg)
    return {path: after}


def _repository_manifest(repo: Path) -> bytes | None:
    path = repo / ".repo-standards/repository.toml"
    return path.read_bytes() if path.is_file() else None


def load_consumer_manifest(repo: Path, *, for_setup: bool = False) -> adoption_manifest.Manifest | None:
    try:
        return adoption_manifest.load_for_setup(repo) if for_setup else adoption_manifest.load(repo)
    except (TypeError, ValueError) as exc:
        msg = f"invalid consumer {MANIFEST}: {exc}"
        raise RolloutError(msg) from exc


def managed_rollout_paths(repo: Path, workflow_paths: frozenset[str]) -> frozenset[str]:
    allowed = set(DEFAULT_ALLOWED_ROLLOUT_PATHS)
    allowed.update(workflow_paths)
    for path in repository_files(repo, MANAGED_ROLLOUT_NAMES):
        if path.is_file():
            allowed.add(path.relative_to(repo).as_posix())
    adopted = load_consumer_manifest(repo, for_setup=True)
    roots = {repo}
    if adopted is not None:
        roots.update({repo / adopted.python_dest, repo / adopted.typescript_dest})
        allowed.update(
            (repo / adopted.typescript_dest / name).relative_to(repo).as_posix()
            for name in TYPESCRIPT_ROOT_ROLLOUT_NAMES
        )
        allowed.update(_adopted_preset_paths(repo, adopted))
        if adopted.hook_manager == "lefthook" and (lefthook := adoption_hooks.lefthook_config(repo)) is not None:
            allowed.add(lefthook.relative_to(repo).as_posix())
    for root in roots:
        allowed.update((root / name).relative_to(repo).as_posix() for name in MANAGED_ROLLOUT_NAMES)
    allowed.update({path.as_posix() for path in MISE_CONFIG_PATHS})
    allowed.add("Makefile")
    return frozenset(allowed)


def _adopted_preset_paths(repo: Path, adopted: adoption_manifest.Manifest) -> frozenset[str]:
    root = repo.resolve()
    destinations = adoption_upgrade.config_destinations(root, adopted)
    targets = {
        destinations[spec.destination_kind] / spec.destination_name
        for name, spec in CONFIG_SPECS.items()
        if name in adopted.configs
    }
    if not {
        *adoption_manifest.SWIFT_CONFIGS,
        *adoption_manifest.KOTLIN_CONFIGS,
        *adoption_manifest.MOBILE_CONFIGS,
    }.isdisjoint(adopted.configs):
        targets.update(root / name for _source, name in MOBILE_COMPANION_CONFIGS.values())
    return frozenset(target.relative_to(root).as_posix() for target in targets if target.is_relative_to(root))


def declared_workflow_tools(repo: Path) -> tuple[str, ...]:
    requirements: dict[str, str] = {}
    workflow_root = repo / ".github/workflows"
    for path in sorted((*workflow_root.glob("*.yml"), *workflow_root.glob("*.yaml"))):
        try:
            parsed: object = parse_yaml(path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            msg = f"could not read consumer workflow tool declarations from {path}: {exc}"
            raise RolloutError(msg) from exc
        if not is_object_mapping(parsed):
            continue
        jobs = parsed.get("jobs")
        if not is_object(jobs):
            continue
        _collect_workflow_tools(jobs, path, requirements)
    return tuple(f"{tool}@{version}" for tool, version in sorted(requirements.items()))


def provision_consumer_tools(
    repo: Path,
    shim_directory: Path,
    runner: CommandRunner,
    environment: Mapping[str, str],
) -> ProvisionedTools:
    prepared = dict(environment)
    has_mise_config = any((repo / relative).is_file() for relative in MISE_CONFIG_PATHS)
    workflow_tools = declared_workflow_tools(repo)
    _provision_mise(repo, runner, prepared, workflow_tools, has_mise_config=has_mise_config)
    mise_prefix = ("mise", "exec", *workflow_tools, "--") if has_mise_config or workflow_tools else ()

    adopted = load_consumer_manifest(repo, for_setup=True)
    python_root = None if adopted is None else repo / adopted.python_dest
    uv_source = adoption_uvtool.version_file(python_root)
    uv_required = None if uv_source is None else adoption_uvtool.required_version(uv_source)
    _provision_uv(repo, shim_directory, runner, prepared, uv_required)

    manager = _declared_corepack_manager(repo)
    if manager is not None:
        shim_directory.mkdir(parents=True, exist_ok=True)
        enabled = runner.run(
            (*mise_prefix, "corepack", "enable", "--install-directory", str(shim_directory)),
            cwd=repo,
            env=prepared,
            check=False,
        )
        if enabled.returncode != 0:
            msg = f"could not provision isolated Corepack shims for {manager}:\n" + verification_detail(enabled)
            raise RolloutError(msg)
    if uv_required is not None or manager is not None:
        current_path = prepared.get("PATH", "")
        prepared["PATH"] = f"{shim_directory}{os.pathsep}{current_path}" if current_path else str(shim_directory)
    return ProvisionedTools(prepared, mise_prefix)


def run_consumer_bootstrap(
    repo: Path,
    tool_prefix: tuple[str, ...],
    runner: CommandRunner,
    environment: Mapping[str, str],
) -> subprocess.CompletedProcess[str] | None:
    adopted = load_consumer_manifest(repo)
    if adopted is None:
        return None
    installs: list[Callable[[], subprocess.CompletedProcess[str] | None]] = []
    python_install = adoption_scaffold.python_ci_install_argv(repo, adopted.python_dest)
    if python_install:
        python_root = repo / adopted.python_dest
        compatible_install = adoption_uvtool.argv(python_root, *python_install[1:])
        installs.append(
            partial(runner.run, (*tool_prefix, *compatible_install), cwd=repo, env=environment, check=False)
        )
    primary_typescript_root = adoption_packagemanager.workspace_root(
        repo / adopted.typescript_dest,
        repo,
    )
    javascript_roots = (
        *_uninstalled_primary_javascript(primary_typescript_root),
        *secondary_javascript_roots(
            repo,
            primary_typescript_root,
            excluded_paths=adopted.excluded_paths,
            doctor_excluded_paths=adopted.doctor_excluded_paths,
        ),
    )
    if javascript_roots:
        installs.append(partial(_install_secondary_javascript, javascript_roots, tool_prefix, runner, environment))
    if len(installs) > 1:
        with ThreadPoolExecutor(max_workers=2, thread_name_prefix="bootstrap") as workers:
            pending = [workers.submit(install) for install in installs]
            results = [future.result() for future in pending]
    else:
        results = [install() for install in installs]
    for result in results:
        if result is not None and result.returncode != 0:
            return result
    for command in adopted.ci_bootstrap:
        result = runner.run(
            (*tool_prefix, "bash", "--noprofile", "--norc", "-e", "-o", "pipefail", "-c", command),
            cwd=repo,
            env=environment,
            check=False,
        )
        if result.returncode != 0:
            return result
    return None


def _uninstalled_primary_javascript(root: Path) -> tuple[Path, ...]:
    has_lock = any((root / name).is_file() for name, _manager in adoption_packagemanager.LOCKFILES)
    return (root,) if has_lock and not (root / "node_modules").exists() else ()


def _install_secondary_javascript(
    roots: Sequence[Path],
    tool_prefix: tuple[str, ...],
    runner: CommandRunner,
    environment: Mapping[str, str],
) -> subprocess.CompletedProcess[str] | None:
    for javascript_root in roots:
        manager = adoption_packagemanager.detect(javascript_root)
        install = adoption_packagemanager.frozen_install_argv(
            manager,
            yarn=adoption_packagemanager.yarn_variant(javascript_root),
        )
        result = runner.run((*tool_prefix, *install), cwd=javascript_root, env=environment, check=False)
        if result.returncode != 0:
            return result
    return None


def secondary_javascript_roots(
    repo: Path,
    primary: Path,
    *,
    excluded_paths: Sequence[str] = (),
    doctor_excluded_paths: Sequence[str] = (),
) -> tuple[Path, ...]:
    repository = repo.resolve()
    primary_root = primary.resolve()
    specs = tuple(
        PathSpec.from_lines("gitignore", patterns) for patterns in (excluded_paths, doctor_excluded_paths) if patterns
    )
    roots: list[Path] = []
    for current, directories, files in os.walk(repository):
        root = Path(current)
        directories[:] = _searchable_javascript_directories(repository, root, directories, specs=specs)
        if root == primary_root:
            if _declares_javascript_workspace(root):
                directories.clear()
            continue
        lockfiles = tuple(name for name, _manager in adoption_packagemanager.LOCKFILES if name in files)
        if not lockfiles or _javascript_root_excluded(repository, root, lockfiles, specs=specs):
            continue
        roots.append(root)
        if _declares_explicit_javascript_workspace(root):
            directories.clear()
    return tuple(sorted(roots, key=lambda path: path.relative_to(repository).as_posix()))


def _searchable_javascript_directories(
    repository: Path,
    root: Path,
    directories: Sequence[str],
    *,
    specs: Sequence[PathSpec[Pattern]],
) -> list[str]:
    kept: list[str] = []
    for directory in sorted(directories):
        if directory in SECONDARY_JAVASCRIPT_ROOT_EXCLUSIONS:
            continue
        if specs:
            relative = (root / directory).relative_to(repository).as_posix()
            if any(_spec_excludes_tree(spec, relative) for spec in specs):
                continue
        kept.append(directory)
    return kept


def _javascript_root_excluded(
    repository: Path,
    root: Path,
    lockfiles: Sequence[str],
    *,
    specs: Sequence[PathSpec[Pattern]],
) -> bool:
    if not specs:
        return False
    relative = root.relative_to(repository).as_posix()
    directory = "" if relative == "." else relative
    return all(any(_spec_excludes_file(spec, directory, name) for spec in specs) for name in lockfiles)


def _spec_excludes_tree(spec: PathSpec[Pattern], relative_directory: str) -> bool:
    matched = spec.check_file(f"{relative_directory}/")
    if matched.include is not True or matched.index is None:
        return False
    return not any(pattern.include is False for pattern in spec.patterns[matched.index + 1 :])


def _spec_excludes_file(spec: PathSpec[Pattern], relative_directory: str, filename: str) -> bool:
    candidates = [f"{relative_directory}/{filename}" if relative_directory else filename]
    if relative_directory:
        parts = relative_directory.split("/")
        candidates.extend("/".join(parts[:depth]) + "/" for depth in range(1, len(parts) + 1))
    best_index = -1
    excluded = False
    for candidate in candidates:
        matched = spec.check_file(candidate)
        if matched.include is not None and matched.index is not None and matched.index > best_index:
            best_index = matched.index
            excluded = matched.include
    return excluded


def _declares_javascript_workspace(root: Path) -> bool:
    if (root / "pnpm-workspace.yaml").is_file():
        return True
    try:
        package: object = parse_json((root / "package.json").read_text(encoding="utf-8"))
    except OSError, ValueError:
        return True
    return not is_object(package) or "workspaces" in package


def _declares_explicit_javascript_workspace(root: Path) -> bool:
    if (root / "pnpm-workspace.yaml").is_file():
        return True
    try:
        package: object = parse_json((root / "package.json").read_text(encoding="utf-8"))
    except OSError, ValueError:
        return False
    return is_object(package) and "workspaces" in package


def repository_files(repo: Path, names: frozenset[str]) -> tuple[Path, ...]:
    matches: list[Path] = []
    for current, directories, files in os.walk(repo):
        directories[:] = sorted(directory for directory in directories if directory not in REPOSITORY_SCAN_EXCLUSIONS)
        matches.extend(Path(current) / name for name in files if name in names)
    return tuple(sorted(matches))


def _declared_corepack_manager(repo: Path) -> str | None:
    for manifest in repository_files(repo, frozenset({"package.json"})):
        try:
            parsed: object = parse_json(manifest.read_text(encoding="utf-8"))
        except OSError, json.JSONDecodeError:
            continue
        if not is_object(parsed):
            continue
        declared = parsed.get("packageManager")
        if not isinstance(declared, str):
            continue
        manager = declared.partition("@")[0]
        if manager in COREPACK_MANAGERS:
            return manager
    return None


def verification_output(result: subprocess.CompletedProcess[str]) -> str:
    return "\n".join(value.strip() for value in (result.stdout, result.stderr) if value)


def verification_detail(result: subprocess.CompletedProcess[str]) -> str:
    return _both_stream_tails(result.stdout, result.stderr) or f"verification command exited {result.returncode}"


def process_failure_detail(error: subprocess.CalledProcessError) -> str:
    stdout: object = error.stdout  # pyright: ignore[reportAny] - subprocess exception boundary
    stderr: object = error.stderr  # pyright: ignore[reportAny] - subprocess exception boundary
    cause, restored, _drift_left_by_the_restore = (stderr if isinstance(stderr, str) else "").partition(
        adoption_transaction.UPDATE_RESTORED
    )
    return _both_stream_tails(stdout if isinstance(stdout, str) else "", cause + restored) or str(error).strip()


def _both_stream_tails(stdout: str, stderr: str) -> str:
    stdout, stderr = (stdout or "").strip(), (stderr or "").strip()
    if len(stdout) + len(stderr) >= _FAILURE_PREVIEW_CHARS:
        stdout, stderr = _without_advisories(stdout), _without_advisories(stderr)
    if not stdout or not stderr:
        return (stdout or stderr)[-_FAILURE_PREVIEW_CHARS:]
    room = _FAILURE_PREVIEW_CHARS - 1
    stdout_tail = stdout[-max(_FAILURE_PREVIEW_CHARS // 2, room - len(stderr)) :]
    return f"{stdout_tail}\n{stderr[-(room - len(stdout_tail)) :]}"


def _without_advisories(output: str) -> str:
    return _ADVISORY_DIAGNOSTIC.sub("", output).strip() or output


def prepare_branch(
    repo: Path,
    version: str,
    base_sha: str,
    runner: CommandRunner,
) -> BranchPreparation:
    branch = rollout_branch(version)
    previous_sha = remote_branch_sha(repo, branch, runner)
    if previous_sha is None:
        runner.run(("git", "switch", "-c", branch, base_sha), cwd=repo)
        return NewBranch(branch)
    runner.run(("git", "fetch", "origin", branch), cwd=repo)
    message = stdout(runner.run(("git", "show", "-s", "--format=%B", "FETCH_HEAD"), cwd=repo))
    fetched_commit = stdout(runner.run(("git", "rev-list", "--parents", "-n", "1", "FETCH_HEAD"), cwd=repo)).split()
    valid_commit_shape = (
        len(fetched_commit) == COMMIT_WITH_PARENT_FIELDS
        and fetched_commit[0] == previous_sha
        and all(re.fullmatch(r"[0-9a-f]{40}", sha) is not None for sha in fetched_commit)
    )
    declared_trees: list[str] = re.findall(rf"(?m)^{re.escape(MANAGED_TREE_TRAILER_PREFIX)}([0-9a-f]{{40}})$", message)
    tree_matches_provenance = False
    if len(declared_trees) == 1:
        fetched_tree = stdout(runner.run(("git", "show", "-s", "--format=%T", "FETCH_HEAD"), cwd=repo))
        tree_matches_provenance = fetched_tree == declared_trees[0]
    parent_is_base_ancestor = False
    if valid_commit_shape:
        ancestry = runner.run(
            ("git", "merge-base", "--is-ancestor", fetched_commit[1], base_sha),
            cwd=repo,
            check=False,
        )
        parent_is_base_ancestor = ancestry.returncode == 0
    if (
        MANAGED_TRAILER not in message
        or not message.startswith(BOT_COMMIT_PREFIX)
        or not valid_commit_shape
        or not tree_matches_provenance
        or not parent_is_base_ancestor
    ):
        msg = f"refusing human-modified rollout branch {branch}"
        raise RolloutError(msg)
    previous_version = message.splitlines()[0].removeprefix(BOT_COMMIT_PREFIX)
    reject_rollout_downgrade(previous_version, version)
    runner.run(("git", "switch", "-C", branch, base_sha), cwd=repo)
    return ExistingManagedBranch(branch, previous_sha, declared_trees[0], fetched_commit[1])


def react_doctor_policy_snapshot(repo: Path) -> ReactDoctorPolicy:
    adopted = load_consumer_manifest(repo, for_setup=True)
    if adopted is None:
        return ReactDoctorPolicy(None, None)
    project = repo / adopted.typescript_dest
    config_path = project / "doctor.config.json"
    config = config_path.read_bytes() if config_path.is_file() else None
    package_path = project / "package.json"
    package_pin: str | None = None
    if package_path.is_file():
        try:
            parsed: object = parse_json(package_path.read_text(encoding="utf-8"))
        except OSError, ValueError:
            parsed = None
        if is_object(parsed):
            for field in ("dependencies", "devDependencies", "peerDependencies"):
                dependencies = parsed.get(field)
                if is_object(dependencies) and isinstance(pin := dependencies.get("react-doctor"), str):
                    package_pin = pin
                    break
    return ReactDoctorPolicy(config, package_pin)


def rollout_baseline_rules(
    consumer: Consumer,
    before: ReactDoctorPolicy,
    after: ReactDoctorPolicy,
) -> tuple[str, ...]:
    catalog = rule_catalog_artifact.selector_index()
    retired = {(entry.kind, entry.id): entry for entry in rule_ledger.load().retired}
    selectors: list[str] = []
    for configured in consumer.baseline_rules:
        for selector in oxlint_ids.canonical_selectors(configured):
            resolved = _rollout_baseline_selector(selector, catalog, retired)
            if resolved is not None:
                selectors.append(resolved)
    if before != after and (after.config is not None or after.package_pin is not None):
        selectors.append("react-doctor:*")
    return tuple(dict.fromkeys(selectors))


def apply_one(
    consumer: Consumer,
    version: str,
    runner: CommandRunner,
    *,
    dry_run: bool = False,
    preserve_baselines: bool = False,
    enable_repository_rules: Sequence[str] = (),
) -> Outcome:
    with timed_progress(consumer) as report:
        return _apply_one(
            consumer,
            version,
            runner,
            dry_run=dry_run,
            preserve_baselines=preserve_baselines,
            report=report,
            enable_repository_rules=enable_repository_rules,
        )


@contextmanager
def timed_progress(consumer: Consumer) -> Generator[Callable[[str], None]]:
    started = monotonic()
    callback_state = _ProgressState(phase_started=started)

    def report(next_phase: str) -> None:
        now = monotonic()
        if callback_state.phase:
            progress(consumer, f"finished {callback_state.phase} in {now - callback_state.phase_started:.2f}s")
        progress(consumer, next_phase)
        callback_state.phase, callback_state.phase_started = next_phase, now

    try:
        yield report
    finally:
        now = monotonic()
        if callback_state.phase:
            progress(
                consumer,
                f"ended {callback_state.phase} after {now - callback_state.phase_started:.2f}s; total {now - started:.2f}s",
            )


def _apply_one(  # ruff: ignore[too-many-locals] - one transaction binds verification and mutation state
    consumer: Consumer,
    version: str,
    runner: CommandRunner,
    *,
    dry_run: bool,
    preserve_baselines: bool,
    report: Callable[[str], None],
    enable_repository_rules: Sequence[str],
) -> Outcome:
    report("checking current adoption")
    existing = status_one(consumer, version, runner)
    _require_new_activation_patch(existing, enable_repository_rules)
    if not _rollout_update_required(consumer, existing):
        return existing
    if dry_run:
        return Outcome(consumer, WouldCreateBranch(rollout_branch(version)))
    with tempfile.TemporaryDirectory(prefix="standards-rollout-", ignore_cleanup_errors=True) as temporary:
        repo = Path(temporary) / "repo"
        report("cloning consumer")
        runner.run(
            (
                "gh",
                "repo",
                "clone",
                consumer.repository,
                str(repo),
                "--",
                "--branch",
                consumer.branch,
                *(("--single-branch", "--no-tags") if consumer.single_branch else ()),
                *(("--filter=blob:none",) if consumer.partial_clone else ()),
            )
        )
        base_sha = stdout(runner.run(("git", "rev-parse", "HEAD"), cwd=repo))
        if re.fullmatch(r"[0-9a-f]{40}", base_sha) is None:
            msg = f"{consumer.name}: cloned base did not resolve to a full commit SHA"
            raise RolloutError(msg)
        reviewed_next = repository_baseline.read_next(repo)
        preserved = snapshot_consumer_baselines(repo, consumer, preserve_baselines=preserve_baselines)
        body_policy = _require_success(rollout_body_policy(repo))
        preparation = prepare_branch(repo, version, base_sha, runner)
        branch = preparation.branch
        previous_react_doctor_policy = react_doctor_policy_snapshot(repo)
        previous_repository_baseline = repository_baseline.read_optional(repo)
        previous_repository_manifest = _repository_manifest(repo)
        tool = (
            "uvx",
            "--no-config",
            "--isolated",
            "--python",
            "3.14",
            "--from",
            f"code-standards=={version}",
            "code-standards",
            "--root",
            ".",
        )
        report("provisioning declared tools")
        unauthenticated, tool_prefix = provision_consumer_tools(
            repo,
            Path(temporary) / "corepack-bin",
            runner,
            unauthenticated_environment(),
        )
        pin_workflow_paths = allowed_rollout_workflows(repo)
        pin_scripts = planned_pin_scripts(repo)
        allowed_paths = managed_rollout_paths(repo, pin_workflow_paths)
        retired_rewrites = _require_success(_expected_retirement_rewrites(repo, allowed_paths, version))
        migration = expected_typescript_migration(repo, allowed_paths, target_version=version)
        deletions = MANAGED_DELETIONS | migration.deletions
        retired_fingerprints = repository_baseline.retired_fingerprints(repo, migration.deletions)
        failures: list[str] = []
        directive_rewrites = _NO_DIRECTIVE_REWRITES
        report("updating bundle and dependencies")
        with consumer_work_runner(
            consumer, runner, base_sha, phase="preparation", upgrade_paths=allowed_paths
        ) as candidate_runner:
            try:
                update_consumer_bundle(
                    repo,
                    version,
                    candidate_runner,
                    tool_prefix,
                    tool,
                    environment=unauthenticated,
                    preserve_baselines=preserve_baselines,
                    enable_repository_rules=enable_repository_rules,
                )
            except subprocess.CalledProcessError as exc:
                msg = f"{consumer.name}: update failed before a coherent rollout patch was prepared:\n"
                raise RolloutError(msg + process_failure_detail(exc)) from exc
            refreshed_baselines = refresh_preserved_provenance(repo, preserved, reviewed_next=reviewed_next)
            preserved = refreshed_baselines.snapshots
            migration_postimages = _prove_update_migration(
                repo,
                migration,
                worktree_paths=changed_paths(repo, runner, deletions=deletions),
                allowed_paths=allowed_paths,
                runner=candidate_runner,
                tool_prefix=tool_prefix,
                environment=unauthenticated,
                base_sha=base_sha,
            )
            repository_baselines = repository_baseline_migration(
                repo,
                previous_repository_baseline,
                previous_repository_manifest,
                retired_fingerprints,
                reviewed_next=reviewed_next,
            )
            assert_consumer_base_current(consumer, base_sha, runner, upgrade_paths=allowed_paths)
            report("bootstrapping consumer and checking baseline state")
            baseline_rules = rollout_baseline_rules(
                consumer,
                previous_react_doctor_policy,
                react_doctor_policy_snapshot(repo),
            )
            baseline = _prepare_rollout_baseline(
                consumer,
                repo,
                candidate_runner,
                baseline_rules,
                tool_prefix,
                tool=tool,
                environment=unauthenticated,
                preserve_baselines=preserve_baselines,
                repository_baseline_paths=tuple(repository_baselines),
                regenerate=migration.regenerates_baseline,
            )
            allowed_baseline_paths = baseline.allowed_paths | refreshed_baselines.refreshed
            baseline_path, expected_baseline, bootstrap = baseline.path, baseline.expected, baseline.bootstrap
            assert_preserved_baselines(repo, preserved)
            if bootstrap is None:
                if oxlint_directives.SUPPORTS_DIRECTIVE_REWRITES:
                    report("checking canonical Oxlint directive state")
                    directive_rewrites = prepare_unused_oxlint_directives(
                        repo,
                        candidate_runner,
                        tool_prefix,
                        environment=unauthenticated,
                        version=version,
                        base_sha=base_sha,
                        preserve_baselines=preserve_baselines,
                        update_postimages=migration_postimages,
                        update_paths=changed_paths(repo, candidate_runner, deletions=deletions),
                    )
                else:
                    report("leaving Oxlint directives unchanged: canonical rewrites require POSIX privacy checks")
                report("pruning Oxlint suppressions the new release makes stale")
                prune_stale_oxlint_suppressions(
                    repo,
                    candidate_runner,
                    tool_prefix,
                    environment=unauthenticated,
                    version=version,
                    allowed_paths=allowed_paths,
                    preserved=preserved,
                    report=report,
                )
                report("removing Python suppressions the new release makes stale")
                retired_rewrites |= remove_stale_suppressions(
                    repo,
                    version,
                    changed=changed_paths(repo, candidate_runner, deletions=deletions),
                    managed_paths=allowed_paths | pin_scripts,
                    retired_rewrites=retired_rewrites,
                    report=report,
                )
            assert_baseline_unchanged(baseline_path, expected_baseline)
            assert_baselines_unchanged(repository_baselines)
            report("diagnosing adoption")
            doctor = candidate_runner.run((*tool_prefix, *tool, "doctor"), cwd=repo, env=unauthenticated, check=False)
            if doctor.returncode != 0:
                failures.append("Standards doctor failed:\n" + verification_detail(doctor))
            assert_baseline_unchanged(baseline_path, expected_baseline)
            assert_baselines_unchanged(repository_baselines)
            consumer_baselines = _update_consumer_baselines(
                consumer,
                repo,
                candidate_runner,
                tool_prefix,
                bootstrap,
                environment=unauthenticated,
                failures=failures,
                preserve_baselines=preserve_baselines,
            )
            assert_preserved_baselines(repo, preserved)
            assert_baselines_unchanged(repository_baselines)
            consumer_baselines.update(repository_baselines)
        worktree_paths = changed_paths(repo, runner, deletions=deletions)
        allowed_workflow_paths = pin_workflow_paths | canonical_commit_policy_workflow_paths(repo, worktree_paths)
        retired_paths = _require_success(_validate_rollout_retirements(repo, retired_rewrites))
        directive_paths = _require_success(validate_rollout_directives(repo, directive_rewrites, runner))
        migration_paths = validate_typescript_migration(repo, migration_postimages, directive_rewrites, deletions)
        pin_paths = provable_pin_paths(worktree_paths, pin_scripts=pin_scripts, retired_paths=retired_paths)
        native_pin_rewrites = native_bootstrap_rewrites(repo, base_sha, pin_paths, runner, version=version)
        native_paths = _require_success(validate_rollout_native_pins(repo, native_pin_rewrites, runner))
        retired_baselines = frozenset(
            path for path in retired_paths if not preserve_baselines and "baseline" in path.lower()
        )
        reject_unsafe_diff(
            worktree_paths,
            allowed_source_paths=retired_paths | native_paths | directive_paths | migration_paths,
            allowed_workflow_paths=allowed_workflow_paths,
            allowed_baseline_paths=allowed_baseline_paths | retired_baselines,
            allowed_paths=allowed_paths,
        )
        reject_git_metadata(repo, worktree_paths, runner)
        runner.run(("git", "add", "--", *worktree_paths), cwd=repo)
        message = managed_commit_message(version, staged_tree_sha(repo, runner))
        runner.run(("git", "-c", "core.hooksPath=/dev/null", "commit", "-m", message), cwd=repo)
        _require_success(validate_rollout_directives(repo, directive_rewrites, runner, revision="HEAD"))
        if bootstrap is not None:
            failures.append("consumer bootstrap failed:\n" + verification_detail(bootstrap))
        else:
            assert_consumer_base_current(consumer, base_sha, runner, upgrade_paths=allowed_paths)
            report("verifying candidate patch")
            verification_failure_detail = _verify_rollout_patch(
                consumer,
                repo,
                runner,
                version,
                tool_prefix,
                standards_tool=tool,
                environment=unauthenticated,
                base_sha=base_sha,
                baseline_path=baseline_path,
                expected_baseline=expected_baseline,
                consumer_baselines=consumer_baselines,
                allowed_workflow_paths=allowed_workflow_paths,
                allowed_baseline_paths=allowed_baseline_paths,
                allowed_paths=allowed_paths,
                native_pin_rewrites=native_pin_rewrites,
                directive_rewrites=directive_rewrites,
            )
            if verification_failure_detail:
                failures.append("consumer verification failed:\n" + verification_failure_detail)
        verification_failure = "\n\n".join(failures)[-_FAILURE_PREVIEW_CHARS:]
        branch_paths = committed_paths(repo, consumer.branch, runner, deletions=deletions)
        allowed_workflow_paths = pin_workflow_paths | canonical_commit_policy_workflow_paths(repo, branch_paths)
        _require_success(_validate_rollout_retirements(repo, retired_rewrites))
        _require_success(validate_rollout_native_pins(repo, native_pin_rewrites, runner, revision="HEAD"))
        directive_paths = _require_success(
            validate_rollout_directives(repo, directive_rewrites, runner, revision="HEAD")
        )
        validate_typescript_migration(repo, migration_postimages, directive_rewrites)
        reject_unsafe_diff(
            branch_paths,
            allowed_source_paths=retired_paths | native_paths | directive_paths | migration_paths,
            allowed_workflow_paths=allowed_workflow_paths,
            allowed_baseline_paths=allowed_baseline_paths | retired_baselines,
            allowed_paths=allowed_paths,
        )
        reject_git_metadata(
            repo,
            branch_paths,
            runner,
            comparison=f"origin/{consumer.branch}...HEAD",
        )
        report("validating and pushing managed head")
        assert_preserved_baselines(repo, preserved)
        pushed_head_sha = push_rollout_head(
            repo,
            consumer,
            preparation,
            base_sha,
            runner,
            version=version,
            environment=unauthenticated,
            upgrade_paths=allowed_paths.union(branch_paths),
        )
    report("publishing pull request")
    return _publish_rollout_pull(
        consumer,
        version,
        runner,
        branch,
        pushed_head_sha=pushed_head_sha,
        branch_paths=branch_paths,
        verification_failure=verification_failure,
        required_body_sections=body_policy.required_sections,
        maximum_body_characters=body_policy.maximum_body_characters,
    )


def _rollout_update_required(consumer: Consumer, existing: Outcome) -> bool:
    retry_verification = existing.state is OutcomeState.BLOCKED and existing.detail.startswith(
        VERIFICATION_FAILED_DETAIL
    )
    if existing.state is OutcomeState.BLOCKED and not retry_verification:
        msg = f"{consumer.name}: {existing.detail}: {existing.url}"
        raise RolloutError(msg)
    return existing.state is OutcomeState.MISSING or retry_verification


def update_consumer_bundle(
    repo: Path,
    version: str,
    runner: CommandRunner,
    tool_prefix: tuple[str, ...],
    tool: tuple[str, ...],
    *,
    environment: Mapping[str, str],
    preserve_baselines: bool = False,
    sleep: Callable[[float], None] = time.sleep,
    enable_repository_rules: Sequence[str] = (),
) -> None:
    if preserve_baselines and enable_repository_rules:
        msg = "baseline-preserving rollout cannot activate repository rules; use a separate migration"
        raise RolloutError(msg)
    command = (*tool_prefix, tool[0], "--refresh", *tool[1:], "--version")
    for attempt in range(RELEASE_VISIBILITY_ATTEMPTS):
        result = runner.run(command, cwd=repo, env=environment, check=False)
        if result.returncode == 0:
            if stdout(result) != f"code-standards {version}":
                msg = f"consumer package probe did not report Code Standards {version}"
                raise RolloutError(msg)
            break
        detail = verification_output(result)[-_FAILURE_PREVIEW_CHARS:]
        missing_release = (
            "No solution found when resolving tool dependencies" in detail
            and re.search(rf"there is no version of code-standards=={re.escape(version)}(?:\s|$)", detail) is not None
        )
        if not missing_release or attempt + 1 == RELEASE_VISIBILITY_ATTEMPTS:
            result.check_returncode()
        sys.stderr.write(f"Waiting for Code Standards {version} in the consumer package index\n")
        sleep(RELEASE_VISIBILITY_DELAY.total_seconds())
    update_environment = {**environment, "SARJ_STANDARDS_BOOTSTRAPPED": "1"}
    options = ("--preserve-baselines",) if preserve_baselines else ()
    runner.run((*tool_prefix, *tool, "update", "--to", version, *options), cwd=repo, env=update_environment)
    if enable_repository_rules:
        rule_options = tuple(f"--enable-repository-rule={rule_id}" for rule_id in enable_repository_rules)
        runner.run((*tool_prefix, *tool, "setup", "--no-install", *rule_options), cwd=repo, env=environment)


def _require_new_activation_patch(existing: Outcome, requested: Sequence[str]) -> None:
    retry_verification = existing.state is OutcomeState.BLOCKED and existing.detail.startswith(
        VERIFICATION_FAILED_DETAIL
    )
    if requested and existing.state is not OutcomeState.MISSING and not retry_verification:
        msg = (
            f"{existing.consumer.identity}: requested repository rule activation cannot skip an existing "
            f"{existing.state.value} rollout; use explicit setup --enable-repository-rule in a separate consumer PR"
        )
        raise RolloutError(msg)


def push_rollout_head(
    repo: Path,
    consumer: Consumer,
    preparation: BranchPreparation,
    base_sha: str,
    runner: CommandRunner,
    *,
    version: str,
    environment: Mapping[str, str],
    upgrade_paths: Collection[str],
) -> str:
    declined = closed_rollout_decline(consumer, version, runner)
    if declined is not None:
        pull = pull_request(consumer, version, runner)
        if (
            pull is None
            or pull.get("state") != "OPEN"
            or not same_repository_pull(consumer, pull)
            or not pull_identity_matches(consumer, version, pull)
            or desired_version(str(pull.get("body", ""))) != version
        ):
            msg = f"{consumer.name}: {declined.detail}: {declined.url}"
            raise RolloutError(msg)
    assert_consumer_base_unchanged(repo, consumer, base_sha, runner, upgrade_paths=upgrade_paths)
    head_sha = stdout(runner.run(("git", "rev-parse", "HEAD"), cwd=repo))
    if re.fullmatch(r"[0-9a-f]{40}", head_sha) is None:
        msg = f"{consumer.name}: managed rollout head did not resolve to a full commit SHA"
        raise RolloutError(msg)
    head_tree = stdout(runner.run(("git", "rev-parse", "HEAD^{tree}"), cwd=repo))
    if isinstance(preparation, ExistingManagedBranch) and (preparation.previous_tree, preparation.previous_base) == (
        head_tree,
        base_sha,
    ):
        return preparation.previous_sha
    lease = force_with_lease(preparation.branch, preparation.previous_sha)
    runner.run(
        ("git", "-c", "core.hooksPath=/dev/null", "push", lease, "-u", "origin", preparation.branch),
        cwd=repo,
        env=authenticated_git_environment(environment),
    )
    return head_sha


def progress(consumer: Consumer, phase: str) -> None:
    sys.stderr.write(f"standards-rollout: {consumer.identity}: {phase}\n")
    sys.stderr.flush()


def plan(
    version: str,
    consumers: Sequence[Consumer],
    runner: CommandRunner,
    *,
    jobs: int = 1,
    enable_repository_rules: Sequence[str] = (),
) -> Plan:
    sha = verify_release(version, runner)
    outcomes = status(version, consumers, runner, jobs=jobs)
    for outcome in outcomes:
        _require_new_activation_patch(outcome, enable_repository_rules)
    return Plan(sha, outcomes)


def prior_wave_is_adopted(consumer: Consumer, outcomes: Sequence[Outcome]) -> bool:
    ceiling = ROLLOUT_CHANNELS.index(consumer.channel)
    return all(
        item.state in {OutcomeState.MERGED, OutcomeState.ALREADY_CURRENT}
        for item in outcomes
        if ROLLOUT_CHANNELS.index(item.consumer.channel) < ceiling
    )


def apply(
    version: str,
    consumers: Sequence[Consumer],
    runner: CommandRunner,
    *,
    dry_run: bool = False,
    preserve_baselines: bool = False,
    consumer: str | None = None,
    jobs: int = 1,
    enable_repository_rules: Sequence[str] = (),
) -> tuple[Outcome, ...]:
    targets = select_consumer(consumers, consumer)
    verify_release(version, runner)
    selected_channel = max((ROLLOUT_CHANNELS.index(item.channel) for item in targets), default=0)
    prior = tuple(item for item in consumers if ROLLOUT_CHANNELS.index(item.channel) < selected_channel)
    prior_status = status(version, prior, runner, jobs=jobs) if prior else ()
    settled: dict[Consumer, Outcome] = {}
    ready: list[Consumer] = []
    for target in targets:
        if not prior_wave_is_adopted(target, prior_status):
            settled[target] = Outcome(target, RolloutBlocked("prior rollout wave has not merged cleanly"))
        elif (
            known := next((item for item in prior_status if item.consumer == target), None)
        ) is not None and known.state in {
            OutcomeState.MERGED,
            OutcomeState.ALREADY_CURRENT,
            OutcomeState.PR_OPEN,
        }:
            settled[target] = known
        else:
            ready.append(target)
    settled.update(
        (item.consumer, item)
        for item in _apply_consumers(
            ready,
            version,
            runner,
            dry_run=dry_run,
            preserve_baselines=preserve_baselines,
            jobs=jobs,
            enable_repository_rules=enable_repository_rules,
        )
    )
    return tuple(settled[item] for item in targets)


def latest_version(runner: CommandRunner) -> str:
    result = runner.run(
        (
            "uvx",
            "--no-config",
            "--isolated",
            "--python",
            "3.14",
            "--refresh",
            "--from",
            "code-standards",
            "code-standards",
            "--version",
        )
    )
    match = re.search(r"([0-9]+\.[0-9]+\.[0-9]+(?:[a-zA-Z0-9.-]+)?)", stdout(result))
    if match is None:
        msg = "could not determine the latest published Standards version"
        raise RolloutError(msg)
    return validate_version(match.group(1))


def print_outcomes(version: str, outcomes: Sequence[Outcome], *, source_sha: str = "") -> None:
    adopted = sum(item.state in {OutcomeState.MERGED, OutcomeState.ALREADY_CURRENT} for item in outcomes)
    distributed = sum(
        item.state in {OutcomeState.PR_OPEN, OutcomeState.MERGED, OutcomeState.ALREADY_CURRENT} for item in outcomes
    )
    sys.stdout.write(
        json.dumps(
            {
                "version": version,
                "sourceSha": source_sha or None,
                "complete": adopted == len(outcomes),
                "count": f"{adopted}/{len(outcomes)}",
                "distributed": distributed == len(outcomes),
                "distributedCount": f"{distributed}/{len(outcomes)}",
                "adoptedCount": f"{adopted}/{len(outcomes)}",
                "consumers": [item.as_dict() for item in outcomes],
            },
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )


def list_consumers(registry: Path, channel: RolloutChannel) -> int:
    try:
        consumers = select_channel(load_registry(registry), channel)
    except (OSError, RolloutError) as exc:
        sys.stderr.write(f"standards-rollout: {exc}\n")
        return 2
    if not consumers:
        sys.stderr.write(f"standards-rollout: rollout channel {channel!r} selects no consumers\n")
        return 2
    sys.stdout.write(json.dumps([{"name": item.name, "identity": item.identity} for item in consumers]) + "\n")
    return 0


def pending_matrix(outcomes: Sequence[Outcome]) -> list[dict[str, str]]:
    pending = tuple(item for item in outcomes if item.state not in {OutcomeState.MERGED, OutcomeState.ALREADY_CURRENT})
    if not pending:
        return []
    first_wave = min(ROLLOUT_CHANNELS.index(item.consumer.channel) for item in pending)
    return [
        {
            "name": item.consumer.name,
            "identity": item.consumer.identity,
            **(
                {"workflow_runner": item.consumer.workflow_runner}
                if item.consumer.workflow_runner != DEFAULT_WORKFLOW_RUNNER
                else {}
            ),
        }
        for item in pending
        if ROLLOUT_CHANNELS.index(item.consumer.channel) == first_wave
        and (
            item.state in {OutcomeState.MISSING, OutcomeState.ERROR}
            or (item.state is OutcomeState.BLOCKED and item.detail == VERIFICATION_RETRY_DETAIL)
        )
    ]


def execute(args: RolloutArgs, runner: CommandRunner) -> int:
    request = rollout_request(args)
    if isinstance(request, VerifyPublishedRelease):
        return _print_verified_release(request.version.value, runner)
    selection = request.selection
    consumers = select_channel(load_registry(selection.registry), selection.channel)
    if not consumers:
        msg = f"rollout channel {selection.channel!r} selects no consumers"
        raise RolloutError(msg)
    targets = select_consumer(consumers, selection.consumer)
    version = request.version.value if isinstance(request.version, ExactVersion) else latest_version(runner)
    match request:
        case PlanRollout():
            rollout_plan = plan(
                version, targets, runner, jobs=selection.jobs, enable_repository_rules=request.enable_repository_rules
            )
            outcomes = rollout_plan.outcomes
            print_outcomes(version, outcomes, source_sha=rollout_plan.source_sha)
            if request.github_output is not None:
                with request.github_output.open("a", encoding="utf-8") as output:
                    output.write(f"consumers={json.dumps(pending_matrix(outcomes))}\n")
        case InspectRollout():
            outcomes = status(version, targets, runner, jobs=selection.jobs)
            print_outcomes(version, outcomes)
            if any(item.state in {OutcomeState.BLOCKED, OutcomeState.ERROR} for item in outcomes):
                return 2
            return (
                0 if all(item.state in {OutcomeState.MERGED, OutcomeState.ALREADY_CURRENT} for item in outcomes) else 1
            )
        case ApplyRollout() | ReconcileRollout():
            outcomes = apply(
                version,
                consumers,
                runner,
                dry_run=request.dry_run,
                preserve_baselines=request.preserve_baselines,
                consumer=selection.consumer,
                jobs=selection.jobs,
                enable_repository_rules=request.enable_repository_rules,
            )
            print_outcomes(version, outcomes)
            if any(
                item.state is OutcomeState.ERROR
                or (item.state is OutcomeState.BLOCKED and item.detail != "prior rollout wave has not merged cleanly")
                for item in outcomes
            ):
                return 1
        case unreachable:
            assert_never(unreachable)
    return 0


def _print_verified_release(version: str, runner: CommandRunner) -> int:
    sha = verify_release(version, runner)
    sys.stdout.write(json.dumps({"version": version, "source_sha": sha}) + "\n")
    return 0


def main(argv: Sequence[str] | None = None, *, runner: CommandRunner | None = None) -> int:
    app = typer.Typer(
        add_completion=False,
        pretty_exceptions_enable=False,
        context_settings={"help_option_names": ["-h", "--help"]},
    )
    args = RolloutArgs()
    callback_state = _CommandState(exit_code=0)

    @app.callback()
    def configure(
        registry: Annotated[Path, typer.Option("--registry")] = DEFAULT_REGISTRY,
        jobs: Annotated[
            int, typer.Option("--jobs", min=1, max=MAX_CONCURRENT_CONSUMERS, help="maximum concurrent consumers")
        ] = 1,
        command_timeout: Annotated[
            float, typer.Option("--command-timeout", min=1, help="timeout per command in seconds")
        ] = 900,
        github_output: Annotated[
            Path | None, typer.Option("--github-output", help="append the pending plan matrix")
        ] = None,
    ) -> None:
        args.registry = registry
        args.jobs = jobs
        args.command_timeout = command_timeout
        args.github_output = github_output

    def run(
        command: RolloutCommand,
        version: str | None,
        channel: RolloutChannel,
        *,
        dry_run: bool = False,
        preserve_baselines: bool = False,
        consumer: str | None = None,
        enable_repository_rules: Sequence[str] = (),
    ) -> None:
        args.command = command
        args.version = version
        args.channel = channel
        args.dry_run = dry_run
        args.preserve_baselines = preserve_baselines
        args.consumer = consumer
        args.enable_repository_rules = tuple(enable_repository_rules)
        callback_state.exit_code = _execute_cli(args, runner or SubprocessRunner(command_timeout=args.command_timeout))

    @app.command("plan")
    def plan_command(
        version: Annotated[str, typer.Option("--version")],
        channel: Annotated[RolloutChannel, typer.Option("--channel")] = RolloutChannel.STABLE,
        consumer: Annotated[str | None, typer.Option("--consumer", help="repository@branch")] = None,
        enable_repository_rule: Annotated[
            list[str] | None,
            typer.Option("--enable-repository-rule", help="explicit reviewed rule activation in new PRs (repeatable)"),
        ] = None,
    ) -> None:
        run(
            RolloutCommand.PLAN,
            version,
            channel,
            consumer=consumer,
            enable_repository_rules=enable_repository_rule or (),
        )

    @app.command("verify-release")
    def verify_release_command(version: Annotated[str, typer.Option("--version")]) -> None:
        """Verify the published CLI and immutable tag without a consumer registry."""
        run(RolloutCommand.VERIFY_RELEASE, version, RolloutChannel.STABLE)

    @app.command("apply")
    def apply_command(
        *,
        version: Annotated[str, typer.Option("--version")],
        channel: Annotated[RolloutChannel, typer.Option("--channel")] = RolloutChannel.STABLE,
        dry_run: Annotated[bool, typer.Option("--dry-run")] = False,
        preserve_baselines: Annotated[
            bool, typer.Option("--preserve-baselines", help="preserve baseline bytes and suppressions")
        ] = False,
        consumer: Annotated[
            str | None, typer.Option("--consumer", help="repository@branch; default: every consumer")
        ] = None,
        enable_repository_rule: Annotated[
            list[str] | None,
            typer.Option("--enable-repository-rule", help="explicit reviewed rule activation in new PRs (repeatable)"),
        ] = None,
    ) -> None:
        run(
            RolloutCommand.APPLY,
            version,
            channel,
            dry_run=dry_run,
            preserve_baselines=preserve_baselines,
            consumer=consumer,
            enable_repository_rules=enable_repository_rule or (),
        )

    @app.command("status")
    def status_command(
        version: Annotated[str, typer.Option("--version")],
        channel: Annotated[RolloutChannel, typer.Option("--channel")] = RolloutChannel.STABLE,
        consumer: Annotated[str | None, typer.Option("--consumer", help="repository@branch")] = None,
    ) -> None:
        run(RolloutCommand.STATUS, version, channel, consumer=consumer)

    @app.command("consumers")
    def consumers_command(
        channel: Annotated[RolloutChannel, typer.Option("--channel")] = RolloutChannel.STABLE,
    ) -> None:
        callback_state.exit_code = list_consumers(args.registry, channel)

    @app.command("reconcile")
    def reconcile_command(
        *,
        version: Annotated[str | None, typer.Option("--version", help="default: latest published version")] = None,
        channel: Annotated[RolloutChannel, typer.Option("--channel")] = RolloutChannel.STABLE,
        dry_run: Annotated[bool, typer.Option("--dry-run")] = False,
        preserve_baselines: Annotated[
            bool, typer.Option("--preserve-baselines", help="preserve baseline bytes and suppressions")
        ] = False,
        consumer: Annotated[
            str | None, typer.Option("--consumer", help="repository@branch; default: every consumer")
        ] = None,
    ) -> None:
        run(
            RolloutCommand.RECONCILE,
            version,
            channel,
            dry_run=dry_run,
            preserve_baselines=preserve_baselines,
            consumer=consumer,
        )

    try:
        app(args=None if argv is None else list(argv), prog_name="standards-rollout")
    except SystemExit as exc:
        if exc.code != 0:
            raise
    return callback_state.exit_code


def _execute_cli(args: RolloutArgs, runner: CommandRunner) -> int:
    try:
        return execute(args, runner)
    except subprocess.CalledProcessError as exc:
        stdout: object = exc.stdout  # pyright: ignore[reportAny] - subprocess exception boundary
        stderr: object = exc.stderr  # pyright: ignore[reportAny] - subprocess exception boundary
        if isinstance(stdout, str) and stdout:
            sys.stderr.write(stdout.rstrip() + "\n")
        if isinstance(stderr, str) and stderr:
            sys.stderr.write(stderr.rstrip() + "\n")
        sys.stderr.write(f"standards-rollout: {exc}\n")
        return 2
    except (OSError, RolloutError) as exc:
        sys.stderr.write(f"standards-rollout: {exc}\n")
        return 2


def _registry_consumer(entry_value: object) -> Consumer:
    if not is_object(entry_value) or set(entry_value) - {
        "name",
        "repository",
        "branch",
        "verify",
        "requires_approval",
        "auto_merge",
        "channel",
        "baseline_rules",
        "baseline_paths",
        "baseline_update",
        "partial_clone",
        "single_branch",
        "baseline_jobs",
        "verify_checks",
        "verify_jobs",
        "workflow_runner",
        "verify_metadata",
    }:
        msg = f"invalid registry entry keys: {entry_value!r}"
        raise RolloutError(msg)
    entry = entry_value
    name = required_text(entry, "name")
    repository = required_text(entry, "repository")
    branch = required_text(entry, "branch")
    verify_value = entry.get("verify")
    requires_approval = optional_bool(entry, "requires_approval")
    auto_merge = optional_bool(entry, "auto_merge")
    channel_value = entry.get("channel", "stable")
    baseline_rules_value = entry.get("baseline_rules", [])
    baseline_paths_value = entry.get("baseline_paths", [])
    baseline_update_value = entry.get("baseline_update", [])
    if not isinstance(channel_value, str) or channel_value not in ROLLOUT_CHANNELS:
        msg = f"invalid rollout channel: {channel_value!r}"
        raise RolloutError(msg)
    if not is_array(verify_value) or not verify_value:
        msg = f"invalid registry verification command: {entry!r}"
        raise RolloutError(msg)
    baseline_paths = _validated_baseline_paths(entry, baseline_rules_value, baseline_paths_value, baseline_update_value)
    if not all(isinstance(item, str) and item for item in verify_value):
        msg = f"invalid registry values: {entry!r}"
        raise RolloutError(msg)
    verify = tuple(item for item in verify_value if isinstance(item, str))
    return Consumer(
        name=name,
        repository=repository,
        branch=branch,
        verify=verify,
        requires_approval=requires_approval,
        auto_merge=auto_merge,
        partial_clone=optional_bool(entry, "partial_clone"),
        single_branch=optional_bool(entry, "single_branch"),
        baseline_jobs=_baseline_jobs(entry),
        verify_checks=_verification_checks(entry),
        verify_jobs=_verification_jobs(entry),
        workflow_runner=_workflow_runner(entry),
        verify_metadata=_metadata_verification_command(entry),
        channel=RolloutChannel(channel_value),
        baseline_rules=_registry_strings(baseline_rules_value),
        baseline_paths=baseline_paths,
        baseline_update=_registry_strings(baseline_update_value),
    )


_MAX_VERIFICATION_CHECKS = 16


def _metadata_verification_command(entry: Mapping[str, object]) -> tuple[str, ...]:
    value = entry.get("verify_metadata", [])
    if not is_array(value) or not all(isinstance(item, str) and item for item in value):
        msg = "verify_metadata must be an argv array of nonempty strings"
        raise RolloutError(msg)
    return tuple(item for item in value if isinstance(item, str))


def _workflow_runner(entry: Mapping[str, object]) -> str:
    value = entry.get("workflow_runner", DEFAULT_WORKFLOW_RUNNER)
    if not isinstance(value, str) or value not in WORKFLOW_RUNNERS:
        msg = "workflow_runner must be one of: " + ", ".join(sorted(WORKFLOW_RUNNERS))
        raise RolloutError(msg)
    return value


def _verification_checks(entry: Mapping[str, object]) -> tuple[tuple[str, ...], ...]:
    checks = entry.get("verify_checks", [])
    if not is_array(checks) or len(checks) > _MAX_VERIFICATION_CHECKS:
        msg = "verify_checks must contain at most 16 independent argv commands"
        raise RolloutError(msg)
    commands: list[tuple[str, ...]] = []
    for check in checks:
        if not is_array(check) or not check or not all(isinstance(item, str) and item for item in check):
            msg = "verify_checks must contain nonempty argv commands"
            raise RolloutError(msg)
        commands.append(tuple(item for item in check if isinstance(item, str)))
    return tuple(commands)


def _verification_jobs(entry: Mapping[str, object]) -> int:
    value = entry.get("verify_jobs", 2)
    if type(value) is not int or value not in {1, 2, 4}:
        msg = "verify_jobs must be 1, 2 or 4"
        raise RolloutError(msg)
    return value


def _baseline_jobs(entry: Mapping[str, object]) -> int:
    value = entry.get("baseline_jobs", 2)
    if type(value) is not int or value not in {1, 2}:
        msg = "baseline_jobs must be 1 or 2"
        raise RolloutError(msg)
    return value


def _validated_baseline_paths(
    entry: dict[str, object],  # sarj-noqa: SARJ528 -- Raw registry entry is error context.
    baseline_rules_value: object,
    baseline_paths_value: object,
    baseline_update_value: object,
) -> tuple[str, ...]:
    if not is_array(baseline_rules_value) or not all(isinstance(item, str) and item for item in baseline_rules_value):
        msg = f"invalid promoted baseline rules: {entry!r}"
        raise RolloutError(msg)
    if not is_array(baseline_paths_value) or not all(isinstance(item, str) and item for item in baseline_paths_value):
        msg = f"invalid consumer baseline paths: {entry!r}"
        raise RolloutError(msg)
    if not is_array(baseline_update_value) or not all(isinstance(item, str) and item for item in baseline_update_value):
        msg = f"invalid consumer baseline update command: {entry!r}"
        raise RolloutError(msg)
    if bool(baseline_paths_value) != bool(baseline_update_value):
        msg = "consumer baseline_paths and baseline_update must be declared together"
        raise RolloutError(msg)
    baseline_paths = tuple(item for item in baseline_paths_value if isinstance(item, str))
    if len(set(baseline_paths)) != len(baseline_paths) or any(
        Path(item).is_absolute() or "\\" in item or ".." in Path(item).parts or "baseline" not in item.casefold()
        for item in baseline_paths
    ):
        msg = f"unsafe consumer baseline paths: {entry!r}"
        raise RolloutError(msg)
    return baseline_paths


def _registry_strings(value: object) -> tuple[str, ...]:
    return tuple(item for item in value if isinstance(item, str)) if is_array(value) else ()


def _collect_workflow_tools(
    jobs: Mapping[str, object],
    path: Path,
    requirements: dict[str, str],
) -> None:
    for job_value in jobs.values():
        if not is_object(job_value):
            continue
        steps = job_value.get("steps")
        if not is_array(steps):
            continue
        for step_value in steps:
            if not is_object(step_value):
                continue
            _collect_step_tool(step_value, path, requirements)


def _collect_step_tool(step_value: Mapping[str, object], path: Path, requirements: dict[str, str]) -> None:
    uses = step_value.get("uses")
    if not isinstance(uses, str):
        return
    action = uses.partition("@")[0]
    declaration = WORKFLOW_TOOL_ACTIONS.get(action)
    if declaration is None:
        return
    tool, version_key = declaration
    options = step_value.get("with")
    version = options.get(version_key) if is_object(options) else None
    if not isinstance(version, str) or VERSION_RE.fullmatch(version) is None:
        msg = f"{path}: {action} must declare an exact {version_key} for rollout verification"
        raise RolloutError(msg)
    previous = requirements.setdefault(tool, version)
    if previous != version:
        msg = f"consumer workflows declare conflicting {tool} versions: {previous} and {version}"
        raise RolloutError(msg)


def _provision_uv(
    repo: Path, shim_directory: Path, runner: CommandRunner, prepared: Mapping[str, str], uv_required: str | None
) -> None:
    if uv_required is not None:
        shim_directory.mkdir(parents=True, exist_ok=True)
        install_environment = dict(prepared)
        install_environment["UV_TOOL_DIR"] = str(shim_directory.parent / "uv-tools")
        install_environment["UV_TOOL_BIN_DIR"] = str(shim_directory)
        installed = runner.run(
            ("uv", "--no-config", "tool", "install", "--force", f"uv{uv_required}"),
            cwd=repo,
            env=install_environment,
            check=False,
        )
        if installed.returncode != 0:
            msg = "could not provision repository-declared uv:\n" + verification_detail(installed)
            raise RolloutError(msg)


def _rollout_baseline_selector(
    selector: str, catalog: rule_catalog_artifact.SelectorIndex, retired: Mapping[tuple[str, str], rule_ledger.Retired]
) -> str | None:
    source, separator, rule_id = selector.partition(":")
    normalized = f"{BASELINE_ENGINE_BY_SOURCE.get(source, source)}:{rule_id}" if separator else selector
    resolved = catalog.resolve(normalized)
    if resolved not in catalog.canonical and separator:
        engine, _, normalized_rule_id = normalized.partition(":")
        retired_rule = retired.get((engine, normalized_rule_id))
        if retired_rule is not None:
            if retired_rule.status is rule_ledger.Status.REMOVED:
                return None
            if retired_rule.replacement is not None:
                resolved = catalog.resolve(f"{engine}:{retired_rule.replacement}")
    return resolved


def _apply_consumers(
    consumers: Sequence[Consumer],
    version: str,
    runner: CommandRunner,
    *,
    dry_run: bool,
    preserve_baselines: bool,
    jobs: int,
    enable_repository_rules: Sequence[str],
) -> tuple[Outcome, ...]:
    return map_consumers(
        consumers,
        lambda item: apply_one(
            item,
            version,
            runner,
            dry_run=dry_run,
            preserve_baselines=preserve_baselines,
            enable_repository_rules=enable_repository_rules,
        ),
        jobs=jobs,
    )


def _provision_mise(
    repo: Path,
    runner: CommandRunner,
    prepared: dict[str, str],
    workflow_tools: tuple[str, ...],
    *,
    has_mise_config: bool,
) -> None:
    if has_mise_config or workflow_tools:
        prepared["MISE_YES"] = "1"
        prepared["MISE_TRUSTED_CONFIG_PATHS"] = str(repo.resolve())
        prepared.setdefault("MISE_HTTP_RETRIES", adoption_lifecycle.MISE_RETRIES_OVER_ONE_MINUTE)
        if has_mise_config:
            installed = runner.run(("mise", "install"), cwd=repo, env=prepared, check=False)
            if installed.returncode != 0:
                msg = "could not provision repository-declared mise tools:\n" + verification_detail(installed)
                raise RolloutError(msg)
        if workflow_tools:
            installed = runner.run(("mise", "install", *workflow_tools), cwd=repo, env=prepared, check=False)
            if installed.returncode != 0:
                msg = "could not provision workflow-declared tools:\n" + verification_detail(installed)
                raise RolloutError(msg)


def _publish_rollout_pull(
    consumer: Consumer,
    version: str,
    runner: CommandRunner,
    branch: str,
    *,
    pushed_head_sha: str,
    branch_paths: tuple[str, ...],
    verification_failure: str,
    required_body_sections: tuple[str, ...] = (),
    maximum_body_characters: int | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> Outcome:
    pull = pull_request(consumer, version, runner)
    if pull is None and (declined := closed_rollout_decline(consumer, version, runner)) is not None:
        return declined
    if pull is not None:
        pull = _wait_for_pushed_pull_head(consumer, version, runner, pull, pushed_head_sha=pushed_head_sha, sleep=sleep)
    if pull is not None and pull.get("headRefOid") != pushed_head_sha:
        return Outcome(
            consumer,
            RolloutMissing(
                "managed rollout PR head does not match the pushed commit; refusing metadata update",
                url=known_pull_request_url(str(pull.get("url", ""))),
            ),
        )
    if pull is not None:
        if not pull_identity_matches(consumer, version, pull):
            return Outcome(
                consumer,
                RolloutBlocked(
                    "rollout PR ownership marker, head, or base does not match before update",
                    url=known_pull_request_url(str(pull.get("url", ""))),
                ),
            )
        try:
            reject_rollout_downgrade(desired_version(str(pull.get("body", ""))), version)
        except RolloutError as exc:
            return Outcome(consumer, RolloutBlocked(str(exc), url=known_pull_request_url(str(pull.get("url", "")))))
    body = rollout_pull_body(
        consumer,
        version,
        pushed_head_sha=pushed_head_sha,
        branch_paths=branch_paths,
        verification_failure=verification_failure,
        required_body_sections=required_body_sections,
        maximum_body_characters=maximum_body_characters,
    )
    title = f"{BOT_COMMIT_PREFIX}{version} [NO-TICKET]"
    if pull is None:
        created = runner.run(
            (
                "gh",
                "pr",
                "create",
                "--repo",
                consumer.repository,
                "--base",
                consumer.branch,
                "--head",
                branch,
                "--title",
                title,
                "--body",
                body,
            )
        )
        url = pull_request_url(stdout(created))
    else:
        url = pull_request_url(str(pull.get("url", "")))
        runner.run(
            (
                "gh",
                "pr",
                "edit",
                "--repo",
                consumer.repository,
                url,
                "--title",
                title,
                "--body",
                body,
            )
        )
    refreshed_pull = pull_request(consumer, version, runner)
    if refreshed_pull is None:
        return Outcome(
            consumer,
            RolloutBlocked(
                "managed rollout PR could not be read after create or edit", url=known_pull_request_url(url)
            ),
        )
    refreshed_pull = _wait_for_pushed_pull_head(
        consumer, version, runner, refreshed_pull, pushed_head_sha=pushed_head_sha, sleep=sleep
    )
    refreshed_url = str(refreshed_pull.get("url", url))
    if not pull_identity_matches(consumer, version, refreshed_pull):
        return Outcome(
            consumer,
            RolloutBlocked(
                "rollout PR ownership marker, head, or base does not match after update",
                url=known_pull_request_url(refreshed_url),
            ),
        )
    if refreshed_pull.get("headRefOid") != pushed_head_sha:
        return Outcome(
            consumer,
            RolloutMissing(
                "managed rollout PR head has not refreshed to the pushed commit; reconcile will retry",
                url=known_pull_request_url(refreshed_url),
            ),
        )
    if (
        provenance := _published_provenance(consumer, refreshed_pull, runner, verified=not verification_failure)
    ) is not None:
        return provenance
    url = pull_request_url(refreshed_url)
    if consumer.auto_merge and not verification_failure:
        _enable_auto_merge(consumer, runner, url, pushed_head_sha=pushed_head_sha)
    if verification_failure:
        return Outcome(
            consumer,
            RolloutBlocked(f"{VERIFICATION_FAILED_DETAIL}; PR opened for remediation", url=known_pull_request_url(url)),
        )
    return Outcome(consumer, PullRequestOpen(pull_request_url(url)))


def _published_provenance(
    consumer: Consumer, pull: Mapping[str, object], runner: CommandRunner, *, verified: bool
) -> Outcome | None:
    provenance = open_pull_commit_provenance(consumer, pull, runner)
    if provenance is not None and provenance.state is OutcomeState.MISSING and not verified:
        return None
    return provenance


def _enable_auto_merge(consumer: Consumer, runner: CommandRunner, url: PullRequestUrl, *, pushed_head_sha: str) -> None:
    merge = runner.run(
        (
            "gh",
            "pr",
            "merge",
            "--repo",
            consumer.repository,
            "--auto",
            "--squash",
            "--match-head-commit",
            pushed_head_sha,
            url,
        ),
        check=False,
    )
    if merge.returncode != 0:
        progress(consumer, "auto-merge was not enabled: " + verification_detail(merge))


@dataclass(frozen=True, slots=True)
class RolloutBodyPolicy:
    required_sections: tuple[str, ...] = ()
    maximum_body_characters: PositiveInt | None = None


@dataclass(frozen=True, slots=True)
class _RolloutBodyEnvelope:
    prefix: str
    suffix: str


_VERIFICATION_BLOCKED_LEAD = "Checks blocked; later checks may be unrun."
_FAILURE_TRUNCATION_MARKER = "... (truncated; see rollout log)\n"


def rollout_body_policy(repo: Path) -> Result[RolloutBodyPolicy, str]:
    path = repo / ".repo-standards/repository.toml"
    if not path.is_file():
        return Success(RolloutBodyPolicy())
    try:
        pull_request = load_repository_manifest(path).pull_request
    except OSError, ValueError:
        return Failure("could not read the consumer's pull-request body policy")
    if pull_request is None or pull_request.review_policy is None:
        return Success(RolloutBodyPolicy())
    policy = pull_request.review_policy
    return Success(
        RolloutBodyPolicy(
            required_sections=policy.required_body_sections,
            maximum_body_characters=policy.maximum_body_characters,
        )
    )


def rollout_body_sections(repo: Path) -> Result[tuple[str, ...], str]:
    loaded = rollout_body_policy(repo)
    if isinstance(loaded, Failure):
        return loaded
    return Success(loaded.value.required_sections)


def rollout_pull_body(
    consumer: Consumer,
    version: str,
    *,
    pushed_head_sha: str,
    branch_paths: tuple[str, ...],
    verification_failure: str,
    required_body_sections: tuple[str, ...] = (),
    maximum_body_characters: int | None = None,
) -> str:
    envelope = _rollout_body_envelope(
        consumer,
        version,
        pushed_head_sha=pushed_head_sha,
        branch_paths=branch_paths,
        has_failure=bool(verification_failure),
        required_body_sections=required_body_sections,
    )
    if verification_failure:
        evidence_budget = (
            None
            if maximum_body_characters is None
            else maximum_body_characters - len(envelope.prefix) - len(envelope.suffix)
        )
        evidence = _bounded_failure_evidence(verification_failure, max_chars=evidence_budget)
    elif consumer.verify:
        evidence = "Selected checks passed for tree/base."
    else:
        evidence = "No local checks configured."
    body = f"{envelope.prefix}{evidence}{envelope.suffix}"
    if missing := missing_required_body_sections(body, required_body_sections):
        msg = f"generated rollout body cannot satisfy required sections: {', '.join(missing)}"
        raise RolloutError(msg)
    return body


def _rollout_body_envelope(
    consumer: Consumer,
    version: str,
    *,
    pushed_head_sha: str,
    branch_paths: tuple[str, ...],
    has_failure: bool,
    required_body_sections: tuple[str, ...],
) -> _RolloutBodyEnvelope:
    markers = f"{pr_marker(consumer, version)}\n{desired_marker(version)}\n"
    if has_failure:
        if (marker := controller_marker()) is not None:
            markers += f"{marker}\n"
        markers += f"{VERIFICATION_FAILED_MARKER}\n"
    verification = "decent 👀" if consumer.verify and not has_failure else "poor ⚠️"
    reading_order = "How to read this PR" in required_body_sections
    summary = "" if reading_order else f"## Summary\n\nAdopt `code-standards=={version}`.\n\n"
    purpose = f"Adopt `code-standards=={version}`." if not summary else "Sync published tooling."
    scope_heading = "How to read this PR" if reading_order else "Scope accounting"
    rollback_heading = "Risk and rollback" if reading_order else "One-way or two-way door"
    impact = (
        "Tooling/CI. Planned QA: `code-standards doctor` should pass."
        if reading_order
        else "Tools, CI and dependencies."
    )
    scope_order = "Read pins, generated configuration, then baseline changes.\n\n" if reading_order else ""
    risk_sections = (
        f"## {rollback_heading}\n\nRevert the PR.\n\n",
        f"## QA impact / blast radius\n\n{impact}\n\n",
    )
    if reading_order:
        risk_sections = risk_sections[::-1]
    prefix = (
        f"{markers}\n{summary}"
        f"## What & why\n\n{purpose}\n\n"
        f"## {scope_heading}\n\n{scope_order}Head: `{pushed_head_sha}`.\n\n"
        f"[{len(branch_paths)} paths](https://github.com/{consumer.repository}/commit/{pushed_head_sha}).\n\n"
        f"{''.join(risk_sections)}"
        "## Test evidence\n\n"
    )
    suffix = (
        "\n\nCI, approvals and product QA remain.\n\nGenerated by `make rollout`.\n\n"
        "## Merge Risk\n\n"
        "Merge Risk: medium\nAlignment: good ✅\nImpact: medium 👀\n"
        f"Verification: {verification}\nRollback cost: low ✅\nError detection: decent 👀"
    )
    if reading_order and any(path.startswith(".github/workflows/") for path in branch_paths):
        suffix += "\n\n## Promotion prerequisites\n\nNone."
    return _RolloutBodyEnvelope(prefix=prefix, suffix=suffix)


def _bounded_failure_evidence(verification_failure: str, *, max_chars: int | None) -> str:
    full = _format_failure_evidence(verification_failure)
    if max_chars is None or len(full) <= max_chars:
        return full
    normalized = verification_failure.rstrip()
    if not normalized:
        return _VERIFICATION_BLOCKED_LEAD
    block_budget = max_chars - len(_VERIFICATION_BLOCKED_LEAD) - 2
    minimum_fence = len("```text\n\n```")
    if block_budget <= minimum_fence:
        return _VERIFICATION_BLOCKED_LEAD
    room = block_budget - minimum_fence
    snippet = _tail_snippet(normalized, room)
    while snippet:
        candidate = _format_failure_evidence(snippet)
        if len(candidate) <= max_chars:
            return candidate
        overflow = len(candidate) - max_chars
        room -= overflow
        if room <= 0:
            break
        snippet = _tail_snippet(normalized, room)
    return _VERIFICATION_BLOCKED_LEAD


def _tail_snippet(text: str, room: int) -> str:
    candidate = (
        f"{_FAILURE_TRUNCATION_MARKER}{text[-(room - len(_FAILURE_TRUNCATION_MARKER)) :]}"
        if room > len(_FAILURE_TRUNCATION_MARKER)
        else text[-room:]
    )
    return candidate if candidate.strip() else ""


def _format_failure_evidence(snippet: str) -> str:
    longest_backticks = max((match.end() - match.start() for match in re.finditer(r"`+", snippet)), default=0)
    fence = "`" * max(3, longest_backticks + 1)
    return f"{_VERIFICATION_BLOCKED_LEAD}\n\n{fence}text\n{snippet}\n{fence}"


def _wait_for_pushed_pull_head(
    consumer: Consumer,
    version: str,
    runner: CommandRunner,
    pull: dict[str, JsonValue],
    *,
    pushed_head_sha: str,
    sleep: Callable[[float], None],
) -> dict[str, JsonValue]:
    for attempt in range(PUSHED_HEAD_VISIBILITY_ATTEMPTS):
        if pull.get("headRefOid") == pushed_head_sha or not pull_identity_matches(consumer, version, pull):
            break
        try:
            reject_rollout_downgrade(desired_version(str(pull.get("body", ""))), version)
        except RolloutError:
            break
        if attempt + 1 == PUSHED_HEAD_VISIBILITY_ATTEMPTS:
            break
        sleep(PUSHED_HEAD_VISIBILITY_DELAY.total_seconds())
        observed = pull_request(consumer, version, runner)
        if observed is not None:
            pull = observed
    return pull


@dataclass(frozen=True, slots=True)
class NoDeclaredBaseline:
    kind: ClassVar[Literal["undeclared"]] = "undeclared"
    path: ClassVar[None] = None
    expected: ClassVar[None] = None


@dataclass(frozen=True, slots=True)
class MissingBaseline:
    kind: ClassVar[Literal["missing"]] = "missing"
    expected: ClassVar[None] = None
    path: Path


@dataclass(frozen=True, slots=True)
class ExistingBaseline:
    kind: ClassVar[Literal["existing"]] = "existing"
    path: Path
    expected: bytes


type BaselineSnapshot = NoDeclaredBaseline | MissingBaseline | ExistingBaseline


@dataclass(frozen=True, slots=True)
class _RolloutBaseline:
    allowed_paths: frozenset[str]
    snapshot: BaselineSnapshot
    bootstrap: subprocess.CompletedProcess[str] | None

    @property
    def path(self) -> Path | None:
        return self.snapshot.path

    @property
    def expected(self) -> bytes | None:
        return self.snapshot.expected


def _prepare_rollout_baseline(
    consumer: Consumer,
    repo: Path,
    runner: CommandRunner,
    baseline_rules: tuple[str, ...],
    tool_prefix: tuple[str, ...],
    *,
    tool: tuple[str, ...],
    environment: Mapping[str, str],
    preserve_baselines: bool = False,
    repository_baseline_paths: Sequence[Path] = (),
    regenerate: bool = False,
) -> _RolloutBaseline:
    adopted = load_consumer_manifest(repo)
    baseline_relative = None if adopted is None else adopted.diagnostic_baseline
    allowed_baseline_paths = frozenset(
        (
            *(() if baseline_relative is None else (baseline_relative,)),
            *consumer.baseline_paths,
            *(path.relative_to(repo).as_posix() for path in repository_baseline_paths),
        )
    )
    baseline_path = None if baseline_relative is None else repo / baseline_relative
    if baseline_rules and not preserve_baselines and (baseline_path is None or baseline_relative is None):
        msg = (
            f"{consumer.name}: registry declares promoted baseline rules, but the updated "
            "consumer manifest does not declare diagnostic_baseline"
        )
        raise RolloutError(msg)
    bootstrap = _bootstrap_for_baseline(repo, tool_prefix, runner, environment, baseline_path=baseline_path)
    updates_baseline = bool(baseline_rules) or regenerate
    if not preserve_baselines and bootstrap is None and baseline_path is not None and updates_baseline:
        _generate_baseline(
            consumer,
            repo,
            runner=runner,
            tool=(*tool_prefix, *tool),
            environment=environment,
            baseline_path=baseline_path,
            selectors=() if regenerate else baseline_rules,
        )
    snapshot: BaselineSnapshot
    if baseline_path is None:
        snapshot = NoDeclaredBaseline()
    elif baseline_path.is_file():
        snapshot = ExistingBaseline(baseline_path, baseline_path.read_bytes())
    else:
        snapshot = MissingBaseline(baseline_path)
    return _RolloutBaseline(frozenset() if preserve_baselines else allowed_baseline_paths, snapshot, bootstrap)


def _generate_baseline(
    consumer: Consumer,
    repo: Path,
    *,
    runner: CommandRunner,
    tool: tuple[str, ...],
    environment: Mapping[str, str],
    baseline_path: Path,
    selectors: Sequence[str],
) -> None:
    command = [
        *tool,
        "baseline",
        "update",
        "--output",
        baseline_path.relative_to(repo).as_posix(),
        "--trust-repository-code",
        "--jobs",
        str(consumer.baseline_jobs),
    ]
    for selector in selectors:
        command.extend(("--rule", selector))
    scope = "scoped " if selectors else ""
    try:
        runner.run(tuple(command), cwd=repo, env=environment)
    except subprocess.CalledProcessError as exc:
        msg = f"{consumer.name}: {scope}diagnostic baseline generation failed:\n"
        raise RolloutError(msg + process_failure_detail(exc)) from exc
    if not baseline_path.is_file():
        msg = f"{consumer.name}: {scope}diagnostic baseline generation did not create {baseline_path}"
        raise RolloutError(msg)


def _bootstrap_for_baseline(
    repo: Path,
    tool_prefix: tuple[str, ...],
    runner: CommandRunner,
    environment: Mapping[str, str],
    *,
    baseline_path: Path | None,
) -> subprocess.CompletedProcess[str] | None:
    before = {repo / repository_baseline.PATH: repository_baseline.read_optional(repo)}
    if baseline_path is not None:
        before[baseline_path] = baseline_path.read_bytes() if baseline_path.is_file() else None
    bootstrap = run_consumer_bootstrap(repo, tool_prefix, runner, environment)
    adopted = load_consumer_manifest(repo)
    relative = None if adopted is None else adopted.diagnostic_baseline
    configured_path = None if relative is None else repo / relative
    if baseline_path != configured_path:
        msg = "consumer bootstrap changed the diagnostic baseline path"
        raise RolloutError(msg)
    for path, contents in before.items():
        if contents is not None or path.exists() or path.is_symlink():
            assert_baseline_unchanged(path, contents)
    if bootstrap is not None and baseline_path is not None and not baseline_path.is_file():
        msg = "consumer bootstrap failed before the diagnostic baseline was available:\n"
        raise RolloutError(msg + verification_detail(bootstrap))
    return bootstrap


def _verify_rollout_patch(
    consumer: Consumer,
    repo: Path,
    runner: CommandRunner,
    version: str,
    tool_prefix: tuple[str, ...],
    *,
    environment: Mapping[str, str],
    base_sha: str,
    baseline_path: Path | None,
    expected_baseline: bytes | None,
    consumer_baselines: Mapping[Path, bytes],
    allowed_workflow_paths: frozenset[str],
    allowed_baseline_paths: frozenset[str],
    allowed_paths: frozenset[str],
    standards_tool: tuple[str, ...] = (),
    native_pin_rewrites: Mapping[str, retirement.NativePinRewrite] | None = None,
    directive_rewrites: Mapping[str, oxlint_directives.SourcePostimage] = _NO_DIRECTIVE_REWRITES,
) -> str:
    verification_failure_detail = ""
    for attempt in range(MAX_VERIFICATION_ATTEMPTS):
        progress(consumer, f"verification attempt {attempt + 1}/{MAX_VERIFICATION_ATTEMPTS}")
        started = monotonic()
        verification: subprocess.CompletedProcess[str] | None = None
        try:
            with consumer_verification_runner(
                consumer, runner, base_sha, upgrade_paths=allowed_paths
            ) as verification_runner:
                verification = run_consumer_verification(
                    consumer,
                    repo,
                    verification_runner,
                    tool_prefix,
                    environment=consumer_verification_environment(environment, base_sha),
                    standards_tool=standards_tool,
                    base_sha=base_sha,
                    version=version,
                    baseline_path=baseline_path,
                )
        except ConsumerBaseMovedError as exc:
            if verification is None:
                raise
            msg = f"{exc}\n{verification_detail(verification)}"
            raise ConsumerBaseMovedError(msg) from exc
        progress(
            consumer,
            f"verification attempt {attempt + 1} finished in {monotonic() - started:.2f}s (exit {verification.returncode})",
        )
        assert_baseline_unchanged(baseline_path, expected_baseline)
        assert_baselines_unchanged(consumer_baselines)
        mutated = amend_safe_changes(
            repo,
            runner,
            version=version,
            allowed_workflow_paths=allowed_workflow_paths,
            allowed_baseline_paths=allowed_baseline_paths,
            allowed_paths=allowed_paths,
            native_pin_rewrites=native_pin_rewrites,
            directive_rewrites=directive_rewrites,
        )
        if verification.returncode == 0 and not mutated:
            break
        if mutated and attempt + 1 < MAX_VERIFICATION_ATTEMPTS:
            continue
        verification_failure_detail = verification_detail(verification)
        if mutated:
            verification_failure_detail += "\nconsumer verification did not converge after safe auto-fixes"
        break
    return verification_failure_detail


@contextmanager
def consumer_verification_runner(
    consumer: Consumer, runner: CommandRunner, base_sha: str, *, upgrade_paths: Collection[str]
) -> Generator[CommandRunner]:
    with consumer_work_runner(consumer, runner, base_sha, phase="verification", upgrade_paths=upgrade_paths) as watched:
        yield watched


@contextmanager
def consumer_work_runner(
    consumer: Consumer, runner: CommandRunner, base_sha: str, *, phase: str, upgrade_paths: Collection[str]
) -> Generator[CommandRunner]:
    if not isinstance(runner, SubprocessRunner) or not SUPPORTS_VERIFICATION_PROCESS_GROUPS:
        yield runner
        return
    poll_runner = replace(runner, command_timeout=min(runner.command_timeout, 10))
    watched = BaseWatch(
        base_sha,
        partial(_read_watched_consumer_base, consumer, poll_runner, base_sha, upgrade_paths=upgrade_paths),
        runner.command_timeout,
        poll_interval=BASE_WATCH_POLL_SECONDS,
        phase=phase,
    )
    try:
        with watched:
            yield watched
    except (OSError, RolloutError, subprocess.SubprocessError) as exc:
        if watched.moved_to is None:
            raise
        detail = process_failure_detail(exc) if isinstance(exc, subprocess.CalledProcessError) else str(exc)
        raise ConsumerBaseMovedError(
            _movement_detail(consumer, base_sha, watched, phase) + "\n" + detail[-_FAILURE_PREVIEW_CHARS:]
        ) from exc
    if watched.moved_to is not None:
        raise ConsumerBaseMovedError(_movement_detail(consumer, base_sha, watched, phase))


def _movement_detail(consumer: Consumer, base_sha: str, watched: BaseWatch, phase: str) -> str:
    return (
        f"{consumer.name}: consumer base moved from {base_sha} to {watched.moved_to} during {phase}; "
        f"cancelled stale {phase}; reconcile will retry from the refreshed base"
    )


def _read_watched_consumer_base(
    consumer: Consumer, runner: CommandRunner, base_sha: str, *, upgrade_paths: Collection[str]
) -> str | None:
    try:
        match live_consumer_base_sha(consumer, runner):
            case Failure():
                return None
            case Success(live_sha) if live_sha == base_sha:
                return base_sha
            case Success(live_sha):
                movement = base_movement_restart_reason(
                    consumer, base_sha, live_sha, runner, upgrade_paths=upgrade_paths
                )
    except OSError, RolloutError:
        return None
    match movement:
        case Success(None):
            return base_sha
        case Success():
            return live_sha
        case Failure():
            return None


def run_consumer_verification(
    consumer: Consumer,
    repo: Path,
    runner: CommandRunner,
    tool_prefix: tuple[str, ...],
    *,
    environment: Mapping[str, str],
    standards_tool: tuple[str, ...] = (),
    base_sha: str = "",
    version: str = "",
    baseline_path: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    def run(index: int, command: tuple[str, ...]) -> subprocess.CompletedProcess[str]:
        started = monotonic()
        try:
            result = runner.run((*tool_prefix, *command), cwd=repo, env=environment, check=False)
        finally:
            progress(consumer, f"verification command {index} finished in {monotonic() - started:.2f}s")
        report_consumer_timings(consumer, result.stdout)
        return result

    if (
        consumer.verify_metadata
        and standards_tool
        and metadata_verification.metadata_only_rollout(
            repo, runner, base_sha=base_sha, version=version, baseline_path=baseline_path
        )
    ):
        progress(consumer, "proved bundle/provenance-only diff; running full Standards check and metadata verification")
        standards = run(0, (*standards_tool, "check", "--trust-repository-code", "."))
        if standards.returncode != 0:
            return standards
        return run(1, consumer.verify_metadata)

    preparation = run(0, consumer.verify)
    if preparation.returncode != 0 or not consumer.verify_checks:
        return preparation
    with ThreadPoolExecutor(max_workers=consumer.verify_jobs) as executor:
        futures = [executor.submit(run, index, command) for index, command in enumerate(consumer.verify_checks, 1)]
        results = [future.result() for future in futures]
    failures = [
        f"verification command {index} failed (exit {result.returncode}):\n{verification_detail(result)}"
        for index, result in enumerate(results, 1)
        if result.returncode != 0
    ]
    return subprocess.CompletedProcess(consumer.verify, 1 if failures else 0, "\n\n".join(failures), "")


def report_consumer_timings(consumer: Consumer, output: str) -> None:
    count = 0
    for line in output.splitlines():
        if CONSUMER_TIMING.fullmatch(line) is not None:
            progress(consumer, f"consumer timing: {line}")
            count += 1
            if count == MAX_CONSUMER_TIMINGS:
                break


def _update_consumer_baselines(
    consumer: Consumer,
    repo: Path,
    runner: CommandRunner,
    tool_prefix: tuple[str, ...],
    bootstrap: subprocess.CompletedProcess[str] | None,
    *,
    environment: Mapping[str, str],
    failures: list[str],
    preserve_baselines: bool,
) -> dict[Path, bytes]:
    if bootstrap is None and consumer.baseline_update and not preserve_baselines:
        baseline_update = runner.run(
            (*tool_prefix, *consumer.baseline_update),
            cwd=repo,
            env=environment,
            check=False,
        )
        if baseline_update.returncode != 0:
            failures.append("consumer baseline update failed:\n" + verification_detail(baseline_update))
    consumer_baselines: dict[Path, bytes] = {}
    for relative in consumer.baseline_paths:
        path = repo / relative
        if not path.is_file():
            msg = f"{consumer.name}: consumer baseline update did not create {path}"
            raise RolloutError(msg)
        consumer_baselines[path] = path.read_bytes()
    return consumer_baselines


def _expected_retirement_rewrites(
    repo: Path, allowed_paths: frozenset[str], version: str
) -> Result[dict[str, bytes], str]:
    try:
        return Success(retirement.expected_rewrites(repo, allowed_paths, target_version=version))
    except ValueError as exc:
        return Failure(str(exc))


@dataclass(frozen=True, slots=True)
class _OxlintPruneTarget:
    relative: str
    command: adoption_lifecycle.Command


def prune_stale_oxlint_suppressions(
    repo: Path,
    runner: CommandRunner,
    tool_prefix: tuple[str, ...],
    *,
    environment: Mapping[str, str],
    version: str,
    allowed_paths: frozenset[str],
    preserved: Mapping[Path, adoption_transaction.FileSnapshot],
    report: Callable[[str], None],
) -> dict[str, int]:
    if version != _controller_version:
        report(
            f"leaving stale Oxlint suppressions: pruning requires controller {version}; running {_controller_version}"
        )
        return {}
    repository = repo.resolve()
    try:
        adopted = adoption_manifest.load(repository)
        if adopted is None or adoption_lifecycle.TYPESCRIPT_CAPABILITY not in adopted.enabled_capabilities:
            return {}
        targets = _eligible_oxlint_prune_targets(
            repository,
            adopted,
            allowed_paths=allowed_paths,
            preserved_paths=frozenset(path.resolve() for path in preserved),
        )
    except (OSError, TypeError, ValueError) as exc:
        report(f"leaving stale Oxlint suppressions: {exc}")
        return {}
    if not targets:
        return {}
    executor = _rollout_process_executor(runner, tool_prefix)
    pruned: dict[str, int] = {}
    for target in targets:
        argv = linting_external.local_node_binary_argv(
            "oxlint", target.command.argv, target.command.cwd, repository
        ) or tuple(target.command.argv)
        try:
            result = oxlint.prune_suppressions(
                replace(target.command, argv=argv),
                root=repository,
                runner=executor,
                environment=environment,
            )
        except ConsumerBaseMovedError:
            raise
        except (OSError, TypeError, ValueError, subprocess.SubprocessError) as exc:
            report(f"leaving stale Oxlint suppressions in {target.relative}: {exc}")
            continue
        if result.changed:
            pruned[target.relative] = pruned.get(target.relative, 0) + result.removed
    return pruned


def _eligible_oxlint_prune_targets(
    repository: Path,
    adopted: adoption_manifest.Manifest,
    *,
    allowed_paths: frozenset[str],
    preserved_paths: frozenset[Path],
) -> tuple[_OxlintPruneTarget, ...]:
    policy = Policy.from_manifest(repository, adopted)
    routed = linting_runner.group_paths(policy.filter_paths((str(repository),)), policy=policy)
    if not routed.typescript:
        return ()
    selection = oxlint.select_oxlint_commands(repository, routed.typescript, label="prune")
    eligible: list[_OxlintPruneTarget] = []
    for command in selection.commands:
        ledger = command.cwd / OXLINT_SUPPRESSIONS
        if is_link_like(ledger) or not ledger.is_file():
            continue
        resolved = ledger.resolve()
        if not resolved.is_relative_to(repository) or resolved in preserved_paths:
            continue
        relative = resolved.relative_to(repository).as_posix()
        if (
            relative not in allowed_paths
            or relative.startswith(".github/")
            or any(word in relative.lower() for word in _PROTECTED_PATH_WORDS)
        ):
            continue
        eligible.append(_OxlintPruneTarget(relative, command))
    return tuple(eligible)


def _rollout_process_executor(runner: CommandRunner, tool_prefix: tuple[str, ...]) -> linting_process.ProcessExecutor:
    def execute(request: linting_process.ProcessRequest) -> linting_process.ProcessOutput:
        completed = runner.run(
            (*tool_prefix, *request.argv),
            cwd=request.cwd,
            env=request.environment,
            check=False,
        )
        return linting_process.ProcessOutput(completed.returncode, completed.stdout, completed.stderr)

    return linting_process.RequestExecutor(execute, linting_process.ProcessCapabilities())


def remove_stale_suppressions(
    repo: Path,
    version: str,
    *,
    changed: Sequence[str],
    managed_paths: frozenset[str],
    retired_rewrites: Mapping[str, bytes],
    report: Callable[[str], None],
) -> dict[str, bytes]:
    try:
        unproven = {
            path
            for path in {*changed, *retired_rewrites}
            if (expected := retired_rewrites.get(path)) is None or (repo / path).read_bytes() != expected
        }
        planned = retirement.stale_suppression_rewrites(repo, managed_paths | unproven, target_version=version)
    except (OSError, SyntaxError, TypeError, ValueError) as exc:
        report(f"leaving stale suppressions: {exc}")
        return {}
    rewrites = {
        relative: contents
        for relative, contents in planned.items()
        if not relative.startswith(".github/") and not any(word in relative.lower() for word in _PROTECTED_PATH_WORDS)
    }
    for relative, contents in rewrites.items():
        adoption_transaction.atomic_write_bytes(repo, repo / relative, contents)
    return rewrites


def _validate_rollout_retirements(repo: Path, retired_rewrites: Mapping[str, bytes]) -> Result[frozenset[str], str]:
    try:
        return Success(retirement.validate_rewrites(repo, retired_rewrites))
    except ValueError as exc:
        return Failure(str(exc))


def allowed_rollout_workflows(repo: Path) -> frozenset[str]:
    return frozenset(
        relative
        for update in adoption_doctor.plan_version_pin_updates(repo)
        if (relative := update.path.relative_to(repo).as_posix()).startswith(".github/workflows/")
        and relative != COMMIT_POLICY_WORKFLOW_PATH
    )


def planned_pin_scripts(repo: Path) -> frozenset[str]:
    return frozenset(
        update.path.relative_to(repo).as_posix()
        for update in adoption_doctor.plan_version_pin_updates(repo)
        if update.path.suffix == ".py"
    )


def provable_pin_paths(
    paths: Sequence[str], *, pin_scripts: frozenset[str], retired_paths: frozenset[str]
) -> tuple[str, ...]:
    return tuple(
        path for path in paths if path not in retired_paths and (Path(path).suffix != ".py" or path in pin_scripts)
    )


def canonical_commit_policy_workflow_paths(repo: Path, paths: Sequence[str]) -> frozenset[str]:
    if COMMIT_POLICY_WORKFLOW_PATH not in paths:
        return frozenset()
    workflow = repo / COMMIT_POLICY_WORKFLOW_PATH
    if workflow.is_symlink() or not workflow.is_file():
        return frozenset()
    try:
        expected = adoption_scaffold.managed_commit_policy_workflow(repo).encode()
    except OSError, TypeError, ValueError:
        return frozenset()
    return frozenset({COMMIT_POLICY_WORKFLOW_PATH}) if workflow.read_bytes() == expected else frozenset()


if __name__ == "__main__":
    raise SystemExit(main())
