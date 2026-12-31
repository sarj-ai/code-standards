from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.require_config_checksum import RequireConfigChecksum
from sarj_iac_lint.terraform import TerraformSession


_NAME = "kubernetes_config_map_v1.proxy.metadata[0].name"
_HASH = "sha256(jsonencode(kubernetes_config_map_v1.proxy.data))"
_VOLUME = f"volume {{\n config_map {{\n name = {_NAME}\n }}\n }}\n"


def _owner(
    kind: str = "kubernetes_config_map_v1", *, name: str = '"proxy"', body: str = "data = { a = var.text }"
) -> str:
    return f'resource "{kind}" "proxy" {{\n metadata {{\n name = {name}\n namespace = "edge"\n }}\n {body}\n}}\n'


def _workload(
    pod: str = _VOLUME, *, kind: str = "kubernetes_deployment_v1", annotations: str = "", extra: str = ""
) -> str:
    return (
        f'resource "{kind}" "proxy" {{\n metadata {{\n name = "proxy"\n namespace = "edge"\n }}\n {extra}\n spec {{\n template {{\n'
        f' metadata {{\n labels = {{ app = "proxy" }}\n {annotations}\n }}\n spec {{\n {pod} }}\n }}\n }}\n}}\n'
    )


def _manifest(annotations: str = "", *, kind: str = "Deployment", name: str = _NAME) -> str:
    return (
        f'resource "kubernetes_manifest" "proxy" {{\n manifest = {{\n apiVersion = "apps/v1"\n kind = "{kind}"\n'
        f' metadata = {{ name = "proxy", namespace = "edge" }}\n spec = {{ template = {{\n metadata = {{ labels = {{ app = "proxy" }} {annotations} }}\n'
        f' spec = {{ volumes = [{{ name = "config", configMap = {{ name = {name} }} }}] }}\n }} }}\n }}\n}}\n'
    )


def _messages(source: str) -> list[str]:
    return [diagnostic.message for diagnostic in RequireConfigChecksum().check(Path("main.tf"), source)]


def test_documented_examples() -> None:
    verify_native_rule(RequireConfigChecksum, analyze)


def _env(kind: str, name: str = _NAME) -> str:
    return f"container {{\n env_from {{\n {kind} {{\n name = {name}\n }}\n }}\n }}\n"


def test_reports_pods_that_outlive_an_edit(subtests: pytest.Subtests) -> None:
    for workload in (
        _workload(),
        _workload(_env("config_map_ref")),
        _workload(kind="kubernetes_stateful_set_v1"),
        _workload(kind="kubernetes_daemonset"),
        _workload(_VOLUME.replace(_NAME, '"proxy"')),
        _workload(
            f'dynamic "volume" {{\n for_each = [1]\n content {{\n config_map {{\n name = {_NAME}\n }}\n }}\n }}\n'
        ),
        _workload(annotations='annotations = { "example.com/team" = "edge" }'),
        _workload(annotations='annotations = { "example.com/text" = var.text }'),
        _workload(annotations="annotations = null"),
        _workload(annotations=f'annotations = {{ "example.com/config" = {_NAME} }}'),
        _workload(extra="depends_on = [kubernetes_config_map_v1.proxy]"),
        _manifest(),
        _manifest(kind="StatefulSet"),
        _manifest(name='"proxy"'),
        _manifest(', annotations = { "example.com/team" = "edge" }'),
    ):
        with subtests.test(workload=workload):
            [message] = _messages(_owner() + workload)
            assert "reads kubernetes_config_map_v1.proxy, but" in message
            assert f'"checksum/proxy" = {_HASH} to' in message


@pytest.mark.parametrize(
    ("body", "trigger"),
    [
        ("data = { a = var.text }", "nonsensitive(sha256(jsonencode(kubernetes_secret_v1.proxy.data)))"),
        ("data_wo = { a = var.text }\n data_wo_revision = 1", "tostring(kubernetes_secret_v1.proxy.data_wo_revision)"),
    ],
    ids=["stored", "write-only"],
)
def test_names_the_trigger_for_a_secret(body: str, trigger: str) -> None:
    pod = _env("secret_ref", "kubernetes_secret_v1.proxy.metadata[0].name")
    [message] = _messages(_owner("kubernetes_secret_v1", body=body) + _workload(pod))
    assert f'"checksum/proxy" = {trigger} to' in message


