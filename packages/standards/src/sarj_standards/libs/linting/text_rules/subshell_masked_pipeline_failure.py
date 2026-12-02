from __future__ import annotations

from pathlib import PurePosixPath
import re
from typing import TYPE_CHECKING, final, override

from sarj_standards.libs.linting.shell_ast import parse_shell
from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.rules import DefaultLevel, ExampleFile, ExpectedOutcome, Language, RuleCategory, RuleExample


if TYPE_CHECKING:
    from pathlib import Path

    from pydantic import JsonValue


_BASH = frozenset({("/bin/bash",), ("/usr/bin/bash",), ("/usr/bin/env", "bash")})
_COMMANDS = frozenset({"set", "return", "printf", "tee"})
_SET_FLAG = re.compile(r"([+-])([eEux]*)(o?)")
_NAMED_OPTIONS = frozenset({"errexit", "errtrace", "nounset", "pipefail", "xtrace"})
_STATUS = re.compile(r"[1-9][0-9]{0,2}")
_MAX_EXIT_STATUS = 255
_EXAMPLE_PATH = PurePosixPath("build-worker.sh")
_EXAMPLE = """#!/usr/bin/env bash
set -eo pipefail

assemble_worker() {
  printf '%s\\n' 'worker:module'
  return 42
}

(
  set +o pipefail
  assemble_worker | tee worker.manifest
)
"""


