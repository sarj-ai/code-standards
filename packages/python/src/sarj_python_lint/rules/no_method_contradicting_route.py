from __future__ import annotations

from pathlib import PurePosixPath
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
from sarj_python_lint.rules._api_contract import route_functions
from sarj_python_lint.rules._route_shapes import final_segment_words


if TYPE_CHECKING:
    import ast

    from sarj_python_lint._file_context import PythonFileContext


_DELETE_CONTRADICTIONS: Final = frozenset(
    {"create", "add", "update", "edit", "modify", "set", "replace", "upload", "put", "post", "patch"}
)
_PATCH_CONTRADICTIONS: Final = frozenset({"create", "add", "delete", "remove", "destroy", "put", "post"})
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
        default_level=Severity.WARNING,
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
                "Only literal paths and function names on a FastAPI or APIRouter receiver created in the same file "
                "are checked. POST create segments are covered by `no-create-verb-in-post-path`."
            ),
            (
                "A PUT route is reported when the final path segment starts with `create`. A DELETE handler is "
                "reported when its name starts with create, add, update, edit, modify, set, replace, upload, put, "
                "post or patch; a PATCH handler when it starts with create, add, delete, remove, destroy, put or post. "
                "Names are split on underscores; camel case is not split."
            ),
            "Tests and generated files are excluded.",
        ),
        examples=(
            RuleExample(
                example_id="contradicting-method",
                title="A PUT create path and a DELETE handler that updates",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("app/tickets.py", _BAD),),
                focus_path=PurePosixPath("app/tickets.py"),
                expected_count=2,
                public=True,
            ),
            RuleExample(
                example_id="consistent-method",
                title="Handler names and paths agree with their methods",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python("app/tickets.py", _GOOD),),
                focus_path=PurePosixPath("app/tickets.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        findings: list[Diagnostic] = []
        for function, routes in route_functions(context):
            first_word = function.name.lstrip("_").split("_", maxsplit=1)[0].lower()
            for route in routes:
                message = _contradiction(route.method, route.path, first_word)
                if message is None or context.suppressions.is_suppressed(route.decorator.lineno, self.code):
                    continue
                findings.append(_diagnostic(context, route.decorator, self.code, message))
        return findings


def _diagnostic(context: PythonFileContext, node: ast.Call, code: str, message: str) -> Diagnostic:
    return Diagnostic(context.path, node.lineno, node.col_offset + 1, code, message, severity=Severity.WARNING)


def _contradiction(method: str, path: str | None, first_word: str) -> str | None:
    if method == "put" and path is not None and (words := final_segment_words(path)) and words[0] == "create":
        return "A PUT route replaces a known resource. Create with POST on the collection path instead of `/create`."
    if method == "delete" and first_word in _DELETE_CONTRADICTIONS:
        return f"A DELETE route is named `{first_word}_*`, which contradicts removing the resource. Rename the handler."
    if method == "patch" and first_word in _PATCH_CONTRADICTIONS:
        return f"A PATCH route is named `{first_word}_*`, which contradicts a partial update. Rename the handler."
    return None
