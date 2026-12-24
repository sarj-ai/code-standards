from __future__ import annotations

from typing import TYPE_CHECKING, final, override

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
from sarj_iac_lint.rules._literal_policy import balanced_blocks


if TYPE_CHECKING:
    from pathlib import Path


@final
class PreferTerraformData(Rule):
    id = "prefer-terraform-data"
    code = "SARJ247"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary="Use the built-in terraform_data resource instead of null_resource.",
        rationale=(
            "null_resource needs the separate hashicorp/null provider and only takes a string map of triggers; "
            "terraform_data is built into Terraform, replaces on any value in triggers_replace and keeps a typed input."
        ),
        remediation=(
            "Rename the resource to terraform_data, keep the same triggers map in triggers_replace with tostring() around "
            "values that are not strings, and add a moved block from null_resource.<name> to terraform_data.<name>. "
            "The plan must show no replacement, because a replacement runs the provisioners again."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=("Only resource blocks of type null_resource in .tf files are reported.",),
        examples={
            "null-resource": RuleExample(
                title="null_resource needs an extra provider",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": 'resource "null_resource" "build" {\n  triggers = { image = var.image }\n}\n'},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "terraform-data": RuleExample(
                title="terraform_data is built into Terraform",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": 'resource "terraform_data" "build" {\n  triggers_replace = { image = var.image }\n}\n\nmoved {\n  from = null_resource.build\n  to   = terraform_data.build\n}\n'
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
        if path.suffix.lower() != ".tf" or "null_resource" not in source:
            return []
        try:
            top = balanced_blocks(source)
        except ValueError:
            return []
        return [
            Diagnostic(
                path,
                block.line,
                block.col,
                self.code,
                "null_resource needs the hashicorp/null provider; use the built-in terraform_data with "
                "the same triggers map in triggers_replace and a moved block",
                severity=DefaultLevel.ERROR,
            )
            for block in top
            if block.type == "resource" and block.labels[:1] == ("null_resource",)
        ]
