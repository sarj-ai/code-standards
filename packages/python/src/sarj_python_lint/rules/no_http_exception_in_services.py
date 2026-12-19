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
from sarj_python_lint.rules._api_contract import (
    HTTP_EXCEPTION_MODULES,
    http_exception_subclasses,
    in_service_module,
    is_checkable,
)


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


_MESSAGE = (
    "This service module raises `HTTPException`, which couples it to HTTP. Raise a domain exception and map it to a "
    "status in the router or an exception handler."
)
_SERVICE = "from fastapi import HTTPException\n\n\ndef cancel(order) -> None:\n    if order.shipped:\n"
_DOMAIN = "class OrderShippedError(Exception):\n    pass\n\n\ndef cancel(order) -> None:\n    if order.shipped:\n"


@final
class NoHttpExceptionInServices(Rule):
    id = "no-http-exception-in-services"
    code = "SARJ610"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Raise domain exceptions in service modules; map them to HTTP at the router.",
        rationale=(
            "A service that raises `HTTPException` fixes a status code for every caller, so workers, schedulers and "
            "other services that reuse it receive an HTTP error outside any request."
        ),
        remediation=(
            "Raise a domain exception from the service and convert it to a status in the router or a registered "
            "exception handler."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks modules below a directory named `services`; tests and generated files are excluded.",
            (
                "Reports a `raise` of FastAPI or Starlette `HTTPException` or a same-file subclass. Cross-file "
                "subclasses, re-raised variables and `except HTTPException` handlers are not reported."
            ),
        ),
        examples={
            "service-raises-http-exception": RuleExample(
                title="A service raises an HTTP error",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/services/orders.py": f"{_SERVICE}        raise HTTPException(status_code=409, detail='order_shipped')\n"
                },
                focus_path="app/services/orders.py",
                expected_count=1,
                public=True,
            ),
            "service-raises-domain-exception": RuleExample(
                title="A service raises a domain exception",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/services/orders.py": f"{_DOMAIN}        raise OrderShippedError\n"},
                focus_path="app/services/orders.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if not in_service_module(context) or "HTTPException" not in context.symbol_source or not is_checkable(context):
            return []
        imports = context.imports
        subclasses = http_exception_subclasses(context)
        return [
            Diagnostic(context.path, node.lineno, node.col_offset + 1, self.code, _MESSAGE, severity=Severity.ERROR)
            for node in context.nodes(ast.Raise)
            if node.exc is not None and _raises_http_exception(node.exc, imports, subclasses)
        ]


def _raises_http_exception(
    exc: ast.expr,
    imports: ImportIndex,
    subclasses: frozenset[str],
) -> bool:
    target = exc.func if isinstance(exc, ast.Call) else exc
    return imports.resolves(target, sources=HTTP_EXCEPTION_MODULES, symbol="HTTPException") or (
        isinstance(target, ast.Name) and target.id in subclasses
    )
