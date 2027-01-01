import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING

from sarj_python_lint.rules._annotation_semantics import AnnotationSemantics, bit_or_members
from sarj_python_lint.rules._comments import split_identifier
from sarj_python_lint.rules._duration_boundaries import chooses_its_signature
from sarj_python_lint.rules._imports import TYPING_SOURCES


if TYPE_CHECKING:
    from collections.abc import Collection, Iterator

    from sarj_python_lint._file_context import PythonFileContext

_DEADLINE = "deadline"
_TIMEDELTA_SOURCES = frozenset({"datetime"})
_WRAPPERS = frozenset({"Annotated", "ClassVar", "Final", "Optional"})
_DECORATORS_THAT_KEEP_FIELDS_PRIVATE = frozenset({"dataclasses.dataclass", "typing.final"})
_PUBSUB_SETTING_WORDS = frozenset({"ack", "acknowledgement", "acknowledgment"})
_MEASURED_FROM_DEADLINE_WORDS = frozenset({"after", "before", "from", "past", "since", "till", "to", "until"})
_OTHER_MEANING = _PUBSUB_SETTING_WORDS | _MEASURED_FROM_DEADLINE_WORDS
_BANNED_BY_RUFF_ASYNC109 = "timeout"


@dataclass(frozen=True, slots=True)
class DeadlineDuration:
    name: str
    node: ast.expr | ast.arg
    suggestion: str


def deadlines_held_as_durations(context: PythonFileContext) -> Iterator[DeadlineDuration]:
    if "timedelta" not in context.source or _DEADLINE not in context.source.lower():
        return
    yield from _variables(context)
    for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
        arguments = function.args
        parameters = (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs)
        found = [
            parameter
            for parameter in parameters
            if _names_deadline(parameter.arg) and _is_timedelta(parameter.annotation, context)
        ]
        if not found or not chooses_its_signature(function, context):
            continue
        taken = {parameter.arg for parameter in parameters}
        if isinstance(function, ast.AsyncFunctionDef):
            taken.add(_BANNED_BY_RUFF_ASYNC109)
        for parameter in found:
            yield DeadlineDuration(parameter.arg, parameter, _free_name(parameter.arg, taken))


def _variables(context: PythonFileContext) -> Iterator[DeadlineDuration]:
    for statement in context.nodes(ast.Assign, ast.AnnAssign):
        named = list(_deadline_targets(statement, context))
        if named and _holds_timedelta(statement, context):
            taken = {node.id for node in context.nodes(ast.Name)}
            for name, target in named:
                yield DeadlineDuration(name, target, _free_name(name, taken))


def _deadline_targets(
    statement: ast.Assign | ast.AnnAssign, context: PythonFileContext
) -> Iterator[tuple[str, ast.expr]]:
    for target in statement.targets if isinstance(statement, ast.Assign) else [statement.target]:
        if (name := _name_chosen_here(target, context)) is not None and _names_deadline(name):
            yield name, target


def _holds_timedelta(statement: ast.Assign | ast.AnnAssign, context: PythonFileContext) -> bool:
    return _makes_timedelta(statement.value, context) or (
        isinstance(statement, ast.AnnAssign) and _is_timedelta(statement.annotation, context)
    )


def _name_chosen_here(target: ast.expr, context: PythonFileContext) -> str | None:
    match target:
        case ast.Name(id=name):
            owner = context.parents.get(context.parents[target])
            return None if isinstance(owner, ast.ClassDef) and not _chooses_its_fields(owner, context) else name
        case ast.Attribute(value=ast.Name(id="self"), attr=name):
            owner = context.parents.get(target)
            while owner is not None and not isinstance(owner, ast.ClassDef):
                owner = context.parents.get(owner)
            return name if name.startswith("_") or (owner is not None and not owner.bases) else None
        case _:
            return None


def _chooses_its_fields(owner: ast.ClassDef, context: PythonFileContext) -> bool:
    return not owner.bases and all(
        context.module_imports.resolved_qualified_name(decorator.func if isinstance(decorator, ast.Call) else decorator)
        in _DECORATORS_THAT_KEEP_FIELDS_PRIVATE
        for decorator in owner.decorator_list
    )


def _names_deadline(name: str) -> bool:
    return name.lower().rsplit("_", 1)[-1] == _DEADLINE and _OTHER_MEANING.isdisjoint(split_identifier(name))


def _free_name(name: str, taken: Collection[str]) -> str:
    stem = name[: -len(_DEADLINE)]
    timeout, time_limit = ("TIMEOUT", "TIME_LIMIT") if name.isupper() else ("timeout", "time_limit")
    return f"{stem}{time_limit if f'{stem}{timeout}' in taken else timeout}"


def _is_timedelta(annotation: ast.expr | None, context: PythonFileContext) -> bool:
    match None if annotation is None else AnnotationSemantics.parse(annotation):
        case ast.BinOp(op=ast.BitOr()) as union:
            return _all_timedelta(bit_or_members(union), context)
        case ast.Subscript(value=wrapper, slice=arguments):
            members = arguments.elts if isinstance(arguments, ast.Tuple) else [arguments]
            symbol = context.module_imports.resolved_symbol(wrapper, sources=TYPING_SOURCES)
            if symbol == "Union":
                return _all_timedelta(members, context)
            return symbol in _WRAPPERS and _all_timedelta(members[:1], context)
        case ast.Name() | ast.Attribute() as member:
            return context.module_imports.resolves(member, sources=_TIMEDELTA_SOURCES, symbol="timedelta")
        case _:
            return False


def _all_timedelta(members: list[ast.expr] | tuple[ast.expr, ...], context: PythonFileContext) -> bool:
    spans = [member for member in members if not (isinstance(member, ast.Constant) and member.value is None)]
    return bool(spans) and all(_is_timedelta(member, context) for member in spans)


def _makes_timedelta(value: ast.expr | None, context: PythonFileContext) -> bool:
    return isinstance(value, ast.Call) and context.module_imports.resolves(
        value.func, sources=_TIMEDELTA_SOURCES, symbol="timedelta"
    )
