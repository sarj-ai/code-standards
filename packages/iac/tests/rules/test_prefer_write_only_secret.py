from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.prefer_write_only_secret import PreferWriteOnlySecret


def test_documented_examples() -> None:
    verify_native_rule(PreferWriteOnlySecret, analyze)


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ('resource "random_password" "db" { length = 32 }', ["saves its result"]),
        ('ephemeral "random_password" "db" { length = 32 }', []),
        (
            'resource "google_secret_manager_secret_version" "v" { secret_data = random_password.db.result }',
            ["secret_data saves"],
        ),
        ('resource "google_secret_manager_secret_version" "v" { secret_data = var.password }', ["secret_data saves"]),
        ('resource "google_secret_manager_secret_version" "v" { secret_data = var.public_ca }', []),
        ('resource "google_secret_manager_secret_version" "v" { secret_data = "literal" }', []),
        (
            'resource "google_secret_manager_secret_version" "v" {\n  for_each = random_password.db\n  secret_data = each.value.result\n}',
            ["secret_data saves"],
        ),
        (
            'resource "google_secret_manager_secret_version" "v" { secret_data = google_storage_hmac_key.k.access_id }',
            [],
        ),
        (
            'resource "google_secret_manager_secret_version" "v" { secret_data = google_redis_instance.r[0].auth_string }',
            ["provider-computed"],
        ),
        (
            'resource "google_secret_manager_secret_version" "v" {\n  secret_data = var.password\n  lifecycle { ignore_changes = [secret_data] }\n}',
            [],
        ),
    ],
)
def test_reports_secrets_saved_in_state(tmp_path: Path, body: str, expected: list[str]) -> None:
    (tmp_path / "variables.tf").write_text(
        'variable "password" {\n  type = string\n  sensitive = true\n}\nvariable "public_ca" { type = string }\n'
    )
    (tmp_path / "main.tf").write_text(body + "\n")

    found = analyze([PreferWriteOnlySecret.id], [tmp_path / "main.tf"])

    assert [next(text for text in expected if text in d.message) for d in found] == expected
