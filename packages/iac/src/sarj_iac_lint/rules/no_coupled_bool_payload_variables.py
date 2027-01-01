from dataclasses import dataclass
from functools import lru_cache
from itertools import accumulate, dropwhile, takewhile
import re
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, final, override

from sarj_iac_lint._hcl import (
    TernaryParts,
    comma_parts,
    literal_string,
    object_members,
    strip_outer_parentheses,
    template_expressions,
    template_pieces,
    tokens,
    top_level_ternary,
)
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
from sarj_iac_lint.rules._expressions import split_top_level, variables
from sarj_iac_lint.rules._module_readers import authored_hcl, file_top_blocks, safe_tokens
from sarj_iac_lint.terraform import TerraformSession


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Attribute, Block


_EMPTY_SESSION = TerraformSession({})
_EMPTY_DEFAULTS = frozenset({"null", "[]", "{}", "toset([])", "tolist([])", "tomap({})"})
_GATED_BLOCK_TYPES = frozenset({"resource", "module", "data"})
_APPLIED_BLOCK_TYPES = frozenset({"resource", "module"})
_GUARD_BLOCK_TYPES = frozenset({"validation", "precondition", "postcondition"})
_SKIPPED_TOP_BLOCK_TYPES = frozenset({"variable", "check"})
_TOP_GATE_ATTRS = frozenset({"count", "for_each"})
_DYNAMIC_GATE_ATTRS = frozenset({"for_each"})
_EMPTY_GATES = frozenset({"0", *_EMPTY_DEFAULTS} - {"null"})
_TEST_FUNCTIONS = frozenset({"can", "contains", "endswith", "length", "startswith", "strcontains"})
_TESTS = _TEST_FUNCTIONS | {"==", "!=", "<", ">", "<=", ">=", "!", "&&", "||"}
_MAX_MEMBER_DEPTH = 16
_EMPTY_STRS: Final[frozenset[str]] = frozenset()
_OPENERS: Final = MappingProxyType({"(": ")", "[": "]", "{": "}"})
_FIRST_ARGUMENT: Final = slice(1)
_AFTER_FIRST_ARGUMENT: Final = slice(1, None)
_VALUE_ARGUMENTS: Final = MappingProxyType(
    {
        "coalesce": slice(None),
        "concat": slice(None),
        "format": _AFTER_FIRST_ARGUMENT,
        "join": _AFTER_FIRST_ARGUMENT,
        "jsonencode": _FIRST_ARGUMENT,
        "lower": _FIRST_ARGUMENT,
        "merge": slice(None),
        "replace": _FIRST_ARGUMENT,
        "substr": _FIRST_ARGUMENT,
        "toset": _FIRST_ARGUMENT,
        "trimspace": _FIRST_ARGUMENT,
        "trimsuffix": _FIRST_ARGUMENT,
        "try": _FIRST_ARGUMENT,
        "upper": _FIRST_ARGUMENT,
        "yamlencode": _FIRST_ARGUMENT,
    }
)
_MIN_BRACKETED_LEN = 2
_VAR_REF_RE = re.compile(r"(?<![\w.-])var\.([A-Za-z_][\w-]*)")
_LOCAL_REF_RE = re.compile(r"(?<![\w.-])local\.([A-Za-z_][\w-]*)")
_REFERENCE_RE = re.compile(r"[A-Za-z_][\w-]*\.[A-Za-z_]")


@dataclass(frozen=True, slots=True)
class _FlagState:
    flag: str
    on: bool


@dataclass(frozen=True, slots=True)
class _Condition:
    parts: tuple[str, ...]
    holds: bool


@dataclass(frozen=True, slots=True)
class _RefSet:
    vars: frozenset[str]
    locals: frozenset[str]


_EMPTY_REFS: Final = _RefSet(_EMPTY_STRS, _EMPTY_STRS)


@dataclass(frozen=True, slots=True)
class _FlagBranches:
    flag: str
    enabled: tuple[str, ...]
    disabled: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _CandidateBlock:
    gates: frozenset[str]
    payloads: frozenset[str]


@dataclass(frozen=True, slots=True)
class _ModuleContext:
    bool_vars: frozenset[str]
    optional_payloads: frozenset[str]
    bool_locals: Mapping[str, frozenset[str]]
    bool_local_names: frozenset[str]
    local_values: Mapping[str, tuple[str, ...]]
    plain_payload_locals: Mapping[str, frozenset[str]]
    plain_payload_local_names: frozenset[str]
    passed_payload_locals: Mapping[str, frozenset[str]]


@dataclass(frozen=True, slots=True)
class _LocalRead:
    path: tuple[str, ...]
    states: frozenset[_FlagState]


@dataclass(slots=True)
class _ModuleScanState:
    ternary_coupled: dict[str, set[str]]
    payload_gates: dict[str, set[str] | None]
    candidates: list[_CandidateBlock]
    payload_states: dict[str, frozenset[_FlagState]]
    local_reads: dict[_LocalRead, frozenset[tuple[str, ...]]]


