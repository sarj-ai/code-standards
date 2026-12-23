from __future__ import annotations

import ast
from collections import defaultdict
from http import HTTPStatus
from itertools import chain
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
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_FOLDED: Final[frozenset[int]] = frozenset({HTTPStatus.BAD_REQUEST, HTTPStatus.NOT_FOUND})
_SUCCESS = range(200, 300)
_STATUS_NAMES: Final[Mapping[str, int]] = {
    name: status.value for status in HTTPStatus for name in (status.name, f"HTTP_{status.value}_{status.name}")
}
_STATUS_OWNERS = frozenset({"HTTPStatus", "status", "codes"})
_COLLECTION_CALLS = frozenset({"frozenset", "set", "tuple", "list"})
_MISSING_RECORD_MARKERS = ("404", "notfound", "doesnotexist")
_FAILURE_MARKERS = ("failure", "failed", "reject", "declin", "refus")
_WORD_SEPARATORS = str.maketrans("", "", " _-")
_MESSAGE = (
    "HTTP 400 and 404 share one branch, so a rejected request is handled like a missing record. "
    "Handle 404 alone and raise the 400 as a non-retriable error."
)


@final
class NoFoldedBadRequestNotFound(Rule):
    id = "no-folded-bad-request-not-found"
    code = "SARJ498"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Do not handle HTTP 400 and 404 statuses in one branch.",
        rationale=(
            "A 400 means the request or its configuration is wrong; folding it into the not-found path makes a "
            "misconfiguration log success with an empty result, indistinguishable from a deleted record."
        ),
        remediation="Give 404 its own branch and raise the 400 as a non-retriable client error.",
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Membership tests against a literal collection, equality tests, `or` chains of either on one subject, "
                "and match or-patterns are checked when they name both 400 and 404 as integers or recognized status "
                "constants."
            ),
            (
                "A branch that only assigns or calls, then raises an error, is allowed when it reads the checked status "
                "and nothing in it says 404, not found or does not exist."
            ),
            (
                "A status test that also accepts a 2xx is allowed when the same `and` compares a value with a failure "
                "name such as FAILURE, because the reply, not the status, then says that the request failed."
            ),
            (
                "Statuses held in variables or named constants other than the HTTPStatus, Starlette, httpx and requests "
                "names are not resolved."
            ),
            "Test modules are excluded because parametrized cases list statuses together.",
        ),
        examples={
            "folded-membership": RuleExample(
                title="A 400 is treated as not found",
                outcome=ExampleOutcome.MATCH,
                files={
                    "client/records.py": "def fetch(response):\n"
                    "    if response.status_code in (400, 404):\n"
                    "        return None\n"
                    "    return response.json()\n"
                },
                focus_path="client/records.py",
                expected_count=1,
                public=True,
            ),
            "separate-branches": RuleExample(
                title="Not found and bad request are separate outcomes",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "client/records.py": "def fetch(response):\n"
                    "    if response.status_code == 404:\n"
                    "        return None\n"
                    "    if response.status_code == 400:\n"
                    "        raise ValueError(response.text)\n"
                    "    return response.json()\n"
                },
                focus_path="client/records.py",
                expected_count=0,
                public=True,
            ),
            "rejection-reports-status": RuleExample(
                title="Every rejection raises an error that carries its status",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "client/records.py": "def create(response):\n"
                    "    if response.status_code in (400, 404, 422):\n"
                    '        raise RejectedError(f"Rejected with {response.status_code}")\n'
                    "    return response.json()\n"
                },
                focus_path="client/records.py",
                expected_count=0,
            ),
            "reply-says-failed": RuleExample(
                title="The reply says that the request failed, whatever its status",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "client/records.py": "def declined(reply, status):\n"
                    '    return reply.outcome == "FAILURE" and status in {200, 400, 404, 422}\n'
                },
                focus_path="client/records.py",
                expected_count=0,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.tree is None
            or context.generated
            or is_test_path(context.path)
            or not any(token in context.symbol_source for token in ("400", "BAD_REQUEST", "bad_request"))
        ):
            return []
        patterns = (pattern for match in context.nodes(ast.Match) for pattern in _folded_patterns(match))
        locations = {(node.lineno, node.col_offset + 1) for node in chain(_folded_conditions(context), patterns)}
        return [
            Diagnostic(context.path, line, column, self.code, _MESSAGE, severity=Severity.ERROR)
            for line, column in sorted(locations)
        ]


