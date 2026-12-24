from __future__ import annotations

from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import literal_string, tokens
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
from sarj_iac_lint.rules._expressions import expressions, type_text, variables
from sarj_iac_lint.rules._literal_policy import balanced_blocks, local_collections
from sarj_iac_lint.rules._module_readers import calls
from sarj_iac_lint.terraform import TerraformSession


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from sarj_iac_lint._hcl import Block

_EMPTY_SESSION = TerraformSession({})
_LOOKUP_ARGUMENTS = 3
_PAIR = 2
_INDEX_TOKENS = 4
_BAGS = frozenset({"map(string)", "map(any)"})
_DECODED = ("jsondecode", "(", "file", "(")
_DECODED_FILE = "jsondecode(file(...))"
_KEYWORDS = frozenset({"null", "true", "false"})
_EMPTY_COLLECTIONS = frozenset({("{", "}"), ("[", "]")})


@final
class NoLiteralKeyOptionBag(Rule):
    id = "no-literal-key-option-bag"
    code = "SARJ250"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary="Declare the keys of a map read by hand-typed keys as object attributes.",
        rationale=(
            'lookup(var.bag, "key", default), contains(keys(var.bag), "key") and try(var.bag["key"], default) '
            "on a map(string) or decoded JSON file turn a misspelt key into the default without any error, so a "
            "reviewed pin or setting is silently replaced."
        ),
        remediation=(
            "Type the variable as object({ key = string }) and let callers pass null for a key without a value, so "
            "Terraform rejects a caller that misspells the key. Terraform silently drops attributes the type does not "
            "declare, so optional() would hide the same mistake. Or read the key with an index that fails when it is "
            "missing."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reports 3-argument lookup() and 2-argument try(x[...]) reads with a string-literal key and a constant fallback, and contains(keys(...)) tests with a string-literal key, on a map(string) or map(any) variable declared in the same module directory without a validation block, and on jsondecode(file(...)) directly or through one local.",
            "Computed keys, whole-map use, 2-argument indexes and reads inside validation, precondition and postcondition blocks are not reported.",
        ),
        examples={
            "literal-lookup": RuleExample(
                title="A misspelt key silently takes the default",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": 'variable "image_digests" {\n  type    = map(string)\n  default = {}\n}\n'
                    'locals {\n  dashboard_image = lookup(var.image_digests, "dashboard", "latest")\n}\n'
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "object-attributes": RuleExample(
                title="Terraform requires every declared attribute",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": 'variable "image_digests" {\n  type = object({ dashboard = string })\n}\n'
                    "locals {\n  dashboard_image = var.image_digests.dashboard\n}\n"
                },
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    def __init__(self, *, session: TerraformSession = _EMPTY_SESSION) -> None:
        self.session = session

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf" or not any(name in source for name in ("lookup", "keys", "try")):
            return []
        try:
            top = balanced_blocks(source)
        except ValueError:
            return []
        reads = [
            (attribute, *read)
            for attribute, parts in expressions(block for block in top if block.type != "variable")
            for read in _reads(parts)
        ]
        if not reads:
            return []
        subjects = _bags(self.session.blocks(path) or top)
        findings: dict[tuple[int, str, str], Diagnostic] = {}
        for attribute, subject, key in reads:
            if subject in subjects and (attribute.line, subject, key) not in findings:
                findings[attribute.line, subject, key] = Diagnostic(
                    path,
                    attribute.line,
                    attribute.col,
                    self.code,
                    f'{subject} is read by the hand-typed key "{key}" with a fallback, so a misspelt key silently '
                    "takes the default; declare the keys as required object attributes, without optional(), or index "
                    "without a fallback",
                    severity=DefaultLevel.ERROR,
                )
        return list(findings.values())


def _bags(module: tuple[Block, ...]) -> frozenset[str]:
    return frozenset(
        {
            _DECODED_FILE,
            *(
                f"var.{name}"
                for name, block in variables(module).items()
                if type_text(block) in _BAGS and block.child("validation") is None
            ),
            *(f"local.{name}" for name, value in local_collections(module).items() if _decoded(tokens(value))),
        }
    )


def _decoded(parts: tuple[str, ...]) -> bool:
    return parts[: len(_DECODED)] == _DECODED and parts[-1:] == (")",)


def _reads(parts: tuple[str, ...]) -> Iterator[tuple[str, str]]:
    candidates = (
        *(
            (args[0], args[1])
            for args in calls(parts, "lookup")
            if len(args) == _LOOKUP_ARGUMENTS and _constant(args[2])
        ),
        *((args[0][2:-1], args[1]) for args in calls(parts, "contains") if len(args) == _PAIR and _keys(args[0])),
        *(
            (args[0][:1], args[0][2:-1])
            for args in calls(parts, "try")
            if len(args) == _PAIR and _constant(args[1]) and _indexed(args[0])
        ),
    )
    for subject, key in candidates:
        if (read := _read(subject, key)) is not None:
            yield read


def _keys(parts: tuple[str, ...]) -> bool:
    return parts[:2] == ("keys", "(") and parts[-1:] == (")",)


def _indexed(parts: tuple[str, ...]) -> bool:
    return len(parts) == _INDEX_TOKENS and parts[1::2] == ("[", "]")


def _constant(parts: tuple[str, ...]) -> bool:
    return parts in _EMPTY_COLLECTIONS or (
        len(parts) == 1 and (parts[0] in _KEYWORDS or parts[0].isdigit() or literal_string(parts[0]) is not None)
    )


def _read(subject: tuple[str, ...], key: tuple[str, ...]) -> tuple[str, str] | None:
    name = _subject(subject)
    literal = literal_string(key[0]) if len(key) == 1 else None
    return None if name is None or not literal or "${" in key[0] else (name, literal)


def _subject(parts: tuple[str, ...]) -> str | None:
    if len(parts) == 1 and parts[0].startswith(("var.", "local.")) and parts[0].count(".") == 1:
        return parts[0]
    return _DECODED_FILE if _decoded(parts) else None
