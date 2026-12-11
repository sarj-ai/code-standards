from __future__ import annotations

from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import literal_string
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


_POOL_RESOURCES = frozenset({"google_iam_workload_identity_pool", "google_iam_workload_identity_pool_provider"})
_MAX_DISPLAY_NAME = 32
_EXAMPLE = (
    'resource "google_iam_workload_identity_pool_provider" "reader" {\n'
    "  workload_identity_pool_id          = google_iam_workload_identity_pool.github.workload_identity_pool_id\n"
    '  workload_identity_pool_provider_id = "engine-reader"\n'
    '  display_name                       = "%s"\n'
    "}\n"
)


@final
class WorkloadIdentityDisplayNameLength(Rule):
    id = "workload-identity-display-name-length"
    code = "SARJ239"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Keep workload identity pool and provider display names within 32 characters.",
        rationale=(
            "The IAM API rejects a workload identity pool or provider whose display_name is longer than 32 "
            "characters. The provider does not validate the length, so terraform validate passes and the apply "
            "fails in an environment."
        ),
        remediation="Shorten display_name to 32 characters or fewer.",
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks string literals assigned to display_name on google_iam_workload_identity_pool and google_iam_workload_identity_pool_provider resources.",
            "Interpolated names are not measured.",
        ),
        examples={
            "long-display-name": RuleExample(
                title="A 33-character display name fails at apply",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": _EXAMPLE % "Banking conversation engine reads"},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "short-display-name": RuleExample(
                title="A display name within the limit applies",
                outcome=ExampleOutcome.NO_MATCH,
                files={"main.tf": _EXAMPLE % "Conversation engine reads"},
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if "workload_identity_pool" not in source:
            return []
        try:
            blocks = terraform_blocks(path, source)
        except ValueError:
            return []
        findings: list[Diagnostic] = []
        for block in blocks:
            if block.type != "resource" or not block.labels or block.labels[0] not in _POOL_RESOURCES:
                continue
            attribute = block.attribute("display_name")
            name = literal_string(attribute.value) if attribute is not None else None
            if attribute is not None and name is not None and len(name) > _MAX_DISPLAY_NAME:
                findings.append(
                    Diagnostic(
                        path,
                        attribute.line,
                        attribute.col,
                        self.code,
                        f"display_name has {len(name)} characters; the IAM API rejects workload identity pool and "
                        f"provider display names longer than {_MAX_DISPLAY_NAME} at apply.",
                        severity=DefaultLevel.WARNING,
                    )
                )
        return findings
