from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint._file_context import PythonFileContext
from sarj_python_lint.rule_base import ExampleOutcome, RuleExample
from sarj_python_lint.rules import REGISTRY
from tests.tstring_sql import as_tstrings


if TYPE_CHECKING:
    from _pytest.mark.structures import ParameterSet
    from sarj_rule_contracts import RuleId


_NO_TSTRING_FORM = {"prefer-named-sql-parameters", "psycopg-sql-format-field-mismatch"}


def _cases(outcome: ExampleOutcome) -> list[ParameterSet]:
    return [
        pytest.param(rule_id, example, source, id=f"{rule_id}-{name}")
        for rule_id, rule in sorted(REGISTRY.items())
        for name, example in (rule.documentation.examples.items() if rule.documentation is not None else ())
        if rule_id not in _NO_TSTRING_FORM and example.outcome is outcome and example.focus_path.endswith(".py")
        if (source := as_tstrings(example.files[example.focus_path])) is not None
    ]


def _findings(rule_id: RuleId, example: RuleExample, source: str) -> int:
    return len(REGISTRY[rule_id]().check_context(PythonFileContext(Path(example.focus_path), source)))


@pytest.mark.parametrize(("rule_id", "example", "source"), _cases(ExampleOutcome.MATCH))
def test_a_t_string_is_found_like_the_query_it_replaces(rule_id: RuleId, example: RuleExample, source: str) -> None:
    assert _findings(rule_id, example, source) >= _findings(rule_id, example, example.files[example.focus_path]) > 0


@pytest.mark.parametrize(("rule_id", "example", "source"), _cases(ExampleOutcome.NO_MATCH))
def test_a_t_string_is_accepted_like_the_query_it_replaces(rule_id: RuleId, example: RuleExample, source: str) -> None:
    assert _findings(rule_id, example, source) <= _findings(rule_id, example, example.files[example.focus_path])


def test_a_query_spliced_into_a_t_string_is_still_judged() -> None:
    source = """from psycopg.sql import SQL

async def page(cursor):
    await cursor.execute(t"SELECT id FROM ({SQL('SELECT * FROM item'):q}) AS i")
"""
    diagnostics = REGISTRY["no-select-star"]().check_context(PythonFileContext(Path("app/item_store.py"), source))
    assert len(diagnostics) == 1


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
