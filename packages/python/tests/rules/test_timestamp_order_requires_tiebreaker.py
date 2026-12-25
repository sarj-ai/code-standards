from __future__ import annotations

from pathlib import Path
from textwrap import dedent
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.rule_base import Diagnostic, Severity, is_suppressed
from sarj_python_lint.rules.timestamp_order_requires_tiebreaker import TimestampOrderRequiresTiebreaker


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import RuleExample


def _check(source: str, path: str = "task_store.py") -> list[Diagnostic]:
    return TimestampOrderRequiresTiebreaker().check(Path(path), dedent(source))


def _kept(source: str, path: str = "task_store.py") -> list[Diagnostic]:
    normalized = dedent(source)
    diagnostics = TimestampOrderRequiresTiebreaker().check(Path(path), normalized)
    lines = normalized.splitlines()
    return [diagnostic for diagnostic in diagnostics if not is_suppressed(lines, diagnostic.line, diagnostic.code)]


_PUBLIC_EXAMPLES = TimestampOrderRequiresTiebreaker.public_examples()


@pytest.mark.parametrize("example", tuple(_PUBLIC_EXAMPLES.values()), ids=tuple(_PUBLIC_EXAMPLES))
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:
    assert (
        len(TimestampOrderRequiresTiebreaker().check(Path(example.focus_path), example.focus_source))
        == example.expected_count
    )


@pytest.mark.parametrize(
    "query",
    [
        "SELECT id FROM task ORDER BY created_at LIMIT 20",
        "SELECT id FROM task ORDER BY created_at ASC LIMIT 20",
        "SELECT id FROM task ORDER BY created_at DESC NULLS LAST LIMIT 20",
        "SELECT id FROM task ORDER BY task.created_at DESC OFFSET 10",
        "SELECT id FROM task ORDER BY public.task.created_at ASC NULLS FIRST FETCH FIRST 5 ROWS ONLY",
        "SELECT id FROM task ORDER BY priority DESC, created_at DESC LIMIT 20",
        "SELECT id FROM task ORDER BY task.updated_at DESC LIMIT 20",
        "SELECT id FROM task ORDER BY processed_at ASC NULLS LAST LIMIT 20",
        "select id from task order    by created_at desc limit 20",
    ],
    ids=[
        "sole-default-direction",
        "sole-ascending",
        "descending-nulls-last",
        "qualified-before-offset",
        "multiply-qualified-before-fetch",
        "final-after-earlier-key",
        "qualified-updated-at",
        "domain-timestamp",
        "case-and-whitespace-insensitive",
    ],
)
def test_reports_timestamp_as_final_same_depth_order_item(query: str) -> None:
    findings = _check(f"QUERY = {query!r}\n")

    assert len(findings) == 1
    assert findings[0].code == "SARJ407"
    assert findings[0].severity is Severity.ERROR
    assert "unique secondary key" in findings[0].message
    assert "cursor predicate" in findings[0].message


def test_reports_nested_order_clause_at_its_own_depth() -> None:
    source = '''
        QUERY = """
            SELECT recent.id
            FROM (
                SELECT id
                FROM task
                ORDER BY created_at DESC
                LIMIT 20
            ) AS recent
            ORDER BY recent.id
        """
    '''

    assert len(_check(source)) == 1


def test_reports_outer_order_clause_without_confusing_nested_commas() -> None:
    source = '''
        QUERY = """
            SELECT recent.id
            FROM (
                SELECT id
                FROM task
                ORDER BY created_at DESC, id DESC
            ) AS recent
            ORDER BY coalesce(recent.priority, 0), recent.created_at DESC
            LIMIT 20
        """
    '''

    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "query",
    [
        "SELECT ended_at FROM call_group ORDER BY ended_at ASC LIMIT 1",
        "SELECT grp.ended_at FROM call_group AS grp ORDER BY grp.ended_at DESC LIMIT 1",
        "SELECT grp.ended_at AS boundary FROM call_group AS grp ORDER BY grp.ended_at ASC LIMIT 1",
    ],
    ids=["unqualified", "qualified", "aliased-projection"],
)
def test_skips_scalar_queries_that_only_return_the_ordering_value(query: str) -> None:
    assert _check(f"QUERY = {query!r}\n") == []


