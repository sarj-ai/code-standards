from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from sarj_iac_lint.__main__ import main
from sarj_iac_lint.rule_base import is_suppressed
from sarj_iac_lint.rules.no_dead_environment_input import NoDeadEnvironmentInput


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_iac_lint.rule_base import Diagnostic, RuleExample


_PUBLIC_EXAMPLES = NoDeadEnvironmentInput.public_examples()

_DOCUMENTATION = NoDeadEnvironmentInput.documentation
assert _DOCUMENTATION is not None
_EXAMPLES = _DOCUMENTATION.examples

_DECLARED_BOOL = 'variable "pagerduty_enabled" {\n  type    = string\n  default = "true"\n}\n'
_DECLARED_TIER = 'variable "redis_tier" {\n  type = string\n}\n'
_DECLARED_REGION = 'variable "region" {\n  type = string\n}\n'
_REGION_ASSIGNMENT = 'region = "me-central2"\n'
_TFVARS_NAME = "terraform.tfvars"


def _write_root(tmp_path: Path, variables: str, envs: dict[str, str]) -> Path:
    root = tmp_path / "stack"
    root.mkdir()
    (root / "variables.tf").write_text(variables, encoding="utf-8")
    for env, tfvars in envs.items():
        env_dir = root / "env" / env
        env_dir.mkdir(parents=True)
        (env_dir / _TFVARS_NAME).write_text(tfvars, encoding="utf-8")
    return root


def _check_file(path: Path) -> list[Diagnostic]:
    return NoDeadEnvironmentInput().check(path, path.read_text(encoding="utf-8"))


def _check_env(root: Path, env: str) -> list[Diagnostic]:
    return _check_file(root / "env" / env / _TFVARS_NAME)


@pytest.mark.parametrize("default", ["(true)", "((true))", "(true /* literal value */)"])
def test_grouping_preserves_scalar_default_comparison(tmp_path: Path, default: str) -> None:
    root = _write_root(
        tmp_path, f'variable "enabled" {{\n type = bool\n default = {default}\n}}', {"dev": "enabled = true\n"}
    )
    findings = _check_env(root, "dev")
    assert len(findings) == 1
    assert "equals-default" in findings[0].message


def test_grouped_dynamic_default_remains_unknown(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path, 'variable "enabled" {\n type = bool\n default = (var.fallback)\n}', {"dev": "enabled = true\n"}
    )
    assert _check_env(root, "dev") == []


@pytest.mark.parametrize(
    "example",
    tuple(_EXAMPLES.values()),
    ids=tuple(_EXAMPLES),
)
def test_documentation_examples_are_executable(example: RuleExample, tmp_path: Path) -> None:
    for file_path, file_source in example.files.items():
        target = tmp_path / file_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(file_source, encoding="utf-8")
    focus = tmp_path / example.focus_path

    findings = NoDeadEnvironmentInput().check(focus, example.focus_source)

    assert len(findings) == example.expected_count


def test_public_examples_cover_both_outcomes() -> None:
    assert {example.outcome for example in _PUBLIC_EXAMPLES.values()} == {"match", "no-match"}


def test_flags_a_value_constant_in_every_environment(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        _DECLARED_BOOL,
        {"dev": 'pagerduty_enabled = "false"\n', "prod": 'pagerduty_enabled = "false"\n'},
    )
    diags = _check_env(root, "dev")
    assert len(diags) == 1
    assert "constant-everywhere" in diags[0].message
    assert diags[0].code == "SARJ205"
    assert "dev, prod" in diags[0].message


def test_constant_everywhere_reports_in_each_environment_file(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        _DECLARED_BOOL,
        {"dev": 'pagerduty_enabled = "false"\n', "prod": 'pagerduty_enabled = "false"\n'},
    )
    for env in ("dev", "prod"):
        diags = _check_env(root, env)
        assert len(diags) == 1
        assert diags[0].path == root / "env" / env / _TFVARS_NAME


def test_divergent_values_are_not_flagged(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        _DECLARED_TIER,
        {"dev": 'redis_tier = "BASIC"\n', "prod": 'redis_tier = "STANDARD_HA"\n'},
    )
    assert _check_env(root, "dev") == []
    assert _check_env(root, "prod") == []


def test_a_value_assigned_in_only_some_environments_is_not_constant(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        _DECLARED_BOOL,
        {"dev": 'pagerduty_enabled = "false"\n', "prod": "\n", "sandbox": 'pagerduty_enabled = "false"\n'},
    )
    assert _check_env(root, "dev") == []


def test_string_false_and_bare_false_compare_equal(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        _DECLARED_BOOL,
        {"dev": "pagerduty_enabled = false\n", "prod": 'pagerduty_enabled = "false"\n'},
    )
    diags = _check_env(root, "dev")
    assert len(diags) == 1
    assert "constant-everywhere" in diags[0].message


def test_numbers_compare_numerically_across_notations(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "replicas" {\n  type = number\n}\n',
        {"dev": "replicas = 1\n", "prod": "replicas = 1.0\n", "sandbox": 'replicas = "1"\n'},
    )
    diags = _check_env(root, "dev")
    assert len(diags) == 1
    assert "required-but-constant" in diags[0].message


def test_bool_never_equals_number(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "flag" {\n  type = bool\n}\n',
        {"dev": "flag = true\n", "prod": "flag = 1\n"},
    )
    assert _check_env(root, "dev") == []


def test_collection_values_are_conservatively_opaque(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "zones" {\n  type = list(string)\n}\n',
        {"dev": 'zones = ["a", "b"]\n', "prod": 'zones = [ "a" ,"b" , ]\n'},
    )
    assert _check_env(root, "dev") == []


def test_reordered_list_items_are_a_real_difference(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "zones" {\n  type = list(string)\n}\n',
        {"dev": 'zones = ["a", "b"]\n', "prod": 'zones = ["b", "a"]\n'},
    )
    assert _check_env(root, "dev") == []


