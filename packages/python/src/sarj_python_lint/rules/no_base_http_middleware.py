import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING, final, override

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
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


_BASE_MODULES = frozenset({"starlette.middleware.base"})
_BASE_CLASS = "BaseHTTPMiddleware"
_MIDDLEWARE_WRAPPER_MODULES = frozenset({"starlette.middleware"})
_MESSAGE = (
    "{shape} runs every request's downstream app in a separate task and re-streams its response. Write a pure "
    "ASGI middleware instead: store `app` in `__init__` and handle `async __call__(scope, receive, send)`."
)


@final
class NoBaseHttpMiddleware(Rule):
    id = "no-base-http-middleware"
    code = "SARJ763"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Write Starlette and FastAPI middleware as pure ASGI classes, not BaseHTTPMiddleware.",
        rationale=(
            "BaseHTTPMiddleware, which also backs the `@app.middleware('http')` decorator, runs the downstream "
            "application in a child task and copies its response through a memory stream on every request. A pure "
            "ASGI class gates or decorates the same request without that per-request task, stream and context copy."
        ),
        remediation=(
            "Define a class with `__init__(self, app: ASGIApp, ...)` and `async __call__(self, scope, receive, send)`; "
            "pass non-HTTP scopes straight to `self.app`, send an early response with `await response(scope, receive, "
            "send)`, and wrap `send` to read or add response headers."
        ),
        category=RuleCategory.PERFORMANCE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Classes, direct calls, `.add_middleware(...)`, and `starlette.middleware.Middleware(...)` registrations need a target that an import resolves to starlette.middleware.base.BaseHTTPMiddleware.",
            "Decorators need a `.middleware` call with the single literal argument 'http' (positional or `middleware_type='http'`).",
            "Test files are excluded.",
        ),
        examples={
            "base-http-subclass": RuleExample(
                title="A gate written as BaseHTTPMiddleware",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/gate.py": "from starlette.middleware.base import BaseHTTPMiddleware\n\n"
                    "class Gate(BaseHTTPMiddleware):\n"
                    "    async def dispatch(self, request, call_next):\n"
                    "        return await call_next(request)\n"
                },
                focus_path="app/gate.py",
                expected_count=1,
                public=True,
            ),
            "http-decorator": RuleExample(
                title="An http middleware decorator",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/main.py": "from fastapi import FastAPI\napp = FastAPI()\n\n"
                    '@app.middleware("http")\n'
                    "async def tag(request, call_next):\n"
                    "    return await call_next(request)\n"
                },
                focus_path="app/main.py",
                expected_count=1,
                public=False,
            ),
            "pure-asgi": RuleExample(
                title="A pure ASGI gate",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/gate.py": "from starlette.types import ASGIApp, Receive, Scope, Send\n\n"
                    "class Gate:\n"
                    "    def __init__(self, app: ASGIApp) -> None:\n"
                    "        self.app = app\n\n"
                    "    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:\n"
                    "        await self.app(scope, receive, send)\n"
                },
                focus_path="app/gate.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        tree = context.tree
        if tree is None or is_test_path(context.path):
            return []
        return [
            Diagnostic(
                path=context.path,
                line=finding.node.lineno,
                col=finding.node.col_offset + 1,
                code=self.code,
                message=_MESSAGE.format(shape=finding.shape),
            )
            for finding in _findings(tree, context.imports)
        ]


@dataclass(frozen=True, slots=True)
class _Finding:
    node: ast.expr | ast.stmt
    shape: str


def _findings(tree: ast.Module, imports: ImportIndex) -> Iterator[_Finding]:
    for node in ast.walk(tree):
        match node:
            case ast.ClassDef(bases=bases) if any(_is_base_http_middleware(base, imports) for base in bases):
                yield _Finding(node, f"`{node.name}` subclasses BaseHTTPMiddleware, which")
            case ast.FunctionDef(decorator_list=decorators) | ast.AsyncFunctionDef(decorator_list=decorators):
                yield from (
                    _Finding(decorator, "An `@app.middleware('http')` decorator")
                    for decorator in decorators
                    if _is_http_decorator(decorator)
                )
            case ast.Call() as call if (shape := _base_http_call_shape(call, imports)) is not None:
                yield _Finding(call, shape)
            case _:
                pass


def _is_base_http_middleware(node: ast.expr, imports: ImportIndex) -> bool:
    return imports.resolves(node, sources=_BASE_MODULES, symbol=_BASE_CLASS)


def _base_http_call_shape(call: ast.Call, imports: ImportIndex) -> str | None:
    if _is_base_http_middleware(call.func, imports):
        return "`BaseHTTPMiddleware(...)`"
    if (target := _add_middleware_target(call)) is not None and _is_base_http_middleware(target, imports):
        return "`add_middleware(BaseHTTPMiddleware, ...)`"
    if (target := _middleware_wrapper_target(call, imports)) is not None and _is_base_http_middleware(target, imports):
        return "`Middleware(BaseHTTPMiddleware, ...)`"
    return None


def _add_middleware_target(call: ast.Call) -> ast.expr | None:
    if not (isinstance(call.func, ast.Attribute) and call.func.attr == "add_middleware"):
        return None
    if call.args:
        return call.args[0]
    return next((kw.value for kw in call.keywords if kw.arg == "middleware_class"), None)


def _middleware_wrapper_target(call: ast.Call, imports: ImportIndex) -> ast.expr | None:
    if not imports.resolves(call.func, sources=_MIDDLEWARE_WRAPPER_MODULES, symbol="Middleware"):
        return None
    if call.args:
        return call.args[0]
    return next((kw.value for kw in call.keywords if kw.arg == "cls"), None)


def _is_http_decorator(node: ast.expr) -> bool:
    match node:
        case (
            ast.Call(func=ast.Attribute(attr="middleware"), args=[ast.Constant(value="http")], keywords=[])
            | ast.Call(
                func=ast.Attribute(attr="middleware"),
                args=[],
                keywords=[ast.keyword(arg="middleware_type", value=ast.Constant(value="http"))],
            )
        ):
            return True
        case _:
            return False
