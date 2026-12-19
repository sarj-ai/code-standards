from __future__ import annotations

import ast
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, NamedTuple, final, override

from sarj_python_lint._source import read_python_source
from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
)
from sarj_python_lint.rules._annotation_semantics import bit_or_members as _bit_union_members
from sarj_python_lint.rules._imports import ImportIndex
from sarj_python_lint.rules._paths import checkout_root, is_test_path
from sarj_python_lint.rules._pydantic_field_contract import (
    ANNOTATED_TYPES_SOURCES,
    ANNOTATED_TYPES_SYMBOLS,
    SETTINGS_SOURCES,
    extract_annotated_type_bounds,
)


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext


_PYDANTIC_BASE_MODEL_SOURCES = frozenset({"pydantic", "pydantic.main"})
_PYDANTIC_FIELD_SOURCES = frozenset({"pydantic", "pydantic.fields"})
_PYDANTIC_TYPE_SOURCES = frozenset({"pydantic", "pydantic.types"})
_PYDANTIC_VALIDATOR_SOURCES = frozenset({"pydantic", "pydantic.functional_validators"})
_PYDANTIC_LEGACY_VALIDATOR_SOURCES = frozenset({"pydantic"})
_TYPING_SOURCES = frozenset({"typing", "typing_extensions"})
_COLLECTION_SOURCES = frozenset({"collections.abc", "typing", "typing_extensions"})
_KNOWN_NON_NULL_PYDANTIC_SCALARS = frozenset(
    {
        "AnyHttpUrl",
        "AnyUrl",
        "FiniteFloat",
        "HttpUrl",
        "NegativeFloat",
        "NegativeInt",
        "NonNegativeFloat",
        "NonNegativeInt",
        "NonPositiveFloat",
        "NonPositiveInt",
        "PositiveFloat",
        "PositiveInt",
        "PostgresDsn",
        "SecretBytes",
        "SecretStr",
        "StrictBool",
        "StrictBytes",
        "StrictFloat",
        "StrictInt",
        "StrictStr",
    }
)
_KNOWN_NON_NULL_BUILTINS = frozenset(
    {
        "bool",
        "bytearray",
        "bytes",
        "complex",
        "dict",
        "float",
        "frozenset",
        "int",
        "list",
        "memoryview",
        "range",
        "set",
        "str",
        "tuple",
        "type",
    }
)
_KNOWN_NON_NULL_TYPING = frozenset(
    {
        "BinaryIO",
        "Callable",
        "Collection",
        "Container",
        "Dict",
        "FrozenSet",
        "IO",
        "Iterable",
        "Iterator",
        "List",
        "Mapping",
        "Match",
        "MutableMapping",
        "MutableSequence",
        "MutableSet",
        "Pattern",
        "Reversible",
        "Sequence",
        "Set",
        "Sized",
        "TextIO",
        "Tuple",
        "Type",
    }
)


class _MissingLiteral:
    __slots__ = ()


type _LiteralValue = str | bytes | bool | int | float | _MissingLiteral | None


_MISSING = _MissingLiteral()
_MAX_ALIAS_HOPS = 4
_MAX_PATH_ANCESTORS = 12
_MAX_IMPORTED_MODULE_BYTES = 256_000


@dataclass(frozen=True, slots=True)
class _LiteralDomain:
    values: frozenset[_LiteralKey]


class _LiteralKey(NamedTuple):
    value_type: type[object]
    value: str | bytes | int | float | None


class _BoundViolation(NamedTuple):
    bound_name: str
    bound: int | float
    source: str = "Field"


_CONSTRAINED_SCALAR_BOUNDS: Final[Mapping[str, _BoundViolation]] = MappingProxyType(
    {
        "PositiveInt": _BoundViolation("gt", 0, "PositiveInt"),
        "NonNegativeInt": _BoundViolation("ge", 0, "NonNegativeInt"),
        "NegativeInt": _BoundViolation("lt", 0, "NegativeInt"),
        "NonPositiveInt": _BoundViolation("le", 0, "NonPositiveInt"),
        "PositiveFloat": _BoundViolation("gt", 0.0, "PositiveFloat"),
        "NonNegativeFloat": _BoundViolation("ge", 0.0, "NonNegativeFloat"),
        "NegativeFloat": _BoundViolation("lt", 0.0, "NegativeFloat"),
        "NonPositiveFloat": _BoundViolation("le", 0.0, "NonPositiveFloat"),
    }
)


@dataclass(frozen=True, slots=True)
class _AnnotatedBoundSource:
    name: str
    expr: ast.expr
    source: str


