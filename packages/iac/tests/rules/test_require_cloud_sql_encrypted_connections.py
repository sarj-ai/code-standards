from pathlib import Path

import pytest

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rule_base import DefaultLevel
from sarj_iac_lint.rules.require_cloud_sql_encrypted_connections import RequireCloudSqlEncryptedConnections


def _instance(ip_configuration: str, *, ignore: str = "") -> str:
    lifecycle = f"  lifecycle {{ ignore_changes = {ignore} }}\n" if ignore else ""
    return f'resource "google_sql_database_instance" "main" {{\n  settings {{\n{ip_configuration}  }}\n{lifecycle}}}\n'


def _lines(source: str, path: str = "main.tf") -> list[int]:
    return [finding.line for finding in RequireCloudSqlEncryptedConnections().check(Path(path), source)]


def test_tls_advice_preserves_supported_client_certificate_verification() -> None:
    documentation = RequireCloudSqlEncryptedConnections.documentation
    assert documentation is not None
    advice = documentation.remediation
    assert 'For SQL Server, set ssl_mode = "ENCRYPTED_ONLY"' in advice
    assert "Only MySQL and PostgreSQL support TRUSTED_CLIENT_CERTIFICATE_REQUIRED" in advice
    assert "Keep that mode wherever it already verifies client certificates" in advice


def test_reports_evidence_shapes(subtests: pytest.Subtests) -> None:
    for ip_configuration, lines in [
        ("    ip_configuration {\n      ipv4_enabled = false\n    }\n", [3]),
        ("    ip_configuration {}\n", [3]),
        ('    ip_configuration {\n      ssl_mode = "ALLOW_UNENCRYPTED_AND_ENCRYPTED"\n    }\n', [4]),
        ('    ip_configuration {\n      ssl_mode     = "ENCRYPTED_ONLY"\n      ipv4_enabled = true\n    }\n', [5]),
        ("    ip_configuration {\n      ipv4_enabled = true\n    }\n", [3, 4]),
        ("    tier = var.tier\n", [1]),
    ]:
        with subtests.test(ip_configuration=ip_configuration):
            assert _lines(_instance(ip_configuration)) == lines


def test_accepts_encrypted_or_variable_driven(subtests: pytest.Subtests) -> None:
    for ip_configuration in [
        '    ip_configuration {\n      ssl_mode     = "ENCRYPTED_ONLY"\n      ipv4_enabled = false\n    }\n',
        "    ip_configuration {\n      ssl_mode     = var.ssl_mode\n      ipv4_enabled = var.public\n    }\n",
        "    ip_configuration {\n      ssl_mode = var.mode\n      ipv4_enabled = var.public ? true : null\n    }\n",
        (
            '    dynamic "ip_configuration" {\n      for_each = [1]\n      content {\n'
            "        ssl_mode = var.ssl_mode\n        ipv4_enabled = false\n      }\n    }\n"
        ),
    ]:
        with subtests.test(ip_configuration=ip_configuration):
            assert _lines(_instance(ip_configuration)) == []


def test_reports_implicit_public_default(subtests: pytest.Subtests) -> None:
    for ip_configuration, line in [
        ('    ip_configuration { ssl_mode = "ENCRYPTED_ONLY" }\n', 3),
        ('    ip_configuration {\n      ssl_mode = "TRUSTED_CLIENT_CERTIFICATE_REQUIRED"\n    }\n', 3),
        ("    ip_configuration {\n      ssl_mode = var.mode\n      # ipv4_enabled = false\n    }\n", 3),
        ("    ip_configuration {\n      ssl_mode = var.mode\n      ipv4_enabled = (null)\n    }\n", 5),
        (
            (
                '    dynamic "ip_configuration" {\n      for_each = ([1])\n      content {\n'
                "        ssl_mode = var.ssl_mode\n      }\n    }\n"
            ),
            5,
        ),
    ]:
        with subtests.test(ip_configuration=ip_configuration):
            (finding,) = RequireCloudSqlEncryptedConnections().check(Path("main.tf"), _instance(ip_configuration))
            assert (finding.line, finding.code, finding.severity) == (line, "SARJ241", DefaultLevel.ERROR)
            assert "ipv4_enabled" in finding.message
            assert "defaults to true" in finding.message
            assert "Set it from a variable" in finding.message
            assert "keep public IPv4 enabled" in finding.message
            assert "verify private connectivity" in finding.message