@pytest.mark.parametrize(
    "query",
    [
        "SELECT id FROM call_group ORDER BY ended_at ASC LIMIT 1",
        "SELECT grp.ended_at, grp.id FROM call_group AS grp ORDER BY grp.ended_at ASC LIMIT 1",
        "SELECT coalesce(grp.ended_at, grp.started_at) FROM call_group AS grp ORDER BY grp.ended_at ASC LIMIT 1",
    ],
    ids=["different-column", "additional-column", "different-expression"],
)
def test_reports_when_equal_timestamp_rows_can_return_distinct_values(query: str) -> None:
    assert len(_check(f"QUERY = {query!r}\n")) == 1


def test_reconstructs_static_concatenation_without_duplicate_diagnostics() -> None:
    source = 'QUERY = "SELECT id FROM task " + "ORDER BY created_at DESC LIMIT 20"\n'

    findings = _check(source)

    assert len(findings) == 1
    assert (findings[0].line, findings[0].col) == (1, 9)


def test_reports_once_when_one_literal_has_multiple_unstable_order_clauses() -> None:
    source = '''
        QUERY = """
            WITH recent AS (
                SELECT id FROM task ORDER BY created_at DESC LIMIT 20
            )
            SELECT id FROM recent ORDER BY created_at DESC LIMIT 20
        """
    '''

    assert len(_check(source)) == 1


def test_reports_multiple_query_literals_in_source_order() -> None:
    source = (
        'FIRST = "SELECT id FROM task ORDER BY created_at DESC LIMIT 20"\n'
        'SAFE = "SELECT id FROM task ORDER BY created_at DESC, id DESC"\n'
        'SECOND = "SELECT id FROM task ORDER BY task.created_at ASC LIMIT 20"\n'
    )

    findings = _check(source)

    assert [(finding.line, finding.col) for finding in findings] == [(1, 9), (3, 10)]


@pytest.mark.parametrize(
    "query",
    [
        "SELECT id FROM task ORDER BY created_at DESC, id DESC",
        "SELECT id FROM task ORDER BY priority, created_at DESC, lower(name)",
        "SELECT id FROM task ORDER BY id, updated_epoch",
        "SELECT id FROM task ORDER BY created_at_epoch DESC",
        "SELECT id FROM task ORDER BY date_trunc('second', created_at) DESC",
        "SELECT id FROM task ORDER BY coalesce(created_at, updated_at)",
        'SELECT id FROM task ORDER BY "created_at" DESC',
    ],
    ids=[
        "id-tiebreaker",
        "created-at-has-later-expression",
        "non-timestamp-final-column",
        "identifier-suffix",
        "created-at-inside-function",
        "created-at-inside-expression",
        "quoted-identifier-out-of-scope",
    ],
)
def test_accepts_later_keys_and_non_exact_timestamp_expressions(query: str) -> None:
    assert _check(f"QUERY = {query!r}\n") == []


def test_same_depth_ignores_commas_inside_a_later_expression() -> None:
    source = 'QUERY = "SELECT id FROM task ORDER BY created_at DESC, coalesce(priority, 0)"\n'

    assert _check(source) == []


