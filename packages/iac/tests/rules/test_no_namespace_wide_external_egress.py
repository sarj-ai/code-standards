from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rule_base import DefaultLevel
from sarj_iac_lint.rules.no_namespace_wide_external_egress import NoNamespaceWideExternalEgress
from sarj_iac_lint.terraform import TerraformSession


_IP = 'to {\n ip_block {\n cidr = "0.0.0.0/0"\n }\n }\n'
_HTTPS = 'ports {\n protocol = "TCP"\n port = "443"\n }\n'
_DNS = 'ports {\n protocol = "UDP"\n port = "53"\n }\n'
_EGRESS = f"egress {{\n {_IP} {_HTTPS} }}\n"
_CLUSTER_DNS = (
    'egress {\n to {\n namespace_selector {\n match_labels = { "kubernetes.io/metadata.name" = "kube-system" }\n }\n }\n'
    f" {_DNS} }}\n"
)
_NAMESPACE = 'resource "kubernetes_namespace_v1" "shop" {\n metadata {\n name = "shop"\n }\n}\n'
_NAMESPACE_NAME = "kubernetes_namespace_v1.shop.metadata[0].name"
_RULE_HTTPS = '{ to = [{ ipBlock = { cidr = "0.0.0.0/0" } }], ports = [{ port = 443 }] }'
_RULE_DNS = '{ to = [{ namespaceSelector = {} }], ports = [{ protocol = "UDP", port = 53 }] }'


def _workload(
    name: str, kind: str = "kubernetes_deployment_v1", *, namespace: str = '"shop"', extra: str = "", spec: str = ""
) -> str:
    return (
        f'resource "{kind}" "{name}" {{\n {extra}\n metadata {{\n name = "{name}"\n namespace = {namespace}\n }}\n'
        f" spec {{\n {spec}\n }}\n}}\n"
    )


_TWO = _workload("api") + _workload("cleanup", "kubernetes_cron_job_v1")


def _policy(
    egress: str = _EGRESS,
    *,
    selector: str = "pod_selector {}",
    types: str = '["Ingress", "Egress"]',
    namespace: str = '"shop"',
    extra: str = "",
) -> str:
    return (
        f'resource "kubernetes_network_policy_v1" "defaults" {{\n {extra}\n metadata {{\n name = "defaults"\n namespace = {namespace}\n }}\n'
        f" spec {{\n {selector}\n policy_types = {types}\n {egress} }}\n}}\n"
    )


def _manifest(
    egress: str = f"[{_RULE_DNS}, {_RULE_HTTPS}]",
    *,
    selector: str = "podSelector = {}",
    types: str = 'policyTypes = ["Egress"]',
    namespace: str = '"shop"',
) -> str:
    return (
        'resource "kubernetes_manifest" "defaults" {\n manifest = {\n kind = "NetworkPolicy"\n'
        f' metadata = {{ name = "defaults", namespace = {namespace} }}\n'
        f" spec = {{\n {selector}\n {types}\n egress = {egress}\n }}\n }}\n}}\n"
    )


def _locals(text: str) -> str:
    return f"locals {{\n {text}\n}}\n"


def _messages(source: str) -> list[str]:
    return [found.message for found in NoNamespaceWideExternalEgress().check(Path("main.tf"), source)]


def test_documented_examples() -> None:
    verify_native_rule(NoNamespaceWideExternalEgress, analyze)


def test_names_the_addresses_and_the_workloads() -> None:
    [found] = NoNamespaceWideExternalEgress().check(Path("main.tf"), _policy(_CLUSTER_DNS + _EGRESS) + _TWO)
    assert found.severity is DefaultLevel.WARNING
    assert found.line == _policy(_CLUSTER_DNS + _EGRESS).split(_EGRESS)[0].count("\n") + 1
    assert found.message == (
        'every pod of the namespace may reach "0.0.0.0/0", including kubernetes_deployment_v1.api, kubernetes_cron_job_v1.cleanup; '
        "move this egress to a policy whose pod selector names the pods that need it, and keep the namespace-wide policy for DNS"
    )


