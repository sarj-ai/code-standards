from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.no_deprecated_kubernetes_resource_name import NoDeprecatedKubernetesResourceName


def _messages(source: str, path: str = "main.tf") -> list[str]:
    return [finding.message for finding in NoDeprecatedKubernetesResourceName().check(Path(path), source)]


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
