import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Literal, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)


if TYPE_CHECKING:
    from collections.abc import Sequence

    from sarj_python_lint._file_context import PythonFileContext


type _ExceptionOrigin = Literal["fastapi", "starlette"]

_FASTAPI_EXCEPTION_MODULES: Final = frozenset({"fastapi", "fastapi.exceptions"})
_STARLETTE_EXCEPTION_MODULES: Final = frozenset({"starlette.exceptions"})
_FASTAPI_ROOT: Final = frozenset({"fastapi"})
_STARLETTE_ROOT: Final = frozenset({"starlette"})
_SCOPE_TYPES: Final = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
_PREFILTER_TOKENS: Final = ("HTTPException", "fastapi", "exception_handler")

_MISSING_STARLETTE_MESSAGE: Final = (
    "Registering `fastapi.HTTPException` as an exception handler misses Starlette HTTP exceptions such as 404 and "
    "405; register `starlette.exceptions.HTTPException` instead."
)
_REDUNDANT_MESSAGE: Final = (
    "Redundant `fastapi.HTTPException` exception handler: `starlette.exceptions.HTTPException` is already registered "
    "for the same handler and catches `fastapi.HTTPException` as a subclass."
)

_BAD_DECORATOR: Final = (
    "from fastapi import FastAPI, HTTPException, Request\n"
    "from fastapi.responses import JSONResponse\n\n"
    "app = FastAPI()\n\n\n"
    "@app.exception_handler(HTTPException)\n"
    "async def handle_http_error(request: Request, exc: HTTPException) -> JSONResponse:\n"
    '    return JSONResponse(status_code=exc.status_code, content={"error": str(exc.detail)})\n'
)
_GOOD_STARLETTE: Final = (
    "from fastapi import FastAPI, Request\n"
    "from fastapi.responses import JSONResponse\n"
    "from starlette.exceptions import HTTPException as StarletteHTTPException\n\n"
    "app = FastAPI()\n\n\n"
    "@app.exception_handler(StarletteHTTPException)\n"
    "async def handle_http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:\n"
    '    return JSONResponse(status_code=exc.status_code, content={"error": str(exc.detail)})\n'
)
_BAD_REDUNDANT: Final = (
    "from fastapi import FastAPI, HTTPException, Request\n"
    "from fastapi.responses import JSONResponse\n"
    "from starlette.exceptions import HTTPException as StarletteHTTPException\n\n"
    "app = FastAPI()\n\n\n"
    "@app.exception_handler(HTTPException)\n"
    "@app.exception_handler(StarletteHTTPException)\n"
    "async def handle_http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:\n"
    '    return JSONResponse(status_code=exc.status_code, content={"error": str(exc.detail)})\n'
)
_GOOD_SPLIT: Final = (
    "from fastapi import FastAPI, HTTPException, Request\n"
    "from fastapi.responses import JSONResponse\n"
    "from starlette.exceptions import HTTPException as StarletteHTTPException\n\n"
    "app = FastAPI()\n\n\n"
    "async def handle_starlette(request: Request, exc: StarletteHTTPException) -> JSONResponse:\n"
    '    return JSONResponse(status_code=exc.status_code, content={"error": exc.detail})\n\n\n'
    "async def handle_fastapi(request: Request, exc: HTTPException) -> JSONResponse:\n"
    '    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})\n\n\n'
    "app.add_exception_handler(StarletteHTTPException, handle_starlette)\n"
    "app.add_exception_handler(HTTPException, handle_fastapi)\n"
)


@dataclass(frozen=True, slots=True)
class _TargetScope:
    scope_id: int
    target_key: str


@dataclass(frozen=True, slots=True)
class _Registration:
    kind: _ExceptionOrigin
    target: _TargetScope
    handler_key: str | None
    node: ast.expr


