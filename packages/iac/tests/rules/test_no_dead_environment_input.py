from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

import pytest

from sarj_iac_lint.__main__ import main
from sarj_iac_lint.rule_base import is_suppressed
from sarj_iac_lint.rules.no_dead_environment_input import NoDeadEnvironmentInput


if TYPE_CHECKING:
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


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _write_root(tmp_path: Path, variables: str, envs: dict[str, str]) -> Path:
    root = tmp_path / "stack"
    _write(root / "variables.tf", variables)
    for env, tfvars in envs.items():
        env_dir = root / "env" / env
        _write(env_dir / _TFVARS_NAME, tfvars)
    return root


def _check_file(path: Path) -> list[Diagnostic]:
    return NoDeadEnvironmentInput().check(path, path.read_text(encoding="utf-8"))


def _check_tree(base: Path, files: dict[str, str], name: str, *, project: bool) -> list[Diagnostic]:
    root = base.resolve() / "repo" / "stack"
    paths = {(root / path).resolve(): source for path, source in files.items()}
    for path, source in paths.items():
        _write(path, source)
    sources = {PurePosixPath(path.relative_to(base.resolve())): source for path, source in paths.items()}
    return NoDeadEnvironmentInput.check_project(base.resolve(), sources) if project else _check_file(root / name)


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
        _write(tmp_path / file_path, file_source)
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
    [diag] = _check_env(root, "dev")
    assert "constant-everywhere" in diag.message
    assert diag.code == "SARJ205"
    assert "dev, prod" in diag.message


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
    [diag] = _check_env(root, "dev")
    assert "required-but-constant" in diag.message
    assert "`region`" in diag.message
    assert "dev, prod" in diag.message


def test_flags_an_orphaned_key_with_no_declaration(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        _DECLARED_TIER,
        {"dev": 'redis_tier = "BASIC"\ngke_enabled = true\n', "prod": 'redis_tier = "STANDARD_HA"\n'},
    )
    [diag] = _check_env(root, "dev")
    assert "orphaned-key" in diag.message
    assert "`gke_enabled`" in diag.message
    assert (diag.line, diag.col) == (2, 1)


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
    _write(root / "variables.tf", _DECLARED_BOOL)
    _write(root / "dev.tfvars", 'pagerduty_enabled = "false"\n')
    _write(root / "prod.tfvars", 'pagerduty_enabled = "false"\n')
    diags = _check_file(root / "dev.tfvars")
    assert len(diags) == 1
    assert "constant-everywhere" in diags[0].message


def test_a_tfvars_without_a_variable_declaring_root_produces_nothing(tmp_path: Path) -> None:
    orphan_dir = tmp_path / "fixtures"
    tfvars = _write(orphan_dir / "dev.tfvars", "anything = true\n")
    assert _check_file(tfvars) == []


def test_non_tfvars_files_are_ignored(tmp_path: Path) -> None:
    tf = _write(tmp_path / "main.tf", 'variable "x" {\n  default = 1\n}\n')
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
    _write(root / "envs.json", json.dumps(manifest))
    assert _check_env(root, "dev") == []


def test_an_incomplete_environment_set_emits_no_speculative_diagnostic(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        _DECLARED_BOOL,
        {"dev": 'pagerduty_enabled = "false"\n', "preview": 'pagerduty_enabled = "false"\n'},
    )
    _write(root / "envs.json", '{"prod": {"tfvars_secret": "production-tfvars"}}')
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
    _write(staging / "terraform.tfvars.json", '{"pagerduty_enabled": "false"}')
    assert len(_check_env(root, "dev")) == 1


def test_blind_roots_keep_only_the_declaration_based_finding(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "tier" {\n  type    = string\n  default = "BASIC"\n}\n',
        {"dev": 'tier = "BASIC"\nghost = 1\n', "preview": 'tier = "BASIC"\n'},
    )
    _write(root / "envs.json", '{"prod": {"tfvars_secret": "production-tfvars"}}')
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
    _write(root / "envs.json", "{not json")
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
    _write(root / "envs.json", '{"prod": {"tfvars_secret": "production-tfvars"}}')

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
    _write(vendored / "variables.tf", _DECLARED_TIER)
    tfvars = _write(vendored / "dev.tfvars", "ghost = 1\n")
    assert _check_file(tfvars) == []


