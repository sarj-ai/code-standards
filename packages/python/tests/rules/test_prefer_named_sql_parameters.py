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
        'cursor.execute(SQL("SELECT %s, {p}").format(p=part, q=rows), (item.id, item.id))',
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


_FRAGMENT = '_FRAG = "o = %s AND i = %s"\n'
_FRAGMENT_QUERY = 'cursor.execute(SQL("SELECT %s, {f}").format(f=SQL(_FRAG)), (item.o, item.o, item.i))'


def _bound_fragment_source(prelude: str, statement: str = _FRAGMENT_QUERY, body: str = "", suffix: str = "") -> str:
    return (
        "from typing import Final, LiteralString\nfrom psycopg import Cursor\nfrom psycopg.sql import SQL\n"
        + prelude
        + f"\ndef read(cursor: Cursor, item):\n{body}    {statement}\n"
        + suffix
    )


@pytest.mark.parametrize(
    ("prelude", "statement", "body"),
    [
        (_FRAGMENT, _FRAGMENT_QUERY, ""),
        ("", _FRAGMENT_QUERY, f"    {_FRAGMENT}"),
        ('_FRAG: Final[LiteralString] = (\n    "o = %s "\n    "AND i = %s"\n)\n', _FRAGMENT_QUERY, ""),
        (
            _FRAGMENT + '_QUERY: Final = SQL("SELECT %s, {f}").format(f=SQL(_FRAG))\n',
            "cursor.execute(_QUERY, (item.o, item.o, item.i))",
            "",
        ),
        ('_TEXT = "SELECT %s, %s"\n', "cursor.execute(SQL(_TEXT), (item.o, item.o))", ""),
    ],
)
def test_counts_placeholders_in_bound_sql_fragments(prelude: str, statement: str, body: str) -> None:
    (finding,) = PreferNamedSqlParameters().check(_PATH, _bound_fragment_source(prelude, statement, body))

    assert "repeat `item.o`" in finding.message


@pytest.mark.parametrize("width", [14, 15])
def test_width_threshold_counts_bound_fragment_placeholders(width: int) -> None:
    placeholders = ", ".join(["%s"] * (width - 2))
    values = ", ".join(str(index) for index in range(width))
    statement = f'cursor.execute(SQL("SELECT {placeholders}, {{f}}").format(f=SQL(_FRAG)), [{values}])'
    findings = PreferNamedSqlParameters().check(_PATH, _bound_fragment_source(_FRAGMENT, statement))

    assert len(findings) == (width == 15)


@pytest.mark.parametrize(
    ("prelude", "statement", "suffix"),
    [
        (_FRAGMENT + 'if __debug__:\n    _FRAG = "TRUE"\n', _FRAGMENT_QUERY, ""),
        (_FRAGMENT + '_FRAG += " AND TRUE"\n', _FRAGMENT_QUERY, ""),
        (_FRAGMENT + 'def reset():\n    global _FRAG\n    _FRAG = "TRUE"\n', _FRAGMENT_QUERY, ""),
        (_FRAGMENT + "del _FRAG\n", _FRAGMENT_QUERY, ""),
        ("", _FRAGMENT_QUERY, _FRAGMENT),
        ("_FRAG: str\n", _FRAGMENT_QUERY, ""),
        ('_FRAG = f"o = %s AND i = {1}"\n', _FRAGMENT_QUERY, ""),
        ('_A = "o = %s "\n_B = "AND i = %s"\n_FRAG = _A + _B\n', _FRAGMENT_QUERY, ""),
        ('_OTHER = "o = %s AND i = %s"\n_FRAG = _OTHER\n', _FRAGMENT_QUERY, ""),
        ("from fragments import _FRAG\n", _FRAGMENT_QUERY, ""),
        ("from fragments import *\n" + _FRAGMENT, _FRAGMENT_QUERY, ""),
        (_FRAGMENT, _FRAGMENT_QUERY.replace("SQL(_FRAG)", "SQL(item.FRAG)"), ""),
        ('_FRAG = "o = %(o)s AND i = %s"\n', _FRAGMENT_QUERY.replace("item.o, item.o, ", "item.o, "), ""),
        (_FRAGMENT, _FRAGMENT_QUERY.replace("item.o, item.o", "item.p, item.o"), ""),
    ],
)
def test_abstains_on_unbound_mutated_or_unrepeated_fragments(prelude: str, statement: str, suffix: str) -> None:
    source = _bound_fragment_source(prelude, statement, suffix=suffix)

    assert PreferNamedSqlParameters().check(_PATH, source) == []


