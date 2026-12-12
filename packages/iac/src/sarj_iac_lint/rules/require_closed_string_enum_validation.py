import re
from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import literal_string, strip_outer_parentheses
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
from sarj_iac_lint.rules._deployment_identity import NORMALIZERS, DeploymentFacts, deployment_facts
from sarj_iac_lint.rules._expressions import type_text, variables
from sarj_iac_lint.rules._literal_policy import balanced_blocks
from sarj_iac_lint.rules._module_readers import Expression, authored_hcl, calls, reader_expressions
from sarj_iac_lint.rules.no_environment_conditional import ENVIRONMENT_SEGMENTS
from sarj_iac_lint.rules.no_terraform_guard_blocks import closes_variable_input
from sarj_iac_lint.terraform import TerraformSession


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Block


_EMPTY_SESSION = TerraformSession({})
_EMPTY_FACTS = DeploymentFacts({}, {}, frozenset(), frozenset())
_IGNORED_LITERALS = frozenset({"", "true", "false"})
_SEGMENT_RE = re.compile(r"[^a-z0-9]+")
_CONTAINS_ARGS = 2
_WRAPPED_LEN = 4
_MAX_SHOWN_LITERALS = 3


@final
class RequireClosedStringEnumValidation(Rule):
    id = "require-closed-string-enum-validation"
    code = "SARJ254"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Require a closed-set validation block on string variables compared to literals.",
        rationale=(
            "A type = string variable compared against literal mode strings accepts arbitrary typos at plan time, "
            "causing conditional branches to fall through silently to an unintended default."
        ),
        remediation=(
            'Add a closed-set validation block on the variable, such as condition = contains(["mode_a", "mode_b"], '
            'var.mode) or condition = var.mode == "mode_a" || var.mode == "mode_b", so invalid values fail during '
            "validation. Closed-set validations are explicitly permitted by SARJ222."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports authored .tf variables with type = string that lack a closed-set validation block when a reader "
                "expression in the same module directory (outside variable, check, validation, precondition, and "
                "postcondition blocks) compares var.<name> against non-empty, non-boolean string literals via ==, !=, or "
                "contains([...], var.<name>)."
            ),
            (
                'Empty-string checks (owned by SARJ245), "true"/"false" checks (owned by SARJ251), and deployment or '
                "environment identity variables (owned by SARJ204) are excluded."
            ),
            "Any validation block accepted as input-closing by SARJ222 satisfies this rule.",
        ),
        examples={
            "unvalidated-mode-string": RuleExample(
                title="A string mode variable compared to literals without a validation block",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": (
                        'variable "routing_mode" {\n'
                        "  type    = string\n"
                        '  default = "direct"\n'
                        "}\n"
                        "locals {\n"
                        '  use_proxy = var.routing_mode == "proxy"\n'
                        "}\n"
                    )
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "closed-set-validated-mode-string": RuleExample(
                title="Close the allowed string domain with a contains() validation block",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": (
                        'variable "routing_mode" {\n'
                        "  type    = string\n"
                        '  default = "direct"\n'
                        "  validation {\n"
                        '    condition     = contains(["direct", "proxy"], var.routing_mode)\n'
                        '    error_message = "routing_mode must be direct or proxy."\n'
                        "  }\n"
                        "}\n"
                        "locals {\n"
                        '  use_proxy = var.routing_mode == "proxy"\n'
                        "}\n"
                    )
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
        self._facts_by_dir: dict[Path, DeploymentFacts] | None = None

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if not authored_hcl(path, source) or "variable" not in source:
            return []
        try:
            top = balanced_blocks(source)
        except ValueError:
            return []
        module_blocks = self.session.blocks(path) or top
        facts = self._facts(path, module_blocks)
        readers = tuple(reader_expressions(module_blocks))
        findings: list[Diagnostic] = []
        for name, block in variables(top).items():
            if type_text(block) != "string" or _has_closing_validation(block) or _is_deployment_identity(name, facts):
                continue
            literals = _compared_enum_literals(name, readers)
            if not literals:
                continue
            sample = ", ".join(f'"{value}"' for value in literals[:_MAX_SHOWN_LITERALS])
            findings.append(
                Diagnostic(
                    path,
                    block.line,
                    block.col,
                    self.code,
                    f'Variable "{name}" is compared against literal string(s) ({sample}) without a closed-set '
                    f"validation block; add validation {{ condition = contains([...], var.{name}) ... }} so invalid "
                    "values fail at plan time.",
                    severity=DefaultLevel.WARNING,
                )
            )
        return findings

    def _facts(self, path: Path, module_blocks: tuple[Block, ...]) -> DeploymentFacts:
        if self._facts_by_dir is None:
            modules = self.session.modules()
            if path.parent not in modules:
                modules = {**modules, path.parent: module_blocks}
            self._facts_by_dir = deployment_facts(modules)
        return self._facts_by_dir.get(path.parent, _EMPTY_FACTS)


def _has_closing_validation(block: Block) -> bool:
    return any(
        child.type == "validation" and not child.labels and closes_variable_input(block, child)
        for child in block.blocks
    )


def _is_deployment_identity(name: str, facts: DeploymentFacts) -> bool:
    if facts.identity(("var", name)) is not None:
        return True
    segments = {part for part in _SEGMENT_RE.split(name.lower()) if part}
    return bool(segments & ENVIRONMENT_SEGMENTS)


def _compared_enum_literals(name: str, readers: Sequence[Expression]) -> tuple[str, ...]:
    subject = f"var.{name}"
    found: set[str] = set()
    for _kind, _attribute, parts in readers:
        if subject not in parts:
            continue
        for value in _equality_literals(parts, subject):
            if value not in _IGNORED_LITERALS:
                found.add(value)
        for value in _contains_literals(parts, subject):
            if value not in _IGNORED_LITERALS:
                found.add(value)
    return tuple(sorted(found))


def _equality_literals(parts: tuple[str, ...], subject: str) -> Iterator[str]:
    for index in range(1, len(parts) - 1):
        if parts[index] not in {"==", "!="}:
            continue
        left, right = parts[index - 1], parts[index + 1]
        if (
            left == ")"
            and index >= _WRAPPED_LEN
            and parts[index - _WRAPPED_LEN] in NORMALIZERS
            and parts[index - 3 : index] == ("(", subject, ")")
        ):
            left = subject
        elif (
            right in NORMALIZERS
            and index + _WRAPPED_LEN < len(parts)
            and parts[index + 2 : index + 5] == ("(", subject, ")")
        ):
            right = subject
        if subject in {left, right} and (literal := literal_string(right if left == subject else left)) is not None:
            yield literal


def _contains_literals(parts: tuple[str, ...], subject: str) -> Iterator[str]:
    for args in calls(parts, "contains"):
        if len(args) != _CONTAINS_ARGS:
            continue
        candidate = strip_outer_parentheses(args[1])
        is_subject = candidate == (subject,) or (
            len(candidate) == _WRAPPED_LEN and candidate[0] in NORMALIZERS and candidate[1:] == ("(", subject, ")")
        )
        if not is_subject:
            continue
        items = strip_outer_parentheses(args[0])
        if items[:1] != ("[",) or items[-1:] != ("]",):
            continue
        for token in items[1:-1]:
            if (literal := literal_string(token)) is not None:
                yield literal
