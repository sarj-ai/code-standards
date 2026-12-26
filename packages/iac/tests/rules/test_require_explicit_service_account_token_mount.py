from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rule_base import DefaultLevel, Rule
from sarj_iac_lint.rules.require_explicit_service_account_token_mount import RequireExplicitServiceAccountTokenMount


_MAIN = Path("main.tf")
_MAIN_JSON = Path("main.tf.json")
_TEMPLATE_SPEC = 'spec {\n    template {\n      spec {\n        service_account_name = "app"\n      }\n    }\n  }'


@pytest.fixture
def token_mount_rule() -> Rule:
    return RequireExplicitServiceAccountTokenMount()


def test_documented_examples() -> None:
    verify_native_rule(RequireExplicitServiceAccountTokenMount, analyze)


@pytest.mark.parametrize(
    "kind",
    [
        "kubernetes_service_account",
        "kubernetes_service_account_v1",
        "kubernetes_default_service_account",
        "kubernetes_default_service_account_v1",
    ],
)
def test_warns_when_service_account_omits_automount(token_mount_rule: Rule, kind: str) -> None:
    source = f'resource "{kind}" "app" {{\n  metadata {{\n    name = "app"\n  }}\n}}\n'
    (finding,) = token_mount_rule.check(_MAIN, source)
    assert (finding.line, finding.col, finding.code) == (1, 1, "SARJ288")
    assert finding.severity is DefaultLevel.WARNING
    assert f"{kind}.app omits automount_service_account_token" in finding.message


@pytest.mark.parametrize(
    ("kind", "body"),
    [
        ("kubernetes_pod_v1", 'spec {\n    service_account_name = "app"\n  }'),
        ("kubernetes_deployment_v1", _TEMPLATE_SPEC),
        ("kubernetes_stateful_set_v1", _TEMPLATE_SPEC),
        ("kubernetes_daemon_set_v1", _TEMPLATE_SPEC),
        ("kubernetes_daemonset", _TEMPLATE_SPEC),
        ("kubernetes_job_v1", _TEMPLATE_SPEC),
        (
            "kubernetes_cron_job_v1",
            (
                "spec {\n    job_template {\n      spec {\n        template {\n"
                '          spec {\n            service_account_name = "app"\n          }\n'
                "        }\n      }\n    }\n  }"
            ),
        ),
    ],
)
def test_warns_when_typed_workload_omits_automount(token_mount_rule: Rule, kind: str, body: str) -> None:
    source = f'resource "{kind}" "app" {{\n  metadata {{\n    name = "app"\n  }}\n  {body}\n}}\n'
    (finding,) = token_mount_rule.check(_MAIN, source)
    assert (finding.line, finding.col, finding.code) == (1, 1, "SARJ288")
    assert finding.severity is DefaultLevel.WARNING


@pytest.mark.parametrize(
    "value",
    ["false", "true", "var.mount_token", "local.mount_token"],
)
def test_accepts_explicit_automount_values(token_mount_rule: Rule, value: str) -> None:
    sa_source = (
        'resource "kubernetes_service_account_v1" "app" {\n'
        '  metadata {\n    name = "app"\n  }\n'
        f"  automount_service_account_token = {value}\n"
        "}\n"
    )
    dep_source = (
        'resource "kubernetes_deployment_v1" "app" {\n'
        '  metadata {\n    name = "app"\n  }\n'
        "  spec {\n    template {\n      spec {\n"
        f"        automount_service_account_token = {value}\n"
        "      }\n    }\n  }\n}\n"
    )
    assert token_mount_rule.check(_MAIN, sa_source) == []
    assert token_mount_rule.check(_MAIN, dep_source) == []


def test_warns_on_null_parenthesized_null_and_commented_automount(token_mount_rule: Rule) -> None:
    null_sa = (
        'resource "kubernetes_service_account_v1" "app" {\n'
        '  metadata {\n    name = "app"\n  }\n'
        "  automount_service_account_token = null\n"
        "}\n"
    )
    paren_null_dep = (
        'resource "kubernetes_deployment_v1" "app" {\n'
        "  spec {\n    template {\n      spec {\n"
        "        automount_service_account_token = (null)\n"
        "      }\n    }\n  }\n}\n"
    )
    commented_sa = (
        'resource "kubernetes_service_account_v1" "app" {\n'
        '  metadata {\n    name = "app"\n  }\n'
        "  # automount_service_account_token = false\n"
        "}\n"
    )
    assert len(token_mount_rule.check(_MAIN, null_sa)) == 1
    assert len(token_mount_rule.check(_MAIN, paren_null_dep)) == 1
    assert len(token_mount_rule.check(_MAIN, commented_sa)) == 1


