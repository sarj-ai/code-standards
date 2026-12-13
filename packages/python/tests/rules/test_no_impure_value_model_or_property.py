from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Diagnostic, Severity
from sarj_python_lint.rules.no_impure_value_model_or_property import NoImpureValueModelOrProperty


def _check(source: str, path: str = "app/domain.py") -> list[Diagnostic]:
    return NoImpureValueModelOrProperty().check(Path(path), source)


def _lines(source: str) -> list[int]:
    findings = _check(source)
    assert all(f.code == "SARJ732" and f.severity is Severity.ERROR for f in findings)
    return [f.line for f in findings]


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
    ],
)
def test_flags_impure_hooks(source: str, expected_count: int) -> None:
    assert len(_lines(source)) == expected_count


def test_global_naive_datetime_is_left_to_ruff() -> None:
    source = """\
from datetime import datetime


def now_naive() -> datetime:
    return datetime.now()


def now_utc_deprecated() -> datetime:
    return datetime.utcnow()


class Clock:
    def read(self) -> datetime:
        return datetime.now()
"""
    assert _check(source) == []


def test_clock_reads_inside_hooks_are_flagged_naive_or_aware() -> None:
    source = """\
from datetime import UTC, datetime
from pydantic import BaseModel, model_validator


class Event(BaseModel):
    at: datetime | None = None

    @property
    def age(self) -> float:
        return (datetime.now() - self.at).total_seconds()

    @model_validator(mode="after")
    def stamp(self) -> "Event":
        _ = datetime.utcnow()
        return self

    def __repr__(self) -> str:
        return f"Event({datetime.now(UTC)})"
"""
    findings = _check(source)
    assert [f.line for f in findings] == [10, 14, 18]
    assert all("wall-clock read" in f.message for f in findings)
    assert all(f.severity is Severity.ERROR for f in findings)


def test_flags_environment_access_once_per_reference() -> None:
    source = """\
import os
from os import environ
from pydantic import BaseModel, model_validator


class Settings(BaseModel):
    name: str = ""

    @model_validator(mode="after")
    def load(self) -> "Settings":
        _ = environ["KEY"]
        _ = environ.get("KEY")
        _ = os.environ.get("KEY")
        _ = os.environ["KEY"]
        _ = os.environb[b"KEY"]
        _ = os.getenv("KEY")
        return self
"""
    findings = _check(source)
    assert [f.line for f in findings] == [11, 12, 13, 14, 15, 16]
    assert "`os.environb`" in findings[4].message


def test_flags_provable_path_io_only() -> None:
    source = """\
from datetime import UTC, datetime
from pathlib import Path
from pydantic import BaseModel, model_validator


class Loader(BaseModel):
    file_path: str
    text: str
    stamp: datetime

    @model_validator(mode="after")
    def load(self) -> "Loader":
        if Path(self.file_path).is_file():
            with Path(self.file_path).open() as handle:
                _ = handle.read()
        _ = Path.cwd()
        _ = Path.home()
        _ = self.text.replace("a", "b")
        _ = self.stamp.replace(tzinfo=UTC)
        return self

    @property
    def client_payload(self) -> str:
        return self.client.open().read()
"""
    assert _lines(source) == [13, 14, 16, 17]


def test_unrelated_local_shadowing_does_not_disable_checks() -> None:
    source = """\
def helper(open: bool, property: int) -> bool:
    return open and property > 0


class Loader:
    @property
    def payload(self) -> str:
        with open("data.txt") as handle:
            return handle.read()

    @property
    def custom(self, open=lambda path: path) -> str:
        return open("data.txt")

    @property
    def local(self) -> str:
        open = str
        return open("data.txt")
"""
    assert _lines(source) == [8]


