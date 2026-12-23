import re
from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import tokens, top_level_ternary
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
from sarj_iac_lint.rules._expressions import expressions
from sarj_iac_lint.terraform import TerraformSession, terraform_blocks


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence, Set as AbstractSet
    from pathlib import Path

    from sarj_iac_lint._hcl import Block


_EMPTY_SESSION = TerraformSession({})
_ATTRIBUTE = re.compile(r"[A-Za-z_][\w-]*")
_READ_TOKENS = len(("try", "(", "address", "[", "0", "]", ".", "attribute", ",", "null", ")"))


@final
class OptionalResourceReference(Rule):
    id = "optional-resource-reference"
    code = "SARJ262"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Read an attribute of an optional resource with one() and a splat.",
        rationale=(
            "A resource with count = condition ? 1 : 0 is absent or single, and one(resource[*].attribute) says "
            "exactly that. try() also turns every other evaluation error into null, such as a renamed attribute."
        ),
        remediation="Write one(<resource>[*].<attribute>).",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only resources and modules in the same directory whose count selects between the literals 0 and 1.",
            "Only try() calls with one reference and the fallback null.",
            "Only one attribute after [0]: a longer path can fail for its own reason, which one() does not cover.",
            "Validation, precondition and postcondition blocks and string interpolations are not read.",
            "Directories with override files are skipped.",
        ),
        examples={
            "guarded-output": RuleExample(
                title="try() hides more than the missing instance",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": 'resource "google_service_account" "api" {\n'
                    "  count = var.enabled ? 1 : 0\n"
                    "}\n"
                    "\n"
                    'output "email" {\n'
                    "  value = try(google_service_account.api[0].email, null)\n"
                    "}\n"
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "splat-output": RuleExample(
                title="one() is null when the resource is absent",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": 'resource "google_service_account" "api" {\n'
                    "  count = var.enabled ? 1 : 0\n"
                    "}\n"
                    "\n"
                    'output "email" {\n'
                    "  value = one(google_service_account.api[*].email)\n"
                    "}\n"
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
        if path.suffix.lower() != ".tf" or "try(" not in source or self.session.has_overrides(path):
            return []
        try:
            top = self.session.file_blocks(path) or terraform_blocks(path, source)
        except ValueError:
            return []
        optional = _optional_instances(self.session.blocks(path) or top)
        return [
            Diagnostic(
                path,
                attribute.line,
                attribute.col,
                self.code,
                message,
                severity=DefaultLevel.WARNING,
            )
            for attribute, parts in expressions(top)
            for message in _messages(parts, optional)
        ]


def _optional_instances(blocks: Sequence[Block]) -> AbstractSet[str]:
    found: set[str] = set()
    for block in blocks:
        if block.type not in {"module", "resource"} or (count := block.attribute("count")) is None:
            continue
        choice = top_level_ternary(tokens(count.value))
        if choice is not None and {choice.then_branch, choice.else_branch} == {("0",), ("1",)}:
            found.add(".".join(block.labels if block.type == "resource" else ("module", *block.labels)))
    return found


def _messages(parts: tuple[str, ...], optional: AbstractSet[str]) -> Iterator[str]:
    for start in range(len(parts)):
        match parts[start : start + _READ_TOKENS]:
            case ("try", "(", address, "[", "0", "]", ".", name, ",", "null", ")") if (
                address in optional and _ATTRIBUTE.fullmatch(name)
            ):
                yield f"{address} exists once or not at all; read it with one({address}[*].{name})"
            case _:
                pass
