from dataclasses import replace
import runpy
from typing import TYPE_CHECKING, Final

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.rule_base import AutofixPolicy, Severity
from sarj_python_lint.rules.no_assert_all_of_possibly_empty import NoAssertAllOfPossiblyEmpty


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint.rule_base import Diagnostic


_HEAD: Final = "def test_orders(store, rows) -> None:\n"


def _analyze(root: Path, source: str, *, filename: str = "tests/test_orders.py") -> list[Diagnostic]:
    target = root / filename
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(source, encoding="utf-8")
    return analyze([NoAssertAllOfPossiblyEmpty.id], [target])


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("all(row.state == 'paid' for row in rows)", "{row.state for row in rows} == {'paid'}"),
        ("all('paid' == row.state for row in rows)", "{row.state for row in rows} == {'paid'}"),
        ("all(row.error is None for row in rows)", "{row.error is None for row in rows} == {True}"),
        ("all(row.state is State.PAID for row in rows)", "{row.state is State.PAID for row in rows} == {True}"),
        ("all(False is (r.a or r.b) for r in rows)", "{False is (r.a or r.b) for r in rows} == {True}"),
        (
            "all(\n        state is State.PAID\n        for _, state in rows\n    )",
            "{state is State.PAID for _, state in rows} == {True}",
        ),
        ("all(row.state == store.state for row in rows)", "{row.state for row in rows} == {store.state}"),
        ("all(row.owner == str(store) for row in rows)", "{row.owner for row in rows} == {str(store)}"),
        ("all((r.a, r.b) == (1, store.b) for r in rows)", "{(r.a, r.b) for r in rows} == {(1, store.b)}"),
        ("all(state == 'paid' for state in rows)", "set(rows) == {'paid'}"),
        ("all(row == 1 for row in rows if row)", "{row for row in rows if row} == {1}"),
        ("all(n == 1 for _, n in rows.items())", "{n for _, n in rows.items()} == {1}"),
        ("all(r.ok is True for r in rows if r.a if r.b)", "{r.ok is True for r in rows if r.a if r.b} == {True}"),
        ("all(len(\n        row\n    ) == 1 for row in rows)", "{len(row) for row in rows} == {1}"),
        ("all(row.state == store for row in rows)", "{row.state for row in rows} == {store}"),
        ("all((a, b) == (1, 2) for (a, b) in rows)", "{(a, b) for (a, b) in rows} == {(1, 2)}"),
        ("all(row.code == -9 for row in rows)", "{row.code for row in rows} == {-9}"),
        ("all(row.state == 'شاي' for row in rows), rows", "{row.state for row in rows} == {'شاي'}, rows"),
    ],
)
def test_compares_the_set_of_values(tmp_path: Path, before: str, after: str) -> None:
    source = f"{_HEAD}    assert {before}\n"
    [finding] = _analyze(tmp_path, source)
    [fix] = finding.fixes
    fixed = apply_fixes(source, [replace(fix, safety=AutofixPolicy.SAFE)])

    assert (finding.code, finding.severity, finding.line, finding.col) == ("SARJ817", Severity.WARNING, 2, 5)
    assert len(finding.message.splitlines()) == 1
    assert fix.safety is AutofixPolicy.SUGGESTION
    assert fixed == f"{_HEAD}    assert {after}\n"
    assert _analyze(tmp_path, fixed) == []


@pytest.mark.parametrize(("expected", "impostor"), [("State.PAID", "paid"), ("False", 0), ("True", 1)])
def test_identity_advice_rejects_equal_values_and_empty_inputs(
    tmp_path: Path, expected: str, impostor: str | int
) -> None:
    source = (
        "from enum import StrEnum\n\nclass State(StrEnum):\n    PAID = 'paid'\n\n"
        f"{_HEAD}    assert all(row is {expected} for row in rows), 'wrong state'\n"
    )
    [finding] = _analyze(tmp_path, source)
    [fix] = finding.fixes
    fixed = apply_fixes(source, [replace(fix, safety=AutofixPolicy.SAFE)])
    assert finding.message.endswith(f"write `assert {{row is {expected} for row in rows}} == {{True}}`")
    assert _analyze(tmp_path, fixed) == []

    path = tmp_path / "check.py"
    path.write_text(fixed + f"\ntest_orders(None, [{expected}])\n", encoding="utf-8")
    runpy.run_path(str(path))
    path.write_text(fixed + "\ntest_orders(None, rows)\n", encoding="utf-8")
    with pytest.raises(AssertionError, match="wrong state"):
        runpy.run_path(str(path), init_globals={"rows": [impostor]})
    with pytest.raises(AssertionError, match="wrong state"):
        runpy.run_path(str(path), init_globals={"rows": []})


@pytest.mark.parametrize(
    "check",
    [
        "all(row.state == ['paid'] for row in rows)",
        "all(row.state == (1, ['paid']) for row in rows)",
        "all(row.state == read(store) for row in rows)",
        "all(row.total == pytest.approx(1.5) for row in rows)",
        "all(row.total == mock.ANY for row in rows)",
        "all(row.total == ANY for row in rows)",
        "all(sorted(row.tags) == store for row in rows)",
        "all([*row] == store for row in rows)",
        "all({*row} == store for row in rows)",
        "all({'a': row} == store for row in rows)",
        "all([a for a in row] == store for row in rows)",
        "all({a for a in row} == store for row in rows)",
        "all({a: 1 for a in row} == store for row in rows)",
        "all(list(row) == store for row in rows)",
        "all(set(row) == store for row in rows)",
        "all(dict(row) == store for row in rows)",
        "all(row == 1 async for row in rows)",
        "all((lambda: row) == store for row in rows)",
        "all(row.store is store for row in rows)",
        "all(row.store is store.current for row in rows)",
        "all(row.store is (store, 1) for row in rows)",
        "all(row.store is str(store) for row in rows)",
        pytest.param(f"all((row{'.left' * 360}) is None for row in rows)", id="deep-identity-operand"),
        pytest.param(f"all((row & 0x{'F' * 3600}) is None for row in rows)", id="large-hex-identity-operand"),
        pytest.param("all(\uff49\uff46 is False for \uff49\uff46 in rows)", id="fullwidth-if-becomes-invalid"),
        pytest.param(
            "all((row or \uff4e\uff4f\uff54(store)) is True for row in rows)", id="fullwidth-not-becomes-operator"
        ),
        "all(\n        row.active is False  # disabled\n        for row in rows\n    )",
        "all(row.state == (1 if store else 2) for row in rows)",
        "all(row.state == 1 for row in (rows if store else store.rows))",
        "all(\n        row.state == 1  # paid\n        for row in rows\n    )",
    ],
)
def test_reports_without_an_edit(tmp_path: Path, check: str) -> None:
    [finding] = _analyze(tmp_path, f"{_HEAD}    assert {check}\n")

    assert finding.fixes == ()


