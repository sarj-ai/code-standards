from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting.text_rules.gh_list_filter_without_limit import GhListFilterWithoutLimit
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


_SELECT = "--jq '.[] | select(.title == \"x\")'"


def _lines(source: str) -> list[int]:
    path = Path("sync.sh")
    return [finding.line for finding in GhListFilterWithoutLimit().check(path, f"#!/usr/bin/env bash\n{source}\n")]


def test_documented_examples() -> None:
    rule = selected(RuleSelector.parse("text:gh-list-filter-without-limit"))
    verify_examples(rule.spec.examples, rule.analyze)


@pytest.mark.parametrize(
    "source",
    [
        f"gh pr list --state open --json number,title {_SELECT}",
        f'stale=$(GH_TOKEN="$TOKEN" gh pr list --repo "$REPOSITORY" --base dev --json title {_SELECT})',
        'gh pr list --base "$target" --json url --jq ".[] | select(.headRefName | startswith(\\"sync-$source-\\"))"',
        f"gh issue list --json number,title {_SELECT.replace('--jq', '-q')}",
        f"gh issue list --json number,title {_SELECT.replace('--jq ', '--jq=')}",
    ],
)
def test_reports_a_filter_on_the_newest_thirty(source: str) -> None:
    assert _lines(source) == [2]


def test_accepts_bounded_or_unfiltered_lists(subtests: pytest.Subtests) -> None:
    for source in (
        f"gh pr list --limit 1000 --json title {_SELECT}",
        f"gh pr list --limit=1000 --json title {_SELECT}",
        f"gh pr list -L 1000 --json title {_SELECT}",
        f'gh pr list --head "$branch" --json title {_SELECT}',
        f'gh issue list --search "$title in:title" --json title {_SELECT}',
        f'gh pr list "${{options[@]}}" --json title {_SELECT}',
        f"gh pr list $OPTIONS --json title {_SELECT}",
        "gh pr list --label preview --json number --jq 'length > 0'",
        "gh pr list --json title | grep 'select('",
        f'gh run list --commit "$sha" --json status {_SELECT}',
        f"echo gh pr list {_SELECT}",
    ):
        with subtests.test(source):
            assert _lines(source) == []


def test_skips_other_files() -> None:
    assert GhListFilterWithoutLimit().check(Path("Makefile"), f"sync:\n\tgh pr list {_SELECT}\n") == []
