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
_PATH = re.compile(r'"(?=.*\w).*/"')
_REFERENCE = re.compile(r"(?:one\()?(?:each|local|module|var)\.[^()?]*\)?")
_MODULE = ("module.", "one(module.")
_CUT_AWAY = ('""', '"/')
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
            "another format reaches a field that expects its last part. regex() stops with an error when the text does "
            "not match: in the plan, or in the apply when the value is only known then."
        ),
        remediation=(
            'Write regex("^https://(.+)$", var.url)[0] for the part after a scheme, and put it into a text for a mapped '
            'path: "/assets/${regex("^gs://bucket/(.+)$", var.uri)[0]}". When a module builds the long name itself, add '
            "an output with the short name and read that. If a text without the prefix is valid too, such as an empty "
            'default, test it with startswith() first. For either scheme, match "^https?://(.+)$".'
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only prefixes that start with a scheme such as https:// or gs://, and trimprefix() of a path on a module output.",
            "Only variables, locals, each and module outputs: providers may return an attribute with or without a scheme.",
            "replace() counts only when it removes the text or puts a path there, not when it swaps one address for another.",
            "A call is allowed when the file tests the same value and prefix with startswith(). Other tests are not seen.",
            "A cut whose result is cut again is not reported, because it may accept several prefixes.",
            "Calls inside a string or a heredoc, prefixes in variables or locals, and .tf.json files are not read.",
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
                title="An address with another scheme is an error",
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
            if not (index > 1 and tokens[index - 2].text in _CUTS)
            and (arguments := _arguments(tokens, index, _CUTS))
            and tuple(arguments[:2]) not in tested
            and _removes_prefix(tokens[index].text, arguments)
        ]


def _removes_prefix(function: str, arguments: Sequence[str]) -> bool:
    match function, arguments:
        case "replace", [value, prefix, replacement]:
            return bool(_REFERENCE.fullmatch(value) and _SCHEME.match(prefix)) and replacement.startswith(_CUT_AWAY)
        case "trimprefix", [value, prefix] if _REFERENCE.fullmatch(value):
            return bool(_SCHEME.match(prefix) or (value.startswith(_MODULE) and _PATH.fullmatch(prefix)))
        case _:
            return False


def _arguments(tokens: Sequence[Token], index: int, functions: frozenset[str]) -> list[str]:
    if tokens[index].text not in functions or index + 1 >= len(tokens) or tokens[index + 1].text != "(":
        return []
    arguments = [""]
    depth = 0
    for position in range(index + 2, len(tokens)):
        token = tokens[position]
        if depth == 0 and token.text == ")":
            return [argument for argument in arguments if argument]
        if depth == 0 and token.text == ",":
            arguments.append("")
            continue
        depth += (token.text in _OPENING) - (token.text in _CLOSING)
        arguments[-1] += token.text
    return []
