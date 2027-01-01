from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import call_arguments, conditional_branches, literal_string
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
_SKIPPED_BY_COALESCE = frozenset({_EMPTY, ("null",)})
_FAILURE_HANDLERS = frozenset({"try", "can"})
_TRY_ARGUMENTS = 2
_LAUNCH_TEMPLATE_VERSIONS = frozenset({"$Default", "$Latest"})
_LATEST_VERSION = '"latest"'
_INDEX = ("[", "0", "]")
_TRAVERSAL = frozenset({"[", ".", "*"})

_CHANGE_TOGETHER = 'Change every caller and reader together: "" != null and null != "" are both true.'

_EMPTY_SESSION = TerraformSession({})


@dataclass(frozen=True, slots=True)
class _Call:
    start: int
    arguments: tuple[tuple[str, ...], ...]


@final
class NoStringAbsenceSentinel(Rule):
    id = "no-string-absence-sentinel"
    code = "SARJ245"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Use null, not an empty or constant string, for an absent Terraform value.",
        rationale=(
            'An empty or constant string that stands for "absent" is a legal value of the type: readers must '
            'remember to test for it, a caller\'s null bypasses a default of "" unless nullable = false, and a missed test '
            "passes the sentinel to a provider or an application as if it were real. coalesce() skips empty strings and null, so "
            'coalesce(value, "") never returns its fallback: Terraform fails when value is not set.'
        ),
        remediation=(
            "Declare default = null and test != null, produce null in conditional arms, and export a counted "
            "resource attribute with one(res[*].attr) or a null fallback instead of a string. "
            'Change every caller and reader in the same edit: a caller that still passes "" passes a != null test, and null '
            'passes a != "" test, so a gated resource is created. A required variable needs no default: its callers can pass null. '
            "Remove nullable = false from a variable that takes null. "
            "Drop an empty or null argument of coalesce() and test != null where every other argument can be absent."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            'Reports a type = string variable with no default or default = "" when a reader in the same module directory compares it with "". With default = "", which already marks "" as absent, compact() and coalesce() count too; without a default they do not, because they skip null as well and so do not show which one the caller uses.',
            'Reports a local whose conditional arm is "" when a reader compares it with "" or compacts it, and try(<reference>[0]..., "<literal>") fallbacks anywhere outside guard blocks. "$Default" and "$Latest" are real launch template versions, so such a try() is not reported as the last argument of coalesce(). An attribute version = try(<reference>[0], "latest") whose reference contains "secret" is not reported either: "latest" is a real Secret Manager version.',
            'Reports a literal "" or null argument of coalesce(), except anywhere inside try() or can(). A literal in parentheses and calls inside guard blocks or string templates are not read.',
            "A root module output that is null is left out of the state: terraform output fails for it, and a terraform_remote_state reader needs try(..., null).",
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
            "empty-coalesce-fallback": RuleExample(
                scenario="coalesce",
                title="Report a coalesce() fallback that never applies",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": 'locals {\n  registry = coalesce(module.access.bucket_name, "")\n}\n'},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "real-coalesce-fallback": RuleExample(
                scenario="coalesce",
                title="Give coalesce() a fallback it can return",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": 'locals {\n  registry = coalesce(module.access.bucket_name, "${var.project}-registry")\n}\n'
                },
                focus_path="main.tf",
                expected_count=0,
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
        own = tuple(reader_expressions(top))
        module = self.session.blocks(path) or top
        return sorted(
            (
                Diagnostic(path, line, col, self.code, message, severity=DefaultLevel.WARNING)
                for line, col, message in (*_inputs(top, own, module), *_fallbacks(own), *_skipped_arguments(own))
            ),
            key=lambda diagnostic: (diagnostic.line, diagnostic.col),
        )


def _inputs(top: Sequence[Block], own: Sequence[Expression], module: Sequence[Block]) -> Iterator[tuple[int, int, str]]:
    for block in top:
        if block.type == "variable" and len(block.labels) == 1:
            kind, default = block.attribute("type"), block.attribute("default")
            empty_default = default is not None and default.value.strip() == '""'
            if (
                kind is not None
                and kind.value.strip() == "string"
                and (default is None or empty_default)
                and _tests_empty(f"var.{block.labels[0]}", module, empty_is_absent=empty_default)
            ):
                yield (
                    block.line,
                    block.col,
                    f'Variable "{block.labels[0]}" uses "" to mean absent and its readers test for it; declare default = null and test != null instead. {_CHANGE_TOGETHER}',
                )
    for kind, attribute, parts in own:
        if (
            kind == "locals"
            and _EMPTY in conditional_branches(parts)
            and _tests_empty(f"local.{attribute.name}", module, empty_is_absent=True)
        ):
            yield (
                attribute.line,
                attribute.col,
                f'Local "{attribute.name}" uses "" to mean absent and its readers test for it; produce null in that arm (one(res[*].attr) for a counted resource) and test != null instead. {_CHANGE_TOGETHER}',
            )


def _tests_empty(subject: str, module: Sequence[Block], *, empty_is_absent: bool) -> bool:
    return any(
        "" in compared_literals(parts, subject)
        or (
            empty_is_absent
            and (
                any(_element(args[0], subject) for args in calls(parts, "compact") if len(args) == 1)
                or any((subject,) in args for args in calls(parts, "coalesce"))
            )
        )
        for _kind, _attribute, parts in reader_expressions(module, subject)
    )


def _element(items: tuple[str, ...], subject: str) -> bool:
    return any(
        items[index] == subject and items[index - 1] in {"[", ","} and items[index + 1] in {",", "]"}
        for index in range(1, len(items) - 1)
    )


def _fallbacks(own: Sequence[Expression]) -> Iterator[tuple[int, int, str]]:
    for _kind, attribute, parts in own:
        if attribute.name == "version" and _is_latest_fallback(parts):
            continue
        last_choices = set(_last_choices(parts))
        fallback = next(
            (
                (reference, sentinel)
                for call in _located_calls(parts, "try")
                if len(args := call.arguments) == _TRY_ARGUMENTS
                and len(args[1]) == 1
                and (sentinel := literal_string(args[1][0])) is not None
                and not (sentinel in _LAUNCH_TEMPLATE_VERSIONS and call.start in last_choices)
                and (reference := _indexed_reference(args[0])) is not None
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


def _is_latest_fallback(parts: tuple[str, ...]) -> bool:
    arguments = call_arguments(parts) if parts[:1] == ("try",) else None
    return (
        arguments is not None
        and len(arguments) == _TRY_ARGUMENTS
        and arguments[1] == (_LATEST_VERSION,)
        and "try" not in arguments[0]
        and any("secret" in part.lower() for part in arguments[0])
    )


def _last_choices(parts: tuple[str, ...]) -> Iterator[int]:
    for call in _located_calls(parts, "coalesce"):
        if (choices := call.arguments) and call_arguments(choices[-1]) is not None:
            yield call.start + len(("coalesce", "(")) + sum(len(choice) + 1 for choice in choices[:-1])


def _located_calls(parts: tuple[str, ...], name: str) -> Iterator[_Call]:
    for index in range(len(parts) - 1):
        if parts[index : index + 2] == (name, "("):
            yield _Call(index, next(calls(parts[index:], name), ()))


def _indexed_reference(parts: tuple[str, ...]) -> str | None:
    return next(
        (
            parts[start].removesuffix(".")
            for start in _unguarded(parts)
            if parts[start][0].isidentifier()
            and parts[start] != "in"
            and (start == 0 or parts[start - 1] != ".")
            and _traverses_index(parts, start)
        ),
        None,
    )


def _traverses_index(parts: tuple[str, ...], start: int) -> bool:
    depth = 0
    for index in range(start + 1, len(parts)):
        if depth == 0:
            if parts[index : index + len(_INDEX)] == _INDEX:
                return True
            if parts[index] not in _TRAVERSAL and parts[index - 1] != ".":
                return False
        depth += (parts[index] == "[") - (parts[index] == "]")
    return False


def _skipped_arguments(own: Sequence[Expression]) -> Iterator[tuple[int, int, str]]:
    message = (
        'coalesce() skips "" and null, so it never returns this argument: Terraform fails when every other one is '
        "absent; drop it and test != null where the value can be absent."
    )
    for _kind, attribute, parts in own:
        if any(not _SKIPPED_BY_COALESCE.isdisjoint(args) for args in _unguarded_coalesces(parts)):
            yield attribute.line, attribute.col, message


def _unguarded_coalesces(parts: tuple[str, ...]) -> Iterator[tuple[tuple[str, ...], ...]]:
    for index in _unguarded(parts):
        if parts[index : index + 2] == ("coalesce", "("):
            yield next(calls(parts[index:], "coalesce"), ())


def _unguarded(parts: tuple[str, ...]) -> Iterator[int]:
    callers: list[str] = []
    for index, part in enumerate(parts):
        if part == "(":
            callers.append(parts[index - 1] if index else "")
        elif part == ")":
            callers.pop()
        elif _FAILURE_HANDLERS.isdisjoint(callers):
            yield index