def test_same_depth_ignores_commas_inside_an_earlier_expression() -> None:
    source = 'QUERY = "SELECT id FROM task ORDER BY coalesce(priority, 0), created_at DESC LIMIT 20"\n'

    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        'FRAGMENT = "ORDER BY created_at DESC"\n',
        'QUERY = prefix + "SELECT id FROM task ORDER BY created_at DESC"\n',
        'QUERY = "SELECT id FROM task ORDER BY created_at DESC" + suffix\n',
        'QUERY = f"SELECT {fields} FROM task ORDER BY created_at DESC"\n',
        'QUERY = f"SELECT id FROM task ORDER BY created_at DESC {suffix}"\n',
        'QUERY = b"SELECT id FROM task ORDER BY created_at DESC"\n',
    ],
    ids=[
        "non-select-fragment",
        "dynamic-prefix-concatenation",
        "dynamic-suffix-concatenation",
        "formatted-projection",
        "formatted-order-suffix",
        "bytes-literal",
    ],
)
def test_skips_sql_that_is_not_fully_reconstructable(source: str) -> None:
    assert _check(source) == []


@pytest.mark.parametrize(
    "query",
    [
        "SELECT id FROM task ORDER BY created_at DESC",
        "SELECT DISTINCT id FROM task ORDER BY created_at DESC LIMIT 20",
        "SELECT created_at, count(*) FROM task GROUP BY created_at ORDER BY created_at DESC LIMIT 20",
        "SELECT id FROM task ORDER BY created_at DESC FETCH FIRST 5 ROWS WITH TIES",
        "SELECT id FROM (SELECT id FROM task ORDER BY created_at DESC LIMIT {limit:UInt32} WITH TIES) ORDER BY id",
        "SELECT id FROM task ORDER BY created_at DESC LIMIT %(limit)s WITH TIES",
    ],
    ids=[
        "unbounded",
        "distinct",
        "grouped",
        "fetch-with-ties",
        "clickhouse-limit-with-ties",
        "clickhouse-bound-limit-with-ties",
    ],
)
def test_skips_queries_without_a_stable_bounded_row_selection_contract(query: str) -> None:
    assert _check(f"QUERY = {query!r}\n") == []


@pytest.mark.parametrize(
    "query",
    [
        "SELECT id FROM task ORDER BY created_at DESC, random() LIMIT 20",
        "SELECT id FROM task ORDER BY created_at DESC, 1 LIMIT 20",
        "SELECT id FROM task ORDER BY created_at DESC, NULL LIMIT 20",
    ],
    ids=["volatile-function", "ordinal-constant", "null-constant"],
)
def test_rejects_pseudo_tiebreakers(query: str) -> None:
    assert len(_check(f"QUERY = {query!r}\n")) == 1


@pytest.mark.parametrize(
    "query",
    [
        "SELECT id FROM (SELECT id FROM task ORDER BY created_at LIMIT 5) ORDER BY id LIMIT 3 WITH TIES",
        "SELECT id FROM task ORDER BY created_at LIMIT 5 UNION ALL SELECT id FROM job ORDER BY id LIMIT 3 WITH TIES",
        "SELECT id FROM task ORDER BY created_at LIMIT 10, 20 WITH TIES",
        "SELECT id FROM task ORDER BY created_at LIMIT 10,20 WITH TIES",
        "SELECT id FROM task ORDER BY created_at LIMIT 20 OFFSET 10 WITH TIES",
    ],
    ids=["outer-query", "later-union-branch", "offset", "unspaced-offset", "offset-keyword"],
)
def test_with_ties_does_not_excuse_an_unstable_boundary_elsewhere(query: str) -> None:
    assert len(_check(f"QUERY = {query!r}\n")) == 1


def test_checks_static_f_string_without_interpolation() -> None:
    source = 'QUERY = f"SELECT id FROM task ORDER BY created_at DESC LIMIT 20"\n'

    assert len(_check(source)) == 1


def test_skips_sql_in_docstrings() -> None:
    source = '''
        def explain_query() -> None:
            """SELECT id FROM task ORDER BY created_at DESC LIMIT 20."""
    '''

    assert _check(source) == []


