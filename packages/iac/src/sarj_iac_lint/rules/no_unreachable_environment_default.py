from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import suppression_comment_lines
from sarj_iac_lint.rule_base import (
    AutofixPolicy,
    DefaultLevel,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    is_suppressed,
)
from sarj_iac_lint.rules.no_dead_environment_input import unreachable_defaults


if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path, PurePosixPath


_INPUTS = 'variable "region" {\n  type = string\n}\n\nvariable "api_host" {\n  type    = string\n  default = ""\n}\n'


@final
class NoUnreachableEnvironmentDefault(Rule):
    id = "no-unreachable-environment-default"
    code = "SARJ274"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary="Find root input defaults that no environment uses.",
        rationale=(
            "When every environment sets its own value, the default is only used by an environment that forgot the "
            "input. Terraform then plans with an empty or foreign address instead of saying what is missing."
        ),
        remediation=(
            "Delete the default. The input becomes required, so an automated plan of an environment that forgets it stops."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Uses the complete selected Git HEAD/index. Environments are the named tfvars files or folders of one root, and at least two are needed. Files per size, region or tenant count as environments too.",
            "Only reported when every environment assigns the input, the values differ and none equals the default. One value everywhere is not reported: a shared default can be right there.",
            "Inputs that are not in Git are not visible: an environment without a tfvars file in Git, a run without one, TF_VAR_ variables, -var flags and workspace variables. A default that they need takes a reasoned suppression.",
            "Roots with override files, generated, deeply nested, ambiguous or unreadable tfvars files are skipped, and so are values with templates, heredocs, optional fields or nested sets.",
            "Folders that a module block or a Terraform test uses are skipped, and roots whose tfvars files stand in example or tests folders.",
        ),
        examples={
            "every-environment-sets-its-own-value": RuleExample(
                title="Every environment sets a host of its own",
                outcome=ExampleOutcome.MATCH,
                files={
                    "variables.tf": _INPUTS,
                    "env/dev/terraform.tfvars": 'region   = "west"\napi_host = "api.dev.example.com"\n',
                    "env/prod/terraform.tfvars": 'region   = "east"\napi_host = "api.example.com"\n',
                },
                focus_path="variables.tf",
                expected_count=1,
                public=True,
            ),
            "one-environment-relies-on-the-default": RuleExample(
                title="One environment leaves the input out",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "variables.tf": _INPUTS,
                    "env/dev/terraform.tfvars": 'region = "west"\n',
                    "env/prod/terraform.tfvars": 'region   = "east"\napi_host = "api.example.com"\n',
                },
                focus_path="variables.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        return []

    @classmethod
    def check_project(cls, root: Path, sources: Mapping[PurePosixPath, str]) -> list[Diagnostic]:
        texts = {(root / path).absolute(): text for path, text in sources.items()}
        return [
            Diagnostic(
                path=item.path,
                line=item.line,
                col=1,
                code=cls.code,
                message=f"Every tfvars environment in Git sets its own {item.name!r}, so only one that forgets it gets the default; delete the default to make the input required",
                severity=DefaultLevel.ERROR,
            )
            for item in unreachable_defaults(root, sources)
            if not is_suppressed(
                texts[item.path].splitlines(),
                item.line,
                cls.code,
                comments=suppression_comment_lines(texts[item.path]),
            )
        ]
