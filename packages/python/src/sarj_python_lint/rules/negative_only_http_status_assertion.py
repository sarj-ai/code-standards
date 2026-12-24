from __future__ import annotations

import ast
from http import HTTPStatus
import re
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
from sarj_python_lint.rules._ast_index import children as child_nodes, walk
from sarj_python_lint.rules._ast_names import expression_root
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


_SERVER_ERROR_MIN = 500
_SERVER_ERROR_MAX = 599
_SERVER_ERROR_FAMILY = 5
_STATUS_FAMILY_DIVISOR = 100
_RANGE_COMPARISON_COUNT = 2
_STATUS_CONSTANT_RE = re.compile(r"HTTP_(\d{3})(?:_.+)?")
_HTTP_STATUS_SOURCES = frozenset({"http"})
_HYPOTHESIS_SOURCES = frozenset({"hypothesis"})
_LISTING_STRATEGIES = frozenset({"just", "sampled_from"})
_FRAMEWORK_STATUS_SOURCES = frozenset(
    {
        "fastapi",
        "fastapi.status",
        "rest_framework",
        "rest_framework.status",
        "starlette",
        "starlette.status",
    }
)


def _int(node: ast.expr, imports: ImportIndex) -> int | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, int) and not isinstance(node.value, bool):
        return node.value
    terminal_name = node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else ""
    imported_name = imports.resolved_symbol(node, sources=_FRAMEWORK_STATUS_SOURCES)
    name = imported_name or terminal_name
    if (match := _STATUS_CONSTANT_RE.fullmatch(name)) and (
        imported_name is not None or _is_framework_status_receiver(node, imports)
    ):
        return int(match.group(1))
    if (
        isinstance(node, ast.Attribute)
        and imports.resolves(node.value, sources=_HTTP_STATUS_SOURCES, symbol="HTTPStatus")
        and (member := HTTPStatus.__members__.get(node.attr)) is not None
    ):
        return member.value
    return None


def _is_framework_status_receiver(node: ast.expr, imports: ImportIndex) -> bool:
    return isinstance(node, ast.Attribute) and imports.resolves(
        node.value,
        sources=frozenset({"fastapi", "rest_framework", "starlette"}),
        symbol="status",
    )


def _negative_only(node: ast.expr, imports: ImportIndex) -> bool:
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not) and isinstance(node.operand, ast.Compare):
        return _positive_server_error(node.operand, imports)
    if not isinstance(node, ast.Compare):
        return False
    compare = node
    if len(compare.ops) != 1 or len(compare.comparators) != 1:
        return False
    left = compare.left
    right = compare.comparators[0]
    match compare.ops[0]:
        case ast.NotEq():
            return (
                (_status_code(left) and _server_error(right, imports))
                or (_server_error(left, imports) and _status_code(right))
                or (_status_family(left, imports) and _int(right, imports) == _SERVER_ERROR_FAMILY)
                or (_int(left, imports) == _SERVER_ERROR_FAMILY and _status_family(right, imports))
            )
        case ast.Lt() if _status_code(left):
            return _int(right, imports) == _SERVER_ERROR_MIN
        case ast.LtE() if _status_code(left):
            return _int(right, imports) == _SERVER_ERROR_MIN - 1
        case ast.NotIn() if _status_code(left):
            return _all_server_errors(right, imports)
        case _:
            return False


def _positive_server_error(compare: ast.Compare, imports: ImportIndex) -> bool:
    if len(compare.ops) == 1 and len(compare.comparators) == 1:
        left = compare.left
        right = compare.comparators[0]
        match compare.ops[0]:
            case ast.Eq():
                return (_status_code(left) and _server_error(right, imports)) or (
                    _server_error(left, imports) and _status_code(right)
                )
            case ast.GtE():
                return _status_code(left) and _int(right, imports) == _SERVER_ERROR_MIN
            case ast.Gt():
                return _status_code(left) and _int(right, imports) == _SERVER_ERROR_MIN - 1
            case ast.LtE():
                return _int(left, imports) == _SERVER_ERROR_MIN and _status_code(right)
            case ast.Lt():
                return _int(left, imports) == _SERVER_ERROR_MIN - 1 and _status_code(right)
            case ast.In():
                return _status_code(left) and _all_server_errors(right, imports)
            case _:
                return False
    if len(compare.ops) != _RANGE_COMPARISON_COUNT or len(compare.comparators) != _RANGE_COMPARISON_COUNT:
        return False
    lower, status, upper = compare.left, *compare.comparators
    return (
        _int(lower, imports) == _SERVER_ERROR_MIN
        and _status_code(status)
        and _int(upper, imports) in {_SERVER_ERROR_MAX, _SERVER_ERROR_MAX + 1}
        and isinstance(compare.ops[0], ast.LtE)
        and isinstance(compare.ops[1], (ast.Lt, ast.LtE))
    )


