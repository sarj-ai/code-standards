import ast
from enum import Enum
import re
from typing import TYPE_CHECKING, Final, final, override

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
from sarj_python_lint.rules._ast_index import walk
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._runtime_names import RuntimeNames


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext


_MAX_DEPTH: Final = 8
_ISO_DATE_LENGTH: Final = 10
_UTC_ZONES: Final = frozenset({"datetime.UTC", "datetime.timezone.utc"})
_WHOLE_DAY_UNITS: Final = frozenset({"days", "weeks"})
_ONE_OFF_DIRECTORIES: Final = frozenset({"scripts", "tools"})
_UTC_WORD: Final = re.compile(r"(?<![A-Za-z])utc(?![a-z])|(?<![A-Z])UTC(?!\s*[+-]\s*\d)")
_DIRECTIVE: Final = re.compile(r"%[-_^#]?([A-Za-z])")
_DAY_DIRECTIVES: Final = frozenset("dDFxAa")
_DATE_DIRECTIVES: Final = _DAY_DIRECTIVES | frozenset("YymBbh")
_LABEL_NAME: Final = re.compile(
    r"(?:^|_)(?:id|key|path|dir|file|filename|blob|prefix|suffix|label|tag|slug|version)$", re.IGNORECASE
)
_LABEL_CALL: Final = re.compile(
    r"^(?:setdefault|h?incr(?:by)?|hget|hset|sadd|Path|PurePath|PurePosixPath|open|print|get|pop|add|remove|discard|index|count|startswith|endswith|join|"
    r"joinpath|with_name|execute|executemany|fetch\w*|log|debug|info|warning|error|exception|critical)$|"
    r"(?:path|file|filename|blob|dedup\w*|cache\w*|bucket|lock)$",
    re.IGNORECASE,
)
_START_OF_UTC_DAY: Final = re.compile(r"T[\d:.]+Z")
_SQL: Final = re.compile(r"\b(?:SELECT|INSERT|UPDATE|DELETE|VALUES|WHERE)\b")
_MESSAGE: Final = (
    "This is today's date in UTC: from 00:00 to 03:00 in Riyadh it is still yesterday's date. Read the clock in the "
    'zone of the people who use the date: `datetime.now(ZoneInfo("Asia/Riyadh"))`. If you mean the UTC day, say UTC '
    "in the name or in a comment."
)
_PATH: Final = "app/statements.py"
_BODY: Final = """\
from datetime import {names}
{zone}

def opening_request(account_id: str) -> dict[str, str]:
    return {{"account": account_id, "statement_date": datetime.now({clock}).date().isoformat()}}
"""


class _Use(Enum):
    DATE = "date"
    UTC = "utc"
    OTHER = "other"


