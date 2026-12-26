from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rule_base import DefaultLevel, Rule
from sarj_iac_lint.rules.prefer_write_only_sql_password import PreferWriteOnlySqlPassword


_MAIN = Path("main.tf")


@pytest.fixture
def sql_password_rule() -> Rule:
    return PreferWriteOnlySqlPassword()


def _user(expression: str) -> str:
    return f'resource "google_sql_user" "app" {{\n  password = {expression}\n}}\n'


def test_documented_examples() -> None:
    verify_native_rule(PreferWriteOnlySqlPassword, analyze)


def test_warns_at_the_argument_without_showing_the_value(sql_password_rule: Rule, subtests: pytest.Subtests) -> None:
    for expression in [
        '"null"',
        '" "',
        "random_password.db.result",
        "data.google_secret_manager_secret_version.db.secret_data",
        "module.db.credential",
        "local.unknown",
        "nonsensitive(sensitive(var.input))",
        "try(each.value.password, null)",
        "var.iam ? null : var.input",
        'var.enabled ? local.value : ""',
        "true ? var.input : null",
        "false ? null : var.input",
        '"${var.input}"',
        "<<EOT\nsynthetic\nEOT",
    ]:
        with subtests.test(expression=expression):
            (diagnostic,) = sql_password_rule.check(_MAIN, _user(expression))
            assert (diagnostic.line, diagnostic.col, diagnostic.code) == (2, 3, "SARJ282")
            assert diagnostic.severity is DefaultLevel.WARNING
            assert diagnostic.message == (
                "google_sql_user.password can save the password in Terraform state. Omit passwords for IAM users. "
                "For built-in users, preserve the current password when switching to password_wo and increment "
                "password_wo_version only for a coordinated rotation."
            )


def test_ignoring_future_changes_still_stores_the_initial_value(sql_password_rule: Rule) -> None:
    source = (
        'resource "google_sql_user" "app" {\n'
        "  for_each = var.users\n"
        "  password = each.value.password\n"
        "  lifecycle { ignore_changes = [password] }\n"
        "}\n"
    )
    assert [item.line for item in sql_password_rule.check(_MAIN, source)] == [3]


def test_skips_proven_absence(sql_password_rule: Rule, subtests: pytest.Subtests) -> None:
    for expression in [
        "null",
        '""',
        "(( /* none */ null ))",
        "sensitive(tostring(null))",
        'nonsensitive(sensitive(""))',
        'var.enabled ? null : ""',
        "true ? null : var.input",
        "(false) ? var.input : null",
        "local.none",
        "local.iam ? local.none : var.input",
    ]:
        with subtests.test(expression=expression):
            source = "locals {\n  none = (null)\n  iam = true\n}\n" + _user(expression)
            assert sql_password_rule.check(_MAIN, source) == []


def test_warns_when_the_expression_budget_runs_out_before_reaching_null(
    sql_password_rule: Rule,
) -> None:
    within_budget = "tostring(" * 63 + "null" + ")" * 63
    assert sql_password_rule.check(_MAIN, _user(within_budget)) == []
    assert [item.code for item in sql_password_rule.check(_MAIN, _user(f"tostring({within_budget})"))] == ["SARJ282"]


def test_shared_null_branches_are_resolved_once(sql_password_rule: Rule) -> None:
    wrapped = "tostring(" * 62 + "null" + ")" * 62
    source = f"locals {{ none = {wrapped} }}\n" + _user("var.flag ? local.none : local.none")
    assert sql_password_rule.check(_MAIN, source) == []


def test_a_cycle_in_one_branch_does_not_hide_the_other_branch(sql_password_rule: Rule) -> None:
    source = "locals { loop = tostring(local.loop) }\n" + _user("var.flag ? var.input : local.loop")
    assert [item.code for item in sql_password_rule.check(_MAIN, source)] == ["SARJ282"]


def test_only_matches_direct_arguments_of_managed_sql_users(sql_password_rule: Rule, subtests: pytest.Subtests) -> None:
    for source in [
        'resource "google_sql_user" "app" { type = "CLOUD_IAM_USER" }',
        'resource "google_sql_user" "app" {\n  password_wo = var.input\n  password_wo_version = 1\n}',
        'resource "google_sql_user" "app" {\n  # password = var.input\n}',
        'resource "google_sql_user" "app" { lifecycle { password = var.input } }',
        'resource "google_sql_user" { password = var.input }',
        'resource "google_sql_database_instance" "app" { password = var.input }',
        'data "google_sql_user" "app" { password = var.input }',
        'module "google_sql_user" { password = var.input }',
        'resource "google_sql_user" "app" { password = var.input',
        f"/* {_user('var.input')} */",
        f"locals {{\n  example = <<EOT\n{_user('var.input')}EOT\n}}",
    ]:
        with subtests.test(source=source):
            assert sql_password_rule.check(_MAIN, source) == []
    assert sql_password_rule.check(Path("main.tfvars"), _user("var.input")) == []


def test_reads_locals_in_siblings_but_reports_only_the_selected_file(tmp_path: Path) -> None:
    main = tmp_path / _MAIN
    main.write_text(_user("local.none"))
    (tmp_path / "locals.tf").write_text("locals { none = null }\n" + _user("var.input").replace("app", "other"))
    assert analyze([PreferWriteOnlySqlPassword.id], [main]) == []


def test_suppression_is_specific_to_the_argument_and_rule(tmp_path: Path) -> None:
    main = tmp_path / _MAIN
    main.write_text(
        _user("var.first # sarj-noqa: SARJ282 -- pending rotation")
        + _user("var.second # sarj-noqa: SARJ246 -- unrelated").replace("app", "other")
    )
    assert [item.line for item in analyze([PreferWriteOnlySqlPassword.id], [main])] == [5]


def test_terraform_json_distinguishes_null_from_the_string_null(sql_password_rule: Rule) -> None:
    source = """{
  "resource": {"google_sql_user": {
    "literal": {"password": "null"},
    "reference": {"password": "${var.input}"},
    "absent": {"password": null},
    "empty": {"password": ""},
    "expression": {"password": "${null}"},
    "write_only": {"password_wo": "${var.input}", "password_wo_version": 1}
  }}
}
"""
    findings = sql_password_rule.check(Path("main.tf.json"), source)
    assert [(item.line, item.col) for item in findings] == [(3, 17), (4, 19)]
