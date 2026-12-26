from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting.text_rules.workflow_artifact_retention import WorkflowArtifactRetention
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


_WORKFLOW = Path(".github/workflows/ci.yml")
_ACTION = Path(".github/actions/smoke/action.yml")
_HEADER = "on: push\njobs:\n  build:\n    runs-on: ubuntu-latest\n    steps:\n"


@pytest.fixture
def rule() -> WorkflowArtifactRetention:
    return WorkflowArtifactRetention()


def test_documented_examples() -> None:
    rule = selected(RuleSelector.parse("text:workflow-artifact-retention"))
    verify_examples(rule.spec.examples, rule.analyze)


@pytest.mark.parametrize(
    ("step", "line"),
    [
        pytest.param(
            "      - uses: actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9\n"
            "        with:\n"
            "          name: dist\n"
            "          path: dist/\n",
            6,
            id="missing-retention-days",
        ),
        pytest.param(
            "      - uses: actions/upload-artifact@v4\n",
            6,
            id="missing-with-block",
        ),
        pytest.param(
            "      - uses: actions/upload-artifact/merge@v4\n        with:\n          name: combined\n",
            6,
            id="merge-subaction-missing-retention",
        ),
        pytest.param(
            "      - uses: ACTIONS/UPLOAD-ARTIFACT@v4\n"
            "        with:\n"
            "          name: dist\n"
            "          retention-days: 0\n",
            9,
            id="zero-retention-days",
        ),
        pytest.param(
            "      - uses: actions/upload-artifact@v4\n"
            "        with:\n"
            "          name: dist\n"
            '          retention-days: "0"\n',
            9,
            id="quoted-zero-retention-days",
        ),
        pytest.param(
            "      - uses: actions/upload-artifact@v4\n"
            "        with:\n"
            "          name: dist\n"
            "          retention-days: -1\n",
            9,
            id="negative-retention-days",
        ),
        pytest.param(
            "      - uses: actions/upload-artifact@v4\n"
            "        with:\n"
            "          name: dist\n"
            "          retention-days:\n",
            9,
            id="null-retention-days",
        ),
        pytest.param(
            "      - uses: actions/upload-artifact@v4\n"
            "        with:\n"
            "          name: dist\n"
            '          retention-days: ""\n',
            9,
            id="empty-retention-days",
        ),
        pytest.param(
            "      - uses: actions/upload-artifact@v4\n"
            "        with:\n"
            "          name: dist\n"
            "          retention-days: 0.0\n",
            9,
            id="float-zero-retention-days",
        ),
        pytest.param(
            "      - uses: actions/upload-artifact@v4\n"
            "        with:\n"
            "          name: dist\n"
            '          retention-days: "0.0"\n',
            9,
            id="quoted-float-zero-retention-days",
        ),
        pytest.param(
            "      - uses: actions/upload-artifact@v4\n"
            "        with:\n"
            "          name: dist\n"
            "          retention-days: false\n",
            9,
            id="boolean-retention-days",
        ),
        pytest.param(
            "      - uses: actions/upload-artifact@v4\n"
            "        with:\n"
            "          name: dist\n"
            '          retention-days: "00"\n',
            9,
            id="double-zero-retention-days",
        ),
        pytest.param(
            "      - uses: actions/upload-artifact@v4\n"
            "        with:\n"
            "          name: dist\n"
            '          retention-days: " 0 "\n',
            9,
            id="padded-zero-retention-days",
        ),
        pytest.param(
            "      - uses: actions/upload-artifact@v4\n"
            "        with:\n"
            "          name: dist\n"
            "          retention-days: ~\n",
            9,
            id="tilde-null-retention-days",
        ),
        pytest.param(
            "      - uses: actions/upload-artifact@v4\n"
            "        with:\n"
            "          name: dist\n"
            "          retention-days: [7]\n",
            9,
            id="non-scalar-retention-days",
        ),
        pytest.param(
            "      - uses: actions/upload-artifact@v4 # v4\n"
            "        with:\n"
            "          name: dist\n"
            "          retention-days: 7\n"
            "          retention-days: 0\n",
            10,
            id="duplicate-key-last-wins-invalid",
        ),
        pytest.param(
            "      - uses: actions/upload-artifact@v4\n"
            "        with:\n"
            "          name: dist\n"
            "          retention-days: ${{ }}\n",
            9,
            id="empty-expression-retention-days",
        ),
        pytest.param(
            "      - uses: actions/upload-artifact@v4\n"
            "        with:\n"
            "          name: dist\n"
            '          retention-days: "٧"\n',
            9,
            id="non-ascii-digit-retention-days",
        ),
        pytest.param(
            "      - uses: actions/upload-artifact@v4\n"
            "        with:\n"
            "          name: dist\n"
            '          retention-days: !!null "7"\n',
            9,
            id="explicit-null-tag-retention-days",
        ),
    ],
)
def test_reports_unbounded_workflow_uploads(rule: WorkflowArtifactRetention, step: str, line: int) -> None:
    assert [(finding.line, finding.code) for finding in rule.check(_WORKFLOW, _HEADER + step)] == [(line, "SARJ336")]


