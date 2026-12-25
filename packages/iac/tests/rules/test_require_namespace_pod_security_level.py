from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rule_base import DefaultLevel, Diagnostic
from sarj_iac_lint.rules.require_namespace_pod_security_level import RequireNamespacePodSecurityLevel


def _findings(source: str, path: str = "main.tf") -> list[Diagnostic]:
    return RequireNamespacePodSecurityLevel().check(Path(path), source)


def _namespace(labels: str, kind: str = "kubernetes_namespace_v1") -> str:
    return f'resource "{kind}" "jobs" {{\n  metadata {{\n    name = "jobs"\n{labels}  }}\n}}\n'


_ENFORCED = '    labels = {\n      "pod-security.kubernetes.io/enforce" = "baseline"\n    }\n'
_OTHER_MODES = (
    '    labels = {\n      "pod-security.kubernetes.io/warn"  = "restricted"\n'
    '      "pod-security.kubernetes.io/audit" = "restricted"\n    }\n'
)


def test_documented_examples() -> None:
    verify_native_rule(RequireNamespacePodSecurityLevel, analyze)


@pytest.mark.parametrize(
    "labels",
    [
        "",
        "    labels = {}\n",
        '    labels = {\n      team = "voice"\n    }\n',
        _OTHER_MODES,
        '    annotations = {\n      "pod-security.kubernetes.io/enforce" = "restricted"\n    }\n',
    ],
    ids=["no-labels", "empty", "other-label", "warn-and-audit-only", "annotation"],
)
def test_reports_namespace_without_enforce_label(labels: str) -> None:
    (finding,) = _findings(_namespace(labels))
    assert finding.message.startswith("kubernetes_namespace_v1.jobs has no pod-security.kubernetes.io/enforce label;")
    assert (finding.line, finding.severity) == (1, DefaultLevel.WARNING)


@pytest.mark.parametrize(
    "labels",
    [
        _ENFORCED,
        _ENFORCED.replace("baseline", "privileged"),
        '    labels = merge(local.labels, { "pod-security.kubernetes.io/enforce" = var.level })\n',
        "    labels = local.namespace_labels\n",
        "    labels = merge(var.labels, { team = local.team })\n",
        "    labels = { for key, value in var.labels : key => value }\n",
    ],
    ids=["baseline", "privileged", "merged-with-label", "local", "merge-unread", "for-expression"],
)
def test_accepts_named_level_and_unreadable_labels(labels: str) -> None:
    assert _findings(_namespace(labels)) == []


def test_reports_the_unversioned_resource_name() -> None:
    (finding,) = _findings(_namespace("", "kubernetes_namespace"))
    assert finding.message.startswith("kubernetes_namespace.jobs has no ")


@pytest.mark.parametrize(
    "source",
    [
        _namespace("").replace("resource", "data"),
        _namespace("", "kubernetes_service_v1"),
        _namespace("", "kubernetes_manifest"),
        'resource "kubernetes_namespace_v1" "jobs" {\n  for_each = var.names\n}\n',
        _namespace("")[:-2],
    ],
    ids=["data-source", "service", "manifest", "no-metadata", "unbalanced"],
)
def test_ignores_other_blocks_and_broken_source(source: str) -> None:
    assert _findings(source) == []


def test_ignores_files_that_are_not_terraform() -> None:
    assert _findings(_namespace(""), "main.tfvars") == []


def test_reports_each_namespace_at_its_line() -> None:
    source = (
        _namespace("") + _namespace(_ENFORCED).replace('"jobs"', '"web"') + _namespace("").replace('"jobs"', '"db"')
    )
    assert [(finding.line, finding.message.split()[0]) for finding in _findings(source)] == [
        (1, "kubernetes_namespace_v1.jobs"),
        (14, "kubernetes_namespace_v1.db"),
    ]
