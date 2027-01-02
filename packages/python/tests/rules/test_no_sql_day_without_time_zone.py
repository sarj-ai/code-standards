from pathlib import Path

import pytest

from sarj_python_lint.rules.no_sql_day_without_time_zone import NoSqlDayWithoutTimeZone


def _selecting(expression: str) -> str:
    return f'QUERY = """\nSELECT {expression} AS day, COUNT(*)\nFROM calls c\nGROUP BY day\n"""\n'


_REPORTED = {
    "bigquery": "DATE(timestamp)",
    "qualified": "DATE(c.started_at)",
    "first-moment": "DATE(MIN(c.timestamp))",
    "week-of-a-day": "DATE_TRUNC(DATE(timestamp), WEEK)",
    "bigquery-month": "TIMESTAMP_TRUNC(created_at, MONTH)",
    "bigquery-week-start": "TIMESTAMP_TRUNC(created_at, WEEK(SUNDAY))",
    "clickhouse": "toDate(created_at)",
    "clickhouse-month": "toStartOfMonth(created_at)",
    "clickhouse-week-mode": "toStartOfWeek(created_at, 1)",
    "clickhouse-monday": "toMonday(created_at)",
    "bigquery-extract": "EXTRACT(DATE FROM created_at)",
    "postgres-cast": "c.created_at::date",
    "standard-cast": "CAST(created_at AS DATE)",
    "postgres-trunc": "date_trunc('day', created_at)",
    "postgres-now": "date_trunc('month', now())",
}

_SILENT = {
    "bigquery-zone": "DATE(timestamp, 'Asia/Riyadh')",
    "utc-on-purpose": "DATE(timestamp, 'UTC')",
    "zone-parameter": "DATE(timestamp, @timezone)",
    "zone-for-today": "CURRENT_DATE('Asia/Riyadh')",
    "zone-for-month": "TIMESTAMP_TRUNC(created_at, MONTH, @timezone)",
    "clickhouse-zone": "toDate(created_at, 'Asia/Riyadh')",
    "postgres-zone": "(created_at AT TIME ZONE 'Asia/Riyadh')::date",
    "postgres-trunc-zone": "date_trunc('day', created_at, 'Asia/Riyadh')",
    "postgres-trunc-converted": "date_trunc('day', created_at AT TIME ZONE 'UTC')",
    "minute": "date_trunc('minute', created_at)",
    "hour": "TIMESTAMP_TRUNC(created_at, HOUR)",
    "date-column": "DATE(birth_date)",
    "local-column": "toDate(created_ksa)",
    "date-parts": "DATE(2027, 1, 1)",
    "stored-day": "event_date >= toDate(event_time)",
    "stored-day-on-the-right": "toDate(event_time) = e.event_date",
    "partition-filter": "event_date >= DATE_SUB(CURRENT_DATE(), INTERVAL 7 DAY)",
    "range-to-today": "event_date BETWEEN CURRENT_DATE - 7 AND CURRENT_DATE",
    "quoted": "'DATE(timestamp)'",
    "comment": "1 -- DATE(timestamp)\n",
}


@pytest.mark.parametrize("expression", [pytest.param(sql, id=name) for name, sql in _REPORTED.items()])
def test_reports_a_day_without_a_time_zone(expression: str) -> None:
    [finding] = NoSqlDayWithoutTimeZone().check(Path("app/report.py"), _selecting(expression))
    assert finding.line == 1


@pytest.mark.parametrize("expression", [pytest.param(sql, id=name) for name, sql in _SILENT.items()])
def test_leaves_other_expressions_alone(expression: str) -> None:
    assert NoSqlDayWithoutTimeZone().check(Path("app/report.py"), _selecting(expression)) == []


def test_reports_an_interpolated_query_once_with_every_expression() -> None:
    source = (
        "def daily(table, zone):\n"
        '    return f"""SELECT DATE(timestamp) AS day, DATE(timestamp), DATE(MAX( sent_at )), DATE(read_at, {zone})\n'
        '    FROM {table}"""\n'
    )
    [finding] = NoSqlDayWithoutTimeZone().check(Path("app/report.py"), source)
    assert finding.line == 2
    assert finding.message.startswith("`DATE(timestamp)`, `DATE(MAX( sent_at ))` takes the day")


@pytest.mark.parametrize(
    "source",
    [
        pytest.param('NOTE = "DATE(timestamp) is the day in UTC"\n', id="prose"),
        pytest.param('def run():\n    """SELECT DATE(timestamp) FROM calls"""\n', id="docstring"),
        pytest.param(
            f'{_selecting("DATE(timestamp)")}SETTINGS = {{"session_timezone": "Asia/Riyadh"}}\n', id="session"
        ),
        pytest.param(f"SET = \"SET TIME ZONE 'Asia/Riyadh'\"\n{_selecting('created_at::date')}", id="set-time-zone"),
    ],
)
def test_leaves_text_and_zoned_sessions_alone(source: str) -> None:
    assert NoSqlDayWithoutTimeZone().check(Path("app/report.py"), source) == []


def test_skips_files_that_no_reader_depends_on(subtests: pytest.Subtests) -> None:
    for path in ("tests/test_report.py", "scripts/report.py", "tools/usage.py", "app/migrations/0001_days.py"):
        with subtests.test(path=path):
            assert NoSqlDayWithoutTimeZone().check(Path(path), _selecting("DATE(timestamp)")) == []


def test_names_today_beside_a_day_it_is_compared_with() -> None:
    idle = "DATE_DIFF(CURRENT_DATE(), DATE(MAX(sent_at)), DAY)"
    [finding] = NoSqlDayWithoutTimeZone().check(Path("app/report.py"), _selecting(idle))
    assert finding.message.startswith("`DATE(MAX(sent_at))`, `CURRENT_DATE()` takes the day")
