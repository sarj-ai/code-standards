from itertools import pairwise
from pathlib import PurePosixPath
import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint.interpreter_argv import UnprovableCommandError, unwrap_command
import yaml

from sarj_standards.libs.linting.devops_programs import (
    WORKFLOW_EXPRESSION_RE,
    ProgramProjectionError,
    execution_blocks,
)
from sarj_standards.libs.linting.shell_ast import (
    SHELL_SCRIPT_SUFFIXES,
    ShellSyntaxError,
    may_carry_options,
    parse_shell,
    shell_nodes,
    word_text,
)
from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from pydantic import JsonValue


_SHELLS: Final = frozenset({"sh", "bash", "dash", "zsh", "shell"})
_TOOL_FILE: Final[re.Pattern[str]] = re.compile(
    r"https://[\w.-]+(?::\d+)?/(?:\S*/releases/(?:latest/)?download/\S+"
    r"|\S*\.(?:tar|tgz|txz|tbz2?|tar\.\w+|zip|deb|rpm|apk|pkg|dmg|whl|jar|AppImage)(?:\?\S*)?$)"
)
_SAVES: Final[re.Pattern[str]] = re.compile(r"--output(?:=.*)?|--remote-name|-[fisSLkgv#0-9]*[oO].*")
_NOT_A_SINGLE_DOWNLOAD: Final[re.Pattern[str]] = re.compile(
    r"--(?:retry|config|head|request|upload-file|data[a-z-]*|json|form)(?:=.*)?|-[fisSLkgv#0-9]*[KIXTdF].*"
    r"|(?:-[fisSLkgv#0-9]*o|--output=)(?:-|/dev/(?:null|stdout))"
)
_OUTPUT_FLAG: Final[re.Pattern[str]] = re.compile(r"--output|-[fisSLkgv#0-9]*o")
_UNRESOLVED_MAKE_VARIABLE: Final = "${SARJ_MAKE_UNKNOWN}"
_STDOUT: Final = frozenset({"-", "/dev/null", "/dev/stdout"})
_RETRY_NAME: Final[re.Pattern[str]] = re.compile(r"retr(?:y|ies)")
_EXAMPLE_PATH = "install-tool.sh"
_EXAMPLE = """#!/usr/bin/env bash
set -euo pipefail
curl -fsSL https://github.com/example/tool/releases/download/v1.4.0/tool.tar.gz -o tool.tar.gz
echo "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef  tool.tar.gz" | sha256sum --check
"""


