from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import literal_token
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
from sarj_iac_lint.rules._cloud_run import ignored_settings
from sarj_iac_lint.terraform import TerraformSession, is_terraform_override, terraform_blocks


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_iac_lint._hcl import Block


_JOB = "google_cloud_scheduler_job"
_RETRY = "retry_config"
_LIMITS = ("retry_count", "max_retry_duration")
_DELEGATED = frozenset({("all",), (_RETRY,), *((_RETRY, limit) for limit in _LIMITS)})
_ADDRESS_PARTS = 2
_EMPTY_SESSION = TerraformSession({})


def _example(retry: str) -> str:
    return (
        'resource "google_cloud_scheduler_job" "daily_report" {\n'
        '  name      = "daily-report"\n'
        '  schedule  = "0 9 * * *"\n'
        '  time_zone = "Etc/UTC"\n\n'
        "  http_target {\n"
        "    uri = var.report_url\n"
        "  }\n"
        f"{retry}"
        "}\n"
    )


@final
class RequireSchedulerRetryCount(Rule):
    id = "require-scheduler-retry-count"
    code = "SARJ297"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Declare the retry count of each Cloud Scheduler job.",
        rationale=(
            "Cloud Scheduler retries a failed job zero times by default. One refused request, for example while the "
            "service restarts, loses the run until the next scheduled time, which for a daily job is a day later. "
            "Nothing in the job definition shows that choice."
        ),
        remediation=(
            "Add retry_config with a retry_count of 1 to 5 when the handler can safely run twice. Write "
            "retry_count = 0 when a failed run must wait for the next schedule."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks google_cloud_scheduler_job resources in Terraform and Terraform JSON.",
            "Accepts retry_count or max_retry_duration with any value except literal null, without evaluating it.",
            "Skips dynamic retry_config blocks, modules with overrides and settings covered by lifecycle.ignore_changes.",
        ),
        examples={
            "implicit-single-attempt": RuleExample(
                title="One failed request loses the daily report",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": _example("")},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "declared-retries": RuleExample(
                title="Try the report again within the same run",
                outcome=ExampleOutcome.NO_MATCH,
                files={"main.tf": _example("\n  retry_config {\n    retry_count = 3\n  }\n")},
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
                    f"{_JOB}.{block.labels[1]} does not say what happens when a run fails: the default is no retry. "
                    "Set retry_count in retry_config (1 to 5, or 0 to wait for the next scheduled run)."
                ),
                severity=DefaultLevel.WARNING,
            )
            for block in top
            if block.type == "resource" and len(block.labels) == _ADDRESS_PARTS and block.labels[0] == _JOB
            if _implicit_retries(block)
        ]


def _implicit_retries(job: Block) -> bool:
    if any(
        child.type == "dynamic" and (child.labels == (_RETRY,) or child.child(_RETRY) is not None)
        for child in job.blocks
    ):
        return False
    retry = job.child(_RETRY)
    if retry is not None and any(
        (limit := retry.attribute(name)) is not None and literal_token(limit.value) != "null" for name in _LIMITS
    ):
        return False
    return _DELEGATED.isdisjoint(ignored_settings(job))
