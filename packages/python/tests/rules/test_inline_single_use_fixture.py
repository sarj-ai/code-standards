from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._analysis_session import AnalysisSession
from sarj_python_lint._file_context import PythonFileContext
from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.autofix import fix_paths, fix_source
from sarj_python_lint.rule_base import AutofixPolicy, Diagnostic, Severity
from sarj_python_lint.rules._project_index import ProjectIndexSet
from sarj_python_lint.rules.inline_single_use_fixture import InlineSingleUseFixture


_RULE_ID = "inline-single-use-fixture"
_PATH = Path("tests/test_orders.py")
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


_SERVICES = (
    "from typing import Protocol\n\nclass Port(Protocol):\n    def read(self) -> int: ...\n\n"
    "class Store(Port):\n    def read(self) -> int:\n        return 1\n\n"
    "class Service:\n    def __init__(self, port: Port) -> None:\n        self.port = port\n\n"
    "    def read(self) -> int:\n        return self.port.read()\n"
)
_COLLABORATOR = (
    "import pytest\nfrom app.services import Service, Store\n\n@pytest.fixture\ndef store() -> Store:\n    return Store()\n\n"
    "def test_read(store: Store) -> None:\n    assert Service(store).read() == 1\n"
)
_BORROWED = (
    "import pytest\nfrom app.services import Store\n\n@pytest.fixture\ndef spare(store: Store) -> Store:\n    return Store()\n\n"
    "def test_read(spare: Store) -> None:\n    assert spare.read() == 1\n"
)
_SUBJECT = (
    "import pytest\nfrom app.services import Store\n\n@pytest.fixture\ndef store() -> Store:\n    return Store()\n\n"
    "def test_read(store: Store) -> None:\n    assert store.read() == 1\n"
)


_USES_INVOICE = (
    "import pytest\n\n" + _FIXTURE + "def test_total(order, invoice):\n    assert invoice['total'] == order['total']\n"
)
_INVOICE = "import pytest\n\n@pytest.fixture\ndef invoice(order):\n    return dict(order)\n"
_CHAIN = (
    _INVOICE.replace("def invoice(order)", "def bill(order)")
    + "\n@pytest.fixture\ndef invoice(bill):\n    return bill\n"
)
_PLUGIN = "pytest_plugins = ('tests.shared',)\n"
_READS_INVOICE = "def test_invoice(invoice):\n    assert invoice['total'] == 0\n"
_EXTENDS = _INVOICE.replace("(order)", "(invoice)")
_PLAIN = _INVOICE.replace("(order)", "()", 1).replace("dict(order)", "{'total': 0}")
_HIDING_CLASS = (
    "\nclass TestOther:\n    @pytest.fixture\n    def invoice(self):\n        return {'total': 2}\n\n"
    "    def test_a(self, invoice):\n        assert invoice\n\n    def test_b(self, invoice):\n        assert invoice\n"
)
_AUTOUSE = _INVOICE.replace("fixture\n", "fixture(autouse=True)\n")


@dataclass(frozen=True, slots=True)
class _SharedCase:
    case_id: str
    files: dict[str, str]
    findings: int
    source: str = _USES_INVOICE


