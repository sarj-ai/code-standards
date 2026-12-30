import ast
from typing import TYPE_CHECKING

from sarj_python_lint.rules._ast_names import dotted_parts
from sarj_python_lint.rules._closed_helpers import executable_body
from sarj_python_lint.rules._imports import TYPING_SOURCES
from sarj_python_lint.rules._pydantic_strictness import reads_lax_text


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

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
                and (read := _before_validator(item, context)) is not None
                and _rebuilds_text(read, target, functions, any_input=not is_uuid)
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


def _before_validator(call: ast.Call, context: PythonFileContext) -> ast.expr | None:
    match call:
        case ast.Call(func=func, args=[read], keywords=[]) if (
            context.imports.resolved_qualified_name(func) in _BEFORE_VALIDATORS
        ):
            return read
        case _:
            return None


def _rebuilds_text(
    read: ast.expr, target: ast.expr, functions: Mapping[str, ast.FunctionDef], *, any_input: bool
) -> bool:
    match read:
        case ast.Name(id=name) if (function := functions.get(name)) is not None:
            return _only_rebuilds(function, target, any_input=any_input)
        case ast.Call(func=ast.Name(id=name), args=[made], keywords=[]) if (
            (factory := functions.get(name)) is not None
            and (parts := dotted_parts(made)) is not None
            and parts == dotted_parts(target)
        ):
            return _returns_converter(factory, any_input=any_input)
        case _:
            return False


def _returns_converter(factory: ast.FunctionDef, *, any_input: bool) -> bool:
    if (made := _only_parameter(factory)) is None:
        return False
    match executable_body(factory):
        case [ast.FunctionDef(name=name) as read, ast.Return(value=ast.Name(id=returned))]:
            return name == returned and _only_rebuilds(read, ast.Name(made), any_input=any_input)
        case _:
            return False


def _only_parameter(function: ast.FunctionDef) -> str | None:
    match function:
        case ast.FunctionDef(args=ast.arguments(args=[ast.arg(arg=name)]), decorator_list=[]):
            return name
        case _:
            return None


def _only_rebuilds(function: ast.FunctionDef, target: ast.expr, *, any_input: bool) -> bool:
    if (value := _only_parameter(function)) is None:
        return False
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
            parts = dotted_parts(func)
            return name == value and parts not in {None, (value,)} and parts == dotted_parts(target)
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
