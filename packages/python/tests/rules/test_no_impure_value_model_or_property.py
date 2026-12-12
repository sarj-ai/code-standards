from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_impure_value_model_or_property import NoImpureValueModelOrProperty


def _check(source: str, path: str = "app/domain.py"):
    return NoImpureValueModelOrProperty().check(Path(path), source)


def test_documented_examples() -> None:
    verify_native_rule(NoImpureValueModelOrProperty, analyze)


@pytest.mark.parametrize(
    ("source", "expected_count"),
    [
        (
            """\
from datetime import UTC, datetime


class Session:
    def __init__(self, expires_at: datetime) -> None:
        self.expires_at = expires_at

    @property
    def is_expired(self) -> bool:
        return datetime.now(UTC) > self.expires_at
""",
            1,
        ),
        (
            """\
import os
from pathlib import Path
from pydantic import BaseModel, model_validator


class Settings(BaseModel):
    key_path: Path
    api_key: str = ""

    @model_validator(mode="after")
    def load_key(self) -> "Settings":
        os.environ["LOADED"] = "1"
        _ = self.key_path.read_text(encoding="utf-8")
        return self
""",
            2,
        ),
        (
            """\
import random
from pydantic import BaseModel, computed_field


class Sample(BaseModel):
    name: str

    @computed_field
    @property
    def jitter(self) -> float:
        return random.random()
""",
            1,
        ),
        (
            """\
import time


class Record:
    def __init__(self, count: int) -> None:
        self.count = count

    @property
    def current(self) -> int:
        self.count += 1
        return self.count

    def __repr__(self) -> str:
        return f"Record({time.time()})"
""",
            2,
        ),
        (
            """\
from datetime import datetime


def now_naive() -> datetime:
    return datetime.now()


def now_utc_deprecated() -> datetime:
    return datetime.utcnow()
""",
            2,
        ),
    ],
)
def test_flags_impure_hooks_and_naive_datetime(source: str, expected_count: int) -> None:
    findings = _check(source)
    assert len(findings) == expected_count
    assert all(f.code == "SARJ732" and f.severity is Severity.WARNING for f in findings)


@pytest.mark.parametrize(
    "source",
    [
        """\
from datetime import UTC, datetime
from functools import cached_property


class Token:
    def __init__(self, expires_at: datetime) -> None:
        self.expires_at = expires_at
        self._label: str | None = None

    @cached_property
    def summary(self) -> str:
        self._cached = True
        return self.expires_at.isoformat()

    @property
    def label(self) -> str:
        if self._label is None:
            self._label = self.expires_at.isoformat()
        return self._label

    def is_expired_at(self, now: datetime) -> bool:
        return now >= self.expires_at
""",
        """\
from datetime import UTC, datetime


def aware_now() -> datetime:
    return datetime.now(UTC)


def aware_kw_now() -> datetime:
    return datetime.now(tz=UTC)
""",
        """\
from pydantic import BaseModel, model_validator


class Normalized(BaseModel):
    value: str

    @model_validator(mode="after")
    def strip_value(self) -> "Normalized":
        self.value = self.value.strip()
        return self
""",
        """\
from datetime import datetime


def suppressed() -> datetime:
    return datetime.now()  # sarj-noqa: SARJ732 -- legacy local timestamp boundary
""",
        "# @generated\nfrom datetime import datetime\ndef f():\n    return datetime.now()\n",
        "def broken(:\n",
    ],
)
def test_accepts_pure_hooks_aware_now_and_exclusions(source: str) -> None:
    assert _check(source) == []


def test_skips_test_files() -> None:
    source = "from datetime import datetime\ndef f() -> datetime:\n    return datetime.now()\n"
    assert _check(source, path="tests/test_domain.py") == []
