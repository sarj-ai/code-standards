from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.single_promql_condition import SinglePromqlCondition


PROMQL = '  conditions {\n    condition_prometheus_query_language {\n      query = "up == 0"\n    }\n  }\n'
THRESHOLD = '  conditions {\n    condition_threshold {\n      filter = "metric.type = 1"\n    }\n  }\n'
DYNAMIC = (
    '  dynamic "conditions" {\n    for_each = var.queries\n    content {\n'
    "      condition_prometheus_query_language {\n        query = conditions.value\n      }\n    }\n  }\n"
)


def _lines(tmp_path: Path, body: str, kind: str = "google_monitoring_alert_policy") -> list[int]:
    path = tmp_path / "main.tf"
    path.write_text(f'resource "{kind}" "a" {{\n{body}}}\n')
    return [diagnostic.line for diagnostic in analyze([SinglePromqlCondition.id], [path])]


def test_documented_examples() -> None:
    verify_native_rule(SinglePromqlCondition, analyze)


@pytest.mark.parametrize(
    ("body", "line"),
    [(PROMQL * 2, 7), (PROMQL * 3, 7), (PROMQL + THRESHOLD, 7), (THRESHOLD + PROMQL, 7)],
)
def test_reports_a_second_condition_once(tmp_path: Path, body: str, line: int) -> None:
    assert _lines(tmp_path, body) == [line]


@pytest.mark.parametrize(
    "body", [PROMQL, THRESHOLD * 2, DYNAMIC, PROMQL + DYNAMIC, f"  # {PROMQL!r}\n" + THRESHOLD * 2]
)
def test_allows_other_policies(tmp_path: Path, body: str) -> None:
    assert not _lines(tmp_path, body)


def test_allows_policies_that_each_have_one_condition(tmp_path: Path) -> None:
    assert not _lines(tmp_path, f'{PROMQL}}}\nresource "google_monitoring_alert_policy" "b" {{\n{PROMQL}')


def test_ignores_other_resources(tmp_path: Path) -> None:
    assert not _lines(tmp_path, PROMQL * 2, kind="example_policy")