def test_a_secret_valued_assignment_is_named_but_never_echoed(tmp_path: Path) -> None:
    secret = "correct-horse-battery-staple"
    root = _write_root(
        tmp_path,
        'variable "database_password" {\n  type = string\n}\n',
        {"dev": f'database_password = "{secret}"\n', "prod": f'database_password = "{secret}"\n'},
    )

    [finding] = _check_env(root, "dev")

    assert "required-but-constant: `database_password`" in finding.message
    assert secret not in finding.message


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

    [finding] = _check_env(root, "dev")

    assert finding.message.startswith("sensitive-constant: `api_enabled`")
    assert "shared secret source" in finding.message
    assert "matching values alone do not establish" in finding.message
    assert "do not hard-code a default" in finding.message
    assert "(true)" not in finding.message


def test_sensitive_false_keeps_normal_nonsecret_remediation(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "api_enabled" {\n  type      = bool\n  sensitive = false\n}\n',
        {"dev": "api_enabled = true\n", "prod": "api_enabled = true\n"},
    )

    [finding] = _check_env(root, "dev")

    assert finding.message.startswith("required-but-constant: `api_enabled`")
    assert "(true)" in finding.message


def test_a_list_value_is_not_compared_without_full_type_normalization(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "hosts" {\n  type = list(string)\n}\n',
        {"dev": 'hosts = ["a.internal"]\n', "prod": 'hosts = ["a.internal"]\n'},
    )

    assert _check_env(root, "dev") == []


def test_a_backup_tfvars_is_neither_linted_nor_an_environment(tmp_path: Path) -> None:
    root = tmp_path / "stack"
    _write(root / "variables.tf", _DECLARED_REGION)
    live = _write(root / "production.tfvars", _REGION_ASSIGNMENT)
    backup = _write(root / "backup.tfvars", _REGION_ASSIGNMENT)

    assert _check_file(backup) == []
    assert _check_file(live) == []


@pytest.mark.parametrize("label", ["backup", "old", "copy", "tmp", "example", "sample", "template", "prod.bak"])
def test_copy_and_specimen_labels_are_not_environments(label: str, tmp_path: Path) -> None:
    root = tmp_path / "stack"
    _write(root / "variables.tf", _DECLARED_REGION)
    live = _write(root / "prod.tfvars", _REGION_ASSIGNMENT)
    specimen = _write(root / f"{label}.tfvars", _REGION_ASSIGNMENT)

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
    _write(root / "variables.tf", _DECLARED_REGION)
    first = _write(root / "a.auto.tfvars", _REGION_ASSIGNMENT)
    _write(root / "b.auto.tfvars", 'region = "me-central2"\n')

    assert not [d for d in _check_file(first) if d.message.startswith("required-but-constant:")]


def test_a_specimen_word_inside_a_longer_name_is_still_an_environment(tmp_path: Path) -> None:
    root = tmp_path / "stack"
    _write(root / "variables.tf", _DECLARED_REGION)
    west = _write(root / "old-west.tfvars", _REGION_ASSIGNMENT)
    _write(root / "prod.tfvars", _REGION_ASSIGNMENT)

    assert [d for d in _check_file(west) if "old-west, prod" in d.message]


def test_one_json_environment_with_no_default_is_not_compared(tmp_path: Path) -> None:
    root = tmp_path / "stack"
    _write(root / "variables.tf", _DECLARED_REGION)
    json_tfvars = _write(root / "dev.tfvars.json", '{"region": "me-central2"}')

    assert _check_file(json_tfvars) == []


