from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rule_base import DefaultLevel
from sarj_iac_lint.rules.no_coupled_bool_payload_variables import NoCoupledBoolPayloadVariables


def test_documented_examples() -> None:
    verify_native_rule(NoCoupledBoolPayloadVariables, analyze)


@pytest.mark.parametrize(
    ("variables_tf", "main_tf", "expected"),
    [
        pytest.param(
            (
                'variable "public_access_enabled" {\n  type = bool\n  default = false\n}\n'
                'variable "authorized_networks" {\n  type = list(string)\n  default = []\n}\n'
            ),
            (
                'resource "example_db" "main" {\n'
                "  for_each = var.public_access_enabled ? toset(var.authorized_networks) : toset([])\n}\n"
            ),
            1,
            id="single-resource-ternary-for-each",
        ),
        pytest.param(
            (
                'variable "tls_enabled" {\n  type = bool\n  default = false\n}\n'
                'variable "tls_ca_pem" {\n  type = string\n  default = ""\n}\n'
            ),
            (
                'resource "example_core" "always" {}\n'
                'resource "example_secret" "tls_ca" {\n'
                "  count = var.tls_enabled ? 1 : 0\n"
                "  data  = var.tls_ca_pem\n}\n"
            ),
            1,
            id="sibling-count-gated-resource",
        ),
        pytest.param(
            (
                'variable "use_cluster" {\n  type = bool\n  default = false\n}\n'
                'variable "cluster_ip" {\n  type = string\n  default = ""\n}\n'
                'variable "revision" {\n  type = string\n  default = ""\n}\n'
            ),
            (
                "locals {\n  cfg = {\n"
                '    endpoint = var.use_cluster ? "https://${var.cluster_ip}" : "https://fallback"\n'
                "    revision = var.revision\n"
                "  }\n}\n"
            ),
            1,
            id="ternary-with-template-payload",
        ),
        pytest.param(
            (
                'variable "use_cluster" {\n  type = bool\n  default = false\n}\n'
                'variable "revision" {\n  type = string\n  default = ""\n}\n'
            ),
            (
                "locals {\n  cfg = {\n"
                '    endpoint = var.use_cluster ? "https://a" : "https://b"\n'
                "    revision = var.revision\n"
                "  }\n}\n"
            ),
            0,
            id="unrelated-optional-payload",
        ),
        pytest.param(
            (
                'variable "enabled" {\n  type = bool\n  default = false\n}\n'
                'variable "labels" {\n  type = map(string)\n  default = {}\n}\n'
            ),
            'resource "example_service" "app" {\n  count  = var.enabled ? 1 : 0\n  labels = var.labels\n}\n',
            0,
            id="whole-module-enabled-single-resource",
        ),
        pytest.param(
            (
                'variable "backup_enabled" {\n  type = bool\n  default = false\n}\n'
                'variable "labels" {\n  type = map(string)\n  default = {}\n}\n'
            ),
            (
                'resource "example_service" "primary" {\n  labels = var.labels\n}\n'
                'resource "example_backup" "extra" {\n'
                "  count  = var.backup_enabled ? 1 : 0\n"
                "  labels = var.labels\n}\n"
            ),
            0,
            id="payload-shared-with-ungated-resource",
        ),
        pytest.param(
            'variable "backup" {\n  type = object({ bucket = string })\n  default = null\n}\n',
            (
                'resource "example_backup" "extra" {\n'
                "  count  = var.backup != null ? 1 : 0\n"
                "  bucket = var.backup.bucket\n}\n"
            ),
            0,
            id="nullable-object-pattern",
        ),
        pytest.param(
            (
                'variable "tls_enabled" {\n  type = bool\n  default = false\n}\n'
                'variable "tls_ca_pem" {\n  type = string\n  default = ""\n}\n'
            ),
            (
                'resource "example_service" "app" {\n'
                '  dynamic "env" {\n'
                "    for_each = var.tls_enabled ? [1] : []\n"
                "    content {\n"
                '      name  = "TLS_CA_PEM"\n'
                "      value = var.tls_ca_pem\n"
                "    }\n"
                "  }\n"
                "}\n"
            ),
            1,
            id="dynamic-block-gates-optional-payload",
        ),
        pytest.param(
            (
                'variable "tls_enabled" {\n  type = bool\n  default = false\n}\n'
                'variable "tls_ca_pem" {\n  type = string\n  default = ""\n}\n'
            ),
            (
                'resource "example_service" "app" {\n'
                "  fallback_ca = var.tls_ca_pem\n"
                '  dynamic "env" {\n'
                "    for_each = var.tls_enabled ? [1] : []\n"
                "    content {\n"
                '      name  = "TLS_CA_PEM"\n'
                "      value = var.tls_ca_pem\n"
                "    }\n"
                "  }\n"
                "}\n"
            ),
            0,
            id="dynamic-block-payload-also-read-outside",
        ),
        pytest.param(
            (
                'variable "db_enabled" {\n  type = bool\n  default = false\n}\n'
                'variable "sql_conn" {\n  type = string\n  default = ""\n}\n'
            ),
            (
                "locals {\n"
                "  db_env = {\n"
                "    CONN = var.sql_conn\n"
                "  }\n"
                "}\n"
                'resource "example_service" "app" {\n'
                '  dynamic "env" {\n'
                "    for_each = var.db_enabled ? local.db_env : {}\n"
                "    content {\n"
                "      name  = env.key\n"
                "      value = env.value\n"
                "    }\n"
                "  }\n"
                "}\n"
            ),
            1,
            id="local-wrapped-payload-in-gated-dynamic-block",
        ),
        pytest.param(
            (
                'variable "db_enabled" {\n  type = bool\n  default = false\n}\n'
                'variable "sql_conn" {\n  type = string\n  default = ""\n}\n'
            ),
            (
                "locals {\n"
                "  db_env = {\n"
                "    CONN = var.sql_conn\n"
                "  }\n"
                "}\n"
                'output "debug_env" {\n'
                "  value = local.db_env\n"
                "}\n"
                'resource "example_service" "app" {\n'
                '  dynamic "env" {\n'
                "    for_each = var.db_enabled ? local.db_env : {}\n"
                "    content {\n"
                "      name  = env.key\n"
                "      value = env.value\n"
                "    }\n"
                "  }\n"
                "}\n"
            ),
            0,
            id="local-wrapped-payload-also-read-unconditionally",
        ),
        pytest.param(
            (
                'variable "db_enabled" {\n  type = bool\n  default = false\n}\n'
                'variable "override_enabled" {\n  type = bool\n  default = false\n}\n'
                'variable "sql_conn" {\n  type = string\n  default = ""\n}\n'
            ),
            (
                "locals {\n"
                "  db_env = { CONN = var.sql_conn, OVERRIDE = var.override_enabled }\n"
                "}\n"
                'resource "example_service" "app" {\n'
                '  dynamic "env" {\n'
                "    for_each = var.db_enabled ? local.db_env : {}\n"
                "    content {\n"
                "      name  = env.key\n"
                "      value = env.value\n"
                "    }\n"
                "  }\n"
                "}\n"
            ),
            0,
            id="local-referencing-another-bool-not-treated-as-plain-wrapper",
        ),
        pytest.param(
            (
                'variable "enabled" {\n  type = bool\n  default = false\n}\n'
                'variable "admins" {\n  type = list(string)\n  default = []\n}\n'
            ),
            (
                'resource "example_core" "main" {\n'
                "  count = var.enabled ? 1 : 0\n"
                "}\n"
                'resource "example_iam" "admins" {\n'
                "  for_each = var.enabled ? toset(var.admins) : toset([])\n"
                "}\n"
            ),
            0,
            id="whole-module-enabled-with-ternary-for-each",
        ),
        pytest.param(
            (
                'variable "enabled" {\n  type = bool\n  default = false\n}\n'
                'variable "window" {\n  type = string\n  default = null\n}\n'
                'variable "target_url" {\n  type = string\n  default = ""\n}\n'
            ),
            (
                "locals {\n"
                "  sub_enabled = var.enabled && var.window != null\n"
                "  schedules   = local.sub_enabled ? { main = var.window } : {}\n"
                "}\n"
                'resource "example_core" "main" {\n'
                "  count = var.enabled ? 1 : 0\n"
                "  url   = var.target_url\n"
                "}\n"
                'resource "example_job" "sched" {\n'
                "  for_each = local.schedules\n"
                "  window   = each.value\n"
                "}\n"
            ),
            0,
            id="whole-module-enabled-with-transitive-local-gates",
        ),
        pytest.param(
            (
                'variable "enabled" {\n  type = bool\n  default = false\n}\n'
                'variable "identities" {\n  type = map(string)\n  default = {}\n}\n'
            ),
            (
                "locals {\n"
                "  active_identities = merge(var.enabled ? var.identities : {}, {})\n"
                "}\n"
                'resource "terraform_data" "gate" {\n'
                "  input = { enabled = var.enabled }\n"
                "  lifecycle {\n"
                "    precondition {\n"
                "      condition     = !var.enabled || length(var.identities) > 0\n"
                '      error_message = "identities required when enabled"\n'
                "    }\n"
                "  }\n"
                "}\n"
                'resource "example_core" "main" {\n'
                "  count = var.enabled ? 1 : 0\n"
                "}\n"
                'resource "example_binding" "id" {\n'
                "  for_each = local.active_identities\n"
                "  member   = each.value\n"
                "}\n"
            ),
            0,
            id="whole-module-enabled-with-guard-only-terraform-data",
        ),
        pytest.param(
            (
                'variable "use_proxy" {\n  type = bool\n  default = false\n}\n'
                'variable "proxy_host" {\n  type = string\n  default = ""\n}\n'
            ),
            'locals {\n  target = "${var.use_proxy ? var.proxy_host : "direct"}"\n}\n',
            1,
            id="template-embedded-ternary",
        ),
        pytest.param(
            (
                'variable "flag" {\n  type = bool\n  default = false\n}\n'
                'variable "payload" {\n  type = string\n  default = ""\n}\n'
            ),
            "locals {\n  note = \"var.flag ? var.payload : ''\"\n}\n",
            0,
            id="quoted-non-template-literal-ignored",
        ),
        pytest.param(
            (
                'variable "flag" {\n  type = (bool)\n  default = false\n}\n'
                'variable "list_payload" {\n  type = list(string)\n  default = [\n  ]\n}\n'
                'variable "map_payload" {\n  type = map(string)\n  default = {\n  }\n}\n'
                'variable "set_payload" {\n  type = set(string)\n  default = toset([])\n}\n'
                'variable "tolist_payload" {\n  type = list(string)\n  default = tolist([])\n}\n'
                'variable "tomap_payload" {\n  type = map(string)\n  default = tomap({})\n}\n'
            ),
            (
                "locals {\n"
                "  a = var.flag ? var.list_payload : []\n"
                "  b = var.flag ? var.map_payload : {}\n"
                "  c = var.flag ? var.set_payload : toset([])\n"
                "  d = var.flag ? var.tolist_payload : tolist([])\n"
                "  e = var.flag ? var.tomap_payload : tomap({})\n"
                "}\n"
            ),
            1,
            id="normalized-empty-defaults-and-parenthesized-bool",
        ),
        pytest.param(
            (
                'variable "flag" {\n  type = bool\n  default = false\n}\n'
                'variable "delimiter" {\n  type = string\n  default = " "\n}\n'
            ),
            'locals {\n  sep = var.flag ? var.delimiter : ","\n}\n',
            0,
            id="whitespace-string-default-not-empty",
        ),
        pytest.param(
            (
                'variable "deploy" {\n  type = bool\n  default = false\n}\n'
                'variable "identity" {\n  type = string\n  default = null\n}\n'
            ),
            (
                'resource "example_core" "always" {}\n'
                'resource "example_binding" "delivery" {\n'
                '  for_each = var.deploy && var.identity != null ? { a = "1" } : {}\n'
                "  member   = var.identity\n"
                "}\n"
            ),
            1,
            id="top-level-conditional-for-each-with-null-check",
        ),
        pytest.param(
            (
                'variable "flag" {\n  type = bool\n  default = false\n}\n'
                'variable "always_items" {\n  type = list(string)\n  default = []\n}\n'
            ),
            (
                'resource "example_core" "always" {}\n'
                'resource "example_item" "merged" {\n'
                '  for_each = setunion(var.flag ? toset(["a"]) : toset([]), toset(var.always_items))\n'
                "}\n"
            ),
            0,
            id="non-conditional-for-each-with-unconditional-payload",
        ),
        pytest.param(
            (
                'variable "flag" {\n  type = bool\n  default = false\n}\n'
                'variable "payload" {\n  type = string\n  default = ""\n}\n'
            ),
            (
                "locals {\n"
                "  cycle_a = local.cycle_b\n"
                "  cycle_b = local.cycle_a\n"
                "  other   = var.payload\n"
                "}\n"
                'resource "example_core" "always" {}\n'
            ),
            0,
            id="cyclic-locals-do-not-recurse-infinitely",
        ),
    ],
)
def test_reports_coupled_bool_and_optional_payload(
    tmp_path: Path, variables_tf: str, main_tf: str, expected: int
) -> None:
    (tmp_path / "variables.tf").write_text(variables_tf)
    (tmp_path / "main.tf").write_text(main_tf)

    findings = analyze([NoCoupledBoolPayloadVariables.id], [tmp_path / "variables.tf"])

    assert len(findings) == expected
    assert all(item.code == "SARJ255" and item.severity is DefaultLevel.WARNING for item in findings)


