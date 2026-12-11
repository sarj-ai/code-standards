from __future__ import annotations

import ast
import builtins
import sys
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, final, override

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
from sarj_python_lint.rules._api_contract import call_argument as _argument
from sarj_python_lint.rules._first_party import is_first_party_module
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._route_shapes import http_status


if TYPE_CHECKING:
    from collections.abc import Mapping

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


_HTTP_EXCEPTION_MODULES: Final = frozenset({"fastapi", "fastapi.exceptions", "starlette.exceptions"})
_TRACEBACK_RENDERERS: Final = frozenset(
    {"format_exc", "format_exception", "format_exception_only", "format_tb", "format_stack"}
)
_TRACEBACK_MODULE: Final = frozenset({"traceback"})
_TRUSTED_HOST_MODULES: Final = frozenset({"fastapi.middleware.trustedhost", "starlette.middleware.trustedhost"})
_LOOPBACK_HOSTS: Final = frozenset({"127.0.0.1", "localhost", "::1"})
_SERVER_ERROR: Final = 500
_SERVER_ERRORS: Final = range(500, 600)

_BUILTIN_NAMESPACE: Final = MappingProxyType[str, object](vars(builtins))
_BUILTIN_EXCEPTIONS: Final = frozenset(
    name for name, value in _BUILTIN_NAMESPACE.items() if isinstance(value, type) and issubclass(value, BaseException)
)
_MESSAGE = (
    "This HTTP 5xx detail carries exception text, a traceback or a source path to the caller. Log the exception "
    "server-side and return a fixed message or error code."
)


