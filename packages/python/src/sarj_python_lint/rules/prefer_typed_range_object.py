from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, NamedTuple, final, override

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
from sarj_python_lint.rules._annotation_semantics import AnnotationSemantics
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._exception_classes import exception_class_facts
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence, Set as AbstractSet

    from sarj_python_lint._file_context import PythonFileContext


_CURATED_PAIRS: Final[tuple[tuple[str, str], ...]] = (
    ("start_at", "end_at"),
    ("starts_at", "ends_at"),
    ("start_date", "end_date"),
    ("from_date", "to_date"),
    ("date_from", "date_to"),
    ("start_time", "end_time"),
    ("valid_from", "valid_to"),
    ("since", "until"),
)
_TEMPORAL_TYPES: Final = frozenset(
    {"date", "datetime", "AwareDatetime", "NaiveDatetime", "PastDatetime", "FutureDatetime", "Timestamp"}
)
_NUMERIC_TYPES: Final = frozenset({"int", "float", "Decimal"})
_ORDERED_TYPES: Final = _TEMPORAL_TYPES | _NUMERIC_TYPES
_HTTP_ROUTE_METHODS: Final = frozenset({"get", "post", "put", "patch", "delete", "options", "head", "api_route"})
_MODEL_BASES: Final = frozenset({"BaseModel", "BaseSettings"})
_ORDER_OPS: Final = (ast.Lt, ast.LtE, ast.Gt, ast.GtE)
_CONSTRUCTOR_NAMES: Final = frozenset({"__init__", "__new__", "__post_init__"})
_DISCRIMINATOR_NAMES: Final = frozenset({"kind", "type", "inclusive", "closed", "label"})
_MIN_PREFIX: Final = "min_"
_MAX_PREFIX: Final = "max_"

_BAD_EXAMPLE: Final = """\
from datetime import date


def fetch_metrics(from_date: date, to_date: date) -> int:
    return (to_date - from_date).days
"""

_GOOD_EXAMPLE: Final = """\
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True, slots=True)
class DateRange:
    from_date: date
    to_date: date

    def __post_init__(self) -> None:
        if self.from_date > self.to_date:
            raise ValueError("from_date must not exceed to_date")


def fetch_metrics(window: DateRange) -> int:
    return (window.to_date - window.from_date).days
"""


class _BoundPair(NamedTuple):
    low: str
    high: str
    lineno: int
    col: int


class _FieldInfo(NamedTuple):
    name: str
    base_type: str | None
    is_optional: bool
    lineno: int
    col: int


@dataclass(frozen=True, slots=True)
class _TypeInfo:
    base_type: str | None
    is_optional: bool


@dataclass(frozen=True, slots=True)
class _UnionParts:
    non_none: tuple[ast.expr, ...]
    has_none: bool


@dataclass(frozen=True, slots=True)
class _ClassCheckResult:
    is_dedicated_range: bool
    diagnostics: tuple[Diagnostic, ...]


