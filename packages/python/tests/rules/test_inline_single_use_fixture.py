from pathlib import Path

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.inline_single_use_fixture import InlineSingleUseFixture


_FIXTURE = "@pytest.fixture\ndef order():\n    return {'total': 0}\n\n"
_TEST = "def test_total(order):\n    assert order['total'] == 0\n"
_BASE = "import pytest\n\n" + _FIXTURE + _TEST
_CLASS = (
    "import pytest\n\nclass TestOrder:\n    @pytest.fixture\n    def order(self):\n        return {'total': 0}\n\n"
    "    def test_total(self, order):\n        assert order['total'] == 0\n"
)
_MATCH = ExpectedOutcome.MATCH
_FACTORY = (
    "import pytest\n\nclass Order:\n    total = 0\n\n@pytest.fixture\ndef make_order() -> type[Order]:\n    return Order\n\n"
    "def test_total(make_order):\n    assert make_order().total == 0\n"
)
CASES = (
    EvaluationCase("module", Language.PYTHON, _BASE, _MATCH),
    EvaluationCase("called", Language.PYTHON, _BASE.replace("fixture\n", "fixture()\n"), _MATCH),
    EvaluationCase(
        "function-scope", Language.PYTHON, _BASE.replace("fixture\n", "fixture(scope='function')\n"), _MATCH
    ),
    EvaluationCase("not-autouse", Language.PYTHON, _BASE.replace("fixture\n", "fixture(autouse=False)\n"), _MATCH),
    EvaluationCase(
        "direct-import",
        Language.PYTHON,
        _BASE.replace("import pytest", "from pytest import fixture").replace("@pytest.fixture", "@fixture"),
        _MATCH,
    ),
    EvaluationCase("async", Language.PYTHON, _BASE.replace("def order", "async def order"), _MATCH),
    EvaluationCase(
        "docstring-and-two-statements",
        Language.PYTHON,
        _BASE.replace("    return", "    '''An order.'''\n    x = 1\n    return"),
        _MATCH,
    ),
    EvaluationCase("class", Language.PYTHON, _CLASS, _MATCH),
    EvaluationCase("two-tests", Language.PYTHON, _BASE + _TEST.replace("test_total", "test_again")),
    EvaluationCase("class-fixture-module-test", Language.PYTHON, _CLASS + _TEST.replace("test_total", "test_outer")),
    EvaluationCase("unused", Language.PYTHON, _BASE.replace("test_total(order)", "test_total()")),
    EvaluationCase(
        "fixture-dependency", Language.PYTHON, _BASE + "\n@pytest.fixture\ndef paid(order):\n    return 1\n"
    ),
    EvaluationCase(
        "usefixtures", Language.PYTHON, _BASE + "\n@pytest.mark.usefixtures('order')\ndef test_other():\n    pass\n"
    ),
    EvaluationCase("pytestmark", Language.PYTHON, _BASE + "\npytestmark = pytest.mark.usefixtures('order')\n"),
    EvaluationCase(
        "getfixturevalue", Language.PYTHON, _BASE + "\ndef test_other(request):\n    request.getfixturevalue('order')\n"
    ),
    EvaluationCase(
        "parametrize",
        Language.PYTHON,
        _BASE.replace("def test_total", "@pytest.mark.parametrize('order', [{}])\ndef test_total"),
    ),
    EvaluationCase("exported", Language.PYTHON, "__all__ = ['order']\n" + _BASE),
    EvaluationCase("read-outside-test", Language.PYTHON, _BASE + "\nOTHER = order\n"),
    EvaluationCase("redefined", Language.PYTHON, _BASE + "\n" + _FIXTURE),
    EvaluationCase("autouse", Language.PYTHON, _BASE.replace("fixture\n", "fixture(autouse=True)\n")),
    EvaluationCase("params", Language.PYTHON, _BASE.replace("fixture\n", "fixture(params=[1])\n")),
    EvaluationCase("module-scope", Language.PYTHON, _BASE.replace("fixture\n", "fixture(scope='module')\n")),
    EvaluationCase("named", Language.PYTHON, _BASE.replace("fixture\n", "fixture(name='order')\n")),
    EvaluationCase("yield", Language.PYTHON, _BASE.replace("return", "yield")),
    EvaluationCase(
        "four-statements", Language.PYTHON, _BASE.replace("    return", "    a = 1\n    b = 2\n    c = 3\n    return")
    ),
    EvaluationCase(
        "seven-line-body", Language.PYTHON, _BASE.replace("{'total': 0}", "{\n" + "        'total': 0,\n" * 5 + "    }")
    ),
    EvaluationCase("not-a-fixture", Language.PYTHON, _BASE.replace("@pytest.fixture\n", "")),
    EvaluationCase("typed-factory", Language.PYTHON, _FACTORY),
    EvaluationCase(
        "documented-typed-factory",
        Language.PYTHON,
        _FACTORY.replace("    return", "    '''Fresh orders.'''\n    return"),
    ),
    EvaluationCase("attribute-typed-factory", Language.PYTHON, _FACTORY.replace("return Order", "return orders.Order")),
    EvaluationCase("untyped-class-return", Language.PYTHON, _FACTORY.replace(" -> type[Order]", ""), _MATCH),
    EvaluationCase(
        "typed-factory-with-setup", Language.PYTHON, _FACTORY.replace("    return", "    x = 1\n    return"), _MATCH
    ),
    EvaluationCase(
        "typed-instance-return", Language.PYTHON, _FACTORY.replace("return Order", "return Order()"), _MATCH
    ),
)


def test_documented_examples() -> None:
    verify_native_rule(InlineSingleUseFixture, analyze)


@pytest.mark.parametrize("case", CASES, ids=tuple(case.case_id for case in CASES))
def test_labeled_cases(case: EvaluationCase) -> None:
    findings = InlineSingleUseFixture().check(Path("tests/test_orders.py"), case.source)
    assert len(findings) == (1 if case.expected is ExpectedOutcome.MATCH else 0)


def test_reports_the_fixture_definition_as_an_error() -> None:
    [finding] = InlineSingleUseFixture().check(Path("tests/orders_test.py"), _BASE)
    assert (finding.line, finding.col, finding.severity) == (4, 1, Severity.ERROR)


@pytest.mark.parametrize("path", ["tests/conftest.py", "testing/test_orders.py", "tests/orders.py"])
def test_shared_and_non_test_modules_are_outside_scope(path: str) -> None:
    assert InlineSingleUseFixture().check(Path(path), _BASE) == []
