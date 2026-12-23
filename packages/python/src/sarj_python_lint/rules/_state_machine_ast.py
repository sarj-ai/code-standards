from __future__ import annotations

import ast
from typing import TYPE_CHECKING, NamedTuple

from sarj_python_lint.rules._ast_index import children as child_nodes


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence


_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
_SKIPPED_BASES = frozenset(
    {"BaseModel", "BaseSettings", "TypedDict", "NamedTuple", "Enum", "StrEnum", "IntEnum", "Protocol"}
)


class SelfWrite(NamedTuple):
    attr: str
    value: ast.expr


def is_skipped_stateful_class(cls: ast.ClassDef) -> bool:
    if any(base_name(base) in _SKIPPED_BASES for base in cls.bases):
        return True
    return any(_is_frozen_dataclass_decorator(decorator) for decorator in cls.decorator_list)


def is_dataclass(cls: ast.ClassDef) -> bool:
    return any(_is_dataclass_decorator(decorator) for decorator in cls.decorator_list)


def dataclass_field_defaults(cls: ast.ClassDef) -> Iterator[SelfWrite]:
    if not is_dataclass(cls):
        return
    for statement in cls.body:
        if (
            isinstance(statement, ast.AnnAssign)
            and isinstance(statement.target, ast.Name)
            and statement.value is not None
            and (default := _dataclass_field_default(statement.value)) is not None
        ):
            yield SelfWrite(statement.target.id, default)


def _dataclass_field_default(value: ast.expr) -> ast.expr | None:
    match value:
        case ast.Call(func=ast.Name(id="field") | ast.Attribute(attr="field"), keywords=keywords):
            return next((kw.value for kw in keywords if kw.arg == "default"), None)
        case _:
            return value


def _is_frozen_dataclass_decorator(decorator: ast.expr) -> bool:
    if not isinstance(decorator, ast.Call) or not _is_dataclass_decorator(decorator):
        return False
    return any(
        kw.arg == "frozen" and isinstance(kw.value, ast.Constant) and kw.value.value is True
        for kw in decorator.keywords
    )


def _is_dataclass_decorator(decorator: ast.expr) -> bool:
    match decorator:
        case (
            ast.Name(id="dataclass")
            | ast.Attribute(attr="dataclass")
            | ast.Call(func=ast.Name(id="dataclass") | ast.Attribute(attr="dataclass"))
        ):
            return True
        case _:
            return False


def base_name(base: ast.expr) -> str:
    match base:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name
        case ast.Subscript(value=inner):
            return base_name(inner)
        case _:
            return ""


def self_is_not_none(node: ast.expr, slots: frozenset[str]) -> str | None:
    return _self_none_compare(node, slots, op=ast.IsNot)


def self_is_none(node: ast.expr, slots: frozenset[str]) -> str | None:
    return _self_none_compare(node, slots, op=ast.Is)


def _self_none_compare(node: ast.expr, slots: frozenset[str], *, op: type[ast.Is | ast.IsNot]) -> str | None:
    match node:
        case (
            ast.Compare(
                left=ast.Attribute(value=ast.Name(id="self"), attr=attr)
                | ast.NamedExpr(value=ast.Attribute(value=ast.Name(id="self"), attr=attr)),
                ops=[cmp_op],
                comparators=[ast.Constant(value=None)],
            )
            | ast.Compare(
                left=ast.Constant(value=None),
                ops=[cmp_op],
                comparators=[
                    ast.Attribute(value=ast.Name(id="self"), attr=attr)
                    | ast.NamedExpr(value=ast.Attribute(value=ast.Name(id="self"), attr=attr))
                ],
            )
        ) if isinstance(cmp_op, op) and attr in slots:
            return attr
        case _:
            return None


def self_writes(statement: ast.stmt) -> Iterator[SelfWrite]:
    match statement:
        case ast.Assign(targets=targets, value=value):
            for target in targets:
                yield from _target_self_writes(target, value)
        case ast.AnnAssign(target=ast.Attribute(value=ast.Name(id="self"), attr=attr), value=value) if (
            value is not None
        ):
            yield SelfWrite(attr, value)
        case _:
            pass


def _target_self_writes(target: ast.expr, value: ast.expr) -> Iterator[SelfWrite]:
    match target:
        case ast.Attribute(value=ast.Name(id="self"), attr=attr):
            yield SelfWrite(attr, value)
        case ast.Tuple(elts=target_elts) | ast.List(elts=target_elts):
            match value:
                case ast.Tuple(elts=value_elts) | ast.List(elts=value_elts) if len(target_elts) == len(
                    value_elts
                ) and not any(isinstance(elt, ast.Starred) for elt in (*target_elts, *value_elts)):
                    for inner_target, inner_value in zip(target_elts, value_elts, strict=True):
                        yield from _target_self_writes(inner_target, inner_value)
                case _:
                    pass
        case _:
            pass


def scope_statements(body: Sequence[ast.stmt]) -> Iterator[ast.stmt]:
    for statement in body:
        if isinstance(statement, _SCOPES):
            continue
        yield statement
        yield from scope_statements(_children(statement))


def _children(statement: ast.stmt) -> list[ast.stmt]:
    match statement:
        case (
            ast.If(body=body, orelse=orelse)
            | ast.For(body=body, orelse=orelse)
            | ast.AsyncFor(body=body, orelse=orelse)
            | ast.While(body=body, orelse=orelse)
        ):
            return body + orelse
        case ast.With(body=body) | ast.AsyncWith(body=body):
            return body
        case (
            ast.Try(body=body, handlers=handlers, orelse=orelse, finalbody=final)
            | ast.TryStar(body=body, handlers=handlers, orelse=orelse, finalbody=final)
        ):
            return body + [item for handler in handlers for item in handler.body] + orelse + final
        case ast.Match(cases=cases):
            return [item for case in cases for item in case.body]
        case _:
            return []


def scope_expressions(body: Sequence[ast.stmt]) -> Iterator[ast.expr]:
    stack: list[ast.AST] = list(body)
    while stack:
        node = stack.pop()
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.Lambda() | ast.ClassDef():
                continue
            case ast.expr():
                yield node
            case _:
                pass
        stack.extend(child_nodes(node))


def statement_blocks(body: list[ast.stmt]) -> Iterator[list[ast.stmt]]:
    yield body
    for statement in body:
        if isinstance(statement, _SCOPES):
            continue
        match statement:
            case (
                ast.If(body=inner, orelse=orelse)
                | ast.For(body=inner, orelse=orelse)
                | ast.AsyncFor(body=inner, orelse=orelse)
                | ast.While(body=inner, orelse=orelse)
            ):
                yield from statement_blocks(inner)
                if orelse:
                    yield from statement_blocks(orelse)
            case ast.With(body=inner) | ast.AsyncWith(body=inner):
                yield from statement_blocks(inner)
            case (
                ast.Try(body=inner, handlers=handlers, orelse=orelse, finalbody=final)
                | ast.TryStar(body=inner, handlers=handlers, orelse=orelse, finalbody=final)
            ):
                yield from statement_blocks(inner)
                for handler in handlers:
                    yield from statement_blocks(handler.body)
                if orelse:
                    yield from statement_blocks(orelse)
                if final:
                    yield from statement_blocks(final)
            case ast.Match(cases=cases):
                for case in cases:
                    yield from statement_blocks(case.body)
            case _:
                pass
