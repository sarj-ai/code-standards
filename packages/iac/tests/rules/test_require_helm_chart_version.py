from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.require_helm_chart_version import RequireHelmChartVersion


def _release(*attributes: str) -> str:
    body = "".join(f"  {attribute}\n" for attribute in attributes)
    return f'resource "helm_release" "app" {{\n  name = "app"\n{body}}}\n'


def _lines(source: str, path: str = "main.tf") -> list[int]:
    return [finding.line for finding in RequireHelmChartVersion().check(Path(path), source)]


def test_documented_examples() -> None:
    verify_native_rule(RequireHelmChartVersion, analyze)


@pytest.mark.parametrize(
    "attributes",
    [
        pytest.param(('repository = "https://helm.livekit.io"', 'chart = "livekit-server"'), id="missing"),
        pytest.param(('repository = "oci://registry/charts"', 'chart = "app"', "version = null"), id="null"),
        pytest.param(("repository = var.repository", 'chart = "app"'), id="variable-repository"),
        pytest.param(('chart = "oci://registry/charts/app"',), id="registry-chart"),
        pytest.param(('chart = "oci://${var.registry}/charts/app"',), id="registry-chart-template"),
        pytest.param(('repository = "https://helm.livekit.io"', 'chart = "app"', 'version = ""'), id="empty-version"),
    ],
)
def test_reports_repository_without_version(attributes: tuple[str, ...]) -> None:
    assert _lines(_release(*attributes)) == [1]


@pytest.mark.parametrize(
    "attributes",
    [
        pytest.param(
            ('repository = "https://charts.jetstack.io"', 'chart = "cert-manager"', 'version = "v1.21.3"'), id="pinned"
        ),
        pytest.param(
            ('repository = "https://helm.livekit.io"', 'chart = "app"', "version = var.chart_version"),
            id="variable-version",
        ),
        pytest.param(('chart = "https://l7mp.io/stunner/stunner-1.2.1.tgz"',), id="archive-url"),
        pytest.param(('chart = "${path.module}/charts/app-1.0.0.tgz"',), id="local-chart"),
        pytest.param(("repository = null", 'chart = "${path.module}/charts/app"'), id="null-repository"),
        pytest.param(('repository = ""', 'chart = "${path.module}/charts/app"'), id="empty-repository"),
    ],
)
def test_accepts_pinned_or_local_charts(attributes: tuple[str, ...]) -> None:
    assert _lines(_release(*attributes)) == []


@pytest.mark.parametrize(
    "attributes",
    [
        pytest.param(('chart = "oci://registry/charts/app"', 'version = "1.9.0"'), id="version"),
        pytest.param(('chart = "oci://registry:5000/charts/app:1.9.0"',), id="tag"),
        pytest.param(('chart = "oci://registry/charts/app@sha256:0a1b"',), id="digest"),
    ],
)
def test_accepts_pinned_registry_charts(attributes: tuple[str, ...]) -> None:
    assert _lines(_release(*attributes)) == []


def test_ignores_other_files_and_resources() -> None:
    unpinned = _release('repository = "https://helm.livekit.io"', 'chart = "app"')
    assert _lines(unpinned, "main.tfvars") == []
    assert _lines(unpinned.replace("helm_release", "kubernetes_manifest")) == []
    assert _lines(unpinned[:-3]) == []
