from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rule_base import DefaultLevel
from sarj_iac_lint.rules.no_terraform_guard_blocks import NoTerraformGuardBlocks
from sarj_iac_lint.rules.require_closed_string_enum_validation import RequireClosedStringEnumValidation


def test_documented_examples() -> None:
    verify_native_rule(RequireClosedStringEnumValidation, analyze)


@pytest.mark.parametrize(
    ("example_name", "files", "focus_path"),
    [
        (name, example.files, example.focus_path)
        for name, example in (
            RequireClosedStringEnumValidation.documentation.examples.items()
            if RequireClosedStringEnumValidation.documentation
            else ()
        )
        if example.expected_count == 0
    ],
)
def test_recommended_closed_set_examples_pass_sarj222(
    tmp_path: Path, example_name: str, files: dict[str, str], focus_path: str
) -> None:
    case_dir = tmp_path / example_name
    case_dir.mkdir(exist_ok=True)
    for name, content in files.items():
        (case_dir / name).write_text(content)
    target = case_dir / focus_path
    assert analyze([RequireClosedStringEnumValidation.id, NoTerraformGuardBlocks.id], [target]) == []


@pytest.mark.parametrize(
    ("declaration", "reader", "expected"),
    [
        (
            'variable "routing_mode" {\n  type = string\n}\n',
            'locals {\n  is_proxy = var.routing_mode == "proxy"\n}\n',
            1,
        ),
        (
            'variable "routing_mode" {\n  type = string\n}\n',
            'locals {\n  is_proxy = "proxy" != lower(var.routing_mode)\n}\n',
            1,
        ),
        (
            'variable "routing_mode" {\n  type = string\n}\n',
            'locals {\n  supported = contains(["direct", "proxy"], var.routing_mode)\n}\n',
            1,
        ),
        (
            (
                'variable "chart_version" {\n  type = string\n}\n'
                'variable "use_vendored" {\n  type = bool\n'
                '  validation {\n    condition = !var.use_vendored || var.chart_version == "1.9.0"\n'
                '    error_message = "vendored version mismatch"\n  }\n}\n'
            ),
            "",
            0,
        ),
        (
            (
                'variable "routing_mode" {\n  type = string\n  validation {\n'
                '    condition = contains(["direct", "proxy"], var.routing_mode)\n'
                '    error_message = "Invalid mode."\n  }\n}\n'
            ),
            'locals {\n  is_proxy = var.routing_mode == "proxy"\n}\n',
            0,
        ),
        (
            (
                'variable "routing_mode" {\n  type = string\n  validation {\n'
                '    condition = var.routing_mode == "direct" || var.routing_mode == "proxy"\n'
                '    error_message = "Invalid mode."\n  }\n}\n'
            ),
            'locals {\n  is_proxy = var.routing_mode == "proxy"\n}\n',
            0,
        ),
        (
            'variable "uptime_host" {\n  type = string\n  default = ""\n}\n',
            'locals {\n  enabled = var.uptime_host != ""\n}\n',
            0,
        ),
        (
            'variable "feature_flag" {\n  type = string\n}\n',
            'locals {\n  enabled = var.feature_flag == "true"\n}\n',
            0,
        ),
        (
            'variable "environment" {\n  type = string\n}\n',
            'locals {\n  is_dev = var.environment == "dev"\n}\n',
            0,
        ),
        (
            'variable "project_id" {\n  type = string\n}\n',
            (
                'provider "google" {\n  project = var.project_id\n}\n'
                'locals {\n  is_special = var.project_id == "example-prod"\n}\n'
            ),
            0,
        ),
        (
            (
                'variable "routing_mode" {\n  type = string\n  validation {\n'
                '    condition = var.routing_mode != "legacy"\n'
                '    error_message = "Legacy mode is unsupported."\n  }\n}\n'
            ),
            "",
            0,
        ),
        (
            (
                'variable "profile" {\n  type    = string\n  default = "standard"\n  validation {\n'
                "    condition = (\n"
                '      contains(["standard", "strict"], var.profile) &&\n'
                '      (var.environment != "production" || var.profile == "strict")\n'
                "    )\n"
                '    error_message = "Production may only run strict."\n  }\n}\n'
            ),
            'locals {\n  is_strict = var.profile == "strict"\n}\n',
            0,
        ),
        (
            (
                'variable "mode" {\n  type    = string\n  default = null\n  validation {\n'
                '    condition     = var.mode == null || contains(["direct", "proxy"], var.mode)\n'
                '    error_message = "Invalid mode."\n  }\n}\n'
            ),
            'locals {\n  is_proxy = var.mode == "proxy"\n}\n',
            0,
        ),
        (
            (
                'variable "mode" {\n  type    = string\n  default = null\n  validation {\n'
                '    condition     = var.mode == null || var.mode == "direct" || var.mode == "proxy"\n'
                '    error_message = "Invalid mode."\n  }\n}\n'
            ),
            'locals {\n  is_proxy = var.mode == "proxy"\n}\n',
            0,
        ),
        (
            (
                'variable "mode" {\n  type    = string\n  default = null\n  validation {\n'
                '    condition     = var.mode == null ? true : contains(["direct", "proxy"], var.mode)\n'
                '    error_message = "Invalid mode."\n  }\n}\n'
            ),
            'locals {\n  is_proxy = var.mode == "proxy"\n}\n',
            0,
        ),
        (
            (
                'variable "mode" {\n  type    = string\n  default = null\n  validation {\n'
                '    condition     = var.mode != null ? contains(["direct", "proxy"], var.mode) : true\n'
                '    error_message = "Invalid mode."\n  }\n}\n'
            ),
            'locals {\n  is_proxy = var.mode == "proxy"\n}\n',
            0,
        ),
        (
            (
                'variable "mode" {\n  type = string\n  validation {\n'
                '    condition     = contains(toset(["direct", "proxy"]), var.mode)\n'
                '    error_message = "Invalid mode."\n  }\n}\n'
            ),
            'locals {\n  is_proxy = var.mode == "proxy"\n}\n',
            0,
        ),
        (
            (
                'variable "mode" {\n  type = string\n  validation {\n'
                '    condition     = contains(["direct", "proxy"], lower(trimspace(var.mode)))\n'
                '    error_message = "Invalid mode."\n  }\n}\n'
            ),
            'locals {\n  is_proxy = var.mode == "proxy"\n}\n',
            0,
        ),
        (
            (
                'variable "mode" {\n  type = string\n  validation {\n'
                '    condition     = var.mode != "legacy"\n'
                '    error_message = "Legacy mode is unsupported."\n  }\n}\n'
            ),
            'locals {\n  is_proxy = var.mode == "proxy"\n}\n',
            1,
        ),
        (
            (
                'variable "mode" {\n  type = string\n  validation {\n'
                '    condition     = var.other == "a" || var.mode == "proxy"\n'
                '    error_message = "Invalid mode."\n  }\n}\n'
            ),
            'locals {\n  is_proxy = var.mode == "proxy"\n}\n',
            1,
        ),
        (
            (
                'variable "mode" {\n  type    = string\n  default = null\n  validation {\n'
                "    condition     = var.mode == null\n"
                '    error_message = "Mode must be null."\n  }\n}\n'
            ),
            'locals {\n  is_proxy = var.mode == "proxy"\n}\n',
            1,
        ),
        (
            'variable "trace_runtime" {\n  type    = string\n  default = "disabled"\n}\n',
            (
                "locals {\n"
                '  endpoint = lookup({ kubernetes = "http://a", vm = "http://b" }, var.trace_runtime, null)\n'
                "}\n"
            ),
            1,
        ),
        (
            'variable "routing_mode" {\n  type = string\n}\n',
            "locals {\n  weight = try({ direct = 1, proxy = 2 }[var.routing_mode], 0)\n}\n",
            1,
        ),
        (
            'variable "routing_mode" {\n  type = string\n}\n',
            'locals {\n  cmd = "${var.routing_mode == "proxy" ? "--proxy" : ""}"\n}\n',
            1,
        ),
        (
            'variable "routing_mode" {\n  type = string\n}\n',
            'locals {\n  is_proxy = lower(trimspace(var.routing_mode)) == "proxy"\n}\n',
            1,
        ),
        (
            'variable "routing_mode" {\n  type = string\n}\n',
            'locals {\n  is_proxy = (var.routing_mode) == ("proxy")\n}\n',
            1,
        ),
        (
            'variable "routing_mode" {\n  type = string\n}\n',
            'locals {\n  ok = contains(toset(["direct", "proxy"]), lower(trimspace(var.routing_mode)))\n}\n',
            1,
        ),
        (
            'variable "routing_mode" {\n  type = string\n}\n',
            'locals {\n  ok = contains(tolist(["direct", "proxy"]), var.routing_mode)\n}\n',
            1,
        ),
        (
            'variable "routing_mode" {\n  type = (string)\n}\n',
            'locals {\n  is_proxy = var.routing_mode == "proxy"\n}\n',
            1,
        ),
        (
            'variable "region_key" {\n  type = string\n}\n',
            "locals {\n  selected = lookup(local.dynamic_map, var.region_key, {})\n}\n",
            0,
        ),
        (
            'variable "mode" {\n  type = string\n}\n',
            "locals {\n  selected = lookup({ for k, v in var.items : k => v }, var.mode, null)\n}\n",
            0,
        ),
        (
            'variable "routing_mode" {\n  type = string\n}\n',
            "locals {\n  weight = { direct = 1, proxy = 2 }[var.routing_mode]\n}\n",
            0,
        ),
        (
            'variable "routing_mode" {\n  type = string\n}\n',
            'locals {\n  ok = contains([format("%s", var.other)], var.routing_mode)\n}\n',
            0,
        ),
        (
            'variable "routing_mode" { # sarj-noqa: SARJ254\n  type = string\n}\n',
            'locals {\n  is_proxy = var.routing_mode == "proxy"\n}\n',
            0,
        ),
    ],
)
def test_reports_unvalidated_string_enum_comparisons(
    tmp_path: Path, declaration: str, reader: str, expected: int
) -> None:
    (tmp_path / "variables.tf").write_text(declaration)
    (tmp_path / "main.tf").write_text(reader)

    findings = analyze([RequireClosedStringEnumValidation.id], [tmp_path / "variables.tf"])

    assert len(findings) == expected
    assert all(item.code == "SARJ254" and item.severity is DefaultLevel.WARNING for item in findings)


