from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
import json
from pathlib import PurePosixPath
import re
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, Literal, NewType, Self


if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping


_KEBAB_CASE: Final = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_MAX_SUMMARY_LENGTH: Final = 160
_PUBLIC_PAIR_SIZE: Final = 2

RuleId = NewType("RuleId", str)
MessageId = NewType("MessageId", str)
ProblemKey = NewType("ProblemKey", str)
HttpsUrl = NewType("HttpsUrl", str)
RelativePath = NewType("RelativePath", PurePosixPath)


def problem_key(value: str) -> ProblemKey:
    if not _KEBAB_CASE.fullmatch(value):
        msg = "problem key must be non-empty lowercase kebab-case"
        raise ValueError(msg)
    return ProblemKey(value)


def relative_path(value: str | PurePosixPath) -> RelativePath:
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or not path.name or "\\" in path.as_posix():
        msg = "example file paths must be safe relative paths"
        raise ValueError(msg)
    return RelativePath(path)


def https_url(value: str) -> HttpsUrl:
    if not value.startswith("https://"):
        msg = "catalog documentation must use https"
        raise ValueError(msg)
    return HttpsUrl(value)


_DEFAULT_CASE_PATH = relative_path("case.txt")


class Language(StrEnum):
    PYTHON = "python"
    TYPESCRIPT = "typescript"
    MARKDOWN = "markdown"
    SQL = "sql"
    IAC = "iac"
    CONFIG = "config"
    SHELL = "shell"


type Languages = tuple[Language, *tuple[Language, ...]]


class RuleOrigin(StrEnum):
    UPSTREAM = "upstream"
    SARJ = "sarj"


class RuleEngine(StrEnum):
    CHECKOV = "checkov"
    IAC = "iac"
    OXLINT = "oxlint"
    PYTHON = "python"
    SQL = "sql"
    TEXT = "text"
    ZIZMOR = "zizmor"

    @classmethod
    def _missing_(
        cls,
        value: object,  # sarj-noqa: SARJ528 -- Enum lookup hands every unmatched raw value to this hook.
    ) -> RuleEngine | None:
        return cls.OXLINT if value == "eslint" else None


@dataclass(frozen=True, slots=True, order=True)
class RuleSelector:
    engine: RuleEngine
    rule_id: RuleId

    def __post_init__(self) -> None:
        valid = (
            re.fullmatch(r"CKV(?:2)?_[A-Z0-9]+_[0-9]+", self.rule_id)
            if self.engine is RuleEngine.CHECKOV
            else _KEBAB_CASE.fullmatch(self.rule_id)
        )
        if not valid:
            msg = "rule ID must be non-empty lowercase kebab-case"
            raise ValueError(msg)

    @classmethod
    def parse(cls, value: str) -> Self:
        engine_text, separator, rule_text = value.partition(":")
        if not separator or ":" in rule_text:
            msg = "rule selector must use canonical ENGINE:ID form"
            raise ValueError(msg)
        try:
            engine = RuleEngine(engine_text)
        except ValueError as exc:
            msg = f"unknown custom-rule engine: {engine_text}"
            raise ValueError(msg) from exc
        return cls(engine, RuleId(rule_text))

    def __str__(self) -> str:
        return f"{self.engine.value}:{self.rule_id}"

    @property
    def native_rule_id(self) -> str:
        if self.engine is RuleEngine.OXLINT:
            return f"@sarj/{self.rule_id}"
        return str(self.rule_id)


@dataclass(frozen=True, slots=True)
class RuleSelection:
    selectors: frozenset[RuleSelector]

    @classmethod
    def from_values(cls, values: Iterable[str | RuleSelector]) -> Self:
        if isinstance(values, str):
            msg = "rule selection must be an iterable of selector values, not one string"
            raise TypeError(msg)
        parsed: set[RuleSelector] = set()
        for value in values:
            if isinstance(value, RuleSelector):
                parsed.add(value)
            else:
                parsed.add(RuleSelector.parse(value))
        return cls(frozenset(parsed))

    @property
    def engines(self) -> frozenset[RuleEngine]:
        return frozenset(selector.engine for selector in self.selectors)

    def ids_for(self, engine: RuleEngine) -> frozenset[RuleId]:
        return frozenset(selector.rule_id for selector in self.selectors if selector.engine is engine)

    def native_ids_for(self, engine: RuleEngine) -> frozenset[str]:
        return frozenset(selector.native_rule_id for selector in self.selectors if selector.engine is engine)


