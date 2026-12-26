from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_iac_lint.rule_base import DefaultLevel
from sarj_iac_lint.rules.require_deletion_protection import PROTECTED_TYPES
from sarj_iac_lint.rules.require_prevent_destroy import (
    IRREPLACEABLE_TYPES,
    RequirePreventDestroyOnIrreplaceable,
)


if TYPE_CHECKING:
    from sarj_iac_lint.rule_base import Diagnostic, RuleExample


_PUBLIC_EXAMPLES = RequirePreventDestroyOnIrreplaceable.public_examples()


def _check(source: str, name: str = "main.tf") -> list[Diagnostic]:
    return RequirePreventDestroyOnIrreplaceable().check(Path(name), source)


@pytest.mark.parametrize(
    "example",
    tuple(_PUBLIC_EXAMPLES.values()),
    ids=tuple(_PUBLIC_EXAMPLES),
)
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:

    findings = RequirePreventDestroyOnIrreplaceable().check(Path(example.focus_path), example.focus_source)

    assert len(findings) == example.expected_count


def test_type_lists_are_disjoint_from_sarj201():
    # A resource must never draw both diagnostics: SARJ201 owns the curated
    # stateful service set; SARJ203 owns the bucket/secret/registry set.
    assert not (IRREPLACEABLE_TYPES & PROTECTED_TYPES)


def test_flags_unguarded_secret():
    src = """
resource "google_secret_manager_secret" "openai_api_key" {
  secret_id = "openai-api-key"
  replication {
    auto {}
  }
}
"""
    diags = _check(src)
    assert len(diags) == 1
    assert "no lifecycle block" in diags[0].message
    assert (diags[0].line, diags[0].col) == (2, 1)


def test_allows_prevent_destroy():
    src = """
resource "google_secret_manager_secret" "app_managed" {
  secret_id = "x"
  lifecycle {
    prevent_destroy = true
  }
}
"""
    assert _check(src) == []


@pytest.mark.parametrize(
    "resource_type",
    [
        "google_storage_bucket",
        "google_secret_manager_secret",
        "google_secret_manager_regional_secret",
        "google_kms_crypto_key",
        "google_artifact_registry_repository",
    ],
)
def test_allows_documented_google_deletion_policy_prevent(resource_type: str):
    src = f"""resource "{resource_type}" "main" {{
  name            = "prod"
  deletion_policy = "PREVENT"
}}
"""
    assert _check(src) == []


@pytest.mark.parametrize(
    "value",
    ['"DELETE"', '"ABANDON"', '"prevent"', '"PrEvEnT"', "PREVENT", "var.deletion_policy", "null"],
)
def test_google_deletion_policy_must_be_literal_prevent(value: str):
    src = f"""resource "google_storage_bucket" "main" {{
  name            = "prod"
  deletion_policy = {value}
}}
"""
    diags = _check(src)
    assert len(diags) == 1
    assert "deletion_policy" in diags[0].message


@pytest.mark.parametrize("resource_type", ["google_secret_manager_secret", "google_secret_manager_regional_secret"])
def test_allows_secret_manager_deletion_protection_true(resource_type: str):
    src = f"""resource "{resource_type}" "main" {{
  secret_id           = "prod"
  deletion_protection = true
}}
"""
    assert _check(src) == []


def test_kms_key_message_names_the_protected_data():
    [diagnostic] = _check('resource "google_kms_crypto_key" "main" {\n  name = "main"\n}\n')
    assert "may protect durable data" in diagnostic.message
    assert "deletion_protection" not in diagnostic.message


def test_kms_key_has_no_deletion_protection_argument():
    source = 'resource "google_kms_crypto_key" "main" {\n  deletion_protection = true\n}\n'
    assert len(_check(source)) == 1


@pytest.mark.parametrize("value", ["false", "var.deletion_protection", "null"])
def test_secret_manager_deletion_protection_must_be_literal_true(value: str):
    src = f"""resource "google_secret_manager_secret" "main" {{
  secret_id           = "prod"
  deletion_protection = {value}
}}
"""
    diags = _check(src)
    assert len(diags) == 1
    assert "deletion_protection" in diags[0].message


def test_lifecycle_guard_overrides_unproven_google_provider_guards():
    src = """resource "google_secret_manager_secret" "main" {
  secret_id           = "prod"
  deletion_policy     = var.deletion_policy
  deletion_protection = false
  lifecycle {
    prevent_destroy = true
  }
}
"""
    assert _check(src) == []


def test_flags_lifecycle_without_prevent_destroy():
    src = """
resource "google_storage_bucket" "b" {
  name = "b"
  lifecycle {
    ignore_changes = [labels]
  }
}
"""
    diags = _check(src)
    assert len(diags) == 1
    assert "without prevent_destroy" in diags[0].message


def test_flags_prevent_destroy_false():
    src = """
resource "google_storage_bucket" "b" {
  name = "b"
  lifecycle {
    prevent_destroy = false
  }
}
"""
    diags = _check(src)
    assert len(diags) == 1
    assert "prevent_destroy = false" in diags[0].message


