import ast
from typing import TYPE_CHECKING, Final

from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._fastapi import module_alias
from sarj_python_lint.rules._model_scope import parse_annotation, union_members


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from sarj_python_lint.rules._fastapi import FastapiIndex


_BODY_METHODS: Final = frozenset({"post", "put", "patch"})
_FASTAPI_SOURCES: Final = frozenset({"fastapi", "fastapi.params"})
_NON_BODY_MARKERS: Final = frozenset({"Cookie", "Depends", "File", "Form", "Header", "Path", "Query", "Security"})
_BATCH_CONTAINERS: Final = frozenset({"list", "List", "Sequence", "tuple", "Tuple"})


def request_bodies(
    index: FastapiIndex, functions: Iterable[ast.FunctionDef | ast.AsyncFunctionDef]
) -> Iterator[tuple[ast.arg, ast.Name | ast.Attribute]]:
    for function in functions:
        if not any(route.method in _BODY_METHODS for route in index.routes(function)):
            continue
        positional = [*function.args.posonlyargs, *function.args.args]
        defaults = (None,) * (len(positional) - len(function.args.defaults)) + tuple(function.args.defaults)
        for argument, default in (
            *zip(positional, defaults, strict=True),
            *zip(function.args.kwonlyargs, function.args.kw_defaults, strict=True),
        ):
            if default is not None and _is_non_body_marker(default, index):
                continue
            if argument.annotation is not None:
                yield from ((argument, node) for node in _body_annotations(argument.annotation, index))


def _body_annotations(annotation: ast.expr, index: FastapiIndex) -> Iterator[ast.Name | ast.Attribute]:
    pending: list[ast.expr] = [annotation]
    while pending:
        current = parse_annotation(pending.pop())
        match current:
            case ast.Name() | ast.Attribute():
                yield current
            case ast.BinOp(op=ast.BitOr()):
                pending.extend(union_members(current))
            case ast.Subscript(value=wrapper, slice=inner):
                pending.extend(_unwrap_body_subscript(current, wrapper, inner, index))
            case _:
                continue


def _unwrap_body_subscript(
    node: ast.Subscript, wrapper: ast.expr, inner: ast.expr, index: FastapiIndex
) -> tuple[ast.expr, ...]:
    name = terminal_name(wrapper)
    if name in {"Optional", "Union"}:
        return tuple(union_members(node))
    if name == "Annotated":
        match inner:
            case ast.Tuple(elts=[target, *metadata]) if not any(_is_non_body_marker(item, index) for item in metadata):
                return (target,)
            case _:
                return ()
    if name in _BATCH_CONTAINERS:
        match inner:
            case ast.Tuple(elts=[element, ast.Constant(value=tail)]) if tail is Ellipsis:
                return (element,)
            case ast.Tuple():
                return ()
            case _:
                return (inner,)
    return ()


def _is_non_body_marker(node: ast.expr, index: FastapiIndex) -> bool:
    if isinstance(node, ast.Name):
        node = module_alias(index.tree, node.id) or node
    if not isinstance(node, ast.Call):
        return False
    return (
        terminal_name(node.func) in _NON_BODY_MARKERS
        or index.imports.resolved_symbol(node.func, sources=_FASTAPI_SOURCES) in _NON_BODY_MARKERS
    )
