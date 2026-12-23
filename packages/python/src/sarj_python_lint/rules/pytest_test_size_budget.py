from __future__ import annotations

import ast
from math import prod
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
from sarj_python_lint.rules._ast_index import children as child_nodes, walk as walk_ast
from sarj_python_lint.rules._ast_names import root_name
from sarj_python_lint.rules._docstrings import without_docstring as _without_docstring
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._pytest import collected_tests, collected_unit_tests
from sarj_python_lint.rules._test_assertions import names_verification
from sarj_python_lint.rules._test_composition import call_arguments


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from pydantic import NonNegativeInt

    from sarj_python_lint._file_context import PythonFileContext


_MAX_STATEMENTS = 15
_MAX_EXPLICIT_CASES = 300
_MAX_EXPLICIT_MODULE_CASES = 754
_ASSERTION_ERROR = "builtins.AssertionError"


@final
class PytestTestSizeBudget(Rule):
    id = "pytest-test-size-budget"
    code = "SARJ587"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary=(
            f"Keep collected pytest tests within {_MAX_STATEMENTS} statements, {_MAX_EXPLICIT_CASES} explicit cases per "
            f"test and {_MAX_EXPLICIT_MODULE_CASES} per module, without branches or verifying loops."
        ),
        rationale=(
            "A test should read as one arrangement, one action and its observed outcome. Branches and loops make the "
            "test choose which statements run, so a case can silently assert nothing, and a long body usually checks "
            "several behaviors at once, so a failure no longer names the broken one (xUnit Test Patterns: Conditional "
            "Test Logic and Eager Test; Google's Software Engineering at Google: Don't Put Logic in Tests). "
            "Returning from an AssertionError handler or suppressing AssertionError can turn a failed test into a pass. "
            "Large Cartesian parameter products multiply setup and reporting costs, often repeating equivalent inputs."
        ),
        remediation=(
            "Keep one test per behavior that could break, and add a row to an existing table before adding a test. "
            "Use pytest.mark.parametrize for a table of inputs. When every row shares expensive setup, build it once "
            "and wrap each row in `with subtests.test(...)`. "
            "Let failed outcome assertions propagate to pytest. When raising is the intended outcome, use "
            "pytest.raises around the operation expected to raise. Collect values with a comprehension and move "
            "repeated arrangement or polling into a fixture, factory or tested helper. "
            "For a large case matrix, retain distinct inputs and boundary combinations. Verify behavior and coverage before removing equivalent cases."
        ),
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only default-collected test* functions and methods of Test* classes in test files are checked; fixtures, helpers and conftest.py are not.",
            "Statements are counted in the test's own scope, excluding a docstring; a nested function or class counts as one statement and its body is ignored. A long literal or call counts as one statement.",
            "if, match and try with except or else are reported once per test at the first occurrence.",
            "for, async for and while are reported only when they contain an assert, raise or verification-named call such as pytest.raises; loops that only seed or drive state still count toward the budget.",
            "A for loop is allowed when every verification in it runs inside `with subtests.test(...)` on the test's own subtests parameter, because pytest then reports each row. Later items of the same with statement, such as pytest.raises, are inside the subtest. Calls that build the table being looped over are not verifications.",
            (
                "The assertion-specific warning requires a direct assert after straight-line setup in a default-collected "
                "unit test. It covers a sole return or return None handler without a finalizer, and a final "
                "contextlib.suppress block. AssertionError and suppress must resolve to their standard library definitions."
            ),
            "Other with blocks, try/finally cleanup, comprehensions and conditional expressions are allowed.",
            "Statement and control-flow findings remain advisory. Exceeding the explicit function or module case budget is an error.",
            "The case budgets multiply direct list or tuple argvalues of semantically resolved pytest.mark.parametrize decorators on default-collected unit tests. The module budget sums known counts, including one case for each unparameterized test. Dynamic tables and starred rows abstain individually; runtime fixture expansion is not estimated.",
        ),
        examples={
            "branching-on-a-parameter": RuleExample(
                title="Split or parametrize instead of branching",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/test_guard.py": "import pytest\n\n\n"
                    "@pytest.mark.parametrize('allowed', [True, False])\n"
                    "def test_guard(allowed):\n"
                    "    if allowed:\n"
                    "        assert check('ok')\n"
                    "    else:\n"
                    "        with pytest.raises(ValueError):\n"
                    "            check('bad')\n"
                },
                focus_path="tests/test_guard.py",
                expected_count=1,
                public=True,
            ),
            "loop-hides-later-cases": RuleExample(
                title="The first failing row hides the others",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/test_refusals.py": "def test_refuses_bad_names(client):\n"
                    "    for name in ('', ' '):\n"
                    "        assert client.post(name) == 422\n"
                },
                focus_path="tests/test_refusals.py",
                expected_count=1,
                public=True,
                scenario="shared-setup-table",
            ),
            "subtest-per-row": RuleExample(
                title="Rows share one client and pytest reports each",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "tests/test_refusals.py": "def test_refuses_bad_names(client, subtests):\n"
                    "    for name in ('', ' '):\n"
                    "        with subtests.test(name=name):\n"
                    "            assert client.post(name) == 422\n"
                },
                focus_path="tests/test_refusals.py",
                expected_count=0,
                public=True,
                scenario="shared-setup-table",
            ),
            "one-test-per-outcome": RuleExample(
                title="One straight-line test per outcome",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "tests/test_guard.py": "import pytest\n\n\n"
                    "def test_guard_accepts_ok():\n"
                    "    assert check('ok')\n\n\n"
                    "def test_guard_rejects_bad():\n"
                    "    with pytest.raises(ValueError):\n"
                    "        check('bad')\n"
                },
                focus_path="tests/test_guard.py",
                expected_count=0,
                public=True,
            ),
            "suppressed-assertion": RuleExample(
                title="Let a failed outcome assertion fail the test",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/test_batch.py": "from contextlib import suppress\n\n\n"
                    "def test_settles_one_call():\n"
                    "    with suppress(AssertionError):\n"
                    "        assert settled_calls() == 1\n"
                },
                focus_path="tests/test_batch.py",
                expected_count=1,
                public=True,
                scenario="assertion-failure",
            ),
            "visible-assertion-failure": RuleExample(
                title="Assert the observed result directly",
                outcome=ExampleOutcome.NO_MATCH,
                files={"tests/test_batch.py": "def test_settles_one_call():\n    assert settled_calls() == 1\n"},
                focus_path="tests/test_batch.py",
                expected_count=0,
                public=True,
                scenario="assertion-failure",
            ),
            "case-matrix-over-budget": RuleExample(
                scenario="parameter-case-budget",
                title="Two literal dimensions multiply into 320 cases",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/test_matrix.py": "import pytest\n"
                    f"@pytest.mark.parametrize('x', {list(range(20))!r})\n"
                    f"@pytest.mark.parametrize('y', {list(range(16))!r})\n"
                    "def test_matrix(x, y):\n    assert verify(x, y)\n"
                },
                focus_path="tests/test_matrix.py",
                expected_count=1,
                public=True,
            ),
            "case-matrix-within-budget": RuleExample(
                scenario="parameter-case-budget",
                title="A bounded table keeps the distinct case dimensions",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "tests/test_matrix.py": "import pytest\n"
                    f"@pytest.mark.parametrize('x', {list(range(20))!r})\n"
                    f"@pytest.mark.parametrize('y', {list(range(15))!r})\n"
                    "def test_matrix(x, y):\n    assert verify(x, y)\n"
                },
                focus_path="tests/test_matrix.py",
                expected_count=0,
                public=True,
            ),
            "module-case-budget-exceeded": RuleExample(
                scenario="module-case-budget",
                title="Splitting a matrix between functions still exceeds the module budget",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/test_matrix.py": "import pytest\n"
                    + "".join(
                        f"@pytest.mark.parametrize('x', {list(range(count))!r})\n"
                        f"def test_matrix_{index}(x):\n    assert verify(x)\n"
                        for index, count in enumerate((250, 252, 253))
                    )
                },
                focus_path="tests/test_matrix.py",
                expected_count=1,
                public=False,
            ),
            "over-budget": RuleExample(
                title="Split a test that checks several behaviors",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/test_cart.py": "def test_cart():\n"
                    "    cart = Cart()\n"
                    + "".join(
                        f"    cart.add('item-{index}')\n    assert len(cart) == {index + 1}\n" for index in range(8)
                    )
                },
                focus_path="tests/test_cart.py",
                expected_count=1,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        tree = context.tree
        if tree is None or context.generated or context.path.name == "conftest.py" or not is_test_path(context.path):
            return []
        swallowed = _assertion_suppressors(tree, context)
        diagnostics: list[Diagnostic] = []
        tests = tuple(collected_tests(tree.body))
        diagnostics = self._case_budget_diagnostics(context, tree, tests)
        for test in tests:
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
            branch = next((statement for statement in statements if _branches(statement, test)), None)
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

    def _case_budget_diagnostics(
        self,
        context: PythonFileContext,
        tree: ast.Module,
        tests: Sequence[ast.FunctionDef | ast.AsyncFunctionDef],
    ) -> list[Diagnostic]:
        possible = (
            {test: _possible_explicit_case_count(test) for test in tests}
            if "parametrize" in context.symbol_source
            else dict.fromkeys(tests, 1)
        )
        candidates = {test for test, count in possible.items() if count > _MAX_EXPLICIT_CASES}
        check_module = sum(possible.values()) > _MAX_EXPLICIT_MODULE_CASES
        if not candidates and not check_module:
            return []
        diagnostics: list[Diagnostic] = []
        module_cases = 0
        for test in collected_unit_tests(tree, context.imports):
            if not check_module and test not in candidates:
                continue
            cases = _explicit_case_count(test, context)
            if cases is None:
                continue
            module_cases += cases
            if cases > _MAX_EXPLICIT_CASES:
                diagnostics.append(
                    Diagnostic(
                        path=context.path,
                        line=test.lineno,
                        col=test.col_offset + 1,
                        code=self.code,
                        severity=Severity.ERROR,
                        message=(
                            f"`{test.name}` has {cases} explicit parameter cases; collected tests allow at most "
                            f"{_MAX_EXPLICIT_CASES}. Review equivalent inputs and redundant combinations."
                        ),
                    )
                )
        if check_module and module_cases > _MAX_EXPLICIT_MODULE_CASES:
            diagnostics.append(
                Diagnostic(
                    path=context.path,
                    line=1,
                    col=1,
                    code=self.code,
                    severity=Severity.ERROR,
                    message=(
                        f"This test module has {module_cases} explicit pytest cases; modules allow at most "
                        f"{_MAX_EXPLICIT_MODULE_CASES}. Review redundant cases across functions."
                    ),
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


def _literal_argvalues(decorator: ast.Call) -> ast.List | ast.Tuple | None:
    arguments = call_arguments(decorator, ("argnames", "argvalues", "indirect", "ids", "scope"))
    values = arguments.get("argvalues") if arguments is not None else None
    return values if isinstance(values, (ast.List, ast.Tuple)) else None


def _possible_explicit_case_count(test: ast.FunctionDef | ast.AsyncFunctionDef) -> NonNegativeInt:
    cases = 1
    for decorator in test.decorator_list:
        if not isinstance(decorator, ast.Call) or (values := _literal_argvalues(decorator)) is None:
            continue
        cases *= max(1, len(values.elts))
    return cases


def _explicit_case_count(
    test: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext
) -> NonNegativeInt | None:
    dimensions: list[int] = []
    for decorator in test.decorator_list:
        if (
            not isinstance(decorator, ast.Call)
            or context.imports.resolved_qualified_name(decorator.func) != "pytest.mark.parametrize"
        ):
            continue
        values = _literal_argvalues(decorator)
        if values is None or any(isinstance(row, ast.Starred) for row in values.elts):
            return None
        dimensions.append(len(values.elts))
    return prod(dimensions)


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


def _own_statements(body: Sequence[ast.stmt]) -> Iterator[ast.stmt]:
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


def _branches(statement: ast.stmt, test: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    match statement:
        case ast.If() | ast.Match():
            return True
        case ast.For() if _has_subtests_parameter(test):
            return any(_verifies(node) for node in _outside_subtests(statement))
        case ast.For() | ast.AsyncFor() | ast.While():
            return any(_verifies(node) for node in walk_ast(statement))
        case ast.Try() | ast.TryStar():
            return bool(statement.handlers or statement.orelse)
        case _:
            return False


def _has_subtests_parameter(test: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(argument.arg == "subtests" for argument in (*test.args.args, *test.args.kwonlyargs))


def _outside_subtests(node: ast.AST) -> Iterator[ast.AST]:
    yield node
    match node:
        case ast.With(
            items=[
                ast.withitem(
                    context_expr=ast.Call(func=ast.Attribute(value=ast.Name(id="subtests"), attr="test")) as row
                ),
                *_,
            ]
        ):
            yield from walk_ast(row)
        case ast.For(body=body, orelse=orelse):
            for statement in (*body, *orelse):
                yield from _outside_subtests(statement)
        case _:
            for child in child_nodes(node):
                yield from _outside_subtests(child)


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
