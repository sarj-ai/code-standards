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
class NoConstantCount(Rule):
    id = "no-constant-count"
    code = "SARJ248"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Remove count = 1; a constant count only forces [0] on every reader.",
        rationale=(
            "count = 1 never varies, yet it turns the object into a list: every reader must index [0] and a later "
            "conditional can silently shift or drop the instance those readers assume."
        ),
        remediation="Delete count, drop [0] from the readers and add a moved block from <address>[0] to <address>.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=("Only a literal count = 1 on resource, data and module blocks in .tf files is reported.",),
        examples={
            "constant-count": RuleExample(
                title="count = 1 is constant",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": 'resource "google_cloud_run_v2_service" "api" {\n  count = 1\n  name  = "api"\n}\n'},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "single-object": RuleExample(
                title="A single object needs no count",
                outcome=ExampleOutcome.NO_MATCH,
                files={"main.tf": 'resource "google_cloud_run_v2_service" "api" {\n  name = "api"\n}\n'},
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf" or "count" not in source:
            return []
        try:
            top = balanced_blocks(source)
        except ValueError:
            return []
        return [
            Diagnostic(
                path,
                count.line,
                count.col,
                self.code,
                "count = 1 is constant and only forces [0] on every reader; remove count and add a moved block "
                "from [0] to the plain address",
                severity=DefaultLevel.WARNING,
            )
            for block in top
            if block.type in {"resource", "data", "module"}
            and (count := block.attribute("count")) is not None
            and count.value.strip() == "1"
        ]
