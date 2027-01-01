from itertools import pairwise
import re
from types import MappingProxyType
from typing import TYPE_CHECKING, NamedTuple, final, override

from sarj_python_lint.interpreter_argv import UnprovableCommandError, unwrap_command
import yaml

from sarj_standards.libs.linting.devops_programs import ProgramProjectionError, execution_blocks
from sarj_standards.libs.linting.shell_ast import SHELL_SCRIPT_SUFFIXES, ShellSyntaxError, parse_shell, shell_nodes
from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.linting.text_rules._workflow_steps import WorkflowTargetKind, target_kind
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from pydantic import JsonValue


_LISTINGS = frozenset(
    {
        ("dpkg", "--list"),
        ("dpkg", "-l"),
        ("find",),
        ("git", "diff"),
        ("git", "for-each-ref"),
        ("git", "log"),
        ("git", "ls-files"),
        ("git", "ls-tree"),
        ("git", "rev-list"),
        ("journalctl",),
        ("lsmod",),
        ("netstat",),
        ("ps",),
        ("rpm", "-qa"),
        ("ss",),
        ("systemctl", "list-unit-files"),
        ("systemctl", "list-units"),
    }
)
_NEVER = re.compile(r"(?!)")
_BOUNDED = MappingProxyType(
    {
        "find": re.compile(r"-(?:quit|maxdepth)"),
        "git": re.compile(
            r"-(?:[\d$]+|n[\d$]*|-(?:(?:count|error-unmatch|max-count|no-index|no-walk|quiet|shortstat)(?:=.*)?)?)|refs/.*\$.*"
        ),
        "journalctl": re.compile(r"-(?:[a-zA-Z]*[fn]\d*[a-zA-Z]*|-(?:follow|lines)(?:=.*)?)"),
    }
)
_GROWS: MappingProxyType[tuple[str, ...], re.Pattern[str]] = MappingProxyType(
    {
        ("find",): re.compile(r"-(?:i?name|i?path|i?regex|type)"),
        ("git", "ls-tree"): re.compile(r"-[a-z]*r[a-z]*"),
        ("ps",): re.compile(r"-?[a-zA-Z]*[aAe][a-zA-Z]*"),
    }
)
_OPERANDS_NARROW = MappingProxyType(
    {
        "dpkg": frozenset[str](),
        "netstat": frozenset[str](),
        "rpm": frozenset({"--qf", "--queryformat"}),
        "ss": frozenset({"-A", "-f", "--family", "--query"}),
        "systemctl": frozenset({"-t", "--type", "--state"}),
    }
)
_GIT_VALUE_OPTIONS = frozenset({"-C", "-c", "--git-dir", "--work-tree"})
_PRINTERS = frozenset({"echo", "printf"})
_GREPS = frozenset({"egrep", "fgrep", "grep"})
_FILTERS = frozenset({*_GREPS, "cut", "sed", "sort", "tr", "uniq"})
_SHORTENS = MappingProxyType(
    {
        "sed": re.compile(r"-n|.*\dq.*"),
        **dict.fromkeys(_GREPS, re.compile(r"-(?:[a-zA-Z]*[cmq]\d*|-(?:count|max-count|quiet|silent)(?:=.*)?)")),
    }
)
_GREP_CLUSTER = re.compile(r"-([^-ABCDdefm]*)([ABCDdefm]?)(.*)")
_REBINDERS = frozenset({"mapfile", "read", "readarray"})
_PARTIAL_EXPANSIONS = frozenset({"Excl", "Index", "Length", "Repl", "Slice", "Width"})
_PIPEFAIL_FLAGS = re.compile(r"([+-])[a-zA-Z]*o")
_PIPEFAIL_SHELL = re.compile(r"(?:(?:/usr)?/bin/)?bash(?:\s(?:.*\s)?-[a-zA-Z]*o\s+pipefail\b.*)?")
_EXPRESSION = re.compile(r"\$\{\{.*?\}\}", re.DOTALL)
_NOT_NEWLINE = re.compile(r"[^\n]")
_EXAMPLE_PATH = "check-release.sh"
_EXAMPLE = """#!/usr/bin/env bash
set -euo pipefail
if ! git rev-list origin/main | grep -qx "$RELEASE_SHA"; then
  echo "the release is not on main" >&2
  exit 1
fi
"""
_FIXED_EXAMPLE = """#!/usr/bin/env bash
set -euo pipefail
commits=$(git rev-list origin/main)
if ! grep -qx "$RELEASE_SHA" <<<"$commits"; then
  echo "the release is not on main" >&2
  exit 1
fi
"""


