from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.workload_identity_display_name_length import WorkloadIdentityDisplayNameLength


def _lines(source: str) -> list[int]:
    return [finding.line for finding in WorkloadIdentityDisplayNameLength().check(Path("main.tf"), source)]


def _resource(kind: str, name: str) -> str:
    return f'resource "{kind}" "a" {{\n  display_name = {name}\n}}\n'


def test_documented_examples() -> None:
    verify_native_rule(WorkloadIdentityDisplayNameLength, analyze)


@pytest.mark.parametrize("kind", ["google_iam_workload_identity_pool", "google_iam_workload_identity_pool_provider"])
def test_reports_names_over_32_characters(kind: str) -> None:
    assert _lines(_resource(kind, '"sarj-ai/automations GitHub Actions"')) == [2]
    assert _lines(_resource(kind, f'"{"x" * 32}"')) == []


@pytest.mark.parametrize("name", ['"${var.repository} GitHub Actions and more text"', "var.name", "null"])
def test_ignores_names_it_cannot_measure(name: str) -> None:
    assert _lines(_resource("google_iam_workload_identity_pool", name)) == []


def test_ignores_other_resources() -> None:
    assert _lines(_resource("google_service_account", f'"{"x" * 40}"')) == []
    assert _lines('data "google_iam_workload_identity_pool" "a" {\n  display_name = "' + "x" * 40 + '"\n}\n') == []
