from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.prefer_typed_range_object import PreferTypedRangeObject


if TYPE_CHECKING:
    from pathlib import Path


_RULE = PreferTypedRangeObject.id


def _run(tmp_path: Path, source: str, *, rel: str = "app/metrics.py") -> list[tuple[int, str]]:
    path = tmp_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return [(d.line, d.code) for d in analyze([_RULE], [path])]


def test_documented_examples() -> None:
    verify_native_rule(PreferTypedRangeObject, analyze)


@pytest.mark.parametrize(
    "source",
    [
        "from datetime import date\n\ndef report(from_date: date, to_date: date) -> int:\n    return (to_date - from_date).days\n",
        "from datetime import date\n\ndef report(from_date: 'date', to_date: date) -> int:\n    return (to_date - from_date).days\n",
        "from datetime import datetime\n\ndef calls(start: datetime, end: datetime) -> list[str]:\n    return []\n",
        "from datetime import datetime\n\ndef query(date_from: datetime | None, date_to: datetime | None) -> int:\n    return 0\n",
        "def capture(min_digits: int, max_digits: int) -> bool:\n    return min_digits < max_digits\n",
        (
            "from datetime import datetime\nfrom pydantic import BaseModel\n\n"
            "class ExportParams(BaseModel):\n"
            "    account_id: str\n"
            "    start_date: datetime | None = None\n"
            "    end_date: datetime | None = None\n"
        ),
        (
            "from datetime import date\nfrom pydantic import BaseModel\n\n"
            "class DateRange(BaseModel):\n"
            "    start_date: 'date | None' = None\n"
            "    end_date: 'date | None' = None\n"
        ),
        (
            "from dataclasses import dataclass\n\n"
            "@dataclass(frozen=True, slots=True)\n"
            "class TimedStep:\n"
            "    name: str\n"
            "    start_at: float\n"
            "    end_at: float\n"
        ),
        (
            "from dataclasses import dataclass\nfrom datetime import date\n\n"
            "@dataclass(frozen=True, slots=True)\n"
            "class UnvalidatedRange:\n"
            "    start_date: date\n"
            "    end_date: date\n"
        ),
        (
            "from datetime import date\n\n"
            "class InvalidRangeError(ValueError):\n"
            "    def compare(self, start: date, end: date) -> bool:\n"
            "        return start <= end\n"
        ),
    ],
    ids=[
        "from-to-date-fn",
        "quoted-date-fn",
        "temporal-start-end-fn",
        "optional-date-from-to-fn",
        "min-max-int-fn",
        "pydantic-model-with-other-fields",
        "quoted-optional-pydantic-bounds",
        "dataclass-with-other-fields",
        "range-class-without-ordering-check",
        "ordinary-method-on-exception",
    ],
)
def test_flags_loose_range_bounds(tmp_path: Path, source: str) -> None:
    path = tmp_path / "app/service.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    findings = analyze([_RULE], [path])
    assert len(findings) == 1
    assert findings[0].code == "SARJ723"
    assert findings[0].severity is Severity.ERROR


