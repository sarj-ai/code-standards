from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.require_namespace_reference import RequireNamespaceReference


_NAMESPACE = 'resource "kubernetes_namespace_v1" "app" {\n  metadata {\n    name = local.app_namespace\n  }\n}\n'


def _findings(tmp_path: Path, files: dict[str, str]) -> list[tuple[str, int]]:
    for name, text in files.items():
        (tmp_path / name).write_text(text)
    return [
        (diagnostic.path.name, diagnostic.line)
        for diagnostic in analyze([RequireNamespaceReference.id], sorted(tmp_path.iterdir()))
    ]


def test_documented_examples() -> None:
    verify_native_rule(RequireNamespaceReference, analyze)


def test_reports_repeated_name_in_a_sibling_file(tmp_path: Path) -> None:
    service = 'resource "kubernetes_service_v1" "api" {\n  metadata {\n    namespace = local.app_namespace\n  }\n}\n'

    assert _findings(tmp_path, {"namespace.tf": _NAMESPACE, "service.tf": service}) == [("service.tf", 3)]


def test_reports_metadata_object_in_a_manifest(tmp_path: Path) -> None:
    manifest = (
        'resource "kubernetes_manifest" "route" {\n'
        "  manifest = {\n"
        '    kind     = "HTTPRoute"\n'
        '    metadata = { name = "route", namespace = local.app_namespace }\n'
        "  }\n"
        "}\n"
    )

    assert _findings(tmp_path, {"main.tf": _NAMESPACE + manifest}) == [("main.tf", 7)]


@pytest.mark.parametrize(
    "body",
    [
        "  metadata {\n    namespace = kubernetes_namespace_v1.app.metadata[0].name\n  }\n",
        "  metadata {\n    namespace = local.other_namespace\n  }\n",
        '  subject {\n    namespace = local.app_namespace\n  }\n  role_ref {\n    name = "view"\n  }\n',
        "  provider = kubernetes.other\n  metadata {\n    namespace = local.app_namespace\n  }\n",
    ],
    ids=["reference", "different-name", "subject-namespace", "other-cluster"],
)
def test_keeps_referenced_or_unrelated_namespaces(tmp_path: Path, body: str) -> None:
    resource = f'resource "kubernetes_role_binding_v1" "view" {{\n{body}}}\n'

    assert _findings(tmp_path, {"main.tf": _NAMESPACE + resource}) == []


@pytest.mark.parametrize(
    "namespace",
    [
        _NAMESPACE.replace("{\n  metadata", "{\n  count = 1\n  metadata", 1),
        _NAMESPACE.replace("{\n  metadata", "{\n  for_each = local.apps\n  metadata", 1),
        'resource "kubernetes_namespace_v1" "app" {\n  metadata {\n    name = "${local.prefix}-app"\n  }\n}\n',
        _NAMESPACE + _NAMESPACE.replace('"app"', '"copy"'),
    ],
    ids=["counted", "for-each", "derived-name", "ambiguous"],
)
def test_skips_namespaces_without_one_plain_name(tmp_path: Path, namespace: str) -> None:
    service = 'resource "kubernetes_service_v1" "api" {\n  metadata {\n    namespace = local.app_namespace\n  }\n}\n'

    assert _findings(tmp_path, {"main.tf": namespace + service}) == []


def test_reports_literal_namespace_and_top_level_argument(tmp_path: Path) -> None:
    namespace = 'resource "kubernetes_namespace" "edge" {\n  metadata {\n    name = "edge"\n  }\n}\n'
    release = 'resource "helm_release" "proxy" {\n  name      = "proxy"\n  namespace = "edge"\n}\n'

    assert _findings(tmp_path, {"main.tf": namespace + release}) == [("main.tf", 8)]


def test_ignores_modules_in_other_directories(tmp_path: Path) -> None:
    child = tmp_path / "child"
    child.mkdir()
    (child / "main.tf").write_text(_NAMESPACE)
    service = 'resource "kubernetes_service_v1" "api" {\n  metadata {\n    namespace = local.app_namespace\n  }\n}\n'

    assert _findings(tmp_path, {"main.tf": service}) == []


@pytest.mark.parametrize(
    "order",
    ["  depends_on = [kubernetes_namespace_v1.app]\n", "  depends_on = [kubernetes_secret_v1.token]\n"],
    ids=["namespace", "another-object"],
)
def test_reports_a_repeated_name_that_depends_on_orders(tmp_path: Path, order: str) -> None:
    job = (
        f'resource "kubernetes_job_v1" "seed" {{\n  metadata {{\n    namespace = local.app_namespace\n  }}\n{order}}}\n'
    )

    assert _findings(tmp_path, {"main.tf": _NAMESPACE + job}) == [("main.tf", 8)]


