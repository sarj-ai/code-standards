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
