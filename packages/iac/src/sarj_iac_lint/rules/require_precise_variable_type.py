from __future__ import annotations

from collections import defaultdict
import re
from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import literal_string, strip_outer_parentheses, tokens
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
from sarj_iac_lint.rules._expressions import expressions, references, type_text, variables
from sarj_iac_lint.rules._literal_policy import balanced_blocks
from sarj_iac_lint.rules._module_readers import calls
from sarj_iac_lint.terraform import TerraformSession


if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Attribute, Block

_EMPTY_SESSION = TerraformSession({})
_VARIABLE = re.compile(r"var\.([\w-]+)")
_BOOLEAN_TEXT = frozenset({"true", "false"})
_SPLIT_ARGUMENTS = 2
_LIST_SEPARATORS = frozenset({",", ";"})
_SCALAR_CONVERSIONS = frozenset({"tobool", "tostring"})


@final
class RequirePreciseVariableType(Rule):
    id = "require-precise-variable-type"
    code = "SARJ251"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary="Declare a variable with the type its readers use, not string or any.",
        rationale=(
            'A string that holds "true"/"false", a string split on commas, a string parsed with tonumber(), a '
            "string converted with tobool() or tostring(), an omitted type, a composite type containing wildcard any, "
            "and an any that only orders a module all admit "
            'values every reader rejects or misreads: "True" fails an == "true" test while the application parses it '
            "as true, and any accepts a value that orders nothing."
        ),
        remediation=(
            'Declare bool, test it directly (a bool never equals "true") and use tostring() at a string sink, number instead '
            "of a string parsed with tonumber(), "
            "list(string) instead of a comma-separated string, explicit element/field types instead of omitted type "
            "or nested any, and the real type (for example string with nullable = false) of the value a depends_on "
            "carrier passes."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            'Reports type = string variables whose default is "true" or "false" or that a reader in the same module directory compares with one, type = string variables a reader passes to tonumber(), type = string variables a reader passes to tobool() or tostring(), and type = string variables a reader splits on a comma or semicolon.',
            "Reports variable blocks that omit type altogether, composite types containing wildcard any (such as list(any), map(any), set(any), or object fields typed as any), and bare type = any variables whose every reference in the module directory is inside depends_on.",
            "Values set only in tfvars files and readers in other modules are not read.",
        ),
        examples={
            "string-bool": RuleExample(
                title='A boolean held as a string is compared with "true"',
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": 'variable "telemetry_enabled" {\n  type    = string\n  default = "false"\n}\n'
                    'locals {\n  mount_key = var.telemetry_enabled == "true"\n}\n'
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "bool": RuleExample(
                title="A bool converts once at the string sink",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": 'variable "telemetry_enabled" {\n'
                    '  description = "Permanent: each deployment decides whether it sends telemetry."\n'
                    "  type        = bool\n"
                    "  default     = false\n"
                    "}\n"
                    "locals {\n  mount_key = var.telemetry_enabled\n  env       = tostring(var.telemetry_enabled)\n}\n"
                },
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
            "nested-any-and-omitted-type": RuleExample(
                scenario="wildcard-any",
                title="A composite type using nested any hides the element schema",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": 'variable "items" {\n  type = list(any)\n}\n'},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "typed-composite": RuleExample(
                scenario="wildcard-any",
                title="Declare the concrete element or object field type",
                outcome=ExampleOutcome.NO_MATCH,
                files={"main.tf": 'variable "items" {\n  type = list(string)\n}\n'},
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
        if path.suffix.lower() != ".tf" or "variable" not in source:
            return []
        try:
            top = balanced_blocks(source)
        except ValueError:
            return []
        declared = variables(top)
        if not declared:
            return []
        uses: defaultdict[str, list[tuple[Attribute, tuple[str, ...]]]] = defaultdict(list)
        for use in expressions(self.session.blocks(path) or top, guards=True):
            for name in {match[1] for match in _VARIABLE.finditer(use[0].value)}:
                uses[name].append(use)
        findings: list[Diagnostic] = []
        for name, block in declared.items():
            message = _message(name, block, uses[name])
            if message is not None:
                findings.append(
                    Diagnostic(path, block.line, block.col, self.code, message, severity=DefaultLevel.ERROR)
                )
        return findings


def _message(name: str, block: Block, uses: Sequence[tuple[Attribute, tuple[str, ...]]]) -> str | None:
    subject = f"var.{name}"
    declared = type_text(block)
    if not declared:
        return f'Variable "{name}" omits type (implicitly any); declare an explicit Terraform type'
    match declared:
        case "string" if _boolean_text(block, subject, uses):
            return (
                f'Variable "{name}" is a string that holds "true"/"false"; declare type = bool and convert with '
                "tostring() where a string is needed"
            )
        case "string" if any(_splits(parts, subject) for _attribute, parts in uses):
            return f'Variable "{name}" is a comma-separated string that readers split; declare type = list(string)'
        case "string" if _converted(subject, uses, frozenset({"tonumber"})):
            return (
                f'Variable "{name}" is a string parsed with tonumber(); declare type = number and convert with '
                "tostring() where a string is needed"
            )
        case "string" if _converted(subject, uses, _SCALAR_CONVERSIONS):
            return (
                f'Variable "{name}" is a string that a reader converts with tobool() or tostring(); declare the type it '
                "holds (bool or number), or drop the conversion if it holds text"
            )
        case "any" if _only_ordering(subject, uses):
            return (
                f'Variable "{name}" is type = any and only feeds depends_on; declare the type of the value it carries '
                "(for example string with nullable = false) so a caller cannot pass something that orders nothing"
            )
        case _ if declared != "any" and _has_nested_any(block):
            return (
                f'Variable "{name}" uses wildcard any inside a composite type; declare concrete element or field '
                "types instead"
            )
        case _:
            return None


def _boolean_text(block: Block, subject: str, uses: Sequence[tuple[Attribute, tuple[str, ...]]]) -> bool:
    default = block.attribute("default")
    return (default is not None and literal_string(default.value.strip()) in _BOOLEAN_TEXT) or any(
        _compares_boolean_text(parts, subject) for _attribute, parts in uses
    )


def _splits(parts: tuple[str, ...], subject: str) -> bool:
    return any(
        len(arguments) == _SPLIT_ARGUMENTS
        and arguments[1] == (subject,)
        and literal_string(arguments[0][0]) in _LIST_SEPARATORS
        for arguments in calls(parts, "split")
    )


def _converted(subject: str, uses: Sequence[tuple[Attribute, tuple[str, ...]]], functions: frozenset[str]) -> bool:
    return any(
        len(arguments) == 1 and strip_outer_parentheses(arguments[0]) == (subject,)
        for _attribute, parts in uses
        for function in functions
        for arguments in calls(parts, function)
    )


def _has_nested_any(block: Block) -> bool:
    if (declared_type := block.attribute("type")) is None:
        return False
    try:
        parts = tokens(declared_type.value)
    except ValueError:
        return False
    for index, lexeme in enumerate(parts):
        if lexeme != "any":
            continue
        following = parts[index + 1] if index + 1 < len(parts) else ""
        if following not in {"=", ":"}:
            return True
    return False


def _only_ordering(subject: str, uses: Sequence[tuple[Attribute, tuple[str, ...]]]) -> bool:
    pattern = references(subject)
    readers = {attribute.name for attribute, _parts in uses if pattern.search(attribute.value)}
    return readers == {"depends_on"}


def _compares_boolean_text(parts: tuple[str, ...], subject: str) -> bool:
    for index in range(1, len(parts) - 1):
        if parts[index] in {"==", "!="} and subject in {parts[index - 1], parts[index + 1]}:
            other = parts[index + 1] if parts[index - 1] == subject else parts[index - 1]
            if literal_string(other) in _BOOLEAN_TEXT:
                return True
    return False
