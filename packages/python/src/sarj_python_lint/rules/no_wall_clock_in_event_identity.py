from __future__ import annotations

import ast
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, ClassVar, Final, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._warning_sites import warning_diagnostics


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext


_CLOCK_METHODS: Final = frozenset({"now", "utcnow", "today"})
_CLOCK_FUNCTIONS: Final = frozenset({"time.time", "time.time_ns"})
_SERIALIZER_NAMES: Final = frozenset({"to_dict", "to_json", "as_dict", "__json__"})
_SERIALIZER_DECORATORS: Final = frozenset(
    {"pydantic.field_serializer", "pydantic.model_serializer", "pydantic.functional_serializers.field_serializer"}
)
_MESSAGE = (
    "This reads the wall clock where an event is serialized or identified, so the same event gets a different value "
    "each time it is rebuilt or resent. Carry the time the event happened, or derive the key from stable domain data."
)
_UNSTABLE = """\
from datetime import UTC, datetime


class CallEvent:
    def __init__(self, call_id: str) -> None:
        self.call_id = call_id

    def to_dict(self) -> dict[str, str]:
        return {"call_id": self.call_id, "at": datetime.now(UTC).isoformat()}
"""
_STABLE = """\
from datetime import datetime


class CallEvent:
    def __init__(self, call_id: str, occurred_at: datetime) -> None:
        self.call_id = call_id
        self.occurred_at = occurred_at

    def to_dict(self) -> dict[str, str]:
        return {"call_id": self.call_id, "at": self.occurred_at.isoformat()}
"""


@final
class NoWallClockInEventIdentity(Rule):
    id = "no-wall-clock-in-event-identity"
    code = "SARJ672"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Keep the wall clock out of event serialization and dedup keys.",
        rationale=(
            "An event record describes when something happened. Reading the clock while serializing it or in a dedup key makes the value depend on when the code ran. A retry or a "
            "rebuilt event then carries a new timestamp or key, so deduplication fails and replays disagree."
        ),
        remediation=(
            "Pass the time the event occurred into the event, or leave the timestamp out. Build dedup keys from "
            "stable domain identifiers. Read the clock once at the edge where the event is created."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Clock reads are datetime.now, utcnow and today on the standard datetime class, and time.time and time.time_ns, resolved through imports.",
            "Serialization sites are functions named to_dict, to_json, as_dict or __json__, and Pydantic field or model serializers.",
            "Default factories that stamp creation time are not reported: an event built at the moment it happens carries its own occurrence time.",
            "Dedup keys are checked in a dedup_key keyword argument or a dedup_key assignment, including clock reads inside f-strings and calls within the expression.",
            "Clock reads reached through helper functions are not followed. Tests, test support and generated files are excluded.",
        ),
        examples=(
            RuleExample(
                example_id="clock-in-serializer",
                title="Serializing the event stamps the current time",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("app/events.py", _UNSTABLE),),
                focus_path=PurePosixPath("app/events.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="occurrence-time-in-serializer",
                title="Serializing the event reports when it happened",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python("app/events.py", _STABLE),),
                focus_path=PurePosixPath("app/events.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.tree is None
            or context.generated
            or is_test_path(context.path)
            or is_test_support_path(context.path)
            or not any(word in context.symbol_source for word in ("now", "utcnow", "today", "time"))
        ):
            return []
        sites = [
            *_serializer_clock_reads(context),
            *_dedup_clock_reads(context),
        ]
        return warning_diagnostics(context, self.code, _MESSAGE, sites)


def _clock_reads(root: ast.AST, context: PythonFileContext) -> Iterator[ast.Call]:
    for node in ast.walk(root):
        if isinstance(node, ast.Call) and _is_clock_call(node, context):
            yield node


def _is_clock_call(call: ast.Call, context: PythonFileContext) -> bool:
    func = call.func
    if isinstance(func, ast.Attribute) and func.attr in _CLOCK_METHODS:
        return context.imports.resolved_qualified_name(func.value) == "datetime.datetime"
    return context.imports.resolved_qualified_name(func) in _CLOCK_FUNCTIONS


def _serializer_clock_reads(context: PythonFileContext) -> Iterator[ast.Call]:
    for function in (*context.nodes(ast.FunctionDef), *context.nodes(ast.AsyncFunctionDef)):
        if function.name in _SERIALIZER_NAMES or any(
            context.imports.resolved_qualified_name(decorator.func if isinstance(decorator, ast.Call) else decorator)
            in _SERIALIZER_DECORATORS
            for decorator in function.decorator_list
        ):
            for statement in function.body:
                yield from _clock_reads(statement, context)


def _dedup_clock_reads(context: PythonFileContext) -> Iterator[ast.Call]:
    for call in context.nodes(ast.Call):
        for keyword in call.keywords:
            if keyword.arg == "dedup_key":
                yield from _clock_reads(keyword.value, context)
    for assignment in context.nodes(ast.Assign, ast.AnnAssign):
        targets = assignment.targets if isinstance(assignment, ast.Assign) else [assignment.target]
        if assignment.value is not None and any(
            isinstance(item, ast.Name) and item.id == "dedup_key" for item in targets
        ):
            yield from _clock_reads(assignment.value, context)