def test_ignores_sql_tokens_inside_values_and_comments() -> None:
    source = '''
        QUERY = """
            SELECT id
            FROM task
            WHERE note = 'ORDER BY created_at DESC'
            -- ORDER BY created_at DESC
            /* ORDER BY created_at ASC */
            ORDER BY id
        """
    '''

    assert _check(source) == []


@pytest.mark.parametrize("path", ["task_store.py", "app/store.py", "app/stores/task.py"])
def test_reports_only_in_recognized_store_modules(path: str) -> None:
    source = 'QUERY = "SELECT id FROM task ORDER BY created_at DESC LIMIT 20"\n'

    assert len(_check(source, path)) == 1


@pytest.mark.parametrize(
    "path",
    ["app/service.py", "app/storefront.py", "tests/task_store.py", "task_store_test.py", "app/stores/conftest.py"],
)
def test_skips_non_store_and_test_modules(path: str) -> None:
    source = 'QUERY = "SELECT id FROM task ORDER BY created_at DESC"\n'

    assert _check(source, path) == []


def test_skips_generated_and_malformed_source() -> None:
    query = 'QUERY = "SELECT id FROM task ORDER BY created_at DESC"\n'

    assert _check(f"# generated by schema compiler\n{query}") == []
    assert _check("class Broken(") == []


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ('QUERY = "SELECT id FROM task ORDER BY created_at DESC LIMIT 20"  # sarj-noqa\n', 1),
        ('QUERY = "SELECT id FROM task ORDER BY created_at DESC LIMIT 20"  # sarj-noqa: SARJ407\n', 0),
        ('QUERY = "SELECT id FROM task ORDER BY created_at DESC LIMIT 20"  # sarj-noqa: SARJ025, SARJ407\n', 0),
    ],
    ids=["bare", "exact-code", "multiple-codes"],
)
def test_only_scoped_local_suppression_can_remove_the_warning(source: str, expected: int) -> None:
    assert len(_kept(source)) == expected


def test_unrelated_suppression_code_does_not_remove_the_warning() -> None:
    source = 'QUERY = "SELECT id FROM task ORDER BY created_at DESC LIMIT 20"  # sarj-noqa: SARJ025\n'

    assert len(_kept(source)) == 1


_KEYSET_PAGE = """
from psycopg.sql import SQL


async def list_items(cur, args):
    conditions = [SQL("organization_id = %s")]
    if args.cursor:
        conditions.append(SQL("{predicate}"))
    await cur.execute(
        SQL(\"\"\"
            SELECT id, created_at FROM item
            WHERE {{where}}
            ORDER BY {order}
            {{limit}}
        \"\"\").format(where=SQL(" AND ").join(conditions), limit=SQL("LIMIT %s")),
        [args.organization_id, args.cursor, args.limit + 1],
    )
    rows = await cur.fetchall()
    {emit}
    return rows[: args.limit], next_cursor
"""


def _keyset_page(
    predicate: str,
    order: str = "item.created_at DESC, item.id DESC",
    emit: str = "next_cursor = rows[args.limit].created_at.isoformat() if len(rows) > args.limit else None",
) -> str:
    return _KEYSET_PAGE.format(predicate=predicate, order=order, emit=emit)


@pytest.mark.parametrize(
    "predicate",
    [
        "created_at <= %s",
        "item.created_at <= %s::timestamp",
        "item.created_at > %s::timestamptz",
        "created_at < %(cursor)s",
        "created_at >= %s",
    ],
    ids=["bare", "qualified-timestamp-cast", "timestamptz-cast", "named-placeholder", "inclusive-lower"],
)
def test_reports_scalar_cursor_predicate_for_a_tie_broken_timestamp_order(predicate: str) -> None:
    diagnostics = _check(_keyset_page(predicate))

    assert [(diagnostic.line, diagnostic.code) for diagnostic in diagnostics] == [(8, "SARJ407")]
    assert "Keyset cursor compares only `created_at`" in diagnostics[0].message


