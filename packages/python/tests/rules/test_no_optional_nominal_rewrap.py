from __future__ import annotations

from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_optional_nominal_rewrap import NoOptionalNominalRewrap


_DECLARATION = 'from typing import NewType\n\nBatchId = NewType("BatchId", str)\n'


def test_documented_examples() -> None:
    verify_native_rule(NoOptionalNominalRewrap, analyze)


@pytest.mark.parametrize(
    "expression",
    [
        "BatchId(value) if value is not None else None",
        "None if value is None else BatchId(value)",
        "BatchId(value) if value else None",
        "BatchId(record.fields.value) if record.fields.value is not None else None",
    ],
)
def test_reports_matching_optional_wrap_in_test_code(expression: str) -> None:
    source = f"{_DECLARATION}\ndef lookup(value, record):\n    return {expression}\n"
    findings = NoOptionalNominalRewrap().check(Path("tests/test_lookup.py"), source)
    assert [(item.line, item.severity, item.fixes) for item in findings] == [(6, Severity.WARNING, ())]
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
    source = f"{_DECLARATION}\ndef lookup(value, row, run, record):\n    return {expression}\n"
    assert NoOptionalNominalRewrap().check(Path("app/lookup.py"), source) == []


@pytest.mark.parametrize(
    ("declaration", "parameter"),
    [
        ("from unknown import BatchId\n", "value"),
        ("class BatchId(str): pass\n", "value"),
        (_DECLARATION.replace("from typing import", "from unknown import"), "value"),
        (_DECLARATION, "value, BatchId"),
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