def test_json_orphan_has_the_top_level_key_location(tmp_path: Path) -> None:
    root = _write_root(tmp_path, _DECLARED_REGION, {})
    path = _write(root / "dev.tfvars.json", '{\n  "region": "west",\n  "ghost": {"region": "nested"}\n}\n')

    [finding] = _check_file(path)

    assert "orphaned-key: `ghost`" in finding.message
    assert (finding.line, finding.col) == (3, 3)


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
    path = _write(root / "staging.tfvars.json", source)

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
    path = _write(root / "prod.tfvars.json", json.dumps({"input": native}))

    assert len(_check_file(path)) == expected
    assert len(_check_env(root, "dev")) == expected


def test_json_literal_template_looking_string_is_not_reinterpreted(tmp_path: Path) -> None:
    root = _write_root(tmp_path, _DECLARED_REGION, {})
    for env in ("dev", "prod"):
        _write(root / f"{env}.tfvars.json", '{"region":"${literal}"}')

    assert len(_check_file(root / "dev.tfvars.json")) == 1


def test_json_sensitive_equals_default_never_prints_value(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path, 'variable "token" {\n  type = string\n  sensitive = true\n  default = "secret-marker"\n}\n', {}
    )
    path = _write(root / "dev.tfvars.json", '{"token":"secret-marker"}')

    [finding] = _check_file(path)

    assert "equals-default" in finding.message
    assert "secret-marker" not in finding.message


def test_json_decimal_precision_is_preserved(tmp_path: Path) -> None:
    root = _write_root(tmp_path, 'variable "input" {\n  type = number\n}\n', {})
    first = _write(root / "dev.tfvars.json", '{"input":1.00000000000000000001}')
    _write(root / "prod.tfvars.json", '{"input":1.00000000000000000002}')

    assert _check_file(first) == []


def test_json_extreme_numeric_string_conversion_abstains(tmp_path: Path) -> None:
    root = _write_root(tmp_path, 'variable "input" {\n  type = string\n}\n', {})
    for env in ("dev", "prod"):
        _write(root / f"{env}.tfvars.json", '{"input":1e100000000}')

    assert _check_file(root / "dev.tfvars.json") == []


@pytest.mark.parametrize("scalar_type", ["number", "bool", "string"])
def test_quoted_unrepresentable_json_number_preserves_string_literals(scalar_type: str, tmp_path: Path) -> None:
    root = _write_root(tmp_path, f'variable "input" {{\n  type = {scalar_type}\n}}\n', {})
    for env in ("dev", "prod"):
        _write(root / f"{env}.tfvars.json", '{"input":"1e9999999999999999999999999"}')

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
    path = _write(root / "prod.tfvars.json", '{"input":123456789012345678901234567892}')

    assert _check_file(path) == []
    assert _check_env(root, "dev") == []


@pytest.mark.parametrize("name", ["terraform.tfvars.json", "settings.auto.tfvars.json"])
def test_json_auto_loaded_baseline_with_named_files_abstains(name: str, tmp_path: Path) -> None:
    root = _write_root(tmp_path, _DECLARED_REGION, {"dev": _REGION_ASSIGNMENT, "prod": _REGION_ASSIGNMENT})
    path = _write(root / name, '{"region":"me-central2"}')

    assert _check_file(path) == []
    assert _check_env(root, "dev") == []


def test_hcl_and_json_auto_files_form_one_environment(tmp_path: Path) -> None:
    root = _write_root(tmp_path, _DECLARED_REGION, {})
    _write(root / "a.auto.tfvars", _REGION_ASSIGNMENT)
    path = _write(root / "b.auto.tfvars.json", '{"region":"me-central2"}')

    assert _check_file(path) == []


def test_mixed_files_conflicting_for_one_environment_blind_comparisons(tmp_path: Path) -> None:
    root = _write_root(tmp_path, _DECLARED_REGION, {"dev": _REGION_ASSIGNMENT, "prod": _REGION_ASSIGNMENT})
    _write(root / "env" / "dev" / "terraform.tfvars.json", '{"region":"east"}')

    assert _check_env(root, "prod") == []


def test_json_unreadable_sibling_blinds_comparisons(tmp_path: Path) -> None:
    root = _write_root(tmp_path, _DECLARED_REGION, {"dev": _REGION_ASSIGNMENT, "prod": _REGION_ASSIGNMENT})
    path = _write(root / "staging.tfvars.json", '{"region":"me-central2"}')
    path.chmod(0o000)
    try:
        assert _check_env(root, "prod") == []
    finally:
        path.chmod(0o600)


