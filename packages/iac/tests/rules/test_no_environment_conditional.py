from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rule_base import DefaultLevel, is_suppressed
from sarj_iac_lint.rules.no_environment_conditional import (
    ENVIRONMENT_SEGMENTS,
    QUALIFIED_SEGMENTS,
    NoEnvironmentConditional,
    uses_environment_conditional,
)


if TYPE_CHECKING:
    from sarj_iac_lint.rule_base import Diagnostic


def _check(source: str, name: str = "main.tf") -> list[Diagnostic]:
    return NoEnvironmentConditional().check(Path(name), source)


def test_flags_equality_against_an_environment_literal():
    src = """
resource "google_redis_instance" "cache" {
  tier = var.environment == "production" ? "STANDARD_HA" : "BASIC"
}
"""
    diags = _check(src)
    assert len(diags) == 1
    assert 'var.environment == "production"' in diags[0].message
    assert diags[0].code == "SARJ204"


def test_flags_inequality_against_an_environment_literal():
    src = """
resource "google_storage_bucket" "b" {
  count = var.environment != "prod" ? 1 : 0
}
"""
    assert len(_check(src)) == 1


@pytest.mark.parametrize(
    ("expression", "expected_count"),
    [
        pytest.param('var.project == "example-billing" ? 2 : 1', 1, id="condition"),
        pytest.param('"example-billing" != lower(var.project)', 1, id="reversed-normalized"),
        pytest.param('contains(["example-billing", "example-storage"], var.project)', 1, id="membership"),
        pytest.param("var.enable_workers ? 2 : 1", 0, id="capability"),
        pytest.param("var.project == var.expected_project", 0, id="configured-project"),
        pytest.param("contains(var.enabled_projects, var.project)", 0, id="configured-project-list"),
        pytest.param('var.project == ""', 0, id="unset-project"),
        pytest.param('var.business_project == "example-billing"', 0, id="unbound-identity"),
    ],
)
def test_google_project_literals_require_a_cloud_binding(expression: str, expected_count: int) -> None:
    source = f'provider "google" {{ project = var.project }}\nlocals {{ selected = {expression} }}\n'

    diagnostics = _check(source)

    assert [finding.code for finding in diagnostics] == ["SARJ204"] * expected_count


def test_cli_uses_project_bindings_from_other_files_in_the_module(tmp_path: Path) -> None:
    target = tmp_path / "main.tf"
    target.write_text('locals { selected = var.target_project == "example-billing" }\n')
    (tmp_path / "providers.tf").write_text('provider "google" { project = var.target_project }\n')

    (finding,) = analyze(["no-environment-conditional"], [target])

    assert (finding.path, finding.line, finding.code) == (target, 1, "SARJ204")


def test_flags_terraform_workspace_comparison():
    src = """
resource "google_storage_bucket" "b" {
  count = terraform.workspace == "prod" ? 1 : 0
}
"""
    assert len(_check(src)) == 1


def test_flags_a_literal_first_comparison():
    src = """
resource "google_storage_bucket" "b" {
  count = "prod" == var.environment ? 1 : 0
}
"""
    assert len(_check(src)) == 1


def test_flags_contains_with_a_literal_list_and_the_environment_as_needle():
    src = """
locals {
  ingest = contains(["preview", "sandbox"], var.environment) ? "internal" : "public"
}
"""
    diags = _check(src)
    assert len(diags) == 1
    assert "contains([...], var.environment)" in diags[0].message


@pytest.mark.parametrize(
    ("expression", "expected_count"),
    [
        pytest.param('!contains(["dev", "preview"], var.cloud_build_branch)', 1, id="cloud-build-approval-gate"),
        pytest.param('contains(["dev", "preview"], var.branch)', 1, id="branch-membership"),
        pytest.param('contains(["platform-prod"], var.project_id)', 1, id="project-membership"),
        pytest.param('contains(["dev", "preview"], var.stack)', 1, id="stack-membership"),
        pytest.param('contains(["platform-prod"], local.stack_name)', 1, id="qualified-stack-membership"),
        pytest.param('contains((["dev", "preview"]), (var.cloud_build_branch))', 1, id="parenthesized-membership"),
        pytest.param('contains(["dev"], lower(trimspace(var.cloud_build_branch)))', 1, id="normalized-branch"),
        pytest.param('contains(["DEV"], upper(var.stack))', 1, id="normalized-stack"),
        pytest.param('var.cloud_build_branch == "prod"', 1, id="branch-comparison"),
        pytest.param('var.stack == "production"', 1, id="stack-comparison"),
        pytest.param('contains(["feature", "release"], var.cloud_build_branch)', 0, id="ordinary-build-branches"),
        pytest.param('contains(["finance", "billing"], var.stack)', 0, id="business-stack-labels"),
        pytest.param('contains(["prod"], var.tree_branch)', 0, id="unrelated-resource-branch"),
        pytest.param('contains(["prod"], var.customer_stack_id)', 0, id="unrelated-resource-stack"),
        pytest.param('contains(["developmental"], var.stack)', 0, id="literal-substring"),
        pytest.param("contains(var.allowed_branches, var.cloud_build_branch)", 0, id="typed-input-list"),
        pytest.param("contains(local.allowed_branches, var.cloud_build_branch)", 0, id="unresolved-local-list"),
        pytest.param('contains(["${var.allowed_branch}"], var.cloud_build_branch)', 0, id="dynamic-list-member"),
        pytest.param('contains(["%{ if var.enabled }dev%{ endif }"], var.stack)', 0, id="dynamic-list-directive"),
        pytest.param('contains(["prod"], coalesce(var.cloud_build_branch, "dev"))', 0, id="arbitrary-function"),
        pytest.param('contains(["prod"], var.stack, true)', 0, id="invalid-arity"),
    ],
)
def test_membership_uses_literal_environment_evidence_for_deployment_selectors(
    expression: str, expected_count: int
) -> None:
    source = f'resource "google_clouddeploy_target" "target" {{\n  require_approval = {expression}\n}}\n'
    diagnostics = _check(source)
    assert [(finding.code, finding.line, finding.col) for finding in diagnostics] == (
        [("SARJ204", 2, 3)] if expected_count else []
    )
    assert diagnostics == _check(source)
    assert uses_environment_conditional(expression) is bool(expected_count)


