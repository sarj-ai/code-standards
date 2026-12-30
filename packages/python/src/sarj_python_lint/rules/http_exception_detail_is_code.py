from __future__ import annotations

import ast
from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Fix,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
    TextEdit,
)
from sarj_python_lint.rules._api_contract import (
    HTTP_EXCEPTION_MODULES,
    call_argument,
    http_exception_calls,
    in_service_module,
    resolved_http_status,
)
from sarj_python_lint.rules._closed_helpers import dynamic_namespace
from sarj_python_lint.rules._enum_declarations import stdlib_enum_base
from sarj_python_lint.rules.no_exception_text_in_500_detail import exposes_exception_text


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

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
_EXISTING = (
    "from enum import StrEnum\n"
    "from fastapi import HTTPException\n"
    "class AccessError(StrEnum):\n"
    "    DENIED = 'Forbidden'\n"
    "def read() -> None:\n"
    "    raise HTTPException(403, AccessError.DENIED.value)\n"
    "def write() -> None:\n"
    "    raise HTTPException(403, {detail})\n"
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
        autofix=AutofixPolicy.SAFE,
        limitations=(
            (
                "Reports a FastAPI or Starlette `HTTPException` whose `detail` is a string literal, f-string, "
                "`%` format, `+` concatenation (including multi-term chains), `.format()` or `.format_map()` on a literal, or conditional "
                "expression whose text contains whitespace, or that is a whole literal other than a whitespace-free code. "
                "Codes in snake case, UPPER_SNAKE, camelCase, dotted or path-like "
                "form (`ticket_closed`, `TICKET_CLOSED`, `ticketClosed`, `tickets/closed`) are accepted, although a "
                "`StrEnum` member is the target form. A single capitalized word such as `Forbidden` is prose."
            ),
            (
                "A 403 or 500 status (integer, `HTTPStatus` or Starlette constant, read through the file's imports) with "
                "no `detail`, or `None` even in one conditional branch, is reported. Other calls, names and attributes are skipped because "
                "their values are not visible. Classes in the same file that subclass `HTTPException` are checked too."
            ),
            (
                "Files under a `services` directory are skipped (`no-http-exception-in-services` reports every "
                "`HTTPException` there), and a 500 whose detail carries exception text is left to "
                "`no-exception-text-in-500-detail`."
            ),
            (
                "The safe fix replaces a repeated literal with an existing `StrEnum` member's `.value` only when "
                "another HTTP detail already uses that exact value. The enum must be local, unambiguous and read "
                "only through such values. This preserves legacy wire codes. Agree on new codes with client owners."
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
            "duplicate-value": RuleExample(
                title="The literal duplicates a declared access error",
                outcome=ExampleOutcome.MATCH,
                files={"app/tickets.py": _EXISTING.format(detail="'Forbidden'")},
                fixed_files={"app/tickets.py": _EXISTING.format(detail="AccessError.DENIED.value")},
                focus_path="app/tickets.py",
                expected_count=1,
                public=True,
                scenario="existing-code",
            ),
            "declared-value": RuleExample(
                title="Reuse the declared value without changing the response",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/tickets.py": _EXISTING.format(detail="AccessError.DENIED.value")},
                focus_path="app/tickets.py",
                expected_count=0,
                public=True,
                scenario="existing-code",
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if in_service_module(context):
            return []
        findings: list[Diagnostic] = []
        calls = list(http_exception_calls(context))
        codes: dict[str, _DetailCode] | None = None
        for call in calls:
            message = _message(call, context)
            if message is None or context.suppressions.is_suppressed(call.lineno, self.code):
                continue
            if codes is None:
                codes = _declared_codes(context, calls)
            findings.append(
                Diagnostic(
                    context.path,
                    call.lineno,
                    call.col_offset + 1,
                    self.code,
                    message,
                    severity=Severity.ERROR,
                    fixes=_reuse_code(context, call, codes),
                )
            )
        return findings


def _message(call: ast.Call, context: PythonFileContext) -> str | None:
    if exposes_exception_text(call, context) or (
        call.args and isinstance(call.args[0], ast.Starred) and not any(k.arg == "detail" for k in call.keywords)
    ):
        return None
    detail = call_argument(call, 1, "detail")
    if detail is not None and _is_human_text(detail):
        return _HUMAN_TEXT
    if detail is None and (
        any(keyword.arg is None for keyword in call.keywords)
        or any(isinstance(argument, ast.Starred) for argument in call.args)
    ):
        return None
    if detail is None or _can_be_none(detail):
        status = resolved_http_status(call_argument(call, 0, "status_code"), context.imports)
        return _MISSING_CODE if status in _CODE_REQUIRED else None
    return None


def _can_be_none(detail: ast.expr) -> bool:
    if isinstance(detail, ast.IfExp):
        return _can_be_none(detail.body) or _can_be_none(detail.orelse)
    return isinstance(detail, ast.Constant) and detail.value is None


@dataclass(frozen=True, slots=True)
class _DetailCode:
    declared_at: int
    expression: str


def _declared_codes(context: PythonFileContext, calls: Sequence[ast.Call]) -> dict[str, _DetailCode]:
    used = _detail_reads(context, calls)
    if not used or context.tree is None or dynamic_namespace(context):
        return {}
    codes: dict[str, _DetailCode] = {}
    ambiguous: set[str] = set()
    for node in context.tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        for value, member in _plain_codes(context, node, used).items():
            if value in codes:
                ambiguous.add(value)
            codes[value] = _DetailCode(node.end_lineno or node.lineno, f"{node.name}.{member}.value")
    return {text: code for text, code in codes.items() if text not in ambiguous}


def _detail_reads(context: PythonFileContext, calls: Sequence[ast.Call]) -> dict[ast.Name, str]:
    used: dict[ast.Name, str] = {}
    for call in calls:
        if context.imports.resolved_symbol(call.func, sources=HTTP_EXCEPTION_MODULES) != "HTTPException" or any(
            isinstance(arg, ast.Starred) for arg in call.args
        ):
            continue
        match call_argument(call, 1, "detail"):
            case ast.Attribute(value=ast.Attribute(value=ast.Name() as owner, attr=member), attr="value"):
                used[owner] = member
            case _:
                continue
    return used


def _plain_codes(context: PythonFileContext, node: ast.ClassDef, used: Mapping[ast.Name, str]) -> dict[str, str]:
    if (
        node.decorator_list
        or node.keywords
        or node.type_params
        or len(node.bases) != 1
        or stdlib_enum_base(node.bases[0], context.imports) != "StrEnum"
    ):
        return {}
    inventory = context.binding_inventory
    if (
        node.name.startswith("__")
        or node.name in inventory.mutated
        or node.name in context.type_parameter_names
        or any(names.get(node.name, ()) not in {(), (node,)} for names in inventory.bindings.values())
    ):
        return {}
    reads = inventory.reads.get(node.name, ())
    if not reads or any(read not in used for read in reads):
        return {}
    established = {used[read] for read in reads}
    members: dict[str, str] = {}
    for statement in node.body:
        match statement:
            case ast.Assign(targets=[ast.Name(id=name)], value=ast.Constant(value=str() as text)):
                if not name.isupper() or name.startswith("_") or text in members:
                    return {}
                members[text] = name
            case ast.Expr(value=ast.Constant(value=str())):
                continue
            case _:
                return {}
    return {value: name for value, name in members.items() if name in established}


def _reuse_code(context: PythonFileContext, call: ast.Call, codes: Mapping[str, _DetailCode]) -> tuple[Fix, ...]:
    detail = call_argument(call, 1, "detail")
    if (
        not codes
        or not isinstance(detail, ast.Constant)
        or not isinstance(detail.value, str)
        or detail.end_lineno != detail.lineno
        or detail.end_col_offset is None
    ):
        return ()
    code = codes.get(detail.value)
    if (
        code is None
        or detail.lineno <= code.declared_at
        or context.imports.resolved_symbol(call.func, sources=HTTP_EXCEPTION_MODULES) != "HTTPException"
        or any(isinstance(arg, ast.Starred) for arg in call.args)
    ):
        return ()
    edit = TextEdit(detail.lineno, detail.col_offset + 1, detail.lineno, detail.end_col_offset + 1, code.expression)
    return (Fix("Reuse the declared HTTP detail", AutofixPolicy.SAFE, python_source_hash(context.source), (edit,)),)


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
        case ast.Call(func=ast.Attribute(value=ast.Constant(value=str()) as literal, attr="format" | "format_map")):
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
