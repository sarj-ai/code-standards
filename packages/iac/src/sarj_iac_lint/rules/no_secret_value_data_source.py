from typing import TYPE_CHECKING, Final, final, override

from sarj_iac_lint._hcl import blocks, tokens
from sarj_iac_lint.rule_base import (
    AutofixPolicy,
    DefaultLevel,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
)


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_iac_lint._hcl import Block


_ADDRESS_PARTS = 2
_VERSION = "google_secret_manager_secret_version"
_ACCESS = f"{_VERSION}_access"
_SECRET_SOURCES: Final = frozenset({_VERSION, _ACCESS})


@final
class NoSecretValueDataSource(Rule):
    id = "no-secret-value-data-source"
    code = "SARJ278"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Read a Secret Manager value through an ephemeral block, not a data source.",
        rationale=(
            f"Terraform saves every attribute of a data source in its state, so a {_VERSION} data source copies the "
            "secret in plain text into the state file, even when the module reads only its version number. Everyone who "
            "can read the state bucket can then read the secret, and rotating the secret leaves the old value in "
            "earlier state versions."
        ),
        remediation=(
            "Set fetch_secret_data = false on the data source if only its version, name or create_time is needed. Read "
            f'the value through ephemeral "{_VERSION}" and pass it to a provider block or a write-only argument such as '
            "password_wo; take the matching _wo_version from the data source, so a new secret version is written. Both blocks "
            "also need secretmanager.versions.get, which roles/secretmanager.secretAccessor does not include."
        ),
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            f"Reports {_VERSION} data sources unless fetch_secret_data is false or an expression, and every {_ACCESS} data source, which always fetches the value.",
            "The regional data sources are not reported: the provider has no ephemeral block and no fetch_secret_data for them.",
            "An ephemeral value can't go to an ordinary argument or a root output. If the resource has no write-only argument, the finding stays until it has one.",
            "Values already in state versions of the bucket stay there: rotate the secret after the change.",
            "Override files are read as ordinary files. A data source inside a check block and .tf.json files are not checked.",
        ),
        examples={
            "stored-value": RuleExample(
                title="The data source saves the password in state",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": f'data "{_VERSION}" "db" {{\n  secret = "db-password"\n}}\n\n'
                    'resource "google_sql_user" "api" {\n  name     = "api"\n  instance = var.instance\n'
                    f"  password = data.{_VERSION}.db.secret_data\n}}\n"
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "ephemeral-value": RuleExample(
                title="State holds the version number, not the password",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": f'data "{_VERSION}" "db" {{\n  secret            = "db-password"\n'
                    "  fetch_secret_data = false\n}\n\n"
                    f'ephemeral "{_VERSION}" "db" {{\n  secret  = data.{_VERSION}.db.secret\n'
                    f"  version = data.{_VERSION}.db.version\n}}\n\n"
                    'resource "google_sql_user" "api" {\n  name                = "api"\n'
                    "  instance            = var.instance\n"
                    f"  password_wo         = ephemeral.{_VERSION}.db.secret_data\n"
                    f"  password_wo_version = data.{_VERSION}.db.version\n}}\n"
                },
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf" or _VERSION not in source:
            return []
        return [
            Diagnostic(path, block.line, block.col, self.code, _message(block), severity=DefaultLevel.WARNING)
            for block in blocks(source)
            if _stores_value(block)
        ]


def _stores_value(block: Block) -> bool:
    if block.type != "data" or len(block.labels) != _ADDRESS_PARTS or block.labels[0] not in _SECRET_SOURCES:
        return False
    fetch = block.attribute("fetch_secret_data")
    return fetch is None or "".join(tokens(fetch.value)).strip('()"') in {"true", "null"}


def _message(block: Block) -> str:
    address = ".".join(("data", *block.labels))
    metadata = f"use {_VERSION} with" if block.labels[0] == _ACCESS else "set"
    return (
        f"{address} saves the secret's value in Terraform state; {metadata} fetch_secret_data = false to read only its "
        f'version, and read the value through ephemeral "{_VERSION}"'
    )
