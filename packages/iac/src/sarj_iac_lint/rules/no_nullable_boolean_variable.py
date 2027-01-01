from dataclasses import dataclass
from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import (
    comma_parts,
    literal_string,
    strip_outer_parentheses,
    template_expressions,
    tokens,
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
from sarj_iac_lint.rules._expressions import variables
from sarj_iac_lint.rules._literal_policy import balanced_blocks
from sarj_iac_lint.rules._module_readers import authored_hcl, calls
from sarj_iac_lint.terraform import TerraformSession


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_iac_lint._hcl import Block


_EMPTY_SESSION = TerraformSession({})
_GUARD_BLOCK_TYPES = frozenset({"validation", "precondition", "postcondition"})
_SKIPPED_TOP_BLOCK_TYPES = frozenset({"variable", "check"})
_CALL_PRECEDING_KEYWORDS = frozenset({"if", "in"})
_OPTIONAL_NULL_ARITY = 2
_MIN_COALESCE_ARGS = 2
_ATTR_PREFIX_TOKENS = 2


@dataclass(frozen=True, slots=True)
class _VariableCheck:
    message: str | None = None
    check_readers: bool = False


@final
class NoNullableBooleanVariable(Rule):
    id = "no-nullable-boolean-variable"
    code = "SARJ256"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Ban nullable tri-state boolean variables and optional(bool) object attributes.",
        rationale=(
            "Allowing null on a boolean input — via default = null, explicit nullable = true, nullable "
            "optional(bool) / optional(bool, null) object attributes, or a nullable type = bool input whose "
            "module readers branch on null or coalesce() — turns a two-state boolean into an implicit tri-state "
            "input (true, false, null). Callers and readers must remember what null means and guard against null "
            "propagation in boolean expressions."
        ),
        remediation=(
            "Give the boolean a concrete default (true or false), declare nullable = false with a concrete bool "
            "contract, supply a concrete default on object attributes (optional(bool, false) or optional(bool, true)), "
            'or model a genuine third mode (such as "auto" / "inherit") as a type = string variable with a closed-set '
            "validation block."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports authored .tf variable blocks declaring type = bool with default = null or nullable = true, "
                "object type expressions containing optional(bool) or optional(bool, null) attributes, and type = bool "
                "variables (without nullable = false) whose same-module readers test var.<name> == null / != null or "
                "pass var.<name> as a non-final argument to coalesce()."
            ),
            (
                "Reader checks inspect authored blocks in the same Terraform module directory and exclude variable, "
                "check, validation, precondition, and postcondition guard blocks. Fixtures, generated files, and "
                "cross-module callers or tfvars values are not inspected. No autofix is offered because replacing null "
                "with a concrete boolean or enum changes Terraform runtime behavior."
            ),
        ),
        examples={
            "nullable-bool-variable": RuleExample(
                title="A boolean variable with default = null creates an implicit tri-state input",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": ('variable "audio_filter_enabled" {\n  type    = bool\n  default = null\n}\n')},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "concrete-bool-default": RuleExample(
                title="Use a concrete boolean default or a closed-set string mode",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": (
                        'variable "audio_filter_mode" {\n'
                        "  type    = string\n"
                        '  default = "auto"\n'
                        "  validation {\n"
                        '    condition     = contains(["auto", "enabled", "disabled"], var.audio_filter_mode)\n'
                        '    error_message = "audio_filter_mode must be auto, enabled, or disabled."\n'
                        "  }\n"
                        "}\n"
                    )
                },
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
            "nullable-optional-bool-attribute": RuleExample(
                scenario="object-attribute",
                title="An optional(bool, null) object attribute defaults to null and creates a tri-state boolean",
                outcome=ExampleOutcome.MATCH,
                files={
                    "variables.tf": (
                        'variable "access_policy" {\n'
                        "  type = object({\n"
                        "    audit_override = optional(bool, null)\n"
                        "  })\n"
                        "}\n"
                    )
                },
                focus_path="variables.tf",
                expected_count=1,
                public=True,
            ),
            "concrete-optional-bool-attribute": RuleExample(
                scenario="object-attribute",
                title="Provide a concrete boolean default on optional(bool, ...) object attributes",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "variables.tf": (
                        'variable "access_policy" {\n'
                        "  type = object({\n"
                        "    audit_override = optional(bool, false)\n"
                        "  })\n"
                        "}\n"
                    )
                },
                focus_path="variables.tf",
                expected_count=0,
                public=True,
            ),
            "null-checked-bool-input": RuleExample(
                scenario="reader-null-check",
                title="A nullable type = bool input whose module readers branch on null creates a tri-state boolean",
                outcome=ExampleOutcome.MATCH,
                files={
                    "variables.tf": (
                        'variable "audio_filter_enabled" {\n'
                        '  description = "Permanent: some audio sources filter noise themselves."\n'
                        "  type        = bool\n"
                        "}\n"
                    ),
                    "main.tf": (
                        "locals {\n"
                        "  env = var.audio_filter_enabled == null ? {} : { FILTER = tostring(var.audio_filter_enabled) }\n"
                        "}\n"
                    ),
                },
                focus_path="variables.tf",
                expected_count=1,
                public=True,
            ),
            "non-nullable-bool-input": RuleExample(
                scenario="reader-null-check",
                title="Declare nullable = false on a required boolean input",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "variables.tf": (
                        'variable "audio_filter_enabled" {\n'
                        '  description = "Permanent: some audio sources filter noise themselves."\n'
                        "  type        = bool\n"
                        "  nullable    = false\n"
                        "}\n"
                    ),
                    "main.tf": "locals {\n  env = { FILTER = tostring(var.audio_filter_enabled) }\n}\n",
                },
                focus_path="variables.tf",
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
        if (
            "variable" not in source
            or "bool" not in source
            or not authored_hcl(path, source)
            or (top := self._top_blocks(path, source)) is None
        ):
            return []
        findings: list[Diagnostic] = []
        null_check_candidates: dict[str, Block] = {}
        for name, block in variables(top).items():
            verdict = _inspect_variable(name, block)
            if verdict.message is not None:
                findings.append(
                    Diagnostic(path, block.line, block.col, self.code, verdict.message, severity=DefaultLevel.WARNING)
                )
            elif verdict.check_readers:
                null_check_candidates[name] = block
        if null_check_candidates:
            findings.extend(self._reader_findings(path, top, null_check_candidates))
        findings.sort(key=lambda item: (item.line, item.col))
        return findings

    def _top_blocks(self, path: Path, source: str) -> tuple[Block, ...] | None:
        if (cached := self.session.file_blocks(path)) is not None:
            return cached
        try:
            return balanced_blocks(source)
        except ValueError:
            return None

    def _reader_findings(self, path: Path, top: tuple[Block, ...], candidates: Mapping[str, Block]) -> list[Diagnostic]:
        module_blocks = self.session.blocks(path) or top
        matched = _null_checked_variables(module_blocks, frozenset(candidates))
        return [
            Diagnostic(
                path,
                block.line,
                block.col,
                self.code,
                f'Variable "{name}" declares nullable type = bool and module readers test it for null or '
                "coalesce() it (tri-state boolean); declare nullable = false with a concrete bool "
                "contract, or model a third mode with a closed-set string validation.",
                severity=DefaultLevel.WARNING,
            )
            for name, block in candidates.items()
            if name in matched
        ]


