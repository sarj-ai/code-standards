from __future__ import annotations

from pathlib import Path

import pytest

from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.prefer_named_sql_parameters import PreferNamedSqlParameters


_PATH = Path("tests/test_store.py")
_HEADER = "from psycopg import Cursor\n\ndef write(cursor: Cursor, item, query, rows):\n"


def test_reports_repeated_expression_at_parameter_tuple() -> None:
    source = """from psycopg import AsyncCursor
from psycopg.sql import SQL as Query

def fragments(clauses):
    return list(map(Query, clauses))

async def create(cursor: AsyncCursor, variable):
    await cursor.execute(
        Query("INSERT INTO {table} (created_by, updated_by) VALUES (%s, %s)").format(table=Query("variable")),
        (variable.created_by, (variable.created_by)),
    )
"""
    (finding,) = PreferNamedSqlParameters().check(_PATH, source)

    assert (finding.line, finding.col) == (10, 9)
    assert finding.severity is Severity.WARNING
    assert "repeat `variable.created_by`" in finding.message


@pytest.mark.parametrize("width", [14, 15])
def test_width_threshold_for_positional_list(width: int) -> None:
    placeholders = ", ".join(["%s"] * width)
    values = ", ".join(str(index) for index in range(width))
    source = _HEADER + f'    cursor.execute("SELECT {placeholders}", [{values}])\n'
    findings = PreferNamedSqlParameters().check(_PATH, source)

    if width == 14:
        assert findings == []
    else:
        (finding,) = findings
        assert "15 positional SQL parameters" in finding.message


@pytest.mark.parametrize(
    "statement",
    [
        'cursor.execute("SELECT %(id)s, %(id)s", {"id": item.id})',
        'cursor.execute("SELECT %s, %s", (item.organization_id, item.suite_id))',
        'cursor.execute("SELECT %s, %s", (None, None))',
        'cursor.execute("SELECT %s, %s", (new_id(), new_id()))',
        'cursor.execute("SELECT %s, %s", (item.ids[new_id()], item.ids[new_id()]))',
        'cursor.execute("SELECT %s, %s", (item.id, *rows, item.id))',
        'cursor.execute("SELECT %s, %s", (item.id, item.id))  # sarj-noqa: SARJ780 -- positional binding example',
        "cursor.execute(\"SELECT %s, '%%s'\", (item.id, item.id))",
        'cursor.execute("SELECT %s, %b", (item.id, item.id))',
        "cursor.execute(query, (item.id, item.id))",
        'cursor.execute(query("SELECT %s, %s").format(), (item.id, item.id))',
        'cursor.executemany("SELECT %s, %s", rows)',
        'cursor.executemany("SELECT %s, %s", [*rows, (item.id, item.id)])',
        'cursor.executemany("SELECT %s", [(item.id,)] * 15)',
    ],
)
def test_abstains_without_a_proven_positional_binding(statement: str) -> None:
    assert PreferNamedSqlParameters().check(_PATH, _HEADER + f"    {statement}\n") == []


def test_abstains_on_an_unproven_receiver() -> None:
    source = _HEADER + '    other = item.cursor()\n    other.execute("SELECT %s, %s", (item.id, item.id))\n'

    assert PreferNamedSqlParameters().check(_PATH, source) == []


def test_checks_a_directly_bound_sql_literal() -> None:
    source = _HEADER + '    statement = "SELECT %s, %s"\n    cursor.execute(statement, (item.id, item.id))\n'

    (finding,) = PreferNamedSqlParameters().check(_PATH, source)
    assert "repeat `item.id`" in finding.message


def test_abstains_on_a_reassigned_query() -> None:
    source = (
        _HEADER
        + """    statement = "SELECT %s, %s"
    if rows:
        statement = query
    cursor.execute(statement, (item.id, item.id))
"""
    )

    assert PreferNamedSqlParameters().check(_PATH, source) == []


def test_executemany_reports_once_for_literal_parameter_rows() -> None:
    source = (
        _HEADER
        + """    cursor.executemany(
        "SELECT %s, %s",
        [
            (item.created_by, item.updated_by),
            (item.id, item.id),
            (item.key, item.key),
        ],
    )
"""
    )
    (finding,) = PreferNamedSqlParameters().check(_PATH, source)

    assert (finding.line, finding.col) == (8, 13)
    assert "repeat `item.id`" in finding.message


def test_executemany_ignores_the_number_of_parameter_rows() -> None:
    rows = ", ".join(["(item.id,)"] * 15)
    source = _HEADER + f'    cursor.executemany("SELECT %s", [{rows}])\n'

    assert PreferNamedSqlParameters().check(_PATH, source) == []
