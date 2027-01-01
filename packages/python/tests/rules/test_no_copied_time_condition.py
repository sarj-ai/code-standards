from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Diagnostic
from sarj_python_lint.rules.no_copied_time_condition import NoCopiedTimeCondition


_DUE = "claimed_at IS NULL OR claimed_at < NOW() - %(lease)s"
_LAST = (
    "SELECT run.state FROM run WHERE run.team_id = job.team_id AND run.job_id = job.id AND run.state IS NOT NULL "
    "ORDER BY run.id DESC LIMIT 1"
)
_NEWER = "SELECT 1 FROM job AS newer WHERE newer.order_id = job.order_id AND newer.id > job.id"


def _module(*queries: str, driver: str = "import psycopg") -> str:
    return "\n".join((driver, *(f"QUERY_{index} = {query}" for index, query in enumerate(queries))))


def _sql(text: str, condition: str = _DUE) -> str:
    return f'"""{text.replace("DUE", condition)}"""'


def _exists(text: str, subquery: str = _NEWER) -> str:
    return f'"""{text.replace("NEWER", subquery)}"""'


def _last(text: str, subquery: str = _LAST) -> str:
    return f'"""{text.replace("LAST", subquery)}"""'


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


@pytest.mark.parametrize(
    "second",
    [
        pytest.param("DELETE FROM job WHERE NOT EXISTS (NEWER)", id="same-text"),
        pytest.param(
            "SELECT j.id FROM job AS j WHERE NOT EXISTS (SELECT 1 FROM job AS n WHERE n.order_id = j.order_id AND n.id > j.id)",
            id="other-aliases",
        ),
        pytest.param("SELECT EXISTS (NEWER) AS replaced FROM job", id="select-list"),
    ],
)
def test_reports_an_exists_condition_repeated_in_another_query(second: str) -> None:
    first = _exists("SELECT id FROM job WHERE done_at IS NULL AND NOT EXISTS (NEWER)")
    diagnostics = _check(_module(first, _exists(second)))

    assert [(item.line, item.code) for item in diagnostics] == [(3, "SARJ830")]
    assert "an `EXISTS` condition on `job`" in diagnostics[0].message


def test_exists_stays_silent_when_it_is_small_different_or_not_certain(subtests: pytest.Subtests) -> None:
    query = "SELECT id FROM job WHERE EXISTS (NEWER)"
    member = "SELECT 1 FROM member AS m WHERE m.team_id = job.team_id AND m.user_id = %(user)s AND m.active"
    pairs = {
        "only-a-key-link": ("SELECT 1 FROM team AS t WHERE t.id = job.team_id",) * 2,
        "another-comparison": (_NEWER, _NEWER.replace(">", "<")),
        "another-parameter": (member, member.replace("%(user)s", "%(owner)s")),
        "positional-value": (member.replace("%(user)s", "%s"),) * 2,
        "numbered-value": (member.replace("%(user)s", "$1"),) * 2,
        "format-field": (member.replace("%(user)s", "{user}"),) * 2,
        "column-without-a-table": (_NEWER.replace("newer.id", "id"),) * 2,
        "same-table-twice-inside": (
            "SELECT 1 FROM job AS a JOIN job AS b ON b.id = a.parent_id WHERE a.order_id = job.order_id",
            "SELECT 1 FROM job AS a JOIN job AS b ON a.id = b.parent_id WHERE a.order_id = job.order_id",
        ),
    }
    for name, (first, second) in pairs.items():
        with subtests.test(name):
            assert _check(_module(_exists(query, first), _exists(query, second))) == []
    with subtests.test("another-outer-table"):
        assert (
            _check(
                _module(
                    _exists(query, member),
                    _exists("SELECT id FROM task AS job WHERE EXISTS (NEWER)", member),
                )
            )
            == []
        )
    with subtests.test("table-is-a-cte"):
        active = "SELECT 1 FROM member AS m, picked WHERE m.team_id = job.team_id AND m.active"
        first = "WITH picked AS (SELECT id FROM a) SELECT id FROM job WHERE EXISTS (NEWER)"
        second = first.replace("FROM a", "FROM b")
        assert _check(_module(_exists(first, active), _exists(second, active))) == []


_LOOKUP = "FROM job JOIN team ON team.id = job.team_id WHERE job.id = %(id)s AND team.owner_id = %(owner)s AND job.live"
_ONE_TABLE = "FROM job WHERE team_id = %(team)s AND kind = %(kind)s AND number = %(number)s AND done_at IS NULL"