SHARED_CASES = (
    _SharedCase("same-folder", {"tests/orders/conftest.py": _INVOICE}, 0),
    _SharedCase("parent-folder", {"tests/conftest.py": _INVOICE}, 0),
    _SharedCase("through-another-fixture", {"tests/conftest.py": _CHAIN}, 0),
    _SharedCase(
        "across-conftests",
        {
            "tests/conftest.py": _CHAIN.split("\n@pytest.fixture\ndef invoice")[0],
            "tests/orders/conftest.py": _INVOICE.replace("order", "bill"),
        },
        0,
    ),
    _SharedCase("autouse", {"tests/conftest.py": _AUTOUSE}, 0, _BASE),
    _SharedCase(
        "usefixtures",
        {"tests/conftest.py": _INVOICE},
        0,
        _BASE.replace("def test_total", "@pytest.mark.usefixtures('invoice')\ndef test_total"),
    ),
    _SharedCase("conftest-also-defines-it", {"tests/conftest.py": _INVOICE + "\n" + _FIXTURE}, 0),
    _SharedCase("plugin", {"tests/__init__.py": "", "tests/shared.py": _INVOICE, "tests/conftest.py": _PLUGIN}, 0),
    _SharedCase(
        "plugin-of-a-plugin",
        {
            "tests/__init__.py": "",
            "tests/bills.py": _INVOICE,
            "tests/shared.py": _PLUGIN.replace("shared", "bills"),
            "tests/conftest.py": _PLUGIN.replace("('tests.shared',)", "'tests.shared'"),
        },
        0,
    ),
    _SharedCase("unregistered-module", {"tests/__init__.py": "", "tests/shared.py": _INVOICE}, 1),
    _SharedCase("read-for-another-test", {"tests/conftest.py": _INVOICE}, 0, _BASE + _READS_INVOICE),
    _SharedCase(
        "nearer-conftest-extends-the-reader", {"tests/conftest.py": _INVOICE, "tests/orders/conftest.py": _EXTENDS}, 0
    ),
    _SharedCase(
        "module-extends-the-reader",
        {"tests/conftest.py": _INVOICE},
        0,
        _USES_INVOICE + "\n" + _EXTENDS.removeprefix("import pytest\n\n"),
    ),
    _SharedCase("another-class-hides-the-reader", {"tests/conftest.py": _INVOICE}, 0, _USES_INVOICE + _HIDING_CLASS),
    _SharedCase(
        "autouse-by-its-outer-definition",
        {
            "tests/conftest.py": _AUTOUSE.replace("(order)", "()").replace("dict(order)", "{}"),
            "tests/orders/conftest.py": _INVOICE,
        },
        0,
        _BASE,
    ),
    _SharedCase(
        "last-plugin-wins",
        {
            "tests/__init__.py": "",
            "tests/first.py": _PLAIN,
            "tests/second.py": _INVOICE,
            "tests/conftest.py": "pytest_plugins = 'tests.first,tests.second'\n",
        },
        0,
    ),
    _SharedCase(
        "getfixturevalue",
        {"tests/conftest.py": _INVOICE},
        0,
        _BASE + "def test_lookup(request):\n    request.getfixturevalue('invoice')\n",
    ),
    _SharedCase(
        "imported-by-conftest",
        {
            "tests/__init__.py": "",
            "tests/shared.py": _INVOICE,
            "tests/conftest.py": "from tests.shared import invoice\n",
        },
        0,
    ),
    _SharedCase(
        "imported-by-the-module",
        {"tests/__init__.py": "", "tests/shared.py": _INVOICE},
        0,
        "from tests.shared import invoice\n" + _USES_INVOICE,
    ),
    _SharedCase(
        "name-in-an-unrelated-string",
        {"tests/conftest.py": _INVOICE},
        1,
        _BASE.replace("'total': 0", "'total': 0, 'kind': 'invoice'"),
    ),
    _SharedCase(
        "reader-replaced-by-parametrize",
        {"tests/conftest.py": _INVOICE},
        1,
        _USES_INVOICE.replace("def test_total", "@pytest.mark.parametrize('invoice', [{'total': 0}])\ndef test_total"),
    ),
    _SharedCase(
        "reader-parametrized-indirectly",
        {"tests/conftest.py": _INVOICE},
        0,
        _USES_INVOICE.replace(
            "def test_total", "@pytest.mark.parametrize('invoice', [1], indirect=True)\ndef test_total"
        ),
    ),
    _SharedCase(
        "defaulted-parameter-is-not-injected", {"tests/conftest.py": _INVOICE.replace("(order)", "(order=())", 1)}, 1
    ),
    _SharedCase(
        "first-plugin-is-hidden",
        {
            "tests/__init__.py": "",
            "tests/first.py": _INVOICE,
            "tests/second.py": _PLAIN,
            "tests/conftest.py": "pytest_plugins = ['tests.first', 'tests.second']\n",
        },
        1,
    ),
    _SharedCase(
        "switches-an-autouse-fixture-off",
        {"tests/conftest.py": "import pytest\n\n" + _FIXTURE.replace("fixture\n", "fixture(autouse=True)\n")},
        0,
        _BASE,
    ),
    _SharedCase(
        "re-exported-by-a-package",
        {
            "tests/__init__.py": "",
            "tests/shared/__init__.py": "from .bills import invoice\n",
            "tests/shared/bills.py": _INVOICE,
            "tests/conftest.py": "from tests.shared import invoice\n",
        },
        0,
    ),
    _SharedCase(
        "imported-under-another-name",
        {
            "tests/__init__.py": "",
            "tests/shared.py": _INVOICE,
            "tests/conftest.py": "from tests.shared import invoice as bill\n",
        },
        0,
        _USES_INVOICE.replace("invoice", "bill"),
    ),
    _SharedCase("other-folder", {"tests/billing/conftest.py": _INVOICE}, 1),
    _SharedCase("unused-by-the-test", {"tests/conftest.py": _INVOICE}, 1, _BASE),
    _SharedCase("only-defined-in-conftest", {"tests/conftest.py": "import pytest\n\n" + _FIXTURE}, 1),
    _SharedCase("other-input", {"tests/conftest.py": _INVOICE.replace("order", "customer")}, 1),
    _SharedCase(
        "hidden-by-a-nearer-conftest",
        {
            "tests/conftest.py": _INVOICE,
            "tests/orders/conftest.py": _INVOICE.replace("(order)", "()").replace("dict(order)", "{'total': 0}"),
        },
        1,
    ),
    _SharedCase("not-a-fixture", {"tests/conftest.py": _INVOICE.replace("@pytest.fixture\n", "")}, 1),
    _SharedCase("parent-extends-the-name", {"tests/conftest.py": _INVOICE.replace("def invoice", "def order")}, 1),
)


