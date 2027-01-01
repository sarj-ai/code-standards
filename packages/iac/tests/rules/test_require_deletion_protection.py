from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_iac_lint.rule_base import DefaultLevel
from sarj_iac_lint.rules.require_deletion_protection import PROTECTED_TYPES, RequireDeletionProtection


if TYPE_CHECKING:
    from sarj_iac_lint.rule_base import Diagnostic, RuleExample


_PUBLIC_EXAMPLES = RequireDeletionProtection.public_examples()


def _check(source: str, name: str = "main.tf") -> list[Diagnostic]:
    return RequireDeletionProtection().check(Path(name), source)


@pytest.mark.parametrize(
    "example",
    tuple(_PUBLIC_EXAMPLES.values()),
    ids=tuple(_PUBLIC_EXAMPLES),
)
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:

    findings = RequireDeletionProtection().check(Path(example.focus_path), example.focus_source)

    assert len(findings) == example.expected_count


def test_accepts_documented_protected_cloud_sql_default():
    src = """
resource "google_sql_database_instance" "main" {
  name = "prod"
}
"""
    assert _check(src) == []


def test_google_sql_database_requires_a_deletion_guard():
    src = """
resource "google_sql_database" "app" {
  name     = "app"
  instance = google_sql_database_instance.main.name
}
"""
    diags = _check(src)
    assert len(diags) == 1
    assert "google_sql_database" in diags[0].message


def test_google_sql_database_accepts_exact_prevent_policy():
    src = """
resource "google_sql_database" "app" {
  name            = "app"
  instance        = google_sql_database_instance.main.name
  deletion_policy = "PREVENT"
}
"""
    assert _check(src) == []


def test_google_sql_database_accepts_lifecycle_prevent_destroy():
    src = """
resource "google_sql_database" "app" {
  name     = "app"
  instance = google_sql_database_instance.main.name
  lifecycle {
    prevent_destroy = true
  }
}
"""
    assert _check(src) == []


@pytest.mark.parametrize("value", ['"DELETE"', '"ABANDON"', '"prevent"', "PREVENT", "var.policy"])
def test_google_sql_database_rejects_unproven_deletion_policy(value: str):
    src = f"""resource "google_sql_database" "app" {{
  name            = "app"
  instance        = google_sql_database_instance.main.name
  deletion_policy = {value}
}}
"""
    diags = _check(src)
    assert len(diags) == 1
    assert "deletion_policy" in diags[0].message


def test_google_sql_database_does_not_accept_an_unsupported_boolean_guard():
    src = """
resource "google_sql_database" "app" {
  name                = "app"
  instance            = google_sql_database_instance.main.name
  deletion_protection = true
}
"""
    assert len(_check(src)) == 1


def test_flags_variable_gated_protection_as_unverifiable():
    src = """
resource "google_sql_database_instance" "logto" {
  deletion_protection = var.gke_deletion_protection
}
"""
    diags = _check(src)
    assert len(diags) == 1
    assert "not a literal true" in diags[0].message


def test_allows_prevent_destroy_lifecycle():
    src = """
resource "google_container_cluster" "data" {
  name = "data"
  lifecycle {
    prevent_destroy = true
  }
}
"""
    assert _check(src) == []


def test_redis_is_protected_when_deletion_protection_is_omitted():
    src = """
resource "google_redis_instance" "cache" {
  name           = "session-cache"
  memory_size_gb = 4
}
"""
    assert _check(src) == []


def test_redis_explicit_false_is_unprotected():
    src = """
resource "google_redis_instance" "cache" {
  name                = "session-cache"
  deletion_protection = false
}
"""
    diags = _check(src)
    assert len(diags) == 1
    assert "deletion_protection = false" in diags[0].message


@pytest.mark.parametrize("resource_type", ["google_redis_instance", "google_filestore_instance"])
def test_provider_deletion_policy_prevent_is_protection(resource_type: str):
    protection = "deletion_protection = false" if resource_type == "google_redis_instance" else ""
    src = f"""resource "{resource_type}" "main" {{
  name = "prod"
  {protection}
  deletion_policy = "PREVENT"
}}
"""
    assert _check(src) == []


