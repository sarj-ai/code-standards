from __future__ import annotations

from typing import TYPE_CHECKING, final, override

from sarj_standards.libs.linting.shell_ast import parse_shell
from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path

    from pydantic import JsonValue


_STATUS_OPTIONS = frozenset({"--fail", "--fail-with-body", "--write-out", "--head", "--config", "--help", "--version"})
_STATUS_SHORT = frozenset("fwIKhV")
_ARGUMENT_SHORT = frozenset("AbcCdDeEFHKmoPQrTtuUwxXyYz")
_CONTENT_TESTS = frozenset({"==", "!=", "=~", "="})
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
                "A response captured into a variable that the script later matches with a [[ ]] pattern or passes "
                "to jq abstains, because the script inspects the body itself."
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
        nodes = list(_nodes(dict(parse_shell(source))))
        inspected = _inspected_names(nodes)
        handled = {id(call) for node in nodes if _assigned_name(node) in inspected for call in _nodes(node)}
        return [
            Finding(
                path,
                line,
                self.documentation.code,
                "curl exits 0 on an HTTP error status here, so the error page becomes data. "
                "Add --fail, or capture the status with --write-out.",
            )
            for node in nodes
            if id(node) not in handled and (line := _unchecked_curl_line(node)) is not None
        ]


def _nodes(value: JsonValue) -> Iterator[dict[str, JsonValue]]:
    match value:
        case dict():
            yield value
            for key, child in value.items():
                if key not in {"Pos", "End"}:
                    yield from _nodes(child)
        case list():
            for child in value:
                yield from _nodes(child)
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
            if _may_carry_options(argument):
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


def _may_carry_options(argument: JsonValue) -> bool:
    match argument:
        case {"Parts": [{"Type": "ParamExp" | "CmdSubst"}, *_]}:
            return True
        case _:
            return any(_expands_list(node) for node in _nodes(argument))


def _expands_list(node: dict[str, JsonValue]) -> bool:
    match node:
        case {"Type": "ParamExp", "Index": dict()} | {"Type": "ParamExp", "Param": {"Value": "@" | "*"}}:
            return True
        case _:
            return False


def _inspected_names(nodes: Sequence[dict[str, JsonValue]]) -> frozenset[str]:
    names: set[str] = set()
    for node in nodes:
        match node:
            case {"Type": "BinaryTest", "Op": str(operator)} if operator in _CONTENT_TESTS:
                names.update(_read_names(node))
            case {"Cmd": dict() as command} if _command(command)[:1] == ["jq"]:
                names.update(_read_names(node))
            case _:
                continue
    return frozenset(names)


def _read_names(node: dict[str, JsonValue]) -> Iterator[str]:
    for child in _nodes(node):
        match child:
            case {"Type": "ParamExp", "Param": {"Value": str(name)}}:
                yield name
            case _:
                continue


def _assigned_name(node: dict[str, JsonValue]) -> str | None:
    match node:
        case {"Name": {"Value": str(name)}, "Value": {"Parts": list()}}:
            return name
        case _:
            return None
