from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting.text_rules.workflow_job_timeout import WorkflowJobTimeout
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


_WORKFLOW = Path(".github/workflows/deploy.yml")


@pytest.fixture
def rule() -> WorkflowJobTimeout:
    return WorkflowJobTimeout()


def test_documented_examples() -> None:
    rule = selected(RuleSelector.parse("text:workflow-job-timeout"))
    verify_examples(rule.spec.examples, rule.analyze)


def test_reports_each_unbounded_runner_job_at_its_key(rule: WorkflowJobTimeout) -> None:
    source = (
        "on: push\n"
        "jobs:\n"
        "  detect:\n"
        "    runs-on: blacksmith-2vcpu-ubuntu-2404\n"
        "    timeout-minutes: 5\n"
        "    steps: [{run: make detect}]\n"
        "  deploy:\n"
        "    needs: detect\n"
        "    runs-on: [self-hosted, linux]\n"
        "    steps:\n"
        "      - run: make deploy\n"
        "        timeout-minutes: 30\n"
        "  notify:\n"
        "    uses: ./.github/workflows/_notify-failure.yml\n"
    )

    assert [(finding.line, finding.code) for finding in rule.check(_WORKFLOW, source)] == [(7, "SARJ330")]


@pytest.mark.parametrize(
    "path",
    [
        pytest.param(Path("action.yml"), id="composite-action"),
        pytest.param(Path("ci/workflows/deploy.yml"), id="other-workflows-directory"),
        pytest.param(Path(".github/workflows/notes.md"), id="non-yaml"),
    ],
)
def test_ignores_files_outside_workflows(rule: WorkflowJobTimeout, path: Path) -> None:
    source = "jobs:\n  test:\n    runs-on: ubuntu-latest\n"

    assert rule.check(path, source) == []


def test_ignores_unparseable_workflows(rule: WorkflowJobTimeout) -> None:
    assert rule.check(_WORKFLOW, "jobs: [\n") == []
