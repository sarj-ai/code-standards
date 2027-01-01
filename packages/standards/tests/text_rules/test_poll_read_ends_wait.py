from pathlib import Path
import textwrap

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting.text_rules.poll_read_ends_wait import PollReadEndsWait
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


def _reported(path: str, source: str) -> list[int]:
    return [finding.line for finding in PollReadEndsWait().check(Path(path), source)]


def _lines(source: str, *, options: str = "set -euo pipefail") -> list[int]:
    return _reported("wait.sh", f"#!/usr/bin/env bash\n{options}\n{source}\n")


def _loop(read: str, *, header: str = "for _ in $(seq 1 60)") -> str:
    return f'{header}; do\n{read}\n[ "$state" = done ] && break\nsleep 5\ndone'


def test_documented_examples() -> None:
    rule = selected(RuleSelector.parse("text:poll-read-ends-wait"))
    verify_examples(rule.spec.examples, rule.analyze)


def test_reports_a_read_that_ends_the_wait(subtests: pytest.Subtests) -> None:
    for read in [
        'state=$(gh api "repos/$repo/actions/runs/$run" --jq .status)',
        'state="$(gh pr view "$number" --json state)"',
        'state=$(GH_TOKEN="$token" gh api -X GET "repos/$repo/pulls" -f state=open)',
        'state=$(gh api --method=GET "repos/$repo/pulls" -f state=open)',
        "state=$(gh api graphql -f query='query { viewer { login } }')",
        'state=$(gh api "repos/$repo/pulls" | jq -r .state)',
        'state=$(timeout 30 gcloud builds describe "$build" --format="value(status)")',
        "state=$(kubectl -n web get pod web-0 -o jsonpath='{.status.phase}')",
        "state=$(aws ecs describe-services --services web)",
        'state=$(curl -fsS --max-time 5 "$url")',
        'gh api "repos/$repo/pulls" >"$file"',
        'state=$(gh pr view "$number" --json state) || exit 1',
        "state=$(gh run view $run --json status)",
    ]:
        with subtests.test(read=read):
            assert _lines(_loop(read)) == [4]


def test_reads_loops_that_wait(subtests: pytest.Subtests) -> None:
    for header in [
        "while true",
        "while ((SECONDS < deadline))",
        'until [ "$state" = done ]',
        "for ((attempt = 1; attempt <= 60; attempt++))",
        "for attempt in 1 2 3",
        "for attempt in {1..60}",
        "while sleep 1",
    ]:
        with subtests.test(header=header):
            assert _lines(_loop('state=$(gh pr view "$number" --json state)', header=header)) == [4]


def test_reports_reads_in_branches_and_functions(subtests: pytest.Subtests) -> None:
    read = 'state=$(gh pr view "$number" --json state)'
    wait = _loop(read)
    for source, expected in [
        (_loop(f"if ready; then\n:\nelse\n{read}\nfi"), [7]),
        (_loop(f"case $kind in\npull) {read} ;;\nesac"), [5]),
        (f"wait_for_pull() {{\n{wait}\n}}\nwait_for_pull", [5]),
        (f"if deploys; then\n{wait}\nfi", [5]),
        ('while [ "$state" = pending ]; do\nsleep 1\nstate=$(gh api repos/a)\ndone', [5]),
        (f"main() {{\nset -e\n{wait}\n}}\nmain", [6]),
        (f"for number in $numbers; do\n{wait}\ndone", [5]),
        (_loop('names=$(list)\nstate=$(gh api repos/a | jq --arg names "$names" .)'), [5]),
        (f"read_state() {{\n  gh run view --json status\n}}\n{_loop('state=$(read_state)')}", [7]),
        (
            (
                f"read_state() {{\n  body=$(gh api repos/a) || return\n  jq .state <<<$body\n}}\n"
                f"wait_for() {{\n{_loop('state=$(read_state) || return')}\n}}\nwait_for || exit 1"
            ),
            [9],
        ),
    ]:
        with subtests.test(source=source):
            assert _lines(source) == expected


def test_accepts_a_handled_read(subtests: pytest.Subtests) -> None:
    for read in [
        "state=$(gh api repos/a) || state=unknown",
        "state=$(gh api repos/a || true)",
        "state=$(gh api repos/a) || { sleep 5; continue; }",
        'state=$(gh api repos/a) || { echo "no access" >&2; exit 1; }',
        "state=$(gh api repos/a) || continue",
        "gh api repos/a || exit 0",
        "gh api repos/a || return 2",
        'if [ "$state" = failed ]; then\ngh run view 1 --log-failed\nexit 1\nfi',
        'case "$state" in failed) gh run view 1 --log-failed; exit 1 ;; esac',
        "if state=$(gh api repos/a); then break; fi",
        '[ "$(gh api repos/a)" = done ] && state=done',
        "! gh api repos/a",
        "gh api repos/a &",
        "local state=$(gh api repos/a)",
        "state=$(curl -fsS --retry 3 https://example.test/state)",
    ]:
        with subtests.test(read=read):
            assert _lines(_loop(read)) == []


def test_accepts_other_commands(subtests: pytest.Subtests) -> None:
    for read in [
        "gh api -X POST repos/a/issues/1/comments",
        "gh api repos/a/issues/1/comments -f body=done",
        "gh api graphql -f query='mutation { addStar }'",
        "gh issue close 1",
        "gh auth status",
        "gh pr checks 1",
        "gcloud compute ssh vm -- systemctl list",
        "curl -fsS -d '{}' https://example.test/start",
        "curl -fsS -XPOST https://example.test/start",
        "curl -fsS --data-binary @body https://example.test/start",
        'curl "${options[@]}" https://example.test/state',
        "kubectl delete pod web-0",
        "kubectl exec web-0 -- get state",
        "gcloud run deploy web",
        "gcloud auth list",
        "state=$(read_remote)",
        "state=$(cat state.txt)",
    ]:
        with subtests.test(read=read):
            assert _lines(_loop(read)) == []


