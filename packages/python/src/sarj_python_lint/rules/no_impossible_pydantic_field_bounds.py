from __future__ import annotations

import ast
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import math
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._model_scope import module_config_constants
from sarj_python_lint.rules._pydantic_field_contract import (
    ANNOTATED_TYPES_SOURCES,
    ANNOTATED_TYPES_SYMBOLS,
    FIELD_SOURCES,
    SETTINGS_CONFIG_SOURCES,
    TYPING_SOURCES,
    AnnotatedBound,
    direct_models,
    extract_annotated_type_bounds,
    unique_members,
)


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_NUMERIC_BOUNDS = frozenset({"gt", "ge", "lt", "le"})
_LENGTH_BOUNDS = frozenset({"min_length", "max_length"})
_SCALAR_BUILTINS = frozenset({"int", "float", "str", "bytes"})
_SUBSCRIPT_LENGTH_BUILTINS = frozenset({"list", "set", "frozenset", "dict"})
_TYPING_LENGTH_CONTAINERS = frozenset(
    {
        "AbstractSet",
        "Collection",
        "Dict",
        "FrozenSet",
        "List",
        "Mapping",
        "MutableMapping",
        "MutableSequence",
        "MutableSet",
        "Sequence",
        "Set",
    }
)
_COLLECTIONS_ABC_SOURCES = frozenset({"collections.abc"})
_PYDANTIC_TYPE_SOURCES = frozenset({"pydantic", "pydantic.types"})
_CONSTRAINED_SCALARS: Final[Mapping[str, tuple[str, tuple[tuple[str, int | float], ...]]]] = MappingProxyType(
    {
        "PositiveInt": ("int", (("gt", 0),)),
        "NonNegativeInt": ("int", (("ge", 0),)),
        "NegativeInt": ("int", (("lt", 0),)),
        "NonPositiveInt": ("int", (("le", 0),)),
        "PositiveFloat": ("float", (("gt", 0.0),)),
        "NonNegativeFloat": ("float", (("ge", 0.0),)),
        "NegativeFloat": ("float", (("lt", 0.0),)),
        "NonPositiveFloat": ("float", (("le", 0.0),)),
        "FiniteFloat": ("float", ()),
    }
)
_STRING_CONSTRAINT_PASSIVE_OPTIONS = frozenset({"strip_whitespace", "to_lower", "to_upper", "strict", "pattern"})
_VARIADIC_TUPLE_ARGS = 2
_PASSIVE_CONFIG_BOOLEANS = frozenset(
    {"strict", "frozen", "validate_default", "case_sensitive", "env_ignore_empty", "hide_input_in_errors"}
)
_PASSIVE_CONFIG_STRINGS = frozenset({"env_prefix"})
_EXTRA_POLICIES = frozenset({"allow", "forbid", "ignore"})
_PASSIVE_OPTIONS = frozenset(
    {
        "default",
        "default_factory",
        "description",
        "title",
        "alias",
        "validation_alias",
        "serialization_alias",
        "strict",
        "validate_default",
        "repr",
        "exclude",
        "frozen",
    }
)


@dataclass(frozen=True, slots=True)
class _Bound:
    value: int | float
    exclusive: bool


@dataclass(frozen=True, slots=True)
class _FieldDomain:
    kind: str
    intrinsic_bounds: tuple[tuple[str, int | float], ...] = ()
    allow_string_constraints: bool = False


@dataclass(frozen=True, slots=True)
class _FieldContract:
    kind: str
    bounds: Mapping[str, int | float]
    intrinsic_bounds: tuple[tuple[str, int | float], ...] = ()


