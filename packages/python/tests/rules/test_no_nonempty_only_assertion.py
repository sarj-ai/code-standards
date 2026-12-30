from typing import TYPE_CHECKING, Final

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_nonempty_only_assertion import NoNonemptyOnlyAssertion


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint.rule_base import Diagnostic


_TEST: Final = """\
def test_search(store) -> None:
    found = search("tea")
    {statements}
"""
_UNITTEST: Final = """\
import unittest


class SearchSuite(unittest.TestCase):
    def test_search(self) -> None:
        found = search("tea")
        {statements}
"""


def _analyze(root: Path, source: str, *, filename: str = "tests/test_search.py") -> list[Diagnostic]:
    target = root / filename
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(source, encoding="utf-8")
    return analyze([NoNonemptyOnlyAssertion.id], [target])


def _analyze_statements(root: Path, statements: str) -> list[Diagnostic]:
    return _analyze(root, _TEST.format(statements=statements))


def _analyze_unittest_statements(root: Path, statements: str) -> list[Diagnostic]:
    return _analyze(root, _UNITTEST.format(statements=statements))


@pytest.mark.parametrize(
    "condition",
    [
        "len(found) > 0",
        "len(found) >= 1",
        "len(found) != 0",
        "0 < len(found)",
        "1 <= len(found)",
        "0 != len(found)",
        "len(found)",
        "len(store.rows) > 0",
        "len(store.rows['tea']) > 0",
        "len(search('tea')) > 0",
        "len(list(found)) > 0",
    ],
)
def test_reports_an_assertion_that_only_checks_for_something(tmp_path: Path, condition: str) -> None:
    [diagnostic] = _analyze_statements(tmp_path, f"assert {condition}")

    assert (diagnostic.line, diagnostic.col, diagnostic.code, diagnostic.severity, diagnostic.fixes) == (
        3,
        5,
        "SARJ813",
        Severity.ERROR,
        (),
    )
    assert diagnostic.message.startswith(f"`{condition}` passes for any contents")


@pytest.mark.parametrize(
    "statements",
    [
        "assert len(found) > 0, 'nothing found'",
        "if store:\n        assert len(found) > 0",
        "with store:\n        assert len(found) > 0",
        "for _ in range(2):\n        assert len(found) > 0",
        "try:\n        pass\n    except ValueError:\n        assert len(found) > 0",
        "match store:\n        case _:\n            assert len(found) > 0",
        "assert len(search('tea')) > 0\n    assert search('tea') == ['Green tea']",
        "assert len(store.get('rows')) > 0\n    assert store.get('rows')[0] == 'Green tea'",
        "assert len(store.rows) > 0\n    assert store.columns == ['title']",
        "assert found[0] == 'Green tea'\n    assert len(found) > 0",
        "assert found is not None\n    assert len(found) > 0",
        "assert not store\n    assert len(found) > 0",
        "assert len(store) == 0\n    assert len(found) > 0",
        "assert len(found) == 1 or store\n    assert len(found) > 0",
        "store.check(not found)\n    assert len(found) > 0",
        "assert len(found) == 1\n    assert len(found) > 0",
        "assert len(found) >= 0\n    assert len(found) > 0",
        "assert len(found) == False\n    assert len(found) > 0",
        "assert len(found) == 0 == store\n    assert len(found) > 0",
        "assert -found\n    assert len(found) > 0",
        "if not found:\n        pass\n    assert len(found) > 0",
        "seen = []\n    watch(lambda title: seen.append(title))\n    assert len(seen) > 0",
        "assert len(found) > 0, (\n        f'nothing in {found}'\n    )",
    ],
)
def test_reports_wherever_the_assertion_sits_in_the_test(tmp_path: Path, statements: str) -> None:
    assert len(_analyze_statements(tmp_path, statements)) == 1