@pytest.mark.parametrize(
    "setup",
    [
        "rows = store.load()",
        "rows = []",
        "rows = [*store.rows]",
        "rows = {**store.rows}",
        "rows = ''",
        "rows = [row for row in (1, 2) if row]",
        "rows = [row for row in store.rows]",
        "rows = [a for a in (1, 2) for _ in store.rows]",
        "rows = [1]\n    rows = store.load()",
        "rows: list[int] = store.load()",
        "rows: list[int]",
        "rows = await asyncio.gather(*store.tasks)",
        "rows = await store.load()",
        "rows = sorted(store.rows)",
        "rows = zip((1, 2), store.rows)",
        "rows = zip()",
        "rows = range(store.size)",
        "rows = store.rows.values()",
        "rows = store.rows[1:]",
        "rows = rows",
        "assert rows is not None",
        "assert isinstance(rows, list)",
        "assert not rows",
        "assert store.last not in rows",
        "assert all(row for row in rows)",
        "assert rows is not None and isinstance(rows, list)",
        "assert store.rows",
        "store.close(rows)",
        "first = store[0]",
        "[*others] = rows",
        "others = rows",
        "largest = max(store)",
        "names = [row.id for row in rows]",
        "rows = store.load(1, 2)",
        "rows = NAMES.missing()",
        "rows = range(3, store.size)",
        "rows = store.rows * 2",
        "assert store\n    rows = store['x']",
        "assert store.rows\n    rows = store.rows['x']",
        "first = rows['a']",
        "rows[0] = 1",
        "first = next(iter(store))",
        "def keep(row):\n        rows.append(row)",
        "on_row(lambda row: rows.append(row))",
        "store.append(rows)",
        "rows = []\n    for row in store.load():\n        rows.append(row)",
        "rows = []\n    async for row in store.load():\n        rows.append(row)",
        "rows = []\n    while store:\n        rows.append(store.pop())",
        "async def keep(row):\n        rows.append(row)",
        "self.assertIsNotNone(rows)",
        "rows = range(count)",
        "rows = [1] * count",
        "rows = store.rows + [1]",
    ],
)
def test_reports_what_proves_no_elements(tmp_path: Path, setup: str) -> None:
    source = f"async {_HEAD}    {setup}\n    assert all(row.state == 1 for row in rows)\n"

    assert len(_analyze(tmp_path, source)) == 1


@pytest.mark.parametrize(
    "setup",
    [
        "assert rows",
        "assert len(rows) == 2",
        "assert store and rows",
        "assert rows or store",
        "assert any(row.id for row in rows)",
        "names = [row.id for row in rows]\n    assert names == [1, 2]",
        "names = [row.id for row in rows]\n    known = set(names)\n    assert known == {1, 2}",
        "size = len(rows)\n    assert size == 2",
        "first, last = [row for row in rows if row.id]",
        "first = next(row for row in rows if row.id == 1)",
        "largest = max(row.id for row in rows)",
        "self.assertEqual(len(rows), 2)",
        "rows = []\n    rows.append(1)",
        "rows = []\n    for number in range(3):\n        rows.append(number)",
        "rows = [1] * 3",
        "rows = [store.run() for _ in range(REPEATS)]",
        "rows = frozenset(reversed((1, 2)))",
        "rows = iter(set((1, 2)))",
        "rows = dict({'a': 1}).copy().keys()",
        "assert rows[0].id == 1",
        "assert [row.id for row in rows] == [1, 2]",
        "first = rows[0]",
        "last = rows[-1]",
        "first, *others = rows",
        "[only] = rows",
        "largest = max(rows)",
        "smallest = min(rows)",
        "first = next(iter(rows))",
        "expected = 1 if rows else 2",
        "if not rows:\n        store.close()",
        "rows = [1, store]",
        "rows = (1,)",
        "rows = {1}",
        "rows = [*store.rows, 1]",
        "rows = [*(1, 2)]",
        "rows = {'a': 1}",
        "rows = 'tea'",
        "rows: list[int] = [1]",
        "print(rows := [1])",
        "rows = [row for row in (1, 2)]",
        "rows = {row for row in (1, 2)}",
        "rows = {row: 1 for row in (1, 2)}",
        "rows = tuple(row for row in (1, 2))",
        "rows = await asyncio.gather(store.a(), store.b())",
        "rows = await gather(*(store.read(n) for n in range(3)))",
        "rows = list(enumerate(sorted({'a': 1}.items())))",
        "rows = zip((1, 2), (3, 4), strict=True)",
        "rows = [read(name) for name in NAMES]",
        "rows = [read(kind) for kind in Kind]",
        "rows = [read(name) for name in module.NAMES]",
        "source = (1, 2)\n    rows = [read(name) for name in source]",
        "assert store.rows\n    rows = store.rows[1:]",
        "assert store.rows\n    rows = store.rows.values()",
        "assert store.rows\n    rows = [read(row) for row in store.rows]",
    ],
)
def test_ignores_items_that_exist(tmp_path: Path, setup: str) -> None:
    source = f"async {_HEAD}    {setup}\n    assert all(row.state == 1 for row in rows)\n"

    assert _analyze(tmp_path, source) == []


@pytest.mark.parametrize(
    "check",
    [
        "all(row.state != 1 for row in rows)",
        "all(row.state in store for row in rows)",
        "all(1 < row.state == 2 for row in rows)",
        "all(row.paid for row in rows)",
        "all(row.a == row.b for row in rows)",
        "all(store.a == 1 for row in rows)",
        "all(row.a == 1 for group in rows for row in group)",
        "all([row.a == 1 for row in rows])",
        "any(row.a == 1 for row in rows if all(row.b))",
        "store.all(row.a == 1 for row in rows if row.b)",
        "not all(row.a == 1 for row in rows)",
        "all(row.a == 1 for row in rows) is store.paid",
        "{row.a for row in rows} <= {1}",
    ],
)
def test_ignores_other_conditions(tmp_path: Path, check: str) -> None:
    assert _analyze(tmp_path, f"{_HEAD}    assert {check}\n") == []


@pytest.mark.parametrize(
    "decorator",
    ["pytest.mark.parametrize('store', [1, 2])", "parametrize('store', [1, 2])", "given(store=integers())"],
)
def test_ignores_a_test_that_runs_for_many_inputs(tmp_path: Path, decorator: str) -> None:
    source = f"@{decorator}\n{_HEAD}    assert all(row == 1 for row in rows)\n"

    assert _analyze(tmp_path, source) == []


def test_reads_a_test_with_another_decorator(tmp_path: Path) -> None:
    source = f"@pytest.mark.db\n{_HEAD}    assert all(row == 1 for row in rows)\n"

    assert len(_analyze(tmp_path, source)) == 1


def test_a_filter_can_drop_every_element(tmp_path: Path) -> None:
    source = f"{_HEAD}    assert len(rows) == 2\n    assert all(row.a == 1 for row in rows if row.b)\n"

    [finding] = _analyze(tmp_path, source)

    assert finding.line == 3


def test_reads_methods_but_no_helpers(tmp_path: Path) -> None:
    source = """\
class TestOrders:
    async def test_orders(self, rows):
        async with store:
            assert all(row.a == 1 for row in rows)

        def check():
            assert all(row.a == 1 for row in rows)

    def orders(self, rows):
        assert all(row.a == 1 for row in rows)


def _check(rows):
    assert all(row.a == 1 for row in rows)
"""

    assert [finding.line for finding in _analyze(tmp_path, source)] == [4]


@pytest.mark.parametrize("filename", ["app/orders.py", "tests/helpers.py"])
def test_ignores_other_modules(tmp_path: Path, filename: str) -> None:
    source = f"{_HEAD}    assert all(row.a == 1 for row in rows)\n"

    assert _analyze(tmp_path, source, filename=filename) == []


def test_ignores_a_parametrized_class(tmp_path: Path) -> None:
    source = """\
@pytest.mark.parametrize("rows", [[], [1]])
class TestOrders:
    def test_orders(self, rows):
        assert all(row == 1 for row in rows)
"""

    assert _analyze(tmp_path, source) == []


def test_ignores_generated_modules(tmp_path: Path) -> None:
    source = f"# @generated\n{_HEAD}    assert all(row.a == 1 for row in rows)\n"

    assert _analyze(tmp_path, source) == []