def _status_code(node: ast.expr) -> bool:
    return isinstance(node, ast.Attribute) and node.attr == "status_code"


def _status_family(node: ast.expr, imports: ImportIndex) -> bool:
    return (
        isinstance(node, ast.BinOp)
        and isinstance(node.op, ast.FloorDiv)
        and _status_code(node.left)
        and _int(node.right, imports) == _STATUS_FAMILY_DIVISOR
    )


def _server_error(node: ast.expr, imports: ImportIndex) -> bool:
    value = _int(node, imports)
    return value is not None and _SERVER_ERROR_MIN <= value <= _SERVER_ERROR_MAX


def _all_server_errors(node: ast.expr, imports: ImportIndex) -> bool:
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "range"
        and imports.builtin_is_unshadowed("range")
    ):
        values = [_int(arg, imports) for arg in node.args]
        return values == [_SERVER_ERROR_MIN, _SERVER_ERROR_MAX + 1]
    if not isinstance(node, (ast.Set, ast.List, ast.Tuple)) or not node.elts:
        return False
    values = [_int(elt, imports) for elt in node.elts]
    return all(value is not None and _SERVER_ERROR_MIN <= value <= _SERVER_ERROR_MAX for value in values)


def _has_generated_inputs(test: ast.FunctionDef | ast.AsyncFunctionDef, imports: ImportIndex) -> bool:
    return any(
        isinstance(decorator, ast.Call)
        and imports.resolves(decorator.func, sources=_HYPOTHESIS_SOURCES, symbol="given")
        and not all(map(_lists_literals, _argument_values(decorator)))
        for decorator in test.decorator_list
    )


def _lists_literals(strategy: ast.expr) -> bool:
    return (
        isinstance(strategy, ast.Call)
        and isinstance(strategy.func, (ast.Attribute, ast.Name))
        and (strategy.func.attr if isinstance(strategy.func, ast.Attribute) else strategy.func.id)
        in _LISTING_STRATEGIES
        and all(map(_literal, _argument_values(strategy)))
    )


