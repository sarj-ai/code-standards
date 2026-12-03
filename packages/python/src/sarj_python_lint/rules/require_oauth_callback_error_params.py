from __future__ import annotations

import ast
from pathlib import PurePosixPath
import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_FASTAPI: Final = frozenset({"fastapi", "fastapi.params", "fastapi.param_functions"})
_CALLBACK_NAME: Final = re.compile(r"callback|oauth|oidc|authori[sz]|sso|consent", re.IGNORECASE)
_INJECTIONS: Final = ("Depends", "Security", "Body", "Header", "Cookie", "Form", "File", "Path")
_REQUIRED_CODE = (
    "This authorization callback requires `code`, so a provider that redirects back with `error` (for example after "
    "the user denies consent) gets a raw 422 instead of a handled denial. Make `code` optional and declare `error` "
    "and `error_description`."
)
_MISSING_ERROR = (
    "This authorization callback reads `code` and `state` but does not declare `error`, so a denied or failed "
    "authorization arrives without the reason the provider sent. Declare optional `error` and `error_description` "
    "and handle them before exchanging `code`."
)
_BAD = (
    "from fastapi import APIRouter\n"
    "router = APIRouter()\n"
    "@router.get('/oauth/callback')\n"
    "async def callback(code: str, state: str) -> None: ...\n"
)
_GOOD = (
    "from fastapi import APIRouter\n"
    "router = APIRouter()\n"
    "@router.get('/oauth/callback')\n"
    "async def callback(\n"
    "    state: str, code: str | None = None, error: str | None = None, error_description: str | None = None\n"
    ") -> None: ...\n"
)


@final
class RequireOauthCallbackErrorParams(Rule):
    id = "require-oauth-callback-error-params"
    code = "SARJ640"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="FastAPI authorization callbacks take `code` as optional and declare `error`.",
        rationale=(
            "An OAuth 2.0 authorization response carries either `code` and `state` or, when the user denies consent "
            "or the provider refuses, `error`, `error_description` and `state` (RFC 6749 section 4.1.2). A callback "
            "that requires `code` turns every denial into a framework validation error, and one without `error` "
            "cannot tell the user or the logs why authorization failed."
        ),
        remediation=(
            "Declare `code: str | None = None`, `error: str | None = None` and `error_description: str | None = None`, "
            "decode `state` first, and handle `error` before exchanging `code`."
        ),
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "A source-proven FastAPI GET route is treated as an authorization callback when it declares both "
                "`code` and `state` as plain request parameters (by name or `Query` alias) and its path or function "
                "name mentions callback, oauth, oidc, authorize, sso or consent. Parameters injected with Depends, "
                "Security, Body, Header, Cookie, Form, File or Path are not counted."
            ),
            (
                "Reports a required `code` (no default, or a `Query` without a default or `default_factory`) and a "
                "missing `error` "
                "parameter. A missing `error_description` alone is not reported. Callbacks that read the raw query "
                "string through `Request` are not inspected."
            ),
            "Tests and generated files are excluded.",
        ),
        examples=(
            RuleExample(
                example_id="required-code",
                title="A callback that requires `code` rejects a denied authorization",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("app/oauth.py", _BAD),),
                focus_path=PurePosixPath("app/oauth.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="optional-code-with-error",
                title="The callback accepts both the success and the error response",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python("app/oauth.py", _GOOD),),
                focus_path=PurePosixPath("app/oauth.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if "code" not in context.symbol_source or "state" not in context.symbol_source:
            return []
        if context.tree is None or context.generated or is_test_path(context.path):
            return []
        findings: list[Diagnostic] = []
        for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
            message = _callback_message(function, context)
            if message is None or not _is_callback_route(function, context):
                continue
            if context.suppressions.is_suppressed(function.lineno, self.code):
                continue
            findings.append(
                Diagnostic(
                    context.path,
                    function.lineno,
                    function.col_offset + 1,
                    self.code,
                    message,
                    severity=Severity.WARNING,
                )
            )
        return findings


def _is_callback_route(function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext) -> bool:
    routes = [route for route in context.fastapi.routes(function) if route.method == "get"]
    return any(_CALLBACK_NAME.search(f"{function.name} {route.path or ''}") for route in routes)


def _callback_message(function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext) -> str | None:
    parameters = _request_parameters(function, context)
    if "code" not in parameters or "state" not in parameters:
        return None
    if _is_required(parameters["code"], context):
        return _REQUIRED_CODE
    if "error" not in parameters:
        return _MISSING_ERROR
    return None


def _request_parameters(
    function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext
) -> dict[str, tuple[ast.arg, ast.expr | None]]:
    positional = (*function.args.posonlyargs, *function.args.args)
    defaults: dict[str, ast.expr] = dict(
        zip(
            (argument.arg for argument in positional[len(positional) - len(function.args.defaults) :]),
            function.args.defaults,
            strict=True,
        )
    )
    defaults.update(
        {
            argument.arg: value
            for argument, value in zip(function.args.kwonlyargs, function.args.kw_defaults, strict=True)
            if value is not None
        }
    )
    parameters: dict[str, tuple[ast.arg, ast.expr | None]] = {}
    for argument in (*positional, *function.args.kwonlyargs):
        default = defaults.get(argument.arg)
        parts = [part for part in (argument.annotation, default) if part is not None]
        if not any(_is_injection(part, context) for part in parts):
            parameters[_query_alias(parts, context) or argument.arg] = (argument, default)
    return parameters


def _query_alias(parts: list[ast.expr], context: PythonFileContext) -> str | None:
    for part in parts:
        for item in ast.walk(part):
            if isinstance(item, ast.Call) and _is_query(item.func, context):
                for keyword in item.keywords:
                    if keyword.arg in {"alias", "validation_alias"} and isinstance(keyword.value, ast.Constant):
                        return str(keyword.value.value)
    return None


def _is_injection(node: ast.expr, context: PythonFileContext) -> bool:
    imports = context.module_imports
    return any(
        isinstance(item, ast.Call)
        and any(imports.resolves(item.func, sources=_FASTAPI, symbol=name) for name in _INJECTIONS)
        for item in ast.walk(node)
    )


def _is_required(parameter: tuple[ast.arg, ast.expr | None], context: PythonFileContext) -> bool:
    argument, default = parameter
    if default is None:
        return not _annotated_query_has_default(argument.annotation, context)
    if isinstance(default, ast.Call) and _is_query(default.func, context):
        return not _query_call_has_default(default)
    return False


def _annotated_query_has_default(annotation: ast.expr | None, context: PythonFileContext) -> bool:
    if annotation is None:
        return False
    return any(
        isinstance(item, ast.Call) and _is_query(item.func, context) and _query_call_has_default(item)
        for item in ast.walk(annotation)
    )


def _is_query(node: ast.expr, context: PythonFileContext) -> bool:
    return context.module_imports.resolves(node, sources=_FASTAPI, symbol="Query")


def _query_call_has_default(call: ast.Call) -> bool:
    if any(keyword.arg == "default_factory" for keyword in call.keywords):
        return True
    values = [*call.args[:1], *(keyword.value for keyword in call.keywords if keyword.arg == "default")]
    return any(not (isinstance(value, ast.Constant) and value.value is Ellipsis) for value in values)
