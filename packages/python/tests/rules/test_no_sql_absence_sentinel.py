from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_sql_absence_sentinel import NoSqlAbsenceSentinel


_HEAD = "from psycopg import AsyncCursor\n\n"
_READ = _HEAD + 'async def read(cursor: AsyncCursor) -> None:\n    await cursor.execute("""QUERY""")\n'


def test_documented_examples() -> None:
    verify_native_rule(NoSqlAbsenceSentinel, analyze)


def _lines(root: Path, source: str, *, name: str = "app/catalog_store.py") -> list[int]:
    (root / "pyproject.toml").write_text('[project]\nname = "example"\n', encoding="utf-8")
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return [item.line for item in analyze([NoSqlAbsenceSentinel.id], [path])]


@pytest.mark.parametrize(
    "query",
    [
        pytest.param(
            (
                "SELECT entry.body, COALESCE(editor.email, '') AS editor_email FROM entry "
                "LEFT JOIN account editor ON editor.id = entry.editor_id WHERE entry.id = %s"
            ),
            id="a-left-join-author-s-email-folded-into-an-empty-string",
        ),
        pytest.param(
            (
                "SELECT wanted.locale, COALESCE(swap.id::text, '') AS profile_id FROM UNNEST(%s::text[]) AS wanted "
                "(locale) LEFT JOIN LATERAL (SELECT id FROM profile WHERE profile.locale = wanted.locale LIMIT 1) swap "
                "ON TRUE"
            ),
            id="a-missing-replacement-id-folded-into-an-empty-string-cast-first",
        ),
        pytest.param(
            "SELECT id, rank FROM shelf UNION ALL SELECT id, COALESCE(position, -1) FROM bin",
            id="negative-one-count-sentinel-unaliased-in-the-second-union-arm",
        ),
        pytest.param(
            "UPDATE shelf SET label = %s WHERE id = %s RETURNING id, COALESCE(owner_name, ''::text) AS owner_name",
            id="returning-list-of-an-update",
        ),
        pytest.param(
            "SELECT id, COALESCE(owner_name, '')::text AS owner_name FROM shelf",
            id="the-whole-coalesce-cast",
        ),
        pytest.param(
            "SELECT id, (COALESCE(position, -1)) FROM shelf",
            id="the-whole-coalesce-in-parentheses-unaliased",
        ),
    ],
)
def test_reports_sentinel_result_columns(tmp_path: Path, query: str) -> None:
    assert _lines(tmp_path, _READ.replace("QUERY", query)) == [4]


def test_reports_a_deep_union_chain(tmp_path: Path) -> None:
    query = "SELECT COALESCE(note, '') AS note FROM entry" + " UNION ALL SELECT note FROM entry" * 1000
    assert _lines(tmp_path, _READ.replace("QUERY", query)) == [4]


def test_reports_module_level_query_and_fstring(tmp_path: Path) -> None:
    source = (
        "from psycopg import AsyncCursor\n\n"
        "_TABLE = 'entry'\n"
        "_READ = \"SELECT COALESCE(author.email, '') AS email FROM entry LEFT JOIN account author ON TRUE\"\n"
        "_FIELDS = f\"SELECT COALESCE(note, '') AS note FROM {_TABLE}\"\n"
    )
    assert _lines(tmp_path, source) == [4, 5]


@pytest.mark.parametrize(
    "query",
    [
        pytest.param(
            "SELECT COALESCE(SUM(amount), 0) AS total, COALESCE(released.calls, 0) AS released FROM ledger",
            id="totals-and-counts-nothing-summed-is-a-real-zero",
        ),
        pytest.param(
            "SELECT COALESCE(batch.armed, FALSE) AS armed, COALESCE(report -> 'notes', '[]'::jsonb) AS notes FROM batch",
            id="boolean-and-json-fallbacks-are-values-not-sentinels",
        ),
        pytest.param(
            "SELECT id FROM entry WHERE COALESCE(label, '') <> ''",
            id="a-predicate-not-a-result-column",
        ),
        pytest.param(
            "SELECT COALESCE(first_name, '') || ' ' || last_name AS full_name FROM person",
            id="display-concatenation-keeps-the-sentinel-inside-a-larger-expression",
        ),
        pytest.param(
            "WITH named AS (SELECT id, COALESCE(label, '') AS label FROM entry) SELECT id, NULLIF(label, '') FROM named",
            id="a-cte-column-feeds-the-outer-query-which-returns-it-nullable",
        ),
        pytest.param(
            "SELECT md5(COALESCE(overrides::text, ''))::text AS revision FROM entry",
            id="a-hash-input-inside-a-cast",
        ),
        pytest.param(
            "SELECT COALESCE(NULL, '') AS blank FROM entry",
            id="two-literals-a-constant-not-a-folded-value",
        ),
        pytest.param(
            "SELECT COALESCE(preferred.email, account.email) AS email FROM account LEFT JOIN preferred ON TRUE",
            id="a-real-second-source-before-the-end",
        ),
    ],
)
def test_ignores_non_sentinel_shapes(tmp_path: Path, query: str) -> None:
    assert _lines(tmp_path, _READ.replace("QUERY", query)) == []


def test_ignores_modules_without_a_postgres_driver(tmp_path: Path) -> None:
    source = (
        "from clickhouse_connect.driver import AsyncClient\n\n"
        "_METRICS = \"SELECT coalesce(nullIf(c.metrics, ''), p.metrics, '') AS m FROM calls c\"\n"
    )
    assert _lines(tmp_path, source) == []


def test_ignores_tests_and_suppressions(tmp_path: Path) -> None:
    query = "\"SELECT COALESCE(author.email, '') AS email FROM entry LEFT JOIN account author ON TRUE\""
    plain = _HEAD + "_READ = " + query + "\n"
    assert _lines(tmp_path, plain, name="tests/test_entry_store.py") == []
    suppressed = _HEAD + "_READ = " + query + "  # sarj-noqa: SARJ735\n"
    assert _lines(tmp_path, suppressed) == []
