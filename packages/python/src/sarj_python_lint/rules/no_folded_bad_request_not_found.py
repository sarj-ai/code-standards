from __future__ import annotations

import ast
from collections import defaultdict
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
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_BAD_REQUEST = 400
_NOT_FOUND = 404
_FOLDED = frozenset({_BAD_REQUEST, _NOT_FOUND})
_STATUS_NAMES: Final[Mapping[str, int]] = {
    "BAD_REQUEST": _BAD_REQUEST,
    "HTTP_400_BAD_REQUEST": _BAD_REQUEST,
    "NOT_FOUND": _NOT_FOUND,
    "HTTP_404_NOT_FOUND": _NOT_FOUND,
}
_STATUS_OWNERS = frozenset({"HTTPStatus", "status", "codes"})
_COLLECTION_CALLS = frozenset({"frozenset", "set", "tuple", "list"})
_MISSING_RECORD_MARKERS = ("404", "notfound", "doesnotexist")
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
                "Membership tests against a literal collection, `or` chains of equality on one subject, and match "
                "or-patterns are checked when they name both 400 and 404 as integers or recognized status constants."
            ),
            (
                "A branch that only assigns or calls, then raises an error, is allowed when it reads the checked status "
                "and nothing in it says 404, not found or does not exist."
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
        rejected = {
            condition
            for branch in context.nodes(ast.If)
            for condition in _operands(branch.test)
            if (subject := _folded_subject(condition)) and _raises_with_status(branch.body, subject)
        }
        conditions = (
            node
            for node in context.nodes(ast.Compare, ast.BoolOp)
            if node not in rejected and _folded_subject(node) is not None
        )
        patterns = (pattern for match in context.nodes(ast.Match) for pattern in _folded_patterns(match))
        locations = {(node.lineno, node.col_offset + 1) for node in chain(conditions, patterns)}
        return [
            Diagnostic(context.path, line, column, self.code, _MESSAGE, severity=Severity.ERROR)
            for line, column in sorted(locations)
        ]


def _operands(test: ast.expr) -> Iterator[ast.expr]:
    yield test
    if isinstance(test, ast.BoolOp):
        for value in test.values:
            yield from _operands(value)


def _folded_subject(node: ast.expr) -> str | None:
    return _folded_membership(node) or _folded_equality_chain(node)


def _folded_patterns(match: ast.Match) -> Iterator[ast.MatchOr]:
    subject = _subject(match.subject)
    for case in match.cases:
        if not _raises_with_status(case.body, subject):
            for pattern in ast.walk(case.pattern):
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
    ):
        return False
    text = "".join(ast.unparse(statement) for statement in body).lower()
    if any(marker in text.translate(_WORD_SEPARATORS) for marker in _MISSING_RECORD_MARKERS):
        return False
    return any(
        isinstance(node, (ast.Name, ast.Attribute)) and isinstance(node.ctx, ast.Load) and ast.unparse(node) == subject
        for statement in body
        for node in ast.walk(statement)
    )


def _folded_membership(node: ast.expr) -> str | None:
    if not isinstance(node, ast.Compare) or len(node.ops) != 1 or not isinstance(node.ops[0], ast.In):
        return None
    collection = node.comparators[0]
    if (
        isinstance(collection, ast.Call)
        and isinstance(collection.func, ast.Name)
        and collection.func.id in _COLLECTION_CALLS
        and len(collection.args) == 1
    ):
        collection = collection.args[0]
    if not isinstance(collection, (ast.Tuple, ast.List, ast.Set)):
        return None
    return _subject(node.left) if {_status(element) for element in collection.elts} >= _FOLDED else None


def _folded_equality_chain(node: ast.expr) -> str | None:
    if not isinstance(node, ast.BoolOp) or not isinstance(node.op, ast.Or):
        return None
    statuses_by_subject: dict[str, set[int | None]] = defaultdict(set)
    for value in node.values:
        if isinstance(value, ast.Compare) and len(value.ops) == 1 and isinstance(value.ops[0], ast.Eq):
            statuses_by_subject[_subject(value.left)].add(_status(value.comparators[0]))
    return next((subject for subject, statuses in statuses_by_subject.items() if statuses >= _FOLDED), None)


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