@pytest.mark.parametrize(
    "resource_type",
    [
        "google_bigquery_dataset",
        "google_bigquery_table",
        "google_bigtable_instance",
        "google_container_cluster",
        "google_filestore_instance",
        "google_redis_instance",
        "google_spanner_database",
        "google_sql_database_instance",
    ],
)
def test_current_google_provider_deletion_policy_prevent_is_protection(resource_type: str):
    src = f"""resource "{resource_type}" "main" {{
  name                = "prod"
  deletion_protection = false
  deletion_policy     = "PREVENT"
}}
"""
    assert _check(src) == []


@pytest.mark.parametrize(
    "value",
    ['"DELETE"', '"ABANDON"', '"prevent"', '"PrEvEnT"', "PREVENT", "var.deletion_policy", "null"],
)
def test_google_deletion_policy_must_be_literal_prevent(value: str):
    src = f"""resource "google_sql_database_instance" "main" {{
  name            = "prod"
  deletion_policy = {value}
}}
"""
    diags = _check(src)
    assert len(diags) == 1
    assert "deletion_policy" in diags[0].message


def test_alloydb_force_deletion_policy_is_not_mistaken_for_protection():
    src = """resource "google_alloydb_cluster" "main" {
  cluster_id      = "prod"
  deletion_policy = "FORCE"
}
"""
    assert len(_check(src)) == 1


def test_alloydb_deletion_policy_drops_the_provider_default(subtests: pytest.Subtests):
    for policy in ('"FORCE"', '"DEFAULT"', "null", "var.policy", '"FORCE"\n  deletion_protection = null'):
        with subtests.test(policy):
            [diag] = _check(f'resource "google_alloydb_cluster" "main" {{\n  deletion_policy = {policy}\n}}\n')
            assert diag.severity is DefaultLevel.ERROR


@pytest.mark.parametrize("resource_type", ["google_alloydb_cluster", "google_spanner_database"])
def test_null_guard_with_a_protected_default_is_advisory(resource_type: str):
    [diag] = _check(f'resource "{resource_type}" "main" {{\n  deletion_protection = null\n}}\n')
    assert diag.severity is DefaultLevel.WARNING


@pytest.mark.parametrize("value", ["false", "null", "var.drop_protection"])
def test_spanner_drop_protection_does_not_undo_the_provider_default(value: str):
    source = 'resource "google_spanner_database" "main" {\n  enable_drop_protection = VALUE\n}\n'
    assert _check(source.replace("VALUE", value)) == []
    [diag] = _check(source.replace("VALUE", f"{value}\n  deletion_protection = false"))
    assert "deletion_protection = false" in diag.message


def test_spanner_delete_policy_is_not_covered_by_the_provider_default():
    [diag] = _check('resource "google_spanner_database" "main" {\n  deletion_policy = "DELETE"\n}\n')
    assert diag.severity is DefaultLevel.ERROR


def test_external_dataset_holds_no_rows():
    reference = '  external_dataset_reference {\n    external_source = "google-cloudspanner:/projects/p"\n  }\n'
    assert _check(f'resource "google_bigquery_dataset" "main" {{\n{reference}}}\n') == []
    assert (
        len(_check(f'resource "google_bigtable_instance" "main" {{\n  deletion_protection = false\n{reference}}}')) == 1
    )


@pytest.mark.parametrize("child", ["view", "external_data_configuration", "external_catalog_dataset_options"])
def test_dataset_with_another_child_is_reported(child: str):
    assert len(_check(f'resource "google_bigquery_dataset" "main" {{\n  {child} {{}}\n}}\n')) == 1


def test_memcached_cluster_holds_no_durable_data():
    assert _check('resource "aws_elasticache_cluster" "main" {\n  engine = "memcached"\n}\n') == []


