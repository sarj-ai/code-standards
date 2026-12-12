from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from hashlib import sha256
from pathlib import Path, PurePosixPath
import re
from typing import TYPE_CHECKING, Final, NamedTuple, NewType, NotRequired, TypedDict
from urllib.parse import urlparse

from sarj_standards.libs.typed_containers import is_object_tuple


if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import Self


SCHEMA_VERSION: Final = 1
SCHEMA_URI: Final = "https://standards.sarj.ai/schemas/analysis/v1"
ANALYSIS_SCHEMA: Final = Path(__file__).with_name("analysis.schema.json")
FINGERPRINT_VERSION: Final = 1
_SHA256_HEX_LENGTH: Final = 64
_WINDOWS_DRIVE = re.compile(r"^[A-Za-z]:")
AnalyzerId = NewType("AnalyzerId", str)
InvocationId = NewType("InvocationId", str)


class _EditKey(NamedTuple):
    path: str
    start_byte_offset: int
    end_byte_offset: int


class Severity(StrEnum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


class Completion(StrEnum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    FAILED = "failed"


class Conclusion(StrEnum):
    PASSED = "passed"
    FINDINGS = "findings"
    INCONCLUSIVE = "inconclusive"


class TrustMode(StrEnum):
    SAFE = "safe"
    TRUSTED = "trusted"


class CoverageDisposition(StrEnum):
    FAILED = "failed"
    UNSUPPORTED = "unsupported"
    EXCLUDED = "excluded"
    NOT_REQUESTED = "not-requested"


class FixSafety(StrEnum):
    SAFE = "safe"
    UNSAFE = "unsafe"


class CacheStatus(StrEnum):
    DISABLED = "disabled"
    HIT = "hit"
    MISS = "miss"


class _CoverageNotice(TypedDict):
    source: str
    reason: str
    fileCount: int
    disposition: str


class _PositionData(TypedDict):
    line: int
    character: int


class _RegionData(TypedDict):
    start: _PositionData
    end: _PositionData


class _LocationData(TypedDict):
    path: str
    position: NotRequired[_PositionData]
    range: NotRequired[_RegionData]


class _RelatedLocationData(TypedDict):
    label: str
    location: _LocationData


class _TextEditData(TypedDict):
    location: _LocationData
    replacement: str
    expectedTextHash: NotRequired[str]
    expectedSourceHash: NotRequired[str]


class _FixData(TypedDict):
    title: str
    safety: str
    edits: list[_TextEditData]


class _RuleDescriptorData(TypedDict):
    key: str
    name: str
    summary: str
    helpUrl: NotRequired[str]
    tags: NotRequired[list[str]]


class _FingerprintData(TypedDict):
    algorithm: int
    value: str


class _DiagnosticData(TypedDict):
    code: str
    message: str
    severity: str
    source: str
    location: _LocationData
    ruleId: NotRequired[str]
    help: NotRequired[str]
    helpUrl: NotRequired[str]
    ruleKey: NotRequired[str]
    relatedLocations: NotRequired[list[_RelatedLocationData]]
    notes: NotRequired[list[str]]
    fixes: NotRequired[list[_FixData]]
    tags: NotRequired[list[str]]
    fingerprint: NotRequired[_FingerprintData]


class _ExecutionIssueData(TypedDict):
    source: str
    kind: str
    message: str
    exitCode: NotRequired[int]


class _ToolReportData(TypedDict):
    name: str
    completion: str
    diagnosticCount: int
    issueCount: int
    analyzerId: str
    invocationId: str
    cache: str
    version: NotRequired[str]
    fileCount: NotRequired[int]
    baselinedDiagnosticCount: NotRequired[int]
    policyFailed: NotRequired[bool]
    ruleExecutions: NotRequired[list[_RuleExecutionData]]


_AnalysisReport = TypedDict(
    "_AnalysisReport",
    {
        "$schema": str,
        "schemaVersion": int,
        "root": str,
        "completion": str,
        "conclusion": str,
        "exitCode": int,
        "rules": list[_RuleDescriptorData],
        "diagnostics": list[_DiagnosticData],
        "issues": list[_ExecutionIssueData],
        "tools": list[_ToolReportData],
        "coverage": list[_CoverageNotice],
    },
)


@dataclass(frozen=True, slots=True)
class CoverageNotice:
    source: str
    reason: str
    file_count: int
    disposition: CoverageDisposition = CoverageDisposition.FAILED

    def __post_init__(self) -> None:
        _require_text(self.source, "coverage source")
        _require_text(self.reason, "coverage reason")
        _require_int(self.file_count, "coverage file count")
        if self.file_count < 1:
            msg = "coverage notice must describe at least one file"
            raise ValueError(msg)
        _require_instance(self.disposition, CoverageDisposition, "coverage disposition")

    @property
    def blocking(self) -> bool:
        return self.disposition is CoverageDisposition.FAILED

    def as_dict(self) -> _CoverageNotice:
        return {
            "source": self.source,
            "reason": self.reason,
            "fileCount": self.file_count,
            "disposition": self.disposition.value,
        }


@dataclass(frozen=True, slots=True)
class Position:
    line: int
    character: int
    byte_offset: int

    def __post_init__(self) -> None:
        _require_int(self.line, "position line")
        _require_int(self.character, "position character")
        _require_int(self.byte_offset, "position byte offset")
        if min(self.line, self.character, self.byte_offset) < 0:
            msg = "source positions cannot be negative"
            raise ValueError(msg)

    def as_dict(self) -> _PositionData:
        return {"line": self.line, "character": self.character}


@dataclass(frozen=True, slots=True)
class Region:
    start: Position
    end: Position

    def __post_init__(self) -> None:
        _require_instance(self.start, Position, "source region start")
        _require_instance(self.end, Position, "source region end")
        if self.end.byte_offset < self.start.byte_offset:
            msg = "source region end precedes its start"
            raise ValueError(msg)
        if (self.end.line, self.end.character) < (self.start.line, self.start.character):
            msg = "source region coordinates run backwards"
            raise ValueError(msg)

    def as_dict(self) -> _RegionData:
        return {"start": self.start.as_dict(), "end": self.end.as_dict()}


@dataclass(frozen=True, slots=True)
class Location:
    path: str
    position: Position | None = None
    region: Region | None = None

    def __post_init__(self) -> None:
        _require_text(self.path, "location path")
        path = PurePosixPath(self.path)
        if path.is_absolute() or _WINDOWS_DRIVE.match(self.path) or ".." in path.parts or "\\" in self.path:
            msg = "diagnostic location must be a repository-relative path"
            raise ValueError(msg)
        if self.position is not None and self.region is not None:
            msg = "a diagnostic location cannot carry both a point and a region"
            raise ValueError(msg)
        if self.position is not None:
            _require_instance(self.position, Position, "diagnostic position")
        if self.region is not None:
            _require_instance(self.region, Region, "diagnostic region")

    def as_dict(self) -> _LocationData:
        result: _LocationData = {"path": self.path}
        if self.region is not None:
            result["range"] = self.region.as_dict()
        elif self.position is not None:
            result["position"] = self.position.as_dict()
        return result


@dataclass(frozen=True, slots=True)
class RelatedLocation:
    label: str
    location: Location

    def __post_init__(self) -> None:
        _require_text(self.label, "related location label")
        _require_instance(self.location, Location, "related location")

    def as_dict(self) -> _RelatedLocationData:
        return {"label": self.label, "location": self.location.as_dict()}


@dataclass(frozen=True, slots=True)
class TextEdit:
    location: Location
    replacement: str
    expected_text_hash: str | None = None
    expected_source_hash: str | None = field(default=None, kw_only=True)

    def __post_init__(self) -> None:
        _require_instance(self.location, Location, "text edit location")
        if self.location.region is None:
            msg = "text edit location must contain an exact range"
            raise ValueError(msg)
        _require_text(self.replacement, "text edit replacement", allow_empty=True)
        if self.expected_text_hash is not None:
            _require_sha256(self.expected_text_hash, "expected text hash")
        if self.expected_source_hash is not None:
            _require_sha256(self.expected_source_hash, "expected source hash")

    def as_dict(self, *, include_fix_source_hashes: bool = False) -> _TextEditData:
        _require_instance(include_fix_source_hashes, bool, "include fix source hashes")
        result: _TextEditData = {"location": self.location.as_dict(), "replacement": self.replacement}
        if self.expected_text_hash is not None:
            result["expectedTextHash"] = self.expected_text_hash
        if include_fix_source_hashes and self.expected_source_hash is not None:
            result["expectedSourceHash"] = self.expected_source_hash
        return result


@dataclass(frozen=True, slots=True)
class Fix:
    title: str
    safety: FixSafety
    edits: tuple[TextEdit, ...]

    def __post_init__(self) -> None:
        _require_text(self.title, "fix title")
        _require_instance(self.safety, FixSafety, "fix safety")
        _require_tuple_items(self.edits, TextEdit, "fix edits")
        if not self.edits:
            msg = "fix must contain at least one edit"
            raise ValueError(msg)
        ordered = sorted(self.edits, key=_edit_key)
        if tuple(ordered) != self.edits:
            msg = "fix edits must be sorted by path and range"
            raise ValueError(msg)
        for previous, current in zip(self.edits, self.edits[1:], strict=False):
            if previous.location.path != current.location.path:
                continue
            previous_region = previous.location.region
            current_region = current.location.region
            if (
                previous_region is not None
                and current_region is not None
                and (previous_region.end.byte_offset > current_region.start.byte_offset)
            ):
                msg = "fix edits must not overlap"
                raise ValueError(msg)
        _require_matching_edit_sources(self.edits)

    def as_dict(self, *, include_fix_source_hashes: bool = False) -> _FixData:
        _require_instance(include_fix_source_hashes, bool, "include fix source hashes")
        return {
            "title": self.title,
            "safety": self.safety.value,
            "edits": [edit.as_dict(include_fix_source_hashes=include_fix_source_hashes) for edit in self.edits],
        }


@dataclass(frozen=True, slots=True)
class RuleDescriptor:
    key: str
    name: str
    summary: str
    help_url: str | None = None
    tags: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _require_text(self.key, "rule key")
        _require_text(self.name, "rule name")
        _require_text(self.summary, "rule summary")
        _require_tuple_text(self.tags, "rule tags")
        _require_unique_text(self.tags, "rule tags")
        _validate_help_url(self.help_url)

    def as_dict(self) -> _RuleDescriptorData:
        result: _RuleDescriptorData = {"key": self.key, "name": self.name, "summary": self.summary}
        if self.help_url is not None:
            result["helpUrl"] = self.help_url
        if self.tags:
            result["tags"] = list(self.tags)
        return result


@dataclass(frozen=True, slots=True)
class Diagnostic:
    code: str
    message: str
    severity: Severity
    source: str
    location: Location
    rule_id: str | None = None
    help: str | None = None
    help_url: str | None = None
    related: tuple[RelatedLocation, ...] = ()
    notes: tuple[str, ...] = ()
    fixes: tuple[Fix, ...] = ()
    tags: tuple[str, ...] = ()
    fingerprint: str | None = None

    def __post_init__(self) -> None:
        _require_text(self.code, "diagnostic code")
        _require_text(self.message, "diagnostic message", allow_empty=True)
        _require_text(self.source, "diagnostic source")
        _require_instance(self.severity, Severity, "diagnostic severity")
        _require_instance(self.location, Location, "diagnostic location")
        if self.rule_id is not None:
            _require_text(self.rule_id, "diagnostic rule id")
        if self.help is not None:
            _require_text(self.help, "diagnostic help", allow_empty=True)
        _validate_help_url(self.help_url)
        _require_tuple_items(self.related, RelatedLocation, "diagnostic related locations")
        _require_tuple_text(self.notes, "diagnostic notes")
        _require_tuple_items(self.fixes, Fix, "diagnostic fixes")
        _require_tuple_text(self.tags, "diagnostic tags")
        _require_unique_text(self.tags, "diagnostic tags")
        if self.fingerprint is not None:
            _require_text(self.fingerprint, "diagnostic fingerprint")

    def as_dict(self, *, include_fix_source_hashes: bool = False) -> _DiagnosticData:
        _require_instance(include_fix_source_hashes, bool, "include fix source hashes")
        result: _DiagnosticData = {
            "code": self.code,
            "message": self.message,
            "severity": self.severity.value,
            "source": self.source,
            "location": self.location.as_dict(),
        }
        if self.rule_id is not None:
            result["ruleId"] = self.rule_id
        if self.help is not None:
            result["help"] = self.help
        if self.help_url is not None:
            result["helpUrl"] = self.help_url
        result["ruleKey"] = f"{self.source}:{self.rule_id or self.code}"
        if self.related:
            result["relatedLocations"] = [item.as_dict() for item in self.related]
        if self.notes:
            result["notes"] = list(self.notes)
        if self.fixes:
            result["fixes"] = [item.as_dict(include_fix_source_hashes=include_fix_source_hashes) for item in self.fixes]
        if self.tags:
            result["tags"] = list(self.tags)
        if self.fingerprint is not None:
            result["fingerprint"] = {"algorithm": FINGERPRINT_VERSION, "value": self.fingerprint}
        return result


@dataclass(frozen=True, slots=True)
class ExecutionIssue:
    source: str
    kind: str
    message: str
    exit_code: int | None = None

    def __post_init__(self) -> None:
        _require_text(self.source, "execution issue source")
        _require_text(self.kind, "execution issue kind")
        _require_text(self.message, "execution issue message", allow_empty=True)
        if self.exit_code is not None:
            _require_int(self.exit_code, "execution issue exit code")

    def as_dict(self) -> _ExecutionIssueData:
        result: _ExecutionIssueData = {"source": self.source, "kind": self.kind, "message": self.message}
        if self.exit_code is not None:
            result["exitCode"] = self.exit_code
        return result


class RuleExecutionState(StrEnum):
    RAN = "ran"
    SKIPPED = "skipped"
    UNTRACKED = "untracked"
    FAILED = "failed"
    DISABLED = "disabled"
    IGNORED = "ignored"


class _RuleExecutionData(TypedDict):
    ruleId: str
    execution: str
    requiresTypeInformation: bool | None
    fileCount: int
    reason: NotRequired[str]


@dataclass(frozen=True, slots=True)
class RuleExecution:
    rule_id: str
    execution: RuleExecutionState
    file_count: int
    requires_type_information: bool | None
    reason: str | None = None

    def __post_init__(self) -> None:
        _require_text(self.rule_id, "execution rule ID")
        _require_instance(self.execution, RuleExecutionState, "rule execution state")
        _require_int(self.file_count, "rule execution file count")
        if self.file_count < 1:
            msg = "rule execution must describe at least one file"
            raise ValueError(msg)
        if self.requires_type_information is not None:
            _require_instance(self.requires_type_information, bool, "type-information requirement")
        if self.reason is not None:
            _require_text(self.reason, "rule execution reason")
        if (
            self.execution is RuleExecutionState.RAN
            and self.requires_type_information is None  # sarj-noqa: SARJ796 -- Public flat record wire API.
        ):
            msg = "evaluated rules must declare their type-information requirement"
            raise ValueError(msg)
        if self.execution is RuleExecutionState.RAN and self.reason is not None:
            msg = "completed rule execution must not carry an unevaluated reason"
            raise ValueError(msg)
        if self.execution is not RuleExecutionState.RAN and self.reason is None:
            msg = "unevaluated rule execution states must explain their reason"
            raise ValueError(msg)
        if self.reason == "missing-type-information" and (
            self.requires_type_information is not True or self.execution is not RuleExecutionState.SKIPPED
        ):
            msg = "missing type information requires a skipped, explicitly typed rule"
            raise ValueError(msg)

    def as_dict(self) -> _RuleExecutionData:
        result: _RuleExecutionData = {
            "ruleId": self.rule_id,
            "execution": self.execution.value,
            "requiresTypeInformation": self.requires_type_information,
            "fileCount": self.file_count,
        }
        if self.reason is not None:
            result["reason"] = self.reason
        return result


@dataclass(frozen=True, slots=True)
class ToolReport:
    name: str
    completion: Completion
    diagnostics: tuple[Diagnostic, ...] = ()
    issues: tuple[ExecutionIssue, ...] = ()
    analyzer_id: AnalyzerId | None = None
    invocation_id: InvocationId | None = None
    version: str | None = None
    duration_ms: int | None = None
    file_count: int | None = None
    cache_status: CacheStatus = CacheStatus.DISABLED
    baselined_count: int = 0
    policy_failed: bool = False
    rule_executions: tuple[RuleExecution, ...] = ()

    def __post_init__(self) -> None:
        _require_text(self.name, "tool name")
        _require_instance(self.completion, Completion, "tool completion")
        _require_tuple_items(self.diagnostics, Diagnostic, "tool diagnostics")
        _require_tuple_items(self.issues, ExecutionIssue, "tool issues")
        _require_tuple_items(self.rule_executions, RuleExecution, "rule executions")
        if self.completion is Completion.COMPLETE and any(
            item.execution is RuleExecutionState.FAILED for item in self.rule_executions
        ):
            msg = "a complete tool report cannot contain failed rule executions"
            raise ValueError(msg)
        if self.completion is Completion.COMPLETE and self.issues:
            msg = "a complete tool report cannot contain execution issues"
            raise ValueError(msg)
        if self.completion is not Completion.COMPLETE and not self.issues:
            msg = "an incomplete tool report must explain its execution issue"
            raise ValueError(msg)
        for value, label in (
            (self.analyzer_id, "analyzer id"),
            (self.invocation_id, "invocation id"),
            (self.version, "tool version"),
        ):
            if value is not None:
                _require_text(value, label)
        for value, label in ((self.duration_ms, "duration"), (self.file_count, "file count")):
            if value is not None:
                _require_int(value, label)
                if value < 0:
                    msg = f"{label} cannot be negative"
                    raise ValueError(msg)
        _require_instance(self.cache_status, CacheStatus, "cache status")
        _require_instance(self.policy_failed, bool, "policy failure")
        if self.policy_failed and not self.diagnostics:
            msg = "policy failure must retain diagnostic evidence"
            raise ValueError(msg)
        _require_int(self.baselined_count, "baselined diagnostic count")
        if self.baselined_count < 0:
            msg = "baselined diagnostic count cannot be negative"
            raise ValueError(msg)

    def as_dict(self) -> _ToolReportData:
        result: _ToolReportData = {
            "name": self.name,
            "completion": self.completion.value,
            "diagnosticCount": len(self.diagnostics),
            "issueCount": len(self.issues),
            "analyzerId": self.analyzer_id or self.name,
            "invocationId": self.invocation_id or self.name,
            "cache": self.cache_status.value,
        }
        if self.version is not None:
            result["version"] = self.version
        if self.file_count is not None:
            result["fileCount"] = self.file_count
        if self.baselined_count:
            result["baselinedDiagnosticCount"] = self.baselined_count
        if self.policy_failed:
            result["policyFailed"] = True
        if self.rule_executions:
            result["ruleExecutions"] = [item.as_dict() for item in self.rule_executions]
        return result


@dataclass(frozen=True, slots=True)
class AnalysisReport:
    root: Path
    completion: Completion
    conclusion: Conclusion
    tools: tuple[ToolReport, ...]
    coverage: tuple[CoverageNotice, ...] = ()

    def __post_init__(self) -> None:
        _require_instance(self.root, Path, "analysis root")
        _require_instance(self.completion, Completion, "analysis completion")
        _require_instance(self.conclusion, Conclusion, "analysis conclusion")
        expected = _analysis_state(self.tools, self.coverage)
        if self.completion is not expected.completion:
            msg = f"analysis completion must be {expected.completion.value} for its tool and coverage states"
            raise ValueError(msg)
        if self.conclusion is not expected.conclusion:
            msg = f"analysis conclusion must be {expected.conclusion.value} for its findings and issues"
            raise ValueError(msg)

    @classmethod
    def from_tools(
        cls, root: Path, tools: tuple[ToolReport, ...], *, coverage: tuple[CoverageNotice, ...] = ()
    ) -> Self:
        """Derive state while preserving tool order, diagnostics and supplied coverage."""
        _require_instance(root, Path, "analysis root")
        state = _analysis_state(tools, coverage)
        return cls(root, state.completion, state.conclusion, tools, coverage)

    @property
    def diagnostics(self) -> tuple[Diagnostic, ...]:
        return tuple(self.iter_diagnostics())

    def iter_diagnostics(self) -> Iterator[Diagnostic]:
        return (diagnostic for tool in self.tools for diagnostic in tool.diagnostics)

    @property
    def issues(self) -> tuple[ExecutionIssue, ...]:
        return tuple(issue for tool in self.tools for issue in tool.issues)

    @property
    def exit_code(self) -> int:
        if any(tool.issues for tool in self.tools) or any(item.blocking for item in self.coverage):
            return 2
        return (
            1
            if any(tool.policy_failed for tool in self.tools)
            or any(item.severity is Severity.ERROR for tool in self.tools for item in tool.diagnostics)
            else 0
        )

    @property
    def ok(self) -> bool:
        return self.exit_code == 0

    def as_dict(self, *, include_fix_source_hashes: bool = False) -> _AnalysisReport:
        _require_instance(include_fix_source_hashes, bool, "include fix source hashes")
        rules: dict[str, RuleDescriptor] = {}
        identities: dict[str, tuple[str, str]] = {}
        for item in self.iter_diagnostics():
            identity = (item.source, item.rule_id or item.code)
            key = f"{item.source}:{item.rule_id or item.code}"
            if identities.setdefault(key, identity) != identity:
                msg = f"diagnostic rule key {key!r} refers to distinct source/rule identities"
                raise ValueError(msg)
            if key not in rules:
                rules[key] = RuleDescriptor(
                    key, item.rule_id or item.code, item.help or item.rule_id or item.code, item.help_url, item.tags
                )
        return {
            "$schema": SCHEMA_URI,
            "schemaVersion": SCHEMA_VERSION,
            "root": ".",
            "completion": self.completion.value,
            "conclusion": self.conclusion.value,
            "exitCode": self.exit_code,
            "rules": [rules[key].as_dict() for key in sorted(rules)],
            "diagnostics": [
                item.as_dict(include_fix_source_hashes=include_fix_source_hashes) for item in self.iter_diagnostics()
            ],
            "issues": [item.as_dict() for item in self.issues],
            "tools": [item.as_dict() for item in self.tools],
            "coverage": [item.as_dict() for item in self.coverage],
        }


@dataclass(frozen=True, slots=True)
class _AnalysisState:
    completion: Completion
    conclusion: Conclusion


def _analysis_state(tools: tuple[ToolReport, ...], coverage: tuple[CoverageNotice, ...]) -> _AnalysisState:
    _require_tuple_items(tools, ToolReport, "analysis tools")
    _require_tuple_items(coverage, CoverageNotice, "analysis coverage")
    has_issues = any(tool.issues for tool in tools)
    has_findings = any(tool.diagnostics for tool in tools)
    is_incomplete = has_issues or any(item.blocking for item in coverage)
    completion = (
        Completion.FAILED
        if tools and all(tool.completion is Completion.FAILED for tool in tools)
        else Completion.COMPLETE
        if not is_incomplete and all(tool.completion is Completion.COMPLETE for tool in tools)
        else Completion.PARTIAL
    )
    conclusion = (
        Conclusion.FINDINGS if has_findings else Conclusion.INCONCLUSIVE if is_incomplete else Conclusion.PASSED
    )
    return _AnalysisState(completion, conclusion)


def diagnostic_fingerprint(diagnostic: Diagnostic, *, anchor: str) -> str:
    _require_text(anchor, "diagnostic fingerprint anchor", allow_empty=True)
    identity = "\0".join(
        (
            str(FINGERPRINT_VERSION),
            diagnostic.source,
            diagnostic.rule_id or diagnostic.code,
            diagnostic.location.path,
            anchor,
        )
    )
    return sha256(identity.encode("utf-8", errors="surrogatepass")).hexdigest()


def _edit_key(edit: TextEdit) -> _EditKey:
    region = edit.location.region
    if region is None:
        msg = "text edit location must contain an exact range"
        raise ValueError(msg)
    return _EditKey(edit.location.path, region.start.byte_offset, region.end.byte_offset)


def _require_matching_edit_sources(edits: tuple[TextEdit, ...]) -> None:
    source_hashes: dict[str, str] = {}
    for edit in edits:
        digest = edit.expected_source_hash
        if digest is None:
            continue
        path = edit.location.path
        if source_hashes.setdefault(path, digest) != digest:
            msg = f"fix edits for {path} must refer to the same source revision"
            raise ValueError(msg)


def _validate_help_url(value: str | None) -> None:
    if value is None:
        return
    _require_text(value, "diagnostic help URL")
    parsed = urlparse(value)
    if parsed.scheme != "https" or not parsed.netloc or any(char.isspace() for char in value):
        msg = "diagnostic help URL must be an absolute HTTPS URI"
        raise ValueError(msg)


def _require_tuple_text(value: object, label: str) -> None:
    if not is_object_tuple(value):
        msg = f"{label} must be a tuple of non-empty strings"
        raise TypeError(msg)
    for item in value:
        if not isinstance(item, str) or not item:
            msg = f"{label} must be a tuple of non-empty strings"
            raise TypeError(msg)


def _require_unique_text(value: tuple[str, ...], label: str) -> None:
    if len(value) != len(set(value)):
        msg = f"{label} must not contain duplicates"
        raise ValueError(msg)


def _require_text(value: object, label: str, *, allow_empty: bool = False) -> None:
    if type(value) is not str or (not allow_empty and not value):
        msg = f"{label} must not be empty"
        raise ValueError(msg)


def _require_sha256(value: str, label: str) -> None:
    _require_text(value, label)
    if len(value) != _SHA256_HEX_LENGTH or any(char not in "0123456789abcdef" for char in value):
        msg = f"{label} must be a lowercase SHA-256 digest"
        raise ValueError(msg)


def _require_int(value: int, label: str) -> None:
    if type(value) is not int:
        msg = f"{label} must be an integer"
        raise TypeError(msg)


def _require_instance(value: object, expected: type[object], label: str) -> None:
    if not isinstance(value, expected):
        msg = f"{label} must be {expected.__name__}"
        raise TypeError(msg)


def _require_tuple_items(value: object, expected: type[object], label: str) -> None:
    if not is_object_tuple(value):
        invalid = True
    else:
        invalid = type(value) is not tuple or any(not isinstance(item, expected) for item in value)
    if invalid:
        msg = f"{label} must be a tuple of {expected.__name__} values"
        raise TypeError(msg)
