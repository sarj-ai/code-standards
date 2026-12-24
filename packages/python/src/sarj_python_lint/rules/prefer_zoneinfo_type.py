from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_index import walk as walk_ast


if TYPE_CHECKING:
    from collections.abc import Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


@dataclass(frozen=True, slots=True)
class _DiscardedZoneInfo:
    call: ast.Call
    value: ast.expr


_ZONEINFO = frozenset({"zoneinfo"})
_REJECT = """from typing import Annotated
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pydantic


def validate_tz(v: str) -> str:
    try:
        ZoneInfo(v)
    except ZoneInfoNotFoundError:
        msg = f"Invalid timezone: {v}"
        raise ValueError(msg) from None
    return v


TimeZoneName = Annotated[str, pydantic.AfterValidator(validate_tz)]
"""
_ACCEPT = """from zoneinfo import ZoneInfo

import pydantic


class CallingWindow(pydantic.BaseModel):
    timezone: ZoneInfo
"""
_FIELD_VALIDATOR = """import zoneinfo

import pydantic


class BatchSettings(pydantic.BaseModel):
    display_time_zone: str

    @pydantic.field_validator("display_time_zone")
    @classmethod
    def validate_timezone(cls, v: str) -> str:
        try:
            zoneinfo.ZoneInfo(v)
        except zoneinfo.ZoneInfoNotFoundError, ValueError:
            msg = f"Invalid timezone: {v}"
            raise ValueError(msg) from None
        return v
"""
_FALLBACK = """from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def zone_or_utc(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        return ZoneInfo("UTC")
"""


