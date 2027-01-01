import ast
from dataclasses import dataclass
from itertools import pairwise
import re
from typing import TYPE_CHECKING, NamedTuple

from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._comments import split_identifier
from sarj_python_lint.rules._declared_contracts import MODEL_BASES, SETTINGS_BASES, DeclaredClass, DeclaredContracts
from sarj_python_lint.rules._suppression_comments import comment_lines


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_SPANS = frozenset({"cooldown", "deadline", "delay", "duration", "grace", "timeout", "ttl"})
_SCHEDULES = frozenset({"retry_delays", "backoff_delays", "retry_backoff"})
_UNITS = frozenset(
    [
        "s",
        "sec",
        "secs",
        "second",
        "seconds",
        "ms",
        "millis",
        "millisecond",
        "milliseconds",
        "us",
        "usec",
        "microsecond",
        "microseconds",
        "ns",
        "nanosecond",
        "nanoseconds",
        "mins",
        "minute",
        "minutes",
        "h",
        "hr",
        "hrs",
        "hour",
        "hours",
        "day",
        "days",
        "week",
        "weeks",
        "month",
        "months",
        "year",
        "years",
    ]
)
_COUNTS = frozenset(
    [
        "attempts",
        "beats",
        "blocks",
        "factor",
        "fraction",
        "frames",
        "hops",
        "multicast",
        "multiplier",
        "per",
        "ratio",
        "retries",
        "samples",
        "share",
        "steps",
        "ticks",
        "tokens",
        "turns",
    ]
)
_SCHEDULE_UNITS = _UNITS | {"msec", "msecs", "usecs", "nsec", "nsecs"}
_SCHEDULE_HINTS = (_SCHEDULE_UNITS - {"s", "h"}) | {"multiplier", "multipliers"}
_STATED_UNIT = re.compile(
    r"\d\s?[smh]\b|^# \(?s\)?$|\(s\)|(?:\b|\d)(?:m?secs?|seconds?|ms|[uµμ]s|(?:milli|micro|nano)s(?:econds?)?|"
    r"mins?|minutes?|hrs?|hours?|days?|weeks?|months?|years?|beats|frames|hops|steps|ticks)\b",
    re.IGNORECASE,
)
_NUMBERS = frozenset({"int", "float"})
_MEMBER_BASES = (
    MODEL_BASES
    | SETTINGS_BASES
    | {"enum.Enum", "enum.IntEnum", "enum.Flag", "enum.IntFlag", "pydantic.v1.BaseSettings"}
)
_DJANGO_ENUM = "IntegerChoices"
_FRAMEWORK_MODULES = frozenset({"celeryconfig", "conf"})
_HEXADECIMAL = ("0x", "0X")
_UNBOUND_METHODS = frozenset({"classmethod", "staticmethod"})
_SAME_UNIT_CALLS = frozenset({"abs", "float", "int", "max", "min", "round"})
_RUN = 3


class _Constant(NamedTuple):
    target: ast.Name
    number: ast.Constant
    value: float


@dataclass(frozen=True, slots=True)
class UnitlessConstant:
    target: ast.Name
    schedule: bool


def unnamed_time_units(context: PythonFileContext) -> Iterator[UnitlessConstant]:
    stem = context.path.stem
    if (
        context.tree is None
        or stem in _FRAMEWORK_MODULES
        or stem.endswith("settings")
        or context.path.parent.name == "settings"
    ):
        return
    for owner in (context.tree, *context.nodes(ast.ClassDef)):
        targets = list(_unitless_targets(owner, context))
        if targets and not (isinstance(owner, ast.ClassDef) and _declares_members(owner, context)):
            yield from targets


def unnamed_second_attributes(context: PythonFileContext) -> Iterator[ast.Attribute]:
    if "total_seconds" not in context.source:
        return
    first_by_name: dict[tuple[ast.ClassDef, str], ast.Attribute] = {}
    for statement in context.nodes(ast.Assign, ast.AnnAssign):
        if statement.value is None or not _is_total_seconds(statement.value):
            continue
        for target in statement.targets if isinstance(statement, ast.Assign) else [statement.target]:
            if not isinstance(target, ast.Attribute) or name_has_time_unit(target.attr):
                continue
            owner = _instance_owner(target, context.parents)
            if owner is not None and (target.attr.startswith("_") or not owner.bases):
                first_by_name.setdefault((owner, target.attr), target)
    yield from first_by_name.values()


