from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._file_context import PythonFileContext
from sarj_python_lint.rule_base import ExampleOutcome, RuleExample
from sarj_python_lint.rules import REGISTRY
from tests.tstring_sql import as_tstrings, with_spliced_sql


if TYPE_CHECKING:
    from _pytest.mark.structures import ParameterSet
    from sarj_rule_contracts import RuleId


_NO_TSTRING_FORM = {"prefer-named-sql-parameters", "psycopg-sql-format-field-mismatch"}
_COMPARES_WHOLE_LITERALS = {"no-repeated-structured-string-literal"}
_READS_OTHER_MODULES = {"no-repeated-structured-string-literal"}


def _cases(outcome: ExampleOutcome) -> list[ParameterSet]:
    return [
        pytest.param(rule_id, example, source, id=f"{rule_id}-{name}")
        for rule_id, rule in sorted(REGISTRY.items())
        for name, example in (rule.documentation.examples.items() if rule.documentation is not None else ())
        if rule_id not in _NO_TSTRING_FORM and example.outcome is outcome and example.focus_path.endswith(".py")
        if (source := as_tstrings(example.files[example.focus_path])) is not None
    ]


def _findings(rule_id: RuleId, example: RuleExample, source: str, root: Path) -> int:
    if rule_id not in _READS_OTHER_MODULES:
        return len(REGISTRY[rule_id]().check_context(PythonFileContext(Path(example.focus_path), source)))
    for name, text in {"pyproject.toml": "", **example.files, example.focus_path: source}.items():
        target = root / "shop" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return len(analyze([rule_id], [root / "shop" / example.focus_path], root=root / "shop"))


@pytest.mark.parametrize(("rule_id", "example", "source"), _cases(ExampleOutcome.MATCH))
def test_a_t_string_is_found_like_the_query_it_replaces(
    rule_id: RuleId, example: RuleExample, source: str, tmp_path: Path
) -> None:
    plain = _findings(rule_id, example, example.files[example.focus_path], tmp_path)
    assert _findings(rule_id, example, source, tmp_path) >= plain > 0


@pytest.mark.parametrize(("rule_id", "example", "source"), _cases(ExampleOutcome.NO_MATCH))
def test_a_t_string_is_accepted_like_the_query_it_replaces(
    rule_id: RuleId, example: RuleExample, source: str, tmp_path: Path
) -> None:
    plain = _findings(rule_id, example, example.files[example.focus_path], tmp_path)
    assert _findings(rule_id, example, source, tmp_path) <= plain


def _spliced_cases(*, trailing: bool) -> list[ParameterSet]:
    return [
        pytest.param(rule_id, example, composed, source, id=f"{rule_id}-{name}-{trailing=}")
        for rule_id, rule in sorted(REGISTRY.items())
        for name, example in (rule.documentation.examples.items() if rule.documentation is not None else ())
        if rule_id not in _NO_TSTRING_FORM | _COMPARES_WHOLE_LITERALS and example.focus_path.endswith(".py")
        if (composed := with_spliced_sql(example.files[example.focus_path], trailing=trailing)) is not None
        if (source := as_tstrings(composed)) is not None
    ]


@pytest.mark.parametrize(
    ("rule_id", "example", "composed", "source"), [*_spliced_cases(trailing=False), *_spliced_cases(trailing=True)]
)
def test_a_t_string_with_spliced_sql_is_judged_at_least_like_the_composed_query(
    rule_id: RuleId, example: RuleExample, composed: str, source: str, tmp_path: Path
) -> None:
    before = _findings(rule_id, example, composed, tmp_path)
    plain = _findings(rule_id, example, example.files[example.focus_path], tmp_path)
    assert before <= _findings(rule_id, example, source, tmp_path) <= max(before, plain)


def test_a_query_spliced_into_a_t_string_is_still_judged() -> None:
    source = """from psycopg.sql import SQL

async def page(cursor):
    await cursor.execute(t"SELECT id FROM ({SQL('SELECT * FROM item'):q}) AS i")
"""
    diagnostics = REGISTRY["no-select-star"]().check_context(PythonFileContext(Path("app/item_store.py"), source))
    assert len(diagnostics) == 1


def test_a_splice_that_may_hold_the_limit_is_not_an_unbounded_fetch() -> None:
    source = """from psycopg import AsyncConnection

async def page(conn: AsyncConnection, owner, page):
    async with conn.cursor() as cursor:
        await cursor.execute(t"SELECT id, name FROM item WHERE owner = {owner} {page:q}")
        return await cursor.fetchall()
"""
    rule = REGISTRY["require-bounded-fetchall"]()
    assert rule.check_context(PythonFileContext(Path("app/item_store.py"), source)) == []


def test_prose_in_a_t_string_is_not_a_pattern_search() -> None:
    source = """from psycopg import AsyncConnection

def page(item):
    return html(t"<p>People who like {item} also like tea</p>")
"""
    rule = REGISTRY["no-analytical-aggregation-in-postgres-store"]()
    assert rule.check_context(PythonFileContext(Path("app/item_store.py"), source)) == []


def test_concatenated_t_strings_bind_their_values() -> None:
    source = """from psycopg import AsyncCursor

async def remove(cursor: AsyncCursor, rows):
    for row in rows:
        await cursor.execute(t"DELETE FROM item " + t"WHERE id = {row.id}")
"""
    rule = REGISTRY["no-psycopg-execution-in-loop"]()
    assert len(rule.check_context(PythonFileContext(Path("app/item_store.py"), source))) == 1
