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


def test_finding_names_the_field_and_type_as_an_error() -> None:
    [finding] = NoNominalWrapOfRawField().check(
        Path("app/ledgers.py"), _RECORDS + "def run(ledger: Ledger) -> None:\n    use(LedgerId(ledger.id))\n"
    )
    assert finding.severity is Severity.ERROR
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


_LIST_FIELDS = """\

type RawIds = list[str]


class Curation(BaseModel):
    attach_ids: list[str]
    aliased_ids: RawIds
    typed_ids: list[LedgerId]
    optional_ids: list[str] | None
    nullable_ids: list[str | None]
    nested_ids: list[list[str]]
"""


@pytest.mark.parametrize(
    "expression",
    [
        pytest.param("{LedgerId(raw) for raw in curation.attach_ids}", id="set-comprehension"),
        pytest.param("[LedgerId(raw) for raw in curation.aliased_ids]", id="list-comprehension-with-alias"),
        pytest.param("tuple(LedgerId(raw) for raw in curation.attach_ids)", id="generator-expression"),
        pytest.param("frozenset(LedgerId(raw) for raw in curation.aliased_ids)", id="frozenset-generator"),
    ],
)
def test_reports_list_field_whose_elements_are_wrapped(expression: str) -> None:
    [message] = _check(_LIST_FIELDS + f"\ndef run(curation: Curation) -> None:\n    use({expression})\n")
    assert "`Curation." in message
    assert "annotate its elements as `LedgerId`" in message


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("[LedgerId(raw) for raw in curation.typed_ids]", id="already-nominal"),
        pytest.param("[LedgerId(raw) for raw in curation.optional_ids]", id="optional-list"),
        pytest.param("[LedgerId(raw) for raw in curation.nullable_ids]", id="optional-items"),
        pytest.param("[LedgerId(raw) for raw in curation.nested_ids]", id="nested-list"),
        pytest.param("[EntryId(raw) for raw in curation.attach_ids]", id="different-carrier"),
        pytest.param("[LedgerId(raw.strip()) for raw in curation.attach_ids]", id="transformed-item"),
        pytest.param("[LedgerId(raw) for raw in curation.attach_ids if raw]", id="filtered-generator"),
        pytest.param("[LedgerId(raw) for raws in curation.nested_ids for raw in raws]", id="multiple-generators"),
        pytest.param("[LedgerId(raw) for (raw,) in curation.nested_ids]", id="unpacked-binding"),
        pytest.param("[LedgerId(LedgerId) for LedgerId in curation.attach_ids]", id="shadowed-constructor"),
        pytest.param("[LedgerId(raw) for raw in opaque.attach_ids]", id="opaque-receiver"),
        pytest.param("[LedgerId(raw) for raw in raws]", id="non-field-list"),
        pytest.param("[[LedgerId(raw) for raw in curation.attach_ids] for curation in opaque]", id="nested-binding"),
    ],
)
def test_skips_list_comprehensions_without_an_unchanged_raw_field_item(body: str) -> None:
    assert (
        _check(_LIST_FIELDS + f"\ndef run(curation: Curation, opaque, raws: list[str]) -> None:\n    use({body})\n")
        == []
    )


def test_skips_ambiguous_list_field_and_constructor_bindings() -> None:
    source = (
        _LIST_FIELDS
        + """\

class OtherCuration:
    attach_ids: list[str]


def run(curation: Curation | OtherCuration, known: Curation, rebind: bool) -> None:
    use([LedgerId(raw) for raw in curation.attach_ids])
    constructor = LedgerId
    if rebind:
        constructor = AuthorId
    use([constructor(raw) for raw in known.attach_ids])
"""
    )
    assert _check(source) == []