def test_flags_environment_selected_access_groups():
    src = """locals {
  product_qa_nonprod_groups = contains(["dev", "preview", "sandbox"], var.environment) ? toset([
    "team-product@sarj.ai",
    "team-qa@sarj.ai",
  ]) : toset([])
}
"""
    diagnostics = _check(src)
    assert len(diagnostics) == 1
    assert diagnostics[0].code == "SARJ204"


def test_flags_a_parenthesized_identity_operand():
    src = """
locals {
  on = (var.environment) == "prod"
}
"""
    diags = _check(src)
    assert len(diags) == 1
    assert 'var.environment == "prod"' in diags[0].message


def test_flags_a_doubly_parenthesized_identity_in_a_ternary():
    src = """
resource "google_storage_bucket" "b" {
  count = ((var.environment)) == "prod" ? 1 : 0
}
"""
    assert len(_check(src)) == 1


def test_flags_a_parenthesized_literal_operand():
    src = """
locals {
  on = var.environment == ("prod")
}
"""
    assert len(_check(src)) == 1


def test_flags_a_normalized_environment_compared_to_a_literal():
    src = """
locals {
  on = upper(var.environment) == "PROD"
}
"""
    assert len(_check(src)) == 1


def test_flags_a_parenthesized_operand_inside_a_list_for_expression():
    src = """
locals {
  subnets = [for e in var.subnets : e if (var.environment) == "prod"]
}
"""
    assert len(_check(src)) == 1


def test_flags_a_parenthesized_operand_inside_a_map_for_expression():
    src = """
locals {
  tags = { for k, v in var.tags : k => v if (var.environment) == "prod" }
}
"""
    assert len(_check(src)) == 1


def test_flags_a_normalized_identity_inside_a_for_expression():
    src = """
locals {
  subnets = [for e in var.subnets : e if upper(var.environment) == "PROD"]
}
"""
    assert len(_check(src)) == 1


def test_environment_keyed_map_index_is_data_selection():
    src = """
locals {
  tier = local.tiers[var.environment]
}
"""
    assert _check(src) == []


def test_environment_index_on_a_chained_subject_is_data_selection():
    src = """
locals {
  tier = local.cfg["tiers"][var.environment]
}
"""
    assert _check(src) == []


def test_environment_index_inside_a_call_is_data_selection():
    src = """
locals {
  on = tobool(local.flags[var.environment])
}
"""
    assert _check(src) == []


def test_a_list_literal_holding_the_identity_is_not_an_index():
    src = """
locals {
  on = contains([var.environment], "prod")
}
"""
    assert _check(src) == []


def test_an_index_by_a_plain_string_key_is_not_flagged():
    src = """
locals {
  env = local.cfg["env"]
}
"""
    assert _check(src) == []


def test_a_parenthesized_empty_string_sentinel_stays_exempt():
    src = """
locals {
  host = (var.environment) != "" ? var.environment : "local"
}
"""
    assert _check(src) == []


def test_flags_contains_with_a_parenthesized_needle():
    src = """
locals {
  on = contains(["preview", "prod"], (var.environment)) ? 1 : 0
}
"""
    diags = _check(src)
    assert len(diags) == 1
    assert "contains([...], var.environment)" in diags[0].message


def test_contains_with_a_normalized_environment_needle_is_flagged():
    src = """
locals {
  on = contains(["preview", "prod"], (upper(var.environment)))
}
"""
    assert len(_check(src)) == 1


def test_lookup_keyed_by_the_environment_is_data_selection():
    src = """
resource "google_privileged_access_manager_entitlement" "access" {
  max_request_duration = lookup(local.durations, var.environment, "3600s")
}
"""
    assert _check(src) == []


def test_flags_a_local_that_branches_on_the_environment():
    src = """
locals {
  roles = var.deployment_slug == "staging-preview" ? ["roles/owner"] : []
}
"""
    assert len(_check(src)) == 1


def test_flags_a_conditional_nested_in_a_dynamic_block():
    src = """
resource "google_project_iam_member" "m" {
  dynamic "condition" {
    for_each = each.value == "roles/x" && var.project == "sarj-platform-dev" ? [1] : []
    content {
      title = "t"
    }
  }
}
"""
    diags = _check(src)
    assert len(diags) == 1
    assert diags[0].line == 4


def test_never_flags_the_empty_string_sentinel():
    src = """
locals {
  host = var.environment != "" ? var.environment : "local"
}
"""
    assert _check(src) == []


def test_never_flags_an_empty_string_sentinel_on_a_weak_keyword_name():
    src = """
locals {
  ui = var.langfuse_ui_project_id != "" ? var.langfuse_ui_project_id : ""
}
"""
    assert _check(src) == []


@pytest.mark.parametrize(
    ("identity", "literal"),
    [
        ("var.project", "analytics"),
        ("var.account", "enterprise"),
        ("var.tenant", "customer-a"),
        ("var.branch", "main"),
        ("var.slug", "billing"),
    ],
)
def test_ambiguous_identity_names_need_environment_evidence(identity: str, literal: str):
    src = f"""\nlocals {{\n  selected = {identity} == "{literal}" ? "a" : "b"\n}}\n"""

    assert _check(src) == []


def test_an_ambiguous_project_name_with_environment_evidence_is_flagged():
    src = """
locals {
  selected = var.gcp_project_id == "platform-prod" ? "a" : "b"
}
"""

    assert len(_check(src)) == 1


def test_an_ambiguous_identity_used_as_a_map_key_is_not_enough_evidence():
    src = """
locals {
  selected = local.projects[var.project]
}
"""

    assert _check(src) == []


def test_flags_the_same_variable_against_a_real_literal():
    src = """
locals {
  ui = var.environment == "prod" ? "a" : "b"
}
"""
    assert len(_check(src)) == 1


