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


_JOB = "google_cloud_run_v2_job"
_RETRIES = ("template", "template", "max_retries")
_ADDRESS_PARTS = 2
_EMPTY_SESSION = TerraformSession({})


def _example(setting: str) -> str:
    return (
        'resource "google_cloud_run_v2_job" "export" {\n'
        '  name     = "export"\n'
        "  location = var.region\n\n"
        "  template {\n"
        "    template {\n"
        f"{setting}"
        "      containers {\n"
        "        image = var.image\n"
        "      }\n"
        "    }\n"
        "  }\n"
        "}\n"
    )


@final
class RequireCloudRunJobRetries(Rule):
    id = "require-cloud-run-job-retries"
    code = "SARJ292"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Declare the retry count for each Cloud Run job task.",
        rationale=(
            "Cloud Run defaults to three retries per failed task. A task that fails after writing data can repeat "
            "that work up to three more times without any retry policy visible in the job definition."
        ),
        remediation=(
            "Set max_retries in the inner template to the reviewed count. Use 3 to preserve the current provider "
            "default or 0 to disable retries. Check the effective policy before changing an existing job."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks direct template blocks of google_cloud_run_v2_job in Terraform and Terraform JSON.",
            "An omitted or literal null max_retries counts as unset. Other expressions are accepted without evaluation.",
            "Skips dynamic templates, modules with overrides and settings covered by lifecycle.ignore_changes.",
        ),
        examples={
            "implicit-retries": RuleExample(
                title="A failed export can run again by default",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": _example("")},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "explicit-retries": RuleExample(
                title="Keep the default retry count explicit",
                outcome=ExampleOutcome.NO_MATCH,
                files={"main.tf": _example("      max_retries = 3\n\n")},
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
                    f"{_JOB}.{block.labels[1]} leaves task retries implicit. Set max_retries in the inner template "
                    "to the reviewed count (3 by default, 0 for no retries)."
                ),
                severity=DefaultLevel.WARNING,
            )
            for block in top
            if block.type == "resource" and len(block.labels) == _ADDRESS_PARTS and block.labels[0] == _JOB
            if _implicit_retries(block)
        ]


def _implicit_retries(job: Block) -> bool:
    execution = job.child("template")
    if execution is None or (task := execution.child("template")) is None:
        return False
    retries = task.attribute("max_retries")
    if retries is not None and literal_token(retries.value) != "null":
        return False
    return not any(entry == ("all",) or _RETRIES[: len(entry)] == entry for entry in ignored_settings(job))
