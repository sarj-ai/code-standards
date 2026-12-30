from typing import TYPE_CHECKING, Final, final, override

from yaml.nodes import MappingNode, Node, ScalarNode

from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.linting.text_rules._workflow_steps import (
    is_github_expression,
    uses_action,
    with_input_node,
    workflow_steps,
)
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample
from sarj_standards.libs.yaml_boundary import scalar_text


if TYPE_CHECKING:
    from pathlib import Path

_CODE = "SARJ340"
_WORKFLOW = ".github/workflows/ci.yml"
_SETUP_TERRAFORM_ACTIONS: Final = frozenset({"hashicorp/setup-terraform"})
_VALID_BOOL_VALUES: Final = frozenset({"false", "False", "FALSE", "true", "True", "TRUE"})
_VALID_STRING_VALUES: Final = frozenset({"false", "true"})

_IMPLICIT_STEP = (
    "on: push\n"
    "jobs:\n"
    "  validate:\n"
    "    runs-on: ubuntu-24.04\n"
    "    timeout-minutes: 15\n"
    "    steps:\n"
    "      - uses: hashicorp/setup-terraform@v4\n"
    "        with:\n"
    "          terraform_version: 1.17.3\n"
)
_EXPLICIT_STEP = _IMPLICIT_STEP + "          terraform_wrapper: false\n"


@final
class WorkflowSetupTerraformWrapper(Rule):
    id = "workflow-setup-terraform-wrapper"
    documentation = RuleMeta(
        code=_CODE,
        default_level=DefaultLevel.WARNING,
        summary="Set terraform_wrapper explicitly on every hashicorp/setup-terraform step.",
        rationale=(
            "When terraform_wrapper is omitted, hashicorp/setup-terraform defaults to true and replaces the "
            "terraform binary with a Node.js wrapper script. That wrapper buffers stdout and stderr into "
            "GITHUB_OUTPUT on every terraform call and exits 0 when terraform returns exit code 2, which can "
            "break JSON output piping and exit-code checks unless a step intentionally reads those outputs."
        ),
        remediation=(
            "Set terraform_wrapper: false under with: to invoke the terraform binary directly, or set "
            "terraform_wrapper: true explicitly if a subsequent step reads the wrapper's stdout, stderr, "
            "or exitcode outputs."
        ),
        category=RuleCategory.CORRECTNESS,
        languages=frozenset({Language.CONFIG}),
        file_patterns=(
            ".github/workflows/*.yml",
            ".github/workflows/*.yaml",
            ".github/actions/**/action.yml",
            ".github/actions/**/action.yaml",
        ),
        references=("https://github.com/hashicorp/setup-terraform#inputs",),
        examples={
            "implicit-wrapper": RuleExample(
                title="A setup-terraform step without terraform_wrapper installs the default wrapper script",
                outcome=ExpectedOutcome.MATCH,
                files={_WORKFLOW: _IMPLICIT_STEP},
                focus_path=_WORKFLOW,
                expected_count=1,
                public=True,
            ),
            "explicit-wrapper": RuleExample(
                title="Setting terraform_wrapper explicitly declares direct CLI execution or wrapper output capture",
                outcome=ExpectedOutcome.NO_MATCH,
                files={_WORKFLOW: _EXPLICIT_STEP},
                focus_path=_WORKFLOW,
                expected_count=0,
                public=True,
            ),
        },
        limitations=(
            (
                "Checks hashicorp/setup-terraform steps in .github/workflows/*.{yml,yaml} and composite actions "
                "under .github/actions/**/action.{yml,yaml}."
            ),
            (
                "Runtime expressions (such as ${{ inputs.terraform_wrapper }}) and YAML merge keys (<<) are not "
                "evaluated; a non-empty expression is accepted as an explicit setting."
            ),
            (
                "Does not verify whether later steps read wrapper outputs; authors choose false for direct "
                "terraform binary execution or true when stdout, stderr, or exitcode step outputs are needed."
            ),
        ),
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        return [
            finding
            for step in workflow_steps(path, source, needle="setup-terraform")
            if (finding := _check_step(path, step)) is not None
        ]


def _check_step(path: Path, step: MappingNode) -> Finding | None:
    if (uses := uses_action(step, _SETUP_TERRAFORM_ACTIONS)) is None:
        return None
    if (wrapper := with_input_node(step, "terraform_wrapper")) is None:
        return Finding(
            path,
            uses.start_mark.line + 1,
            _CODE,
            "hashicorp/setup-terraform omits terraform_wrapper and installs the default Node.js wrapper that "
            "buffers output and masks exit code 2; set terraform_wrapper: false for direct CLI execution, "
            "or true explicitly if step outputs are read.",
        )
    if _is_invalid_wrapper(wrapper):
        return Finding(
            path,
            wrapper.start_mark.line + 1,
            _CODE,
            "hashicorp/setup-terraform sets terraform_wrapper to an unsupported or empty value; set "
            "terraform_wrapper explicitly to false or true.",
        )
    return None


def _is_invalid_wrapper(node: Node) -> bool:
    if not isinstance(node, ScalarNode):
        return True
    if node.tag == "tag:yaml.org,2002:bool":
        return scalar_text(node).strip() not in _VALID_BOOL_VALUES
    if node.tag != "tag:yaml.org,2002:str":
        return True
    text = scalar_text(node).strip()
    if not text:
        return True
    if is_github_expression(text):
        return False
    return text not in _VALID_STRING_VALUES