def test_never_flags_a_whitespace_only_literal():
    src = """
locals {
  host = var.environment != "   " ? "a" : "b"
}
"""
    assert _check(src) == []


def test_exempts_a_variable_validation_block():
    src = """
variable "environment" {
  type = string
  validation {
    condition     = contains(["prod", "preview", "dev", "sandbox"], var.environment)
    error_message = "unknown environment"
  }
}
"""
    assert _check(src) == []


def test_exempts_a_lifecycle_precondition():
    src = """
resource "google_storage_bucket" "b" {
  lifecycle {
    precondition {
      condition     = var.environment != "production"
      error_message = "canary must not run in prod"
    }
  }
}
"""
    assert _check(src) == []


def test_exempts_a_postcondition():
    src = """
data "google_project" "p" {
  lifecycle {
    postcondition {
      condition     = var.project == "sarj-platform-dev"
      error_message = "wrong project"
    }
  }
}
"""
    assert _check(src) == []


def test_exempts_an_assert_inside_a_check_block():
    src = """
check "environment" {
  assert {
    condition     = var.environment == "prod"
    error_message = "nope"
  }
}
"""
    assert _check(src) == []


def test_exempts_tftest_hcl_files_entirely():
    src = """
run "check" {
  assert_this = var.environment == "prod"
}
"""
    assert _check(src, name="setup.tftest.hcl") == []


def test_still_flags_a_sibling_of_an_exempt_block():
    src = """
variable "environment" {
  validation {
    condition     = contains(["prod", "dev"], var.environment)
    error_message = "unknown"
  }
}

resource "google_storage_bucket" "b" {
  count = var.environment == "prod" ? 1 : 0
}
"""
    diags = _check(src)
    assert len(diags) == 1
    assert diags[0].line == 10


def test_contains_with_the_identity_as_haystack_is_not_flagged():
    src = """
resource "google_secret_manager_secret" "s" {
  count = contains(var.app_managed_secret_ids, "sql-uri") ? 1 : 0
}
"""
    assert _check(src) == []


def test_flags_contains_with_a_non_literal_haystack():
    src = """
locals {
  on = contains(local.prod_like, var.environment)
}
"""
    diags = _check(src)
    assert len(diags) == 1
    assert "contains(..., var.environment)" in diags[0].message


def test_flags_contains_even_when_the_haystack_is_itself_an_identity():
    src = """
locals {
  on = contains(var.environments, var.environment)
}
"""
    assert _check(src) == []


def test_contains_with_a_non_identity_needle_is_not_flagged():
    src = """
locals {
  on = contains(local.prod_like, var.service_key)
}
"""
    assert _check(src) == []


def test_lookup_with_the_environment_as_the_default_is_not_flagged():
    src = """
locals {
  name = lookup(local.names, var.service_key, var.environment)
}
"""
    assert _check(src) == []


def test_never_flags_string_interpolation():
    src = """
resource "google_storage_bucket" "b" {
  name = "cache-${var.environment}"
}
"""
    assert _check(src) == []


def test_never_flags_interpolation_inside_a_list():
    src = """
locals {
  names = ["${var.environment}-a", "${var.environment}-b"]
}
"""
    assert _check(src) == []


def test_never_flags_a_comparison_against_an_interpolated_string():
    src = """
locals {
  on = var.environment == "prod-${var.suffix}" ? 1 : 0
}
"""
    assert _check(src) == []


def test_flags_a_comparison_whose_branches_interpolate():
    src = """
locals {
  host = var.environment == "prod" ? "https://${var.domain}" : "http://localhost"
}
"""
    assert len(_check(src)) == 1


@pytest.mark.parametrize(
    ("name", "flagged"),
    [
        ("var.environment", True),
        ("var.env", True),
        ("var.deployment_slug", True),
        ("var.project", True),
        ("var.project_id", True),
        ("var.gcp_project_id", True),
        ("var.langfuse_ui_project_id", False),
        ("var.stripe_account_id", False),
        ("var.customer_slug", False),
        ("var.envelope_encryption_key", False),
        ("var.environments", False),
        ("var.region", False),
    ],
)
def test_matches_a_segment_not_a_substring(name: str, flagged: bool):
    src = f"""
locals {{
  x = {name} == "prod" ? "a" : "b"
}}
"""
    assert bool(_check(src)) is flagged


def test_matches_the_final_component_of_a_traversal():
    src = """
locals {
  a = local.config.environment == "prod" ? 1 : 0
  b = var.environment_config.region == "prod" ? 1 : 0
}
"""
    diags = _check(src)
    assert len(diags) == 2
    assert diags[0].line == 3


def test_the_segment_sets_are_exactly_these():
    assert {"environment", "env"} == ENVIRONMENT_SEGMENTS
    assert {"project", "slug", "branch", "account", "tenant", "stage", "workspace", "deployment", "stack"} == (
        QUALIFIED_SEGMENTS
    )


def test_flags_a_module_input_computed_from_the_environment():
    src = """
module "iam" {
  source                             = "./iam"
  team_platform_owner_privilege      = var.environment == "dev"
  developer_secret_access_v2_enabled = var.environment == "dev"
}
"""
    diags = _check(src)
    assert len(diags) == 2
    assert [d.line for d in diags] == [4, 5]
    assert "selected typed value" in diags[0].message
    assert "named capability" in diags[0].message
    assert "root configuration" in diags[0].message


def test_does_not_flag_a_module_input_passed_straight_through():
    src = """
module "iam" {
  source                        = "./iam"
  team_platform_owner_privilege = var.team_platform_owner_privilege
}
"""
    assert _check(src) == []


def test_flags_a_count_gate_on_a_module_call():
    src = """
module "sandbox" {
  source = "./sandbox"
  count  = var.environment == "sandbox" ? 1 : 0
}
"""
    assert len(_check(src)) == 1


def test_flags_a_local_wired_into_module_inputs():
    src = """
locals {
  langfuse_host = contains(["preview", "sandbox"], var.environment) ? "internal" : var.langfuse_host
}

module "services" {
  source = "./services"
  host   = local.langfuse_host
}
"""
    assert len(_check(src)) == 1


