from pathlib import Path
from textwrap import indent

import pytest

from sarj_standards.libs.linting.text_rules.workflow_stale_pull_request_base import WorkflowStalePullRequestBase


_PATH = Path(".github/workflows/ci.yml")
_BASE = "${{ github.event.pull_request.base.sha }}"
_HEAD = "${{ github.event.pull_request.head.sha }}"
_CHECKOUT = "- uses: actions/checkout@v7\n"


def _lines(steps: str, *, trigger: str = "pull_request", job: str = "", path: Path = _PATH) -> list[int]:
    source = f"on: {trigger}\njobs:\n  check:\n{indent(job, '    ')}    steps:\n{indent(steps, '      ')}"
    return [finding.line for finding in WorkflowStalePullRequestBase().check(path, source)]


@pytest.mark.parametrize(
    "step",
    [
        f"- run: git diff --name-only {_BASE} HEAD\n",
        f"- run: git diff --name-only {_BASE}...HEAD\n",
        f"- run: git diff --name-only {_BASE} ${{{{ github.sha }}}}\n",
        f"- env: {{ BASE: '{_BASE}' }}\n  run: ./check.sh\n",
        "- env: { BASE: '${{ github.event.pull_request.base.sha || github.event.before }}' }\n  run: ./check.sh\n",
        f"- uses: acme/breaking-changes@v1\n  with: {{ base: '{_BASE}' }}\n",
        f"- uses: dorny/paths-filter@v4\n  with: {{ token: '', base: '{_BASE}' }}\n",
        f"- if: github.event_name == 'pull_request'\n  run: ./check.sh {_BASE}\n",
        f"- if: github.event_name == 'push' || github.event_name == 'pull_request'\n  run: ./check.sh {_BASE}\n",
        f"- run: git fetch origin {_BASE} && git diff {_BASE} HEAD\n",
        f"- env: {{ BASE: '{_BASE}' }}\n  run: |\n    echo \"$BASE\"\n    ./check.sh\n",
        f"- run: |\n    git fetch --depth=1 origin {_BASE}\n    git diff FETCH_HEAD HEAD\n",
        f'- run: echo "files=$(git diff --name-only {_BASE} HEAD)" >>"$GITHUB_OUTPUT"\n',
        f"- run: npm i -g @commitlint/cli@^19 && commitlint --from {_BASE} --to HEAD\n",
        f"- env: {{ RANGE: '{_BASE}...HEAD' }}\n  run: git diff $RANGE\n",
        f"- uses: pre-commit/action@v3\n  with: {{ extra_args: '--from-ref {_BASE} --to-ref HEAD' }}\n",
        f"- uses: bufbuild/buf-action@v1\n  with: {{ breaking_against: '.git#format=git,ref={_BASE}' }}\n",
        f"- if: github.head_ref != 'release'\n  run: ./check.sh {_BASE}\n",
    ],
)
def test_reports_a_comparison_of_the_merge_with_the_event_base(step: str) -> None:
    assert len(_lines(f"{_CHECKOUT}{step}")) == 1


@pytest.mark.parametrize(
    "step",
    [
        "- run: git diff --name-only HEAD^1 HEAD\n",
        f"- run: git diff --name-only {_BASE}...{_HEAD}\n",
        f"- env: {{ BASE: '{_BASE}', HEAD: '{_HEAD}' }}\n  run: ./resolve-base.sh\n",
        f"- run: git diff $(git merge-base {_BASE} topic)\n",
        f"- run: git fetch --depth=1 origin {_BASE}\n",
        f"- run: echo 'Base {_BASE}'\n",
        f"- run: |\n    set -euo pipefail\n    git fetch --depth=1 \\\n      origin {_BASE} || true\n",
        f"- run: git fetch origin {_BASE} || exit 1\n",
        "- run: git fetch origin ${{ github.event.pull_request.base.sha || github.event.before }}\n",
        "- run: |\n    # github.event.pull_request.base.sha can be older\n    git diff HEAD^ HEAD\n",
        f"- run: git checkout HEAD^2\n- run: git diff {_BASE}...HEAD\n",
        f"- run: gh pr checkout 1\n- run: git diff {_BASE}...HEAD\n",
        f"- run: run_id=$(gh run list --commit {_BASE} --json databaseId)\n",
        f"- uses: tj-actions/changed-files@v46\n  with: {{ base_sha: '{_BASE}' }}\n",
        f"- uses: codecov/codecov-action@v5\n  with: {{ commit_parent: '{_BASE}' }}\n",
        f"- if: github.event_name != 'pull_request'\n  run: ./check.sh {_BASE}\n",
        f"- env: {{ BASE: '{_BASE}' }}\n  run: |\n    git fetch origin \"$BASE\"\n    make check\n",
        f"- uses: actions/cache@v6\n  with: {{ key: 'x', restore-keys: '{_BASE}' }}\n",
        f"- uses: dorny/paths-filter@v4\n  with: {{ base: '{_BASE}' }}\n",
        f"- uses: acme/label@v1\n  with: {{ text: '{_BASE}' }}\n",
        f"- env: {{ SEED: '0x{_BASE}' }}\n  run: ./fuzz.sh\n",
        f"- if: github.event_name == 'merge_group'\n  run: ./check.sh {_BASE}\n",
        f"- uses: actions/checkout@v7\n  with: {{ ref: '{_BASE}', path: base }}\n",
        "- run: ./check.sh ${{ github.event.merge_group.base_sha }}\n",
    ],
)
def test_accepts_other_uses_of_the_base(step: str) -> None:
    assert _lines(f"{_CHECKOUT}{step}") == []