@dataclass(frozen=True, slots=True)
class _AutofixCase:
    case_id: str
    source: str
    expected: str


@dataclass(frozen=True, slots=True)
class _BailoutCase:
    case_id: str
    source: str


AUTOFIX_CASES = (
    _AutofixCase(
        "public-example",
        (
            "import pytest\n\n\n"
            "@pytest.fixture\n"
            "def order():\n"
            '    return {"id": 1, "total": 0}\n\n\n'
            "def test_empty_order_has_no_total(order):\n"
            '    assert order["total"] == 0\n'
        ),
        'def test_empty_order_has_no_total():\n    order = {"id": 1, "total": 0}\n    assert order["total"] == 0\n',
    ),
    _AutofixCase(
        "annotated-param",
        (
            "import pytest\n\n\n"
            "@pytest.fixture\n"
            "def order() -> dict[str, int]:\n"
            '    return {"total": 0}\n\n\n'
            "def test_total(order: dict[str, int]) -> None:\n"
            '    assert order["total"] == 0\n'
        ),
        'def test_total() -> None:\n    order: dict[str, int] = {"total": 0}\n    assert order["total"] == 0\n',
    ),
    _AutofixCase(
        "test-docstring",
        (
            "import pytest\n\n\n"
            "@pytest.fixture\n"
            "def order():\n"
            '    return {"total": 0}\n\n\n'
            "def test_total(order):\n"
            '    """Verify empty total."""\n'
            '    assert order["total"] == 0\n'
        ),
        (
            "def test_total():\n"
            '    """Verify empty total."""\n'
            '    order = {"total": 0}\n'
            '    assert order["total"] == 0\n'
        ),
    ),
    _AutofixCase(
        "direct-fixture-import",
        (
            "from pytest import fixture\n\n\n"
            "@fixture(scope='function', autouse=False)\n"
            "def order():\n"
            '    return {"total": 0}\n\n\n'
            "def test_total(order):\n"
            '    assert order["total"] == 0\n'
        ),
        'def test_total():\n    order = {"total": 0}\n    assert order["total"] == 0\n',
    ),
    _AutofixCase(
        "keeps-used-pytest-import",
        (
            "import pytest\n\n\n"
            "@pytest.fixture\n"
            "def order():\n"
            '    return {"total": 0}\n\n\n'
            "def test_total(order):\n"
            '    assert order["total"] == 0\n\n\n'
            "def test_error():\n"
            "    with pytest.raises(ValueError):\n"
            "        raise ValueError\n"
        ),
        (
            "import pytest\n\n\n"
            "def test_total():\n"
            '    order = {"total": 0}\n'
            '    assert order["total"] == 0\n\n\n'
            "def test_error():\n"
            "    with pytest.raises(ValueError):\n"
            "        raise ValueError\n"
        ),
    ),
    _AutofixCase(
        "keeps-preceding-import",
        (
            "from decimal import Decimal\n"
            "import pytest\n\n\n"
            "@pytest.fixture\n"
            "def total():\n"
            '    return Decimal("0")\n\n\n'
            "def test_total(total):\n"
            "    assert total == 0\n"
        ),
        'from decimal import Decimal\n\n\ndef test_total():\n    total = Decimal("0")\n    assert total == 0\n',
    ),
    _AutofixCase(
        "fixture-after-test-at-eof",
        (
            "import pytest\n\n\n"
            "def test_total(order):\n"
            '    assert order["total"] == 0\n\n\n'
            "@pytest.fixture\n"
            "def order():\n"
            '    return {"total": 0}\n'
        ),
        'def test_total():\n    order = {"total": 0}\n    assert order["total"] == 0\n',
    ),
    _AutofixCase(
        "multiline-parenthesized-return-and-signature",
        (
            "import pytest\n\n\n"
            "@pytest.fixture\n"
            "def total():\n"
            "    return (\n"
            "        1\n"
            "        + 2\n"
            "    )\n\n\n"
            "def test_total(\n"
            "    total: int,\n"
            ") -> None:\n"
            "    assert total == 3\n"
        ),
        ("def test_total() -> None:\n    total: int = (\n        1\n        + 2\n    )\n    assert total == 3\n"),
    ),
    _AutofixCase(
        "crlf-line-endings",
        (
            "import pytest\r\n\r\n\r\n"
            "@pytest.fixture\r\n"
            "def order():\r\n"
            '    return {"total": 0}\r\n\r\n\r\n'
            "def test_total(order):\r\n"
            '    assert order["total"] == 0\r\n'
        ),
        'def test_total():\r\n    order = {"total": 0}\r\n    assert order["total"] == 0\r\n',
    ),
    _AutofixCase(
        "unicode-names-and-values",
        (
            "import pytest\n\n\n"
            "@pytest.fixture\n"
            "def order():\n"
            '    return {"currency": "€", "city": "Café"}\n\n\n'
            "def test_café_currency(order):\n"
            '    assert order["currency"] == "€"\n'
        ),
        (
            "def test_café_currency():\n"
            '    order = {"currency": "€", "city": "Café"}\n'
            '    assert order["currency"] == "€"\n'
        ),
    ),
    _AutofixCase(
        "multiple-findings-remove-shared-import",
        (
            "import pytest\n\n\n"
            "@pytest.fixture\n"
            "def order():\n"
            '    return {"total": 0}\n\n\n'
            "@pytest.fixture\n"
            "def customer():\n"
            '    return {"name": "acme"}\n\n\n'
            "def test_order(order):\n"
            '    assert order["total"] == 0\n\n\n'
            "def test_customer(customer):\n"
            '    assert customer["name"] == "acme"\n'
        ),
        (
            "def test_order():\n"
            '    order = {"total": 0}\n'
            '    assert order["total"] == 0\n\n\n'
            "def test_customer():\n"
            '    customer = {"name": "acme"}\n'
            '    assert customer["name"] == "acme"\n'
        ),
    ),
    _AutofixCase(
        "comprehension-local-not-shadowed",
        (
            "import pytest\n\n\n"
            "@pytest.fixture\n"
            "def totals():\n"
            "    return [item * 2 for item in range(3)]\n\n\n"
            "def test_totals(totals):\n"
            "    item = 99\n"
            "    assert totals == [0, 2, 4] and item == 99\n"
        ),
        (
            "def test_totals():\n"
            "    totals = [item * 2 for item in range(3)]\n"
            "    item = 99\n"
            "    assert totals == [0, 2, 4] and item == 99\n"
        ),
    ),
    _AutofixCase(
        "multi-alias-import-kept-when-still-used",
        (
            "import os, pytest\n\n\n"
            "@pytest.fixture\n"
            "def order():\n"
            '    return {"sep": os.sep}\n\n\n'
            "def test_order(order):\n"
            '    assert order["sep"] == os.sep\n\n\n'
            "def test_error():\n"
            "    with pytest.raises(ValueError):\n"
            "        raise ValueError\n"
        ),
        (
            "import os, pytest\n\n\n"
            "def test_order():\n"
            '    order = {"sep": os.sep}\n'
            '    assert order["sep"] == os.sep\n\n\n'
            "def test_error():\n"
            "    with pytest.raises(ValueError):\n"
            "        raise ValueError\n"
        ),
    ),
)

