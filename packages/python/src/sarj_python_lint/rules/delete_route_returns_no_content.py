from __future__ import annotations

import ast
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
from sarj_python_lint.rules._annotation_semantics import AnnotationSemantics
from sarj_python_lint.rules._api_contract import resolved_http_status
from sarj_python_lint.rules._route_shapes import RouteDecorator, route_decorators


if TYPE_CHECKING:
    from collections.abc import Mapping

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


_NO_CONTENT: Final = 204
_MESSAGE = "DELETE route does not declare status_code=204; return no body and declare the 204 No Content status."


@final
class DeleteRouteReturnsNoContent(Rule):
    id = "delete-route-returns-no-content"
    code = "SARJ506"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="FastAPI DELETE routes declare status code 204 No Content.",
        rationale=(
            "Without an explicit 204, FastAPI answers a DELETE with 200 and a JSON null body. Generated clients then "
            "type the result as nullable data, and API routes disagree on what a successful removal returns."
        ),
        remediation="Declare `status_code=204` (or `status.HTTP_204_NO_CONTENT`) on the DELETE route and return None.",
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only DELETE-only decorators on a FastAPI or APIRouter receiver created in the same file are checked.",
            (
                "A status written as an integer, `None`, an import-resolved Starlette/FastAPI `status.HTTP_*` constant "
                "(including direct or aliased imports), an `HTTPStatus` member (including `.value`), `HTTPStatus(...)`, "
                "or unshadowed `int(...)` around one of those is resolved; "
                "any other status expression and decorators with `**` keyword unpacking are accepted."
            ),
            "Tests and generated files are excluded.",
        ),
        examples={
            "implicit-200": RuleExample(
                title="A DELETE route answers 200 with a null body",
                outcome=ExampleOutcome.MATCH,
                files={
                    "api.py": "from fastapi import APIRouter\n\nrouter = APIRouter()\n\n"
                    "@router.delete('/keys/{key_id}')\nasync def revoke(key_id: str) -> None:\n    return None\n"
                },
                focus_path="api.py",
                expected_count=1,
                public=True,
            ),
            "no-content": RuleExample(
                title="A DELETE route declares 204",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "api.py": "from fastapi import APIRouter, status\n\nrouter = APIRouter()\n\n"
                    "@router.delete('/keys/{key_id}', status_code=status.HTTP_204_NO_CONTENT)\n"
                    "async def revoke(key_id: str) -> None:\n    return None\n"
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
        return [
            Diagnostic(
                context.path,
                route.decorator.lineno,
                route.decorator.col_offset + 1,
                self.code,
                _MESSAGE,
                severity=Severity.ERROR,
            )
            for route in route_decorators(context)
            if route.methods == {"delete"}
            and _lacks_no_content(route, context.imports)
            and not _declares_body(route, context.parents)
            and not context.suppressions.is_suppressed(route.decorator.lineno, self.code)
        ]


def _declares_body(route: RouteDecorator, parents: Mapping[ast.AST, ast.AST]) -> bool:
    model = next((keyword.value for keyword in route.decorator.keywords if keyword.arg == "response_model"), None)
    if model is not None and not (isinstance(model, ast.Constant) and model.value is None):
        return True
    function = parents.get(route.decorator)
    if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)) or function.returns is None:
        return False
    try:
        annotation = AnnotationSemantics.parse(function.returns)
    except RecursionError:
        return True
    return not (isinstance(annotation, ast.Constant) and annotation.value is None)


def _lacks_no_content(route: RouteDecorator, imports: ImportIndex) -> bool:
    status = next((keyword.value for keyword in route.decorator.keywords if keyword.arg == "status_code"), None)
    if status is None or (isinstance(status, ast.Constant) and status.value is None):
        return True
    resolved = resolved_http_status(status, imports)
    return resolved is not None and resolved != _NO_CONTENT
