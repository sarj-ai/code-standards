from __future__ import annotations

import ast
from http import HTTPStatus
import re
from typing import TYPE_CHECKING, Final

from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._fastapi import Route
    from sarj_python_lint.rules._imports import ImportIndex


HTTP_EXCEPTION_MODULES: Final = frozenset({"fastapi", "fastapi.exceptions", "starlette.exceptions"})
_FASTAPI_SOURCES: Final = ("APIRouter", "FastAPI", "HTTPException")
_STATUS_OWNERS: Final = frozenset({"http.HTTPStatus", "fastapi.status", "starlette.status"})
_STATUS_WRAPPERS: Final = frozenset({"builtins.int", "http.HTTPStatus"})
_STATUS_MODULES: Final = frozenset({"fastapi.status", "starlette.status"})
_STARLETTE_STATUS: Final = re.compile(r"HTTP_(?P<code>[1-5][0-9]{2})_[A-Z_]+")


def is_checkable(context: PythonFileContext) -> bool:
    return context.tree is not None and not context.generated and not is_test_path(context.path)


def call_argument(call: ast.Call, position: int, name: str) -> ast.expr | None:
    keyword = next((keyword.value for keyword in call.keywords if keyword.arg == name), None)
    if keyword is not None:
        return keyword
    return call.args[position] if len(call.args) > position else None


def in_service_module(context: PythonFileContext) -> bool:
    return "services" in context.path.parts[:-1]


def resolved_http_status(node: ast.expr | None, imports: ImportIndex) -> int | None:
    if isinstance(node, ast.Attribute) and node.attr == "value" and isinstance(node.value, (ast.Attribute, ast.Call)):
        node = node.value
    match node:
        case ast.Constant(value=int() as value) if not isinstance(value, bool):
            return value
        case ast.Call(func=callee, args=[arg], keywords=[]) if _is_status_wrapper(callee, imports):
            return resolved_http_status(arg, imports)
        case ast.Attribute(value=owner, attr=name) if imports.resolved_qualified_name(owner) in _STATUS_OWNERS:
            return _named_status(name)
        case ast.Name() | ast.Attribute():
            module, _, name = (imports.resolved_qualified_name(node) or "").rpartition(".")
            return _named_status(name) if module in _STATUS_MODULES else None
        case _:
            return None


def _is_status_wrapper(callee: ast.expr, imports: ImportIndex) -> bool:
    return (
        isinstance(callee, ast.Name) and callee.id == "int" and imports.builtin_is_unshadowed("int")
    ) or imports.resolved_qualified_name(callee) in _STATUS_WRAPPERS


def _named_status(name: str) -> int | None:
    if (match := _STARLETTE_STATUS.fullmatch(name)) is not None:
        return int(match.group("code"))
    member = HTTPStatus.__members__.get(name)
    return None if member is None else member.value


def http_exception_calls(context: PythonFileContext) -> Iterator[ast.Call]:
    if not is_checkable(context) or "HTTPException" not in context.symbol_source:
        return
    imports = context.imports
    subclasses = http_exception_subclasses(context)
    for call in context.nodes(ast.Call):
        if imports.resolved_symbol(call.func, sources=HTTP_EXCEPTION_MODULES) == "HTTPException" or (
            isinstance(call.func, ast.Name) and call.func.id in subclasses
        ):
            yield call


def http_exception_subclasses(context: PythonFileContext) -> frozenset[str]:
    imports = context.imports
    found: set[str] = set()
    classes = list(context.nodes(ast.ClassDef))
    changed = True
    while changed:
        changed = False
        for node in classes:
            if node.name not in found and any(
                imports.resolved_symbol(base, sources=HTTP_EXCEPTION_MODULES) == "HTTPException"
                or (isinstance(base, ast.Name) and base.id in found)
                for base in node.bases
            ):
                found.add(node.name)
                changed = True
    return frozenset(found)


def route_functions(
    context: PythonFileContext,
) -> Iterator[tuple[ast.FunctionDef | ast.AsyncFunctionDef, tuple[Route, ...]]]:
    if not is_checkable(context) or not any(name in context.symbol_source for name in _FASTAPI_SOURCES):
        return
    index = context.fastapi
    for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
        if function.decorator_list and (routes := index.routes(function)):
            yield function, routes
