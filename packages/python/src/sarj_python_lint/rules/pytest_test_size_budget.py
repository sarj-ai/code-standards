from __future__ import annotations

import ast
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, final, override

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
from sarj_python_lint.rules._ast_names import root_name
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._pytest import collected_tests, collected_unit_tests
from sarj_python_lint.rules._test_assertions import names_verification


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_MAX_STATEMENTS = 15
_ASSERTION_ERROR = "builtins.AssertionError"


@final
class PytestTestSizeBudget(Rule):
    id = "pytest-test-size-budget"
    code = "SARJ587"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary=f"Keep collected pytest tests within {_MAX_STATEMENTS} statements, without branches or verifying loops.",
        rationale=(
            "A test should read as one arrangement, one action and its observed outcome. Branches and loops make the "
            "test choose which statements run, so a case can silently assert nothing, and a long body usually checks "
            "several behaviors at once, so a failure no longer names the broken one (xUnit Test Patterns: Conditional "
            "Test Logic and Eager Test; Google's Software Engineering at Google: Don't Put Logic in Tests). "
            "Returning from an AssertionError handler or suppressing AssertionError can turn a failed test into a pass."
        ),
        remediation=(
            "Split each branch or behavior into its own test, or use pytest.mark.parametrize for a table of inputs. "
            "Let failed outcome assertions propagate to pytest. When raising is the intended outcome, use "
            "pytest.raises around the operation expected to raise. Collect values with a comprehension and move "
            "repeated arrangement or polling into a fixture, factory or tested helper."
        ),
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only default-collected test* functions and methods of Test* classes in test files are checked; fixtures, helpers and conftest.py are not.",
            "Statements are counted in the test's own scope, excluding a docstring; a nested function or class counts as one statement and its body is ignored. A long literal or call counts as one statement.",
            "if, match and try with except or else are reported once per test at the first occurrence.",
            "for, async for and while are reported only when they contain an assert, raise or verification-named call such as pytest.raises; loops that only seed or drive state still count toward the budget.",
            (
                "The assertion-specific warning requires a direct assert after straight-line setup in a default-collected "
                "unit test. It covers a sole return or return None handler without a finalizer, and a final "
                "contextlib.suppress block. AssertionError and suppress must resolve to their standard library definitions."
            ),
            "Other with blocks, try/finally cleanup, comprehensions and conditional expressions are allowed.",
            "The budget is a review threshold, not a correctness boundary; integration and scenario tests may legitimately exceed it.",
        ),
        examples=(
            RuleExample(
                example_id="branching-on-a-parameter",
                title="Split or parametrize instead of branching",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.python(
                        "tests/test_guard.py",
                        "import pytest\n\n\n"
                        "@pytest.mark.parametrize('allowed', [True, False])\n"
                        "def test_guard(allowed):\n"
                        "    if allowed:\n"
                        "        assert check('ok')\n"
                        "    else:\n"
                        "        with pytest.raises(ValueError):\n"
                        "            check('bad')\n",
                    ),
                ),
                focus_path=PurePosixPath("tests/test_guard.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="one-test-per-outcome",
                title="One straight-line test per outcome",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.python(
                        "tests/test_guard.py",
                        "import pytest\n\n\n"
                        "def test_guard_accepts_ok():\n"
                        "    assert check('ok')\n\n\n"
                        "def test_guard_rejects_bad():\n"
                        "    with pytest.raises(ValueError):\n"
                        "        check('bad')\n",
                    ),
                ),
                focus_path=PurePosixPath("tests/test_guard.py"),
                expected_count=0,
                public=True,
            ),
            RuleExample(
                example_id="suppressed-assertion",
                title="Let a failed outcome assertion fail the test",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.python(
                        "tests/test_batch.py",
                        "from contextlib import suppress\n\n\n"
                        "def test_settles_one_call():\n"
                        "    with suppress(AssertionError):\n"
                        "        assert settled_calls() == 1\n",
                    ),
                ),
                focus_path=PurePosixPath("tests/test_batch.py"),
                expected_count=1,
                public=True,
                scenario="assertion-failure",
            ),
            RuleExample(
                example_id="visible-assertion-failure",
                title="Assert the observed result directly",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.python(
                        "tests/test_batch.py",
                        "def test_settles_one_call():\n    assert settled_calls() == 1\n",
                    ),
                ),
                focus_path=PurePosixPath("tests/test_batch.py"),
                expected_count=0,
                public=True,
                scenario="assertion-failure",
            ),
            RuleExample(
                example_id="over-budget",
                title="Split a test that checks several behaviors",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.python(
                        "tests/test_cart.py",
                        "def test_cart():\n"
                        "    cart = Cart()\n"
                        + "".join(
                            f"    cart.add('item-{index}')\n    assert len(cart) == {index + 1}\n" for index in range(8)
                        ),
                    ),
                ),
                focus_path=PurePosixPath("tests/test_cart.py"),
                expected_count=1,
                public=False,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        tree = context.tree
        if tree is None or context.generated or context.path.name == "conftest.py" or not is_test_path(context.path):
            return []
        swallowed = _assertion_suppressors(tree, context)
        diagnostics: list[Diagnostic] = []
        for test in collected_tests(tree.body):
            statements = list(_own_statements(_without_docstring(test.body)))
            if len(statements) > _MAX_STATEMENTS:
                diagnostics.append(
                    self._diagnostic(
                        context,
                        test,
                        f"`{test.name}` has {len(statements)} statements; collected tests allow at most "
                        f"{_MAX_STATEMENTS}. Split it by behavior or move shared arrangement into fixtures.",
                    )
                )
            if (suppression := swallowed.get(test)) is not None:
                diagnostics.append(
                    self._diagnostic(
                        context,
                        suppression,
                        f"`{test.name}` can pass after its assertion fails. Let AssertionError propagate to pytest. "
                        "Use pytest.raises around the operation only if raising is the intended outcome.",
                    )
                )
                continue
            branch = next((statement for statement in statements if _branches(statement)), None)
            if branch is not None:
                diagnostics.append(
                    self._diagnostic(
                        context,
                        branch,
                        f"`{test.name}` uses `{_keyword(branch)}`; split each branch into its own test, parametrize "
                        "the cases, or use pytest.raises or a comprehension.",
                    )
                )
        return diagnostics

    def _diagnostic(self, context: PythonFileContext, node: ast.stmt, message: str) -> Diagnostic:
        return Diagnostic(
            path=context.path,
            line=node.lineno,
            col=node.col_offset + 1,
            code=self.code,
            severity=Severity.WARNING,
            message=message,
        )


