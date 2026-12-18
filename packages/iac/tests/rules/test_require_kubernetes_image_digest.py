from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.require_kubernetes_image_digest import RequireKubernetesImageDigest


_DIGEST = "@sha256:" + "0" * 64


def _deployment(container: str, *, resource: str = "kubernetes_deployment_v1", extra: str = "") -> str:
    return (
        f'resource "{resource}" "app" {{\n'
        "  spec {\n    template {\n      spec {\n"
        f"        {container}\n"
        f"      }}\n    }}\n  }}\n{extra}}}\n"
    )


def _container(image: str, block: str = "container") -> str:
    return f'{block} {{\n          name  = "app"\n          image = {image}\n        }}'


def _lines(source: str, path: str = "main.tf") -> list[int]:
    return [finding.line for finding in RequireKubernetesImageDigest().check(Path(path), source)]


def test_documented_examples() -> None:
    verify_native_rule(RequireKubernetesImageDigest, analyze)


@pytest.mark.parametrize(
    "image",
    [
        pytest.param('"postgres:18-alpine"', id="tag"),
        pytest.param('"busybox"', id="implicit-latest"),
        pytest.param('"localhost:5000/app"', id="registry-port"),
        pytest.param('"registry.example.com:5000/team/app:1.2.3"', id="registry-port-tag"),
        pytest.param('"app:$${TAG}"', id="escaped-interpolation"),
        pytest.param('("postgres:18-alpine") # moved tag', id="parenthesized-commented"),
    ],
)
def test_reports_image_without_digest(image: str) -> None:
    assert _lines(_deployment(_container(image))) == [7]


@pytest.mark.parametrize(
    "image",
    [
        pytest.param(f'"postgres:18-alpine{_DIGEST}"', id="tag-and-digest"),
        pytest.param(f'"registry.example.com:5000/app{_DIGEST}"', id="digest-only"),
        pytest.param('"langfuse/langfuse:${var.image_tag}"', id="interpolated"),
        pytest.param("var.image", id="variable"),
        pytest.param('regex("^.+@sha256:[0-9a-f]{64}$", var.image)', id="call"),
        pytest.param('""', id="empty"),
        pytest.param("<<EOT\npostgres:18-alpine\nEOT", id="heredoc"),
    ],
)
def test_accepts_pinned_or_unresolved_images(image: str) -> None:
    assert _lines(_deployment(_container(image))) == []


def test_reports_each_container_and_init_container() -> None:
    containers = _container('"busybox:1.37"', "init_container") + "\n        " + _container('"app:1"')
    assert _lines(_deployment(containers, resource="kubernetes_cron_job_v1")) == [7, 11]


@pytest.mark.parametrize(
    "ignore",
    ["[spec[0].template[0].spec[0].container[0].image]", "all"],
)
def test_skips_externally_managed_images(ignore: str) -> None:
    lifecycle = f"  lifecycle {{\n    ignore_changes = {ignore}\n  }}\n"
    assert _lines(_deployment(_container('"app:1"'), extra=lifecycle)) == []


def test_ignores_other_resources_files_and_shapes() -> None:
    tagged = _deployment(_container('"app:1"'))
    assert _lines(tagged, "main.tfvars") == []
    assert _lines(tagged.replace("kubernetes_deployment_v1", "google_cloud_run_v2_service")) == []
    assert _lines(tagged.replace('resource "', 'data "')) == []
    assert _lines(_deployment('dynamic "container" {\n  content {\n    image = "app:1"\n  }\n}')) == []
    assert _lines(tagged.replace("        container {", "        sidecar {")) == []
    assert _lines(tagged[:-3]) == []
    manifest = (
        'resource "kubernetes_manifest" "job" {\n  manifest = { spec = { containers = [{ image = "app:1" }] } }\n}\n'
    )
    assert _lines(manifest) == []


def test_suppression_comment_silences_finding(tmp_path: Path) -> None:
    source = _deployment(_container('"app:1" # sarj-noqa: SARJ259 -- the vendor publishes no digest'))
    target = tmp_path / "main.tf"
    target.write_text(source, encoding="utf-8")
    assert analyze([RequireKubernetesImageDigest.id], [target]) == []
