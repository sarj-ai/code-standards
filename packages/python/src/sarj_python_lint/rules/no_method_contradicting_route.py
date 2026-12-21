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
    from collections.abc import Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._fastapi import Route


_DELETE_CONTRADICTIONS: Final = frozenset({"create", "add", "update", "edit", "modify", "replace", "upload", "patch"})
_PATCH_CONTRADICTIONS: Final = frozenset({"create", "add", "delete", "remove", "destroy"})
_PUT_CONTRADICTIONS: Final = frozenset({"delete", "remove", "destroy"})
_CREATE_PATH_CONTRADICTIONS: Final = frozenset({"delete", "patch", "put"})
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
            "`create` suggests both supplying a resource URI and asking the server to assign one. A DELETE handler "
            "named `update_*` or a PATCH handler named `delete_*` also sends conflicting signals."
        ),
        remediation=(
            "Use POST on the collection for creation with a server-assigned URI and PUT on the item for a "
            "client-selected URI. Use PATCH for partial updates and DELETE for removal. Name the handler after "
            "what it does. When migrating an existing PUT `/create` route, mark that decorator `deprecated=True` "
            "and place it next to the parent path's POST decorator on the same router and handler. Use `''` "
            "at the collection root of a prefixed router and `'/'` at the FastAPI application root."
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
                "A PUT, PATCH or DELETE route is reported when the final path segment is exactly `create`. "
                "A deprecated PUT alias may sit next to the parent path's POST decorator on the same router and "
                "handler. This comparison uses the declared routes and their literal paths. "
                "A DELETE handler "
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
                path = _effective_path(route)
                if _is_deprecated_create_alias(route, routes, function.decorator_list):
                    path = None
                message = _contradiction(route.method, path, first_word)
                if message is None or context.suppressions.is_suppressed(route.decorator.lineno, self.code):
                    continue
                findings.append(_diagnostic(context, route.decorator, self.code, message))
        return findings


def _is_deprecated_create_alias(route: Route, routes: tuple[Route, ...], decorators: Sequence[ast.expr]) -> bool:
    if route.method != "put" or route.path is None:
        return False
    parent, separator, segment = route.path.rstrip("/").rpartition("/")
    deprecated = route.keywords.get("deprecated")
    if (
        not separator
        or segment.lower() != "create"
        or not isinstance(deprecated, ast.Constant)
        or deprecated.value is not True
    ):
        return False
    if not parent and route.receiver_kind == "FastAPI":
        parent = "/"
    position = decorators.index(route.decorator)
    return any(
        candidate.method == "post"
        and candidate.receiver == route.receiver
        and candidate.path == parent
        and abs(decorators.index(candidate.decorator) - position) == 1
        for candidate in routes
    )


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
    if method in _CREATE_PATH_CONTRADICTIONS and last_segment == "create":
        return (
            f"A `{method.upper()}` route ends in `/create`. "
            "To create with a server-assigned URI, use POST on the collection."
        )
    if method == "put" and first_word in _PUT_CONTRADICTIONS:
        return f"A PUT route is named `{first_word}_*`, which contradicts replacing the resource. Use DELETE or rename the handler."
    if method == "delete" and first_word in _DELETE_CONTRADICTIONS:
        return f"A DELETE route is named `{first_word}_*`, which contradicts removing the resource. Rename the handler."
    if method == "patch" and first_word in _PATCH_CONTRADICTIONS:
        return f"A PATCH route is named `{first_word}_*`, which contradicts a partial update. Rename the handler."
    return None
