from typing import TYPE_CHECKING, Final, final, override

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
from sarj_iac_lint.rules._literal_policy import balanced_blocks


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from sarj_iac_lint._hcl import Attribute, Block

_MISSING_DATA: Final = "evaluation_missing_data"


def _policy(duration: str) -> dict[str, str]:
    return {
        "main.tf": 'resource "google_monitoring_alert_policy" "job_failed" {\n  conditions {\n'
        '    condition_threshold {\n      filter   = "metric.type = 1"\n'
        f'      duration = "{duration}"\n\n'
        f'      {_MISSING_DATA} = "EVALUATION_MISSING_DATA_INACTIVE"\n    }}\n  }}\n}}\n'
    }


@final
class NoMissingDataWithoutDuration(Rule):
    id = "no-missing-data-without-duration"
    code = "SARJ268"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="An alert condition with a zero duration can't set `evaluation_missing_data`.",
        rationale=(
            "Cloud Monitoring rejects such an alert policy. `terraform validate` and the plan accept it and the apply "
            "fails, blocking every later change in the same root."
        ),
        remediation="Remove `evaluation_missing_data`, or give the condition a duration of at least 60 seconds.",
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only conditions written inside `google_monitoring_alert_policy` resources in .tf files are checked.",
            "Both values must be literal strings; variables, locals and `each.value` are not followed.",
        ),
        examples={
            "zero-duration": RuleExample(
                title="Missing data handling on a zero duration fails at apply",
                outcome=ExampleOutcome.MATCH,
                files=_policy("0s"),
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "ten-minutes": RuleExample(
                title="Missing data handling on a condition that must hold for ten minutes",
                outcome=ExampleOutcome.NO_MATCH,
                files=_policy("600s"),
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf" or _MISSING_DATA not in source:
            return []
        try:
            top = balanced_blocks(source)
        except ValueError:
            return []
        return [
            Diagnostic(
                path,
                attribute.line,
                attribute.col,
                self.code,
                "Cloud Monitoring rejects evaluation_missing_data on a condition with a zero duration; "
                "remove it or set a duration",
            )
            for resource in top
            if resource.type == "resource" and resource.labels[:1] == ("google_monitoring_alert_policy",)
            for attribute in _rejected_attributes(resource)
        ]


def _rejected_attributes(policy: Block) -> Iterator[Attribute]:
    for conditions in policy.blocks:
        if conditions.type != "conditions":
            continue
        for condition in conditions.blocks:
            duration = condition.attribute("duration")
            missing_data = condition.attribute(_MISSING_DATA)
            if duration is None or missing_data is None:
                continue
            if literal_string(duration.value) == "0s" and literal_string(missing_data.value) is not None:
                yield missing_data
