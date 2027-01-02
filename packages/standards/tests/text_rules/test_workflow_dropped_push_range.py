from pathlib import Path

import pytest

from sarj_standards.libs.adoption.scaffold import github_ci_workflow
from sarj_standards.libs.linting.text_rules.workflow_dropped_push_range import WorkflowDroppedPushRange


_PATH = Path(".github/workflows/ci.yml")
_BEFORE = "${{ github.event.before }}"
_SHARED = "ci-${{ github.ref }}"
_TRIGGERS = "on:\n  pull_request:\n  push:\n    branches: [main]\n"


def _workflow(
    *,
    group: str = _SHARED,
    base: str = _BEFORE,
    triggers: str = _TRIGGERS,
    concurrency: str = "",
    job: str = "",
    step: str = "",
    before_step: str = "",
) -> str:
    return (
        f"{triggers}"
        f"concurrency:\n  group: {group}\n{concurrency}"
        "jobs:\n"
        "  check:\n"
        "    runs-on: ubuntu-24.04\n"
        f"{job}"
        "    steps:\n"
        f"{before_step}"
        "      - run: ./scripts/check-migrations.sh\n"
        f"{step}"
        "        env:\n"
        f"          BASE: {base}\n"
    )


def _lines(source: str, path: Path = _PATH) -> list[int]:
    return [finding.line for finding in WorkflowDroppedPushRange().check(path, source)]


@pytest.mark.parametrize(
    "group",
    [
        pytest.param(_SHARED, id="branch"),
        pytest.param("ci", id="fixed-text"),
        pytest.param(
            "${{ github.workflow }}-${{ github.event.pull_request.number || github.ref }}", id="number-or-ref"
        ),
        pytest.param("ci-${{ github.head_ref || github.ref_name }}", id="head-ref-or-branch"),
        pytest.param(
            "ci-${{ github.event_name == 'workflow_dispatch' && github.run_id || github.ref }}",
            id="only-dispatch-is-unique",
        ),
        pytest.param(
            "ci-${{ (github.event_name == 'schedule' || github.event_name == 'workflow_dispatch') && github.run_id || github.ref }}",
            id="only-listed-events-are-unique",
        ),
        pytest.param(
            "ci-${{ github.event_name == 'pull_request' && github.sha || github.ref }}", id="only-pulls-differ"
        ),
        pytest.param("ci-${{ github.event_name != 'push' && github.run_id || 'push' }}", id="everything-but-pushes"),
        pytest.param("ci-${{ github.ref || github.run_id }}", id="branch-always-wins"),
        pytest.param("ci-${{ inputs.environment || github.ref_name }}", id="input-or-branch"),
        pytest.param("ci-${{ format('{0}-{1}', github.workflow, github.ref) }}", id="format"),
    ],
)
def test_reports_a_group_that_pushes_share(group: str) -> None:
    assert _lines(_workflow(group=group)) == [6]


@pytest.mark.parametrize(
    "group",
    [
        pytest.param("ci-${{ github.run_id }}", id="run"),
        pytest.param("ci-${{ github.sha }}", id="commit"),
        pytest.param("ci-${{ github.event.pull_request.number || github.run_id }}", id="number-or-run"),
        pytest.param("ci-${{ github.event.pull_request.number || github.event.after }}", id="number-or-after"),
        pytest.param("ci-${{ github.event_name == 'push' && github.sha || github.ref }}", id="push-by-commit"),
        pytest.param(
            "ci-${{ github.event_name != 'pull_request' && github.run_id || github.ref }}", id="not-a-pull-request"
        ),
        pytest.param("ci-${{ github.ref == 'refs/heads/main' && github.sha || github.ref }}", id="main-by-commit"),
        pytest.param("ci-${{ github.ref != 'refs/heads/main' && github.ref || github.run_id }}", id="main-by-run"),
        pytest.param(
            "ci-${{ startsWith(github.ref, 'refs/heads/release') && github.ref || github.sha }}", id="unknown-test"
        ),
        pytest.param("ci-${{ format('{0}-{1}', github.ref, github.sha) }}", id="format"),
        pytest.param("ci-${{ github.ref }}-${{ github.run_id }}", id="second-expression"),
        pytest.param("ci-${{ github.event.issue.number || github.run_id }}", id="issue-or-run"),
        pytest.param("ci-${{ case(github.event_name == 'push', github.run_id, github.ref) }}", id="case"),
    ],
)
def test_accepts_a_group_that_can_differ_between_pushes(group: str) -> None:
    assert _lines(_workflow(group=group)) == []