class _AnnotationContract(NamedTuple):
    annotation: ast.expr
    imports: ImportIndex
    constraints: tuple[ast.Call, ...]
    string_constraints: tuple[ast.Call, ...]
    annotated_bounds: tuple[_AnnotatedBoundSource, ...]
    transforms_default: bool


class _DefaultTransformers(NamedTuple):
    fields: frozenset[str]
    all_fields: bool


class _ImportedSymbol(NamedTuple):
    module: str
    level: int
    symbol: str


@final
class InvalidPydanticFieldDefault(Rule):
    id = "invalid-pydantic-field-default"
    code = "SARJ400"
    documentation = RuleDocumentation(
        summary="Require literal Pydantic model-field defaults to satisfy their resolved contract.",
        rationale=(
            "Pydantic does not validate defaults unless default validation is enabled. An invalid literal can "
            "therefore enter a model while contradicting its annotation or field bounds."
        ),
        remediation=(
            "Choose a default allowed by the annotation and every literal `Field` bound, or widen the contract "
            "when the value is intentional."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "The rule checks direct public fields on classes that directly inherit Pydantic `BaseModel`.",
            (
                "It reports only statically provable literal conflicts with nullability, `Literal` domains, and "
                "numeric or string-length bounds from assignment or `Annotated` Field metadata."
            ),
            "Fields with before, plain, or wrap validation that can transform a default are excluded.",
            "Imported annotation aliases are followed only to a unique local Python module within the same checkout.",
            "Test and generated files are excluded.",
        ),
        examples={
            "default-violates-lower-bound": RuleExample(
                title="Default is outside the declared field bounds",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/models.py": "from typing import Annotated\nfrom pydantic import BaseModel, Field\n\n"
                    "PositiveInt = Annotated[int, Field(gt=0)]\n\n"
                    "class RetryPolicy(BaseModel):\n"
                    "    attempts: PositiveInt = 0\n"
                },
                focus_path="app/models.py",
                expected_count=1,
                public=True,
                scenario="field-bound",
            ),
            "default-satisfies-lower-bound": RuleExample(
                title="Default satisfies the declared field bounds",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/models.py": "from typing import Annotated\nfrom pydantic import BaseModel, Field\n\n"
                    "PositiveInt = Annotated[int, Field(gt=0)]\n\n"
                    "class RetryPolicy(BaseModel):\n"
                    "    attempts: PositiveInt = 1\n"
                },
                focus_path="app/models.py",
                expected_count=0,
                public=True,
                scenario="field-bound",
            ),
            "non-null-field-has-null-default": RuleExample(
                title="A non-null field cannot default to None",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/models.py": "from pydantic import BaseModel\n\nclass User(BaseModel):\n    display_name: str = None\n"
                },
                focus_path="app/models.py",
                expected_count=1,
                public=True,
                scenario="nullability",
            ),
            "nullable-field-has-null-default": RuleExample(
                title="Declare None when it is an allowed default",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/models.py": "from pydantic import BaseModel\n\n"
                    "class User(BaseModel):\n"
                    "    display_name: str | None = None\n"
                },
                focus_path="app/models.py",
                expected_count=0,
                public=True,
                scenario="nullability",
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        if is_test_path(path) or context.generated:
            return []
        tree = context.tree
        if tree is None:
            return []
        imports = context.imports
        diagnostics: list[Diagnostic] = []
        for class_node in context.nodes(ast.ClassDef):
            if not _is_direct_base_model(class_node, imports):
                continue
            transformers = _default_transformers(class_node, imports)
            diagnostics.extend(
                _class_default_diagnostics(class_node, transformers, path, tree, imports, code=self.code)
            )
        return diagnostics


def _is_direct_base_model(node: ast.ClassDef, imports: ImportIndex) -> bool:
    pydantic_bases = sum(_is_pydantic_model_base(base, imports) for base in node.bases)
    if pydantic_bases != 1:
        return False
    return all(
        _is_pydantic_model_base(base, imports)
        or (isinstance(base, ast.Subscript) and imports.resolves(base.value, sources=_TYPING_SOURCES, symbol="Generic"))
        for base in node.bases
    )


def _is_pydantic_model_base(base: ast.expr, imports: ImportIndex) -> bool:
    return imports.resolves(base, sources=_PYDANTIC_BASE_MODEL_SOURCES, symbol="BaseModel") or imports.resolves(
        base, sources=SETTINGS_SOURCES, symbol="BaseSettings"
    )