def test_typed_workload_missing_or_empty_pod_spec(token_mount_rule: Rule) -> None:
    missing_inner = (
        'resource "kubernetes_deployment_v1" "app" {\n  spec {\n    template {\n      metadata {}\n    }\n  }\n}\n'
    )
    empty_inner = (
        'resource "kubernetes_deployment_v1" "app" {\n  spec {\n    template {\n      spec {}\n    }\n  }\n}\n'
    )
    assert token_mount_rule.check(_MAIN, missing_inner) == []
    assert len(token_mount_rule.check(_MAIN, empty_inner)) == 1


def test_warns_when_automount_appears_only_in_wrong_place(token_mount_rule: Rule) -> None:
    dep_source = (
        'resource "kubernetes_deployment_v1" "app" {\n'
        '  metadata {\n    name = "app"\n'
        '    annotations = { automount_service_account_token = "false" }\n  }\n'
        "  spec {\n    template {\n      spec {\n"
        '        container {\n          name = "automount_service_account_token"\n        }\n'
        "      }\n    }\n  }\n}\n"
    )
    manifest_sa = (
        'resource "kubernetes_manifest" "sa" {\n'
        "  manifest = {\n"
        '    apiVersion = "v1"\n'
        '    kind       = "ServiceAccount"\n'
        '    metadata   = { name = "sa", annotations = { automountServiceAccountToken = "false" } }\n'
        "  }\n}\n"
    )
    assert len(token_mount_rule.check(_MAIN, dep_source)) == 1
    assert len(token_mount_rule.check(_MAIN, manifest_sa)) == 1


@pytest.mark.parametrize(
    ("api", "kind", "spec_body"),
    [
        ("v1", "ServiceAccount", ""),
        ("v1", "Pod", 'spec = { serviceAccountName = "app" }'),
        ("apps/v1", "Deployment", 'spec = { template = { spec = { serviceAccountName = "app" } } }'),
        ("apps/v1", "StatefulSet", 'spec = { template = { spec = { serviceAccountName = "app" } } }'),
        ("batch/v1", "Job", 'spec = { template = { spec = { serviceAccountName = "app" } } }'),
        (
            "batch/v1",
            "CronJob",
            'spec = { jobTemplate = { spec = { template = { spec = { serviceAccountName = "app" } } } } }',
        ),
    ],
)
def test_warns_on_kubernetes_manifest_omitting_automount(
    token_mount_rule: Rule, api: str, kind: str, spec_body: str
) -> None:
    source = (
        'resource "kubernetes_manifest" "app" {\n'
        "  manifest = {\n"
        f'    apiVersion = "{api}"\n'
        f'    kind       = "{kind}"\n'
        '    metadata   = { name = "app" }\n'
        f"    {spec_body}\n"
        "  }\n}\n"
    )
    (finding,) = token_mount_rule.check(_MAIN, source)
    assert finding.code == "SARJ288"
    assert "automountServiceAccountToken" in finding.message


def test_manifest_null_explicit_and_local_api_kind(token_mount_rule: Rule) -> None:
    null_manifest = (
        'resource "kubernetes_manifest" "app" {\n'
        "  manifest = {\n"
        '    apiVersion = "v1"\n'
        '    kind       = "Pod"\n'
        "    spec       = { automountServiceAccountToken = (null) }\n"
        "  }\n}\n"
    )
    explicit_sa = (
        'resource "kubernetes_manifest" "sa" {\n'
        "  manifest = {\n"
        '    apiVersion                   = "v1"\n'
        '    kind                         = "ServiceAccount"\n'
        '    metadata                     = { name = "sa" }\n'
        "    automountServiceAccountToken = false\n"
        "  }\n}\n"
    )
    local_api_kind = (
        'locals {\n  api = "apps/v1"\n  kind = "Deployment"\n}\n'
        'resource "kubernetes_manifest" "app" {\n'
        "  manifest = {\n"
        "    apiVersion = local.api\n"
        "    kind       = local.kind\n"
        '    spec       = { template = { spec = { serviceAccountName = "app" } } }\n'
        "  }\n}\n"
    )
    assert len(token_mount_rule.check(_MAIN, null_manifest)) == 1
    assert token_mount_rule.check(_MAIN, explicit_sa) == []
    assert len(token_mount_rule.check(_MAIN, local_api_kind)) == 1


