from __future__ import annotations

import ast
from collections.abc import Sequence
from dataclasses import dataclass
from http import HTTPStatus
import re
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
from sarj_python_lint.rules._ast_index import children as child_nodes
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


type _Polarity = Literal["success", "error"]

_DESTRUCTIVE: Final = re.compile(r"(?:^|_)(?:delete|revoke|remove|purge|destroy)(?:_|$)", re.IGNORECASE)
_BARE_VERB: Final = re.compile(r"delete|revoke|remove|purge|destroy", re.IGNORECASE)
_NOT_A_STORE: Final = re.compile(r"client|cache|cancel", re.IGNORECASE)
_STARLETTE_STATUS: Final = re.compile(r"HTTP_(\d{3})_")
_CREDENTIAL: Final = re.compile(r"(?:credential|token|secret|api_?key|oauth|grant)", re.IGNORECASE)
_HTTP_LIBRARIES: Final = frozenset({"httpx", "requests"})
_STATUS_ERRORS: Final = frozenset({"HTTPStatusError", "HTTPError", "RequestException"})
_STATUS_ATTRIBUTES: Final = frozenset({"status_code", "status"})
_SCOPES: Final = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
_BAD_REQUEST: Final = 400
_PERMANENT_STATUSES: Final = frozenset({400, 401, 403})
_OK_MIN: Final = 200
_REDIRECT: Final = 300
_SERVER_ERROR: Final = 500
_TOO_MANY: Final = 429
_CEILING: Final = 600
_ORDERED_ERROR_FLOOR: Final[Mapping[type[ast.cmpop], int]] = {ast.GtE: 300, ast.Gt: 299}
_SWAPPED: Final[Mapping[type[ast.cmpop], type[ast.cmpop]]] = {
    ast.Lt: ast.Gt,
    ast.LtE: ast.GtE,
    ast.Gt: ast.Lt,
    ast.GtE: ast.LtE,
}
_MESSAGE = (
    "This branch runs `{name}` for any error response, so a transient 429 or 5xx can delete a credential that is "
    "still valid. Delete only after a permanent failure such as status 400 with `invalid_grant`, and keep the "
    "credential for other statuses."
)
_REJECTED = """\
import httpx


async def refresh(client: httpx.AsyncClient, store, connection_id: str, payload: dict[str, str]) -> None:
    response = await client.post("https://auth.example.test/token", data=payload)
    if response.is_error:
        await store.delete_credential(connection_id)
"""
_ACCEPTED = """\
import httpx


async def refresh(client: httpx.AsyncClient, store, connection_id: str, payload: dict[str, str]) -> None:
    response = await client.post("https://auth.example.test/token", data=payload)
    if response.is_error:
        if response.status_code == 400 and response.json().get("error") == "invalid_grant":
            await store.delete_credential(connection_id)
"""


