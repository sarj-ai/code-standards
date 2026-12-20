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
from sarj_python_lint.rules._api_contract import route_functions


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._fastapi import Route


_DELETE_CONTRADICTIONS: Final = frozenset({"create", "add", "update", "edit", "modify", "replace", "upload", "patch"})
_PATCH_CONTRADICTIONS: Final = frozenset({"create", "add", "delete", "remove", "destroy"})
_PUT_CONTRADICTIONS: Final = frozenset({"delete", "remove", "destroy"})
_BAD = (
    "from fastapi import APIRouter\n"
    "router = APIRouter()\n"
    "@router.put('/tickets/create')\n"
    "async def save_ticket() -> None: ...\n"
    "@router.delete('/tickets/{ticket_id}')\n"
    "async def update_ticket(ticket_id: str) -> None: ...\n"
)
_GOOD = (
    "from fastapi import APIRouter\n"
    "router = APIRouter()\n"
    "@router.put('/tickets/{ticket_id}')\n"
    "async def replace_ticket(ticket_id: str) -> None: ...\n"
    "@router.delete('/tickets/{ticket_id}')\n"
    "async def delete_ticket(ticket_id: str) -> None: ...\n"
)


@final
class NoMethodContradictingRoute(Rule):
    id = "no-method-contradicting-route"
    code = "SARJ690"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="A route's path and handler name must not contradict its HTTP method.",
        rationale=(
            "Generated clients and readers take the operation name and path at face value. A PUT path that ends in "
            "`create`, a DELETE handler named `update_*` or a PATCH handler named `delete_*` says one thing and does "
            "another, and the generated client method inherits the wrong name."
        ),
        remediation=(
            "Create with POST on the collection path, replace with PUT on the item path, change part of an item with "
            "PATCH and remove it with DELETE, and name the handler after what the method does."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Only literal paths (including literal `APIRouter(prefix=...)` prefixes for empty or root route paths) "
                "and function names on a FastAPI or APIRouter receiver created in the same file "
                "are checked. POST create segments are covered by `no-create-verb-in-post-path`."
            ),
            (
                "A PUT or DELETE route is reported when the final path segment is exactly `create`. A DELETE handler "
                "is reported when its name starts with create, add, update, edit, modify, replace, upload or patch; "
                "a PATCH handler when it starts with create, add, delete, remove or destroy; a PUT handler when it "
                "starts with delete, remove or destroy. `put`, `post` and `set` are not contradictions "
                "(`put_on_hold`, `post_delete_cleanup`). Names are split on underscores; camel case is not split."
            ),
            "Tests and generated files are excluded.",
        ),
        examples={
            "contradicting-method": RuleExample(
                title="A PUT create path and a DELETE handler that updates",
                outcome=ExampleOutcome.MATCH,
                files={"app/tickets.py": _BAD},
                focus_path="app/tickets.py",
                expected_count=2,
                public=True,
            ),
            "consistent-method": RuleExample(
                title="Handler names and paths agree with their methods",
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
        findings: list[Diagnostic] = []
        for function, routes in route_functions(context):
            first_word = function.name.lstrip("_").split("_", maxsplit=1)[0].lower()
            for route in routes:
                message = _contradiction(route.method, _effective_path(route), first_word)
                if message is None or context.suppressions.is_suppressed(route.decorator.lineno, self.code):
                    continue
                findings.append(_diagnostic(context, route.decorator, self.code, message))
        return findings


def _effective_path(route: Route) -> str | None:
    if route.path is None:
        return None
    if route.path.strip("/"):
        return route.path
    if isinstance(route.inherited_prefix, ast.Constant) and isinstance(route.inherited_prefix.value, str):
        return route.inherited_prefix.value
    return route.path


def _diagnostic(context: PythonFileContext, node: ast.Call, code: str, message: str) -> Diagnostic:
    return Diagnostic(context.path, node.lineno, node.col_offset + 1, code, message, severity=Severity.ERROR)


def _contradiction(method: str, path: str | None, first_word: str) -> str | None:
    last_segment = path.rstrip("/").rsplit("/", 1)[-1].lower() if path is not None else ""
    if method == "put" and last_segment == "create":
        return "A PUT route replaces a known resource. Create with POST on the collection path instead of `/create`."
    if method == "put" and first_word in _PUT_CONTRADICTIONS:
        return f"A PUT route is named `{first_word}_*`, which contradicts replacing the resource. Use DELETE or rename the handler."
    if method == "delete" and last_segment == "create":
        return "A DELETE route removes a resource. Create with POST on the collection path instead of `/create`."
    if method == "delete" and first_word in _DELETE_CONTRADICTIONS:
        return f"A DELETE route is named `{first_word}_*`, which contradicts removing the resource. Rename the handler."
    if method == "patch" and first_word in _PATCH_CONTRADICTIONS:
        return f"A PATCH route is named `{first_word}_*`, which contradicts a partial update. Rename the handler."
    return None
