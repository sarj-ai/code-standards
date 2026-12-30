from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rule_base import DefaultLevel, Rule
from sarj_iac_lint.rules.require_uniform_bucket_level_access import RequireUniformBucketLevelAccess


_MAIN = Path("main.tf")
_JSON = Path("main.tf.json")


@pytest.fixture
def bucket_rule() -> Rule:
    return RequireUniformBucketLevelAccess()


def _bucket(body: str, name: str = "assets") -> str:
    return f'resource "google_storage_bucket" "{name}" {{\n  {body}\n}}\n'


def test_documented_examples() -> None:
    verify_native_rule(RequireUniformBucketLevelAccess, analyze)


def test_warns_once_per_bucket_with_migration_advice(bucket_rule: Rule) -> None:
    source = (
        _bucket("# uniform_bucket_level_access = true")
        + _bucket('public_access_prevention = "enforced"', "logs")
        + _bucket('labels = { uniform_bucket_level_access = "true" }', "cache")
        + 'resource "google_storage_bucket_acl" "legacy" {}\n'
    )
    findings = bucket_rule.check(_MAIN, source)
    assert [(finding.line, finding.col) for finding in findings] == [(1, 1), (4, 1), (7, 1)]
    assert all(item.code == "SARJ289" and item.severity is DefaultLevel.WARNING for item in findings)
    assert "google_storage_bucket.logs" in findings[1].message
    assert "uniform_bucket_level_access = true" in findings[1].message
    assert "ACL access to IAM without widening scope" in findings[1].message


def test_disabled_values(bucket_rule: Rule, subtests: pytest.Subtests) -> None:
    for value in (
        "false",
        "((null))",
        '"false"',
        '"fa\\u006cse"',
        '("${false}")',
        'tobool("false")',
        'tobool("${~ false ~}")',
        '"${tobool(false) ~}"',
        'tostring(tobool("false"))',
        "((false)) # legacy",
    ):
        with subtests.test(value=value):
            assert len(bucket_rule.check(_MAIN, _bucket(f"uniform_bucket_level_access = {value}"))) == 1


def test_enabled_or_unresolved_values(bucket_rule: Rule, subtests: pytest.Subtests) -> None:
    source = 'variable "uniform" { default = false }\nlocals { cycle = tobool(local.cycle) }\n'
    for value in (
        "true",
        '"true"',
        "var.uniform",
        "local.missing",
        "local.cycle",
        'tobool("${var.uniform}")',
        'tobool("${~ true ~}")',
        '"${tobool(true) ~}"',
        '"${~ var.uniform ~}"',
        "var.uniform ? true : false",
        "tobool(false) || tobool(true)",
        '"${false}suffix"',
        '"$${false}"',
        '"null"',
    ):
        with subtests.test(value=value):
            assert bucket_rule.check(_MAIN, source + _bucket(f"uniform_bucket_level_access = {value}")) == []


def test_spaced_local_references(bucket_rule: Rule, subtests: pytest.Subtests) -> None:
    for reference in ("local . use-iam", "local. use-iam", "local .use-iam", "local /* value */ . use-iam"):
        with subtests.test(reference=reference):
            source = _bucket(f"uniform_bucket_level_access = ({reference})")
            assert len(bucket_rule.check(_MAIN, "locals { use-iam = false }\n" + source)) == 1
            assert bucket_rule.check(_MAIN, "locals { use-iam = true }\n" + source) == []


def test_legacy_attribute(bucket_rule: Rule) -> None:
    assert bucket_rule.check(_MAIN, _bucket("bucket_policy_only = true")) == []
    assert bucket_rule.check(_MAIN, _bucket("bucket_policy_only = var.enabled")) == []
    assert len(bucket_rule.check(_MAIN, _bucket("bucket_policy_only = false"))) == 1


