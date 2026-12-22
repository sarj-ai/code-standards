from __future__ import annotations

from typing import TYPE_CHECKING, final, override

from sarj_iac_lint import _hcl
from sarj_iac_lint.rule_base import (
    AutofixPolicy,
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

    from sarj_iac_lint._hcl import Block

_RESOURCE = "resource"
_TERRAFORM_DATA = "terraform_data"
_LIFECYCLE = "lifecycle"
_CONDITION_BLOCKS = frozenset({"postcondition", "precondition"})
_PROVISIONERS = frozenset({"file", "local-exec", "remote-exec"})


@final
class NoTerraformDataCondition(Rule):
    id = "no-terraform-data-condition"
    code = "SARJ210"
    documentation = RuleDocumentation(
        summary="Disallow lifecycle conditions attached to terraform_data guard resources.",
        rationale=(
            "A terraform_data resource created only to reject a plan turns configuration policy into stateful graph "
            "noise. The assertion drifts with today's configuration while obscuring the input, resource, test, or "
            "deployment boundary that owns the invariant."
        ),
        remediation=(
            "Identify the invariant and its authoritative owner. When every caller already satisfies the condition, "
            "the guard is redundant. When it rejects an unsafe combination of inputs, derive the safe value in a "
            "local instead, so the unsafe combination cannot reach a resource. Otherwise establish equivalent admission and rollback "
            "protection before reviewed removal; do not relocate it into another prohibited variable validation, "
            "check or lifecycle guard. Preserve resource addresses and substantive safeguards."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Safe fixes remove only standalone literal-true conditions with literal messages and no comments or extra content, preserving the resource address and all other lifecycle behavior. Real assertions require ownership review.",
            "Core and IaC CLI fixes refuse guard removal in override modules or projects with protected immutable guard contracts.",
            "Only lifecycle precondition and postcondition blocks directly inside terraform_data resources are checked.",
            "Resources with a direct file, local-exec, or remote-exec provisioner are excluded; their conditions may protect provisioning operations.",
            (
                "Ordinary terraform_data replacement triggers are outside this rule. Other guard forms are "
                "governed separately by SARJ222 and its existing safeguard contracts."
            ),
            "Reads .tf and .tf.json files; safe fixes apply only to .tf. Terraform test files and other HCL dialects are outside this rule.",
        ),
        examples={
            "literal-true-guard": RuleExample(
                scenario="literal-true-guard",
                title="A literal true assertion adds no constraint",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": 'resource "terraform_data" "guard" {\n  lifecycle {\n    precondition {\n      condition = true\n      error_message = "Always passes."\n    }\n  }\n}\n'
                },
                fixed_files={"main.tf": 'resource "terraform_data" "guard" {\n  lifecycle {\n\n\n\n\n  }\n}\n'},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "no-inert-guard": RuleExample(
                scenario="literal-true-guard",
                title="Retain the resource without an inert assertion",
                outcome=ExampleOutcome.NO_MATCH,
                files={"main.tf": 'resource "terraform_data" "guard" {\n  lifecycle {}\n}\n'},
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
            "terraform-data-plan-guard": RuleExample(
                title="Do not model deployment policy as a fake resource",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": 'resource "terraform_data" "deployment_guard" {\n'
                    "  lifecycle {\n"
                    "    precondition {\n"
                    "      condition     = var.enabled\n"
                    '      error_message = "deployment must be enabled"\n'
                    "    }\n"
                    "  }\n"
                    "}\n"
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "terraform-data-provisioning-condition": RuleExample(
                title="Keep a lifecycle condition protecting a provisioning operation",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": 'resource "terraform_data" "bootstrap" {\n'
                    "  triggers_replace = [var.release]\n"
                    '  provisioner "local-exec" {\n    command = "bootstrap-hosts"\n  }\n'
                    "  lifecycle {\n    precondition {\n"
                    '      condition = var.release != ""\n'
                    '      error_message = "A release is required for provisioning."\n'
                    "    }\n  }\n}\n"
                },
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
            "unsafe-combination-guard": RuleExample(
                scenario="unsafe-combination",
                title="A guard resource rejects public exposure without an allowlist",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": 'resource "terraform_data" "exposure_guard" {\n'
                    "  lifecycle {\n    precondition {\n"
                    '      condition     = var.exposure != "public" || length(var.allowed_cidrs) > 0\n'
                    '      error_message = "Public exposure requires an allowlist."\n'
                    "    }\n  }\n}\n"
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "safe-derived-exposure": RuleExample(
                scenario="unsafe-combination",
                title="Derive the exposure so it stays internal without an allowlist",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": 'locals {\n  exposure = length(var.allowed_cidrs) == 0 ? "internal" : var.exposure\n}\n'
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
            if path.suffix.lower() == ".tf":
                top = _hcl.blocks(source)
            elif path.name.endswith(".tf.json"):
                top = terraform_blocks(path, source)
            else:
                return []
        except ValueError:
            return []
        return [self._diagnostic(path, block) for block in top if _is_guard(block)]

    def _diagnostic(self, path: Path, block: Block) -> Diagnostic:
        name = block.labels[1] if len(block.labels) > 1 else "<unnamed>"
        return Diagnostic(
            path=path,
            line=block.line,
            col=block.col,
            code=self.code,
            message=(
                f"terraform_data.{name} uses a lifecycle condition as a plan guard; establish equivalent "
                "protection at its authoritative owner before reviewed removal, preserving safeguards and resource addresses"
            ),
        )


def _is_guard(block: Block) -> bool:
    if (
        block.type != _RESOURCE
        or not block.labels
        or block.labels[0] != _TERRAFORM_DATA
        or any(_provisions(child) for child in block.blocks)
    ):
        return False
    lifecycle = block.child(_LIFECYCLE)
    return lifecycle is not None and any(child.type in _CONDITION_BLOCKS for child in lifecycle.blocks)


def _provisions(block: Block) -> bool:
    if block.type != "provisioner":
        return False
    names = block.labels or tuple(child.type for child in block.blocks)
    return len(names) == 1 and names[0] in _PROVISIONERS