@dataclass(slots=True)
class _BlockScope:
    enclosing_gates: frozenset[str]
    own_body_gates: frozenset[str]
    own_gate_attr_names: frozenset[str]
    skip_plain_locals: bool
    block_payloads: set[str] | None
    flag_states: frozenset[_FlagState] = frozenset()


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
                "Reports authored .tf type = bool (including parenthesized (bool)) variables paired with an "
                'optional/empty-default non-boolean variable (default = null, "", [], {}, toset([]), tolist([]), '
                "or tomap({})) in the same module directory when a ternary expression (including template-embedded "
                "ternaries) gates the payload on the boolean, or when every reader of the payload (including through "
                "plain local forwarding wrappers) is inside a resource, module, data, or dynamic block gated by the "
                "boolean (directly or via transitive local aliases) while other sibling infrastructure blocks in the "
                "module are not gated by it."
            ),
            (
                "Whole-module toggle booleans that gate every non-guard resource, module, and data block in the "
                "module (excluding guard-only terraform_data blocks that only hold lifecycle preconditions or "
                "postconditions) are exempted. Cross-module variable coupling, fixtures, generated files, and tfvars "
                "values are not inspected."
            ),
            (
                "A payload read only while the boolean is off, where the other ternary branch reads a value of its own "
                "(var.hosted ? module.app.url : var.external_url), is an alternative source and is not reported."
            ),
            (
                "A payload used by blocks that exist while the boolean is on and by blocks that exist while it is off "
                "(count = var.f ? 1 : 0 beside count = var.f ? 0 : 1) is not reported."
            ),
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
            "coupled-dynamic-block": RuleExample(
                title="A boolean flag gates an optional payload inside a dynamic block",
                outcome=ExampleOutcome.MATCH,
                scenario="dynamic-block",
                files={
                    "main.tf": (
                        'variable "tls_enabled" {\n'
                        "  type    = bool\n"
                        "  default = false\n"
                        "}\n"
                        'variable "tls_ca_pem" {\n'
                        "  type    = string\n"
                        '  default = ""\n'
                        "}\n"
                        'resource "example_service" "app" {\n'
                        '  dynamic "env" {\n'
                        "    for_each = var.tls_enabled ? [1] : []\n"
                        "    content {\n"
                        '      name  = "TLS_CA_PEM"\n'
                        "      value = var.tls_ca_pem\n"
                        "    }\n"
                        "  }\n"
                        "}\n"
                    )
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "single-nullable-object-dynamic": RuleExample(
                title="Gate dynamic blocks on a single nullable object variable",
                outcome=ExampleOutcome.NO_MATCH,
                scenario="dynamic-block",
                files={
                    "main.tf": (
                        'variable "tls" {\n'
                        "  type = object({\n"
                        "    ca_pem = string\n"
                        "  })\n"
                        "  default = null\n"
                        "}\n"
                        'resource "example_service" "app" {\n'
                        '  dynamic "env" {\n'
                        "    for_each = var.tls != null ? [var.tls] : []\n"
                        "    content {\n"
                        '      name  = "TLS_CA_PEM"\n'
                        "      value = env.value.ca_pem\n"
                        "    }\n"
                        "  }\n"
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
        self._last_dir: Path | None = None
        self._last_result: dict[str, tuple[str, ...]] = {}

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix != ".tf" or "variable" not in source or "bool" not in source:
            return []
        cached_top = self.session.file_blocks(path)
        if (top := file_top_blocks(path, source, cached_top)) is None:
            return []
        file_bools = [(name, block) for name, block in variables(top).items() if _is_bool_var(block)]
        if not file_bools or (cached_top is not None and not authored_hcl(path, source)):
            return []
        coupled_map = self._module_coupled(path, top, cached=cached_top is not None)
        return [
            _build_diagnostic(path, self.code, name, block, coupled)
            for name, block in file_bools
            if (coupled := coupled_map.get(name))
        ]

    def _module_coupled(self, path: Path, top: Sequence[Block], *, cached: bool) -> dict[str, tuple[str, ...]]:
        if cached and self._last_dir == path.parent:
            return self._last_result
        coupled_map = _compute_module_coupled(self.session.blocks(path) or top)
        if cached:
            self._last_dir = path.parent
            self._last_result = coupled_map
        return coupled_map


def _build_diagnostic(
    path: Path,
    code: str,
    name: str,
    block: Block,
    coupled: tuple[str, ...],
) -> Diagnostic:
    listed = ", ".join(f'"{item}"' for item in coupled)
    return Diagnostic(
        path,
        block.line,
        block.col,
        code,
        f'Boolean variable "{name}" gates optional payload variable(s) ({listed}); collapse them into '
        "a single optional object({...}) variable with default = null so enabled/payload mismatches are "
        "unrepresentable.",
        severity=DefaultLevel.WARNING,
    )


def _is_bool_var(block: Block) -> bool:
    if (declared_type := block.attribute("type")) is None or "bool" not in declared_type.value:
        return False
    value = declared_type.value.strip()
    if value == "bool":
        return True
    try:
        return strip_outer_parentheses(tokens(value)) == ("bool",)
    except ValueError:
        return False


def _compute_module_coupled(module_blocks: Sequence[Block]) -> dict[str, tuple[str, ...]]:
    all_vars = variables(module_blocks)
    bool_vars = frozenset(name for name, block in all_vars.items() if _is_bool_var(block))
    if not bool_vars:
        return {}
    optional_payloads = _optional_payload_names(all_vars)
    if not optional_payloads:
        return {}
    ctx = _build_module_context(module_blocks, bool_vars, optional_payloads)
    state = _ModuleScanState(
        ternary_coupled={name: set() for name in bool_vars},
        payload_gates=dict.fromkeys(optional_payloads),
        candidates=[],
        payload_states=dict.fromkeys(optional_payloads, frozenset()),
        local_reads={},
    )
    for block in module_blocks:
        if block.type not in _SKIPPED_TOP_BLOCK_TYPES:
            _scan_top_block(block, ctx, state)
    if any(state.ternary_coupled.values()):
        reads = _module_reads(module_blocks, ctx)
        for flag, payloads in state.ternary_coupled.items():
            payloads -= {name for name in payloads if _is_used_without_flag(flag, name, reads)}
    return _collect_coupled_map(bool_vars, state)


def _optional_payload_names(all_vars: Mapping[str, Block]) -> frozenset[str]:
    names: set[str] = set()
    for name, block in all_vars.items():
        if _is_bool_var(block) or (default := block.attribute("default")) is None:
            continue
        stripped = default.value.strip()
        if stripped == '""' or ('"' not in stripped and "".join(stripped.split()) in _EMPTY_DEFAULTS):
            names.add(name)
    return frozenset(names)


def _build_module_context(
    module_blocks: Sequence[Block],
    bool_vars: frozenset[str],
    optional_payloads: frozenset[str],
) -> _ModuleContext:
    resolved = _resolve_local_vars(_collect_local_refs(module_blocks, bool_vars | optional_payloads))
    bool_locals: dict[str, frozenset[str]] = {}
    plain_payload_locals: dict[str, frozenset[str]] = {}
    for local_name, ref_vars in resolved.items():
        if b_refs := ref_vars & bool_vars:
            bool_locals[local_name] = b_refs
        elif p_refs := ref_vars & optional_payloads:
            plain_payload_locals[local_name] = p_refs
    plain_payload_local_names = frozenset(plain_payload_locals)
    local_values = {
        attr.name: safe_tokens(attr.value)
        for block in module_blocks
        if block.type == "locals"
        for attr in block.attributes
        if attr.name in resolved
    }
    passed_refs = {
        name: _passed_refs(local_values[name], optional_payloads, plain_payload_local_names)
        for name in plain_payload_locals
    }
    return _ModuleContext(
        bool_vars=bool_vars,
        optional_payloads=optional_payloads,
        bool_locals=bool_locals,
        bool_local_names=frozenset(bool_locals),
        local_values=local_values,
        plain_payload_locals=plain_payload_locals,
        plain_payload_local_names=plain_payload_local_names,
        passed_payload_locals=_resolve_local_vars(passed_refs),
    )


def _passed_refs(
    parts: tuple[str, ...], optional_payloads: frozenset[str], plain_payload_local_names: frozenset[str]
) -> _RefSet:
    passed = frozenset(leaf[0] for leaf in _value_leaves(parts) if len(leaf) == 1)
    return _RefSet(
        frozenset(name for name in optional_payloads if f"var.{name}" in passed),
        frozenset(name for name in plain_payload_local_names if f"local.{name}" in passed),
    )


def _value_leaves(parts: tuple[str, ...]) -> Iterator[tuple[str, ...]]:
    parts = strip_outer_parentheses(parts)
    if (nested := _nested_values(parts)) is None:
        yield parts
        return
    for value in nested:
        yield from _value_leaves(value)


def _nested_values(parts: tuple[str, ...]) -> Iterable[tuple[str, ...]] | None:
    if len(parts) == 1 and (pieces := template_pieces(parts[0])[1::2]):
        return [safe_tokens(piece[2:-1]) for piece in pieces] if all(p.startswith("${") for p in pieces) else ()
    if parts[:1] == ("{",) and _is_one_group(parts):
        members = object_members(parts)
        return None if members is None else members.values()
    if parts[:1] == ("[",) and _is_one_group(parts):
        return comma_parts(parts[1:-1])
    if parts and parts[0] in _VALUE_ARGUMENTS and parts[1:2] == ("(",) and _is_one_group(parts[1:]):
        return comma_parts(parts[2:-1])[_VALUE_ARGUMENTS[parts[0]]]
    return None


def _is_one_group(parts: tuple[str, ...]) -> bool:
    depths = accumulate((part in _OPENERS) - (part in _OPENERS.values()) for part in parts[:-1])
    return all(depth > 0 for depth in depths)


def _collect_local_refs(
    module_blocks: Sequence[Block],
    interesting_vars: frozenset[str],
) -> dict[str, _RefSet]:
    local_blocks = [block for block in module_blocks if block.type == "locals"]
    all_local_names = frozenset(attr.name for block in local_blocks for attr in block.attributes)
    if not all_local_names:
        return {}
    direct_refs: dict[str, _RefSet] = {}
    for block in local_blocks:
        for attr in block.attributes:
            refs = _extract_relevant_refs(attr.value, interesting_vars, all_local_names)
            if (prev := direct_refs.get(attr.name)) is not None:
                direct_refs[attr.name] = _RefSet(prev.vars | refs.vars, prev.locals | refs.locals)
            else:
                direct_refs[attr.name] = refs
    return direct_refs


def _resolve_local_vars(direct_refs: Mapping[str, _RefSet]) -> dict[str, frozenset[str]]:
    resolved: dict[str, frozenset[str]] = {}
    for name in direct_refs:
        vars_found: set[str] = set()
        seen: set[str] = {name}
        stack = [name]
        while stack:
            refs = direct_refs[stack.pop()]
            vars_found.update(refs.vars)
            for dep in refs.locals:
                if dep in direct_refs and dep not in seen:
                    seen.add(dep)
                    stack.append(dep)
        if vars_found:
            resolved[name] = frozenset(vars_found)
    return resolved


def _scan_top_block(block: Block, ctx: _ModuleContext, state: _ModuleScanState) -> None:
    if block.type in _GATED_BLOCK_TYPES:
        top_gates = _gate_vars_of(block, ("count", "for_each"), ctx)
        is_candidate = not _is_guard_only_terraform_data(block)
        block_payloads: set[str] | None = set() if is_candidate else None
        scope = _BlockScope(
            _EMPTY_STRS,
            top_gates,
            _TOP_GATE_ATTRS,
            skip_plain_locals=False,
            block_payloads=block_payloads,
            flag_states=_gated_states(block, ("count", "for_each"), ctx, frozenset()),
        )
        _walk_block(block, ctx, state, scope)
        if is_candidate and block_payloads is not None:
            state.candidates.append(_CandidateBlock(top_gates, frozenset(block_payloads)))
        return
    scope = _BlockScope(
        _EMPTY_STRS, _EMPTY_STRS, _EMPTY_STRS, skip_plain_locals=block.type == "locals", block_payloads=None
    )
    _walk_block(block, ctx, state, scope)


def _is_guard_only_terraform_data(block: Block) -> bool:
    if (
        block.type != "resource"
        or block.labels[:1] != ("terraform_data",)
        or block.attribute("triggers_replace") is not None
        or any(child.type == "provisioner" for child in block.blocks)
    ):
        return False
    return any(
        grand.type in {"precondition", "postcondition"}
        for child in block.blocks
        if child.type == "lifecycle"
        for grand in child.blocks
    )


def _walk_block(block: Block, ctx: _ModuleContext, state: _ModuleScanState, scope: _BlockScope) -> None:
    units = [(attr,) for attr in block.attributes] if block.type == "locals" else [block.attributes]
    for unit in units:
        always_read = _flags_that_never_drop(unit, ctx, scope.own_body_gates)
        for attr in unit:
            if not (scope.skip_plain_locals and attr.name in ctx.plain_payload_locals):
                _scan_attribute(attr, ctx, state, scope, always_read)
    for child in block.blocks:
        if child.type not in _GUARD_BLOCK_TYPES:
            _walk_block(child, ctx, state, _child_scope(child, ctx, scope))


def _flags_that_never_drop(
    attributes: Sequence[Attribute], ctx: _ModuleContext, gates: frozenset[str]
) -> dict[str, frozenset[str]]:
    enabled: dict[str, set[str]] = {}
    disabled: dict[str, set[str]] = {}
    for attr in attributes:
        if not _has_ternary_candidates(attr.value, ctx):
            continue
        for branches in _passed_flag_branches(attr.value, ctx.bool_vars - gates):
            for reads, parts in ((enabled, branches.enabled), (disabled, branches.disabled)):
                for payload in _passed_payloads(parts, ctx):
                    reads.setdefault(payload, set()).add(branches.flag)
    return {payload: frozenset(flags & disabled.get(payload, set())) for payload, flags in enabled.items()}


def _passed_flag_branches(value: str, bool_vars: frozenset[str]) -> Iterator[_FlagBranches]:
    for leaf in _value_leaves(safe_tokens(value)):
        if (ternary := top_level_ternary(leaf)) and (branches := _flag_branches(ternary, bool_vars)):
            yield branches


def _passed_payloads(parts: tuple[str, ...], ctx: _ModuleContext) -> frozenset[str]:
    refs = _passed_refs(parts, ctx.optional_payloads, ctx.plain_payload_local_names)
    return refs.vars.union(*(ctx.passed_payload_locals.get(name, _EMPTY_STRS) for name in refs.locals))


def _scan_attribute(
    attr: Attribute,
    ctx: _ModuleContext,
    state: _ModuleScanState,
    scope: _BlockScope,
    always_read: Mapping[str, frozenset[str]],
) -> None:
    local_ternary_gates = _scan_ternary_value(attr.value, ctx, state.ternary_coupled, always_read)
    attr_gates = _attribute_gates(attr, scope)
    refs = _extract_relevant_refs(attr.value, ctx.optional_payloads, ctx.plain_payload_local_names)
    for payload in refs.vars:
        _record_payload_read(state.payload_gates, payload, attr_gates, scope.block_payloads)
    for local_name in refs.locals:
        extra = local_ternary_gates.get(local_name, _EMPTY_STRS)
        for payload in ctx.plain_payload_locals[local_name]:
            eff_gates = attr_gates | (extra - always_read.get(payload, _EMPTY_STRS))
            _record_payload_read(state.payload_gates, payload, eff_gates, scope.block_payloads)
    if scope.block_payloads is not None and scope.flag_states:
        for payload in _used_payloads(safe_tokens(attr.value), ctx, scope.flag_states, state.local_reads):
            state.payload_states[payload] |= scope.flag_states


def _used_payloads(
    parts: tuple[str, ...],
    ctx: _ModuleContext,
    states: frozenset[_FlagState],
    local_reads: dict[_LocalRead, frozenset[tuple[str, ...]]],
) -> set[str]:
    used: set[str] = set()
    seen: set[tuple[str, ...]] = set()
    pending = set(_live_reads(parts, ctx, states))
    while pending:
        path = pending.pop()
        seen.add(path)
        root, name, *members = path
        if root == "var" and name in ctx.optional_payloads:
            used.add(name)
        elif root == "local" and name in ctx.plain_payload_local_names and len(members) <= _MAX_MEMBER_DEPTH:
            read = _LocalRead(path, states)
            if read not in local_reads:
                local_reads[read] = frozenset(_live_reads(_member_value(ctx.local_values[name], members), ctx, states))
            pending |= local_reads[read] - seen
    return used


def _live_reads(
    parts: tuple[str, ...], ctx: _ModuleContext, states: frozenset[_FlagState]
) -> Iterator[tuple[str, ...]]:
    flags = {state.flag for state in states}
    pending = [parts]
    while pending:
        for leaf in _value_leaves(pending.pop()):
            if (ternary := top_level_ternary(leaf)) is not None:
                pending.extend(
                    branch
                    for branch, holds in ((ternary.then_branch, True), (ternary.else_branch, False))
                    if _narrowed_states(ternary.condition, ctx, states, holds=holds)
                )
            elif flags.isdisjoint(_mentioned_flags(leaf, ctx)):
                yield from _reads(_passed_tokens(leaf))


def _passed_tokens(leaf: tuple[str, ...]) -> tuple[str, ...]:
    if leaf[:2] == ("{", "for") and _is_one_group(leaf):
        return tuple(takewhile(":".__ne__, dropwhile("in".__ne__, leaf)))
    return leaf


def _narrowed_states(
    condition: tuple[str, ...], ctx: _ModuleContext, states: frozenset[_FlagState], *, holds: bool
) -> frozenset[_FlagState]:
    derived = _flag_states(condition, ctx, holds=holds)
    narrowed = states | derived
    if any(_FlagState(state.flag, not state.on) in narrowed for state in derived):
        return frozenset()
    unknown = _mentioned_flags(condition, ctx) - {state.flag for state in derived}
    return frozenset() if any(state.flag in unknown for state in states) else narrowed


def _mentioned_flags(parts: tuple[str, ...], ctx: _ModuleContext) -> frozenset[str]:
    return _resolved_flags(_refs_in_tokens(parts, ctx.bool_vars, ctx.bool_local_names), ctx)


def _reads(parts: tuple[str, ...]) -> Iterator[tuple[str, ...]]:
    if not _TESTS.isdisjoint(parts):
        return
    for index, lexeme in enumerate(parts, start=1):
        if lexeme.startswith(("var.", "local.")):
            match parts[index:]:
                case ("[", key, "]", *_) if (member := literal_string(key)) is not None:
                    yield (*lexeme.split("."), member)
                case _:
                    yield tuple(lexeme.split("."))
        for expression in template_expressions(lexeme):
            yield from _reads(safe_tokens(expression))


def _member_value(value: tuple[str, ...], members: Sequence[str]) -> tuple[str, ...]:
    for index, member in enumerate(members):
        value = strip_outer_parentheses(value)
        if len(value) == 1:
            return (".".join((value[0], *members[index:])),)
        value = _object_values(value).get(member, ())
    return value


@lru_cache(maxsize=32)
def _object_values(value: tuple[str, ...]) -> Mapping[str, tuple[str, ...]]:
    return object_members(value) or {}


def _attribute_gates(attr: Attribute, scope: _BlockScope) -> frozenset[str]:
    if attr.name not in scope.own_gate_attr_names:
        return scope.own_body_gates
    return scope.own_body_gates if _is_top_level_conditional(attr.value) else scope.enclosing_gates


def _child_scope(child: Block, ctx: _ModuleContext, scope: _BlockScope) -> _BlockScope:
    if child.type == "dynamic":
        fe_gates = _gate_vars_of(child, ("for_each",), ctx)
        return _BlockScope(
            scope.own_body_gates,
            scope.own_body_gates | fe_gates,
            _DYNAMIC_GATE_ATTRS,
            skip_plain_locals=False,
            block_payloads=scope.block_payloads,
            flag_states=_gated_states(child, ("for_each",), ctx, scope.flag_states),
        )
    return _BlockScope(
        scope.own_body_gates,
        scope.own_body_gates,
        _EMPTY_STRS,
        skip_plain_locals=False,
        block_payloads=scope.block_payloads,
        flag_states=scope.flag_states,
    )


def _record_payload_read(
    payload_gates: dict[str, set[str] | None],
    payload: str,
    gates: frozenset[str],
    block_payloads: set[str] | None,
) -> None:
    current = payload_gates[payload]
    if current is None:
        payload_gates[payload] = set(gates)
    elif current:
        current.intersection_update(gates)
    if block_payloads is not None:
        block_payloads.add(payload)


def _collect_coupled_map(bool_vars: frozenset[str], state: _ModuleScanState) -> dict[str, tuple[str, ...]]:
    result: dict[str, tuple[str, ...]] = {}
    for name in bool_vars:
        if coupled := _coupled_for_bool(name, state):
            result[name] = tuple(sorted(coupled))
    return result


def _coupled_for_bool(name: str, state: _ModuleScanState) -> set[str]:
    candidates = state.candidates
    all_candidates_gated = bool(candidates) and all(name in cand.gates for cand in candidates)
    coupled = {
        payload
        for payload in state.ternary_coupled[name]
        if not (all_candidates_gated and any(payload not in cand.payloads for cand in candidates))
    }
    if not all_candidates_gated:
        coupled.update(
            payload for payload, gates in state.payload_gates.items() if payload != name and gates and name in gates
        )
    both_states = {_FlagState(name, on=True), _FlagState(name, on=False)}
    return {payload for payload in coupled if not both_states <= state.payload_states[payload]}


def _gate_vars_of(block: Block, attr_names: tuple[str, ...], ctx: _ModuleContext) -> frozenset[str]:
    if (gate := block.attribute(*attr_names)) is None:
        return _EMPTY_STRS
    return _resolved_flags(_extract_relevant_refs(gate.value, ctx.bool_vars, ctx.bool_local_names), ctx)


def _resolved_flags(refs: _RefSet, ctx: _ModuleContext) -> frozenset[str]:
    return refs.vars.union(*(ctx.bool_locals[name] for name in refs.locals))


def _gated_states(
    block: Block, attr_names: tuple[str, ...], ctx: _ModuleContext, states: frozenset[_FlagState]
) -> frozenset[_FlagState]:
    if (gate := block.attribute(*attr_names)) is None:
        return states
    return _narrowed_states(safe_tokens(gate.value), ctx, states, holds=True)


def _flag_states(condition: tuple[str, ...], ctx: _ModuleContext, *, holds: bool) -> frozenset[_FlagState]:
    states: set[_FlagState] = set()
    seen: set[_Condition] = set()
    pending = [_Condition(condition, holds=holds)]
    while pending:
        current = pending.pop()
        parts = strip_outer_parentheses(current.parts)
        if len(parts) != 1:
            pending.extend(_implied_conditions(parts, holds=current.holds))
        elif (flag := parts[0].removeprefix("var.")) in ctx.bool_vars:
            states.add(_FlagState(flag, current.holds))
        elif (alias := _Condition(parts, current.holds)) not in seen:
            seen.add(alias)
            pending.append(_Condition(ctx.local_values.get(parts[0].removeprefix("local."), ()), current.holds))
    return frozenset(states)


def _implied_conditions(parts: tuple[str, ...], *, holds: bool) -> Iterable[_Condition]:
    if holds and (ternary := top_level_ternary(parts)) is not None:
        if "".join(ternary.else_branch) in _EMPTY_GATES:
            return (_Condition(ternary.condition, holds=True), _Condition(ternary.then_branch, holds=True))
        if "".join(ternary.then_branch) in _EMPTY_GATES:
            return (_Condition(ternary.condition, holds=False), _Condition(ternary.else_branch, holds=True))
        return ()
    if parts[:1] == ("!",) and _is_one_group(parts[1:]):
        return (_Condition(parts[1:], not holds),)
    if holds and len(split_top_level(parts, "||")) > 1:
        return ()
    terms = split_top_level(parts, "&&" if holds else "||")
    return (_Condition(term, holds) for term in terms) if len(terms) > 1 else ()


def _is_top_level_conditional(value: str) -> bool:
    if "?" not in value or ":" not in value:
        return False
    return top_level_ternary(strip_outer_parentheses(safe_tokens(value))) is not None


def _extract_relevant_refs(
    value: str,
    interesting_vars: frozenset[str],
    interesting_locals: frozenset[str],
) -> _RefSet:
    cand_v = (
        frozenset(name for m in _VAR_REF_RE.finditer(value) if (name := m[1]) in interesting_vars)
        if interesting_vars and "var." in value
        else _EMPTY_STRS
    )
    cand_l = (
        frozenset(name for m in _LOCAL_REF_RE.finditer(value) if (name := m[1]) in interesting_locals)
        if interesting_locals and "local." in value
        else _EMPTY_STRS
    )
    if not cand_v and not cand_l:
        return _EMPTY_REFS
    if '"' not in value and "<<" not in value and "#" not in value and "/*" not in value and "//" not in value:
        return _RefSet(cand_v, cand_l)
    return _refs_in_tokens(safe_tokens(value), interesting_vars, interesting_locals)


def _refs_in_tokens(
    parts: Sequence[str],
    interesting_vars: frozenset[str],
    interesting_locals: frozenset[str],
) -> _RefSet:
    found_v: set[str] = set()
    found_l: set[str] = set()
    for lexeme in parts:
        if lexeme.startswith("var."):
            name = lexeme.split(".", 2)[1]
            if name in interesting_vars:
                found_v.add(name)
        elif lexeme.startswith("local."):
            name = lexeme.split(".", 2)[1]
            if name in interesting_locals:
                found_l.add(name)
        elif "${" in lexeme or "%{" in lexeme:
            _collect_template_refs(lexeme, interesting_vars, interesting_locals, found_v, found_l)
    return _RefSet(frozenset(found_v), frozenset(found_l))


def _collect_template_refs(
    lexeme: str,
    interesting_vars: frozenset[str],
    interesting_locals: frozenset[str],
    found_v: set[str],
    found_l: set[str],
) -> None:
    for expr in template_expressions(lexeme):
        for inner in safe_tokens(expr):
            if inner.startswith("var."):
                name = inner.split(".", 2)[1]
                if name in interesting_vars:
                    found_v.add(name)
            elif inner.startswith("local."):
                name = inner.split(".", 2)[1]
                if name in interesting_locals:
                    found_l.add(name)


def _scan_ternary_value(
    value: str,
    ctx: _ModuleContext,
    ternary_coupled: Mapping[str, set[str]],
    always_read: Mapping[str, frozenset[str]],
) -> dict[str, set[str]]:
    local_ternary_gates: dict[str, set[str]] = {}
    for ternary in _value_ternaries(value, ctx):
        _record_ternary(ternary, ctx, ternary_coupled, local_ternary_gates, always_read)
    return local_ternary_gates


def _value_ternaries(value: str, ctx: _ModuleContext) -> Iterator[TernaryParts]:
    if not _has_ternary_candidates(value, ctx):
        return
    parts = safe_tokens(value)
    if "?" in parts:
        yield from _iter_ternaries(parts)
    for lexeme in parts:
        if "${" not in lexeme or "?" not in lexeme or "var." not in lexeme:
            continue
        for expr in template_expressions(lexeme):
            if "?" in expr and "var." in expr and "?" in (expr_parts := safe_tokens(expr)):
                yield from _iter_ternaries(expr_parts)


def _has_ternary_candidates(value: str, ctx: _ModuleContext) -> bool:
    if "?" not in value or "var." not in value or not any(m[1] in ctx.bool_vars for m in _VAR_REF_RE.finditer(value)):
        return False
    if any(m[1] in ctx.optional_payloads for m in _VAR_REF_RE.finditer(value)):
        return True
    return (
        bool(ctx.plain_payload_local_names)
        and "local." in value
        and any(m[1] in ctx.plain_payload_local_names for m in _LOCAL_REF_RE.finditer(value))
    )


def _record_ternary(
    ternary: TernaryParts,
    ctx: _ModuleContext,
    ternary_coupled: Mapping[str, set[str]],
    local_ternary_gates: dict[str, set[str]],
    always_read: Mapping[str, frozenset[str]],
) -> None:
    cond_bools = _refs_in_tokens(ternary.condition, ctx.bool_vars, _EMPTY_STRS).vars
    if not cond_bools:
        return
    then_refs = _refs_in_tokens(ternary.then_branch, ctx.optional_payloads, ctx.plain_payload_local_names)
    else_refs = _refs_in_tokens(ternary.else_branch, ctx.optional_payloads, ctx.plain_payload_local_names)
    alternatives = _replaced_sources(ternary, ctx.bool_vars, then_refs, else_refs)
    for payload in (then_refs.vars ^ else_refs.vars) - alternatives.vars:
        for bool_name in cond_bools - always_read.get(payload, _EMPTY_STRS):
            ternary_coupled[bool_name].add(payload)
    for local_name in (then_refs.locals ^ else_refs.locals) - alternatives.locals:
        local_ternary_gates.setdefault(local_name, set()).update(cond_bools)


def _replaced_sources(
    ternary: TernaryParts, bool_vars: frozenset[str], then_refs: _RefSet, else_refs: _RefSet
) -> _RefSet:
    if (branches := _flag_branches(ternary, bool_vars)) is None:
        return _EMPTY_REFS
    disabled_refs = then_refs if branches.disabled is ternary.then_branch else else_refs
    return disabled_refs if _references(branches.enabled) - _references(branches.disabled) else _EMPTY_REFS


def _flag_branches(ternary: TernaryParts, bool_vars: frozenset[str]) -> _FlagBranches | None:
    condition = strip_outer_parentheses(ternary.condition)
    negated = condition[:1] == ("!",)
    flag = strip_outer_parentheses(condition[1:] if negated else condition)
    if len(flag) != 1 or (name := flag[0].removeprefix("var.")) not in bool_vars:
        return None
    if negated:
        return _FlagBranches(name, ternary.else_branch, ternary.then_branch)
    return _FlagBranches(name, ternary.then_branch, ternary.else_branch)


def _references(parts: tuple[str, ...]) -> frozenset[str]:
    return frozenset(_reference_lexemes(parts))


def _reference_lexemes(parts: tuple[str, ...]) -> Iterator[str]:
    embedded = (inner for lexeme in parts for expr in template_expressions(lexeme) for inner in safe_tokens(expr))
    return (lexeme for lexeme in (*parts, *embedded) if _REFERENCE_RE.match(lexeme))


def _addresses(parts: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(
        ".".join(lexeme.split(".")[: 3 if lexeme.startswith("data.") else 2]) for lexeme in _reference_lexemes(parts)
    )


def _body_attributes(block: Block) -> Iterator[Attribute]:
    yield from block.attributes
    for child in block.blocks:
        if child.type not in _GUARD_BLOCK_TYPES:
            yield from _body_attributes(child)


@dataclass(frozen=True, slots=True)
class _TernaryReads:
    condition: tuple[str, ...]
    branches: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _AttributeReads:
    is_gate: bool
    values: tuple[str, ...]
    addresses: tuple[str, ...]
    ternaries: tuple[_TernaryReads, ...]


@dataclass(frozen=True, slots=True)
class _ModuleReads:
    nodes: Mapping[str, tuple[_AttributeReads, ...]]
    applied_blocks: tuple[tuple[_AttributeReads, ...], ...]


def _module_reads(module_blocks: Sequence[Block], ctx: _ModuleContext) -> _ModuleReads:
    nodes: dict[str, tuple[_AttributeReads, ...]] = {}
    for block in module_blocks:
        if block.type == "locals":
            nodes.update({f"local.{attr.name}": (_attribute_reads(attr, ctx),) for attr in block.attributes})
        elif block.type in _GATED_BLOCK_TYPES:
            gates = (attr for attr in block.attributes if attr.name in _TOP_GATE_ATTRS)
            nodes[_block_address(block)] = _all_reads(gates, ctx)
    applied_blocks = tuple(
        _all_reads(_body_attributes(block), ctx)
        for block in module_blocks
        if block.type in _APPLIED_BLOCK_TYPES and not _is_guard_only_terraform_data(block)
    )
    return _ModuleReads(_in_dependency_order(nodes), applied_blocks)


def _block_address(block: Block) -> str:
    return ".".join(block.labels if block.type == "resource" else (block.type, *block.labels))


def _all_reads(attributes: Iterable[Attribute], ctx: _ModuleContext) -> tuple[_AttributeReads, ...]:
    return tuple(_attribute_reads(attr, ctx) for attr in attributes)


def _attribute_reads(attr: Attribute, ctx: _ModuleContext) -> _AttributeReads:
    parts = safe_tokens(attr.value)
    return _AttributeReads(
        is_gate=attr.name in _TOP_GATE_ATTRS,
        values=tuple(_unconditional_values(parts, ctx)),
        addresses=_addresses(parts),
        ternaries=tuple(
            _TernaryReads(_addresses(ternary.condition), _addresses(ternary.then_branch + ternary.else_branch))
            for ternary in _value_ternaries(attr.value, ctx)
        ),
    )


def _unconditional_values(parts: tuple[str, ...], ctx: _ModuleContext) -> Iterator[str]:
    for leaf in _value_leaves(parts):
        if len(leaf) == 1:
            yield leaf[0]
        elif (ternary := top_level_ternary(leaf)) and not _tests_a_flag(ternary.condition, ctx):
            yield from _unconditional_values(ternary.then_branch, ctx)
            yield from _unconditional_values(ternary.else_branch, ctx)


def _tests_a_flag(condition: tuple[str, ...], ctx: _ModuleContext) -> bool:
    refs = _refs_in_tokens(condition, ctx.bool_vars, ctx.bool_local_names)
    return bool(refs.vars or refs.locals)


def _in_dependency_order(nodes: Mapping[str, tuple[_AttributeReads, ...]]) -> dict[str, tuple[_AttributeReads, ...]]:
    ordered: dict[str, tuple[_AttributeReads, ...]] = {}
    seen: set[str] = set()
    stack = [(name, False) for name in nodes]
    while stack:
        name, is_ready = stack.pop()
        if is_ready:
            ordered[name] = nodes[name]
        elif name not in seen:
            seen.add(name)
            stack.append((name, True))
            stack.extend((address, False) for attr in nodes[name] for address in attr.addresses if address in nodes)
    return ordered


def _is_used_without_flag(flag: str, payload: str, reads: _ModuleReads) -> bool:
    use = _PayloadUse(f"var.{flag}", payloads={f"var.{payload}"}, followers={f"var.{flag}"})
    for address, attributes in reads.nodes.items():
        if any(use.passes(attr) and not use.signals_flag(attr) for attr in attributes):
            use.payloads.add(address)
        elif any(use.mentions_flag(attr) for attr in attributes):
            use.followers.add(address)
    return any(use.is_direct(attributes) for attributes in reads.applied_blocks)


@dataclass(slots=True)
class _PayloadUse:
    flag: str
    payloads: set[str]
    followers: set[str]

    def is_direct(self, attributes: tuple[_AttributeReads, ...]) -> bool:
        return any(self.passes(attr) for attr in attributes) and not any(
            self.mentions_flag(attr) if attr.is_gate else self.signals_flag(attr) for attr in attributes
        )

    def passes(self, attr: _AttributeReads) -> bool:
        return not self.payloads.isdisjoint(attr.values)

    def mentions_flag(self, attr: _AttributeReads) -> bool:
        return not self.followers.isdisjoint(attr.addresses)

    def signals_flag(self, attr: _AttributeReads) -> bool:
        if not self.mentions_flag(attr):
            return False
        own_gates = sum(
            ternary.condition.count(self.flag)
            for ternary in attr.ternaries
            if not self.payloads.isdisjoint(ternary.branches)
        )
        return sum(address in self.followers for address in attr.addresses) > own_gates


def _iter_ternaries(parts: tuple[str, ...]) -> Iterator[TernaryParts]:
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
    if (split := top_level_ternary(parts)) is not None:
        yield split
        yield from _iter_ternaries(split.condition)
        yield from _iter_ternaries(split.then_branch)
        yield from _iter_ternaries(split.else_branch)
        return
    yield from _nested_ternaries(parts)


def _nested_ternaries(parts: tuple[str, ...]) -> Iterator[TernaryParts]:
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