BAILOUT_CASES = (
    _BailoutCase("async-fixture", _BASE.replace("def order", "async def order")),
    _BailoutCase("fixture-with-param", _BASE.replace("def order():", "def order(tmp_path):")),
    _BailoutCase("class-fixture", _CLASS),
    _BailoutCase(
        "multiple-fixture-decorators",
        "def wrap(fn):\n    return fn\n\n" + _BASE.replace("@pytest.fixture\n", "@wrap\n@pytest.fixture\n"),
    ),
    _BailoutCase("fixture-docstring", _BASE.replace("    return", '    """An order."""\n    return')),
    _BailoutCase("fixture-multiple-statements", _BASE.replace("    return", "    base = 0\n    return")),
    _BailoutCase("fixture-bare-return", _BASE.replace("return {'total': 0}", "return")),
    _BailoutCase("fixture-walrus", _BASE.replace("{'total': 0}", "{'total': (base := 0)}")),
    _BailoutCase("async-test", _BASE.replace("def test_total", "async def test_total")),
    _BailoutCase("decorated-test", _BASE.replace("def test_total", "@pytest.mark.slow\ndef test_total")),
    _BailoutCase("test-multiple-params", _BASE.replace("def test_total(order):", "def test_total(order, tmp_path):")),
    _BailoutCase("test-default-param", _BASE.replace("def test_total(order):", "def test_total(order=None):")),
    _BailoutCase("test-varargs", _BASE.replace("def test_total(order):", "def test_total(order, *args):")),
    _BailoutCase("test-kwargs", _BASE.replace("def test_total(order):", "def test_total(order, **kwargs):")),
    _BailoutCase(
        "module-has-autouse-fixture",
        _BASE + "\n@pytest.fixture(autouse=True)\ndef reset_state():\n    return None\n",
    ),
    _BailoutCase(
        "shadowed-free-name",
        (
            "import pytest\n\n"
            "DEFAULT_TOTAL = 0\n\n"
            "@pytest.fixture\n"
            "def order():\n"
            '    return {"total": DEFAULT_TOTAL}\n\n'
            "def test_total(order):\n"
            '    assert order["total"] == 0\n'
            "    DEFAULT_TOTAL = 99\n"
            "    assert DEFAULT_TOTAL == 99\n"
        ),
    ),
    _BailoutCase(
        "test-name-referenced-elsewhere",
        _BASE + "\ndef test_wrapper():\n    test_total({'total': 0})\n",
    ),
    _BailoutCase("comment-on-fixture-decorator", _BASE.replace("@pytest.fixture\n", "@pytest.fixture  # local\n")),
    _BailoutCase(
        "comment-on-fixture-return", _BASE.replace("return {'total': 0}\n", "return {'total': 0}  # default\n")
    ),
    _BailoutCase(
        "comment-on-test-signature", _BASE.replace("def test_total(order):\n", "def test_total(order):  # check\n")
    ),
    _BailoutCase(
        "comment-on-first-test-line",
        _BASE.replace("assert order['total'] == 0\n", "assert order['total'] == 0  # expected\n"),
    ),
    _BailoutCase("wildcard-import", "from helpers import *\n" + _BASE),
    _BailoutCase("dynamic-namespace", _BASE + "\ndef test_env():\n    assert globals()\n"),
    _BailoutCase(
        "multi-alias-import-unused",
        _BASE.replace("import pytest\n", "import os, pytest\n") + "\nVALUE = os.sep\n",
    ),
    _BailoutCase(
        "from-multi-alias-import-unused",
        (
            "from pytest import fixture, raises\n\n"
            "@fixture\n"
            "def order():\n"
            '    return {"total": 0}\n\n'
            "def test_total(order):\n"
            '    assert order["total"] == 0\n\n'
            "def test_err():\n"
            "    with raises(ValueError):\n"
            "        raise ValueError\n"
        ),
    ),
    _BailoutCase(
        "orphaned-return-annotation-import",
        (
            "import pytest\n"
            "from typing import Any\n\n"
            "@pytest.fixture\n"
            "def order() -> Any:\n"
            '    return {"total": 0}\n\n'
            "def test_total(order):\n"
            '    assert order["total"] == 0\n'
        ),
    ),
)


