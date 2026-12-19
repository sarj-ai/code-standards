from __future__ import annotations

import ast
import re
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
from sarj_python_lint.rules._api_contract import (
    call_argument,
    http_exception_calls,
    in_service_module,
    resolved_http_status,
)
from sarj_python_lint.rules.no_exception_text_in_500_detail import exposes_exception_text


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_CODE_REQUIRED: Final = frozenset({403, 500})
_CODE_LITERAL: Final = re.compile(r"[A-Za-z0-9]+(?:[._:/-][A-Za-z0-9]+)*")
_SINGLE_WORD: Final = re.compile(r"[A-Z][a-z]+")
_WHITESPACE: Final = re.compile(r"\s")
_HUMAN_TEXT = (
    "The `HTTPException` detail is a human-readable string. Clients branch on a stable machine code, so use a "
    "`StrEnum` member (or a structured detail that carries one) and keep wording in the client."
)
_MISSING_CODE = (
    "A 403 or 500 `HTTPException` has no detail. Carry a `StrEnum` code so clients can tell the cases apart without "
    "parsing text."
)
_BAD = (
    "from fastapi import HTTPException\n"
    "async def read(ticket_id: str) -> None:\n"
    "    raise HTTPException(status_code=400, detail='Ticket is closed')\n"
)
_GOOD = (
    "from enum import StrEnum\n"
    "from fastapi import HTTPException\n"
    "class TicketError(StrEnum):\n"
    "    CLOSED = 'ticket_closed'\n"
    "async def read(ticket_id: str) -> None:\n"
    "    raise HTTPException(status_code=400, detail=TicketError.CLOSED)\n"
)


@final
class HttpExceptionDetailIsCode(Rule):
    id = "http-exception-detail-is-code"
    code = "SARJ692"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="`HTTPException` detail is a machine code, not a human sentence, and 403 and 500 always carry one.",
        rationale=(
            "A detail written as a sentence ties clients to the exact wording, which then cannot be fixed or "
            "translated without breaking them, and a 403 or 500 with no detail leaves a client unable to tell a "
            "missing permission from a rejected tenant or a crash from a dependency outage. A stable code from a "
            "`StrEnum` appears in the generated client and survives rewording."
        ),
        remediation=(
            "Declare a `StrEnum` of error codes, pass a member as `detail` (or in a structured detail) and map the "
            "code to wording in the client."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports a FastAPI or Starlette `HTTPException` whose `detail` is a string literal, f-string, "
                "`%` format, `+` concatenation (including multi-term chains), `.format()` on a literal, or conditional "
                "expression whose text contains whitespace, or that is a whole literal other than a whitespace-free code. "
                "Codes in snake case, UPPER_SNAKE, camelCase, dotted or path-like "
                "form (`ticket_closed`, `TICKET_CLOSED`, `ticketClosed`, `tickets/closed`) are accepted, although a "
                "`StrEnum` member is the target form. A single capitalized word such as `Forbidden` is prose."
            ),
            (
                "A 403 or 500 status (integer, `HTTPStatus` or Starlette constant, read through the file's imports) with "
                "no `detail`, or `detail=None`, is reported. Names, calls and attributes are never reported because "
                "their values are not visible. Classes in the same file that subclass `HTTPException` are checked too."
            ),
            (
                "Files under a `services` directory are skipped (`no-http-exception-in-services` reports every "
                "`HTTPException` there), and a 500 whose detail carries exception text is left to "
                "`no-exception-text-in-500-detail`."
            ),
            "Tests and generated files are excluded.",
        ),
        examples={
            "human-detail": RuleExample(
                title="The detail is a sentence",
                outcome=ExampleOutcome.MATCH,
                files={"app/tickets.py": _BAD},
                focus_path="app/tickets.py",
                expected_count=1,
                public=True,
            ),
            "enum-detail": RuleExample(
                title="The detail is an enum code",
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
        findings: list[Diagnostic] = []
        for call in http_exception_calls(context):
            message = _message(call, context)
            if message is None or context.suppressions.is_suppressed(call.lineno, self.code):
                continue
            findings.append(
                Diagnostic(context.path, call.lineno, call.col_offset + 1, self.code, message, severity=Severity.ERROR)
            )
        return findings


def _message(call: ast.Call, context: PythonFileContext) -> str | None:
    if exposes_exception_text(call, context):
        return None
    detail = call_argument(call, 1, "detail")
    if detail is None or (isinstance(detail, ast.Constant) and detail.value is None):
        has_unpack = any(keyword.arg is None for keyword in call.keywords) or any(
            isinstance(argument, ast.Starred) for argument in call.args
        )
        status = resolved_http_status(call_argument(call, 0, "status_code"), context.imports)
        return _MISSING_CODE if not has_unpack and status in _CODE_REQUIRED else None
    return _HUMAN_TEXT if _is_human_text(detail) else None


def _is_human_text(node: ast.expr) -> bool:
    match node:
        case ast.Constant(value=str() as text):
            return _CODE_LITERAL.fullmatch(text) is None or _SINGLE_WORD.fullmatch(text) is not None
        case ast.JoinedStr(values=parts):
            return any(_has_prose(part) for part in parts)
        case ast.BinOp(op=ast.Mod(), left=left):
            return _has_prose(left)
        case ast.BinOp(op=ast.Add(), left=left, right=right):
            return _has_prose_in_concat(left) or _has_prose_in_concat(right)
        case ast.Call(func=ast.Attribute(value=ast.Constant(value=str()) as literal, attr="format")):
            return _has_prose(literal)
        case ast.IfExp(body=body, orelse=orelse):
            return _is_human_text(body) or _is_human_text(orelse)
        case _:
            return False


def _has_prose_in_concat(node: ast.expr) -> bool:
    match node:
        case ast.BinOp(op=ast.Add(), left=left, right=right):
            return _has_prose_in_concat(left) or _has_prose_in_concat(right)
        case ast.JoinedStr(values=parts):
            return any(_has_prose(part) for part in parts)
        case _:
            return _has_prose(node)


def _has_prose(node: ast.expr) -> bool:
    match node:
        case ast.Constant(value=str() as text):
            return _WHITESPACE.search(text) is not None
        case _:
            return False