@final
class NoUtcDateAsToday(Rule):
    id = "no-utc-date-as-today"
    code = "SARJ862"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Do not send or show the UTC date as today's date.",
        rationale=(
            "`datetime.now(UTC)` is the right way to record a moment, but its date is the date in UTC. Riyadh is three "
            "hours ahead, so from 00:00 to 03:00 there `datetime.now(UTC).date().isoformat()` is still yesterday. A "
            "request is dated a day early, a model is told the wrong date, and on the first of a month the code works "
            "with last month. Nobody sees it in office hours, and Ruff's DTZ rules ask for exactly this `UTC`."
        ),
        remediation=(
            'Read the clock in the zone the date is for: `datetime.now(ZoneInfo("Asia/Riyadh")).date().isoformat()`. If '
            "the date is compared with other dates, change both sides together, because a Riyadh day and a UTC day do "
            "not match. If you mean the UTC day, say so in the name or in a comment."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports the day of `datetime.now(UTC)` as text: `.date().isoformat()`, `.isoformat()[:10]`, "
                "`str(....date())`, a `strftime` or f-string format with a day and no time. The same moment moved by "
                "whole days or weeks counts too. Names that are assigned once in the file are followed."
            ),
            (
                "Reported only when the text, or a slice of it, reaches a dictionary value, a keyword argument, a call "
                "argument or a sentence in an f-string. A day that is returned, kept as a `date` object or assigned to a dictionary key is silent."
            ),
            (
                "Silent when any use compares the day with `==` or `in` or looks it up, or takes the time of "
                "the same moment, because its counterpart is in UTC too. Also silent for keys, labels, file names, paths, log calls and SQL, and when a name, a "
                "value beside it, the sentence or a comment on the line or the line above says UTC."
            ),
            (
                "A clock that is passed in, `utcnow()` and `date.today()` are not checked; Ruff's DTZ003 and DTZ011 "
                "own the last two. Tests, test support code, generated files and files below `scripts` or `tools` are "
                "excluded."
            ),
        ),
        examples={
            "utc-day": RuleExample(
                title="A request made at 01:00 in Riyadh carries yesterday's date",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BODY.format(names="UTC, datetime", zone="", clock="UTC")},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "riyadh-day": RuleExample(
                title="The date is the customer's date",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    _PATH: _BODY.format(
                        names="datetime", zone="from zoneinfo import ZoneInfo\n", clock='ZoneInfo("Asia/Riyadh")'
                    )
                },
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        if "now" not in context.symbol_source or context.generated or context.tree is None or _is_internal(path):
            return []
        return [
            Diagnostic(path, day.lineno, day.col_offset + 1, self.code, _MESSAGE, severity=Severity.WARNING)
            for day in _UtcDays(context).misread()
        ]


@final
class _UtcDays:
    def __init__(self, context: PythonFileContext) -> None:
        self._context = context
        self._names = RuntimeNames(context)

    def misread(self) -> Iterator[ast.expr]:
        for node in self._context.nodes(ast.Call, ast.Subscript, ast.FormattedValue):
            if (
                self._is_day_text(node)
                and not self._says_utc(node)
                and not self._pairs_with_utc(node)
                and self._use(node, 0) is _Use.DATE
            ):
                yield node

    def _pairs_with_utc(self, text: ast.expr) -> bool:
        names = [
            node for node in walk(text) if isinstance(node, ast.Name) and (self._is_day(node) or self._is_now(node))
        ]
        return any(
            _is_utc_counterpart(parent, self._context.parents.get(parent) if parent is not None else None)
            for name in names
            for declaration in self._names.declarations(name)
            for use in self._loads(declaration, name.id)
            for parent in (self._context.parents.get(use),)
        )

    def _loads(self, declaration: ast.AST, identifier: str) -> Iterator[ast.Name]:
        scope: ast.AST | None = declaration
        while scope is not None and not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef | ast.Module):
            scope = self._context.parents.get(scope)
        if scope is None:
            return
        for name in walk(scope):
            if (
                isinstance(name, ast.Name)
                and name.id == identifier
                and isinstance(name.ctx, ast.Load)
                and declaration in self._names.declarations(name)
            ):
                yield name

    def _is_day_text(self, node: ast.expr) -> bool:
        match node:
            case ast.Call(func=ast.Attribute(value=day, attr="isoformat"), args=[], keywords=[]):
                return self._is_day(day)
            case ast.Call(func=ast.Name(id="str") as function, args=[day], keywords=[]):
                return self._names.builtin(function) and self._is_day(day)
            case ast.Call(func=ast.Attribute(value=moment, attr="strftime"), args=[ast.Constant(value=str() as text)]):
                return _formats_day(text) and (self._is_now(moment) or self._is_day(moment))
            case ast.Subscript(
                value=ast.Call(func=ast.Attribute(value=moment, attr="isoformat"), args=[], keywords=[]),
                slice=ast.Slice(lower=None, upper=ast.Constant(value=end), step=None),
            ):
                return end == _ISO_DATE_LENGTH and self._is_now(moment)
            case ast.FormattedValue(value=moment, format_spec=None):
                return self._is_day(moment)
            case ast.FormattedValue(
                value=moment, format_spec=ast.JoinedStr(values=[ast.Constant(value=str() as text)])
            ):
                return _formats_day(text) and (self._is_now(moment) or self._is_day(moment))
            case _:
                return False

    def _is_day(self, node: ast.expr) -> bool:
        match self._resolved(node):
            case ast.Call(func=ast.Attribute(value=moment, attr="date"), args=[], keywords=[]):
                return self._is_now(moment)
            case ast.BinOp(left=day, op=ast.Add() | ast.Sub(), right=shift):
                return self._is_whole_days(shift) and self._is_day(day)
            case _:
                return False

    def _is_now(self, node: ast.expr) -> bool:
        match self._resolved(node):
            case (
                ast.Call(func=clock, args=[zone], keywords=[])
                | ast.Call(func=clock, args=[], keywords=[ast.keyword(arg="tz", value=zone)])
            ):
                return (
                    self._names.qualified(clock) == "datetime.datetime.now"
                    and self._names.qualified(zone) in _UTC_ZONES
                )
            case ast.BinOp(left=moment, op=ast.Add() | ast.Sub(), right=shift):
                return self._is_whole_days(shift) and self._is_now(moment)
            case _:
                return False

    def _is_whole_days(self, node: ast.expr) -> bool:
        match node:
            case ast.Call(func=function, args=[_], keywords=[]):
                return self._names.qualified(function) == "datetime.timedelta"
            case ast.Call(func=function, args=[], keywords=[_, *_] as units):
                return self._names.qualified(function) == "datetime.timedelta" and all(
                    unit.arg in _WHOLE_DAY_UNITS for unit in units
                )
            case _:
                return False

    def _resolved(self, node: ast.expr) -> ast.expr | None:
        for _ in range(_MAX_DEPTH):
            if not isinstance(node, ast.Name):
                return node
            if _UTC_WORD.search(node.id) or (value := self._names.assigned_value(node)) is None:
                return None
            node = value
        return None

    def _says_utc(self, node: ast.expr) -> bool:
        lines = self._context.source_lines[max(node.lineno - 2, 0) : node.lineno]
        if any(_UTC_WORD.search(line.partition("#")[2]) for line in lines):
            return True
        current: ast.AST | None = node
        while current is not None:
            if any(_UTC_WORD.search(name) for name in _names_given(current)):
                return True
            current = self._context.parents.get(current)
        return False

    def _use(self, node: ast.expr, depth: int) -> _Use:
        parent = self._context.parents.get(node)
        if parent is None or depth > _MAX_DEPTH:
            return _Use.OTHER
        match parent:
            case ast.Subscript(value=value):
                return self._use(parent, depth + 1) if value is node else _Use.UTC
            case ast.BoolOp() | ast.IfExp(body=ast.expr()) if not _is_test_of(parent, node):
                return self._use(parent, depth + 1)
            case ast.Compare():
                return _Use.UTC
            case ast.FormattedValue():
                return self._use(parent, depth + 1)
            case ast.JoinedStr():
                return _sentence_use(parent, node)
            case ast.Dict():
                return _field_use(parent, node)
            case ast.keyword(arg=str() as name):
                return _Use.OTHER if _LABEL_NAME.search(name) else self._argument_use(parent)
            case ast.Call(args=arguments) if node in arguments:
                return _call_use(parent)
            case ast.Assign(targets=[ast.Name() as target]) | ast.AnnAssign(target=ast.Name() as target):
                return self._name_use(target, depth + 1)
            case _:
                return _Use.OTHER

    def _argument_use(self, argument: ast.keyword) -> _Use:
        call = self._context.parents.get(argument)
        return _call_use(call) if isinstance(call, ast.Call) else _Use.OTHER

    def _name_use(self, target: ast.Name, depth: int) -> _Use:
        if len(self._names.declarations(target)) != 1 or _LABEL_NAME.search(target.id):
            return _Use.OTHER
        uses = {_Use.UTC if self._says_utc(name) else self._use(name, depth) for name in self._loads(target, target.id)}
        return next((use for use in (_Use.UTC, _Use.DATE) if use in uses), _Use.OTHER)


