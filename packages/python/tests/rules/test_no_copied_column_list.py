from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Diagnostic
from sarj_python_lint.rules.no_copied_column_list import NoCopiedColumnList


_COLUMNS = "id, name, status, attempts, created_at, updated_at"
_QUALIFIED = "j.id, j.name, j.status, j.attempts, j.created_at, j.updated_at"
_SELECT = '"SELECT <columns> FROM job WHERE id = %s"'
_RETURNING = "\"UPDATE job SET status = 'done' WHERE id = %s RETURNING <columns>\""


def _module(*queries: str, driver: str = "import psycopg") -> str:
    source = "\n".join((driver, *(f"QUERY_{index} = {query}" for index, query in enumerate(queries))))
    return source.replace("<columns>", _COLUMNS).replace("<qualified>", _QUALIFIED)


def _check(source: str, path: str = "app/job_store.py") -> list[Diagnostic]:
    return NoCopiedColumnList().check(Path(path), source)


def test_documented_examples() -> None:
    verify_native_rule(NoCopiedColumnList, analyze)


def test_reports_a_list_written_out_again(subtests: pytest.Subtests) -> None:
    fragment = 'psycopg.sql.SQL("<columns>")'
    pairs = {
        "select-and-returning": (_SELECT, _RETURNING),
        "insert-returning": (_SELECT, '"INSERT INTO job (name) VALUES (%s) RETURNING <columns>"'),
        "aliased-table": (
            _SELECT,
            '"SELECT <qualified> FROM job AS j JOIN team AS t ON t.id = j.team_id WHERE t.id = %s"',
        ),
        "layout": (
            _SELECT,
            '"""\\nSELECT id, name, status,\\n  attempts, created_at, updated_at\\nFROM job"""',
        ),
        "rows-of-a-cte": (
            _SELECT,
            '"WITH done AS (UPDATE job SET name = %s RETURNING *) SELECT <columns> FROM done"',
        ),
        "query-in-a-sql-call": (_SELECT, f"psycopg.sql.SQL({_RETURNING})"),
        "constant-and-query": (fragment, _RETURNING),
        "two-constants": (fragment, 'psycopg.sql.SQL("<qualified>")'),
        "template-strings": (
            't"SELECT <columns> FROM job WHERE id = {job_id}"',
            't"DELETE FROM job WHERE id = {job_id} RETURNING <columns>"',
        ),
    }
    for name, (first, second) in pairs.items():
        with subtests.test(name):
            assert [(item.line, item.code) for item in _check(_module(first, second))] == [(3, "SARJ833")]


def test_reports_the_columns_of_one_table_in_a_joined_list(subtests: pytest.Subtests) -> None:
    joined = '"SELECT <qualified>, t.name AS team_name FROM job j JOIN team t ON t.id = j.team_id"'
    pairs = {
        "after-the-list": (_SELECT, joined),
        "before-the-list": (joined, _SELECT),
        "other-table-first": (
            _SELECT,
            '"SELECT t.name AS team, <qualified> FROM job j JOIN team t ON t.id = j.team_id"',
        ),
        "computed-from-both": (
            _SELECT,
            '"SELECT <qualified>, j.team_id = t.id AS same_team FROM job j JOIN team t ON t.id = j.team_id"',
        ),
        "two-joined-lists": (joined, joined.replace("t.name AS team_name", "t.city")),
        "constants": (
            'psycopg.sql.SQL("<columns>")',
            'psycopg.sql.SQL("<qualified>, t.name AS team_name FROM job j JOIN team t ON t.id = j.team_id")',
        ),
        "subquery-in-a-join": (
            _SELECT,
            '"SELECT t.name, <qualified> FROM team t, LATERAL (SELECT * FROM job WHERE job.team_id = t.id) AS j"',
        ),
    }
    for name, (first, second) in pairs.items():
        with subtests.test(name):
            assert [(item.line, item.code) for item in _check(_module(first, second))] == [(3, "SARJ833")]