@pytest.mark.parametrize(
    "statements",
    [
        "assert len(found) == 1",
        "assert len(found) > 1",
        "assert len(found) >= 2",
        "assert len(found) >= 0",
        "assert len(found) != 1",
        "assert len(found) < 1",
        "assert len(found) == 0",
        "assert 0 == len(found)",
        "assert len(found, key=1) > 0",
        "assert 1 < len(found)",
        "assert 0 <= len(found)",
        "assert len(found) > 0.0",
        "assert len(found) >= True",
        "assert 0 < len(found) < 3",
        "assert len(found) > 0 and store",
        "assert not len(found) > 0",
        "assert found",
        "assert found != []",
        "assert size(found) > 0",
        "assert store.len(found) > 0",
        "assert len(found, store) > 0",
        "assert len(*found) > 0",
        "assert len(found) > store",
        "assert count > 0",
        "if len(found) > 0:\n        pass",
        "store.check(len(found) > 0)",
    ],
)
def test_ignores_other_conditions(tmp_path: Path, statements: str) -> None:
    assert _analyze_statements(tmp_path, statements) == []


@pytest.mark.parametrize(
    "statements",
    [
        "assert len(found) > 0\n    assert all('tea' in title for title in found)",
        "assert len(found) > 0\n    for title in found:\n        assert 'tea' in title",
        "assert len(found) > 0\n\n    def check() -> None:\n        assert found[0] == 'Green tea'",
        "assert len(store.rows) > 0\n    assert store.rows[0].title == 'Green tea'",
        "assert len(store.rows['tea']) > 0\n    assert store.rows['tea'][0] == 'Green tea'",
        "assert not found\n    store.add('tea')\n    assert len(found) > 0",
        "assert not len(found)\n    store.add('tea')\n    assert len(found) > 0",
        "assert len(found) == 0\n    store.add('tea')\n    assert len(found) > 0",
        "assert 0 == len(found)\n    store.add('tea')\n    assert len(found) > 0",
        "assert found == []\n    store.add('tea')\n    assert len(found) > 0",
        "assert [] == found\n    store.add('tea')\n    assert len(found) > 0",
        "assert found == ()\n    store.add('tea')\n    assert len(found) > 0",
        "assert found == {}\n    store.add('tea')\n    assert len(found) > 0",
        "assert found == ''\n    store.add('tea')\n    assert len(found) > 0",
        "assert found == b''\n    store.add('tea')\n    assert len(found) > 0",
        "assert found == set()\n    store.add('tea')\n    assert len(found) > 0",
        "assert found == frozenset()\n    store.add('tea')\n    assert len(found) > 0",
        "assert len(store.rows) == 0\n    store.add('tea')\n    assert len(store.rows) > 0",
    ],
)
def test_ignores_a_value_that_is_read_later_or_was_empty_before(tmp_path: Path, statements: str) -> None:
    assert _analyze_statements(tmp_path, statements) == []


@pytest.mark.parametrize(
    "source",
    [
        "def check(found) -> None:\n    assert len(found) > 0\n",
        "import pytest\n\n\n@pytest.fixture\ndef found():\n    rows = search('tea')\n    assert len(rows) > 0\n    return rows\n",
        "class FakeDecoder:\n    def generate(self, prefix) -> None:\n        assert len(prefix) > 0\n",
        "def test_search() -> None:\n    def decode(prefix) -> None:\n        assert len(prefix) > 0\n\n    run(decode)\n",
        "def test_search() -> None:\n    async def decode(prefix) -> None:\n        assert len(prefix) > 0\n\n    run(decode)\n",
        "def test_search() -> None:\n    class Decoder:\n        assert len(PREFIX) > 0\n\n    run(Decoder())\n",
        "# @generated by protoc\ndef test_search() -> None:\n    assert len(search('tea')) > 0\n",
        "def test_search() -> None:\n    class Decoder:\n        def decode(self, prefix) -> None:\n            assert len(prefix) > 0\n\n    run(Decoder())\n",
        "from hypothesis import given, strategies as st\n\n\n@given(st.text(min_size=1))\ndef test_search(text) -> None:\n    assert len(tokens(text)) > 0\n",
        "import pytest\n\n\n@pytest.mark.parametrize('term', ['tea'])\ndef test_search(term) -> None:\n    assert len(search(term)) > 0\n",
        "import hypothesis\n\n\n@hypothesis.given(hypothesis.strategies.text(min_size=1))\ndef test_search(text) -> None:\n    assert len(tokens(text)) > 0\n",
    ],
)
def test_ignores_helpers_doubles_and_tests_of_many_inputs(tmp_path: Path, source: str) -> None:
    assert _analyze(tmp_path, source) == []


