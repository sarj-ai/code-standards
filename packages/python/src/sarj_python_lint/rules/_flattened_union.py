from __future__ import annotations

import ast
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from sarj_python_lint.rule_base import Diagnostic, Severity
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._imports import TYPING_SOURCES


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext


_FIELD_SOURCES = frozenset({"pydantic", "pydantic.fields"})
_MIN_VARIANTS = 2


@dataclass(frozen=True, slots=True)
class _Union:
    name: str
    tag: str
    variants: Mapping[str, dict[str, ast.expr]]


def flattened_union_diagnostics(context: PythonFileContext, code: str) -> list[Diagnostic]:
    tree = context.tree
    if tree is None or context.generated or "Literal" not in context.symbol_source:
        return []
    classes = {node.name: _fields(node) for node in tree.body if isinstance(node, ast.ClassDef)}
    unions = [union for node in tree.body if (union := _declared_union(node, classes, context)) is not None]
    if not unions:
        return []
    laundered = _laundered(tree, {union.name for union in unions})
    return [
        Diagnostic(context.path, node.lineno, node.col_offset + 1, code, message, severity=Severity.ERROR)
        for node in tree.body
        if isinstance(node, ast.ClassDef) and not context.suppressions.is_suppressed(node.lineno, code)
        if (message := _flattening(node.name, classes[node.name], unions, laundered, context)) is not None
    ]


def _flattening(
    name: str,
    fields: Mapping[str, ast.expr],
    unions: Sequence[_Union],
    laundered: Mapping[str, set[str]],
    context: PythonFileContext,
) -> str | None:
    for union in unions:
        dumped = union.name in laundered.get(name, set())
        same = set(fields) == {field for members in union.variants.values() for field in members}
        if name in union.variants or not (same or dumped):
            continue
        if (field := _dependent_field(fields, union, context)) is not None:
            return _message(name, union, field, laundered=dumped and not same)
    return None


def _message(name: str, union: _Union, field: str, *, laundered: bool) -> str:
    owners = ", ".join(f"`{variant}`" for variant, members in union.variants.items() if field in members)
    subject = "is validated from a `model_dump()` of" if laundered else "flattens"
    return (
        f"`{name}` {subject} the tagged union `{union.name}`: `{field}` is required in {owners} and "
        f"absent from the other variants, yet nullable for every `{union.tag}` here. Expose `{union.name}` "
        "instead of a flat copy whose optional fields admit states the variants rule out."
    )


def _laundered(tree: ast.Module, unions: Collection[str]) -> dict[str, set[str]]:
    returns = {
        node.name: node.returns.id
        for node in tree.body
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        and isinstance(node.returns, ast.Name)
        and node.returns.id in unions
    }
    found: dict[str, set[str]] = {}
    for function in walk_ast(tree):
        if isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
            for flat, union in _validated(function, _typed_names(function, unions, returns), returns):
                found.setdefault(flat, set()).add(union)
    return found


def _validated(
    function: ast.FunctionDef | ast.AsyncFunctionDef, typed: Mapping[str, str], returns: Mapping[str, str]
) -> Iterator[tuple[str, str]]:
    for node in walk_ast(function):
        match node:
            case ast.Call(func=ast.Attribute(value=ast.Name(id=flat), attr="model_validate"), args=[payload, *_]):
                for source in _dumped(payload):
                    if (union := _source_union(source, typed, returns)) is not None:
                        yield flat, union
            case _:
                pass


def _dumped(payload: ast.expr) -> list[ast.expr]:
    match payload:
        case ast.Call(func=ast.Attribute(value=source, attr="model_dump")):
            return [source]
        case ast.Dict(keys=keys, values=values):
            return [source for key, value in zip(keys, values, strict=True) if key is None for source in _dumped(value)]
        case _:
            return []


def _typed_names(
    function: ast.FunctionDef | ast.AsyncFunctionDef, unions: Collection[str], returns: Mapping[str, str]
) -> dict[str, str]:
    arguments = function.args
    typed = {
        argument.arg: argument.annotation.id
        for argument in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs)
        if isinstance(argument.annotation, ast.Name) and argument.annotation.id in unions
    }
    for node in walk_ast(function):
        match node:
            case ast.AnnAssign(target=ast.Name(id=name), annotation=ast.Name(id=union)) if union in unions:
                typed[name] = union
            case ast.Assign(targets=[ast.Name(id=name)], value=ast.Call(func=ast.Name(id=producer))) if (
                producer in returns
            ):
                typed[name] = returns[producer]
            case _:
                pass
    return typed


