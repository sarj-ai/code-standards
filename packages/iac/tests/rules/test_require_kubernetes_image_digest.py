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


def _manifest(spec: str, *, name: str = "job", extra: str = "") -> str:
    return (
        f'resource "kubernetes_manifest" "{name}" {{\n'
        "  manifest = {\n"
        '    apiVersion = "batch/v1"\n'
        '    kind       = "CronJob"\n'
        f"    spec       = {spec}\n"
        f"  }}\n{extra}}}\n"
    )


_CRON_SPEC = """{
      jobTemplate = {
        spec = {
          template = {
            spec = {
              containers = [{
                name  = "check"
                image = IMAGE
              }]
            }
          }
        }
      }
    }"""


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


def test_reports_tag_only_manifest_image_at_its_member() -> None:
    findings = RequireKubernetesImageDigest().check(Path("main.tf"), _manifest(_CRON_SPEC.replace("IMAGE", '"curl:8"')))
    assert [(finding.line, finding.col) for finding in findings] == [(12, 17)]


@pytest.mark.parametrize(
    "image",
    [
        pytest.param(f'"curl:8{_DIGEST}"', id="digest"),
        pytest.param('"curl:${var.tag}"', id="interpolated"),
        pytest.param("var.image", id="variable"),
        pytest.param('var.pinned ? "curl:8" : var.image', id="conditional"),
        pytest.param("local.image", id="unresolved-local"),
    ],
)
def test_accepts_pinned_or_unresolved_manifest_images(image: str) -> None:
    assert _lines(_manifest(_CRON_SPEC.replace("IMAGE", image))) == []


def test_reports_init_containers_and_quoted_keys() -> None:
    spec = '{ "initContainers" = [{ "image" = "proxy:2" }, { image = "proxy:2' + _DIGEST + '" }], containers = [] }'
    assert _lines(_manifest(spec).replace('"CronJob"', '"Pod"')) == [5]


def test_reports_same_file_local_once_at_its_definition() -> None:
    local = 'locals {\n  job_spec = {\n    template = {\n      spec = {\n        containers = [{ image = "db:17" }]\n'
    local += "      }\n    }\n  }\n  alias = local.job_spec\n}\n"
    source = local + _manifest("local.job_spec") + _manifest("(local.alias)", name="again")
    assert _lines(source) == [5]
    assert _lines(local) == []
    assert _lines(_manifest("local.job_spec")) == []


@pytest.mark.parametrize(
    "extra",
    [
        pytest.param(
            '  computed_fields = ["spec.jobTemplate.spec.template.spec.containers[0].image"]\n', id="computed"
        ),
        pytest.param('  computed_fields = ["spec.jobTemplate"]\n', id="computed-parent"),
        pytest.param("  computed_fields = var.computed\n", id="computed-unresolved"),
        pytest.param("  lifecycle {\n    ignore_changes = all\n  }\n", id="ignore-all"),
    ],
)
def test_skips_externally_managed_manifest_images(extra: str) -> None:
    assert _lines(_manifest(_CRON_SPEC.replace("IMAGE", '"curl:8"'), extra=extra)) == []


def test_reports_manifest_image_outside_computed_fields() -> None:
    extra = '  computed_fields = ["metadata.labels", "spec.jobTemplate.spec.template.metadata"]\n'
    assert _lines(_manifest(_CRON_SPEC.replace("IMAGE", '"curl:8"'), extra=extra)) == [12]


@pytest.mark.parametrize(
    "spec",
    [
        pytest.param('{ template = { containers = [{ image = "app:1" }] } }', id="containers-not-under-spec"),
        pytest.param('{ spec = { containers = ["app:1", local.container] } }', id="non-object-elements"),
        pytest.param('{ spec = { containers = concat([{ image = "app:1" }], var.extra) } }', id="call"),
        pytest.param('{ spec = { containers = [{ name = "app", args = ["image=app:1"] }] } }', id="image-in-args"),
        pytest.param('{ metadata = { labels = { image = "app:1" } } }', id="image-in-labels"),
    ],
)
def test_ignores_other_manifest_shapes(spec: str) -> None:
    assert _lines(_manifest(spec)) == []


def test_cloud_run_containers_blocks_are_ignored() -> None:
    source = 'resource "google_cloud_run_v2_service" "app" {\n  template {\n    containers {\n      image = "app:1"\n'
    assert _lines(source + "    }\n  }\n}\n") == []


def test_suppression_comment_silences_finding(tmp_path: Path) -> None:
    source = _deployment(_container('"app:1" # sarj-noqa: SARJ259 -- the vendor publishes no digest'))
    target = tmp_path / "main.tf"
    target.write_text(source, encoding="utf-8")
    assert analyze([RequireKubernetesImageDigest.id], [target]) == []
