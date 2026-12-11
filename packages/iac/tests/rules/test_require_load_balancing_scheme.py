from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.require_load_balancing_scheme import RequireLoadBalancingScheme


def _lines(source: str, path: str = "main.tf") -> list[int]:
    return [finding.line for finding in RequireLoadBalancingScheme().check(Path(path), source)]


def test_documented_examples() -> None:
    verify_native_rule(RequireLoadBalancingScheme, analyze)


@pytest.mark.parametrize("kind", ["google_compute_backend_service", "google_compute_global_forwarding_rule"])
def test_reports_unset_and_null_scheme(kind: str) -> None:
    assert _lines(f'resource "{kind}" "a" {{\n  name = "a"\n}}\n') == [1]
    assert _lines(f'resource "{kind}" "a" {{\n  load_balancing_scheme = null\n}}\n') == [1]


@pytest.mark.parametrize("scheme", ['"EXTERNAL"', '"EXTERNAL_MANAGED"', "var.scheme"])
def test_accepts_explicit_scheme(scheme: str) -> None:
    assert _lines(f'resource "google_compute_backend_service" "a" {{\n  load_balancing_scheme = {scheme}\n}}\n') == []


def test_ignores_resources_whose_default_did_not_change() -> None:
    regional = 'resource "google_compute_forwarding_rule" "ipsec" {\n  name = "ipsec"\n}\n'
    bucket = 'resource "google_compute_backend_bucket" "assets" {\n  name = "assets"\n}\n'
    data = 'data "google_compute_backend_service" "a" {\n  name = "a"\n}\n'
    assert _lines(regional + bucket + data) == []


def test_reports_json_terraform_and_skips_overrides() -> None:
    source = '{"resource": {"google_compute_backend_service": {"a": {"name": "a"}}}}'
    assert len(_lines(source, "main.tf.json")) == 1
    assert _lines('resource "google_compute_backend_service" "a" {\n  name = "a"\n}\n', "lb_override.tf") == []