def test_unreadable_sibling_directory_blinds_comparisons(tmp_path: Path) -> None:
    root = _write_root(tmp_path, 'variable "region" {\n  type = string\n  default = "west"\n}\n', {})
    live = _write(root / "env" / "dev" / "terraform.tfvars.json", '{"region":"west"}')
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
    path = _write(root / name, '{"ghost":true}')

    assert _check_file(path) == []


@pytest.mark.parametrize("directory", ["fixture", "fixtures", "testdata"])
def test_json_fixture_inputs_are_excluded(directory: str, tmp_path: Path) -> None:
    root = _write_root(tmp_path, _DECLARED_REGION, {})
    path = _write(root / directory / "dev.tfvars.json", '{"ghost":true}')

    assert _check_file(path) == []


@pytest.mark.parametrize("suffix", [".tfvars", ".tfvars.json"])
@pytest.mark.parametrize("directory", ["fixture", "fixtures", "testdata"])
def test_fixture_files_do_not_invent_a_second_environment(suffix: str, directory: str, tmp_path: Path) -> None:
    root = _write_root(tmp_path, _DECLARED_REGION, {})
    source = '{"region":"west"}' if suffix.endswith(".json") else 'region = "west"\n'
    live = _write(root / f"dev{suffix}", source)
    fixture = _write(root / directory / f"prod{suffix}", source)

    assert _check_file(live) == []
    assert _check_file(fixture) == []


@pytest.mark.parametrize("suffix", [".tfvars", ".tfvars.json"])
def test_fixture_sibling_does_not_hide_defaults_or_valid_orphan_check(suffix: str, tmp_path: Path) -> None:
    root = _write_root(tmp_path, 'variable "region" {\n  type = string\n  default = "west"\n}\n', {})
    live = _write(
        root / "env" / "dev" / f"terraform{suffix}",
        '{"region":"west","ghost":true}' if suffix.endswith(".json") else 'region = "west"\nghost = true\n',
    )
    _write(
        root / "env" / "fixtures" / f"terraform{suffix}",
        '{"region":"east"}' if suffix.endswith(".json") else 'region = "east"\n',
    )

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
    _write(live, source)
    generated = _write(root / "env" / "prod" / f"terraform{suffix}", "# Generated fixture. DO NOT EDIT.\n" + source)

    assert len(_check_file(live)) == 1
    assert _check_file(generated) == []


def test_generated_hcl_fixture_does_not_invent_a_second_environment(tmp_path: Path) -> None:
    root = _write_root(tmp_path, _DECLARED_REGION, {"dev": 'region = "west"\n'})
    _write(root / "prod.tfvars", '# Generated fixture. DO NOT EDIT.\nregion = "west"\n')

    assert _check_env(root, "dev") == []


def test_json_escaped_orphan_key_location_and_decoded_name(tmp_path: Path) -> None:
    root = _write_root(tmp_path, _DECLARED_REGION, {})
    path = _write(root / "dev.tfvars.json", '{"region":{"ghost":true},"gh\\u006fst":true}')

    [finding] = _check_file(path)

    assert "`ghost`" in finding.message
    assert (finding.line, finding.col) == (1, 26)


