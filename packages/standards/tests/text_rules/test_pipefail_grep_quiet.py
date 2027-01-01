from pathlib import Path
import textwrap

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting.text_rules.pipefail_grep_quiet import PipefailGrepQuiet
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


_WORKFLOW = Path(".github/workflows/release.yml")


def _lines(source: str, *, options: str = "set -euo pipefail") -> list[int]:
    script = f"#!/usr/bin/env bash\n{options}\n{source}\n"
    return [finding.line for finding in PipefailGrepQuiet().check(Path("check.sh"), script)]


def test_documented_examples() -> None:
    rule = selected(RuleSelector.parse("text:pipefail-grep-quiet"))
    verify_examples(rule.spec.examples, rule.analyze)


def test_reports_a_listing_piped_into_quiet_grep(subtests: pytest.Subtests) -> None:
    for source in [
        'if git rev-list --first-parent origin/main | grep -qx "$sha"; then echo found; fi',
        "git ls-files | grep -Eq '^docs/' || exit 1",
        "! git log --format=%s | grep --quiet wip",
        "sudo ss -H -lun | grep -q ':5060 ' && echo listening",
        "systemctl list-units --type=service --all | grep -q redis",
        "systemctl list-units -t service | grep -q redis",
        "lsmod | grep -iq wireguard",
        "ps aux | grep -q worker",
        "dpkg -l | grep -q nginx",
        "find . -name '*.map' | sort | grep -q vendor",
        "git diff --name-only main | grep -v '^docs/' | grep -Fxq Makefile",
        'git -C "$repo" --no-pager ls-files | grep -q docs',
        "git -c core.quotePath=off ls-files | sort -n | grep -q docs",
        "git log -p | grep -q password",
        "git ls-tree -r --name-only HEAD | grep -q docs",
        "journalctl -p err -u worker | grep -q refused",
        "netstat -a -n | grep -q ':5060 '",
        "ss -l -t -n | grep -q ':5060 '",
        "systemctl --no-pager list-units | grep -q redis",
        "rpm -qa --qf '%{NAME}' | grep -q redis",
        "git ls-files | grep -e docs -q",
    ]:
        with subtests.test(source=source):
            assert _lines(source) == [3]


def test_reports_a_variable_that_holds_a_listing(subtests: pytest.Subtests) -> None:
    for source in [
        'changed=$(git diff --name-only "$base" "$head")\nprintf \'%s\\n\' "$changed" | grep -Eq \'^src/\'',
        'files=$(git ls-files)\necho "${files:-}" | grep -q docs',
        'files=""\nfiles=$(git ls-files) || files=""\necho "$files" | grep -q docs',
        'units="$(systemctl list-units --all || true)"\necho "$units" | grep -q redis',
        'changed=$(git diff --name-only main)\ncode=$(echo "$changed" | grep -v docs || true)\necho "$code" | grep -q src',
        'changed=$(git diff --name-only main)\nmatches() {\n  printf \'%s\\n\' "$changed" | grep -q "$1"\n}',
    ]:
        with subtests.test(source=source):
            assert len(_lines(source)) == 1


