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
