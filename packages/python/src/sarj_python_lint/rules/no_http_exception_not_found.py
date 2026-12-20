from __future__ import annotations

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
    call_argument,
    http_exception_calls,
    in_service_module,
    resolved_http_status,
)


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_NOT_FOUND = 404
_MESSAGE = (
    "Raising `HTTPException` with status 404 repeats the status and message at every call site. Raise a "
    "`NotFoundError` subclass and let one exception handler produce the 404 response."
)
_BAD = (
    "from fastapi import HTTPException\n"
    "async def get_ticket(ticket_id: str) -> None:\n"
    "    raise HTTPException(status_code=404, detail='ticket_not_found')\n"
)
_GOOD = (
    "class TicketNotFoundError(NotFoundError): ...\n"
    "async def get_ticket(ticket_id: str) -> None:\n"
    "    raise TicketNotFoundError(ticket_id)\n"
)


@final
class NoHttpExceptionNotFound(Rule):
    id = "no-http-exception-not-found"
    code = "SARJ691"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Raise a not-found domain exception instead of `HTTPException` with status 404.",
        rationale=(
            "A 404 built inline at each call site gets its own status, detail and shape, so clients see several "
            "not-found bodies for one condition. A `NotFoundError` subclass mapped by one exception handler gives "
            "every missing resource the same response and keeps HTTP out of the code that looks things up."
        ),
        remediation=(
            "Define or reuse a `NotFoundError` subclass for the missing resource, raise it where the lookup fails and "
            "register one exception handler that returns the 404 response with a machine-readable code."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports a FastAPI or Starlette `HTTPException` call whose status is the integer 404, "
                "`HTTPStatus.NOT_FOUND`, `HTTPStatus(404)`, a Starlette `HTTP_404_*` constant, or unshadowed `int(...)` "
                "wrapping one of those. A status held in a variable is not "
                "resolved. The status is read through the file's imports (aliases, a bare imported "
                "`HTTP_404_*`, `.value`), and classes in the same file that subclass `HTTPException` are checked too. "
                "The exception handler that builds the final response is not inspected."
            ),
            (
                "Files under a `services` directory are skipped, because `no-http-exception-in-services` already "
                "reports every `HTTPException` there."
            ),
            "Tests and generated files are excluded.",
        ),
        examples={
            "inline-404": RuleExample(
                title="A lookup raises HTTPException with status 404",
                outcome=ExampleOutcome.MATCH,
                files={"app/tickets.py": _BAD},
                focus_path="app/tickets.py",
                expected_count=1,
                public=True,
            ),
            "not-found-subclass": RuleExample(
                title="A lookup raises a not-found domain exception",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/tickets.py": _GOOD},
                focus_path="app/tickets.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if in_service_module(context):
            return []
        return [
            Diagnostic(context.path, call.lineno, call.col_offset + 1, self.code, _MESSAGE, severity=Severity.ERROR)
            for call in http_exception_calls(context)
            if resolved_http_status(call_argument(call, 0, "status_code"), context.imports) == _NOT_FOUND
            and not context.suppressions.is_suppressed(call.lineno, self.code)
        ]
