from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.prefer_write_only_secret import PreferWriteOnlySecret


def test_documented_examples() -> None:
    verify_native_rule(PreferWriteOnlySecret, analyze)


def test_classifies_iterated_hmac_secret(tmp_path: Path) -> None:
    target = tmp_path / "main.tf"
    target.write_text(
        'resource "google_secret_manager_secret_version" "recording_upload" {\n'
        "  for_each = {\n"
        '    "access-id" = google_storage_hmac_key.recording_upload.access_id\n'
        '    "secret"    = google_storage_hmac_key.recording_upload.secret\n'
        "  }\n"
        "  secret_data = each.value\n"
        "}\n"
    )

    (finding,) = analyze([PreferWriteOnlySecret.id], [target])

    assert (finding.code, finding.line, finding.col) == (PreferWriteOnlySecret.code, 6, 3)
    assert "google_storage_hmac_key.recording_upload.secret" in finding.message
    assert "provider-computed secret that stays in Terraform state" in finding.message
    assert "keyless access" in finding.message


@pytest.mark.parametrize(
    ("collection", "value", "expected"),
    [
        (
            '({ slot = (google_storage_hmac_key.key["primary"].secret) })',
            "((each.value))",
            'google_storage_hmac_key.key["primary"].secret',
        ),
        ("{ slot = google_storage_hmac_key.key.access_id }", "each.value", None),
        ("{ slot = google_storage_hmac_key.key.secret }", "each.key", None),
        ("{ slot = google_storage_hmac_key.key.secret }", '"each.value"', None),
        ('{ slot = "google_storage_hmac_key.key.secret" }', "each.value", None),
        ("{ slot = { id = 1, key = google_storage_hmac_key.key.secret } }", "each.value.id", None),
        ("{ slot = length(google_storage_hmac_key.key.secret) }", "each.value", None),
        ("{ slot = 1, slot = google_storage_hmac_key.key.secret }", "each.value", None),
    ],
)
def test_regional_alias_iteration_classifies_only_the_selected_value(
    tmp_path: Path, collection: str, value: str, expected: str | None
) -> None:
    target = tmp_path / "main.tf"
    target.write_text(
        'resource "google_secret_manager_regional_secret_version" "v" {\n'
        "  provider = google.regional\n"
        f"  for_each = {collection}\n"
        f"  secret_data = {value}\n"
        "}\n"
    )

    findings = analyze([PreferWriteOnlySecret.id], [target])

    if expected is None:
        assert findings == []
    else:
        (finding,) = findings
        assert (finding.line, finding.col) == (4, 3)
        assert expected in finding.message
        assert "keyless access" in finding.message


def test_rejects_unbalanced_iteration_source(tmp_path: Path) -> None:
    target = tmp_path / "main.tf"
    target.write_text(
        'resource "google_secret_manager_secret_version" "v" {\n'
        "  for_each = { slot = google_storage_hmac_key.key.secret\n"
        "  secret_data = each.value\n"
        "}\n"
    )

    with pytest.raises(ValueError, match="unbalanced delimiters"):
        analyze([PreferWriteOnlySecret.id], [target])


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
            'resource "google_secret_manager_secret_version" "v" { secret_data = "google_storage_hmac_key.k.secret" }',
            [],
        ),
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
            'resource "google_secret_manager_secret_version" "v" { secret_data = base64decode(google_service_account_key.k.private_key) }',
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
