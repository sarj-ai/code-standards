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
        "  metadata {\n    namespace = local.app_namespace\n  }\n  depends_on = [kubernetes_namespace_v1.app]\n",
        "  metadata {\n    namespace = kubernetes_namespace_v1.app.metadata[0].name\n  }\n",
        "  metadata {\n    namespace = local.other_namespace\n  }\n",
        '  subject {\n    namespace = local.app_namespace\n  }\n  role_ref {\n    name = "view"\n  }\n',
    ],
    ids=["depends-on", "reference", "different-name", "subject-namespace"],
)
def test_keeps_ordered_or_unrelated_namespaces(tmp_path: Path, body: str) -> None:
    resource = f'resource "kubernetes_role_binding_v1" "view" {{\n{body}}}\n'

    assert _findings(tmp_path, {"main.tf": _NAMESPACE + resource}) == []


@pytest.mark.parametrize(
    "namespace",
    [
        _NAMESPACE.replace("{\n  metadata", "{\n  count = 1\n  metadata", 1),
        'resource "kubernetes_namespace_v1" "app" {\n  metadata {\n    name = "${local.prefix}-app"\n  }\n}\n',
        _NAMESPACE + _NAMESPACE.replace('"app"', '"copy"'),
    ],
    ids=["counted", "derived-name", "ambiguous"],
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


def test_keeps_objects_ordered_through_another_resource(tmp_path: Path) -> None:
    secret = (
        'resource "kubernetes_secret_v1" "token" {\n  metadata {\n'
        "    namespace = kubernetes_namespace_v1.app.metadata[0].name\n  }\n}\n"
    )
    job = (
        'resource "kubernetes_job_v1" "seed" {\n  metadata {\n    namespace = local.app_namespace\n  }\n'
        "  depends_on = [kubernetes_secret_v1.token]\n}\n"
    )

    assert _findings(tmp_path, {"main.tf": _NAMESPACE + secret + job}) == []
