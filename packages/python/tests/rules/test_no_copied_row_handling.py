from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Diagnostic
from sarj_python_lint.rules.no_copied_row_handling import NoCopiedRowHandling


_CONVERT = "return [row.to_shelf() for row in await cur.fetchall()]"
_MISSING = "if (row := await cur.fetchone()) is None: raise UnknownShelfError(shelf_id)"
_QUERIES = ("SELECT 1", "SELECT 2", "SELECT 3")


def _method(name: str, query: str, after: str, *, before: str = "") -> str:
    lines = [
        f"    async def {name}(self, shelf_id):",
        *([f"        {before}"] if before else []),
        "        async with self.pool.connection() as conn, conn.cursor(row_factory=class_row(Row)) as cur:",
        f"            await cur.execute({query})",
        *(f"            {line}" for line in after.splitlines()),
    ]
    return "\n".join(lines)


def _store(*methods: str, driver: str = "from psycopg.rows import class_row") -> str:
    return "\n".join((driver, "class ShelfStore:", *methods, ""))


def _copies(after: str) -> str:
    return _store(*(_method(f"read_{index}", f't"{query}"', after) for index, query in enumerate(_QUERIES)))


def _check(source: str, path: str = "app/shelf_store.py") -> list[Diagnostic]:
    return NoCopiedRowHandling().check(Path(path), source)


def test_documented_examples() -> None:
    verify_native_rule(NoCopiedRowHandling, analyze)


@pytest.mark.parametrize(
    "after",
    [
        pytest.param(_CONVERT, id="convert-every-row"),
        pytest.param("row = await cur.fetchone()\nreturn row.decrypt(self.key) if row else None", id="convert-one-row"),
        pytest.param(f"{_MISSING}\nreturn row", id="missing-row"),
        pytest.param("if cur.rowcount == 0: raise UnknownShelfError(shelf_id)", id="nothing-changed"),
        pytest.param("rows = await cur.fetchall()\nreturn Page(rows[:9], more=len(rows) > 9)", id="page"),
    ],
)
def test_reports_the_third_method_that_handles_rows_the_same_way(after: str) -> None:
    diagnostics = _check(_copies(after))

    assert [(item.code, item.message.split(";")[0]) for item in diagnostics] == [
        (
            "SARJ839",
            "`read_2` runs its query and handles the rows with the same code as `read_0` and `read_1`",
        )
    ]


def test_stays_silent_when_little_or_no_code_is_shared(subtests: pytest.Subtests) -> None:
    endings = {
        "fetched-rows": "return await cur.fetchall()",
        "one-function-around-the-fetch": "return one(await cur.fetchone())",
        "row-count": "return cur.rowcount == 1",
        "builtin": "return bool(await cur.fetchone())",
        "rows-by-key": "return {row.id: row for row in await cur.fetchall()}",
        "nothing": "pass",
        "commit": "await conn.commit()\nreturn cur.rowcount",
        "generator": "yield cur.to_shelf()",
        "second-query": f"await cur.execute('SELECT 4')\n{_CONVERT}",
    }
    for name, after in endings.items():
        with subtests.test(name):
            assert _check(_copies(after)) == []


def test_only_the_arguments_of_the_query_may_differ(subtests: pytest.Subtests) -> None:
    same = [_method(name, 't"SELECT 1"', _CONVERT) for name in ("first", "second")]
    prepared = _method("third", 't"SELECT {wanted}"', _CONVERT, before="wanted = sorted(shelf_id)")
    with subtests.test("work-before-the-connection"):
        assert len(_check(_store(*same, prepared))) == 1
    others = {
        "another-conversion": _method("third", 't"SELECT 1"', _CONVERT.replace("to_shelf", "to_summary")),
        "another-row-type": prepared.replace("class_row(Row)", "class_row(Other)"),
        "another-connection": prepared.replace("self.pool", "self.replica"),
        "another-argument-count": _method("third", '"SELECT %s", (shelf_id,)', _CONVERT),
        "another-error": _method("third", 't"SELECT 1"', f"{_MISSING}\nreturn row"),
    }
    for name, third in others.items():
        with subtests.test(name):
            assert _check(_store(*same, third)) == []


def test_reports_each_copy_after_the_second_once() -> None:
    methods = [_method(f"read_{index}", '"SELECT 1"', _CONVERT) for index in range(5)]

    assert [item.line for item in _check(_store(*methods))] == [11, 15, 19]