def test_names_the_attribute_and_its_block_in_the_message():
    src = """
module "iam" {
  source          = "./iam"
  owner_privilege = var.environment == "dev"
}
"""
    (diag,) = _check(src)
    assert '`owner_privilege` in module "iam"' in diag.message


def test_reports_one_finding_per_attribute_not_per_operator():
    src = """
locals {
  on = var.environment == "dev" || var.environment == "preview"
}
"""
    assert len(_check(src)) == 1


def test_reports_every_resource_that_repeats_the_same_gate():
    src = """
resource "cloudflare_r2_bucket" "a" {
  count = var.environment == "sandbox" ? 1 : 0
}

resource "cloudflare_d1_database" "b" {
  count = var.environment == "sandbox" ? 1 : 0
}

resource "cloudflare_worker" "c" {
  count = var.environment == "sandbox" ? 1 : 0
}
"""
    assert len(_check(src)) == 3


def test_reports_the_attribute_line_and_column():
    src = """
resource "google_storage_bucket" "b" {
  count = var.environment == "prod" ? 1 : 0
}
"""
    diags = _check(src)
    assert (diags[0].line, diags[0].col) == (3, 3)


def test_diagnostics_are_in_source_order():
    src = """
resource "google_storage_bucket" "outer" {
  dynamic "x" {
    for_each = var.environment == "dev" ? [1] : []
    content {
      name = "n"
    }
  }

  count = var.environment == "prod" ? 1 : 0
}
"""
    diags = _check(src)
    assert [d.line for d in diags] == sorted(d.line for d in diags)


def test_ignores_non_hcl_files():
    src = """
resource "google_storage_bucket" "b" {
  count = var.environment == "prod" ? 1 : 0
}
"""
    assert _check(src, name="values.yaml") == []


def test_flags_a_terragrunt_top_level_attribute():
    src = 'top_level = var.environment == "prod"\n'
    diags = _check(src, name="terragrunt.hcl")
    assert len(diags) == 1
    assert "`top_level` in the file root" in diags[0].message


def test_flags_a_conditional_inside_a_terragrunt_inputs_map():
    src = """
inputs = {
  enabled = local.environment == "prod" ? 1 : 0
}
"""
    diags = _check(src, name="terragrunt.hcl")
    assert len(diags) == 1
    assert diags[0].line == 2


def test_top_level_and_block_diagnostics_stay_in_source_order():
    src = """
top_level = var.environment == "prod"

locals {
  on = var.environment == "dev" ? 1 : 0
}
"""
    diags = _check(src, name="terragrunt.hcl")
    assert [d.line for d in diags] == [2, 5]


def test_ignores_tfvars():
    assert _check('environment = "prod"\n', name="prod.tfvars") == []


@pytest.mark.parametrize(
    ("identity", "literal"),
    [("var.workspace", "finance"), ("var.stage", "build"), ("var.deployment", "api")],
)
def test_ambiguous_deployment_terms_need_environment_literal_evidence(identity: str, literal: str):
    assert _check(f'locals {{\n  selected = {identity} == "{literal}" ? 1 : 0\n}}\n') == []


@pytest.mark.parametrize("identity", ["var.workspace", "var.stage", "var.deployment"])
def test_ambiguous_deployment_terms_match_with_environment_evidence(identity: str):
    assert len(_check(f'locals {{\n  selected = {identity} == "prod" ? 1 : 0\n}}\n')) == 1


def test_hyphenated_environment_identity_is_detected():
    assert len(_check('locals {\n  selected = var.deployment-stage == "prod" ? 1 : 0\n}\n')) == 1


def test_normalizer_on_the_right_side_is_detected():
    assert len(_check('locals {\n  selected = "PROD" == upper(var.environment) ? 1 : 0\n}\n')) == 1


@pytest.mark.parametrize(
    "expression",
    [
        'contains(["prod"], var.environment, "extra")',
        'contains(["prod"])',
    ],
)
def test_malformed_contains_calls_are_left_to_terraform(expression: str):
    assert _check(f"locals {{\n  selected = {expression}\n}}\n") == []


@pytest.mark.parametrize("name", ["image.pkr.hcl", "job.nomad.hcl", "generic.hcl"])
def test_non_terraform_hcl_dialects_are_not_reported(name: str):
    source = 'locals {\n  selected = var.environment == "prod" ? 1 : 0\n}\n'
    assert _check(source, name=name) == []


def test_an_unrelated_validation_block_does_not_hide_application_logic():
    source = """
validation {
  selected = var.environment == "prod" ? 1 : 0
}
"""
    assert len(_check(source)) == 1


@pytest.mark.parametrize("directory", ["fixture", "fixtures", "testdata"])
def test_fixture_inputs_are_excluded(directory: str):
    source = 'locals {\n  selected = var.environment == "prod" ? 1 : 0\n}\n'
    assert _check(source, name=f"{directory}/main.tf") == []


def test_generated_terraform_is_excluded():
    source = (
        '# Code generated by a provider. DO NOT EDIT.\nlocals {\n  selected = var.environment == "prod" ? 1 : 0\n}\n'
    )
    assert _check(source) == []


def test_ignores_a_commented_out_conditional():
    src = """
resource "google_storage_bucket" "b" {
  # count = var.environment == "prod" ? 1 : 0
  name = "b"
}
"""
    assert _check(src) == []


def test_ignores_a_conditional_inside_a_heredoc():
    src = """
resource "google_monitoring_alert_policy" "a" {
  filter = <<-EOT
    select(.environment == "prod")
  EOT
}
"""
    assert _check(src) == []


def test_a_multiline_value_reports_at_the_attribute_line():
    src = """
locals {
  node_metadata = merge(
    { disable-legacy-endpoints = "true" },
    var.environment == "production" ? { serial-port-logging-enable = "false" } : {},
  )
}
"""
    (diag,) = _check(src)
    assert diag.line == 3


