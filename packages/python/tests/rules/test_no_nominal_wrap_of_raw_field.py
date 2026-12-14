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


_CURSOR_ROWS = """\
from dataclasses import dataclass
from enum import StrEnum

from psycopg.rows import class_row
from pydantic import BaseModel


class Stage(StrEnum):
    OPEN = "open"
    CLOSED = "closed"


@dataclass(frozen=True)
class StageRow:
    key: str
    stage: str


class TypedStageRow(BaseModel):
    key: str
    stage: Stage


def one[Row](row: Row | None) -> Row:
    if row is None:
        raise LookupError
    return row


def use(value: object) -> None: ...
"""


def _check_rows(body: str) -> list[str]:
    return [item.message for item in NoNominalWrapOfRawField().check(Path("app/stages.py"), _CURSOR_ROWS + body)]


def _query(row: str, body: str) -> str:
    return (
        f"async def run(pool) -> None:\n    async with pool.connection() as conn, "
        f"conn.cursor(row_factory=class_row({row})) as cursor:\n        await cursor.execute('SELECT 1')\n"
        + "".join(f"        {line}\n" for line in body.splitlines())
    )


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("row = await cursor.fetchone()\nif row is not None:\n    use(Stage(row.stage))", id="fetchone"),
        pytest.param("row = one(await cursor.fetchone())\nuse(Stage(row.stage))", id="identity-helper"),
        pytest.param("use(Stage(one(await cursor.fetchone()).stage))", id="inline-fetch"),
        pytest.param("for row in await cursor.fetchall():\n    use(Stage(row.stage))", id="fetchall-loop"),
        pytest.param("async for row in cursor:\n    use(Stage(row.stage))", id="cursor-iteration"),
        pytest.param("use({row.key: Stage(row.stage) for row in await cursor.fetchall()})", id="comprehension"),
    ],
)
def test_reports_enum_wrap_of_class_row_cursor_field(body: str) -> None:
    [message] = _check_rows(_query("StageRow", body))
    assert "`StageRow.stage` is wrapped in `Stage`" in message


def test_reports_row_fetched_from_one_of_several_cursors_with_the_same_name() -> None:
    source = (
        "async def run(pool) -> None:\n    async with pool.connection() as conn:\n"
        "        async with conn.cursor(row_factory=class_row(StageRow)) as cursor:\n"
        "            row = await cursor.fetchone()\n"
        "        async with conn.cursor(row_factory=class_row(TypedStageRow)) as cursor:\n"
        "            typed = one(await cursor.fetchone())\n"
        "    if row is not None:\n        use(Stage(row.stage))\n    use(Stage(typed.stage))\n"
    )
    [message] = _check_rows(source)
    assert "`StageRow.stage`" in message


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_query("TypedStageRow", "use(Stage(one(await cursor.fetchone()).stage))"), id="typed-row"),
        pytest.param(
            _query("StageRow", "row = await cursor.fetchone()\nrow = None\nuse(Stage(row.stage))"), id="rebound"
        ),
        pytest.param(
            "async def run(pool, cursor) -> None:\n    row = await cursor.fetchone()\n    use(Stage(row.stage))\n",
            id="untyped-cursor",
        ),
        pytest.param(
            _query("StageRow", "use([Stage(row.stage) for rows in await cursor.fetchall() for row in rows])"),
            id="inner-generator",
        ),
        pytest.param(_query("dict_row", "use(Stage(one(await cursor.fetchone()).stage))"), id="dict-row-factory"),
        pytest.param(
            _query("StageRow", "cursor = conn.cursor()\nuse(Stage(one(await cursor.fetchone()).stage))"),
            id="cursor-rebound-in-body",
        ),
    ],
)
def test_skips_cursor_rows_without_a_raw_class_row_field(source: str) -> None:
    assert _check_rows(source) == []