def test_synchronous_stores_are_compared() -> None:
    source = _copies(_CONVERT).replace("async ", "").replace("await ", "")

    assert len(_check(source)) == 1


def test_stays_silent_outside_one_postgres_store(subtests: pytest.Subtests) -> None:
    source = _copies(_CONVERT)
    first, second, third = (_method(name, '"SELECT 1"', _CONVERT) for name in ("a", "b", "c"))
    with subtests.test("two-copies"):
        assert _check(_store(first, second)) == []
    with subtests.test("copies-in-two-classes"):
        assert _check(_store(first, second, "class OtherStore:", third)) == []
    with subtests.test("another-driver"):
        assert _check(source.replace("psycopg.rows", "warehouse.rows")) == []
    with subtests.test("test-file"):
        assert _check(source, "tests/test_shelf_store.py") == []
    with subtests.test("another-receiver"):
        assert _check(source.replace("cur.execute", "self.runner.execute")) == []


def test_suppression_on_the_method_silences_it() -> None:
    source = _copies(_CONVERT).replace(
        "def read_2(self, shelf_id):", "def read_2(self, shelf_id):  # sarj-noqa: SARJ839 -- moves to another table"
    )

    assert _check(source) == []


_VALUES = '{"shelf": shelf_id, "days": days, "branch": self.branch}'


def _loans(*calls: str, statement: str = '_LOANS = "SELECT 1"') -> str:
    lines = [
        f"    async def read_{index}(self, cur, days, shelf_id):\n        {call}" for index, call in enumerate(calls)
    ]
    return "\n".join(("from psycopg.sql import SQL", statement, "class LoanStore:", *lines, ""))


@pytest.mark.parametrize(
    ("statement", "parameters"),
    [
        pytest.param("_LOANS", _VALUES, id="module-constant"),
        pytest.param("self.LOANS", "(shelf_id, days, days)", id="class-constant"),
        pytest.param("SQL(_LOANS).format(fields=SQL(_LOANS))", "[shelf_id, days, days]", id="composed-constant"),
        pytest.param("_LOANS", '{"shelf": shelf_id, "days": days, **_LOANS}', id="shared-mapping"),
    ],
)
def test_reports_the_same_parameters_for_one_shared_statement(statement: str, parameters: str) -> None:
    call = f"await cur.execute({statement}, {parameters})"

    diagnostics = _check(_loans(call, call))

    assert [(item.line, item.message.split(";")[0]) for item in diagnostics] == [
        (7, "This runs the same statement as `read_0` and writes out the same 3 parameters again")
    ]


def test_reports_the_same_parameters_in_two_classes() -> None:
    call = f"await cur.execute(_LOANS, {_VALUES})"

    source = _loans(call, call).replace("    async def read_1", "class Other:\n    async def read_1")

    assert len(_check(source)) == 1
    assert _check(source.replace("execute(_LOANS", "execute(self.LOANS")) == []


def test_stays_silent_when_the_statement_or_its_parameters_are_not_one_copy(subtests: pytest.Subtests) -> None:
    call = f"await cur.execute(_LOANS, {_VALUES})"
    pairs = {
        "other-values": (call, call.replace("days}", "days + 1}").replace("days,", "days + 1,")),
        "other-statement": (call, call.replace("_LOANS", "_RETURNS")),
        "two-parameters": ("await cur.execute(_LOANS, (shelf_id, days))",) * 2,
        "named-parameters": ("await cur.execute(_LOANS, days)",) * 2,
        "same-method": (f"{call}\n        {call}",),
        "text-in-the-call": (call.replace("_LOANS", '"SELECT 1"'),) * 2,
        "local-statement": (f"query = days.sql()\n        {call.replace('_LOANS', 'query')}",) * 2,
        "local-fragment": (call.replace("_LOANS", "SQL(_LOANS).format(where=days)"),) * 2,
        "shadowed-constant": (f"_LOANS = days.sql()\n        {call}",) * 2,
        "another-operation": (call.replace("execute", "publish"),) * 2,
    }
    for name, calls in pairs.items():
        with subtests.test(name):
            assert _check(_loans(*calls)) == []


def test_suppression_on_the_call_silences_the_repeated_parameters() -> None:
    call = f"await cur.execute(_LOANS, {_VALUES})"

    assert _check(_loans(call, f"{call}  # sarj-noqa: SARJ839 -- the second read is going away")) == []