def test_force_destroy_true_is_not_a_disposable_exemption():
    src = """
resource "google_storage_bucket" "scratch" {
  name          = "scratch"
  force_destroy = true
}
"""
    [diagnostic] = _check(src)
    assert "allowing contained data to be deleted" in diagnostic.message


def test_force_destroy_true_is_not_an_aws_disposable_exemption():
    src = """
resource "aws_s3_bucket" "scratch" {
  force_destroy = true
}
"""
    [diagnostic] = _check(src)
    assert "allowing contained data to be deleted" in diagnostic.message


def test_force_destroy_expression_does_not_exempt():
    src = """
resource "google_storage_bucket" "recordings" {
  name          = "recordings"
  force_destroy = !var.enable_deletion_protection
}
"""
    diags = _check(src)
    assert len(diags) == 1
    assert "destructive behavior is unresolved" in diags[0].message


@pytest.mark.parametrize("value", ["null", "NULL", "var.force_destroy", "local.disposable"])
def test_null_or_unknown_force_destroy_does_not_exempt(value: str):
    src = f"""resource "google_storage_bucket" "recordings" {{
  name          = "recordings"
  force_destroy = {value}
}}
"""
    diags = _check(src)
    assert len(diags) == 1
    assert "destructive behavior is unresolved" in diags[0].message


def test_explicit_force_destroy_false_does_not_exempt():
    # That is the provider default and is silent at plan time.
    src = """
resource "google_storage_bucket" "blob" {
  name          = "blob"
  force_destroy = false
}
"""
    assert len(_check(src)) == 1


def test_terraform_managed_version_does_not_replace_destroy_protection():
    src = """
resource "google_secret_manager_secret" "db_password" {
  secret_id = "db-password"
}

resource "google_secret_manager_secret_version" "db_password" {
  secret      = google_secret_manager_secret.db_password.id
  secret_data = random_password.db.result
}
"""
    assert len(_check(src)) == 1


def test_version_for_a_different_secret_does_not_exempt():
    src = """
resource "google_secret_manager_secret" "unmanaged" {
  secret_id = "unmanaged"
}

resource "google_secret_manager_secret" "managed" {
  secret_id = "managed"
}

resource "google_secret_manager_secret_version" "managed" {
  secret      = google_secret_manager_secret.managed.id
  secret_data = var.value
}
"""
    diags = _check(src)
    assert len(diags) == 2


def test_version_guard_does_not_exempt_buckets():
    src = """
resource "google_storage_bucket" "b" {
  name = "b"
}

resource "google_secret_manager_secret_version" "v" {
  secret = google_secret_manager_secret.other.id
}
"""
    assert len(_check(src)) == 1


def test_ignores_types_with_their_own_deletion_protection():
    src = 'resource "google_sql_database_instance" "main" {\n  name = "prod"\n}\n'
    assert _check(src) == []


def test_ignores_non_tf_files():
    src = 'resource "google_secret_manager_secret" "s" {\n}\n'
    assert _check(src, name="notes.txt") == []


def test_tf_json_is_explicitly_out_of_scope():
    source = '{"resource":{"aws_s3_bucket":{"main":{"force_destroy":false}}}}'

    assert _check(source, name="main.tf.json") == []


def test_flags_each_unguarded_resource():
    src = """
resource "google_secret_manager_secret" "a" {
  secret_id = "a"
}
resource "google_artifact_registry_repository" "b" {
  repository_id = "b"
  lifecycle {
    prevent_destroy = true
  }
}
resource "google_storage_bucket" "c" {
  name = "c"
}
"""
    assert [d.line for d in _check(src)] == [2, 11]


@pytest.mark.parametrize("resource_type", sorted(IRREPLACEABLE_TYPES))
def test_every_irreplaceable_type_is_wired_in(resource_type: str):
    src = f'resource "{resource_type}" "example" {{\n  name = "example"\n}}\n'
    diags = _check(src)
    assert len(diags) == 1
    assert diags[0].code == "SARJ203"
    assert resource_type in diags[0].message


@pytest.mark.parametrize("resource_type", sorted(IRREPLACEABLE_TYPES))
def test_prevent_destroy_guards_every_irreplaceable_type(resource_type: str):
    src = f'resource "{resource_type}" "example" {{\n  name = "example"\n  lifecycle {{\n    prevent_destroy = true\n  }}\n}}\n'
    assert _check(src) == []


def test_the_curated_set_is_exactly_this():
    expected = {
        "google_storage_bucket",
        "google_secret_manager_secret",
        "google_secret_manager_regional_secret",
        "google_kms_crypto_key",
        "google_artifact_registry_repository",
        "aws_s3_bucket",
        "aws_secretsmanager_secret",
        "aws_ecr_repository",
        "azurerm_storage_account",
        "azurerm_key_vault",
        "azurerm_container_registry",
    }
    assert expected == IRREPLACEABLE_TYPES


