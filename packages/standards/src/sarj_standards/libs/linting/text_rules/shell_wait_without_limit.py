from pathlib import PurePosixPath
import re
from typing import TYPE_CHECKING, final, override

from sarj_standards.libs.linting.shell_ast import (
    SHELL_SCRIPT_SUFFIXES,
    command_words,
    parse_shell,
    read_names,
    shell_nodes,
)
from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from pathlib import Path

    from pydantic import JsonValue


_PROBES = frozenset(
    {
        "aws",
        "curl",
        "docker",
        "docker-compose",
        "gcloud",
        "gh",
        "grpcurl",
        "kubectl",
        "mysql",
        "nc",
        "ping",
        "podman",
        "psql",
        "wget",
    }
)
_PROBES_INSIDE_A_COMMAND = frozenset({"mysqladmin", "pg_isready", "redis-cli"})
_LOOP = re.compile(r"\b(?:until|while)\b")
_PROBE_NAME = re.compile(rf"(?<![\w-])(?:{'|'.join(sorted(_PROBES | _PROBES_INSIDE_A_COMMAND))})(?![\w-])")
_MENTIONS = frozenset({"command", "echo", "grep", "hash", "pgrep", "type", "which"})
_IDLE = frozenset({":", "date", "echo", "printf", "sleep", "true"})
_LIMITS = frozenset({"break", "date", "exit", "kill", "return"})
_CLOCKS = frozenset({"EPOCHREALTIME", "EPOCHSECONDS", "SECONDS"})
_ASSIGNING = frozenset({"=", "+=", "-=", "++", "--"})
_TESTS = frozenset({"[", "test"})
_READY = frozenset({"=", "==", "=~", "-n", "-gt", "-ge"})
_NOT_READY = frozenset({"!=", "-z", "-lt"})
_EXAMPLE_PATH = "start-database.sh"
_EXAMPLE = """#!/usr/bin/env bash
set -euo pipefail
docker compose up -d db
until docker compose exec -T db pg_isready -U app >/dev/null 2>&1; do
  sleep 1
done
"""
_FIXED_EXAMPLE = """#!/usr/bin/env bash
set -euo pipefail
docker compose up -d db
tries=0
until docker compose exec -T db pg_isready -U app >/dev/null 2>&1; do
  tries=$((tries + 1))
  if [ "$tries" -ge 60 ]; then
    echo "db is not ready after 60 attempts" >&2
    docker compose logs --tail 20 db >&2
    exit 1
  fi
  sleep 1
done
"""


