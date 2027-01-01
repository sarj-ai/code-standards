from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import template_expressions, tokens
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
from sarj_iac_lint.terraform import is_terraform, terraform_document


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from sarj_iac_lint._hcl import Attribute, Block


_STATEMENT_BUDGET = 12
_VALIDATION_BUDGET = 6
_OPERATORS = frozenset({"==", "!=", "<", ">", "<=", ">=", "&&", "||", "!", "+", "-", "*", "/", "%"})


_STRUCTURAL_ATTRIBUTES = frozenset(
    {
        ("variable", "type"),
        ("variable", "validation"),
        ("resource", "lifecycle"),
        ("data", "lifecycle"),
        ("ephemeral", "lifecycle"),
        ("lifecycle", "precondition"),
        ("lifecycle", "postcondition"),
        ("output", "precondition"),
        ("check", "assert"),
    }
)


@final
class ExpressionComplexity(Rule):
    id = "expression-complexity"
    code = "SARJ217"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary="Limit Terraform statement and variable-validation expression complexity.",
        rationale="Large predicates hide independent deployment requirements and make an infrastructure change difficult to review.",
        remediation="Delete redundant checks or name independently meaningful expressions. Preserve lazy evaluation, null guards and dependencies; preserve substantive domain safeguards until equivalent protection is established under the guard-block policy.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Budget: 12 points per attribute, 6 per variable validation condition. Calls, operators and comprehension filters cost one; conditionals and comprehensions cost two.",
            "Scores depend on syntax, not formatting or line count. Actual template expressions count; literal data, type constraints and embedded languages such as CEL do not.",
            "Does not limit variable counts or prove that a necessary security check can be deleted. Malformed HCL is left to native validation.",
            "Conditional safe fixes reuse the existing bounded, same-type literal-conditional evaluator for a complete single-line attribute in an unlabelled top-level locals block. Symbolic expressions, real validation, mixed scalar types, escapes, templates and values outside the evaluator bounds remain manual.",
        ),
        examples={
            "closed-literal-tree": RuleExample(
                scenario="closed-literal-tree",
                title="Fold a complete literal conditional tree",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": "locals {\n  value = true ? (true ? (true ? (true ? (true ? (true ? (true ? (1) : 2) : 2) : 2) : 2) : 2) : 2) : 2\n}\n"
                },
                fixed_files={"main.tf": "locals {\n  value = 1\n}\n"},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "closed-literal-tree-fixed": RuleExample(
                scenario="closed-literal-tree",
                title="The selected literal retains its scalar type",
                outcome=ExampleOutcome.NO_MATCH,
                files={"main.tf": "locals {\n  value = 1\n}\n"},
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
            "large-predicate": RuleExample(
                title="A statement combines too many independent checks",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": "locals {\n  ready = var.a > 0 && var.b > 0 && var.c > 0 && var.d > 0 && var.e > 0 && var.f > 0 && var.g > 0\n}\n"
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "small-domain-check": RuleExample(
                title="A small closed-set validation remains readable",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "variables.tf": 'variable "protocol" {\n  type = string\n  validation {\n    condition     = contains(["TCP", "UDP"], var.protocol)\n    error_message = "Supply TCP or UDP."\n  }\n}\n'
                },
                focus_path="variables.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if not is_terraform(path):
            return []
        findings: list[Diagnostic] = []
        for attribute, validation in _attributes(terraform_document(path, source)):
            budget = _VALIDATION_BUDGET if validation else _STATEMENT_BUDGET
            score = _score(attribute.value)
            if score > budget:
                context = "Variable validation" if validation else "Terraform statement"
                findings.append(
                    Diagnostic(
                        path,
                        attribute.line,
                        attribute.col,
                        self.code,
                        f"{context} complexity {score} exceeds {budget}; delete redundant checks or name independent expressions.",
                        severity=DefaultLevel.ERROR,
                    )
                )
        return findings


def _attributes(block: Block, parent: str = "") -> Iterator[tuple[Attribute, bool]]:
    for attribute in block.attributes:
        if (block.type, attribute.name) not in _STRUCTURAL_ATTRIBUTES:
            yield attribute, block.type == "validation" and parent == "variable" and attribute.name == "condition"
    for child in block.blocks:
        yield from _attributes(child, block.type)


def _score(expression: str) -> int:
    return sum(_token_score(tokens(fragment)) for fragment in (expression, *template_expressions(expression)))


def _token_score(parts: tuple[str, ...]) -> int:
    score = 0
    for index, part in enumerate(parts):
        if part in _OPERATORS and not _is_arrow_or_splat(parts, index):
            score += 1
        elif part == "?":
            score += 2
        elif part in {"for", "if"} and parts[index + 1 : index + 2] not in {("=",), (":",)}:
            score += 2 if part == "for" else 1
        elif part == "(" and index > 0 and parts[index - 1].isidentifier() and parts[index - 1] not in {"if", "for"}:
            score += 1
    return score


def _is_arrow_or_splat(parts: tuple[str, ...], index: int) -> bool:
    previous = parts[index - 1] if index else ""
    return (parts[index] == ">" and previous == "=") or (parts[index] == "*" and previous.endswith((".", "[")))