def _asserts_literal_request(assertion: ast.Assert, test: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    responses = [
        node.value for node in walk(assertion.test) if isinstance(node, ast.Attribute) and _status_code(node)
    ]
    return any(_literal_request(response, test) for response in responses)


def _literal_request(response: ast.expr, test: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    request: ast.expr | None = response
    if isinstance(response, ast.Name):
        request = _only_value(response.id, test)
    if isinstance(request, ast.Await):
        request = request.value
    return (
        isinstance(request, ast.Call)
        and isinstance(request.func, ast.Attribute)
        and (sender := expression_root(request.func.value)) is not None
        and sender not in _generated_names(test)
        and bool(arguments := _argument_values(request))
        and all(map(_literal, arguments))
    )


def _generated_names(test: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    return {
        keyword.arg
        for decorator in test.decorator_list
        if isinstance(decorator, ast.Call)
        for keyword in decorator.keywords
        if keyword.arg is not None
    }


def _only_value(name: str, test: ast.FunctionDef | ast.AsyncFunctionDef) -> ast.expr | None:
    nodes = list(_test_nodes(test))
    stores = sum(isinstance(node, ast.Name) and node.id == name and isinstance(node.ctx, ast.Store) for node in nodes)
    values = [
        node.value
        for node in nodes
        if isinstance(node, (ast.Assign, ast.AnnAssign))
        and any(
            isinstance(target, ast.Name) and target.id == name
            for target in (node.targets if isinstance(node, ast.Assign) else [node.target])
        )
    ]
    return values[0] if stores == 1 and len(values) == 1 else None


def _argument_values(call: ast.Call) -> list[ast.expr]:
    return [*call.args, *(keyword.value for keyword in call.keywords)]


def _literal(node: ast.expr) -> bool:
    try:
        ast.literal_eval(node)
    except ValueError, TypeError, SyntaxError, RecursionError:
        return False
    return True


def _test_nodes(test: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[ast.AST]:
    stack: list[ast.AST] = [*reversed(test.body)]
    while stack:
        node = stack.pop()
        yield node
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        stack.extend(reversed(list(child_nodes(node))))


def _collected_tests(tree: ast.Module) -> Iterator[ast.FunctionDef | ast.AsyncFunctionDef]:
    for statement in tree.body:
        if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)) and statement.name.startswith("test_"):
            yield statement
            continue
        if not isinstance(statement, ast.ClassDef) or not (
            statement.name.startswith("Test")
            or any(
                (isinstance(base, ast.Name) and base.id == "TestCase")
                or (isinstance(base, ast.Attribute) and base.attr == "TestCase")
                for base in statement.bases
            )
        ):
            continue
        yield from (
            child
            for child in statement.body
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and child.name.startswith("test_")
        )


@final
class NegativeOnlyHttpStatusAssertion(Rule):
    id = "negative-only-http-status-assertion"
    code = "SARJ408"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="HTTP test assertion only excludes a server error instead of identifying the intended response.",
        rationale=(
            "Authentication, routing, validation, and domain failures can all replace the intended response while "
            "a negative-only status assertion remains green."
        ),
        remediation=(
            "Assert the intended exact status and the relevant domain payload or side effect. When the explicit "
            "contract is only that a fuzz, chaos, smoke, or crash-regression request avoids a server exception, "
            "suppress SARJ408 on that assertion with a concise reason."
        ),
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only assertions on an attribute named `status_code` in collected Python tests are checked.",
            "Exact status contracts, finite success sets, arbitrary `.status` attributes, and locally suppressed chaos tests are excluded.",
            "Only Python `assert` statements in default test_* collection shapes are analyzed.",
            "In a test decorated with Hypothesis's `@given`, the assertion is reported only when the response comes, directly or through one local assignment, from a client call with arguments that are all literals, or when every strategy is `just` or `sampled_from` over literals. Otherwise the request is generated and the test cannot name its status. Other decorators called `given` and parametrized tests stay checked.",
            "The intended status cannot be inferred safely, so the rule has no autofix.",
        ),
        examples={
            "exact-validation-status": RuleExample(
                title="Assert the intended validation response",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "tests/test_route.py": "def test_invalid_payload(client):\n"
                    "    response = client.post('/items', json={})\n"
                    "    assert response.status_code == 422\n"
                    "    assert response.json()['detail']\n"
                },
                focus_path="tests/test_route.py",
                expected_count=0,
                public=True,
            ),
            "generated-requests": RuleExample(
                scenario="many-inputs",
                title="A property test cannot name the status of a generated request",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "tests/test_route.py": "from hypothesis import given, strategies as st\n\n\n"
                    "@given(body=st.binary())\n"
                    "def test_any_body_is_answered(client, body):\n"
                    "    response = client.post('/items', content=body)\n"
                    "    assert response.status_code < 500\n"
                },
                focus_path="tests/test_route.py",
                expected_count=0,
                public=True,
            ),
            "listed-requests": RuleExample(
                scenario="many-inputs",
                title="A listed request has a status the test can name",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/test_route.py": "import pytest\n\n\n"
                    "@pytest.mark.parametrize('body', [b'', b'{'])\n"
                    "def test_broken_body_is_refused(client, body):\n"
                    "    response = client.post('/items', content=body)\n"
                    "    assert response.status_code < 500\n"
                },
                focus_path="tests/test_route.py",
                expected_count=1,
                public=True,
            ),
            "negative-only-server-status": RuleExample(
                title="Do not accept every non-server-error response",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/test_route.py": "def test_invalid_payload(client):\n    response = client.post('/items', json={})\n    assert response.status_code != 500\n"
                },
                focus_path="tests/test_route.py",
                expected_count=1,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        if not is_test_path(path) or context.generated:
            return []
        tree = context.tree
        if tree is None:
            return []
        imports = context.imports
        findings: list[Diagnostic] = []
        for test in _collected_tests(tree):
            generated = _has_generated_inputs(test, imports)
            findings.extend(
                Diagnostic(
                    path=path,
                    line=node.lineno,
                    col=node.col_offset + 1,
                    code=self.code,
                    severity=Severity.ERROR,
                    message=(
                        "this assertion proves only that the response avoided a server-error outcome. Assert the "
                        "intended status and domain effect, or suppress SARJ408 with a reason when avoiding a server "
                        "exception is itself the regression, smoke, fuzz, or chaos contract."
                    ),
                )
                for node in _test_nodes(test)
                if isinstance(node, ast.Assert)
                and _negative_only(node.test, imports)
                and (not generated or _asserts_literal_request(node, test))
            )
        findings.sort(key=lambda finding: (finding.line, finding.col))
        return findings
