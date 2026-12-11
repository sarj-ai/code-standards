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
from sarj_iac_lint.rules._literal_policy import balanced_blocks
from sarj_iac_lint.terraform import TerraformSession


if TYPE_CHECKING:
    from pathlib import Path

_EMPTY_SESSION = TerraformSession({})


@final
class RequireBoundedTerraformVersion(Rule):
    id = "require-bounded-terraform-version"
    code = "SARJ249"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Bound a root module's required_version above as well as below.",
        rationale=(
            "A root that only states a floor such as >= 1.9 accepts every future Terraform release, so the version "
            "that plans and applies is whatever a machine happens to have rather than the one the repository tests."
        ),
        remediation='Pin the minor series the repository uses, for example required_version = "~> 1.16".',
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only root modules are checked: a module directory whose terraform block declares a backend or cloud block.",
            "A literal required_version whose every constraint is >= or > is reported; ~>, = and < constraints are accepted.",
        ),
        examples={
            "floor-only": RuleExample(
                title="A floor accepts every future release",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": 'terraform {\n  required_version = ">= 1.9"\n  backend "gcs" {}\n}\n'},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "pessimistic": RuleExample(
                title="A pessimistic constraint pins the series",
                outcome=ExampleOutcome.NO_MATCH,
                files={"main.tf": 'terraform {\n  required_version = "~> 1.16"\n  backend "gcs" {}\n}\n'},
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
        if path.suffix.lower() != ".tf" or "required_version" not in source:
            return []
        try:
            top = balanced_blocks(source)
        except ValueError:
            return []
        module = self.session.blocks(path) or top
        if not any(
            block.type == "terraform" and any(child.type in {"backend", "cloud"} for child in block.blocks)
            for block in module
        ):
            return []
        return [
            Diagnostic(
                path,
                version.line,
                version.col,
                self.code,
                f'required_version = "{constraint}" has no upper bound; pin the series the repository uses, '
                'for example "~> 1.16"',
                severity=DefaultLevel.WARNING,
            )
            for block in top
            if block.type == "terraform"
            and (version := block.attribute("required_version")) is not None
            and (constraint := literal_string(version.value.strip())) is not None
            and all(part.strip().startswith(">") for part in constraint.split(","))
        ]
