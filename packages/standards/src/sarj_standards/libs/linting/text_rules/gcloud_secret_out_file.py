from itertools import pairwise
from pathlib import PurePosixPath
import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint.interpreter_argv import UnprovableCommandError, unwrap_command

from sarj_standards.libs.linting.devops_programs import ProgramProjectionError, execution_blocks
from sarj_standards.libs.linting.shell_ast import (
    SHELL_SCRIPT_SUFFIXES,
    ShellSyntaxError,
    parse_shell,
    read_names,
    shell_nodes,
    word_text,
)
from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence, Set as AbstractSet
    from pathlib import Path

    from pydantic import JsonValue


_REPLACES_FILE: Final = frozenset({">", ">|", "&>"})
_PRIVATE_UMASK: Final[re.Pattern[str]] = re.compile(r"0?[0-7]?[67]{2}|(?:u=[rwx]*,)?(?:go|og|g=,o)=|(?:go|og)-rwx?")
_NOT_A_FILE: Final[re.Pattern[str]] = re.compile(r"/dev/(?:null|tty|std(?:in|out|err)|fd/.*)")
_EXAMPLE_PATH = "pull-secrets.sh"
_EXAMPLE = """#!/usr/bin/env bash
set -euo pipefail
gcloud secrets versions access latest --secret=api-env --project=example > .env
"""


@final
class GcloudSecretOutFile(Rule):
    id = "gcloud-secret-out-file"
    documentation = RuleMeta(
        code="SARJ345",
        default_level=DefaultLevel.WARNING,
        summary="Save a gcloud secret with --out-file, not a redirect.",
        rationale=(
            "The shell empties the target of a redirect before gcloud runs, so an expired login or a missing "
            "permission wipes the previous file and leaves an empty one that later steps accept. With the usual "
            "umask every user of the machine can also read the new file."
        ),
        remediation=(
            "Replace the redirect with --out-file=PATH. gcloud then writes the secret unchanged, only after it has "
            "read it, and gives a new or existing file mode 600."
        ),
        category=RuleCategory.SECURITY,
        languages=frozenset({Language.SHELL}),
        file_patterns=("**/*.sh", "**/*.bash", "**/Makefile"),
        limitations=(
            "Reads shell scripts and Makefiles only. Workflow, Cloud Build and Dockerfile steps start with an empty disk of their own, and a later step with another user may need to read the file.",
            "Reports a redirect on the gcloud command itself. A pipe, a redirect around a group or function, an appending redirect, a target built from a positional parameter such as $1, and gcloud options between secrets, versions and access are not reported.",
            "Skips the whole script or recipe line when any command in it sets a umask such as 077, and a target that comes from mktemp in the same script, because the file is then already private. Under a private umask a failed read still empties the old file.",
            "Skips calls with --format, which can change what is written.",
            "A file that another user or a container has to read needs an explicit chmod after --out-file.",
        ),
        references=("https://docs.cloud.google.com/sdk/gcloud/reference/secrets/versions/access",),
        examples={
            "redirect": RuleExample(
                title="A failed read leaves an empty file",
                outcome=ExpectedOutcome.MATCH,
                files={_EXAMPLE_PATH: _EXAMPLE},
                focus_path=_EXAMPLE_PATH,
                expected_count=1,
                public=True,
            ),
            "out-file": RuleExample(
                title="gcloud writes a private file after it has read the secret",
                outcome=ExpectedOutcome.NO_MATCH,
                files={_EXAMPLE_PATH: _EXAMPLE.replace("> .env", "--out-file=.env")},
                focus_path=_EXAMPLE_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if "gcloud" not in source or "secrets" not in source:
            return []
        return [
            Finding(
                path,
                line,
                self.documentation.code,
                "This redirect empties the file even when gcloud cannot read the secret, and other users can read "
                "the result. Use --out-file=PATH instead.",
            )
            for line in _lines(path, source)
        ]


def _lines(path: Path, source: str) -> Iterator[int]:
    if path.suffix.casefold() in SHELL_SCRIPT_SUFFIXES:
        yield from _redirected_secrets(source)
        return
    if path.name != "Makefile":
        return
    try:
        blocks = execution_blocks(path.name, source)
    except ProgramProjectionError:
        return
    for block in blocks:
        first = block.source_line or block.line
        yield from (first + line - 1 for line in _redirected_secrets(block.source))


def _redirected_secrets(source: str) -> Iterator[int]:
    if "gcloud" not in source:
        return
    try:
        nodes = list(shell_nodes(dict(parse_shell(source))))
    except ShellSyntaxError:
        return
    if any(map(_sets_private_umask, map(_words, nodes))):
        return
    private = _private_names(nodes)
    for node in nodes:
        match node:
            case {"Cmd": {"Pos": {"Line": int(line)}} as command, "Redirs": list() as redirections} if _prints_secret(
                _words(command)
            ) and any(_replaces_shared_file(redirection, private) for redirection in redirections):
                yield line
            case _:
                continue


def _sets_private_umask(words: Sequence[str]) -> bool:
    return words[:1] == ("umask",) and any(map(_PRIVATE_UMASK.fullmatch, words[1:]))


def _private_names(nodes: Sequence[Mapping[str, JsonValue]]) -> frozenset[str]:
    names: set[str] = set()
    for node in nodes:
        match node:
            case {"Name": {"Value": str(name)}, "Value": {"Parts": list()} as value} if _private_or_unknown(
                value, names
            ):
                names.add(name)
            case _:
                continue
    return frozenset(names)


def _private_or_unknown(value: JsonValue, private: AbstractSet[str]) -> bool:
    return any(name in private or name.isdecimal() for name in read_names(value)) or any(
        words and PurePosixPath(words[0]).name == "mktemp" for words in map(_words, shell_nodes(value))
    )


def _prints_secret(words: Sequence[str]) -> bool:
    return (
        bool(words)
        and PurePosixPath(words[0]).name == "gcloud"
        and ("secrets", "versions") in pairwise(words)
        and ("versions", "access") in pairwise(words)
        and not any(word.startswith(("--out-file", "--format")) for word in words)
    )


def _replaces_shared_file(redirection: JsonValue, private: frozenset[str]) -> bool:
    match redirection:
        case {"N": {"Value": str(descriptor)}} if descriptor != "1":
            return False
        case {"Word": {"Parts": [{"Type": "ProcSubst"}, *_]}}:
            return False
        case {"Op": str(operator), "Word": {"Parts": list()} as target} if operator in _REPLACES_FILE:
            return not _NOT_A_FILE.fullmatch(word_text(target)) and not _private_or_unknown(target, private)
        case _:
            return False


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
