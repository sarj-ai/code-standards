from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting import textlint
from sarj_standards.libs.linting.text_rules.workflow_setup_terraform_wrapper import WorkflowSetupTerraformWrapper
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import DefaultLevel, RuleSelector


_WORKFLOW = Path(".github/workflows/ci.yml")
_ACTION = Path(".github/actions/terraform/action.yml")
_HEADER = "on: push\njobs:\n  validate:\n    runs-on: ubuntu-24.04\n    steps:\n"


@pytest.fixture
def rule() -> WorkflowSetupTerraformWrapper:
    return WorkflowSetupTerraformWrapper()


def test_documented_examples() -> None:
    rule = selected(RuleSelector.parse("text:workflow-setup-terraform-wrapper"))
    assert rule.spec.default_level is DefaultLevel.ERROR
    verify_examples(rule.spec.examples, rule.analyze)


@pytest.mark.parametrize(
    ("inputs", "exit_code"),
    [
        ("        with: {terraform_wrapper: false}\n", 0),
        ("        with: {terraform_wrapper: true}\n", 0),
        ("        with: {terraform_wrapper: maybe}\n", 1),
        ("", 1),
    ],
    ids=["direct-cli", "capture-outputs", "invalid", "omitted"],
)
def test_wrapper_policy_exit_code(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, inputs: str, exit_code: int) -> None:
    monkeypatch.chdir(tmp_path)
    _WORKFLOW.parent.mkdir(parents=True)
    step = "      - uses: hashicorp/setup-terraform@v4\n"
    _WORKFLOW.write_text(_HEADER + step + inputs, encoding="utf-8")

    assert textlint.run([str(_WORKFLOW)], rule_ids=frozenset({WorkflowSetupTerraformWrapper.id})) == exit_code


@pytest.mark.parametrize(
    ("step", "line"),
    [
        pytest.param(
            "      - uses: hashicorp/setup-terraform@dfe3c3f87815947d99a8997f908cb6525fc44e9e\n"
            "        with:\n"
            "          terraform_version: 1.17.3\n",
            6,
            id="missing-terraform-wrapper",
        ),
        pytest.param(
            "      - uses: hashicorp/setup-terraform@v4\n",
            6,
            id="missing-with-block",
        ),
        pytest.param(
            "      - uses: HASHICORP/SETUP-TERRAFORM@v4\n"
            "        with:\n"
            "          terraform_version: 1.17.3\n"
            "          terraform_wrapper:\n",
            9,
            id="null-wrapper",
        ),
        pytest.param(
            '      - uses: hashicorp/setup-terraform@v4\n        with:\n          terraform_wrapper: ""\n',
            8,
            id="empty-wrapper",
        ),
        pytest.param(
            "      - uses: hashicorp/setup-terraform@v4\n        with:\n          terraform_wrapper: !!null 'false'\n",
            8,
            id="explicit-null-tag",
        ),
        pytest.param(
            "      - uses: hashicorp/setup-terraform@v4\n        with:\n          terraform_wrapper: yes\n",
            8,
            id="yaml11-yes-value",
        ),
        pytest.param(
            "      - uses: hashicorp/setup-terraform@v4\n        with:\n          terraform_wrapper: no\n",
            8,
            id="yaml11-no-value",
        ),
        pytest.param(
            '      - uses: hashicorp/setup-terraform@v4\n        with:\n          terraform_wrapper: "TRUE"\n',
            8,
            id="uppercase-true-string",
        ),
        pytest.param(
            '      - uses: hashicorp/setup-terraform@v4\n        with:\n          terraform_wrapper: "True"\n',
            8,
            id="titlecase-true-string",
        ),
        pytest.param(
            '      - uses: hashicorp/setup-terraform@v4\n        with:\n          terraform_wrapper: "False"\n',
            8,
            id="titlecase-false-string",
        ),
        pytest.param(
            "      - uses: hashicorp/setup-terraform@v4\n        with:\n          terraform_wrapper: !custom false\n",
            8,
            id="custom-tag-wrapper",
        ),
        pytest.param(
            "      - uses: hashicorp/setup-terraform@v4\n        with:\n          terraform_wrapper: 0\n",
            8,
            id="numeric-wrapper",
        ),
        pytest.param(
            "      - uses: hashicorp/setup-terraform@v4\n        with:\n          terraform_wrapper: ${{ }}\n",
            8,
            id="empty-expression",
        ),
        pytest.param(
            "      - uses: hashicorp/setup-terraform@v4\n        with:\n          terraform_wrapper: [false]\n",
            8,
            id="sequence-wrapper",
        ),
        pytest.param(
            "      - uses: hashicorp/setup-terraform@v4\n"
            "        with:\n"
            "          terraform_wrapper: false\n"
            "          terraform_wrapper: maybe\n",
            9,
            id="duplicate-key-last-invalid",
        ),
    ],
)
def test_reports_implicit_or_invalid_wrapper(rule: WorkflowSetupTerraformWrapper, step: str, line: int) -> None:
    findings = rule.check(_WORKFLOW, _HEADER + step)
    assert [(finding.line, finding.code) for finding in findings] == [(line, "SARJ340")]
    assert "terraform_wrapper" in findings[0].message