def _applied(source: str, finding: Diagnostic) -> str:
    return apply_fixes(source, [replace(fix, safety=AutofixPolicy.SAFE) for fix in finding.fixes])


def _all_applied(source: str) -> str:
    while findings := InlineSingleUseFixture().check(_PATH, source):
        assert {fix.safety for fix in findings[0].fixes} == {AutofixPolicy.SUGGESTION}
        source = _applied(source, findings[0])
    return source


def test_documented_examples() -> None:
    verify_native_rule(InlineSingleUseFixture, analyze)


@pytest.mark.parametrize("case", CASES, ids=tuple(case.case_id for case in CASES))
def test_labeled_cases(case: EvaluationCase) -> None:
    findings = InlineSingleUseFixture().check(_PATH, case.source)
    assert len(findings) == (1 if case.expected is ExpectedOutcome.MATCH else 0)


def test_reports_the_fixture_definition_as_an_error() -> None:
    [finding] = InlineSingleUseFixture().check(Path("tests/orders_test.py"), _BASE)
    assert (finding.line, finding.col, finding.severity) == (4, 1, Severity.ERROR)


@pytest.mark.parametrize("path", ["tests/conftest.py", "testing/test_orders.py", "tests/orders.py"])
def test_shared_and_non_test_modules_are_outside_scope(path: str) -> None:
    assert InlineSingleUseFixture().check(Path(path), _BASE) == []