def test_cache_that_may_be_durable_is_reported(subtests: pytest.Subtests):
    for resource_type, engine in (
        ("aws_elasticache_cluster", '"redis"'),
        ("aws_elasticache_cluster", '"valkey"'),
        ("aws_elasticache_cluster", "var.engine"),
        ("aws_elasticache_cluster", 'var.redis ? "redis" : "memcached"'),
        ("aws_elasticache_cluster", "null"),
        ("aws_elasticache_replication_group", '"memcached"'),
    ):
        with subtests.test(resource_type=resource_type, engine=engine):
            assert len(_check(f'resource "{resource_type}" "main" {{\n  engine = {engine}\n}}\n')) == 1


def test_filestore_requires_a_deletion_guard():
    src = """
resource "google_filestore_instance" "files" {
  name = "prod-files"
}
"""
    assert len(_check(src)) == 1


def test_filestore_deletion_protection_enabled_is_accepted():
    src = """
resource "google_filestore_instance" "files" {
  name                        = "prod-files"
  deletion_protection_enabled = true
}
"""
    assert _check(src) == []


def test_dynamodb_deletion_protection_enabled_is_accepted():
    src = """
resource "aws_dynamodb_table" "data" {
  deletion_protection_enabled = true
}
"""
    assert _check(src) == []


@pytest.mark.parametrize("value", ["false", "var.guard"])
def test_literal_prevent_destroy_overrides_an_unproven_provider_guard(value: str):
    src = f"""resource "google_container_cluster" "data" {{
  deletion_protection = {value}
  lifecycle {{
    prevent_destroy = true
  }}
}}"""
    assert _check(src) == []


def test_flags_explicitly_disabled():
    src = """
resource "google_container_cluster" "primary" {
  deletion_protection = false
}
"""
    diags = _check(src)
    assert len(diags) == 1
    assert "false" in diags[0].message


def test_allows_protection_enabled():
    src = """
resource "google_sql_database_instance" "main" {
  name                = "prod"
  deletion_protection = true
}
"""
    assert _check(src) == []


def test_ignores_unprotected_resource_types():
    src = """
resource "google_storage_bucket_object" "x" {
  name = "y"
}
"""
    assert _check(src) == []


def test_handles_nested_blocks():
    src = """
resource "google_container_cluster" "primary" {
  node_config {
    machine_type = "e2-medium"
  }
  deletion_protection = true
}
"""
    assert _check(src) == []


def test_flags_each_unprotected_instance():
    src = """
resource "aws_db_instance" "a" {
  engine = "postgres"
}
resource "aws_db_instance" "b" {
  deletion_protection = true
}
"""
    assert len(_check(src)) == 1


def test_ignores_non_tf_files():
    src = 'resource "google_sql_database_instance" "main" {\n}\n'
    assert _check(src, name="notes.txt") == []


def test_brace_in_string_does_not_truncate_block():
    # A `}` inside a string must not end the block early and produce a phantom
    # "no deletion_protection" FP — the protected value comes after it.
    src = """
resource "google_sql_database_instance" "main" {
  description         = "closes with }"
  deletion_protection = true
}
"""
    assert _check(src) == []


def test_quoted_false_is_disabled():
    src = """
resource "google_sql_database_instance" "main" {
  deletion_protection = "false"
}
"""
    diags = _check(src)
    assert len(diags) == 1
    assert "false" in diags[0].message


def test_quoted_true_is_not_a_boolean_guard():
    src = """
resource "google_sql_database_instance" "main" {
  deletion_protection = "true"
}
"""
    assert len(_check(src)) == 1


def test_heredoc_brace_does_not_truncate_block():
    src = """
resource "google_sql_database_instance" "main" {
  user_labels = jsonencode({})
  startup     = <<-EOT
    if true; then echo "}"; fi
  EOT
  deletion_protection = true
}
"""
    assert _check(src) == []


def test_flags_newly_allowlisted_dynamodb():
    src = """
resource "aws_dynamodb_table" "sessions" {
  name = "sessions"
}
"""
    assert len(_check(src)) == 1


def test_flags_newly_allowlisted_azurerm_server():
    src = """
resource "azurerm_postgresql_flexible_server" "db" {
  name = "db"
}
"""
    assert len(_check(src)) == 1


