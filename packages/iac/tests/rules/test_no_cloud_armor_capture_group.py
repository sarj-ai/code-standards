from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.no_cloud_armor_capture_group import NoCloudArmorCaptureGroup


def _policy(expression: str, kind: str = "google_compute_security_policy") -> str:
    return (
        f'resource "{kind}" "edge" {{\n'
        "  rule {\n"
        "    match {\n"
        "      expr {\n"
        f"        expression = {expression}\n"
        "      }\n"
        "    }\n"
        "  }\n"
        "}\n"
    )


def _lines(source: str) -> list[int]:
    return [finding.line for finding in NoCloudArmorCaptureGroup().check(Path("main.tf"), source)]


def test_documented_examples() -> None:
    verify_native_rule(NoCloudArmorCaptureGroup, analyze)


@pytest.mark.parametrize(
    "expression",
    [
        pytest.param("\"request.path.matches('^/api/public/(traces|observations)')\"", id="capture"),
        pytest.param("\"request.path.matches('^/(?P<name>a|b)')\"", id="named"),
        pytest.param('"has(request.headers[\'x\']) && request.path.matches(\\"/(a|b)\\")"', id="double-quoted"),
        pytest.param("\"request.path.matches('^/${var.prefix}/(a|b)')\"", id="interpolated"),
        pytest.param("<<-EOT\n          request.path.matches('/(a|b)')\n        EOT", id="heredoc"),
    ],
)
def test_reports_capturing_group(expression: str) -> None:
    assert _lines(_policy(expression)) == [5]


@pytest.mark.parametrize(
    "expression",
    [
        pytest.param("\"request.path.matches('.*\\\\\\\\.(?:php|asp)$')\"", id="non-capturing"),
        pytest.param("\"request.path.matches('^/[(]x[)]')\"", id="class"),
        pytest.param("\"request.path.matches('^/\\\\\\\\(x\\\\\\\\)')\"", id="escaped"),
        pytest.param("\"(request.method == 'GET') && request.path.startsWith('/a')\"", id="cel-parentheses"),
    ],
)
def test_accepts_non_capturing_patterns(expression: str) -> None:
    assert _lines(_policy(expression)) == []


def test_checks_rule_resources_and_ignores_other_resources() -> None:
    expression = "\"request.path.matches('/(a|b)')\""
    assert _lines(_policy(expression, "google_compute_security_policy_rule")) == [5]
    assert _lines(_policy(expression, "google_compute_region_security_policy")) == [5]
    assert _lines(_policy(expression, "google_compute_firewall_policy_rule")) == []
