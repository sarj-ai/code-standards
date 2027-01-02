from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting.text_rules.workflow_duplicate_pull_request_push import (
    WorkflowDuplicatePullRequestPush,
)
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


_WORKFLOW = Path(".github/workflows/ci.yml")
_ACTION = Path(".github/actions/build/action.yml")
_RULE = WorkflowDuplicatePullRequestPush()


def test_documented_examples_verify() -> None:
    rule = selected(RuleSelector.parse("text:workflow-duplicate-pull-request-push"))
    verify_examples(rule.spec.examples, rule.analyze)


def test_reports_unfiltered_push_paired_with_pull_request(subtests: pytest.Subtests) -> None:
    triggers = (
        ("sequence", "on: [push, pull_request]\n", 1),
        ("quoted-on", "'on':\n  push:\n  pull_request:\n", 2),
        ("mapping-null", "on:\n  push:\n  pull_request:\n", 2),
        ("mapping-empty", "on:\n  push: {}\n  pull_request: {}\n", 2),
        ("paths-only", "on:\n  push:\n    paths: ['src/**']\n  pull_request:\n    paths: ['src/**']\n", 2),
        ("wildcard-star", "on:\n  push:\n    branches: ['*']\n  pull_request:\n    branches: [main]\n", 2),
        ("wildcard-star-with-negation", "on:\n  push:\n    branches: ['*', '!main']\n  pull_request:\n", 2),
        ("wildcard-globstar", "on:\n  push:\n    branches: ['**']\n  pull_request:\n", 2),
        (
            "wildcard-with-tags-ignore",
            "on:\n  push:\n    branches: ['**']\n    tags-ignore: ['*.*']\n  pull_request:\n",
            2,
        ),
        ("empty-branches-ignore", "on:\n  push:\n    branches-ignore: []\n  pull_request:\n", 2),
        ("pr-synchronize-type", "on:\n  push:\n  pull_request:\n    types: [opened, synchronize]\n", 2),
    )
    for label, on_block, expected_line in triggers:
        with subtests.test(label):
            source = f"{on_block}jobs:\n  test:\n    runs-on: ubuntu-24.04\n    steps:\n      - run: make test\n"
            [finding] = _RULE.check(_WORKFLOW, source)
            assert finding.code == "SARJ369"
            assert finding.line == expected_line


def test_reports_overlapping_job_conditions_and_reusable_callers(subtests: pytest.Subtests) -> None:
    conditions = (
        ("draft-disjunction", "github.event_name != 'pull_request' || github.event.pull_request.draft == false"),
        ("negated-draft", '"!github.event.pull_request.draft"'),
        ("draft-eq-false", "github.event.pull_request.draft == false"),
        ("draft-ne-true", "github.event.pull_request.draft != true"),
        ("negated-label", "\"!contains(github.event.pull_request.labels.*.name, 'skip-ci')\""),
        ("pr-author-ne", "github.event.pull_request.user.login != 'dependabot[bot]'"),
        ("not-schedule", "github.event_name != 'schedule'"),
        ("wrapped-expr", "${{ github.event_name != 'schedule' }}"),
    )
    for label, condition in conditions:
        with subtests.test(label):
            source = (
                "on:\n"
                "  push:\n"
                "  pull_request:\n"
                "jobs:\n"
                "  test:\n"
                f"    if: {condition}\n"
                "    runs-on: ubuntu-24.04\n"
                "    steps:\n"
                "      - run: make test\n"
            )
            [finding] = _RULE.check(_WORKFLOW, source)
            assert finding.line == 2

    reusable_caller = "on: [push, pull_request]\njobs:\n  call:\n    uses: ./.github/workflows/reusable.yml\n"
    [finding] = _RULE.check(_WORKFLOW, reusable_caller)
    assert finding.line == 1

    downstream_always = (
        "on: [push, pull_request]\n"
        "jobs:\n"
        "  build:\n"
        "    if: github.event_name == 'pull_request'\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - run: make build\n"
        "  notify:\n"
        "    needs: build\n"
        "    if: always()\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - run: echo done\n"
    )
    [finding] = _RULE.check(_WORKFLOW, downstream_always)
    assert finding.line == 1


def test_accepts_filtered_push_or_non_commit_pull_request(subtests: pytest.Subtests) -> None:
    triggers = (
        ("branches-main", "on:\n  push:\n    branches: [main]\n  pull_request:\n"),
        (
            "branches-multi",
            "on:\n  push:\n    branches: [dev, preview, main]\n  pull_request:\n    branches: [dev, preview, main]\n",
        ),
        ("branches-release", "on:\n  push:\n    branches: ['release/*']\n  pull_request:\n"),
        ("branches-ignore", "on:\n  push:\n    branches-ignore: ['**']\n  pull_request:\n"),
        ("tags-only", "on:\n  push:\n    tags: ['v*']\n  pull_request:\n"),
        ("tags-ignore-only", "on:\n  push:\n    tags-ignore: ['v*']\n  pull_request:\n"),
        ("empty-branches-with-tags", "on:\n  push:\n    branches: []\n    tags: ['v*']\n  pull_request:\n"),
        ("pr-only", "on:\n  pull_request:\n"),
        ("push-only", "on:\n  push:\n"),
        ("pr-target", "on:\n  push:\n  pull_request_target:\n"),
        ("pr-closed-only", "on:\n  push:\n  pull_request:\n    types: [closed, labeled]\n"),
    )
    for label, on_block in triggers:
        with subtests.test(label):
            source = f"{on_block}jobs:\n  test:\n    runs-on: ubuntu-24.04\n    steps:\n      - run: make test\n"
            assert _RULE.check(_WORKFLOW, source) == []