def test_local_gated_by_different_bool_does_not_flag_outer_bool(tmp_path: Path) -> None:
    (tmp_path / "variables.tf").write_text(
        'variable "db_enabled" {\n  type = bool\n  default = false\n}\n'
        'variable "override_enabled" {\n  type = bool\n  default = false\n}\n'
        'variable "sql_conn" {\n  type = string\n  default = ""\n}\n'
    )
    (tmp_path / "main.tf").write_text(
        "locals {\n"
        "  db_env = var.override_enabled ? { CONN = var.sql_conn } : {}\n"
        "}\n"
        'resource "example_service" "app" {\n'
        '  dynamic "env" {\n'
        "    for_each = var.db_enabled ? local.db_env : {}\n"
        "    content {\n"
        "      name  = env.key\n"
        "      value = env.value\n"
        "    }\n"
        "  }\n"
        "}\n"
    )

    findings = analyze([NoCoupledBoolPayloadVariables.id], [tmp_path / "variables.tf"])

    assert len(findings) == 1
    assert '"override_enabled"' in findings[0].message
    assert '"db_enabled"' not in findings[0].message


def test_suppression_comment_silences_sarj255(tmp_path: Path) -> None:
    (tmp_path / "variables.tf").write_text(
        'variable "tls_enabled" { # sarj-noqa: SARJ255\n  type = bool\n  default = false\n}\n'
        'variable "tls_ca_pem" {\n  type = string\n  default = ""\n}\n'
    )
    (tmp_path / "main.tf").write_text('locals {\n  ca = var.tls_enabled ? var.tls_ca_pem : ""\n}\n')

    findings = analyze([NoCoupledBoolPayloadVariables.id], [tmp_path / "variables.tf"])

    assert findings == []