@pytest.mark.parametrize(
    "emit",
    [
        "next_cursor = rows[args.limit].created_at if len(rows) > args.limit else None",
        "next_cursor: str | None = rows[-1].created_at.isoformat()",
        "return Page(items=rows, cursor=rows[-1].created_at)",
    ],
    ids=["assignment", "annotated-assignment", "keyword"],
)
def test_reports_each_way_a_row_timestamp_becomes_the_cursor(emit: str) -> None:
    assert len(_check(_keyset_page("created_at <= %s", emit=emit))) == 1


def test_reports_each_function_with_a_scalar_cursor_predicate() -> None:
    source = _keyset_page("created_at <= %s") + dedent(
        """
        async def previous_page(cur, cursor):
            where = SQL("created_at > %s")
            query = "SELECT created_at, id FROM item WHERE {w} ORDER BY created_at ASC, id ASC LIMIT 5"
            await cur.execute(SQL(query).format(w=where), [cursor])
            prev_cursor = (await cur.fetchall())[-1].created_at
            return prev_cursor
        """
    )

    assert [diagnostic.line for diagnostic in _check(source)] == [8, 23]


@pytest.mark.parametrize(
    ("predicate", "order", "emit"),
    [
        pytest.param(
            "(item.created_at, item.id) <= (%s::timestamptz, %s::uuid)",
            "item.created_at DESC, item.id DESC",
            "next_cursor = encode(rows[args.limit].created_at, rows[args.limit].id)",
            id="row-comparison",
        ),
        pytest.param(
            "created_at <= %s",
            "created_at DESC, id DESC",
            "next_cursor = encode(rows[args.limit].id)",
            id="cursor-not-from-timestamp",
        ),
        pytest.param(
            "created_at <= %s",
            "created_at DESC",
            "next_cursor = rows[args.limit].created_at",
            id="timestamp-is-the-only-key",
        ),
        pytest.param(
            "created_at <= %s",
            "updated_at DESC, id DESC",
            "next_cursor = rows[args.limit].created_at",
            id="different-ordering-timestamp",
        ),
        pytest.param(
            "created_at <= %s",
            "created_at DESC, random()",
            "next_cursor = rows[args.limit].created_at",
            id="volatile-pseudo-key",
        ),
        pytest.param(
            "created_at <= NOW() - %s::interval",
            "created_at DESC, id DESC",
            "next_cursor = rows[args.limit].created_at",
            id="range-filter-expression",
        ),
        pytest.param(
            "created_at <= %s",
            "created_at DESC, id DESC",
            "window_end = rows[args.limit].created_at",
            id="timestamp-not-emitted-as-cursor",
        ),
    ],
)
def test_skips_keyset_pages_without_a_scalar_cursor_on_a_tie_broken_timestamp(
    predicate: str, order: str, emit: str
) -> None:
    source = _keyset_page(predicate, order, emit).replace("return rows[: args.limit], next_cursor", "return rows")

    assert _check(source) == []


def test_scalar_cursor_needs_its_order_in_the_same_function() -> None:
    source = dedent(
        """
        from psycopg.sql import SQL

        QUERY = "SELECT id, created_at FROM item WHERE {w} ORDER BY created_at DESC, id DESC LIMIT %s"


        def predicate():
            return SQL("created_at <= %s")


        async def list_items(cur, after):
            await cur.execute(SQL(QUERY).format(w=predicate()), [after, 11])
            next_cursor = (await cur.fetchall())[-1].created_at
            return next_cursor
        """
    )

    assert _check(source) == []


def test_scalar_cursor_ignores_nested_function_scopes_and_docstrings() -> None:
    source = dedent(
        '''
        from psycopg.sql import SQL


        async def list_items(cur, after):
            """created_at <= %s"""

            def order():
                return "SELECT id FROM item ORDER BY created_at DESC, id DESC LIMIT 5"

            await cur.execute(SQL(order()), [after])
            next_cursor = (await cur.fetchall())[-1].created_at
            return next_cursor
        '''
    )

    assert _check(source) == []