def _without_docstring(body: list[ast.stmt]) -> list[ast.stmt]:
    match body:
        case [ast.Expr(value=ast.Constant(value=str())), *rest]:
            return rest
        case _:
            return body


def _assertion_suppressors(
    tree: ast.Module, context: PythonFileContext
) -> dict[ast.FunctionDef | ast.AsyncFunctionDef, ast.stmt]:
    if not (context.path.name.startswith("test_") or context.path.name.endswith("_test.py")):
        return {}
    candidates = {
        test: statement
        for test in collected_tests(tree.body)
        if (statement := _swallowed_assertion(test.body, context)) is not None
    }
    if not candidates:
        return {}
    return {test: candidates[test] for test in collected_unit_tests(tree, context.imports) if test in candidates}


def _swallowed_assertion(statements: list[ast.stmt], context: PythonFileContext) -> ast.stmt | None:
    step = _first_test_step(_without_docstring(statements))
    match step:
        case ast.Try(
            body=body,
            handlers=[
                ast.ExceptHandler(
                    type=ast.expr() as exception,
                    body=[ast.Return(value=None | ast.Constant(value=None))],
                )
            ],
            finalbody=[],
        ):
            pass
        case ast.With(
            items=[
                ast.withitem(context_expr=ast.Call(func=manager, args=[exception], keywords=[]), optional_vars=None)
            ],
            body=body,
        ) if step is statements[-1] and _imports_from_module(manager, "contextlib.suppress", context):
            pass
        case _:
            return None
    assertion = _first_test_step(body)
    if not isinstance(assertion, ast.Assert) or isinstance(assertion.test, ast.Constant):
        return None
    return step if _catches_assertion_error(exception, context) else None


def _first_test_step(statements: Sequence[ast.stmt]) -> ast.stmt | None:
    return next((statement for statement in statements if not isinstance(statement, ast.Assign | ast.AnnAssign)), None)


def _catches_assertion_error(expression: ast.expr, context: PythonFileContext) -> bool:
    provenance = context.static_resource_provenance
    if provenance.wildcard or provenance.dynamic_namespace:
        return False
    match expression:
        case ast.Name(id="AssertionError" as name) if provenance.builtin_namespace_untouched:
            return all(name not in bindings for bindings in provenance.bindings.values())
        case _:
            return _imports_from_module(expression, _ASSERTION_ERROR, context)


def _imports_from_module(expression: ast.expr, qualified: str, context: PythonFileContext) -> bool:
    if context.module_imports.resolved_qualified_name(expression) != qualified:
        return False
    provenance = context.static_resource_provenance
    root = root_name(expression)
    if root is None or not isinstance(binding := provenance.runtime_binding(root, expression), ast.alias):
        return False
    import_statement = context.parents[binding]
    return (
        context.parents.get(import_statement) is context.tree
        and provenance.runtime_import_name(expression) == qualified
    )


def _own_statements(body: list[ast.stmt]) -> Iterator[ast.stmt]:
    for statement in body:
        yield statement
        match statement:
            case ast.If() | ast.For() | ast.AsyncFor() | ast.While():
                yield from _own_statements([*statement.body, *statement.orelse])
            case ast.With() | ast.AsyncWith():
                yield from _own_statements(statement.body)
            case ast.Try() | ast.TryStar():
                handlers = [nested for handler in statement.handlers for nested in handler.body]
                yield from _own_statements([*statement.body, *handlers, *statement.orelse, *statement.finalbody])
            case ast.Match():
                yield from _own_statements([nested for case in statement.cases for nested in case.body])
            case _:
                pass


def _branches(statement: ast.stmt) -> bool:
    match statement:
        case ast.If() | ast.Match():
            return True
        case ast.For() | ast.AsyncFor() | ast.While():
            return any(_verifies(node) for node in ast.walk(statement))
        case ast.Try() | ast.TryStar():
            return bool(statement.handlers or statement.orelse)
        case _:
            return False


def _verifies(node: ast.AST) -> bool:
    match node:
        case ast.Assert() | ast.Raise():
            return True
        case ast.Call(func=func):
            return names_verification(func)
        case _:
            return False


def _keyword(statement: ast.stmt) -> str:
    match statement:
        case ast.AsyncFor():
            return "async for"
        case ast.Try() | ast.TryStar():
            return "try/except"
        case _:
            return type(statement).__name__.lower()