@pytest.mark.parametrize(
    "step",
    [
        pytest.param(
            "      - uses: hashicorp/setup-terraform@v4\n"
            "        with:\n"
            "          terraform_version: 1.17.3\n"
            "          terraform_wrapper: false\n",
            id="explicit-false-bool",
        ),
        pytest.param(
            "      - uses: hashicorp/setup-terraform@v4\n"
            "        with:\n"
            "          terraform_version: 1.17.3\n"
            "          terraform_wrapper: true\n",
            id="explicit-true-bool",
        ),
        pytest.param(
            "      - uses: hashicorp/setup-terraform@v4\n        with:\n          terraform_wrapper: False\n",
            id="yaml12-titlecase-false-bool",
        ),
        pytest.param(
            "      - uses: hashicorp/setup-terraform@v4\n        with:\n          terraform_wrapper: True\n",
            id="yaml12-titlecase-true-bool",
        ),
        pytest.param(
            "      - uses: hashicorp/setup-terraform@v4\n        with:\n          terraform_wrapper: FALSE\n",
            id="yaml12-uppercase-false-bool",
        ),
        pytest.param(
            "      - uses: hashicorp/setup-terraform@v4\n        with:\n          terraform_wrapper: TRUE\n",
            id="yaml12-uppercase-true-bool",
        ),
        pytest.param(
            '      - uses: hashicorp/setup-terraform@v4\n        with:\n          terraform_wrapper: "false"\n',
            id="explicit-false-quoted",
        ),
        pytest.param(
            "      - uses: hashicorp/setup-terraform@v4\n        with:\n          terraform_wrapper: 'true'\n",
            id="explicit-true-quoted",
        ),
        pytest.param(
            "      - uses: hashicorp/setup-terraform@v4\n        with:\n          TERRAFORM_WRAPPER: false\n",
            id="uppercase-input-key",
        ),
        pytest.param(
            "      - uses: hashicorp/setup-terraform@v4\n"
            "        with:\n"
            "          terraform_wrapper: ${{ inputs.terraform_wrapper }}\n",
            id="expression-wrapper",
        ),
        pytest.param(
            "      - uses: opentofu/setup-opentofu@v1\n        with:\n          tofu_version: 1.9.0\n",
            id="opentofu-action-skipped",
        ),
        pytest.param(
            "      - uses: ./.github/actions/setup-terraform\n",
            id="local-action-skipped",
        ),
        pytest.param(
            "      - uses: hashicorp/setup-terraform\n        with:\n          terraform_version: 1.17.3\n",
            id="missing-ref-skipped",
        ),
        pytest.param(
            "      - uses: hashicorp/setup-terraform@v4\n"
            "        with:\n"
            "          terraform_wrapper: maybe\n"
            "          terraform_wrapper: false\n",
            id="duplicate-key-last-valid",
        ),
    ],
)
def test_accepts_explicit_wrapper_and_near_misses(rule: WorkflowSetupTerraformWrapper, step: str) -> None:
    assert rule.check(_WORKFLOW, _HEADER + step) == []


def test_checks_composite_actions_and_skips_non_workflow_files(rule: WorkflowSetupTerraformWrapper) -> None:
    action_source = (
        "name: terraform\n"
        "runs:\n"
        "  using: composite\n"
        "  steps:\n"
        "    - uses: hashicorp/setup-terraform@v4\n"
        "      with:\n"
        "        terraform_version: 1.17.3\n"
    )
    findings = rule.check(_ACTION, action_source)
    assert [(finding.line, finding.code) for finding in findings] == [(5, "SARJ340")]
    assert rule.check(Path("docs/example.yml"), _HEADER + "      - uses: hashicorp/setup-terraform@v4\n") == []
    assert rule.check(_WORKFLOW, "jobs: [\n") == []
