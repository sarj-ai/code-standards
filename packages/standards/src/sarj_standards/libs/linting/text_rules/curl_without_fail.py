from __future__ import annotations

from enum import StrEnum
import re
from typing import TYPE_CHECKING, final, override

from sarj_python_lint.interpreter_argv import UnprovableCommandError, unwrap_command
import yaml

from sarj_standards.libs.linting.devops_programs import ProgramProjectionError, execution_blocks
from sarj_standards.libs.linting.shell_ast import (
    SHELL_SCRIPT_SUFFIXES,
    ShellSyntaxError,
    may_carry_options,
    parse_shell,
    shell_nodes,
)
from sarj_standards.libs.linting.shell_code_lines import shell_code_lines
from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.linting.text_rules._workflow_steps import WorkflowTargetKind, target_kind
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from pydantic import JsonValue


_STATUS_OPTIONS = frozenset({"--fail", "--fail-with-body", "--write-out", "--head", "--config", "--help", "--version"})
_STATUS_SHORT = frozenset("fwIKhV")
_ARGUMENT_SHORT = frozenset("AbcCdDeEFHKmoPQrTtuUwxXyYz")
_VALUE_OPTIONS = frozenset({"--header", "--output", "--proxy", "--referer", "--user-agent"})
_BEFORE_URL = frozenset(
    {"--compressed", "--insecure", "--location", "--remote-name", "--show-error", "--silent", "--url", "--verbose"}
)
_CONTENT_TESTS = frozenset({"==", "!=", "=~", "="})
_BODY_READERS = frozenset({"jq", "grep"})
_BODY_PRINTERS = frozenset({"echo", "printf"})
_SHELL_SHEBANG = re.compile(r"\t*#!\s*\S*/(?:env\s+)?(?:ba|da)?sh\b")
_RUN = re.compile(r"\s*RUN\s", re.IGNORECASE)
_HTTP_SCHEME = re.compile(r"https?://", re.IGNORECASE)
_WORKFLOW_SHELL = re.compile(
    r"(?:(?:/usr)?/bin/)?(?:bash|sh|dash)(?:\s+(?:(?:--noprofile|--norc|-[elux]+|-[elux]*o\s+pipefail)\s+)*\{0\})?"
)
_AMBIGUOUS_CONTINUATION = re.compile(r"(?:[^\s;&|][\\`]|[\\`][ \t]+)$")
_EXAMPLE_PATH = "setup-rtpengine.sh"
_EXAMPLE = """#!/usr/bin/env bash
set -euo pipefail
private_ip=$(curl -s -H "Metadata-Flavor: Google" \\
  http://169.254.169.254/computeMetadata/v1/instance/network-interfaces/1/ip)
sed -i "s|PRIVATE_IP|${private_ip}|" /etc/rtpengine/rtpengine.conf
"""


class _Context(StrEnum):
    SCRIPT = "script"
    DOCKER = "docker"
    WORKFLOW = "workflow"


