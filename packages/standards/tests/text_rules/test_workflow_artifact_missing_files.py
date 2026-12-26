from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting.text_rules.workflow_artifact_missing_files import WorkflowArtifactMissingFiles
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import DefaultLevel, RuleSelector


_WORKFLOW = Path(".github/workflows/ci.yml")
_ACTION = Path(".github/actions/smoke/action.yml")
_HEADER = "on: push\njobs:\n  build:\n    runs-on: ubuntu-latest\n    steps:\n"


@pytest.fixture
def rule() -> WorkflowArtifactMissingFiles:
    return WorkflowArtifactMissingFiles()


def test_documented_examples() -> None:
    rule = selected(RuleSelector.parse("text:workflow-artifact-missing-files"))
    assert rule.spec.default_level is DefaultLevel.ERROR
    verify_examples(rule.spec.examples, rule.analyze)


@pytest.mark.parametrize(
    ("step", "line"),
    [
        pytest.param(
            "      - uses: actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9\n"
            "        with:\n"
            "          name: dist\n"
            "          path: dist/\n"
            "          retention-days: 7\n",
            6,
            id="missing-if-no-files-found",
        ),
        pytest.param(
            "      - uses: actions/upload-artifact@v4\n",
            6,
            id="missing-with-block",
        ),
        pytest.param(
            "      - uses: ACTIONS/UPLOAD-ARTIFACT@v4\n"
            "        with:\n"
            "          name: dist\n"
            "          if-no-files-found:\n",
            9,
            id="null-mode",
        ),
        pytest.param(
            "      - uses: actions/upload-artifact@v4\n"
            "        with:\n"
            "          name: dist\n"
            '          if-no-files-found: ""\n',
            9,
            id="empty-mode",
        ),
        pytest.param(
            "      - uses: actions/upload-artifact@v4\n"
            "        with:\n"
            "          name: dist\n"
            "          if-no-files-found: !!null 'error'\n",
            9,
            id="explicit-null-tag",
        ),
        pytest.param(
            "      - uses: actions/upload-artifact@v4\n"
            "        with:\n"
            "          name: dist\n"
            "          if-no-files-found: fail\n",
            9,
            id="unsupported-mode",
        ),
        pytest.param(
            "      - uses: actions/upload-artifact@v4\n"
            "        with:\n"
            "          name: dist\n"
            "          if-no-files-found: ERROR\n",
            9,
            id="uppercase-mode",
        ),
        pytest.param(
            "      - uses: actions/upload-artifact@v4\n"
            "        with:\n"
            "          name: dist\n"
            "          if-no-files-found: true\n",
            9,
            id="boolean-mode",
        ),
        pytest.param(
            "      - uses: actions/upload-artifact@v4\n"
            "        with:\n"
            "          name: dist\n"
            "          if-no-files-found: ${{ }}\n",
            9,
            id="empty-expression",
        ),
        pytest.param(
            "      - uses: actions/upload-artifact@v4\n"
            "        with:\n"
            "          name: dist\n"
            "          if-no-files-found: [error]\n",
            9,
            id="sequence-mode",
        ),
        pytest.param(
            "      - uses: actions/upload-artifact@v4\n"
            "        with:\n"
            "          if-no-files-found: error\n"
            "          if-no-files-found: fail\n",
            9,
            id="duplicate-key-last-invalid",
        ),
    ],
)
def test_reports_implicit_or_invalid_mode(rule: WorkflowArtifactMissingFiles, step: str, line: int) -> None:
    findings = rule.check(_WORKFLOW, _HEADER + step)
    assert [(finding.line, finding.code) for finding in findings] == [(line, "SARJ338")]
    assert "if-no-files-found" in findings[0].message


@pytest.mark.parametrize(
    "step",
    [
        pytest.param(
            "      - uses: actions/upload-artifact@v4\n"
            "        with:\n"
            "          name: dist\n"
            "          path: dist/\n"
            "          if-no-files-found: error\n",
            id="explicit-error",
        ),
        pytest.param(
            "      - uses: actions/upload-artifact@v4\n"
            "        with:\n"
            "          name: logs\n"
            "          path: logs/\n"
            "          if-no-files-found: ignore\n",
            id="explicit-ignore",
        ),
        pytest.param(
            "      - uses: actions/upload-artifact@v4\n"
            "        with:\n"
            "          name: logs\n"
            "          path: logs/\n"
            '          if-no-files-found: "warn"\n',
            id="explicit-warn-quoted",
        ),
        pytest.param(
            "      - uses: actions/upload-artifact@v4\n"
            "        with:\n"
            "          name: dist\n"
            "          IF-NO-FILES-FOUND: error\n",
            id="uppercase-input-key",
        ),
        pytest.param(
            "      - uses: actions/upload-artifact@v4\n"
            "        with:\n"
            "          name: dist\n"
            "          if-no-files-found: ${{ inputs.if-no-files-found }}\n",
            id="expression-mode",
        ),
        pytest.param(
            "      - uses: actions/upload-artifact/merge@v4\n"
            "        with:\n"
            "          name: combined\n"
            "          retention-days: 7\n",
            id="merge-subaction-skipped",
        ),
        pytest.param(
            "      - uses: actions/download-artifact@v4\n        with:\n          name: dist\n",
            id="download-artifact-skipped",
        ),
        pytest.param(
            "      - uses: example/upload-artifact@v4\n        with:\n          name: dist\n",
            id="third-party-action-skipped",
        ),
        pytest.param(
            "      - uses: actions/upload-artifact\n        with:\n          name: dist\n",
            id="missing-ref-skipped",
        ),
        pytest.param(
            "      - uses: actions/upload-artifact@v4\n"
            "        with:\n"
            "          if-no-files-found: fail\n"
            "          if-no-files-found: error\n",
            id="duplicate-key-last-valid",
        ),
    ],
)
def test_accepts_explicit_mode_and_near_misses(rule: WorkflowArtifactMissingFiles, step: str) -> None:
    assert rule.check(_WORKFLOW, _HEADER + step) == []


def test_checks_composite_actions_and_skips_non_workflow_files(rule: WorkflowArtifactMissingFiles) -> None:
    action_source = (
        "name: smoke\n"
        "runs:\n"
        "  using: composite\n"
        "  steps:\n"
        "    - uses: actions/upload-artifact@v4\n"
        "      with:\n"
        "        name: logs\n"
        "        path: logs/\n"
    )
    findings = rule.check(_ACTION, action_source)
    assert [(finding.line, finding.code) for finding in findings] == [(5, "SARJ338")]
    assert rule.check(Path("docs/example.yml"), _HEADER + "      - uses: actions/upload-artifact@v4\n") == []
    assert rule.check(_WORKFLOW, "jobs: [\n") == []