def test_keeps_the_index_and_reports_one_object_once() -> None:
    name = "kubernetes_config_map_v1.proxy[0].metadata[0].name"
    pod = _env("config_map_ref", name) + _VOLUME.replace(_NAME, name)
    [message] = _messages(_owner(body="count = 1\n data = { a = var.text }") + _workload(pod))
    assert "sha256(jsonencode(kubernetes_config_map_v1.proxy[0].data))" in message


def test_accepts_pods_that_restart_or_cannot_be_compared(subtests: pytest.Subtests) -> None:
    for workload in (
        _workload(annotations=f'annotations = {{ "checksum/proxy" = {_HASH} }}'),
        _workload(annotations='annotations = { c = sha256(kubernetes_config_map_v1.proxy.data["a"]) }'),
        _workload(annotations=f'annotations = merge(local.shared, {{ "checksum/proxy" = "v-${{{_HASH}}}" }})'),
        _workload(annotations="annotations = local.pod")
        + f"locals {{\n pod = {{ c = local.sum }}\n sum = {_HASH}\n}}\n",
        _workload(annotations="annotations = { c = sha256(var.text) }"),
        _workload(annotations="annotations = var.pod_annotations"),
        _workload(annotations="annotations = merge(var.pod_annotations, { a = 1 })"),
        _workload(annotations='annotations = { "reloader.stakater.com/auto" = "true" }'),
        _workload(annotations="annotations = { c = kubernetes_config_map_v1.proxy.metadata[0].resource_version }"),
        _workload(_VOLUME + f'container {{\n env {{\n name = "SUM"\n value = {_HASH}\n }}\n }}\n'),
        _workload(extra="lifecycle {\n replace_triggered_by = [kubernetes_config_map_v1.proxy]\n }"),
        _workload() + f'resource "kubernetes_annotations" "proxy" {{\n template_annotations = {{ c = {_HASH} }}\n}}\n',
        _workload(kind="kubernetes_cron_job_v1"),
        _workload(_VOLUME.replace(_NAME, '"other"')),
        _workload(_VOLUME.replace(_NAME, "var.config_name")),
        _workload(_VOLUME.replace("config_map", "secret").replace(_NAME, '"proxy"')),
        _workload(_VOLUME.replace(_NAME, '"proxy"')).replace('"edge"', '"core"'),
        _manifest(f", annotations = {{ c = {_HASH} }}"),
        _manifest(kind="Job"),
    ):
        with subtests.test(workload=workload):
            assert _messages(_owner() + workload) == []


def test_accepts_content_that_does_not_change_in_place(subtests: pytest.Subtests) -> None:
    for owner in (
        _owner(body="immutable = true\n data = { a = var.text }"),
        _owner(body="lifecycle {\n ignore_changes = [data]\n }\n data = { a = var.text }"),
        _owner(body=""),
        _owner(name='"proxy-${substr(sha256(var.text), 0, 8)}"'),
        _owner(name='"proxy-${var.release_version}"'),
        _owner(name="local.name") + 'locals {\n name = "proxy-${md5(var.text)}"\n}\n',
    ):
        with subtests.test(owner=owner):
            assert _messages(owner + _workload()) == []


def test_accepts_a_certificate_secret() -> None:
    body = 'type = "kubernetes.io/tls"\n data = { "tls.crt" = var.cert }'
    pod = _env("secret_ref", "kubernetes_secret_v1.proxy.metadata[0].name")
    assert _messages(_owner("kubernetes_secret_v1", body=body) + _workload(pod)) == []


def test_finds_the_object_in_another_file_of_the_module() -> None:
    main, config = Path("edge/main.tf"), Path("edge/config.tf")
    sources = {main: _workload(), config: _owner()}
    rule = RequireConfigChecksum(session=TerraformSession(sources))
    assert [diagnostic.path for path, source in sources.items() for diagnostic in rule.check(path, source)] == [main]


def test_skips_a_module_with_an_override() -> None:
    main = Path("edge/main.tf")
    sources = {main: _owner() + _workload(), Path("edge/override.tf"): ""}
    assert RequireConfigChecksum(session=TerraformSession(sources)).check(main, sources[main]) == []