def _inspect_variable(name: str, block: Block) -> _VariableCheck:
    declared_type = block.attribute("type")
    if (
        declared_type is None
        or "bool" not in declared_type.value
        or (type_parts := _safe_stripped_tokens(declared_type.value)) is None
    ):
        return _VariableCheck()
    if type_parts == ("bool",):
        if (message := _direct_bool_message(name, block)) is not None:
            return _VariableCheck(message=message)
        return _VariableCheck(check_readers=_attribute_tokens(block, "nullable") != ("false",))
    if "optional" in declared_type.value and (attrs := _nullable_optional_bool_attributes(type_parts)):
        listed = ", ".join(f'"{attr}"' for attr in attrs)
        return _VariableCheck(
            message=(
                f'Variable "{name}" declares nullable optional(bool) object attribute(s) ({listed}); '
                "provide a concrete default like optional(bool, false) or optional(bool, true), or model a "
                "third mode with a closed-set string."
            )
        )
    return _VariableCheck()


def _direct_bool_message(name: str, block: Block) -> str | None:
    if _attribute_tokens(block, "default") == ("null",):
        return (
            f'Variable "{name}" declares type = bool with default = null (tri-state boolean); use a '
            "concrete bool default (true/false), make it required with nullable = false, or model a "
            "third mode with a closed string validation."
        )
    if _attribute_tokens(block, "nullable") == ("true",):
        return (
            f'Variable "{name}" declares type = bool with nullable = true (tri-state boolean); remove '
            "nullable = true and use a concrete bool default (true/false), set nullable = false, or "
            "model a third mode with a closed string validation."
        )
    return None