def _is_total_seconds(value: ast.expr) -> bool:
    match value:
        case ast.Call(func=ast.Attribute(attr="total_seconds"), args=[], keywords=[]):
            return True
        case ast.Call(func=ast.Name(id=name), args=arguments) if name in _SAME_UNIT_CALLS:
            return any(_is_total_seconds(argument) for argument in arguments)
        case ast.IfExp(body=body, orelse=orelse):
            return _is_total_seconds(body) or _is_total_seconds(orelse)
        case _:
            return False


def _instance_owner(target: ast.Attribute, parents: Mapping[ast.AST, ast.AST]) -> ast.ClassDef | None:
    method = parents.get(target)
    while method is not None and not isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
        method = parents.get(method)
    if not isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef) or any(
        terminal_name(decorator) in _UNBOUND_METHODS for decorator in method.decorator_list
    ):
        return None
    match parents.get(method), [*method.args.posonlyargs, *method.args.args], target.value:
        case ast.ClassDef() as owner, [ast.arg(arg=receiver), *_], ast.Name(id=name) if name == receiver:
            return owner
        case _:
            return None


def name_has_time_unit(name: str) -> bool:
    return not _SCHEDULE_UNITS.isdisjoint(name.lower().split("_"))


def _unitless_targets(owner: ast.Module | ast.ClassDef, context: PythonFileContext) -> Iterator[UnitlessConstant]:
    in_class = isinstance(owner, ast.ClassDef)
    statements = [statement for statement in owner.body if _docstring(statement) is None]
    constants = [_constant(statement, in_class=in_class) for statement in statements]
    texts = {before: text for before, after in pairwise(owner.body) if (text := _docstring(after)) is not None}
    for index, (statement, constant) in enumerate(zip(statements, constants, strict=True)):
        if constant is None:
            target = _delay_schedule(statement, context, in_class=in_class)
        elif (
            constant.value > 0
            and _is_unitless_span(constant.target.id)
            and not _is_listed_code(index, constants, context)
        ):
            target = constant.target
        else:
            continue
        if target is None:
            continue
        schedule = constant is None
        notes = [texts.get(statement, ""), *_comments(statement, statements[:index], context)]
        if not _states_unit(notes, schedule=schedule):
            yield UnitlessConstant(target=target, schedule=schedule)


def _docstring(statement: ast.stmt) -> str | None:
    match statement:
        case ast.Expr(value=ast.Constant(value=str() as text)):
            return text
        case _:
            return None


def _constant(statement: ast.stmt, *, in_class: bool) -> _Constant | None:
    match statement:
        case ast.Assign(targets=[ast.Name() as target], value=ast.Constant(value=int() | float() as value) as number):
            pass
        case ast.AnnAssign(
            target=ast.Name() as target,
            annotation=annotation,
            value=ast.Constant(value=int() | float() as value) as number,
        ) if _plain_annotation(annotation, in_class=in_class, schedule=False):
            pass
        case _:
            return None
    return _Constant(target, number, value) if target.id.isupper() and not isinstance(value, bool) else None


def _delay_schedule(statement: ast.stmt, context: PythonFileContext, *, in_class: bool) -> ast.Name | None:
    match statement:
        case ast.Assign(targets=[ast.Name() as target], value=ast.Tuple(elts=items)):
            pass
        case ast.AnnAssign(target=ast.Name() as target, annotation=annotation, value=ast.Tuple(elts=items)):
            if not _plain_annotation(annotation, in_class=in_class, schedule=True):
                return None
        case _:
            return None
    tokens = target.id.lower().split("_")
    if (
        not target.id.isupper()
        or "_".join(tokens[-2:]) not in _SCHEDULES
        or not (_SCHEDULE_UNITS | _COUNTS).isdisjoint(tokens)
    ):
        return None
    positive = False
    line_number = 0
    line = b""
    for item in items:
        if (
            not isinstance(item, ast.Constant)
            or not isinstance(item.value, int | float)
            or isinstance(item.value, bool)
        ):
            return None
        if line_number != item.lineno:
            line_number = item.lineno
            line = context.source_lines[line_number - 1].encode("utf-8")
        if line.startswith((b"0x", b"0X"), item.col_offset):
            return None
        positive = positive or item.value > 0
    return target if positive else None