def test_malformed_hcl_returns_empty_cleanly(tmp_path: Path) -> None:
    bad = tmp_path / "broken.tf"
    source = 'variable "tls_enabled" {\n  type = bool\n  default = false\n'
    bad.write_text(source)

    assert NoCoupledBoolPayloadVariables().check(bad, source) == []


def test_generated_header_and_fixture_directories_excluded(tmp_path: Path) -> None:
    generated = tmp_path / "generated.tf"
    generated.write_text(
        "# Code generated by tool. DO NOT EDIT.\n"
        'variable "flag" {\n  type = bool\n  default = false\n}\n'
        'variable "payload" {\n  type = string\n  default = ""\n}\n'
        'locals {\n  out = var.flag ? var.payload : ""\n}\n'
    )
    fixture_dir = tmp_path / "fixtures"
    fixture_dir.mkdir()
    fixture_file = fixture_dir / "main.tf"
    fixture_file.write_text(
        'variable "flag" {\n  type = bool\n  default = false\n}\n'
        'variable "payload" {\n  type = string\n  default = ""\n}\n'
        'locals {\n  out = var.flag ? var.payload : ""\n}\n'
    )

    assert analyze([NoCoupledBoolPayloadVariables.id], [generated]) == []
    assert analyze([NoCoupledBoolPayloadVariables.id], [fixture_file]) == []


def test_multiple_variable_files_in_same_module_share_cache(tmp_path: Path) -> None:
    a_tf = tmp_path / "a_vars.tf"
    b_tf = tmp_path / "b_vars.tf"
    main_tf = tmp_path / "main.tf"
    a_tf.write_text(
        'variable "tls_enabled" {\n  type = bool\n  default = false\n}\n'
        'variable "tls_ca_pem" {\n  type = string\n  default = ""\n}\n'
    )
    b_tf.write_text(
        'variable "proxy_enabled" {\n  type = bool\n  default = false\n}\n'
        'variable "proxy_host" {\n  type = string\n  default = ""\n}\n'
    )
    main_tf.write_text(
        "locals {\n"
        '  ca    = var.tls_enabled ? var.tls_ca_pem : ""\n'
        '  proxy = var.proxy_enabled ? var.proxy_host : ""\n'
        "}\n"
    )

    findings = analyze([NoCoupledBoolPayloadVariables.id], [a_tf, b_tf, main_tf])

    assert len(findings) == 2
    assert {f.path.name for f in findings} == {"a_vars.tf", "b_vars.tf"}
