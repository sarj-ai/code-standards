from __future__ import annotations

from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.limit_requires_order_by import LimitRequiresOrderBy


def _module_with(query: str) -> str:
    return "".join(("QUERY = ", repr(query), "\n"))


def _count(query: str, path: str = "app/item_store.py") -> int:
    return len(LimitRequiresOrderBy().check(Path(path), _module_with(query)))


def test_documented_examples() -> None:
    verify_native_rule(LimitRequiresOrderBy, analyze)


@pytest.mark.parametrize(
    "query",
    [
        "SELECT id FROM item LIMIT 10",
        "SELECT id FROM item WHERE status = %s LIMIT 1",
        "SELECT id FROM item WHERE id = %s OR name = %s LIMIT 1",
        "SELECT id FROM item LIMIT %s",
        "SELECT id FROM item LIMIT %(page_size)s",
        "SELECT id FROM item LIMIT $1",
        "SELECT id FROM (SELECT id FROM item LIMIT 5) AS recent ORDER BY id",
        "SELECT id FROM item WHERE status = %s LIMIT 5 FOR UPDATE SKIP LOCKED",
        "(SELECT id FROM item LIMIT 5) UNION ALL (SELECT id FROM other ORDER BY id LIMIT 5)",
        "SELECT id FROM item WHERE EXISTS (SELECT 1 FROM tag WHERE tag.item_id = item.id) LIMIT 5",
        "SELECT id, payload #>> '{a,b}' AS value FROM item WHERE status = %s LIMIT 5",
        'SELECT "id" FROM item WHERE owner = %s LIMIT 1',
        "SELECT i.id FROM item i JOIN tag t ON t.item_id = i.id WHERE t.id = %s LIMIT 1",
    ],
    ids=[
        "plain",
        "non-key-filter",
        "or-defeats-key",
        "parameter",
        "named-parameter",
        "positional-parameter",
        "limit-in-subquery",
        "skip-locked",
        "unordered-branch",
        "limit-outside-exists",
        "json-path-operator",
        "quoted-column-is-not-a-probe",
        "unique-key-of-a-joined-table",
    ],
)
def test_limit_without_order_reports(query: str) -> None:
    assert _count(query) == 1


@pytest.mark.parametrize(
    "query",
    [
        "SELECT id FROM item ORDER BY id LIMIT 10",
        "SELECT id FROM item WHERE id = %s LIMIT 1",
        "SELECT id FROM item WHERE uuid = %s AND status = %s LIMIT 1",
        "SELECT id FROM item WHERE id = ANY(%s) LIMIT 50",
        "SELECT max(created_at) FROM item LIMIT 1",
        "SELECT id FROM item LIMIT 0",
        "SELECT id FROM item",
        "SELECT id FROM (SELECT id FROM item ORDER BY id LIMIT 5) AS recent",
        "DELETE FROM item WHERE id IN (SELECT id FROM item ORDER BY id LIMIT 5)",
        "limit the rows you read from item",
        "SELECT 1 FROM item WHERE owner = %s LIMIT 1",
        "SELECT TRUE FROM item WHERE owner = %s LIMIT 1",
        "SELECT NULL AS probe FROM item WHERE owner = %s LIMIT 1",
        "SELECT EXISTS (SELECT id FROM item WHERE owner = %s LIMIT 1)",
        "SELECT id FROM item WHERE NOT EXISTS (SELECT id FROM tag WHERE tag.item_id = item.id LIMIT 1)",
        "SELECT CARDINALITY(ARRAY(SELECT id FROM item WHERE owner = %s LIMIT 10)) >= 10",
        "SELECT payload #>> '{a}' FROM item WHERE id = %s LIMIT 1",
    ],
    ids=[
        "ordered",
        "id",
        "uuid-conjunct",
        "id-any",
        "aggregate",
        "limit-zero",
        "no-limit",
        "subquery-ordered",
        "delete",
        "prose",
        "probe-one",
        "probe-true",
        "probe-null-alias",
        "exists-wrapper",
        "not-exists",
        "count-cap",
        "json-path-then-id",
    ],
)
def test_ordered_pinned_probe_or_capped_queries_pass(query: str) -> None:
    assert _count(query) == 0


def test_comment_and_literal_text_is_not_sql_structure() -> None:
    assert _count("SELECT id FROM item WHERE note = 'order by id' LIMIT 5") == 1
    assert _count("SELECT id FROM item LIMIT 5 -- ORDER BY id") == 1


def test_a_concatenated_literal_is_analyzed_once() -> None:
    source = 'QUERY = "SELECT id FROM item " + "WHERE status = %s " + "LIMIT 5"\n'
    assert len(LimitRequiresOrderBy().check(Path("app/item_store.py"), source)) == 1


def test_a_substituting_f_string_abstains() -> None:
    source = 'def build(table):\n    return f"SELECT id FROM {table} LIMIT 5"\n'
    assert LimitRequiresOrderBy().check(Path("app/item_store.py"), source) == []


def test_a_docstring_is_not_sql() -> None:
    source = 'def f():\n    """SELECT id FROM item LIMIT 5"""\n'
    assert LimitRequiresOrderBy().check(Path("app/item_store.py"), source) == []


@pytest.mark.parametrize("path", ["tests/test_item_store.py", "app/conftest.py", "app/item_test.py"])
def test_test_modules_are_excluded(path: str) -> None:
    assert _count("SELECT id FROM item LIMIT 10", path) == 0


def test_the_finding_is_a_warning_at_the_literal() -> None:
    (diagnostic,) = LimitRequiresOrderBy().check(Path("app/item_store.py"), _module_with("SELECT id FROM item LIMIT 1"))
    assert diagnostic.severity.value == "warning"
    assert diagnostic.code == "SARJ801"
    assert (diagnostic.line, diagnostic.col) == (1, 9)


def test_a_deeply_concatenated_literal_abstains_instead_of_overflowing() -> None:
    terms = " + ".join(['"SELECT id FROM item LIMIT 1"'] * 3000)
    source = f"QUERY = {terms}\n"
    assert LimitRequiresOrderBy().check(Path("app/item_store.py"), source) == []


def test_a_statement_over_the_size_cap_abstains() -> None:
    assert _count("SELECT id FROM item WHERE name = 'PADDING' LIMIT 5".replace("PADDING", "x" * 60_000)) == 0


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("WITH recent AS (SELECT id FROM item) SELECT id FROM recent LIMIT 5", 1),
        ("  \n(SELECT id FROM item LIMIT 5) UNION ALL (SELECT id FROM other ORDER BY id LIMIT 5)", 1),
        ("-- latest items\nSELECT id FROM item LIMIT 5", 1),
        ("INSERT INTO log SELECT id FROM item LIMIT 5", 0),
        ("LATEST = 'SELECT id FROM item LIMIT 5'", 0),
    ],
    ids=["with", "parenthesized-union", "leading-comment", "insert-select-abstains", "source-held-in-a-string"],
)
def test_the_string_must_start_like_a_query(query: str, expected: int) -> None:
    assert _count(query) == expected