@final
class PreferZoneinfoType(Rule):
    id = "prefer-zoneinfo-type"
    code = "SARJ761"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="A string is checked as a timezone by constructing and discarding ZoneInfo.",
        rationale=(
            "Building a `ZoneInfo` only to throw it away keeps the timezone as a `str`, so every reader parses it "
            "again and every other entry point needs its own copy of the check. Pydantic validates and serialises "
            "a `zoneinfo.ZoneInfo` field itself and rejects an unknown zone with a `zoneinfo_str` error."
        ),
        remediation=(
            "Type the field, alias or parameter as `zoneinfo.ZoneInfo` and delete the check. Code that needs the "
            "name reads `zone.key`."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only a `try` whose body is the single call `ZoneInfo(value)`, discarded or bound to a local that is never read, with a handler that catches `ZoneInfoNotFoundError` and raises, is reported. `value` must be a parameter of the enclosing function or a `self` attribute.",
            "A `try` that returns or keeps the zone, or whose handler falls back instead of raising, is a conversion and is not reported. There is no automatic fix because the stored and serialised type changes.",
        ),
        examples={
            "string-timezone-validator": RuleExample(
                title="A str alias validated by constructing ZoneInfo",
                outcome=ExampleOutcome.MATCH,
                files={"app/schedule.py": _REJECT},
                focus_path="app/schedule.py",
                expected_count=1,
                public=True,
            ),
            "zoneinfo-field": RuleExample(
                title="The field is typed ZoneInfo",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/schedule.py": _ACCEPT},
                focus_path="app/schedule.py",
                expected_count=0,
                public=True,
            ),
            "field-validator-timezone": RuleExample(
                title="A Pydantic field validator checks a str field as a timezone",
                outcome=ExampleOutcome.MATCH,
                files={"app/settings.py": _FIELD_VALIDATOR},
                focus_path="app/settings.py",
                expected_count=1,
                public=False,
            ),
            "timezone-fallback": RuleExample(
                title="Converting with a fallback zone keeps the ZoneInfo",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/zones.py": _FALLBACK},
                focus_path="app/zones.py",
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated or "ZoneInfoNotFoundError" not in context.source:
            return []
        imports = context.imports
        findings: list[Diagnostic] = []
        for statement in context.nodes(ast.Try):
            function = _enclosing_function(context, statement)
            if (extracted := _discarded_zoneinfo_call(statement.body, imports, function)) is None:
                continue
            call = extracted.call
            value = extracted.value
            if (
                not _checked_input(value, function)
                or not any(_raises_on_missing_zone(handler, imports) for handler in statement.handlers)
                or context.suppressions.is_suppressed(call.lineno, self.code)
            ):
                continue
            findings.append(
                Diagnostic(
                    path=context.path,
                    line=call.lineno,
                    col=call.col_offset + 1,
                    code=self.code,
                    severity=Severity.ERROR,
                    message=(
                        f"`{ast.unparse(value)}` is checked as a timezone and kept as a string; type it "
                        "`zoneinfo.ZoneInfo` so Pydantic validates and serialises it, and delete this check."
                    ),
                )
            )
        return findings


def _discarded_zoneinfo_call(
    body: Sequence[ast.stmt], imports: ImportIndex, function: ast.FunctionDef | ast.AsyncFunctionDef | None
) -> _DiscardedZoneInfo | None:
    match body:
        case [first]:
            returned: ast.expr | None = None
        case [first, ast.Return(value=ast.expr() as returned)]:
            pass
        case _:
            return None
    if (
        (call := _discarded_call_expr(first, function)) is None
        or not imports.resolves(call.func, sources=_ZONEINFO, symbol="ZoneInfo")
        or (value := _zoneinfo_key_argument(call)) is None
        or (returned is not None and ast.dump(returned) not in {ast.dump(value), ast.dump(_unwrap_strip(value))})
    ):
        return None
    return _DiscardedZoneInfo(call=call, value=value)


def _discarded_call_expr(
    statement: ast.stmt, function: ast.FunctionDef | ast.AsyncFunctionDef | None
) -> ast.Call | None:
    match statement:
        case ast.Expr(value=ast.Call() as call):
            return call
        case (
            ast.Assign(targets=[ast.Name(id=name)], value=ast.Call() as call)
            | ast.AnnAssign(target=ast.Name(id=name), value=ast.Call() as call)
        ) if name == "_" or (function is not None and not _uses_again(function, name)):
            return call
        case _:
            return None


def _uses_again(function: ast.FunctionDef | ast.AsyncFunctionDef, name: str) -> bool:
    return any(
        (isinstance(node, ast.Name) and node.id == name and not isinstance(node.ctx, ast.Store))
        or (isinstance(node, ast.Global | ast.Nonlocal) and name in node.names)
        or (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {"locals", "vars"})
        for node in walk_ast(function)
    )


def _zoneinfo_key_argument(call: ast.Call) -> ast.expr | None:
    match call:
        case ast.Call(args=[value], keywords=[]):
            return value
        case ast.Call(args=[], keywords=[ast.keyword(arg="key", value=value)]):
            return value
        case _:
            return None


def _unwrap_strip(value: ast.expr) -> ast.expr:
    match value:
        case ast.Call(func=ast.Attribute(value=inner, attr="strip"), args=[], keywords=[]):
            return inner
        case _:
            return value


def _enclosing_function(context: PythonFileContext, node: ast.AST) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    current = context.parents.get(node)
    while current is not None and not isinstance(current, ast.FunctionDef | ast.AsyncFunctionDef):
        current = context.parents.get(current)
    return current


def _checked_input(value: ast.expr, function: ast.FunctionDef | ast.AsyncFunctionDef | None) -> bool:
    if function is None:
        return False
    match _unwrap_strip(value):
        case ast.Name(id=name):
            arguments = function.args
            return any(
                argument.arg == name for argument in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs)
            )
        case ast.Attribute(value=ast.Name(id="self")):
            return True
        case _:
            return False


def _raises_on_missing_zone(handler: ast.ExceptHandler, imports: ImportIndex) -> bool:
    match handler.type:
        case ast.Tuple(elts=elements):
            caught = elements
        case None:
            return False
        case single:
            caught = [single]
    return any(imports.resolves(item, sources=_ZONEINFO, symbol="ZoneInfoNotFoundError") for item in caught) and any(
        isinstance(statement, ast.Raise) for statement in handler.body
    )