@final
class NoImpossiblePydanticFieldBounds(Rule):
    id = "no-impossible-pydantic-field-bounds"
    code = "SARJ491"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Pydantic field bounds must admit at least one value.",
        rationale="Contradictory literal constraints reject every field value, including integer multiples and float intervals with no representable member.",
        remediation="Correct the conflicting bounds so the declared field domain admits the intended values.",
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only plain direct module-level BaseModel subclasses and built-in int, float, str and list fields are inspected.",
            "Bounds must be finite literals; int and length bounds must be integers, and float bounds must convert exactly.",
            "Positive integer multiple_of constraints use exact integer arithmetic; floating-point steps remain outside the rule.",
            "Literal strict, frozen, validate_default and extra model settings preserve coverage; other or dynamic configuration is excluded.",
            "Unknown metadata, nullable types, repeated bound names, methods, dynamic namespaces and generated files are excluded.",
            "Visible namespace APIs, dynamic module access, ambiguous imports and escaped or mutated imported objects exclude the file.",
            "No autofix chooses a domain or changes validation behavior.",
        ),
        examples={
            "empty-integer-interval": RuleExample(
                title="No integer lies strictly between zero and one",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/models.py": "from pydantic import BaseModel, Field\nclass Model(BaseModel):\n    value: int = Field(gt=0, lt=1)\n"
                },
                focus_path="app/models.py",
                expected_count=1,
                public=True,
            ),
            "integer-singleton": RuleExample(
                title="Zero is admitted by the interval",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/models.py": "from pydantic import BaseModel, Field\nclass Model(BaseModel):\n    value: int = Field(ge=0, lt=1)\n"
                },
                focus_path="app/models.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if "Field" not in context.symbol_source and "pydantic" not in context.symbol_source:
            return []
        diagnostics: list[Diagnostic] = []
        for field in _candidate_fields(context):
            contract = _field_contract(field, context)
            if contract is None or not _empty_interval(contract):
                continue
            if context.suppressions.is_suppressed(field.lineno, self.code):
                continue
            diagnostics.append(
                Diagnostic(
                    context.path,
                    field.lineno,
                    field.col_offset + 1,
                    self.code,
                    "These literal Field bounds admit no values. Correct the bounds for the declared field type.",
                    severity=Severity.ERROR,
                )
            )
        return diagnostics


def _candidate_fields(context: PythonFileContext) -> list[ast.AnnAssign]:
    if context.tree is None:
        return []
    module_configs = module_config_constants(context.tree)
    fields: list[ast.AnnAssign] = []
    for model in direct_models(context, include_settings=True):
        if not _passive_model_configuration(model, context, module_configs):
            continue
        unique = unique_members(model)
        fields.extend(
            member
            for member in model.body
            if isinstance(member, ast.AnnAssign)
            and isinstance(member.target, ast.Name)
            and member.target.id in unique
            and not member.target.id.startswith("_")
        )
    return fields


def _passive_model_configuration(
    model: ast.ClassDef,
    context: PythonFileContext,
    module_configs: Mapping[str, ast.expr],
) -> bool:
    configurations = [
        member for member in model.body if isinstance(member, (ast.Assign, ast.AnnAssign)) and _names_config(member)
    ]
    if not configurations:
        return True
    if len(configurations) != 1:
        return False
    options = _configuration_options(configurations[0].value, context, module_configs, frozenset())
    return options is not None and all(
        isinstance(item, ast.Constant)
        and (
            (name in _PASSIVE_CONFIG_BOOLEANS and type(item.value) is bool)
            or (name in _PASSIVE_CONFIG_STRINGS and isinstance(item.value, str))
            or (name == "extra" and isinstance(item.value, str) and item.value in _EXTRA_POLICIES)
        )
        for name, item in options
    )


def _names_config(node: ast.Assign | ast.AnnAssign) -> bool:
    targets = node.targets if isinstance(node, ast.Assign) else [node.target]
    return any(isinstance(target, ast.Name) and target.id == "model_config" for target in targets)


def _configuration_options(
    value: ast.expr | None,
    context: PythonFileContext,
    module_configs: Mapping[str, ast.expr],
    seen: frozenset[str],
) -> list[tuple[str, ast.expr]] | None:
    if isinstance(value, ast.Name) and value.id in module_configs and value.id not in seen:
        return _configuration_options(module_configs[value.id], context, module_configs, seen | {value.id})
    if isinstance(value, ast.Dict):
        options: list[tuple[str, ast.expr]] = []
        for key, item in zip(value.keys, value.values, strict=True):
            if not isinstance(key, ast.Constant) or not isinstance(key.value, str):
                return None
            options.append((key.value, item))
        return options
    if (
        not isinstance(value, ast.Call)
        or value.args
        or not (
            context.module_imports.resolves(
                value.func, sources=frozenset({"pydantic", "pydantic.config"}), symbol="ConfigDict"
            )
            or context.module_imports.resolves(value.func, sources=SETTINGS_CONFIG_SOURCES, symbol="SettingsConfigDict")
        )
        or any(keyword.arg is None for keyword in value.keywords)
    ):
        return None
    return [(keyword.arg, keyword.value) for keyword in value.keywords if keyword.arg is not None]