def test_reports_list_wrap_across_first_party_modules_without_a_named_role_warning(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "fixture"\n', encoding="utf-8")
    (tmp_path / "ids.py").write_text('from typing import NewType\n\nLedgerId = NewType("LedgerId", str)\n')
    model = tmp_path / "models.py"
    model.write_text("from pydantic import BaseModel\n\n\nclass Curation(BaseModel):\n    attach_ids: list[str]\n")
    consumer = tmp_path / "apply.py"
    consumer.write_text(
        "from ids import LedgerId\nfrom models import Curation\n\n\n"
        "def attached(curation: Curation) -> set[LedgerId]:\n"
        "    return {LedgerId(raw) for raw in curation.attach_ids}\n"
    )

    diagnostics = analyze(["prefer-nominal-id-types", NoNominalWrapOfRawField.id], [model, consumer])

    assert [(item.path.name, item.line, item.code) for item in diagnostics] == [("apply.py", 6, "SARJ777")]


def test_reports_wrapped_record_field_in_a_sliced_list_loop(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "fixture"\n', encoding="utf-8")
    (tmp_path / "ids.py").write_text('from typing import NewType\n\nLedgerId = NewType("LedgerId", str)\n')
    (tmp_path / "models.py").write_text(
        "from pydantic import BaseModel\n\n\n"
        "class Update(BaseModel):\n    ledger_id: str\n\n\n"
        "class Curation(BaseModel):\n    updates: list[Update]\n"
    )
    consumer = tmp_path / "apply.py"
    consumer.write_text(
        "from ids import LedgerId\nfrom models import Curation\n\n\n"
        "def apply(curation: Curation) -> None:\n"
        "    for update in curation.updates[:3]:\n"
        "        print(LedgerId(update.ledger_id))\n"
    )

    [finding] = analyze([NoNominalWrapOfRawField.id], [consumer])

    assert (finding.path.name, finding.line) == ("apply.py", 7)
    assert "`Update.ledger_id` is wrapped in `LedgerId`" in finding.message


_SLICED_ROWS = """\

class Update(BaseModel):
    ledger_id: str


class TypedUpdate(BaseModel):
    ledger_id: LedgerId


class Indexable[T]:
    def __getitem__(self, key: slice) -> list[T]: ...


class Curation(BaseModel):
    updates: list[Update]
    typed_updates: list[TypedUpdate]
    optional_list: list[Update] | None
    optional_rows: list[Update | None]
    union_rows: list[Update | TypedUpdate]
    custom: Indexable[Update]
"""


@pytest.mark.parametrize(
    ("receiver", "iterable"),
    [
        pytest.param("Curation", "curation.updates[0]", id="index"),
        pytest.param("Curation", "curation.typed_updates[:3]", id="already-nominal"),
        pytest.param("Curation", "curation.optional_list[:3]", id="optional-list"),
        pytest.param("Curation", "curation.optional_rows[:3]", id="optional-rows"),
        pytest.param("Curation", "curation.union_rows[:3]", id="union-rows"),
        pytest.param("Curation", "curation.custom[:3]", id="custom-getitem"),
    ],
)
def test_skips_sliced_loops_without_a_proven_raw_record_field(receiver: str, iterable: str) -> None:
    assert (
        _check(
            _SLICED_ROWS + f"\ndef run(curation: {receiver}) -> None:\n"
            f"    for row in {iterable}:\n"
            "        use(LedgerId(row.ledger_id))\n"
        )
        == []
    )


_CONTAINERS = """\
from collections.abc import Iterable, Mapping, Sequence


class Update(BaseModel):
    ledger_id: str


class Batch(BaseModel):
    updates: Sequence[Update]
    fixed: tuple[Update, ...]
    pair: tuple[Update, str]
    unique: frozenset[Update]
    by_name: Mapping[str, Update]
    raw_ids: Sequence[str]


class Engine:
    def __init__(self) -> None:
        self._pending: dict[str, Batch] = {}
        self._updates: dict[str, Update] = {}
"""


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("    for row in rows:\n        use(LedgerId(row.ledger_id))\n", id="sequence-parameter"),
        pytest.param("    for row in batch.updates:\n        use(LedgerId(row.ledger_id))\n", id="sequence-field"),
        pytest.param("    for row in batch.fixed[1:]:\n        use(LedgerId(row.ledger_id))\n", id="tuple-slice"),
        pytest.param("    use([LedgerId(row.ledger_id) for row in batch.unique])\n", id="frozenset-comprehension"),
        pytest.param("    use([LedgerId(row.ledger_id) for row in batch.by_name.values()])\n", id="mapping-values"),
        pytest.param("    use(LedgerId(batch.by_name[key].ledger_id))\n", id="mapping-subscript"),
        pytest.param("    use({LedgerId(raw) for raw in batch.raw_ids})\n", id="raw-sequence-elements"),
        pytest.param(
            "    if spare is not None:\n        for row in spare.updates:\n            use(LedgerId(row.ledger_id))\n",
            id="guarded-optional-receiver",
        ),
        pytest.param(
            "    if (row := batch.by_name.get(key)) is not None:\n        use(LedgerId(row.ledger_id))\n",
            id="mapping-get",
        ),
    ],
)
def test_reports_raw_fields_of_rows_read_from_containers(body: str) -> None:
    source = f"{_CONTAINERS}\n\ndef run(batch: Batch, rows: Sequence[Update], key: str, spare: Batch | None) -> None:\n{body}"
    assert len(_check(source)) == 1


