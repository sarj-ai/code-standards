from dataclasses import dataclass, replace
from itertools import pairwise
from pathlib import PurePosixPath
import re
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint.interpreter_argv import UnprovableCommandError, classify_interpreter, unwrap_command
import yaml

from sarj_standards.libs.linting.devops_programs import (
    WORKFLOW_EXPRESSION_RE,
    ProgramProjectionError,
    execution_blocks,
    stdin_reads_source,
)
from sarj_standards.libs.linting.shell_ast import SHELL_SCRIPT_SUFFIXES, ShellSyntaxError, parse_shell, shell_nodes
from sarj_standards.libs.linting.text_paths import is_dockerfile_name
from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from pydantic import JsonValue


_SHELLS: Final = frozenset({"sh", "bash", "dash", "zsh"})
_INTERPRETERS: Final = _SHELLS | {"python", "python3", "perl", "node"}
_LOADERS: Final = _SHELLS | {"source", ".", "eval"}
_METHODS: Final = "(?:DELETE|HEAD|PATCH|POST|PUT)"
_SENDS_OR_ASKS: Final[Mapping[str, re.Pattern[str]]] = MappingProxyType(
    {
        "curl": re.compile(
            r"(?:^| )(?:(?:-[fiksSLvO]*I[A-Za-z]*|--head|--request[ =]"
            + _METHODS
            + r"|-[fiksSLv]*X ?"
            + _METHODS
            + ")(?: |$)"
            r"|-[fiksSLv]*T|--upload-file|--data-binary|(?:-[A-Za-z]*o ?|--output[ =])/dev/null(?: |$))"
        ),
        "wget": re.compile(
            r"(?:^| )(?:--spider|--post-file|--method[ =]"
            + _METHODS
            + r"|(?:-[A-Za-z]*O ?|--output-document[ =])/dev/null)(?:[ =]|$)"
        ),
    }
)
_VERIFIED: Final[re.Pattern[str]] = re.compile(
    r"^(?!\s*#).*(?:\bsha(?:1|224|256|384|512)sum\b|\bshasum\b|\bb2sum\b|\bopenssl\s+(?:dgst|sha\d+)\b|\bgpgv\b|\s--verify\b"
    r"|\bcosign\b|\bminisign\b|\bslsa-verifier\b|\battestation\s+verify\b|\bhashlib\b)",
    re.MULTILINE,
)
_PROGRAM_URL: Final[re.Pattern[str]] = re.compile(
    r"https?://(?!localhost|127\.|\[)[\w.-]+(?::\d+)?/(?:\S*/releases/(?:latest/)?download/\S+"
    r"|\S*\.(?:sh|bash|py|tar|tgz|txz|tbz2?|tar\.\w+|zip|deb|rpm|apk|pkg|dmg|whl|jar|AppImage|run|exe)(?:\?\S*)?$)"
)
_REMOTE_HOST: Final = r"https?://(?!localhost|127\.|\[)[\w.-]+(?::\d+)?"
_REMOTE_URL: Final[re.Pattern[str]] = re.compile(_REMOTE_HOST + r"(?:[/?#]|\Z)")
_REMOTE_PATH: Final[re.Pattern[str]] = re.compile(_REMOTE_HOST + "/")
_EXPRESSION_HOST: Final[re.Pattern[str]] = re.compile(rf"(https?://)[\w.-]*{WORKFLOW_EXPRESSION_RE.pattern}")
_URL_SETTING: Final[re.Pattern[str]] = re.compile(
    r"curl (?:-[0-9fgiksSLv]*[Aex]|--(?:doh-url|preproxy|proxy(?:1\.0)?|referer|user-agent))"
    r"|wget (?:-[cNqvx]*U|--(?:referer|user-agent))"
)
_HEREDOC_SCRIPT: Final[re.Pattern[str]] = re.compile(r"\s*#!\s*\S*/(?:env\s+)?(?:ba|da)?sh\b")
_SHELL_OPTION: Final[re.Pattern[str]] = re.compile(r"-[a-z]+")
_TAR_LIST: Final[re.Pattern[str]] = re.compile(r"--list|-[vzjJfP]*t[vzjJfP]*")
_EXAMPLE_PATH = "install-tool.sh"
_DOWNLOAD = """#!/usr/bin/env bash
set -euo pipefail
tool=$(mktemp)
trap 'rm -f -- "$tool"' EXIT
curl -fsSL https://github.com/example/tool/releases/download/v1.4.0/tool-linux-amd64 -o "$tool"
"""
_VERIFY = r"""TOOL_SHA256=0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef
printf '%s  %s\n' "$TOOL_SHA256" "$tool" | sha256sum --check
"""
_INSTALL = 'install -m 0755 "$tool" /usr/local/bin/tool\n'