def test_reads_shared_lists_once() -> None:
    doubled = "\n ".join(f"l{n} = concat(local.l{n - 1}, local.l{n - 1})" for n in range(1, 40))
    policy = _manifest("local.l39") + _locals(f"l0 = [{_RULE_HTTPS}]\n {doubled}")
    assert len(_messages(policy + _TWO)) == 1


def test_lists_three_workloads_at_most() -> None:
    [message] = _messages(_policy() + "".join(_workload(name) for name in "abcde"))
    assert "kubernetes_deployment_v1.c and 2 more;" in message


@pytest.mark.parametrize(
    "policy",
    [
        _policy(),
        _policy(selector="pod_selector {\n match_labels = {}\n }"),
        _policy(f"egress {{\n {_IP} }}\n"),
        _policy(f"egress {{\n {_HTTPS} }}\n"),
        _policy("egress {}\n"),
        _policy(_EGRESS.replace('"443"', '"53"\n end_port = 65535')),
        _manifest(f"[{_RULE_HTTPS.replace('443', '53, endPort = 65535')}]"),
        _policy(f"egress {{\n {_IP} {_DNS} {_HTTPS} }}\n"),
        _policy(f'dynamic "egress" {{\n for_each = var.ranges\n content {{\n {_IP} }}\n }}\n'),
        _policy(
            'egress {\n dynamic "to" {\n for_each = var.ranges\n content {\n ip_block {\n cidr = to.value\n }\n }\n }\n }\n'
        ),
        _policy(types="local.types") + _locals('types = ["Egress"]'),
        _policy().replace("kubernetes_network_policy_v1", "kubernetes_network_policy"),
        _manifest(),
        _manifest(types=""),
        _manifest(selector="podSelector = { matchLabels = {} }"),
        _manifest("[{ ports = [{ port = 443 }] }]"),
        _manifest("[{}]"),
        _manifest("[{ to = [], ports = [{ port = 443 }] }]"),
        _manifest("local.rules") + _locals(f"rules = [{_RULE_HTTPS}]"),
        _manifest("concat(local.rules, [local.internet])")
        + _locals(f"rules = [{_RULE_DNS}]\n internet = {_RULE_HTTPS}"),
        _manifest(f"var.online ? [{_RULE_HTTPS}] : []"),
        _manifest("[for range in var.ranges : { to = [{ ipBlock = { cidr = range } }] }]"),
        _manifest("[{ to = [for range in var.ranges : { ipBlock = { cidr = range } }] }]"),
    ],
)
def test_reports_a_rule_that_every_pod_gets(policy: str) -> None:
    assert len(_messages(policy + _TWO)) == 1


@pytest.mark.parametrize(
    "policy",
    [
        _policy(_CLUSTER_DNS),
        _policy(""),
        _policy(f"egress {{\n {_IP} {_DNS} }}\n"),
        _policy("egress {\n to {\n pod_selector {}\n }\n }\n"),
        _policy(types='["Ingress"]'),
        _policy(selector='pod_selector {\n match_labels = { app = "api" }\n }'),
        _policy(selector="pod_selector {\n match_labels = local.labels\n }"),
        _policy(selector='pod_selector {\n match_expressions {\n key = "app"\n operator = "Exists"\n }\n }'),
        _policy(selector='pod_selector {\n dynamic "match_expressions" {\n for_each = []\n content {}\n }\n }'),
        _policy(selector=""),
        _policy(namespace='"billing"'),
        _policy(namespace="each.value"),
        _policy(extra="provider = kubernetes.other"),
        _manifest(f"[{_RULE_DNS}]"),
        _manifest("[]"),
        _manifest("var.rules"),
        _manifest("local.rules") + _locals("rules = concat(local.rules, [])"),
        _manifest("[{ to = var.peers }]"),
        _manifest("[{ to = [{ podSelector = {} }] }]"),
        _manifest(types='policyTypes = ["Ingress"]'),
        _manifest(selector='podSelector = { matchLabels = { app = "api" } }'),
        _manifest(selector="podSelector = each.value"),
        _manifest().replace('"NetworkPolicy"', "var.kind"),
        _manifest().replace('kind = "NetworkPolicy"', 'kind = "Other"'),
        'resource "kubernetes_manifest" "defaults" {\n manifest = yamldecode(file("egress.yaml"))\n}\n',
    ],
)
def test_accepts_narrow_or_unknown_rules(policy: str) -> None:
    assert _messages(policy + _TWO) == []