_SEQUENCE = (
    '_A: Final[LiteralString] = (\n    "INSERT INTO t (o, s) "\n    "VALUES (%s, %s)"\n)\n_B = " WHERE o = %s"\n'
)
_SEQUENCE_IMPORTS = "from psycopg.sql import SQL, Composed, Identifier\n"
_SEQUENCE_QUERY = "cursor.execute(Composed([SQL(_A), SQL(_B)]), (item.o, item.s, item.o))"


def _sequence_source(
    statement: str = _SEQUENCE_QUERY, prelude: str = _SEQUENCE, imports: str = _SEQUENCE_IMPORTS
) -> str:
    return (
        "from typing import Final, LiteralString\nfrom psycopg import Cursor\n"
        + imports
        + prelude
        + f"\ndef read(cursor: Cursor, item, parts):\n    {statement}\n"
    )


@pytest.mark.parametrize(
    ("imports", "statement"),
    [
        (_SEQUENCE_IMPORTS, _SEQUENCE_QUERY),
        (_SEQUENCE_IMPORTS, 'cursor.execute(Composed([SQL("SELECT %s"), SQL(" WHERE o = %s")]), (item.o, item.o))'),
        (_SEQUENCE_IMPORTS, "cursor.execute(Composed((SQL(_A), SQL(_B))), (item.o, item.s, item.o))"),
        (
            "from psycopg import sql\n",
            "cursor.execute(sql.Composed([sql.SQL(_A), sql.SQL(_B)]), (item.o, item.s, item.o))",
        ),
    ],
)
def test_counts_placeholders_across_composed_sql_fragments(imports: str, statement: str) -> None:
    (finding,) = PreferNamedSqlParameters().check(_PATH, _sequence_source(statement, imports=imports))

    assert "repeat `item.o`" in finding.message


@pytest.mark.parametrize("width", [14, 15])
def test_width_threshold_counts_composed_fragment_placeholders(width: int) -> None:
    placeholders = ", ".join(["%s"] * (width - 1))
    values = ", ".join(str(index) for index in range(width))
    statement = f'cursor.execute(Composed([SQL("SELECT {placeholders}"), SQL(_B)]), [{values}])'
    findings = PreferNamedSqlParameters().check(_PATH, _sequence_source(statement))

    assert len(findings) == (width == 15)


@pytest.mark.parametrize(
    ("prelude", "statement", "imports"),
    [
        (_SEQUENCE, _SEQUENCE_QUERY.replace("SQL(_B)", "parts"), _SEQUENCE_IMPORTS),
        (_SEQUENCE, _SEQUENCE_QUERY.replace("SQL(_B)", 'Identifier("t")'), _SEQUENCE_IMPORTS),
        (_SEQUENCE, _SEQUENCE_QUERY.replace("[SQL(_A), SQL(_B)]", "parts"), _SEQUENCE_IMPORTS),
        (_SEQUENCE, _SEQUENCE_QUERY.replace("[SQL(_A), SQL(_B)]", "[*parts]"), _SEQUENCE_IMPORTS),
        (_SEQUENCE + 'if __debug__:\n    _B = "TRUE"\n', _SEQUENCE_QUERY, _SEQUENCE_IMPORTS),
        (_SEQUENCE + '_B += " AND TRUE"\n', _SEQUENCE_QUERY, _SEQUENCE_IMPORTS),
        (_SEQUENCE, _SEQUENCE_QUERY, "from psycopg.sql import SQL\nfrom other import Composed\n"),
        (_SEQUENCE, _SEQUENCE_QUERY.replace("SQL(_B)", 'SQL(" WHERE o = %(o)s")'), _SEQUENCE_IMPORTS),
        (_SEQUENCE, _SEQUENCE_QUERY.replace("SQL(_B)", 'SQL(" WHERE o % 2 = %s")'), _SEQUENCE_IMPORTS),
        (_SEQUENCE, _SEQUENCE_QUERY.replace("item.o, item.s, item.o", "item.p, item.s, item.o"), _SEQUENCE_IMPORTS),
        (
            _SEQUENCE,
            _SEQUENCE_QUERY.replace("item.o, item.s, item.o", "item.o, item.s, item.o, item.o"),
            _SEQUENCE_IMPORTS,
        ),
        (
            '_X = "INSERT INTO t (o, s) "\n_Y = "VALUES (%s, %s)"\n_A = _X + _Y\n_B = " WHERE o = %s"\n',
            _SEQUENCE_QUERY,
            _SEQUENCE_IMPORTS,
        ),
    ],
)
def test_abstains_on_unproven_or_unrepeated_composed_fragments(prelude: str, statement: str, imports: str) -> None:
    assert PreferNamedSqlParameters().check(_PATH, _sequence_source(statement, prelude, imports)) == []
