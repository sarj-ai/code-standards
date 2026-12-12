from types import MappingProxyType
from typing import TYPE_CHECKING, Final, final, override

from sarj_iac_lint._hcl import comma_parts, object_members, strip_outer_parentheses, template_expressions, tokens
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
from sarj_iac_lint.rules._expressions import type_text, variables
from sarj_iac_lint.rules._literal_policy import balanced_blocks
from sarj_iac_lint.rules._module_readers import authored_hcl, reader_expressions
from sarj_iac_lint.terraform import TerraformSession


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Block


_EMPTY_SESSION = TerraformSession({})
_EMPTY_DEFAULTS = frozenset({"null", '""', "[]", "{}"})
_GATED_BLOCK_TYPES = frozenset({"resource", "module", "data"})
_GUARD_BLOCK_TYPES = frozenset({"validation", "precondition", "postcondition"})
_OPENERS: Final = MappingProxyType({"(": ")", "[": "]", "{": "}"})
_MIN_BRACKETED_LEN = 2


@final
class NoCoupledBoolPayloadVariables(Rule):
    id = "no-coupled-bool-payload-variables"
    code = "SARJ255"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Collapse coupled boolean toggle and optional payload variables into one nullable object.",
        rationale=(
            "Pairing a type = bool flag with a separate nullable or empty-default payload variable admits two "
            "illegal configurations: enabled = true with an empty payload, and enabled = false with a silently "
            "ignored payload."
        ),
        remediation=(
            "Collapse the boolean toggle and its coupled payload variable(s) into a single optional object({...}) "
            "variable with default = null, and gate resources or expressions on var.<feature> != null."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports authored .tf type = bool variables paired with an optional/empty-default non-boolean variable "
                '(default = null, "", [], or {}) in the same module directory when a ternary expression gates the '
                "payload on the boolean, or when every reader of the payload is inside a resource/module/data block "
                "whose count or for_each references the boolean while other sibling blocks in the module are not gated "
                "by it."
            ),
            "Cross-module variable coupling and tfvars values are not inspected.",
        ),
        examples={
            "coupled-bool-and-payload": RuleExample(
                title="A boolean flag gates a separate optional payload variable",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": (
                        'variable "public_access_enabled" {\n'
                        "  type    = bool\n"
                        "  default = false\n"
                        "}\n"
                        'variable "authorized_networks" {\n'
                        "  type    = list(string)\n"
                        "  default = []\n"
                        "}\n"
                        "locals {\n"
                        "  networks = var.public_access_enabled ? var.authorized_networks : []\n"
                        "}\n"
                    )
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "single-nullable-object": RuleExample(
                title="Represent the optional feature as one nullable object variable",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": (
                        'variable "public_access" {\n'
                        "  type = object({\n"
                        "    authorized_networks = list(string)\n"
                        "  })\n"
                        "  default = null\n"
                        "}\n"
                        "locals {\n"
                        "  networks = var.public_access != null ? var.public_access.authorized_networks : []\n"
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

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if not authored_hcl(path, source) or "variable" not in source:
            return []
        try:
            top = balanced_blocks(source)
        except ValueError:
            return []
        module_blocks = self.session.blocks(path) or top
        optional_payloads = _optional_payload_names(variables(module_blocks))
        if not optional_payloads:
            return []
        readers = tuple(reader_expressions(module_blocks))
        payload_blocks = _payload_reader_blocks(module_blocks, optional_payloads)
        gated_candidates = tuple(block for block in module_blocks if block.type in _GATED_BLOCK_TYPES)
        findings: list[Diagnostic] = []
        for name, block in variables(top).items():
            if type_text(block) != "bool":
                continue
            coupled = _ternary_coupled_payloads(name, optional_payloads, readers) | _block_coupled_payloads(
                name, payload_blocks, gated_candidates
            )
            if not coupled:
                continue
            listed = ", ".join(f'"{item}"' for item in sorted(coupled))
            findings.append(
                Diagnostic(
                    path,
                    block.line,
                    block.col,
                    self.code,
                    f'Boolean variable "{name}" gates optional payload variable(s) ({listed}); collapse them into '
                    "a single optional object({...}) variable with default = null so enabled/payload mismatches are "
                    "unrepresentable.",
                    severity=DefaultLevel.WARNING,
                )
            )
        return findings


def _optional_payload_names(all_vars: Mapping[str, Block]) -> frozenset[str]:
    names: set[str] = set()
    for name, block in all_vars.items():
        if type_text(block) == "bool":
            continue
        default = block.attribute("default")
        if default is not None and default.value.strip() in _EMPTY_DEFAULTS:
            names.add(name)
    return frozenset(names)


def _vars_in_tokens(parts: Sequence[str]) -> set[str]:
    referenced: set[str] = set()
    for lexeme in parts:
        if lexeme.startswith("var."):
            referenced.add(lexeme.split(".")[1])
        elif "${" in lexeme:
            referenced.update(_template_vars(lexeme))
    return referenced


def _template_vars(lexeme: str) -> Iterator[str]:
    for expr in template_expressions(lexeme):
        try:
            inner_parts = tokens(expr)
        except ValueError:
            continue
        for inner in inner_parts:
            if inner.startswith("var."):
                yield inner.split(".")[1]


def _iter_ternaries(parts: tuple[str, ...]) -> Iterator[tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]]:
    parts = strip_outer_parentheses(parts)
    if not parts:
        return
    if parts[0] == "{" and parts[-1] == "}":
        members = object_members(parts)
        if members is not None:
            for value in members.values():
                yield from _iter_ternaries(value)
            return
        parts = parts[1:-1]
    elif parts[0] == "[" and parts[-1] == "]":
        for item in comma_parts(parts[1:-1]):
            if item != parts:
                yield from _iter_ternaries(item)
        return
    if (split := _top_level_ternary(parts)) is not None:
        condition, then_branch, else_branch = split
        yield condition, then_branch, else_branch
        yield from _iter_ternaries(condition)
        yield from _iter_ternaries(then_branch)
        yield from _iter_ternaries(else_branch)
        return
    yield from _nested_ternaries(parts)


def _top_level_ternary(
    parts: tuple[str, ...],
) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]] | None:
    depth = 0
    pending = 0
    question: int | None = None
    for index, lexeme in enumerate(parts):
        if lexeme in _OPENERS:
            depth += 1
        elif lexeme in {")", "]", "}"}:
            depth -= 1
        elif lexeme == "?" and depth == 0:
            if pending == 0:
                question = index
            pending += 1
        elif lexeme == ":" and depth == 0 and pending:
            pending -= 1
            if pending == 0 and question is not None:
                return parts[:question], parts[question + 1 : index], parts[index + 1 :]
    return None