@final
class RequireDownloadRetry(Rule):
    id = "require-download-retry"
    documentation = RuleMeta(
        code="SARJ343",
        default_level=DefaultLevel.WARNING,
        summary="Retry the download of a tool or package.",
        rationale=(
            "curl tries once by default. Release hosts now and then answer 502 or 504 or cut a transfer short, and "
            "then one lost request fails the whole build, deploy or machine setup, which somebody has to start again."
        ),
        remediation=(
            "Add --retry 5 --retry-all-errors. --retry alone covers timeouts and the HTTP statuses 408, 429, 500, "
            "502, 503 and 504, but not a transfer that is cut off. Keep the checksum check after the download. "
            "--retry-all-errors needs curl 7.71 or newer."
        ),
        category=RuleCategory.CORRECTNESS,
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
            "Reports a curl call that saves a file whose literal https URL is a release download or ends in an archive or package suffix. A URL held in a variable is not followed.",
            "Skips output to stdout or a pipe, because a retry would send the first bytes twice, output to /dev/null, HEAD requests, uploads and calls that name a method or send data.",
            "Skips calls whose options come from an array, an unquoted expansion or --config, and calls inside a while or until loop, or a for or while-read loop that sleeps, breaks, or returns or exits without an error.",
            "Skips a script, workflow step or RUN instruction that itself runs a command with retry or retries in its name, since that wrapper may run the download. A function that is called from a retry loop elsewhere is still reported.",
            "A retry set in .curlrc and a second curl after || are not seen, so those downloads are still reported.",
            "wget is not read: it already repeats a dropped connection by default. Exec-form RUN lines, heredocs in shell scripts and Terraform templates are not read either.",
            "In a RUN instruction or a folded workflow scalar the finding can point to the start of the command.",
        ),
        references=("https://curl.se/docs/manpage.html#--retry-all-errors",),
        examples={
            "single-attempt": RuleExample(
                title="One failed request ends the script",
                outcome=ExpectedOutcome.MATCH,
                files={_EXAMPLE_PATH: _EXAMPLE},
                focus_path=_EXAMPLE_PATH,
                expected_count=1,
                public=True,
            ),
            "retried": RuleExample(
                title="curl repeats a failed or cut-off download",
                outcome=ExpectedOutcome.NO_MATCH,
                files={_EXAMPLE_PATH: _EXAMPLE.replace("curl -fsSL ", "curl -fsSL --retry 5 --retry-all-errors ")},
                focus_path=_EXAMPLE_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if "curl" not in source or "https://" not in source:
            return []
        return [
            Finding(
                path,
                line,
                self.documentation.code,
                "This download is tried once, so one failed request ends the build or deploy. "
                "Add --retry 5 --retry-all-errors.",
            )
            for line in sorted(set(_lines(path, source)))
        ]


def _lines(path: Path, source: str) -> Iterator[int]:
    if path.suffix.casefold() in SHELL_SCRIPT_SUFFIXES:
        yield from _single_attempts(source)
        return
    parts = path.parts
    relative = "/".join(parts[parts.index(".github") :]) if ".github" in parts else path.name
    try:
        blocks = execution_blocks(relative, source)
    except ProgramProjectionError, yaml.YAMLError:
        return
    for block in blocks:
        command = (block.runtime_shell or block.interpreter).split(maxsplit=1)
        if not block.argv and command and PurePosixPath(command[0]).name in _SHELLS:
            first = block.source_line or block.line
            script = WORKFLOW_EXPRESSION_RE.sub("${expression}", block.source).replace(
                f'"{_UNRESOLVED_MAKE_VARIABLE}"', _UNRESOLVED_MAKE_VARIABLE
            )
            yield from (first + line - 1 for line in _single_attempts(script))


def _single_attempts(source: str) -> Iterator[int]:
    if "curl" not in source:
        return
    try:
        nodes = list(shell_nodes(dict(parse_shell(source))))
    except ShellSyntaxError:
        return
    calls = [(node, _words(node)) for node in nodes]
    if any(words and _RETRY_NAME.search(PurePosixPath(words[0]).name) for _, words in calls):
        return
    repeated = {id(inner) for node in nodes if _repeats(node) for inner in shell_nodes(node)}
    for node, words in calls:
        match node:
            case {"Args": list() as arguments, "Pos": {"Line": int(line)}} if (
                id(node) not in repeated and _single_download(words) and not _has_unknown_options(arguments)
            ):
                yield line
            case _:
                continue


def _repeats(node: Mapping[str, JsonValue]) -> bool:
    match node:
        case {"Type": "WhileClause", "Cond": condition} if not _walks_a_list(condition):
            return True
        case {"Type": "WhileClause" | "ForClause"}:
            return any(map(_ends_loop, map(_words, shell_nodes(dict(node)))))
        case _:
            return False


def _walks_a_list(condition: JsonValue) -> bool:
    return any(_words(node)[:1] == ("read",) or _is_argument_count(node) for node in shell_nodes(condition))


def _is_argument_count(node: Mapping[str, JsonValue]) -> bool:
    match node:
        case {"Type": "ParamExp", "Param": {"Value": "#"}}:
            return True
        case _:
            return False


def _ends_loop(words: Sequence[str]) -> bool:
    match words:
        case ["sleep" | "break", *_] | ["return" | "exit"] | ["return" | "exit", "0"]:
            return True
        case _:
            return False


def _has_unknown_options(arguments: Sequence[JsonValue]) -> bool:
    return any(
        may_carry_options(argument) and not _OUTPUT_FLAG.fullmatch(word_text(before))
        for before, argument in pairwise(arguments)
    )


def _single_download(words: Sequence[str]) -> bool:
    return (
        bool(words)
        and PurePosixPath(words[0]).name == "curl"
        and any(map(_TOOL_FILE.match, words[1:]))
        and any(map(_SAVES.fullmatch, words[1:]))
        and not any(map(_NOT_A_SINGLE_DOWNLOAD.fullmatch, words[1:]))
        and not any(_OUTPUT_FLAG.fullmatch(flag) and value in _STDOUT for flag, value in pairwise(words))
    )


def _words(node: Mapping[str, JsonValue]) -> tuple[str, ...]:
    match node:
        case {"Type": "CallExpr", "Args": list() as arguments}:
            words = tuple(map(word_text, arguments))
        case _:
            return ()
    try:
        return unwrap_command(words)
    except UnprovableCommandError:
        return words
