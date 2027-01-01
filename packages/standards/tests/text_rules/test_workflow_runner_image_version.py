from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting.text_rules.workflow_runner_image_version import WorkflowRunnerImageVersion
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


_WORKFLOW = Path(".github/workflows/test.yml")


@pytest.fixture
def rule() -> WorkflowRunnerImageVersion:
    return WorkflowRunnerImageVersion()


def test_documented_examples() -> None:
    rule = selected(RuleSelector.parse("text:workflow-runner-image-version"))
    verify_examples(rule.spec.examples, rule.analyze)


@pytest.mark.parametrize(
    "runner",
    [
        "ubuntu-latest",
        '"Ubuntu-Latest"',
        "windows-latest",
        "macos-latest-xlarge",
        "[ubuntu-latest]",
        "{labels: ubuntu-latest}",
        "${{ inputs.runner || 'ubuntu-latest' }}",
        "${{ matrix.os == 'ubuntu-24.04' && 'macos-latest' || 'ubuntu-24.04' }}",
    ],
)
def test_reports_a_label_that_github_moves(rule: WorkflowRunnerImageVersion, runner: str) -> None:
    source = f"on: push\njobs:\n  test:\n    runs-on: {runner}\n    steps: [{{run: make test}}]\n"

    assert [(finding.line, finding.code) for finding in rule.check(_WORKFLOW, source)] == [(4, "SARJ354")]


@pytest.mark.parametrize(
    "runner",
    [
        "ubuntu-24.04",
        "macos-15",
        "ubuntu-slim",
        "ubuntu-latest-8-cores",
        "blacksmith-2vcpu-ubuntu-2404",
        "{group: large, labels: ubuntu-latest}",
        "[self-hosted, ubuntu-latest]",
        "${{ contains(matrix.os, 'ubuntu-latest') && 'ubuntu-24.04' || 'macos-15' }}",
        "${{ inputs.runner || 'ubuntu-latest' }}-8-cores",
        "&labels [ubuntu-24.04, *labels]",
        "${{ inputs.runner }}",
        "${{ matrix.os == 'ubuntu-latest' && 'ubuntu-24.04' || 'macos-15' }}",
    ],
)
def test_accepts_versions_and_names_it_cannot_judge(rule: WorkflowRunnerImageVersion, runner: str) -> None:
    source = f"on: push\njobs:\n  test:\n    runs-on: {runner}\n    steps: [{{run: echo ubuntu-latest}}]\n"

    assert rule.check(_WORKFLOW, source) == []


def test_reports_matrix_values_once_where_they_are_written(rule: WorkflowRunnerImageVersion) -> None:
    source = (
        "on: push\n"
        "jobs:\n"
        "  test:\n"
        "    strategy: &systems\n"
        "      matrix:\n"
        "        os: [ubuntu-24.04, windows-latest]\n"
        "        note: [macos-latest]\n"
        "        include:\n"
        "          - os: macos-latest\n"
        "          - note: ubuntu-latest\n"
        "    runs-on: ${{ matrix.os }}\n"
        "  lint:\n"
        "    strategy: *systems\n"
        "    runs-on: ${{ matrix.os }}\n"
    )

    assert [finding.line for finding in rule.check(_WORKFLOW, source)] == [6, 9]


def test_judges_each_matrix_value_as_its_own_set_of_labels(rule: WorkflowRunnerImageVersion) -> None:
    source = (
        "on: push\n"
        "jobs:\n"
        "  test:\n"
        "    strategy:\n"
        "      matrix:\n"
        "        runner:\n"
        "          - self-hosted\n"
        "          - ubuntu-latest\n"
        "          - [self-hosted, ubuntu-latest]\n"
        "          - [ubuntu-latest]\n"
        "    runs-on: ${{ matrix.runner }}\n"
    )

    assert [finding.line for finding in rule.check(_WORKFLOW, source)] == [8, 10]


def test_follows_a_key_inside_matrix_entries(rule: WorkflowRunnerImageVersion) -> None:
    source = (
        "on: push\n"
        "jobs:\n"
        "  test:\n"
        "    strategy:\n"
        "      matrix:\n"
        "        platform:\n"
        "          - {name: macos-latest, runner: macos-15}\n"
        "          - {name: linux, runner: ubuntu-latest}\n"
        "          - {name: own, runner: [self-hosted, ubuntu-latest]}\n"
        "    runs-on: ${{ matrix.platform.runner }}\n"
    )

    assert [finding.line for finding in rule.check(_WORKFLOW, source)] == [8]


@pytest.mark.parametrize(
    ("path", "source"),
    [
        pytest.param(Path("ci/workflows/test.yml"), "jobs: {test: {runs-on: ubuntu-latest}}\n", id="other-directory"),
        pytest.param(_WORKFLOW, "jobs: [ubuntu-latest\n", id="unparseable"),
        pytest.param(_WORKFLOW, "jobs:\n  test:\n    uses: ./.github/workflows/ubuntu-latest.yml\n", id="call"),
    ],
)
def test_ignores_other_files_and_jobs_without_a_runner(
    rule: WorkflowRunnerImageVersion, path: Path, source: str
) -> None:
    assert rule.check(path, source) == []