def test_malformed_hcl_returns_empty_without_crashing(tmp_path: Path) -> None:
    broken = tmp_path / "broken.tf"
    source = 'variable "routing_mode" {\n  type = string\n  default = "unterminated\n'
    broken.write_text(source)

    rule = RequireClosedStringEnumValidation()
    assert rule.check(broken, source) == []


def test_standalone_rule_reused_across_directories_does_not_leak_state(tmp_path: Path) -> None:
    dir_a = tmp_path / "mod_a"
    dir_b = tmp_path / "mod_b"
    dir_a.mkdir()
    dir_b.mkdir()

    source_a = (
        'variable "project_id" {\n  type = string\n}\n'
        'provider "google" {\n  project = var.project_id\n}\n'
        'locals {\n  is_special = var.project_id == "alpha"\n}\n'
    )
    source_b = 'variable "project_id" {\n  type = string\n}\nlocals {\n  is_special = var.project_id == "alpha"\n}\n'
    path_a = dir_a / "main.tf"
    path_b = dir_b / "main.tf"
    path_a.write_text(source_a)
    path_b.write_text(source_b)

    rule = RequireClosedStringEnumValidation()
    assert rule.check(path_a, source_a) == []
    findings_b = rule.check(path_b, source_b)
    assert len(findings_b) == 1
    assert findings_b[0].code == "SARJ254"