_IMPORT: Final = "from parameterized import parameterized"
_EXPANDED: Final = "[('buy', {'paid'}), ('cancel', {'void'}), ('skip', set())]"
_FILTERED: Final = "assert all(row.error is None for row in rows if row.state == 'paid')"


@pytest.mark.parametrize(
    ("imports", "owner"),
    [
        (_IMPORT, "parameterized"),
        ("from parameterized import parameterized as cases", "cases"),
        ("import parameterized as matrix", "matrix.parameterized"),
        ("from parameterized.parameterized import parameterized", "parameterized"),
        ("from parameterized import parameterized as cases\n\ndef render(cases):\n    return str(cases)", "cases"),
    ],
)
def test_filtered_cases_can_expect_no_matches(tmp_path: Path, imports: str, owner: str) -> None:
    source = f"""\
{imports}

class TestOrders:
    @{owner}.expand({_EXPANDED})
    def test_orders(self, action, expected):
        rows = load(action)
        selected = [row for row in rows if row.state in ('paid', 'void')]
        assert {{order.state for order in selected if order.owner}} == expected
        {_FILTERED}
"""
    [finding] = _analyze(tmp_path, source)

    assert finding.message == (
        "`all(...)` also passes when nothing in `rows` is checked; "
        "assert the expected matches for each case, including cases that expect none"
    )
    assert finding.severity is Severity.WARNING
    assert finding.fixes == ()


@pytest.mark.parametrize("table", [_EXPANDED, "[('buy', {'paid'}), *extra, ('skip', set())]"])
def test_expanded_cases_accept_the_input_keyword(tmp_path: Path, table: str) -> None:
    source = f"""\
{_IMPORT}

@parameterized.expand(skip_on_empty=True, input={table})
def test_orders(action, expected):
    rows = load(action)
    {_FILTERED}
"""
    [finding] = _analyze(tmp_path, source)

    assert "expected matches for each case" in finding.message
    assert finding.fixes == ()


@pytest.mark.parametrize("setup", ["rows = iter(load(action))", "rows = load(action)\n    rows.clear()"])
def test_keeps_warning_when_expanded_cases_may_be_empty_by_mistake(tmp_path: Path, setup: str) -> None:
    source = f"""\
import parameterized

@parameterized.parameterized.expand((('buy',), ('skip',)))
def test_orders(action):
    {setup}
    assert all(r.status == 'ok' for r in rows if r.active)
"""
    [finding] = _analyze(tmp_path, source)

    assert "expected matches for each case" in finding.message
    assert finding.fixes == ()


@pytest.mark.parametrize(
    ("imports", "cases", "claim"),
    [
        ("from elsewhere import parameterized", _EXPANDED, _FILTERED),
        (f"{_IMPORT}\nparameterized = other", _EXPANDED, _FILTERED),
        (f"{_IMPORT}\nfrom elsewhere import *", _EXPANDED, _FILTERED),
        (f"{_IMPORT}\nparameterized.expand = other", _EXPANDED, _FILTERED),
        (f"from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    {_IMPORT}", _EXPANDED, _FILTERED),
        (f"{_IMPORT}\ndef swap():\n    global parameterized\n    parameterized = other", _EXPANDED, _FILTERED),
        (_IMPORT, "[('buy', {'paid'})]", _FILTERED),
        (_IMPORT, "cases", _FILTERED),
        (_IMPORT, "[('buy', {'paid'}), *extra]", _FILTERED),
        (_IMPORT, "input=[('buy', {'paid'}), *(('skip', set()),)]", _FILTERED),
        (_IMPORT, f"other={_EXPANDED}", _FILTERED),
        (_IMPORT, _EXPANDED, "assert all(row.error is None for row in rows)"),
    ],
)
def test_keeps_the_usual_suggestion_outside_filtered_tables(
    tmp_path: Path, imports: str, cases: str, claim: str
) -> None:
    source = f"""\
{imports}

@parameterized.expand({cases})
def test_orders(action, expected):
    rows = load(action)
    {claim}
"""
    [finding] = _analyze(tmp_path, source)
    [fix] = finding.fixes

    assert "write `assert " in finding.message
    assert fix.safety is AutofixPolicy.SUGGESTION


@pytest.mark.parametrize(
    ("setup", "method"),
    [
        ("parameterized = other", "expand"),
        ("from elsewhere import parameterized", "expand"),
        ("pass", "other"),
    ],
)
def test_only_the_imported_expand_method_changes_the_advice(tmp_path: Path, setup: str, method: str) -> None:
    source = f"""\
{_IMPORT}

class TestOrders:
    {setup}

    @parameterized.{method}({_EXPANDED})
    def test_orders(self, action, expected):
        rows = load(action)
        {_FILTERED}
"""
    [finding] = _analyze(tmp_path, source)
    [fix] = finding.fixes

    assert fix.safety is AutofixPolicy.SUGGESTION


@pytest.mark.parametrize("predicate", ["r.error == expected_error()", "r.errors == []", "r.error is expected"])
def test_expanded_cases_keep_generic_advice_without_a_replacement(tmp_path: Path, predicate: str) -> None:
    source = f"""\
{_IMPORT}

@parameterized.expand({_EXPANDED})
def test_orders(action, expected):
    rows = load(action)
    assert all({predicate} for r in rows if r.active)
"""
    [finding] = _analyze(tmp_path, source)

    assert finding.message == (
        "`all(...)` also passes when nothing in `rows` is checked; assert the elements or their number"
    )
    assert finding.fixes == ()


@pytest.mark.parametrize(
    ("imports", "setup", "owner"),
    [
        ("from unittest.mock import Mock", "send = Mock()\n    emit(send)", "send"),
        ("import unittest.mock as m", "send = m.MagicMock(spec_set=Sender)\n    emit(send)", "send"),
        ("from unittest.mock import patch as swap", "with swap('app.log') as log:\n        emit()", "log.info"),
        (
            "from unittest.mock import patch",
            (
                "with patch(f'{module}.log') as log:\n"
                "        with factory() as (host, port):\n"
                "            assert (host, port) == ('localhost', 8000)\n"
                "        with factory():\n"
                "            pass"
            ),
            "log.info",
        ),
    ],
)
def test_counts_consecutive_checks_on_the_same_mock_history(
    tmp_path: Path, imports: str, setup: str, owner: str
) -> None:
    source = f"""\
{imports}

def test_logs():
    {setup}
    assert {owner}.call_count == 2
    assert all(entry.args[0] == 'paid' for entry in {owner}.call_args_list)
    assert all(entry.kwargs['extra']['team'] == 42 for entry in {owner}.call_args_list)
"""
    assert _analyze(tmp_path, source) == []


_PATCH: Final = "from unittest.mock import patch"
_CAPTURE: Final = "with patch('app.log') as log:\n        emit()"
_COUNT: Final = "assert log.info.call_count == 2"


