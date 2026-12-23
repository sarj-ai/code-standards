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

_PROMQL = "condition_prometheus_query_language"


def _policy(*queries: str) -> dict[str, str]:
    conditions = "".join(
        f'  conditions {{\n    display_name = "Replication"\n    {_PROMQL} {{\n      query = "{query}"\n    }}\n  }}\n'
        for query in queries
    )
    return {
        "main.tf": f'resource "google_monitoring_alert_policy" "replication" {{\n  combiner = "OR"\n{conditions}}}\n'
    }


@final
class SinglePromqlCondition(Rule):
    id = "single-promql-condition"
    code = "SARJ261"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="An alert policy with a PromQL condition can have no other condition.",
        rationale=(
            "Cloud Monitoring rejects an alert policy that has a PromQL condition and any second condition. "
            "`terraform validate` and the plan accept the policy and the apply fails, blocking every later change "
            "in the same root."
        ),
        remediation=(
            "Give each condition its own google_monitoring_alert_policy, or join PromQL queries in one condition: with "
            "`or` for combiner OR, with `and` for combiner AND."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only `google_monitoring_alert_policy` resources in .tf files are checked.",
            '`dynamic "conditions"` blocks are not counted, because their number is not known from the source.',
        ),
        examples={
            "two-promql-conditions": RuleExample(
                title="Two PromQL conditions in one policy fail at apply",
                outcome=ExampleOutcome.MATCH,
                files=_policy("replication_lag > 600", "absent(replication_lag)"),
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "joined-queries": RuleExample(
                title="One PromQL condition joins both queries",
                outcome=ExampleOutcome.NO_MATCH,
                files=_policy("replication_lag > 600 or absent(replication_lag)"),
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf" or _PROMQL not in source:
            return []
        try:
            top = balanced_blocks(source)
        except ValueError:
            return []
        findings: list[Diagnostic] = []
        for resource in top:
            if resource.type != "resource" or resource.labels[:1] != ("google_monitoring_alert_policy",):
                continue
            conditions = [child for child in resource.blocks if child.type == "conditions"]
            if len(conditions) > 1 and any(condition.child(_PROMQL) is not None for condition in conditions):
                findings.append(
                    Diagnostic(
                        path,
                        conditions[1].line,
                        conditions[1].col,
                        self.code,
                        "Cloud Monitoring rejects a second condition in an alert policy with a PromQL condition; "
                        "give it its own policy or join the PromQL queries",
                        severity=DefaultLevel.WARNING,
                    )
                )
        return findings
