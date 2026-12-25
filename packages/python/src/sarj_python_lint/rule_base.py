from __future__ import annotations

from abc import ABC, abstractmethod
import ast
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import StrEnum
import re
import threading
from typing import TYPE_CHECKING, ClassVar, Final, final

from sarj_rule_contracts import (
    AutofixPolicy as AutofixPolicy,
    DiagnosticSeverity as DiagnosticSeverity,
    ExampleOutcome as ExampleOutcome,
    NativeRuleSpec as NativeRuleSpec,
    RuleCategory as RuleCategory,
    RuleDocumentation as RuleDocumentation,
    RuleExample as RuleExample,
    Severity as Severity,
    diagnostic_severity,
)

from sarj_python_lint._python_target import PythonTargetFacts
from sarj_python_lint.suppression_policy import PROTECTED_SUPPRESSION_CODES


if TYPE_CHECKING:
    from collections.abc import Generator, Mapping, Sequence, Set as AbstractSet
    from pathlib import Path

    from sarj_python_lint._analysis_session import AnalysisSession
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet


REPO_BLOB: Final = "https://github.com/sarj-ai/code-standards/blob/main"
TESTS_DIR: Final = "packages/python/tests/rules"


_SARJ_NOQA_RE = re.compile(
    r"#\s*sarj-noqa\b(?::\s*([A-Za-z0-9_, ]+))?",
    re.IGNORECASE,
)


@final
class _SuppressionUses(threading.local):
    current: set[tuple[int, str]] | None = None
    lifted: AbstractSet[tuple[int, str]] = frozenset()


_SUPPRESSION_USES: Final = _SuppressionUses()


def is_suppressed(source_lines: Sequence[str], line: int, code: str) -> bool:
    return SuppressionIndex(source_lines).is_suppressed(line, code)


@contextmanager
def recorded_suppressions() -> Generator[set[tuple[int, str]]]:
    uses: set[tuple[int, str]] = set()
    outer = _SUPPRESSION_USES.current
    _SUPPRESSION_USES.current = uses
    try:
        yield uses
    finally:
        _SUPPRESSION_USES.current = outer


@contextmanager
def lifted_suppressions(lifted: AbstractSet[tuple[int, str]]) -> Generator[None]:
    outer = _SUPPRESSION_USES.lifted
    _SUPPRESSION_USES.lifted = lifted
    try:
        yield
    finally:
        _SUPPRESSION_USES.lifted = outer


@final
class SuppressionIndex:
    __slots__ = ("_comments", "_source_lines")

    def __init__(self, source_lines: Sequence[str]) -> None:
        self._source_lines = source_lines
        self._comments: Mapping[int, str] | None = None

    def is_suppressed(self, line: int, code: str) -> bool:
        normalized_code = code.upper()
        if (
            normalized_code in PROTECTED_SUPPRESSION_CODES
            or normalized_code not in self.codes(line)
            or (line, normalized_code) in _SUPPRESSION_USES.lifted
        ):
            return False
        if (uses := _SUPPRESSION_USES.current) is not None:
            uses.add((line, normalized_code))
        return True

    def codes(self, line: int) -> frozenset[str]:
        if line < 1 or line > len(self._source_lines) or not _SARJ_NOQA_RE.search(self._source_lines[line - 1]):
            return frozenset()
        if self._comments is None:
            from sarj_python_lint.rules._suppression_comments import comment_lines  # ruff: ignore[import-outside-top-level] -- comment scanner depends on rule_base.

            self._comments = comment_lines(tuple(self._source_lines))
        comment = self._comments.get(line, "")
        match = _SARJ_NOQA_RE.search(comment)
        if match is None:
            return frozenset()
        codes_str = match.group(1)
        trailing = comment[match.end() :]
        if codes_str is None:
            return frozenset()
        reason = trailing.lstrip()
        single_dash_reason = reason.startswith("-") and (codes_str[-1:].isspace() or trailing[:1].isspace())
        if reason and not reason.startswith(("--", "—", "–")) and not single_dash_reason:
            return frozenset()
        parts = tuple(part.strip() for part in codes_str.split(","))
        if any(not part for part in parts):
            return frozenset()
        return frozenset(part.upper() for part in parts)