@pytest.mark.parametrize(
    ("imports", "setup", "count", "history"),
    [
        (
            _PATCH,
            f"def cleanup():\n        log.info.call_args_list.clear()\n    {_CAPTURE}\n        cleanup()",
            _COUNT,
            "log.info.call_args_list",
        ),
        (
            _PATCH,
            f"def setup():\n        log.info.call_count = 2\n    {_CAPTURE}\n        setup()",
            _COUNT,
            "log.info.call_args_list",
        ),
        (
            "from unittest.mock import Mock",
            "def emit(sink):\n        sink.call_count = 2\n    log = Mock()\n    emit(log)",
            "assert log.call_count == 2",
            "log.call_args_list",
        ),
        (
            _PATCH,
            f"cleanup = lambda: log.info.call_args_list.clear()\n    {_CAPTURE}\n        cleanup()",
            _COUNT,
            "log.info.call_args_list",
        ),
        ("from elsewhere import patch", _CAPTURE, _COUNT, "log.info.call_args_list"),
        (f"{_PATCH}\nfrom elsewhere import *", _CAPTURE, _COUNT, "log.info.call_args_list"),
        (f"{_PATCH}\npatch = other", _CAPTURE, _COUNT, "log.info.call_args_list"),
        (
            "import unittest.mock as m\nm.patch = other",
            _CAPTURE.replace("patch", "m.patch"),
            _COUNT,
            "log.info.call_args_list",
        ),
        (_PATCH, f"patch = other\n    {_CAPTURE}", _COUNT, "log.info.call_args_list"),
        (_PATCH, f"log = other\n    {_CAPTURE}", _COUNT, "log.info.call_args_list"),
        (_PATCH, "with patch('app.log', replacement) as log:\n        emit()", _COUNT, "log.info.call_args_list"),
        (_PATCH, "with patch('app.log', new_callable=Fake) as log:\n        emit()", _COUNT, "log.info.call_args_list"),
        (_PATCH, "with patch(*replacement) as log:\n        emit()", _COUNT, "log.info.call_args_list"),
        (_PATCH, f"{_CAPTURE}\n        app.log.info.call_args_list.clear()", _COUNT, "log.info.call_args_list"),
        (_PATCH, f"{_CAPTURE}\n        inspect(log)", _COUNT, "log.info.call_args_list"),
        (_PATCH, f"{_CAPTURE}\n        app.log.info.call_args_list = []", _COUNT, "log.info.call_args_list"),
        (_PATCH, f"{_CAPTURE}\n        alias = log", _COUNT, "log.info.call_args_list"),
        (_PATCH, f"{_CAPTURE}\n        import app", _COUNT, "log.info.call_args_list"),
        (_PATCH, f"{_CAPTURE}\n        from app import logger", _COUNT, "log.info.call_args_list"),
        (
            _PATCH,
            (
                "with patch('app.log') as log:\n"
                "        from app import log as logger\n"
                "        setattr(logger, 'info', Recorder())\n"
                "        emit()"
            ),
            _COUNT,
            "log.info.call_args_list",
        ),
        (_PATCH, f"{_CAPTURE}\n        record(other)", _COUNT, "log.info.call_args_list"),
        (_PATCH, f"{_CAPTURE}\n        record(target=other)", _COUNT, "log.info.call_args_list"),
        (_PATCH, f"{_CAPTURE}\n        callbacks[0]()", _COUNT, "log.info.call_args_list"),
        (_PATCH, f"{_CAPTURE}\n        log.info.call_args_list.clear()", _COUNT, "log.info.call_args_list"),
        (
            _PATCH,
            f"{_CAPTURE}\n        child = log.info\n        child.call_count = 2",
            _COUNT,
            "log.info.call_args_list",
        ),
        (_PATCH, f"{_CAPTURE}\n    log.info.call_count = 2", _COUNT, "log.info.call_args_list"),
        (_PATCH, _CAPTURE, "assert log.info.call_count == 0", "log.info.call_args_list"),
        (_PATCH, _CAPTURE, "assert log.info.call_count <= 2", "log.info.call_args_list"),
        (_PATCH, _CAPTURE, "assert log.info.call_count == expected", "log.info.call_args_list"),
        (_PATCH, _CAPTURE, "assert log.info.call_count == True", "log.info.call_args_list"),
        (_PATCH, _CAPTURE, f"{_COUNT}\n    log.reset_mock()", "log.info.call_args_list"),
        (_PATCH, _CAPTURE, f"{_COUNT}\n    log = other", "log.info.call_args_list"),
        (_PATCH, _CAPTURE, _COUNT, "log.warning.call_args_list"),
        (_PATCH, _CAPTURE, _COUNT, "log.info.await_args_list"),
        (_PATCH, _CAPTURE, _COUNT, "log.info.call_args_list[2:]"),
        (_PATCH, _CAPTURE, _COUNT, "log.info.call_args_list if entry.kwargs"),
        ("from unittest.mock import Mock", "log = Mock(info=other)\n    emit(log)", _COUNT, "log.info.call_args_list"),
        (
            "from unittest.mock import Mock",
            "log = Mock()\n    alias = log\n    emit(alias)",
            _COUNT,
            "log.info.call_args_list",
        ),
    ],
)
def test_keeps_warnings_when_a_mock_count_cannot_prove_the_history(
    tmp_path: Path, imports: str, setup: str, count: str, history: str
) -> None:
    source = f"""\
{imports}

def test_logs():
    {setup}
    {count}
    assert all(entry.args[0] == 'paid' for entry in {history})
"""
    [finding] = _analyze(tmp_path, source)
    assert finding.code == "SARJ817"


def test_a_predicate_can_empty_the_history_before_the_next_check(tmp_path: Path) -> None:
    source = f"""\
{_PATCH}

def test_logs():
    {_CAPTURE}
    {_COUNT}
    assert all((log.info.call_args_list.clear() or entry.args[0]) == 'paid' for entry in log.info.call_args_list)
    assert all(entry.kwargs['team'] == 42 for entry in log.info.call_args_list)
"""
    assert [finding.line for finding in _analyze(tmp_path, source)] == [7, 8]


@pytest.mark.parametrize(
    "setup",
    [
        "rows = 4 * ['OPEN']",
        "rows = +2 * ['OPEN']",
        "rows = ['OPEN'] * +2",
        "rows = 3 * (1,)",
        "rows = 2 * 'tea'",
        "rows = 'tea' * 2",
        "rows = range(2, 5)",
        "rows = range(5, 2, -1)",
        "rows = range(-5, -2)",
        "rows = range(-2, -5, -1)",
        "rows = range(0, REPEATS)",
        "count = 3\n    rows = [store.run() for _ in range(count)]",
        "rows = []\n    for number in range(5, 2, -1):\n        rows.append(number)",
        "rows = []\n    for token in 2 * ['a']:\n        rows.append(token)",
        "rows = []\n    for number in range(3):\n        rows.append(number)\n        if store:\n            break",
        "rows = list(map(store.combine, ('OP', 'OP'), ('EN', 'EN')))",
        "rows = list(map(store.decode, ['OPEN'] * 2, strict=True))",
        "rows = map(store.decode, range(3))",
    ],
)
def test_ignores_proven_repetition_ranges_appends_and_builtin_map(tmp_path: Path, setup: str) -> None:
    source = f"{_HEAD}    {setup}\n    assert all(row.state == 1 for row in rows)\n"

    assert _analyze(tmp_path, source) == []


