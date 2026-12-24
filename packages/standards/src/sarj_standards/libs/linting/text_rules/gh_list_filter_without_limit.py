import re
from typing import TYPE_CHECKING, final, override

from sarj_standards.libs.linting.shell_ast import may_carry_options, parse_shell, shell_nodes
from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from pydantic import JsonValue


_BOUNDED = re.compile(r"--(?:limit|head|search)(?:=|$)|-[LHS]")
_FILTER_OPTION = re.compile(r"(?:--jq|-q)(?:=|$)")
_SELECT = re.compile(r"\bselect\s*\(")
_EXAMPLE_PATH = "close-stale-sync.sh"
_EXAMPLE = """#!/usr/bin/env bash
set -euo pipefail
stale=$(gh pr list --state open --base dev --json number,headRefName \\
  --jq '.[] | select(.headRefName | startswith("automation/sync-")) | .number')
for number in $stale; do gh pr close "$number"; done
"""


@final
class GhListFilterWithoutLimit(Rule):
    id = "gh-list-filter-without-limit"
    documentation = RuleMeta(
        code="SARJ333",
        default_level=DefaultLevel.WARNING,
        summary="Set a limit on a GitHub list that is filtered afterwards.",
        rationale=(
            "gh pr list and gh issue list return the newest 30 items unless --limit is set. A select() in --jq runs on "
            "those 30, so in a busy repository the item it looks for is missing and the script goes on as if none existed."
        ),
        remediation="Filter on the server with --head or --search, or add a --limit above the number of open items.",
        category=RuleCategory.CORRECTNESS,
        languages=frozenset({Language.SHELL}),
        file_patterns=("**/*.sh", "**/*.bash"),
        limitations=(
            (
                "Reads only gh pr list and gh issue list calls with literal options and a select() inside --jq. "
                "An option array or unquoted expansion can supply --limit, so those calls abstain."
            ),
            "A separate jq command that filters the saved list is not followed, and an explicit --limit is trusted.",
        ),
        references=("https://cli.github.com/manual/gh_pr_list", "https://cli.github.com/manual/gh_issue_list"),
        examples={
            "filters-newest-thirty": RuleExample(
                title="A stale pull request older than the newest 30 stays open",
                outcome=ExpectedOutcome.MATCH,
                files={_EXAMPLE_PATH: _EXAMPLE},
                focus_path=_EXAMPLE_PATH,
                expected_count=1,
                public=True,
            ),
            "limited-list": RuleExample(
                title="The limit covers every open pull request",
                outcome=ExpectedOutcome.NO_MATCH,
                files={_EXAMPLE_PATH: _EXAMPLE.replace("--state open", "--state open --limit 1000")},
                focus_path=_EXAMPLE_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if path.suffix.casefold() not in {".sh", ".bash"} or "gh " not in source or "select" not in source:
            return []
        return [
            Finding(
                path,
                line,
                self.documentation.code,
                "gh returns only the newest 30 items here and select() filters those, so an older match is missed. "
                "Add --limit, or filter with --head or --search.",
            )
            for node in shell_nodes(dict(parse_shell(source)))
            if (line := _truncated_list_line(node)) is not None
        ]


def _truncated_list_line(node: Mapping[str, JsonValue]) -> int | None:
    match node:
        case {"Type": "CallExpr", "Args": [program, group, action, *options], "Pos": {"Line": int(line)}}:
            command = (_text(program), _text(group), _text(action))
        case _:
            return None
    if command not in {("gh", "pr", "list"), ("gh", "issue", "list")} or any(map(may_carry_options, options)):
        return None
    words = [_text(option) for option in options]
    return line if _selects(words) and not any(map(_BOUNDED.match, words)) else None


def _selects(words: Sequence[str]) -> bool:
    return any(
        _FILTER_OPTION.match(word) is not None and _SELECT.search(f"{word} {following}") is not None
        for word, following in zip(words, (*words[1:], ""), strict=True)
    )


def _text(word: JsonValue) -> str:
    return "".join(
        value
        for node in shell_nodes(word)
        if node.get("Type") in {"Lit", "SglQuoted"} and isinstance(value := node.get("Value"), str)
    )