class RuleCategory(StrEnum):
    ARCHITECTURE = "architecture"
    CORRECTNESS = "correctness"
    MAINTAINABILITY = "maintainability"
    PERFORMANCE = "performance"
    SECURITY = "security"
    STYLE = "style"
    TESTING = "testing"


class DefaultLevel(StrEnum):
    ERROR = "error"
    OFF = "off"
    WARNING = "warning"


class RuleStatus(StrEnum):
    ACTIVE = "active"
    RENAMED = "renamed"
    RETIRED = "retired"


class AutofixPolicy(StrEnum):
    NONE = "none"
    SUGGESTION = "suggestion"
    SAFE = "safe"


class ExpectedOutcome(StrEnum):
    MATCH = "match"
    NO_MATCH = "no-match"


ExampleOutcome = ExpectedOutcome
Severity = DefaultLevel
type DiagnosticSeverity = Literal[DefaultLevel.ERROR, DefaultLevel.WARNING]


def diagnostic_severity(value: DefaultLevel) -> DiagnosticSeverity:
    if value is DefaultLevel.ERROR or value is DefaultLevel.WARNING:
        return value
    msg = "native diagnostic severity must be error or warning"
    raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class RuleExample:
    outcome: ExpectedOutcome
    files: Mapping[str, str]
    focus_path: str
    expected_count: int
    title: str
    public: bool = False
    fixed_files: Mapping[str, str] = MappingProxyType({})
    scenario: str = "primary"
    rule_options_json: str | None = None
    installed_dependencies: Mapping[str, str] = MappingProxyType({})

    @property
    def focus_source(self) -> str:
        return self.files[self.focus_path]


@dataclass(frozen=True, slots=True)
class RuleDocumentation:
    summary: str
    rationale: str
    remediation: str
    category: RuleCategory
    default_level: DefaultLevel = DefaultLevel.ERROR
    autofix: AutofixPolicy = AutofixPolicy.NONE
    aliases: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()
    examples: Mapping[str, RuleExample] = field(default_factory=dict[str, RuleExample])

    def __post_init__(self) -> None:
        for label, value in (
            ("summary", self.summary),
            ("rationale", self.rationale),
            ("remediation", self.remediation),
        ):
            if not value.strip():
                msg = f"rule {label} must not be empty"
                raise ValueError(msg)
        if "\n" in self.summary or len(self.summary) > _MAX_SUMMARY_LENGTH:
            msg = f"rule summary must be one line of at most {_MAX_SUMMARY_LENGTH} characters"
            raise ValueError(msg)
        if len(self.aliases) != len(set(self.aliases)) or any(
            not _KEBAB_CASE.fullmatch(alias) for alias in self.aliases
        ):
            msg = "rule aliases must be unique lowercase kebab-case IDs"
            raise ValueError(msg)
        if any(not _KEBAB_CASE.fullmatch(example_id) for example_id in self.examples):
            msg = "example ID must be non-empty lowercase kebab-case"
            raise ValueError(msg)
        self._validate_public_scenarios()

    def _validate_public_scenarios(self) -> None:
        public = tuple(example for example in self.examples.values() if example.public)
        for scenario in {example.scenario for example in public}:
            pair = tuple(example for example in public if example.scenario == scenario)
            if len(pair) != _PUBLIC_PAIR_SIZE or {example.outcome for example in pair} != {
                ExpectedOutcome.MATCH,
                ExpectedOutcome.NO_MATCH,
            }:
                msg = f"published example scenario {scenario!r} must contain both matching and non-matching cases exactly once"
                raise ValueError(msg)