class _Stage(NamedTuple):
    words: tuple[str, ...]
    names: frozenset[str]


@final
class PipefailGrepQuiet(Rule):
    id = "pipefail-grep-quiet"
    documentation = RuleMeta(
        code="SARJ346",
        default_level=DefaultLevel.WARNING,
        summary="Do not pipe a long listing into grep -q while pipefail is on.",
        rationale=(
            "grep -q exits at the first match and closes the pipe. A command that is still writing then dies of "
            "SIGPIPE, and pipefail makes the whole pipeline fail, so the script reads a match as no match. "
            "It works while the listing is short and starts to fail as it grows."
        ),
        remediation=(
            'Read the listing into a variable first, then search that: `listing=$(command)` and `grep -q PATTERN <<<"$listing"`. '
            "With errexit on, a failure of the command itself then stops the script too."
        ),
        category=RuleCategory.CORRECTNESS,
        languages=frozenset({Language.SHELL}),
        file_patterns=("**/*.sh", "**/*.bash", ".github/workflows/*.yml", ".github/workflows/*.yaml"),
        limitations=(
            (
                "Knows git history and file listings, find, journalctl, ps, ss, netstat, lsmod, dpkg -l, rpm -qa and "
                "systemctl list-units or list-unit-files, and variables that hold their output. A call limited to "
                "a count, a process, a named unit or a git path after -- abstains, and so does any other producer. A grep that "
                "reads NUL-separated input abstains because a variable cannot hold it."
            ),
            (
                "pipefail must be turned on by a top-level set above the pipeline, or by the shell of a workflow step. "
                "A file that turns it off anywhere, or reads PIPESTATUS, abstains. Sourced files are not followed."
            ),
            (
                "Other readers that stop early, such as head, are not reported. Composite actions are not read. "
                "An empty listing in a here-string is one blank line, which matters for grep -v and for patterns "
                "that match an empty line."
            ),
        ),
        references=("https://www.gnu.org/software/bash/manual/html_node/Pipelines.html",),
        examples={
            "piped-listing": RuleExample(
                title="A commit that is on the branch is reported as missing",
                outcome=ExpectedOutcome.MATCH,
                files={_EXAMPLE_PATH: _EXAMPLE},
                focus_path=_EXAMPLE_PATH,
                expected_count=1,
                public=True,
            ),
            "captured-listing": RuleExample(
                title="The listing is complete before grep reads it",
                outcome=ExpectedOutcome.NO_MATCH,
                files={_EXAMPLE_PATH: _FIXED_EXAMPLE},
                focus_path=_EXAMPLE_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if "grep" not in source or "|" not in source:
            return []
        return [
            Finding(
                path,
                line,
                self.documentation.code,
                "grep -q stops at the first match, so a longer listing dies of SIGPIPE and pipefail turns the match "
                'into a failure. Read the listing into a variable, then use grep -q PATTERN <<<"$listing".',
            )
            for line in _lines(path, source)
        ]


def _lines(path: Path, source: str) -> Iterator[int]:
    if path.suffix.casefold() in SHELL_SCRIPT_SUFFIXES:
        if "pipefail" in source:
            yield from _piped_listings(source, pipefail=False)
    elif target_kind(path) is WorkflowTargetKind.WORKFLOW:
        yield from _workflow_lines(source)


def _workflow_lines(source: str) -> Iterator[int]:
    try:
        blocks = execution_blocks(".github/workflows/workflow.yml", source)
    except ProgramProjectionError, yaml.YAMLError:
        return
    for block in blocks:
        if "grep" not in block.source or not _PIPEFAIL_SHELL.fullmatch(block.runtime_shell or ""):
            continue
        script = _EXPRESSION.sub(lambda match: _NOT_NEWLINE.sub("x", match[0]), block.source)
        explicit_shell_adds_pipefail = block.interpreter != "shell"
        try:
            lines = list(_piped_listings(script, pipefail=explicit_shell_adds_pipefail))
        except ShellSyntaxError:
            continue
        if block.literal is not None:
            yield from (block.literal.line + line - 1 for line in lines)
        elif lines:
            yield block.line


def _piped_listings(source: str, *, pipefail: bool) -> Iterator[int]:
    if "PIPESTATUS" in source:
        return
    tree = parse_shell(source)
    nodes = list(shell_nodes(dict(tree)))
    if any(_pipefail_setting(node) is False for node in nodes):
        return
    enabled_line = 0 if pipefail else _pipefail_line(tree)
    if enabled_line is None:
        return
    listings = _listing_names(nodes)
    for node in nodes:
        match node:
            case {"Type": "BinaryCmd", "Op": "|", "X": producer, "Y": {"Cmd": dict() as reader}} if (
                (line := _quiet_grep_line(reader)) is not None
                and line >= enabled_line
                and _is_listing(producer, listings)
            ):
                yield line
            case _:
                continue


def _pipefail_line(tree: Mapping[str, JsonValue]) -> int | None:
    match tree:
        case {"Stmts": list() as statements}:
            for statement in statements:
                match statement:
                    case {"Cmd": {"Pos": {"Line": int(line)}} as command} if _pipefail_setting(command):
                        return line
                    case _:
                        continue
        case _:
            pass
    return None


def _pipefail_setting(command: Mapping[str, JsonValue]) -> bool | None:
    words = _stage(command).words
    if words[:1] != ("set",):
        return None
    for flag, name in pairwise(words[1:]):
        if name == "pipefail" and (match := _PIPEFAIL_FLAGS.fullmatch(flag)):
            return match[1] == "-"
    return None


def _quiet_grep_line(command: Mapping[str, JsonValue]) -> int | None:
    words = _stage(command).words
    match command:
        case {"Pos": {"Line": int(line)}} if words[:1] and words[0] in _GREPS:
            flags = frozenset(_grep_flags(words[1:]))
            return line if "q" in flags and "z" not in flags else None
        case _:
            return None


def _grep_flags(arguments: tuple[str, ...]) -> Iterator[str]:
    remaining = iter(arguments)
    for word in remaining:
        if word == "--":
            break
        if word in {"--quiet", "--silent"}:
            yield "q"
        elif word == "--null-data":
            yield "z"
        elif cluster := _GREP_CLUSTER.fullmatch(word):
            yield from cluster[1]
            if cluster[2] and not cluster[3]:
                next(remaining, None)


def _listing_names(nodes: Sequence[Mapping[str, JsonValue]]) -> frozenset[str]:
    values: dict[str, list[JsonValue]] = {}
    for node in nodes:
        match node:
            case {"Name": {"Value": str(name)}, "Value": {"Parts": list()} as value} if _text_with_placeholders(value):
                values.setdefault(name, []).append(value)
            case _:
                continue
    for name in {name for node in nodes for name in _rebound_names(node)}:
        values.pop(name, None)
    return _names_of_listings(values, frozenset())


def _names_of_listings(values: Mapping[str, Sequence[JsonValue]], known: frozenset[str]) -> frozenset[str]:
    names = frozenset(
        name for name, assigned in values.items() if all(_substitutes_listing(value, known) for value in assigned)
    )
    return names if names == known else _names_of_listings(values, names)


def _rebound_names(node: Mapping[str, JsonValue]) -> Iterator[str]:
    match node:
        case {"Type": "WordIter", "Name": {"Value": str(name)}}:
            yield name
        case {"Type": "CallExpr"}:
            words = _stage(node).words
            if not _REBINDERS.isdisjoint(words[:1]):
                yield from words[1:]
        case _:
            return


def _substitutes_listing(word: JsonValue, listings: frozenset[str]) -> bool:
    match word:
        case {"Parts": [{"Type": "DblQuoted", "Parts": list()} as quoted]}:
            return _substitutes_listing(quoted, listings)
        case {"Parts": [{"Type": "CmdSubst", "Stmts": [statement]}]}:
            return _is_listing(statement, listings)
        case _:
            return False


def _is_listing(statement: JsonValue, listings: frozenset[str]) -> bool:
    match statement:
        case {"Cmd": {"Type": "BinaryCmd", "Op": "||", "X": producer}}:
            return _is_listing(producer, listings)
        case {"Cmd": {"Type": "BinaryCmd", "Op": "|", "X": producer, "Y": {"Cmd": dict() as filtered}}}:
            words = _stage(filtered).words
            return (
                bool(words)
                and words[0] in _FILTERS
                and not any(map(_SHORTENS.get(words[0], _NEVER).fullmatch, words[1:]))
                and _is_listing(producer, listings)
            )
        case {"Cmd": dict() as command}:
            stage = _stage(command)
            if stage.words[:1] and stage.words[0] in _PRINTERS:
                return not listings.isdisjoint(stage.names)
            return _lists_without_bound(stage.words)
        case _:
            return False


def _lists_without_bound(words: tuple[str, ...]) -> bool:
    command = _without_global_options(words)
    listing = next((command[:size] for size in (1, 2) if command[:size] in _LISTINGS), None)
    if listing is None:
        return False
    options = command[len(listing) :]
    if any(map(_BOUNDED.get(listing[0], _NEVER).fullmatch, options)):
        return False
    if (grows := _GROWS.get(listing)) is not None:
        return any(map(grows.fullmatch, options[:1] if listing == ("ps",) else options))
    value_options = _OPERANDS_NARROW.get(listing[0])
    return value_options is None or all(
        word.startswith("-") or previous in value_options for previous, word in pairwise(("", *options))
    )


def _without_global_options(words: tuple[str, ...]) -> tuple[str, ...]:
    match words:
        case ("git", option, _, *rest) if option in _GIT_VALUE_OPTIONS:
            return _without_global_options(("git", *rest))
        case ("git" | "systemctl" as name, option, *rest) if option.startswith("-"):
            return _without_global_options((name, *rest))
        case _:
            return words


def _stage(command: Mapping[str, JsonValue]) -> _Stage:
    match command:
        case {"Type": "CallExpr", "Args": list() as arguments}:
            words = [_text_with_placeholders(argument) for argument in arguments]
        case _:
            return _Stage((), frozenset())
    names = frozenset(name for argument in arguments for name in _read_names(argument))
    try:
        return _Stage(tuple(unwrap_command(words)), names)
    except UnprovableCommandError:
        return _Stage((), names)


def _text_with_placeholders(word: JsonValue) -> str:
    match word:
        case {"Parts": list() as parts}:
            return "".join(map(_part, parts))
        case _:
            return "$"


def _part(part: JsonValue) -> str:
    match part:
        case {"Type": "Lit" | "SglQuoted", "Value": str(value)}:
            return value
        case {"Type": "DblQuoted", "Parts": list()}:
            return _text_with_placeholders(part)
        case {"Type": "DblQuoted" | "SglQuoted"}:
            return ""
        case _:
            return "$"


def _read_names(word: JsonValue) -> Iterator[str]:
    for node in shell_nodes(word):
        match node:
            case {"Type": "ParamExp", "Param": {"Value": str(name)}} if _expands_whole_value(node):
                yield name
            case _:
                continue


def _expands_whole_value(expansion: Mapping[str, JsonValue]) -> bool:
    match expansion:
        case {"Exp": {"Op": str(operator)}}:
            return operator in {":-", "-", ":?", "?"}
        case _:
            return _PARTIAL_EXPANSIONS.isdisjoint(expansion)
