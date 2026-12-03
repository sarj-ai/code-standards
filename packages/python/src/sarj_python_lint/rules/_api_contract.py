from __future__ import annotations

import ast
from typing import TYPE_CHECKING, Final

from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._fastapi import Route


HTTP_EXCEPTION_MODULES: Final = frozenset({"fastapi", "fastapi.exceptions", "starlette.exceptions"})
_FASTAPI_SOURCES: Final = ("APIRouter", "FastAPI", "HTTPException")


def is_checkable(context: PythonFileContext) -> bool:
    return context.tree is not None and not context.generated and not is_test_path(context.path)


def call_argument(call: ast.Call, position: int, name: str) -> ast.expr | None:
    keyword = next((keyword.value for keyword in call.keywords if keyword.arg == name), None)
    if keyword is not None:
        return keyword
    return call.args[position] if len(call.args) > position else None


def http_exception_calls(context: PythonFileContext) -> Iterator[ast.Call]:
    if not is_checkable(context) or "HTTPException" not in context.symbol_source:
        return
    imports = context.imports
    for call in context.nodes(ast.Call):
        if imports.resolved_symbol(call.func, sources=HTTP_EXCEPTION_MODULES) == "HTTPException":
            yield call


def route_functions(
    context: PythonFileContext,
) -> Iterator[tuple[ast.FunctionDef | ast.AsyncFunctionDef, tuple[Route, ...]]]:
    if not is_checkable(context) or not any(name in context.symbol_source for name in _FASTAPI_SOURCES):
        return
    index = context.fastapi
    for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
        if function.decorator_list and (routes := index.routes(function)):
            yield function, routes
