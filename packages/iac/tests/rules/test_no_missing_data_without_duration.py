from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.no_missing_data_without_duration import NoMissingDataWithoutDuration


LITERAL = '"EVALUATION_MISSING_DATA_NO_OP"'


def _lines(tmp_path: Path, duration: str, missing: str, kind: str = "google_monitoring_alert_policy") -> list[int]:
    path = tmp_path / "main.tf"
    path.write_text(
        f'resource "{kind}" "a" {{\n  conditions {{\n    condition_threshold {{\n      duration = {duration}\n'
        f"      evaluation_missing_data = {missing}\n    }}\n  }}\n}}\n"
    )
    return [diagnostic.line for diagnostic in analyze([NoMissingDataWithoutDuration.id], [path])]


def test_documented_examples() -> None:
    verify_native_rule(NoMissingDataWithoutDuration, analyze)


def test_reports_the_attribute(tmp_path: Path) -> None:
    assert _lines(tmp_path, '"0s"', LITERAL) == [5]


@pytest.mark.parametrize(
    ("duration", "missing"),
    [
        ('"60s"', LITERAL),
        ("var.duration", LITERAL),
        ('"0s"', "null"),
        ('"0s"', '""'),
        ('"0s"', 'each.value.duration == "0s" ? null : "EVALUATION_MISSING_DATA_INACTIVE"'),
    ],
)
def test_allows_accepted_or_unknown_values(tmp_path: Path, duration: str, missing: str) -> None:
    assert not _lines(tmp_path, duration, missing)


def test_ignores_other_resources(tmp_path: Path) -> None:
    assert not _lines(tmp_path, '"0s"', LITERAL, kind="example_policy")