def test_manifest_resolves_locals_merge_precedence_and_guards_cycles(token_mount_rule: Rule) -> None:
    null_overrides_false = (
        "locals {\n"
        '  base = { template = { spec = { automountServiceAccountToken = false, restartPolicy = "Never" } } }\n'
        "  over = { template = { spec = { automountServiceAccountToken = null } } }\n"
        "}\n"
        'resource "kubernetes_manifest" "grant" {\n'
        "  manifest = {\n"
        '    apiVersion = "batch/v1"\n'
        '    kind       = "Job"\n'
        "    spec       = merge(local.base, local.over)\n"
        "  }\n}\n"
    )
    false_overrides_null = (
        "locals {\n"
        "  nested = merge({ automountServiceAccountToken = null }, { automountServiceAccountToken = false })\n"
        "}\n"
        'resource "kubernetes_manifest" "pod" {\n'
        "  manifest = {\n"
        '    apiVersion = "v1"\n'
        '    kind       = "Pod"\n'
        "    spec       = local.nested\n"
        "  }\n}\n"
    )
    cyclic = (
        "locals {\n"
        "  a = merge(local.b, { x = 1 })\n"
        "  b = merge(local.a, { y = 2 })\n"
        "}\n"
        'resource "kubernetes_manifest" "loop" {\n'
        "  manifest = {\n"
        '    apiVersion = "apps/v1"\n'
        '    kind       = "Deployment"\n'
        "    spec       = local.a\n"
        "  }\n}\n"
    )
    empty_merge = (
        'resource "kubernetes_manifest" "empty" {\n'
        "  manifest = {\n"
        '    apiVersion = "v1"\n'
        '    kind       = "Pod"\n'
        "    spec       = merge()\n"
        "  }\n}\n"
    )
    assert len(token_mount_rule.check(_MAIN, null_overrides_false)) == 1
    assert token_mount_rule.check(_MAIN, false_overrides_null) == []
    assert token_mount_rule.check(_MAIN, cyclic) == []
    assert token_mount_rule.check(_MAIN, empty_merge) == []


def test_ignores_data_sources_other_api_groups_dynamic_manifests_and_broken_source(
    token_mount_rule: Rule,
) -> None:
    source = (
        'data "kubernetes_service_account_v1" "existing" {\n'
        '  metadata {\n    name = "existing"\n  }\n}\n'
        'resource "kubernetes_manifest" "custom_job" {\n'
        "  manifest = {\n"
        '    apiVersion = "custom.example.com/v1"\n'
        '    kind       = "Job"\n'
        '    spec       = { template = { spec = { serviceAccountName = "x" } } }\n'
        "  }\n}\n"
        'resource "kubernetes_manifest" "from_yaml" {\n'
        "  manifest = yamldecode(var.manifest_yaml)\n"
        "}\n"
        'resource "kubernetes_manifest" "no_manifest_attr" {}\n'
        'resource "kubernetes_manifest" "merged_var" {\n'
        "  manifest = {\n"
        '    apiVersion = "apps/v1"\n'
        '    kind       = "Deployment"\n'
        "    spec       = merge(var.base_spec, { replicas = 1 })\n"
        "  }\n}\n"
        'resource "kubernetes_config_map_v1" "cfg" {\n'
        '  metadata {\n    name = "cfg"\n  }\n}\n'
    )
    assert token_mount_rule.check(_MAIN, source) == []
    assert token_mount_rule.check(_MAIN, 'resource "kubernetes_service_account_v1" "broken" {') == []


