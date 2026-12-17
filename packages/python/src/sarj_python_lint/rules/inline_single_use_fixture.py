from __future__ import annotations

import ast
from collections import Counter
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
from sarj_python_lint.rules._ast_index import walk
from sarj_python_lint.rules._pytest import collected_tests
from sarj_python_lint.rules.pytest_fixture_returns_bare_tuple import fixture_declarations, fixture_yields


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules.pytest_fixture_returns_bare_tuple import FixtureDeclaration


type _Function = ast.FunctionDef | ast.AsyncFunctionDef

_MAX_STATEMENTS = 3
_MAX_BODY_LINES = 6
_DEFAULT_KEYWORDS = frozenset({("autouse", False), ("scope", "function")})
_MESSAGE = "Inline this fixture into its only test; a small function-scoped fixture used once adds indirection."
_TEST = 'def test_empty_order_has_no_total(order):\n    assert order["total"] == 0\n'
_BAD = 'import pytest\n\n\n@pytest.fixture\ndef order():\n    return {"id": 1, "total": 0}\n\n\n' + _TEST
_GOOD = 'def test_empty_order_has_no_total():\n    order = {"id": 1, "total": 0}\n    assert order["total"] == 0\n'


@final
class InlineSingleUseFixture(Rule):
    id = "inline-single-use-fixture"
    code = "SARJ797"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Inline a small function-scoped fixture that only one test uses.",
        rationale=(
            "A fixture that builds a value for exactly one test moves that test's setup away from its assertions "
            "without sharing anything, so a reader has to jump to another definition to understand the case."
        ),
        remediation="Move the fixture body into the test that requests it and delete the fixture.",
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only `test_*.py` and `*_test.py` modules outside `testing/` directories are analyzed; `conftest.py` fixtures are shared and never reported.",
            "Reports module-level or `Test*` class fixtures whose only decorator arguments are `autouse=False` or `scope='function'`, without `yield`, and with at most three statements spanning at most six lines after the `def` line.",
            "A `type[...]` fixture that only returns a class reference, after an optional docstring, is the typed factory seam `prefer-pytest-dependency-fixtures` asks for and is never reported.",
            "Exactly one collected test in the module, in the fixture's class for a class fixture, must request the fixture. A fixture parameter, a `Name` read outside that test, a string literal naming it (as in `usefixtures`, `getfixturevalue`, `parametrize` or `__all__`) or a second definition skips it.",
            "Requests from other modules, plugins and `conftest.py` overrides are not visible.",
        ),
        examples={
            "fixture-used-once": RuleExample(
                title="A fixture builds one test's input",
                outcome=ExampleOutcome.MATCH,
                files={"tests/test_orders.py": _BAD},
                focus_path="tests/test_orders.py",
                expected_count=1,
                public=True,
            ),
            "setup-in-test": RuleExample(
                title="The test builds its own input",
                outcome=ExampleOutcome.NO_MATCH,
                files={"tests/test_orders.py": _GOOD},
                focus_path="tests/test_orders.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        tree = context.tree
        if not _test_module(context.path) or context.generated or tree is None or "fixture" not in context.source:
            return []
        fixtures = list(fixture_declarations(tree))
        definitions = Counter(fixture.name for fixture in fixtures)
        blocked = _string_items(tree) | {name for fixture in fixtures for name in _parameters(fixture.node)}
        reads = Counter(node.id for node in context.nodes(ast.Name))
        requests: dict[str, list[_Function]] = {}
        for test in collected_tests(tree.body):
            for name in _parameters(test):
                requests.setdefault(name, []).append(test)
        return [
            Diagnostic(
                context.path,
                fixture.node.lineno,
                fixture.node.col_offset + 1,
                self.code,
                _MESSAGE,
                severity=Severity.ERROR,
            )
            for fixture in fixtures
            if definitions[fixture.name] == 1
            and fixture.name not in blocked
            and _small_function_fixture(fixture)
            and not _typed_factory(fixture.node)
            and _only_request(fixture, requests.get(fixture.name, []), reads[fixture.name], context)
        ]


def _test_module(path: Path) -> bool:
    name = path.name
    return (name.startswith("test_") or name.endswith("_test.py")) and "testing" not in path.parts[:-1]


def _parameters(function: _Function) -> list[str]:
    args = function.args
    return [arg.arg for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs)]


def _string_items(tree: ast.Module) -> set[str]:
    return {
        item.strip()
        for node in walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
        for item in node.value.split(",")
    }


def _small_function_fixture(fixture: FixtureDeclaration) -> bool:
    match fixture.decorator:
        case ast.Call(args=[_, *_]):
            return False
        case ast.Call(keywords=keywords) if not all(
            isinstance(keyword.value, ast.Constant) and (keyword.arg, keyword.value.value) in _DEFAULT_KEYWORDS
            for keyword in keywords
        ):
            return False
        case _:
            node = fixture.node
            small = (
                len(node.body) <= _MAX_STATEMENTS and (node.end_lineno or node.lineno) - node.lineno <= _MAX_BODY_LINES
            )
            return small and not fixture_yields(node)


def _typed_factory(node: _Function) -> bool:
    match node.returns, node.body:
        case (
            ast.Subscript(value=ast.Name(id="type")),
            [ast.Return(value=ast.Name() | ast.Attribute())]
            | [ast.Expr(value=ast.Constant(value=str())), ast.Return(value=ast.Name() | ast.Attribute())],
        ):
            return True
        case _:
            return False


def _only_request(fixture: FixtureDeclaration, tests: list[_Function], reads: int, context: PythonFileContext) -> bool:
    owner = context.parents.get(fixture.node)
    match tests:
        case [test] if not isinstance(owner, ast.ClassDef) or context.parents.get(test) is owner:
            inside = sum(
                isinstance(node, ast.Name) and node.id == fixture.name
                for statement in test.body
                for node in walk(statement)
            )
            return inside == reads
        case _:
            return False