def test_map_values_are_conservatively_opaque(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "labels" {\n  type = map(string)\n}\n',
        {"dev": 'labels = { team = "voice", tier = "gold" }\n', "prod": 'labels = { tier = "gold", team = "voice" }\n'},
    )
    assert _check_env(root, "dev") == []


def test_identical_heredocs_stay_opaque_and_unflagged(tmp_path: Path) -> None:
    tfvars = 'policy = <<-EOT\n  {"rule": "allow"}\nEOT\n'
    root = _write_root(tmp_path, 'variable "policy" {\n  type = string\n}\n', {"dev": tfvars, "prod": tfvars})
    assert _check_env(root, "dev") == []


def test_flags_an_assignment_equal_to_the_declared_default(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "text_llm_enable_thinking" {\n  type    = bool\n  default = true\n}\n',
        {"dev": "text_llm_enable_thinking = true\n", "prod": "text_llm_enable_thinking = true\n"},
    )
    diags = _check_env(root, "dev")
    assert len(diags) == 1
    assert "equals-default" in diags[0].message


def test_an_overriding_environment_is_never_itself_flagged(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "text_llm_enable_thinking" {\n  type    = bool\n  default = true\n}\n',
        {"dev": "text_llm_enable_thinking = true\n", "prod": "text_llm_enable_thinking = false\n"},
    )
    assert _check_env(root, "prod") == []


def test_an_assignment_differing_from_the_default_is_not_flagged(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "gke_deletion_protection" {\n  type    = bool\n  default = true\n}\n',
        {"dev": "gke_deletion_protection = false\n"},
    )
    assert _check_env(root, "dev") == []


def test_required_but_constant_names_the_missing_default(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "region" {\n  type = string\n}\n',
        {"dev": 'region = "me-central2"\n', "prod": 'region = "me-central2"\n'},
    )
    diags = _check_env(root, "dev")
    assert len(diags) == 1
    assert "required-but-constant" in diags[0].message
    assert "`region`" in diags[0].message
    assert "dev, prod" in diags[0].message


def test_flags_an_orphaned_key_with_no_declaration(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        _DECLARED_TIER,
        {"dev": 'redis_tier = "BASIC"\ngke_enabled = true\n', "prod": 'redis_tier = "STANDARD_HA"\n'},
    )
    diags = _check_env(root, "dev")
    assert len(diags) == 1
    assert "orphaned-key" in diags[0].message
    assert "`gke_enabled`" in diags[0].message
    assert (diags[0].line, diags[0].col) == (2, 1)


def test_never_flags_a_variable_declared_but_never_assigned(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        _DECLARED_TIER + 'variable "plumbing_only" {\n  type = string\n}\n',
        {"dev": 'redis_tier = "BASIC"\n', "prod": 'redis_tier = "STANDARD_HA"\n'},
    )
    assert _check_env(root, "dev") == []
    assert _check_env(root, "prod") == []


def test_a_single_environment_root_gets_no_cross_environment_findings(tmp_path: Path) -> None:
    root = _write_root(tmp_path, _DECLARED_TIER, {"dev": 'redis_tier = "BASIC"\n'})
    assert _check_env(root, "dev") == []


def test_a_single_environment_root_still_gets_equals_default_and_orphans(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "tier" {\n  type    = string\n  default = "BASIC"\n}\n',
        {"dev": 'tier = "BASIC"\nghost = 1\n'},
    )
    messages = [diag.message for diag in _check_env(root, "dev")]
    assert len(messages) == 2
    assert any("equals-default" in message for message in messages)
    assert any("orphaned-key" in message for message in messages)


def test_root_level_tfvars_layout_is_supported(tmp_path: Path) -> None:
    root = tmp_path / "stack"
    root.mkdir()
    (root / "variables.tf").write_text(_DECLARED_BOOL, encoding="utf-8")
    (root / "dev.tfvars").write_text('pagerduty_enabled = "false"\n', encoding="utf-8")
    (root / "prod.tfvars").write_text('pagerduty_enabled = "false"\n', encoding="utf-8")
    diags = _check_file(root / "dev.tfvars")
    assert len(diags) == 1
    assert "constant-everywhere" in diags[0].message


def test_a_tfvars_without_a_variable_declaring_root_produces_nothing(tmp_path: Path) -> None:
    orphan_dir = tmp_path / "fixtures"
    orphan_dir.mkdir()
    tfvars = orphan_dir / "dev.tfvars"
    tfvars.write_text("anything = true\n", encoding="utf-8")
    assert _check_file(tfvars) == []


def test_non_tfvars_files_are_ignored(tmp_path: Path) -> None:
    tf = tmp_path / "main.tf"
    tf.write_text('variable "x" {\n  default = 1\n}\n', encoding="utf-8")
    assert NoDeadEnvironmentInput().check(tf, tf.read_text(encoding="utf-8")) == []


def test_an_envs_manifest_secret_environment_suppresses_value_judgments(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        _DECLARED_BOOL,
        {"dev": 'pagerduty_enabled = "false"\n', "preview": 'pagerduty_enabled = "false"\n'},
    )
    manifest = {
        "dev": {"tfvars_secret": "deployment-tfvars"},
        "preview": {"tfvars_secret": "deployment-tfvars"},
        "prod": {"tfvars_secret": "production-tfvars"},
    }
    (root / "envs.json").write_text(json.dumps(manifest), encoding="utf-8")
    assert _check_env(root, "dev") == []


def test_an_incomplete_environment_set_emits_no_speculative_diagnostic(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        _DECLARED_BOOL,
        {"dev": 'pagerduty_enabled = "false"\n', "preview": 'pagerduty_enabled = "false"\n'},
    )
    (root / "envs.json").write_text('{"prod": {"tfvars_secret": "production-tfvars"}}', encoding="utf-8")
    assert _check_env(root, "dev") == []
    assert _check_env(root, "preview") == []