@pytest.mark.parametrize(
    "source",
    [
        "class TestSearch:\n    def test_search(self) -> None:\n        assert len(search('tea')) > 0\n",
        "async def test_search() -> None:\n    assert len(await search('tea')) > 0\n",
        "def given(value):\n    return value\n\n\n@given\ndef test_search() -> None:\n    assert len(search('tea')) > 0\n",
        "from unittest.mock import patch\n\n\n@patch('app.search.index')\ndef test_search(index) -> None:\n    assert len(search('tea')) > 0\n",
        "import pytest\n\n\n@pytest.mark.slow\ndef test_search() -> None:\n    assert len(search('tea')) > 0\n",
        "import pytest\n\n\n@pytest.mark.usefixtures('store')\ndef test_search() -> None:\n    assert len(search('tea')) > 0\n",
        "__test__ = 1\n\n\ndef test_search():\n    assert len(search('tea')) > 0\n",
        "def test_search():\n    assert len(search('tea')) > 0\n\n\ntest_search.__test__ = False\ntest_search.__test__ = True\n",
        "def test_search(self):\n    self.assertFalse(found)\n    assert len(found) > 0\n",
        "class TestSearch:\n    def test_rows(self):\n        assert len(self.rows) > 0\n\n    test_rows.__test__ = False\n\n\nTestSearch.test_rows.__test__ = True\n",
        "class TestSearch:\n    def test_rows(self):\n        assert len(self.rows) > 0\n\n    def test_other(self):\n        assert len(self.rows) > 0\n\n\nTestSearch.test_other.__test__ = False\n",
        "class TestSearch:\n    class TestResults:\n        def test_rows(self):\n            assert len(self.rows) > 0\n",
    ],
)
def test_reports_in_every_kind_of_collected_test(tmp_path: Path, source: str) -> None:
    assert [diagnostic.code for diagnostic in _analyze(tmp_path, source)] == ["SARJ813"]


def test_ignores_production_code(tmp_path: Path) -> None:
    source = "def test_search() -> None:\n    assert len(search('tea')) > 0\n"

    assert _analyze(tmp_path, source, filename="app/search.py") == []


@pytest.mark.parametrize(
    "assertion",
    [
        "self.assertGreater(len(found), 0)",
        "self.assertGreaterEqual(len(found), 1)",
        "self.assertLess(0, len(found))",
        "self.assertLessEqual(1, len(found))",
        "self.assertNotEqual(len(found), 0)",
        "self.assertNotEqual(0, len(found))",
        "self.assertTrue(len(found) > 0)",
        "self.assertTrue(len(found) >= 1)",
        "self.assertTrue(len(found) != 0)",
        "self.assertTrue(0 < len(found))",
        "self.assertTrue(1 <= len(found))",
        "self.assertTrue(0 != len(found))",
        "self.assertTrue(len(found))",
        "self.assertGreater(len(self.rows), 0)",
        "self.assertGreater(len(found), 0, 'nothing found')",
        "self.assertGreater(len(found), 0, msg='nothing found')",
        "self.assertTrue(len(found) > 0, 'nothing found')",
        "self.assertTrue(len(found) > 0, msg='nothing found')",
    ],
)
def test_reports_unittest_nonempty_only_assertions(tmp_path: Path, assertion: str) -> None:
    [diagnostic] = _analyze_unittest_statements(tmp_path, assertion)

    assert (diagnostic.line, diagnostic.col, diagnostic.code, diagnostic.severity, diagnostic.fixes) == (
        7,
        9,
        "SARJ813",
        Severity.ERROR,
        (),
    )
    assert diagnostic.message.startswith(f"`{assertion}` passes for any contents")