def test_a_noqa_on_the_attribute_line_suppresses_a_multiline_value():
    src = """
locals {
  node_metadata = merge(  # sarj-noqa: SARJ204 — prod-only org policy
    { disable-legacy-endpoints = "true" },
    var.environment == "production" ? { serial-port-logging-enable = "false" } : {},
  )
}
"""
    (diag,) = _check(src)
    assert is_suppressed(src.splitlines(), diag.line, diag.code)


def test_reads_a_conditional_split_across_lines():
    src = """
resource "google_storage_bucket" "b" {
  count = (
    var.environment == "prod"
  ) ? 1 : 0
}
"""
    assert len(_check(src)) == 1


@pytest.mark.parametrize(
    ("expression", "expected_count"),
    [
        ('var.environment == "prod"', 1),
        ('var.environment != "prod"', 1),
        ('contains(["prod"], var.environment)', 1),
        ("contains(local.prod_like, var.environment)", 1),
        ('upper(var.environment) == "PROD"', 1),
        ('"PROD" == upper(var.environment)', 1),
        ('(var.environment) == ("prod")', 1),
        ('var.gcp_project_id == "platform-prod"', 1),
        ('var.project == "analytics"', 0),
        ("var.enable_cache ? 1 : 0", 0),
        ("local.tiers[var.environment]", 0),
        ('"cache-${var.environment}"', 0),
        ('"var.environment == prod"', 0),
        ('"contains([prod], var.environment)"', 0),
        ('true /* var.environment != "prod" */', 0),
        ("var.region", 0),
    ],
)
def test_branch_candidate_spellings_preserve_native_expression_boundaries(expression: str, expected_count: int) -> None:
    source = f"locals {{\n  ordinary = var.region\n  selected = {expression}\n}}\n"

    diagnostics = _check(source)

    assert [(finding.code, finding.line, finding.col) for finding in diagnostics] == (
        [("SARJ204", 3, 3)] if expected_count else []
    )
    assert diagnostics == _check(source)


@pytest.mark.parametrize("value", ['"unterminated', "/* unterminated", "<<EOF\nbody"])
def test_public_environment_expression_helper_preserves_malformed_input_errors(value: str) -> None:
    with pytest.raises(ValueError, match="incomplete HCL value or comment"):
        uses_environment_conditional(value)


@pytest.mark.parametrize("value", ['"unterminated', "/* unterminated", "<<EOF\nbody"])
def test_non_candidate_attributes_preserve_malformed_document_abstention(value: str) -> None:
    assert _check(f"locals {{\n  ordinary = {value}") == []


@pytest.mark.parametrize(
    ("expression", "expected_count"),
    [
        pytest.param(
            '!contains(["acme-dev:dev", "acme-preview:preview"], "${var.project}:${var.environment}")',
            1,
            id="composed-identity-membership",
        ),
        pytest.param('"${var.project}:${var.environment}" == "acme-dev:dev"', 1, id="template-comparison"),
        pytest.param('"acme-dev:dev" != "${var.project}:${var.environment}"', 1, id="flipped-comparison"),
        pytest.param('"${var.project}" == "acme-prod"', 1, id="qualified-identity-literal-evidence"),
        pytest.param('contains(["acme-dev:dev"], ("${var.project}:${var.environment}"))', 1, id="needle-parentheses"),
        pytest.param('contains((["acme-dev:dev"]), "${var.project}:${var.environment}")', 1, id="list-parentheses"),
        pytest.param('contains(["DEV"], upper("${var.environment}"))', 1, id="outer-normalizer"),
        pytest.param('contains(["dev"], "${trimspace(lower(var.environment))}")', 1, id="inner-normalizers"),
        pytest.param('"dev" == lower("${var.environment}")', 1, id="flipped-normalizer"),
        pytest.param('contains(["dev"], "${terraform.workspace}")', 1, id="workspace-template"),
        pytest.param('contains(["dev"], "${local.deployment.environment}")', 1, id="strong-local-identity"),
        pytest.param('"cache-${var.environment}"', 0, id="resource-naming-only"),
        pytest.param('contains(["dev"], "$${var.environment}")', 0, id="escaped-template-marker"),
        pytest.param('contains(["dev"], "$$${var.environment}")', 0, id="escaped-marker-with-prefix"),
        pytest.param('contains(["dev"], "$${var.project}:$${var.environment}")', 0, id="escaped-composed-identity"),
        pytest.param('contains(["dev"], "var.environment")', 0, id="identity-shaped-literal"),
        pytest.param('contains(["enterprise:billing"], "${var.account}:${var.product}")', 0, id="business-identity"),
        pytest.param('"${var.project}" == "analytics"', 0, id="ambiguous-business-comparison"),
        pytest.param('contains(["acme-prod"], "${var.project}")', 1, id="qualified-membership-literal-evidence"),
        pytest.param('contains(var.allowed_environments, "${var.environment}")', 0, id="typed-input-haystack"),
        pytest.param(
            'contains(local.allowed_environments, "${var.environment}")', 0, id="unresolved-template-haystack"
        ),
        pytest.param('contains(["${var.allowed_environment}"], "${var.environment}")', 0, id="interpolated-haystack"),
        pytest.param(
            'contains(["%{ if var.enabled }dev%{ endif }"], "${var.environment}")',
            0,
            id="directive-haystack",
        ),
        pytest.param('contains(["%%{dev}"], "${var.environment}")', 1, id="escaped-directive-literal-haystack"),
        pytest.param('contains(["dev"], "$${literal}:${var.environment}")', 1, id="mixed-escaped-and-real-markers"),
        pytest.param('contains([1, 2], "${var.environment}")', 0, id="non-string-haystack"),
        pytest.param('contains([], "${var.environment}")', 0, id="empty-haystack"),
        pytest.param('contains([""], "${var.environment}")', 0, id="empty-literal-haystack"),
        pytest.param('"${var.environment}" == "${var.allowed_environment}"', 0, id="dynamic-comparison"),
        pytest.param(
            '"${var.environment}" == "%{ if var.enabled }dev%{ endif }"',
            0,
            id="directive-comparison-operand",
        ),
        pytest.param('"${var.environment}" == "%%{dev}"', 1, id="escaped-directive-comparison-literal"),
        pytest.param('contains(["dev"], "${format("%s", var.environment)}")', 0, id="arbitrary-template-function"),
        pytest.param('contains(["dev"], "${jsondecode("${var.environment}")}")', 0, id="nested-template-opaque"),
        pytest.param(
            'contains(["dev"], "%{ if var.enabled }${var.environment}%{ endif }")', 0, id="template-directive-opaque"
        ),
        pytest.param(
            'contains(["dev"], "${var.environment == "prod" ? "dev" : "qa"}")', 1, id="nested-template-branch"
        ),
        pytest.param('contains(["dev"], "${local.selected_key}")', 0, id="unresolved-alias-opaque"),
        pytest.param('contains(["dev"], "${var.developmental}")', 0, id="identity-substring-near-miss"),
        pytest.param('true /* contains(["dev"], "${var.environment}") */', 0, id="commented-template-branch"),
    ],
)
def test_template_branch_operands_preserve_expression_boundaries(expression: str, expected_count: int) -> None:
    source = f"locals {{\n  selected = {expression}\n}}\n"

    diagnostics = _check(source)

    assert [(finding.code, finding.line, finding.col) for finding in diagnostics] == (
        [("SARJ204", 2, 3)] if expected_count else []
    )
    assert diagnostics == _check(source)


