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
from sarj_iac_lint.rules._expressions import expressions, type_text, variables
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
        summary="Read an output of an optional module, or a field of an optional object input, with one() and a splat.",
        rationale=(
            "A module with count = condition ? 1 : 0 is absent or single, and one(module.name[*].output) says exactly "
            "that. try() also turns a renamed output into null, which terraform validate then accepts. The same holds for "
            "an input that is an object or null: try(var.name.field, null) is null for a misspelled field, in every plan."
        ),
        remediation="Write one(module.<name>[*].<output>), or one(var.<name>[*].<field>) for an object input.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only modules in the same directory whose count selects between the literals 0 and 1.",
            "Only inputs declared in the same directory with type = object({...}). A local that holds one is not followed.",
            "A null check such as var.name == null ? null : var.name.field is not reported: a plan with it set checks its field.",
            "Inputs declared sensitive or ephemeral are not reported: one() keeps the mark on null and try() drops it.",
            "A mark that only the caller's value carries is not seen; keep try() there.",
            "Resources are not reported: Terraform validates their attributes inside try(), but not after a splat.",
            "Only try() calls with one reference and the fallback null.",
            "Only one output after [0] or one field of the input: a longer path can fail for its own reason.",
            "Validation, precondition and postcondition blocks and string interpolations are not read.",
            "Directories with override files are skipped.",
        ),
        examples={
            "guarded-output": RuleExample(
                title="try() hides more than the missing module",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": 'module "api" {\n'
                    '  source = "./api"\n'
                    "  count  = var.enabled ? 1 : 0\n"
                    "}\n"
                    "\n"
                    'output "email" {\n'
                    "  value = try(module.api[0].email, null)\n"
                    "}\n"
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "guarded-input-field": RuleExample(
                title="try() hides a misspelled field",
                scenario="input",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": 'variable "cache" {\n'
                    "  type    = object({ bucket = string })\n"
                    "  default = null\n"
                    "}\n"
                    "\n"
                    "locals {\n"
                    "  bucket = try(var.cache.bukcet, null)\n"
                    "}\n"
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "splat-input-field": RuleExample(
                title="terraform validate checks the field after a splat",
                scenario="input",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": 'variable "cache" {\n'
                    "  type    = object({ bucket = string })\n"
                    "  default = null\n"
                    "}\n"
                    "\n"
                    "locals {\n"
                    "  bucket = one(var.cache[*].bucket)\n"
                    "}\n"
                },
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
            "splat-output": RuleExample(
                title="one() is null when the module is absent",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": 'module "api" {\n'
                    '  source = "./api"\n'
                    "  count  = var.enabled ? 1 : 0\n"
                    "}\n"
                    "\n"
                    'output "email" {\n'
                    "  value = one(module.api[*].email)\n"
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
        directory = self.session.blocks(path) or top
        optional = _optional_modules(directory)
        objects = _object_inputs(directory)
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
            for message in _messages(parts, optional, objects)
        ]


def _optional_modules(blocks: Sequence[Block]) -> AbstractSet[str]:
    found: set[str] = set()
    for block in blocks:
        if block.type != "module" or (count := block.attribute("count")) is None:
            continue
        choice = top_level_ternary(tokens(count.value))
        if choice is not None and {choice.then_branch, choice.else_branch} == {("0",), ("1",)}:
            found.add(".".join(("module", *block.labels)))
    return found


def _object_inputs(blocks: Sequence[Block]) -> AbstractSet[str]:
    return {
        f"var.{name}"
        for name, block in variables(blocks).items()
        if type_text(block).startswith("object(") and block.attribute("sensitive", "ephemeral") is None
    }


def _messages(parts: tuple[str, ...], optional: AbstractSet[str], objects: AbstractSet[str]) -> Iterator[str]:
    for start in range(len(parts)):
        match parts[start : start + _READ_TOKENS]:
            case ("try", "(", address, "[", "0", "]", ".", name, ",", "null", ")") if (
                address in optional and _ATTRIBUTE.fullmatch(name)
            ):
                yield f"{address} exists once or not at all; read it with one({address}[*].{name})"
            case ("try", "(", field, ",", "null", ")", *_) if field.rpartition(".")[0] in objects:
                address, _, name = field.rpartition(".")
                yield f"try() also hides a misspelled field of {address}; read it with one({address}[*].{name})"
            case _:
                pass
