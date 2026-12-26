from dataclasses import dataclass, replace
from pathlib import PurePosixPath
import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint.interpreter_argv import UnprovableCommandError, classify_interpreter, unwrap_command

from sarj_standards.libs.linting.devops_programs import (
    WORKFLOW_EXPRESSION_RE,
    ProgramProjectionError,
    execution_blocks,
)
from sarj_standards.libs.linting.shell_ast import SHELL_SCRIPT_SUFFIXES, ShellSyntaxError, parse_shell, shell_nodes
from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from pydantic import JsonValue


_DOWNLOADERS: Final = frozenset({"curl", "wget"})
_SHELLS: Final = frozenset({"sh", "bash", "dash", "zsh"})
_INTERPRETERS: Final = _SHELLS | {"python", "python3", "perl", "node"}
_VERIFIED: Final[re.Pattern[str]] = re.compile(
    r"sha(?:1|224|256|384|512)sum|shasum|\bb2sum|\bgpgv?\b|\bcosign\b|\bminisign\b|\bopenssl\b|\battestation\b|slsa-verifier"
    r"|hashlib|sha256|sha512",
    re.IGNORECASE,
)
_PROGRAM_URL: Final[re.Pattern[str]] = re.compile(
    r"https?://(?!localhost|127\.|\[)[\w.-]+/(?:\S*/releases/(?:latest/)?download/\S+"
    r"|\S*\.(?:sh|bash|py|tar|tgz|txz|tbz2?|tar\.\w+|zip|deb|rpm|apk|pkg|dmg|whl|jar|AppImage|run|exe)(?:\?\S*)?$)"
)
_REMOTE_URL: Final[re.Pattern[str]] = re.compile(r"https?://(?!localhost|127\.|\[)[\w.-]+/")
_HEREDOC_SCRIPT: Final[re.Pattern[str]] = re.compile(r"\s*#!\s*\S*/(?:env\s+)?(?:ba|da)?sh\b")
_SHELL_OPTION: Final[re.Pattern[str]] = re.compile(r"-[a-z]+")
_EXAMPLE_PATH = "install-tool.sh"
_EXAMPLE = """#!/usr/bin/env bash
set -euo pipefail
curl -fsSL https://github.com/example/tool/releases/download/v1.4.0/tool-linux-amd64 -o /tmp/tool
install -m 0755 /tmp/tool /usr/local/bin/tool
"""


@dataclass(frozen=True, slots=True)
class _Download:
    line: int
    piped: bool


