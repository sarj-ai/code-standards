from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting.text_rules.workflow_pull_request_concurrency import WorkflowPullRequestConcurrency
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


_WORKFLOW = Path(".github/workflows/ci.yml")
_JOBS = "jobs:\n  test:\n    runs-on: ubuntu-latest\n    steps: [{run: make test}]\n"


@pytest.fixture
def rule() -> WorkflowPullRequestConcurrency:
    return WorkflowPullRequestConcurrency()


def test_documented_examples() -> None:
    rule = selected(RuleSelector.parse("text:workflow-pull-request-concurrency"))
    verify_examples(rule.spec.examples, rule.analyze)


@pytest.mark.parametrize(
    ("triggers", "line"),
    [
        pytest.param("on: pull_request\n", 1, id="scalar"),
        pytest.param("on: [push, pull_request]\n", 1, id="sequence"),
        pytest.param("on:\n  push:\n  pull_request:\n    paths: [iac/**]\n", 3, id="default-types"),
        pytest.param("on:\n  pull_request:\n    types: [opened, synchronize]\n", 2, id="synchronize"),
        pytest.param("on:\n  pull_request_target:\n", 2, id="target"),
    ],
)
def test_reports_the_pull_request_trigger(rule: WorkflowPullRequestConcurrency, triggers: str, line: int) -> None:
    assert [(finding.line, finding.code) for finding in rule.check(_WORKFLOW, triggers + _JOBS)] == [(line, "SARJ334")]


def test_reports_a_workflow_with_one_ungrouped_runner_job(rule: WorkflowPullRequestConcurrency) -> None:
    source = (
        "on: pull_request\n"
        "jobs:\n"
        "  title:\n"
        "    runs-on: ubuntu-latest\n"
        "    concurrency: title-${{ github.ref }}\n"
        "    steps: [{run: make title}]\n"
        "  body:\n"
        "    runs-on: ubuntu-latest\n"
        "    steps: [{run: make body}]\n"
    )

    assert len(rule.check(_WORKFLOW, source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("on: pull_request\nconcurrency: ci-${{ github.ref }}\n" + _JOBS, id="workflow-group"),
        pytest.param(
            "on: pull_request\njobs:\n  test:\n    runs-on: ubuntu-latest\n    concurrency: ci-${{ github.ref }}\n    steps: [{run: make test}]\n",
            id="every-runner-job-grouped",
        ),
        pytest.param("on:\n  push:\n  workflow_dispatch:\n" + _JOBS, id="no-pull-request-trigger"),
        pytest.param("on:\n  pull_request:\n    types: [closed]\n" + _JOBS, id="types-without-synchronize"),
        pytest.param("on:\n  pull_request:\n    types: labeled\n" + _JOBS, id="scalar-type-without-synchronize"),
        pytest.param(
            "on: pull_request\njobs:\n  test:\n    uses: ./.github/workflows/test.yml\n", id="reusable-workflow-call"
        ),
    ],
)
def test_accepts_grouped_or_unaffected_workflows(rule: WorkflowPullRequestConcurrency, source: str) -> None:
    assert rule.check(_WORKFLOW, source) == []


@pytest.mark.parametrize(
    "path",
    [
        pytest.param(Path("action.yml"), id="composite-action"),
        pytest.param(Path("ci/workflows/ci.yml"), id="other-workflows-directory"),
        pytest.param(Path(".github/workflows/notes.md"), id="non-yaml"),
    ],
)
def test_ignores_files_outside_workflows(rule: WorkflowPullRequestConcurrency, path: Path) -> None:
    assert rule.check(path, "on: pull_request\n" + _JOBS) == []


def test_ignores_unparseable_workflows(rule: WorkflowPullRequestConcurrency) -> None:
    assert rule.check(_WORKFLOW, "on: [\n") == []
