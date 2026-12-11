from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.require_computed_pod_template_annotations import RequireComputedPodTemplateAnnotations


_ANNOTATED = ', annotations = { "checksum/config" = "abc" }'


def _manifest(annotations: str = _ANNOTATED, computed: str = "", kind: str = "Deployment") -> str:
    return (
        'resource "kubernetes_manifest" "app" {\n'
        "  manifest = {\n"
        '    apiVersion = "apps/v1"\n'
        f'    kind       = "{kind}"\n'
        '    metadata   = { name = "app" }\n'
        "    spec = {\n"
        "      replicas = 2\n"
        f'      template = {{ metadata = {{ labels = {{ app = "app" }}{annotations} }} }}\n'
        "    }\n"
        "  }\n"
        f"{computed}"
        "}\n"
    )


def _lines(source: str, path: str = "main.tf") -> list[int]:
    return [finding.line for finding in RequireComputedPodTemplateAnnotations().check(Path(path), source)]


def test_documented_examples() -> None:
    verify_native_rule(RequireComputedPodTemplateAnnotations, analyze)


@pytest.mark.parametrize("kind", ["Deployment", "StatefulSet", "DaemonSet"])
def test_reports_restartable_workload_without_computed_fields(kind: str) -> None:
    assert _lines(_manifest(kind=kind)) == [2]


def test_reports_computed_fields_that_miss_the_template() -> None:
    computed = '  computed_fields = ["metadata.annotations", "spec.template.metadata.labels"]\n'
    assert _lines(_manifest(computed=computed)) == [2]


@pytest.mark.parametrize(
    "computed",
    [
        pytest.param('["metadata.annotations", "spec.template.metadata.annotations"]', id="exact"),
        pytest.param('["spec.template.metadata"]', id="prefix"),
        pytest.param("local.computed_fields", id="unresolved"),
    ],
)
def test_accepts_covered_or_unresolved_computed_fields(computed: str) -> None:
    assert _lines(_manifest(computed=f"  computed_fields = {computed}\n")) == []


@pytest.mark.parametrize(
    ("annotations", "kind"),
    [
        pytest.param("", "Deployment", id="no-annotations"),
        pytest.param(_ANNOTATED, "Job", id="not-restartable"),
        pytest.param(_ANNOTATED, "${var.kind}", id="unresolved-kind"),
    ],
)
def test_accepts_manifests_without_restartable_annotations(annotations: str, kind: str) -> None:
    assert _lines(_manifest(annotations, kind=kind)) == []


def test_ignores_unresolved_manifests_and_other_files() -> None:
    assert _lines('resource "kubernetes_manifest" "app" {\n  manifest = yamldecode(file("app.yaml"))\n}\n') == []
    assert _lines(_manifest(), "main.tfvars") == []
    assert _lines(_manifest()[:-3]) == []