@final
class ShellWaitWithoutLimit(Rule):
    id = "shell-wait-without-limit"
    documentation = RuleMeta(
        code="SARJ366",
        default_level=DefaultLevel.WARNING,
        summary="Stop waiting for a service after a set time.",
        rationale=(
            "A loop that only sleeps until a command succeeds never ends when that command keeps failing, for example "
            "because the service crashed or was never started. A local command then hangs, and a CI job runs until "
            "its own limit without saying what was missing."
        ),
        remediation=(
            'Count the attempts in the loop, as in `tries=$((tries + 1)); [ "$tries" -lt 60 ] || exit 1`, and print '
            "what was not ready. In Bash, a deadline on SECONDS works too; sh has no SECONDS. Keep a timeout on the "
            "command itself as well if it can hang. For a Compose service with a health check, "
            "docker compose up --wait --wait-timeout 60 replaces the loop."
        ),
        category=RuleCategory.CORRECTNESS,
        languages=frozenset({Language.SHELL}),
        file_patterns=("**/*.sh", "**/*.bash"),
        limitations=(
            (
                "Reads while and until loops whose body only sleeps and prints, and whose condition runs a known "
                "command such as curl, pg_isready, docker, kubectl or psql, directly, in a pipeline or inside one test "
                "that an empty answer does not pass. A command behind a function, a group or a here-string abstains. "
                "So does a loop in the background, also through functions of the same file."
            ),
            (
                "A limit outside the loop, such as timeout around the script, the deadline of a Job or the timeout of "
                "a CI step, is not seen. Loops inside strings and workflow run blocks are not read."
            ),
        ),
        references=(
            "https://docs.docker.com/reference/cli/docker/compose/up/",
            "https://www.gnu.org/software/bash/manual/html_node/Looping-Constructs.html",
        ),
        examples={
            "waits-forever": RuleExample(
                title="A database that failed to start is awaited forever",
                outcome=ExpectedOutcome.MATCH,
                files={_EXAMPLE_PATH: _EXAMPLE},
                focus_path=_EXAMPLE_PATH,
                expected_count=1,
                public=True,
            ),
            "gives-up-with-a-reason": RuleExample(
                title="The wait ends after 60 attempts and shows the reason",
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
        if (
            path.suffix.casefold() not in SHELL_SCRIPT_SUFFIXES
            or "sleep" not in source
            or _LOOP.search(source) is None
            or _PROBE_NAME.search(source) is None
        ):
            return []
        tree = dict(parse_shell(source))
        return [
            Finding(
                path,
                line,
                self.documentation.code,
                "This loop never ends if the command keeps failing. Count the attempts or check a deadline, then say "
                "what was not ready and exit 1.",
            )
            for line in _endless_waits(tree, background=_background_functions(tree))
        ]


def _background_functions(tree: JsonValue) -> frozenset[str]:
    functions: dict[str, JsonValue] = {}
    started: list[JsonValue] = []
    for node in shell_nodes(tree):
        match node:
            case {"Type": "FuncDecl", "Name": {"Value": str(name)}, "Body": body}:
                functions[name] = body
            case {"Background": True, "Cmd": command}:
                started.append(command)
            case _:
                continue
    reached: set[str] = set()
    while started:
        called = _called_functions(started.pop(), functions) - reached
        reached |= called
        started.extend(functions[name] for name in called)
    return frozenset(reached)


def _called_functions(value: JsonValue, functions: Mapping[str, JsonValue]) -> set[str]:
    return {
        name
        for node in shell_nodes(value)
        if (words := command_words(node)) and words[0] in functions
        for name in words
        if name in functions
    }


def _endless_waits(value: JsonValue, *, background: frozenset[str]) -> Iterator[int]:
    match value:
        case {"Background": True}:
            return
        case {"Type": "FuncDecl", "Name": {"Value": str(name)}} if name in background:
            return
        case {"Type": "WhileClause", "Pos": {"Line": int(line)}, "Cond": [condition], "Do": list() as body} if (
            all(map(_idles, body)) and _sleeps(body) and _awaits_probe(condition, until=value.get("Until") is True)
        ):
            yield line
        case dict():
            for child in value.values():
                yield from _endless_waits(child, background=background)
        case list():
            for child in value:
                yield from _endless_waits(child, background=background)
        case _:
            return


def _idles(statement: JsonValue) -> bool:
    match statement:
        case {"Background": True}:
            return False
        case {"Cmd": {"Type": "CallExpr"} as command} if not command.get("Assigns"):
            return not _IDLE.isdisjoint(command_words(command)[:1]) and not _counts(statement)
        case _:
            return False


def _counts(value: JsonValue) -> bool:
    return any(
        node.get("Type") in {"BinaryArithm", "UnaryArithm"} and node.get("Op") in _ASSIGNING
        for node in shell_nodes(value)
    )


def _sleeps(body: JsonValue) -> bool:
    return any(command_words(node)[:1] == ("sleep",) for node in shell_nodes(body))


def _awaits_probe(condition: JsonValue, *, until: bool) -> bool:
    return not _has_limit(condition) and _passes_when_ready(condition, success=until)


def _has_limit(value: JsonValue) -> bool:
    return (
        _counts(value)
        or not _CLOCKS.isdisjoint(read_names(value))
        or any(
            node.get("Type") in {"ArithmCmd", "LetClause"} or not _LIMITS.isdisjoint(command_words(node)[:1])
            for node in shell_nodes(value)
        )
    )


def _passes_when_ready(statement: JsonValue, *, success: bool) -> bool:
    match statement:
        case {"Negated": True, **rest}:
            return _passes_when_ready({**rest, "Negated": False}, success=not success)
        case {"Cmd": {"Type": "BinaryCmd", "Op": "&&", "X": left, "Y": right}}:
            return success and any(_passes_when_ready(side, success=True) for side in (left, right))
        case {"Cmd": {"Type": "BinaryCmd", "Op": "|", "X": left, "Y": right}}:
            return any(_passes_when_ready(side, success=success) for side in (left, right))
        case {"Cmd": {"Type": "TestClause", "X": {"Op": str(operator)}} as command}:
            return operator in (_READY if success else _NOT_READY) and _captures_probe(command)
        case {"Cmd": {"Type": "CallExpr"} as command} if not _TESTS.isdisjoint((words := command_words(command))[:1]):
            operators = (_READY | _NOT_READY).intersection(words)
            return (
                len(operators) == 1
                and operators <= (_READY if success else _NOT_READY)
                and "-a" not in words
                and "-o" not in words
                and _captures_probe(command)
            )
        case {"Cmd": {"Type": "CallExpr"} as command}:
            return success and _is_probe(command)
        case _:
            return False


def _captures_probe(command: Mapping[str, JsonValue]) -> bool:
    return any(
        _is_probe(inner)
        for node in shell_nodes(dict(command))
        if node.get("Type") == "CmdSubst"
        for inner in shell_nodes(node.get("Stmts"))
    )


def _is_probe(command: Mapping[str, JsonValue]) -> bool:
    names = tuple(PurePosixPath(word).name for word in command_words(command))
    return _MENTIONS.isdisjoint(names[:1]) and (
        not _PROBES.isdisjoint(names[:1]) or not _PROBES_INSIDE_A_COMMAND.isdisjoint(names)
    )