def test_accepts_cloud_sql_api_side_protection():
    src = """
resource "google_sql_database_instance" "nested_only" {
  name = "prod"
  settings {
    tier                        = "db-f1-micro"
    deletion_protection_enabled = true
  }
}
"""
    assert _check(src) == []


def test_api_side_true_protects_even_when_terraform_guard_is_false():
    src = """
resource "google_sql_database_instance" "main" {
  settings {
    deletion_protection_enabled = true
  }
  deletion_protection = false
}
"""
    assert _check(src) == []


def test_top_level_flag_alongside_nested_one_is_protected():
    # The shape both real corpus Cloud SQL instances use.
    src = """
resource "google_sql_database_instance" "main" {
  deletion_protection = true
  settings {
    deletion_protection_enabled = true
  }
}
"""
    assert _check(src) == []


def _dynamic_settings_instance(for_each: str, guard: str = "true") -> str:
    return f"""
resource "google_sql_database_instance" "main" {{
  deletion_protection = false
  settings {{
    tier                        = "db-custom-1-3840"
    deletion_protection_enabled = false
  }}
  dynamic "settings" {{
    for_each = {for_each}
    content {{
      tier                        = "db-custom-1-3840"
      deletion_protection_enabled = {guard}
    }}
  }}
}}
"""


@pytest.mark.parametrize("for_each", ["[]", "{}", "( [ ] )", "var.on ? [] : {}"])
def test_api_flag_in_an_empty_dynamic_settings_does_not_protect(for_each: str):
    [diag] = _check(_dynamic_settings_instance(for_each))
    assert "deletion_protection = false" in diag.message
    assert diag.severity is DefaultLevel.ERROR


@pytest.mark.parametrize("for_each", ["[1]", '{ main = "db" }', "var.on ? [true] : [1]"])
def test_api_flag_in_an_emitted_dynamic_settings_protects(for_each: str):
    assert _check(_dynamic_settings_instance(for_each).replace("deletion_protection_enabled = false", "")) == []


@pytest.mark.parametrize(
    ("for_each", "guard"),
    [
        ("var.on ? [1] : []", "true"),
        ("var.settings", "true"),
        ("[for s in var.settings : s]", "true"),
        ("[1] + [2]", "true"),
        ("[1]", "var.protected"),
    ],
)
def test_possible_dynamic_api_flag_is_advisory(for_each: str, guard: str):
    [diag] = _check(_dynamic_settings_instance(for_each, guard))
    assert diag.severity is DefaultLevel.WARNING


def test_opposing_dynamic_settings_branches_are_advisory():
    src = """
resource "google_sql_database_instance" "main" {
  deletion_protection = false
  dynamic "settings" {
    for_each = var.protect ? [1] : []
    content {
      deletion_protection_enabled = true
    }
  }
  dynamic "settings" {
    for_each = var.protect ? [] : [1]
    content {
      deletion_protection_enabled = false
    }
  }
}
"""
    [diag] = _check(src)
    assert (diag.line, diag.col, diag.severity) == (2, 1, DefaultLevel.WARNING)


def test_static_api_flag_protects_beside_an_unknown_dynamic_settings():
    src = """
resource "google_sql_database_instance" "main" {
  deletion_protection = false
  dynamic "settings" {
    for_each = var.settings
    content {
      deletion_protection_enabled = false
    }
  }
  settings {
    deletion_protection_enabled = true
  }
}
"""
    assert _check(src) == []


def test_api_flag_outside_settings_scope_does_not_protect():
    src = """
resource "google_sql_database_instance" "main" {
  deletion_protection = false
  settings {
    ip_configuration {
      deletion_protection_enabled = true
    }
    # deletion_protection_enabled = true
  }
}
"""
    assert len(_check(src)) == 1


def test_prevent_destroy_outside_lifecycle_does_not_protect():
    src = """
resource "aws_db_instance" "x" {
  engine = "postgres"
  restore_to_point_in_time {
    prevent_destroy = true
  }
}
"""
    diags = _check(src)
    assert len(diags) == 1
    assert "no deletion_protection" in diags[0].message