@pytest.mark.parametrize("name", ["setup.tftest.hcl", "fixtures/main.tf", "testdata/main.tf", "values.yaml"])
def test_template_branch_operands_preserve_file_exclusions(name: str) -> None:
    source = 'locals {\n  selected = contains(["dev"], "${var.environment}")\n}\n'
    assert _check(source, name=name) == []


def test_template_branch_operands_preserve_generated_header_exclusion() -> None:
    source = (
        "# Code generated by a provider. DO NOT EDIT.\n"
        'locals {\n  selected = contains(["dev"], "${var.environment}")\n}\n'
    )
    assert _check(source) == []


@pytest.mark.parametrize(
    "wrapper",
    [
        'variable "environment" {{\n  validation {{\n    {condition}\n  }}\n}}',
        'resource "test" "r" {{\n  lifecycle {{\n    precondition {{\n      {condition}\n    }}\n  }}\n}}',
        'resource "test" "r" {{\n  lifecycle {{\n    postcondition {{\n      {condition}\n    }}\n  }}\n}}',
        'check "identity" {{\n  assert {{\n    {condition}\n  }}\n}}',
        'output "identity" {{\n  value = true\n  precondition {{\n    {condition}\n  }}\n}}',
    ],
    ids=[
        "variable-validation",
        "lifecycle-precondition",
        "lifecycle-postcondition",
        "check-assertion",
        "output-precondition",
    ],
)
@pytest.mark.parametrize("identity", ['"${var.environment}"', "var.cloud_build_branch", "var.stack"])
def test_template_branch_operands_preserve_safety_assertion_exemptions(wrapper: str, identity: str) -> None:
    source = wrapper.format(condition=f'condition = contains(["dev"], {identity})')
    assert _check(source) == []


def test_template_branch_operands_report_once_and_keep_attribute_suppression() -> None:
    source = (
        "locals {\n"
        "  selected = (  # sarj-noqa: SARJ204 -- reviewed identity policy\n"
        '    contains(["dev"], "${var.environment}") || "${var.environment}" == "prod"\n'
        "  )\n"
        "}\n"
    )
    (finding,) = _check(source)
    assert (finding.line, finding.col) == (2, 3)
    assert is_suppressed(source.splitlines(), finding.line, finding.code)


@pytest.mark.parametrize(
    ("expression", "expected_count"),
    [
        pytest.param('"${~ var.env}" == "qa"', 1, id="opening-trim-marker"),
        pytest.param('"${var.env ~}" == "qa"', 1, id="closing-trim-marker"),
        pytest.param('"${~ var.env ~}" == "qa"', 1, id="both-trim-markers"),
        pytest.param('contains(["qa"], "${~ trimspace(lower(var.environment)) ~}")', 1, id="trimmed-normalizer"),
        pytest.param('"acme-prod:prod" != "${~ var.project ~}:${~ var.environment ~}"', 1, id="trimmed-composition"),
        pytest.param('contains(["qa"], "$${~ var.env ~}")', 0, id="escaped-trim-markers"),
        pytest.param('contains(["qa"], "$$${~ var.env ~}")', 0, id="escaped-prefixed-trim-markers"),
        pytest.param('"cache-${~ var.environment ~}"', 0, id="trimmed-naming-only"),
        pytest.param('"${~ var.project ~}" == "analytics"', 0, id="trimmed-business-identity"),
        pytest.param('"${~ coalesce(var.env, "qa") ~}" == "qa"', 0, id="trimmed-arbitrary-function"),
        pytest.param('"${~ var.env /* { brace } */ ~}" == "qa"', 0, id="brace-comment-remains-opaque"),
        pytest.param('"${~~ var.env ~~}" == "qa"', 0, id="repeated-trim-markers-remain-invalid"),
    ],
)
def test_template_trim_markers_preserve_expression_boundaries(expression: str, expected_count: int) -> None:
    diagnostics = _check(f"locals {{\n  selected = {expression}\n}}\n")

    assert [(finding.code, finding.line, finding.col) for finding in diagnostics] == (
        [("SARJ204", 2, 3)] if expected_count else []
    )


@pytest.mark.parametrize("label", ["cache", r"\u0063ache"], ids=["literal", "escaped"])
def test_environment_diagnostic_uses_decoded_resource_labels(label: str) -> None:
    source = f'resource "google_storage_bucket" "{label}" {{\n  count = var.environment == "sandbox" ? 1 : 0\n}}\n'

    diagnostics = _check(source)

    assert len(diagnostics) == 1
    assert 'resource "google_storage_bucket" "cache"' in diagnostics[0].message


def test_escaped_resource_label_does_not_turn_capability_input_into_environment_branch() -> None:
    source = 'resource "google_storage_bucket" "\\u0063ache" {\n  count = var.enable_object_cache ? 1 : 0\n}\n'

    assert _check(source) == []