class ColumnEncoding(StrEnum):
    UTF8_BYTES = "utf8-bytes"
    CODEPOINTS = "codepoints"


class DiagnosticSubject(StrEnum):
    FIELD_TYPE_CONSENSUS = "field-type-consensus"
    RETURN = "return"


@dataclass(frozen=True, slots=True)
class TextEdit:
    start_line: int
    start_col: int
    end_line: int
    end_col: int
    replacement: str


@dataclass(frozen=True, slots=True)
class Fix:
    title: str
    safety: AutofixPolicy
    source_hash: str
    edits: tuple[TextEdit, ...]


@dataclass(frozen=True, slots=True)
class Diagnostic:
    path: Path
    line: int
    col: int
    code: str
    message: str
    severity: DiagnosticSeverity = Severity.ERROR
    column_encoding: ColumnEncoding = ColumnEncoding.UTF8_BYTES
    fixes: tuple[Fix, ...] = ()
    subject: DiagnosticSubject | None = field(default=None, kw_only=True)
    end_line: int | None = field(default=None, kw_only=True)

    def __post_init__(self) -> None:
        diagnostic_severity(self.severity)
        if self.end_line is not None and self.end_line < self.line:
            msg = "diagnostic end line precedes its start line"
            raise ValueError(msg)
        if self.subject is not None and type(self.subject) is not DiagnosticSubject:
            msg = "diagnostic subject must be a DiagnosticSubject or None"
            raise TypeError(msg)

    def format(self) -> str:
        label = "warning: " if self.severity is Severity.WARNING else ""
        return f"{self.path}:{self.line}:{self.col}: {self.code} {label}{self.message}"


class Rule(ABC):
    id: str
    code: str
    description: str
    enabled_by_default: ClassVar[bool] = True
    documentation: ClassVar[RuleDocumentation | None] = None
    _analysis_session: AnalysisSession | None = None

    def prepare_session(self, session: AnalysisSession) -> None:
        self._analysis_session = session

    def has_declared_python_support_before(self, path: Path, minimum: tuple[int, int]) -> bool:
        facts = self._analysis_session.python_target if self._analysis_session is not None else PythonTargetFacts()
        return facts.has_declared_support_before(path, minimum)

    def check(self, path: Path, source: str) -> list[Diagnostic]:
        from sarj_python_lint._file_context import PythonFileContext  # ruff: ignore[import-outside-top-level] — avoids registry import cycle

        context = PythonFileContext(path, source, self._analysis_session)
        if isinstance(self, ProjectRule):
            context.session.project = self.project_indexes
        return self.check_context(context)

    @abstractmethod
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        raise NotImplementedError

    @classmethod
    def examples_path(cls) -> str:
        return f"{TESTS_DIR}/test_{cls.__module__.rpartition('.')[2]}.py"

    @classmethod
    def examples_url(cls) -> str:
        return f"{REPO_BLOB}/{cls.examples_path()}"

    @classmethod
    def native_spec(cls) -> NativeRuleSpec | None:
        authored = cls.documentation
        if authored is None:
            return None
        if cls.id in authored.aliases:
            msg = f"{cls.id}: a live rule ID cannot also be a historical alias"
            raise ValueError(msg)
        if authored.summary != cls.description:
            msg = f"{cls.id}: description must be the authored documentation summary"
            raise ValueError(msg)
        return NativeRuleSpec(
            engine="python",
            rule_id=cls.id,
            code=cls.code,
            summary=authored.summary,
            rationale=authored.rationale,
            remediation=authored.remediation,
            category=authored.category,
            default_level=authored.default_level,
            autofix=authored.autofix,
            aliases=authored.aliases,
            limitations=authored.limitations,
            examples=authored.examples,
        )

    @classmethod
    def public_examples(cls) -> Mapping[str, RuleExample]:
        spec = cls.native_spec()
        return {} if spec is None else spec.public_examples


class ProjectRule(Rule, ABC):
    project_indexes: ProjectIndexSet | None = None

    def prepare(self, indexes: ProjectIndexSet) -> None:
        self.project_indexes = indexes


def parse_or_none(path: Path, source: str) -> ast.Module | None:
    try:
        tree = ast.parse(source, filename=str(path))
    except SyntaxError, UnicodeError:
        tree = None
    return tree