@dataclass(frozen=True, slots=True, kw_only=True)
class RuleSpec(RuleDocumentation):
    engine: RuleEngine
    rule_id: RuleId
    code: str | None
    languages: frozenset[Language]
    file_patterns: tuple[str, ...] = ()
    message_ids: tuple[MessageId, ...] = ()
    options_schema: str | None = None
    references: tuple[str, ...] = ()
    since: str | None = None

    def __post_init__(self) -> None:
        RuleDocumentation.__post_init__(self)
        self._validate_identity()
        if self.autofix is AutofixPolicy.NONE and any(example.fixed_files for example in self.examples.values()):
            msg = "rules without autofix must not publish fixed example files"
            raise ValueError(msg)
        self._validate_metadata()
        if self.options_schema is not None:
            try:
                parsed_schema: object = json.loads(self.options_schema)  # pyright: ignore[reportAny] -- narrow the standard-library JSON boundary below.
            except (
                json.JSONDecodeError
            ) as exc:  # sarj-noqa: SARJ585 -- Pydantic rule-schema rejection must use sanitized ValueError.
                msg = "rule options schema must be valid JSON"
                raise ValueError(msg) from exc
            if not isinstance(parsed_schema, dict):
                msg = "rule options schema must be a JSON object"
                raise ValueError(msg)

    def _validate_identity(self) -> None:
        if not _KEBAB_CASE.fullmatch(self.rule_id):
            msg = "rule ID must be non-empty lowercase kebab-case"
            raise ValueError(msg)
        if self.code is not None and not self.code.strip():
            msg = "rule code must be non-empty when present"
            raise ValueError(msg)
        if not self.languages:
            msg = "rule must name at least one language"
            raise ValueError(msg)
        if self.rule_id in self.aliases:
            msg = "rule aliases must be historical IDs, not the live rule ID"
            raise ValueError(msg)

    def _validate_metadata(self) -> None:
        if len(self.message_ids) != len(set(self.message_ids)) or any(not value.strip() for value in self.message_ids):
            msg = "rule message IDs must be unique and non-empty"
            raise ValueError(msg)
        if len(self.file_patterns) != len(set(self.file_patterns)) or any(
            not pattern.strip() for pattern in self.file_patterns
        ):
            msg = "rule file patterns must be unique and non-empty"
            raise ValueError(msg)
        if any(not reference.startswith("https://") for reference in self.references):
            msg = "rule references must use https"
            raise ValueError(msg)
        if self.since is not None and not self.since.strip():
            msg = "rule since version must not be empty when present"
            raise ValueError(msg)

    @property
    def key(self) -> str:
        """Return the collision-free, engine-qualified rule identity."""
        return f"{self.engine.value}:{self.rule_id}"


@dataclass(frozen=True, slots=True)
class RuleProblem:
    key: ProblemKey
    summary: str
    harm: str
    languages: Languages
    bad_examples: tuple[str, *tuple[str, ...]]
    good_examples: tuple[str, *tuple[str, ...]]
    exclusions: tuple[str, ...] = ()
    autofix: AutofixPolicy = AutofixPolicy.NONE


@dataclass(frozen=True, slots=True)
class CatalogRule:
    identifier: str
    summary: str
    origin: RuleOrigin
    languages: Languages
    configurable: bool = False
    documentation: HttpsUrl | None = None

    def __post_init__(self) -> None:
        if not self.identifier.strip() or not self.summary.strip():
            msg = "catalog rule identifier and summary must not be empty"
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class Finding:
    rule_id: RuleId
    line: int
    column: int
    message: str

    def __post_init__(self) -> None:
        if not self.rule_id.strip() or not self.message.strip():
            msg = "finding rule ID and message must not be empty"
            raise ValueError(msg)
        if self.line < 1 or self.column < 1:
            msg = "finding locations are one-based"
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class EvaluationCase:
    case_id: str
    language: Language
    source: str = field(repr=False)
    expected: ExpectedOutcome = ExpectedOutcome.NO_MATCH
    path: RelativePath = _DEFAULT_CASE_PATH
    private: bool = False

    def __post_init__(self) -> None:
        if not self.case_id.strip() or not self.source:
            msg = "evaluation case ID and source must not be empty"
            raise ValueError(msg)

    @property
    def report_path(self) -> str:
        """Return a stable path that never reveals a private corpus layout."""
        return "<private>" if self.private else self.path.as_posix()

    @property
    def report_id(self) -> str:
        """Redact private case labels before they enter a report."""
        return "<private>" if self.private else self.case_id


@dataclass(frozen=True, slots=True, kw_only=True)
class NativeRuleSpec(RuleDocumentation):
    engine: str
    rule_id: str
    code: str

    @property
    def key(self) -> str:
        return f"{self.engine}:{self.rule_id}"

    @property
    def public_examples(self) -> Mapping[str, RuleExample]:
        return {example_id: example for example_id, example in self.examples.items() if example.public}