@final
class NoFastapiHttpExceptionHandler(Rule):
    id = "no-fastapi-http-exception-handler"
    code = "SARJ892"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Register `starlette.exceptions.HTTPException` instead of `fastapi.HTTPException` in exception handlers.",
        rationale=(
            "`fastapi.HTTPException` subclasses `starlette.exceptions.HTTPException`, while Starlette's routing and "
            "request parsing raise `starlette.exceptions.HTTPException` directly for errors such as 404 Not Found, "
            "405 Method Not Allowed, and malformed request bodies. Registering an exception handler on "
            "`fastapi.HTTPException` silently misses those Starlette exceptions and leaks Starlette's default "
            '`{"detail": ...}` body. Registering `starlette.exceptions.HTTPException` catches both types through MRO, '
            "making any stacked `fastapi.HTTPException` registration on the same handler redundant."
        ),
        remediation=(
            "Import `HTTPException as StarletteHTTPException` from `starlette.exceptions` and register the handler on "
            "`StarletteHTTPException` (or remove the redundant `fastapi.HTTPException` registration when "
            "`StarletteHTTPException` already uses the same handler). Verify error-response tests before changing "
            "400/404/405 payloads on an existing public API."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports only import-proven `fastapi.HTTPException` and `fastapi.exceptions.HTTPException` passed to "
                "`.exception_handler(...)`, `.add_exception_handler(...)`, or an `exception_handlers={...}` mapping "
                "literal. Dynamic mappings passed via variables or helper calls are not traced."
            ),
            (
                "Accepts registering `fastapi.HTTPException` alongside a distinct `starlette.exceptions.HTTPException` "
                "handler on the same target in the same scope so intentional split handling is not flagged."
            ),
            (
                "Generated files and custom or non-FastAPI `HTTPException` classes are ignored. No autofix is "
                "provided because widening a handler from `fastapi.HTTPException` to `StarletteHTTPException` changes "
                "400/404/405 response bodies and headers."
            ),
        ),
        examples={
            "fastapi-http-exception-handler": RuleExample(
                title="Registering fastapi.HTTPException misses Starlette 404 and 405 errors",
                outcome=ExampleOutcome.MATCH,
                files={"app.py": _BAD_DECORATOR},
                focus_path="app.py",
                expected_count=1,
                public=True,
            ),
            "starlette-http-exception-handler": RuleExample(
                title="Registering starlette.exceptions.HTTPException catches both FastAPI and Starlette errors",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app.py": _GOOD_STARLETTE},
                focus_path="app.py",
                expected_count=0,
                public=True,
            ),
            "redundant-stacked-handler": RuleExample(
                title="Stacking fastapi.HTTPException with StarletteHTTPException on one handler is redundant",
                outcome=ExampleOutcome.MATCH,
                files={"app.py": _BAD_REDUNDANT},
                focus_path="app.py",
                expected_count=1,
                public=False,
            ),
            "intentional-split-handlers": RuleExample(
                title="Distinct handlers for StarletteHTTPException and fastapi.HTTPException are allowed",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app.py": _GOOD_SPLIT},
                focus_path="app.py",
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.generated
            or not all(token in context.source for token in _PREFILTER_TOKENS)
            or not all(token in context.symbol_source for token in _PREFILTER_TOKENS)
            or context.tree is None
        ):
            return []

        registrations = _collect_registrations(context)
        if not registrations:
            return []

        starlette_by_target: dict[_TargetScope, set[str | None]] = {}
        for reg in registrations:
            if reg.kind == "starlette":
                starlette_by_target.setdefault(reg.target, set()).add(reg.handler_key)

        diagnostics: list[Diagnostic] = []
        for reg in registrations:
            if reg.kind != "fastapi" or _suppressed_on_node(context, reg.node, self.code):
                continue
            peers = starlette_by_target.get(reg.target)
            if not peers:
                message = _MISSING_STARLETTE_MESSAGE
            elif reg.handler_key is not None and reg.handler_key in peers:
                message = _REDUNDANT_MESSAGE
            else:
                continue
            diagnostics.append(
                Diagnostic(
                    path=context.path,
                    line=reg.node.lineno,
                    col=reg.node.col_offset + 1,
                    code=self.code,
                    message=message,
                    severity=Severity.WARNING,
                )
            )

        diagnostics.sort(key=lambda diag: (diag.line, diag.col))
        return diagnostics


def _suppressed_on_node(context: PythonFileContext, node: ast.expr, code: str) -> bool:
    return context.suppressions.is_suppressed(node.lineno, code) or (
        node.end_lineno is not None
        and node.end_lineno != node.lineno
        and context.suppressions.is_suppressed(node.end_lineno, code)
    )


def _collect_registrations(context: PythonFileContext) -> list[_Registration]:
    registrations: list[_Registration] = []
    decorator_calls: set[int] = set()

    for fn in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
        scope_id = _enclosing_scope_id(context, fn)
        handler_key = f"func:{id(fn)}"
        for dec in fn.decorator_list:
            if not (
                isinstance(dec, ast.Call)
                and isinstance(dec.func, ast.Attribute)
                and dec.func.attr == "exception_handler"
            ):
                continue
            decorator_calls.add(id(dec))
            exc_arg = _exc_class_argument(dec)
            if exc_arg is None or (kind := _resolve_http_exception_kind(context, exc_arg)) is None:
                continue
            registrations.append(
                _Registration(
                    kind=kind,
                    target=_TargetScope(scope_id=scope_id, target_key=ast.unparse(dec.func.value)),
                    handler_key=handler_key,
                    node=dec,
                )
            )

    for call in context.nodes(ast.Call):
        if id(call) in decorator_calls:
            continue
        scope_id = _enclosing_scope_id(context, call)
        if (method_reg := _method_registration(context, call, scope_id)) is not None:
            registrations.append(method_reg)
        registrations.extend(_dict_registrations(context, call, scope_id))

    return registrations


def _method_registration(context: PythonFileContext, call: ast.Call, scope_id: int) -> _Registration | None:
    if not isinstance(call.func, ast.Attribute) or call.func.attr not in {"exception_handler", "add_exception_handler"}:
        return None
    exc_arg = _exc_class_argument(call)
    if exc_arg is None or (kind := _resolve_http_exception_kind(context, exc_arg)) is None:
        return None
    handler_key = _method_handler_key(context, call, call.func.attr)
    return _Registration(
        kind=kind,
        target=_TargetScope(scope_id=scope_id, target_key=ast.unparse(call.func.value)),
        handler_key=handler_key,
        node=call,
    )


def _method_handler_key(context: PythonFileContext, call: ast.Call, attr: str) -> str | None:
    if attr == "add_exception_handler":
        handler_arg = (
            call.args[1]
            if len(call.args) > 1
            else next((kw.value for kw in call.keywords if kw.arg == "handler"), None)
        )
        return f"expr:{ast.unparse(handler_arg)}" if handler_arg is not None else None
    parent = context.parents.get(call)
    if isinstance(parent, ast.Call) and parent.func is call and len(parent.args) == 1 and not parent.keywords:
        return f"expr:{ast.unparse(parent.args[0])}"
    return None


def _dict_registrations(context: PythonFileContext, call: ast.Call, scope_id: int) -> Sequence[_Registration]:
    found: list[_Registration] = []
    for kw in call.keywords:
        if kw.arg != "exception_handlers" or not isinstance(kw.value, ast.Dict):
            continue
        target_key = _assigned_target_key(context, call) or f"dict:{id(kw.value)}"
        target = _TargetScope(scope_id=scope_id, target_key=target_key)
        for key, value in zip(kw.value.keys, kw.value.values, strict=True):
            if key is None or (kind := _resolve_http_exception_kind(context, key)) is None:
                continue
            found.append(
                _Registration(
                    kind=kind,
                    target=target,
                    handler_key=f"expr:{ast.unparse(value)}",
                    node=key,
                )
            )
    return found


def _assigned_target_key(context: PythonFileContext, call: ast.Call) -> str | None:
    match context.parents.get(call):
        case ast.Assign(targets=[target], value=value) if value is call:
            return ast.unparse(target)
        case ast.AnnAssign(target=target, value=value) if value is call:
            return ast.unparse(target)
        case _:
            return None


def _resolve_http_exception_kind(context: PythonFileContext, node: ast.expr) -> _ExceptionOrigin | None:
    imports = context.imports
    if imports.resolves(node, sources=_FASTAPI_EXCEPTION_MODULES, symbol="HTTPException") or (
        isinstance(node, ast.Attribute)
        and node.attr == "HTTPException"
        and imports.resolves(node.value, sources=_FASTAPI_ROOT, symbol="exceptions")
    ):
        return "fastapi"
    if imports.resolves(node, sources=_STARLETTE_EXCEPTION_MODULES, symbol="HTTPException") or (
        isinstance(node, ast.Attribute)
        and node.attr == "HTTPException"
        and imports.resolves(node.value, sources=_STARLETTE_ROOT, symbol="exceptions")
    ):
        return "starlette"
    return None


def _enclosing_scope_id(context: PythonFileContext, node: ast.AST) -> int:
    current = context.parents.get(node)
    while current is not None and not isinstance(current, _SCOPE_TYPES):
        current = context.parents.get(current)
    return id(current) if current is not None else id(context.tree)


def _exc_class_argument(call: ast.Call) -> ast.expr | None:
    if call.args:
        return call.args[0]
    return next((kw.value for kw in call.keywords if kw.arg == "exc_class_or_status_code"), None)
