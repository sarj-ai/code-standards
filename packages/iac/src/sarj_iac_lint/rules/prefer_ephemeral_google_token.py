from typing import TYPE_CHECKING, Final, final, override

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
from sarj_iac_lint.terraform import terraform_blocks


if TYPE_CHECKING:
    from pathlib import Path


_ADDRESS_PARTS = 2
_TOKEN_SOURCES: Final = frozenset({"google_client_config", "google_service_account_access_token"})


@final
class PreferEphemeralGoogleToken(Rule):
    id = "prefer-ephemeral-google-token"
    code = "SARJ283"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Keep Google OAuth access tokens out of Terraform state.",
        rationale=(
            "The Google provider returns an access token even when a module reads only the project from "
            "google_client_config. Terraform records data source attributes in state. A state reader can "
            "use the token until it expires."
        ),
        remediation=(
            "Use Terraform 1.10 or later and the matching ephemeral block for provider or provisioner inputs. "
            "Update each reference to use the ephemeral prefix. Keep the same provider alias, target "
            "account and scopes. The Google provider supports ephemeral google_client_config from 7.10.0 and "
            "google_service_account_access_token from 6.13.0. Pass non-secret metadata such as the project "
            "through input variables if ordinary resource arguments need it. Prior state versions retain old tokens."
        ),
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks top-level data declarations in .tf and .tf.json files. Reads override files separately.",
            "Skips data scoped to check blocks. The parser can miss unquoted non-ASCII labels.",
            "Does not evaluate instance counts or provider versions. A declaration with no active instances still warns.",
            "Ephemeral values cannot feed ordinary resource arguments or root outputs. Review all consumers before changing the block.",
        ),
        examples={
            "stored-token": RuleExample(
                title="The client data source records its token in state",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": 'data "google_client_config" "current" {}\n\n'
                    'provider "kubernetes" {\n  token = data.google_client_config.current.access_token\n}\n'
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "ephemeral-token": RuleExample(
                title="The Kubernetes provider uses a temporary credential",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": 'ephemeral "google_client_config" "current" {}\n\n'
                    'provider "kubernetes" {\n  token = ephemeral.google_client_config.current.access_token\n}\n'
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
        try:
            blocks = terraform_blocks(path, source)
        except ValueError:
            return []
        findings: list[Diagnostic] = []
        for block in blocks:
            if block.type != "data" or len(block.labels) != _ADDRESS_PARTS:
                continue
            kind, name = block.labels
            if kind in _TOKEN_SOURCES:
                message = (
                    f"data.{kind}.{name} can save a Google access token in Terraform state. "
                    f'Use ephemeral "{kind}" and read access_token from ephemeral.{kind}.{name}, keeping any instance key.'
                )
                findings.append(
                    Diagnostic(path, block.line, block.col, self.code, message, severity=DefaultLevel.WARNING)
                )
        return findings