def test_prevent_destroy_in_a_nested_lifecycle_does_not_protect():
    src = """
resource "aws_db_instance" "x" {
  engine = "postgres"
  restore_to_point_in_time {
    lifecycle {
      prevent_destroy = true
    }
  }
}
"""
    assert len(_check(src)) == 1


def test_prevent_destroy_false_does_not_protect():
    src = """
resource "google_bigquery_dataset" "d" {
  dataset_id = "d"
  lifecycle {
    prevent_destroy = false
  }
}
"""
    assert len(_check(src)) == 1


def test_lifecycle_without_prevent_destroy_does_not_protect():
    src = """
resource "google_bigquery_dataset" "d" {
  dataset_id = "d"
  lifecycle {
    ignore_changes = [labels]
  }
}
"""
    assert len(_check(src)) == 1


def test_multiline_expression_value_is_unverifiable():
    src = """
resource "google_sql_database_instance" "main" {
  deletion_protection = (
    var.env == "prod"
  )
}
"""
    diags = _check(src)
    assert len(diags) == 1
    assert "not a literal true" in diags[0].message


def test_multiline_false_is_disabled():
    # The old regex captured only the trailing `(` and passed every multi-line
    # value, including this one.
    src = """
resource "aws_rds_cluster" "c" {
  deletion_protection = (
    false
  )
}
"""
    diags = _check(src)
    assert len(diags) == 1
    assert "deletion_protection = false" in diags[0].message


def test_commented_out_protection_does_not_change_safe_provider_default():
    src = """
resource "google_sql_database_instance" "main" {
  # deletion_protection = true
  name = "prod"
}
"""
    assert _check(src) == []


def test_false_inside_a_heredoc_does_not_disable():
    src = """
resource "google_sql_database_instance" "main" {
  deletion_protection = true
  startup = <<-EOT
    deletion_protection = false
  EOT
}
"""
    assert _check(src) == []


def test_reports_the_resource_line_and_column():
    src = 'resource "aws_db_instance" "main" {\n  engine = "postgres"\n}\n'
    (diag,) = _check(src)
    assert (diag.line, diag.col) == (1, 1)


def test_allows_bigquery_view_without_deletion_protection():
    src = """
resource "google_bigquery_table" "daily_active_users" {
  dataset_id = "analytics"
  table_id   = "daily_active_users"
  view {
    query          = "SELECT user_id FROM `proj.analytics.events`"
    use_legacy_sql = false
  }
}
"""
    assert _check(src) == []


def test_allows_bigquery_materialized_view_without_deletion_protection():
    src = """
resource "google_bigquery_table" "rollup" {
  dataset_id = "analytics"
  materialized_view {
    query = "SELECT 1"
  }
}
"""
    assert _check(src) == []


def test_allows_unprotected_bigquery_external_table():
    src = """
resource "google_bigquery_table" "completions" {
  dataset_id          = "telemetry"
  deletion_protection = false
  external_data_configuration {
    autodetect    = true
    source_format = "NEWLINE_DELIMITED_JSON"
    source_uris   = ["gs://logs/completions/*"]
  }
}
"""
    assert _check(src) == []


def test_reports_unprotected_bigquery_table_that_can_hold_rows(subtests: pytest.Subtests):
    children = {
        "native table": "",
        "dynamic external configuration": """  dynamic "external_data_configuration" {
    for_each = var.external
    content {
      autodetect = true
    }
  }
""",
        "managed Iceberg table": """  biglake_configuration {
    storage_uri = "gs://lake/events"
  }
""",
    }
    for name, child in children.items():
        with subtests.test(name):
            src = f"""resource "google_bigquery_table" "events" {{
  deletion_protection = false
{child}}}
"""
            [finding] = _check(src)

            assert "deletion_protection = false" in finding.message


def test_external_configuration_exempts_only_bigquery_tables():
    src = """resource "google_bigtable_instance" "events" {
  deletion_protection = false
  external_data_configuration {}
}
"""
    assert len(_check(src)) == 1