def test_unreadable_declaration_suppresses_orphans_and_comparisons(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path, _DECLARED_REGION, {"dev": _REGION_ASSIGNMENT + "hidden = true\n", "prod": _REGION_ASSIGNMENT}
    )
    hidden = _write(root / "extra.tf", 'variable "hidden" { type = bool }\n')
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
    _write(root / "extra.tf", declaration)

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
    _write(
        root / name,
        'variable "region" {\n  type = string\n  default = "east"\n}\n'
        if name.endswith(".tf")
        else '{"variable":{"region":{"default":"east"}}}',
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
    source = _write(external / _TFVARS_NAME, _REGION_ASSIGNMENT)
    root = tmp_path / "stack"
    _write(root / "variables.tf", _DECLARED_REGION)
    env_dir = root / "env" / "dev"
    env_dir.mkdir(parents=True)
    linked = env_dir / _TFVARS_NAME
    linked.symlink_to(source)
    (root / "env" / "staging").mkdir()

    assert _check_file(linked) == []


def test_a_symlinked_alias_is_not_a_second_environment(tmp_path: Path) -> None:
    root = tmp_path / "stack"
    _write(root / "variables.tf", _DECLARED_REGION)
    live = _write(root / "prod.tfvars", _REGION_ASSIGNMENT)
    (root / "current.tfvars").symlink_to(live)

    assert _check_file(live) == []


def test_env_directory_of_named_files_is_one_environment_each(tmp_path: Path) -> None:
    root = tmp_path / "stack"
    _write(root / "variables.tf", 'variable "gke_enabled" {\n  type    = bool\n  default = false\n}\n')
    env = root / "env"
    dev = _write(env / "dev.tfvars", "gke_enabled = true\n")
    _write(env / "prod.tfvars", "gke_enabled = true\n")

    messages = [d.message for d in _check_file(dev)]

    assert [m for m in messages if m.startswith("constant-everywhere:") and "dev, prod" in m]


def test_an_auto_loaded_var_file_beside_named_environments_goes_blind(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "gke_enabled" {\n  type    = bool\n  default = false\n}\n',
        {"dev": "gke_enabled = true\n", "prod": "gke_enabled = true\n"},
    )
    _write(root / "terraform.tfvars", "gke_enabled = true\n")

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
    conflicting = _write(root / "prod.tfvars", "gke_enabled = false\n")

    across_root = [d.message for d in (*_check_env(root, "dev"), *_check_file(conflicting))]

    assert not [m for m in across_root if m.startswith("constant-everywhere:")]
    assert not across_root


def test_two_files_agreeing_about_one_environment_stay_analyzable(tmp_path: Path) -> None:
    root = _write_root(
        tmp_path,
        'variable "gke_enabled" {\n  type    = bool\n  default = false\n}\n',
        {"prod": "gke_enabled = true\n", "dev": "gke_enabled = true\n"},
    )
    _write(root / "prod.tfvars", "gke_enabled = true\n")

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
    _write(root / "extra.tf.json", '{"variable":{"json_declared":{"type":"bool"}}}')

    assert _check_env(root, "dev") == []


@pytest.mark.parametrize("name", ["backend.tfvars", "backend-config.tfvars"])
def test_backend_configuration_is_not_assumed_to_be_variable_input(name: str, tmp_path: Path) -> None:
    root = tmp_path / "stack"
    _write(root / "variables.tf", _DECLARED_REGION)
    backend = _write(root / name, 'bucket = "terraform-state"\n')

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

    _write(root / "env" / "prod" / _TFVARS_NAME, "enabled = false\n")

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


_DECLARED_GHOST = 'variable "ghost" {}\n'
_DECLARED_GHOST_JSON = '{"variable": {"ghost": {}}}'
_CALLS_NETWORK = 'module "network" {\n  source = "./modules/network"\n}\n'


@dataclass(frozen=True, slots=True)
class _OtherRootCase:
    name: str
    extra: dict[str, str]
    lines: list[int]


_OTHER_ROOT_CASES: dict[str, _OtherRootCase] = {
    "folder named like the file": _OtherRootCase("vars/ghost.tfvars", {"stacks/ghost/main.tf": _DECLARED_GHOST}, []),
    "sibling root named like the file": _OtherRootCase("vars/ghost.tfvars", {"../ghost/main.tf": _DECLARED_GHOST}, []),
    "JSON declarations and input": _OtherRootCase(
        "vars/ghost.tfvars.json",
        {"ghost/main.tf.json": _DECLARED_GHOST_JSON},
        [],
    ),
    "sibling root in JSON": _OtherRootCase("vars/ghost.tfvars", {"../ghost/main.tf.json": _DECLARED_GHOST_JSON}, []),
    "nested root in JSON": _OtherRootCase("vars/ghost.tfvars", {"stacks/ghost/main.tf.json": _DECLARED_GHOST_JSON}, []),
    "module called from JSON": _OtherRootCase(
        "vars/network.tfvars",
        {
            "network/main.tf": _DECLARED_GHOST,
            "main.tf.json": '{"module": {"network": {"source": "./network"}}}',
        },
        [1],
    ),
    "only root with every key": _OtherRootCase("vars/any.tfvars", {"other/main.tf": _DECLARED_GHOST}, []),
    "nested conventional name": _OtherRootCase("vars/terraform.tfvars", {"other/main.tf": _DECLARED_GHOST}, []),
    "two roots with every key": _OtherRootCase(
        "vars/any.tfvars",
        {"other/main.tf": _DECLARED_GHOST, "third/main.tf": _DECLARED_GHOST},
        [1],
    ),
    "named folder without the key": _OtherRootCase("vars/other.tfvars", {"other/main.tf": _DECLARED_REGION}, [1]),
    "called module": _OtherRootCase(
        "vars/network.tfvars",
        {"modules/network/main.tf": _DECLARED_GHOST, "main.tf": _CALLS_NETWORK},
        [1],
    ),
    "uncalled module": _OtherRootCase("vars/any.tfvars", {"modules/other/main.tf": _DECLARED_GHOST}, [1]),
    "uncalled module named like the file": _OtherRootCase(
        "vars/ghost.tfvars", {"modules/ghost/main.tf": _DECLARED_GHOST}, [1]
    ),
    "folder whose name only contains modules": _OtherRootCase(
        "vars/any.tfvars", {"../terraform-modules/other/main.tf": _DECLARED_GHOST}, []
    ),
    "vendored folder": _OtherRootCase("vars/ghost.tfvars", {".terraform/ghost/main.tf": _DECLARED_GHOST}, [1]),
    "folder too deep": _OtherRootCase("vars/ghost.tfvars", {"a/b/ghost/main.tf": _DECLARED_GHOST}, [1]),
    "auto-loaded beside its root": _OtherRootCase(_TFVARS_NAME, {"terraform/main.tf": _DECLARED_GHOST}, [1]),
    "auto-loaded suffix beside its root": _OtherRootCase("ghost.auto.tfvars", {"ghost/main.tf": _DECLARED_GHOST}, [1]),
}


@pytest.mark.parametrize("project", [False, True], ids=["file", "project"])
@pytest.mark.parametrize("case", _OTHER_ROOT_CASES.values(), ids=_OTHER_ROOT_CASES)
def test_an_input_of_another_root_is_judged_against_that_root(
    tmp_path: Path, case: _OtherRootCase, *, project: bool
) -> None:
    text = {".json": '{"ghost": true}\n'}.get(case.name[-5:], "ghost = true\n")
    files = {"variables.tf": _DECLARED_REGION, case.name: text, **case.extra}

    findings = _check_tree(tmp_path, files, case.name, project=project)

    assert [finding.line for finding in findings] == case.lines


_NETWORK_INPUT = _REGION_ASSIGNMENT + "size = 2\ntier = true\n"
_DECLARED_SIZE = 'variable "size" {\n  type = number\n}\n'
_TIER_ON = 'variable "tier" {\n  type    = bool\n  default = true\n}\n'
_TIER_OFF = 'variable "tier" {\n  type    = bool\n  default = false\n}\n'
_NETWORK_JSON = '{"variable": {"region": {}, "size": {}, "tier": {"type": "bool", "default": false}}}'
_NETWORK_INPUT_NAME = "vars/network.tfvars"

_OWNER_CASES: dict[str, _OtherRootCase] = {
    "owner has another default": _OtherRootCase(
        _NETWORK_INPUT_NAME, {"network/main.tf": _DECLARED_REGION + _DECLARED_SIZE + _TIER_OFF}, []
    ),
    "owner has another default in JSON": _OtherRootCase(
        _NETWORK_INPUT_NAME, {"network/main.tf.json": _NETWORK_JSON}, []
    ),
    "only root with every key": _OtherRootCase(
        _NETWORK_INPUT_NAME,
        {"variables.tf": "", "other/main.tf": _DECLARED_REGION + _DECLARED_SIZE + _TIER_OFF},
        [],
    ),
    "key declared only by the nearest root": _OtherRootCase(
        _NETWORK_INPUT_NAME, {"network/main.tf": _DECLARED_REGION + _DECLARED_SIZE}, [3]
    ),
    "owner with an override file": _OtherRootCase(
        _NETWORK_INPUT_NAME,
        {"network/main.tf": _DECLARED_REGION + _DECLARED_SIZE, "network/main_override.tf": ""},
        [],
    ),
    "owner that declares a key twice": _OtherRootCase(
        _NETWORK_INPUT_NAME, {"network/main.tf": _DECLARED_REGION + _DECLARED_SIZE * 2}, []
    ),
    "two owners that explain every key together": _OtherRootCase(
        _NETWORK_INPUT_NAME,
        {"a/network/main.tf": _DECLARED_REGION + _DECLARED_SIZE, "b/network/main.tf": _DECLARED_REGION + _TIER_OFF},
        [],
    ),
    "two owners without the key": _OtherRootCase(
        _NETWORK_INPUT_NAME,
        {
            "a/network/main.tf": _DECLARED_REGION + _DECLARED_SIZE,
            "b/network/main.tf": _DECLARED_REGION + _DECLARED_SIZE,
        },
        [3],
    ),
    "folder that declares fewer keys explains nothing": _OtherRootCase(
        _NETWORK_INPUT_NAME,
        {"a/network/main.tf": _DECLARED_REGION + _DECLARED_SIZE, "b/network/main.tf": _TIER_OFF},
        [3],
    ),
    "two owners and one is incomplete": _OtherRootCase(
        _NETWORK_INPUT_NAME,
        {
            "a/network/main.tf": _DECLARED_REGION + _DECLARED_SIZE,
            "b/network/main.tf": _DECLARED_REGION + _DECLARED_SIZE,
            "b/network/override.tf": "",
        },
        [],
    ),
}


@pytest.mark.parametrize("project", [False, True], ids=["file", "project"])
@pytest.mark.parametrize("case", _OWNER_CASES.values(), ids=_OWNER_CASES)
def test_only_the_declarations_of_the_owner_count(tmp_path: Path, case: _OtherRootCase, *, project: bool) -> None:
    files = {"variables.tf": _TIER_ON, case.name: _NETWORK_INPUT, **case.extra}

    findings = _check_tree(tmp_path, files, case.name, project=project)

    assert [finding.line for finding in findings] == case.lines
    assert all("`tier` has no declaration in the parsed root `network`" in finding.message for finding in findings)


def test_an_incomplete_nearest_root_selects_no_owner(tmp_path: Path) -> None:
    path = _write(tmp_path / "vars" / "network.tfvars", _NETWORK_INPUT)
    _write(tmp_path / "variables.tf", _TIER_ON)
    _write(tmp_path / "network" / "main.tf", _DECLARED_REGION + _DECLARED_SIZE)
    _write(tmp_path / "override.tf", "")

    assert _check_file(path) == []


def test_a_folder_named_like_the_file_wins_over_a_complete_root(tmp_path: Path) -> None:
    path = _write(tmp_path / "tests" / "runner.tfvars", "region = 1\nsize = 2\nghost = true\n")
    _write(tmp_path / "variables.tf", _DECLARED_TIER)
    _write(tmp_path / "examples" / "runner" / "main.tf", _DECLARED_REGION + 'variable "size" {}\n')
    _write(
        tmp_path / "examples" / "runner-all" / "main.tf", _DECLARED_REGION + 'variable "size" {}\n' + _DECLARED_GHOST
    )

    findings = _check_file(path)

    assert [finding.line for finding in findings] == [3]
    assert "`ghost` has no declaration in the parsed root `runner`" in findings[0].message


def test_the_named_folder_that_declares_most_keys_is_chosen(tmp_path: Path) -> None:
    path = _write(tmp_path / "vars" / "network.tfvars", _REGION_ASSIGNMENT + "ghost = true\n")
    _write(tmp_path / "variables.tf", _DECLARED_TIER)
    _write(tmp_path / "a" / "network" / "main.tf", _DECLARED_REGION)
    _write(tmp_path / "b" / "network" / "main.tf", _DECLARED_REGION + _DECLARED_GHOST)

    assert _check_file(path) == []


def test_another_root_with_only_some_keys_explains_nothing(tmp_path: Path) -> None:
    path = _write(tmp_path / "vars" / "any.tfvars", _REGION_ASSIGNMENT + "ghost = true\n")
    _write(tmp_path / "variables.tf", _DECLARED_TIER)
    _write(tmp_path / "other" / "main.tf", _DECLARED_REGION)

    assert [finding.line for finding in _check_file(path)] == [1, 2]


def test_a_root_that_declares_some_keys_keeps_its_orphans(tmp_path: Path) -> None:
    path = _write(tmp_path / "runner.tfvars", _REGION_ASSIGNMENT + "ghost = true\n")
    _write(tmp_path / "variables.tf", _DECLARED_REGION)
    _write(tmp_path / "other" / "main.tf", _DECLARED_REGION + _DECLARED_GHOST)
    _write(tmp_path / "stacks" / "runner" / "main.tf", _DECLARED_GHOST)

    assert [finding.line for finding in _check_file(path)] == [2]


def test_the_search_for_another_root_stays_inside_the_repository(tmp_path: Path) -> None:
    path = _write(tmp_path / "repo" / "ghost.tfvars", "ghost = true\n")
    _write(tmp_path / "repo" / "variables.tf", _DECLARED_REGION)
    _write(tmp_path / "ghost" / "main.tf", _DECLARED_GHOST)
    assert _check_file(path) == []

    (tmp_path / "repo" / ".git").mkdir()

    assert [finding.line for finding in _check_file(path)] == [1]


@pytest.mark.parametrize(
    ("name", "folder"),
    [
        ("env/prod/terraform.tfvars", "terraform"),
        ("vars/dev.tfvars", "environments/dev"),
        ("vars/Prod-eu.tfvars", "stacks/Prod-eu"),
        ("vars/uat.tfvars", "environments/uat"),
    ],
)
def test_a_default_or_environment_name_does_not_identify_a_root(tmp_path: Path, name: str, folder: str) -> None:
    path = _write(tmp_path / name, _REGION_ASSIGNMENT + "ghost = true\n")
    _write(tmp_path / "variables.tf", _DECLARED_REGION)
    _write(tmp_path / folder / "main.tf", _DECLARED_REGION + _DECLARED_GHOST)

    assert [finding.line for finding in _check_file(path)] == [2]


@pytest.mark.parametrize("name", [_TFVARS_NAME, "ghost.auto.tfvars", "terraform.tfvars.json"])
@pytest.mark.parametrize(("start", "prefix"), [("", ""), ("", "./"), ("ghost", "../"), ("..", "stack/")])
def test_a_relative_path_keeps_the_orphans_of_an_auto_loaded_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    *,
    name: str,
    start: str,
    prefix: str,
) -> None:
    root = tmp_path / "stack"
    _write(root / "variables.tf", _DECLARED_REGION)
    _write(root / name, {".json": '{"ghost": true}\n'}.get(name[-5:], "ghost = true\n"))
    _write(root / "ghost" / "main.tf", _DECLARED_GHOST)
    monkeypatch.chdir(root / start)

    for target in (f"{prefix}{name}", prefix or "."):
        assert main(["check", "--rule", "no-dead-environment-input", target]) == 0
        assert "`ghost` has no declaration" in capsys.readouterr().out


def test_a_relative_parent_path_does_not_hide_a_module_call(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "stack"
    path = _write(root / "ghost.tfvars", "ghost = true\n")
    _write(root / "main.tf", 'module "network" {\n  source = "./network"\n}\n')
    _write(root / "network" / "main.tf", _DECLARED_GHOST)
    monkeypatch.chdir(root / "network")

    assert [finding.line for finding in _check_file(path)] == [1]
    assert [finding.line for finding in _check_file(Path("../ghost.tfvars"))] == [1]