@dataclass(frozen=True, slots=True)
class _Download:
    line: int
    piped: bool


@final
class RequireDownloadChecksum(Rule):
    id = "require-download-checksum"
    documentation = RuleMeta(
        code="SARJ335",
        default_level=DefaultLevel.ERROR,
        summary="Check the checksum of a program that a script downloads.",
        rationale=(
            "A script that downloads a program and runs or installs it trusts whatever the server returns that day. A "
            "release file can be replaced under the same version, and an install script piped into a shell changes without "
            "notice, so a taken-over release or a cut-off download runs with the rights of the build or the host."
        ),
        remediation=(
            "Download a fixed version and check the file against a SHA-256 digest pinned in the script before using it. "
            "Replace the example digest with the one for that file from the publisher's signed release manifest. "
            "If the publisher has a package repository, install the package from there with its signing key instead."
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
            "A saved response to a HEAD request or an upload is not a download, but a piped one always counts, whatever the request. curl's -d and -F are not read.",
            "For a saved file, any checksum or signature command in the file counts as the check, so one checked download hides an unchecked one beside it. A download that goes straight into a program can't be checked first and is always reported.",
            "The rule can't tell a program from data: an archive or a release file that holds only data is reported too.",
            "A URL held in a variable is not followed, and a check in another file is not seen. A program whose URL has no known suffix and is no release download is not recognised when it is saved.",
            "Scripts passed to bash -c and heredocs that start with a shell shebang are read; other heredoc text, Terraform templates, exec-form RUN lines and RUN lines after a SHELL instruction are not.",
        ),
        references=("https://docs.docker.com/build/building/best-practices/#add-or-copy",),
        examples={
            "unchecked-release": RuleExample(
                title="The release file is installed as it arrives",
                outcome=ExpectedOutcome.MATCH,
                files={_EXAMPLE_PATH: _DOWNLOAD + _INSTALL},
                focus_path=_EXAMPLE_PATH,
                expected_count=1,
                public=True,
            ),
            "checked-release": RuleExample(
                title="The script stops when the file is not the expected one",
                outcome=ExpectedOutcome.NO_MATCH,
                files={_EXAMPLE_PATH: _DOWNLOAD + _VERIFY + _INSTALL},
                focus_path=_EXAMPLE_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if not any(name in source for name in _SENDS_OR_ASKS):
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
    except ProgramProjectionError, yaml.YAMLError:
        return
    for block in blocks:
        command = (block.runtime_shell or block.interpreter).split(maxsplit=1)
        if not block.argv and command and PurePosixPath(command[0]).name in {*_SHELLS, "shell"}:
            first = block.source_line or block.line
            script = WORKFLOW_EXPRESSION_RE.sub("expression", _EXPRESSION_HOST.sub(r"\1${expression}", block.source))
            yield from _shifted(_script_lines(script, leading_docker_heredoc=is_dockerfile_name(path.name)), first)


def _script_lines(source: str, *, leading_docker_heredoc: bool = False) -> Iterator[_Download]:
    if not any(name in source for name in _SENDS_OR_ASKS):
        return
    try:
        nodes = list(shell_nodes(dict(parse_shell(source))))
    except ShellSyntaxError:
        return
    for node in nodes:
        match node:
            case {"Type": "BinaryCmd", "Op": "|" | "|&", "X": dict() as producer, "Y": dict() as consumer}:
                if _runs_input(consumer):
                    yield from _downloads(producer, _REMOTE_URL)
            case {"Type": "CallExpr", "Args": list() as words, "Pos": {"Line": int(line)}}:
                yield from _downloads(node, _PROGRAM_URL)
                yield from _loaded(words)
                yield from _shifted(_script_lines(_payload(words)), line)
            case {"Hdoc": {"Pos": {"Line": int(line)}} as body} if _HEREDOC_SCRIPT.match(script := _text(body)):
                yield from _shifted(_script_lines(script), line)
            case {
                "Cmd": {"Type": "CallExpr", "Args": list() as words},
                "Redirs": [{"Hdoc": {"Pos": {"Line": int(start)}, "End": {"Line": int(end)}}} as redirection, *_],
            } if leading_docker_heredoc and source.startswith("<<") and _is_shell_reading_stdin(words):
                if stdin_reads_source(_redirections(node), heredoc=redirection):
                    yield from _shifted(_script_lines("\n".join(source.split("\n")[start - 1 : end - 1])), start)
            case _:
                continue


def _is_shell_reading_stdin(arguments: Sequence[JsonValue]) -> bool:
    words = _words(arguments)
    return bool(words) and PurePosixPath(words[0]).name in _SHELLS and classify_interpreter(words).kind == "stdin"


def _shifted(found: Iterator[_Download], first: int) -> Iterator[_Download]:
    return (replace(download, line=first + download.line - 1) for download in found)


def _downloads(node: Mapping[str, JsonValue], url: re.Pattern[str]) -> Iterator[_Download]:
    piped = url is _REMOTE_URL
    captured = _captured(node) if piped else frozenset[int]()
    for call in shell_nodes(dict(node)):
        match call:
            case {"Type": "CallExpr", "Args": list() as arguments, "Pos": {"Line": int(line)}}:
                words = _words(arguments)
                expected = _REMOTE_PATH if id(call) in captured else url
                program = PurePosixPath(words[0]).name if words else ""
                sends_or_asks = _SENDS_OR_ASKS.get(program)
                if (
                    sends_or_asks is not None
                    and (piped or sends_or_asks.search(" ".join(words[1:])) is None)
                    and any(
                        expected.match(word) and not _URL_SETTING.fullmatch(f"{program} {before}")
                        for before, word in pairwise(words)
                    )
                ):
                    yield _Download(line, piped=piped)
            case _:
                continue


def _captured(node: Mapping[str, JsonValue]) -> frozenset[int]:
    return frozenset(
        id(call)
        for statement in shell_nodes(dict(node))
        if "Cmd" in statement
        for substitution in _substitutions(statement)
        for call in shell_nodes(substitution)
    )


def _substitutions(statement: dict[str, JsonValue]) -> Iterator[dict[str, JsonValue]]:
    for node in shell_nodes(statement):
        match node:
            case {"Type": "CmdSubst"}:
                yield node
            case _:
                continue


def _loaded(arguments: Sequence[JsonValue]) -> Iterator[_Download]:
    words = _words(arguments)
    if not words or PurePosixPath(words[0]).name not in _LOADERS:
        return
    for word, argument in zip(words[1:], arguments[len(arguments) - len(words) + 1 :], strict=True):
        if not word.startswith("-"):
            if word != "$":
                return
            yield from _downloads({"Word": argument}, _REMOTE_URL)
            return


def _runs_input(consumer: Mapping[str, JsonValue]) -> bool:
    match consumer:
        case {"Cmd": {"Type": "CallExpr", "Args": list() as arguments}}:
            words = _words(arguments)
        case _:
            return False
    program = PurePosixPath(words[0]).name if words else ""
    if program == "tar":
        return _TAR_LIST.fullmatch(f"-{words[1]}" if len(words) > 1 else "") is None and not any(
            map(_TAR_LIST.fullmatch, words[1:])
        )
    if program == "php":
        return words[1:2] in {(), ("--",)} and stdin_reads_source(_redirections(consumer))
    return program in _INTERPRETERS and (words[1:2] in {(), ("-",)} or (program in _SHELLS and _reads_stdin(words[1:])))


def _redirections(statement: Mapping[str, JsonValue]) -> tuple[dict[str, JsonValue], ...]:
    match statement.get("Redirs"):
        case list() as redirections:
            return tuple(redirection for redirection in redirections if isinstance(redirection, dict))
        case _:
            return ()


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
