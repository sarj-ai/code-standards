from pathlib import Path

import pytest

from sarj_python_lint.rules.no_utc_date_as_today import NoUtcDateAsToday


_IMPORTS = """\
import datetime as dt
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
"""
_DAY = "datetime.now(UTC).date().isoformat()"


def _inside(*statements: str, name: str = "send", parameters: str = "") -> str:
    body = "\n".join(f"    {statement}" for statement in statements)
    return f"{_IMPORTS}\n\ndef {name}({parameters}):\n{body}\n"


_REPORTED = {
    "field": _inside(f'return {{"execution_date": {_DAY}}}'),
    "keyword": _inside(f"request(start_date={_DAY})"),
    "argument": _inside(f"current = month_key({_DAY})"),
    "month-of-the-day": _inside(f"request(month={_DAY}[:7])"),
    "default": _inside(f"request(day=asked or {_DAY})", parameters="asked"),
    "choice": _inside(f"request(day=asked if asked else {_DAY})", parameters="asked"),
    "sentence": _inside('return f"Today is {datetime.now(UTC).date()}."'),
    "sentence-with-text": _inside(f'return f"Today is {{{_DAY}}}. Answer in Arabic."'),
    "sentence-with-format": _inside('return f"Today is {datetime.now(UTC):%A, %d %B %Y}."'),
    "strftime": _inside('request(day=datetime.now(UTC).strftime("%Y-%m-%d"))'),
    "sliced-timestamp": _inside("request(day=datetime.now(UTC).isoformat()[:10])"),
    "str": _inside("request(day=str(datetime.now(UTC).date()))"),
    "module-alias": _inside("request(day=dt.datetime.now(tz=dt.timezone.utc).date().isoformat())"),
    "named-moment": _inside("now = datetime.now(UTC)", "request(day=now.date().isoformat(), sent_at=now)"),
    "named-day": _inside("today = datetime.now(UTC).date()", "request(day=today.isoformat())"),
    "named-text": _inside(f"today = {_DAY}", 'return {"day": today}'),
    "yesterday": _inside("request(day=(datetime.now(UTC) - timedelta(days=1)).date().isoformat())"),
    "tomorrow": _inside("today = datetime.now(UTC).date()", "request(day=(today + timedelta(1)).isoformat())"),
    "outcome-is-not-utc": _inside(f'return {{"outcome_date": {_DAY}}}'),
}

_SILENT = {
    "riyadh": _inside('request(day=datetime.now(ZoneInfo("Asia/Riyadh")).date().isoformat())'),
    "fixed-offset": _inside("request(day=datetime.now(timezone(timedelta(hours=3))).date().isoformat())"),
    "offset-added-by-hand": _inside("request(day=(datetime.now(UTC) + timedelta(hours=3)).date().isoformat())"),
    "converted": _inside("request(day=datetime.now(UTC).astimezone(zone).date().isoformat())", parameters="zone"),
    "full-timestamp": _inside("request(sent_at=datetime.now(UTC).isoformat())"),
    "date-and-time": _inside('request(sent_at=datetime.now(UTC).strftime("%Y-%m-%d %H:%M"))'),
    "month-only": _inside('request(month=datetime.now(UTC).strftime("%Y-%m"))'),
    "date-object": _inside("request(day=datetime.now(UTC).date())"),
    "returned": _inside(f"return {_DAY}"),
    "injected-clock": _inside("request(day=now.date().isoformat())", parameters="now"),
    "several-values": _inside("now = datetime.now(UTC)", "now = shift(now)", "request(day=now.date().isoformat())"),
    "own-datetime": "def send(datetime, UTC):\n    request(day=datetime.now(UTC).date().isoformat())\n",
    "equality": _inside(f"today = {_DAY}", "if row.day == today:", "    request(day=today)", parameters="row"),
    "lookup": _inside(f"today = {_DAY}", "request(day=today, calls=counts[today])", parameters="counts"),
    "membership": _inside(f"today = {_DAY}", "request(day=today, seen=today in days)", parameters="days"),
    "compared-date": _inside(
        "today = datetime.now(UTC).date()",
        "request(day=today.isoformat(), due=row.created_at.date() == today)",
        parameters="row",
    ),
    "time-of-the-same-moment": _inside(
        "now = datetime.now(UTC)", 'return {"date": now.strftime("%Y-%m-%d"), "time": now.strftime("%H:%M:%S")}'
    ),
    "counter": _inside(f"counts.setdefault({_DAY}, 0)", parameters="counts"),
    "start-of-utc-day-format": _inside('request(since=datetime.now(UTC).strftime("%Y-%m-%dT00:00:00Z"))'),
    "format-says-utc": _inside('request(day=datetime.now(UTC).strftime("%Y-%m-%d UTC"))'),
    "zone-beside-the-field": _inside(f'return {{"timezone": "UTC", "day": {_DAY}}}'),
    "zone-beside-the-argument": _inside(f'request(day={_DAY}, tz="UTC")'),
    "dictionary-key": _inside(f"return {{{_DAY}: 1}}"),
    "label-field": _inside(f'return {{"cache_key": {_DAY}}}'),
    "label-argument": _inside(f"request(filename={_DAY})"),
    "path": _inside(f"return Path({_DAY})"),
    "log": _inside(f"logger.info('ready', day={_DAY})"),
    "file-name": _inside("return f'attachment; filename=calls-{datetime.now(UTC).date()}.csv'"),
    "object-name": _inside("return f'exports/{datetime.now(UTC):%Y-%m-%d}/calls'"),
    "only-the-day": _inside("return f'{datetime.now(UTC):%Y-%m-%d}'"),
    "sql": _inside(f'return f"SELECT count(*) FROM calls WHERE day > {{{_DAY}}} LIMIT 1"'),  # ruff: ignore[suspicious-sql-string-construction] -- source text of a fixture, never executed
    "start-of-utc-day": _inside("return f'Since {datetime.now(UTC).date()}T00:00:00Z the line is down'"),
    "sentence-says-utc": _inside('return f"Today is {datetime.now(UTC).date()} in UTC."'),
    "field-says-utc": _inside(f'return {{"utc_date": {_DAY}}}'),
    "name-says-utc": _inside(f"utc_today = {_DAY}", "request(day=utc_today)"),
    "function-says-utc": _inside(f"request(day={_DAY})", name="send_utc_usage"),
    "comment-says-utc": _inside("# The provider bills by UTC day.", f"request(day={_DAY})"),
    "trailing-comment": _inside(f"request(day={_DAY})  # UTC, like the provider's invoice"),
}


@pytest.mark.parametrize("source", [pytest.param(source, id=name) for name, source in _REPORTED.items()])
def test_reports_the_utc_day_once(source: str) -> None:
    [finding] = NoUtcDateAsToday().check(Path("app/statements.py"), source)
    assert "still yesterday's date" in finding.message


@pytest.mark.parametrize("source", [pytest.param(source, id=name) for name, source in _SILENT.items()])
def test_leaves_other_dates_alone(source: str) -> None:
    assert NoUtcDateAsToday().check(Path("app/statements.py"), source) == []


def test_skips_files_that_nobody_runs_for_a_customer(subtests: pytest.Subtests) -> None:
    for path in ("tests/test_send.py", "app/bank_stub.py", "scripts/report.py", "tools/release/stamp.py"):
        with subtests.test(path=path):
            assert NoUtcDateAsToday().check(Path(path), _REPORTED["field"]) == []
