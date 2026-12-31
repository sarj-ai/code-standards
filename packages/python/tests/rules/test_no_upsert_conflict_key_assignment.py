from pathlib import Path
from typing import TYPE_CHECKING

from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_upsert_conflict_key_assignment import NoUpsertConflictKeyAssignment


if TYPE_CHECKING:
    import pytest


_STORE = Path("app/tag_store.py")
_INSERT = "INSERT INTO tag (name, org, note) VALUES (%s, %s, %s) "


def _columns(query: str, *, path: Path = _STORE, driver: str = "psycopg", prefix: str = "") -> list[str]:
    source = f"import {driver}\n\n\nasync def save(conn):\n    await conn.execute({prefix}'''{query}''')\n"
    return [finding.message.split("`")[1] for finding in NoUpsertConflictKeyAssignment().check(path, source)]


_REPORTED = {
    "excluded value": (_INSERT + "ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name RETURNING id", ["SET name"]),
    "lower case": ((_INSERT + "ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name").lower(), ["SET name"]),
    "stored value": (_INSERT + "ON CONFLICT (name) DO UPDATE SET name = tag.name", ["SET name"]),
    "aliased table": (
        "INSERT INTO public.tag AS t (name) VALUES (%s) ON CONFLICT (name) DO UPDATE SET name = t.name",
        ["SET name"],
    ),
    "one column of a composite key": (
        _INSERT + "ON CONFLICT (org, name) DO UPDATE SET note = EXCLUDED.note, org = EXCLUDED.org",
        ["SET org"],
    ),
    "every column of a composite key": (
        _INSERT + "ON CONFLICT (org, name) DO UPDATE SET org = EXCLUDED.org, name = EXCLUDED.name",
        ["SET org", "SET name"],
    ),
    "with a condition on the update": (
        _INSERT + "ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name WHERE tag.note IS NULL",
        ["SET name"],
    ),
    "inside a common table expression": (
        (
            "WITH saved AS (INSERT INTO tag (name) SELECT name FROM draft ON CONFLICT (name) DO UPDATE "
            "SET name = EXCLUDED.name RETURNING id) SELECT id FROM saved"
        ),
        ["SET name"],
    ),
}

_KEPT = {
    "other column": _INSERT + "ON CONFLICT (name) DO UPDATE SET note = EXCLUDED.note",
    "other column to itself": _INSERT + "ON CONFLICT (name) DO UPDATE SET created_at = tag.created_at",
    "nothing": _INSERT + "ON CONFLICT (name) DO NOTHING",
    "changes the key": _INSERT + "ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.note",
    "computes the key": _INSERT + "ON CONFLICT (name) DO UPDATE SET name = LOWER(EXCLUDED.name)",
    "partial index": _INSERT + "ON CONFLICT (name) WHERE note IS NULL DO UPDATE SET name = EXCLUDED.name",
    "expression index": _INSERT + "ON CONFLICT (org, LOWER(name)) DO UPDATE SET name = EXCLUDED.name",
    "named constraint": _INSERT + "ON CONFLICT ON CONSTRAINT tag_name_key DO UPDATE SET name = EXCLUDED.name",
    "column with another case": _INSERT + 'ON CONFLICT (name) DO UPDATE SET "Name" = EXCLUDED."Name"',
    "value from another table": (
        "INSERT INTO tag (name) SELECT name FROM draft ON CONFLICT (name) DO UPDATE "
        "SET name = (SELECT draft.name FROM draft LIMIT 1)"
    ),
    "key filled in at run time": "INSERT INTO tag (a) VALUES (%s) ON CONFLICT ({key}) DO UPDATE SET {column} = EXCLUDED.{column}",
    "part of the key filled in at run time": (
        "INSERT INTO tag (a) VALUES (%s) ON CONFLICT (a_{x}) DO UPDATE SET a_{y} = EXCLUDED.a_{y}"
    ),
    "value from a table filled in at run time": _INSERT + "ON CONFLICT (name) DO UPDATE SET name = {other}.name",
    "not SQL": "On conflict (name) do update the page, set name = excluded.name",
}


def test_reports_a_conflict_key_assigned_to_itself(subtests: pytest.Subtests) -> None:
    for name, (query, columns) in _REPORTED.items():
        with subtests.test(name):
            assert _columns(query) == columns


def test_keeps_assignments_that_change_a_value_or_not_the_lock(subtests: pytest.Subtests) -> None:
    for name, query in _KEPT.items():
        with subtests.test(name):
            assert _columns(query) == []
            assert _columns(query, prefix="t") == []


def test_reads_template_strings_with_composed_columns() -> None:
    query = "INSERT INTO tag (name) VALUES ({name}) ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name RETURNING {FIELDS:q}"

    assert _columns(query, prefix="t") == ["SET name"]


def test_checks_only_production_modules_with_a_postgres_driver() -> None:
    query, _ = _REPORTED["excluded value"]

    assert _columns(query, driver="sqlite3") == []
    assert _columns(query, path=Path("tests/test_tag_store.py")) == []


def test_accepts_a_suppression_after_a_multi_line_query() -> None:
    query, _ = _REPORTED["excluded value"]
    source = f"import psycopg\n\nQUERY = '''\n{query}\n'''"

    [finding] = NoUpsertConflictKeyAssignment().check(_STORE, source)
    assert finding.severity is Severity.ERROR
    assert NoUpsertConflictKeyAssignment().check(_STORE, f"{source}  # sarj-noqa: SARJ846 -- citext spelling") == []