def _default_transformers(node: ast.ClassDef, imports: ImportIndex) -> _DefaultTransformers:
    fields: set[str] = set()
    transforms_all_fields = False
    for statement in node.body:
        if not isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in statement.decorator_list:
            if not isinstance(decorator, ast.Call):
                continue
            transformation = _decorator_default_transformer(decorator, imports)
            fields.update(transformation.fields)
            transforms_all_fields |= transformation.all_fields
    return _DefaultTransformers(fields=frozenset(fields), all_fields=transforms_all_fields)


def _resolve_annotation_contract(
    path: Path,
    tree: ast.Module,
    annotation: ast.expr,
    *,
    seen: frozenset[tuple[Path, str]],
    depth: int,
) -> _AnnotationContract:
    imports = ImportIndex.from_tree(tree)
    annotation = _parse_forward_annotation(annotation)
    if depth >= _MAX_ALIAS_HOPS:
        return _AnnotationContract(
            annotation=annotation,
            imports=imports,
            constraints=(),
            string_constraints=(),
            annotated_bounds=(),
            transforms_default=False,
        )
    if (
        isinstance(annotation, ast.Name)
        and (resolved := _named_annotation_contract(path, tree, annotation, seen=seen, depth=depth)) is not None
    ):
        return resolved
    if isinstance(annotation, ast.Subscript) and imports.resolves(
        annotation.value, sources=_TYPING_SOURCES, symbol="Annotated"
    ):
        members = _slice_members(annotation.slice)
        if members:
            base = _resolve_annotation_contract(path, tree, members[0], seen=seen, depth=depth + 1)
            return _annotated_contract(base, members, imports)
    return _AnnotationContract(
        annotation=annotation,
        imports=imports,
        constraints=(),
        string_constraints=(),
        annotated_bounds=(),
        transforms_default=False,
    )


def _literal_value(node: ast.expr) -> _LiteralValue:
    match node:
        case ast.Constant(value=(str() | bytes() | bool() | int() | float() | None) as value):
            return value
        case ast.UnaryOp(op=(ast.USub() | ast.UAdd()) as operator, operand=ast.Constant(value=value)) if isinstance(
            value, (int, float)
        ) and not isinstance(value, bool):
            return -value if isinstance(operator, ast.USub) else value
        case _:
            return _MISSING


def _literal_key(value: str | bytes | float | None) -> _LiteralKey:
    return _LiteralKey(type(value), value)


def _literal_domain(node: ast.expr, imports: ImportIndex) -> _LiteralDomain | None:
    node = _parse_forward_annotation(node)
    if isinstance(node, ast.Constant) and node.value is None:
        return _LiteralDomain(frozenset({_literal_key(None)}))
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return _merge_domains(tuple(_literal_domain(member, imports) for member in _bit_union_members(node)))
    if not isinstance(node, ast.Subscript):
        return None
    if imports.resolves(node.value, sources=_TYPING_SOURCES, symbol="Annotated"):
        members = _slice_members(node.slice)
        return _literal_domain(members[0], imports) if members else None
    if imports.resolves(node.value, sources=_TYPING_SOURCES, symbol="Optional"):
        domain = _literal_domain(node.slice, imports)
        if domain is None:
            return None
        return _LiteralDomain(domain.values | {_literal_key(None)})
    if imports.resolves(node.value, sources=_TYPING_SOURCES, symbol="Union"):
        return _merge_domains(tuple(_literal_domain(member, imports) for member in _slice_members(node.slice)))
    if not imports.resolves(node.value, sources=_TYPING_SOURCES, symbol="Literal"):
        return None
    return _literal_members_domain(_slice_members(node.slice))


def _literal_members_domain(members: tuple[ast.expr, ...]) -> _LiteralDomain | None:
    values: set[_LiteralKey] = set()
    for member in members:
        value = _literal_value(member)
        if value is _MISSING or not isinstance(value, str | bytes | bool | int | None):
            return None
        values.add(_literal_key(value))
    return _LiteralDomain(frozenset(values)) if values else None


def _merge_domains(domains: tuple[_LiteralDomain | None, ...]) -> _LiteralDomain | None:
    if not domains or any(domain is None for domain in domains):
        return None
    values: set[_LiteralKey] = set()
    for domain in domains:
        if domain is not None:
            values.update(domain.values)
    return _LiteralDomain(frozenset(values))


def _parse_forward_annotation(node: ast.expr) -> ast.expr:
    if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
        return node
    try:
        return ast.parse(node.value, mode="eval").body
    except SyntaxError:
        return node


def _slice_members(node: ast.expr) -> tuple[ast.expr, ...]:
    return tuple(node.elts) if isinstance(node, ast.Tuple) else (node,)


