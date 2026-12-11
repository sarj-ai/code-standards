from __future__ import annotations

from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import conditional_branches, literal_string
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
from sarj_iac_lint.rules._module_readers import (
    Expression,
    authored_hcl,
    calls,
    compared_literals,
    reader_expressions,
)
from sarj_iac_lint.terraform import TerraformSession, terraform_blocks


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Block


_EMPTY = ('""',)
_TRY_ARGUMENTS = 2
_INDEX = ("[", "0", "]")

_EMPTY_SESSION = TerraformSession({})


@final
class NoStringAbsenceSentinel(Rule):
    id = "no-string-absence-sentinel"
    code = "SARJ245"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Use null, not an empty or constant string, for an absent Terraform value.",
        rationale=(
            'An empty or constant string that stands for "absent" is a legal value of the type: readers must '
            'remember to test for it, a caller\'s null bypasses a default of "", and a missed test passes the '
            "sentinel to a provider or an application as if it were real."
        ),
        remediation=(
            "Declare default = null and test != null, produce null in conditional arms, and export a counted "
            "resource attribute with one(res[*].attr) or a null fallback instead of a string."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            'Reports a type = string variable with no default or default = "" when a reader in the same module directory compares it with "", or passes it to compact() (or to coalesce() when the default is "").',
            'Reports a local whose conditional arm is "" when a reader compares it with "" or compacts it, and try(<reference>[0]..., "<literal>") fallbacks anywhere outside guard blocks.',
            "A variable passed straight to a provider or module with no such reader is not reported. Readers inside validation, precondition, postcondition and check blocks, and inside string templates, are not read. Native .tf files only; fixtures and generated files are excluded.",
        ),
        examples={
            "empty-string-gate": RuleExample(
                title="Report an empty-string default that gates a resource",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": 'variable "uptime_host" {\n  type    = string\n  default = ""\n}\nresource "example_check" "uptime" {\n  count = var.uptime_host != "" ? 1 : 0\n  host  = var.uptime_host\n}\n'
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "null-absence": RuleExample(
                title="Use null for the absent value and test it",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": 'variable "uptime_host" {\n  type    = string\n  default = null\n}\nresource "example_check" "uptime" {\n  count = var.uptime_host != null ? 1 : 0\n  host  = var.uptime_host\n}\n'
                },
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
            "string-fallback-output": RuleExample(
                scenario="counted-output",
                title="Report a string fallback for a counted resource attribute",
                outcome=ExampleOutcome.MATCH,
                files={
                    "outputs.tf": 'output "policy_self_link" {\n  value = try(example_policy.edge[0].self_link, "")\n}\n'
                },
                focus_path="outputs.tf",
                expected_count=1,
                public=True,
            ),
            "null-output": RuleExample(
                scenario="counted-output",
                title="Export a counted resource attribute as null when the instance is absent",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "outputs.tf": 'output "policy_self_link" {\n  value = one(example_policy.edge[*].self_link)\n}\n'
                },
                focus_path="outputs.tf",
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
        if not authored_hcl(path, source):
            return []
        try:
            top = terraform_blocks(path, source)
        except ValueError:
            return []
        readers = tuple(reader_expressions(self.session.blocks(path) or top))
        return sorted(
            (
                Diagnostic(path, line, col, self.code, message, severity=DefaultLevel.WARNING)
                for line, col, message in (*_inputs(top, readers), *_fallbacks(top))
            ),
            key=lambda diagnostic: (diagnostic.line, diagnostic.col),
        )


def _inputs(top: Sequence[Block], readers: Sequence[Expression]) -> Iterator[tuple[int, int, str]]:
    for block in top:
        if block.type == "variable" and len(block.labels) == 1:
            kind, default = block.attribute("type"), block.attribute("default")
            empty_default = default is not None and default.value.strip() == '""'
            if (
                kind is not None
                and kind.value.strip() == "string"
                and (default is None or empty_default)
                and _tests_empty(f"var.{block.labels[0]}", readers, coalesced=empty_default)
            ):
                yield (
                    block.line,
                    block.col,
                    f'Variable "{block.labels[0]}" uses "" to mean absent and its readers test for it; declare default = null and test != null instead.',
                )
    for kind, attribute, parts in reader_expressions(top):
        if (
            kind == "locals"
            and _EMPTY in conditional_branches(parts)
            and _tests_empty(f"local.{attribute.name}", readers, coalesced=True)
        ):
            yield (
                attribute.line,
                attribute.col,
                f'Local "{attribute.name}" uses "" to mean absent and its readers test for it; produce null in that arm (one(res[*].attr) for a counted resource) and test != null instead.',
            )


def _tests_empty(subject: str, readers: Sequence[Expression], *, coalesced: bool) -> bool:
    return any(
        "" in compared_literals(parts, subject)
        or any(_element(args[0], subject) for args in calls(parts, "compact") if len(args) == 1)
        or (coalesced and any((subject,) in args for args in calls(parts, "coalesce")))
        for _kind, _attribute, parts in readers
    )


def _element(items: tuple[str, ...], subject: str) -> bool:
    return any(
        items[index] == subject and items[index - 1] in {"[", ","} and items[index + 1] in {",", "]"}
        for index in range(1, len(items) - 1)
    )


def _fallbacks(top: Sequence[Block]) -> Iterator[tuple[int, int, str]]:
    for _kind, attribute, parts in reader_expressions(top):
        fallback = next(
            (
                (args[0][0], sentinel)
                for args in calls(parts, "try")
                if len(args) == _TRY_ARGUMENTS
                and len(args[1]) == 1
                and (sentinel := literal_string(args[1][0])) is not None
                and any(args[0][index : index + len(_INDEX)] == _INDEX for index in range(1, len(args[0])))
            ),
            None,
        )
        if fallback is not None:
            reference, sentinel = fallback
            yield (
                attribute.line,
                attribute.col,
                f'try() turns a missing {reference} element into the string "{sentinel}"; return null instead (one({reference}[*].attr) or a null fallback) so readers test != null.',
            )
