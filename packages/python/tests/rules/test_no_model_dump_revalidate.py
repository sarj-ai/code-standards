from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_model_dump_revalidate import NoModelDumpRevalidate


def test_documented_examples() -> None:
    verify_native_rule(NoModelDumpRevalidate, analyze)


@pytest.mark.parametrize(
    ("source", "count"),
    [
        ("Evidence.model_validate({**evidence.model_dump(), 'count': 3})\n", 1),
        ("Request.model_validate(ready.model_dump(include={'a'}) | {'phase': phase})\n", 1),
        ("Request.model_validate({'phase': phase} | ready.model_dump())\n", 1),
        ("model.model_validate(row.model_dump())\n", 1),
        ("Entry.model_validate(requested.model_dump(mode='python', exclude={'prompt'}))\n", 1),
        ("Report.model_validate_json(report.model_dump_json())\n", 1),
        ("JsonObject.model_validate(proof.model_dump(mode='json'))\n", 0),
        ("Report.model_validate_json(payload)\n", 0),
        ("Report.model_validate({'nested': nested.model_dump()})\n", 0),
        ("Report.model_validate(json.loads(report.model_dump_json()))\n", 0),
        ("Report.model_validate(report.model_dump())  # sarj-noqa: SARJ771\n", 0),
    ],
)
def test_revalidated_dumps(source: str, count: int) -> None:
    assert len(NoModelDumpRevalidate().check(Path("app/report.py"), source)) == count


def test_message_names_both_remedies() -> None:
    [diagnostic] = NoModelDumpRevalidate().check(Path("app/report.py"), "Target.model_validate(src.model_dump())\n")
    assert "`src.model_copy(update=...)`" in diagnostic.message
    assert "`Target.model_validate(src, from_attributes=True)`" in diagnostic.message


@pytest.mark.parametrize("path", ["app/tests/test_report.py", "tests/fakes/report_store.py", "app/conftest.py"])
def test_skips_test_round_trips(path: str) -> None:
    assert NoModelDumpRevalidate().check(Path(path), "Report.model_validate_json(report.model_dump_json())\n") == []