@pytest.mark.parametrize(
    "setup",
    [
        "rows = ['OPEN'] * 0",
        "rows = 0 * ['OPEN']",
        "rows = ['OPEN'] * -1",
        "rows = -1 * ['OPEN']",
        "rows = ['OPEN'] * False",
        "rows = False * ['OPEN']",
        "rows = ['OPEN'] * True",
        "rows = True * ['OPEN']",
        "rows = [] * 4",
        "rows = 4 * []",
        "rows = () * 4",
        "rows = '' * 4",
        "rows = [1] * 2 * 0",
        "rows = ([1] * 0) * 2",
        "rows = range(0)",
        "rows = range(-3)",
        "rows = range(5, 2)",
        "rows = range(2, 2)",
        "rows = range(2, 5, -1)",
        "rows = range(5, 2, 1)",
        "rows = range(1, 5, 0)",
        "rows = range()",
        "rows = range(True)",
        "rows = range(False)",
        "rows = range(1, REPEATS)",
        "rows = range(REPEATS, 0)",
        "rows = range(*store.bounds)",
        "REPEATS = 0\n    rows = [store.run() for _ in range(REPEATS)]",
        "rows = []\n    if store:\n        rows.append(1)",
        "rows = []\n    try:\n        rows.append(store.load())\n    except RuntimeError:\n        pass",
        "rows = []\n    match store:\n        case 1:\n            rows.append(1)",
        "rows = []\n    for number in range(0):\n        rows.append(number)",
        "rows = []\n    for number in range(5, 2):\n        rows.append(number)",
        "rows = []\n    for number in []:\n        rows.append(number)",
        "rows = []\n    for number in range(count):\n        rows.append(number)",
        "rows = []\n    for number in range(3):\n        if store:\n            continue\n        rows.append(number)",
        "rows = []\n    for number in range(3):\n        if store:\n            break\n        rows.append(number)",
        "rows = []\n    rows.append(1) if store else None",
        "rows = []\n    store and rows.append(1)",
        "rows = []\n    rows.append(1)\n    rows = store.load()",
        "rows = list(map(store.combine, ('OP', 'OP'), store.load()))",
        "rows = list(map(store.decode, ['OPEN'] * 0))",
        "rows = list(map(store.decode, ('OP', 'OP'), *store.extra))",
        "rows = list(map(store.decode, ('OP', 'OP'), **store.options))",
        "rows = list(map(store.decode))",
        "rows = [x for map in [store.fake] for x in map(store.decode, (1, 2))]",
        "rows = [x for range in [store.fake] for x in range(3)]",
    ],
)
def test_reports_empty_or_conditional_repetition_ranges_appends_and_map(tmp_path: Path, setup: str) -> None:
    source = f"{_HEAD}    {setup}\n    assert all(row.state == 1 for row in rows)\n"

    [finding] = _analyze(tmp_path, source)
    assert finding.code == "SARJ817"


@pytest.mark.parametrize(
    ("header", "setup"),
    [
        ("from elsewhere import map", "values = list(map(decode, ('OPEN', 'open')))"),
        ("map = custom_map", "values = list(map(decode, ('OPEN', 'open')))"),
        ("from elsewhere import *", "values = list(map(decode, ('OPEN', 'open')))"),
        ("def swap():\n    global map\n    map = custom_map", "values = list(map(decode, ('OPEN', 'open')))"),
        ("from elsewhere import range", "values = [decode(i) for i in range(3)]"),
        ("from elsewhere import list", "values = list(map(decode, ('OPEN', 'open')))"),
    ],
)
def test_reports_shadowed_builtins_in_evidence(tmp_path: Path, header: str, setup: str) -> None:
    source = f"""\
{header}

def test_values() -> None:
    {setup}
    assert all(value == "open" for value in values)
"""
    [finding] = _analyze(tmp_path, source)
    assert finding.code == "SARJ817"


def test_builtin_map_shadowed_only_in_sibling_test_stays_unshadowed(tmp_path: Path) -> None:
    source = """\
def test_other(map) -> None:
    assert map

def test_values(decode) -> None:
    values = list(map(decode, ("OPEN", "open")))
    assert all(value == "open" for value in values)
"""
    assert _analyze(tmp_path, source) == []


@pytest.mark.parametrize(
    ("imports", "setup"),
    [
        (
            "from concurrent.futures import ThreadPoolExecutor",
            (
                "with ThreadPoolExecutor(max_workers=4) as pool:\n"
                "        results = list(pool.map(run_hygiene, [hygiene_repo] * 4))"
            ),
        ),
        (
            "from concurrent.futures import ProcessPoolExecutor as Pool",
            "with Pool(max_workers=2) as pool:\n        results = list(pool.map(label, range(3)))",
        ),
        (
            "import concurrent.futures",
            (
                "with concurrent.futures.ThreadPoolExecutor() as pool:\n"
                "        results = list(pool.map(label, ('a', 'b'), timeout=5, chunksize=2, buffersize=4))"
            ),
        ),
        (
            "import concurrent.futures as cf",
            "with cf.ProcessPoolExecutor() as pool:\n        results = list(pool.map(combine, ('a',), ('b',)))",
        ),
        (
            "from concurrent.futures import ThreadPoolExecutor",
            (
                "pool = ThreadPoolExecutor(max_workers=2)\n"
                "    with pool:\n"
                "        results = list(pool.map(label, ['a'] * 2))"
            ),
        ),
        (
            "from concurrent.futures import ThreadPoolExecutor",
            (
                "pool: ThreadPoolExecutor = ThreadPoolExecutor(max_workers=2)\n"
                "    results = list(pool.map(label, 2 * ['a']))"
            ),
        ),
        (
            "from concurrent.futures import ThreadPoolExecutor",
            "results = list(ThreadPoolExecutor(max_workers=2).map(label, ['a'] * 2))",
        ),
        (
            "from concurrent.futures import ThreadPoolExecutor",
            "with ThreadPoolExecutor(max_workers=2) as pool:\n        results = pool.map(label, ['a'] * 2)",
        ),
    ],
)
def test_ignores_unshadowed_executor_map_with_proven_non_empty_iterables(
    tmp_path: Path, imports: str, setup: str
) -> None:
    source = f"""\
{imports}

def test_pool_map(hygiene_repo, run_hygiene, label, combine) -> None:
    {setup}
    assert all(result.returncode == 0 for result in results)
"""
    assert _analyze(tmp_path, source) == []


_TPE: Final = "from concurrent.futures import ThreadPoolExecutor"


