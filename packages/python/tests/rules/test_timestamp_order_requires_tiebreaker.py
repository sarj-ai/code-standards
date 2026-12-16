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
    assert findings[0].severity is Severity.WARNING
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


def test_checks_select_reconstructed_across_literal_boundaries() -> None:
    source = 'QUERY = "SE" + "LECT id FROM task ORDER/**/BY created_at DESC LIMIT 20"\n'

    assert len(_check(source)) == 1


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
    ],
    ids=["unbounded", "distinct", "grouped", "fetch-with-ties"],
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
