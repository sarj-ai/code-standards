from pathlib import Path

import pytest

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint._hcl import blocks
from sarj_iac_lint.rule_base import DefaultLevel
from sarj_iac_lint.rules import REGISTRY
from sarj_iac_lint.rules.require_https_proxy_tls_policy import RequireHttpsProxyTlsPolicy


def _lines(source: str, path: str = "main.tf") -> list[int]:
    return [finding.line for finding in RequireHttpsProxyTlsPolicy().check(Path(path), source)]


def test_remediation_matches_policy_scope_to_proxy() -> None:
    documentation = RequireHttpsProxyTlsPolicy.documentation
    assert documentation is not None
    advice = documentation.remediation
    assert "For a global HTTPS proxy, use google_compute_ssl_policy" in advice
    assert "For a regional HTTPS proxy, use google_compute_region_ssl_policy in the same region" in advice
    assert 'min_tls_version = "TLS_1_2"' in advice
    assert "ssl_policy to the policy ID" in advice


@pytest.mark.parametrize(
    ("key", "prefix", "region"),
    [
        ("", "google_compute", {}),
        ("regional-", "google_compute_region", {"region": "var.region"}),
    ],
)
def test_public_proxy_pair(tmp_path: Path, key: str, prefix: str, region: dict[str, str]) -> None:
    examples = RequireHttpsProxyTlsPolicy.public_examples()
    rejected = examples[f"{key}default-policy"]
    accepted = examples[f"{key}explicit-policy"]
    assert rejected.scenario == accepted.scenario
    main = tmp_path / "lb.tf"
    main.write_text(rejected.focus_source)
    (finding,) = analyze(list(REGISTRY), [main])
    assert (finding.code, finding.severity) == ("SARJ242", DefaultLevel.ERROR)
    main.write_text(accepted.focus_source)
    assert analyze(list(REGISTRY), [main]) == []

    _assert_proxy_scope(rejected.focus_source, accepted.focus_source, prefix, region)


def _assert_proxy_scope(before: str, after: str, prefix: str, region: dict[str, str]) -> None:
    (original,) = blocks(before)
    policy, proxy = blocks(after)
    assert original.type == policy.type == proxy.type == "resource"
    assert original.labels == proxy.labels == (f"{prefix}_target_https_proxy", "api")
    assert policy.labels == (f"{prefix}_ssl_policy", "modern")
    assert {a.name: a.value for a in policy.attributes} == {
        "name": '"api-tls"',
        **region,
        "profile": '"MODERN"',
        "min_tls_version": '"TLS_1_2"',
    }
    settings = {a.name: a.value for a in original.attributes}
    assert settings == {
        "name": '"api-proxy"',
        **region,
        "url_map": f"{prefix}_url_map.api.id",
        "ssl_certificates": f"[{prefix}_ssl_certificate.api.id]",
    }
    assert {a.name: a.value for a in proxy.attributes} == {**settings, "ssl_policy": f"{prefix}_ssl_policy.modern.id"}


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


def test_ignores_non_targets(subtests: pytest.Subtests) -> None:
    for source, path in [
        ('data "google_compute_target_https_proxy" "lb" {\n  name = "lb"\n}\n', "main.tf"),
        ('resource "google_compute_target_http_proxy" "lb" {\n  url_map = "m"\n}\n', "main.tf"),
        ('resource "google_compute_target_https_proxy" "lb" {\n}\n', "main.tfvars"),
        ('resource "google_compute_target_https_proxy" "lb" {\n', "main.tf"),
    ]:
        with subtests.test(source=source, path=path):
            assert _lines(source, path) == []
