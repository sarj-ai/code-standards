from __future__ import annotations

from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_nominal_wrap_of_raw_field import NoNominalWrapOfRawField


_RECORDS = """\
from dataclasses import dataclass
from typing import NewType
from uuid import UUID

from pydantic import BaseModel

LedgerId = NewType("LedgerId", str)
EntryId = NewType("EntryId", UUID)
AuthorId = NewType("AuthorId", str)


class Ledger(BaseModel):
    id: str
    owner_id: LedgerId
    author: str | None = None
    label: str


@dataclass(frozen=True)
class Entry:
    id: UUID
    ledger: Ledger


class Holder:
    def __init__(self, ledger_id: str) -> None:
        self.ledger_id = ledger_id


def use(value: object) -> None: ...
"""


def _check(body: str, path: str = "app/ledgers.py") -> list[str]:
    return [item.message for item in NoNominalWrapOfRawField().check(Path(path), _RECORDS + body)]


def test_documented_examples() -> None:
    assert verify_native_rule(NoNominalWrapOfRawField, analyze) == 4


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("def run(ledger: Ledger) -> None:\n    use(LedgerId(ledger.id))\n", id="model-field"),
        pytest.param("def run(entry: Entry) -> None:\n    use(EntryId(entry.id))\n", id="dataclass-uuid-field"),
        pytest.param("def run(entry: Entry) -> None:\n    use(LedgerId(entry.ledger.id))\n", id="nested-field"),
        pytest.param("def run(ledger: Ledger) -> None:\n    use(AuthorId(ledger.label))\n", id="other-role-name"),
    ],
)
def test_reports_wrapped_raw_field(body: str) -> None:
    [message] = _check(body)
    assert "annotate the field as" in message


def test_finding_names_the_field_and_type_as_a_warning() -> None:
    [finding] = NoNominalWrapOfRawField().check(
        Path("app/ledgers.py"), _RECORDS + "def run(ledger: Ledger) -> None:\n    use(LedgerId(ledger.id))\n"
    )
    assert finding.severity is Severity.WARNING
    assert "`Ledger.id`" in finding.message
    assert "`LedgerId`" in finding.message


def test_reports_wrap_in_tests_of_a_production_field(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "fixture"\n', encoding="utf-8")
    (tmp_path / "ids.py").write_text('from typing import NewType\n\nLedgerId = NewType("LedgerId", str)\n')
    (tmp_path / "models.py").write_text("from pydantic import BaseModel\n\n\nclass Ledger(BaseModel):\n    id: str\n")
    tests = tmp_path / "tests"
    tests.mkdir()
    consumer = tests / "test_ledger.py"
    consumer.write_text(
        "from ids import LedgerId\nfrom models import Ledger\n\n\n"
        "def test_ledger(ledger: Ledger) -> None:\n    assert LedgerId(ledger.id)\n"
    )
    diagnostics = analyze([NoNominalWrapOfRawField.id], [consumer])
    assert [(item.path.name, item.line, item.code) for item in diagnostics] == [("test_ledger.py", 6, "SARJ777")]


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("def run(ledger: Ledger) -> None:\n    use(ledger.owner_id)\n", id="nominal-field"),
        pytest.param("def run(ledger: Ledger) -> None:\n    use(LedgerId(ledger.owner_id))\n", id="already-nominal"),
        pytest.param(
            "def run(ledger: Ledger) -> None:\n    use(AuthorId(ledger.author) if ledger.author else None)\n",
            id="optional-field",
        ),
        pytest.param("def run(raw: str) -> None:\n    use(LedgerId(raw))\n", id="parameter"),
        pytest.param("def run(entry: Entry) -> None:\n    use(LedgerId(str(entry.id)))\n", id="converted-value"),
        pytest.param("def run(entry: Entry) -> None:\n    use(LedgerId(entry.id))\n", id="other-carrier"),
        pytest.param("def run(holder: Holder) -> None:\n    use(LedgerId(holder.ledger_id))\n", id="init-attribute"),
        pytest.param("def run(payload) -> None:\n    use(LedgerId(payload.id))\n", id="unannotated-receiver"),
    ],
)
def test_skips_values_without_a_raw_first_party_field(body: str) -> None:
    assert _check(body) == []


def test_skips_fields_declared_in_tests() -> None:
    assert _check("def run(ledger: Ledger) -> None:\n    use(LedgerId(ledger.id))\n", "tests/test_ledgers.py") == []


_ATTEMPTS = """\
from dataclasses import dataclass
from enum import IntEnum, StrEnum

from pydantic import BaseModel


class Family(StrEnum):
    READ = "read"
    WRITE = "write"


class Only(StrEnum):
    ONE = "one"


class Priority(IntEnum):
    LOW = 1
    HIGH = 2


@dataclass(frozen=True)
class AttemptRow:
    family: str
    rank: int
    note: str | None


class Attempt(BaseModel):
    family: Family
    kind: str


def use(value: object) -> None: ...
"""


def _check_enum(body: str) -> list[str]:
    return [item.message for item in NoNominalWrapOfRawField().check(Path("app/attempts.py"), _ATTEMPTS + body)]


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("def run(row: AttemptRow) -> None:\n    use(Family(row.family))\n", id="dataclass-row"),
        pytest.param("def run(row: AttemptRow) -> None:\n    use(Priority(row.rank))\n", id="int-enum"),
        pytest.param("def run(attempt: Attempt) -> None:\n    use(Family(attempt.kind))\n", id="model-field"),
        pytest.param(
            "class Holder:\n    row: AttemptRow\n\n    def run(self) -> None:\n        use(Family(self.row.family))\n",
            id="nested-self-field",
        ),
    ],
)
def test_reports_enum_wrap_of_raw_field(body: str) -> None:
    [message] = _check_enum(body)
    assert "annotate the field as" in message


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("def run(attempt: Attempt) -> None:\n    use(Family(attempt.family))\n", id="enum-field"),
        pytest.param("def run(row: AttemptRow) -> None:\n    use(Only(row.family))\n", id="single-member-enum"),
        pytest.param("def run(row: AttemptRow) -> None:\n    use(Priority(row.family))\n", id="other-carrier"),
        pytest.param("def run(row: AttemptRow) -> None:\n    use(Family(row.note))\n", id="optional-field"),
        pytest.param(
            "def run(row: AttemptRow) -> None:\n    try:\n        use(Family(row.family))\n    except ValueError:\n"
            "        use(None)\n",
            id="caught-parse",
        ),
        pytest.param(
            "def run(row: AttemptRow) -> None:\n    if row.family not in set(Family):\n        raise ValueError\n"
            "    use(Family(row.family))\n",
            id="membership-guard",
        ),
    ],
)
def test_skips_enum_wraps_that_parse_open_values(body: str) -> None:
    assert _check_enum(body) == []