@pytest.mark.parametrize("path", ["app/service.py", "tests/item_store.py"])
def test_scalar_cursor_is_checked_only_in_production_store_modules(path: str) -> None:
    assert _check(_keyset_page("created_at <= %s"), path) == []


_COMPOSED_PAGE = """
from psycopg import AsyncCursor
from psycopg.sql import SQL
from app.pagination import Bookmark

PAGE = SQL("SELECT id, created_at FROM task {filters} ORDER BY created_at DESC, id DESC LIMIT %s")

async def read(db: AsyncCursor, account, after, size):
    condition = SQL("WHERE account_id = %s")
    values = [account]
    if after:
        condition += SQL(" AND created_at < %s")
        values.append(Bookmark.parse(after).created_at)
    await db.execute(PAGE.format(filters=condition), (*values, size + 1))
    fetched = await db.fetchall()
    more = len(fetched) > size
    items = fetched[:size] if more else fetched
    continuation = None
    if more:
        continuation = Bookmark(items[-1].created_at).pack()
    return Page(items=items, continuation=continuation)
"""


def test_reports_incomplete_seek_in_shared_psycopg_template() -> None:
    findings = _check(_COMPOSED_PAGE)
    line = next(i for i, text in enumerate(_COMPOSED_PAGE.splitlines(), 1) if "condition +=" in text)

    assert [(finding.line, finding.code) for finding in findings] == [(line, "SARJ407")]
    original = _check(_COMPOSED_PAGE.replace("created_at DESC, id DESC", "created_at DESC"))
    assert len(original) == 1
    assert "Bounded query" in original[0].message


def test_accepts_composed_tuple_seek() -> None:
    source = (
        _COMPOSED_PAGE.replace('created_at < %s")', '(created_at, id) < (%s, %s)")')
        .replace("values.append(Bookmark.parse(after).created_at)", "values.extend(Bookmark.parse(after))")
        .replace("Bookmark(items[-1].created_at)", "Bookmark(items[-1].created_at, items[-1].id)")
    )

    assert _check(source) == []


def test_skips_composed_sql_without_a_proven_scalar_continuation(subtests: pytest.Subtests) -> None:
    for case, before, after in [
        ("legacy-only", "if after:", 'if after and "|" not in after:'),
        ("independent-window", "Bookmark.parse(after)", "Bookmark.parse(window_end)"),
        ("unbounded", "ORDER BY created_at DESC, id DESC LIMIT %s", "ORDER BY created_at DESC, id DESC"),
        ("different-leading-column", "created_at DESC, id DESC", "updated_at DESC, id DESC"),
        ("unresolved-format", "filters=condition", "filters=dynamic_filter"),
        ("unused-fragment", "filters=condition", "filters=SQL('WHERE account_id = %s')"),
        ("shadowed-template", "after, size):", "after, size, PAGE):"),
        ("shadowed-constructor", "from psycopg.sql import SQL", "from app.other import SQL"),
        ("different-rows", "Bookmark(items[-1].created_at)", "Bookmark(other[-1].created_at)"),
        ("unreturned-token", "continuation=continuation", "continuation=external_token"),
        ("tuple-token", "Bookmark(items[-1].created_at)", "Bookmark(items[-1].created_at, items[-1].id)"),
        ("wrong-bind-position", "(*values, size + 1)", "(other, *values, size + 1)"),
    ]:
        with subtests.test(case):
            assert before in _COMPOSED_PAGE
            assert _check(_COMPOSED_PAGE.replace(before, after)) == []


def test_suppresses_composed_cursor_at_the_predicate_line() -> None:
    source = _COMPOSED_PAGE.replace(
        'condition += SQL(" AND created_at < %s")',
        'condition += SQL(" AND created_at < %s")  # sarj-noqa: SARJ407',
    )

    assert len(_check(source)) == 1
    assert _kept(source) == []
