import ast
import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._sql import sql_string_value, strip_sql_noise
from sarj_python_lint.rules._store_sql import string_expressions


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext


_COLUMN: Final = r"(?:\w+\.)*(?:timestamp|ts|\w+_(?:at|time|ts|timestamp))"
_NOW: Final = r"(?:now\(\s*\)|CURRENT_TIMESTAMP(?:\(\s*\))?)"
_MOMENT: Final = rf"(?:{_COLUMN}|(?:MIN|MAX|ANY_VALUE)\(\s*{_COLUMN}\s*\)|{_NOW})"
_LONG_UNIT: Final = r"(?:DAY|WEEK(?:\(\w+\))?|ISOWEEK|MONTH|QUARTER|YEAR|ISOYEAR)"
_DAY: Final = re.compile(
    rf"(?<![\w.$])(?:(?:DATE|toDate|toMonday|toStartOf(?:Day|Month|Quarter|Year))\s*\(\s*{_MOMENT}\s*\)"
    rf"|toStartOfWeek\(\s*{_MOMENT}\s*(?:,\s*\d\s*)?\)"
    rf"|TIMESTAMP_TRUNC\(\s*{_MOMENT}\s*,\s*{_LONG_UNIT}\s*\)"
    rf"|date_trunc\(\s*(?P<unit>\?\w*\s*),\s*{_MOMENT}\s*\)"
    rf"|EXTRACT\(\s*DATE\s+FROM\s+{_MOMENT}\s*\)"
    rf"|CAST\(\s*{_MOMENT}\s+AS\s+DATE\s*\)"
    rf"|{_MOMENT}\s*::\s*date\b)",
    re.IGNORECASE,
)
_TODAY: Final = re.compile(r"(?<![\w.$`])(?:CURRENT_DATE(?:\(\s*\)|\b(?!\s*[(.`]))|today\(\s*\))", re.IGNORECASE)
_LONG_QUOTED_UNIT: Final = re.compile(r"'(?:day|week|month|quarter|year)'", re.IGNORECASE)
_STORED_DAY: Final = re.compile(r"(?:\b\w*date\s*(?:=|[<>]=?)|\bBETWEEN)\s*$", re.IGNORECASE)
_COMPARED_TO_STORED_DAY: Final = re.compile(r"\s*(?:=|[<>]=?)\s*(?:\w+\.)*\w*date\b(?!\s*\()", re.IGNORECASE)
_SELECT: Final = re.compile(r"\bSELECT\b")
_FROM: Final = re.compile(r"\bFROM\b")
_SESSION_ZONE: Final = re.compile(r"session_timezone|SET\s+(?:LOCAL\s+|SESSION\s+)?TIME\s*ZONE", re.IGNORECASE)
_LOOK_BEHIND: Final = 80
_ONE_OFF_DIRECTORIES: Final = frozenset({"migrations", "scripts", "tools"})
_PATH: Final = "app/usage_report.py"
_BODY: Final = '''\
DAILY_CALLS = """
SELECT {day} AS day, COUNT(*) AS calls
FROM calls
GROUP BY day
"""
'''


@final
class NoSqlDayWithoutTimeZone(Rule):
    id = "no-sql-day-without-time-zone"
    code = "SARJ896"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Name the time zone when SQL turns a moment into a day.",
        rationale=(
            "`DATE(created_at)` in BigQuery, `toDate(created_at)` in ClickHouse and `created_at::date` in PostgreSQL "
            "use the zone of the server or the session, normally UTC, unless the column has its own. For readers in Riyadh that day starts "
            "at 03:00: a call at 01:00 is counted on the day before, and on the first of a month in the month before. "
            "The totals still add up, so nobody notices."
        ),
        remediation=(
            "Name the zone of the people who read the day: `DATE(created_at, 'Asia/Riyadh')`, "
            "`toDate(created_at, 'Asia/Riyadh')`, `CURRENT_DATE('Asia/Riyadh')`, or "
            "`(created_at AT TIME ZONE 'Asia/Riyadh')::date` for a PostgreSQL `timestamptz`. Change the date filter of the same query "
            "too. If you mean the UTC day, write `'UTC'` there."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reads string literals and f-strings that hold `SELECT` and `FROM` in capitals. It reports each query "
                "once, at its start, and names the expressions. Docstrings, tests, generated files and files below "
                "`migrations`, `scripts` or `tools` are excluded."
            ),
            (
                "A moment is recognized by its name: `timestamp`, `ts`, or an ending `_at`, `_time`, `_ts` or "
                "`_timestamp`, also inside `MIN`, `MAX` or `ANY_VALUE`. The type is not known: a ClickHouse column "
                "with its own zone is reported too, and so is a BigQuery `DATETIME` or a PostgreSQL `timestamp`. Those "
                "two hold no zone, so they must first be read in the zone they were written in."
            ),
            (
                "Silent when the day is compared with a stored date column, as in `event_date >= toDate(event_time)`, "
                "when a query only uses `CURRENT_DATE` or `today()` without such a day, and in a file that sets the time zone of the session. A zone that is set for the connection "
                "elsewhere is not seen."
            ),
            "Hours, `TIMESTAMP(@from_date)` and days built from interpolated columns are not checked.",
        ),
        examples={
            "server-day": RuleExample(
                title="A call at 01:00 in Riyadh is counted on the day before",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BODY.format(day="DATE(started_at)")},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "riyadh-day": RuleExample(
                title="The query names the readers' time zone",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _BODY.format(day="DATE(started_at, 'Asia/Riyadh')")},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        if (
            "SELECT" not in context.source
            or _is_internal(path)
            or context.generated
            or context.tree is None
            or _SESSION_ZONE.search(context.source)
        ):
            return []
        return [
            Diagnostic(path, query.lineno, query.col_offset + 1, self.code, _message(days), severity=Severity.WARNING)
            for query in string_expressions(context)
            if id(query) not in context.docstring_node_ids and (days := list(dict.fromkeys(_unzoned_days(query))))
        ]


def _is_internal(path: Path) -> bool:
    return is_test_path(path) or is_test_support_path(path) or not _ONE_OFF_DIRECTORIES.isdisjoint(path.parts)


def _unzoned_days(query: ast.expr) -> Iterator[str]:
    text = sql_string_value(query) or ""
    select = _SELECT.search(text)
    if select is None or _FROM.search(text, select.end()) is None:
        return
    code = strip_sql_noise(text, preserve_quoted_tokens=True)
    days = [day for day in _DAY.finditer(code) if _is_report_day(day, text)]
    for day in (*days, *(_TODAY.finditer(code) if days else ())):
        yield " ".join(text[slice(*day.span())].split())


def _is_report_day(day: re.Match[str], text: str) -> bool:
    unit = text[slice(*day.span("unit"))]
    return (
        (not unit or _LONG_QUOTED_UNIT.match(unit) is not None)
        and _STORED_DAY.search(day.string[: day.start()][-_LOOK_BEHIND:]) is None
        and _COMPARED_TO_STORED_DAY.match(day.string, day.end()) is None
    )


def _message(days: Sequence[str]) -> str:
    return (
        f"{', '.join(f'`{day}`' for day in days)} takes the day in the server's time zone, normally UTC: in Riyadh it "
        "starts at 03:00. Name the zone of the people who read it, such as 'Asia/Riyadh', here and in the query's date "
        "filter. If you mean the UTC day, write 'UTC'."
    )
