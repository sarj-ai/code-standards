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
    assert finding.severity is Severity.ERROR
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


_COMPOSED_HEADER = """from psycopg import Cursor
from psycopg.sql import SQL, Identifier

part = SQL("v = %s")

def read(cursor: Cursor, item, rows):
    cursor.execute(SQL("SELECT 1 WHERE {p}").format(p=part), (item.version,))
"""


@pytest.mark.parametrize(
    "statement",
    [
        'cursor.execute(SQL("SELECT %s::text IS NOT NULL AND {p}").format(p=part), (item.version, item.version))',
        'cursor.execute(SQL("SELECT {p} OR {p}").format(p=part), (item.version, item.version))',
        'cursor.execute(SQL("SELECT %s AND {p}").format(p=part, unused=part), (item.version, item.version))',
        "cursor.execute(SQL(\"SELECT '{{}}', %s, {1}, {0}\").format(SQL('1'), part), (item.version, item.version))",
        'cursor.execute(SQL("SELECT %s, {}").format(SQL("%% = %s")), (item.version, item.version))',
    ],
)
def test_counts_placeholders_in_literal_sql_fragments(statement: str) -> None:
    (finding,) = PreferNamedSqlParameters().check(_PATH, _COMPOSED_HEADER + f"    {statement}\n")

    assert "repeat `item.version`" in finding.message


@pytest.mark.parametrize("width", [14, 15])
def test_width_threshold_counts_fragment_placeholders(width: int) -> None:
    placeholders = ", ".join(["%s"] * (width - 1))
    values = ", ".join(str(index) for index in range(width))
    statement = f'cursor.execute(SQL("SELECT {placeholders}, {{p}}").format(p=part), [{values}])'
    findings = PreferNamedSqlParameters().check(_PATH, _COMPOSED_HEADER + f"    {statement}\n")

    assert len(findings) == (width == 15)


@pytest.mark.parametrize(
    "statement",
    [
        'cursor.execute(SQL("SELECT %s, {p} FROM {t}").format(p=part, t=Identifier("t")), (item.id, item.id))',
        'cursor.execute(SQL("SELECT %s, {p}").format(p=SQL(rows)), (item.id, item.id))',
        'cursor.execute(SQL("SELECT %s, {}").format(*rows), (item.id, item.id))',
        'cursor.execute(SQL("SELECT %s, {p}").format(p=SQL("%(id)s")), (item.id, item.id))',
        'cursor.execute(SQL("SELECT %s, {p}").format(p=SQL("%b")), (item.id, item.id))',
        'cursor.execute(SQL("SELECT %s, {p}").format(p=SQL("1"), q=rows), (item.id, item.id))',
        'cursor.execute(SQL("SELECT %s, {p}").format(p=part, **rows), (item.id, item.id))',
        'cursor.execute(SQL("SELECT %s, {p}").format(q=part), (item.id, item.id))',
        'cursor.execute(SQL("SELECT %s, {p!r}").format(p=part), (item.id, item.id))',
    ],
)
def test_abstains_on_unresolved_or_unsupported_fragments(statement: str) -> None:
    assert PreferNamedSqlParameters().check(_PATH, _COMPOSED_HEADER + f"    {statement}\n") == []


@pytest.mark.parametrize(
    "fragment",
    [
        'part = SQL("v = %s")\nif rows:\n    part = SQL("TRUE")\n',
        'from other import SQL as Fragment\npart = Fragment("v = %s")\n',
    ],
)
def test_abstains_on_an_ambiguous_or_unknown_fragment(fragment: str) -> None:
    source = (
        "from psycopg import Cursor\nfrom psycopg.sql import SQL\n"
        + fragment
        + "\ndef read(cursor: Cursor, item, rows):\n"
        + '    cursor.execute(SQL("SELECT %s AND {p}").format(p=part), (item.id, item.id))\n'
    )

    assert PreferNamedSqlParameters().check(_PATH, source) == []