@pytest.mark.parametrize(
    ("imports", "setup"),
    [
        (
            _TPE,
            (
                "with ThreadPoolExecutor(max_workers=2) as pool:\n"
                "        values = list(pool.map(combine, ('OP', 'OP'), load_suffixes()))"
            ),
        ),
        (
            _TPE,
            "with ThreadPoolExecutor(max_workers=2) as pool:\n        values = list(pool.map(decode, ['OPEN'] * -1))",
        ),
        (
            _TPE,
            "with ThreadPoolExecutor(max_workers=2) as pool:\n        values = list(pool.map(decode, ['OPEN'] * 0))",
        ),
        (
            _TPE,
            "with ThreadPoolExecutor(max_workers=2) as pool:\n        values = list(pool.map(decode))",
        ),
        (
            _TPE,
            (
                "with ThreadPoolExecutor(max_workers=2) as pool:\n"
                "        values = list(pool.map(decode, ['OPEN'], *extra))"
            ),
        ),
        (
            _TPE,
            (
                "with ThreadPoolExecutor(max_workers=2) as pool:\n"
                "        values = list(pool.map(decode, ['OPEN'], **opts))"
            ),
        ),
        (
            _TPE,
            (
                "with ThreadPoolExecutor(max_workers=2) as pool:\n"
                "        values = list(pool.map(decode, ['OPEN'], unknown=1))"
            ),
        ),
        (
            "from elsewhere import ThreadPoolExecutor",
            "with ThreadPoolExecutor(max_workers=2) as pool:\n        values = list(pool.map(decode, ['OPEN'] * 2))",
        ),
        (
            "from elsewhere import CustomMapper",
            "with CustomMapper() as pool:\n        values = list(pool.map(decode, ['OPEN'] * 2))",
        ),
        (
            f"{_TPE}\nfrom elsewhere import *",
            "with ThreadPoolExecutor(max_workers=2) as pool:\n        values = list(pool.map(decode, ['OPEN'] * 2))",
        ),
        (
            f"{_TPE}\nThreadPoolExecutor = FakePool",
            "with ThreadPoolExecutor(max_workers=2) as pool:\n        values = list(pool.map(decode, ['OPEN'] * 2))",
        ),
        (
            f"{_TPE}\nThreadPoolExecutor.map = fake_map",
            "with ThreadPoolExecutor(max_workers=2) as pool:\n        values = list(pool.map(decode, ['OPEN'] * 2))",
        ),
        (
            "import concurrent.futures as cf\ncf.ThreadPoolExecutor = FakePool",
            "with cf.ThreadPoolExecutor() as pool:\n        values = list(pool.map(decode, ['OPEN'] * 2))",
        ),
        (
            f"from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    {_TPE}",
            "with ThreadPoolExecutor(max_workers=2) as pool:\n        values = list(pool.map(decode, ['OPEN'] * 2))",
        ),
        (
            f"{_TPE}\ndef swap():\n    global ThreadPoolExecutor\n    ThreadPoolExecutor = FakePool",
            "with ThreadPoolExecutor(max_workers=2) as pool:\n        values = list(pool.map(decode, ['OPEN'] * 2))",
        ),
        (
            _TPE,
            (
                "ThreadPoolExecutor = FakePool\n"
                "    with ThreadPoolExecutor(max_workers=2) as pool:\n"
                "        values = list(pool.map(decode, ['OPEN'] * 2))"
            ),
        ),
        (
            _TPE,
            (
                "with ThreadPoolExecutor(max_workers=2) as pool:\n"
                "        pool = DroppingPool()\n"
                "        values = list(pool.map(decode, ['OPEN'] * 2))"
            ),
        ),
        (
            _TPE,
            (
                "with ThreadPoolExecutor(max_workers=2) as pool:\n"
                "        pool.map = fake_map\n"
                "        values = list(pool.map(decode, ['OPEN'] * 2))"
            ),
        ),
        (
            _TPE,
            (
                "with ThreadPoolExecutor(max_workers=2) as pool:\n"
                "        setattr(pool, 'map', fake_map)\n"
                "        values = list(pool.map(decode, ['OPEN'] * 2))"
            ),
        ),
        (
            _TPE,
            (
                "with ThreadPoolExecutor(max_workers=2) as pool:\n"
                "        pool.__dict__['map'] = fake_map\n"
                "        values = list(pool.map(decode, ['OPEN'] * 2))"
            ),
        ),
        (
            _TPE,
            (
                "with ThreadPoolExecutor(max_workers=2) as pool:\n"
                "        alias = pool\n"
                "        alias.map = fake_map\n"
                "        values = list(pool.map(decode, ['OPEN'] * 2))"
            ),
        ),
        (
            _TPE,
            (
                "alias = pool = ThreadPoolExecutor(max_workers=2)\n"
                "    alias.map = fake_map\n"
                "    values = list(pool.map(decode, ['OPEN'] * 2))"
            ),
        ),
        (
            _TPE,
            (
                "pool = ThreadPoolExecutor(max_workers=2)\n"
                "    with pool as active:\n"
                "        active.map = fake_map\n"
                "        values = list(pool.map(decode, ['OPEN'] * 2))"
            ),
        ),
        (
            _TPE,
            (
                "with ThreadPoolExecutor(max_workers=2) as pool:\n"
                "        sabotage(pool)\n"
                "        values = list(pool.map(decode, ['OPEN'] * 2))"
            ),
        ),
        (
            _TPE,
            (
                "with ThreadPoolExecutor(max_workers=2) as pool:\n"
                "        values = [x for pool in [DroppingPool()] for x in pool.map(decode, ['OPEN'] * 2)]"
            ),
        ),
        (
            _TPE,
            (
                "with ThreadPoolExecutor(max_workers=2) as pool:\n"
                "        def swap():\n"
                "            nonlocal pool\n"
                "            pool = DroppingPool()\n"
                "        swap()\n"
                "        values = list(pool.map(decode, ['OPEN'] * 2))"
            ),
        ),
        (
            f"{_TPE}\nfrom elsewhere import list",
            "with ThreadPoolExecutor(max_workers=2) as pool:\n        values = list(pool.map(decode, ['OPEN'] * 2))",
        ),
    ],
)
def test_reports_untrusted_or_possibly_empty_executor_map(tmp_path: Path, imports: str, setup: str) -> None:
    source = f"""\
{imports}

def test_pool_map(combine, decode, load_suffixes, extra, opts) -> None:
    {setup}
    assert all(value == "open" for value in values)
"""
    [finding] = _analyze(tmp_path, source)
    assert finding.code == "SARJ817"


@pytest.mark.parametrize(
    ("imports", "setup", "extra_assert"),
    [
        (
            _TPE,
            (
                "with ThreadPoolExecutor(max_workers=2) as pool:\n"
                "        results = pool.map(run_hygiene, ['repo'] * 2)\n"
                "        assert all(result.returncode == 0 for result in results)\n"
                "        assert all(result.status == 'clean' for result in results)"
            ),
            "",
        ),
        (
            "",
            (
                "results = map(parse, ('OPEN', 'open'))\n"
                "    assert all(result.kind == 'open' for result in results)\n"
                "    assert all(result.ok is True for result in results)"
            ),
            "",
        ),
        (
            "",
            (
                "results = map(parse, ('OPEN', 'open'))\n"
                "    for _ in range(2):\n"
                "        assert all(result.ok is True for result in results)"
            ),
            "",
        ),
        (
            "",
            (
                "results = map(parse, ('OPEN', 'open'))\n"
                "    _ = list(results)\n"
                "    assert all(result.ok is True for result in results)"
            ),
            "",
        ),
        (
            "",
            (
                "results = zip(('a', 'b'), ('c', 'd'))\n"
                "    assert all(a == 'a' for a, _ in results)\n"
                "    assert all(b == 'c' for _, b in results)"
            ),
            "",
        ),
        (
            f"{_TPE}\nWORKERS = 0",
            ("with ThreadPoolExecutor(max_workers=2) as pool:\n        values = list(pool.map(parse, range(WORKERS)))"),
            "    assert all(value == 'open' for value in values)",
        ),
        (
            "WORKERS: int = -2",
            "values = [parse(index) for index in range(WORKERS)]",
            "    assert all(value == 'open' for value in values)",
        ),
        (
            "WORKERS = compute_workers()",
            "values = [parse(index) for index in range(WORKERS)]",
            "    assert all(value == 'open' for value in values)",
        ),
        (
            "WORKERS = 2\nWORKERS = 0",
            "values = [parse(index) for index in range(WORKERS)]",
            "    assert all(value == 'open' for value in values)",
        ),
        (
            "",
            (
                "def helper() -> int:\n"
                "        count = 3\n"
                "        return count\n"
                "    values = [parse(index) for index in range(count)]"
            ),
            "    assert all(value == 'open' for value in values)",
        ),
        (
            "from contextlib import suppress",
            "values: list[str] = []\n    with suppress(ValueError):\n        values.append(parse())",
            "    assert all(value == 'open' for value in values)",
        ),
        (
            "",
            ("values: list[str] = []\n    assert all(value == 'open' for value in values)\n    values.append(parse())"),
            "",
        ),
        (
            "",
            ("values: list[str] = []\n    values.append(parse())\n    values.clear()"),
            "    assert all(value == 'open' for value in values)",
        ),
        (
            "",
            ("values: list[str] = []\n    values.append(parse())\n    values.pop()"),
            "    assert all(value == 'open' for value in values)",
        ),
        (
            "",
            ("values: list[str] = []\n    values.append(parse())\n    values.remove('open')"),
            "    assert all(value == 'open' for value in values)",
        ),
        (
            "",
            ("values: list[str] = []\n    values.append(parse())\n    del values[:]"),
            "    assert all(value == 'open' for value in values)",
        ),
        (
            "",
            ("values: list[str] = []\n    values.append(parse())\n    values[:] = []"),
            "    assert all(value == 'open' for value in values)",
        ),
        (
            "",
            ("values = backup = []\n    values.append(parse())\n    backup.clear()"),
            "    assert all(value == 'open' for value in values)",
        ),
        (
            f"{_TPE}\nfrom unittest.mock import patch",
            (
                "with patch.object(ThreadPoolExecutor, 'map', return_value=iter(())):\n"
                "        with ThreadPoolExecutor(max_workers=2) as pool:\n"
                "            values = list(pool.map(parse, ['OPEN'] * 2))"
            ),
            "    assert all(value == 'open' for value in values)",
        ),
        (
            f"{_TPE}\nfrom unittest.mock import patch as swap",
            (
                "with swap('concurrent.futures.ThreadPoolExecutor.map', return_value=iter(())):\n"
                "        with ThreadPoolExecutor(max_workers=2) as pool:\n"
                "            values = list(pool.map(parse, ['OPEN'] * 2))"
            ),
            "    assert all(value == 'open' for value in values)",
        ),
        (
            _TPE,
            (
                "monkeypatch.setattr(ThreadPoolExecutor, 'map', lambda *a: iter(()))\n"
                "    with ThreadPoolExecutor(max_workers=2) as pool:\n"
                "        values = list(pool.map(parse, ['OPEN'] * 2))"
            ),
            "    assert all(value == 'open' for value in values)",
        ),
        (
            "",
            (
                "monkeypatch.setattr(builtins, 'map', lambda *a: iter(()))\n"
                "    values = list(map(parse, ('OPEN', 'open')))"
            ),
            "    assert all(value == 'open' for value in values)",
        ),
    ],
)
def test_reports_round2_exhausted_iterators_module_constants_nested_defs_and_patches(
    tmp_path: Path, imports: str, setup: str, extra_assert: str
) -> None:
    source = f"""\
{imports}

def test_round2(run_hygiene, parse, monkeypatch, builtins, count: int = 0) -> None:
    {setup}
{extra_assert}
"""
    [finding] = _analyze(tmp_path, source)
    assert finding.code == "SARJ817"