def _plain_annotation(annotation: ast.expr, *, in_class: bool, schedule: bool) -> bool:
    match annotation:
        case ast.Subscript(value=wrapper, slice=inner):
            name = terminal_name(wrapper)
            if schedule and not in_class and name in {"tuple", "Tuple"}:
                types = inner.elts if isinstance(inner, ast.Tuple) else [inner]
                return all(
                    (isinstance(item, ast.Name) and item.id in _NUMBERS)
                    or (isinstance(item, ast.Constant) and item.value is ...)
                    for item in types
                )
            return name == ("ClassVar" if in_class else "Final") and _plain_annotation(
                inner, in_class=False, schedule=schedule
            )
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return not in_class and (name == "Final" or (not schedule and name in _NUMBERS))
        case _:
            return False


def _is_unitless_span(name: str) -> bool:
    tokens = name.lower().split("_")
    return (tokens[-1] in _SPANS or tokens[-2:] == ["poll", "interval"]) and (_UNITS | _COUNTS).isdisjoint(tokens)


def _is_listed_code(index: int, constants: Sequence[_Constant | None], context: PythonFileContext) -> bool:
    constant = constants[index]
    if constant is None or not isinstance(constant.value, int):
        return False
    number = constant.number
    if context.source_lines[number.lineno - 1][number.col_offset :].startswith(_HEXADECIMAL):
        return True
    neighbors = [item for item in constants[max(index - 1, 0) : index + 2] if item and _other_code(item)]
    return any(abs(item.value - constant.value) == 1 for item in neighbors) or any(
        _is_list_of_codes(constant, constants[start : start + _RUN]) for start in range(max(index - 2, 0), index + 1)
    )


def _is_list_of_codes(constant: _Constant, window: Sequence[_Constant | None]) -> bool:
    members = [item for item in window if item is constant or _other_code(item)]
    prefixes = {item.target.id.strip("_").partition("_")[0] for item in members if item}
    return (
        len(members) == _RUN
        and (len(prefixes) == 1 or constant.target.id.lower() in _SPANS)
        and all(first.value < second.value for first, second in pairwise(filter(None, members)))
    )


def _other_code(constant: _Constant | None) -> bool:
    return constant is not None and isinstance(constant.value, int) and not _is_unitless_span(constant.target.id)


def _declares_members(owner: ast.ClassDef, context: PythonFileContext) -> bool:
    if owner.name.endswith(("Config", "Settings")) or any(terminal_name(base) == _DJANGO_ENUM for base in owner.bases):
        return True
    contracts = DeclaredContracts(context)
    return contracts.unit is not None and contracts.inherits(DeclaredClass(contracts.unit, owner), _MEMBER_BASES)


def _states_unit(texts: Sequence[str], *, schedule: bool) -> bool:
    return any(_STATED_UNIT.search(text) for text in texts) or (
        schedule and any(not _SCHEDULE_HINTS.isdisjoint(split_identifier(text)) for text in texts)
    )


def _comments(statement: ast.stmt, before: Sequence[ast.stmt], context: PythonFileContext) -> list[str]:
    comments = comment_lines(tuple(context.source_lines))
    stated = [comments.get(line, "") for line in range(statement.lineno, (statement.end_lineno or 0) + 1)]
    line = statement.lineno - 1
    for earlier in reversed(before):
        if earlier.end_lineno != line or not isinstance(earlier, ast.Assign | ast.AnnAssign):
            break
        line = earlier.lineno - 1
    while line in comments and context.source_lines[line - 1].lstrip().startswith("#"):
        stated.append(comments[line])
        line -= 1
    return stated