def test_accepts_complete_or_short_input(subtests: pytest.Subtests) -> None:
    for source in [
        'commits=$(git rev-list origin/main)\ngrep -qx "$sha" <<<"$commits"',
        "git ls-files | grep '^docs/'",
        "git ls-files | grep -c '^docs/'",
        "git ls-files | grep -eq",
        "git log -1 --format=%B | grep -q Release",
        "git log -n 1 --format=%B | grep -q Release",
        "git rev-list --count HEAD | grep -qx 0",
        "find dist -name '*.map' -print -quit | grep -q .",
        'ps -p "$pid" -o comm= | grep -q worker',
        "systemctl list-unit-files redis.service | grep -q redis",
        'systemctl list-units --all "$unit" | grep -q loaded',
        "ss -ltn 'sport = :8080' | grep -q LISTEN",
        "journalctl -u worker -n 20 | grep -q ready",
        "git ls-files | wc -l | grep -qx 0",
        'find "$directory" -maxdepth 0 -empty | grep -q .',
        'find "$file" -mmin +60 | grep -q .',
        'ps -fp "$pid" | grep -q worker',
        'ps -o comm= "$pid" | grep -q worker',
        'git ls-tree HEAD "$path" | grep -q "^160000"',
        'git ls-files --error-unmatch "$file" | grep -q .',
        "git diff --name-only HEAD -- package.json | grep -q .",
        'git ls-files -- "$file" | grep -q .',
        'git for-each-ref "refs/tags/$tag" | grep -q .',
        'git log -n"$count" --format=%s | grep -q wip',
        'git log -"$count" --format=%s | grep -q wip',
        "git ls-files -z | grep -zqx docs",
        "git ls-files | grep -- -q",
        "git ls-files | grep -e -q",
        "git ls-files | sed 1q | grep -q docs",
        "git ls-files | grep --max-count 1 docs | grep -q docs",
        "journalctl -fu worker | grep -q ready",
        'files=$(git ls-files)\nfor files in a b; do echo "$files" | grep -q a; done',
        'files=$(git ls-files)\nread -r files\necho "$files" | grep -q a',
        'files=$(git ls-files)\necho "${files%%/*}" | grep -q a',
        "git ls-files | grep -c docs | grep -qx 0",
        "git ls-files | sed -n 1p | grep -q docs",
        "printf '%s' \"$sha\" | grep -Eq '^[0-9a-f]{40}$'",
        'files=$(git ls-files)\necho "${#files}" | grep -q 0',
        'state=$(git ls-files)\nstate=ready\necho "$state" | grep -q ready',
        "curl -fsS https://example.test/health | grep -q ok",
        'printf "%s" "git ls-files | grep -q docs"',
    ]:
        with subtests.test(source=source):
            assert _lines(source) == []


def test_needs_pipefail_to_be_on(subtests: pytest.Subtests) -> None:
    pipeline = "git ls-files | grep -q docs"
    for options, expected in [
        ("set -o pipefail", [3]),
        ("set -e -o pipefail", [3]),
        ("set -eu", []),
        ("set -euo pipefail; set +o pipefail", []),
        ("(set -o pipefail; true)", []),
        ("set -o pipefail; echo ${PIPESTATUS[0]}", []),
    ]:
        with subtests.test(options=options):
            assert _lines(pipeline, options=options) == expected
    assert _lines(f"{pipeline}\nset -o pipefail", options="set -e") == []


@pytest.mark.parametrize(
    ("step", "expected"),
    [
        pytest.param("- run: |\n    set -euo pipefail\n    git ls-files | grep -q docs\n", [7], id="set-in-the-step"),
        pytest.param("- run: |\n    git ls-files | grep -q docs\n", [], id="default-shell-has-no-pipefail"),
        pytest.param("- shell: bash\n  run: |\n    git ls-files | grep -q docs\n", [7], id="explicit-bash"),
        pytest.param("- shell: bash\n  run: git ls-files | grep -q docs\n", [6], id="one-line"),
        pytest.param("- shell: bash\n  run: |\n    git log ${{ github.sha }} | grep -q docs\n", [7], id="expression"),
        pytest.param("- shell: python\n  run: |\n    print('git log | grep -q docs')\n", [], id="python"),
        pytest.param("- shell: bash +o pipefail {0}\n  run: |\n    git log | grep -q docs\n", [], id="pipefail-off"),
        pytest.param("- run: set -o pipefail; git log | grep -q docs\n", [5], id="set-on-the-same-line"),
        pytest.param("- shell: bash\n  run: |\n    if git ls-files | grep -q docs\n", [], id="syntax-error"),
    ],
)
def test_reads_workflow_steps(step: str, expected: list[int]) -> None:
    source = f"jobs:\n  check:\n    runs-on: ubuntu-latest\n    steps:\n{textwrap.indent(step, '      ')}"
    assert [finding.line for finding in PipefailGrepQuiet().check(_WORKFLOW, source)] == expected


def test_ignores_other_files() -> None:
    source = "set -o pipefail\ngit ls-files | grep -q docs\n"
    assert PipefailGrepQuiet().check(Path("notes.md"), source) == []
