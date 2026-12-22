from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, Final

from sarj_python_lint.rules._fastapi import route_path, route_path_expression
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext


_SEGMENT_WORD: Final = re.compile(r"[-_.]")
_CAMEL_CASE_BOUNDARY: Final = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


@dataclass(frozen=True, slots=True)
class RouteDecorator:
    decorator: ast.Call
    methods: frozenset[str]
    path: str | None
    prefix: ast.expr | None


def route_decorators(context: PythonFileContext, *, path: str | None = None) -> Iterator[RouteDecorator]:
    if context.tree is None or context.generated or is_test_path(context.path):
        return
    if "APIRouter" not in context.symbol_source and "FastAPI" not in context.symbol_source:
        return
    for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
        if path is not None and not any(
            isinstance(decorator, ast.Call) and route_path(decorator) == path for decorator in function.decorator_list
        ):
            continue
        grouped: dict[int, list[str]] = defaultdict(list)
        first: dict[int, RouteDecorator] = {}
        for route in context.fastapi.routes(function):
            if route.has_unpack or (path is not None and route.path != path):
                continue
            grouped[id(route.decorator)].append(route.method)
            first.setdefault(
                id(route.decorator), RouteDecorator(route.decorator, frozenset(), route.path, route.inherited_prefix)
            )
        for key, methods in grouped.items():
            shape = first[key]
            yield RouteDecorator(shape.decorator, frozenset(methods), shape.path, shape.prefix)


def final_segment_word(path: str) -> str | None:
    segment = path.rstrip("/").rsplit("/", 1)[-1]
    if not segment or segment.startswith("{"):
        return None
    return _SEGMENT_WORD.split(segment.lower(), maxsplit=1)[0]


def final_segment_words(path: str) -> list[str]:
    segment = path.rstrip("/").rsplit("/", 1)[-1]
    if not segment or segment.startswith("{"):
        return []
    return [word for word in _SEGMENT_WORD.split(_CAMEL_CASE_BOUNDARY.sub("-", segment).lower()) if word]


def effective_route_path(route: RouteDecorator) -> str | None:
    if route.path is None:
        return _literal_path_tail(route_path_expression(route.decorator))
    if route.path.strip("/"):
        return route.path
    if isinstance(route.prefix, ast.Constant) and isinstance(route.prefix.value, str):
        return route.prefix.value
    return route.path


def _literal_path_tail(node: ast.expr | None) -> str | None:
    match node:
        case ast.JoinedStr(values=[*_, ast.Constant(value=str() as tail)]):
            pass
        case ast.BinOp(op=ast.Add(), right=ast.Constant(value=str() as tail)):
            pass
        case _:
            return None
    return tail if "/" in tail.rstrip("/") else None