def _nullable_optional_bool_attributes(type_parts: tuple[str, ...]) -> tuple[str, ...]:
    found: set[str] = set()
    for index, part in enumerate(type_parts):
        if (
            part != "optional"
            or index + 1 >= len(type_parts)
            or type_parts[index + 1] != "("
            or (close_index := _matching_close_paren(type_parts, index + 1)) is None
        ):
            continue
        args = comma_parts(type_parts[index + 2 : close_index])
        if not args or strip_outer_parentheses(args[0]) != ("bool",):
            continue
        is_nullable = len(args) == 1 or (
            len(args) == _OPTIONAL_NULL_ARITY and strip_outer_parentheses(args[1]) == ("null",)
        )
        if not is_nullable:
            continue
        if index >= _ATTR_PREFIX_TOKENS and type_parts[index - 1] in {"=", ":"}:
            raw_name = type_parts[index - 2]
            attr_name = literal_string(raw_name) or raw_name
        else:
            attr_name = "optional(bool)"
        found.add(attr_name)
    return tuple(sorted(found))


def _null_checked_variables(module_blocks: Sequence[Block], candidate_names: frozenset[str]) -> set[str]:
    matched: set[str] = set()
    for val in _iter_reader_values(module_blocks):
        check_null_cmp = "null" in val and ("==" in val or "!=" in val)
        check_coalesce = "coalesce" in val
        if not check_null_cmp and not check_coalesce:
            continue
        for parts in _expression_token_sequences(val):
            if check_null_cmp:
                matched.update(_null_compared_vars(parts, candidate_names))
            if check_coalesce:
                matched.update(_coalesced_vars(parts, candidate_names))
            if len(matched) == len(candidate_names):
                return matched
    return matched


def _iter_reader_values(module_blocks: Sequence[Block]) -> Iterator[str]:
    stack = [block for block in reversed(module_blocks) if block.type not in _SKIPPED_TOP_BLOCK_TYPES]
    while stack:
        block = stack.pop()
        for attribute in block.attributes:
            val = attribute.value
            if "var." in val and ("null" in val or "coalesce" in val):
                yield val
        stack.extend(child for child in reversed(block.blocks) if child.type not in _GUARD_BLOCK_TYPES)


def _expression_token_sequences(val: str) -> Iterator[tuple[str, ...]]:
    try:
        yield tokens(val)
    except ValueError:
        return
    if "${" in val:
        for expr in template_expressions(val):
            if "var." not in expr or ("null" not in expr and "coalesce" not in expr):
                continue
            try:
                yield tokens(expr)
            except ValueError:
                continue


def _null_compared_vars(parts: tuple[str, ...], candidate_names: frozenset[str]) -> Iterator[str]:
    for index in range(1, len(parts) - 1):
        if parts[index] not in {"==", "!="}:
            continue
        left = _left_operand(parts, index)
        right = _right_operand(parts, index)
        other = right if left == ("null",) else left if right == ("null",) else ()
        if (name := _candidate_var_name(other, candidate_names)) is not None:
            yield name


def _coalesced_vars(parts: tuple[str, ...], candidate_names: frozenset[str]) -> Iterator[str]:
    for args in calls(parts, "coalesce"):
        if len(args) < _MIN_COALESCE_ARGS:
            continue
        for arg in args[:-1]:
            if (name := _candidate_var_name(strip_outer_parentheses(arg), candidate_names)) is not None:
                yield name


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
                    return ()
                return strip_outer_parentheses(parts[index : prev + 1])
    return ()


def _is_call_name(token: str) -> bool:
    return (token[:1].isalpha() or token[:1] == "_") and token not in _CALL_PRECEDING_KEYWORDS


def _right_operand(parts: tuple[str, ...], op_index: int) -> tuple[str, ...]:
    nxt = op_index + 1
    if nxt >= len(parts):
        return ()
    if parts[nxt] != "(":
        return (parts[nxt],)
    if (close_index := _matching_close_paren(parts, nxt)) is None:
        return ()
    return strip_outer_parentheses(parts[nxt : close_index + 1])


def _candidate_var_name(operand: tuple[str, ...], candidate_names: frozenset[str]) -> str | None:
    if len(operand) != 1 or not operand[0].startswith("var."):
        return None
    name = operand[0].removeprefix("var.")
    return name if name in candidate_names else None


def _attribute_tokens(block: Block, name: str) -> tuple[str, ...] | None:
    if (attribute := block.attribute(name)) is None:
        return None
    return _safe_stripped_tokens(attribute.value)


def _safe_stripped_tokens(value: str) -> tuple[str, ...] | None:
    try:
        return strip_outer_parentheses(tokens(value))
    except ValueError:
        return None


def _matching_close_paren(parts: tuple[str, ...], open_index: int) -> int | None:
    depth = 0
    for index in range(open_index, len(parts)):
        part = parts[index]
        if part == "(":
            depth += 1
        elif part == ")":
            depth -= 1
            if depth == 0:
                return index
    return None