def _rows(text: str, rows: str = _LOOKUP) -> str:
    return _sql(text.replace("ROWS", rows))


@pytest.mark.parametrize(
    ("first", "second"),
    [
        pytest.param(
            _rows("SELECT 1 ROWS FOR UPDATE OF job"), _rows("SELECT job.name, team.name ROWS"), id="lock-and-read"
        ),
        pytest.param(
            _rows("SELECT job.id ROWS"),
            _sql(
                "SELECT j.name FROM job AS j JOIN team AS t ON t.id = j.team_id WHERE j.id = %(id)s AND t.owner_id = %(owner)s AND j.live"
            ),
            id="other-aliases",
        ),
        pytest.param(
            _rows("SELECT id ROWS", _ONE_TABLE),
            _rows(
                "WITH picked AS (SELECT name ROWS ORDER BY name LIMIT 1) UPDATE team SET name = picked.name FROM picked",
                _ONE_TABLE,
            ),
            id="inside-a-cte",
        ),
        pytest.param(
            _rows("SELECT id ROWS", _ONE_TABLE),
            _rows("INSERT INTO task (name) SELECT 'x' WHERE NOT EXISTS (SELECT 1 ROWS)", _ONE_TABLE),
            id="inside-a-query-without-tables",
        ),
    ],
)
def test_reports_a_row_lookup_repeated_in_another_query(first: str, second: str) -> None:
    diagnostics = _check(_module(first, second))

    assert [(item.line, item.code) for item in diagnostics] == [(3, "SARJ830")]
    assert "a lookup of rows in `job`" in diagnostics[0].message


def test_row_lookup_stays_silent_when_it_is_small_different_or_not_certain(subtests: pytest.Subtests) -> None:
    lookups = {
        "three-conditions": ("FROM job WHERE id = %(id)s AND team_id = %(team)s AND done_at IS NULL",) * 2,
        "one-more-condition": (_LOOKUP, _LOOKUP.replace("job.live", "job.live AND team.live")),
        "another-parameter": (_LOOKUP, _LOOKUP.replace("%(owner)s", "%(member)s")),
        "another-join": (_LOOKUP, _LOOKUP.replace("JOIN", "LEFT JOIN")),
        "another-table": (_ONE_TABLE, _ONE_TABLE.replace("job", "task")),
        "positional-value": (_LOOKUP.replace("%(owner)s", "%s"),) * 2,
        "format-field": (_LOOKUP.replace("%(owner)s", "{owner}"),) * 2,
        "one-group-of-alternatives": ("FROM job WHERE a = 1 OR b = 2 OR (c = 3 AND d = 4 AND e = 5)",) * 2,
        "column-without-a-table-in-a-join": (_LOOKUP.replace("job.live", "live"),) * 2,
        "same-table-twice": (
            "FROM job AS a JOIN job AS b ON b.id = a.parent_id WHERE a.id = %(id)s AND a.live AND b.live",
        )
        * 2,
    }
    queries = {
        "guarded-writes": (
            "UPDATE job SET done_at = %(now)s WHERE id = %(id)s AND team_id = %(team)s AND live AND done_at IS NULL",
            "UPDATE job SET failed = TRUE WHERE id = %(id)s AND team_id = %(team)s AND live AND done_at IS NULL",
        ),
        "column-an-outer-query-can-own": ("SELECT id ROWS", "SELECT (SELECT name ROWS) FROM team"),
        "table-is-a-cte": (
            "WITH job AS (SELECT * FROM a) SELECT id ROWS",
            "WITH job AS (SELECT * FROM b) SELECT name ROWS",
        ),
        "same-query-with-other-spacing": ("SELECT id ROWS", "SELECT id\nROWS"),
    }
    for name, (first, second) in lookups.items():
        with subtests.test(name):
            assert _check(_module(_rows("SELECT 1 ROWS", first), _rows("SELECT 2 ROWS", second))) == []
    for name, (first, second) in queries.items():
        with subtests.test(name):
            assert _check(_module(_rows(first, _ONE_TABLE), _rows(second, _ONE_TABLE))) == []


