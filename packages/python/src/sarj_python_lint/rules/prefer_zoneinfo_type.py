from __future__ import annotations

import ast
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, ClassVar, final, override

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
from sarj_python_lint.rules._imports import ImportIndex


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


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
        default_level=Severity.WARNING,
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
            "Only a `try` whose body is the single discarded call `ZoneInfo(value)`, with a handler that catches `ZoneInfoNotFoundError` and raises, is reported. `value` must be a parameter of the enclosing function or a `self` attribute.",
            "A `try` that returns or keeps the zone, or whose handler falls back instead of raising, is a conversion and is not reported. There is no automatic fix because the stored and serialised type changes.",
        ),
        examples=(
            RuleExample(
                example_id="string-timezone-validator",
                title="A str alias validated by constructing ZoneInfo",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("app/schedule.py", _REJECT),),
                focus_path=PurePosixPath("app/schedule.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="zoneinfo-field",
                title="The field is typed ZoneInfo",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python("app/schedule.py", _ACCEPT),),
                focus_path=PurePosixPath("app/schedule.py"),
                expected_count=0,
                public=True,
            ),
            RuleExample(
                example_id="field-validator-timezone",
                title="A Pydantic field validator checks a str field as a timezone",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("app/settings.py", _FIELD_VALIDATOR),),
                focus_path=PurePosixPath("app/settings.py"),
                expected_count=1,
                public=False,
            ),
            RuleExample(
                example_id="timezone-fallback",
                title="Converting with a fallback zone keeps the ZoneInfo",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python("app/zones.py", _FALLBACK),),
                focus_path=PurePosixPath("app/zones.py"),
                expected_count=0,
                public=False,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or "ZoneInfoNotFoundError" not in context.source:
            return []
        imports = ImportIndex.from_tree(context.tree)
        findings: list[Diagnostic] = []
        for statement in context.nodes(ast.Try):
            match statement.body:
                case [ast.Expr(value=ast.Call(func=function, args=[value], keywords=[]) as call)] if imports.resolves(
                    function, sources=_ZONEINFO, symbol="ZoneInfo"
                ):
                    pass
                case _:
                    continue
            if (
                not _checked_input(value, _enclosing_function(context, statement))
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
                    severity=Severity.WARNING,
                    message=(
                        f"`{ast.unparse(value)}` is checked as a timezone and kept as a string; type it "
                        "`zoneinfo.ZoneInfo` so Pydantic validates and serialises it, and delete this check."
                    ),
                )
            )
        return findings


def _enclosing_function(context: PythonFileContext, node: ast.AST) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    current = context.parents.get(node)
    while current is not None and not isinstance(current, ast.FunctionDef | ast.AsyncFunctionDef):
        current = context.parents.get(current)
    return current


def _checked_input(value: ast.expr, function: ast.FunctionDef | ast.AsyncFunctionDef | None) -> bool:
    if function is None:
        return False
    match value:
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
