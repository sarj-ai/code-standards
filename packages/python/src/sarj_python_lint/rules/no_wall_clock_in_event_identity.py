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
    {
        "pydantic.field_serializer",
        "pydantic.model_serializer",
        "pydantic.functional_serializers.field_serializer",
        "pydantic.functional_serializers.model_serializer",
    }
)
_DATE_ONLY_DIRECTIVES: Final = frozenset("YymdbBaAjUWwGuVxJ%-")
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
            "Serialization sites are functions named to_dict, to_json, as_dict or __json__, and Pydantic field or model serializers, inside a class whose name ends in Event. Serializers elsewhere, such as a token or a health report, are not checked.",
            "Default factories that stamp creation time are not reported: an event built at the moment it happens carries its own occurrence time.",
            "Dedup keys are checked in a dedup_key keyword argument, a dedup_key assignment (name, attribute, dictionary key, walrus or tuple target), a dedup_key dictionary entry or a function named dedup_key, including clock reads inside f-strings and calls, and clock reads first stored in a local variable.",
            "In dedup keys a clock read truncated to a date, through .date(), a date-only strftime or f-string format, or date.today(), is accepted as a deliberate once-per-day bucket.",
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


def _serializer_clock_reads(context: PythonFileContext) -> Iterator[ast.Call]:
    for event in context.nodes(ast.ClassDef):
        if event.name.endswith("Event"):
            for function in event.body:
                match function:
                    case ast.FunctionDef() | ast.AsyncFunctionDef() if _is_serializer(function, context):
                        for statement in function.body:
                            yield from _clock_reads(statement, context)
                    case _:
                        continue


def _is_serializer(function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext) -> bool:
    return function.name in _SERIALIZER_NAMES or any(
        context.imports.resolved_qualified_name(decorator.func if isinstance(decorator, ast.Call) else decorator)
        in _SERIALIZER_DECORATORS
        for decorator in function.decorator_list
    )


def _clock_reads(root: ast.AST, context: PythonFileContext) -> Iterator[ast.Call]:
    for node in ast.walk(root):
        if isinstance(node, ast.Call) and _is_clock_call(node, context):
            yield node


def _is_clock_call(call: ast.Call, context: PythonFileContext) -> bool:
    func = call.func
    if isinstance(func, ast.Attribute) and func.attr in _CLOCK_METHODS:
        return context.imports.resolved_qualified_name(func.value) in {"datetime.datetime", "datetime.date"}
    return context.imports.resolved_qualified_name(func) in _CLOCK_FUNCTIONS


def _dedup_clock_reads(context: PythonFileContext) -> Iterator[ast.expr]:
    for value in _dedup_values(context):
        tainted = _clock_variables(_scope(value, context), context)
        for node in ast.walk(value):
            match node:
                case ast.Call() if _is_clock_call(node, context) and not _date_truncated(node, context):
                    yield node
                case ast.Name(id=name) if name in tainted and not _date_truncated(node, context):
                    yield node
                case _:
                    continue


def _dedup_values(context: PythonFileContext) -> Iterator[ast.expr]:
    yield from _keyword_values(context)
    yield from _assigned_values(context)
    yield from _entry_values(context)
    yield from _function_values(context)


def _keyword_values(context: PythonFileContext) -> Iterator[ast.expr]:
    for call in context.nodes(ast.Call):
        yield from (keyword.value for keyword in call.keywords if keyword.arg == "dedup_key")


def _assigned_values(context: PythonFileContext) -> Iterator[ast.expr]:
    for assignment in context.nodes(ast.Assign, ast.AnnAssign, ast.NamedExpr):
        match assignment:
            case ast.Assign(targets=targets, value=value):
                pass
            case ast.AnnAssign(target=target, value=ast.expr() as value):
                targets = [target]
            case ast.NamedExpr(target=target, value=value):
                targets = [target]
            case _:
                continue
        for target in targets:
            yield from _target_values(target, value)


def _entry_values(context: PythonFileContext) -> Iterator[ast.expr]:
    for dictionary in context.nodes(ast.Dict):
        yield from (
            value
            for key, value in zip(dictionary.keys, dictionary.values, strict=True)
            if isinstance(key, ast.Constant) and key.value == "dedup_key"
        )


def _function_values(context: PythonFileContext) -> Iterator[ast.expr]:
    for function in (*context.nodes(ast.FunctionDef), *context.nodes(ast.AsyncFunctionDef)):
        if function.name == "dedup_key":
            yield from (
                node.value for node in ast.walk(function) if isinstance(node, ast.Return) and node.value is not None
            )


def _target_values(target: ast.expr, value: ast.expr) -> Iterator[ast.expr]:
    match target, value:
        case ((ast.Tuple(elts=names) | ast.List(elts=names)), (ast.Tuple(elts=values) | ast.List(elts=values))):
            yield from (item for name, item in zip(names, values, strict=False) if _is_dedup_target(name))
        case _ if _is_dedup_target(target):
            yield value
        case _:
            return


def _is_dedup_target(target: ast.expr) -> bool:
    match target:
        case (
            ast.Name(id="dedup_key")
            | ast.Attribute(attr="dedup_key")
            | ast.Subscript(slice=ast.Constant(value="dedup_key"))
        ):
            return True
        case _:
            return False


def _date_truncated(node: ast.expr, context: PythonFileContext) -> bool:
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "today"
        and context.imports.resolved_qualified_name(node.func.value) == "datetime.date"
    ):
        return True
    parent = context.parents.get(node)
    match parent, context.parents.get(parent) if parent is not None else None:
        case ast.Attribute(attr="date"), ast.Call():
            return True
        case ast.Attribute(attr="strftime"), ast.Call(args=[ast.Constant(value=str() as pattern)]):
            return _date_only(pattern)
        case ast.FormattedValue(format_spec=ast.JoinedStr(values=parts)), _:
            return _date_only("".join(str(part.value) for part in parts if isinstance(part, ast.Constant)))
        case _:
            return False


def _date_only(pattern: str) -> bool:
    directives = [pattern[index + 1] for index, char in enumerate(pattern[:-1]) if char == "%"]
    return bool(directives) and all(directive in _DATE_ONLY_DIRECTIVES for directive in directives)


def _scope(node: ast.AST, context: PythonFileContext) -> ast.AST:
    current = context.parents.get(node)
    while current is not None and not isinstance(current, ast.FunctionDef | ast.AsyncFunctionDef | ast.Module):
        current = context.parents.get(current)
    return current if current is not None else node


def _clock_variables(scope: ast.AST, context: PythonFileContext) -> frozenset[str]:
    names: set[str] = set()
    for node in ast.walk(scope):
        match node:
            case (
                ast.Assign(targets=[ast.Name(id=name)], value=ast.Call() as value)
                | ast.NamedExpr(target=ast.Name(id=name), value=ast.Call() as value)
            ) if _is_clock_call(value, context) and not _date_truncated(value, context):
                names.add(name)
            case _:
                continue
    return frozenset(names)