def _folded_conditions(context: PythonFileContext) -> Iterator[ast.expr]:
    rejected = {
        condition
        for branch in context.nodes(ast.If)
        for condition in _operands(branch.test)
        if (subject := _folded_subject(condition)) and _raises_with_status(branch.body, subject)
    }
    covered = {operand for node in context.nodes(ast.BoolOp) for operand in _covered_operands(node)}
    for node in context.nodes(ast.Compare, ast.BoolOp):
        if node not in rejected and node not in covered and _folded_subject(node) is not None:
            yield node


def _operands(test: ast.expr) -> Iterator[ast.expr]:
    yield test
    if isinstance(test, ast.BoolOp):
        for value in test.values:
            yield from _operands(value)


def _covered_operands(node: ast.BoolOp) -> Iterator[ast.expr]:
    if isinstance(node.op, ast.Or):
        reported = _folded_subject(node)
        yield from (value for value in node.values if _folded_subject(value) == reported)
    elif any(_says_failed(value) for value in node.values):
        yield from (value for value in node.values if _accepts_success(value))


def _says_failed(node: ast.expr) -> bool:
    match node:
        case ast.Compare(ops=[ast.Eq()], comparators=[ast.Constant(value=str(outcome)) | ast.Attribute(attr=outcome)]):
            return _mentions(outcome, _FAILURE_MARKERS) and not _mentions(outcome, _MISSING_RECORD_MARKERS)
        case _:
            return False


def _accepts_success(node: ast.expr) -> bool:
    subject = _folded_subject(node)
    return subject is not None and not _tested_statuses(node)[subject].isdisjoint(_SUCCESS)


def _folded_subject(node: ast.expr) -> str | None:
    return next((subject for subject, statuses in _tested_statuses(node).items() if statuses >= _FOLDED), None)


def _folded_patterns(match: ast.Match) -> Iterator[ast.MatchOr]:
    subject = _subject(match.subject)
    for case in match.cases:
        if not _raises_with_status(case.body, subject):
            for pattern in walk_ast(case.pattern):
                if isinstance(pattern, ast.MatchOr) and _is_folded_pattern(pattern):
                    yield pattern


def _subject(node: ast.expr) -> str:
    return ast.unparse(node.target if isinstance(node, ast.NamedExpr) else node)


def _raises_with_status(body: Sequence[ast.stmt], subject: str) -> bool:
    *setup, last = body
    if (
        not isinstance(last, ast.Raise)
        or last.exc is None
        or not all(isinstance(statement, (ast.Assign, ast.AnnAssign, ast.Expr)) for statement in setup)
        or _mentions("".join(ast.unparse(statement) for statement in body), _MISSING_RECORD_MARKERS)
    ):
        return False
    return any(
        isinstance(node, (ast.Name, ast.Attribute)) and isinstance(node.ctx, ast.Load) and ast.unparse(node) == subject
        for statement in body
        for node in walk_ast(statement)
    )


def _mentions(text: str, markers: Sequence[str]) -> bool:
    words = text.lower().translate(_WORD_SEPARATORS)
    return any(marker in words for marker in markers)


def _tested_statuses(node: ast.expr) -> Mapping[str, set[int | None]]:
    match node:
        case ast.BoolOp(op=ast.Or()):
            tested: defaultdict[str, set[int | None]] = defaultdict(set)
            for value in node.values:
                for subject, statuses in _tested_statuses(value).items():
                    tested[subject] |= statuses
            return tested
        case ast.Compare(ops=[ast.Eq()], comparators=[status]):
            return {_subject(node.left): {_status(status)}}
        case ast.Compare(ops=[ast.In()], comparators=[collection]):
            return {_subject(node.left): {_status(element) for element in _elements(collection)}}
        case _:
            return {}


def _elements(collection: ast.expr) -> Sequence[ast.expr]:
    match collection:
        case ast.Call(func=ast.Name(id=name), args=[argument]) if name in _COLLECTION_CALLS:
            return _elements(argument)
        case ast.Tuple(elts=elements) | ast.List(elts=elements) | ast.Set(elts=elements):
            return elements
        case _:
            return ()


def _is_folded_pattern(node: ast.MatchOr) -> bool:
    statuses = {_status(pattern.value) for pattern in node.patterns if isinstance(pattern, ast.MatchValue)}
    return statuses >= _FOLDED


def _status(node: ast.expr) -> int | None:
    match node:
        case ast.Constant() if type(node.value) is int:
            return node.value
        case ast.Attribute(value=ast.Name(id=owner) | ast.Attribute(attr=owner)) if owner in _STATUS_OWNERS:
            return _STATUS_NAMES.get(node.attr.upper())
        case _:
            pass
    return None