def test_non_hcl_boolean_prevent_destroy_does_not_guard():
    src = """
resource "aws_s3_bucket" "artifacts" {
  bucket = "artifacts"
  lifecycle {
    prevent_destroy = TRUE
  }
}
"""
    assert len(_check(src)) == 1


def test_force_delete_true_on_ecr_is_destructive_evidence():
    source = 'resource "aws_ecr_repository" "images" {\n  force_delete = true\n}\n'
    [diagnostic] = _check(source)
    assert "force_delete = true" in diagnostic.message


def test_provider_guard_can_protect_force_enabled_bucket():
    source = """
resource "google_storage_bucket" "records" {
  name            = "records"
  force_destroy   = true
  deletion_policy = "PREVENT"
}
"""
    assert _check(source) == []


def test_unsupported_force_destroy_cannot_silence_secret_rule():
    source = 'resource "google_secret_manager_secret" "main" {\n  force_destroy = true\n}\n'
    assert len(_check(source)) == 1


@pytest.mark.parametrize("name", ["terragrunt.hcl", "tests/fixtures/main.tf", "generated/main.tf"])
def test_non_terraform_and_fixture_inputs_are_excluded(name: str):
    source = 'resource "aws_s3_bucket" "records" {\n}\n'
    assert _check(source, name=name) == []


def test_excessively_nested_malformed_hcl_abstains():
    assert _check("x {" * 130 + "}" * 130) == []


def test_lifecycle_limitation_is_documented():
    documentation = RequirePreventDestroyOnIrreplaceable.documentation
    assert documentation is not None
    limitations = " ".join(documentation.limitations)
    assert "does not survive removal" in limitations


def test_an_uppercase_force_destroy_false_still_does_not_exempt():
    src = 'resource "aws_s3_bucket" "blob" {\n  bucket        = "blob"\n  force_destroy = FALSE\n}\n'
    assert len(_check(src)) == 1


@pytest.mark.parametrize("value", [r'"\u0050REVENT"', r'("\U00000050REVENT")'])
def test_encoded_prevent_policy_preserves_provider_guard(value: str) -> None:
    source = f'resource "google_storage_bucket" "records" {{\n  deletion_policy = {value}\n}}'
    assert _check(source) == []


@pytest.mark.parametrize(
    ("resource_type", "attr"),
    [
        ("google_storage_bucket", "force_destroy"),
        ("aws_s3_bucket", "force_destroy"),
        ("aws_ecr_repository", "force_delete"),
    ],
)
def test_unresolved_destructive_option_without_guard_remains_error(resource_type: str, attr: str) -> None:
    src = f"""
resource "{resource_type}" "records" {{
  name   = "records"
  {attr} = var.{attr}
}}
"""
    [diag] = _check(src)
    assert diag.severity is DefaultLevel.ERROR


def test_unresolved_force_destroy_with_prevent_destroy_false_remains_error() -> None:
    src = """
resource "google_storage_bucket" "records" {
  name          = var.bucket_name
  location      = var.region
  force_destroy = var.force_destroy

  lifecycle {
    prevent_destroy = false
  }
}
"""
    [diag] = _check(src)
    assert diag.severity is DefaultLevel.ERROR


@pytest.mark.parametrize(
    "guard_snippet",
    [
        "deletion_policy = var.policy",
        'deletion_policy = "ABANDON"',
        "lifecycle {\n    prevent_destroy = var.protect\n  }",
    ],
)
def test_unresolved_deletion_guard_with_dynamic_force_destroy_is_warning(guard_snippet: str) -> None:
    src = f"""
resource "google_storage_bucket" "records" {{
  name          = var.bucket_name
  force_destroy = var.force_destroy
  {guard_snippet}
}}
"""
    [diag] = _check(src)
    assert diag.severity is DefaultLevel.WARNING


@pytest.mark.parametrize(
    "source",
    [
        """
resource "google_storage_bucket" "records" {
  name            = var.bucket_name
  location        = var.region
  force_destroy   = true
  deletion_policy = null
}
""",
        """
resource "google_storage_bucket" "records" {
  name            = var.bucket_name
  location        = var.region
  force_destroy   = true
  deletion_policy = ""
}
""",
        """
resource "google_secret_manager_secret" "api_key" {
  secret_id           = "api-key"
  deletion_protection = null
}
""",
        """
resource "google_secret_manager_secret" "api_key" {
  secret_id           = "api-key"
  deletion_protection = "false"
}
""",
        """
resource "google_storage_bucket" "records" {
  name = var.bucket_name
  lifecycle {
    prevent_destroy = null
  }
}
""",
        """
resource "google_storage_bucket" "records" {
  name = var.bucket_name
  lifecycle {
    prevent_destroy = "false"
  }
}
""",
    ],
)
def test_literal_null_and_quoted_false_guards_remain_error(source: str) -> None:
    [diag] = _check(source)
    assert diag.severity is DefaultLevel.ERROR
