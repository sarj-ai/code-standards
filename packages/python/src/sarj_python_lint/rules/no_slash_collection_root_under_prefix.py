from __future__ import annotations

import ast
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
from sarj_python_lint.rules._api_contract import call_argument
from sarj_python_lint.rules._route_shapes import route_decorators


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._fastapi import FastapiIndex


_MESSAGE = (
    'Collection root "/" under a router prefix answers the slashless URL with a 307 redirect that some clients do '
    'not follow or replay without the body or headers; use "" instead.'
)


@final
class NoSlashCollectionRootUnderPrefix(Rule):
    id = "no-slash-collection-root-under-prefix"
    code = "SARJ503"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="A collection-root route under a literal router prefix uses an empty path instead of a slash.",
        rationale=(
            'With `APIRouter(prefix="/items")`, a "/" route serves `/items/`, so a caller of `/items` gets a 307 '
            "redirect. Some API clients do not follow it, or replay it without the body or authorization header."
        ),
        remediation='Register the collection root with path "" so `/items` is served directly.',
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only routers created in the same file with a non-empty literal string `prefix=` (either on `APIRouter(...)` or on a same-file `include_router(router, prefix=...)` call) are checked.",
            (
                'A prefix supplied in another file through `include_router(..., prefix=...)` is not visible, so "/" '
                "stays accepted there. Tests and generated files are excluded."
            ),
        ),
        examples={
            "slash-root": RuleExample(
                title="The collection root is registered as a slash",
                outcome=ExampleOutcome.MATCH,
                files={
                    "api.py": "from fastapi import APIRouter\n\nrouter = APIRouter(prefix='/tasks')\n\n"
                    "@router.get('/')\nasync def list_tasks() -> list[str]:\n    return []\n"
                },
                focus_path="api.py",
                expected_count=1,
                public=True,
            ),
            "empty-root": RuleExample(
                title="The collection root is registered as an empty path",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "api.py": "from fastapi import APIRouter\n\nrouter = APIRouter(prefix='/tasks')\n\n"
                    "@router.get('')\nasync def list_tasks() -> list[str]:\n    return []\n"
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
        included_prefixed = _included_prefixed_receivers(context)
        return [
            Diagnostic(
                context.path,
                route.decorator.lineno,
                route.decorator.col_offset + 1,
                self.code,
                _MESSAGE,
                severity=Severity.ERROR,
            )
            for route in route_decorators(context, path="/")
            if _is_literal_prefix(route.prefix) or _route_receiver(route.decorator, context) in included_prefixed
        ]


def _included_prefixed_receivers(context: PythonFileContext) -> frozenset[str]:
    if context.tree is None or "include_router" not in context.symbol_source:
        return frozenset()
    index = context.fastapi
    return frozenset(
        identity for call in context.nodes(ast.Call) if (identity := _included_prefixed_router(call, index)) is not None
    )


def _included_prefixed_router(call: ast.Call, index: FastapiIndex) -> str | None:
    if (
        not isinstance(call.func, ast.Attribute)
        or call.func.attr != "include_router"
        or index.receiver_identity(call.func.value) is None
    ):
        return None
    prefix = next((kw.value for kw in call.keywords if kw.arg == "prefix"), None)
    router_arg = call_argument(call, 0, "router")
    if not _is_literal_prefix(prefix) or router_arg is None:
        return None
    return index.receiver_identity(router_arg)


def _route_receiver(decorator: ast.Call, context: PythonFileContext) -> str | None:
    if isinstance(decorator.func, ast.Attribute):
        return context.fastapi.receiver_identity(decorator.func.value)
    return None


def _is_literal_prefix(prefix: ast.expr | None) -> bool:
    return isinstance(prefix, ast.Constant) and isinstance(prefix.value, str) and bool(prefix.value.strip("/"))