def _class_default_diagnostics(
    class_node: ast.ClassDef,
    transformers: _DefaultTransformers,
    path: Path,
    tree: ast.Module,
    imports: ImportIndex,
    *,
    code: str,
) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    for statement in class_node.body:
        if not isinstance(statement, ast.AnnAssign) or not isinstance(statement.target, ast.Name):
            continue
        if statement.target.id.startswith("_"):
            continue
        contract = _annotation_contract(path, tree, statement.annotation)
        if contract.transforms_default or transformers.all_fields or statement.target.id in transformers.fields:
            continue
        assignment_field = (
            statement.value
            if isinstance(statement.value, ast.Call)
            and imports.resolves(statement.value.func, sources=_PYDANTIC_FIELD_SOURCES, symbol="Field")
            else None
        )
        constraints = (*contract.constraints, *((assignment_field,) if assignment_field is not None else ()))
        default = _declared_default(statement.value, assignment_field, contract.constraints)
        if default is None:
            continue
        message = _invalid_default_message(
            statement.target.id,
            contract.annotation,
            default,
            constraints,
            string_constraints=contract.string_constraints,
            annotated_bounds=contract.annotated_bounds,
            imports=contract.imports,
            default_imports=imports,
        )
        if message is None:
            continue
        diagnostics.append(
            Diagnostic(
                path=path,
                line=default.lineno,
                col=default.col_offset + 1,
                code=code,
                message=message,
            )
        )
    return diagnostics


def _invalid_default_message(
    field_name: str,
    annotation: ast.expr,
    default: ast.expr,
    constraints: tuple[ast.Call, ...],
    *,
    string_constraints: tuple[ast.Call, ...],
    annotated_bounds: tuple[_AnnotatedBoundSource, ...],
    imports: ImportIndex,
    default_imports: ImportIndex,
) -> str | None:
    literal = _literal_value(default)
    container_length = _literal_container_length(default, default_imports)
    if literal is _MISSING and container_length is None:
        return None
    if literal is None and _provably_non_null(annotation, imports):
        return (
            f"`{field_name}` has a `None` default, but its direct annotation excludes `None`; "
            "include `None` in the annotation or provide a non-null default."
        )

    domain = _literal_domain(annotation, imports)
    if (
        literal is not _MISSING
        and domain is not None
        and isinstance(literal, str | bytes | bool | int | None)
        and _literal_key(literal) not in domain.values
    ):
        allowed = ", ".join(sorted(repr(item.value) for item in domain.values))
        return (
            f"`{field_name}` defaults to {literal!r}, outside its direct `Literal` domain ({allowed}); "
            "use one of the declared literal values."
        )

    if (
        violation := _bound_violation(
            literal,
            container_length,
            annotation,
            constraints,
            string_constraints=string_constraints,
            annotated_bounds=annotated_bounds,
            imports=imports,
        )
    ) is not None:
        rendered_default = repr(literal) if literal is not _MISSING else ast.unparse(default)
        constraint_label = (
            f"`{violation.source}` ({violation.bound_name}={violation.bound!r})"
            if violation.source in _CONSTRAINED_SCALAR_BOUNDS
            else f"`{violation.source}({violation.bound_name}={violation.bound!r})`"
        )
        return (
            f"`{field_name}` defaults to {rendered_default}, which violates {constraint_label}; "
            "choose a default inside the declared bounds."
        )
    return None


def _bound_violation(
    default: object,
    container_length: int | None,
    annotation: ast.expr,
    constraints: tuple[ast.Call, ...],
    *,
    string_constraints: tuple[ast.Call, ...],
    annotated_bounds: tuple[_AnnotatedBoundSource, ...],
    imports: ImportIndex,
) -> _BoundViolation | None:
    bounds = {
        keyword.arg: _literal_value(keyword.value)
        for call in constraints
        for keyword in call.keywords
        if keyword.arg is not None
    }
    match default:
        case bool():
            return None
        case int() | float():
            return (
                _intrinsic_scalar_violation(default, annotation, imports)
                or _annotated_numeric_bound_violation(default, annotated_bounds)
                or _numeric_bound_violation(default, bounds)
            )
        case str():
            return (
                _string_constraint_violation(default, string_constraints)
                or _annotated_length_bound_violation(len(default), annotated_bounds)
                or _length_bound_violation(len(default), bounds)
            )
        case bytes():
            return _annotated_length_bound_violation(len(default), annotated_bounds) or _length_bound_violation(
                len(default), bounds
            )
        case _:
            if container_length is None:
                return None
            return _annotated_length_bound_violation(container_length, annotated_bounds) or _length_bound_violation(
                container_length, bounds
            )


