from __future__ import annotations

from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_optional_nominal_rewrap import NoOptionalNominalRewrap


_DECLARATION = 'from typing import NewType\n\nBatchId = NewType("BatchId", str)\n'


def test_documented_examples() -> None:
    documentation = NoOptionalNominalRewrap.documentation
    assert documentation is not None
    assert documentation.default_level is Severity.ERROR
    assert verify_native_rule(NoOptionalNominalRewrap, analyze) == 2
    reject = next(iter(documentation.examples.values()))
    findings = NoOptionalNominalRewrap().check(Path(reject.focus_path), reject.focus_source)
    assert [item.severity for item in findings] == [Severity.ERROR]


@pytest.mark.parametrize(
    "expression",
    [
        "BatchId(value) if value is not None else None",
        "BatchId(value) if None is not value else None",
        "None if value is None else BatchId(value)",
        "None if None is value else BatchId(value)",
        "BatchId(value) if value else None",
        "None if not value else BatchId(value)",
        "BatchId(record.fields.value) if record.fields.value is not None else None",
    ],
)
def test_reports_matching_optional_wrap_in_test_code(expression: str) -> None:
    source = (
        f"{_DECLARATION}\nclass Fields:\n    value: str | None\n\n"
        "class Record:\n    fields: Fields\n\n"
        f"def lookup(value: str | None, record: Record):\n    return {expression}\n"
    )
    findings = NoOptionalNominalRewrap().check(Path("tests/test_lookup.py"), source)
    assert [(item.line, item.severity, item.fixes) for item in findings] == [(12, Severity.ERROR, ())]
    assert "`BatchId | None`" in findings[0].message


@pytest.mark.parametrize(
    "expression",
    [
        "BatchId(row[0]) if row is not None else None",
        "BatchId(row[0]) if row[0] is not None else None",
        "BatchId(str(run.batch_id)) if run.batch_id is not None else None",
        "BatchId(fetch()) if fetch() is not None else None",
        "BatchId(record.other) if record.value is not None else None",
        "BatchId(value) if value == None else None",
        "BatchId(value) if value is not None else fallback",
    ],
)
def test_skips_other_conditional_conversions(expression: str) -> None:
    source = f"{_DECLARATION}\ndef lookup(value: str | None, row, run, record):\n    return {expression}\n"
    assert NoOptionalNominalRewrap().check(Path("app/lookup.py"), source) == []


@pytest.mark.parametrize(
    ("declaration", "parameter"),
    [
        ("from unknown import BatchId\n", "value: str | None"),
        ("class BatchId(str): pass\n", "value: str | None"),
        (_DECLARATION.replace("from typing import", "from unknown import"), "value: str | None"),
        (_DECLARATION, "value: str | None, BatchId"),
    ],
)
def test_requires_proven_newtype(declaration: str, parameter: str) -> None:
    source = f"{declaration}\ndef lookup({parameter}):\n    return BatchId(value) if value else None\n"
    assert NoOptionalNominalRewrap().check(Path("app/lookup.py"), source) == []


def test_resolves_aliased_first_party_newtype(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "fixture"\n', encoding="utf-8")
    (tmp_path / "ids.py").write_text(_DECLARATION, encoding="utf-8")
    consumer = tmp_path / "consumer.py"
    consumer.write_text(
        "from ids import BatchId as Key\n\ndef key(value: str | None):\n"
        "    return Key(value) if value is not None else None\n",
        encoding="utf-8",
    )
    findings = analyze([NoOptionalNominalRewrap.id], [consumer])
    assert [item.message for item in findings] == [
        "Type the source of `value` as `BatchId | None` and pass through the optional ID."
    ]


@pytest.mark.parametrize(
    ("parameters", "assignment", "guard"),
    [
        ("source", "value = source", "value is not None"),
        ("source: str", "value = source", "value"),
        ("source: int | None", "value = source", "value is not None"),
        ("source: str | None, data: dict[str, str]", 'value = data.get("key")', "value"),
        ("data: dict[str, str]", 'value: str | None = data["key"]', "value is not None"),
        ("data: dict[str, str]", "value = fetch(data)", "value is not None"),
        ("value: str | None, data: dict[str, str]", 'value = data["key"]', "value is not None"),
    ],
)
def test_skips_unproven_source(parameters: str, assignment: str, guard: str) -> None:
    source = (
        f"{_DECLARATION}\ndef lookup({parameters}):\n    {assignment}\n    return BatchId(value) if {guard} else None\n"
    )
    assert NoOptionalNominalRewrap().check(Path("app/lookup.py"), source) == []


def test_follows_local_alias_to_nullable_parameter() -> None:
    source = (
        f"{_DECLARATION}\nfrom typing import Optional as Maybe\n\n"
        'def lookup(source: "Maybe[str]"):\n'
        "    value = source\n"
        "    return BatchId(value) if value else None\n"
    )
    findings = NoOptionalNominalRewrap().check(Path("app/lookup.py"), source)
    assert len(findings) == 1


def test_resolves_first_party_call_contract_and_record(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "fixture"\n', encoding="utf-8")
    (tmp_path / "ids.py").write_text(
        _DECLARATION + "\nfrom typing import Annotated\n\n"
        "Branded = Annotated[BatchId, 'batch']\n"
        "class Parent:\n    value: Branded | None\n\n"
        "class Row(Parent):\n    pass\n\n"
        "class Store:\n    async def get(self) -> Row | None:\n        return None\n\n"
        "def parse(raw: str | None) -> BatchId | None:\n"
        "    return BatchId(raw) if raw is not None else None\n",
        encoding="utf-8",
    )
    consumer = tmp_path / "consumer.py"
    consumer.write_text(
        "from ids import BatchId, Store, parse\n\n"
        "async def from_store(store: Store):\n"
        "    if (row := await store.get()) is None:\n        return None\n"
        "    return BatchId(row.value) if row.value else None\n\n"
        "def from_parser(raw: str | None):\n"
        "    value = parse(raw)\n"
        "    return BatchId(value) if value is not None else None\n",
        encoding="utf-8",
    )
    findings = analyze([NoOptionalNominalRewrap.id], [consumer])
    assert sorted(item.line for item in findings) == [6, 10]


def test_resolves_model_validate_json_and_override_final_methods(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "fixture"\n', encoding="utf-8")
    (tmp_path / "ids.py").write_text(
        _DECLARATION + "\nfrom typing import final, override\nfrom pydantic import BaseModel\n\n"
        "class Row(BaseModel):\n    value: BatchId | None\n\n"
        "class BaseStore:\n    def get_id(self) -> BatchId | None:\n        return None\n\n"
        "@final\nclass Store(BaseStore):\n"
        "    @override\n"
        "    def get_id(self) -> BatchId | None:\n        return None\n",
        encoding="utf-8",
    )
    consumer = tmp_path / "consumer.py"
    consumer.write_text(
        "from ids import BatchId, Row, Store\n\n"
        "def from_json(raw: str, store: Store):\n"
        "    row = Row.model_validate_json(raw)\n"
        "    a = BatchId(row.value) if row.value else None\n"
        "    b = store.get_id()\n"
        "    return a, BatchId(b) if b is not None else None\n",
        encoding="utf-8",
    )
    findings = analyze([NoOptionalNominalRewrap.id], [consumer])
    assert sorted(item.line for item in findings) == [5, 7]
