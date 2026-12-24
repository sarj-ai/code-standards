import re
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

_AUTHORITATIVE = re.compile(r"google_\w+_iam_(?:policy|binding)")


@final
class NoAuthoritativeIam(Rule):
    id = "no-authoritative-iam"
    code = "SARJ253"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Grant IAM with additive *_iam_member resources, not authoritative *_iam_binding or *_iam_policy.",
        rationale=(
            "An *_iam_binding owns every member of its role and an *_iam_policy owns the whole policy of the resource, "
            "so each apply silently deletes grants made by other modules, other roots or the console."
        ),
        remediation=(
            "Grant each member with the matching *_iam_member resource. Destroying the old resource revokes its grants, "
            "and can also revoke the new members in the same or a later apply. In the change that adds the members, "
            "replace the old resource with a removed block that sets destroy = false. Members you do not carry over then "
            "keep their access until you revoke them."
        ),
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=("Only Google provider resource types ending in _iam_binding or _iam_policy are reported.",),
        examples={
            "binding": RuleExample(
                title="A binding removes every other invoker",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": 'resource "google_cloud_run_v2_service_iam_binding" "invoker" {\n'
                    '  name    = google_cloud_run_v2_service.api.name\n  role    = "roles/run.invoker"\n'
                    "  members = [var.caller]\n}\n"
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "member": RuleExample(
                title="A member grant adds one principal",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": 'resource "google_cloud_run_v2_service_iam_member" "invoker" {\n'
                    '  name   = google_cloud_run_v2_service.api.name\n  role   = "roles/run.invoker"\n'
                    "  member = var.caller\n}\n"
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
        if path.suffix.lower() != ".tf" or "_iam_" not in source:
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
                f"{block.labels[0]} is authoritative and deletes grants made elsewhere on each apply; grant each "
                f"member with {block.labels[0].rsplit('_', 1)[0]}_member. Destroying it can also revoke the new "
                "grants: replace it with a removed block that sets destroy = false",
                severity=DefaultLevel.WARNING,
            )
            for block in top
            if block.type == "resource" and block.labels and _AUTHORITATIVE.fullmatch(block.labels[0])
        ]
