import re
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

_CODE = "SARJ336"
_WORKFLOW = ".github/workflows/ci.yml"
_UPLOAD_ACTIONS: Final = frozenset({"actions/upload-artifact", "actions/upload-artifact/merge"})
_INTEGER_RE: Final = re.compile(r"[+-]?\d+", re.ASCII)

_UNBOUNDED_STEP = (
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
    "          if-no-files-found: error\n"
)
_BOUNDED_STEP = _UNBOUNDED_STEP + "          retention-days: 7\n"


@final
class WorkflowArtifactRetention(Rule):
    id = "workflow-artifact-retention"
    documentation = RuleMeta(
        code=_CODE,
        default_level=DefaultLevel.ERROR,
        summary="Set an explicit retention-days bound on every actions/upload-artifact step.",
        rationale=(
            "Without retention-days (or with retention-days: 0), actions/upload-artifact falls back to the "
            "repository's default retention of up to 90 days, keeping short-lived build handoffs, schemas, and "
            "logs in GitHub Actions storage and billing quota long after the run completes."
        ),
        remediation=(
            "Set a positive retention-days value under with: on each actions/upload-artifact step "
            "(for example, 1 to 7 days for same-run publish handoffs or debugging logs)."
        ),
        category=RuleCategory.MAINTAINABILITY,
        languages=frozenset({Language.CONFIG}),
        file_patterns=(
            ".github/workflows/*.yml",
            ".github/workflows/*.yaml",
            ".github/actions/**/action.yml",
            ".github/actions/**/action.yaml",
        ),
        references=("https://github.com/actions/upload-artifact#customization",),
        examples={
            "unbounded-artifact": RuleExample(
                title="An upload step without retention-days keeps artifacts for the 90-day repository default",
                outcome=ExpectedOutcome.MATCH,
                files={_WORKFLOW: _UNBOUNDED_STEP},
                focus_path=_WORKFLOW,
                expected_count=1,
                public=True,
            ),
            "bounded-artifact": RuleExample(
                title="An explicit retention-days input bounds the artifact lifetime",
                outcome=ExpectedOutcome.NO_MATCH,
                files={_WORKFLOW: _BOUNDED_STEP},
                focus_path=_WORKFLOW,
                expected_count=0,
                public=True,
            ),
        },
        limitations=(
            (
                "Checks actions/upload-artifact and actions/upload-artifact/merge steps in "
                ".github/workflows/*.{yml,yaml} and composite actions under .github/actions/**/action.{yml,yaml}."
            ),
            (
                "Runtime expressions (such as ${{ inputs.retention-days }}) and YAML merge keys (<<) are not "
                "evaluated; a non-empty expression is accepted as an explicit bound."
            ),
            (
                "Does not enforce an upper cap on retention-days, because release evidence or compliance receipts "
                "can legitimately set longer explicit retention periods."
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
    if (retention := with_input_node(step, "retention-days")) is None:
        return Finding(
            path,
            uses.start_mark.line + 1,
            _CODE,
            "actions/upload-artifact omits retention-days and falls back to the repository's 90-day default; "
            "set an explicit retention-days bound (for example, 1 to 7 for same-run handoffs).",
        )
    if _has_invalid_retention(retention):
        return Finding(
            path,
            retention.start_mark.line + 1,
            _CODE,
            "actions/upload-artifact sets retention-days to a non-positive, non-integer, or empty value, which "
            "falls back to the repository's 90-day default; set a positive integer retention-days bound.",
        )
    return None


def _has_invalid_retention(node: Node) -> bool:
    if not isinstance(node, ScalarNode) or node.tag == "tag:yaml.org,2002:null":
        return True
    text = scalar_text(node).strip()
    if not text:
        return True
    if is_github_expression(text):
        return False
    if _INTEGER_RE.fullmatch(text):
        return text.startswith("-") or not text.lstrip("+").lstrip("0")
    return True