def _annotated_numeric_bound_violation(
    default: float, annotated_bounds: tuple[_AnnotatedBoundSource, ...]
) -> _BoundViolation | None:
    for item in annotated_bounds:
        if item.name == "multiple_of":
            if (multiple := _violates_int_multiple(default, _literal_value(item.expr))) is not None:
                return _BoundViolation("multiple_of", multiple, item.source)
            continue
        if item.name not in {"gt", "ge", "lt", "le"}:
            continue
        bound = _literal_value(item.expr)
        if not isinstance(bound, (int, float)) or isinstance(bound, bool):
            continue
        if _numeric_bound_is_violated(item.name, default, bound):
            return _BoundViolation(item.name, bound, item.source)
    return None


def _annotated_length_bound_violation(
    length: int, annotated_bounds: tuple[_AnnotatedBoundSource, ...]
) -> _BoundViolation | None:
    for item in annotated_bounds:
        if item.name not in {"min_length", "max_length"}:
            continue
        bound = _literal_value(item.expr)
        if not isinstance(bound, int) or isinstance(bound, bool) or bound < 0:
            continue
        if (item.name == "min_length" and length < bound) or (item.name == "max_length" and length > bound):
            return _BoundViolation(item.name, bound, item.source)
    return None


def _intrinsic_scalar_violation(default: float, annotation: ast.expr, imports: ImportIndex) -> _BoundViolation | None:
    scalar = _constrained_scalar_bound(annotation, imports)
    if scalar is not None and _numeric_bound_is_violated(scalar.bound_name, default, scalar.bound):
        return scalar
    return None


def _constrained_scalar_bound(node: ast.expr, imports: ImportIndex) -> _BoundViolation | None:
    node = _parse_forward_annotation(node)
    if (symbol := imports.resolved_symbol(node, sources=_PYDANTIC_TYPE_SOURCES)) is not None:
        return _CONSTRAINED_SCALAR_BOUNDS.get(symbol)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return _single_non_null_scalar_bound(tuple(_bit_union_members(node)), imports)
    if isinstance(node, ast.Subscript) and imports.resolves(node.value, sources=_TYPING_SOURCES, symbol="Optional"):
        return _constrained_scalar_bound(node.slice, imports)
    if isinstance(node, ast.Subscript) and imports.resolves(node.value, sources=_TYPING_SOURCES, symbol="Union"):
        return _single_non_null_scalar_bound(_slice_members(node.slice), imports)
    return None


def _single_non_null_scalar_bound(members: tuple[ast.expr, ...], imports: ImportIndex) -> _BoundViolation | None:
    non_null = [
        member
        for member in members
        if not (isinstance(parsed := _parse_forward_annotation(member), ast.Constant) and parsed.value is None)
    ]
    return _constrained_scalar_bound(non_null[0], imports) if len(non_null) == 1 else None


def _string_constraint_violation(default: str, string_constraints: tuple[ast.Call, ...]) -> _BoundViolation | None:
    if not string_constraints:
        return None
    stripped = default
    for call in string_constraints:
        if (strip_flag := _literal_keyword_bool(call, "strip_whitespace", default=False)) is None:
            return None
        if strip_flag:
            stripped = stripped.strip()
    sc_bounds = {
        keyword.arg: _literal_value(keyword.value)
        for call in string_constraints
        for keyword in call.keywords
        if keyword.arg is not None
    }
    return _length_bound_violation(len(stripped), sc_bounds, source="StringConstraints")


def _length_bound_violation(
    length: int, bounds: Mapping[str, _LiteralValue], *, source: str = "Field"
) -> _BoundViolation | None:
    for name in ("min_length", "max_length"):
        bound = bounds.get(name, _MISSING)
        if not isinstance(bound, int) or isinstance(bound, bool) or bound < 0:
            continue
        if (name == "min_length" and length < bound) or (name == "max_length" and length > bound):
            return _BoundViolation(name, bound, source)
    return None


def _numeric_bound_violation(default: float, bounds: Mapping[str, _LiteralValue]) -> _BoundViolation | None:
    for name in ("gt", "ge", "lt", "le"):
        bound = bounds.get(name, _MISSING)
        if not isinstance(bound, (int, float)) or isinstance(bound, bool):
            continue
        if _numeric_bound_is_violated(name, default, bound):
            return _BoundViolation(name, bound)
    if (multiple := _violates_int_multiple(default, bounds.get("multiple_of", _MISSING))) is not None:
        return _BoundViolation("multiple_of", multiple)
    return None