@pytest.mark.parametrize(
    ("imports", "body"),
    [
        (
            _TPE,
            (
                "with ThreadPoolExecutor(max_workers=2) as pool:\n"
                "        results = list(pool.map(run_hygiene, ['repo'] * 2))\n"
                "    assert all(result.returncode == 0 for result in results)\n"
                "    assert all(result.status == 'clean' for result in results)"
            ),
        ),
        (
            "",
            (
                "results = list(map(parse, ('OPEN', 'open')))\n"
                "    assert all(result.kind == 'open' for result in results)\n"
                "    assert all(result.ok is True for result in results)"
            ),
        ),
        (
            f"{_TPE}\nWORKERS = 2",
            (
                "with ThreadPoolExecutor(max_workers=2) as pool:\n"
                "        values = list(pool.map(parse, range(WORKERS)))\n"
                "    assert all(value == 'open' for value in values)"
            ),
        ),
        (
            "from config import WORKERS",
            (
                "values = [parse(index) for index in range(WORKERS)]\n"
                "    assert all(value == 'open' for value in values)"
            ),
        ),
    ],
)
def test_ignores_materialized_reused_results_and_positive_module_constants(
    tmp_path: Path, imports: str, body: str
) -> None:
    source = f"""\
{imports}

def test_round2_good(run_hygiene, parse) -> None:
    {body}
"""
    assert _analyze(tmp_path, source) == []


def test_reports_decorator_patched_executor_map(tmp_path: Path) -> None:
    source = f"""\
{_TPE}
from unittest.mock import patch

@patch.object(ThreadPoolExecutor, "map", return_value=iter(()))
def test_patched(_mock_map, parse) -> None:
    with ThreadPoolExecutor(max_workers=2) as pool:
        values = list(pool.map(parse, ["OPEN"] * 2))
    assert all(value == "open" for value in values)
"""
    [finding] = _analyze(tmp_path, source)
    assert finding.code == "SARJ817"


@pytest.mark.parametrize(
    ("imports", "body"),
    [
        (
            _TPE,
            (
                "with ThreadPoolExecutor(max_workers=2) as pool:\n"
                "        results = pool.map(run_hygiene, ['repo'])\n"
                "        assert any(result.returncode == 0 for result in results)\n"
                "        assert all(result.status == 'clean' for result in results)"
            ),
        ),
        (
            "",
            (
                "results = map(decode, ('OPEN',))\n"
                "    first = next(results)\n"
                "    assert first == 'open'\n"
                "    assert all(value == 'closed' for value in results)"
            ),
        ),
        (
            "",
            (
                "values = [emit_status()]\n"
                "    assert values[0] == 'open'\n"
                "    values.clear()\n"
                "    assert all(value == 'closed' for value in values)"
            ),
        ),
        (
            "",
            (
                "values = [emit_status()]\n"
                "    assert values[0] == 'open'\n"
                "    values.clear()\n"
                "    assert all(value == 'closed' for value in values[1:])"
            ),
        ),
        (
            "",
            (
                "values: list[str] = []\n"
                "    values.append(emit_status())\n"
                "    alias = values\n"
                "    alias.clear()\n"
                "    assert all(value == 'closed' for value in values)"
            ),
        ),
        (
            "",
            (
                "values: list[str] = []\n"
                "    values.append(emit_status())\n"
                "    first_alias = values\n"
                "    second_alias = first_alias\n"
                "    second_alias.clear()\n"
                "    assert all(value == 'closed' for value in values)"
            ),
        ),
        (
            "",
            (
                "values = [emit_status()]\n"
                "    alias = values\n"
                "    values.clear()\n"
                "    assert all(value == 'closed' for value in alias)"
            ),
        ),
        (
            "",
            (
                "values: list[str] = []\n"
                "    values.append(emit_status())\n"
                "    list.clear(values)\n"
                "    assert all(value == 'closed' for value in values)"
            ),
        ),
        (
            "",
            (
                "values: list[str] = []\n"
                "    values.append(emit_status())\n"
                "    list.pop(values)\n"
                "    assert all(value == 'closed' for value in values)"
            ),
        ),
    ],
)
def test_reports_round3_read_before_exhaustion_or_clear_and_alias_clear(
    tmp_path: Path, imports: str, body: str
) -> None:
    source = f"""\
{imports}

def test_round3(run_hygiene, decode, emit_status) -> None:
    {body}
"""
    [finding] = _analyze(tmp_path, source)
    assert finding.code == "SARJ817"


def test_ignores_materialized_pool_map_after_any(tmp_path: Path) -> None:
    source = f"""\
{_TPE}

def test_materialized_any_then_all(run_hygiene) -> None:
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run_hygiene, ["repo"]))
    assert any(result.returncode == 0 for result in results)
    assert all(result.status == "clean" for result in results)
"""
    assert _analyze(tmp_path, source) == []


@pytest.mark.parametrize(
    "body",
    [
        (
            "values = load_items()\n"
            "    header = values.pop(0)\n"
            "    assert header == 'header'\n"
            "    assert len(values) == 2\n"
            "    assert all(value == 'open' for value in values)"
        ),
        (
            "values = load_items()\n"
            "    values.clear()\n"
            "    assert len(values) == 2\n"
            "    assert all(value == 'open' for value in values)"
        ),
        (
            "values = load_items()\n"
            "    header = values.pop(0)\n"
            "    remaining = len(values)\n"
            "    assert remaining == 2\n"
            "    assert all(value == 'open' for value in values)"
        ),
    ],
)
def test_ignores_shrunk_collection_when_rechecked_after_shrink(tmp_path: Path, body: str) -> None:
    source = f"""\
def test_rechecked(load_items) -> None:
    {body}
"""
    assert _analyze(tmp_path, source) == []


