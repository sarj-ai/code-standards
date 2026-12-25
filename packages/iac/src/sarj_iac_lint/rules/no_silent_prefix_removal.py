import re
from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import located_tokens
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
    from collections.abc import Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Token


_CUTS = frozenset({"replace", "trimprefix"})
_SCHEME = re.compile(r'"[a-z][a-z0-9+.-]*://')
_OPENING = frozenset("([{")
_CLOSING = frozenset(")]}")


@final
class NoSilentPrefixRemoval(Rule):
    id = "no-silent-prefix-removal"
    code = "SARJ273"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Take a host or name out of an address with regex() or an output, not replace() or trimprefix().",
        rationale=(
            "replace() and trimprefix() return the text unchanged when the prefix is not in it, and validate and plan "
            "accept that. An http:// address then reaches a field that expects a host name, and a resource name in "
            "another format reaches a field that expects its last part. regex() fails the plan when the text does not "
            "match."
        ),
        remediation=(
            'Write regex("^https://(.+)$", var.url)[0] for the part after a scheme. When a module builds the long name '
            "itself, add an output with the short name and read that. If a text without the prefix is valid too, test "
            "it with startswith() first."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only literals that start with a scheme such as https:// or gs://, and trimprefix() of a path on a module output.",
            "A call is allowed when the file tests the same value and prefix with startswith().",
            "Prefixes held in variables or locals, and calls inside a string or a heredoc, are not read.",
            "Whether the value can arrive without the prefix is not checked, for example when a variable validates it.",
        ),
        examples={
            "host-from-url": RuleExample(
                title="An http:// address would be used as the host name",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": 'locals {\n  host = replace(var.api_url, "https://", "")\n}\n'},
                focus_path="main.tf",
                expected_count=1,
                public=True,
                scenario="host",
            ),
            "matched-host": RuleExample(
                title="The plan fails when the address has another scheme",
                outcome=ExampleOutcome.NO_MATCH,
                files={"main.tf": 'locals {\n  host = regex("^https://(.+)$", var.api_url)[0]\n}\n'},
                focus_path="main.tf",
                expected_count=0,
                public=True,
                scenario="host",
            ),
            "undone-module-name": RuleExample(
                title="The caller takes apart a name that the module built",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": "locals {\n"
                    '  dataset = trimprefix(module.logs.dataset, "projects/${var.project}/datasets/")\n'
                    "}\n"
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
                scenario="module",
            ),
            "module-short-name": RuleExample(
                title="The module returns the short name too",
                outcome=ExampleOutcome.NO_MATCH,
                files={"main.tf": "locals {\n  dataset = module.logs.dataset_name\n}\n"},
                focus_path="main.tf",
                expected_count=0,
                public=True,
                scenario="module",
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf" or not any(f"{cut}(" in source for cut in _CUTS):
            return []
        tokens = located_tokens(source)
        tested = {
            tuple(arguments[:2])
            for index in range(len(tokens))
            if (arguments := _arguments(tokens, index, frozenset({"startswith"})))
        }
        return [
            Diagnostic(
                path,
                tokens[index].line,
                tokens[index].col,
                self.code,
                f"{tokens[index].text}() returns the text unchanged, without an error, when the prefix is not in it; "
                "match it with regex() or read an output that has the short name",
                severity=DefaultLevel.WARNING,
            )
            for index in range(len(tokens))
            if (arguments := _arguments(tokens, index, _CUTS))
            and tuple(arguments[:2]) not in tested
            and _removes_prefix(tokens[index].text, arguments)
        ]


def _removes_prefix(function: str, arguments: Sequence[str]) -> bool:
    match arguments:
        case [_, prefix, *_] if _SCHEME.match(prefix):
            return True
        case [value, prefix] if function == "trimprefix":
            return value.startswith("module.") and prefix.startswith('"') and prefix.endswith('/"')
        case _:
            return False


def _arguments(tokens: Sequence[Token], index: int, functions: frozenset[str]) -> list[str]:
    if tokens[index].text not in functions or index + 1 >= len(tokens) or tokens[index + 1].text != "(":
        return []
    arguments = [""]
    depth = 0
    for token in tokens[index + 2 :]:
        if depth == 0 and token.text == ")":
            return [argument for argument in arguments if argument]
        if depth == 0 and token.text == ",":
            arguments.append("")
            continue
        depth += (token.text in _OPENING) - (token.text in _CLOSING)
        arguments[-1] += token.text
    return []