def test_reports_a_row_read_from_a_mapping_declared_in_the_initializer() -> None:
    source = (
        _CONTAINERS
        + """\

    def finish(self, key: str) -> None:
        if (update := self._updates.get(key)) is None:
            return
        use(LedgerId(update.ledger_id))
"""
    )
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("    for row in batch.pair:\n        use(LedgerId(row.ledger_id))\n", id="fixed-size-tuple"),
        pytest.param("    for name in batch.by_name:\n        use(LedgerId(name.ledger_id))\n", id="mapping-keys"),
        pytest.param("    use(LedgerId(batch.updates[0].ledger_id))\n", id="sequence-index"),
        pytest.param("    use(LedgerId(batch.by_name.get(key, other).ledger_id))\n", id="get-with-default"),
        pytest.param("    use(LedgerId(batch.by_name.get(*key).ledger_id))\n", id="get-with-unpacked-arguments"),
        pytest.param(
            "    use([LedgerId(row.ledger_id) for row in batch.updates for _, row in other])\n",
            id="target-rebound-by-unpacking",
        ),
    ],
)
def test_skips_container_reads_without_a_proven_record(body: str) -> None:
    assert _check(f"{_CONTAINERS}\n\ndef run(batch: Batch, key: str, other: Update) -> None:\n{body}") == []


def test_skips_sliced_loop_with_shadowed_list() -> None:
    source = (
        _SLICED_ROWS
        + """\

class list[T](Indexable[T]):
    pass


class CustomCuration:
    updates: list[Update]


def custom_list(curation: CustomCuration) -> None:
    for row in curation.updates[:3]:
        use(LedgerId(row.ledger_id))
"""
    )
    assert _check(source) == []


def test_skips_sliced_loop_with_rebound_values() -> None:
    source = (
        _SLICED_ROWS
        + """\

def rebound_receiver(curation: Curation, replacement: object) -> None:
    curation = replacement
    for row in curation.updates[:3]:
        use(LedgerId(row.ledger_id))


def rebound_item(curation: Curation, replacement: object) -> None:
    for row in curation.updates[:3]:
        row = replacement
        use(LedgerId(row.ledger_id))
"""
    )
    assert _check(source) == []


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
    families: list[str]
    ranks: list[int]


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
        pytest.param(
            "def run(attempt: Attempt) -> None:\n    use([Family(raw) for raw in attempt.families])\n",
            id="enum-list-comprehension",
        ),
        pytest.param(
            "def run(attempt: Attempt) -> None:\n    use(tuple(Priority(raw) for raw in attempt.ranks))\n",
            id="enum-generator-expression",
        ),
    ],
)
def test_reports_enum_wrap_of_raw_field(body: str) -> None:
    [message] = _check_enum(body)
    assert "use it unchanged" in message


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
            "def run(row: AttemptRow) -> None:\n    try:\n        use(Family(row.family))\n    except* ValueError:\n"
            "        use(None)\n",
            id="caught-parse-exception-group",
        ),
        pytest.param(
            "def run(attempt: Attempt) -> None:\n    try:\n        use(tuple(Family(raw) for raw in attempt.families))\n"
            "    except ValueError:\n        use(())\n",
            id="caught-enum-generator",
        ),
        pytest.param(
            "def run(row: AttemptRow) -> None:\n    if row.family not in set(Family):\n        raise ValueError\n"
            "    use(Family(row.family))\n",
            id="membership-guard",
        ),
        pytest.param(
            "def run(rows: list[AttemptRow]) -> None:\n"
            "    use([Family(row.family) for row in rows if row.family in Family])\n",
            id="comprehension-filter",
        ),
        pytest.param(
            "def run(rows: list[AttemptRow]) -> None:\n"
            "    for row in rows:\n"
            "        use(Family(row.family) if row.family in Family else None)\n",
            id="conditional-expression",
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
