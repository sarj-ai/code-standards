from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting import textlint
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


def test_accepts_only_a_literal_ubuntu_slim_runner(rule: WorkflowJobTimeout, subtests: pytest.Subtests) -> None:
    for runner, lines in (
        ("ubuntu-slim", []),
        ('"ubuntu-slim"', []),
        ("[ubuntu-slim]", []),
        ("\n      - ubuntu-slim", []),
        ("ubuntu-latest", [4]),
        ("ubuntu-slim-large", [4]),
        ("[self-hosted, ubuntu-slim]", [4]),
        ("[ubuntu-slim, self-hosted]", [4]),
        ("[[ubuntu-slim]]", [4]),
        ("[]", [4]),
        ("{labels: ubuntu-slim}", [4]),
        ("{group: ubuntu-slim}", [4]),
        ("${{ matrix.os }}", [4]),
        ("${{ inputs.runner || 'ubuntu-slim' }}", [4]),
        ("['${{ matrix.os }}']", [4]),
    ):
        with subtests.test(runner):
            source = f"on: push\njobs:\n  # the job key is on line 4\n  label:\n    strategy: {{matrix: {{os: [ubuntu-slim]}}}}\n    runs-on: {runner}\n"
            assert [finding.line for finding in rule.check(_WORKFLOW, source)] == lines


def test_slim_job_does_not_hide_its_neighbour(rule: WorkflowJobTimeout) -> None:
    source = "jobs:\n  label:\n    runs-on: ubuntu-slim\n  test:\n    runs-on: ubuntu-latest\n"

    assert [finding.line for finding in rule.check(_WORKFLOW, source)] == [4]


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


@pytest.mark.parametrize(
    ("bound", "exit_code"),
    [pytest.param("", 1, id="unbounded"), pytest.param("    timeout-minutes: 15\n", 0, id="bounded")],
)
def test_exit_code(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bound: str, exit_code: int) -> None:
    monkeypatch.chdir(tmp_path)
    _WORKFLOW.parent.mkdir(parents=True)
    _WORKFLOW.write_text(f"on: push\njobs:\n  test:\n    runs-on: ubuntu-latest\n{bound}", encoding="utf-8")

    assert textlint.run([str(_WORKFLOW)], rule_ids=frozenset({WorkflowJobTimeout.id})) == exit_code
