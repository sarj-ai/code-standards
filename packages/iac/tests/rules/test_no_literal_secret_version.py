from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rule_base import DefaultLevel
from sarj_iac_lint.rules.no_literal_secret_version import NoLiteralSecretVersion


def _version(container: str = "google_secret_manager_secret.token.id", data: str = "var.token") -> str:
    return (
        'resource "google_secret_manager_secret_version" "token" {\n'
        f"  secret      = {container}\n  secret_data = {data}\n}}\n"
    )


def _lines(source: str, path: str = "main.tf") -> list[int]:
    return [finding.line for finding in NoLiteralSecretVersion().check(Path(path), source)]


def test_documented_examples() -> None:
    verify_native_rule(NoLiteralSecretVersion, analyze)


def test_reports_literal_value() -> None:
    assert _lines(_version(data='"hunter2"')) == [3]


def test_reports_literal_container() -> None:
    assert _lines(_version(container='"projects/p/secrets/token"')) == [2]


def test_reports_both_attributes_as_errors() -> None:
    findings = NoLiteralSecretVersion().check(Path("main.tf"), _version(container='"token"', data='"hunter2"'))
    assert [(finding.line, finding.severity) for finding in findings] == [
        (2, DefaultLevel.ERROR),
        (3, DefaultLevel.ERROR),
    ]


@pytest.mark.parametrize(
    ("container", "data"),
    [
        pytest.param("google_secret_manager_secret.token.id", "var.token", id="variable"),
        pytest.param("google_secret_manager_secret.token.id", "random_password.token.result", id="generated"),
        pytest.param("google_secret_manager_secret.token[0].id", "module.db.password", id="module-output"),
        pytest.param("data.google_secret_manager_secret.token.id", "var.token", id="data-source-container"),
        pytest.param("google_secret_manager_secret.token.id", '""', id="empty"),
        pytest.param("google_secret_manager_secret.token.id", '"${var.prefix}-token"', id="interpolated"),
    ],
)
def test_accepts_references(container: str, data: str) -> None:
    assert _lines(_version(container, data)) == []


def test_ignores_other_resources_and_files() -> None:
    other = 'resource "google_secret_manager_secret" "token" {\n  secret_id = "token"\n}\n'
    assert _lines(other) == []
    assert _lines(_version(data='"hunter2"'), "main.tfvars") == []
    assert _lines('resource "google_secret_manager_secret_version" "token" {\n  secret_data = "x"') == []


def test_accepts_placeholder_rotated_outside_terraform() -> None:
    source = _version(data='"placeholder"').replace(
        "}\n", "  lifecycle {\n    ignore_changes = [secret_data]\n  }\n}\n"
    )
    assert _lines(source) == []


def test_ignore_all_accepts_placeholder() -> None:
    source = _version(data='"placeholder"').replace("}\n", "  lifecycle {\n    ignore_changes = all\n  }\n}\n")
    assert _lines(source) == []


def test_reports_literal_heredoc_and_accepts_interpolated_heredoc() -> None:
    literal = _version(data="<<-EOT\n  abc\n  EOT")
    interpolated = _version(data="<<-EOT\n  ${var.token}\n  EOT")
    assert _lines(literal) == [3]
    assert _lines(interpolated) == []


def test_reports_with_for_each() -> None:
    source = _version(data='"x"').replace('"token" {\n', '"token" {\n  for_each = var.names\n')
    assert _lines(source) == [4]


def test_quoted_ignore_changes_accepts_placeholder() -> None:
    source = _version(data='"placeholder"').replace(
        "}\n", '  lifecycle {\n    ignore_changes = ["secret_data"]\n  }\n}\n'
    )
    assert _lines(source) == []


@pytest.mark.parametrize(
    "data",
    [
        pytest.param('jsonencode({password = "hunter2"})', id="jsonencode"),
        pytest.param('base64encode("hunter2")', id="base64encode"),
    ],
)
def test_reports_literals_wrapped_in_encoders(data: str) -> None:
    assert _lines(_version(data=data)) == [3]


def test_accepts_encoders_over_variables() -> None:
    assert _lines(_version(data="base64encode(var.token)")) == []
    assert _lines(_version(data="jsonencode({password = var.token})")) == []


def test_reports_write_only_attribute() -> None:
    source = _version().replace("secret_data = var.token", 'secret_data_wo = "hunter2"')
    assert _lines(source) == [3]


def test_reports_regional_secret_version() -> None:
    source = (
        'resource "google_secret_manager_regional_secret_version" "token" {\n'
        '  secret      = "projects/p/locations/l/secrets/token"\n  secret_data = "hunter2"\n}\n'
    )
    assert _lines(source) == [2, 3]
