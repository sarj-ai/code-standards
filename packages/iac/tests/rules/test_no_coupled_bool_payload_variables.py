from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rule_base import DefaultLevel
from sarj_iac_lint.rules.no_coupled_bool_payload_variables import NoCoupledBoolPayloadVariables


def test_documented_examples() -> None:
    verify_native_rule(NoCoupledBoolPayloadVariables, analyze)


@pytest.mark.parametrize(
    ("variables_tf", "main_tf", "expected"),
    [
        (
            (
                'variable "public_access_enabled" {\n  type = bool\n  default = false\n}\n'
                'variable "authorized_networks" {\n  type = list(string)\n  default = []\n}\n'
            ),
            (
                'resource "example_db" "main" {\n'
                "  for_each = var.public_access_enabled ? toset(var.authorized_networks) : toset([])\n}\n"
            ),
            1,
        ),
        (
            (
                'variable "tls_enabled" {\n  type = bool\n  default = false\n}\n'
                'variable "tls_ca_pem" {\n  type = string\n  default = ""\n}\n'
            ),
            (
                'resource "example_core" "always" {}\n'
                'resource "example_secret" "tls_ca" {\n'
                "  count = var.tls_enabled ? 1 : 0\n"
                "  data  = var.tls_ca_pem\n}\n"
            ),
            1,
        ),
        (
            (
                'variable "use_cluster" {\n  type = bool\n  default = false\n}\n'
                'variable "cluster_ip" {\n  type = string\n  default = ""\n}\n'
                'variable "revision" {\n  type = string\n  default = ""\n}\n'
            ),
            (
                "locals {\n  cfg = {\n"
                '    endpoint = var.use_cluster ? "https://${var.cluster_ip}" : "https://fallback"\n'
                "    revision = var.revision\n"
                "  }\n}\n"
            ),
            1,
        ),
        (
            (
                'variable "use_cluster" {\n  type = bool\n  default = false\n}\n'
                'variable "revision" {\n  type = string\n  default = ""\n}\n'
            ),
            (
                "locals {\n  cfg = {\n"
                '    endpoint = var.use_cluster ? "https://a" : "https://b"\n'
                "    revision = var.revision\n"
                "  }\n}\n"
            ),
            0,
        ),
        (
            (
                'variable "enabled" {\n  type = bool\n  default = false\n}\n'
                'variable "labels" {\n  type = map(string)\n  default = {}\n}\n'
            ),
            'resource "example_service" "app" {\n  count  = var.enabled ? 1 : 0\n  labels = var.labels\n}\n',
            0,
        ),
        (
            (
                'variable "backup_enabled" {\n  type = bool\n  default = false\n}\n'
                'variable "labels" {\n  type = map(string)\n  default = {}\n}\n'
            ),
            (
                'resource "example_service" "primary" {\n  labels = var.labels\n}\n'
                'resource "example_backup" "extra" {\n'
                "  count  = var.backup_enabled ? 1 : 0\n"
                "  labels = var.labels\n}\n"
            ),
            0,
        ),
        (
            'variable "backup" {\n  type = object({ bucket = string })\n  default = null\n}\n',
            (
                'resource "example_backup" "extra" {\n'
                "  count  = var.backup != null ? 1 : 0\n"
                "  bucket = var.backup.bucket\n}\n"
            ),
            0,
        ),
    ],
)
def test_reports_coupled_bool_and_optional_payload(
    tmp_path: Path, variables_tf: str, main_tf: str, expected: int
) -> None:
    (tmp_path / "variables.tf").write_text(variables_tf)
    (tmp_path / "main.tf").write_text(main_tf)

    findings = analyze([NoCoupledBoolPayloadVariables.id], [tmp_path / "variables.tf"])

    assert len(findings) == expected
    assert all(item.code == "SARJ255" and item.severity is DefaultLevel.WARNING for item in findings)