@pytest.mark.parametrize(
    "expression",
    [
        pytest.param(
            "var.project == local.stack_catalog.prod.project && var.project == local.selected_stack.project ? 1 : 0",
            id="compound-project-count",
        ),
        pytest.param(
            "var.project == local.stack_catalog.dev.project && var.project == local.selected_stack.project "
            '? toset(["roles/aiplatform.user", "roles/serviceusage.serviceUsageConsumer"]) : toset([])',
            id="compound-role-collection",
        ),
        pytest.param("local.catalog.prod.project == var.project ? 1 : 0", id="flipped-comparison"),
        pytest.param("var.project != local.catalog.prod.project", id="inequality"),
        pytest.param("(var.project) == (local.catalog.prod.project)", id="parentheses"),
        pytest.param("lower(var.project) == trimspace(local.catalog.prod.project)", id="pure-normalizers"),
        pytest.param('var.project == local.catalog["prod"].project', id="literal-bracket-selector"),
        pytest.param('var["project"] == local["catalog"]["prod"]["project"]', id="bracket-identities"),
        pytest.param(r'var.project == local.catalog["pr\u006fd"].project', id="decoded-selector"),
        pytest.param("var.project_id == local.catalog.preview.project_id", id="qualified-identity"),
    ],
)
def test_static_deployment_catalog_comparisons_are_advisory(expression: str) -> None:
    (finding,) = _check(f"locals {{\n  selected = {expression}\n}}\n")

    assert (finding.code, finding.line, finding.col, finding.severity) == ("SARJ204", 2, 3, DefaultLevel.WARNING)
    assert "consider passing the selected typed value" in finding.message
    # This public boolean helper retains its older proven-error contract.
    assert not uses_environment_conditional(expression)


@pytest.mark.parametrize(
    "expression",
    [
        pytest.param("var.production_access_count", id="direct-count-input"),
        pytest.param("var.development_ai_roles", id="direct-collection-input"),
        pytest.param("var.enabled && var.ready ? 1 : 0", id="ordinary-capabilities"),
        pytest.param("var.project == local.selected_stack.project", id="configured-identity-consistency"),
        pytest.param("var.project == local.catalog.analytics.project", id="business-selector"),
        pytest.param("var.project == local.catalog.productional.project", id="selector-substring"),
        pytest.param('var.project == local.catalog["prod.project"]', id="one-business-key-is-not-a-traversal"),
        pytest.param("var.project == local.catalog.prod.price", id="different-identity-leaf"),
        pytest.param("var.product == local.catalog.prod.product", id="business-identity"),
        pytest.param("var.project == local.prod.project", id="binding-name-is-not-a-selector"),
        pytest.param("var.project == local.catalog[var.environment].project", id="dynamic-selector"),
        pytest.param('var.project == local.catalog["${var.environment}"].project', id="template-selector"),
        pytest.param(
            'var.project == local.catalog["%{ if var.enabled }prod%{ endif }"].project', id="directive-selector"
        ),
        pytest.param("var.project == lookup(local.catalog, var.environment).project", id="computed-traversal"),
        pytest.param("var.project == local.catalog.prod.project[0]", id="dynamic-leaf"),
        pytest.param("var.project == local.catalog.prod.project_suffix", id="identity-suffix-mismatch"),
        pytest.param("var.project + local.suffix == local.catalog.prod.project", id="computed-left-operand"),
        pytest.param("var.project == local.catalog.prod.project + local.suffix", id="computed-right-operand"),
        pytest.param('"var.project == local.catalog.prod.project"', id="literal-source-text"),
        pytest.param("true /* var.project == local.catalog.prod.project */", id="comment-source-text"),
    ],
)
def test_static_catalog_advisory_preserves_unproven_and_explicit_choices(expression: str) -> None:
    assert _check(f"locals {{\n  selected = {expression}\n}}\n") == []


@pytest.mark.parametrize("warning_first", [True, False], ids=["warning-before-error", "error-before-warning"])
def test_literal_error_takes_precedence_over_catalog_advisory_in_one_attribute(*, warning_first: bool) -> None:
    expressions = ["var.project == local.catalog.prod.project", 'var.environment == "prod"']
    if not warning_first:
        expressions.reverse()

    (finding,) = _check(f"locals {{\n  selected = {' && '.join(expressions)}\n}}\n")

    assert finding.severity is DefaultLevel.ERROR
    assert 'var.environment == "prod"' in finding.message


@pytest.mark.parametrize(
    "wrapper",
    [
        'variable "project" {{ validation {{ condition = {condition} }} }}',
        'resource "test" "r" {{ lifecycle {{ precondition {{ condition = {condition} }} }} }}',
        'resource "test" "r" {{ lifecycle {{ postcondition {{ condition = {condition} }} }} }}',
        'check "identity" {{ assert {{ condition = {condition} }} }}',
    ],
    ids=["validation", "precondition", "postcondition", "check"],
)
def test_catalog_identity_assertions_remain_allowed(wrapper: str) -> None:
    assert _check(wrapper.format(condition="var.project == local.catalog.prod.project")) == []


def test_catalog_advisory_preserves_attribute_suppression_and_reports_once() -> None:
    source = (
        "locals {\n"
        "  selected = (  # sarj-noqa: SARJ204 -- reviewed business catalog\n"
        "    var.project == local.catalog.prod.project || var.project == local.catalog.dev.project\n"
        "  )\n"
        "}\n"
    )
    (finding,) = _check(source)

    assert finding.severity is DefaultLevel.WARNING
    assert is_suppressed(source.splitlines(), finding.line, finding.code)


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("var.enabled ? (local.current == local.primary ? 2 : 1) : 0", True),
        ("contains(local.primary_projects, local.current) ? 1 : 0", True),
        ('startswith(local.current, "fixture-") ? 1 : 0', True),
        ('can(regex("^fixture-primary$", local.current)) ? 1 : 0', True),
        ('"${local.current == local.primary ? "enabled" : "disabled"}"', True),
        ('"%{ if local.current == local.primary }enabled%{ endif }"', True),
        ('contains(["fixture-primary"], var.product) ? 1 : 0', False),
        ("local.current == var.expected_project ? 1 : 0", False),
        ("local.current == null ? 1 : 0", False),
        ('"${local.current}-cache"', False),
        ('"$${local.current == fixture-primary}"', False),
        ('can(regex("^[a-z][a-z0-9-]+$", local.current)) ? 1 : 0', False),
        ("try(var.cache.replicas, null) == null ? 1 : var.cache.replicas", False),
        ("try(data.google_client_config.current.project, null) == null ? 0 : 1", False),
    ],
)
def test_bound_project_aliases_and_predicates(expression: str, *, expected: bool) -> None:
    source = f"""
provider "google" {{ project = var.scope }}
data "google_client_config" "current" {{}}
locals {{
  current = trimspace(var.scope)
  primary = "fixture-primary"
  primary_projects = ["fixture-primary", "fixture-secondary"]
  selected = {expression}
}}
"""
    assert bool(_check(source)) is expected


