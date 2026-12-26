import ast
from itertools import pairwise
import re
from typing import TYPE_CHECKING, NamedTuple

from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._declared_contracts import MODEL_BASES, SETTINGS_BASES, DeclaredClass, DeclaredContracts
from sarj_python_lint.rules._suppression_comments import comment_lines


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_SPANS = frozenset({"cooldown", "deadline", "delay", "duration", "grace", "timeout", "ttl"})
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
_RUN = 3


class _Constant(NamedTuple):
    target: ast.Name
    number: ast.Constant
    value: float


def unnamed_time_units(context: PythonFileContext) -> Iterator[ast.Name]:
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


def _unitless_targets(owner: ast.Module | ast.ClassDef, context: PythonFileContext) -> Iterator[ast.Name]:
    statements = [statement for statement in owner.body if _docstring(statement) is None]
    constants = [_constant(statement, in_class=isinstance(owner, ast.ClassDef)) for statement in statements]
    texts = {before: text for before, after in pairwise(owner.body) if (text := _docstring(after)) is not None}
    for index, (statement, constant) in enumerate(zip(statements, constants, strict=True)):
        if (
            constant is not None
            and constant.value > 0
            and _is_unitless_span(constant.target.id)
            and not _is_listed_code(index, constants, context)
            and not _states_unit([texts.get(statement, ""), *_comments(statement, statements[:index], context)])
        ):
            yield constant.target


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
        ) if _is_plain_number(annotation, in_class=in_class):
            pass
        case _:
            return None
    return _Constant(target, number, value) if target.id.isupper() and not isinstance(value, bool) else None


def _is_plain_number(annotation: ast.expr, *, in_class: bool) -> bool:
    match annotation:
        case ast.Subscript(value=ast.Name(id=wrapper) | ast.Attribute(attr=wrapper), slice=inner):
            return wrapper in ({"ClassVar"} if in_class else {"Final"}) and _is_plain_number(inner, in_class=False)
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return not in_class and name in _NUMBERS | {"Final"}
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


def _states_unit(texts: Sequence[str]) -> bool:
    return any(_STATED_UNIT.search(text) for text in texts)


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
