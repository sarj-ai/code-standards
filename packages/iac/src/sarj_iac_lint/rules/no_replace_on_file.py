import re
from typing import TYPE_CHECKING, Literal, final, override

from sarj_iac_lint._hcl import literal_string, located_tokens
from sarj_iac_lint.rule_base import (
    AutofixPolicy,
    DefaultLevel,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
)


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Token


_CALL_LENGTH = 2
_REGEX_SYNTAX = re.compile(r"\\[A-Za-z]|\[:\w+:\]|\(\?\w+\)|\{\d+(?:,\d*)?\}")
_WORD = re.compile(r"\w")


@final
class NoReplaceOnFile(Rule):
    id = "no-replace-on-file"
    code = "SARJ260"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Fill in a repository file with templatefile() instead of replace().",
        rationale=(
            "replace() returns the text unchanged when the search string is not in it. After an edit to the file, a "
            "replacement can stop matching and the plan still succeeds, so the placeholder or the old value is "
            "deployed. templatefile() fails when the template names a variable that is not passed, and the file "
            "itself shows which parts vary."
        ),
        remediation=(
            "Write each varying part of the file as ${name} and pass the values to templatefile(). Escape other ${ and "
            "%{ sequences as $${ and %%{. The file can keep its name, so YAML and JSON linters still read it. Text "
            "that every caller replaces the same way belongs in the file. When another tool reads the same file, decode it with yamldecode() or "
            "jsondecode() and set the changed fields instead."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only replace() directly around file(), or around other replace() calls on it, in native .tf files.",
            "A chain of nested replace() calls on one file is reported once.",
            "A file read into a local and replaced elsewhere is not followed.",
            (
                "A search text without a letter or digit is allowed: normalizing whitespace, escaping quotes and "
                "stripping comments apply to whatever the file contains."
            ),
            "Calls inside a string interpolation or a heredoc are not read.",
        ),
        examples={
            "patched-config-file": RuleExample(
                title="A renamed placeholder would be deployed as it is",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": "locals {\n"
                    '  config = replace(file("${path.module}/loki.yaml"), "BUCKET_NAME", var.bucket_name)\n'
                    "}\n"
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "rendered-template": RuleExample(
                title="A variable that is not passed fails the plan",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": "locals {\n"
                    '  config = templatefile("${path.module}/loki.yaml", { bucket_name = var.bucket_name })\n'
                    "}\n"
                },
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf" or "replace" not in source or "file" not in source:
            return []
        return [
            Diagnostic(
                path,
                call.line,
                call.col,
                self.code,
                "replace() on file() changes nothing, without an error, once its search text is gone from the file; "
                "render the file with templatefile()",
                severity=DefaultLevel.WARNING,
            )
            for call in _replaced_files(located_tokens(source))
        ]


def _replaced_files(tokens: Sequence[Token]) -> Iterator[Token]:
    for index in range(len(tokens)):
        if _is_call(tokens, index, "file") and (call := _content_replacement(tokens, index)) is not None:
            yield call


def _content_replacement(tokens: Sequence[Token], index: int) -> Token | None:
    start = index
    while start >= _CALL_LENGTH and _is_call(tokens, start - _CALL_LENGTH, "replace"):
        search = _call_end(tokens, start) + 1
        if search + 1 >= len(tokens) or tokens[search].text != ",":
            return None
        start -= _CALL_LENGTH
        if _names_content(tokens[search + 1].text):
            return tokens[start]
    return None


def _is_call(tokens: Sequence[Token], index: int, function: Literal["file", "replace"]) -> bool:
    return [token.text for token in tokens[index : index + _CALL_LENGTH]] == [function, "("]


def _call_end(tokens: Sequence[Token], index: int) -> int:
    depth = 0
    for position in range(index + 1, len(tokens)):
        depth += (tokens[position].text == "(") - (tokens[position].text == ")")
        if depth == 0:
            return position
    return len(tokens)


def _names_content(search: str) -> bool:
    text = literal_string(search)
    if text is None:
        return True
    if text.startswith("/") and text.endswith("/"):
        text = _REGEX_SYNTAX.sub("", text)
    return _WORD.search(text) is not None
