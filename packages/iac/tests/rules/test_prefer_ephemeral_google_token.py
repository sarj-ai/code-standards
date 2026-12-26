from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rule_base import DefaultLevel
from sarj_iac_lint.rules.prefer_ephemeral_google_token import PreferEphemeralGoogleToken


def test_documented_examples() -> None:
    verify_native_rule(PreferEphemeralGoogleToken, analyze)


def test_warns_once_per_source_even_if_only_metadata_is_used() -> None:
    source = """
data "google_client_config" "here" { provider = google.west }
output "region" { value = data.google_client_config.here.region }
data "google_service_account_access_token" "build" {
  for_each               = var.accounts
  target_service_account = each.value
  scopes                 = ["cloud-platform"]
}
"""
    findings = PreferEphemeralGoogleToken().check(Path("main.tf"), source)
    assert [(d.line, d.code, d.severity) for d in findings] == [
        (2, "SARJ283", DefaultLevel.WARNING),
        (4, "SARJ283", DefaultLevel.WARNING),
    ]
    assert "access_token from ephemeral.google_client_config.here" in findings[0].message
    assert "ephemeral.google_service_account_access_token.build, keeping any instance key" in findings[1].message


def test_terraform_json_distinguishes_data_from_ephemeral() -> None:
    source = """{
  "data": {"google_client_config": {"old": {}}},
  "ephemeral": {"google_client_config": {"current": {}}}
}"""
    (finding,) = PreferEphemeralGoogleToken().check(Path("main.tf.json"), source)
    assert "data.google_client_config.old" in finding.message


def test_skips_other_blocks_and_unparseable_input(subtests: pytest.Subtests) -> None:
    for path, source in [
        ("main.tf", 'ephemeral "google_service_account_access_token" "build" {}'),
        ("main.tf", 'data "google_client_openid_userinfo" "me" {}'),
        ("main.tf", 'data "google_project" "google_client_config" {}'),
        ("main.tf", '# data "google_client_config" "example" {}'),
        ("main.tf", 'locals { example = <<EOT\ndata "google_client_config" "example" {}\nEOT\n}'),
        ("main.tf", 'check "probe" {\n  data "google_client_config" "temporary" {}\n}'),
        ("main.tf", 'data "google_client_config" "broken" {'),
        ("main.tf.json", '{"data": {"google_client_config":'),
        ("README.md", 'data "google_client_config" "example" {}'),
    ]:
        with subtests.test(source=source):
            assert PreferEphemeralGoogleToken().check(Path(path), source) == []


def test_suppression_applies_only_to_the_named_rule(tmp_path: Path) -> None:
    main = tmp_path / "main.tf"
    main.write_text(
        'data "google_client_config" "here" {} # sarj-noqa: SARJ283 -- pending provider upgrade\n'
        'data "google_client_config" "there" {} # sarj-noqa: SARJ278 -- unrelated\n'
    )
    assert [item.line for item in analyze([PreferEphemeralGoogleToken.id], [main])] == [2]