@pytest.mark.parametrize(
    "body",
    [
        (
            "values: list[str] = []\n"
            "    values.append(emit_status())\n"
            "    clear = values.clear\n"
            "    clear()\n"
            "    assert all(value == 'closed' for value in values)"
        ),
        (
            "values: list[str] = []\n"
            "    values.append(emit_status())\n"
            "    clear = values.clear\n"
            "    assert len(values) == 1\n"
            "    clear()\n"
            "    assert all(value == 'closed' for value in values)"
        ),
        (
            "values = load_items()\n"
            "    header = values.pop(0)\n"
            "    assert header == 'header'\n"
            "    assert all(value == 'open' for value in values)"
        ),
        (
            "values = load_items()\n"
            "    remaining = len(values)\n"
            "    _ = values.pop(0)\n"
            "    assert remaining == 2\n"
            "    assert all(value == 'open' for value in values)"
        ),
        (
            "values = load_items()\n"
            "    _ = values.pop(0)\n"
            "    assert len(values) == 2\n"
            "    values.clear()\n"
            "    assert all(value == 'open' for value in values)"
        ),
    ],
)
def test_reports_bound_shrink_method_and_stale_pre_shrink_checks(tmp_path: Path, body: str) -> None:
    source = f"""\
def test_round4(load_items, emit_status) -> None:
    {body}
"""
    [finding] = _analyze(tmp_path, source)
    assert finding.code == "SARJ817"


@pytest.mark.parametrize(
    "source",
    [
        """\
def test_pop_after_assert(store) -> None:
    rows = store.load()
    assert len(rows) == 2
    assert all(row.status == "ok" for row in rows)
    last = rows.pop()
    assert last.id == 2
""",
        """\
def test_clear_after_assert(make_row) -> None:
    rows = [make_row(1), make_row(2)]
    assert all(row.status == "ok" for row in rows)
    rows.clear()
    assert rows == []
""",
        """\
def test_del_after_assert(make_row) -> None:
    rows = [make_row(1), make_row(2)]
    assert all(row.status == "ok" for row in rows)
    del rows[0]
    assert len(rows) == 1
""",
        """\
def test_pop_then_assert_all_then_len(load_items) -> None:
    values = load_items()
    _ = values.pop(0)
    assert all(v == "open" for v in values)
    assert len(values) == 2
""",
        """\
from concurrent.futures import ThreadPoolExecutor

def test_concurrent_http_patch(client) -> None:
    def update(item_id):
        return client.patch(f"/items/{item_id}", json={"status": "open"})

    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(update, [1, 2, 3, 4]))
    assert all(r.status_code == 200 for r in responses)
""",
        """\
from concurrent.futures import ThreadPoolExecutor

def test_concurrent_gcs_upload(bucket) -> None:
    def upload(name):
        return bucket.object(name).upload(b"data")

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(upload, ["a", "b"]))
    assert all(r.ok is True for r in results)
""",
        """\
def test_pandas_map_with_len(df, CODE_TO_LABEL) -> None:
    labels = df["code"].map(CODE_TO_LABEL)
    assert len(labels) == 3
    assert all(label == "open" for label in labels)
""",
        """\
from multiprocessing import Pool

def test_mp_pool_map(compute) -> None:
    with Pool(2) as pool:
        rows = pool.map(compute, [1, 2])
    assert len(rows) == 2
    assert all(row == 1 for row in rows)
""",
        """\
from concurrent.futures import ThreadPoolExecutor

def test_other(FakePool) -> None:
    pool = FakePool()
    pool.max_workers = 1
    assert pool.max_workers == 1

def test_concurrent(run, repo) -> None:
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(run, [repo] * 4))
    assert all(r.returncode == 0 for r in results)
""",
        """\
def test_separate_annotation(make_row) -> None:
    rows: list[object]
    rows = [make_row(1), make_row(2)]
    assert all(row.status == "ok" for row in rows)
""",
        """\
def test_drain_while_after_assert(store) -> None:
    rows = store.load()
    assert len(rows) == 3
    assert all(row.status == "ok" for row in rows)
    while rows:
        item = rows.pop()
        store.process(item)
""",
        """\
def test_pop_in_for_after_assert(make_row) -> None:
    rows = [make_row(1), make_row(2), make_row(3)]
    assert all(row.status == "ok" for row in rows)
    for _ in range(3):
        item = rows.pop()
        assert item.ok
""",
        """\
def test_pop_in_loop_then_recheck(load_items) -> None:
    values = load_items()
    for _ in range(2):
        values.pop()
    assert len(values) == 1
    assert all(v == "ok" for v in values)
""",
        """\
from concurrent.futures import ThreadPoolExecutor

def test_annotated_pool(run) -> None:
    pool: ThreadPoolExecutor
    pool = ThreadPoolExecutor(max_workers=2)
    with pool:
        results = list(pool.map(run, [1, 2]))
    assert all(r == 1 for r in results)
""",
    ],
)
def test_ignores_judge_regression_controls(tmp_path: Path, source: str) -> None:
    assert _analyze(tmp_path, source) == []


@pytest.mark.parametrize(
    "source",
    [
        """\
def test_chained_clear() -> None:
    a = b = [1, 2]
    b.clear()
    assert all(x == 1 for x in a)
""",
        """\
def test_chained_map(decode) -> None:
    a = b = map(decode, ("OPEN", "open"))
    _ = list(b)
    assert all(x == "open" for x in a)
""",
        """\
from concurrent.futures import ThreadPoolExecutor

def test_chained_pool_clear(run) -> None:
    with ThreadPoolExecutor(max_workers=2) as pool:
        a = b = list(pool.map(run, [1, 2]))
    b.clear()
    assert all(x == 1 for x in a)
""",
        """\
def test_pop_then_assert_all_then_append_then_len(load_items) -> None:
    values = load_items()
    _ = values.pop(0)
    assert all(v == "open" for v in values)
    values.append("open")
    assert len(values) == 2
""",
        """\
from concurrent.futures import ThreadPoolExecutor

def test_mocker_patch_object(mocker, run) -> None:
    mocker.patch.object(ThreadPoolExecutor, "map", return_value=iter(()))
    with ThreadPoolExecutor(max_workers=2) as pool:
        values = list(pool.map(run, [1, 2]))
    assert all(v == "open" for v in values)
""",
        """\
def test_same_loop_pop(store) -> None:
    rows = store.load()
    assert len(rows) == 2
    for _ in range(3):
        assert all(r.status == "ok" for r in rows)
        rows.pop()
""",
        """\
def test_pop_assert_iadd_len(load_items) -> None:
    values = load_items()
    _ = values.pop(0)
    assert all(v == "open" for v in values)
    values += ["open"]
    assert len(values) == 1
""",
        """\
def test_pop_assert_slice_len(load_items) -> None:
    values = load_items()
    _ = values.pop(0)
    assert all(v == "open" for v in values)
    values[:] = ["open"]
    assert len(values) == 1
""",
        """\
from concurrent.futures import ThreadPoolExecutor
import unittest.mock as m

def test_alias_m_patch_object(run) -> None:
    with m.patch.object(ThreadPoolExecutor, "map", return_value=iter(())):
        with ThreadPoolExecutor(max_workers=2) as pool:
            values = list(pool.map(run, [1, 2]))
    assert all(v == 1 for v in values)
""",
    ],
)
def test_reports_judge_chained_alias_and_post_assert_growth_escapes(tmp_path: Path, source: str) -> None:
    [finding] = _analyze(tmp_path, source)
    assert finding.code == "SARJ817"