@pytest.mark.parametrize("case", SHARED_CASES, ids=tuple(case.case_id for case in SHARED_CASES))
def test_a_fixture_that_a_shared_fixture_reads_stays(case: _SharedCase, tmp_path: Path) -> None:
    path = tmp_path / "tests" / "orders" / "test_orders.py"
    sources = {path: case.source, **{tmp_path / name: source for name, source in case.files.items()}}
    for target, source in sources.items():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source, encoding="utf-8")
    (tmp_path / "pyproject.toml").touch()
    session = AnalysisSession()
    session.project = ProjectIndexSet.build([path], {path: case.source})
    findings = InlineSingleUseFixture().check_context(PythonFileContext(path, case.source, session=session))
    assert len(findings) == case.findings


@pytest.mark.parametrize(("conftest", "found"), [(_AUTOUSE, 0), (_AUTOUSE.replace("order", "customer"), 1)])
def test_one_file_runs_read_the_conftest_on_disk(tmp_path: Path, conftest: str, found: int) -> None:
    path = tmp_path / "test_orders.py"
    path.write_text(_BASE, encoding="utf-8")
    (tmp_path / "conftest.py").write_text(conftest, encoding="utf-8")
    (tmp_path / "pyproject.toml").touch()
    assert len(InlineSingleUseFixture().check(path, _BASE)) == found
    assert fix_paths([path], rule_ids=[_RULE_ID]) == 0


@pytest.mark.parametrize("case", AUTOFIX_CASES, ids=tuple(case.case_id for case in AUTOFIX_CASES))
def test_suggests_but_never_applies_the_supported_edits(case: _AutofixCase) -> None:
    assert _all_applied(case.source) == case.expected
    assert fix_source(_PATH, case.source, rule_ids=[_RULE_ID]) == case.source


@pytest.mark.parametrize("case", BAILOUT_CASES, ids=tuple(case.case_id for case in BAILOUT_CASES))
def test_safe_autofix_bails_out_on_guarded_cases(case: _BailoutCase) -> None:
    findings = InlineSingleUseFixture().check(_PATH, case.source)
    assert len(findings) == 1
    assert findings[0].fixes == ()
    assert fix_source(_PATH, case.source, rule_ids=[_RULE_ID]) == case.source


def test_suppression_prevents_autofix() -> None:
    source = _BASE.replace("def order():", "def order():  # sarj-noqa: SARJ797")
    assert fix_source(_PATH, source, rule_ids=[_RULE_ID]) == source