@pytest.mark.parametrize(
    ("collection", "expected"),
    [
        ("lookup(local.settings, var.scope, null)[*]", True),
        ("local.settings[var.scope][*]", True),
        ("contains(keys(local.settings), var.scope) ? [1] : []", True),
        ("lookup(var.settings, var.scope, null)[*]", False),
        ("lookup(local.product_settings, var.product, null)[*]", False),
        ('lookup(local.settings, var.scope, "same") == null ? [] : [1]', True),
        ('lookup(local.uniform, var.scope, "same") == null ? [] : [1]', False),
    ],
)
def test_fixed_identity_keys_control_dynamic_block_presence(collection: str, *, expected: bool) -> None:
    source = f"""
provider "google" {{ project = var.scope }}
locals {{
  settings = {{ "fixture-primary" = "asymmetric", "fixture-secondary" = "alternative" }}
  uniform = {{ "fixture-primary" = ("same"), "fixture-secondary" = "same" }}
  product_settings = {{ "fixture-primary" = "asymmetric" }}
}}
resource "google_storage_bucket" "cache" {{
  dynamic "logging" {{
    for_each = {collection}
    content {{
      log_bucket = var.log_bucket
    }}
  }}
}}
"""
    assert bool(_check(source)) is expected


def test_catalog_selector_reaches_resource_presence_through_local_alias() -> None:
    source = """
provider "google" { project = var.scope }
locals {
  fixed_project = jsondecode(file("${path.module}/deployments.json")).prod.project
  create_cache = var.scope == local.fixed_project ? 1 : 0
  configured_cache = var.scope == jsondecode(file("${path.module}/deployments.json"))[var.env].project ? 1 : 0
}
resource "google_storage_bucket" "cache" {
  count = local.create_cache + local.configured_cache
}
"""
    (finding,) = _check(source)
    assert finding.line == 5
    assert finding.severity is DefaultLevel.ERROR


def test_regional_comprehension_key_has_cloud_scope_evidence() -> None:
    source = """
resource "google_compute_subnetwork" "cells" {
  for_each = local.cells
  region = each.key
}
locals {
  endpoints = { for key, cell in local.cells : key => key == "europe-west4" ? var.extra_endpoint : cell.endpoint }
  business = { for key, cell in var.catalog : key => key == "europe-west4" ? cell.promoted : cell.standard }
  nested = { for key, cell in local.cells : key => [for key, plan in cell.plans : plan if key == "europe-west4"] }
}
"""
    (finding,) = _check(source)
    assert finding.line == 7


def test_data_account_scope_can_drive_a_boolean_and_allow_a_runtime_assertion() -> None:
    source = """
data "aws_caller_identity" "current" {}
resource "aws_s3_bucket" "cache" {
  count = data.aws_caller_identity.current.account_id == "111111111111" ? 1 : 0
  lifecycle {
    precondition {
      condition = data.aws_caller_identity.current.account_id == "111111111111"
      error_message = "Wrong account."
    }
  }
}
"""
    (finding,) = _check(source)
    assert finding.line == 4


def test_terraform_json_preserves_aliases_in_a_template_condition() -> None:
    source = r"""
{
  "provider": {"google": {"project": "${var.scope}"}},
  "locals": {
    "selected_scope": "${var.scope}",
    "render": "%{ if local.selected_scope == \"fixture-primary\" }enabled%{ endif }"
  }
}
"""
    (finding,) = _check(source, name="main.tf.json")
    assert finding.line == 6


def test_identity_follows_known_local_module_argument_in_both_directions(tmp_path: Path) -> None:
    child = tmp_path / "child"
    child.mkdir()
    root = tmp_path / "main.tf"
    root.write_text(
        'provider "google" { project = var.scope }\n'
        'module "child" {\n  source = "./child"\n  forwarded = var.scope\n  project = var.indirect\n}\n'
        'locals { selected = var.indirect == "fixture-primary" }\n',
        encoding="utf-8",
    )
    child_file = child / "main.tf"
    child_file.write_text(
        'variable "forwarded" { type = string }\n'
        'variable "project" { type = string }\n'
        'data "google_project" "current" { project_id = var.project }\n'
        'locals { selected = var.forwarded == "fixture-primary" }\n',
        encoding="utf-8",
    )

    assert not analyze(["no-environment-conditional"], [root])
    assert {finding.path for finding in analyze(["no-environment-conditional"], [tmp_path])} == {root, child_file}


def test_identity_does_not_flow_from_one_caller_into_a_shared_business_input(tmp_path: Path) -> None:
    child = tmp_path / "child"
    child.mkdir()
    (child / "main.tf").write_text(
        'variable "name" { type = string }\nlocals { selected = var.name == "fixture-primary" }\n',
        encoding="utf-8",
    )
    (tmp_path / "main.tf").write_text(
        'provider "google" { project = var.scope }\n'
        'module "data" {\n  source = "./child"\n  name = var.scope\n}\n'
        'module "business" {\n  source = "./child"\n  name = var.product\n}\n',
        encoding="utf-8",
    )

    assert not analyze(["no-environment-conditional"], [tmp_path])