def test_accepts_bigquery_table_protected_provider_default():
    src = """
resource "google_bigquery_table" "events" {
  dataset_id = "analytics"
  table_id   = "events"
  schema     = file("schema.json")
}
"""
    assert _check(src) == []


def test_accepts_bigquery_table_default_with_nested_view_named_block():
    src = """
resource "google_bigquery_table" "events" {
  dataset_id = "analytics"
  external_data_configuration {
    view {
      query = "SELECT 1"
    }
  }
}
"""
    assert _check(src) == []


@pytest.mark.parametrize("value", ["null", "NULL", "var.guard", "local.guard", "true && var.guard"])
def test_flags_null_or_unverifiable_protection(value: str):
    src = f"""resource "google_sql_database_instance" "main" {{
  deletion_protection = {value}
}}
"""
    diags = _check(src)
    assert len(diags) == 1
    assert "not a literal true" in diags[0].message


def test_tf_json_is_explicitly_out_of_scope():
    source = '{"resource":{"aws_db_instance":{"main":{"deletion_protection":false}}}}'

    assert _check(source, name="main.tf.json") == []


@pytest.mark.parametrize("name", ["policy.hcl", "tests/fixtures/main.tf", "generated/main.tf"])
def test_non_terraform_and_fixture_inputs_are_excluded(name: str):
    source = 'resource "aws_db_instance" "main" {\n  engine = "postgres"\n}\n'
    assert _check(source, name=name) == []


def test_malformed_excessively_nested_hcl_abstains():
    assert _check("x {" * 130 + "}" * 130) == []


@pytest.mark.parametrize(
    ("resource_type", "unsupported_guard"),
    [
        ("aws_db_instance", "deletion_protection_enabled"),
        ("aws_dynamodb_table", "deletion_protection"),
        ("aws_elasticache_cluster", "deletion_protection"),
        ("azurerm_postgresql_flexible_server", "deletion_protection"),
    ],
)
def test_unsupported_provider_guard_spelling_does_not_silence_rule(resource_type: str, unsupported_guard: str):
    source = f'resource "{resource_type}" "main" {{\n  {unsupported_guard} = true\n}}\n'
    assert len(_check(source)) == 1


def test_lifecycle_message_explains_resource_removal_limit():
    [diagnostic] = _check('resource "aws_elasticache_cluster" "main" {\n}\n')
    assert "removing the resource block removes this guard" in diagnostic.message


def test_accepts_bigtable_instance_protected_provider_default():
    src = """
resource "google_bigtable_instance" "main" {
  name = "prod"
}
"""
    assert _check(src) == []


@pytest.mark.parametrize("value", ["FALSE", "False", "fAlSe", '"FALSE"', "( FALSE )"])
def test_non_hcl_boolean_false_does_not_satisfy_protection(value: str):
    src = f'resource "google_sql_database_instance" "main" {{\n  deletion_protection = {value}\n}}\n'
    diags = _check(src)
    assert len(diags) == 1
    assert "not a literal true" in diags[0].message


@pytest.mark.parametrize("value", ["TRUE", "True", '"TRUE"'])
def test_non_hcl_boolean_true_does_not_satisfy_protection(value: str):
    src = f'resource "google_sql_database_instance" "main" {{\n  deletion_protection = {value}\n}}\n'
    assert len(_check(src)) == 1


def test_non_hcl_boolean_prevent_destroy_does_not_protect():
    src = """
resource "google_bigquery_dataset" "warehouse" {
  dataset_id = "warehouse"
  lifecycle {
    prevent_destroy = TRUE
  }
}
"""
    assert len(_check(src)) == 1


@pytest.mark.parametrize("resource_type", sorted(PROTECTED_TYPES))
def test_every_protected_type_is_wired_in(resource_type: str):
    src = f'resource "{resource_type}" "example" {{\n  name = "example"\n}}\n'
    diags = _check(src)
    if resource_type in {
        "google_alloydb_cluster",
        "google_bigquery_table",
        "google_bigtable_instance",
        "google_container_cluster",
        "google_redis_instance",
        "google_spanner_database",
        "google_sql_database_instance",
    }:
        assert diags == []
    else:
        assert len(diags) == 1
        assert diags[0].code == "SARJ201"
        assert resource_type in diags[0].message


