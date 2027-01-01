from dataclasses import dataclass
import re
from types import MappingProxyType
from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import (
    TernaryParts,
    call_arguments,
    comma_parts,
    literal_string,
    object_members,
    strip_outer_parentheses,
    template_expressions,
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
from sarj_iac_lint.rules._deployment_identity import NORMALIZERS, deployment_identities
from sarj_iac_lint.rules._expressions import split_top_level, variables
from sarj_iac_lint.rules._module_readers import authored_hcl, calls, file_top_blocks, safe_tokens
from sarj_iac_lint.rules.no_environment_conditional import ENVIRONMENT_SEGMENTS
from sarj_iac_lint.rules.no_terraform_guard_blocks import closes_variable_input
from sarj_iac_lint.terraform import TerraformSession


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Block
    from sarj_iac_lint.rules._deployment_identity import Identity, Reference


_EMPTY_SESSION = TerraformSession({})
_IGNORED_LITERALS = frozenset({"", "true", "false"})
_LOCAL_RE = re.compile(r"(?<![\w.-])local\.([A-Za-z_][\w-]*)")
_SEGMENT_RE = re.compile(r"[^a-z0-9]+")
_SKIPPED_TOP_BLOCK_TYPES = frozenset({"variable", "check"})
_GUARD_BLOCK_TYPES = frozenset({"validation", "precondition", "postcondition"})
_COLLECTION_WRAPPERS = frozenset({"toset", "tolist"})
_CALL_PRECEDING_KEYWORDS = frozenset({"if", "in"})
_READER_TRIGGERS = ("==", "!=", "contains", "lookup", "try")
_CONTAINS_ARGS = 2
_LOOKUP_ARGS = 3
_MIN_TRY_ARGS = 2
_BINARY_PAIR = 2
_TRY_INDEX_OFFSET = 2
_MAX_SHOWN_LITERALS = 3
_LOCAL_PREFIX = "local."
_MAX_NESTED_VALUES = 16
_VALUE_ARGUMENTS = MappingProxyType({"replace": 0, "split": 1, "tonumber": 0, "trimprefix": 0, "trimsuffix": 0})
_FALLBACK_ARGUMENTS = MappingProxyType({"try": 1, "lookup": 2})


@dataclass(frozen=True, slots=True)
class _Reader:
    local: str | None
    value: str


@dataclass(frozen=True, slots=True)
class _ComparisonMatch:
    name: str
    literal: str


@dataclass(frozen=True, slots=True)
class _NestedValues:
    compared: tuple[str, ...]
    values: tuple[tuple[str, ...], ...]
    fallbacks: tuple[tuple[str, ...], ...]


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
                "Reports authored .tf variables with type = string (including parenthesized (string)) that lack a "
                "closed-set validation block when a reader expression in the same module directory (outside variable, "
                "check, validation, precondition, and postcondition blocks) compares var.<name> (directly or through "
                "lower/upper/trimspace normalizers) against non-empty, non-boolean string literals via ==, !=, "
                "contains([...], ...) (including toset/tolist wrappers), 3-argument lookup({ ... }, var.<name>, "
                "<default>), try({ ... }[var.<name>], <default>), or ${...} template interpolations."
            ),
            (
                'Empty-string checks (owned by SARJ245), "true"/"false" checks (owned by SARJ251), deployment or '
                "environment identity variables (owned by SARJ204), and direct literal-map indexing without a fallback "
                "(which fails at plan time on unknown keys) are excluded."
            ),
            (
                "Satisfied by any validation block accepted as input-closing by SARJ222, as well as && conjunctions "
                "containing a closing conjunct, nullable closed-set validations (var.<name> == null || ... or ternary "
                "null guards), toset/tolist wrappers, and normalized subject comparisons."
            ),
            (
                "A literal compared by == or != in a conditional, or a key in try() or lookup(), is not counted when the "
                "remaining branch, or every later argument, is the variable itself, also through lower(), upper(), "
                "trimspace(), trimprefix(), trimsuffix(), replace(), split() or tonumber(), or as the only item of a list "
                "or object. Still reported: a conditional inside another function call, a string template or a for "
                "expression, a contains() test, text built around the value, and a result stored in a local that is "
                'compared (local.x == "...") or looked up. A comparison of that local through an index, a loop or another '
                "function is not followed."
            ),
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
            "unvalidated-lookup-fallback": RuleExample(
                scenario="lookup-fallback",
                title="A string mode variable indexed through 3-argument lookup() with a silent fallback",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": (
                        'variable "trace_runtime" {\n'
                        "  type    = string\n"
                        '  default = "disabled"\n'
                        "}\n"
                        "locals {\n"
                        "  endpoint = lookup({\n"
                        '    kubernetes = "http://10.0.0.1:4318"\n'
                        '    vm         = "http://10.0.0.2:4318"\n'
                        "  }, var.trace_runtime, null)\n"
                        "}\n"
                    )
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "closed-set-lookup-fallback": RuleExample(
                scenario="lookup-fallback",
                title="Validate the allowed string keys before using lookup() with a fallback",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": (
                        'variable "trace_runtime" {\n'
                        "  type    = string\n"
                        '  default = "disabled"\n'
                        "  validation {\n"
                        '    condition     = contains(["disabled", "kubernetes", "vm"], var.trace_runtime)\n'
                        '    error_message = "trace_runtime must be disabled, kubernetes, or vm."\n'
                        "  }\n"
                        "}\n"
                        "locals {\n"
                        "  endpoint = lookup({\n"
                        '    kubernetes = "http://10.0.0.1:4318"\n'
                        '    vm         = "http://10.0.0.2:4318"\n'
                        "  }, var.trace_runtime, null)\n"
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
        self._literals_by_dir: dict[Path, dict[str, tuple[str, ...]]] = {}
        self._identities_by_dir: dict[Path, dict[Reference, Identity]] | None = None

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix != ".tf" or "variable" not in source or "string" not in source:
            return []
        cached_top = self.session.file_blocks(path)
        if (top := file_top_blocks(path, source, cached_top)) is None:
            return []
        candidates = [
            (name, block)
            for name, block in variables(top).items()
            if _is_string_type(block) and not _has_closing_validation(block) and not _is_environment_name(name)
        ]
        if not candidates or (cached_top is not None and not authored_hcl(path, source)):
            return []
        is_cached = cached_top is not None
        literals_by_var = self._module_literals(path, top, cached=is_cached)
        findings: list[Diagnostic] = []
        for name, block in candidates:
            literals = literals_by_var.get(name)
            if not literals or self._is_session_identity(path, name, top, cached=is_cached):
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

    def _module_literals(self, path: Path, top: tuple[Block, ...], *, cached: bool) -> Mapping[str, tuple[str, ...]]:
        if cached and (existing := self._literals_by_dir.get(path.parent)) is not None:
            return existing
        literals = _module_compared_literals(self.session.blocks(path) or top)
        if cached:
            self._literals_by_dir[path.parent] = literals
        return literals

    def _is_session_identity(self, path: Path, name: str, top: tuple[Block, ...], *, cached: bool) -> bool:
        if cached and not self.session.has_overrides(path):
            if self._identities_by_dir is None:
                self._identities_by_dir = deployment_identities(self.session.modules())
            identities = self._identities_by_dir.get(path.parent, {})
        else:
            module_blocks = self.session.blocks(path) or top
            identities = deployment_identities({path.parent: module_blocks}).get(path.parent, {})
        return ("var", name) in identities


def _is_string_type(block: Block) -> bool:
    if (declared_type := block.attribute("type")) is None or "string" not in declared_type.value:
        return False
    value = declared_type.value.strip()
    if value == "string":
        return True
    return strip_outer_parentheses(safe_tokens(value)) == ("string",)


def _is_environment_name(name: str) -> bool:
    segments = {part for part in _SEGMENT_RE.split(name.lower()) if part}
    return bool(segments & ENVIRONMENT_SEGMENTS)


def _has_closing_validation(block: Block) -> bool:
    var_name = block.labels[0]
    for child in block.blocks:
        if child.type != "validation" or child.labels:
            continue
        if closes_variable_input(block, child):
            return True
        if (condition := child.attribute("condition")) is None:
            continue
        parts = safe_tokens(condition.value)
        if parts and _condition_closes_variable(parts, var_name):
            return True
    return False


def _condition_closes_variable(parts: tuple[str, ...], var_name: str) -> bool:
    parts = strip_outer_parentheses(parts)
    if not parts:
        return False
    if (ternary := top_level_ternary(parts)) is not None:
        return _ternary_closes_variable(ternary, var_name)
    disjuncts = split_top_level(parts, "||")
    if len(disjuncts) > 1:
        return _disjuncts_close_variable(disjuncts, var_name)
    conjuncts = split_top_level(parts, "&&")
    if len(conjuncts) > 1:
        return any(_condition_closes_variable(conjunct, var_name) for conjunct in conjuncts)
    return _atomic_closes_variable(parts, var_name)


def _ternary_closes_variable(ternary: TernaryParts, var_name: str) -> bool:
    if _is_null_comparison(ternary.condition, var_name, "==") and strip_outer_parentheses(ternary.then_branch) == (
        "true",
    ):
        return _condition_closes_variable(ternary.else_branch, var_name)
    if _is_null_comparison(ternary.condition, var_name, "!=") and strip_outer_parentheses(ternary.else_branch) == (
        "true",
    ):
        return _condition_closes_variable(ternary.then_branch, var_name)
    return False


def _disjuncts_close_variable(disjuncts: Sequence[tuple[str, ...]], var_name: str) -> bool:
    has_closer = False
    for term in disjuncts:
        if _is_null_comparison(term, var_name, "=="):
            continue
        if not _condition_closes_variable(term, var_name):
            return False
        has_closer = True
    return has_closer


def _atomic_closes_variable(parts: tuple[str, ...], var_name: str) -> bool:
    if not parts:
        return False
    if parts[0] == "contains" and (args := call_arguments(parts)) is not None:
        return len(args) == _CONTAINS_ARGS and _unwrap_var(args[1]) == var_name and _is_literal_collection(args[0])
    if parts[0] == "can" and (args := call_arguments(parts)) is not None:
        return len(args) == 1 and _format_check_closes_variable(strip_outer_parentheses(args[0]), var_name)
    return _equality_closes_variable(parts, var_name)


def _format_check_closes_variable(inner: tuple[str, ...], var_name: str) -> bool:
    if not inner or (args := call_arguments(inner)) is None:
        return False
    match inner[0], args:
        case "cidrnetmask", (value,):
            return _unwrap_var(value) == var_name
        case "cidrhost", (value, number):
            stripped = strip_outer_parentheses(number)
            return _unwrap_var(value) == var_name and len(stripped) == 1 and stripped[0].isdigit()
        case "regex", (pattern, value):
            return _unwrap_var(value) == var_name and _operand_literal(pattern) is not None
        case _:
            return False


def _is_literal_collection(raw: tuple[str, ...]) -> bool:
    items = _unwrap_list_collection(raw)
    if items[:1] != ("[",) or items[-1:] != ("]",):
        return False
    elements = comma_parts(items[1:-1])
    return bool(elements) and all(_operand_literal(item) is not None for item in elements)


def _equality_closes_variable(parts: tuple[str, ...], var_name: str) -> bool:
    sides = split_top_level(parts, "==")
    if len(sides) != _BINARY_PAIR:
        return False
    left, right = sides
    return (_unwrap_var(left) == var_name and _operand_literal(right) is not None) or (
        _unwrap_var(right) == var_name and _operand_literal(left) is not None
    )


def _is_null_comparison(parts: tuple[str, ...], var_name: str, operator: str) -> bool:
    sides = split_top_level(strip_outer_parentheses(parts), operator)
    if len(sides) != _BINARY_PAIR:
        return False
    left, right = strip_outer_parentheses(sides[0]), strip_outer_parentheses(sides[1])
    subject = (f"var.{var_name}",)
    return (left == subject and right == ("null",)) or (right == subject and left == ("null",))


def _module_compared_literals(module_blocks: Sequence[Block]) -> dict[str, tuple[str, ...]]:
    found: dict[str, set[str]] = {}
    readers = list(_readers(module_blocks))
    compared_locals = _compared_locals(readers)
    for reader in readers:
        _scan_reader_value(reader.value, found, closed=reader.local in compared_locals)
    return {name: tuple(sorted(values)) for name, values in found.items() if values}


def _readers(module_blocks: Sequence[Block]) -> Iterator[_Reader]:
    stack = [block for block in reversed(module_blocks) if block.type not in _SKIPPED_TOP_BLOCK_TYPES]
    while stack:
        block = stack.pop()
        for attribute in block.attributes:
            yield _Reader(attribute.name if block.type == "locals" else None, attribute.value)
        stack.extend(child for child in reversed(block.blocks) if child.type not in _GUARD_BLOCK_TYPES)


def _compared_locals(readers: Sequence[_Reader]) -> frozenset[str | None]:
    found: dict[str, set[str]] = {}
    for reader in readers:
        if _LOCAL_PREFIX in reader.value:
            _scan_reader_value(reader.value, found, closed=False)
    compared: set[str | None] = {name.removeprefix(_LOCAL_PREFIX) for name in found if name.startswith(_LOCAL_PREFIX)}
    pending = list(compared)
    while pending:
        current = pending.pop()
        sources = {
            match[1] for reader in readers if reader.local == current for match in _LOCAL_RE.finditer(reader.value)
        } - compared
        compared |= sources
        pending.extend(sources)
    return frozenset(compared)


def _scan_reader_value(val: str, found: dict[str, set[str]], *, closed: bool) -> None:
    if not _has_reader_trigger(val):
        return
    if parts := safe_tokens(val):
        (_scan_expression_literals if closed else _scan_closed_literals)(parts, found)
    if "${" in val or "%{" in val:
        _scan_template_literals(val, found)


def _has_reader_trigger(value: str) -> bool:
    return ("var." in value or _LOCAL_PREFIX in value) and any(trigger in value for trigger in _READER_TRIGGERS)


def _scan_closed_literals(parts: tuple[str, ...], found: dict[str, set[str]], depth: int = 0) -> None:
    parts = strip_outer_parentheses(parts)
    nested = _nested_values(parts) if depth < _MAX_NESTED_VALUES else None
    if nested is None:
        _scan_expression_literals(parts, found)
        return
    own: dict[str, set[str]] = {}
    _scan_expression_literals(nested.compared, own)
    for name, literals in own.items():
        if not all(_keeps_value(fallback, name) for fallback in nested.fallbacks):
            found.setdefault(name, set()).update(literals)
    for value in nested.values:
        _scan_closed_literals(value, found, depth + 1)


def _nested_values(parts: tuple[str, ...]) -> _NestedValues | None:
    if (ternary := top_level_ternary(parts)) is not None:
        return _NestedValues(ternary.condition, (ternary.then_branch, ternary.else_branch), (parts,))
    if parts and parts[0] in _FALLBACK_ARGUMENTS and (args := call_arguments(parts)) is not None:
        return _NestedValues(parts, args, args[_FALLBACK_ARGUMENTS[parts[0]] :])
    if (members := _group_members(parts)) is not None:
        return _NestedValues((), members, ())
    return None


def _group_members(parts: tuple[str, ...]) -> tuple[tuple[str, ...], ...] | None:
    if parts[:1] == ("[",) and _matching_close(parts, 0, "[", "]") == len(parts) - 1:
        return comma_parts(parts[1:-1])
    if parts[:1] == ("{",) and _matching_close(parts, 0, "{", "}") == len(parts) - 1:
        return None if (members := object_members(parts)) is None else tuple(members.values())
    return None


def _keeps_value(parts: tuple[str, ...], name: str) -> bool:
    pending = [parts]
    while pending:
        value = strip_outer_parentheses(pending.pop())
        if (ternary := top_level_ternary(value)) is not None:
            outcome = _unlisted_outcome(ternary.condition, name)
            pending.extend(
                [ternary.then_branch] * (outcome is not False) + [ternary.else_branch] * (outcome is not True)
            )
        elif (source := _value_source(value)) is not None:
            pending.append(source)
        elif _unwrap_var(value) != name:
            return False
    return True


def _value_source(parts: tuple[str, ...]) -> tuple[str, ...] | None:
    if (members := _group_members(parts)) is not None:
        return members[0] if len(members) == 1 else None
    if parts and parts[0] in _VALUE_ARGUMENTS and (end := _matching_close(parts, 1, "(", ")")) is not None:
        args = comma_parts(parts[2:end])
        rest = parts[end + 1 :]
        index = _VALUE_ARGUMENTS[parts[0]]
        if index < len(args) and (not rest or (rest[0] == "[" and _matching_close(rest, 0, "[", "]") == len(rest) - 1)):
            return args[index]
    return None


def _unlisted_outcome(condition: tuple[str, ...], name: str, depth: int = 0) -> bool | None:
    if depth == _MAX_NESTED_VALUES:
        return None
    condition = strip_outer_parentheses(condition)
    for operator, decisive in (("||", True), ("&&", False)):
        if len(terms := split_top_level(condition, operator)) > 1:
            outcomes = [_unlisted_outcome(term, name, depth + 1) for term in terms]
            if decisive in outcomes:
                return decisive
            return None if None in outcomes else not decisive
    for operator, outcome in (("==", False), ("!=", True)):
        sides = split_top_level(condition, operator)
        if len(sides) == _BINARY_PAIR and (
            _is_null_comparison(condition, name, operator)
            or ((match := _equality_match(sides[0], sides[1])) is not None and match.name == name)
        ):
            return outcome
    return None


def _scan_template_literals(value: str, found: dict[str, set[str]]) -> None:
    try:
        expressions = template_expressions(value)
    except ValueError:
        return
    for expr in expressions:
        if _has_reader_trigger(expr) and (parts := safe_tokens(expr)):
            _scan_expression_literals(parts, found)


def _scan_expression_literals(parts: tuple[str, ...], found: dict[str, set[str]]) -> None:
    if "==" in parts or "!=" in parts:
        _scan_equality_literals(parts, found)
    if "contains" in parts:
        _scan_contains_literals(parts, found)
    if "lookup" in parts:
        _scan_lookup_literals(parts, found)
    if "try" in parts:
        _scan_try_literals(parts, found)


def _scan_equality_literals(parts: tuple[str, ...], found: dict[str, set[str]]) -> None:
    for index in range(1, len(parts) - 1):
        if parts[index] not in {"==", "!="}:
            continue
        match = _equality_match(_left_operand(parts, index), _right_operand(parts, index))
        if match is not None:
            _record_literal(found, match.name, match.literal)


def _equality_match(left: tuple[str, ...], right: tuple[str, ...]) -> _ComparisonMatch | None:
    for var_side, lit_side in ((left, right), (right, left)):
        if (name := _unwrap_var(var_side)) is not None and (literal := _operand_literal(lit_side)) is not None:
            return _ComparisonMatch(name, literal)
    return None


def _scan_contains_literals(parts: tuple[str, ...], found: dict[str, set[str]]) -> None:
    for args in calls(parts, "contains"):
        if len(args) != _CONTAINS_ARGS or (name := _unwrap_var(args[1])) is None:
            continue
        items = _unwrap_list_collection(args[0])
        if items[:1] != ("[",) or items[-1:] != ("]",):
            continue
        for item in comma_parts(items[1:-1]):
            if (literal := _operand_literal(item)) is not None:
                _record_literal(found, name, literal)


def _scan_lookup_literals(parts: tuple[str, ...], found: dict[str, set[str]]) -> None:
    for args in calls(parts, "lookup"):
        if len(args) != _LOOKUP_ARGS or (name := _unwrap_var(args[1])) is None:
            continue
        mapping = strip_outer_parentheses(args[0])
        if (members := object_members(mapping)) is not None:
            _record_object_keys(found, name, members)


def _scan_try_literals(parts: tuple[str, ...], found: dict[str, set[str]]) -> None:
    for args in calls(parts, "try"):
        if len(args) < _MIN_TRY_ARGS:
            continue
        first = strip_outer_parentheses(args[0])
        if first[:1] != ("{",) or first[-1:] != ("]",):
            continue
        close_brace = _matching_close(first, 0, "{", "}")
        if (
            close_brace is None
            or close_brace + _TRY_INDEX_OFFSET >= len(first)
            or first[close_brace + 1] != "["
            or _matching_close(first, close_brace + 1, "[", "]") != len(first) - 1
            or (name := _unwrap_var(first[close_brace + _TRY_INDEX_OFFSET : -1])) is None
        ):
            continue
        if (members := object_members(first[: close_brace + 1])) is not None:
            _record_object_keys(found, name, members)


def _record_literal(found: dict[str, set[str]], name: str, literal: str) -> None:
    if literal not in _IGNORED_LITERALS:
        found.setdefault(name, set()).add(literal)


def _record_object_keys(found: dict[str, set[str]], name: str, members: Mapping[str, tuple[str, ...]]) -> None:
    for key in members:
        if key in _IGNORED_LITERALS or (key.startswith('"') and ("${" in key or "%{" in key)):
            continue
        found.setdefault(name, set()).add(key)


def _unwrap_var(operand: tuple[str, ...]) -> str | None:
    parts = strip_outer_parentheses(operand)
    while parts and parts[0] in NORMALIZERS and (args := call_arguments(parts)) is not None:
        if len(args) != 1:
            return None
        parts = strip_outer_parentheses(args[0])
    if len(parts) == 1 and parts[0].startswith(_LOCAL_PREFIX):
        return ".".join(parts[0].split(".")[:2])
    if len(parts) == 1 and parts[0].startswith("var."):
        name = parts[0].removeprefix("var.")
        if name and "." not in name:
            return name
    return None


def _unwrap_list_collection(raw: tuple[str, ...]) -> tuple[str, ...]:
    items = strip_outer_parentheses(raw)
    while items and items[0] in _COLLECTION_WRAPPERS and (args := call_arguments(items)) is not None:
        if len(args) != 1:
            break
        items = strip_outer_parentheses(args[0])
    return items


def _operand_literal(operand: tuple[str, ...]) -> str | None:
    stripped = strip_outer_parentheses(operand)
    return literal_string(stripped[0]) if len(stripped) == 1 else None


def _left_operand(parts: tuple[str, ...], op_index: int) -> tuple[str, ...]:
    prev = op_index - 1
    if prev < 0:
        return ()
    if parts[prev] != ")":
        return (parts[prev],)
    depth = 0
    for index in range(prev, -1, -1):
        part = parts[index]
        if part == ")":
            depth += 1
        elif part == "(":
            depth -= 1
            if depth == 0:
                if index > 0 and _is_call_name(parts[index - 1]):
                    return parts[index - 1 : prev + 1] if parts[index - 1] in NORMALIZERS else ()
                return parts[index : prev + 1]
    return ()


def _right_operand(parts: tuple[str, ...], op_index: int) -> tuple[str, ...]:
    nxt = op_index + 1
    if nxt >= len(parts):
        return ()
    if parts[nxt] == "(":
        close_index = _matching_close(parts, nxt, "(", ")")
        return () if close_index is None else parts[nxt : close_index + 1]
    if parts[nxt] in NORMALIZERS and nxt + 1 < len(parts) and parts[nxt + 1] == "(":
        close_index = _matching_close(parts, nxt + 1, "(", ")")
        return () if close_index is None else parts[nxt : close_index + 1]
    if nxt + 1 < len(parts) and parts[nxt + 1] in {"(", "[", "."}:
        return ()
    return (parts[nxt],)


def _is_call_name(token: str) -> bool:
    return (token[:1].isalpha() or token[:1] == "_") and token not in _CALL_PRECEDING_KEYWORDS


def _matching_close(parts: tuple[str, ...], open_index: int, opener: str, closer: str) -> int | None:
    depth = 0
    for index in range(open_index, len(parts)):
        part = parts[index]
        if part == opener:
            depth += 1
        elif part == closer:
            depth -= 1
            if depth == 0:
                return index
    return None
