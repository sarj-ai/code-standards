from __future__ import annotations

from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import (
    ParsedDocument,
    call_arguments,
    comma_parts,
    document_result,
    literal_string,
    strip_outer_parentheses,
    tokens,
)
from sarj_iac_lint.guard_contracts import owned_guards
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
from sarj_iac_lint.rules._deployment_identity import reference_parts
from sarj_iac_lint.terraform import is_terraform, terraform_blocks


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from sarj_iac_lint._hcl import Block
    from sarj_iac_lint.guard_contracts import GuardContracts


_OPENERS = frozenset("([{")
_CLOSERS = frozenset(")]}")


@final
class NoTerraformGuardBlocks(Rule):
    id = "no-terraform-guard-blocks"
    code = "SARJ222"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary="Ban Terraform validation, precondition, postcondition, and check blocks.",
        rationale=(
            "The team keeps infrastructure declarations concise and reuses native provider controls and existing "
            "shared policy. Guard blocks can add a second policy layer to those declarations. This is an "
            "explicit design policy, not a claim that Terraform conditions are invalid or always redundant."
        ),
        remediation=(
            "First identify the existing native or shared owner of the invariant. Do not replace a guard with "
            "a bespoke verifier, source-text test, repeated API audit, or deployment wrapper merely to satisfy "
            "this rule. Keep investigation and rollout readbacks one-off unless they close a demonstrated "
            "recurring enforcement gap. Preserve existing deployment safety invariants. "
            "Honor existing reviewed guard contracts while equivalent protection is unproven; do not create "
            "a source snapshot or contract merely to silence this prohibition. Move an invariant only after "
            "proving equivalent enforcement phase and behavior. "
            "Preserve Terraform types, provider validation, deletion protection and lifecycle settings. Review the "
            "behavior before removing a guard; no automatic deletion is provided."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reviewed immutable existing-guard contracts may preserve exact path, owner, kind, condition and error identities through Core. Unlisted or changed guards retain ERROR; contracts are not baseline debt.",
            "A contracted guard keeps its contract when its unchanged owner block moves to another file of the same module; Terraform reads all files of a folder as one module.",
            "Retained contracted variable validations still emit unsuppressible, non-baselineable migration warnings. A prohibited block is detectable even when no safe replacement for its substantive invariant has been established.",
            "Reports variable validation, resource/data/ephemeral lifecycle preconditions and postconditions, output preconditions, and top-level check blocks in .tf files.",
            "Ordinary conditional expressions, count, for_each, provider condition blocks, prevent_destroy and deletion protection are allowed.",
            "A variable validation whose condition only checks that variable against a closed set (contains over string literals, or == literals) or a format (can of regex with a literal pattern, cidrnetmask or cidrhost), or an || of such checks, is allowed; Terraform has no other construct that closes a string input.",
            "Comments, strings, heredoc payloads, provider blocks with similar names and Terraform test assertions are not guard blocks.",
            "Covers .tf and .tf.json variable validation blocks, including cross-variable conditions. Other HCL dialects are excluded. Native Terraform validation remains a separate required control.",
            "A check block receives one diagnostic even when it contains multiple assertions or nested data sources.",
        ),
        examples={
            "variable-validation": RuleExample(
                title="Move custom input policy out of variable declarations",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": 'variable "replicas" {\n  type = number\n  validation {\n    condition = var.replicas > 0\n    error_message = "Require a positive replica count."\n  }\n}\n'
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "open-string-validation": RuleExample(
                scenario="string-input",
                title="Move a validation that does not close the input's set of values",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": 'variable "sweep" {\n  type = string\n  validation {\n    condition = var.sweep != "delete"\n    error_message = "Deletion is not supported."\n  }\n}\n'
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "closed-set-validation": RuleExample(
                scenario="string-input",
                title="Close a string input with a membership validation",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": 'variable "sweep" {\n  type = string\n  validation {\n    condition = contains(["off", "report", "delete"], var.sweep)\n    error_message = "Use off, report or delete."\n  }\n}\n'
                },
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
            "resource-precondition": RuleExample(
                scenario="resource-lifecycle",
                title="Review resource preconditions with their existing enforcement owner",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": 'resource "example_service" "app" {\n  lifecycle {\n    precondition {\n      condition = var.ready\n      error_message = "Require readiness."\n    }\n  }\n}\n'
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "data-postcondition": RuleExample(
                scenario="data-lifecycle",
                title="Move data-source postconditions to their owning policy",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": 'data "example_image" "selected" {\n  lifecycle {\n    postcondition {\n      condition = self.approved\n      error_message = "Require an approved image."\n    }\n  }\n}\n'
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "check-block": RuleExample(
                scenario="deployment-check",
                title="Keep deployment assertions outside infrastructure declarations",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": 'check "ready" {\n  assert {\n    condition = var.ready\n    error_message = "Require readiness."\n  }\n}\n'
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "ordinary-declaration": RuleExample(
                title="Keep typed declarations and native lifecycle protection",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": 'variable "replicas" { type = number }\nresource "example_service" "app" {\n  count = var.enabled ? 1 : 0\n  replicas = var.replicas\n  deletion_protection = true\n  lifecycle { prevent_destroy = true }\n}\n'
                },
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
            "resource-protection": RuleExample(
                scenario="resource-lifecycle",
                title="Keep native resource lifecycle protection",
                outcome=ExampleOutcome.NO_MATCH,
                files={"main.tf": 'resource "example_service" "app" {\n  lifecycle { prevent_destroy = true }\n}\n'},
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
            "data-selection": RuleExample(
                scenario="data-lifecycle",
                title="Read the selected image without an embedded policy block",
                outcome=ExampleOutcome.NO_MATCH,
                files={"main.tf": 'data "example_image" "selected" { name = var.image }\n'},
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
            "ordinary-output": RuleExample(
                scenario="deployment-check",
                title="Declare an output without a deployment assertion",
                outcome=ExampleOutcome.NO_MATCH,
                files={"main.tf": 'output "ready" { value = var.ready }\n'},
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    def __init__(self, contracts: GuardContracts | None = None) -> None:
        self.contracts = contracts

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        documentation = self.documentation
        if documentation is None or documentation.default_level is DefaultLevel.OFF:
            return []
        findings = [
            Diagnostic(
                path,
                block.line,
                block.col,
                self.code,
                f"Terraform {block.type} guard blocks are prohibited; reuse native or shared enforcement and preserve deployment invariants before removing the block.",
                severity=documentation.default_level,
                suppressible=self.contracts is None,
                baselineable=self.contracts is None,
            )
            for block in self.prohibited_guards(path, source)
        ]
        if self.contracts is not None:
            findings.extend(_retained_validations(path, source, self.contracts, self.code))
        return findings

    def prohibited_guards(self, path: Path, source: str) -> tuple[Block, ...]:
        if self.contracts is None or path.name.endswith(".tf.json"):
            return guard_blocks(path, source)
        parsed = document_result(source)
        if not isinstance(parsed, ParsedDocument):
            return guard_blocks(path, source)
        return tuple(
            guard
            for owner in parsed.root.blocks
            for guard in banned_guards(owner)
            if not self.contracts.accepts(path, owner, guard)
        )


def guard_blocks(path: Path, source: str) -> tuple[Block, ...]:
    if not is_terraform(path):
        return ()
    try:
        if path.name.endswith(".tf.json"):
            owners = terraform_blocks(path, source)
        else:
            parsed = document_result(source)
            owners = parsed.root.blocks if isinstance(parsed, ParsedDocument) else ()
    except ValueError:
        return ()
    return tuple(guard for owner in owners for guard in banned_guards(owner))


def banned_guards(owner: Block) -> Iterator[Block]:
    return (guard for guard in owned_guards(owner) if not closes_variable_input(owner, guard))


def _retained_validations(path: Path, source: str, contracts: GuardContracts, code: str) -> list[Diagnostic]:
    if path.name.endswith(".tf.json"):
        return []
    parsed = document_result(source)
    if not isinstance(parsed, ParsedDocument):
        return []
    return [
        Diagnostic(
            path,
            block.line,
            block.col,
            code,
            f"Prohibited variable validation for {owner.labels[0]!r} is retained by an existing reviewed guard contract. Migration is constrained: establish equivalent protection at the invariant's authoritative owner, including enforcement phase and rollback behavior, before reviewed removal. The contract is not proof of redundancy and does not authorize automatic deletion.",
            severity=DefaultLevel.WARNING,
            suppressible=False,
            baselineable=False,
        )
        for owner in parsed.root.blocks
        if owner.type == "variable"
        for block in banned_guards(owner)
        if contracts.accepts(path, owner, block)
    ]


def closes_variable_input(owner: Block, guard: Block) -> bool:
    condition = guard.attribute("condition")
    if guard.type != "validation" or condition is None:
        return False
    subject = f"var.{owner.labels[0]}"
    try:
        parts = tokens(condition.value)
    except ValueError:
        return False
    return _closes_disjunction(parts, subject)


def _closes_disjunction(parts: tuple[str, ...], subject: str) -> bool:
    parts = strip_outer_parentheses(parts)
    if not parts:
        return False
    terms = _disjuncts(parts)
    if len(terms) > 1:
        return all(_closes_disjunction(term, subject) for term in terms)
    return _closes(terms[0], subject)


def _closes(term: tuple[str, ...], subject: str) -> bool:
    if not term:
        return False
    match term[0], call_arguments(term):
        case "contains", (items, value):
            return _is_subject(value, subject) and _literal_list(strip_outer_parentheses(items))
        case "can", (checked,):
            inner = strip_outer_parentheses(checked)
            return bool(inner) and _format_check(inner[0], call_arguments(inner), subject)
        case _:
            return _equals_literal(term, subject)


def _is_subject(value: tuple[str, ...], subject: str) -> bool:
    return reference_parts(value) == tuple(subject.split("."))


def _literal_list(items: tuple[str, ...]) -> bool:
    if items[:1] != ("[",) or items[-1:] != ("]",):
        return False
    elements = comma_parts(items[1:-1])
    return bool(elements) and all(len(item) == 1 and literal_string(item[0]) is not None for item in elements)


def _format_check(function: str, args: tuple[tuple[str, ...], ...] | None, subject: str) -> bool:
    match function, args:
        case "cidrnetmask", (value,):
            return _is_subject(value, subject)
        case "cidrhost", (value, number):
            unwrapped_number = strip_outer_parentheses(number)
            return _is_subject(value, subject) and len(unwrapped_number) == 1 and unwrapped_number[0].isdigit()
        case "regex", (pattern, value):
            unwrapped_pattern = strip_outer_parentheses(pattern)
            return (
                _is_subject(value, subject)
                and len(unwrapped_pattern) == 1
                and literal_string(unwrapped_pattern[0]) is not None
            )
        case _:
            return False


def _disjuncts(parts: tuple[str, ...]) -> list[tuple[str, ...]]:
    terms: list[tuple[str, ...]] = []
    start, depth = 0, 0
    for index, part in enumerate(parts):
        depth += (part in _OPENERS) - (part in _CLOSERS)
        if part == "||" and depth == 0:
            terms.append(parts[start:index])
            start = index + 1
    return [*terms, parts[start:]]


def _equals_literal(term: tuple[str, ...], subject: str) -> bool:
    depth = 0
    equals_index: int | None = None
    for index, part in enumerate(term):
        depth += (part in _OPENERS) - (part in _CLOSERS)
        if part == "==" and depth == 0:
            if equals_index is not None:
                return False
            equals_index = index
    if equals_index is None:
        return False
    left = strip_outer_parentheses(term[:equals_index])
    right = strip_outer_parentheses(term[equals_index + 1 :])
    if _is_subject(left, subject):
        return len(right) == 1 and literal_string(right[0]) is not None
    if _is_subject(right, subject):
        return len(left) == 1 and literal_string(left[0]) is not None
    return False