def test_accepts_loops_that_do_not_wait(subtests: pytest.Subtests) -> None:
    for source in [
        "for id in $ids; do\ntitle=$(gh api repos/a)\nsleep 1\ndone",
        "while read -r id; do\ntitle=$(gh api repos/a)\nsleep 1\ndone < ids",
        'for page in 1 2 3; do\nbody=$(gh api "repos/a?page=$page")\nsleep 1\ndone',
        'while true; do\nbody=$(gh api "repos/a?page=$page")\npage=$((page + 1))\nsleep 1\ndone',
        "for _ in 1 2 3; do\nbody=$(gh api repos/a)\nbreak\ndone",
        "for _ in {1..5}; do\ncurl -fsS https://example.test/health\nsleep 1\ndone",
        "for _ in {1..5}; do\ncurl -fsS https://example.test/health || exit 1\nsleep 1\ndone",
        'for _ in {1..5}; do\ncode=$(curl -fsS https://example.test/health)\nif [ "$code" != ok ]; then exit 1; fi\nsleep 1\ndone',
        "for _ in {1..5}; do\ncurl -fsS https://example.test/health\nfor tool in a b; do ready && break; done\nsleep 1\ndone",
        'while (($#)); do\ngh api "repos/$1"\nshift\nsleep 1\n[ "$1" != end ] || break\ndone',
        'while true; do\nprintf -v url "repos/%s" "$n"\ngh api "$url" || break\ngh api "$url"\nsleep 1\ndone',
        "for _ in 1 2 3; do\nbody=$(gh api repos/a)\nuntil ready; do sleep 1; done\nbreak\ndone",
        'state=$(gh api repos/a)\nwhile [ -z "$state" ]; do sleep 1; done',
    ]:
        with subtests.test(source=source):
            assert _lines(source) == []


def test_needs_errexit_at_the_read(subtests: pytest.Subtests) -> None:
    wait = _loop("state=$(gh api repos/a)")
    for options, source, expected in [
        ("set -e", wait, [4]),
        ("set -o errexit", wait, [4]),
        ("set -eux; set +x", wait, [4]),
        ("set -u", wait, []),
        ("set -e; set +e", wait, []),
        ("set -e", _loop("state=$(gh api repos/a | jq .)"), []),
        ("set -e", f"wait_for() {{\n{wait}\n}}\nif wait_for; then exit; fi", []),
        ("set -e", f"wait_for() {{\n{wait}\n}}\nmain() {{ wait_for; }}\nmain || exit 1", []),
        ("set -e", f"wait_for() {{\n{wait}\n}}\nresult=$(wait_for)", []),
        ("set -e", f"{{\n{wait}\n}} || exit 1", []),
        ("set -e", f"! {wait}", []),
        ("set -- -e", wait, []),
        ("set -u", f"main() {{\nset -e\n{wait}\n}}\nmain || exit 1", []),
        ("set -e", f"git fetch origin main\nmain() {{\n{wait}\n}}\nmain", [6]),
        ("set -e", f"wait_for() {{\n{wait}\n}}\nwarn_only wait_for", []),
        ("set -e", f"wait_for() {{\n{wait}\n}}\nexport -f wait_for; bash -c 'wait_for 1'", []),
        ("set -e", f'gh() {{ command gh "$@" || true; }}\n{wait}', []),
        ("set -e", f"{_loop('gh api repos/a')}\ngh() {{ true; }}", []),
        ("wait_for() {\n" + wait + "\n}\nset -e", "wait_for", [4]),
        ("set -e", f"read_state() {{\n  body=$(gh api repos/a)\n  echo ok\n}}\n{_loop('state=$(read_state)')}", []),
        ("set -e", f"read_state() {{\n  sleep 1\n  gh api repos/a\n}}\n{_loop('state=$(read_state)')}", []),
    ]:
        with subtests.test(options=options, source=source):
            assert _lines(source, options=options) == expected


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        pytest.param("- run: |", [7], id="default-shell"),
        pytest.param("- shell: bash\n  run: |", [8], id="explicit-bash"),
        pytest.param("- shell: bash {0}\n  run: |", [], id="no-errexit"),
        pytest.param("- shell: python\n  run: |", [], id="python"),
    ],
)
def test_reads_workflow_steps(header: str, expected: list[int]) -> None:
    loop = "for _ in 1 2 3; do\n  state=$(gh api repos/${{ github.repository }})\n  [ -z $state ] || break\n  sleep 5\ndone\n"
    step = f"{header}\n{textwrap.indent(loop, '    ')}"
    source = f"jobs:\n  wait:\n    runs-on: ubuntu-latest\n    steps:\n{textwrap.indent(step, '      ')}"
    assert _reported(".github/workflows/release.yml", source) == expected


def test_ignores_other_files() -> None:
    assert _reported("notes.md", f"set -e\n{_loop('state=$(gh api repos/a)')}") == []


def test_reads_errexit_from_the_first_line() -> None:
    source = f"#!/bin/sh -e\n{_loop('state=$(gh api repos/a)')}\n"
    assert _reported("wait.sh", source) == [3]