def _is_internal(path: Path) -> bool:
    return is_test_path(path) or is_test_support_path(path) or not _ONE_OFF_DIRECTORIES.isdisjoint(path.parts)


def _formats_day(text: str) -> bool:
    directives = set(_DIRECTIVE.findall(text))
    return (
        not directives.isdisjoint(_DAY_DIRECTIVES)
        and directives <= _DATE_DIRECTIVES
        and not _UTC_WORD.search(text)
        and not _START_OF_UTC_DAY.search(text)
    )


def _is_utc_counterpart(parent: ast.AST | None, call: ast.AST | None) -> bool:
    match parent, call:
        case (ast.Compare(), _) | (ast.Attribute(attr="time" | "hour" | "minute"), _):
            return True
        case ast.Attribute(attr="strftime"), ast.Call(args=[ast.Constant(value=str() as text)]):
            return _formats_time(text)
        case ast.FormattedValue(format_spec=ast.JoinedStr(values=[ast.Constant(value=str() as text)])), _:
            return _formats_time(text)
        case _:
            return False


def _formats_time(text: str) -> bool:
    return not set(_DIRECTIVE.findall(text)) <= _DATE_DIRECTIVES


def _names_given(node: ast.AST) -> Iterator[str]:
    match node:
        case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.keyword(arg=str() as name):
            yield name
        case ast.Assign(targets=targets):
            yield from (target.id for target in targets if isinstance(target, ast.Name))
        case ast.AnnAssign(target=ast.Name(id=name)):
            yield name
        case ast.Dict(keys=keys, values=values):
            yield from _texts(keys)
            yield from _texts(values)
        case ast.Call(keywords=keywords):
            yield from _texts(keyword.value for keyword in keywords)
        case _:
            return


def _texts(nodes: Iterable[ast.expr | None]) -> Iterator[str]:
    for node in nodes:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node.value


def _is_test_of(parent: ast.AST, node: ast.expr) -> bool:
    return isinstance(parent, ast.IfExp) and parent.test is node


def _field_use(mapping: ast.Dict, node: ast.expr) -> _Use:
    for key, value in zip(mapping.keys, mapping.values, strict=True):
        if value is node:
            name = key.value if isinstance(key, ast.Constant) and isinstance(key.value, str) else ""
            return _Use.OTHER if _LABEL_NAME.search(name) else _Use.DATE
    return _Use.UTC


def _call_use(call: ast.Call) -> _Use:
    match call.func:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return _Use.OTHER if _LABEL_CALL.search(name) else _Use.DATE
        case _:
            return _Use.OTHER


def _sentence_use(sentence: ast.JoinedStr, day: ast.expr) -> _Use:
    texts = [
        part.value if isinstance(part, ast.Constant) and isinstance(part.value, str) else "_"
        for part in sentence.values
    ]
    position = sentence.values.index(day)
    before, after = "".join(texts[:position]), "".join(texts[position + 1 :])
    text = f"{before} {after}"
    if _UTC_WORD.search(text) or _START_OF_UTC_DAY.match(after):
        return _Use.UTC
    is_name = (
        re.search(r"[\w/=-]$", before) is not None
        or re.match(r"[\w/=-]|\.\w", after) is not None
        or re.search(r"[^\W\d_]{2}", text) is None
        or re.search(r"\s", before + after) is None
    )
    return _Use.OTHER if is_name or _SQL.search(text) else _Use.DATE
