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

_CODE = "SARJ338"
_WORKFLOW = ".github/workflows/ci.yml"
_UPLOAD_ACTIONS: Final = frozenset({"actions/upload-artifact"})
_VALID_MODES: Final = frozenset({"error", "ignore", "warn"})

_IMPLICIT_STEP = (
    "on: push\n"
    "jobs:\n"
    "  build:\n"
    "    runs-on: ubuntu-latest\n"
    "    timeout-minutes: 15\n"
    "    steps:\n"
    "      - uses: actions/upload-artifact@v4\n"
    "        with:\n"
    "          name: build-dist\n"
    "          path: dist/\n"
    "          retention-days: 7\n"
)
_EXPLICIT_STEP = _IMPLICIT_STEP + "          if-no-files-found: error\n"


@final
class WorkflowArtifactMissingFiles(Rule):
    id = "workflow-artifact-missing-files"
    documentation = RuleMeta(
        code=_CODE,
        default_level=DefaultLevel.WARNING,
        summary="Set if-no-files-found explicitly on every actions/upload-artifact step.",
        rationale=(
            "When if-no-files-found is omitted, actions/upload-artifact defaults to warn and exits successfully "
            "even when path matches zero files. A broken build path or missing release receipt can silently pass "
            "a job instead of failing."
        ),
        remediation=(
            "Set if-no-files-found under with: to error for required build or gate artifacts, ignore for optional "
            "diagnostic uploads under if: always(), or warn only when a non-blocking warning is intended."
        ),
        category=RuleCategory.CORRECTNESS,
        languages=frozenset({Language.CONFIG}),
        file_patterns=(
            ".github/workflows/*.yml",
            ".github/workflows/*.yaml",
            ".github/actions/**/action.yml",
            ".github/actions/**/action.yaml",
        ),
        references=("https://github.com/actions/upload-artifact#customization",),
        examples={
            "implicit-missing-files": RuleExample(
                title="An upload step without if-no-files-found silently passes when no files match",
                outcome=ExpectedOutcome.MATCH,
                files={_WORKFLOW: _IMPLICIT_STEP},
                focus_path=_WORKFLOW,
                expected_count=1,
                public=True,
            ),
            "explicit-missing-files": RuleExample(
                title="An explicit if-no-files-found mode declares whether missing files fail the step",
                outcome=ExpectedOutcome.NO_MATCH,
                files={_WORKFLOW: _EXPLICIT_STEP},
                focus_path=_WORKFLOW,
                expected_count=0,
                public=True,
            ),
        },
        limitations=(
            (
                "Checks actions/upload-artifact steps in .github/workflows/*.{yml,yaml} and composite actions under "
                ".github/actions/**/action.{yml,yaml}. Skips actions/upload-artifact/merge, which has no "
                "if-no-files-found input."
            ),
            (
                "Runtime expressions (such as ${{ inputs.if-no-files-found }}) and YAML merge keys (<<) are not "
                "evaluated; a non-empty expression is accepted as an explicit mode."
            ),
            (
                "Does not judge whether error, ignore, or warn is the right policy for a specific upload step; "
                "authors choose the mode that matches whether the artifact is required."
            ),
        ),
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        return [
            finding
            for step in workflow_steps(path, source, needle="upload-artifact")
            if (finding := _check_step(path, step)) is not None
        ]


def _check_step(path: Path, step: MappingNode) -> Finding | None:
    if (uses := uses_action(step, _UPLOAD_ACTIONS)) is None:
        return None
    if (mode := with_input_node(step, "if-no-files-found")) is None:
        return Finding(
            path,
            uses.start_mark.line + 1,
            _CODE,
            "actions/upload-artifact omits if-no-files-found and silently succeeds with a warning when no files "
            "match; set if-no-files-found explicitly to error, ignore, or warn.",
        )
    if _is_invalid_mode(mode):
        return Finding(
            path,
            mode.start_mark.line + 1,
            _CODE,
            "actions/upload-artifact sets if-no-files-found to an unsupported or empty value; set it explicitly "
            "to error, ignore, or warn.",
        )
    return None


def _is_invalid_mode(node: Node) -> bool:
    if not isinstance(node, ScalarNode) or node.tag == "tag:yaml.org,2002:null":
        return True
    text = scalar_text(node).strip()
    if not text:
        return True
    if is_github_expression(text):
        return False
    return text not in _VALID_MODES