@pytest.mark.parametrize("cancel", ["", "  cancel-in-progress: false\n", "  cancel-in-progress: true\n"])
def test_a_waiting_run_is_dropped_even_without_cancel(cancel: str) -> None:
    assert _lines(_workflow(concurrency=cancel)) == [6]


def test_accepts_a_queue_that_keeps_every_run() -> None:
    assert _lines(_workflow(concurrency="  queue: max\n")) == []


@pytest.mark.parametrize(
    "base",
    [
        pytest.param("${{ github.event.pull_request.base.sha || github.event.before }}", id="fallback"),
        pytest.param("${{ github.event.pull_request.base.sha || github.event.before || 'main' }}", id="with-default"),
        pytest.param("${{ github.event_name == 'push' && github.event.before || 'HEAD^1' }}", id="for-pushes"),
        pytest.param(
            "${{ github.event_name == 'pull_request' && 'HEAD^1' || github.event.before }}", id="not-for-pulls"
        ),
        pytest.param("${{ (github.event_name == 'pull_request' && 'HEAD^1') || github.event.before }}", id="group"),
        pytest.param("${{ format('{0}..{1}', github.event.before, github.sha) }}", id="format"),
    ],
)
def test_reports_each_way_to_pass_the_push_range(base: str) -> None:
    assert _lines(_workflow(base=base)) == [6]


@pytest.mark.parametrize(
    "base",
    [
        pytest.param("${{ github.event.before == '0000000000000000000000000000000000000000' }}", id="only-compared"),
        pytest.param(
            "${{ github.event_name == 'pull_request' && github.event.before || 'HEAD^1' }}", id="only-for-pulls"
        ),
        pytest.param("${{ steps.last.outputs.sha || github.event.before }}", id="step-output-first"),
        pytest.param("${{ needs.plan.outputs.base || github.event.before }}", id="job-output-first"),
        pytest.param("${{ github.sha || github.event.before }}", id="never-reached"),
        pytest.param("https://github.com/a/b/compare/${{ github.event.before }}...${{ github.sha }}", id="link"),
        pytest.param(
            "${{ github.server_url }}/${{ github.repository }}/compare/${{ github.event.before }}...${{ github.sha }}",
            id="link-with-expressions",
        ),
        pytest.param("github.event.before", id="plain-text"),
    ],
)
def test_accepts_values_that_are_not_the_push_range(base: str) -> None:
    assert _lines(_workflow(base=base)) == []


def test_a_step_that_skips_pushes_gives_no_base() -> None:
    target = (
        "      - id: target\n"
        "        if: github.event_name == 'pull_request'\n"
        '        run: git show --no-patch --format=base=%H HEAD^1 >>"$GITHUB_OUTPUT"\n'
    )
    assert _lines(_workflow(base="${{ steps.target.outputs.base || github.event.before }}", before_step=target)) == [6]


def test_accepts_a_base_from_a_step_that_runs_on_pushes() -> None:
    last = "      - id: last\n        run: ./scripts/last-success.sh\n"
    assert _lines(_workflow(base="${{ steps.last.outputs.sha || github.event.before }}", before_step=last)) == []


@pytest.mark.parametrize(
    ("permissions", "expected"),
    [
        pytest.param("", [], id="default-permissions"),
        pytest.param("    permissions:\n      actions: read\n", [], id="may-read-runs"),
        pytest.param("    permissions: read-all\n", [], id="reads-everything"),
        pytest.param("    permissions:\n      contents: read\n", [6], id="cannot-read-runs"),
        pytest.param("    permissions: {}\n", [6], id="no-permissions"),
    ],
)
def test_accepts_a_step_that_can_look_up_the_last_run(permissions: str, expected: list[int]) -> None:
    source = _workflow(job=permissions) + "          GH_TOKEN: ${{ github.token }}\n"
    assert _lines(source) == expected


@pytest.mark.parametrize(("condition", "expected"), [("steps.last.outputs.green == 'true'", []), ("always()", [6])])
def test_accepts_a_step_that_waits_for_a_lookup_of_past_runs(condition: str, expected: list[int]) -> None:
    lookup = "      - id: last\n        run: gh run list --workflow ci.yml --status success --limit 1\n"
    assert _lines(_workflow(before_step=lookup, step=f"        if: {condition}\n")) == expected
    assert _lines(_workflow(step=f"        if: {condition}\n")) == [6]


