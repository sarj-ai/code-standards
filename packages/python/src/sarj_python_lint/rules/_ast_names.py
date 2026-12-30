from __future__ import annotations

import ast
from typing import TYPE_CHECKING, NamedTuple


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence


class ParameterDefault(NamedTuple):
    parameter: ast.arg
    default: ast.expr | None


def parameters_with_defaults(arguments: ast.arguments) -> list[ParameterDefault]:
    positional = [*arguments.posonlyargs, *arguments.args]
    padding: list[ast.expr | None] = [None] * (len(positional) - len(arguments.defaults))
    return [
        *map(ParameterDefault, positional, [*padding, *arguments.defaults], strict=True),
        *map(ParameterDefault, arguments.kwonlyargs, arguments.kw_defaults, strict=True),
    ]


def root_name(node: ast.AST) -> str | None:
    while isinstance(node, ast.Attribute):
        node = node.value
    return node.id if isinstance(node, ast.Name) else None


def expression_root(node: ast.expr) -> str | None:
    while isinstance(node, (ast.Attribute, ast.Subscript)):
        node = node.value
    return node.id if isinstance(node, ast.Name) else None


def terminal_name(node: ast.expr) -> str | None:
    match node:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name
        case _:
            return None


def unqualified_name(node: ast.expr) -> str:
    match node:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name
        case _:
            return ""


def dotted_parts(node: ast.expr) -> tuple[str, ...] | None:
    parts: list[str] = []
    current = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if not isinstance(current, ast.Name):
        return None
    parts.append(current.id)
    return tuple(reversed(parts))


def dotted_name(node: ast.expr) -> str | None:
    parts = dotted_parts(node)
    return ".".join(parts) if parts is not None else None


def is_main_guard(test: ast.expr) -> bool:
    match test:
        case (
            ast.Compare(left=ast.Name(id="__name__"), ops=[ast.Eq()], comparators=[ast.Constant(value="__main__")])
            | ast.Compare(left=ast.Constant(value="__main__"), ops=[ast.Eq()], comparators=[ast.Name(id="__name__")])
        ):
            return True
        case _:
            return False


def assignment_names(node: ast.AST) -> set[str]:
    match node:
        case ast.Name(id=name):
            return {name}
        case ast.Tuple() | ast.List():
            names: set[str] = set()
            for element in node.elts:
                names.update(assignment_names(element))
            return names
        case ast.Starred(value=value):
            return assignment_names(value)
        case _:
            return set()


def assigned_names(nodes: Iterable[ast.AST]) -> Iterator[str]:
    for node in nodes:
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            yield node.id


def assigned_values(statements: Sequence[ast.stmt]) -> Iterator[tuple[ast.expr, ast.expr]]:
    for statement in statements:
        match statement:
            case ast.Assign():
                for target in statement.targets:
                    yield target, statement.value
            case ast.AnnAssign() if statement.value is not None:
                yield statement.target, statement.value
            case _:
                pass


def argument_names(arguments: ast.arguments) -> set[str]:
    names = {argument.arg for argument in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs)}
    if arguments.vararg is not None:
        names.add(arguments.vararg.arg)
    if arguments.kwarg is not None:
        names.add(arguments.kwarg.arg)
    return names


def is_none(node: ast.expr | None) -> bool:
    match node:
        case ast.Constant(value=None):
            return True
        case _:
            return False


def empty_literal_iterable(expression: ast.expr) -> bool:
    match expression:
        case ast.List(elts=[]) | ast.Tuple(elts=[]) | ast.Set(elts=[]) | ast.Dict(keys=[]):
            return True
        case ast.Constant(value=str() | bytes() as value):
            return not value
        case _:
            return False


def root_node(node: ast.expr) -> ast.Name | None:
    while isinstance(node, ast.Attribute):
        node = node.value
    return node if isinstance(node, ast.Name) else None


def self_field(expression: ast.AST | None) -> str | None:
    if (
        isinstance(expression, ast.Attribute)
        and isinstance(expression.value, ast.Name)
        and expression.value.id == "self"
    ):
        return expression.attr
    return None


def enclosing_scope(
    parents: Mapping[ast.AST, ast.AST], node: ast.AST, scopes: tuple[type[ast.AST], ...]
) -> ast.AST | None:
    parent = parents.get(node)
    while parent is not None and not isinstance(parent, scopes):
        parent = parents.get(parent)
    return parent


def self_field_root(node: ast.expr) -> str | None:
    current = node
    while isinstance(current, ast.Attribute):
        if isinstance(current.value, ast.Name) and current.value.id == "self":
            return current.attr
        current = current.value
    return None