def test_a_sibling_directory_without_tfvars_only_suppresses_comparison(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        _DECLARED_BOOL,
        {"dev": 'pagerduty_enabled = "false"\n', "prod": 'pagerduty_enabled = "false"\n'},
    )
    (root / "env" / "staging").mkdir()
    assert _check_env(root, "dev") == []


def test_json_environment_participates_in_mixed_format_comparison(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        _DECLARED_BOOL,
        {"dev": 'pagerduty_enabled = "false"\n', "prod": 'pagerduty_enabled = "false"\n'},
    )
    staging = root / "env" / "staging"
    staging.mkdir()
    (staging / "terraform.tfvars.json").write_text('{"pagerduty_enabled": "false"}', encoding="utf-8")
    assert len(_check_env(root, "dev")) == 1


def test_blind_roots_keep_only_the_declaration_based_finding(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "tier" {\n  type    = string\n  default = "BASIC"\n}\n',
        {"dev": 'tier = "BASIC"\nghost = 1\n', "preview": 'tier = "BASIC"\n'},
    )
    (root / "envs.json").write_text('{"prod": {"tfvars_secret": "production-tfvars"}}', encoding="utf-8")
    dev_messages = [diag.message for diag in _check_env(root, "dev")]
    assert len(dev_messages) == 1
    assert dev_messages[0].startswith("orphaned-key:")
    assert not any(message.startswith(("equals-default:", "constant-everywhere:")) for message in dev_messages)


def test_an_unparseable_envs_manifest_causes_conservative_abstention(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        _DECLARED_BOOL,
        {"dev": 'pagerduty_enabled = "false"\n', "prod": 'pagerduty_enabled = "false"\n'},
    )
    (root / "envs.json").write_text("{not json", encoding="utf-8")
    assert _check_env(root, "dev") == []


def test_reports_the_assignment_line_and_column(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        _DECLARED_BOOL,
        {"dev": '# environment inputs\n\npagerduty_enabled = "false"\n', "prod": 'pagerduty_enabled = "false"\n'},
    )
    diags = _check_env(root, "dev")
    assert len(diags) == 1
    assert (diags[0].line, diags[0].col) == (3, 1)


def test_diagnostics_are_in_source_order(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "tier" {\n  type    = string\n  default = "BASIC"\n}\n',
        {"dev": 'ghost = 1\ntier = "BASIC"\n', "prod": 'tier = "BASIC"\n'},
    )
    diags = _check_env(root, "dev")
    assert [diag.line for diag in diags] == sorted(diag.line for diag in diags)


def test_a_noqa_on_the_assignment_line_suppresses(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        _DECLARED_BOOL,
        {
            "dev": 'pagerduty_enabled = "false"  # sarj-noqa: SARJ205 — fail-closed paging flag\n',
            "prod": 'pagerduty_enabled = "false"\n',
        },
    )
    source = (root / "env" / "dev" / _TFVARS_NAME).read_text(encoding="utf-8")
    diags = _check_env(root, "dev")
    assert len(diags) == 1
    assert is_suppressed(source.splitlines(), diags[0].line, diags[0].code)


