from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.rules.no_secret_value_data_source import NoSecretValueDataSource


_VERSION = "google_secret_manager_secret_version"


def _source(kind: str = _VERSION, body: str = "", block: str = "data") -> str:
    return f'{block} "{kind}" "db" {{\n  secret = "db-password"\n{body}}}\n'


def _messages(source: str, path: str = "main.tf") -> list[str]:
    return [diagnostic.message for diagnostic in NoSecretValueDataSource().check(Path(path), source)]


def test_documented_examples() -> None:
    verify_native_rule(NoSecretValueDataSource, analyze)


def test_reports_a_data_source_that_fetches_the_value(subtests: pytest.Subtests) -> None:
    for body in [
        "",
        "  fetch_secret_data = true\n",
        '  fetch_secret_data = "true"\n',
        "  fetch_secret_data = (true)\n",
        "  fetch_secret_data = null\n",
        "  # fetch_secret_data = false\n",
        "  for_each = toset(var.secrets)\n",
    ]:
        with subtests.test(body=body):
            assert _messages(_source(body=body)) == [
                (
                    f"data.{_VERSION}.db saves the secret's value in Terraform state; set fetch_secret_data = false to read only "
                    f'its version, and read the value through ephemeral "{_VERSION}"'
                )
            ]


def test_the_access_data_source_is_told_which_one_has_the_option() -> None:
    assert _messages(_source(kind=f"{_VERSION}_access")) == [
        (
            f"data.{_VERSION}_access.db saves the secret's value in Terraform state; use {_VERSION} with "
            f'fetch_secret_data = false to read only its version, and read the value through ephemeral "{_VERSION}"'
        )
    ]


def test_stays_silent(subtests: pytest.Subtests) -> None:
    for source in [
        _source(body="  fetch_secret_data = false\n"),
        _source(body='  fetch_secret_data = "false"\n'),
        _source(body="  fetch_secret_data = var.fetch\n"),
        _source(block="ephemeral"),
        _source(block="resource"),
        _source(block="ephemeral") + _source(kind="google_secret_manager_regional_secret_version"),
        _source(block="ephemeral") + _source(kind="google_secret_manager_secret"),
        f"/*\n{_source()}*/\n",
    ]:
        with subtests.test(source=source):
            assert _messages(source) == []


def test_reads_only_terraform_files() -> None:
    assert _messages(_source(), "main.tfvars") == []
