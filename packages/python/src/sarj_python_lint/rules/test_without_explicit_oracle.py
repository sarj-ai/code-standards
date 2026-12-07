from __future__ import annotations

import ast
from itertools import pairwise
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, ClassVar, final, override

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
from sarj_python_lint.rules._pytest import collected_unit_tests, uses_benchmark_fixture
from sarj_python_lint.rules._test_assertions import names_verification, reads_as_verification


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


type _Function = ast.FunctionDef | ast.AsyncFunctionDef

_COMPLETION_QUALIFIERS = frozenset({"before", "immediately", "normally", "without"})


@final
class NoExplicitTestOracle(Rule):
    id = "test-without-explicit-oracle"
    code = "SARJ495"
    enabled_by_default = False
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="A collected test leaves a claimed outcome unobserved.",
        rationale=(
            "An operation can complete successfully while returning the wrong value or dropping data. "
            "A callback that checks the request can still leave the operation's outcome unobserved."
        ),
        remediation=(
            "Observe the claimed return value or retained data. If successful execution is the contract, "
            "name the acceptance behavior the test exercises."
        ),
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "This opt-in advisory is excluded from default Python checks; select it explicitly or use code-standards observe.",
            "Only default-collected test_* functions and methods of undecorated or pytest-marked, constructor-free, base-free Test* classes are inspected.",
            "The test name must claim a returned or retained value and the last statement must ignore the outcome of a directly imported call.",
            "Assertions, explicit raises, verification-named calls, local verification helpers, and called fixture parameters are accepted conservatively.",
            "The rule does not infer outcome contracts from arbitrary prose or external helper implementations.",
        ),
        examples=(
            RuleExample(
                example_id="unobserved-effect",
                title="Observe the returned value",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.python(
                        "tests/test_delivery.py",
                        "from delivery import receipt\n\ndef test_delivery_returns_receipt():\n    receipt('hello')\n",
                    ),
                ),
                focus_path=PurePosixPath("tests/test_delivery.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="validation-acceptance",
                title="Successful validation is the contract",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.python(
                        "tests/test_delivery.py",
                        "from delivery import receipt\n\ndef test_receipt_accepts_unicode():\n    receipt('こんにちは')\n",
                    ),
                ),
                focus_path=PurePosixPath("tests/test_delivery.py"),
                expected_count=0,
            ),
            RuleExample(
                example_id="helper-oracle",
                title="A local helper checks the returned value",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.python(
                        "tests/test_delivery.py",
                        "from delivery import receipt\n\ndef inspect(value):\n    assert value.sent\n\n"
                        "def test_delivery_returns_receipt():\n    inspect(receipt('hello'))\n",
                    ),
                ),
                focus_path=PurePosixPath("tests/test_delivery.py"),
                expected_count=0,
            ),
            RuleExample(
                example_id="fixture-oracle",
                title="A callable fixture checks the returned value",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.python(
                        "tests/test_delivery.py",
                        "from delivery import receipt\n\ndef test_delivery_returns_receipt(check):\n"
                        "    check(receipt('hello'))\n",
                    ),
                ),
                focus_path=PurePosixPath("tests/test_delivery.py"),
                expected_count=0,
            ),
            RuleExample(
                example_id="observed-effect",
                title="The assertion checks the receipt",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.python(
                        "tests/test_delivery.py",
                        "from delivery import receipt\n\ndef test_delivery_returns_receipt():\n"
                        "    result = receipt('hello')\n    assert result.sent\n",
                    ),
                ),
                focus_path=PurePosixPath("tests/test_delivery.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if not is_test_path(context.path) or context.path.name == "conftest.py" or context.generated:
            return []
        tree = context.tree
        if tree is None:
            return []
        tests = [
            function
            for function in collected_unit_tests(tree, context.imports)
            if _ignores_claimed_outcome(function, context.imports) and not uses_benchmark_fixture(function)
        ]
        if not tests:
            return []
        helpers = _oracle_helpers(tree, context.imports)
        return [
            Diagnostic(
                path=context.path,
                line=function.lineno,
                col=function.col_offset + 1,
                code=self.code,
                severity=Severity.WARNING,
                message=f"`{function.name}` leaves the claimed outcome unobserved.",
            )
            for function in tests
            if not _has_oracle(function, helpers, context.imports) and not _calls_fixture(function)
        ]


def _ignores_claimed_outcome(function: _Function, imports: ImportIndex) -> bool:
    words = function.name.split("_")
    if "retains" not in words and not any(
        word == "returns" and following not in _COMPLETION_QUALIFIERS for word, following in pairwise(words)
    ):
        return False
    match function.body[-1]:
        case ast.Expr(value=value) | ast.Assign(targets=[ast.Name()], value=value):
            pass
        case ast.AnnAssign(target=ast.Name(), value=ast.expr() as value):
            pass
        case _:
            return False
    match value:
        case ast.Call(func=ast.Name() as callee) | ast.Await(value=ast.Call(func=ast.Name() as callee)):
            return imports.resolved_qualified_name(callee) is not None
        case _:
            return False


def _scope_nodes(function: _Function) -> Iterator[ast.AST]:
    pending: list[ast.AST] = list(reversed(function.body))
    while pending:
        node = pending.pop()
        yield node
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            pending.extend(reversed(list(ast.iter_child_nodes(node))))


def _has_oracle(function: _Function, helpers: frozenset[str], imports: ImportIndex) -> bool:
    for node in _scope_nodes(function):
        if isinstance(node, (ast.Assert, ast.Raise)):
            return True
        if isinstance(node, ast.Call):
            if names_verification(node.func, helpers):
                return True
            if isinstance(node.func, ast.Attribute) and node.func.attr in helpers:
                return True
            qualified = imports.resolved_qualified_name(node.func)
            if qualified is not None and reads_as_verification(qualified.rsplit(".", 1)[-1]):
                return True
    return False


def _oracle_helpers(tree: ast.Module, imports: ImportIndex) -> frozenset[str]:
    functions = [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
    helpers: frozenset[str] = frozenset()
    while True:
        updated = helpers | frozenset(
            function.name for function in functions if _has_oracle(function, helpers, imports)
        )
        if updated == helpers:
            return helpers
        helpers = updated


def _calls_fixture(function: _Function) -> bool:
    parameters = {
        argument.arg for argument in (*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs)
    }
    return any(
        isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in parameters
        for node in _scope_nodes(function)
    )