@pytest.mark.parametrize(
    ("first", "second"),
    [
        pytest.param(
            _last("SELECT job.id, (LAST) AS state FROM job"),
            _last("SELECT job.version, (LAST) AS state FROM job JOIN team ON team.id = job.team_id FOR UPDATE OF job"),
            id="select-list",
        ),
        pytest.param(
            _last("SELECT {fields}, (LAST) AS state FROM job"),
            _last("SELECT job.version, (LAST) AS state FROM job"),
            id="inserted-fragment-beside-it",
        ),
        pytest.param(
            _last("UPDATE job SET {changes} WHERE state = (LAST)"),
            _last("SELECT job.version, (LAST) AS state FROM job"),
            id="query-that-does-not-parse",
        ),
        pytest.param(
            _last("FROM job LEFT JOIN LATERAL (LAST) AS last ON TRUE"),
            _last("WITH last AS MATERIALIZED (\n  LAST\n) SELECT job.id FROM job, last"),
            id="fragment-and-cte",
        ),
        pytest.param(
            _last("SELECT job.note || ')(', (LAST) AS state FROM job -- the last one :("),
            _last("SELECT job.id /* ( */, (LAST) AS state FROM job"),
            id="brackets-in-text-and-comments",
        ),
    ],
)
def test_reports_a_subquery_repeated_in_another_query(first: str, second: str) -> None:
    diagnostics = _check(_module(first, second))

    assert [(item.line, item.code) for item in diagnostics] == [(3, "SARJ830")]
    assert "a subquery on `run`" in diagnostics[0].message


def test_subquery_stays_silent_when_it_is_small_different_or_not_certain(subtests: pytest.Subtests) -> None:
    subqueries = {
        "two-conditions": (_LAST.replace(" AND run.state IS NOT NULL", ""),) * 2,
        "another-order": (_LAST, _LAST.replace("DESC", "ASC")),
        "another-condition": (_LAST, _LAST.replace("IS NOT NULL", "IS NULL")),
        "another-parameter": (
            _LAST.replace("run.state IS NOT NULL", "run.kind = %(kind)s"),
            _LAST.replace("run.state IS NOT NULL", "run.kind = %(other)s"),
        ),
        "positional-value": (_LAST.replace("run.state IS NOT NULL", "run.kind = %s"),) * 2,
        "numbered-value": (_LAST.replace("run.state IS NOT NULL", "run.kind = $1"),) * 2,
        "format-field": (_LAST.replace("run.state IS NOT NULL", "{condition}"),) * 2,
        "only-the-key": ("SELECT run.state FROM run WHERE run.job_id = job.id",) * 2,
        "text-that-is-not-sql": ("SELECT the run AND the team AND the job",) * 2,
    }
    for name, (first, second) in subqueries.items():
        with subtests.test(name):
            assert (
                _check(
                    _module(
                        _last("SELECT job.id, (LAST) AS state FROM job", first),
                        _last("SELECT job.version, (LAST) AS state FROM job", second),
                    )
                )
                == []
            )
    with subtests.test("another-outer-table"):
        assert (
            _check(
                _module(
                    _last("SELECT job.id, (LAST) AS state FROM job"),
                    _last("SELECT {fields}, (LAST) AS state FROM task AS job"),
                )
            )
            == []
        )
    with subtests.test("same-query"):
        query = _last("SELECT job.id, (LAST) AS state FROM job")
        assert _check(_module(query, query)) == []
    with subtests.test("repeated-inside-one-query"):
        assert _check(_module(_last("SELECT (LAST) AS a, (LAST) AS b FROM job"), _sql("SELECT id FROM job"))) == []


_BARE_COLUMNS = "SELECT state FROM run WHERE owner_id = boss_id AND live AND kind = 'a' ORDER BY id DESC LIMIT 1"


def test_reports_a_subquery_whose_bare_columns_have_the_same_possible_tables(subtests: pytest.Subtests) -> None:
    pairs = {
        "same-outer-table": ("SELECT id, (LAST) FROM job", "UPDATE job SET state = (LAST) WHERE id = 1"),
        "inserted-fields": ("SELECT {fields}, (LAST) FROM job", "SELECT id, (LAST) FROM job"),
        "ctes-see-no-outer-table": (
            "WITH last AS (LAST) SELECT state FROM last, job",
            "WITH last AS (LAST) SELECT state FROM last, team",
        ),
        "outer-query-reads-the-same-table": (
            "WITH last AS (LAST) SELECT state FROM last",
            "SELECT id FROM run WHERE state = (LAST)",
        ),
    }
    for name, (first, second) in pairs.items():
        with subtests.test(name):
            diagnostics = _check(_module(_last(first, _BARE_COLUMNS), _last(second, _BARE_COLUMNS)))
            assert [(item.line, item.code) for item in diagnostics] == [(3, "SARJ830")]


