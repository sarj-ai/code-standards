import ast
from typing import TYPE_CHECKING

from sarj_python_lint.rules._ast_names import dotted_parts
from sarj_python_lint.rules._closed_helpers import executable_body
from sarj_python_lint.rules._imports import TYPING_SOURCES
from sarj_python_lint.rules._pydantic_strictness import reads_lax_text


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext


_BEFORE_VALIDATORS = frozenset({"pydantic.BeforeValidator", "pydantic.functional_validators.BeforeValidator"})


def text_rebuilding_aliases(context: PythonFileContext) -> Iterator[ast.Call]:
    tree = context.tree
    if tree is None or not context.imports.builtin_is_unshadowed("str"):
        return
    functions = {
        statement.name: statement
        for statement in tree.body
        if isinstance(statement, ast.FunctionDef) and statement.name not in context.binding_inventory.mutated
    }
    for target, metadata, is_uuid in _aliases(tree, context):
        for item in metadata:
            if (
                isinstance(item, ast.Call)
                and (name := _before_validator(item, context)) is not None
                and (function := functions.get(name)) is not None
                and _only_rebuilds(function, target, any_input=not is_uuid)
                and reads_lax_text(target, context)
            ):
                yield item


def _aliases(tree: ast.Module, context: PythonFileContext) -> Iterator[tuple[ast.expr, list[ast.expr], bool]]:
    for statement in tree.body:
        match statement:
            case ast.Assign(value=value) | ast.AnnAssign(value=value) | ast.TypeAlias(value=value):
                pass
            case _:
                continue
        match value:
            case ast.Subscript(value=wrapper, slice=ast.Tuple(elts=[target, *metadata])) if (
                context.imports.resolved_symbol(wrapper, sources=TYPING_SOURCES) == "Annotated"
            ):
                is_uuid = context.imports.resolved_qualified_name(target) == "uuid.UUID"
                if is_uuid or not isinstance(statement, ast.TypeAlias):
                    yield target, metadata, is_uuid
            case _:
                pass


def _before_validator(call: ast.Call, context: PythonFileContext) -> str | None:
    match call:
        case ast.Call(func=func, args=[ast.Name(id=name)], keywords=[]) if (
            context.imports.resolved_qualified_name(func) in _BEFORE_VALIDATORS
        ):
            return name
        case _:
            return None


def _only_rebuilds(function: ast.FunctionDef, target: ast.expr, *, any_input: bool) -> bool:
    if function.decorator_list or len(function.args.args) != 1:
        return False
    value = function.args.args[0].arg
    match executable_body(function):
        case [ast.Return(value=ast.IfExp(test=test, body=built, orelse=ast.Name(id=other)))]:
            return other == value and _tests_text(test, value) and _builds(built, target, value)
        case [
            ast.If(test=test, body=[ast.Return(value=ast.expr() as built)], orelse=[]),
            ast.Return(value=ast.Name(id=other)),
        ]:
            return other == value and _tests_text(test, value) and _builds(built, target, value)
        case [ast.Return(value=ast.expr() as built)]:
            return any_input and _builds(built, target, value)
        case _:
            return False


def _builds(node: ast.expr, target: ast.expr, value: str) -> bool:
    match node:
        case ast.Call(func=func, args=[ast.Name(id=name)], keywords=[]):
            return name == value and (parts := dotted_parts(func)) is not None and parts == dotted_parts(target)
        case _:
            return False


def _tests_text(test: ast.expr, value: str) -> bool:
    match test:
        case ast.Call(func=ast.Name(id="isinstance"), args=[ast.Name(id=name), ast.Name(id="str")], keywords=[]):
            return name == value
        case ast.Compare(
            left=ast.Call(func=ast.Name(id="type"), args=[ast.Name(id=name)], keywords=[]),
            ops=[ast.Is()],
            comparators=[ast.Name(id="str")],
        ):
            return name == value
        case _:
            return False