def test_skips_implicit_default_in_uncertain_dynamic_configuration(subtests: pytest.Subtests) -> None:
    for each in ["[]", "var.configurations", "[for x in var.items : x]", "[true] == [] ? [1] : []"]:
        with subtests.test(each=each):
            source = _instance(
                "    ip_configuration {\n      ssl_mode = var.mode\n      ipv4_enabled = false\n    }\n"
                f'    dynamic "ip_configuration" {{\n      for_each = {each}\n'
                "      content { ssl_mode = var.mode }\n    }\n"
            )
            assert _lines(source) == []


@pytest.mark.parametrize(("each", "lines"), [("[1]", [5]), ("[]", []), ("var.settings", [])])
def test_dynamic_settings_control_implicit_default(each: str, lines: list[int]) -> None:
    source = (
        'resource "google_sql_database_instance" "main" {\n  dynamic "settings" {\n'
        f"    for_each = {each}\n    content {{\n"
        "      ip_configuration { ssl_mode = var.mode }\n    }\n  }\n}\n"
    )
    assert _lines(source) == lines


def test_ignores_only_a_delegated_ipv4_setting(subtests: pytest.Subtests) -> None:
    for ignore, lines in [
        ("all", []),
        ("[settings]", []),
        ("[settings[00]]", []),
        ("[settings[0.0].ip_configuration[0].ipv4_enabled]", []),
        (r'[settings[0].ip_configuration[0]["ipv4\u005fenabled"]]', []),
        ("[settings[0].ip_configuration[0.0].ssl_mode]", [3]),
        ("[settings[0].ip_configuration]", []),
        ("[settings[0].ip_configuration[0]]", []),
        ("[settings[0].tier, settings[0].ip_configuration[0].ipv4_enabled]", []),
        ("[settings.0.ip_configuration.0.ipv4_enabled]", []),
        ("[settings.00.ip_configuration.0.ipv4_enabled]", []),
        ('[settings[0]["ip_configuration"][0]["ipv4_enabled"]]', []),
        ("[settings[0].ip_configuration[0].ssl_mode]", [3]),
        ("[settings[0].tier]", [3]),
    ]:
        with subtests.test(ignore=ignore):
            assert _lines(_instance("    ip_configuration { ssl_mode = var.mode }\n", ignore=ignore)) == lines


def test_ignore_changes_preserves_tls_and_explicit_public_findings() -> None:
    assert _lines(_instance("    ip_configuration { ipv4_enabled = true }\n", ignore="all")) == [3, 3]


def test_implicit_default_suppression_is_local(tmp_path: Path) -> None:
    main = tmp_path / "main.tf"
    main.write_text(
        _instance(
            "    ip_configuration { # sarj-noqa: SARJ241 -- Reviewed public access\n      ssl_mode = var.mode\n    }\n"
        )
        + _instance("    ip_configuration { ssl_mode = var.mode }\n").replace('"main"', '"other"')
    )
    assert [finding.line for finding in analyze([RequireCloudSqlEncryptedConnections.id], [main])] == [10]


def test_overrides_skip_only_implicit_default(tmp_path: Path) -> None:
    main = tmp_path / "main.tf"
    main.write_text(_instance("    ip_configuration { ssl_mode = var.mode }\n"))
    rule = RequireCloudSqlEncryptedConnections.id
    assert [finding.line for finding in analyze([rule], [main])] == [3]
    (tmp_path / "private_override.tf").write_text(
        _instance("    ip_configuration {\n      ssl_mode = var.mode\n      ipv4_enabled = false\n    }\n")
    )
    assert analyze([rule], [main]) == []
    assert _lines(main.read_text(), "override.tf") == []
    main.write_text(_instance("    ip_configuration { ipv4_enabled = true }\n"))
    assert [finding.line for finding in analyze([rule], [main])] == [3, 3]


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