def test_subquery_stays_silent_when_a_bare_column_can_belong_to_another_outer_table(subtests: pytest.Subtests) -> None:
    pairs = {
        "other-outer-table": ("SELECT id, (LAST) FROM job", "SELECT id, (LAST) FROM team"),
        "one-more-outer-table": (
            "SELECT id, (LAST) FROM job",
            "SELECT id, (LAST) FROM job JOIN team ON team.id = job.team_id",
        ),
        "inserted-join": ("SELECT id, (LAST) FROM job {joins}", "SELECT id, (LAST) FROM job"),
        "only-a-fragment": ("COALESCE((LAST), 'new')", "(LAST) = 'new'"),
        "query-that-does-not-parse": ("FROM job, LATERAL (LAST) AS last", "SELECT (LAST) FROM job"),
        "outer-cte": (
            "WITH job AS (SELECT * FROM a) SELECT id, (LAST) FROM job",
            "WITH job AS (SELECT * FROM b) SELECT id, (LAST) FROM job",
        ),
        "cte-inside-another-query": (
            "SELECT (WITH last AS (LAST) SELECT state FROM last) FROM job",
            "SELECT (WITH last AS (LAST) SELECT state FROM last) FROM team",
        ),
    }
    for name, (first, second) in pairs.items():
        with subtests.test(name):
            assert _check(_module(_last(first, _BARE_COLUMNS), _last(second, _BARE_COLUMNS))) == []


_CLOSE = "UPDATE job SET state = 'closed', closed_at = NOW() WHERE id = %s AND state = 'open'"


@pytest.mark.parametrize(
    ("first", "second"),
    [
        pytest.param(
            _CLOSE,
            "UPDATE job AS j SET closed_at = now(), state = 'closed' FROM team WHERE team.job_id = j.id AND j.state = 'open'",
            id="one-row-and-joined-rows",
        ),
        pytest.param(_CLOSE, _CLOSE.replace("= %s", "= ANY(%(ids)s::uuid[])") + " RETURNING id", id="many-keys"),
        pytest.param(
            _CLOSE,
            "WITH closed AS (CLOSE RETURNING id) SELECT {fields} FROM closed".replace("CLOSE", _CLOSE),
            id="inside-a-cte",
        ),
        pytest.param(
            _CLOSE,
            "WITH closed AS (CLOSE RETURNING id) {rest} SELECT id FROM closed".replace("CLOSE", _CLOSE),
            id="inside-a-query-that-does-not-parse",
        ),
        pytest.param(
            "UPDATE job SET started_at = COALESCE(started_at, NOW()) WHERE id = %s",
            "UPDATE job SET started_at = COALESCE(started_at, NOW()) WHERE id = %s "
            "RETURNING (SELECT name FROM team WHERE team.id = job.team_id)",
            id="value-worked-out-from-the-row",
        ),
        pytest.param(
            "UPDATE job SET tries = LEAST(tries + 1, max_tries), updated_at = NOW() WHERE id = %s RETURNING {fields}",
            "WITH picked AS (SELECT job_id FROM task) UPDATE job AS j SET tries = LEAST(j.tries + 1, j.max_tries), "
            "updated_at = NOW() FROM picked WHERE j.id = picked.job_id",
            id="counter-moved-by-a-cte",
        ),
    ],
)
def test_reports_an_update_repeated_in_another_query(first: str, second: str) -> None:
    diagnostics = _check(_module(_sql(first), _sql(second)))

    assert [(item.line, item.code) for item in diagnostics] == [(3, "SARJ830")]
    assert "an update of `job`" in diagnostics[0].message


def test_reports_a_repeated_update_of_columns_written_together_or_an_array_element(subtests: pytest.Subtests) -> None:
    updates = {
        "columns-written-together": (
            "UPDATE job SET (state, note) = ('closed', NULL) WHERE id = %s AND live",
            "UPDATE job AS j SET (state, note) = ('closed', NULL) FROM team WHERE j.id = team.job_id AND j.live",
        ),
        "array-element": (
            "UPDATE job SET tags[1] = 'closed', live = FALSE WHERE id = %s",
            "UPDATE job SET tags[1] = 'closed', live = FALSE WHERE id = ANY(%s)",
        ),
    }
    for name, (first, second) in updates.items():
        with subtests.test(name):
            assert [item.line for item in _check(_module(_sql(first), _sql(second)))] == [3]


