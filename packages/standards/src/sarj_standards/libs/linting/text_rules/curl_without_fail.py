from __future__ import annotations

import re
from typing import TYPE_CHECKING, final, override

from sarj_standards.libs.linting.shell_ast import ShellSyntaxError, may_carry_options, parse_shell, shell_nodes
from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from pydantic import JsonValue


_STATUS_OPTIONS = frozenset({"--fail", "--fail-with-body", "--write-out", "--head", "--config", "--help", "--version"})
_STATUS_SHORT = frozenset("fwIKhV")
_ARGUMENT_SHORT = frozenset("AbcCdDeEFHKmoPQrTtuUwxXyYz")
_CONTENT_TESTS = frozenset({"==", "!=", "=~", "="})
_BODY_READERS = frozenset({"jq", "grep"})
_BODY_PRINTERS = frozenset({"echo", "printf"})
_SHELL_SHEBANG = re.compile(r"\t*#!\s*\S*/(?:env\s+)?(?:ba|da)?sh\b")
_EXAMPLE_PATH = "setup-rtpengine.sh"
_EXAMPLE = """#!/usr/bin/env bash
set -euo pipefail
private_ip=$(curl -s -H "Metadata-Flavor: Google" \\
  http://169.254.169.254/computeMetadata/v1/instance/network-interfaces/1/ip)
sed -i "s|PRIVATE_IP|${private_ip}|" /etc/rtpengine/rtpengine.conf
"""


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
        file_patterns=("**/*.sh", "**/*.bash"),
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
        if path.suffix.casefold() not in {".sh", ".bash"} or "curl" not in source:
            return []
        return [
            Finding(
                path,
                line,
                self.documentation.code,
                "curl exits 0 on an HTTP error status here, so the error page becomes data. "
                "Add --fail, or capture the status with --write-out.",
            )
            for line in _unchecked_lines(source)
        ]


def _unchecked_lines(source: str) -> Iterator[int]:
    nodes = list(shell_nodes(dict(parse_shell(source))))
    inspected = _inspected_names(nodes)
    handled = {id(call) for node in nodes if _assigned_name(node) in inspected for call in shell_nodes(node)}
    for node in nodes:
        if id(node) not in handled and (line := _unchecked_curl_line(node)) is not None:
            yield line
        yield from _heredoc_script_lines(node)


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
        case {"Type": "CallExpr", "Args": list() as words}:
            return [_literal(word) for word in words]
        case _:
            return []


def _unchecked_curl_line(node: dict[str, JsonValue]) -> int | None:
    match node:
        case {"Type": "CallExpr", "Args": [_, *arguments], "Pos": {"Line": int(line)}} if _command(node)[:1] == [
            "curl"
        ]:
            pass
        case _:
            return None
    expects_value = False
    for argument in arguments:
        text = _literal(argument)
        if expects_value:
            expects_value = False
        elif text is None:
            if may_carry_options(argument):
                return None
        elif text == "--":
            break
        elif text.split("=", 1)[0] in _STATUS_OPTIONS:
            return None
        elif text.startswith("-") and not text.startswith("--"):
            match _short_options(text[1:]):
                case bool(takes_next):
                    expects_value = takes_next
                case None:
                    return None
    return line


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