@final
class RequireDownloadChecksum(Rule):
    id = "require-download-checksum"
    documentation = RuleMeta(
        code="SARJ335",
        default_level=DefaultLevel.WARNING,
        summary="Check the checksum of a program that a script downloads.",
        rationale=(
            "A script that downloads a program and runs or installs it trusts whatever the server returns that day. A "
            "release file can be replaced under the same version, and an install script piped into a shell changes without "
            "notice, so a taken-over release or a cut-off download runs with the rights of the build or the host."
        ),
        remediation=(
            "Download one fixed version to a file, and compare it with a checksum written in the script before using it: "
            'echo "<sha256>  tool.tar.gz" | sha256sum --check. Where the publisher has a package repository, install the '
            "package from there with its signing key instead."
        ),
        category=RuleCategory.SECURITY,
        languages=frozenset({Language.SHELL}),
        file_patterns=(
            "**/*.sh",
            "**/*.bash",
            "**/Dockerfile*",
            "**/*.Dockerfile",
            "**/Makefile",
            ".github/workflows/*.yml",
            ".github/workflows/*.yaml",
            "**/action.yml",
            "**/action.yaml",
        ),
        limitations=(
            "Reports a curl or wget call with a literal host that is piped into a shell, an interpreter or tar, or whose URL ends in a script, archive or package suffix or is a release download.",
            "For a saved file, any checksum or signature command or sha256 value in the script counts as the check, so one checked download hides an unchecked one beside it. A download piped into a program can't be checked first and is always reported.",
            "A URL held in a variable is not followed, and a check in another file is not seen.",
            "Scripts passed to bash -c and heredocs that start with a shell shebang are read; other heredoc text is data.",
        ),
        references=("https://docs.docker.com/build/building/best-practices/#add-or-copy",),
        examples={
            "unchecked-release": RuleExample(
                title="The release file is installed as it arrives",
                outcome=ExpectedOutcome.MATCH,
                files={_EXAMPLE_PATH: _EXAMPLE},
                focus_path=_EXAMPLE_PATH,
                expected_count=1,
                public=True,
            ),
            "checked-release": RuleExample(
                title="The script stops when the file is not the expected one",
                outcome=ExpectedOutcome.NO_MATCH,
                files={
                    _EXAMPLE_PATH: _EXAMPLE.replace(
                        "install -m", 'echo "$TOOL_SHA256  /tmp/tool" | sha256sum --check\ninstall -m'
                    )
                },
                focus_path=_EXAMPLE_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if not any(name in source for name in _DOWNLOADERS):
            return []
        checked = _VERIFIED.search(source) is not None
        return [
            Finding(
                path,
                line,
                self.documentation.code,
                "This program is downloaded and used without a check. Fix its version and compare the file with a sha256 "
                "written here before using it, or install it from a signed package repository.",
            )
            for line in sorted({download.line for download in _lines(path, source) if download.piped or not checked})
        ]


def _lines(path: Path, source: str) -> Iterator[_Download]:
    if path.suffix.casefold() in SHELL_SCRIPT_SUFFIXES:
        yield from _script_lines(source)
        return
    parts = path.parts
    relative = "/".join(parts[parts.index(".github") :]) if ".github" in parts else path.name
    try:
        blocks = execution_blocks(relative, source)
    except ProgramProjectionError:
        return
    for block in blocks:
        shell = PurePosixPath((block.runtime_shell or block.interpreter).split(maxsplit=1)[0]).name
        if not block.argv and shell in {*_SHELLS, "shell"}:
            first = block.source_line or block.line
            yield from _shifted(_script_lines(WORKFLOW_EXPRESSION_RE.sub("expression", block.source)), first)


def _script_lines(source: str) -> Iterator[_Download]:
    if not any(name in source for name in _DOWNLOADERS):
        return
    try:
        nodes = list(shell_nodes(dict(parse_shell(source))))
    except ShellSyntaxError:
        return
    for node in nodes:
        match node:
            case {"Type": "BinaryCmd", "Op": "|" | "|&", "X": dict() as producer, "Y": dict() as consumer}:
                if _runs_input(consumer):
                    yield from (_Download(line, piped=True) for line in _downloads(producer, _REMOTE_URL))
            case {"Type": "CallExpr", "Args": list() as words, "Pos": {"Line": int(line)}}:
                yield from (_Download(found, piped=False) for found in _downloads(node, _PROGRAM_URL))
                yield from _shifted(_script_lines(_payload(words)), line)
            case {"Hdoc": {"Pos": {"Line": int(line)}} as body} if _HEREDOC_SCRIPT.match(script := _text(body)):
                yield from _shifted(_script_lines(script), line)
            case _:
                continue


def _shifted(found: Iterator[_Download], first: int) -> Iterator[_Download]:
    return (replace(download, line=first + download.line - 1) for download in found)


def _downloads(node: Mapping[str, JsonValue], url: re.Pattern[str]) -> Iterator[int]:
    for call in shell_nodes(dict(node)):
        match call:
            case {"Type": "CallExpr", "Args": list() as arguments, "Pos": {"Line": int(line)}}:
                words = _words(arguments)
                if words[:1] and words[0] in _DOWNLOADERS and any(map(url.match, words[1:])):
                    yield line
            case _:
                continue


def _runs_input(consumer: Mapping[str, JsonValue]) -> bool:
    match consumer:
        case {"Cmd": {"Type": "CallExpr", "Args": list() as arguments}}:
            words = _words(arguments)
        case _:
            return False
    program = PurePosixPath(words[0]).name if words else ""
    return program == "tar" or (
        program in _INTERPRETERS and (words[1:2] in {(), ("-",)} or (program in _SHELLS and _reads_stdin(words[1:])))
    )


def _reads_stdin(options: Sequence[str]) -> bool:
    flags = [option for option in options if _SHELL_OPTION.fullmatch(option)]
    return any("s" in flag for flag in flags) or (len(flags) == len(options) and not any("c" in flag for flag in flags))


def _words(arguments: Sequence[JsonValue]) -> tuple[str, ...]:
    words = tuple(_text(argument) for argument in arguments)
    try:
        return tuple(unwrap_command(words))
    except UnprovableCommandError:
        return words


def _payload(arguments: Sequence[JsonValue]) -> str:
    words = _words(arguments)
    if not words or PurePosixPath(words[0]).name not in _SHELLS:
        return ""
    return classify_interpreter(words).payload or ""


def _text(word: JsonValue) -> str:
    match word:
        case {"Type": "Lit" | "SglQuoted", "Value": str(value)}:
            return value
        case {"Type": "ParamExp" | "CmdSubst" | "ArithmExp" | "ProcSubst"}:
            return "$"
        case {"Parts": list() as parts}:
            return "".join(map(_text, parts))
        case _:
            return ""