def test_update_stays_silent_when_it_is_small_different_or_not_certain(subtests: pytest.Subtests) -> None:
    named = "UPDATE job SET state = 'closed', reason = %(reason)s WHERE id = %(id)s AND state = %(open)s AND live"
    joined = "UPDATE job AS j SET state = 'closed' FROM team WHERE j.id = team.job_id AND j.state = 'open'"
    together = "UPDATE job SET (state, note) = ('closed', NULL), live = FALSE WHERE id = %s AND state = 'open'"
    element = "UPDATE job SET tags[1] = 'closed', live = FALSE WHERE id = %s"
    field = "UPDATE job SET home.city = 'none', live = FALSE WHERE id = %s"
    updates = {
        "touch": ("UPDATE job SET updated_at = NOW() WHERE id = %s",),
        "given-value": ("UPDATE job SET name = %(name)s, updated_at = NOW() WHERE id = %(id)s",),
        "one-constant": ("UPDATE job SET state = 'closed' WHERE id = %s",),
        "no-where": ("UPDATE job SET state = 'closed', live = FALSE",),
        "another-table": (_CLOSE, _CLOSE.replace("job", "task")),
        "another-value": (_CLOSE, _CLOSE.replace("'closed'", "'cancelled'")),
        "another-state": (_CLOSE, _CLOSE.replace("'open'", "'failed'")),
        "one-more-assignment": (_CLOSE, _CLOSE.replace("closed_at", "reason = NULL, closed_at")),
        "one-more-key": (_CLOSE, _CLOSE + " AND team_id = %s"),
        "another-key": (_CLOSE, _CLOSE.replace("WHERE id", "WHERE team_id")),
        "another-named-value": (named, named.replace("%(reason)s", "%(note)s")),
        "another-named-state": (named, named.replace("%(open)s", "%(failed)s")),
        "positional-state": (_CLOSE.replace("'open'", "%s") + " AND live",),
        "positional-assignment": (_CLOSE.replace("'closed'", "%s") + " AND live",),
        "inserted-condition": (_CLOSE + " AND {condition}",),
        "inserted-table": (_CLOSE.replace("job", "{table}"),),
        "subquery": (_CLOSE.replace("id = %s", "id IN (SELECT job_id FROM team)"),),
        "value-of-another-table": (joined.replace("'closed'", "'closed', name = team.name"),),
        "other-use-of-another-table": (f"{joined} AND j.created_at < team.closed_at",),
        "column-that-two-tables-can-own": (joined.replace("j.state", "state"),),
        "delete": ("DELETE FROM job WHERE id = %s AND state = 'open' AND live",),
        "other-columns-written-together": (together, together.replace("note", "reason")),
        "columns-in-another-order": (together, together.replace("(state, note)", "(note, state)")),
        "another-array-element": (element, element.replace("[1]", "[2]")),
        "another-array": (element, element.replace("tags", "labels")),
        "positional-array-element": (element.replace("[1]", "[%s]"),),
        "another-named-array-element": (element.replace("[1]", "[%(a)s]"), element.replace("[1]", "[%(b)s]")),
        "field-of-another-composite": (field, field.replace("home.", "work.")),
        "inserted-column": (field.replace("home.city", "{column}"),),
    }
    for name, pair in updates.items():
        with subtests.test(name):
            assert _check(_module(_sql(pair[0]), _sql(pair[-1] + " RETURNING id"))) == []
    with subtests.test("repeated-inside-one-query"):
        twice = "WITH a AS (CLOSE RETURNING id), b AS (CLOSE RETURNING id) SELECT id FROM a, b".replace("CLOSE", _CLOSE)
        assert _check(_module(_sql(twice), _sql("SELECT id FROM job"))) == []
    with subtests.test("same-text"):
        assert _check(_module(_sql(_CLOSE), _sql(_CLOSE))) == []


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
        "numbered-value": (
            _sql("SELECT id FROM job WHERE claimed_at IS NULL OR claimed_at < NOW() - $1"),
            _sql("UPDATE job SET seen = TRUE WHERE claimed_at IS NULL OR claimed_at < NOW() - $1"),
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