@pytest.mark.parametrize(
    "source",
    [
        (
            "from dataclasses import dataclass\nfrom datetime import date\n\n"
            "@dataclass(frozen=True, slots=True)\n"
            "class DateRange:\n"
            "    start_date: date\n"
            "    end_date: date\n\n"
            "    def __post_init__(self) -> None:\n"
            "        if self.start_date > self.end_date:\n"
            "            raise ValueError('inverted')\n\n"
            "    @classmethod\n"
            "    def from_bounds(cls, start_date: date, end_date: date) -> 'DateRange':\n"
            "        return cls(start_date=start_date, end_date=end_date)\n"
        ),
        (
            "from datetime import datetime\nfrom typing import Self\nfrom pydantic import BaseModel, model_validator\n\n"
            "class TimeWindow(BaseModel):\n"
            "    start: datetime\n"
            "    end: datetime\n\n"
            "    @model_validator(mode='after')\n"
            "    def check_order(self) -> Self:\n"
            "        if self.start > self.end:\n"
            "            raise ValueError('inverted')\n"
            "        return self\n"
        ),
        (
            "from datetime import datetime\n\n"
            "class Router:\n"
            "    def get(self, path: str):\n"
            "        return lambda fn: fn\n\n"
            "router = Router()\n\n"
            "@router.get('/events')\n"
            "def list_events(date_from: datetime | None = None, date_to: datetime | None = None) -> list[str]:\n"
            "    return []\n"
        ),
        "def slice_text(text: str, start: int, end: int) -> str:\n    return text[start:end]\n",
        "def mismatched(start_date: str, end_date: str) -> tuple[str, str]:\n    return start_date, end_date\n",
        (
            "from datetime import date\nfrom typing import ClassVar\nfrom pydantic import BaseModel\n\n"
            "class Settings(BaseModel):\n"
            "    start_date: 'ClassVar[date]' = date(2026, 1, 1)\n"
            "    end_date: 'ClassVar[date]' = date(2026, 1, 31)\n"
        ),
        (
            "from datetime import date\n\n"
            "class StatementError(ValueError):\n"
            "    pass\n\n"
            "class InvalidStatementPeriodError(StatementError):\n"
            "    def __init__(self, start: date, end: date) -> None:\n"
            "        super().__init__(f'Statement period ends ({end}) before it starts ({start})')\n"
        ),
        (
            "from datetime import date\n\n"
            "class InvalidPeriodError(ValueError):\n"
            "    def __new__(cls, start: date, end: date) -> 'InvalidPeriodError':\n"
            "        return super().__new__(cls, f'{start} to {end}')\n"
        ),
        (
            "from datetime import time\n\n"
            "def in_daily_window(current: time, start: time, end: time) -> bool:\n"
            "    return start <= current < end if start < end else current >= start or current < end\n"
        ),
        (
            "from dataclasses import dataclass\n\n"
            "@dataclass(frozen=True, slots=True)\n"
            "class InFlightStep:\n"
            "    name: str\n"
            "    start_at: float\n"
            "    end_at: float | None = None\n"
        ),
        (
            "from datetime import datetime\n\n"
            "def elapsed_seconds(start: datetime | None, end: datetime) -> float | None:\n"
            "    return None if start is None else (end - start).total_seconds()\n"
        ),
        (
            "from datetime import datetime\nfrom typing import Self\nfrom pydantic import BaseModel, model_validator\n\n"
            "class ScheduledNotice(BaseModel):\n"
            "    title: str\n"
            "    starts_at: datetime\n"
            "    ends_at: datetime\n\n"
            "    @model_validator(mode='after')\n"
            "    def validate_window(self) -> Self:\n"
            "        if self.starts_at >= self.ends_at:\n"
            "            raise ValueError('inverted')\n"
            "        return self\n"
        ),
        (
            "from datetime import datetime, timedelta\nfrom typing import Self\nfrom pydantic import BaseModel, model_validator\n\n"
            "class DashboardQuery(BaseModel):\n"
            "    start: datetime\n"
            "    end: datetime\n"
            "    granularity: str = 'day'\n\n"
            "    @model_validator(mode='after')\n"
            "    def _bounded(self) -> Self:\n"
            "        window = self.end - self.start\n"
            "        if window <= timedelta():\n"
            "            raise ValueError('inverted')\n"
            "        return self\n"
        ),
    ],
    ids=[
        "validated-dataclass-range-and-factory",
        "validated-pydantic-range",
        "fastapi-http-route-handler",
        "numeric-start-end-slice",
        "untyped-string-bounds",
        "quoted-class-variables",
        "exception-constructor-describes-reversed-bounds",
        "exception-new-describes-reversed-bounds",
        "cyclic-wall-clock-time-window",
        "asymmetric-optional-dataclass-bounds",
        "asymmetric-optional-function-bounds",
        "non-dedicated-model-with-ordering-validator",
        "non-dedicated-model-with-difference-validator",
    ],
)
def test_allows_validated_ranges_and_exemptions(tmp_path: Path, source: str) -> None:
    assert _run(tmp_path, source) == []


def test_skips_tests_and_respects_suppression(tmp_path: Path) -> None:
    source = "from datetime import date\n\ndef report(from_date: date, to_date: date) -> int:\n    return 0\n"
    assert _run(tmp_path, source, rel="tests/test_metrics.py") == []

    suppressed = (
        "from datetime import date\n\n"
        "def report(from_date: date, to_date: date) -> int:  # sarj-noqa: SARJ723 -- wire contract\n"
        "    return 0\n"
    )
    assert _run(tmp_path, suppressed) == []