def _violates_int_multiple(default: float, bound: object) -> int | None:
    if (
        isinstance(default, int)
        and not isinstance(default, bool)
        and isinstance(bound, int)
        and not isinstance(bound, bool)
        and bound > 0
    ):
        return bound if default % bound != 0 else None
    return None


def _numeric_bound_is_violated(name: str, default: float, bound: float) -> bool:
    match name:
        case "gt":
            return default <= bound
        case "ge":
            return default < bound
        case "lt":
            return default >= bound
        case "le":
            return default > bound
        case _:
            return False


def _provably_non_null(node: ast.expr, imports: ImportIndex) -> bool:
    node = _parse_forward_annotation(node)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return all(_provably_non_null(member, imports) for member in _bit_union_members(node))
    if isinstance(node, ast.Name) and node.id in _KNOWN_NON_NULL_BUILTINS:
        return imports.builtin_is_unshadowed(node.id)
    if imports.resolved_symbol(node, sources=_PYDANTIC_TYPE_SOURCES) in _KNOWN_NON_NULL_PYDANTIC_SCALARS:
        return True
    if not isinstance(node, ast.Subscript):
        return False
    if isinstance(node.value, ast.Name) and node.value.id in _KNOWN_NON_NULL_BUILTINS:
        return imports.builtin_is_unshadowed(node.value.id)
    if imports.resolves(node.value, sources=_TYPING_SOURCES, symbol="Annotated"):
        members = _slice_members(node.slice)
        return bool(members) and _provably_non_null(members[0], imports)
    if imports.resolves(node.value, sources=_TYPING_SOURCES, symbol="Literal"):
        domain = _literal_domain(node, imports)
        return domain is not None and _literal_key(None) not in domain.values
    if imports.resolves(node.value, sources=_TYPING_SOURCES, symbol="Optional"):
        return False
    if imports.resolves(node.value, sources=_TYPING_SOURCES, symbol="Union"):
        members = _slice_members(node.slice)
        return bool(members) and all(_provably_non_null(member, imports) for member in members)
    return any(
        imports.resolves(node.value, sources=_COLLECTION_SOURCES, symbol=symbol) for symbol in _KNOWN_NON_NULL_TYPING
    )


def _literal_container_length(node: ast.expr, imports: ImportIndex) -> int | None:
    match node:
        case ast.List() | ast.Tuple():
            elements = node.elts
            return None if any(isinstance(element, ast.Starred) for element in elements) else len(elements)
        case ast.Set(elts=elements):
            keys = tuple(_constant_key(element) for element in elements)
            return _distinct_literal_count(keys)
        case ast.Dict(keys=raw_keys):
            keys = tuple(_constant_key(key) for key in raw_keys if key is not None)
            return _distinct_literal_count(keys) if len(keys) == len(raw_keys) else None
        case ast.Call(func=ast.Name(id=name), args=args, keywords=[]) if name in {
            "frozenset",
            "set",
            "list",
            "tuple",
            "dict",
        } and imports.builtin_is_unshadowed(name):
            return _builtin_container_call_length(name, args)
        case _:
            return None


def _builtin_container_call_length(name: str, args: Sequence[ast.expr]) -> int | None:
    if not args:
        return 0
    if len(args) != 1 or name == "dict":
        return None
    arg = args[0]
    if name in {"frozenset", "set"} and isinstance(arg, (ast.List, ast.Tuple, ast.Set)):
        if any(isinstance(element, ast.Starred) for element in arg.elts):
            return None
        return _distinct_literal_count(tuple(_constant_key(element) for element in arg.elts))
    if name in {"list", "tuple"} and isinstance(arg, (ast.List, ast.Tuple)):
        return None if any(isinstance(element, ast.Starred) for element in arg.elts) else len(arg.elts)
    return None


def _constant_key(node: ast.expr) -> _LiteralKey | None:
    value = _literal_value(node)
    if value is _MISSING or not isinstance(value, str | bytes | int | float | None):
        return None
    try:
        hash(value)
    except TypeError:
        return None
    return _literal_key(value)


def _annotation_contract(path: Path, tree: ast.Module, annotation: ast.expr) -> _AnnotationContract:
    return _resolve_annotation_contract(path, tree, annotation, seen=frozenset(), depth=0)


def _declared_default(
    assigned: ast.expr | None,
    assignment_field: ast.Call | None,
    annotation_fields: tuple[ast.Call, ...],
) -> ast.expr | None:
    if assignment_field is not None:
        return _field_default(assignment_field)
    if assigned is not None:
        return assigned
    embedded = tuple(default for call in annotation_fields if (default := _field_default(call)) is not None)
    return embedded[0] if len(embedded) == 1 else None