@pytest.mark.parametrize(
    "statements",
    [
        "with self.subTest(term='tea'):\n            self.assertGreater(len(found), 0)",
        "self.assertGreater(\n            len(found),\n            0,\n            f'nothing in {found}',\n        )",
        "self.assertNotEqual(\n            len(found),\n            0,\n            msg=f'nothing in {found}',\n        )",
        "self.assertTrue(\n            len(found) > 0,\n            msg=f'nothing in {found}',\n        )",
        "self.assertNotEqual(len(search('tea')), 0)\n        self.assertEqual(search('tea'), ['Green tea'])",
        "self.assertEqual(found[0], 'Green tea')\n        self.assertGreater(len(found), 0)",
        "self.assertEqual(len(found), False)\n        self.assertGreater(len(found), 0)",
        "self.assertEqual(found, ['other'])\n        self.assertNotEqual(len(found), 0)",
        "store.assertEqual(found, [])\n        self.assertNotEqual(len(found), 0)",
        "self.assertGreaterEqual(len(sq.get('taxes')), 1)",
        "self.assertGreater(len(pp.get('po_items')), 0)\n        self.assertEqual(pp.get('other')[0], 'tea')",
        "self.assertGreater(len(get_pp().get('po_items')), 0)\n        self.assertEqual(get_pp().get('po_items')[0], 'tea')",
        "self.assertGreater(len(pp.get(key)), 0)\n        self.assertEqual(pp.get(key)[0], 'tea')",
        "self.assertGreater(len(pp.get('po_items', [])), 0)\n        self.assertEqual(pp.get('po_items', [])[0], 'tea')",
        "self.assertGreater(\n            len(pp.get('po_items')),\n            0,\n            msg=f\"nothing in {pp.get('po_items')}\",\n        )",
        "alias = found\n        self.assertGreater(len(found), 0)",
        "alias = found\n        alias = other\n        self.assertGreater(len(found), 0)\n        self.assertEqual(alias[0], 'tea')",
        "alias = found\n        found = other\n        self.assertGreater(len(found), 0)\n        self.assertEqual(alias[0], 'tea')",
        "self.assertFalse(expr=other)\n        self.assertGreater(len(found), 0)",
        "self.assertEqual(first=found, second=['tea'])\n        self.assertGreater(len(found), 0)",
    ],
)
def test_reports_unittest_assertions_that_remain_unexplained(tmp_path: Path, statements: str) -> None:
    assert len(_analyze_unittest_statements(tmp_path, statements)) == 1


@pytest.mark.parametrize(
    "statements",
    [
        "self.assertGreater(len(found), 1)",
        "self.assertGreaterEqual(len(found), 2)",
        "self.assertGreaterEqual(len(found), 0)",
        "self.assertLess(1, len(found))",
        "self.assertLessEqual(2, len(found))",
        "self.assertLessEqual(0, len(found))",
        "self.assertLess(len(found), 1)",
        "self.assertGreater(0, len(found))",
        "self.assertNotEqual(len(found), 1)",
        "self.assertNotEqual(found, [])",
        "self.assertNotEqual([], found)",
        "self.assertNotEqual(found, ())",
        "self.assertNotEqual(found, {})",
        "self.assertNotEqual(found, '')",
        "self.assertNotEqual(found, b'')",
        "self.assertNotEqual(found, set())",
        "self.assertNotEqual(found, frozenset())",
        "self.assertNotEqual(search('tea'), [])",
        "self.assertNotEqual(found, [1])",
        "self.assertNotEqual(found, other)",
        "self.assertNotEqual(found, None)",
        "self.assertNotEqual(found, 0)",
        "self.assertNotEqual([], [])",
        "self.assertNotEqual(None, '')",
        "self.assertNotEqual('', None)",
        "self.assertNotEqual(0, [])",
        "self.assertNotEqual(False, [])",
        "self.assertNotEqual([1], [])",
        "self.assertNotEqual((1,), ())",
        "self.assertNotEqual({'a': 1}, {})",
        "self.assertNotEqual({1}, set())",
        "self.assertNotEqual('abc', '')",
        "self.assertNotEqual(set(), [])",
        "self.assertGreater(len(found), True)",
        "self.assertGreaterEqual(len(found), True)",
        "self.assertLess(False, len(found))",
        "self.assertLessEqual(True, len(found))",
        "self.assertNotEqual(len(found), False)",
        "self.assertGreater(len(found), 0.0)",
        "self.assertTrue(len(found) > 0 and other)",
        "self.assertTrue(found)",
        "self.assertTrue(found != [])",
        "self.assertGreater(*pair)",
        "self.assertTrue(*args)",
        "self.assertGreater(len(found), 0, 'a', msg='b')",
        "self.assertGreater(len(found), 0, extra='x')",
        "self.assertGreater(len(found), 0, **kwargs)",
        "self.assertGreater(len(found))",
        "self.assertTrue()",
        "self.assertTrue(len(found), 'a', 'b')",
        "store.assertGreater(len(found), 0)",
        "check(self.assertGreater(len(found), 0))",
        "self.assertGreater(a=len(found), b=0)",
        "self.assertTrue(expr=len(found))",
        "self.assertNotEqual(first=len(found), second=0)",
    ],
)
def test_ignores_other_unittest_assertions(tmp_path: Path, statements: str) -> None:
    assert _analyze_unittest_statements(tmp_path, statements) == []


