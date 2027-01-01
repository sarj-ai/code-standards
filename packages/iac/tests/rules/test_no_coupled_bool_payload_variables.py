from pathlib import Path
import subprocess
import sys
import time

import pytest

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rule_base import DefaultLevel
from sarj_iac_lint.rules.no_coupled_bool_payload_variables import NoCoupledBoolPayloadVariables


def _tf_var(name: str, var_type: str, default: str) -> str:
    return f'variable "{name}" {{\n  type = {var_type}\n  default = {default}\n}}\n'


def _bool_vars(flag: str, payload: str, *, payload_type: str = "string", default: str = '""') -> str:
    return _tf_var(flag, "bool", "false") + _tf_var(payload, payload_type, default)


def _dynamic_env_app(
    for_each: str, *, name: str = '"TLS_CA_PEM"', value: str = "var.tls_ca_pem", extra: str = ""
) -> str:
    return (
        'resource "example_service" "app" {\n'
        f"{extra}"
        '  dynamic "env" {\n'
        f"    for_each = {for_each}\n"
        "    content {\n"
        f"      name  = {name}\n"
        f"      value = {value}\n"
        "    }\n"
        "  }\n"
        "}\n"
    )


_DB_ENV_APP = _dynamic_env_app("var.db_enabled ? local.db_env : {}", name="env.key", value="env.value")
_TLS_VARS = _bool_vars("tls_enabled", "tls_ca_pem")
_DB_VARS = _bool_vars("db_enabled", "sql_conn")
_FLAG_PAYLOAD_VARS = _bool_vars("flag", "payload")
_NAME_PAIR = '  name = var.flag ? null : var.payload\n  name_prefix = var.flag ? "${var.payload}-" : null\n'


