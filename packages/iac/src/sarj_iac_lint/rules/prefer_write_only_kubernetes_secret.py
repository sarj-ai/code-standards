from typing import TYPE_CHECKING, Final, final, override

from sarj_iac_lint._hcl import tokens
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
_SECRETS: Final = frozenset({"kubernetes_secret", "kubernetes_secret_v1"})
_STORED_ARGUMENTS: Final = ("data", "binary_data")
_NO_VALUES: Final = frozenset({("null",), ("{", "}")})


@final
class PreferWriteOnlyKubernetesSecret(Rule):
    id = "prefer-write-only-kubernetes-secret"
    code = "SARJ284"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Keep the values of Kubernetes Secrets out of Terraform state.",
        rationale=(
            "Terraform saves data and binary_data of a Kubernetes Secret in its state as plain text, even when the "
            "values are marked sensitive. Everyone who can read the state can read them without access to the cluster."
        ),
        remediation=(
            "Write the values with data_wo and data_wo_revision (binary_data_wo and binary_data_wo_revision for binary "
            "data). That needs Terraform 1.11 or later and a Kubernetes provider that has these arguments. Take the values "
            "from an ephemeral block: a managed generator or an ordinary data source keeps its own copy in state. If the "
            "values live in a secret manager, External Secrets can also create the Secret. The provider leaves the old data "
            "in state after the switch, so write new values with it. Terraform writes data_wo only when the revision "
            "changes, and pods read a changed environment variable only after a restart, so derive the revision and the "
            "pod annotation from the secret's version. If a Secret uses both data_wo and binary_data_wo, change both revisions "
            "together: the provider replaces all values and writes only the argument whose revision changed."
        ),
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reports data and binary_data of kubernetes_secret and kubernetes_secret_v1 resources in .tf and .tf.json files, whatever the values are. null and an empty object are accepted.",
            "Not reported: a Secret written as kubernetes_manifest, kubernetes_secret_v1_data, Secrets in Helm values, and data sources that read a Secret.",
            "Functions are not evaluated, so tomap({}) is reported. A Secret that holds only public values, such as a CA certificate, is reported too: a config map fits it better.",
            "A value that another resource already keeps in state, such as a Redis AUTH string, stays there after the switch.",
        ),
        examples={
            "stored-data": RuleExample(
                title="The password is saved in state",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": 'resource "kubernetes_secret_v1" "api" {\n'
                    '  metadata {\n    name = "api"\n  }\n'
                    "  data = {\n    PASSWORD = var.password\n  }\n}\n"
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "write-only-data": RuleExample(
                title="State holds only the revision",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": 'ephemeral "random_password" "api" {\n  length = 32\n}\n\n'
                    'resource "kubernetes_secret_v1" "api" {\n'
                    '  metadata {\n    name = "api"\n  }\n'
                    "  data_wo = {\n    PASSWORD = ephemeral.random_password.api.result\n  }\n"
                    "  data_wo_revision = 1\n}\n"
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
            top = terraform_blocks(path, source)
        except ValueError:
            return []
        return [
            Diagnostic(path, stored.line, stored.col, self.code, _message(argument), severity=DefaultLevel.WARNING)
            for block in top
            if block.type == "resource" and len(block.labels) == _ADDRESS_PARTS and block.labels[0] in _SECRETS
            for argument in _STORED_ARGUMENTS
            if (stored := block.attribute(argument)) is not None and tokens(stored.value) not in _NO_VALUES
        ]


def _message(argument: str) -> str:
    return (
        f"{argument} saves the Secret's values in Terraform state; write them with {argument}_wo and "
        f"{argument}_wo_revision from an ephemeral source. The old values stay in state, so replace them in the same change"
    )