@pytest.mark.parametrize(
    "statements",
    [
        "self.assertGreater(len(found), 0)\n        self.assertEqual(found[0], 'Green tea')",
        "self.assertNotEqual(len(found), 0)\n        for title in found:\n            self.assertIn('tea', title)",
        "self.assertEqual(len(found), 0)\n        self.populate()\n        self.assertGreater(len(found), 0)",
        "self.assertEqual(0, len(found))\n        self.populate()\n        self.assertNotEqual(len(found), 0)",
        "self.assertEqual(found, [])\n        self.populate()\n        self.assertNotEqual(len(found), 0)",
        "self.assertEqual([], found)\n        self.populate()\n        self.assertGreater(len(found), 0)",
        "self.assertEqual(found, ())\n        self.populate()\n        self.assertNotEqual(len(found), 0)",
        "self.assertEqual(found, {})\n        self.populate()\n        self.assertNotEqual(len(found), 0)",
        "self.assertEqual(found, '')\n        self.populate()\n        self.assertNotEqual(len(found), 0)",
        "self.assertEqual(found, b'')\n        self.populate()\n        self.assertNotEqual(len(found), 0)",
        "self.assertEqual(found, set())\n        self.populate()\n        self.assertNotEqual(len(found), 0)",
        "self.assertEqual(found, frozenset())\n        self.populate()\n        self.assertNotEqual(len(found), 0)",
        "self.assertFalse(found)\n        self.populate()\n        self.assertNotEqual(len(found), 0)",
        "self.assertFalse(len(found))\n        self.populate()\n        self.assertGreater(len(found), 0)",
        "self.assertTrue(not found)\n        self.populate()\n        self.assertGreater(len(found), 0)",
        "self.assertTrue(len(found) == 0)\n        self.populate()\n        self.assertGreater(len(found), 0)",
        "self.assertEqual(found, [], msg='starts empty')\n        self.populate()\n        self.assertNotEqual(len(found), 0)",
        "self.assertGreater(len(pp.get('po_items')), 0)\n        self.assertEqual(pp.get('po_items')[0].sales_order, so.name)",
        "self.assertGreater(len(self.doc.get('taxes')), 0)\n        self.assertEqual(self.doc.get('taxes')[0].rate, 5)",
        "self.assertEqual(pp.get('po_items'), [])\n        self.populate()\n        self.assertGreater(len(pp.get('po_items')), 0)",
        "self.assertTrue(found == [])\n        self.populate()\n        self.assertGreater(len(found), 0)",
        "self.assertTrue(0 == len(found))\n        self.populate()\n        self.assertGreater(len(found), 0)",
        "self.assertListEqual(found, [])\n        self.populate()\n        self.assertGreater(len(found), 0)",
        "self.assertDictEqual(found, {})\n        self.populate()\n        self.assertGreater(len(found), 0)",
        "self.assertTupleEqual(found, ())\n        self.populate()\n        self.assertGreater(len(found), 0)",
        "self.assertSetEqual(found, set())\n        self.populate()\n        self.assertGreater(len(found), 0)",
        "self.assertCountEqual(found, [])\n        self.populate()\n        self.assertGreater(len(found), 0)",
        "self.assertSequenceEqual(found, [])\n        self.populate()\n        self.assertGreater(len(found), 0)",
        "self.assertSequenceEqual(found, [], seq_type=list)\n        self.populate()\n        self.assertGreater(len(found), 0)",
        "self.assertSequenceEqual(found, [], 'starts empty', seq_type=list)\n        self.populate()\n        self.assertGreater(len(found), 0)",
        "self.assertSequenceEqual(found, [], 'starts empty', list)\n        self.populate()\n        self.assertGreater(len(found), 0)",
        "alias = found\n        self.assertGreater(len(found), 0)\n        self.assertEqual(alias[0], 'tea')",
        "self.assertFalse(expr=found)\n        self.populate()\n        self.assertGreater(len(found), 0)",
        "self.assertTrue(expr=not found)\n        self.populate()\n        self.assertGreater(len(found), 0)",
        "self.assertEqual(second=[], first=found)\n        self.populate()\n        self.assertGreater(len(found), 0)",
        "self.assertEqual(len(found), second=0)\n        self.populate()\n        self.assertGreater(len(found), 0)",
        "self.assertListEqual(list1=found, list2=[])\n        self.populate()\n        self.assertGreater(len(found), 0)",
        "self.assertDictEqual(d1=found, d2={})\n        self.populate()\n        self.assertGreater(len(found), 0)",
        "self.assertTupleEqual(tuple1=found, tuple2=())\n        self.populate()\n        self.assertGreater(len(found), 0)",
        "self.assertSetEqual(set1=found, set2=set())\n        self.populate()\n        self.assertGreater(len(found), 0)",
        "self.assertCountEqual(first=found, second=[])\n        self.populate()\n        self.assertGreater(len(found), 0)",
        "self.assertSequenceEqual(seq1=found, seq2=[], seq_type=list)\n        self.populate()\n        self.assertGreater(len(found), 0)",
    ],
)
def test_ignores_unittest_assertions_explained_by_later_read_or_empty_state(tmp_path: Path, statements: str) -> None:
    assert _analyze_unittest_statements(tmp_path, statements) == []


