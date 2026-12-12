from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.require_bounded_terraform_version import RequireBoundedTerraformVersion


def test_documented_examples() -> None:
    verify_native_rule(RequireBoundedTerraformVersion, analyze)


@pytest.mark.parametrize(
    ("constraint", "backend", "expected"),
    [
        (">= 1.9", 'terraform {\n  backend "gcs" {}\n}\n', 1),
        (">= 1.9, > 1.10", "terraform {\n  cloud {}\n}\n", 1),
        (">= 1.9, < 2.0", 'terraform {\n  backend "gcs" {}\n}\n', 0),
        ("~> 1.16", 'terraform {\n  backend "gcs" {}\n}\n', 0),
        (">= 1.9", "", 0),
    ],
)
def test_reports_floor_only_constraints_in_roots(tmp_path: Path, constraint: str, backend: str, expected: int) -> None:
    (tmp_path / "versions.tf").write_text(f'terraform {{\n  required_version = "{constraint}"\n}}\n')
    (tmp_path / "backend.tf").write_text(backend)

    assert len(analyze([RequireBoundedTerraformVersion.id], [tmp_path / "versions.tf"])) == expected


@pytest.mark.parametrize(
    ("version", "expected"),
    [
        (">= 5.0", 1),
        ("> 5.0", 1),
        (">= 5.0, > 5.1", 1),
        (">= 5.0, < 6.0", 0),
        ("~> 5.0", 0),
        ("= 5.24.0", 0),
        ("5.24.0", 0),
    ],
)
def test_reports_floor_only_required_providers(tmp_path: Path, version: str, expected: int) -> None:
    target = tmp_path / "versions.tf"
    target.write_text(
        "terraform {\n"
        "  required_providers {\n"
        "    google = {\n"
        '      source  = "hashicorp/google"\n'
        f'      version = "{version}"\n'
        "    }\n"
        "  }\n"
        "}\n"
    )

    assert len(analyze([RequireBoundedTerraformVersion.id], [target])) == expected
