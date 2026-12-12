from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import strip_outer_parentheses, tokens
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
from sarj_iac_lint.rules._expressions import variables
from sarj_iac_lint.rules._literal_policy import balanced_blocks
from sarj_iac_lint.rules._module_readers import authored_hcl


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_iac_lint._hcl import Block


@final
class NoNullableBooleanVariable(Rule):
    id = "no-nullable-boolean-variable"
    code = "SARJ256"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Ban nullable boolean variables with default = null.",
        rationale=(
            "Declaring type = bool with default = null turns a two-state boolean into an implicit tri-state input "
            "(true, false, null). Callers and readers must remember what null means and guard against null "
            "propagation in boolean expressions."
        ),
        remediation=(
            "Give the boolean a concrete default (true or false), make it required with nullable = false, or "
            'model a genuine third mode (such as "auto" / "inherit") as a type = string variable with a closed-set '
            "validation block."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reports authored .tf variable blocks declaring type = bool alongside default = null.",
            "Boolean variables with a concrete true/false default or without default = null are accepted.",
        ),
        examples={
            "nullable-bool-variable": RuleExample(
                title="A boolean variable with default = null creates an implicit tri-state input",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": ('variable "audio_filter_enabled" {\n  type    = bool\n  default = null\n}\n')},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "concrete-bool-default": RuleExample(
                title="Use a concrete boolean default or a closed-set string mode",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": (
                        'variable "audio_filter_mode" {\n'
                        "  type    = string\n"
                        '  default = "auto"\n'
                        "  validation {\n"
                        '    condition     = contains(["auto", "enabled", "disabled"], var.audio_filter_mode)\n'
                        '    error_message = "audio_filter_mode must be auto, enabled, or disabled."\n'
                        "  }\n"
                        "}\n"
                    )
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
        if not authored_hcl(path, source) or "variable" not in source:
            return []
        try:
            top = balanced_blocks(source)
        except ValueError:
            return []
        findings: list[Diagnostic] = []
        for name, block in variables(top).items():
            if _is_nullable_bool(block):
                findings.append(
                    Diagnostic(
                        path,
                        block.line,
                        block.col,
                        self.code,
                        f'Variable "{name}" declares type = bool with default = null (tri-state boolean); use a '
                        "concrete bool default (true/false), make it required with nullable = false, or model a "
                        "third mode with a closed string validation.",
                        severity=DefaultLevel.WARNING,
                    )
                )
        return findings


def _is_nullable_bool(block: Block) -> bool:
    declared_type = block.attribute("type")
    default = block.attribute("default")
    if declared_type is None or default is None:
        return False
    try:
        type_tokens = strip_outer_parentheses(tokens(declared_type.value))
        default_tokens = strip_outer_parentheses(tokens(default.value))
    except ValueError:
        return False
    return type_tokens == ("bool",) and default_tokens == ("null",)
