from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.require_cloud_sql_encrypted_connections import RequireCloudSqlEncryptedConnections


def _instance(ip_configuration: str) -> str:
    return f'resource "google_sql_database_instance" "main" {{\n  settings {{\n{ip_configuration}  }}\n}}\n'


def _lines(source: str, path: str = "main.tf") -> list[int]:
    return [finding.line for finding in RequireCloudSqlEncryptedConnections().check(Path(path), source)]


def test_documented_examples() -> None:
    verify_native_rule(RequireCloudSqlEncryptedConnections, analyze)


@pytest.mark.parametrize(
    ("ip_configuration", "lines"),
    [
        ("    ip_configuration {\n      ipv4_enabled = false\n    }\n", [3]),
        ('    ip_configuration {\n      ssl_mode = "ALLOW_UNENCRYPTED_AND_ENCRYPTED"\n    }\n', [4]),
        ('    ip_configuration {\n      ssl_mode     = "ENCRYPTED_ONLY"\n      ipv4_enabled = true\n    }\n', [5]),
        ("    ip_configuration {\n      ipv4_enabled = true\n    }\n", [3, 4]),
        ("    tier = var.tier\n", [1]),
    ],
)
def test_reports_evidence_shapes(ip_configuration: str, lines: list[int]) -> None:
    assert _lines(_instance(ip_configuration)) == lines


@pytest.mark.parametrize(
    "ip_configuration",
    [
        '    ip_configuration {\n      ssl_mode     = "ENCRYPTED_ONLY"\n      ipv4_enabled = false\n    }\n',
        '    ip_configuration {\n      ssl_mode = "TRUSTED_CLIENT_CERTIFICATE_REQUIRED"\n    }\n',
        "    ip_configuration {\n      ssl_mode     = var.ssl_mode\n      ipv4_enabled = var.public\n    }\n",
        (
            '    dynamic "ip_configuration" {\n      for_each = [1]\n      content {\n'
            "        ssl_mode = var.ssl_mode\n      }\n    }\n"
        ),
    ],
)
def test_accepts_encrypted_or_variable_driven(ip_configuration: str) -> None:
    assert _lines(_instance(ip_configuration)) == []


def test_reads_dynamic_settings_content() -> None:
    source = (
        'resource "google_sql_database_instance" "clone" {\n  dynamic "settings" {\n    for_each = [1]\n'
        "    content {\n      ip_configuration {\n        ipv4_enabled = true\n      }\n    }\n  }\n}\n"
    )
    assert _lines(source) == [5, 6]


@pytest.mark.parametrize(
    ("source", "path"),
    [
        ('data "google_sql_database_instance" "main" {\n  name = "main"\n}\n', "main.tf"),
        ('resource "google_sql_database_instance" "main" {\n}\n', "main.tfvars"),
        ('resource "google_sql_database_instance" "main" {\n', "main.tf"),
    ],
)
def test_ignores_non_resources(source: str, path: str) -> None:
    assert _lines(source, path) == []