@pytest.mark.parametrize(
    "condition",
    [
        pytest.param("github.event_name == 'pull_request'", id="pull-request"),
        pytest.param("${{ github.event_name != 'push' }}", id="not-push"),
        pytest.param("github.event_name == 'pull_request' && github.actor != 'bot'", id="pull-request-and-more"),
        pytest.param("github.event_name == 'schedule' || github.event_name == 'workflow_dispatch'", id="other-events"),
        pytest.param("github.event.action == 'synchronize'", id="action"),
        pytest.param("startsWith(github.event_name, 'pull_request')", id="starts-with"),
        pytest.param('contains(fromJSON(\'["pull_request", "merge_group"]\'), github.event_name)', id="in-list"),
        pytest.param("github.event.pull_request.head.repo.full_name == github.repository", id="own-repository"),
        pytest.param("github.event.pull_request != null", id="has-pull-request"),
        pytest.param("${{ !(github.event_name == 'push') }}", id="negated"),
        pytest.param("false", id="off"),
        pytest.param("contains(github.event.pull_request.labels.*.name, 'migration')", id="label"),
    ],
)
def test_skips_jobs_and_steps_that_do_not_run_on_pushes(condition: str) -> None:
    assert _lines(_workflow(job=f"    if: {condition}\n")) == []
    assert _lines(_workflow(step=f"        if: {condition}\n")) == []


@pytest.mark.parametrize(
    "condition",
    [
        "github.event_name == 'push'",
        "github.ref == 'refs/heads/main'",
        "always()",
        "github.event.pull_request.draft == false",
        "github.event.action != 'closed'",
        'contains(fromJSON(\'["push", "merge_group"]\'), github.event_name)',
        "${{ !github.event.created }}",
    ],
)
def test_reads_jobs_and_steps_that_run_on_pushes(condition: str) -> None:
    assert _lines(_workflow(job=f"    if: {condition}\n")) == [6]
    assert _lines(_workflow(step=f"        if: {condition}\n")) == [6]


@pytest.mark.parametrize(
    ("triggers", "expected"),
    [
        pytest.param("on: push\n", 1, id="text"),
        pytest.param("on: [pull_request, push]\n", 1, id="list"),
        pytest.param("on:\n  push:\n", 1, id="empty"),
        pytest.param("on:\n  push:\n    branches: [main]\n    tags: ['v*']\n", 1, id="branches-and-tags"),
        pytest.param("on:\n  push:\n    tags: ['v*']\n", 0, id="tags"),
        pytest.param("on:\n  push:\n    tags-ignore: ['v*']\n", 0, id="tags-ignore"),
        pytest.param("on: pull_request\n", 0, id="pull-request"),
        pytest.param("on:\n  workflow_call:\n", 0, id="called"),
    ],
)
def test_only_workflows_that_run_on_pushed_branches(triggers: str, expected: int) -> None:
    assert len(_lines(_workflow(triggers=triggers))) == expected


def test_reports_the_group_of_the_job_that_reads_the_range() -> None:
    source = (
        "on: push\n"
        "jobs:\n"
        "  select:\n"
        "    runs-on: ubuntu-24.04\n"
        "    concurrency: select\n"
        "    outputs:\n"
        "      base: ${{ github.event.before }}\n"
        "    steps:\n"
        "      - run: 'true'\n"
        "  deploy:\n"
        "    runs-on: ubuntu-24.04\n"
        "    needs: select\n"
        "    concurrency: production\n"
        "    steps:\n"
        "      - run: ./deploy.sh\n"
    )
    assert _lines(source) == [5]


def test_reports_a_shared_group_once() -> None:
    step = "      - run: git diff ${{ github.event.before }} HEAD\n"
    assert _lines(_workflow(before_step=step)) == [6]


def test_reads_workflow_env_and_inputs_of_called_workflows() -> None:
    called = f"on: push\nconcurrency: ci\njobs:\n  scan:\n    uses: ./.github/workflows/scan.yml\n    with:\n      base: {_BEFORE}\n"
    assert _lines(called) == [2]
    shared = f"on: push\nconcurrency: ci\nenv:\n  BASE: {_BEFORE}\njobs:\n  scan:\n    runs-on: ubuntu-24.04\n    steps:\n      - run: ./scan.sh\n"
    assert _lines(shared) == [2]