@final
class PreferTypedRangeObject(Rule):
    id = "prefer-typed-range-object"
    code = "SARJ723"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Group paired range bounds into a typed range value object that enforces ordering.",
        rationale=(
            "Passing loose `(start_date, end_date)` or `(min_x, max_x)` pairs through function signatures "
            "and domain models allows callers to invert bounds or swap arguments silently. Encoding the interval "
            "as a validated value object makes inverted ranges unrepresentable."
        ),
        remediation=(
            "Introduce a frozen dataclass or Pydantic range value object carrying both bounds with an ordering "
            "invariant (`low <= high`) in `__post_init__` or `@model_validator`, and accept that object instead."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports functions, methods, Pydantic models, and dataclasses that declare curated paired bounds "
                "(`start_at`/`end_at`, `starts_at`/`ends_at`, `start_date`/`end_date`, `from_date`/`to_date`, "
                "`date_from`/`date_to`, `start_time`/`end_time`, `valid_from`/`valid_to`, `since`/`until`, "
                "`min_<stem>`/`max_<stem>`, or temporal `start`/`end`) with matching non-cyclic temporal or numeric "
                "annotations (including quoted annotations) and matching optionality."
            ),
            (
                "Exempts classes that already declare a cross-field ordering invariant in `__post_init__` or a "
                "`@model_validator`, dedicated range constructor factories that enforce bound ordering, cyclic "
                "wall-clock `time` pairs, asymmetric optional pairs such as an in-flight `(start_at, end_at | None)`, "
                "and FastAPI HTTP route handlers whose flat query parameters are fixed by an external HTTP wire contract."
            ),
            "Exempts exception constructors that may need to describe invalid bounds.",
            "Tests, test-support modules, and generated files are excluded.",
        ),
        examples={
            "loose-date-pair": RuleExample(
                title="Function takes loose from_date and to_date bounds",
                outcome=ExampleOutcome.MATCH,
                files={"app/metrics.py": _BAD_EXAMPLE},
                focus_path="app/metrics.py",
                expected_count=1,
                public=True,
            ),
            "validated-date-range": RuleExample(
                title="Function takes a validated DateRange value object",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/metrics.py": _GOOD_EXAMPLE},
                focus_path="app/metrics.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.tree is None
            or context.generated
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        diagnostics: list[Diagnostic] = []
        range_classes: set[ast.ClassDef] = set()
        for cls in context.nodes(ast.ClassDef):
            if is_model_or_dataclass(cls):
                result = _check_class(cls, context, self.code)
                if result.is_dedicated_range:
                    range_classes.add(cls)
                diagnostics.extend(result.diagnostics)
        for fn in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
            diagnostics.extend(_check_function(fn, context, self.code, range_classes))
        return sorted(diagnostics, key=lambda item: (item.line, item.col))


def _check_class(cls: ast.ClassDef, context: PythonFileContext, code: str) -> _ClassCheckResult:
    fields = _extract_class_fields(cls)
    pairs = list(_find_pairs(fields))
    if not pairs:
        return _ClassCheckResult(is_dedicated_range=False, diagnostics=())
    is_dedicated = len(pairs) == 1 and _only_range_fields(fields, pairs[0])
    diagnostics: list[Diagnostic] = []
    dedicated_validated = False
    for pair in pairs:
        if _class_validates_ordering(cls, pair.low, pair.high):
            if is_dedicated:
                dedicated_validated = True
            continue
        if context.suppressions.is_suppressed(pair.lineno, code) or context.suppressions.is_suppressed(
            cls.lineno, code
        ):
            continue
        if is_dedicated:
            message = (
                f"Range class `{cls.name}` declares `{pair.low}` and `{pair.high}` without an ordering invariant; "
                f"enforce `{pair.low} <= {pair.high}` in `__post_init__` or a `@model_validator`."
            )
        else:
            message = (
                f"Replace paired bounds `{pair.low}` and `{pair.high}` on `{cls.name}` with a typed range value "
                f"object that enforces `{pair.low} <= {pair.high}`."
            )
        diagnostics.append(Diagnostic(context.path, pair.lineno, pair.col, code, message, Severity.ERROR))
    return _ClassCheckResult(is_dedicated_range=dedicated_validated, diagnostics=tuple(diagnostics))


def _check_function(
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    code: str,
    range_classes: set[ast.ClassDef],
) -> list[Diagnostic]:
    if _is_http_route_handler(fn):
        return []
    owner = context.parents.get(fn)
    pairs = list(_find_pairs(_extract_function_params(fn)))
    if not pairs or (
        fn.name in {"__init__", "__new__"}
        and isinstance(owner, ast.ClassDef)
        and (exception := exception_class_facts(context).exception_class(owner.name)) is not None
        and exception.node is owner
    ):
        return []
    diagnostics: list[Diagnostic] = []
    for pair in pairs:
        if _is_exempt_range_constructor(fn, owner, pair, range_classes):
            continue
        if context.suppressions.is_suppressed(fn.lineno, code) or context.suppressions.is_suppressed(pair.lineno, code):
            continue
        message = (
            f"Replace paired bounds `{pair.low}` and `{pair.high}` in `{fn.name}` with a typed range value "
            f"object that enforces `{pair.low} <= {pair.high}`."
        )
        diagnostics.append(Diagnostic(context.path, fn.lineno, fn.col_offset + 1, code, message, Severity.ERROR))
    return diagnostics


def _is_exempt_range_constructor(
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    owner: ast.AST | None,
    pair: _BoundPair,
    range_classes: AbstractSet[ast.ClassDef],
) -> bool:
    if (
        isinstance(owner, ast.ClassDef)
        and owner in range_classes
        and (fn.name in _CONSTRUCTOR_NAMES or fn.name.startswith("from_"))
    ):
        return True
    return (
        fn.name in _CONSTRUCTOR_NAMES or fn.name.startswith(("from_", "parse_", "make_"))
    ) and _body_validates_ordering(fn.body, pair.low, pair.high)


def is_model_or_dataclass(cls: ast.ClassDef) -> bool:
    for decorator in cls.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        if terminal_name(target) == "dataclass":
            return True
    return any(terminal_name(base) in _MODEL_BASES for base in cls.bases)


def _is_http_route_handler(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(
        isinstance(decorator, ast.Call)
        and isinstance(decorator.func, ast.Attribute)
        and decorator.func.attr in _HTTP_ROUTE_METHODS
        for decorator in fn.decorator_list
    )


def _extract_class_fields(cls: ast.ClassDef) -> dict[str, _FieldInfo]:
    fields: dict[str, _FieldInfo] = {}
    for stmt in cls.body:
        if not isinstance(stmt, ast.AnnAssign) or not isinstance(stmt.target, ast.Name):
            continue
        name = stmt.target.id
        annotation = AnnotationSemantics.parse(stmt.annotation)
        if annotation is None or name.startswith("_") or name == "model_config" or _is_classvar_or_final(annotation):
            continue
        info = _type_info(annotation)
        fields[name] = _FieldInfo(name, info.base_type, info.is_optional, stmt.lineno, stmt.col_offset + 1)
    return fields


def _extract_function_params(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> dict[str, _FieldInfo]:
    params: dict[str, _FieldInfo] = {}
    for arg in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs):
        if arg.arg in {"self", "cls"}:
            continue
        info = _type_info(arg.annotation) if arg.annotation is not None else _TypeInfo(None, is_optional=False)
        params[arg.arg] = _FieldInfo(arg.arg, info.base_type, info.is_optional, arg.lineno, arg.col_offset + 1)
    return params


def _find_pairs(items: Mapping[str, _FieldInfo]) -> Iterator[_BoundPair]:
    matched: set[str] = set()
    for low_name, high_name in _CURATED_PAIRS:
        if (
            (low := items.get(low_name)) is not None
            and (high := items.get(high_name)) is not None
            and _matching_ordered_types(low, high)
        ):
            matched.update((low_name, high_name))
            yield _BoundPair(low_name, high_name, low.lineno, low.col)
    if (
        "start" not in matched
        and "end" not in matched
        and (low := items.get("start")) is not None
        and (high := items.get("end")) is not None
        and _matching_temporal_types(low, high)
    ):
        matched.update(("start", "end"))
        yield _BoundPair("start", "end", low.lineno, low.col)
    for name, low in items.items():
        if name in matched or not name.startswith(_MIN_PREFIX) or len(name) <= len(_MIN_PREFIX):
            continue
        high_name = f"{_MAX_PREFIX}{name[len(_MIN_PREFIX) :]}"
        if high_name in matched or (high := items.get(high_name)) is None:
            continue
        if _matching_ordered_types(low, high):
            matched.update((name, high_name))
            yield _BoundPair(name, high_name, low.lineno, low.col)


def _matching_ordered_types(low: _FieldInfo, high: _FieldInfo) -> bool:
    return (
        low.base_type is not None
        and low.base_type == high.base_type
        and low.is_optional == high.is_optional
        and low.base_type in _ORDERED_TYPES
    )


def _matching_temporal_types(low: _FieldInfo, high: _FieldInfo) -> bool:
    return (
        low.base_type is not None
        and low.base_type == high.base_type
        and low.is_optional == high.is_optional
        and low.base_type in _TEMPORAL_TYPES
    )


def _only_range_fields(fields: Mapping[str, _FieldInfo], pair: _BoundPair) -> bool:
    extras = [name for name in fields if name not in {pair.low, pair.high}]
    return not extras or (len(extras) == 1 and extras[0] in _DISCRIMINATOR_NAMES)


def _class_validates_ordering(cls: ast.ClassDef, low: str, high: str) -> bool:
    for stmt in cls.body:
        if not isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        is_validator = stmt.name in _CONSTRUCTOR_NAMES or any(
            terminal_name(d.func if isinstance(d, ast.Call) else d) in {"model_validator", "root_validator"}
            for d in stmt.decorator_list
        )
        if is_validator and _body_validates_ordering(stmt.body, low, high):
            return True
    return False


def _body_validates_ordering(body: Sequence[ast.stmt], low: str, high: str) -> bool:
    diff_vars = _collect_difference_vars(body, low, high)
    return any(
        isinstance(node, ast.Compare) and _compare_validates_ordering(node, low, high, diff_vars)
        for stmt in body
        for node in walk_ast(stmt)
    )


def _collect_difference_vars(body: Sequence[ast.stmt], low: str, high: str) -> set[str]:
    diff_vars: set[str] = set()
    for stmt in body:
        for node in walk_ast(stmt):
            match node:
                case ast.Assign(targets=[ast.Name(id=target_name)], value=value) if _is_bound_difference(
                    value, low, high
                ):
                    diff_vars.add(target_name)
                case ast.AnnAssign(target=ast.Name(id=target_name), value=value) if (
                    value is not None and _is_bound_difference(value, low, high)
                ):
                    diff_vars.add(target_name)
                case _:
                    continue
    return diff_vars


def _compare_validates_ordering(node: ast.Compare, low: str, high: str, diff_vars: AbstractSet[str]) -> bool:
    if not any(isinstance(op, _ORDER_OPS) for op in node.ops):
        return False
    operands = (node.left, *node.comparators)
    names = {_bound_ref_name(operand) for operand in operands}
    return (low in names and high in names) or any(
        _is_bound_difference(operand, low, high) or (isinstance(operand, ast.Name) and operand.id in diff_vars)
        for operand in operands
    )


def _is_bound_difference(node: ast.expr, low: str, high: str) -> bool:
    if not isinstance(node, ast.BinOp) or not isinstance(node.op, ast.Sub):
        return False
    return {_bound_ref_name(node.left), _bound_ref_name(node.right)} == {low, high}


def _bound_ref_name(node: ast.expr) -> str | None:
    match node:
        case ast.Name(id=name):
            return name
        case ast.Attribute(value=ast.Name(id="self" | "cls" | "values" | "data"), attr=name):
            return name
        case _:
            return None


def _is_classvar_or_final(annotation: ast.expr) -> bool:
    if isinstance(annotation, ast.Subscript):
        return terminal_name(annotation.value) in {"ClassVar", "Final"}
    return terminal_name(annotation) in {"ClassVar", "Final"}


def _type_info(annotation: ast.expr) -> _TypeInfo:
    match AnnotationSemantics.parse(annotation):
        case ast.BinOp(op=ast.BitOr()) as union:
            union_parts = _split_union_parts(union)
            if len(union_parts.non_none) != 1:
                return _TypeInfo(None, union_parts.has_none)
            inner = _type_info(union_parts.non_none[0])
            return _TypeInfo(inner.base_type, union_parts.has_none or inner.is_optional)
        case ast.Subscript() as wrapped:
            return _subscript_type_info(wrapped)
        case ast.Name() | ast.Attribute() as leaf:
            return _TypeInfo(terminal_name(leaf), is_optional=False)
        case _:
            return _TypeInfo(None, is_optional=False)


def _subscript_type_info(annotation: ast.Subscript) -> _TypeInfo:
    match terminal_name(annotation.value):
        case "Optional":
            inner = _type_info(annotation.slice)
            return _TypeInfo(inner.base_type, is_optional=True)
        case "Annotated":
            inner = (
                annotation.slice.elts[0]
                if isinstance(annotation.slice, ast.Tuple) and annotation.slice.elts
                else annotation.slice
            )
            return _type_info(inner)
        case "Union" if isinstance(annotation.slice, ast.Tuple):
            has_none = any(isinstance(elt, ast.Constant) and elt.value is None for elt in annotation.slice.elts)
            non_none = [
                elt for elt in annotation.slice.elts if not (isinstance(elt, ast.Constant) and elt.value is None)
            ]
            if len(non_none) != 1:
                return _TypeInfo(None, is_optional=has_none)
            inner = _type_info(non_none[0])
            return _TypeInfo(inner.base_type, is_optional=has_none or inner.is_optional)
        case _:
            return _TypeInfo(None, is_optional=False)


def _split_union_parts(node: ast.BinOp) -> _UnionParts:
    parts: list[ast.expr] = []
    has_none = False
    stack: list[ast.expr] = [node]
    while stack:
        current = stack.pop()
        match current:
            case ast.BinOp(op=ast.BitOr(), left=left, right=right):
                stack.extend((right, left))
            case ast.Constant(value=None):
                has_none = True
            case _:
                parts.append(current)
    return _UnionParts(tuple(parts), has_none)
