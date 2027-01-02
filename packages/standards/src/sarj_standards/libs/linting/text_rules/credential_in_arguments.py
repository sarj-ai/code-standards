from dataclasses import dataclass
from pathlib import PurePosixPath
import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_standards.libs.linting.devops_programs import ProgramProjectionError, execution_blocks
from sarj_standards.libs.linting.shell_ast import (
    SHELL_SCRIPT_SUFFIXES,
    ShellSyntaxError,
    command_words,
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

    from pydantic import JsonValue, NonNegativeInt


_TRIGGER: Final[re.Pattern[str]] = re.compile(r"curl|--header")
_CREDENTIAL_HEADER: Final[re.Pattern[str]] = re.compile(
    r"(?!x-aws-ec2-metadata-token\b|(?:[a-z0-9]+-)*(?:csrf|xsrf|page)-?token\b)"
    r"(?:(?:proxy-)?authorization|(?:[a-z0-9]+-)*(?:api-?key|token|secret|password))\s*:",
    re.IGNORECASE,
)
_CURL_HEADER: Final[re.Pattern[str]] = re.compile(r"(?:-[#0-9BfgGiIjJkLnNOpqRsSvZ]*H|--header)(.*)", re.DOTALL)
_LONG_HEADER: Final[re.Pattern[str]] = re.compile(r"--header(?:=(.*))?", re.DOTALL)
_HEREDOC: Final[re.Pattern[str]] = re.compile(
    r"(?:\b(\w+)[ \t]*=[ \t]*)?<<-?(\w+)[ \t]*\n(.*?)^[ \t]*\2\b", re.DOTALL | re.MULTILINE
)
_PROSE_ATTRIBUTES: Final = frozenset({"description", "value"})
_TERRAFORM_NAME: Final = "TERRAFORM_VALUE"
_TERRAFORM_VALUE: Final[re.Pattern[str]] = re.compile(r"(?<!\$)\$\{(?:[^{}]|\{[^{}]*\})*\}|(?<!%)%\{[^{}]*\}")
_ESCAPED_TEMPLATE: Final[re.Pattern[str]] = re.compile(r"([$%])\1\{")
_ONE_JOB_PARTS: Final = frozenset({".github", "ci"})
_BUILTINS: Final = frozenset({"echo", "printf", "set"})
_SCRIPT_ADVICE: Final = (
    "For curl, pipe the header in: printf 'Authorization: Bearer %s\\n' \"$TOKEN\" | curl -H @- ... "
    "When standard input is taken, Bash can use -H @<(printf ...) on the curl command itself."
)
_RECIPE_ADVICE: Final = (
    "Export the variable. For curl, pipe the header in: "
    "printf 'Authorization: Bearer %s\\n' \"$$TOKEN\" | curl -H @- ..."
)
_EXAMPLE_PATH = "list-calls.sh"
_EXAMPLE = """#!/usr/bin/env bash
set -euo pipefail
curl -fsS -H "Authorization: Bearer $API_TOKEN" https://api.example.com/calls
"""


@dataclass(frozen=True, slots=True, kw_only=True)
class _Script:
    source: str
    lines_before: NonNegativeInt = 0
    advice: str = _SCRIPT_ADVICE


@final
class CredentialInArguments(Rule):
    id = "credential-in-arguments"
    documentation = RuleMeta(
        code="SARJ363",
        default_level=DefaultLevel.WARNING,
        summary="Keep tokens and passwords out of a command's arguments.",
        rationale=(
            "Every user of a machine can read the arguments of every running program, with ps or in /proc, and "
            "monitoring agents copy them into logs. The environment of a program and its standard input are "
            "private to its user."
        ),
        remediation=(
            "For curl, pipe the header in with the shell's own printf: "
            "printf 'Authorization: Bearer %s\\n' \"$TOKEN\" | curl -H @- URL. When the request body already uses "
            "standard input, write -H @<(printf ...) on the curl command itself. That needs Bash, and it fails in "
            "an array and behind sudo. docker exec and kubectl exec need -i to pass the header on, and a shell retry "
            "function can read it only once, so use curl --retry. Give another program its token in the environment or on standard input. "
            "In a Makefile, export the variable and write $$TOKEN, because Make puts the value of $(TOKEN) into the "
            "arguments of the shell. In Terraform local-exec, pass the value through environment."
        ),
        category=RuleCategory.SECURITY,
        languages=frozenset({Language.SHELL}),
        file_patterns=("**/*.sh", "**/*.bash", "**/Makefile", "**/*.tf", "**/*.sh.tftpl"),
        limitations=(
            "Skips folders named .github and ci, whose jobs usually have a machine of their own. Workflow, Cloud Build, Kubernetes and Dockerfile commands are not read.",
            "Reads the -H and --header options of curl, also behind a launcher such as sudo, retry or docker exec, and of functions in the same file that hand their arguments to curl. For other programs, reads only --header. An array that holds such an option is reported where it is written.",
            "A header counts when it is Authorization or its name ends in api-key, token, secret or password, except CSRF and page tokens and the session token of the AWS metadata service. The name of a variable is not used.",
            "Does not report a value that the same script sets to fixed text only, such as a wrong token in a test, unless the script sources another file after that. A Makefile default such as KEY ?= text counts as fixed.",
            "Does not report curl --user or --oauth2-bearer, which curl blanks soon after it starts, credentials in a URL, a request body or a --env option, or a password option of other programs.",
            "Does not report a whole header kept in a variable, options added with set -- or ${NAME:+...}, or commands inside a quoted string or a heredoc.",
            "In Terraform, reads the shell text of heredocs, except those assigned directly to description or value. An inserted Terraform value counts as a variable.",
        ),
        references=("https://cwe.mitre.org/data/definitions/214.html", "https://curl.se/docs/manpage.html#-H"),
        examples={
            "argument": RuleExample(
                title="The token is visible in the process list",
                outcome=ExpectedOutcome.MATCH,
                files={_EXAMPLE_PATH: _EXAMPLE},
                focus_path=_EXAMPLE_PATH,
                expected_count=1,
                public=True,
            ),
            "private-pipe": RuleExample(
                title="curl reads the header from a private pipe",
                outcome=ExpectedOutcome.NO_MATCH,
                files={
                    _EXAMPLE_PATH: _EXAMPLE.replace(
                        'curl -fsS -H "Authorization: Bearer $API_TOKEN"',
                        "printf 'Authorization: Bearer %s\\n' \"$API_TOKEN\" | curl -fsS -H @-",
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
        if not _ONE_JOB_PARTS.isdisjoint(path.parts) or not _TRIGGER.search(source):
            return []
        return [
            Finding(
                path,
                script.lines_before + line,
                self.documentation.code,
                f"Other users of the machine can read this credential in the process list. {script.advice}",
            )
            for script in _scripts(path, source)
            for line in _exposed_lines(script.source)
        ]


def _scripts(path: Path, source: str) -> list[_Script]:
    name = path.name.casefold()
    if path.suffix.casefold() in SHELL_SCRIPT_SUFFIXES:
        return [_Script(source=source)]
    if name.endswith(".sh.tftpl"):
        return [_Script(source=_rendered(source))]
    if name.endswith(".tf"):
        return [
            _Script(source=_rendered(heredoc[3]), lines_before=source.count("\n", 0, heredoc.start(3)))
            for heredoc in _HEREDOC.finditer(source)
            if heredoc[1] not in _PROSE_ATTRIBUTES
        ]
    return _recipes(path, source) if name == "makefile" else []


def _recipes(path: Path, source: str) -> list[_Script]:
    try:
        blocks = execution_blocks(path.name, source)
    except ProgramProjectionError:
        return []
    return [
        _Script(source=block.source, lines_before=(block.source_line or block.line) - 1, advice=_RECIPE_ADVICE)
        for block in blocks
    ]


def _rendered(template: str) -> str:
    values = _TERRAFORM_VALUE.sub(
        lambda match: (f"${{{_TERRAFORM_NAME}}}" if match[0].startswith("$") else "") + "\n" * match[0].count("\n"),
        template,
    )
    return _ESCAPED_TEMPLATE.sub(r"\1{", values)


def _exposed_lines(source: str) -> Iterator[int]:
    if not _TRIGGER.search(source):
        return
    try:
        nodes = list(shell_nodes(dict(parse_shell(source))))
    except ShellSyntaxError:
        return
    functions = {name: _receivers(node) for node in nodes if (name := _function_name(node)) is not None}
    fixed = _fixed_names(nodes)
    yield from (line for node in nodes if (line := _exposed_line(node, functions, fixed)) is not None)


def _exposed_line(
    node: Mapping[str, JsonValue], functions: Mapping[str, frozenset[str]], fixed: AbstractSet[str]
) -> int | None:
    match node:
        case {"Type": "CallExpr", "Args": list() as arguments, "Pos": {"Line": int(line)}}:
            return line if _call_exposes(command_words(node), arguments, functions, fixed) else None
        case {"Array": {"Elems": list() as elements}, "Name": {"Pos": {"Line": int(line)}}}:
            words = [element["Value"] for element in elements if isinstance(element, dict) and "Value" in element]
            return line if _passes_credential(words, _CURL_HEADER, fixed) else None
        case _:
            return None


def _call_exposes(
    words: Sequence[str],
    arguments: Sequence[JsonValue],
    functions: Mapping[str, frozenset[str]],
    fixed: AbstractSet[str],
) -> bool:
    if not words or words[0] in _BUILTINS:
        return False
    curl = next((index for index, word in enumerate(words) if _is_curl(word)), None)
    receivers = functions.get(words[0])
    if receivers is not None and not (receivers if curl else "curl" in receivers):
        return False
    options = arguments[len(arguments) - len(words) + (curl or 0) + 1 :]
    reads_curl_options = curl is not None or receivers is not None
    return _passes_credential(options, _CURL_HEADER if reads_curl_options else _LONG_HEADER, fixed)


def _passes_credential(options: Sequence[JsonValue], header: re.Pattern[str], fixed: AbstractSet[str]) -> bool:
    for index, option in enumerate(options):
        if (match := header.fullmatch(word_text(option))) is None:
            continue
        value = option if match[1] else next(iter(options[index + 1 : index + 2]), None)
        text = match[1] or word_text(value)
        if _CREDENTIAL_HEADER.match(text) and _is_variable(value, fixed):
            return True
    return False


def _is_variable(value: JsonValue, fixed: AbstractSet[str]) -> bool:
    return (
        _TERRAFORM_NAME in word_text(value)
        or any(node.get("Type") == "CmdSubst" for node in shell_nodes(value))
        or any(name not in fixed for name in read_names(value))
    )


def _is_curl(word: str) -> bool:
    return PurePosixPath(word).name == "curl"


def _function_name(node: Mapping[str, JsonValue]) -> str | None:
    match node:
        case {"Type": "FuncDecl", "Name": {"Value": str(name)}}:
            return name
        case _:
            return None


def _receivers(function: Mapping[str, JsonValue]) -> frozenset[str]:
    calls = (
        (command_words(node), node.get("Args"))
        for node in shell_nodes(dict(function))
        if node.get("Type") == "CallExpr"
    )
    return frozenset(
        "curl" if any(map(_is_curl, words)) else words[0]
        for words, arguments in calls
        if words and words[0] not in _BUILTINS and not {"@", "*"}.isdisjoint(read_names(arguments))
    )


def _fixed_names(nodes: Sequence[Mapping[str, JsonValue]]) -> frozenset[str]:
    fixed: set[str] = set()
    changing: set[str] = set()
    for node in nodes:
        match node:
            case {"Name": {"Value": str(name)}, "Value": {"Parts": list()} as value}:
                (fixed if word_text(value) and not _is_variable(value, frozenset()) else changing).add(name)
            case {"Name": {"Value": str(name)}, "Items": list() as items}:
                (changing if any(_is_variable(item, frozenset()) for item in items) else fixed).add(name)
            case {"Type": "CallExpr"}:
                words = command_words(node)
                if words[:1] in {("source",), (".",)}:
                    changing.update(fixed)
                    fixed.clear()
                if words[:1] == ("read",):
                    changing.update(words[1:])
            case _:
                continue
    return frozenset(fixed - changing)