@pytest.mark.parametrize(
    "uses", ["actions/cache@v5", "actions/cache/restore@v5", "runs-on/cache@v5", "docker/build-push-action@v7"]
)
def test_skips_actions_that_do_not_compare_commits(uses: str) -> None:
    source = f"on: push\nconcurrency: ci\njobs:\n  a:\n    runs-on: ubuntu-24.04\n    steps:\n      - uses: {uses}\n        with:\n          key: {_BEFORE}\n"
    assert _lines(source) == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(f"on: push\njobs:\n  a:\n    steps:\n      - run: git diff {_BEFORE}\n", id="no-group"),
        pytest.param(
            f"on: push\nconcurrency: ci\njobs:\n  a:\n    steps:\n      - run: |\n          # {_BEFORE}\n          make\n",
            id="comment",
        ),
        pytest.param(f"on: [push\nconcurrency: {_BEFORE}\n", id="broken-yaml"),
        pytest.param(f"# {_BEFORE}\n- push\n", id="not-a-mapping"),
        pytest.param(f"on: push\nconcurrency: ci\nname: {_BEFORE}\n", id="no-jobs"),
    ],
)
def test_ignores_other_files(source: str) -> None:
    assert _lines(source) == []


def test_accepts_a_lookup_with_the_token_of_the_job() -> None:
    token = "    env:\n      GH_TOKEN: ${{ github.token }}\n"
    assert _lines(_workflow(job=token)) == []
    assert _lines(_workflow(job=f"{token}    permissions:\n      contents: read\n")) == [6]


def test_an_inline_script_reports_a_range_but_not_a_test_for_a_new_branch() -> None:
    source = "on: push\nconcurrency: ci\njobs:\n  a:\n    runs-on: ubuntu-24.04\n    steps:\n      - run: |\n          "
    assert _lines(f'{source}[ "{_BEFORE}" = "{"0" * 40}" ] && ./new-branch.sh\n') == []
    assert _lines(f"{source}git diff {_BEFORE} HEAD\n") == [2]


def test_reads_a_script_that_compares_commits() -> None:
    step = f"      - uses: actions/github-script@v9\n        with:\n          script: compare('{_BEFORE}')\n"
    assert _lines(f"on: push\nconcurrency: ci\njobs:\n  a:\n    steps:\n{step}") == [2]


@pytest.mark.parametrize("url", ["https://api.github.com/repos/a/b", "$GITHUB_API_URL/repos/a/b"])
def test_reports_a_comparison_by_the_api(url: str) -> None:
    source = f"on: push\nconcurrency: ci\njobs:\n  a:\n    steps:\n      - run: curl {url}/compare/{_BEFORE}...HEAD\n"
    assert _lines(source) == [2]


def test_accepts_a_script_that_lists_runs_with_its_default_token() -> None:
    script = f"const runs = await github.rest.actions.listWorkflowRuns(query); pick(runs, '{_BEFORE}')"
    step = f'      - uses: actions/github-script@v9\n        with:\n          script: "{script}"\n'
    assert _lines(f"on: push\nconcurrency: ci\njobs:\n  a:\n    steps:\n{step}") == []


def test_a_variable_of_the_workflow_counts_for_the_job_that_names_it() -> None:
    head = f"on: push\nenv:\n  BASE: {_BEFORE}\njobs:\n"
    deploy = "  deploy:\n    concurrency: production\n    steps:\n      - run: ./deploy.sh\n"
    lint = '  lint:\n    concurrency: lint\n    steps:\n      - run: ./lint.sh "$BASE"\n'
    assert _lines(head + deploy + lint) == [10]
    only_pull_requests = lint.replace("    steps", "    if: github.event_name == 'pull_request'\n    steps")
    assert _lines(head + only_pull_requests) == []


def test_survives_deeply_nested_conditions() -> None:
    depth = 5000
    assert _lines(_workflow(group=f"ci-${{{{ {'(' * depth}github.ref{')' * depth} }}}}")) == []


def test_the_generated_standards_workflow_keeps_every_push(tmp_path: Path) -> None:
    source = github_ci_workflow(tmp_path)
    assert _BEFORE.strip("${ }") in source
    assert _lines(source) == []


def test_reads_only_workflows() -> None:
    assert _lines(_workflow(), Path("deploy/ci.yml")) == []