def _source_union(source: ast.expr, typed: Mapping[str, str], returns: Mapping[str, str]) -> str | None:
    match source:
        case ast.Call(func=ast.Name(id=producer)):
            return returns.get(producer)
        case ast.Name(id=name):
            return typed.get(name)
        case _:
            return None


def _dependent_field(fields: Mapping[str, ast.expr], union: _Union, context: PythonFileContext) -> str | None:
    for field, annotation in fields.items():
        owners = [members[field] for members in union.variants.values() if field in members]
        if (
            _nullable(annotation, context)
            and 0 < len(owners) < len(union.variants)
            and not any(_nullable(owner, context) for owner in owners)
        ):
            return field
    return None


def _fields(model: ast.ClassDef) -> dict[str, ast.expr]:
    return {
        member.target.id: member.annotation
        for member in model.body
        if isinstance(member, ast.AnnAssign)
        and isinstance(member.target, ast.Name)
        and member.target.id != "model_config"
        and not member.target.id.startswith("_")
    }


def _declared_union(
    node: ast.stmt, classes: Mapping[str, dict[str, ast.expr]], context: PythonFileContext
) -> _Union | None:
    match node:
        case (
            ast.TypeAlias(name=ast.Name(id=name), value=value)
            | ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value)
            | ast.Assign(targets=[ast.Name(id=name)], value=value)
        ):
            pass
        case _:
            return None
    members = _member_names(_union_expression(value, context))
    if len(members) < _MIN_VARIANTS or any(member not in classes for member in members):
        return None
    variants = {member: classes[member] for member in members}
    discriminator = _annotated_discriminator(value, context)
    tags = (
        [discriminator]
        if discriminator
        else [field for field in variants[members[0]] if _all_literal(field, variants, context)]
    )
    if len(tags) != 1 or not _all_literal(tags[0], variants, context):
        return None
    return _Union(name, tags[0], variants)


def _union_expression(value: ast.expr, context: PythonFileContext) -> ast.expr | None:
    match value:
        case ast.Subscript(value=wrapper, slice=ast.Tuple(elts=[inner, *_])) if _annotated(wrapper, context):
            return inner
        case ast.Subscript(value=wrapper) if _annotated(wrapper, context):
            return None
        case _:
            return value


def _annotated_discriminator(value: ast.expr, context: PythonFileContext) -> str | None:
    match value:
        case ast.Subscript(value=wrapper, slice=ast.Tuple(elts=[_, *metadata])) if _annotated(wrapper, context):
            return next(filter(None, (_discriminator(item, context) for item in metadata)), None)
        case _:
            return None


def _annotated(wrapper: ast.expr, context: PythonFileContext) -> bool:
    return context.imports.resolves(wrapper, sources=TYPING_SOURCES, symbol="Annotated")


def _member_names(value: ast.expr | None) -> list[str]:
    names: list[str] = []
    pending = [value]
    while pending:
        match pending.pop():
            case ast.BinOp(left=left, op=ast.BitOr(), right=right):
                pending.extend((right, left))
            case ast.Name(id=member):
                names.append(member)
            case _:
                return []
    return names


def _discriminator(metadata: ast.expr, context: PythonFileContext) -> str | None:
    match metadata:
        case ast.Call(func=func, keywords=keywords) if context.imports.resolves(
            func, sources=_FIELD_SOURCES, symbol="Field"
        ):
            return next(
                (
                    keyword.value.value
                    for keyword in keywords
                    if keyword.arg == "discriminator"
                    and isinstance(keyword.value, ast.Constant)
                    and isinstance(keyword.value.value, str)
                ),
                None,
            )
        case _:
            return None


def _all_literal(field: str, variants: Mapping[str, dict[str, ast.expr]], context: PythonFileContext) -> bool:
    return all(
        isinstance(annotation := members.get(field), ast.Subscript)
        and context.imports.resolves(annotation.value, sources=TYPING_SOURCES, symbol="Literal")
        for members in variants.values()
    )


def _nullable(annotation: ast.expr, context: PythonFileContext) -> bool:
    match annotation:
        case ast.Constant(value=None):
            return True
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            return _nullable(left, context) or _nullable(right, context)
        case ast.Subscript(value=value):
            return context.imports.resolves(value, sources=TYPING_SOURCES, symbol="Optional")
        case _:
            return False