@final
class NoCredentialDeleteOnAnyErrorStatus(Rule):
    id = "no-credential-delete-on-any-error-status"
    code = "SARJ661"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Do not delete a stored credential on every error response.",
        rationale=(
            "A token endpoint answers 429 and 5xx during rate limiting and outages. A branch that deletes or revokes "
            "the stored credential for any error status turns a transient blip into a forced reconnect for every "
            "affected user. Only a permanent rejection, such as status 400 with `invalid_grant`, shows the "
            "credential is no longer usable."
        ),
        remediation=(
            "Branch on the status code and error body first: delete on a permanent rejection, and keep the "
            "credential and retry on 429 and 5xx."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks the error branch of an `if` on `is_error` (on any object, with or without an HTTP import), "
                "`not is_success`, `not ok`, or a `status_code`/`status` comparison (`>= 400`, `!= 200`, `>= 500`, "
                "`in (429, 503)`), including the `else` of a success test, `and`/`or` combinations and the code after "
                "an early return, plus an `except` for an httpx or requests status error. Inside it, a call whose "
                "name combines a destructive verb (delete, revoke, remove, purge, destroy) with credential, token, "
                "secret, api key, oauth or grant, or a bare delete verb on a receiver named for one."
            ),
            (
                "The delete is accepted only when it sits under an `==`, `in` or `!=` test (including the guard-clause "
                "form) on status 400, 401, 403 or an `invalid_grant` string. Deletion hidden behind a differently "
                "named helper, `del`, `.pop` or a session delete of a credential object is not followed."
            ),
            "Tests and generated files are excluded.",
        ),
        examples={
            "delete-on-any-error": RuleExample(
                title="The credential is deleted for every error response",
                outcome=ExampleOutcome.MATCH,
                files={"auth/refresh.py": _REJECTED},
                focus_path="auth/refresh.py",
                expected_count=1,
                public=True,
            ),
            "delete-on-permanent-rejection": RuleExample(
                title="The credential is deleted only for a permanent rejection",
                outcome=ExampleOutcome.NO_MATCH,
                files={"auth/refresh.py": _ACCEPTED},
                focus_path="auth/refresh.py",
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
        calls: dict[ast.Call, None] = {}
        roots: list[list[ast.stmt]] = [context.tree.body]
        roots.extend(function.body for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef))
        for body in roots:
            _scan(body, context.imports, calls, error=False, guarded=False)
        ordered = sorted(calls, key=lambda call: (call.lineno, call.col_offset))
        return [
            Diagnostic(
                context.path,
                call.lineno,
                call.col_offset + 1,
                self.code,
                _MESSAGE.format(name=_callee_name(call)),
                severity=Severity.ERROR,
            )
            for call in ordered
            if not context.suppressions.is_suppressed(call.lineno, self.code)
        ]


@dataclass(frozen=True, slots=True)
class _Flow:
    error: bool
    guarded: bool


def _scan(
    statements: Sequence[ast.stmt], imports: ImportIndex, found: dict[ast.Call, None], *, error: bool, guarded: bool
) -> None:
    for statement in statements:
        match statement:
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
                continue
            case ast.If():
                flow = _scan_if(statement, imports, found, error=error, guarded=guarded)
                error, guarded = flow.error, flow.guarded
            case ast.Try() | ast.TryStar():
                _scan_try(statement, imports, found, error=error, guarded=guarded)
            case ast.Match(cases=cases):
                for case in cases:
                    _scan(case.body, imports, found, error=error, guarded=guarded)
            case ast.For() | ast.AsyncFor() | ast.While():
                _scan(statement.body, imports, found, error=error, guarded=guarded)
                _scan(statement.orelse, imports, found, error=error, guarded=guarded)
            case ast.With() | ast.AsyncWith():
                _scan(statement.body, imports, found, error=error, guarded=guarded)
            case _:
                if error and not guarded:
                    found.update(dict.fromkeys(_destructive_calls([statement])))


def _scan_if(
    statement: ast.If, imports: ImportIndex, found: dict[ast.Call, None], *, error: bool, guarded: bool
) -> _Flow:
    polarity = _polarity(statement.test)
    permanent = _permanent(statement.test)
    else_error = error or polarity == "success"
    else_guarded = guarded or permanent == "orelse"
    _scan(
        statement.body,
        imports,
        found,
        error=error or polarity == "error",
        guarded=guarded or permanent == "body",
    )
    _scan(statement.orelse, imports, found, error=else_error, guarded=else_guarded)
    if _terminates(statement.body) and not statement.orelse:
        return _Flow(else_error, else_guarded)
    return _Flow(error, guarded)


def _scan_try(
    statement: ast.Try | ast.TryStar, imports: ImportIndex, found: dict[ast.Call, None], *, error: bool, guarded: bool
) -> None:
    for plain in (statement.body, statement.orelse, statement.finalbody):
        _scan(plain, imports, found, error=error, guarded=guarded)
    for handler in statement.handlers:
        in_error = error or _catches_status_error(handler.type, imports)
        _scan(handler.body, imports, found, error=in_error, guarded=guarded)


def _terminates(body: Sequence[ast.stmt]) -> bool:
    return bool(body) and isinstance(body[-1], (ast.Return, ast.Raise, ast.Continue, ast.Break))


def _flip(value: str | None) -> str | None:
    return {"error": "success", "success": "error", "body": "orelse", "orelse": "body"}.get(value or "")


def _polarity(test: ast.expr) -> str | None:
    match test:
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return _flip(_polarity(operand))
        case ast.Attribute(attr="is_error" | "is_client_error" | "is_server_error"):
            return "error"
        case ast.Attribute(attr="is_success" | "ok"):
            return "success"
        case ast.NamedExpr(value=value):
            return _polarity(value)
        case ast.BoolOp(op=ast.And(), values=values):
            return "error" if any(_polarity(item) == "error" for item in values) else None
        case ast.BoolOp(op=ast.Or(), values=values):
            polarities = [_polarity(item) for item in values]
            if all(item == "error" for item in polarities):
                return "error"
            return "success" if "success" in polarities else None
        case ast.Compare():
            return _compare_polarity(test)
        case _:
            return None


def _compare_polarity(node: ast.Compare) -> str | None:
    if len(node.ops) != 1:
        return None
    left, right, operator = node.left, node.comparators[0], type(node.ops[0])
    if not _status_operand(left) and _status_operand(right) and operator in _SWAPPED:
        left, right, operator = right, left, _SWAPPED[operator]
    numbers = _int_values(right)
    if not _status_operand(left) or not numbers:
        return None
    if operator in _ORDERED_ERROR_FLOOR:
        return "error" if _ORDERED_ERROR_FLOOR[operator] <= numbers[0] < _CEILING else None
    if operator in {ast.Lt, ast.LtE}:
        return "success" if _OK_MIN <= numbers[0] <= _BAD_REQUEST else None
    result = _membership_polarity(numbers)
    return _flip(result) if operator in {ast.NotEq, ast.NotIn} else result


def _membership_polarity(numbers: Sequence[int]) -> _Polarity | None:
    if all(_OK_MIN <= item < _REDIRECT for item in numbers):
        return "success"
    if all(item == _TOO_MANY or _SERVER_ERROR <= item < _CEILING for item in numbers):
        return "error"
    return "success" if all(item in _PERMANENT_STATUSES for item in numbers) else None


def _status_operand(node: ast.expr) -> bool:
    match node:
        case ast.Attribute(attr=name) | ast.Name(id=name):
            return name in _STATUS_ATTRIBUTES
        case _:
            return False


def _int_value(node: ast.expr) -> int | None:
    match node:
        case ast.Constant(value=bool()):
            return None
        case ast.Constant(value=int() as value):
            return value
        case ast.Attribute(attr=name):
            if name in HTTPStatus.__members__:
                return HTTPStatus[name].value
            found = _STARLETTE_STATUS.match(name)
            return int(found.group(1)) if found else None
        case _:
            return None


def _int_values(node: ast.expr) -> list[int] | None:
    elements = node.elts if isinstance(node, (ast.Tuple, ast.List, ast.Set)) else [node]
    values = [_int_value(element) for element in elements]
    return None if any(value is None for value in values) else [value for value in values if value is not None]


def _permanent(test: ast.expr) -> str | None:
    match test:
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return _flip(_permanent(operand))
        case ast.NamedExpr(value=value):
            return _permanent(value)
        case ast.BoolOp(op=ast.And(), values=values):
            return "body" if any(_permanent(item) == "body" for item in values) else None
        case ast.BoolOp(op=ast.Or(), values=values):
            parts = [_permanent(item) for item in values]
            if all(item == "body" for item in parts):
                return "body"
            return "orelse" if "orelse" in parts else None
        case ast.Compare(left=left, ops=[operator], comparators=[right]) if _permanent_operand(
            left
        ) or _permanent_operand(right):
            if isinstance(operator, (ast.Eq, ast.Is, ast.In)):
                return "body"
            return "orelse" if isinstance(operator, (ast.NotEq, ast.IsNot, ast.NotIn)) else None
        case _:
            return None


def _permanent_operand(node: ast.expr) -> bool:
    elements = node.elts if isinstance(node, (ast.Tuple, ast.List, ast.Set)) else [node]
    for element in elements:
        if _int_value(element) in _PERMANENT_STATUSES:
            return True
        if isinstance(element, ast.Constant) and isinstance(element.value, str) and "invalid_grant" in element.value:
            return True
    return False


def _catches_status_error(node: ast.expr | None, imports: ImportIndex) -> bool:
    match node:
        case ast.Tuple(elts=elements):
            return any(_catches_status_error(element, imports) for element in elements)
        case ast.Name() | ast.Attribute():
            if (qualified := imports.resolved_qualified_name(node)) is None:
                return False
            module, _, symbol = qualified.rpartition(".")
            return module.split(".", maxsplit=1)[0] in _HTTP_LIBRARIES and symbol in _STATUS_ERRORS
        case _:
            return False


def _destructive_calls(body: Sequence[ast.stmt]) -> Iterator[ast.Call]:
    for node in _scope_walk(body):
        if not isinstance(node, ast.Call):
            continue
        name = _callee_name(node)
        if not _DESTRUCTIVE.search(name):
            continue
        receiver = _receiver_tail(node.func.value) if isinstance(node.func, ast.Attribute) else ""
        if _CREDENTIAL.search(name) or (
            _BARE_VERB.fullmatch(name) and _CREDENTIAL.search(receiver) and not _NOT_A_STORE.search(receiver)
        ):
            yield node


def _callee_name(call: ast.Call) -> str:
    match call.func:
        case ast.Attribute(attr=name) | ast.Name(id=name):
            return name
        case _:
            return "a delete call"


def _receiver_tail(receiver: ast.expr) -> str:
    match receiver:
        case ast.Attribute(attr=name) | ast.Name(id=name):
            return name
        case ast.Call(func=function):
            return _receiver_tail(function)
        case _:
            return ""


def _scope_walk(statements: Sequence[ast.stmt]) -> Iterator[ast.AST]:
    pending: list[ast.AST] = [item for item in reversed(statements) if not isinstance(item, _SCOPES)]
    while pending:
        node = pending.pop()
        yield node
        pending.extend(reversed([child for child in child_nodes(node) if not isinstance(child, _SCOPES)]))