@pytest.mark.parametrize(
    ("variables_tf", "main_tf", "expected"),
    [
        pytest.param(
            _bool_vars("public_access_enabled", "authorized_networks", payload_type="list(string)", default="[]"),
            (
                'resource "example_db" "main" {\n'
                "  for_each = var.public_access_enabled ? toset(var.authorized_networks) : toset([])\n}\n"
            ),
            1,
            id="single-resource-ternary-for-each",
        ),
        pytest.param(
            _TLS_VARS,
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
            _bool_vars("use_cluster", "cluster_ip") + _tf_var("revision", "string", '""'),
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
            _bool_vars("use_cluster", "revision"),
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
            _bool_vars("enabled", "labels", payload_type="map(string)", default="{}"),
            'resource "example_service" "app" {\n  count  = var.enabled ? 1 : 0\n  labels = var.labels\n}\n',
            0,
            id="whole-module-enabled-single-resource",
        ),
        pytest.param(
            _bool_vars("backup_enabled", "labels", payload_type="map(string)", default="{}"),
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
            _tf_var("backup", "object({ bucket = string })", "null"),
            (
                'resource "example_backup" "extra" {\n'
                "  count  = var.backup != null ? 1 : 0\n"
                "  bucket = var.backup.bucket\n}\n"
            ),
            0,
            id="nullable-object-pattern",
        ),
        pytest.param(
            _TLS_VARS,
            _dynamic_env_app("var.tls_enabled ? [1] : []"),
            1,
            id="dynamic-block-gates-optional-payload",
        ),
        pytest.param(
            _TLS_VARS,
            _dynamic_env_app("var.tls_enabled ? [1] : []", extra="  fallback_ca = var.tls_ca_pem\n"),
            0,
            id="dynamic-block-payload-also-read-outside",
        ),
        pytest.param(
            _DB_VARS,
            ("locals {\n  db_env = {\n    CONN = var.sql_conn\n  }\n}\n") + _DB_ENV_APP,
            1,
            id="local-wrapped-payload-in-gated-dynamic-block",
        ),
        pytest.param(
            _DB_VARS,
            (
                "locals {\n"
                "  db_env = {\n"
                "    CONN = var.sql_conn\n"
                "  }\n"
                "}\n"
                'output "debug_env" {\n'
                "  value = local.db_env\n"
                "}\n"
            )
            + _DB_ENV_APP,
            0,
            id="local-wrapped-payload-also-read-unconditionally",
        ),
        pytest.param(
            _tf_var("db_enabled", "bool", "false") + _bool_vars("override_enabled", "sql_conn"),
            ("locals {\n  db_env = { CONN = var.sql_conn, OVERRIDE = var.override_enabled }\n}\n") + _DB_ENV_APP,
            0,
            id="local-referencing-another-bool-not-treated-as-plain-wrapper",
        ),
        pytest.param(
            _bool_vars("enabled", "admins", payload_type="list(string)", default="[]"),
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
            _bool_vars("enabled", "window", default="null") + _tf_var("target_url", "string", '""'),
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
            _bool_vars("enabled", "identities", payload_type="map(string)", default="{}"),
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
            _bool_vars("use_proxy", "proxy_host"),
            'locals {\n  target = "${var.use_proxy ? var.proxy_host : "direct"}"\n}\n',
            1,
            id="template-embedded-ternary",
        ),
        pytest.param(
            _bool_vars("hosted", "external_url"),
            "locals {\n  url = var.hosted ? module.app[0].url : var.external_url\n}\n",
            0,
            id="payload-is-the-alternative-source",
        ),
        pytest.param(
            _bool_vars("hosted", "external_url"),
            'locals {\n  url = (!var.hosted) ? var.external_url : "https://${module.app[0].host}"\n}\n',
            0,
            id="negated-flag-with-template-alternative-source",
        ),
        pytest.param(
            _bool_vars("hosted", "external_url") + _tf_var("hosted_url", "string", '""'),
            "locals {\n  url = var.hosted ? var.hosted_url : var.external_url\n}\n",
            1,
            id="enabled-branch-payload-stays-coupled-beside-an-alternative",
        ),
        pytest.param(
            _bool_vars("hosted", "external_url"),
            (
                "locals {\n"
                "  external = var.external_url\n"
                "  url      = var.hosted ? module.app[0].url : local.external\n"
                "}\n"
            ),
            0,
            id="local-wrapped-payload-is-the-alternative-source",
        ),
        pytest.param(
            _bool_vars("extras_disabled", "extras", payload_type="list(string)", default="[]"),
            "locals {\n  all = var.extras_disabled ? local.base : concat(local.base, var.extras)\n}\n",
            1,
            id="shared-base-value-is-not-an-alternative-source",
        ),
        pytest.param(
            _bool_vars("anonymous", "token"),
            ('locals {\n  url = var.anonymous ? "${module.app.host}" : "${module.app.host}?token=${var.token}"\n}\n'),
            1,
            id="shared-base-value-in-templates-is-not-an-alternative-source",
        ),
        pytest.param(
            _bool_vars("skip_validation", "token"),
            'locals {\n  token = var.skip_validation ? "disabled" : var.token\n}\n',
            1,
            id="placeholder-in-the-enabled-branch-is-not-a-source",
        ),
        pytest.param(
            _bool_vars("use_proxy", "proxy_host"),
            "locals {\n  target = var.use_proxy ? var.proxy_host : module.app.host\n}\n",
            1,
            id="payload-of-the-enabled-branch-with-a-reference-fallback",
        ),
        pytest.param(
            _FLAG_PAYLOAD_VARS,
            "locals {\n  note = \"var.flag ? var.payload : ''\"\n}\n",
            0,
            id="quoted-non-template-literal-ignored",
        ),
        pytest.param(
            _tf_var("flag", "(bool)", "false")
            + _tf_var("list_payload", "list(string)", "[\n  ]")
            + _tf_var("map_payload", "map(string)", "{\n  }")
            + _tf_var("set_payload", "set(string)", "toset([])")
            + _tf_var("tolist_payload", "list(string)", "tolist([])")
            + _tf_var("tomap_payload", "map(string)", "tomap({})"),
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
            _bool_vars("flag", "delimiter", default='" "'),
            'locals {\n  sep = var.flag ? var.delimiter : ","\n}\n',
            0,
            id="whitespace-string-default-not-empty",
        ),
        pytest.param(
            _bool_vars("deploy", "identity", default="null"),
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
            _bool_vars("flag", "always_items", payload_type="list(string)", default="[]"),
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
            _FLAG_PAYLOAD_VARS,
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


@pytest.mark.parametrize(
    "main_tf",
    [
        pytest.param('resource "example_role" "app" {\n' + _NAME_PAIR + "}\n", id="resource"),
        pytest.param(
            (
                'resource "example_role" "app" {\n'
                "  name        = !var.flag ? var.payload : null\n"
                '  name_prefix = !(var.flag) ? null : "${var.payload}-"\n'
                "}\n"
            ),
            id="negated-conditions",
        ),
        pytest.param(
            (
                'locals {\n  name = coalesce(var.payload, "app")\n}\n'
                'resource "example_role" "app" {\n'
                "  name        = var.flag ? null : local.name\n"
                '  name_prefix = var.flag ? "${local.name}-" : null\n'
                "}\n"
            ),
            id="payload-forwarded-by-local",
        ),
        pytest.param("locals {\n  role = {\n" + _NAME_PAIR + "  }\n}\n", id="one-local-object"),
        pytest.param(
            'resource "example_role" "app" {\n  values = yamlencode({\n' + _NAME_PAIR + "  })\n}\n", id="yamlencode"
        ),
    ],
)
def test_accepts_flag_that_only_picks_how_the_payload_is_written(tmp_path: Path, main_tf: str) -> None:
    (tmp_path / "main.tf").write_text(_FLAG_PAYLOAD_VARS + main_tf)

    assert analyze([NoCoupledBoolPayloadVariables.id], [tmp_path / "main.tf"]) == []


@pytest.mark.parametrize(
    "main_tf",
    [
        pytest.param(
            (
                'resource "example_role" "app" {\n  name = var.flag ? null : var.payload\n}\n'
                'resource "example_role" "other" {\n  name = var.flag ? var.payload : null\n}\n'
            ),
            id="states-in-different-resources",
        ),
        pytest.param(
            (
                'resource "example_role" "app" {\n' + _NAME_PAIR + "}\n"
                'resource "example_key" "app" {\n  alias = var.flag ? var.payload : null\n}\n'
            ),
            id="gated-in-another-resource",
        ),
        pytest.param(
            (
                'resource "example_role" "app" {\n'
                "  name  = var.flag ? null : var.payload\n"
                "  alias = !var.flag ? var.payload : null\n"
                "}\n"
            ),
            id="same-state-twice",
        ),
        pytest.param(
            'resource "example_role" "app" {\n  count = var.flag ? 1 : 0\n' + _NAME_PAIR + "}\n",
            id="resource-exists-in-one-state",
        ),
        pytest.param(
            (
                'resource "example_role" "app" {\n'
                "  name  = var.flag && terraform.workspace != null ? null : var.payload\n"
                "  alias = var.flag && terraform.workspace == null ? var.payload : null\n"
                "}\n"
            ),
            id="compound-conditions",
        ),
        pytest.param("locals {\n" + _NAME_PAIR + "}\n", id="separate-locals"),
    ],
)
def test_reports_payload_dropped_in_one_state(tmp_path: Path, main_tf: str) -> None:
    (tmp_path / "main.tf").write_text(_FLAG_PAYLOAD_VARS + main_tf)

    [finding] = analyze([NoCoupledBoolPayloadVariables.id], [tmp_path / "main.tf"])

    assert '"flag" gates optional payload variable(s) ("payload")' in finding.message


@pytest.mark.parametrize(
    "main_tf",
    [
        pytest.param(
            'resource "example_role" "app" {\n' + _NAME_PAIR + "  path = var.flag ? var.suffix : null\n}\n",
            id="direct",
        ),
        pytest.param(
            (
                'locals {\n  full = "${var.payload}-${var.suffix}"\n}\n'
                'resource "example_role" "app" {\n'
                "  name        = var.flag ? null : var.payload\n"
                "  name_prefix = var.flag ? local.full : null\n"
                "}\n"
            ),
            id="through-shared-local",
        ),
    ],
)
def test_payload_kept_in_both_states_does_not_hide_a_dropped_one(tmp_path: Path, main_tf: str) -> None:
    (tmp_path / "main.tf").write_text(_FLAG_PAYLOAD_VARS + _tf_var("suffix", "string", '""') + main_tf)

    [finding] = analyze([NoCoupledBoolPayloadVariables.id], [tmp_path / "main.tf"])

    assert '("suffix")' in finding.message


def test_accepts_arms_that_both_pass_the_payload_on(tmp_path: Path, subtests: pytest.Subtests) -> None:
    locals_tf = (
        'locals {\n  full = try(coalesce(var.payload, "app"), "")\n  short = substr("${local.full}-x", 0, 9)\n'
        "  loop = local.back\n  back = [local.loop, var.payload]\n}\n"
    )
    for arm in (
        "(var.payload)",
        '"${var.payload}-"',
        '"${lower(var.payload)}-${terraform.workspace}"',
        "(<<-EOT\n    ${var.payload}\n  EOT\n  )",
        "substr(var.payload, 0, 38)",
        'replace(lower(var.payload), "_", "-")',
        'trimsuffix(trimspace(upper(var.payload)), "-")',
        'format("%s-", var.payload)',
        'join("-", ["app", var.payload])',
        'coalesce(null, var.payload, "app")',
        "jsonencode({ name = var.payload })",
        "yamlencode([var.payload])",
        "local.full",
        '"${local.short}-"',
        "local.back",
    ):
        with subtests.test(arm):
            (tmp_path / "main.tf").write_text(
                _FLAG_PAYLOAD_VARS + locals_tf + 'resource "example_role" "app" {\n'
                f"  name = var.flag ? null : var.payload\n  alias = var.flag ? {arm} : null\n}}\n"
            )
            assert analyze([NoCoupledBoolPayloadVariables.id], [tmp_path / "main.tf"]) == []


def test_reports_payload_that_the_other_arm_does_not_pass_on(tmp_path: Path, subtests: pytest.Subtests) -> None:
    locals_tf = "locals {\n  n = length(var.payload)\n  via = local.n\n}\n"
    for attribute in (
        "var.flag ? false : length(var.payload) > 0",
        "var.flag ? true : var.payload == null",
        'var.flag ? "own" : (var.payload != null ? "ignored" : "none")',
        "var.flag ? true : can(var.payload)",
        "var.flag ? 0 : local.n",
        'var.flag ? "" : "${local.via}"',
        "var.flag ? null : (var.flag ? var.payload : null)",
        'length(var.flag ? "" : var.payload) > 0',
        'var.flag ? "" : "${length("${var.payload}")}"',
        'var.flag ? "" : "%{if var.flag}${var.payload}%{endif}"',
        'var.flag ? "" : format(var.payload, "x")',
        'var.flag ? "" : join(var.payload, ["x"])',
        'var.flag ? "" : replace("x", "x", var.payload)',
        'var.flag ? false : substr(var.payload, 0, 1) == lower("X")',
        "var.flag ? false : [var.payload, 1] == [2]",
        "var.flag ? false : { a = var.payload, b = 1 } == { c = 2 }",
        "var.flag ? [] : [for item in [1] : var.payload == item]",
        'yamlencode({ mode = var.flag ? "own" : (var.payload != null ? "ignored" : "none") })',
    ):
        with subtests.test(attribute):
            (tmp_path / "main.tf").write_text(
                _FLAG_PAYLOAD_VARS + locals_tf + 'resource "example_role" "app" {\n'
                f"  name = var.flag ? var.payload : null\n  other = {attribute}\n}}\n"
            )
            [finding] = analyze([NoCoupledBoolPayloadVariables.id], [tmp_path / "main.tf"])
            assert '"flag" gates optional payload variable(s) ("payload")' in finding.message


@pytest.mark.parametrize(
    "main_tf",
    [
        pytest.param(
            (
                'module "alb" {\n  source = "./alb"\n'
                "  certificate_arn    = var.flag ? var.payload : null\n"
                "  create_certificate = var.flag ? false : var.payload == null\n}\n"
            ),
            id="module",
        ),
        pytest.param(
            (
                "locals {\n  role = {\n    name = var.flag ? var.payload : null\n"
                '    mode = var.flag ? "own" : (var.payload != null ? "ignored" : "none")\n  }\n}\n'
            ),
            id="one-local-object",
        ),
        pytest.param(
            (
                'resource "example_role" "app" {\n  values = yamlencode({\n'
                "    name = var.flag ? var.payload : null\n"
                '    mode = var.flag ? "own" : (var.payload != null ? "ignored" : "none")\n  })\n}\n'
            ),
            id="yamlencode",
        ),
    ],
)
def test_reports_payload_only_tested_while_the_flag_is_off(tmp_path: Path, main_tf: str) -> None:
    (tmp_path / "main.tf").write_text(_FLAG_PAYLOAD_VARS + main_tf)

    [finding] = analyze([NoCoupledBoolPayloadVariables.id], [tmp_path / "main.tf"])

    assert '"flag" gates optional payload variable(s) ("payload")' in finding.message


def test_flag_that_picks_a_format_does_not_hide_a_flag_that_gates_the_payload(tmp_path: Path) -> None:
    (tmp_path / "main.tf").write_text(
        _FLAG_PAYLOAD_VARS
        + _tf_var("other", "bool", "false")
        + 'resource "example_role" "app" {\n'
        + _NAME_PAIR
        + "  alias = var.other ? var.payload : null\n}\n"
    )

    [finding] = analyze([NoCoupledBoolPayloadVariables.id], [tmp_path / "main.tf"])

    assert '"other" gates optional payload variable(s) ("payload")' in finding.message


def test_payload_split_between_two_flags_is_reported_for_both(tmp_path: Path) -> None:
    (tmp_path / "main.tf").write_text(
        _FLAG_PAYLOAD_VARS
        + _tf_var("other", "bool", "false")
        + 'resource "example_role" "app" {\n'
        + "  name  = var.flag ? null : var.payload\n  alias = var.other ? var.payload : null\n}\n"
    )

    assert len(analyze([NoCoupledBoolPayloadVariables.id], [tmp_path / "main.tf"])) == 2


_PAYLOAD_USED_BY_FLAG = 'resource "example_record" "v6" {\n  hosts = var.flag ? var.payload : null\n}\n'


def test_accepts_payload_that_is_used_without_the_flag(tmp_path: Path, subtests: pytest.Subtests) -> None:
    for name, main_tf in {
        "for_each": 'resource "example_record" "v4" {\n  for_each = var.payload\n}\n',
        "toset": 'resource "example_record" "v4" {\n  for_each = toset(var.payload)\n}\n',
        "concat": 'resource "example_record" "v4" {\n  hosts = concat(["a"], var.payload)\n}\n',
        "module argument": 'module "dns" {\n  source = "./dns"\n  hosts = var.payload\n}\n',
        "own default": 'resource "example_record" "v4" {\n  host = var.payload != null ? var.payload : "a"\n}\n',
        "own default inverted": (
            'resource "example_record" "v4" {\n  host = var.payload == null ? "a" : var.payload\n}\n'
        ),
        "nested block": 'resource "example_record" "v4" {\n  target {\n    host = var.payload\n  }\n}\n',
        "both forms in one resource": (
            'resource "example_record" "v4" {\n  host = var.payload\n  alias = var.flag ? var.payload : null\n}\n'
        ),
        "through a local": (
            'locals {\n  hosts = coalesce(var.payload, "a")\n}\n'
            'resource "example_record" "v4" {\n  hosts = local.hosts\n}\n'
        ),
        "extended by the flag": (
            "locals {\n  config = merge(var.payload, var.flag ? { hosts = try(var.payload.hosts, null) } : {})\n"
            "  has_config = length(keys(local.config)) > 0\n}\n"
            'resource "example_object" "config" {\n  count = local.has_config ? 1 : 0\n'
            "  content = yamlencode(local.config)\n}\n"
        ),
        "resource that only passes the flag on": (
            'resource "example_zone" "main" {\n  on = var.flag\n}\n'
            'resource "example_record" "v4" {\n  zone = example_zone.main.id\n  host = var.payload\n}\n'
        ),
        "circular locals beside it": (
            "locals {\n  a = local.b\n  b = local.a\n}\n"
            'resource "example_record" "v4" {\n  zone = local.a\n  host = var.payload\n}\n'
        ),
        "ungated resource beside other lookups": (
            'data "example_zone" "main" {\n  name = "a"\n}\n'
            'resource "example_record" "v4" {\n  zone = data.example_zone.main.id\n  host = var.payload\n}\n'
        ),
    }.items():
        with subtests.test(name):
            (tmp_path / "main.tf").write_text(_FLAG_PAYLOAD_VARS + _PAYLOAD_USED_BY_FLAG + main_tf)
            assert analyze([NoCoupledBoolPayloadVariables.id], [tmp_path / "main.tf"]) == []


def _in_both_states(
    off: str = "count = !var.flag ? 1 : 0", use: str = "host = var.payload", on: str = "count = var.flag ? 1 : 0"
) -> str:
    return (
        _FLAG_PAYLOAD_VARS
        + _tf_var("other", "bool", "false")
        + "locals {\n  is_on = var.flag == true\n  is_off = local.not_on\n  not_on = !var.flag\n  loop = local.back\n  back = local.loop && var.flag\n"
        + '  hosts = merge({ for key, host in var.payload : key => host if host != "" }, {})\n'
        + '  size = length(var.payload)\n  cfg = { size = 1, host = var.payload, net = { zone = "a" } }\n'
        + "  alias = local.cfg\n  wide = merge({ size = 1 }, { host = var.payload })\n"
        + "  wrapped = ({ size = 1, host = var.payload })\n"
        + "  ring = { knot = local.knot, host = var.payload }\n  knot = { ring = local.ring }\n}\n"
        + 'resource "example_core" "always" {}\n'
        + f'resource "example_record" "on" {{\n  {on}\n  host = var.payload\n}}\n'
        + f'resource "example_record" "off" {{\n  {off}\n  {use}\n}}\n'
    )


def test_accepts_payload_read_by_resources_of_both_states(tmp_path: Path, subtests: pytest.Subtests) -> None:
    for main_tf in (
        *(
            _in_both_states(off)
            for off in (
                "count = !var.flag ? 1 : 0",
                "count = (!(var.flag)) ? 1 : 0",
                "count = var.flag ? 0 : 1",
                "count = var.other && !var.flag ? 1 : 0",
                "count = (var.other || var.other) && !var.flag ? 1 : 0",
                "count = var.other ? (var.flag ? 0 : 1) : 0",
                "count = var.other ? 0 : (var.flag ? 0 : 1)",
                "count = local.is_off ? 1 : 0",
                "count = !(!var.flag && var.other) ? 0 : 1",
                "for_each = var.flag ? {} : { a = 1 }",
                "for_each = var.flag ? [] : [1]",
                "for_each = var.flag ? toset([]) : var.payload",
            )
        ),
        *(
            _in_both_states(use=use)
            for use in (
                "host = var.payload.host",
                'host = var.payload != "" ? var.payload : "a"',
                'host = var.payload == "" ? "a" : var.payload',
                'dynamic "a" {\n    for_each = var.other ? [1] : []\n    content {\n      host = var.payload\n    }\n  }',
                'host = try(var.payload["a"], null)',
                "target {\n    host = var.payload\n  }",
                "hosts = local.hosts",
                "host = local.cfg.host",
                'host = local.cfg["host"]',
                'host = lookup({}, "${(local.alias).host}")',
                "host = local.alias.host",
                "cfg = local.cfg",
                "host = local.wrapped.host",
                "host = local.knot",
                'host = lookup(local.cfg, "size", 1)',
                "host = var.flag ? null : var.payload",
                "host = !var.flag ? var.payload : null",
                "host = var.flag || var.other ? null : var.payload",
                "host = var.other ? var.payload : null",
                "hosts = { for key, host in var.payload : key => host if host != null }",
                'host = format("%s", var.payload)',
                'host = format("%s", "a ${var.payload}")',
            )
        ),
        _in_both_states(on="count = var.flag && var.other ? 1 : 0"),
        _FLAG_PAYLOAD_VARS
        + _dynamic_env_app("var.flag ? [1] : []", value="var.payload")
        + _dynamic_env_app("var.flag ? [] : [1]", value="var.payload"),
    ):
        with subtests.test(main_tf):
            (tmp_path / "main.tf").write_text(main_tf)
            assert analyze([NoCoupledBoolPayloadVariables.id], [tmp_path / "main.tf"]) == []


def test_reports_payload_not_used_by_resources_of_both_states(tmp_path: Path, subtests: pytest.Subtests) -> None:
    for main_tf in (
        *(
            _in_both_states(off)
            for off in (
                "count = var.flag ? 2 : 0",
                "count = var.flag ? 1 : 2",
                "count = var.flag ? null : 1",
                "count = var.other || !var.flag ? 1 : 0",
                "count = var.other || var.other && !var.flag ? 1 : 0",
                "count = !(var.flag && var.other) ? 1 : 0",
                "count = !(!var.flag && var.other) ? 1 : 0",
                "count = !(!(!var.flag && var.other)) ? 0 : 1",
                "count = !var.flag == var.other ? 1 : 0",
                "count = var.flag && var.other ? 0 : 1",
                "count = alltrue([!var.flag && var.other]) ? 1 : 0",
                "count = local.loop ? 1 : 0",
                "count = !(var.flag ? 0 : 1) ? 1 : 0",
            )
        ),
        *(
            _in_both_states(use=use)
            for use in (
                'on = var.payload != ""',
                'off = var.payload == ""',
                "none = { for key, host in var.payload : key => host } == {}",
                "size = length(var.payload)",
                "size = local.size",
                "size = local.cfg.size",
                'size = local.cfg["size"]',
                'size = "a-${local.cfg.size}"',
                "size = local.alias.size",
                "size = local.wide.size",
                "zone = local.cfg.net.zone",
                "host = var.flag ? var.payload : null",
                "host = !var.flag ? null : var.payload",
                "host = var.flag && var.other ? var.payload : null",
                "host = local.is_off ? null : var.payload",
                'dynamic "a" {\n    for_each = var.flag ? [1] : []\n    content {\n      host = var.payload\n    }\n  }',
                'host = var.payload == "" ? "a" : "b"',
                "hosts = { for key in [1] : key => key if var.payload == key }",
                "hosts = { for key : var.payload }",
                'host = format("%s", var.flag ? var.payload : "")',
                'host = format("%s", "a-${var.flag ? var.payload : ""}")',
                'host = format("%s", "${length(var.payload)}")',
                'host = "%{ if var.flag }${var.payload}%{ endif }"',
                'host = { true = var.payload, false = "" }[var.flag]',
                "hosts = { for key in var.flag ? var.payload : {} : key => key }",
                "hosts = { for key in var.payload : key => key if var.flag }",
                "hosts = { for key in var.payload : key => key if !local.is_off }",
                "hosts = [for key in var.flag ? var.payload : [] : key]",
                "host = var.flag == true ? var.payload : null",
                "host = local.is_on ? var.payload : null",
                "host = coalesce(var.flag, false) ? var.payload : null",
                "host = tobool(var.flag) ? var.payload : null",
                "host = alltrue([var.flag, var.other]) ? var.payload : null",
                'host = !var.flag || var.payload == "" ? null : var.payload',
                "host = !(var.flag || var.other) ? null : var.payload",
                'on = startswith(var.payload, "a")',
                'on = endswith(var.payload, "a")',
                'on = strcontains(var.payload, "a")',
                *(
                    f'dynamic "a" {{\n    for_each = {gate}\n    content {{\n      host = var.payload\n    }}\n  }}'
                    for gate in (
                        "var.flag == true ? [1] : []",
                        "local.is_on ? [1] : []",
                        "toset(var.flag ? [1] : [])",
                        "range(var.flag ? 1 : 0)",
                        "[for key in [1] : key if var.flag]",
                    )
                ),
                "lifecycle {\n    precondition {\n      condition = true\n      error_message = var.payload\n    }\n  }",
            )
        ),
        _in_both_states('count = !var.flag && var.payload == "" ? 1 : 0', use="host = 1"),
        _in_both_states(on="count = var.flag ? 0 : 1"),
        _in_both_states("count = var.flag ? 1 : 0", on="count = var.flag && !var.flag ? 1 : 0"),
        _in_both_states().replace('"example_record" "off"', '"terraform_data" "off"').rstrip("}\n")
        + "\n  lifecycle {\n    precondition {\n      condition = true\n    }\n  }\n}\n",
    ):
        with subtests.test(main_tf):
            (tmp_path / "main.tf").write_text(main_tf)
            [finding] = analyze([NoCoupledBoolPayloadVariables.id], [tmp_path / "main.tf"])
            assert '"flag" gates optional payload variable(s) ("payload")' in finding.message


def test_stops_at_a_local_that_reads_deeper_into_itself(tmp_path: Path) -> None:
    main_tf = tmp_path / "main.tf"
    main_tf.write_text(
        _in_both_states(use="host = local.own.tls\n  port = local.left.tls")
        + "locals {\n  own = { host = var.payload, tls = local.own.tls.cert }\n"
        + "  left = { host = var.payload, tls = local.right.tls.id }\n"
        + "  right = { host = var.payload, tls = local.left.tls.id }\n}\n"
    )

    result = subprocess.run(
        [sys.executable, "-m", "sarj_iac_lint", "check", "--rule", NoCoupledBoolPayloadVariables.id, str(main_tf)],
        capture_output=True,
        check=False,
        text=True,
        timeout=60,
    )

    assert result.stdout.count(NoCoupledBoolPayloadVariables.code) == 1


@pytest.mark.parametrize("read", ["local.big", "local.big.k{index}"])
def test_reads_a_shared_local_once(tmp_path: Path, read: str) -> None:
    members = "".join(f'    k{index} = "${{var.payload}}-{index}"\n' for index in range(600))
    uses = "\n".join(f"  h{index} = {read.format(index=index)}" for index in range(600))
    (tmp_path / "main.tf").write_text(_in_both_states(use=uses) + f"locals {{\n  big = {{\n{members}  }}\n}}\n")

    start = time.process_time()
    assert analyze([NoCoupledBoolPayloadVariables.id], [tmp_path / "main.tf"]) == []
    assert time.process_time() - start < 2


def test_reads_a_long_conditional_chain(tmp_path: Path) -> None:
    chain = "".join(f'var.other == "{index}" ? "a" : ' for index in range(1_000))
    (tmp_path / "main.tf").write_text(_in_both_states(use=f'host = {chain}"z"'))

    assert len(analyze([NoCoupledBoolPayloadVariables.id], [tmp_path / "main.tf"])) == 1


def test_payload_read_in_both_states_does_not_hide_its_neighbour(tmp_path: Path) -> None:
    (tmp_path / "main.tf").write_text(
        _tf_var("address", "string", '""') + _in_both_states(on="count = var.flag ? 1 : 0\n  address = var.address")
    )

    [finding] = analyze([NoCoupledBoolPayloadVariables.id], [tmp_path / "main.tf"])

    assert '"flag" gates optional payload variable(s) ("address")' in finding.message


def test_reports_payload_whose_other_reads_need_the_flag(tmp_path: Path, subtests: pytest.Subtests) -> None:
    for name, main_tf in {
        "gated resource": 'resource "example_record" "v4" {\n  count = var.flag ? 1 : 0\n  host = var.payload\n}\n',
        "gate that also reads the payload": (
            'resource "example_record" "v4" {\n  for_each = var.flag ? var.payload : {}\n  host = var.payload\n}\n'
        ),
        "flag passed beside it": 'module "dns" {\n  source = "./dns"\n  on = var.flag\n  hosts = var.payload\n}\n',
        "flag picks the count beside it": (
            'module "dns" {\n  source = "./dns"\n  copies = var.flag ? 1 : 0\n  hosts = [var.payload]\n}\n'
        ),
        "flag in the same object": (
            'resource "example_record" "v4" {\n  value = jsonencode({ on = var.flag, host = var.payload })\n}\n'
        ),
        "flag picks another member": (
            'module "dns" {\n  source = "./dns"\n  dns = { copies = var.flag ? 1 : 0, hosts = var.payload }\n}\n'
        ),
        "flag passed beside its own gate": (
            'module "dns" {\n  source = "./dns"\n'
            '  dns = { v4 = var.payload, v6 = var.flag && var.size != "" ? var.payload : null, on = var.flag }\n}\n'
        ),
        "gate on an alias of another flag": (
            'variable "other" {\n  type = bool\n}\nlocals {\n  on = var.other\n}\n'
            'resource "example_record" "v4" {\n  host = local.on ? var.payload : null\n}\n'
        ),
        "flag in a template": (
            'resource "example_record" "v4" {\n  mode = "on-${var.flag}"\n  host = var.payload\n}\n'
        ),
        "flag through a local": (
            "locals {\n  on = !var.flag\n}\n"
            'module "dns" {\n  source = "./dns"\n  off = local.on\n  hosts = var.payload\n}\n'
        ),
        "flag and payload in one local": (
            "locals {\n  dns = { on = var.flag, hosts = var.payload }\n}\n"
            'module "dns" {\n  source = "./dns"\n  dns = local.dns\n}\n'
        ),
        "gate on a local that the flag empties": (
            'locals {\n  host = var.flag ? var.payload : ""\n}\n'
            'resource "example_record" "v4" {\n  count = local.host != "" ? 1 : 0\n  host = var.payload\n}\n'
        ),
        "gate on a resource of the flag": (
            'resource "example_zone" "v6" {\n  count = var.flag ? 1 : 0\n}\n'
            'resource "example_record" "v4" {\n  count = length(example_zone.v6)\n  host = var.payload\n}\n'
        ),
        "argument from a lookup of the flag": (
            'data "example_zone" "v6" {\n  count = var.flag ? 1 : 0\n}\n'
            'resource "example_record" "v4" {\n  zone = data.example_zone.v6[0].id\n  host = var.payload\n}\n'
        ),
        "argument from a module of the flag": (
            'module "zone" {\n  source = "./zone"\n  count = var.flag ? 1 : 0\n}\n'
            'resource "example_record" "v4" {\n  zone = module.zone[0].id\n  host = var.payload\n}\n'
        ),
        "lookup only": 'data "example_subnet" "v4" {\n  name = var.payload\n}\n',
        "output only": 'output "hosts" {\n  value = var.payload\n}\n',
        "unused local": "locals {\n  hosts = var.payload\n}\n",
        "circular locals": (
            'locals {\n  a = local.b\n  b = local.a\n}\nresource "example_record" "v4" {\n  host = local.a\n}\n'
        ),
        "guard only": (
            'resource "terraform_data" "guard" {\n  input = var.payload\n  lifecycle {\n    precondition {\n'
            '      condition = true\n      error_message = "no"\n    }\n  }\n}\n'
        ),
        "error message": (
            'resource "example_record" "v4" {\n  lifecycle {\n    precondition {\n      condition = true\n'
            '      error_message = "bad ${var.payload}"\n    }\n  }\n}\n'
        ),
        "test for null": 'resource "example_record" "v4" {\n  count = var.payload == null ? 0 : 1\n}\n',
        "length": 'resource "example_record" "v4" {\n  count = length(var.payload)\n}\n',
        "contains": 'resource "example_record" "v4" {\n  ok = contains(var.payload, "a")\n}\n',
        "can": 'resource "example_record" "v4" {\n  ok = can(var.payload)\n}\n',
        "gate on a compound condition": (
            'resource "example_record" "v4" {\n  host = var.flag && terraform.workspace == "a" ? var.payload : null\n}\n'
        ),
        "gate on a local alias": (
            "locals {\n  on = var.flag\n}\n"
            'resource "example_record" "v4" {\n  host = local.on ? var.payload : null\n}\n'
        ),
    }.items():
        with subtests.test(name):
            (tmp_path / "main.tf").write_text(_FLAG_PAYLOAD_VARS + _PAYLOAD_USED_BY_FLAG + main_tf)
            [finding] = analyze([NoCoupledBoolPayloadVariables.id], [tmp_path / "main.tf"])
            assert '"flag" gates optional payload variable(s) ("payload")' in finding.message


@pytest.mark.parametrize(("last", "expected"), [("var.payload", 0), ("[var.flag, var.payload]", 1)])
def test_follows_a_long_chain_of_locals(tmp_path: Path, last: str, expected: int) -> None:
    chain = "".join(f"  l{index} = local.l{index + 1}\n" for index in range(1000))
    (tmp_path / "main.tf").write_text(
        f"{_FLAG_PAYLOAD_VARS}{_PAYLOAD_USED_BY_FLAG}locals {{\n{chain}  l1000 = {last}\n}}\n"
        'resource "example_record" "v4" {\n  host = local.l0\n}\n'
    )

    assert len(analyze([NoCoupledBoolPayloadVariables.id], [tmp_path / "main.tf"])) == expected


def test_payload_used_without_the_flag_does_not_hide_its_neighbour(tmp_path: Path) -> None:
    (tmp_path / "main.tf").write_text(
        _FLAG_PAYLOAD_VARS
        + _tf_var("address", "string", '""')
        + 'resource "example_record" "v4" {\n  for_each = var.payload\n}\n'
        + 'resource "example_record" "v6" {\n  for_each = var.flag ? var.payload : {}\n  host = var.address\n}\n'
    )

    [finding] = analyze([NoCoupledBoolPayloadVariables.id], [tmp_path / "main.tf"])

    assert '"flag" gates optional payload variable(s) ("address")' in finding.message


def test_local_gated_by_different_bool_does_not_flag_outer_bool(tmp_path: Path) -> None:
    (tmp_path / "variables.tf").write_text(
        _tf_var("db_enabled", "bool", "false") + _bool_vars("override_enabled", "sql_conn")
    )
    (tmp_path / "main.tf").write_text(
        ("locals {\n  db_env = var.override_enabled ? { CONN = var.sql_conn } : {}\n}\n") + _DB_ENV_APP
    )

    findings = analyze([NoCoupledBoolPayloadVariables.id], [tmp_path / "variables.tf"])

    assert len(findings) == 1
    assert '"override_enabled"' in findings[0].message
    assert '"db_enabled"' not in findings[0].message


def test_alternative_source_is_left_out_of_the_named_payloads(tmp_path: Path) -> None:
    (tmp_path / "variables.tf").write_text(_bool_vars("hosted", "external_url") + _tf_var("hosted_url", "string", '""'))
    (tmp_path / "main.tf").write_text("locals {\n  url = var.hosted ? var.hosted_url : var.external_url\n}\n")

    [finding] = analyze([NoCoupledBoolPayloadVariables.id], [tmp_path / "variables.tf"])

    assert '("hosted_url")' in finding.message


def test_suppression_comment_silences_sarj255(tmp_path: Path) -> None:
    (tmp_path / "variables.tf").write_text(
        'variable "tls_enabled" { # sarj-noqa: SARJ255\n  type = bool\n  default = false\n}\n'
        + _tf_var("tls_ca_pem", "string", '""')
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
    coupled = _FLAG_PAYLOAD_VARS + 'locals {\n  out = var.flag ? var.payload : ""\n}\n'
    generated = tmp_path / "generated.tf"
    generated.write_text("# Code generated by tool. DO NOT EDIT.\n" + coupled)
    fixture_dir = tmp_path / "fixtures"
    fixture_dir.mkdir()
    fixture_file = fixture_dir / "main.tf"
    fixture_file.write_text(coupled)

    assert analyze([NoCoupledBoolPayloadVariables.id], [generated]) == []
    assert analyze([NoCoupledBoolPayloadVariables.id], [fixture_file]) == []


def test_multiple_variable_files_in_same_module_share_cache(tmp_path: Path) -> None:
    a_tf = tmp_path / "a_vars.tf"
    b_tf = tmp_path / "b_vars.tf"
    main_tf = tmp_path / "main.tf"
    a_tf.write_text(_TLS_VARS)
    b_tf.write_text(_bool_vars("proxy_enabled", "proxy_host"))
    main_tf.write_text(
        "locals {\n"
        '  ca    = var.tls_enabled ? var.tls_ca_pem : ""\n'
        '  proxy = var.proxy_enabled ? var.proxy_host : ""\n'
        "}\n"
    )

    findings = analyze([NoCoupledBoolPayloadVariables.id], [a_tf, b_tf, main_tf])

    assert len(findings) == 2
    assert {f.path.name for f in findings} == {"a_vars.tf", "b_vars.tf"}