def test_the_curated_set_is_exactly_this():
    expected = {
        "google_sql_database_instance",
        "google_container_cluster",
        "google_bigquery_table",
        "google_bigquery_dataset",
        "google_spanner_database",
        "google_sql_database",
        "google_alloydb_cluster",
        "google_bigtable_instance",
        "google_redis_instance",
        "google_filestore_instance",
        "aws_db_instance",
        "aws_rds_cluster",
        "aws_rds_global_cluster",
        "aws_redshift_cluster",
        "aws_dynamodb_table",
        "aws_elasticache_replication_group",
        "aws_elasticache_cluster",
        "aws_docdb_cluster",
        "aws_neptune_cluster",
        "azurerm_postgresql_flexible_server",
        "azurerm_postgresql_server",
        "azurerm_mysql_flexible_server",
        "azurerm_mysql_server",
        "azurerm_mssql_server",
        "azurerm_mssql_database",
        "azurerm_cosmosdb_account",
    }
    assert expected == PROTECTED_TYPES


@pytest.mark.parametrize("value", [r'"\u0050REVENT"', r'("\U00000050REVENT")'])
def test_encoded_prevent_policy_preserves_provider_protection(value: str) -> None:
    source = f'resource "google_sql_database" "main" {{\n  deletion_policy = {value}\n}}'
    assert _check(source) == []


def test_alloydb_cluster_accepts_literal_deletion_protection() -> None:
    src = """
resource "google_alloydb_cluster" "ledger" {
  cluster_id          = "ledger-primary"
  deletion_protection = true
}
"""
    assert _check(src) == []


def test_alloydb_cluster_flags_disabled_and_dynamic_deletion_protection() -> None:
    disabled = """
resource "google_alloydb_cluster" "ledger" {
  cluster_id          = "ledger-primary"
  deletion_protection = false
}
"""
    [disabled_diag] = _check(disabled)
    assert disabled_diag.severity is DefaultLevel.ERROR
    assert "deletion_protection = false" in disabled_diag.message

    dynamic = """
resource "google_alloydb_cluster" "ledger" {
  cluster_id          = "ledger-primary"
  deletion_protection = var.deletion_protection
}
"""
    [dynamic_diag] = _check(dynamic)
    assert dynamic_diag.severity is DefaultLevel.WARNING
    assert "not a literal true" in dynamic_diag.message


def test_spanner_database_accepts_enable_drop_protection() -> None:
    src = """
resource "google_spanner_database" "orders" {
  instance               = var.spanner_instance
  name                   = "orders"
  enable_drop_protection = true
}
"""
    assert _check(src) == []


def test_spanner_database_either_literal_true_guard_protects() -> None:
    drop_prot_only = """
resource "google_spanner_database" "orders" {
  instance               = var.spanner_instance
  name                   = "orders"
  deletion_protection    = false
  enable_drop_protection = true
}
"""
    assert _check(drop_prot_only) == []

    tf_prot_only = """
resource "google_spanner_database" "orders" {
  instance               = var.spanner_instance
  name                   = "orders"
  deletion_protection    = true
  enable_drop_protection = false
}
"""
    assert _check(tf_prot_only) == []


def test_spanner_database_dynamic_drop_protection_beside_false_deletion_protection_is_warning() -> None:
    src = """
resource "google_spanner_database" "orders" {
  instance               = var.spanner_instance
  name                   = "orders"
  deletion_protection    = false
  enable_drop_protection = each.value.enable_drop_protection
}
"""
    [diag] = _check(src)
    assert diag.severity is DefaultLevel.WARNING
    assert "enable_drop_protection = each.value.enable_drop_protection is not a literal true" in diag.message


def test_spanner_database_both_guards_false_is_error() -> None:
    src = """
resource "google_spanner_database" "orders" {
  instance               = var.spanner_instance
  name                   = "orders"
  deletion_protection    = false
  enable_drop_protection = false
}
"""
    [diag] = _check(src)
    assert diag.severity is DefaultLevel.ERROR
    assert "deletion_protection = false" in diag.message
    assert "enable_drop_protection = false" in diag.message
    assert "enable_drop_protection = true" in diag.message