@pytest.mark.parametrize(
    "workloads",
    [
        "",
        _workload("api"),
        _workload("api") + _workload("cleanup", namespace='"billing"'),
        _workload("api") + _workload("cleanup", extra="provider = kubernetes.other"),
        _workload("api") + _workload("cleanup", spec="template {\n spec {\n host_network = true\n }\n }"),
        _workload("api") + _workload("web", "kubernetes_service_v1"),
        _workload("api") + 'resource "helm_release" "crds" {\n name = "crds"\n namespace = "shop"\n}\n',
        _workload("api") + _workload("cleanup").replace('resource "', 'data "', 1),
    ],
    ids=["none", "one", "other-namespace", "other-cluster", "host-network", "service", "release", "data"],
)
def test_needs_two_workloads_in_the_namespace(workloads: str) -> None:
    assert _messages(_policy() + workloads) == []


@pytest.mark.parametrize(
    ("declared", "policy", "workload"),
    [
        (_NAMESPACE, _NAMESPACE_NAME, '"shop"'),
        (_NAMESPACE, _NAMESPACE_NAME, _NAMESPACE_NAME),
        (_NAMESPACE.replace('"shop"\n', "local.shop\n") + _locals('shop = "shop"'), _NAMESPACE_NAME, "local.shop"),
        (
            _NAMESPACE.replace(" metadata", " count = 1\n metadata", 1),
            _NAMESPACE_NAME.replace("shop.", "shop[0]."),
            '"shop"',
        ),
        ("", "var.namespace", "var.namespace"),
        (
            'resource "helm_release" "shop" {\n name = "shop"\n namespace = "shop"\n create_namespace = true\n}\n',
            "helm_release.shop.namespace",
            '"shop"',
        ),
    ],
)
def test_follows_the_name_of_the_namespace(declared: str, policy: str, workload: str) -> None:
    workloads = _workload("api", namespace=workload) + _workload("cleanup", namespace=workload)
    assert len(_messages(declared + _policy(namespace=policy) + workloads)) == 1


def test_the_command_reads_workloads_from_other_files(tmp_path: Path) -> None:
    (tmp_path / "network.tf").write_text(_policy(), encoding="utf-8")
    (tmp_path / "workloads.tf").write_text(_TWO, encoding="utf-8")
    codes = [found.code for found in analyze([NoNamespaceWideExternalEgress.id], sorted(tmp_path.iterdir()))]
    assert codes == ["SARJ294"]


def test_keeps_instances_of_a_namespace_apart() -> None:
    namespaces = _NAMESPACE.replace(" metadata", ' for_each = toset(["a", "b"])\n metadata', 1)
    name = 'kubernetes_namespace_v1.shop["KEY"].metadata[0].name'
    workloads = _workload("api", namespace=name.replace("KEY", "a")) + _workload(
        "job", namespace=name.replace("KEY", "b")
    )
    assert _messages(namespaces + _policy(namespace=name.replace("KEY", "a")) + workloads) == []


def test_reads_workloads_from_other_files_and_manifests() -> None:
    job = (
        'resource "kubernetes_manifest" "backup" {\n manifest = {\n kind = "CronJob"\n'
        ' metadata = { name = "backup", namespace = "shop" }\n }\n}\n'
    )
    policy = Path("module/network.tf")
    sources = {policy: _policy(), Path("module/jobs.tf"): job, Path("module/api.tf"): _workload("api")}
    [found] = NoNamespaceWideExternalEgress(session=TerraformSession(sources)).check(policy, sources[policy])
    assert "kubernetes_manifest.backup, kubernetes_deployment_v1.api;" in found.message
    sources[Path("module/api_override.tf")] = ""
    assert NoNamespaceWideExternalEgress(session=TerraformSession(sources)).check(policy, sources[policy]) == []
