from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import literal_string, literal_token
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
from sarj_iac_lint.terraform import TerraformSession, is_terraform_override, terraform_blocks


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_iac_lint._hcl import Block


_EMPTY_SESSION = TerraformSession({})
_REPOSITORY = "google_artifact_registry_repository"
_ADDRESS_PARTS = 2


def _example(mode: str) -> str:
    return (
        'resource "google_artifact_registry_repository" "images" {\n'
        '  repository_id   = "images"\n'
        "  location        = var.region\n"
        '  format          = "DOCKER"\n'
        '  deletion_policy = "PREVENT"\n\n'
        f"{mode}"
        "  cleanup_policies {\n"
        '    id     = "old-untagged"\n'
        '    action = "DELETE"\n\n'
        "    condition {\n"
        '      tag_state  = "UNTAGGED"\n'
        '      older_than = "2592000s"\n'
        "    }\n"
        "  }\n"
        "}\n"
    )


@final
class RequireArtifactRegistryCleanupMode(Rule):
    id = "require-artifact-registry-cleanup-mode"
    code = "SARJ291"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Set cleanup_policy_dry_run explicitly when an Artifact Registry policy can delete versions.",
        rationale=(
            "A DELETE cleanup policy can remove artifact versions even when Terraform protects the repository "
            "with prevent_destroy. Omitting the dry-run setting leaves reviewers to infer whether deletion is intended."
        ),
        remediation=(
            "Set cleanup_policy_dry_run = true to preview cleanup. Set it to false only for reviewed deletion. "
            "Check the existing mode before changing a deployed repository."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks direct cleanup_policies blocks with a literal DELETE action in Terraform and Terraform JSON.",
            "Treats a missing or literal null mode as unset. Accepts other expressions without evaluating them.",
            "Skips dynamic policies and modules with overrides. Does not infer instance counts or live retention.",
        ),
        examples={
            "implicit-mode": RuleExample(
                title="A deletion policy leaves the cleanup mode implicit",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": _example("")},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "preview-deletions": RuleExample(
                title="Preview which versions the policy would delete",
                outcome=ExampleOutcome.NO_MATCH,
                files={"main.tf": _example("  cleanup_policy_dry_run = true\n\n")},
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    def __init__(self, *, session: TerraformSession = _EMPTY_SESSION) -> None:
        self.session = session

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if is_terraform_override(path) or self.session.has_overrides(path):
            return []
        try:
            top = self.session.file_blocks(path) or terraform_blocks(path, source)
        except ValueError:
            return []
        return [
            Diagnostic(
                path,
                block.line,
                block.col,
                self.code,
                (
                    f"{_REPOSITORY}.{block.labels[1]} declares a DELETE cleanup policy without an explicit mode. "
                    "Set cleanup_policy_dry_run = true to preview cleanup or false for reviewed deletion."
                ),
                severity=DefaultLevel.WARNING,
            )
            for block in top
            if block.type == "resource" and len(block.labels) == _ADDRESS_PARTS and block.labels[0] == _REPOSITORY
            if _implicit_deletion_mode(block)
        ]


def _implicit_deletion_mode(block: Block) -> bool:
    mode = block.attribute("cleanup_policy_dry_run")
    if mode is not None and literal_token(mode.value) != "null":
        return False
    return any(
        policy.type == "cleanup_policies"
        and (action := policy.attribute("action")) is not None
        and literal_string(action.value) == "DELETE"
        for policy in block.blocks
    )