def _field_contract(field: ast.AnnAssign, context: PythonFileContext) -> _FieldContract | None:
    if (parsed := _unwrap_annotated_field(field.annotation, context)) is None:
        return None
    annotation, field_calls, string_constraint_calls, annotated_bounds = parsed
    domain = _resolve_field_domain(annotation, context)
    if domain is None or (string_constraint_calls and not domain.allow_string_constraints):
        return None
    if isinstance(field.value, ast.Call):
        if not context.imports.resolves(field.value.func, sources=FIELD_SOURCES, symbol="Field"):
            return None
        field_calls.append(field.value)
    bounds = _literal_bounds(field_calls, string_constraint_calls, annotated_bounds, domain.kind)
    return None if bounds is None else _FieldContract(domain.kind, bounds, domain.intrinsic_bounds)


def _unwrap_annotated_field(
    annotation: ast.expr, context: PythonFileContext
) -> tuple[ast.expr, list[ast.Call], list[ast.Call], list[AnnotatedBound]] | None:
    field_calls: list[ast.Call] = []
    string_constraint_calls: list[ast.Call] = []
    annotated_bounds: list[AnnotatedBound] = []
    if not (
        isinstance(annotation, ast.Subscript)
        and context.imports.resolves(annotation.value, sources=TYPING_SOURCES, symbol="Annotated")
    ):
        return annotation, field_calls, string_constraint_calls, annotated_bounds
    if not isinstance(annotation.slice, ast.Tuple):
        return None
    inner, *metadata = annotation.slice.elts
    for item in metadata:
        if not isinstance(item, ast.Call):
            return None
        if context.imports.resolves(item.func, sources=FIELD_SOURCES, symbol="Field"):
            field_calls.append(item)
        elif context.imports.resolves(item.func, sources=_PYDANTIC_TYPE_SOURCES, symbol="StringConstraints"):
            string_constraint_calls.append(item)
        elif (
            symbol := context.imports.resolved_symbol(item.func, sources=ANNOTATED_TYPES_SOURCES)
        ) in ANNOTATED_TYPES_SYMBOLS and symbol is not None:
            if (extracted := extract_annotated_type_bounds(item, symbol)) is None:
                return None
            annotated_bounds.extend(extracted)
        else:
            return None
    return inner, field_calls, string_constraint_calls, annotated_bounds


def _resolve_field_domain(annotation: ast.expr, context: PythonFileContext) -> _FieldDomain | None:
    if isinstance(annotation, ast.Subscript):
        return _resolve_container_domain(annotation, context)
    return _resolve_scalar_domain(annotation, context)


def _resolve_scalar_domain(annotation: ast.expr, context: PythonFileContext) -> _FieldDomain | None:
    if isinstance(annotation, ast.Name) and annotation.id in _SCALAR_BUILTINS:
        if not context.imports.builtin_is_unshadowed(annotation.id):
            return None
        if annotation.id == "str":
            return _FieldDomain("length", allow_string_constraints=True)
        return _FieldDomain("length" if annotation.id == "bytes" else annotation.id)
    symbol = context.imports.resolved_symbol(annotation, sources=_PYDANTIC_TYPE_SOURCES)
    if symbol is not None and symbol in _CONSTRAINED_SCALARS:
        kind, intrinsic = _CONSTRAINED_SCALARS[symbol]
        return _FieldDomain(kind, intrinsic_bounds=intrinsic)
    return None


def _resolve_container_domain(annotation: ast.Subscript, context: PythonFileContext) -> _FieldDomain | None:
    base = annotation.value
    if isinstance(base, ast.Name) and context.imports.builtin_is_unshadowed(base.id):
        if base.id in _SUBSCRIPT_LENGTH_BUILTINS or (base.id == "tuple" and _is_variadic_tuple_slice(annotation.slice)):
            return _FieldDomain("length")
        return None
    typing_symbol = context.imports.resolved_symbol(base, sources=TYPING_SOURCES)
    if (
        typing_symbol in _TYPING_LENGTH_CONTAINERS
        or (typing_symbol == "Tuple" and _is_variadic_tuple_slice(annotation.slice))
        or context.imports.resolved_symbol(base, sources=_COLLECTIONS_ABC_SOURCES) in _TYPING_LENGTH_CONTAINERS
    ):
        return _FieldDomain("length")
    return None


def _is_variadic_tuple_slice(node: ast.expr) -> bool:
    return (
        isinstance(node, ast.Tuple)
        and len(node.elts) == _VARIADIC_TUPLE_ARGS
        and isinstance(node.elts[1], ast.Constant)
        and node.elts[1].value is Ellipsis
    )