@pytest.mark.parametrize(("count", "lines"), [("var.enabled ? 1 : 0", [10]), ("1", [])], ids=["same", "different"])
def test_reports_a_counted_namespace_only_under_the_same_count(tmp_path: Path, count: str, lines: list[int]) -> None:
    namespace = _NAMESPACE.replace("{\n  metadata", "{\n  count = var.enabled ? 1 : 0\n  metadata", 1)
    service = f'resource "kubernetes_service_v1" "api" {{\n  count = {count}\n  metadata {{\n    namespace = local.app_namespace\n  }}\n}}\n'

    assert _findings(tmp_path, {"main.tf": namespace + service}) == [("main.tf", line) for line in lines]


def test_ignores_resources_outside_kubernetes(tmp_path: Path) -> None:
    alarm = 'resource "aws_cloudwatch_metric_alarm" "errors" {\n  namespace = local.app_namespace\n}\n'

    assert _findings(tmp_path, {"main.tf": _NAMESPACE + alarm}) == []


def test_reports_objects_on_the_same_provider_alias(tmp_path: Path) -> None:
    namespace = _NAMESPACE.replace("{\n  metadata", "{\n  provider = kubernetes.data\n  metadata", 1)
    release = 'resource "helm_release" "api" {\n  provider  = helm.data\n  namespace = local.app_namespace\n}\n'

    assert _findings(tmp_path, {"main.tf": namespace + release}) == [("main.tf", 9)]


_RELEASE = (
    'resource "helm_release" "operator" {\n  name             = "operator"\n  namespace        = "operators"\n'
    "  create_namespace = true\n}\n"
)
_ISSUER = (
    'resource "kubernetes_manifest" "issuer" {\n  manifest = {\n    metadata = { name = "ca", namespace = "operators" }\n'
    "  }\n}\n"
)


@pytest.mark.parametrize(
    ("source", "lines"),
    [
        (_RELEASE + _ISSUER, [7]),
        (_RELEASE + _RELEASE.replace("true", "false").replace('"operator" {', '"addon" {'), [8]),
        (_RELEASE, []),
        (_RELEASE.replace("true", "false") + _ISSUER, []),
        (_RELEASE.replace("true", "var.create") + _ISSUER, []),
        (_RELEASE.replace("{\n", "{\n  count = 1\n", 1) + _ISSUER, []),
        (_RELEASE + _RELEASE.replace('"operator" {', '"copy" {') + _ISSUER, []),
        (_RELEASE.replace("{\n", "{\n  provider = helm.data\n", 1) + _ISSUER, []),
    ],
    ids=[
        "manifest",
        "second-release",
        "own-name",
        "not-created",
        "maybe-created",
        "counted",
        "ambiguous",
        "other-cluster",
    ],
)
def test_a_release_that_creates_the_namespace_declares_it(tmp_path: Path, source: str, lines: list[int]) -> None:
    assert [line for _, line in _findings(tmp_path, {"main.tf": source})] == lines


def test_a_namespace_resource_counts_before_a_release(tmp_path: Path) -> None:
    namespace = 'resource "kubernetes_namespace_v1" "operators" {\n  metadata {\n    name = "operators"\n  }\n}\n'
    copy = namespace.replace('"operators" {', '"copy" {')

    assert _findings(tmp_path, {"main.tf": _RELEASE + namespace + _ISSUER}) == [("main.tf", 3), ("main.tf", 12)]
    assert _findings(tmp_path, {"main.tf": _RELEASE + namespace + copy + _ISSUER}) == []


@pytest.mark.parametrize(
    ("metadata", "lines"),
    [
        ('{ labels = { app = "api" }, namespace = local.app_namespace }', [7]),
        ('{ namespace = local.app_namespace == "a" ? "b" : "c" }', []),
        ("{ labels = { namespace = local.app_namespace } }", []),
    ],
    ids=["after-nested-object", "comparison", "label"],
)
def test_reads_only_the_namespace_of_a_metadata_object(tmp_path: Path, metadata: str, lines: list[int]) -> None:
    manifest = f'resource "kubernetes_manifest" "route" {{\n  manifest = {{\n    metadata = {metadata}\n  }}\n}}\n'

    assert [line for _, line in _findings(tmp_path, {"main.tf": _NAMESPACE + manifest})] == lines


def test_ignores_a_resource_without_labels(tmp_path: Path) -> None:
    assert _findings(tmp_path, {"main.tf": _NAMESPACE + "resource {\n  namespace = local.app_namespace\n}\n"}) == []