def _nested_ternaries(parts: tuple[str, ...]) -> Iterator[tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]]:
    index = 0
    while index < len(parts):
        opener = parts[index]
        closer = _OPENERS.get(opener)
        if closer is None:
            index += 1
            continue
        depth = 1
        end = index + 1
        while end < len(parts) and depth > 0:
            if parts[end] == opener:
                depth += 1
            elif parts[end] == closer:
                depth -= 1
            end += 1
        sub = parts[index:end]
        if opener in {"{", "["} and len(sub) < len(parts):
            yield from _iter_ternaries(sub)
        elif len(sub) >= _MIN_BRACKETED_LEN:
            for item in comma_parts(parts[index + 1 : end - 1]):
                yield from _iter_ternaries(item)
        index = end


def _ternary_coupled_payloads(
    bool_name: str,
    optional_payloads: frozenset[str],
    readers: Sequence[tuple[str, object, tuple[str, ...]]],
) -> set[str]:
    subject = f"var.{bool_name}"
    coupled: set[str] = set()
    for _kind, _attribute, parts in readers:
        if subject not in parts:
            continue
        for condition, then_branch, else_branch in _iter_ternaries(parts):
            if bool_name not in _vars_in_tokens(condition):
                continue
            then_vars = _vars_in_tokens(then_branch) & optional_payloads
            else_vars = _vars_in_tokens(else_branch) & optional_payloads
            coupled.update((then_vars ^ else_vars) - {bool_name})
    return coupled


def _payload_reader_blocks(module_blocks: Sequence[Block], optional_payloads: frozenset[str]) -> dict[str, list[Block]]:
    readers: dict[str, list[Block]] = {name: [] for name in optional_payloads}
    for block in module_blocks:
        if block.type in {"variable", "check"}:
            continue
        for payload in _block_referenced_vars(block) & optional_payloads:
            readers[payload].append(block)
    return readers


def _block_referenced_vars(block: Block) -> set[str]:
    referenced: set[str] = set()
    for attribute in block.attributes:
        try:
            referenced.update(_vars_in_tokens(tokens(attribute.value)))
        except ValueError:
            continue
    for child in block.blocks:
        if child.type not in _GUARD_BLOCK_TYPES:
            referenced.update(_block_referenced_vars(child))
    return referenced


def _block_coupled_payloads(
    bool_name: str,
    payload_blocks: Mapping[str, list[Block]],
    gated_candidates: Sequence[Block],
) -> set[str]:
    if not any(not _is_gated_by(block, bool_name) for block in gated_candidates):
        return set()
    coupled: set[str] = set()
    for payload, blocks in payload_blocks.items():
        if payload != bool_name and blocks and all(_is_gated_by(block, bool_name) for block in blocks):
            coupled.add(payload)
    return coupled


def _is_gated_by(block: Block, bool_name: str) -> bool:
    if block.type not in _GATED_BLOCK_TYPES:
        return False
    gate = block.attribute("count") or block.attribute("for_each")
    if gate is None:
        return False
    try:
        return bool_name in _vars_in_tokens(tokens(gate.value))
    except ValueError:
        return False