def _literal_bounds(
    field_calls: Sequence[ast.Call],
    string_constraint_calls: Sequence[ast.Call],
    annotated_bounds: Sequence[AnnotatedBound],
    kind: str,
) -> dict[str, int | float] | None:
    if any(call.args for call in (*field_calls, *string_constraint_calls)):
        return None
    bounds: dict[str, int | float] = {}
    allowed = (
        _NUMERIC_BOUNDS | {"multiple_of"} if kind == "int" else _NUMERIC_BOUNDS if kind == "float" else _LENGTH_BOUNDS
    )
    if (
        not _collect_call_bounds(field_calls, bounds, allowed=allowed, passive=_PASSIVE_OPTIONS, kind=kind)
        or not _collect_call_bounds(
            string_constraint_calls,
            bounds,
            allowed=_LENGTH_BOUNDS,
            passive=_STRING_CONSTRAINT_PASSIVE_OPTIONS,
            kind=kind,
        )
        or not _collect_annotated_bounds(annotated_bounds, bounds, allowed=allowed, kind=kind)
    ):
        return None
    return bounds


def _collect_annotated_bounds(
    annotated_bounds: Sequence[AnnotatedBound],
    bounds: dict[str, int | float],
    *,
    allowed: frozenset[str],
    kind: str,
) -> bool:
    for bound in annotated_bounds:
        if (
            bound.name not in allowed
            or bound.name in bounds
            or (value := _bound_value(bound.expr, kind, name=bound.name)) is None
        ):
            return False
        bounds[bound.name] = value
    return True


def _collect_call_bounds(
    calls: Sequence[ast.Call],
    bounds: dict[str, int | float],
    *,
    allowed: frozenset[str],
    passive: frozenset[str],
    kind: str,
) -> bool:
    for keyword in (kw for call in calls for kw in call.keywords):
        name = keyword.arg
        if name in passive:
            continue
        if (
            name is None
            or name not in allowed
            or name in bounds
            or (value := _bound_value(keyword.value, kind, name=name)) is None
        ):
            return False
        bounds[name] = value
    return True


def _bound_value(node: ast.expr, kind: str, *, name: str) -> int | float | None:
    value = _number(node)
    if value is None:
        return None
    if kind == "float":
        return value if _exact_float_bound(value) else None
    if not isinstance(value, int) or (kind == "length" and value < 0) or (name == "multiple_of" and value <= 0):
        return None
    return value


def _exact_float_bound(value: float) -> bool:
    try:
        converted = float(value)
    except OverflowError:
        return False
    return math.isfinite(converted) and converted == value


def _number(node: ast.expr) -> int | float | None:
    match node:
        case ast.Constant(value=value) if type(value) is int:
            return value
        case ast.Constant(value=float() as value):
            return value if math.isfinite(value) else None
        case ast.UnaryOp(op=ast.UAdd() | ast.USub() as operator, operand=operand):
            value = _number(operand)
            return None if value is None else -value if isinstance(operator, ast.USub) else value
        case _:
            return None


def _empty_interval(contract: _FieldContract) -> bool:
    all_bounds = (*contract.intrinsic_bounds, *contract.bounds.items())
    lowers = [_Bound(value, name == "gt") for name, value in all_bounds if name in {"gt", "ge", "min_length"}]
    uppers = [_Bound(value, name == "lt") for name, value in all_bounds if name in {"lt", "le", "max_length"}]
    if not lowers or not uppers:
        return False
    lower = max(lowers, key=lambda bound: (bound.value, bound.exclusive))
    upper = min(uppers, key=lambda bound: (bound.value, not bound.exclusive))
    if contract.kind != "float":
        minimum = lower.value + int(lower.exclusive)
        maximum = upper.value - int(upper.exclusive)
        if minimum > maximum:
            return True
        multiple = contract.bounds.get("multiple_of")
        return (
            contract.kind == "int"
            and isinstance(minimum, int)
            and isinstance(maximum, int)
            and isinstance(multiple, int)
            and multiple > 0
            and -(-minimum // multiple) * multiple > maximum
        )
    minimum_float = math.nextafter(lower.value, math.inf) if lower.exclusive else float(lower.value)
    maximum_float = math.nextafter(upper.value, -math.inf) if upper.exclusive else float(upper.value)
    return minimum_float > maximum_float