def _field_default(call: ast.Call) -> ast.expr | None:
    positional = call.args[0] if call.args else None
    keywords = [keyword.value for keyword in call.keywords if keyword.arg == "default"]
    if (positional is not None and keywords) or (len(keywords) != 1 and positional is None):
        return None
    default = positional if positional is not None else keywords[0]
    if isinstance(default, ast.Constant) and default.value is Ellipsis:
        return None
    return default


def _distinct_literal_count(keys: tuple[_LiteralKey | None, ...]) -> int | None:
    return len(set(keys)) if all(key is not None for key in keys) else None


def _decorator_default_transformer(decorator: ast.Call, imports: ImportIndex) -> _DefaultTransformers:
    fields: set[str] = set()
    transforms_all_fields = False
    if imports.resolves(decorator.func, sources=_PYDANTIC_VALIDATOR_SOURCES, symbol="field_validator"):
        mode = _literal_keyword_string(decorator, "mode", default="after")
        dynamic_mode = mode is None and any(keyword.arg == "mode" for keyword in decorator.keywords)
        if mode not in {"before", "plain", "wrap"} and not dynamic_mode:
            return _DefaultTransformers(fields=frozenset(fields), all_fields=transforms_all_fields)
        targets = _literal_string_arguments(decorator)
        if not targets or "*" in targets:
            transforms_all_fields = True
        fields.update(targets)
        return _DefaultTransformers(fields=frozenset(fields), all_fields=transforms_all_fields)
    if imports.resolves(
        decorator.func,
        sources=_PYDANTIC_LEGACY_VALIDATOR_SOURCES,
        symbol="validator",
    ):
        pre = _literal_keyword_bool(decorator, "pre", default=False)
        always = _literal_keyword_bool(decorator, "always", default=False)
        if pre is False and always is False:
            return _DefaultTransformers(fields=frozenset(fields), all_fields=transforms_all_fields)
        targets = _literal_string_arguments(decorator)
        if not targets or "*" in targets:
            transforms_all_fields = True
        fields.update(targets)
        return _DefaultTransformers(fields=frozenset(fields), all_fields=transforms_all_fields)
    if imports.resolves(decorator.func, sources=_PYDANTIC_VALIDATOR_SOURCES, symbol="model_validator"):
        mode = _literal_keyword_string(decorator, "mode", default=None)
        transforms_all_fields |= mode in {None, "before", "wrap"}
        return _DefaultTransformers(fields=frozenset(fields), all_fields=transforms_all_fields)
    if imports.resolves(
        decorator.func,
        sources=_PYDANTIC_LEGACY_VALIDATOR_SOURCES,
        symbol="root_validator",
    ):
        pre = _literal_keyword_bool(decorator, "pre", default=False)
        transforms_all_fields |= pre is not False
    return _DefaultTransformers(fields=frozenset(fields), all_fields=transforms_all_fields)


def _literal_keyword_bool(call: ast.Call, name: str, *, default: bool) -> bool | None:
    values = [keyword.value for keyword in call.keywords if keyword.arg == name]
    if not values:
        return default
    if len(values) != 1 or not isinstance(values[0], ast.Constant) or not isinstance(values[0].value, bool):
        return None
    return values[0].value


def _literal_keyword_string(call: ast.Call, name: str, *, default: str | None) -> str | None:
    values = [keyword.value for keyword in call.keywords if keyword.arg == name]
    if not values:
        return default
    if len(values) != 1 or not isinstance(values[0], ast.Constant) or not isinstance(values[0].value, str):
        return None
    return values[0].value


def _literal_string_arguments(call: ast.Call) -> frozenset[str]:
    return frozenset(
        argument.value
        for argument in call.args
        if isinstance(argument, ast.Constant) and isinstance(argument.value, str)
    )


def _named_annotation_contract(
    path: Path, tree: ast.Module, annotation: ast.Name, *, seen: frozenset[tuple[Path, str]], depth: int
) -> _AnnotationContract | None:
    if (local := _module_alias_expression(tree, annotation.id)) is not None:
        return _resolve_annotation_contract(path, tree, local, seen=seen, depth=depth + 1)
    imported = _imported_symbol(tree, annotation.id)
    target = _resolve_imported_module(path, imported) if imported is not None else None
    if target is not None and imported is not None and (target, imported.symbol) not in seen:
        key = (target, imported.symbol)
        target_tree = _read_module(target)
        target_value = _module_alias_expression(target_tree, imported.symbol) if target_tree is not None else None
        if target_tree is not None and target_value is not None:
            return _resolve_annotation_contract(
                target,
                target_tree,
                target_value,
                seen=seen | {key},
                depth=depth + 1,
            )
    return None