@pytest.mark.parametrize(
    "source",
    [
        "from unittest import TestCase\n\n\nclass SearchSuite(TestCase):\n    def test_search(self) -> None:\n        self.assertGreater(len(search('tea')), 0)\n",
        "import unittest\n\n\nclass SearchSuite(unittest.TestCase):\n    def testSearch(self) -> None:\n        self.assertNotEqual(len(search('tea')), 0)\n",
        "import unittest\n\n\nclass SearchSuite(unittest.TestCase):\n    async def test_search(self) -> None:\n        self.assertGreater(len(await search('tea')), 0)\n",
        "class TestSearch(CustomBase):\n    def test_search(self) -> None:\n        self.assertGreater(len(search('tea')), 0)\n",
        "import unittest\n\n\nclass BackgroundTaskSuite(unittest.IsolatedAsyncioTestCase):\n    async def test_search(self) -> None:\n        self.assertGreater(len(await search('tea')), 0)\n",
        "from unittest import IsolatedAsyncioTestCase\n\n\nclass BackgroundTaskSuite(IsolatedAsyncioTestCase):\n    async def test_search(self) -> None:\n        self.assertNotEqual(len(await search('tea')), 0)\n",
        "class OrderSuite(IntegrationTestCase):\n    def test_order(self) -> None:\n        self.assertGreaterEqual(len(sq.get('taxes')), 1)\n",
        "import django.test\n\n\nclass OrderSuite(django.test.TransactionTestCase):\n    def test_order(self) -> None:\n        self.assertGreater(len(search('tea')), 0)\n",
        "from unittest import TestCase\n\n\nclass TestSearch(TestCase):\n    def __init__(self, methodName='runTest'):\n        super().__init__(methodName)\n\n    def test_rows(self):\n        self.assertGreater(len(self.rows), 0)\n",
    ],
)
def test_reports_in_unittest_testcase_subclasses(tmp_path: Path, source: str) -> None:
    assert [diagnostic.code for diagnostic in _analyze(tmp_path, source)] == ["SARJ813"]


