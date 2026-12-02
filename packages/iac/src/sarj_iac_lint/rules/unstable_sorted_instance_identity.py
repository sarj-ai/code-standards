from __future__ import annotations

from collections import Counter
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import call_arguments, strip_outer_parentheses, tokens
from sarj_iac_lint.rule_base import (
    AutofixPolicy,
    DefaultLevel,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
)
from sarj_iac_lint.rules._literal_policy import local_collections, resolve_local_tokens
from sarj_iac_lint.terraform import is_terraform_override, terraform_blocks


if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from sarj_iac_lint._hcl import Attribute, Block
    from sarj_iac_lint.terraform import TerraformSession


_COUNT_INDEX = ("[", "count.index", "]")
_RESOURCE_LABEL_COUNT = 2
_EXAMPLE_INPUT = 'variable "member_ids" {\n  type = list(string)\n}\n\n'


@final
class UnstableSortedInstanceIdentity(Rule):
    id = "unstable-sorted-instance-identity"
    code = "SARJ227"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Key Terraform instances whose replacement triggers follow sorted positions.",
        rationale=(
            "Adding an earlier-sorting member shifts existing members to different count indices even when "
            "callers only append to the input. Terraform replaces the instances at those indices when their triggers_replace values change."
        ),
        remediation=(
            "Use for_each with unique, stable member keys. Map each existing numeric address to its current member "
            "key in reviewed moved blocks and verify the migration against current state before applying."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks terraform_data resources in native .tf files when count takes the length of the list indexed by triggers_replace.",
            "Resolves direct same-module local aliases and requires a declared list(string) input without validation.",
            "Skips lifecycle blocks, override modules, plain list order, input-only changes and provider-specific replacements.",
        ),
        examples=(
            RuleExample(
                example_id="sorted-count-replacement",
                title="Appending an earlier-sorting member replaces the instances at shifted indices",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.iac(
                        "main.tf",
                        _EXAMPLE_INPUT + 'resource "terraform_data" "member" {\n'
                        "  count            = length(sort(var.member_ids))\n"
                        "  triggers_replace = sort(var.member_ids)[count.index]\n"
                        "}\n",
                    ),
                ),
                focus_path=PurePosixPath("main.tf"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="keyed-instance-moves",
                title="Stable member keys retain the existing instances",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.iac(
                        "main.tf",
                        _EXAMPLE_INPUT + 'resource "terraform_data" "member" {\n'
                        "  for_each         = toset(var.member_ids)\n"
                        "  triggers_replace = each.key\n"
                        "}\n\n"
                        "moved {\n"
                        "  from = terraform_data.member[0]\n"
                        '  to   = terraform_data.member["api"]\n'
                        "}\n\n"
                        "moved {\n"
                        "  from = terraform_data.member[1]\n"
                        '  to   = terraform_data.member["worker"]\n'
                        "}\n",
                    ),
                ),
                focus_path=PurePosixPath("main.tf"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    def __init__(
        self,
        *,
        session: TerraformSession | None = None,  # sarj-noqa: SARJ468 -- Registry callers use zero arguments.
    ) -> None:
        self.session = session

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if (
            not path.name.endswith(".tf")
            or "triggers_replace" not in source
            or is_terraform_override(path)
            or (self.session is not None and self.session.has_overrides(path))
        ):
            return []
        try:
            blocks = terraform_blocks(path, source)
            module = blocks if self.session is None else self.session.blocks(path)
            return self._check_resources(path, blocks, module)
        except ValueError:
            return []

    def _check_resources(self, path: Path, blocks: tuple[Block, ...], module: tuple[Block, ...]) -> list[Diagnostic]:
        inputs = _string_list_inputs(module)
        if not inputs:
            return []
        local_values = local_collections(module)
        findings: list[Diagnostic] = []
        for block in blocks:
            count = block.attribute("count")
            trigger = block.attribute("triggers_replace")
            if count is None or trigger is None or not _counted_terraform_data(block):
                continue
            member_input = _sorted_replacement_input(count, trigger, local_values)
            if member_input is not None and member_input in inputs:
                findings.append(
                    Diagnostic(
                        path,
                        trigger.line,
                        trigger.col,
                        self.code,
                        f"Adding an earlier-sorting member to {member_input} changes which members occupy existing "
                        "count indices and forces replacement. Use for_each with stable keys and review moved blocks against current state.",
                        severity=DefaultLevel.WARNING,
                    )
                )
        return findings


def _counted_terraform_data(block: Block) -> bool:
    return (
        block.type == "resource"
        and len(block.labels) == _RESOURCE_LABEL_COUNT
        and block.labels[:1] == ("terraform_data",)
        and block.attribute("for_each") is None
        and not any(child.type == "lifecycle" for child in block.blocks)
    )


def _string_list_inputs(blocks: tuple[Block, ...]) -> frozenset[str]:
    variables = [block for block in blocks if block.type == "variable" and len(block.labels) == 1]
    declarations = Counter(block.labels for block in variables)
    return frozenset(
        f"var.{block.labels[0]}"
        for block in variables
        if declarations[block.labels] == 1
        and not block.blocks
        and (attribute := block.attribute("type")) is not None
        and tokens(attribute.value) == ("list", "(", "string", ")")
    )


def _sorted_replacement_input(count: Attribute, trigger: Attribute, local_values: Mapping[str, str]) -> str | None:
    count_parts = strip_outer_parentheses(tokens(count.value))
    length = call_arguments(count_parts)
    trigger_parts = strip_outer_parentheses(tokens(trigger.value))
    index_start = -len(_COUNT_INDEX)
    if (
        count_parts[:1] != ("length",)
        or length is None
        or len(length) != 1
        or trigger_parts[index_start:] != _COUNT_INDEX
    ):
        return None
    counted = resolve_local_tokens(length[0], local_values)
    indexed = resolve_local_tokens(trigger_parts[:index_start], local_values)
    if counted is None or counted != indexed or counted[:1] != ("sort",):
        return None
    sort = call_arguments(counted)
    if sort is None or len(sort) != 1:
        return None
    argument = resolve_local_tokens(sort[0], local_values)
    return argument[0] if argument is not None and len(argument) == 1 else None