@final
class SubshellMaskedPipelineFailure(Rule):
    id = "subshell-masked-pipeline-failure"
    documentation = RuleMeta(
        code="SARJ319",
        default_level=DefaultLevel.WARNING,
        summary="Check producer failures when a Bash subshell disables pipefail.",
        rationale=(
            "When pipefail is off, a successful final command can hide a failed producer even with errexit active. "
            "A build can report success with incomplete output."
        ),
        remediation=(
            "Keep pipefail enabled in the subshell if all stage failures should abort the build. "
            "If the stages require different handling, capture and check PIPESTATUS immediately in that subshell."
        ),
        category=RuleCategory.CORRECTNESS,
        languages=frozenset({Language.SHELL}),
        file_patterns=("**/*.sh", "**/*.bash"),
        since="9.207.0",
        limitations=(
            (
                "Requires an explicit Bash shebang and straight-line literal set options before a standalone subshell. "
                "Stops at unknown shell state, including sourced code. Command substitutions and conditional scopes abstain."
            ),
            (
                "Matches a subshell containing only the reset and a final, plain two-stage pipeline. "
                "The producer must be a local function with literal printf commands followed by a nonzero return. "
                "The consumer must be an unshadowed tee with literal file operands. "
                "Subshells with additional commands can handle PIPESTATUS locally and abstain."
            ),
        ),
        references=("https://www.gnu.org/software/bash/manual/html_node/Pipelines.html",),
        examples=(
            RuleExample(
                example_id="masked-worker-status",
                title="A subshell reset hides the worker failure",
                outcome=ExpectedOutcome.MATCH,
                files=(ExampleFile(path=_EXAMPLE_PATH, source=_EXAMPLE),),
                focus_path=_EXAMPLE_PATH,
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="scoped-pipefail",
                title="The subshell propagates the worker failure",
                outcome=ExpectedOutcome.NO_MATCH,
                files=(ExampleFile(path=_EXAMPLE_PATH, source=_EXAMPLE.replace("set +o pipefail", "set -o pipefail")),),
                focus_path=_EXAMPLE_PATH,
                expected_count=0,
                public=True,
            ),
        ),
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if path.suffix.casefold() not in {".sh", ".bash"} or "+o" not in source or "pipefail" not in source:
            return []
        header = source.partition("\n")[0]
        if not header.startswith("#!") or tuple(header[2:].split()) not in _BASH:
            return []
        match parse_shell(source):
            case {"Stmts": list() as statements}:
                return _scope_findings(path, statements)
            case _:
                return []


def _scope_findings(path: Path, statements: list[JsonValue]) -> list[Finding]:
    errexit = False
    producers: dict[str, int | None] = {}
    findings: list[Finding] = []
    for statement in statements:
        command = _plain_command(statement)
        match command:
            case {"Type": "FuncDecl", "Name": {"Value": str(name)}, "Body": body}:
                if name in _COMMANDS:
                    break
                producers[name] = _producer_status(body)
            case {"Type": "Subshell", "Stmts": [reset, pipeline]} if errexit:
                if (finding := _pipeline_finding(path, reset, pipeline, producers)) is not None:
                    findings.append(finding)
            case {"Type": "Subshell"}:
                continue
            case _:
                setting = _errexit_after_set(_arguments(command), enabled=errexit)
                if setting is None:
                    break
                errexit = setting
    return findings


def _plain_command(statement: JsonValue) -> dict[str, JsonValue]:
    match statement:
        case {"Background": True} | {"Coprocess": True} | {"Negated": True} | {"Redirs": [_, *_]}:
            return {}
        case {"Cmd": dict() as command}:
            return command
        case _:
            return {}


def _arguments(command: dict[str, JsonValue]) -> tuple[str, ...]:
    match command:
        case {"Assigns": [_, *_]}:
            return ()
        case {"Type": "CallExpr", "Args": list() as args}:
            words: list[str] = []
            for arg in args:
                if (word := _literal(arg)) is None:
                    return ()
                words.append(word)
            return tuple(words)
        case _:
            return ()


def _literal(word: JsonValue) -> str | None:
    match word:
        case {"Parts": [{"Type": "Lit", "Value": str(value)}]} if not any(char in value for char in r"\*?[]~{}"):
            return value
        case {"Parts": [{"Type": "SglQuoted", "Dollar": True}]}:
            return None
        case {"Parts": [{"Type": "SglQuoted", "Value": str(value)}]}:
            return value
        case {"Parts": [{"Type": "DblQuoted"} as part]}:
            return _literal(part)
        case _:
            return None


def _errexit_after_set(words: tuple[str, ...], *, enabled: bool) -> bool | None:
    match words:
        case ("set", *arguments) if arguments:
            options = iter(arguments)
        case _:
            return None
    for option in options:
        match = _SET_FLAG.fullmatch(option)
        if match is None or len(option) == 1:
            return None
        sign, flags, named = match.groups()
        if "e" in flags:
            enabled = sign == "-"
        if named:
            name = next(options, "")
            if name not in _NAMED_OPTIONS:
                return None
            if name == "errexit":
                enabled = sign == "-"
    return enabled


def _producer_status(body: JsonValue) -> int | None:
    match _plain_command(body):
        case {"Type": "Block", "Stmts": [first, *middle, last]}:
            for statement in (first, *middle):
                match _arguments(_plain_command(statement)):
                    case ("printf", str(format_string), *_) if not format_string.startswith("-"):
                        continue
                    case _:
                        return None
            match _arguments(_plain_command(last)):
                case ("return", status) if _STATUS.fullmatch(status) and int(status) <= _MAX_EXIT_STATUS:
                    return int(status)
                case _:
                    return None
        case _:
            return None


def _pipeline_finding(
    path: Path, reset: JsonValue, pipeline: JsonValue, producers: dict[str, int | None]
) -> Finding | None:
    if _arguments(_plain_command(reset)) != ("set", "+o", "pipefail"):
        return None
    match _plain_command(pipeline):
        case {"Type": "BinaryCmd", "Op": "|", "X": left, "Y": right, "Pos": {"Line": int(line)}}:
            source = _arguments(_plain_command(left))
            sink = _arguments(_plain_command(right))
            if len(source) != 1 or sink[:1] != ("tee",) or any(file.startswith("-") for file in sink[1:]):
                return None
            status = producers.get(source[0])
            if status is None:
                return None
            return Finding(
                path,
                line,
                SubshellMaskedPipelineFailure.documentation.code,
                f"With pipefail off, tee can hide {source[0]}'s exit status {status}. "
                "Keep pipefail enabled here or check PIPESTATUS in this subshell.",
            )
        case _:
            return None