def test_accepts_workflows_where_every_job_avoids_duplicate_execution(subtests: pytest.Subtests) -> None:
    conditions = (
        ("push-only-job", "github.event_name == 'push'"),
        ("pr-only-job", "github.event_name == 'pull_request'"),
        ("not-push", "github.event_name != 'push'"),
        ("not-pr", "github.event_name != 'pull_request'"),
        ("negated-event-eq", "\"!(github.event_name == 'push')\""),
        ("negated-heads-prefix", "\"!startsWith(github.ref, 'refs/heads/')\""),
        ("negated-pull-prefix", "\"!startsWith(github.ref, 'refs/pull/')\""),
        ("main-ref", "github.ref == 'refs/heads/main'"),
        ("main-ref-name", "github.ref_name == 'main'"),
        ("default-branch-ref-name", "github.ref_name == github.event.repository.default_branch"),
        ("release-ref-name-prefix", "startsWith(github.ref_name, 'release/')"),
        ("tag-prefix", "startsWith(github.ref, 'refs/tags/')"),
        ("tag-contains", "contains(github.ref, 'refs/tags/')"),
        ("tag-type", "github.ref_type == 'tag'"),
        ("json-event-list", 'contains(fromJson(\'["pull_request", "workflow_dispatch"]\'), github.event_name)'),
        (
            "nested-and-or-events",
            "success() && (github.event_name == 'pull_request' || github.event_name == 'workflow_dispatch')",
        ),
        (
            "nested-and-or-refs",
            "github.repository == 'org/repo' && (github.ref == 'refs/heads/main' || startsWith(github.ref, 'refs/tags/'))",
        ),
        (
            "nested-and-push-ref",
            "(github.event_name == 'push' && github.ref == 'refs/heads/main') && !cancelled()",
        ),
        (
            "main-push-or-pr",
            "(github.event_name == 'push' && github.ref == 'refs/heads/main') || github.event_name == 'pull_request'",
        ),
        ("pr-draft-true", "github.event.pull_request.draft == true"),
        ("pr-label-contains", "contains(github.event.pull_request.labels.*.name, 'e2e')"),
        (
            "quoted-logical-ops",
            "github.event_name == 'push' && !contains(github.event.head_commit.message, 'a || b :)')",
        ),
        ("disabled-job", "false"),
    )
    for label, condition in conditions:
        with subtests.test(label):
            source = (
                "on: [push, pull_request]\n"
                "jobs:\n"
                "  test:\n"
                f"    if: {condition}\n"
                "    runs-on: ubuntu-24.04\n"
                "    steps:\n"
                "      - run: make test\n"
            )
            assert _RULE.check(_WORKFLOW, source) == []


def test_accepts_needs_propagation_and_guarded_reusable_caller() -> None:
    chained_needs = (
        "on: [push, pull_request]\n"
        "jobs:\n"
        "  build:\n"
        "    if: github.event_name == 'pull_request'\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - run: make build\n"
        "  deploy:\n"
        "    needs: build\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - run: make deploy\n"
        "  verify:\n"
        "    needs: [deploy]\n"
        "    runs-on: ubuntu-24.04\n"
        "    steps:\n"
        "      - run: make verify\n"
    )
    assert _RULE.check(_WORKFLOW, chained_needs) == []

    guarded_caller = (
        "on: [push, pull_request]\n"
        "jobs:\n"
        "  call:\n"
        "    if: github.event_name == 'pull_request'\n"
        "    uses: ./.github/workflows/reusable.yml\n"
    )
    assert _RULE.check(_WORKFLOW, guarded_caller) == []


def test_ignores_composite_actions_non_workflows_empty_jobs_and_malformed_yaml() -> None:
    assert _RULE.check(_ACTION, "on: [push, pull_request]\njobs:\n  a:\n    runs-on: ubuntu-24.04\n") == []
    assert (
        _RULE.check(Path("config/ci.yml"), "on: [push, pull_request]\njobs:\n  a:\n    runs-on: ubuntu-24.04\n") == []
    )
    assert _RULE.check(_WORKFLOW, "on: [push, pull_request]\njobs: {}\n") == []
    assert _RULE.check(_WORKFLOW, "on: [push, pull_request\n") == []
