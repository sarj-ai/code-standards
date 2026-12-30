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
        pytest.param("_LOANS", "(shelf_id, days, self.branch)", id="attribute"),
        pytest.param("_LOANS", "[shelf_id, days, *cur]", id="unpacked-list"),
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
        "different-names": ("await cur.execute(_LOANS, (shelf_id, days, cur))",) * 2,
        "different-names-in-a-list": ("await cur.execute(_LOANS, [shelf_id, days, cur])",) * 2,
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


_READ = "SELECT {_FIELDS:q} FROM shelf"
_RETURNS = ("return await cur.fetchone()", "return await cur.fetchall()", "return len(await cur.fetchall())")


def _reads(*queries: str, options: str = "") -> str:
    methods = (
        _method(f"read_{index}", f"{query}{options}", after)
        for index, (query, after) in enumerate(zip(queries, _RETURNS, strict=True))
    )
    return _store(*methods, driver="from psycopg.sql import SQL\n_FIELDS = SQL('id, name')")


@pytest.mark.parametrize(
    "queries",
    [
        pytest.param(
            (f't"{_READ} WHERE id = {{shelf_id}}"', f't"{_READ}"', f't"{_READ} ORDER BY name LIMIT {{self.page}}"'),
            id="template",
        ),
        pytest.param(
            (
                '"SELECT id, name FROM shelf WHERE id = %s", (shelf_id,)',
                '"SELECT id, name  FROM shelf ORDER BY name"',
                '"select id, name from shelf where id = any(%(ids)s::uuid[])", {"ids": shelf_id}',
            ),
            id="text",
        ),
        pytest.param(
            (
                'SQL("SELECT {fields} FROM shelf WHERE id = %s").format(fields=_FIELDS), (shelf_id,)',
                'SQL("SELECT {fields} FROM shelf").format(fields=_FIELDS)',
                'SQL("SELECT {names} FROM shelf WHERE name = {name}").format(names=_FIELDS, name=shelf_id)',
            ),
            id="composed",
        ),
        pytest.param(
            (
                't"SELECT {self.fields:q} FROM shelf s JOIN hall h ON h.id = s.hall_id WHERE s.id = {shelf_id}"',
                't"SELECT {self.fields:q} FROM shelf s JOIN hall h ON h.id = s.hall_id"',
                't"SELECT {self.fields:q} FROM shelf s JOIN hall h ON h.id = s.hall_id OFFSET {self.skip}"',
            ),
            id="join",
        ),
    ],
)
def test_reports_the_third_read_that_changes_only_the_conditions(queries: tuple[str, str, str]) -> None:
    assert [(item.line, item.message.split(";")[0]) for item in _check(_reads(*queries))] == [
        (12, "`read_2` repeats the query of `read_0` and `read_1` and changes only its conditions")
    ]


def test_stays_silent_when_a_read_differs_before_its_conditions(subtests: pytest.Subtests) -> None:
    same = (f't"{_READ} WHERE id = {{shelf_id}}"', f't"{_READ}"')
    others = {
        "columns": 't"SELECT {_FIELDS:q}, status FROM shelf"',
        "fragment": 't"SELECT {_OTHER:q} FROM shelf"',
        "table": 't"SELECT {_FIELDS:q} FROM shelf_archive"',
        "alias": f't"{_READ} AS kept"',
        "join": f't"{_READ} JOIN hall ON hall.id = shelf.hall_id"',
        "distinct": 't"SELECT DISTINCT {_FIELDS:q} FROM shelf"',
        "group": f't"{_READ} GROUP BY id"',
        "union": f't"{_READ} UNION {_READ}"',
        "common-table": f't"WITH shelf AS (SELECT 1) {_READ}"',
        "row-lock": f't"{_READ} WHERE id = {{shelf_id}} FOR UPDATE"',
        "local-fragment": f't"{_READ} {{shelf_id:q}}"',
        "malformed": 't"SELECT {_FIELDS:q} FROM shelf WHERE ("',
        "named-statement": "_FIELDS",
        "update": 't"UPDATE shelf SET open = TRUE RETURNING {_FIELDS:q}"',
        "option": f't"{_READ}", prepare=False',
        "many": f't"{_READ}"',
    }
    for name, third in others.items():
        source = _reads(*same, third)
        with subtests.test(name):
            assert _check(source.replace("cur.execute", "cur.executemany") if name == "many" else source) == []


def test_stays_silent_when_every_copy_holds_a_value_before_its_conditions(subtests: pytest.Subtests) -> None:
    queries = {
        "placeholder": '"SELECT %s FROM shelf", (shelf_id,)',
        "join-value": f't"{_READ} JOIN hall ON hall.id = {{shelf_id}}"',
        "local-table": 't"SELECT {_FIELDS:q} FROM {shelf_id:i}"',
        "positional-field": 'SQL("SELECT {} FROM shelf").format(_FIELDS)',
        "unknown-field": 'SQL("SELECT {fields} FROM shelf").format(**shelf_id)',
        "no-table": '"SELECT 1"',
    }
    for name, query in queries.items():
        with subtests.test(name):
            assert _check(_reads(query, query, query)) == []


def test_reads_need_the_same_cursor_and_one_fetch(subtests: pytest.Subtests) -> None:
    source = _reads(*[f't"{_READ}"'] * 3)
    with subtests.test("reported"):
        assert len(_check(source)) == 1
    with subtests.test("row-type"):
        assert _check(source[::-1].replace("Row"[::-1], "Other"[::-1], 1)[::-1]) == []
    with subtests.test("no-fetch"):
        assert _check(source.replace(_RETURNS[2], "return cur.rowcount")) == []
    with subtests.test("two-fetches"):
        assert _check(source.replace(_RETURNS[2], f"await cur.fetchone()\n            {_RETURNS[2]}")) == []


def test_a_method_is_reported_once_when_its_read_and_its_handling_are_both_copied() -> None:
    methods = [_method(f"read_{index}", '"SELECT id FROM shelf"', _CONVERT) for index in range(3)]

    assert [item.message.split(" and ")[0] for item in _check(_store(*methods))] == ["`read_2` runs its query"]