@pytest.mark.parametrize(
    ("checkout", "expected"),
    [
        ("- uses: useblacksmith/checkout@v1\n", 1),
        ("- uses: actions/checkout@v7\n  with: { fetch-depth: 0 }\n", 1),
        ("- uses: actions/checkout@v7\n  with: { ref: '${{ github.sha }}' }\n", 1),
        ("- uses: actions/checkout@v7\n  with: { ref: 'refs/pull/${{ github.event.number }}/merge' }\n", 1),
        (f"- uses: actions/checkout@v7\n  with: {{ ref: '{_HEAD}' }}\n", 0),
        ("- uses: actions/checkout@v7\n  with: { ref: '${{ inputs.ref }}' }\n", 0),
        ("- uses: actions/checkout@v7\n  with: { path: source }\n", 0),
        ("- uses: actions/checkout@v7\n  with: { repository: acme/tools }\n", 0),
        ("- uses: actions/setup-node@v6\n", 0),
    ],
)
def test_reads_what_the_job_checked_out(checkout: str, expected: int) -> None:
    assert len(_lines(f"{checkout}- run: ./check.sh {_BASE}\n")) == expected


def test_ignores_a_comparison_before_the_checkout() -> None:
    assert _lines(f"- run: ./check.sh {_BASE}\n{_CHECKOUT}") == []


@pytest.mark.parametrize(
    ("trigger", "expected"),
    [
        ("[push, pull_request]", 1),
        ("{ pull_request: { branches: [main] } }", 1),
        ("{ workflow_call: {} }", 1),
        ("pull_request_target", 0),
        ("push", 0),
    ],
)
def test_reads_the_triggers(trigger: str, expected: int) -> None:
    assert len(_lines(f"{_CHECKOUT}- run: ./check.sh {_BASE}\n", trigger=trigger)) == expected


@pytest.mark.parametrize(
    ("job", "step", "expected"),
    [
        (f"env:\n  BASE: {_BASE}\n  HEAD: ${{{{ github.sha }}}}\n", "- run: ./check.sh\n", [5]),
        (f"env:\n  BASE: {_BASE}\n  HEAD: {_HEAD}\n", "- run: ./check.sh\n", []),
        (f"env:\n  BASE: {_BASE}\n", f"- env: {{ HEAD: '{_HEAD}' }}\n  run: ./resolve-base.sh\n", []),
        (f"env:\n  NAME: app-{_BASE}\n", "- run: ./check.sh\n", []),
    ],
)
def test_reads_values_for_the_whole_job(job: str, step: str, expected: list[int]) -> None:
    assert _lines(f"{_CHECKOUT}{step}", job=job) == expected


@pytest.mark.parametrize(("head", "expected"), [("", [2]), (f"  HEAD: {_HEAD}\n", [])])
def test_reads_values_for_the_whole_workflow_once(head: str, expected: list[int]) -> None:
    job = "    steps:\n      - uses: actions/checkout@v7\n      - run: ./check.sh\n"
    source = f"env:\n  BASE: {_BASE}\n{head}on: pull_request\njobs:\n  a:\n{job}  b:\n{job}"
    assert [finding.line for finding in WorkflowStalePullRequestBase().check(_PATH, source)] == expected


def test_accepts_a_head_that_the_job_names_for_its_steps() -> None:
    assert _lines(f'{_CHECKOUT}- run: git diff {_BASE}..."$HEAD_SHA"\n', job=f"env: {{ HEAD_SHA: '{_HEAD}' }}\n") == []


@pytest.mark.parametrize(
    ("condition", "expected"),
    [
        ("== 'push'", 0),
        ("== 'push' || github.event_name == 'schedule'", 0),
        ("!= 'pull_request'", 0),
        ("== 'pull_request'", 1),
        ("!= 'pull_request' || github.event.pull_request.draft == false", 1),
    ],
)
def test_reads_the_condition_of_the_job(condition: str, expected: int) -> None:
    steps = f"{_CHECKOUT}- run: ./check.sh {_BASE}\n"
    assert len(_lines(steps, job=f"if: github.event_name {condition}\n")) == expected


def test_reads_expressions_that_never_close() -> None:
    assert len(_lines(f"{_CHECKOUT}- run: ./check.sh {'${{ github.event.pull_request.base.sha ' * 500}\n")) == 0


def test_reads_recursive_aliases() -> None:
    assert _lines(f"{_CHECKOUT}- env: &e\n    BASE: {_BASE}\n    X: *e\n  run: ./check.sh\n") == [7]


def test_reads_workflows_only() -> None:
    assert _lines(f"{_CHECKOUT}- run: ./check.sh {_BASE}\n", path=Path("deploy/ci.yml")) == []


@pytest.mark.parametrize(
    "source", ["{base}: [", "{base}", "on: pull_request\njobs: {base}", "on: pull_request\njobs:\n  a: {base}"]
)
def test_ignores_files_without_jobs(source: str) -> None:
    text = source.replace("{base}", "github.event.pull_request.base.sha")
    assert WorkflowStalePullRequestBase().check(_PATH, text) == []
