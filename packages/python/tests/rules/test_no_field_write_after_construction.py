from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Diagnostic, Severity
from sarj_python_lint.rules.no_field_write_after_construction import NoFieldWriteAfterConstruction


if TYPE_CHECKING:
    from pathlib import Path


_RULE = "no-field-write-after-construction"
_MODELS = """\
from datetime import datetime

import pydantic
from pydantic import BaseModel, ConfigDict


class Base(BaseModel):
    pass


class ExportRow(Base):
    created_at: datetime
    started_at: datetime | None = None


class Models(BaseModel):
    stt: str


class Settings(BaseModel):
    failure_message: str
    models: Models


class Frozen(BaseModel):
    model_config = ConfigDict(frozen=True)
    created_at: datetime


class Assigned(BaseModel):
    model_config = pydantic.ConfigDict(validate_assignment=True)
    created_at: datetime


class Counter(BaseModel):
    count: int = 0

    def bump(self) -> None:
        self.count += 1


class Plain:
    created_at: datetime
"""


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'fixture'\nversion = '0.1.0'\n", encoding="utf-8")
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "app" / "models.py").write_text(_MODELS, encoding="utf-8")
    return tmp_path


def _check(project: Path, body: str, name: str = "app/use.py") -> list[str]:
    path = project / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return [finding.message for finding in analyze([_RULE], [path])]


def test_documented_examples() -> None:
    def analyze_examples(rule_ids: list[str], paths: list[Path]) -> list[Diagnostic]:
        findings = analyze(rule_ids, paths)
        assert all(finding.severity is Severity.ERROR for finding in findings)
        return findings

    verify_native_rule(NoFieldWriteAfterConstruction, analyze_examples)


_HEADER = "from datetime import UTC\n\nimport app.models as models\nfrom app.models import Assigned, Counter, ExportRow, Frozen, Plain, Settings\n\n\n"


@pytest.mark.parametrize(
    ("body", "count"),
    [
        (
            (
                "def read(values):\n    row = ExportRow.model_validate(values)\n"
                "    row.created_at = row.created_at.replace(tzinfo=UTC)\n"
                "    if row.started_at is not None:\n        row.started_at = row.started_at.replace(tzinfo=UTC)\n"
                "    return row\n"
            ),
            1,
        ),
        ("def make(at):\n    row = models.ExportRow(created_at=at)\n    row.started_at = at\n    return row\n", 1),
        (
            (
                "def override(base: Settings, stt):\n    settings = base.model_copy(deep=True)\n"
                "    settings.models.stt = stt\n    return settings\n"
            ),
            1,
        ),
        ("async def make(at):\n    row = ExportRow(created_at=at)\n    row.started_at = at\n    return row\n", 1),
        ("def make(at):\n    row = ExportRow(created_at=at, started_at=at)\n    return row\n", 0),
        (
            (
                "def make(at, started):\n    row = ExportRow(created_at=at)\n"
                "    if started is not None:\n        row.started_at = started\n    return row\n"
            ),
            0,
        ),
        (
            (
                "def make(at, done):\n    row = ExportRow(created_at=at)\n"
                "    if done:\n        row.started_at = at\n    else:\n        row.started_at = None\n    return row\n"
            ),
            1,
        ),
        (
            (
                "def make(at, done):\n    row = ExportRow(created_at=at)\n    if done:\n        row.started_at = at\n"
                "    return row\n"
            ),
            0,
        ),
        (
            (
                "def make(at, done, failed):\n    row = ExportRow(created_at=at)\n    if done:\n"
                "        row.started_at = at\n    elif failed:\n        row.started_at = None\n    return row\n"
            ),
            0,
        ),
        (
            (
                "def make(at, done, failed):\n    row = ExportRow(created_at=at)\n    if done:\n"
                "        row.started_at = at\n    elif failed:\n        row.started_at = None\n"
                "    else:\n        print(at)\n    return row\n"
            ),
            1,
        ),
        (
            (
                "def redact(source: ExportRow, secret):\n    row = source.model_copy(deep=True)\n"
                "    if secret:\n        row.started_at = None\n    return row\n"
            ),
            1,
        ),
        (
            (
                "def make(at, rows):\n    report = Settings.model_validate({})\n    report.models.stt = 'a'\n"
                "    report.failure_message.join(rows)\n    return report\n"
            ),
            1,
        ),
        (
            (
                "def make(at, rows):\n    report = Settings.model_validate({})\n    for row in rows:\n"
                "        report.models.items.append(row)\n    report.failure_message = 'x'\n    return report\n"
            ),
            0,
        ),
        ("def make(at):\n    row = Frozen.model_validate({'created_at': at})\n    return row\n", 0),
        ("def make(at):\n    row = Assigned(created_at=at)\n    row.created_at = at\n    return row\n", 0),
        ("def make():\n    counter = Counter()\n    counter.count = 2\n    return counter\n", 0),
        ("def make(at):\n    row = Plain()\n    row.created_at = at\n    return row\n", 0),
        (
            (
                "def make(at, rows):\n    row = ExportRow(created_at=at)\n    row = rows[0]\n    row.started_at = at\n"
                "    return row\n"
            ),
            0,
        ),
        (
            (
                "def make(at):\n    row = ExportRow(created_at=at)\n\n    def later():\n        row.started_at = at\n\n"
                "    return later\n"
            ),
            0,
        ),
    ],
)
def test_reports_patched_fresh_models(project: Path, body: str, count: int) -> None:
    assert len(_check(project, _HEADER + body)) == count


def test_message_names_every_patched_field(project: Path) -> None:
    body = (
        "def plan(status, at):\n    update = ExportRow(created_at=at)\n"
        "    update.started_at = at\n    update.created_at = at\n    return update\n"
    )
    [message] = _check(project, _HEADER + body)
    assert "`update` is a fresh `ExportRow`" in message
    assert "update.started_at, update.created_at" in message


def test_skips_tests(project: Path) -> None:
    body = "def test_row(at):\n    row = ExportRow(created_at=at)\n    row.started_at = at\n"
    assert _check(project, _HEADER + body, "tests/test_rows.py") == []


def test_respects_module_level_mutable_config_constant(project: Path) -> None:
    source = (
        "from pydantic import BaseModel, ConfigDict\n\n"
        "_MUTABLE = ConfigDict(frozen=False)\n\n"
        "class ExportRow(BaseModel):\n"
        "    model_config = _MUTABLE\n"
        "    created_at: str\n"
        "    started_at: str | None = None\n\n"
        "def make(at: str) -> ExportRow:\n"
        "    row = ExportRow(created_at=at)\n"
        "    row.started_at = at\n"
        "    return row\n"
    )
    assert _check(project, source) == []