def _read_module(path: Path) -> ast.Module | None:
    try:
        if path.stat().st_size > _MAX_IMPORTED_MODULE_BYTES:
            return None
        tree = ast.parse(read_python_source(path), filename=str(path))
    except OSError, SyntaxError, UnicodeError:
        return None
    return tree


def _resolve_imported_module(current: Path, reference: _ImportedSymbol) -> Path | None:
    if not current.is_absolute():
        return None
    current = current.resolve()
    if (checkout := checkout_root(current, max_ancestors=_MAX_PATH_ANCESTORS)) is None:
        return None
    module_parts = tuple(part for part in reference.module.split(".") if part)
    candidates: set[Path] = set()
    if reference.level:
        base = current.parent
        for _ in range(reference.level - 1):
            base = base.parent
        candidates.update(_module_files(base.joinpath(*module_parts), checkout))
    elif module_parts:
        for depth, ancestor in enumerate((current.parent, *current.parents)):
            if depth >= _MAX_PATH_ANCESTORS:
                break
            candidates.update(_module_files(ancestor.joinpath(*module_parts), checkout))
    return next(iter(candidates)) if len(candidates) == 1 else None


def _module_files(base: Path, checkout: Path) -> frozenset[Path]:
    resolved: set[Path] = set()
    for candidate in (base.with_suffix(".py"), base / "__init__.py"):
        if not candidate.is_file() or candidate.is_symlink():
            continue
        target = candidate.resolve()
        if target.is_relative_to(checkout):
            resolved.add(target)
    return frozenset(resolved)


def _imported_symbol(tree: ast.Module, local_name: str) -> _ImportedSymbol | None:
    candidates = [
        _ImportedSymbol(statement.module or "", statement.level, alias.name)
        for statement in tree.body
        if isinstance(statement, ast.ImportFrom)
        for alias in statement.names
        if alias.name != "*" and (alias.asname or alias.name) == local_name
    ]
    return candidates[0] if len(candidates) == 1 else None


def _module_alias_expression(tree: ast.Module, symbol: str) -> ast.expr | None:
    candidates = [value for statement in tree.body if (value := _alias_value(statement, symbol)) is not None]
    return candidates[0] if len(candidates) == 1 else None


def _alias_value(statement: ast.stmt, symbol: str) -> ast.expr | None:
    match statement:
        case ast.TypeAlias(name=ast.Name(id=name), value=value) if name == symbol:
            return value
        case ast.AnnAssign(target=ast.Name(id=name), value=value) if name == symbol:
            return value
        case ast.Assign(targets=[ast.Name(id=name)], value=value) if name == symbol:
            return value
        case _:
            return None


def _annotated_contract(
    base: _AnnotationContract, members: tuple[ast.expr, ...], imports: ImportIndex
) -> _AnnotationContract:
    calls = tuple(member for member in members[1:] if isinstance(member, ast.Call))
    fields = tuple(
        call for call in calls if imports.resolves(call.func, sources=_PYDANTIC_FIELD_SOURCES, symbol="Field")
    )
    string_constraints = tuple(
        call
        for call in calls
        if imports.resolves(call.func, sources=_PYDANTIC_TYPE_SOURCES, symbol="StringConstraints")
    )
    annotated_bounds = _collect_annotated_bound_sources(calls, imports)
    transforms_default = any(
        imports.resolved_symbol(call.func, sources=_PYDANTIC_VALIDATOR_SOURCES)
        in {"BeforeValidator", "PlainValidator", "WrapValidator"}
        for call in calls
    )
    return _AnnotationContract(
        annotation=base.annotation,
        imports=base.imports,
        constraints=(*base.constraints, *fields),
        string_constraints=(*base.string_constraints, *string_constraints),
        annotated_bounds=(*base.annotated_bounds, *annotated_bounds),
        transforms_default=base.transforms_default or transforms_default,
    )


def _collect_annotated_bound_sources(
    calls: tuple[ast.Call, ...], imports: ImportIndex
) -> tuple[_AnnotatedBoundSource, ...]:
    collected: list[_AnnotatedBoundSource] = []
    for call in calls:
        symbol = imports.resolved_symbol(call.func, sources=ANNOTATED_TYPES_SOURCES)
        if (
            symbol in ANNOTATED_TYPES_SYMBOLS
            and symbol is not None
            and (extracted := extract_annotated_type_bounds(call, symbol)) is not None
        ):
            collected.extend(_AnnotatedBoundSource(bound.name, bound.expr, symbol) for bound in extracted)
    return tuple(collected)