def test_terraform_json(bucket_rule: Rule) -> None:
    source = """{"locals": {"off": false, "on": true}, "resource": [{"google_storage_bucket": {
  "default": {},
  "disabled": {"uniform_bucket_level_access": false},
  "unset": {"uniform_bucket_level_access": null},
  "expression": {"uniform_bucket_level_access": "${(false)}"},
  "stripped": {"uniform_bucket_level_access": "${~ tostring(local.off) ~}"},
  "converted": {"uniform_bucket_level_access": "${~ tostring(local.on) ~}"},
  "enabled": {"uniform_bucket_level_access": true},
  "input": {"uniform_bucket_level_access": "${var.uniform}"}
}}]}"""
    assert [finding.line for finding in bucket_rule.check(_JSON, source)] == [2, 3, 4, 5, 6]


def test_ignores_unrelated_and_invalid_sources(bucket_rule: Rule) -> None:
    source = _bucket("uniform_bucket_level_access = false")
    assert bucket_rule.check(_MAIN, source.replace("resource", "data")) == []
    assert bucket_rule.check(_MAIN, source.replace("google_storage_bucket", "google_storage_bucket_object")) == []
    assert bucket_rule.check(_MAIN, source[:-2]) == []
    assert bucket_rule.check(_JSON, '{"resource":') == []
    assert bucket_rule.check(Path("inputs.tfvars"), source) == []
    assert bucket_rule.check(Path("override.tf"), source) == []


def test_resolves_sibling_alias_and_skips_overridden_bucket(tmp_path: Path, bucket_rule: Rule) -> None:
    target = tmp_path / "buckets.tf"
    target.write_text(
        _bucket("uniform_bucket_level_access = local.uniform")
        + _bucket("uniform_bucket_level_access = false", "logs")
        + _bucket("uniform_bucket_level_access = local.enabled", "cache"),
        encoding="utf-8",
    )
    (tmp_path / "locals.tf").write_text(
        "locals {\n  enabled = true\n  alias = false\n  uniform = (local.alias)\n}\n", encoding="utf-8"
    )
    (tmp_path / "access_override.tf.json").write_text(
        '{"resource":{"google_storage_bucket":{"logs":{"uniform_bucket_level_access":true}}}}', encoding="utf-8"
    )
    assert [item.line for item in analyze([bucket_rule.id], [target])] == [1]


def test_skips_ambiguous_unicode_names_only_in_modules_with_overrides(tmp_path: Path, bucket_rule: Rule) -> None:
    target = tmp_path / "buckets.tf"
    target.write_text(
        _bucket("uniform_bucket_level_access = false", "équipe")
        + _bucket("uniform_bucket_level_access = false", "é-logs")
        + _bucket("uniform_bucket_level_access = local.équipe", "assets")
        + _bucket("uniform_bucket_level_access = local.enabled", "logs")
        + _bucket("uniform_bucket_level_access = false", "cache"),
        encoding="utf-8",
    )
    (tmp_path / "locals.tf.json").write_text('{"locals":{"équipe":false,"enabled":false}}', encoding="utf-8")
    assert [item.line for item in analyze([bucket_rule.id], [target])] == [1, 4, 7, 10, 13]
    (tmp_path / "override.tf").write_text(
        "resource google_storage_bucket équipe { uniform_bucket_level_access = true }\n"
        "resource google_storage_bucket é-logs { uniform_bucket_level_access = true }\n"
        "locals { équipe = true }\n",
        encoding="utf-8",
    )
    assert [item.line for item in analyze([bucket_rule.id], [target])] == [10, 13]


def test_suppression_is_local_to_one_bucket(tmp_path: Path, bucket_rule: Rule) -> None:
    target = tmp_path / "buckets.tf"
    target.write_text(
        'resource "google_storage_bucket" "legacy" { # sarj-noqa: SARJ289 -- scheduled ACL migration\n}\n'
        + _bucket("uniform_bucket_level_access = false"),
        encoding="utf-8",
    )
    assert [item.line for item in analyze([bucket_rule.id], [target])] == [3]