def test_checks_terraform_json_service_accounts_workloads_and_manifests(token_mount_rule: Rule) -> None:
    missing_sa = '{"resource": {"kubernetes_service_account_v1": {"app": {"metadata": [{"name": "app"}]}}}}'
    present_sa = (
        '{"resource": {"kubernetes_service_account_v1": {"app": '
        '{"metadata": [{"name": "app"}], "automount_service_account_token": false}}}}'
    )
    missing_dep = (
        '{"resource": {"kubernetes_deployment_v1": {"app": '
        '{"spec": [{"template": [{"spec": [{"service_account_name": "app"}]}]}]}}}}'
    )
    null_cron = (
        '{"resource": {"kubernetes_cron_job_v1": {"app": '
        '{"spec": {"job_template": {"spec": {"template": {"spec": {"automount_service_account_token": null}}}}}}}}}'
    )
    missing_manifest = (
        '{"resource": {"kubernetes_manifest": {"app": {"manifest": '
        '{"apiVersion": "apps/v1", "kind": "Deployment", '
        '"spec": {"template": {"spec": {"serviceAccountName": "app"}}}}}}}}'
    )
    assert len(token_mount_rule.check(_MAIN_JSON, missing_sa)) == 1
    assert token_mount_rule.check(_MAIN_JSON, present_sa) == []
    assert len(token_mount_rule.check(_MAIN_JSON, missing_dep)) == 1
    assert len(token_mount_rule.check(_MAIN_JSON, null_cron)) == 1
    assert len(token_mount_rule.check(_MAIN_JSON, missing_manifest)) == 1


def test_override_files_escapes_and_boundary_kinds(token_mount_rule: Rule) -> None:
    override_source = 'resource "kubernetes_service_account_v1" "app" {\n  metadata {\n    name = "app"\n  }\n}\n'
    escaped_hcl = 'resource "\\u006bubernetes_service_account_v1" "app" {\n  metadata {\n    name = "app"\n  }\n}\n'
    escaped_json = '{"resource": {"\\u006bubernetes_service_account_v1": {"app": {"metadata": [{"name": "app"}]}}}}'
    typed_rc = f'resource "kubernetes_replication_controller_v1" "app" {{\n  {_TEMPLATE_SPEC}\n}}\n'
    ext_ds = (
        'resource "kubernetes_manifest" "ds" {\n  manifest = {\n'
        '    apiVersion = "extensions/v1beta1"\n    kind = "DaemonSet"\n'
        '    spec = { template = { spec = { serviceAccountName = "app" } } }\n  }\n}\n'
    )
    non_v1_pod = (
        'resource "kubernetes_manifest" "p" {\n  manifest = {\n'
        '    apiVersion = "v2"\n    kind = "Pod"\n    spec = { serviceAccountName = "app" }\n  }\n}\n'
    )
    no_spec_manifest = (
        'resource "kubernetes_manifest" "p" {\n  manifest = {\n'
        '    apiVersion = "v1"\n    kind = "Pod"\n    metadata = { name = "app" }\n  }\n}\n'
    )
    assert token_mount_rule.check(Path("main_override.tf"), override_source) == []
    assert len(token_mount_rule.check(_MAIN, escaped_hcl)) == 1
    assert len(token_mount_rule.check(_MAIN_JSON, escaped_json)) == 1
    assert len(token_mount_rule.check(_MAIN, typed_rc)) == 1
    assert len(token_mount_rule.check(_MAIN, ext_ds)) == 1
    assert token_mount_rule.check(_MAIN, non_v1_pod) == []
    assert token_mount_rule.check(_MAIN, no_spec_manifest) == []


@pytest.mark.parametrize(
    "pod_spec",
    [
        '{ "${local.token}" = false }',
        'merge({ restartPolicy = "Never" }, { "${local.token}" = false })',
        "{ (local.token) = true }",
        '{ "automountServiceAccountToken" = false }',
    ],
)
def test_skips_explicit_and_unresolved_token_keys(token_mount_rule: Rule, pod_spec: str) -> None:
    source = (
        'locals { token = "automountServiceAccountToken" }\n'
        'resource "kubernetes_manifest" "pod" {\n'
        "  manifest = {\n"
        '    apiVersion = "v1"\n'
        '    kind = "Pod"\n'
        f"    spec = {pod_spec}\n"
        "  }\n}\n"
    )
    assert token_mount_rule.check(_MAIN, source) == []


@pytest.mark.parametrize(
    "key",
    [
        "${local.token}",
        "automount${local.suffix}",
        "%{if true}automountServiceAccountToken%{endif}",
    ],
)
def test_skips_json_template_keys_that_can_set_automount(token_mount_rule: Rule, key: str) -> None:
    source = (
        '{"locals":{"token":"automountServiceAccountToken","suffix":"ServiceAccountToken"},'
        '"resource":{"kubernetes_manifest":{"test":{"manifest":{'
        '"apiVersion":"v1","kind":"ServiceAccount","metadata":{"name":"test"},'
        f'"{key}":false'
        "}}}}}"
    )
    assert token_mount_rule.check(_MAIN_JSON, source) == []