@pytest.mark.parametrize(
    "action_path",
    [
        pytest.param(_ACTION, id="top-level-composite"),
        pytest.param(Path(".github/actions/a/b/action.yaml"), id="nested-composite-yaml"),
    ],
)
def test_reports_unbounded_composite_action_upload(rule: WorkflowArtifactRetention, action_path: Path) -> None:
    source = (
        "name: Smoke\n"
        "runs:\n"
        "  using: composite\n"
        "  steps:\n"
        "    - not-a-mapping\n"
        "    - uses: actions/upload-artifact@v4 # pinned\n"
        "      with:\n"
        "        name: smoke\n"
        "        path: logs/\n"
    )
    assert [(finding.line, finding.code) for finding in rule.check(action_path, source)] == [(6, "SARJ336")]


@pytest.mark.parametrize(
    ("path", "source"),
    [
        pytest.param(
            _WORKFLOW,
            _HEADER
            + "      - uses: actions/upload-artifact@v4\n"
            + "        with:\n"
            + "          name: dist\n"
            + "          path: dist/\n"
            + "          retention-days: 7\n",
            id="explicit-positive-integer",
        ),
        pytest.param(
            _WORKFLOW,
            _HEADER
            + "      - uses: actions/upload-artifact@v4\n"
            + "        with:\n"
            + "          name: dist\n"
            + "          retention-days: ${{ inputs.retention-days }}\n",
            id="expression-retention-days",
        ),
        pytest.param(
            _WORKFLOW,
            _HEADER + "      - uses: actions/download-artifact@v4\n" + "        with:\n" + "          name: dist\n",
            id="download-artifact",
        ),
        pytest.param(
            _WORKFLOW,
            _HEADER + "      - uses: ./local/actions/upload-artifact\n" + "        with:\n" + "          name: dist\n",
            id="local-action",
        ),
        pytest.param(
            _WORKFLOW,
            _HEADER + "      - uses: custom-org/upload-artifact@v4\n" + "        with:\n" + "          name: dist\n",
            id="other-org-action",
        ),
        pytest.param(
            _ACTION,
            "name: Smoke\n"
            "runs:\n"
            "  using: composite\n"
            "  steps:\n"
            "    - uses: actions/upload-artifact@v4\n"
            "      with:\n"
            "        name: smoke\n"
            "        retention-days: 1\n",
            id="bounded-composite-action",
        ),
        pytest.param(
            Path("docs/example.yml"),
            _HEADER + "      - uses: actions/upload-artifact@v4\n",
            id="non-github-path",
        ),
        pytest.param(
            _WORKFLOW,
            "on: [invalid: yaml\n",
            id="malformed-yaml",
        ),
        pytest.param(
            _WORKFLOW,
            _HEADER
            + "      - not-a-mapping\n"
            + "      - uses: actions/upload-artifact@v4 # comment\n"
            + "        with:\n"
            + "          name: dist\n"
            + "          retention-days: 0\n"
            + "          retention-days: 7\n",
            id="duplicate-key-last-wins-valid",
        ),
        pytest.param(
            _WORKFLOW,
            _HEADER
            + "      - uses: actions/upload-artifact@v4\n"
            + "        with:\n"
            + "          name: dist\n"
            + f'          retention-days: "{"9" * 5000}"\n',
            id="very-large-positive-integer",
        ),
    ],
)
def test_accepts_bounded_and_unrelated_steps(rule: WorkflowArtifactRetention, path: Path, source: str) -> None:
    assert rule.check(path, source) == []
