from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Diagnostic
from sarj_python_lint.rules.no_copied_time_condition import NoCopiedTimeCondition


_DUE = "claimed_at IS NULL OR claimed_at < NOW() - %(lease)s"


def _module(*queries: str, driver: str = "import psycopg") -> str:
    return "\n".join((driver, *(f"QUERY_{index} = {query}" for index, query in enumerate(queries))))


def _sql(text: str, condition: str = _DUE) -> str:
    return f'"""{text.replace("DUE", condition)}"""'


def _check(source: str, path: str = "app/job_store.py") -> list[Diagnostic]:
    return NoCopiedTimeCondition().check(Path(path), source)


def test_documented_examples() -> None:
    verify_native_rule(NoCopiedTimeCondition, analyze)


@pytest.mark.parametrize(
    ("first", "second"),
    [
        pytest.param(
            _sql("SELECT id FROM job WHERE DUE"),
            _sql("UPDATE job SET claimed_at = NOW() WHERE id = %(id)s AND (DUE)"),
            id="select-and-update",
        ),
        pytest.param(
            _sql("SELECT id FROM job WHERE DUE"),
            _sql(
                "SELECT j.id FROM job AS j JOIN team AS t ON t.id = j.team_id WHERE j.claimed_at IS NULL OR j.claimed_at < now() - %(lease)s"
            ),
            id="alias-and-case",
        ),
        pytest.param(
            _sql("SELECT expires_at IS NULL OR expires_at < NOW() AS due FROM job"),
            _sql("DELETE FROM job WHERE expires_at IS NULL OR expires_at < NOW()"),
            id="select-list-and-delete",
        ),
        pytest.param(
            _sql("SELECT id FROM job WHERE DUE"),
            _sql(
                "INSERT INTO job (id) VALUES (1) ON CONFLICT (id) DO UPDATE SET claimed_at = NOW() WHERE job.claimed_at IS NULL OR job.claimed_at < NOW() - %(lease)s"
            ),
            id="conflict-update",
        ),
        pytest.param(
            't"SELECT id FROM job WHERE claimed_at IS NULL OR claimed_at < NOW() - {lease}"',
            't"UPDATE job SET claimed_at = NOW() WHERE claimed_at IS NULL OR claimed_at < NOW() - {lease}"',
            id="template-strings",
        ),
    ],
)
def test_reports_a_condition_repeated_in_another_query(first: str, second: str) -> None:
    diagnostics = _check(_module(first, second))

    assert [(item.line, item.code) for item in diagnostics] == [(3, "SARJ830")]


def test_reports_each_later_query_once() -> None:
    query = _sql("SELECT id FROM job WHERE DUE")

    assert [item.line for item in _check(_module(query, query, query))] == [3, 4]


def test_stays_silent_when_the_condition_is_not_the_same_or_not_certain(subtests: pytest.Subtests) -> None:
    pairs = {
        "another-table": (
            _sql("SELECT id FROM job WHERE DUE"),
            _sql("SELECT id FROM task WHERE DUE"),
        ),
        "another-parameter": (
            _sql("SELECT id FROM job WHERE DUE"),
            _sql("SELECT id FROM job WHERE DUE", _DUE.replace("lease", "grace")),
        ),
        "another-comparison": (
            _sql("SELECT id FROM job WHERE DUE"),
            _sql("SELECT id FROM job WHERE DUE", _DUE.replace("claimed_at <", "claimed_at >")),
        ),
        "single-comparison": (
            _sql("SELECT id FROM job WHERE expires_at > NOW()"),
            _sql("UPDATE job SET seen = TRUE WHERE expires_at > NOW()"),
        ),
        "condition-without-a-clock": (
            _sql("SELECT id FROM job WHERE team_id = %(team)s AND (kind = 'a' OR kind = 'b')"),
            _sql("UPDATE job SET seen = NOW() WHERE team_id = %(team)s AND (kind = 'a' OR kind = 'b')"),
        ),
        "same-assignment": (
            _sql("UPDATE job SET seen_at = GREATEST(NOW(), seen_at + INTERVAL '1 second') WHERE id = %(id)s"),
            _sql("UPDATE job SET seen_at = GREATEST(NOW(), seen_at + INTERVAL '1 second') WHERE team_id = %(team)s"),
        ),
        "same-conflict-assignment": (
            _sql(
                "INSERT INTO job (id) VALUES (1) ON CONFLICT (id) DO UPDATE SET seen_at = COALESCE(job.seen_at, NOW(), job.made_at)"
            ),
            _sql(
                "INSERT INTO job (id) VALUES (2) ON CONFLICT (id) DO UPDATE SET seen_at = COALESCE(job.seen_at, NOW(), job.made_at)"
            ),
        ),
        "positional-value": (
            _sql("SELECT id FROM job WHERE claimed_at IS NULL OR claimed_at < NOW() - %s"),
            _sql("UPDATE job SET seen = TRUE WHERE claimed_at IS NULL OR claimed_at < NOW() - %s"),
        ),
        "format-field": (
            _sql("SELECT id FROM job WHERE claimed_at IS NULL OR claimed_at < NOW() - {lease}"),
            _sql("UPDATE job SET seen = TRUE WHERE claimed_at IS NULL OR claimed_at < NOW() - {lease}"),
        ),
        "quoted-f-string-value": (
            "f\"SELECT id FROM job WHERE claimed_at IS NULL OR claimed_at < NOW() - INTERVAL '{LEASE} s'\"",
            "f\"SELECT id FROM job WHERE claimed_at IS NULL OR claimed_at < NOW() - INTERVAL '{GRACE} s'\"",
        ),
        "shared-fragment": (
            't"SELECT id FROM job WHERE {_IS_DUE:q}"',
            't"UPDATE job SET claimed_at = NOW() WHERE {_IS_DUE:q}"',
        ),
        "column-of-an-unknown-table": (
            _sql("SELECT 1 FROM job JOIN team ON team.id = job.team_id WHERE DUE"),
            _sql("SELECT 2 FROM job JOIN team ON team.id = job.team_id WHERE DUE"),
        ),
        "column-of-a-cte": (
            _sql("WITH job AS (SELECT * FROM a) SELECT id FROM job WHERE DUE"),
            _sql("WITH job AS (SELECT * FROM b) SELECT id FROM job WHERE DUE"),
        ),
        "malformed-sql": (
            _sql("SELECT id FROM job WHERE DUE"),
            _sql("not sql ( now()"),
        ),
    }
    for name, (first, second) in pairs.items():
        with subtests.test(name):
            assert _check(_module(first, second)) == []


def test_repeats_inside_one_query_stay_silent() -> None:
    query = _sql("SELECT id FROM job WHERE DUE UNION ALL SELECT parent_id FROM job WHERE DUE")

    assert _check(_module(query)) == []


def test_tests_and_modules_without_a_postgres_driver_stay_silent() -> None:
    query = _sql("SELECT id FROM job WHERE DUE")

    assert _check(_module(query, query), "tests/test_job_store.py") == []
    assert _check(_module(query, query, driver="import sqlite3")) == []


def test_suppression_applies() -> None:
    query = _sql("SELECT id FROM job WHERE DUE")

    assert _check(f"{_module(query, query)}  # sarj-noqa: SARJ830 -- the retry window will change alone\n") == []