def test_literal_null_and_quoted_false_guards_remain_error(subtests: pytest.Subtests) -> None:
    cases = (
        (
            "spanner-null-drop-protection",
            """
resource "google_spanner_database" "orders" {
  instance               = var.spanner_instance
  name                   = "orders"
  deletion_protection    = false
  enable_drop_protection = null
}
""",
        ),
        (
            "alloydb-quoted-false",
            """
resource "google_alloydb_cluster" "ledger" {
  cluster_id          = "ledger-primary"
  deletion_protection = "false"
}
""",
        ),
        (
            "sql-db-null-policy",
            """
resource "google_sql_database" "app" {
  name            = "app"
  instance        = var.sql_instance_name
  deletion_policy = null
}
""",
        ),
        (
            "spanner-empty-policy",
            """
resource "google_spanner_database" "orders" {
  instance               = var.spanner_instance
  name                   = "orders"
  deletion_protection    = false
  enable_drop_protection = false
  deletion_policy        = ""
}
""",
        ),
        (
            "lifecycle-null-prevent-destroy",
            """
resource "google_sql_database" "app" {
  name     = "app"
  instance = var.sql_instance_name
  lifecycle {
    prevent_destroy = null
  }
}
""",
        ),
        (
            "lifecycle-quoted-false-prevent-destroy",
            """
resource "google_sql_database" "app" {
  name     = "app"
  instance = var.sql_instance_name
  lifecycle {
    prevent_destroy = "false"
  }
}
""",
        ),
        (
            "sql-settings-null",
            """
resource "google_sql_database_instance" "main" {
  deletion_protection = false
  settings {
    deletion_protection_enabled = null
  }
}
""",
        ),
        (
            "sql-settings-quoted-false",
            """
resource "google_sql_database_instance" "main" {
  deletion_protection = false
  settings {
    deletion_protection_enabled = "false"
  }
}
""",
        ),
    )
    for case_name, source in cases:
        with subtests.test(case=case_name):
            [diag] = _check(source)
            assert diag.severity is DefaultLevel.ERROR


@pytest.mark.parametrize(
    "source",
    [
        """
resource "google_sql_database" "app" {
  name            = "app"
  instance        = var.sql_instance_name
  deletion_policy = "ABANDON"
}
""",
        """
resource "google_sql_database" "app" {
  name            = "app"
  instance        = var.sql_instance_name
  deletion_policy = var.policy
}
""",
    ],
)
def test_abandon_and_dynamic_deletion_policy_remain_warning(source: str) -> None:
    [diag] = _check(source)
    assert diag.severity is DefaultLevel.WARNING


@pytest.mark.parametrize(
    "source",
    [
        """
resource "google_sql_database_instance" "main" {
  name                = "prod"
  deletion_protection = null
}
""",
        """
resource "google_container_cluster" "primary" {
  name            = "primary"
  deletion_policy = null
}
""",
        """
resource "google_container_cluster" "primary" {
  name            = "primary"
  deletion_policy = ""
}
""",
    ],
)
def test_default_protected_null_or_empty_policy_without_false_remains_warning(source: str) -> None:
    [diag] = _check(source)
    assert diag.severity is DefaultLevel.WARNING


@pytest.mark.parametrize(
    "source",
    [
        """
resource "google_sql_database_instance" "main" {
  name                = "prod"
  deletion_protection = false
  deletion_policy     = null
}
""",
        """
resource "google_container_cluster" "primary" {
  name                = "primary"
  deletion_protection = false
  deletion_policy     = ""
}
""",
        """
resource "google_sql_database_instance" "main" {
  name            = "prod"
  deletion_policy = "DELETE"
}
""",
    ],
)
def test_default_protected_explicitly_disabled_remains_error(source: str) -> None:
    [diag] = _check(source)
    assert diag.severity is DefaultLevel.ERROR
