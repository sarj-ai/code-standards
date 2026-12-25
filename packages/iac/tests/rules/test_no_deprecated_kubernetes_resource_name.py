from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rule_base import DefaultLevel
from sarj_iac_lint.rules.no_deprecated_kubernetes_resource_name import NoDeprecatedKubernetesResourceName


def _messages(source: str, path: str = "main.tf") -> list[str]:
    return [finding.message for finding in NoDeprecatedKubernetesResourceName().check(Path(path), source)]


def analyze_levels(source: str) -> list[DefaultLevel]:
    return [finding.severity for finding in NoDeprecatedKubernetesResourceName().check(Path("main.tf"), source)]


def _block(kind: str, name: str) -> str:
    return f'{kind} "{name}" "app" {{\n  metadata {{\n    name = "app"\n  }}\n}}\n'


def test_documented_examples() -> None:
    verify_native_rule(NoDeprecatedKubernetesResourceName, analyze)


_DEPRECATED = (
    ("resource", "kubernetes_deployment", "kubernetes_deployment_v1"),
    ("resource", "kubernetes_daemonset", "kubernetes_daemon_set_v1"),
    ("resource", "kubernetes_horizontal_pod_autoscaler", "kubernetes_horizontal_pod_autoscaler_v2"),
    ("resource", "kubernetes_horizontal_pod_autoscaler_v2beta2", "kubernetes_horizontal_pod_autoscaler_v2"),
    ("data", "kubernetes_secret", "kubernetes_secret_v1"),
)
_CURRENT = (
    ("resource", "kubernetes_deployment_v1"),
    ("resource", "kubernetes_daemon_set_v1"),
    ("resource", "kubernetes_horizontal_pod_autoscaler_v1"),
    ("resource", "kubernetes_manifest"),
    ("resource", "kubernetes_annotations"),
    ("resource", "kubernetes_pod_security_policy"),
    ("data", "kubernetes_deployment"),
    ("data", "kubernetes_endpoints"),
    ("data", "kubernetes_resource_quota"),
    ("data", "kubernetes_secret_v1"),
    ("ephemeral", "kubernetes_secret"),
)


def test_reports_deprecated_name_with_its_successor(subtests: pytest.Subtests) -> None:
    for kind, old, new in _DEPRECATED:
        with subtests.test(kind=kind, old=old):
            (message,) = _messages(_block(kind, old))
            assert message.startswith(f"{old} is a deprecated provider name; write {new} ")


def test_accepts_current_names(subtests: pytest.Subtests) -> None:
    for kind, name in _CURRENT:
        with subtests.test(kind=kind, name=name):
            assert _messages(_block(kind, name)) == []


def test_ignores_references_other_files_and_broken_source() -> None:
    old = _block("resource", "kubernetes_service")
    reference = "moved {\n  from = kubernetes_service.app\n  to   = kubernetes_service_v1.app\n}\n"
    assert _messages(reference + _block("resource", "kubernetes_service_v1")) == []
    assert _messages(old, "main.tfvars") == []
    assert _messages(old[:-2]) == []


def test_reports_each_block_at_its_line() -> None:
    source = _block("resource", "kubernetes_namespace") + _block("resource", "kubernetes_namespace_v1")
    source += _block("resource", "kubernetes_secret")
    findings = NoDeprecatedKubernetesResourceName().check(Path("main.tf"), source)
    assert [finding.line for finding in findings] == [1, 11]


_RELEASE_NOTE_RESOURCES = [
    "api_service",
    "certificate_signing_request",
    "cluster_role",
    "cluster_role_binding",
    "config_map",
    "cron_job",
    "csi_driver",
    "daemonset",
    "default_service_account",
    "deployment",
    "endpoints",
    "horizontal_pod_autoscaler",
    "horizontal_pod_autoscaler_v2beta2",
    "ingress",
    "ingress_class",
    "job",
    "limit_range",
    "mutating_webhook_configuration",
    "namespace",
    "network_policy",
    "persistent_volume",
    "persistent_volume_claim",
    "pod",
    "pod_disruption_budget",
    "priority_class",
    "replication_controller",
    "resource_quota",
    "role",
    "role_binding",
    "secret",
    "service",
    "service_account",
    "stateful_set",
    "storage_class",
    "validating_webhook_configuration",
]
_RELEASE_NOTE_DATA_SOURCES = [
    "config_map",
    "ingress",
    "namespace",
    "persistent_volume_claim",
    "pod",
    "secret",
    "service",
    "service_account",
    "storage_class",
]


@pytest.mark.parametrize(
    ("kind", "expected"), [("resource", _RELEASE_NOTE_RESOURCES), ("data", _RELEASE_NOTE_DATA_SOURCES)]
)
def test_reports_exactly_the_names_of_the_release_notes(kind: str, expected: list[str]) -> None:
    names = sorted({*_RELEASE_NOTE_RESOURCES, "manifest", "env", "labels", "node_taint", "secret_v1", "pod_v1"})
    source = "".join(_block(kind, f"kubernetes_{name}").replace('"app"', f'"{name}"') for name in names)
    reported = [message.split()[0].removeprefix("kubernetes_") for message in _messages(source, "main.TF")]
    assert reported == sorted(expected)


def test_reports_at_warning_level() -> None:
    assert analyze_levels(_block("resource", "kubernetes_service")) == [DefaultLevel.WARNING]


def test_reports_a_block_whose_labels_are_not_quoted() -> None:
    assert len(_messages("resource kubernetes_service app {\n  metadata {}\n}\n")) == 1