def test_physical_line_unicode_separators_preserved() -> None:
    source = 'SENTINEL = "before\\u2028after"\n'.replace("\\u2028", "\u2028") + _BASE
    [finding] = InlineSingleUseFixture().check(_PATH, source)
    assert len(finding.fixes) == 1
    fixed = _applied(source, finding)
    assert 'SENTINEL = "before\u2028after"\n' in fixed
    assert InlineSingleUseFixture().check(_PATH, fixed) == []


def test_project_cross_unit_fixture_import_bails_out(tmp_path: Path) -> None:
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    orders_path = tests_dir / "test_orders.py"
    other_path = tests_dir / "test_billing.py"
    other_source = "from tests.test_orders import order\n"
    orders_path.write_text(_BASE, encoding="utf-8")
    other_path.write_text(other_source, encoding="utf-8")
    project = ProjectIndexSet.build([orders_path, other_path], {orders_path: _BASE, other_path: other_source})
    session = AnalysisSession()
    session.project = project
    [finding] = InlineSingleUseFixture().check_context(PythonFileContext(orders_path, _BASE, session=session))
    assert finding.fixes == ()


def test_project_without_cross_unit_import_still_fixes(tmp_path: Path) -> None:
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    orders_path = tests_dir / "test_orders.py"
    other_path = tests_dir / "test_billing.py"
    other_source = "def test_other():\n    assert True\n"
    orders_path.write_text(_BASE, encoding="utf-8")
    other_path.write_text(other_source, encoding="utf-8")
    project = ProjectIndexSet.build([orders_path, other_path], {orders_path: _BASE, other_path: other_source})
    session = AnalysisSession()
    session.project = project
    [finding] = InlineSingleUseFixture().check_context(PythonFileContext(orders_path, _BASE, session=session))
    assert len(finding.fixes) == 1


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(_COLLABORATOR, 0, id="collaborator"),
        pytest.param(_BORROWED, 0, id="variant-of-a-borrowed-fixture"),
        pytest.param(
            _BORROWED.replace(
                "    return Store()", "    def create() -> Store:\n        return Store()\n\n    return create"
            ),
            0,
            id="local-factory",
        ),
        pytest.param(_BORROWED.replace("return Store()", "return lambda: Store()"), 0, id="lambda-factory"),
        pytest.param(
            _BORROWED.replace("(spare: Store)", "(*, spare: Store, x: int = 1)"), 0, id="keyword-only-request"
        ),
        pytest.param(
            _COLLABORATOR.replace("    return Store()", "    with open('x'):\n        return Service(Store())"),
            0,
            id="return-inside-a-block",
        ),
        pytest.param(_SUBJECT, 1, id="subject"),
        pytest.param(
            "import pytest\nfrom app.services import Store\n\n@pytest.fixture\ndef test_value() -> int:\n"
            "    return Store().read()\n\ndef test_read(test_value: int) -> None:\n    assert test_value == 1\n",
            1,
            id="fixture-named-like-a-test",
        ),
        pytest.param(_COLLABORATOR + "X = 0x" + "f" * 3600 + "\n", 1, id="too-long-to-preview"),
        pytest.param(_COLLABORATOR + "X = " + " + ".join(["1"] * 450) + "\n", 1, id="too-deep-to-preview"),
    ],
)
def test_collaborators_stay_in_fixtures(tmp_path: Path, source: str, expected: int) -> None:
    services = tmp_path / "app" / "services.py"
    services.parent.mkdir()
    services.write_text(_SERVICES, encoding="utf-8")
    services.with_name("__init__.py").touch()
    target = tmp_path / "test_services.py"
    target.write_text(source, encoding="utf-8")
    assert len(analyze([_RULE_ID], [target, services])) == expected


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_COLLABORATOR, id="imported"),
        pytest.param(_COLLABORATOR.replace("Service, Store", "Service") + "\nclass Store: ...\n", id="local"),
    ],
)
def test_autofix_leaves_a_possible_collaborator_in_its_fixture(source: str) -> None:
    source = source.replace("store: Store", "store")
    assert fix_source(_PATH, source, rule_ids=[_RULE_ID]) == source