@final
class NoExceptionTextIn500Detail(Rule):
    id = "no-exception-text-in-500-detail"
    code = "SARJ505"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="HTTP 5xx exception details must not carry exception text or tracebacks.",
        rationale=(
            "An unexpected exception's text can contain SQL, file paths, hostnames, provider responses or personal "
            "data. Copying it into a 5xx response discloses internals to any caller and gives attackers a probe."
        ),
        remediation="Log the exception with its traceback, then raise the 5xx with a fixed detail or error code.",
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks `HTTPException` from FastAPI or Starlette with a status resolved to 500-599 (integer, "
                "Starlette `status.HTTP_5xx_*` or `HTTPStatus` member). Above 500 the handler must catch `Exception`, "
                "a builtin exception or a class imported from a standard-library or third-party module; a repo-defined "
                "domain error usually carries an authored message. Above 500, routes whose app or router adds "
                "`TrustedHostMiddleware` with only loopback hosts are skipped as local tools; the bind address is "
                "not traced."
            ),
            (
                "The detail must use the variable bound by an enclosing `except ... as name` handler directly (not one "
                "of its attributes), call a `traceback.format_*` function, or reference `__file__`."
            ),
            (
                "Exception text copied first into another variable or model is not traced. Other statuses are not "
                "checked because 4xx details commonly map domain errors. Tests and generated files are excluded."
            ),
        ),
        examples={
            "exception-text": RuleExample(
                title="A 500 detail returns the exception message",
                outcome=ExampleOutcome.MATCH,
                files={
                    "api.py": "from fastapi import HTTPException\n\n\ndef load(store) -> None:\n    try:\n"
                    "        store.load()\n    except Exception as exc:\n"
                    "        raise HTTPException(status_code=500, detail=f'load failed: {exc}') from exc\n"
                },
                focus_path="api.py",
                expected_count=1,
                public=True,
            ),
            "fixed-detail": RuleExample(
                title="A 500 detail is a fixed message",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "api.py": "from fastapi import HTTPException\n\n\ndef load(store) -> None:\n    try:\n"
                    "        store.load()\n    except Exception as exc:\n"
                    "        raise HTTPException(status_code=500, detail='load failed') from exc\n"
                },
                focus_path="api.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated or is_test_path(context.path):
            return []
        if "HTTPException" not in context.symbol_source:
            return []
        imports = context.imports
        return [
            Diagnostic(context.path, node.lineno, node.col_offset + 1, self.code, _MESSAGE, severity=Severity.ERROR)
            for node in context.nodes(ast.Call)
            if imports.resolved_symbol(node.func, sources=_HTTP_EXCEPTION_MODULES) == "HTTPException"
            and exposes_exception_text(node, context)
        ]


def exposes_exception_text(call: ast.Call, context: PythonFileContext) -> bool:
    status = http_status(_argument(call, 0, "status_code"))
    if status not in _SERVER_ERRORS or (status != _SERVER_ERROR and _loopback_route(call, context)):
        return False
    names = frozenset(
        name
        for name, caught in _handlers(call, context.parents).items()
        if status == _SERVER_ERROR or _foreign_type(caught, context)
    )
    return _leaks(_argument(call, 1, "detail"), names, context.imports, context.parents)


def _handlers(node: ast.AST, parents: Mapping[ast.AST, ast.AST]) -> dict[str, ast.expr | None]:
    handlers: dict[str, ast.expr | None] = {}
    current = parents.get(node)
    while current is not None and not isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
        if isinstance(current, ast.ExceptHandler) and current.name is not None:
            handlers.setdefault(current.name, current.type)
        current = parents.get(current)
    return handlers


def _loopback_route(call: ast.Call, context: PythonFileContext) -> bool:
    function = context.parents.get(call)
    while function is not None and not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
        function = context.parents.get(function)
    if function is None:
        return False
    routes = context.fastapi.routes(function)
    gated = _loopback_receivers(context)
    return bool(routes) and all(route.receiver in gated for route in routes)


def _loopback_receivers(context: PythonFileContext) -> frozenset[str]:
    return frozenset(
        receiver
        for call in context.nodes(ast.Call)
        if isinstance(call.func, ast.Attribute)
        and call.func.attr == "add_middleware"
        and call.args
        and context.imports.resolved_symbol(call.args[0], sources=_TRUSTED_HOST_MODULES) == "TrustedHostMiddleware"
        and _loopback_hosts(_argument(call, 1, "allowed_hosts"))
        and (receiver := context.fastapi.receiver_identity(call.func.value)) is not None
    )


def _loopback_hosts(hosts: ast.expr | None) -> bool:
    match hosts:
        case ast.List(elts=items) | ast.Tuple(elts=items) | ast.Set(elts=items) if items:
            return all(isinstance(item, ast.Constant) and item.value in _LOOPBACK_HOSTS for item in items)
        case _:
            return False


def _foreign_type(caught: ast.expr | None, context: PythonFileContext) -> bool:
    match caught:
        case ast.Tuple(elts=elements):
            return any(_foreign_type(element, context) for element in elements)
        case ast.Name(id=name) if name in _BUILTIN_EXCEPTIONS and context.imports.builtin_is_unshadowed(name):
            return True
        case ast.Name() | ast.Attribute():
            qualified = context.imports.resolved_qualified_name(caught)
            return qualified is not None and _foreign_module(qualified.rpartition(".")[0], context)
        case _:
            return False


def _foreign_module(module: str, context: PythonFileContext) -> bool:
    top = module.partition(".")[0]
    if top in sys.stdlib_module_names:
        return True
    facts = context.session.first_party
    root = facts.project_root(context.path)
    return (
        root is not None
        and top not in context.path.resolve().relative_to(root).parts
        and not is_first_party_module(module, context.path, facts=facts)
    )


def _leaks(
    detail: ast.expr | None, handlers: frozenset[str], imports: ImportIndex, parents: Mapping[ast.AST, ast.AST]
) -> bool:
    if detail is None:
        return False
    for node in ast.walk(detail):
        match node:
            case ast.Name(id="__file__"):
                return True
            case ast.Name(id=name) if (
                name in handlers
                and not isinstance(parents.get(node), ast.Attribute)
                and not _is_type_call(parents.get(node))
            ):
                return True
            case ast.Call(func=func) if (
                imports.resolved_symbol(func, sources=_TRACEBACK_MODULE) in _TRACEBACK_RENDERERS
            ):
                return True
            case _:
                pass
    return False


def _is_type_call(parent: ast.AST | None) -> bool:
    return isinstance(parent, ast.Call) and isinstance(parent.func, ast.Name) and parent.func.id == "type"
