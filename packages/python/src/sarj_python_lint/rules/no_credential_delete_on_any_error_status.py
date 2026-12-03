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
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


_DESTRUCTIVE: Final = re.compile(r"(?:^|_)(?:delete|revoke|remove|purge|invalidate|destroy)(?:_|$)", re.IGNORECASE)
_CREDENTIAL: Final = re.compile(r"(?:credential|token|secret|api_?key|oauth|grant)", re.IGNORECASE)
_HTTP_LIBRARIES: Final = frozenset({"httpx", "requests"})
_STATUS_ERRORS: Final = frozenset({"HTTPStatusError", "HTTPError"})
_STATUS_ATTRIBUTES: Final = frozenset({"status_code", "status"})
_SCOPES: Final = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
_BAD_REQUEST: Final = 400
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
        default_level=Severity.WARNING,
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
                "Checks an `if` on `is_error`, `not is_success` or a `status_code`/`status` comparison against 400 "
                "or lower thresholds, and an `except` for an httpx or requests status error. Inside it, a call whose "
                "name combines a destructive verb (delete, revoke, remove, purge, invalidate, destroy) with "
                "credential, token, secret, api key, oauth or grant."
            ),
            (
                "The branch is accepted when its test or body mentions status 400 or an `invalid_grant` string. "
                "Deletion hidden behind a differently named helper is not followed."
            ),
            "Tests and generated files are excluded.",
        ),
        examples=(
            RuleExample(
                example_id="delete-on-any-error",
                title="The credential is deleted for every error response",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("auth/refresh.py", _REJECTED),),
                focus_path=PurePosixPath("auth/refresh.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="delete-on-permanent-rejection",
                title="The credential is deleted only for a permanent rejection",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python("auth/refresh.py", _ACCEPTED),),
                focus_path=PurePosixPath("auth/refresh.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated or is_test_path(context.path):
            return []
        imports = context.imports
        branches: list[ast.If | ast.ExceptHandler] = [
            branch for branch in context.nodes(ast.If) if _error_status_test(branch.test)
        ]
        branches.extend(
            handler for handler in context.nodes(ast.ExceptHandler) if _catches_status_error(handler.type, imports)
        )
        calls: dict[ast.Call, None] = {}
        for owner in branches:
            if not _mentions_permanent_failure(owner, owner.body):
                calls.update(dict.fromkeys(_destructive_calls(owner.body)))
        ordered = sorted(calls, key=lambda call: (call.lineno, call.col_offset))
        return [
            Diagnostic(
                context.path,
                call.lineno,
                call.col_offset + 1,
                self.code,
                _MESSAGE.format(name=_callee_name(call)),
                severity=Severity.WARNING,
            )
            for call in ordered
            if not context.suppressions.is_suppressed(call.lineno, self.code)
        ]


def _error_status_test(test: ast.expr) -> bool:
    match test:
        case (
            ast.Attribute(attr="is_error") | ast.UnaryOp(op=ast.Not(), operand=ast.Attribute(attr="is_success" | "ok"))
        ):
            return True
        case ast.Compare(
            left=ast.Attribute(attr=attribute),
            ops=[ast.GtE() | ast.Gt() as operator],
            comparators=[ast.Constant(value=int() as limit)],
        ) if attribute in _STATUS_ATTRIBUTES:
            return limit <= _BAD_REQUEST if isinstance(operator, ast.GtE) else limit < _BAD_REQUEST
        case _:
            return False


def _catches_status_error(node: ast.expr | None, imports: ImportIndex) -> bool:
    match node:
        case ast.Tuple(elts=elements):
            return any(_catches_status_error(element, imports) for element in elements)
        case ast.Name() | ast.Attribute():
            qualified = imports.resolved_qualified_name(node)
            if qualified is None:
                return False
            module, _, symbol = qualified.rpartition(".")
            return module.split(".", maxsplit=1)[0] in _HTTP_LIBRARIES and symbol in _STATUS_ERRORS
        case _:
            return False


def _mentions_permanent_failure(owner: ast.AST, body: list[ast.stmt]) -> bool:
    roots: list[ast.AST] = [*body]
    if isinstance(owner, ast.If):
        roots.append(owner.test)
    pending = roots
    while pending:
        node = pending.pop()
        if isinstance(node, ast.Compare) and _error_status_test(node):
            continue
        match node:
            case ast.Constant(value=int() as value) if value == _BAD_REQUEST:
                return True
            case ast.Constant(value=str() as text) if "invalid_grant" in text:
                return True
            case ast.Attribute(attr="BAD_REQUEST" | "HTTP_400_BAD_REQUEST"):
                return True
            case _:
                pending.extend(ast.iter_child_nodes(node))
    return False


def _callee_name(call: ast.Call) -> str:
    match call.func:
        case ast.Attribute(attr=name) | ast.Name(id=name):
            return name
        case _:
            return "a delete call"


def _destructive_calls(body: list[ast.stmt]) -> Iterator[ast.Call]:
    for node in _scope_walk(body):
        if not isinstance(node, ast.Call):
            continue
        name = _callee_name(node)
        receiver = node.func.value if isinstance(node.func, ast.Attribute) else None
        if _DESTRUCTIVE.search(name) and (
            _CREDENTIAL.search(name) or (receiver is not None and _CREDENTIAL.search(ast.unparse(receiver)))
        ):
            yield node


def _scope_walk(statements: list[ast.stmt]) -> Iterator[ast.AST]:
    pending: list[ast.AST] = [item for item in reversed(statements) if not isinstance(item, _SCOPES)]
    while pending:
        node = pending.pop()
        yield node
        pending.extend(reversed([child for child in ast.iter_child_nodes(node) if not isinstance(child, _SCOPES)]))