@final
class CurlWithoutFail(Rule):
    id = "curl-without-fail"
    documentation = RuleMeta(
        code="SARJ327",
        default_level=DefaultLevel.WARNING,
        summary="Make curl fail on an HTTP error status.",
        rationale=(
            "Without --fail, curl exits 0 when the server answers 404 or 500, so the script continues with the "
            "error page as its data: a metadata read yields an HTML page instead of an address, and a download "
            "installs the error body."
        ),
        remediation=(
            "Add --fail, or --fail-with-body when the error body is useful in logs. "
            "When the script handles each status itself, capture it with --write-out."
        ),
        category=RuleCategory.CORRECTNESS,
        languages=frozenset({Language.SHELL}),
        file_patterns=(
            "**/*.sh",
            "**/*.bash",
            "**/Dockerfile*",
            "**/*.Dockerfile",
            ".github/workflows/*.yml",
            ".github/workflows/*.yaml",
        ),
        limitations=(
            (
                "Reads only literal curl options. An option array, an unquoted expansion or --config can supply "
                "--fail, so those calls abstain."
            ),
            (
                "A response captured into a variable that the script later matches with a [[ ]] or case pattern, or "
                "prints or passes to jq or grep, abstains, because the script inspects the body itself. A body piped "
                "straight from curl, or checked by another program or inside a function, is still reported."
            ),
            (
                "A script written through a heredoc is read when it starts with a shell shebang and its body has no "
                "expansions, as with a quoted delimiter. Other heredoc text is data."
            ),
            (
                "Dockerfiles report once per shell-form RUN with a literal http:// or https:// URL prefix, on the "
                "instruction's first line. Exec form, custom SHELL, heredocs, RUN instructions that define a curl "
                "function and other directives are skipped. A URL directly after an unknown long option may be its "
                "value and is ignored. Dynamic flags and continuations that split words or have trailing spaces "
                "can hide --fail, so the rule skips those cases."
            ),
            (
                "GitHub Actions workflow run steps use the same literal HTTP URL and option checks as Dockerfiles. "
                "Only known bash, sh and dash steps are read. The rule skips steps containing Actions expressions "
                "or defining a curl function or alias. Dynamic alias arguments also skip the step. Literal blocks "
                "report on each affected line. Other scalars report once at the start of the value."
            ),
        ),
        references=("https://curl.se/docs/manpage.html#-f",),
        examples={
            "metadata-read": RuleExample(
                title="A metadata read accepts an error page as the address",
                outcome=ExpectedOutcome.MATCH,
                files={_EXAMPLE_PATH: _EXAMPLE},
                focus_path=_EXAMPLE_PATH,
                expected_count=1,
                public=True,
            ),
            "failing-read": RuleExample(
                title="The metadata read fails on an HTTP error",
                outcome=ExpectedOutcome.NO_MATCH,
                files={_EXAMPLE_PATH: _EXAMPLE.replace("curl -s ", "curl -fsS ")},
                focus_path=_EXAMPLE_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if "curl" not in source:
            return []
        return [
            Finding(
                path,
                line,
                self.documentation.code,
                "curl exits 0 on an HTTP error status here, so the error page becomes data. "
                "Add --fail, or capture the status with --write-out.",
            )
            for line in _lines(path, source)
        ]


def _lines(path: Path, source: str) -> Iterator[int]:
    if path.suffix.casefold() in SHELL_SCRIPT_SUFFIXES:
        yield from _unchecked_lines(source)
        return
    if target_kind(path) is WorkflowTargetKind.WORKFLOW:
        yield from _workflow_lines(source)
        return
    name = path.name.casefold()
    if name == "dockerfile" or name.startswith("dockerfile.") or name.endswith(".dockerfile"):
        yield from _docker_lines(name, source)


def _docker_lines(name: str, source: str) -> Iterator[int]:
    try:
        blocks = execution_blocks(name, source)
    except ProgramProjectionError:
        return
    lines = re.split(r"\r\n?|\n", source)
    outside_heredocs = set(shell_code_lines("\n".join(lines))) if "<<" in source else None
    for block in blocks:
        in_heredoc = outside_heredocs is not None and (
            block.line not in outside_heredocs or block.end_line not in outside_heredocs
        )
        if (
            "curl" not in block.source
            or not _HTTP_SCHEME.search(block.source)
            or not _RUN.match(lines[block.line - 1])
            or in_heredoc
            or _ambiguous_continuation(lines[block.line - 1 : block.end_line])
        ):
            continue
        try:
            if any(_unchecked_lines(block.source, _Context.DOCKER)):
                yield block.line
        except ShellSyntaxError:
            continue


def _workflow_lines(source: str) -> Iterator[int]:
    try:
        blocks = execution_blocks(".github/workflows/workflow.yml", source)
    except ProgramProjectionError, yaml.YAMLError:
        return
    for block in blocks:
        if (
            "curl" not in block.source
            or not _HTTP_SCHEME.search(block.source)
            or "${{" in block.source
            or not _WORKFLOW_SHELL.fullmatch(block.runtime_shell or "")
        ):
            continue
        try:
            lines = _unchecked_lines(block.source, _Context.WORKFLOW)
            if block.literal is not None:
                yield from (block.literal.line + line - 1 for line in sorted(set(lines)))
            elif any(lines):
                yield block.line
        except ShellSyntaxError:
            continue


def _ambiguous_continuation(lines: Sequence[str]) -> bool:
    return any(_AMBIGUOUS_CONTINUATION.search(line) for line in lines if not line.lstrip().startswith("#"))


def _unchecked_lines(source: str, context: _Context = _Context.SCRIPT) -> Iterator[int]:
    nodes = list(shell_nodes(dict(parse_shell(source))))
    if context is not _Context.SCRIPT and any(_shadows_curl(node, context) for node in nodes):
        return
    inspected = _inspected_names(nodes)
    handled = {id(call) for node in nodes if _assigned_name(node) in inspected for call in shell_nodes(node)}
    for node in nodes:
        if id(node) not in handled and (line := _unchecked_curl_line(node, context)) is not None:
            yield line
        if context is _Context.SCRIPT:
            yield from _heredoc_script_lines(node)


def _shadows_curl(node: Mapping[str, JsonValue], context: _Context) -> bool:
    match node:
        case {"Type": "FuncDecl", "Name": {"Value": "curl"}}:
            return True
        case {"Type": "CallExpr", "Args": list() as arguments} if context is _Context.WORKFLOW:
            words = map(_literal, arguments)
            command = next(words, None)
            while command in {"builtin", "command"}:
                command = next(words, None)
                if command == "-p":
                    command = next(words, None)
                if command == "--":
                    command = next(words, None)
            return command == "alias" and any(word is None or word.startswith("curl=") for word in words)
        case _:
            return False


def _heredoc_script_lines(node: Mapping[str, JsonValue]) -> Iterator[int]:
    match node:
        case {"Hdoc": {"Pos": {"Line": int(first_line)}, "Parts": [{"Type": "Lit", "Value": str(script)}]}} if (
            "curl" in script and _SHELL_SHEBANG.match(script)
        ):
            try:
                yield from (first_line + line - 1 for line in _unchecked_lines(script))
            except ShellSyntaxError:
                return
        case _:
            return


def _literal(word: JsonValue) -> str | None:
    match word:
        case {"Parts": list() as parts}:
            text: list[str] = []
            for part in parts:
                match part:
                    case {"Type": "Lit" | "SglQuoted", "Value": str(value)}:
                        text.append(value)
                    case {"Type": "DblQuoted", "Parts": list()} if (inner := _literal(part)) is not None:
                        text.append(inner)
                    case {"Type": "DblQuoted", "Parts": list()}:
                        return None
                    case {"Type": "DblQuoted"}:
                        continue
                    case _:
                        return None
            return "".join(text)
        case _:
            return None


def _command(node: JsonValue) -> list[str | None]:
    match node:
        case {"Type": "CallExpr", "Args": list() as arguments}:
            words = [_literal(argument) for argument in arguments]
        case _:
            return []
    try:
        unwrapped = unwrap_command(["$" if word is None else word for word in words])
    except UnprovableCommandError:
        return words
    return words[len(words) - len(unwrapped) :]


def _unchecked_curl_line(node: dict[str, JsonValue], context: _Context) -> int | None:
    command = _command(node)
    match node:
        case {"Args": list() as words, "Pos": {"Line": int(line)}} if command[:1] == ["curl"] and len(command) > 1:
            return line if _unchecked_arguments(words[len(words) - len(command) + 1 :], context) else None
        case _:
            return None


def _unchecked_arguments(arguments: Sequence[JsonValue], context: _Context) -> bool:
    expects_value = False
    found_url = context is _Context.SCRIPT
    for index, argument in enumerate(arguments):
        if expects_value:
            expects_value = False
            continue
        found_url = found_url or _http_url(argument)
        text = _literal(argument)
        if text == "--":
            return found_url or any(_http_url(word) for word in arguments[index + 1 :])
        if text is None and _unknown_options(argument, context):
            return False
        following = arguments[index + 1] if index + 1 < len(arguments) else None
        expects_value = _option_takes_value(text or "", following, context)
        if expects_value is None:
            return False
    return found_url


def _unknown_options(argument: JsonValue, context: _Context) -> bool:
    if may_carry_options(argument):
        return True
    prefix = _literal_prefix(argument)
    return context is not _Context.SCRIPT and (not prefix or prefix.startswith("-")) and not prefix.startswith("--url=")


def _option_takes_value(text: str, following: JsonValue, context: _Context) -> bool | None:
    if text.split("=", 1)[0] in _STATUS_OPTIONS:
        return None
    if text.startswith("--"):
        return context is not _Context.SCRIPT and (
            text in _VALUE_OPTIONS or ("=" not in text and text not in _BEFORE_URL and _http_url(following))
        )
    return _short_options(text[1:]) if text.startswith("-") else False


def _http_url(word: JsonValue) -> bool:
    match word:
        case {"Parts": [{"Type": "Lit", "Value": "--url="}, *value]}:
            prefix = _literal_prefix({"Parts": value})
        case _:
            prefix = _literal_prefix(word).removeprefix("--url=")
    return prefix.casefold().startswith(("http://", "https://"))


def _literal_prefix(word: JsonValue) -> str:
    match word:
        case {"Parts": [{"Type": "Lit" | "SglQuoted", "Value": str(prefix)}, *_]}:
            return prefix
        case {"Parts": [{"Type": "DblQuoted"} as quoted, *_]}:
            return _literal_prefix(quoted)
        case _:
            return ""


def _short_options(letters: str) -> bool | None:
    for index, letter in enumerate(letters, start=1):
        if letter in _STATUS_SHORT:
            return None
        if letter in _ARGUMENT_SHORT:
            return index == len(letters)
    return False


def _inspected_names(nodes: Sequence[dict[str, JsonValue]]) -> frozenset[str]:
    return frozenset(name for node in nodes for name in _inspected_by(node))


def _inspected_by(node: dict[str, JsonValue]) -> Iterator[str]:
    match node:
        case {"Type": "BinaryTest", "Op": str(operator)} if operator in _CONTENT_TESTS:
            yield from _read_names(node)
        case {"Type": "CaseClause", "Word": dict() as word}:
            yield from _read_names(word)
        case {"Type": "BinaryCmd", "Op": "|", "X": dict() as producer, "Y": {"Cmd": dict() as consumer}} if _runs(
            consumer, _BODY_READERS
        ):
            yield from _printed_names(producer)
        case {"Cmd": dict() as command} if _command(command)[:1] == ["jq"]:
            yield from _read_names(node)
        case {"Cmd": dict() as command, "Redirs": list() as redirections} if _runs(command, _BODY_READERS):
            yield from _here_string_names(redirections)
        case _:
            return


def _printed_names(producer: dict[str, JsonValue]) -> Iterator[str]:
    for call in shell_nodes(producer):
        if _runs(call, _BODY_PRINTERS):
            yield from _read_names(call)


def _here_string_names(redirections: Sequence[JsonValue]) -> Iterator[str]:
    for redirection in redirections:
        match redirection:
            case {"Op": "<<<", "Word": dict() as word}:
                yield from _read_names(word)
            case _:
                continue


def _runs(command: dict[str, JsonValue], names: frozenset[str]) -> bool:
    return bool(words := _command(command)) and words[0] in names


def _read_names(node: dict[str, JsonValue]) -> Iterator[str]:
    for child in shell_nodes(node):
        match child:
            case {"Type": "ParamExp", "Param": {"Value": str(name)}}:
                yield name
            case _:
                continue


def _assigned_name(node: Mapping[str, JsonValue]) -> str | None:
    match node:
        case {"Name": {"Value": str(name)}, "Value": {"Parts": list()}}:
            return name
        case _:
            return None
