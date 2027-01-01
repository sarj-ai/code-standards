import ast
from collections import defaultdict
from typing import TYPE_CHECKING, Final

from sarj_python_lint.rules._ast_index import walk
from sarj_python_lint.rules._ast_names import enclosing_scope, self_field, unqualified_name


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_CLOCK_SOURCES: Final = frozenset({"time"})
_CLOCKS: Final = frozenset({"monotonic", "monotonic_ns", "perf_counter", "perf_counter_ns", "time", "time_ns"})
_PLAIN_TYPES: Final = frozenset(
    {
        *("bool", "bytes", "date", "datetime", "Decimal", "float", "int", "str", "timedelta", "UUID"),
        *("dict", "frozenset", "list", "Mapping", "Sequence", "set", "tuple"),
        *("Final", "Optional", "Union"),
    }
)


def plain_writes(owner: ast.ClassDef, context: PythonFileContext) -> Mapping[str, Sequence[ast.Attribute]]:
    uses: dict[str, list[ast.Attribute]] = defaultdict(list)
    for node in walk(owner):
        field = self_field(node)
        if isinstance(node, ast.Attribute) and field is not None and _is_private(field):
            uses[field].append(node)
    return {
        field: nodes for field, nodes in uses.items() if all(_is_plain_write(node, owner, context) for node in nodes)
    }


def _is_private(field: str) -> bool:
    return field.startswith("_") and not field.startswith("__")


def _is_plain_write(node: ast.Attribute, owner: ast.ClassDef, context: PythonFileContext) -> bool:
    if enclosing_scope(context.parents, node, (ast.ClassDef,)) is not owner:
        return False
    match context.parents.get(node):
        case ast.Assign(targets=[target], value=value) if target is node:
            return _holds_nothing(value, node, context)
        case ast.AnnAssign(target=target, annotation=annotation, value=value) if target is node:
            return _is_plain_type(annotation) and (value is None or _holds_nothing(value, node, context))
        case ast.AugAssign(target=target, value=value) if target is node:
            return isinstance(value, ast.Constant)
        case _:
            return False


def _holds_nothing(value: ast.expr, node: ast.Attribute, context: PythonFileContext) -> bool:
    match value:
        case ast.Constant():
            return True
        case ast.Call(func=function, args=[], keywords=[]):
            return any(context.imports.resolves(function, sources=_CLOCK_SOURCES, symbol=clock) for clock in _CLOCKS)
        case ast.Name(id=name):
            scope = enclosing_scope(context.parents, node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))
            return isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef) and _is_plain_parameter(name, scope)
        case _:
            return False


def _is_plain_parameter(name: str, scope: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    parameters = (*scope.args.posonlyargs, *scope.args.args, *scope.args.kwonlyargs)
    return any(
        item.arg == name and item.annotation is not None and _is_plain_type(item.annotation) for item in parameters
    ) and not any(
        isinstance(node, ast.Name) and node.id == name and isinstance(node.ctx, ast.Store) for node in walk(scope)
    )


def _is_plain_type(annotation: ast.expr) -> bool:
    return all(
        node.value is None if isinstance(node, ast.Constant) else unqualified_name(node) in _PLAIN_TYPES
        for node in _type_names(annotation)
    )


def _type_names(annotation: ast.expr) -> Iterator[ast.expr]:
    match annotation:
        case ast.Subscript(value=head, slice=arguments):
            yield head
            yield from _type_names(arguments)
        case ast.BinOp(left=left, right=right):
            yield from _type_names(left)
            yield from _type_names(right)
        case ast.Tuple(elts=items):
            for item in items:
                yield from _type_names(item)
        case _:
            yield annotation
