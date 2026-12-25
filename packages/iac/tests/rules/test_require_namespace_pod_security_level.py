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
        _ENFORCED.replace("/enforce", "/enforce-version"),
        '    labels = {\n      note = "pod-security.kubernetes.io/enforce"\n    }\n',
        '    labels = {\n      # "pod-security.kubernetes.io/enforce" = "baseline"\n      team = "voice"\n    }\n',
    ],
    ids=["version-only", "value", "comment"],
)
def test_reports_labels_that_only_mention_the_key(labels: str) -> None:
    assert len(_findings(_namespace(labels))) == 1


@pytest.mark.parametrize(
    "labels",
    [
        _ENFORCED,
        _ENFORCED.replace("baseline", "privileged"),
        '    labels = merge(local.labels, { "pod-security.kubernetes.io/enforce" = var.level })\n',
        "    labels = local.namespace_labels\n",
        "    labels = merge(var.labels, { team = local.team })\n",
        "    labels = { for key, value in var.labels : key => value }\n",
        '    labels = var.strict ? { team = "a" } : { team = "b" }\n',
    ],
    ids=["baseline", "privileged", "merged-with-label", "local", "merge-unread", "for-expression", "conditional"],
)
def test_accepts_named_level_and_unreadable_labels(labels: str) -> None:
    assert _findings(_namespace(labels)) == []


def test_message_says_how_to_check_running_pods_before_the_label() -> None:
    (finding,) = _findings(_namespace(""))
    assert (
        "`kubectl label --dry-run=server --overwrite ns NAME pod-security.kubernetes.io/enforce=restricted`"
        in finding.message
    )
    assert "its replacement is rejected" in finding.message
    assert '"privileged" for one that uses the host network' in finding.message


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


def test_reads_only_terraform_files() -> None:
    assert _findings(_namespace(""), "main.tfvars") == []
    assert len(_findings(_namespace(""), "main.TF")) == 1


def test_ignores_resources_whose_name_only_starts_like_a_namespace() -> None:
    assert _findings(_namespace("", "kubernetes_namespace_v2beta1")) == []


def test_reports_each_namespace_at_its_line() -> None:
    source = (
        _namespace("") + _namespace(_ENFORCED).replace('"jobs"', '"web"') + _namespace("").replace('"jobs"', '"db"')
    )
    assert [(finding.line, finding.message.split()[0]) for finding in _findings(source)] == [
        (1, "kubernetes_namespace_v1.jobs"),
        (14, "kubernetes_namespace_v1.db"),
    ]


_CREATED = '  namespace        = "operator"\n  create_namespace = true\n'
_HELM_MESSAGE = (
    "helm_release.operator creates its namespace without a pod-security.kubernetes.io/enforce label; add a "
    'kubernetes_labels resource for kind "Namespace" in this file whose metadata.name reads the namespace of this '
    'release, with "restricted", or "baseline" when a pod needs more'
)


def _release(arguments: str = _CREATED) -> str:
    return f'resource "helm_release" "operator" {{\n  chart = "operator"\n{arguments}}}\n'


def _labels(name: str, labels: str = '{ "pod-security.kubernetes.io/enforce" = "restricted" }') -> str:
    return (
        'resource "kubernetes_labels" "operator_namespace" {\n  api_version = "v1"\n  kind        = "Namespace"\n'
        f"  metadata {{\n    name = {name}\n  }}\n  labels = {labels}\n}}\n"
    )


_OWN = _labels("helm_release.operator.namespace")
_UNLEVELLED = {
    "alone": "",
    "other-release": _labels("helm_release.other.namespace"),
    "release-with-longer-name": _labels("helm_release.operator_two.namespace"),
    "other-attribute": _labels("helm_release.operator.name"),
    "other-name": _labels('"operators"'),
    "other-label": _labels("helm_release.operator.namespace", '{ team = "voice" }'),
    "warn-only": _labels("helm_release.operator.namespace", '{ "pod-security.kubernetes.io/warn" = "restricted" }'),
    "other-kind": _OWN.replace('"Namespace"', '"ConfigMap"'),
    "lower-case-kind": _OWN.replace('"Namespace"', '"namespace"'),
    "no-kind": _OWN.replace('  kind        = "Namespace"\n', ""),
    "no-labels": _OWN.split("  labels")[0] + "}\n",
    "no-metadata-name": _OWN.replace("    name = helm_release.operator.namespace\n", ""),
    "data": _OWN.replace("resource", "data"),
    "labels-of-another-type": _OWN.replace("kubernetes_labels", "kubernetes_annotations"),
    "unrelated-namespace": _namespace(_ENFORCED),
}
_LEVELLED = {
    "labelled-by-reference": _release() + _OWN,
    "labelled-by-indexed-reference": _release("  count = 1\n" + _CREATED)
    + _labels("helm_release.operator[0].namespace"),
    "labelled-by-name": _labels('"operator"') + _release(),
    "labels-unread": _release() + _labels("helm_release.operator.namespace", "merge(local.labels, {})"),
    "labelled-by-same-local": _release("  namespace = local.operators\n  create_namespace = true\n")
    + _labels("local.operators"),
    "namespace-resource": _release(
        "  namespace = kubernetes_namespace_v1.operator.metadata[0].name\n  create_namespace = true\n"
    ),
    "built-in-namespace": _release('  namespace = "kube-system"\n  create_namespace = true\n'),
    "create-false": _release('  namespace = "operator"\n  create_namespace = false\n'),
    "create-variable": _release('  namespace = "operator"\n  create_namespace = var.create\n'),
    "no-create": _release('  namespace = "operator"\n'),
    "no-namespace": _release("  create_namespace = true\n"),
    "data-source": _release().replace("resource", "data"),
    "other-resource": _release().replace("helm_release", "helm_chart"),
    "one-label": _release().replace(' "operator" {', " {"),
}
_NAMED_LIKE_A_NAMESPACE_RESOURCE = (
    "var.kubernetes_namespace",
    '"kubernetes_namespace"',
    "data.kubernetes_namespace_v1.operator.metadata[0].name",
)


def test_reports_release_that_creates_a_namespace_without_a_level(subtests: pytest.Subtests) -> None:
    for case, other in _UNLEVELLED.items():
        with subtests.test(case):
            (finding,) = _findings(_release() + other)
            assert (finding.message, finding.line, finding.severity) == (_HELM_MESSAGE, 1, DefaultLevel.WARNING)


def test_reports_release_whose_namespace_is_only_named_like_a_namespace_resource(subtests: pytest.Subtests) -> None:
    for namespace in _NAMED_LIKE_A_NAMESPACE_RESOURCE:
        with subtests.test(namespace):
            assert len(_findings(_release(f"  namespace = {namespace}\n  create_namespace = true\n"))) == 1


def test_accepts_release_whose_namespace_has_a_level_or_is_not_created(subtests: pytest.Subtests) -> None:
    for case, source in _LEVELLED.items():
        with subtests.test(case):
            assert _findings(source) == []
