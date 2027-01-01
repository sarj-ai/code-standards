import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING

from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._comments import split_identifier
from sarj_python_lint.rules._unnamed_time_units import is_total_seconds, name_has_time_unit


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from sarj_python_lint._file_context import PythonFileContext

type Function = ast.FunctionDef | ast.AsyncFunctionDef

_SPANS = frozenset({"cooldown", "delay", "duration", "elapsed", "grace", "interval", "latency", "timeout", "ttl"})
_TIMEDELTA_UNITS = frozenset({"days", "hours", "microseconds", "milliseconds", "minutes", "seconds", "weeks"})
_EPOCH_YEAR = 1970
_DECORATORS_THAT_KEEP_THE_SIGNATURE = frozenset(
    {
        "abstractmethod",
        "asynccontextmanager",
        "cache",
        "cached_property",
        "classmethod",
        "contextmanager",
        "final",
        "lru_cache",
        "property",
        "staticmethod",
    }
)
_BASES_WITHOUT_METHODS = frozenset({"abc.ABC", "typing.Protocol", "typing_extensions.Protocol"})


@dataclass(frozen=True, slots=True)
class NumberParameter:
    parameter: ast.arg
    function: Function


def functions_returning_seconds(context: PythonFileContext) -> Iterator[Function]:
    if "total_seconds" not in context.source:
        return
    reported: set[Function] = set()
    for statement in context.nodes(ast.Return):
        if statement.value is None or not is_total_seconds(statement.value):
            continue
        function = _function_of(statement, context.parents)
        if (
            function is not None
            and function not in reported
            and not _says_its_unit(function)
            and not (_converts_parameter(statement.value, function) or _counts_from_epoch(statement.value))
            and chooses_its_signature(function, context)
        ):
            reported.add(function)
            yield function


def parameters_made_timedelta(context: PythonFileContext) -> Iterator[NumberParameter]:
    if "timedelta" not in context.source:
        return
    reported: set[ast.arg] = set()
    for call in context.nodes(ast.Call):
        if terminal_name(call.func) != "timedelta" or call.args or _is_whole_result(call, context.parents):
            continue
        for keyword in call.keywords:
            if (
                keyword.arg not in _TIMEDELTA_UNITS
                or not isinstance(keyword.value, ast.Name)
                or keyword.value.id.lower().rsplit("_", 1)[-1] not in _SPANS
                or name_has_time_unit(keyword.value.id)
                or context.static_resource_provenance.runtime_import_name(call.func) != "datetime.timedelta"
            ):
                continue
            binding = context.static_resource_provenance.runtime_binding(keyword.value.id, keyword.value)
            if not isinstance(binding, ast.arg) or binding in reported or _annotation_names_unit(binding.annotation):
                continue
            function = _function_of(binding, context.parents)
            if (
                function is not None
                and "timedelta" not in _annotation_names(function.returns)
                and chooses_its_signature(function, context)
            ):
                reported.add(binding)
                yield NumberParameter(binding, function)


def _is_whole_result(call: ast.Call, parents: Mapping[ast.AST, ast.AST]) -> bool:
    parent = parents.get(call)
    while isinstance(parent, ast.IfExp):
        parent = parents.get(parent)
    return isinstance(parent, ast.Return)


def _function_of(node: ast.AST, parents: Mapping[ast.AST, ast.AST]) -> Function | None:
    owner = parents.get(node)
    while owner is not None and not isinstance(owner, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
        owner = parents.get(owner)
    return None if isinstance(owner, ast.Lambda) else owner


def _says_its_unit(function: Function) -> bool:
    return _identifier_names_unit(function.name) or _annotation_names_unit(function.returns)


def _identifier_names_unit(identifier: str) -> bool:
    return name_has_time_unit("_".join(split_identifier(identifier)))


def _annotation_names_unit(annotation: ast.expr | None) -> bool:
    return any(_identifier_names_unit(name) for name in _annotation_names(annotation))


def _annotation_names(annotation: ast.expr | None) -> Iterator[str]:
    for node in () if annotation is None else walk_ast(annotation):
        match node:
            case ast.Name(id=name) | ast.Attribute(attr=name) | ast.Constant(value=str() as name):
                yield name
            case _:
                pass


def _counts_from_epoch(value: ast.expr) -> bool:
    return any(
        (isinstance(node, ast.Constant) and node.value == _EPOCH_YEAR)
        or (
            isinstance(node, ast.expr)
            and (name := terminal_name(node)) is not None
            and "epoch" in split_identifier(name)
        )
        for node in walk_ast(value)
    )


def _converts_parameter(value: ast.expr, function: Function) -> bool:
    arguments = function.args
    names = {parameter.arg for parameter in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs)}
    return any(
        isinstance(node, ast.Attribute)
        and node.attr == "total_seconds"
        and isinstance(node.value, ast.Name)
        and node.value.id in names
        for node in walk_ast(value)
    )


def chooses_its_signature(function: Function, context: PythonFileContext) -> bool:
    if any(
        terminal_name(decorator.func if isinstance(decorator, ast.Call) else decorator)
        not in _DECORATORS_THAT_KEEP_THE_SIGNATURE
        for decorator in function.decorator_list
    ):
        return False
    if function.name.endswith("__"):
        return function.name == "__init__"
    owner = context.parents.get(function)
    return (
        not isinstance(owner, ast.ClassDef)
        or function.name.startswith("_")
        or not _may_inherit(owner, function.name, context, frozenset())
    )


def _may_inherit(owner: ast.ClassDef, name: str, context: PythonFileContext, seen: frozenset[ast.ClassDef]) -> bool:
    for base in owner.bases:
        if (
            context.module_imports.resolved_qualified_name(base.value if isinstance(base, ast.Subscript) else base)
            in _BASES_WITHOUT_METHODS
        ):
            continue
        declaration = (
            context.static_resource_provenance.runtime_binding(base.id, base) if isinstance(base, ast.Name) else None
        )
        if (
            not isinstance(declaration, ast.ClassDef)
            or declaration in seen
            or any(
                isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef) and member.name == name
                for member in declaration.body
            )
            or _may_inherit(declaration, name, context, seen | {owner})
        ):
            return True
    return False
