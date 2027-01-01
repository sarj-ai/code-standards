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


def _job(spec: str = "spec = {}") -> str:
    return (
        'resource "kubernetes_manifest" "backup" {\n manifest = {\n kind = "CronJob"\n'
        f' metadata = {{ name = "backup", namespace = "shop" }}\n {spec}\n }}\n}}\n'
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
    extra: str = "",
) -> str:
    return (
        f'resource "kubernetes_manifest" "defaults" {{\n {extra}\n manifest = {{\n kind = "NetworkPolicy"\n'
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


def test_namespace_templates_with_repeated_references_stay_bounded() -> None:
    names = ['n0 = "shop"']
    for index in range(1, 16):
        reference = "${local.n" + str(index - 1) + "}"
        names.append(f'n{index} = "{reference * 3}"')
    names.append('loop = "${local.loop}${local.loop}${local.loop}${local.loop}"')
    source = _locals("\n ".join(names)) + _TWO
    assert _messages(_policy(namespace="local.n15") + source) == []
    assert _messages(_policy(namespace="local.loop") + source) == []


def test_treats_namespace_join_as_an_opaque_expression() -> None:
    aliases = ['n0 = ""']
    for index in range(1, 10):
        reference = f"local.n{index - 1}"
        aliases.append(f'n{index} = join("", [{", ".join([reference] * 4)}])')
    aliases.append('namespace = join("", ["shop", local.n9])')
    assert _messages(_policy(namespace="local.namespace") + _locals("\n ".join(aliases)) + _TWO) == []


def test_does_not_substitute_a_numeric_expression_as_a_namespace_fragment() -> None:
    same_text = _workload("api", namespace='"space-1e2"') + _workload("backup", namespace='"space-1e2"')
    assert _messages(_policy(namespace='"space-${1e2}"') + same_text) == []


def test_lists_three_workloads_at_most() -> None:
    [message] = _messages(_policy() + "".join(_workload(name) for name in "abcde"))
    assert "kubernetes_deployment_v1.c and 2 more;" in message


def test_reports_a_rule_that_every_pod_gets(subtests: pytest.Subtests) -> None:
    for policy in [
        _policy(),
        _policy(selector="pod_selector {\n match_labels = {}\n }"),
        _policy(f"egress {{\n {_IP} }}\n"),
        _policy(f"egress {{\n {_HTTPS} }}\n"),
        _policy(extra="provider = kubernetes"),
        _policy("egress {}\n"),
        _policy(_EGRESS.replace('"443"', '"53"\n end_port = 65535')),
        _manifest(f"[{_RULE_HTTPS.replace('443', '53, endPort = 65535')}]"),
        _policy(f"egress {{\n {_IP} {_DNS} {_HTTPS} }}\n"),
        _policy(f'dynamic "egress" {{\n for_each = var.ranges\n content {{\n {_IP} }}\n }}\n'),
        _policy('egress {\n dynamic "to" {\n for_each = toset([])\n content {\n pod_selector {}\n }\n }\n }\n'),
        _policy(f'egress {{\n {_IP} dynamic "ports" {{\n for_each = []\n content {{\n port = 53\n }}\n }}\n }}\n'),
        _policy(
            'egress {\n dynamic "to" {\n for_each = var.ranges\n content {\n ip_block {\n cidr = to.value\n }\n }\n }\n }\n'
        ),
        _policy(types="local.types") + _locals('types = ["Egress"]'),
        _policy(types='toset(["Egress"])'),
        _policy(types='(true) ? ["Egress"] : ["Ingress"]'),
        _policy().replace("kubernetes_network_policy_v1", "kubernetes_network_policy"),
        _manifest(),
        _manifest(types=""),
        _manifest(types='policyTypes = tolist(["Egress"])'),
        _manifest(selector="podSelector = { matchLabels = {} }"),
        _manifest("[{ ports = [{ port = 443 }] }]"),
        _manifest("[{}]"),
        _manifest("[{ to = [], ports = [{ port = 443 }] }]"),
        _manifest("[{ to = false ? [{ podSelector = {} }] : [] }]"),
        _manifest("local.rules") + _locals(f"rules = [{_RULE_HTTPS}]"),
        _manifest("concat(local.rules, [local.internet])")
        + _locals(f"rules = [{_RULE_DNS}]\n internet = {_RULE_HTTPS}"),
        _manifest(f"var.online ? [{_RULE_HTTPS}] : []"),
        _manifest("[for range in var.ranges : { to = [{ ipBlock = { cidr = range } }] }]"),
        _manifest("[{ to = [for range in var.ranges : { ipBlock = { cidr = range } }] }]"),
        _policy(
            f'egress {{\n {_IP} {_DNS} dynamic "ports" {{\n for_each = ["53", "443"]\n content {{\n port = ports.value\n }}\n }}\n }}\n'
        ),
        _policy(
            f'egress {{\n {_IP} dynamic "ports" {{\n for_each = toset(local.outbound)\n content {{\n port = ports.value\n }}\n }}\n }}\n'
        )
        + _locals('outbound = ["443"]'),
        _policy(
            f'egress {{\n {_IP} dynamic "ports" {{\n for_each = false ? ["53"] : []\n content {{\n port = ports.value\n }}\n }}\n }}\n'
        ),
        _policy(_EGRESS.replace('"443"', "var.port")),
        _policy(selector="pod_selector {\n match_labels = null\n }"),
        _manifest(selector="podSelector = { matchExpressions = [] }"),
        _manifest(f"[{_RULE_HTTPS.replace('port = 443', 'port = 53 }, { port = 443')}]"),
        _manifest(f"flatten([[{_RULE_HTTPS}], tolist([{_RULE_DNS}])])"),
        _manifest("[local.internet]").replace("spec = {", "spec = local.spec\n unused = {")
        + _locals(f"internet = {_RULE_HTTPS}\n spec = {{ podSelector = {{}}, egress = [local.internet] }}"),
        'resource "kubernetes_manifest" "defaults" {\n manifest = local.policy\n}\n'
        + _locals(
            f'policy = {{ kind = "NetworkPolicy", metadata = local.meta, spec = {{ podSelector = {{}}, egress = [{_RULE_HTTPS}] }} }}\n meta = {{ name = "defaults", namespace = "shop" }}'
        ),
    ]:
        with subtests.test(policy=policy):
            assert len(_messages(policy + _TWO)) == 1


def test_accepts_narrow_or_unknown_rules(subtests: pytest.Subtests) -> None:
    for policy in [
        _policy(_CLUSTER_DNS),
        _policy(""),
        _policy(f"egress {{\n {_IP} {_DNS} }}\n"),
        _policy("egress {\n to {\n pod_selector {}\n }\n }\n"),
        _policy(types='["Ingress"]'),
        _policy(types='false ? ["Egress"] : ["Ingress"]'),
        _policy(extra="count = local.zero") + _locals("zero = 0"),
        _policy(extra="count = false ? 1 : 0"),
        _policy(extra="count = local.enabled ? 1 : 0") + _locals("enabled = false"),
        _policy(extra="for_each = toset([])"),
        _policy(extra='for_each = toset(false ? ["external"] : [])'),
        _policy(selector='pod_selector {\n match_labels = { app = "api" }\n }'),
        _policy(selector="pod_selector {\n match_labels = local.labels\n }"),
        _policy(selector='pod_selector {\n match_expressions {\n key = "app"\n operator = "Exists"\n }\n }'),
        _policy(selector='pod_selector {\n dynamic "match_expressions" {\n for_each = []\n content {}\n }\n }'),
        _policy(selector=""),
        _policy(namespace='"billing"'),
        _policy(namespace="each.value"),
        _policy(extra="provider = kubernetes.other"),
        _manifest(f"[{_RULE_DNS}]"),
        _policy(_EGRESS.replace('"443"', "local.dns")) + _locals("dns = 53"),
        _policy(_EGRESS.replace('"443"', '"dns"')),
        _policy(_EGRESS.replace('"443"', '"dns-tcp"')),
        _policy(_EGRESS.replace('"443"', '"53"\n end_port = 53')),
        _policy(_EGRESS.replace('"443"', '"53"\n end_port = null')),
        _policy(
            f'egress {{\n {_IP} dynamic "ports" {{\n for_each = toset(["53"])\n content {{\n port = ports.value\n }}\n }}\n }}\n'
        ),
        _policy(
            f'egress {{\n {_IP} dynamic "ports" {{\n for_each = {{ tcp = 53, udp = 53 }}\n content {{\n port = ports.value\n }}\n }}\n }}\n'
        ),
        _policy(
            f'egress {{\n {_IP} dynamic "ports" {{\n for_each = [{{ port = 53 }}]\n iterator = dns\n content {{\n port = dns.value.port\n }}\n }}\n }}\n'
        ),
        _policy(
            f'egress {{\n {_IP} dynamic "ports" {{\n for_each = toset(["53"])\n content {{\n port = ports.key\n }}\n }}\n }}\n'
        ),
        _policy(f'dynamic "egress" {{\n for_each = []\n content {{\n {_IP} }}\n }}\n'),
        _policy(f'dynamic "egress" {{\n for_each = false ? [1] : []\n content {{\n {_IP} }}\n }}\n'),
        _policy(namespace="each.key"),
        _policy(namespace="var.names[count.index]"),
        _manifest(f"[{_RULE_HTTPS.replace('443', '53')}]"),
        _manifest(f"[{_RULE_HTTPS.replace('443', '53, endPort = null')}]"),
        _manifest(f"[{_RULE_HTTPS.replace('[{ port = 443 }]', 'local.network.dns')}]")
        + _locals("network = { dns = [{ port = 53 }] }"),
        _manifest(f"[{_RULE_HTTPS.replace('[{ port = 443 }]', 'var.ports')}]"),
        _manifest(namespace='"billing"'),
        _manifest("[]"),
        _manifest(f"false ? [{_RULE_HTTPS}] : []"),
        _manifest(extra="count = 0"),
        _manifest("var.rules"),
        _manifest("local.rules") + _locals("rules = concat(local.rules, [])"),
        _manifest("[{ to = var.peers }]"),
        _manifest("[{ to = [{ podSelector = {} }] }]"),
        _manifest(types='policyTypes = ["Ingress"]'),
        _manifest(selector='podSelector = { matchLabels = { app = "api" } }'),
        _manifest(selector="podSelector = each.value"),
        _manifest().replace('"NetworkPolicy"', "var.kind"),
        _manifest().replace('kind = "NetworkPolicy"', 'kind = "Other"'),
        _manifest().replace('kind = "NetworkPolicy"', 'apiVersion = "example.com/v1"\n kind = "NetworkPolicy"'),
        'resource "kubernetes_manifest" "defaults" {\n manifest = yamldecode(file("egress.yaml"))\n}\n',
    ]:
        with subtests.test(policy=policy):
            assert _messages(policy + _TWO) == []


def test_needs_two_workloads_in_the_namespace(subtests: pytest.Subtests) -> None:
    for case, workloads in [
        ("none", ""),
        ("one", _workload("api")),
        ("other-namespace", _workload("api") + _workload("cleanup", namespace='"billing"')),
        ("other-cluster", _workload("api") + _workload("cleanup", extra="provider = kubernetes.other")),
        (
            "host-network",
            _workload("api") + _workload("cleanup", spec="template {\n spec {\n host_network = true\n }\n }"),
        ),
        (
            "host-network-local",
            _workload("api")
            + _workload("cleanup", spec="template {\n spec {\n host_network = local.host\n }\n }")
            + _locals("host = true"),
        ),
        ("count-zero", _workload("api") + _workload("cleanup", extra="count = 0")),
        ("conditional-count-zero", _workload("api") + _workload("cleanup", extra="count = false ? 1 : 0")),
        ("no-instances", _workload("api") + _workload("cleanup", extra="for_each = {}")),
        ("replicas", _workload("api", extra="count = 3")),
        ("unknown-instances", _workload("api", extra="for_each = var.names")),
        ("one-instance", _workload("api", extra='for_each = toset(["api"])')),
        (
            "host-network-manifest",
            _workload("api")
            + _job('spec = { jobTemplate = { spec = { template = { spec = { "hostNetwork" = true } } } } }'),
        ),
        ("service-manifest", _workload("api") + _job().replace("CronJob", "Service")),
        ("service", _workload("api") + _workload("web", "kubernetes_service_v1")),
        ("release", _workload("api") + 'resource "helm_release" "crds" {\n name = "crds"\n namespace = "shop"\n}\n'),
        ("data", _workload("api") + _workload("cleanup").replace('resource "', 'data "', 1)),
    ]:
        with subtests.test(case):
            assert _messages(_policy() + workloads) == []


def test_follows_the_name_of_the_namespace(subtests: pytest.Subtests) -> None:
    for declared, policy, workload in [
        (_NAMESPACE, _NAMESPACE_NAME, '"shop"'),
        (_NAMESPACE, _NAMESPACE_NAME, _NAMESPACE_NAME),
        (_NAMESPACE.replace('"shop"\n', "local.shop\n") + _locals('shop = "shop"'), _NAMESPACE_NAME, "local.shop"),
        (
            _NAMESPACE.replace(" metadata", " count = 1\n metadata", 1),
            _NAMESPACE_NAME.replace("shop.", "shop[0]."),
            '"shop"',
        ),
        ("", "var.namespace", "var.namespace"),
        (_locals('shop = "shop"'), '"${local.shop}"', '"shop"'),
        (_locals('stage = "dev"'), '"${local.stage}-shop"', '"dev-shop"'),
        (_NAMESPACE, "kubernetes_namespace_v1.shop.id", '"shop"'),
        (_NAMESPACE, "kubernetes_namespace_v1.shop.metadata.0.name", '"shop"'),
        (_NAMESPACE.replace("name =", "generate_name ="), _NAMESPACE_NAME, _NAMESPACE_NAME),
        ("", "null", '"default"'),
        (
            'resource "helm_release" "shop" {\n name = "shop"\n namespace = "shop"\n create_namespace = true\n}\n',
            "helm_release.shop.namespace",
            '"shop"',
        ),
    ]:
        with subtests.test(declared=declared, policy=policy, workload=workload):
            workloads = _workload("api", namespace=workload) + _workload("cleanup", namespace=workload)
            assert len(_messages(declared + _policy(namespace=policy) + workloads)) == 1


def test_the_command_reads_workloads_from_other_files(tmp_path: Path) -> None:
    (tmp_path / "network.tf").write_text(_policy(), encoding="utf-8")
    (tmp_path / "workloads.tf").write_text(_TWO, encoding="utf-8")
    codes = [found.code for found in analyze([NoNamespaceWideExternalEgress.id], sorted(tmp_path.iterdir()))]
    assert codes == ["SARJ294"]


def test_finds_manifest_egress_defined_in_another_file() -> None:
    path = Path("network.tf")
    sources = {
        path: 'resource "kubernetes_manifest" "policy" {\n manifest = local.policy\n}\n',
        Path("policies.tf"): _locals(
            'policy = { apiVersion = "networking.k8s.io/v1", kind = "NetworkPolicy", '
            'metadata = { name = "default", namespace = "shop" }, '
            f"spec = {{ podSelector = {{}}, egress = [{_RULE_HTTPS}] }} }}"
        ),
        Path("workloads.tf"): _TWO,
    }
    assert len(NoNamespaceWideExternalEgress(session=TerraformSession(sources)).check(path, sources[path])) == 1


def test_keeps_instances_of_a_namespace_apart() -> None:
    namespaces = _NAMESPACE.replace(" metadata", ' for_each = toset(["a", "b"])\n metadata', 1)
    name = 'kubernetes_namespace_v1.shop["KEY"].metadata[0].name'
    workloads = _workload("api", namespace=name.replace("KEY", "a")) + _workload(
        "job", namespace=name.replace("KEY", "b")
    )
    assert _messages(namespaces + _policy(namespace=name.replace("KEY", "a")) + workloads) == []


def test_reads_workloads_from_other_files_and_manifests() -> None:
    policy = Path("module/network.tf")
    sources = {policy: _policy(), Path("module/jobs.tf"): _job(), Path("module/api.tf"): _workload("api")}
    [found] = NoNamespaceWideExternalEgress(session=TerraformSession(sources)).check(policy, sources[policy])
    assert "kubernetes_manifest.backup, kubernetes_deployment_v1.api;" in found.message
    sources[Path("module/api_override.tf")] = ""
    assert NoNamespaceWideExternalEgress(session=TerraformSession(sources)).check(policy, sources[policy]) == []


def test_counts_every_kind_of_workload(subtests: pytest.Subtests) -> None:
    for kind in [
        "kubernetes_daemon_set_v1",
        "kubernetes_daemonset",
        "kubernetes_job",
        "kubernetes_job_v1",
        "kubernetes_pod_v1",
        "kubernetes_replication_controller_v1",
        "kubernetes_stateful_set",
        "kubernetes_stateful_set_v1",
    ]:
        with subtests.test(kind=kind):
            assert len(_messages(_policy() + _workload("api") + _workload("other", kind))) == 1


@pytest.mark.parametrize("instances", ['toset(["api", "worker"])', "{ api = 1, worker = 2 }", "local.names"])
def test_counts_the_entries_of_one_resource(instances: str) -> None:
    source = _policy() + _workload("shop", extra=f"for_each = {instances}") + _locals('names = toset(["a", "b"])')
    assert len(_messages(source)) == 1


def test_counts_a_workload_that_turns_the_host_network_off() -> None:
    workload = _workload("job", spec="template {\n spec {\n host_network = false\n }\n }")
    assert len(_messages(_policy() + _workload("api") + workload)) == 1


def test_does_not_treat_a_template_label_as_host_network() -> None:
    workload = _workload("job", spec="template {\n metadata {\n labels = { host_network = true }\n }\n }")
    assert len(_messages(_policy() + _workload("api") + workload)) == 1


def test_skips_a_namespace_that_differs_per_instance(subtests: pytest.Subtests) -> None:
    for namespace in ["each.value", '"${each.key}-shop"', '"${each . key}-shop"', "var.names[count.index]"]:
        with subtests.test(namespace=namespace):
            workloads = _workload("api", namespace=namespace) + _workload("cleanup", namespace=namespace)
            assert _messages(_policy(namespace=namespace) + workloads) == []


@pytest.mark.parametrize("function", ["concat", "distinct", "tolist"])
def test_reads_rules_through_a_list_function(function: str) -> None:
    assert len(_messages(_manifest(f"{function}([{_RULE_HTTPS}])") + _TWO)) == 1


def test_reports_each_rule_where_it_is_written() -> None:
    assert len(_messages(_policy(_EGRESS + _CLUSTER_DNS + _EGRESS) + _TWO)) == 2