def test_cli_run_over_an_incomplete_root_does_not_report_tool_uncertainty(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _write_root(
        tmp_path,
        _DECLARED_BOOL,
        {"dev": 'pagerduty_enabled = "false"\n', "preview": 'pagerduty_enabled = "false"\n'},
    )
    (root / "envs.json").write_text('{"prod": {"tfvars_secret": "production-tfvars"}}', encoding="utf-8")

    rc = main(["check", "--rule", "no-dead-environment-input", str(root)])

    out = capsys.readouterr().out
    assert rc == 0
    assert not out


def test_cli_noqa_suppresses_end_to_end(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = _write_root(
        tmp_path,
        _DECLARED_TIER,
        {"dev": "gke_enabled = true  # sarj-noqa: SARJ205\n", "prod": 'redis_tier = "BASIC"\n'},
    )

    rc = main(["check", "--rule", "no-dead-environment-input", str(root)])

    assert rc == 0
    assert not capsys.readouterr().out


def test_vendored_terraform_directories_are_never_roots(tmp_path: Path) -> None:
    vendored = tmp_path / ".terraform" / "modules" / "x"
    vendored.mkdir(parents=True)
    (vendored / "variables.tf").write_text(_DECLARED_TIER, encoding="utf-8")
    tfvars = vendored / "dev.tfvars"
    tfvars.write_text("ghost = 1\n", encoding="utf-8")
    assert _check_file(tfvars) == []


def test_a_secret_valued_assignment_is_named_but_never_echoed(tmp_path: Path) -> None:
    secret = "correct-horse-battery-staple"
    root = _write_root(
        tmp_path,
        'variable "database_password" {\n  type = string\n}\n',
        {"dev": f'database_password = "{secret}"\n', "prod": f'database_password = "{secret}"\n'},
    )

    findings = _check_env(root, "dev")

    assert len(findings) == 1
    assert "required-but-constant: `database_password`" in findings[0].message
    assert secret not in findings[0].message


def test_a_boolean_value_is_still_shown(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "gke_enabled" {\n  type    = bool\n  default = false\n}\n',
        {"dev": "gke_enabled = true\n", "prod": "gke_enabled = true\n"},
    )

    findings = _check_env(root, "dev")

    assert len(findings) == 1
    assert "(true)" in findings[0].message


def test_a_sensitive_constant_uses_secret_safe_remediation_and_never_echoes_value(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "api_enabled" {\n  type      = bool\n  sensitive = true\n}\n',
        {"dev": "api_enabled = true\n", "prod": "api_enabled = true\n"},
    )

    findings = _check_env(root, "dev")

    assert len(findings) == 1
    assert findings[0].message.startswith("sensitive-constant: `api_enabled`")
    assert "shared secret source" in findings[0].message
    assert "matching values alone do not establish" in findings[0].message
    assert "do not hard-code a default" in findings[0].message
    assert "(true)" not in findings[0].message


def test_sensitive_false_keeps_normal_nonsecret_remediation(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "api_enabled" {\n  type      = bool\n  sensitive = false\n}\n',
        {"dev": "api_enabled = true\n", "prod": "api_enabled = true\n"},
    )

    findings = _check_env(root, "dev")

    assert len(findings) == 1
    assert findings[0].message.startswith("required-but-constant: `api_enabled`")
    assert "(true)" in findings[0].message


def test_a_list_value_is_not_compared_without_full_type_normalization(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "hosts" {\n  type = list(string)\n}\n',
        {"dev": 'hosts = ["a.internal"]\n', "prod": 'hosts = ["a.internal"]\n'},
    )

    assert _check_env(root, "dev") == []


def test_a_backup_tfvars_is_neither_linted_nor_an_environment(tmp_path: Path) -> None:
    root = tmp_path / "stack"
    root.mkdir()
    (root / "variables.tf").write_text(_DECLARED_REGION, encoding="utf-8")
    live = root / "production.tfvars"
    live.write_text(_REGION_ASSIGNMENT, encoding="utf-8")
    backup = root / "backup.tfvars"
    backup.write_text(_REGION_ASSIGNMENT, encoding="utf-8")

    assert _check_file(backup) == []
    assert _check_file(live) == []


@pytest.mark.parametrize("label", ["backup", "old", "copy", "tmp", "example", "sample", "template", "prod.bak"])
def test_copy_and_specimen_labels_are_not_environments(label: str, tmp_path: Path) -> None:
    root = tmp_path / "stack"
    root.mkdir()
    (root / "variables.tf").write_text(_DECLARED_REGION, encoding="utf-8")
    live = root / "prod.tfvars"
    live.write_text(_REGION_ASSIGNMENT, encoding="utf-8")
    specimen = root / f"{label}.tfvars"
    specimen.write_text(_REGION_ASSIGNMENT, encoding="utf-8")

    assert _check_file(specimen) == []
    assert _check_file(live) == []


def test_an_untyped_variable_is_left_alone(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "flag" {\n  type = any\n}\n',
        {"dev": "flag = false\n", "prod": 'flag = "false"\n'},
    )

    assert _check_env(root, "dev") == []


def test_auto_loaded_files_are_one_environment_not_several(tmp_path: Path) -> None:
    root = tmp_path / "stack"
    root.mkdir()
    (root / "variables.tf").write_text(_DECLARED_REGION, encoding="utf-8")
    first = root / "a.auto.tfvars"
    first.write_text(_REGION_ASSIGNMENT, encoding="utf-8")
    (root / "b.auto.tfvars").write_text('region = "me-central2"\n', encoding="utf-8")

    assert not [d for d in _check_file(first) if d.message.startswith("required-but-constant:")]


def test_a_specimen_word_inside_a_longer_name_is_still_an_environment(tmp_path: Path) -> None:
    root = tmp_path / "stack"
    root.mkdir()
    (root / "variables.tf").write_text(_DECLARED_REGION, encoding="utf-8")
    west = root / "old-west.tfvars"
    west.write_text(_REGION_ASSIGNMENT, encoding="utf-8")
    (root / "prod.tfvars").write_text(_REGION_ASSIGNMENT, encoding="utf-8")

    assert [d for d in _check_file(west) if "old-west, prod" in d.message]


def test_one_json_environment_with_no_default_is_not_compared(tmp_path: Path) -> None:
    root = tmp_path / "stack"
    root.mkdir()
    (root / "variables.tf").write_text(_DECLARED_REGION, encoding="utf-8")
    json_tfvars = root / "dev.tfvars.json"
    json_tfvars.write_text('{"region": "me-central2"}', encoding="utf-8")

    assert _check_file(json_tfvars) == []


def test_json_orphan_has_the_top_level_key_location(tmp_path: Path) -> None:
    root = _write_root(tmp_path, _DECLARED_REGION, {})
    path = root / "dev.tfvars.json"
    path.write_text('{\n  "region": "west",\n  "ghost": {"region": "nested"}\n}\n', encoding="utf-8")

    findings = _check_file(path)

    assert len(findings) == 1
    assert "orphaned-key: `ghost`" in findings[0].message
    assert (findings[0].line, findings[0].col) == (3, 3)


@pytest.mark.parametrize(
    "source",
    [
        '{"region":"west","region":"west"}',
        '{"ghost":{"x":1,"x":2}}',
        '{"ghost":',
        "[1]",
        '{"ghost":NaN}',
        '{"ghost":Infinity}',
        '{"ghost":1e9999999999999999999999}',
        '\v{"ghost":true}',
    ],
)
def test_invalid_json_abstains_and_blinds_other_environments(source: str, tmp_path: Path) -> None:
    root = _write_root(tmp_path, _DECLARED_REGION, {"dev": _REGION_ASSIGNMENT, "prod": _REGION_ASSIGNMENT})
    path = root / "staging.tfvars.json"
    path.write_text(source, encoding="utf-8")

    assert _check_file(path) == []
    assert _check_env(root, "dev") == []


@pytest.mark.parametrize(
    ("scalar_type", "hcl", "native", "expected"),
    [
        ("bool", '"false"', False, 1),
        ("number", '"01"', 1, 1),
        ("number", "1.00000000000000000001", 1, 0),
        ("string", '"01"', 1, 0),
        ("bool", "true", 1, 0),
        ("string", '"line\\nnext"', "line\nnext", 1),
        ("string", '"${var.region}"', "${var.region}", 0),
        ("string", "null", None, 0),
        ("string", "1e100000000", 1, 0),
        ("list(string)", '["west"]', ["west"], 0),
    ],
)
def test_json_scalar_conversion_matches_declared_types(
    scalar_type: str, hcl: str, native: str | int | list[str] | None, expected: int, tmp_path: Path
) -> None:
    root = _write_root(tmp_path, f'variable "input" {{\n  type = {scalar_type}\n}}\n', {"dev": f"input = {hcl}\n"})
    path = root / "prod.tfvars.json"
    path.write_text(json.dumps({"input": native}), encoding="utf-8")

    assert len(_check_file(path)) == expected
    assert len(_check_env(root, "dev")) == expected


def test_json_literal_template_looking_string_is_not_reinterpreted(tmp_path: Path) -> None:
    root = _write_root(tmp_path, _DECLARED_REGION, {})
    for env in ("dev", "prod"):
        (root / f"{env}.tfvars.json").write_text('{"region":"${literal}"}', encoding="utf-8")

    assert len(_check_file(root / "dev.tfvars.json")) == 1


def test_json_sensitive_equals_default_never_prints_value(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path, 'variable "token" {\n  type = string\n  sensitive = true\n  default = "secret-marker"\n}\n', {}
    )
    path = root / "dev.tfvars.json"
    path.write_text('{"token":"secret-marker"}', encoding="utf-8")

    findings = _check_file(path)

    assert len(findings) == 1
    assert "equals-default" in findings[0].message
    assert "secret-marker" not in findings[0].message


def test_json_decimal_precision_is_preserved(tmp_path: Path) -> None:
    root = _write_root(tmp_path, 'variable "input" {\n  type = number\n}\n', {})
    first = root / "dev.tfvars.json"
    first.write_text('{"input":1.00000000000000000001}', encoding="utf-8")
    (root / "prod.tfvars.json").write_text('{"input":1.00000000000000000002}', encoding="utf-8")

    assert _check_file(first) == []


def test_json_extreme_numeric_string_conversion_abstains(tmp_path: Path) -> None:
    root = _write_root(tmp_path, 'variable "input" {\n  type = string\n}\n', {})
    for env in ("dev", "prod"):
        (root / f"{env}.tfvars.json").write_text('{"input":1e100000000}', encoding="utf-8")

    assert _check_file(root / "dev.tfvars.json") == []


@pytest.mark.parametrize("scalar_type", ["number", "bool", "string"])
def test_quoted_unrepresentable_json_number_preserves_string_literals(scalar_type: str, tmp_path: Path) -> None:
    root = _write_root(tmp_path, f'variable "input" {{\n  type = {scalar_type}\n}}\n', {})
    for env in ("dev", "prod"):
        (root / f"{env}.tfvars.json").write_text('{"input":"1e9999999999999999999999999"}', encoding="utf-8")

    assert len(_check_file(root / "dev.tfvars.json")) == (1 if scalar_type == "string" else 0)


@pytest.mark.parametrize("scalar_type", ["number", "bool", "string"])
@pytest.mark.parametrize("quoted", [False, True])
def test_unrepresentable_hcl_number_abstains_or_preserves_quoted_string(
    scalar_type: str, quoted: bool, tmp_path: Path
) -> None:
    value = '"1e9999999999999999999999999"' if quoted else "1e9999999999999999999999999"
    root = _write_root(
        tmp_path,
        f'variable "input" {{\n  type = {scalar_type}\n}}\n',
        {"dev": f"input = {value}\n", "prod": f"input = {value}\n"},
    )

    assert len(_check_env(root, "dev")) == (1 if scalar_type == "string" and quoted else 0)


def test_json_number_to_string_conversion_does_not_round(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path, 'variable "input" {\n  type = string\n}\n', {"dev": "input = 123456789012345678901234567891\n"}
    )
    path = root / "prod.tfvars.json"
    path.write_text('{"input":123456789012345678901234567892}', encoding="utf-8")

    assert _check_file(path) == []
    assert _check_env(root, "dev") == []


@pytest.mark.parametrize("name", ["terraform.tfvars.json", "settings.auto.tfvars.json"])
def test_json_auto_loaded_baseline_with_named_files_abstains(name: str, tmp_path: Path) -> None:
    root = _write_root(tmp_path, _DECLARED_REGION, {"dev": _REGION_ASSIGNMENT, "prod": _REGION_ASSIGNMENT})
    path = root / name
    path.write_text('{"region":"me-central2"}', encoding="utf-8")

    assert _check_file(path) == []
    assert _check_env(root, "dev") == []


def test_hcl_and_json_auto_files_form_one_environment(tmp_path: Path) -> None:
    root = _write_root(tmp_path, _DECLARED_REGION, {})
    (root / "a.auto.tfvars").write_text(_REGION_ASSIGNMENT, encoding="utf-8")
    path = root / "b.auto.tfvars.json"
    path.write_text('{"region":"me-central2"}', encoding="utf-8")

    assert _check_file(path) == []


def test_mixed_files_conflicting_for_one_environment_blind_comparisons(tmp_path: Path) -> None:
    root = _write_root(tmp_path, _DECLARED_REGION, {"dev": _REGION_ASSIGNMENT, "prod": _REGION_ASSIGNMENT})
    (root / "env" / "dev" / "terraform.tfvars.json").write_text('{"region":"east"}', encoding="utf-8")

    assert _check_env(root, "prod") == []


def test_json_unreadable_sibling_blinds_comparisons(tmp_path: Path) -> None:
    root = _write_root(tmp_path, _DECLARED_REGION, {"dev": _REGION_ASSIGNMENT, "prod": _REGION_ASSIGNMENT})
    path = root / "staging.tfvars.json"
    path.write_text('{"region":"me-central2"}', encoding="utf-8")
    path.chmod(0o000)
    try:
        assert _check_env(root, "prod") == []
    finally:
        path.chmod(0o600)


def test_unreadable_sibling_directory_blinds_comparisons(tmp_path: Path) -> None:
    root = _write_root(tmp_path, 'variable "region" {\n  type = string\n  default = "west"\n}\n', {})
    live = root / "env" / "dev" / "terraform.tfvars.json"
    live.parent.mkdir(parents=True)
    live.write_text('{"region":"west"}', encoding="utf-8")
    sibling = root / "env" / "prod"
    sibling.mkdir()
    sibling.chmod(0o000)
    try:
        assert _check_file(live) == []
    finally:
        sibling.chmod(0o700)


@pytest.mark.parametrize("name", ["backend.tfvars.json", "backend-config.tfvars.json", "sample.tfvars.json"])
def test_json_specimens_are_not_variable_environments(name: str, tmp_path: Path) -> None:
    root = _write_root(tmp_path, _DECLARED_REGION, {})
    path = root / name
    path.write_text('{"ghost":true}', encoding="utf-8")

    assert _check_file(path) == []


@pytest.mark.parametrize("directory", ["fixture", "fixtures", "testdata"])
def test_json_fixture_inputs_are_excluded(directory: str, tmp_path: Path) -> None:
    root = _write_root(tmp_path, _DECLARED_REGION, {})
    path = root / directory / "dev.tfvars.json"
    path.parent.mkdir()
    path.write_text('{"ghost":true}', encoding="utf-8")

    assert _check_file(path) == []


@pytest.mark.parametrize("suffix", [".tfvars", ".tfvars.json"])
@pytest.mark.parametrize("directory", ["fixture", "fixtures", "testdata"])
def test_fixture_files_do_not_invent_a_second_environment(suffix: str, directory: str, tmp_path: Path) -> None:
    root = _write_root(tmp_path, _DECLARED_REGION, {})
    source = '{"region":"west"}' if suffix.endswith(".json") else 'region = "west"\n'
    live = root / f"dev{suffix}"
    live.write_text(source, encoding="utf-8")
    fixture = root / directory / f"prod{suffix}"
    fixture.parent.mkdir()
    fixture.write_text(source, encoding="utf-8")

    assert _check_file(live) == []
    assert _check_file(fixture) == []


@pytest.mark.parametrize("suffix", [".tfvars", ".tfvars.json"])
def test_fixture_sibling_does_not_hide_defaults_or_valid_orphan_check(suffix: str, tmp_path: Path) -> None:
    root = _write_root(tmp_path, 'variable "region" {\n  type = string\n  default = "west"\n}\n', {})
    live = root / "env" / "dev" / f"terraform{suffix}"
    live.parent.mkdir(parents=True)
    live.write_text(
        '{"region":"west","ghost":true}' if suffix.endswith(".json") else 'region = "west"\nghost = true\n',
        encoding="utf-8",
    )
    fixture = root / "env" / "fixtures" / f"terraform{suffix}"
    fixture.parent.mkdir()
    fixture.write_text('{"region":"east"}' if suffix.endswith(".json") else 'region = "east"\n', encoding="utf-8")

    findings = _check_file(live)

    assert len(findings) == 2
    assert any("equals-default" in finding.message for finding in findings)
    assert any("orphaned-key: `ghost`" in finding.message for finding in findings)


@pytest.mark.parametrize("suffix", [".tfvars", ".tfvars.json"])
def test_generated_files_are_excluded_from_environment_discovery(suffix: str, tmp_path: Path) -> None:
    root = _write_root(tmp_path, 'variable "region" {\n  type = string\n  default = "west"\n}\n', {})
    live = root / "env" / "dev" / f"terraform{suffix}"
    live.parent.mkdir(parents=True)
    source = '{"region":"west"}' if suffix.endswith(".json") else 'region = "west"\n'
    live.write_text(source, encoding="utf-8")
    generated = root / "env" / "prod" / f"terraform{suffix}"
    generated.parent.mkdir()
    generated.write_text("# Generated fixture. DO NOT EDIT.\n" + source, encoding="utf-8")

    assert len(_check_file(live)) == 1
    assert _check_file(generated) == []


def test_generated_hcl_fixture_does_not_invent_a_second_environment(tmp_path: Path) -> None:
    root = _write_root(tmp_path, _DECLARED_REGION, {"dev": 'region = "west"\n'})
    (root / "prod.tfvars").write_text('# Generated fixture. DO NOT EDIT.\nregion = "west"\n', encoding="utf-8")

    assert _check_env(root, "dev") == []


def test_json_escaped_orphan_key_location_and_decoded_name(tmp_path: Path) -> None:
    root = _write_root(tmp_path, _DECLARED_REGION, {})
    path = root / "dev.tfvars.json"
    path.write_text('{"region":{"ghost":true},"gh\\u006fst":true}', encoding="utf-8")

    findings = _check_file(path)

    assert len(findings) == 1
    assert "`ghost`" in findings[0].message
    assert (findings[0].line, findings[0].col) == (1, 26)


def test_unreadable_declaration_suppresses_orphans_and_comparisons(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path, _DECLARED_REGION, {"dev": _REGION_ASSIGNMENT + "hidden = true\n", "prod": _REGION_ASSIGNMENT}
    )
    hidden = root / "extra.tf"
    hidden.write_text('variable "hidden" { type = bool }\n', encoding="utf-8")
    hidden.chmod(0o000)
    try:
        assert _check_env(root, "dev") == []
    finally:
        hidden.chmod(0o600)


def test_invalid_utf8_declaration_suppresses_orphans_and_comparisons(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        _DECLARED_REGION,
        {"dev": _REGION_ASSIGNMENT + "hidden = true\n", "prod": _REGION_ASSIGNMENT},
    )
    (root / "extra.tf").write_bytes(b'variable "hidden" { type = bool }\n\xff')

    assert _check_env(root, "dev") == []


@pytest.mark.parametrize(
    "declaration",
    [
        'variable "hidden" {\n type = bool\n default = "unterminated\n',
        'variable "hidden" { type = bool }\n/* unterminated',
        'variable "hidden"\n { type = bool }\n',
    ],
    ids=("incomplete-value", "incomplete-comment", "header-newline"),
)
def test_rejected_declaration_suppresses_orphans_and_comparisons(tmp_path: Path, declaration: str) -> None:
    root = _write_root(
        tmp_path, _DECLARED_REGION, {"dev": _REGION_ASSIGNMENT + "hidden = true\n", "prod": _REGION_ASSIGNMENT}
    )
    (root / "extra.tf").write_text(declaration, encoding="utf-8")

    assert _check_env(root, "dev") == []


def test_invalid_utf8_json_environment_blinds_comparisons(tmp_path: Path) -> None:
    root = _write_root(tmp_path, _DECLARED_REGION, {"dev": _REGION_ASSIGNMENT, "prod": _REGION_ASSIGNMENT})
    (root / "staging.tfvars.json").write_bytes(b'{"region":"me-central2","extra":"\xff"}')

    assert _check_env(root, "dev") == []


@pytest.mark.parametrize(
    "name", ["override.tf", "settings_override.tf", "override.tf.json", "settings_override.tf.json"]
)
def test_override_declaration_semantics_are_not_guessed(name: str, tmp_path: Path) -> None:
    root = _write_root(
        tmp_path, 'variable "region" {\n  type = string\n  default = "west"\n}\n', {"dev": 'region = "east"\n'}
    )
    (root / name).write_text(
        'variable "region" {\n  type = string\n  default = "east"\n}\n'
        if name.endswith(".tf")
        else '{"variable":{"region":{"default":"east"}}}',
        encoding="utf-8",
    )

    assert _check_env(root, "dev") == []


def test_an_unreadable_environment_suppresses_cross_environment_judgments(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        _DECLARED_REGION,
        {"dev": _REGION_ASSIGNMENT, "prod": _REGION_ASSIGNMENT},
    )
    unreadable = root / "env" / "dev" / _TFVARS_NAME
    unreadable.chmod(0o000)
    try:
        findings = _check_env(root, "prod")
    finally:
        unreadable.chmod(0o600)

    assert findings == []


def test_a_symlinked_input_is_linted_in_the_root_it_is_linked_into(tmp_path: Path) -> None:
    external = tmp_path / "external"
    external.mkdir()
    source = external / _TFVARS_NAME
    source.write_text(_REGION_ASSIGNMENT, encoding="utf-8")
    root = tmp_path / "stack"
    root.mkdir()
    (root / "variables.tf").write_text(_DECLARED_REGION, encoding="utf-8")
    env_dir = root / "env" / "dev"
    env_dir.mkdir(parents=True)
    linked = env_dir / _TFVARS_NAME
    linked.symlink_to(source)
    (root / "env" / "staging").mkdir()

    assert _check_file(linked) == []


def test_a_symlinked_alias_is_not_a_second_environment(tmp_path: Path) -> None:
    root = tmp_path / "stack"
    root.mkdir()
    (root / "variables.tf").write_text(_DECLARED_REGION, encoding="utf-8")
    live = root / "prod.tfvars"
    live.write_text(_REGION_ASSIGNMENT, encoding="utf-8")
    (root / "current.tfvars").symlink_to(live)

    assert _check_file(live) == []


def test_env_directory_of_named_files_is_one_environment_each(tmp_path: Path) -> None:
    root = tmp_path / "stack"
    root.mkdir()
    (root / "variables.tf").write_text(
        'variable "gke_enabled" {\n  type    = bool\n  default = false\n}\n', encoding="utf-8"
    )
    env = root / "env"
    env.mkdir()
    dev = env / "dev.tfvars"
    dev.write_text("gke_enabled = true\n", encoding="utf-8")
    (env / "prod.tfvars").write_text("gke_enabled = true\n", encoding="utf-8")

    messages = [d.message for d in _check_file(dev)]

    assert [m for m in messages if m.startswith("constant-everywhere:") and "dev, prod" in m]


def test_an_auto_loaded_var_file_beside_named_environments_goes_blind(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "gke_enabled" {\n  type    = bool\n  default = false\n}\n',
        {"dev": "gke_enabled = true\n", "prod": "gke_enabled = true\n"},
    )
    (root / "terraform.tfvars").write_text("gke_enabled = true\n", encoding="utf-8")

    messages = [d.message for d in _check_env(root, "dev")]

    assert not [m for m in messages if m.startswith("constant-everywhere:")]


def test_a_duplicate_key_in_one_file_does_not_claim_two_files(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "gke_enabled" {\n  type    = bool\n  default = false\n}\n',
        {"dev": "gke_enabled = true\ngke_enabled = false\n", "prod": "gke_enabled = true\n"},
    )

    messages = [d.message for d in _check_env(root, "dev")]

    assert not [m for m in messages if "more than one file" in m]


def test_an_opaque_sibling_value_counts_as_variation(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "host" {\n  type    = string\n  default = "api.internal"\n}\n',
        {"dev": 'host = "api.internal"\n', "prod": 'host = "api-${var.suffix}.internal"\n'},
    )

    assert _check_env(root, "dev") == []


def test_a_numeric_literal_is_shown_but_a_numeric_string_is_not(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "replicas" {\n  type = number\n}\nvariable "account" {\n  type = string\n}\n',
        {
            "dev": 'replicas = 3\naccount = "123456789012"\n',
            "prod": 'replicas = 3\naccount = "123456789012"\n',
        },
    )

    messages = [d.message for d in _check_env(root, "dev")]

    assert [m for m in messages if m.startswith("required-but-constant: `replicas`") and "(3)" in m]
    assert [m for m in messages if m.startswith("required-but-constant: `account`") and "123456789012" not in m]


def test_default_equal_is_kept_when_a_sibling_environment_differs(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "sql_deletion_protection" {\n  type    = bool\n  default = false\n}\n',
        {"dev": "sql_deletion_protection = false\n", "prod": "sql_deletion_protection = true\n"},
    )

    assert _check_env(root, "dev") == []


def test_default_equal_is_flagged_when_no_environment_differs(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "sql_deletion_protection" {\n  type    = bool\n  default = false\n}\n',
        {"dev": "sql_deletion_protection = false\n", "prod": "sql_deletion_protection = false\n"},
    )

    messages = [d.message for d in _check_env(root, "dev")]

    assert [m for m in messages if m.startswith("equals-default:")]


def test_two_files_disagreeing_about_one_environment_cause_abstention(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "gke_enabled" {\n  type    = bool\n  default = false\n}\n',
        {"prod": "gke_enabled = true\n", "dev": "gke_enabled = true\n"},
    )
    conflicting = root / "prod.tfvars"
    conflicting.write_text("gke_enabled = false\n", encoding="utf-8")

    across_root = [d.message for d in (*_check_env(root, "dev"), *_check_file(conflicting))]

    assert not [m for m in across_root if m.startswith("constant-everywhere:")]
    assert not across_root


def test_two_files_agreeing_about_one_environment_stay_analyzable(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "gke_enabled" {\n  type    = bool\n  default = false\n}\n',
        {"prod": "gke_enabled = true\n", "dev": "gke_enabled = true\n"},
    )
    (root / "prod.tfvars").write_text("gke_enabled = true\n", encoding="utf-8")

    messages = [d.message for d in _check_env(root, "dev")]

    assert [m for m in messages if "constant-everywhere" in m]


def test_a_real_second_environment_still_reports_constant(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "gke_enabled" {\n  type    = bool\n  default = false\n}\n',
        {"dev": "gke_enabled = true\n", "staging": "gke_enabled = true\n"},
    )

    findings = _check_env(root, "dev")

    assert len(findings) == 1
    assert "constant-everywhere" in findings[0].message


def test_omitted_type_is_dynamic_and_not_compared(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "flag" {\n  default = "false"\n}\n',
        {"dev": "flag = false\n", "prod": 'flag = "false"\n'},
    )

    assert _check_env(root, "dev") == []


def test_nested_any_type_is_not_partially_normalized(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "flags" {\n  type = list(any)\n}\n',
        {"dev": "flags = [false]\n", "prod": 'flags = ["false"]\n'},
    )

    assert _check_env(root, "dev") == []


def test_string_format_is_preserved_during_type_conversion(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "code" {\n  type = string\n}\n',
        {"dev": 'code = "01"\n', "prod": "code = 1\n"},
    )

    assert _check_env(root, "dev") == []


def test_number_conversion_compares_a_quoted_number_safely(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "replicas" {\n  type = number\n}\n',
        {"dev": 'replicas = "01"\n', "prod": "replicas = 1\n"},
    )

    assert len(_check_env(root, "dev")) == 1


def test_tf_json_declarations_make_orphan_analysis_incomplete(tmp_path: Path) -> None:
    root = _write_root(tmp_path, _DECLARED_REGION, {"dev": "json_declared = true\n"})
    (root / "extra.tf.json").write_text(
        '{"variable":{"json_declared":{"type":"bool"}}}',
        encoding="utf-8",
    )

    assert _check_env(root, "dev") == []


@pytest.mark.parametrize("name", ["backend.tfvars", "backend-config.tfvars"])
def test_backend_configuration_is_not_assumed_to_be_variable_input(name: str, tmp_path: Path) -> None:
    root = tmp_path / "stack"
    root.mkdir()
    (root / "variables.tf").write_text(_DECLARED_REGION, encoding="utf-8")
    backend = root / name
    backend.write_text('bucket = "terraform-state"\n', encoding="utf-8")

    assert _check_file(backend) == []


@pytest.mark.parametrize("directory", ["fixture", "fixtures", "testdata"])
def test_fixture_inputs_are_excluded(directory: str, tmp_path: Path) -> None:
    root = _write_root(tmp_path, _DECLARED_REGION, {directory: "ghost = true\n"})

    assert _check_env(root, directory) == []


def test_generated_tfvars_are_excluded(tmp_path: Path) -> None:
    root = _write_root(tmp_path, _DECLARED_REGION, {"dev": "# Code generated. DO NOT EDIT.\nghost = true\n"})

    assert _check_env(root, "dev") == []


def test_repeated_checks_observe_sibling_file_changes(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "enabled" {\n  type = bool\n}\n',
        {"dev": "enabled = true\n", "prod": "enabled = true\n"},
    )
    assert len(_check_env(root, "dev")) == 1

    (root / "env" / "prod" / _TFVARS_NAME).write_text("enabled = false\n", encoding="utf-8")

    assert _check_env(root, "dev") == []


@pytest.mark.parametrize("label", [r'"\u0072egion"', r'"\U00000072egion"'])
def test_escaped_variable_label_does_not_create_orphan_inputs(tmp_path: Path, label: str) -> None:
    root = _write_root(
        tmp_path,
        f"variable {label} {{\n  type = string\n}}\n",
        {"dev": 'region = "east"\n', "prod": 'region = "west"\n'},
    )
    assert _check_env(root, "dev") == []
    assert _check_env(root, "prod") == []


@pytest.mark.parametrize(
    ("type_name", "value"), [("bool", "((false))"), ("number", "((123))"), ("string", '("false")')]
)
def test_grouped_constant_inputs_keep_the_declared_scalar_type(tmp_path: Path, type_name: str, value: str) -> None:
    root = _write_root(
        tmp_path,
        f'variable "setting" {{\n  type = {type_name}\n}}\n',
        {"dev": f"setting = {value}\n", "prod": f"setting = {value}\n"},
    )
    findings = _check_env(root, "dev")
    assert len(findings) == 1
    assert "required-but-constant" in findings[0].message


def test_grouped_distinct_string_inputs_are_not_collapsed_to_booleans(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "setting" {\n  type = string\n}\n',
        {"dev": 'setting = ("false")\n', "prod": 'setting = ("0")\n'},
    )
    assert _check_env(root, "dev") == []


def test_grouped_quoted_numeric_input_is_never_echoed(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "account" {\n  type = number\n}\n',
        {"dev": 'account = (("123456789012"))\n', "prod": 'account = (("123456789012"))\n'},
    )
    findings = _check_env(root, "dev")
    assert len(findings) == 1
    assert "123456789012" not in findings[0].message


def test_hcl_long_unicode_escape_is_a_known_constant_input(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "region" {\n  type = string\n  default = "east"\n}\n',
        {"dev": r'region = "\U00000077est"' + "\n", "prod": 'region = "west"\n'},
    )
    findings = _check_env(root, "dev")
    assert len(findings) == 1
    assert "constant-everywhere" in findings[0].message