def test_a_joined_list_with_other_columns_of_the_table_stays_silent(subtests: pytest.Subtests) -> None:
    joined = "FROM job j JOIN team t ON t.id = j.team_id"
    others = {
        "one-column-more": f'"SELECT <qualified>, j.team_id, t.name AS team_name {joined}"',
        "one-column-less": f'"SELECT {_QUALIFIED.removesuffix(", j.updated_at")}, t.name AS team_name {joined}"',
        "split-list": f'"SELECT {_QUALIFIED.replace("j.status", "t.city, j.status")} {joined}"',
        "another-order": f'"SELECT {_QUALIFIED.replace("j.id, j.name", "j.name, j.id")}, t.name AS team_name {joined}"',
        "another-table": '"SELECT <qualified>, t.name AS team_name FROM archived_job j JOIN team t ON t.id = j.team_id"',
        "parameter": f'"SELECT <qualified>, t.name, %s AS kind {joined}"',
    }
    for name, other in others.items():
        with subtests.test(name):
            assert _check(_module(_SELECT, other)) == []


def test_reports_each_later_copy_once() -> None:
    assert [item.line for item in _check(_module(_SELECT, _RETURNING, _SELECT))] == [3, 4]


def test_a_plain_string_is_a_list_only_when_a_query_inserts_it() -> None:
    header = "'<columns>'"
    unused = _module(header, _SELECT)

    assert _check(unused) == []
    assert [item.line for item in _check(_module(header, _SELECT, 'f"SELECT {QUERY_0} FROM job"'))] == [3]


def test_constants_qualified_with_two_tables_are_not_copies() -> None:
    jobs = f'psycopg.sql.SQL("{_QUALIFIED.replace("j.", "job.")}")'
    archived = f'psycopg.sql.SQL("{_QUALIFIED.replace("j.", "archived_job.")}")'
    read_jobs = 't"SELECT {QUERY_0:q} FROM job"'
    read_archived = 't"SELECT {QUERY_1:q} FROM archived_job"'

    assert _check(_module(jobs, archived, read_jobs, read_archived)) == []
    assert _check(_module(jobs, '"SELECT <columns> FROM archived_job"', read_jobs)) == []
    assert [item.line for item in _check(_module(jobs, _SELECT, read_jobs))] == [3]


def test_stays_silent_when_the_lists_differ_or_are_not_what_a_query_returns(subtests: pytest.Subtests) -> None:
    others = {
        "another-table": '"SELECT <columns> FROM archived_job"',
        "one-column-less": '"SELECT id, name, status, attempts, updated_at FROM job"',
        "one-column-more": '"SELECT <columns>, team_id FROM job"',
        "another-order": '"SELECT name, id, status, attempts, created_at, updated_at FROM job"',
        "another-expression": '"SELECT id, LOWER(name) AS name, status, attempts, created_at, updated_at FROM job"',
        "two-tables": '"SELECT j.id, t.name, j.status, j.attempts, j.created_at, j.updated_at FROM job j, team t"',
        "insert-target": '"INSERT INTO job (<columns>) VALUES (%s, %s, %s, %s, %s, %s)"',
        "insert-select": '"INSERT INTO job_copy SELECT <columns> FROM job"',
        "subquery": '"SELECT count(*) FROM (SELECT <columns> FROM job) AS counted"',
        "shared-list": 't"SELECT {_FIELDS:q} FROM job"',
        "malformed-sql": '"SELECT <columns> FROM WHERE ("',
    }
    for name, other in others.items():
        with subtests.test(name):
            assert _check(_module(_SELECT, other)) == []


def test_a_list_that_cannot_be_shared_as_it_is_stays_silent(subtests: pytest.Subtests) -> None:
    queries = {
        "short-list": '"SELECT id, name, status, attempts, created_at FROM job"',
        "parameter": '"SELECT %s, <columns> FROM job"',
        "star": '"SELECT <columns>, team.* FROM job"',
        "subquery": '"SELECT <columns>, (SELECT 1) AS one FROM job"',
        "f-string": 'f"SELECT <columns>, {extra} FROM job"',
        "format-call": 'SQL("SELECT <columns>, {extra} FROM job").format(extra=extra)',
    }
    for name, query in queries.items():
        with subtests.test(name):
            assert _check(_module(query, query)) == []


def test_tests_and_modules_without_a_postgres_driver_stay_silent() -> None:
    assert _check(_module(_SELECT, _RETURNING), "tests/test_job_store.py") == []
    assert _check(_module(_SELECT, _RETURNING, driver="import sqlite3")) == []


def test_suppression_applies() -> None:
    source = f"{_module(_SELECT, _RETURNING)}  # sarj-noqa: SARJ833 -- the two results will change alone\n"

    assert _check(source) == []
