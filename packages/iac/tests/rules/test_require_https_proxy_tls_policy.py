from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.require_https_proxy_tls_policy import RequireHttpsProxyTlsPolicy


def _lines(source: str, path: str = "main.tf") -> list[int]:
    return [finding.line for finding in RequireHttpsProxyTlsPolicy().check(Path(path), source)]


def test_documented_examples() -> None:
    verify_native_rule(RequireHttpsProxyTlsPolicy, analyze)


@pytest.mark.parametrize(
    "resource_type", ["google_compute_target_https_proxy", "google_compute_region_target_https_proxy"]
)
def test_reports_proxy_without_policy(resource_type: str) -> None:
    source = f'locals {{}}\nresource "{resource_type}" "lb" {{\n  ssl_certificates = [var.certificate]\n}}\n'
    assert _lines(source) == [2]


@pytest.mark.parametrize(
    "policy",
    [
        "google_compute_ssl_policy.modern.id",
        '"projects/${var.project_id}/global/sslPolicies/tls12"',
        "var.ssl_policy",
    ],
)
def test_accepts_any_policy_argument(policy: str) -> None:
    assert _lines(f'resource "google_compute_target_https_proxy" "lb" {{\n  ssl_policy = {policy}\n}}\n') == []


@pytest.mark.parametrize(
    ("source", "path"),
    [
        ('data "google_compute_target_https_proxy" "lb" {\n  name = "lb"\n}\n', "main.tf"),
        ('resource "google_compute_target_http_proxy" "lb" {\n  url_map = "m"\n}\n', "main.tf"),
        ('resource "google_compute_target_https_proxy" "lb" {\n}\n', "main.tfvars"),
        ('resource "google_compute_target_https_proxy" "lb" {\n', "main.tf"),
    ],
)
def test_ignores_non_targets(source: str, path: str) -> None:
    assert _lines(source, path) == []