@pytest.mark.parametrize(
    ("body", "expected_lines"),
    [
        ("self.a = self.b = 1", [8, 8]),
        ("self.a, self.b = 1, 2", [8, 8]),
        ("[self.a, *self.b] = (1, 2)", [8, 8]),
        ("self.items[0] = 1", [8]),
        ("self.items[0][1] = 1", [8]),
        ("self.items[0] += 1", [8]),
        ("del self.items[0]", [8]),
        ("del self.a", [8]),
        ("self.a: int = 1", [8]),
        ("self.items.append(1)", [8]),
        ('self.cache.setdefault("k", 1)', [8]),
        ("self.cache.clear()", [8]),
        ("self.cache.update({})", [8]),
        ("self.items.pop()", [8]),
    ],
)
def test_flags_indirect_self_mutations(body: str, expected_lines: list[int]) -> None:
    source = f"""\
class Box:
    def __init__(self) -> None:
        self.items: list[int] = []
        self.cache: dict[str, int] = {{}}

    @property
    def value(self) -> int:
        {body}
        return 1
"""
    assert _lines(source) == expected_lines


def test_reports_actual_receiver_name() -> None:
    source = """\
class Box:
    def __eq__(this, other: object) -> bool:
        this.count += 1
        return this is other
"""
    (finding,) = _check(source)
    assert "`this.count`" in finding.message


def test_validator_self_writes_are_left_to_frozen_model_rule() -> None:
    source = """\
from pydantic import BaseModel, model_validator


class Normalized(BaseModel):
    value: str

    @model_validator(mode="after")
    def strip_value(self) -> "Normalized":
        self.value = self.value.strip()
        return self
"""
    assert _check(source) == []


def test_accepts_lazy_memoization_and_cached_property() -> None:
    source = """\
import functools
from datetime import datetime
from functools import cached_property


class Token:
    def __init__(self, expires_at: datetime) -> None:
        self.expires_at = expires_at
        self._label: str | None = None

    @cached_property
    def summary(self) -> str:
        self._cached = True
        return self.expires_at.isoformat()

    @functools.cached_property
    def other(self) -> str:
        self._other = True
        return ""

    @property
    def label(self) -> str:
        if self._label is None:
            self._label = self.expires_at.isoformat()
        return self._label

    @property
    def frozen_label(self) -> str:
        object.__setattr__(self, "_label", self.expires_at.isoformat())
        return ""

    def is_expired_at(self, now: datetime) -> bool:
        return now >= self.expires_at
"""
    assert _check(source) == []


def test_flags_additional_stdlib_effects() -> None:
    source = """\
import builtins
import io
import os
import secrets
import shutil
import subprocess
import time
import uuid


class Record:
    @property
    def effects(self) -> object:
        time.sleep(1)
        _ = secrets.token_hex(8)
        _ = uuid.uuid4()
        _ = uuid.uuid7()
        _ = os.listdir(".")
        shutil.rmtree("build")
        subprocess.run(["true"], check=True)
        _ = io.open("a.txt")
        _ = builtins.open("a.txt")
        return uuid.uuid5(uuid.NAMESPACE_DNS, "example.com")

    @builtins.property
    def stamp(self) -> float:
        return time.monotonic()
"""
    assert _lines(source) == [14, 15, 16, 17, 18, 19, 20, 21, 22, 27]


def test_flags_imports_local_to_the_hook() -> None:
    source = """\
from datetime import datetime as _dt


class Token:
    expires_at: _dt

    @property
    def is_expired(self) -> bool:
        from datetime import UTC, datetime

        return datetime.now(UTC) > self.expires_at

    @property
    def jitter(self) -> float:
        import random as rng

        return rng.random()

    @property
    def rebound(self) -> float:
        from datetime import datetime

        datetime = self.expires_at
        return datetime.now()
"""
    assert _lines(source) == [11, 17]


@pytest.mark.parametrize(
    ("source", "path"),
    [
        (
            """\
from datetime import UTC, datetime


class Token:
    @property
    def stamp(self) -> datetime:
        return datetime.now(UTC)  # sarj-noqa: SARJ732 -- legacy local timestamp boundary
""",
            "app/domain.py",
        ),
        (
            "# @generated\nimport time\nclass A:\n    @property\n    def t(self):\n        return time.time()\n",
            "app/domain.py",
        ),
        ("class A:\n    @property\n    def broken(:\n", "app/domain.py"),
        (
            "import time\nclass A:\n    @property\n    def t(self):\n        return time.time()\n",
            "tests/test_domain.py",
        ),
        (
            "import time\nclass A:\n    @property\n    def t(self):\n        return time.time()\n",
            "app/fakes.py",
        ),
    ],
)
def test_exclusions(source: str, path: str) -> None:
    assert _check(source, path=path) == []