@pytest.mark.parametrize(
    "source",
    [
        "import unittest\n\n\nclass SearchSuite(unittest.TestCase):\n    def helper(self) -> None:\n        self.assertGreater(len(search('tea')), 0)\n",
        "import unittest\n\n\nclass SearchSuite(unittest.TestCase):\n    def test_search(self) -> None:\n        def check() -> None:\n            self.assertGreater(len(search('tea')), 0)\n\n        check()\n",
        "import pytest\n\n\n@pytest.mark.parametrize('term', ['tea'])\nclass TestSearch:\n    def test_search(self, term) -> None:\n        assert len(search(term)) > 0\n",
        "import unittest\nimport pytest\n\n\n@pytest.mark.parametrize('term', ['tea'])\nclass SearchSuite(unittest.TestCase):\n    def test_search(self, term) -> None:\n        self.assertGreater(len(search(term)), 0)\n",
        "class HelperSuite:\n    def test_search(self) -> None:\n        self.assertGreater(len(search('tea')), 0)\n",
        "def test_search() -> None:\n    self.assertGreater(len(found), 0)\n",
        "import pytest\n\n\n@pytest.fixture\ndef test_store():\n    rows = search('tea')\n    assert len(rows) > 0\n    return rows\n",
        "from pytest import fixture\n\n\n@fixture(scope='module')\ndef test_store():\n    rows = search('tea')\n    assert len(rows) > 0\n    return rows\n",
        "import unittest\n\n\nclass SearchSuite(unittest.TestCase):\n    @property\n    def test_rows(self):\n        rows = search('tea')\n        self.assertGreater(len(rows), 0)\n        return rows\n",
        "import unittest\n\n\nclass SearchBase(unittest.TestCase):\n    __test__ = False\n\n    def test_search(self) -> None:\n        self.assertGreater(len(search('tea')), 0)\n",
        "__test__ = False\n\n\ndef test_search() -> None:\n    assert len(search('tea')) > 0\n",
        "def test_helper() -> None:\n    assert len(search('tea')) > 0\n\n\ntest_helper.__test__ = False\n",
        "def test_search(self):\n    self.assertGreater(len(search('tea')), 0)\n",
        "class TestSearch:\n    def test_rows(case, self):\n        self.assertGreater(len(case.rows), 0)\n",
        "class TestSearch:\n    @staticmethod\n    def test_rows(self):\n        self.assertGreater(len(self.rows), 0)\n",
        "class TestHelper:\n    def __init__(self, rows):\n        self.rows = rows\n\n    def test_rows(self):\n        self.assertGreater(len(self.rows), 0)\n",
        "class TestHelper:\n    def __new__(cls):\n        return object.__new__(cls)\n\n    def test_rows(self):\n        assert len(self.rows) > 0\n",
        "import builtins\n\n\nclass TestSearch:\n    @builtins.property\n    def test_rows(self):\n        self.assertGreater(len(self.rows), 0)\n        return self.build_frame()\n",
        "class TestSearch:\n    def test_rows(self):\n        self.assertGreater(len(self.rows), 0)\n\n\nTestSearch.test_rows.__test__ = False\n",
        "import unittest\n\n\nclass SearchSuite(unittest.TestCase):\n    class TestStub:\n        def test_rows(self):\n            assert len(self.rows) > 0\n",
    ],
)
def test_ignores_unittest_helpers_nested_functions_and_parametrized_classes(tmp_path: Path, source: str) -> None:
    assert _analyze(tmp_path, source) == []


@pytest.mark.parametrize(
    ("accessor", "parameters"),
    [("getter", "self"), ("setter", "self, rows"), ("deleter", "self")],
)
def test_ignores_property_accessors_named_like_tests(tmp_path: Path, accessor: str, parameters: str) -> None:
    source = f"""\
import unittest


class SearchSuite(unittest.TestCase):
    @property
    def test_rows(self):
        return self._rows

    @test_rows.{accessor}
    def test_rows({parameters}):
        self.assertGreater(len(self._rows), 0)
"""

    assert _analyze(tmp_path, source) == []
