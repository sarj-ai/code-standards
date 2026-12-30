from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING, final, override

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
from sarj_python_lint.rules._annotation_semantics import scope_bound_names
from sarj_python_lint.rules._constant_reads import exported_names
from sarj_python_lint.rules._local_source import LocalSourceFacts
from sarj_python_lint.rules._native_object_contracts import builtin_object, builtin_symbol
from sarj_python_lint.rules._opaque_contracts import REFINEMENT_TYPES, OpaqueContractFacts, all_binding_reads
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._test_composition import direct_nodes
from sarj_python_lint.rules.require_pydantic_for_mapping_shape import MappingShapeFacts


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext


_TYPING = frozenset({"typing", "typing_extensions"})
_MAX_TYPE_DEPTH = 32
_MAX_VALUE_DEPTH = 8
_SCALAR_TYPES = (str, bytes, bool, int, float, complex)
_SCALAR_TYPE_NAMES = frozenset({"str", "bytes", "bool", "int", "float", "complex"})
_CONCRETE_QUALIFIED_TYPES = frozenset(
    {
        "datetime.date",
        "datetime.datetime",
        "datetime.time",
        "datetime.timedelta",
        "decimal.Decimal",
        "uuid.UUID",
        "pathlib.Path",
        "pydantic.HttpUrl",
        "pydantic.AnyUrl",
        "pydantic.NonNegativeInt",
        "pydantic.PositiveInt",
        "pydantic.NonNegativeFloat",
        "pydantic.PositiveFloat",
        "pydantic.StrictStr",
        "pydantic.StrictInt",
        "pydantic.StrictFloat",
        "pydantic.StrictBool",
    }
)
_SCALAR_ENUM_BASES = frozenset({"enum.StrEnum", "enum.IntEnum"})
_OPTIONALS = frozenset({"typing.Optional", "typing_extensions.Optional"})
_ANNOTATED = frozenset({"typing.Annotated", "typing_extensions.Annotated"})
_NEW_TYPES = frozenset({"typing.NewType", "typing_extensions.NewType"})
_TYPE_ALIASES = frozenset({"typing.TypeAlias", "typing_extensions.TypeAlias"})
_GENERICS = frozenset({"typing.Generic", "typing_extensions.Generic"})
_OPAQUE_QUALIFIED = frozenset({"typing.Any", "typing_extensions.Any", "builtins.object"})
_PAIR = 2
_FRAMEWORK_METHODS = frozenset(
    {"__eq__", "__ne__", "__hash__", "__get_pydantic_core_schema__", "__get_pydantic_json_schema__", "model_post_init"}
)


@dataclass(frozen=True, slots=True)
class _ResolvedClass:
    owner: OpaqueContractFacts
    declaration: ast.ClassDef


@dataclass(frozen=True, slots=True)
class _SymbolKey:
    path: Path
    name: str


@final
class PreferPreciseObjectContract(Rule):
    id = "prefer-precise-object-contract"
    code = "SARJ528"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Use a precise type for declared application contracts instead of object.",
        rationale="When code builds a closed record or requires the type of a named field, an object annotation erases a contract the application already knows.",
        remediation="Declare the known type, a named record or a narrow Protocol. Keep object at opaque interfaces and raw validation boundaries.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Requires positive source evidence at function signatures or class fields. Recognizes fixed-key records, fixed-length tuple results, finite scalar results and named mapping reads that require a precise scalar. Direct pytest parameters can get their shape from literal records with a shared field.",
            "For list[object], checks undecorated synchronous top-level private helpers with one parameter returning one fixed list of at least two distinct proven-concrete fields from a declared class (following single-inheritance bases for inherited fields) plus builtin scalar conversions, json.dumps, scalar or None constants, concretely annotated locals, and StrEnum or IntEnum .value checks, where every visible call iterates the result directly or passes a generator as the sole positional argument to the first positional Iterable[Iterable[object]] parameter of a consumer used only for nested iteration.",
            "Return proof covers every reachable result and follows isolated assignments. Dynamic keys, opaque results and forwarding alone do not establish an application contract. Functions passed as callbacks, existing raw validation boundaries and framework contracts retain their unchecked signatures.",
            "Safe fixes narrow only a bare builtin object return annotation to builtin str for a closed private nested synchronous helper returning one exact string literal, with every call used directly as an if test and all containing return contracts explicit.",
        ),
        examples={
            "owned-record": RuleExample(
                title="The producer erases a known record shape",
                outcome=ExampleOutcome.MATCH,
                files={"app.py": "def receipt() -> dict[str, object]:\n    return {'accepted': True, 'id': 'call'}\n"},
                focus_path="app.py",
                expected_count=1,
                public=True,
            ),
            "opaque-input": RuleExample(
                title="The parser checks an unknown input",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app.py": "def parse(raw: object) -> str:\n    if not isinstance(raw, str):\n        raise TypeError\n    return raw\n"
                },
                focus_path="app.py",
                expected_count=0,
                public=True,
            ),
            "safe-autofix-subset": RuleExample(
                title="Existing source proof permits a narrow convergent fix",
                outcome=ExampleOutcome.MATCH,
                scenario="private-literal-truthiness",
                files={
                    "app/contracts.py": "def ready() -> bool:\n    def _value() -> object:\n        return 'ready'\n    if _value():\n        return True\n    return False\n"
                },
                fixed_files={
                    "app/contracts.py": "def ready() -> bool:\n    def _value() -> str:\n        return 'ready'\n    if _value():\n        return True\n    return False\n"
                },
                focus_path="app/contracts.py",
                expected_count=1,
                public=True,
            ),
            "safe-autofix-result": RuleExample(
                title="The proven private literal return already has its precise type",
                outcome=ExampleOutcome.NO_MATCH,
                scenario="private-literal-truthiness",
                files={
                    "app/contracts.py": "def ready() -> bool:\n    def _value() -> str:\n        return 'ready'\n    if _value():\n        return True\n    return False\n"
                },
                focus_path="app/contracts.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated or "object" not in context.symbol_source:
            return []
        facts = MappingShapeFacts(context)
        if facts.provenance.wildcard:
            return []
        opaque = OpaqueContractFacts(
            context, facts, local_source=LocalSourceFacts(source_inputs=context.session.source_inputs)
        )
        test_source = is_test_path(context.path)
        return [
            Diagnostic(
                context.path,
                annotation.lineno,
                annotation.col_offset + 1,
                self.code,
                "This contract has a known shape. Replace object with its precise type, a named record or a narrow Protocol.",
                severity=Severity.ERROR,
            )
            for owner, annotation in declared_object_contracts(context, facts)
            if _owned_shape(owner, annotation, opaque, test_source=test_source)
            and not has_explicit_opaque_boundary(owner, annotation, opaque, test_source=test_source)
        ]


def declared_object_contracts(
    context: PythonFileContext, facts: MappingShapeFacts
) -> Iterator[tuple[ast.AST, ast.expr]]:
    for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
        for argument in (
            *function.args.posonlyargs,
            *function.args.args,
            *function.args.kwonlyargs,
            *((function.args.vararg,) if function.args.vararg else ()),
            *((function.args.kwarg,) if function.args.kwarg else ()),
        ):
            annotation = argument.annotation
            if annotation is not None and _has_object(annotation, context, facts, at=annotation):
                yield function, annotation
        result = function.returns
        if result is not None and _has_object(result, context, facts, at=result):
            yield function, result
    for field in context.nodes(ast.AnnAssign):
        if isinstance(context.parents.get(field), ast.ClassDef) and _has_object(
            field.annotation, context, facts, at=field.annotation
        ):
            yield field, field.annotation


def has_explicit_opaque_boundary(
    owner: ast.AST, annotation: ast.expr, opaque: OpaqueContractFacts, *, test_source: bool
) -> bool:
    context = opaque.context
    facts = opaque.facts
    if isinstance(owner, ast.AnnAssign):
        value = owner.value
        parsed = facts.context.annotation_semantics.parse(annotation)
        return (
            test_source
            and parsed is not None
            and builtin_object(parsed, facts, annotation)
            and isinstance(value, ast.Call)
            and not (value.args or value.keywords)
            and builtin_object(value.func, facts, value)
        )
    return isinstance(owner, ast.FunctionDef | ast.AsyncFunctionDef) and (
        _framework(owner, context)
        or facts.raw_boundary(annotation)
        or _refinement_boundary(owner, annotation, context, facts)
        or _module_getattr_result(owner, annotation, context)
        or opaque.owns(owner, annotation)
        or (test_source and opaque.test_input(owner, annotation))
    )


def _owned_shape(owner: ast.AST, annotation: ast.expr, opaque: OpaqueContractFacts, *, test_source: bool) -> bool:
    if isinstance(owner, ast.AnnAssign):
        return _literal_shape(owner.value) is True
    if not isinstance(owner, ast.FunctionDef | ast.AsyncFunctionDef):
        return False
    if annotation is owner.returns:
        return _owned_return(owner, annotation, opaque)
    parameter = opaque.context.parents.get(annotation)
    return isinstance(parameter, ast.arg) and (
        _uses_named_scalar_field(owner, parameter, annotation, opaque)
        or (test_source and _literal_test_argument(owner, parameter, opaque.facts))
    )


def _owned_return(
    owner: ast.FunctionDef | ast.AsyncFunctionDef, annotation: ast.expr, opaque: OpaqueContractFacts
) -> bool:
    context = opaque.context
    calls: list[ast.Call] = []
    for read in all_binding_reads(owner.name, owner, opaque.facts.provenance):
        call = context.parents.get(read)
        if not isinstance(call, ast.Call) or call.func is not read:
            return False
        calls.append(call)
    nodes = list(direct_nodes(owner))
    if any(isinstance(node, ast.Yield | ast.YieldFrom) for node in nodes):
        return False
    values = [
        _return_value(node, owner, opaque.facts)
        for node in nodes
        if isinstance(node, ast.Return) and opaque.reachable(node, owner)
    ]
    if len(values) == 1 and isinstance(row := values[0], ast.List):
        return (
            bool(calls)
            and owner.name.startswith("_")
            and context.tree is not None
            and owner.name not in exported_names(context.tree)
            and isinstance(owner, ast.FunctionDef)
            and opaque.export(owner.name) == (opaque, owner)
            and _projected_row(row, owner, annotation, opaque)
            and all(_iterated_row(call, opaque) for call in calls)
        )
    tuple_arity = _unchecked_tuple_arity(annotation, opaque.facts)
    results = [_literal_shape(value, tuple_arity=tuple_arity) for value in values]
    return True in results and None not in results


def _iterated_row(call: ast.Call, opaque: OpaqueContractFacts) -> bool:
    parents = opaque.context.parents
    usage = parents.get(call)
    if isinstance(usage, ast.For | ast.comprehension):
        return usage.iter is call
    if not isinstance(usage, ast.GeneratorExp) or usage.elt is not call:
        return False
    consumer = parents.get(usage)
    return isinstance(consumer, ast.Call) and consumer.args == [usage] and opaque.accepts_iterable_rows(consumer)


def _projected_row(row: ast.List, owner: ast.FunctionDef, annotation: ast.expr, opaque: OpaqueContractFacts) -> bool:
    facts = opaque.facts
    if (result := facts.resolve_annotation(annotation)) is None or not isinstance(result.expression, ast.Subscript):
        return False
    cell = facts.resolve_annotation(result.expression.slice, at=result.at)
    if not (
        builtin_symbol(result.expression.value, "list", facts, result.at)
        and cell is not None
        and builtin_object(cell.expression, facts, cell.at)
    ):
        return False
    args = owner.args
    parameters = (*args.posonlyargs, *args.args, *args.kwonlyargs)
    if len(parameters) != 1 or args.vararg or args.kwarg:
        return False
    fields: set[str] = set()
    enum_fields: set[str] = set()
    for item in row.elts:
        if isinstance(item, ast.Attribute) and isinstance(item.value, ast.Name):
            if facts.provenance.runtime_binding(item.value.id, item.value) is not parameters[0]:
                return False
            fields.add(item.attr)
        elif (enum_field := _enum_value_field(item, parameters[0], facts)) is not None:
            enum_fields.add(enum_field)
        elif not _derived_cell(item, owner, opaque):
            return False
    return len(fields) >= _PAIR and _declared_fields(parameters[0], fields, enum_fields, opaque)


def _enum_value_field(item: ast.expr, parameter: ast.arg, facts: MappingShapeFacts) -> str | None:
    if not (isinstance(item, ast.IfExp) and isinstance(item.orelse, ast.Constant) and item.orelse.value is None):
        return None
    match item.body:
        case ast.Attribute(value=ast.Attribute(value=ast.Name() as receiver, attr=field), attr="value"):
            if (
                isinstance(item.test, ast.Attribute)
                and isinstance(item.test.value, ast.Name)
                and item.test.attr == field
                and facts.provenance.runtime_binding(item.test.value.id, item.test.value) is parameter
                and facts.provenance.runtime_binding(receiver.id, receiver) is parameter
            ):
                return field
            return None
        case _:
            return None


def _declared_fields(parameter: ast.arg, fields: set[str], enum_fields: set[str], opaque: OpaqueContractFacts) -> bool:
    if (
        parameter.annotation is None
        or (model := opaque.facts.resolve_annotation(parameter.annotation)) is None
        or (current := _resolve_class(model.expression, opaque, at=model.at)) is None
    ):
        return False
    missing_fields = fields.copy()
    missing_enums = enum_fields.copy()
    seen: set[int] = set()
    for _ in range(_MAX_VALUE_DEPTH):
        if id(current.declaration) in seen:
            return False
        seen.add(id(current.declaration))
        if not _check_class_level(current.declaration, current.owner, missing_fields, missing_enums):
            return False
        if not missing_fields and not missing_enums:
            return True
        if (
            len(current.declaration.bases) != 1
            or (base := _resolve_class(current.declaration.bases[0], current.owner, at=current.declaration)) is None
        ):
            return False
        current = base
    return False


def _check_class_level(
    declaration: ast.ClassDef,
    owner: OpaqueContractFacts,
    missing_fields: set[str],
    missing_enums: set[str],
) -> bool:
    wanted = missing_fields | missing_enums
    annotations: defaultdict[str, list[ast.expr]] = defaultdict(list)
    for statement in declaration.body:
        if isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name):
            if statement.target.id in wanted:
                annotations[statement.target.id].append(statement.annotation)
        elif not wanted.isdisjoint(scope_bound_names((statement,))):
            return False
    for name, field_annotations in annotations.items():
        if (name in missing_fields and not all(_concrete_cell(ann, owner) for ann in field_annotations)) or (
            name in missing_enums and not all(_scalar_enum_cell(ann, owner) for ann in field_annotations)
        ):
            return False
        missing_fields.discard(name)
        missing_enums.discard(name)
    return True


def _resolve_class(
    expr: ast.expr,
    owner: OpaqueContractFacts,
    *,
    at: ast.AST,
) -> _ResolvedClass | None:
    facts = owner.facts
    if (qualified := facts.qualified(expr, at)) is not None:
        return _resolve_imported_class(qualified, owner, depth=0, seen=frozenset())
    if (
        isinstance(expr, ast.Name)
        and expr.id not in facts.provenance.mutated | facts.provenance.external_bindings
        and isinstance(binding := facts.binding(expr.id, at), ast.ClassDef)
    ):
        return _ResolvedClass(owner, binding)
    return None


def _resolve_imported_class(
    qualified: str,
    owner: OpaqueContractFacts,
    *,
    depth: int,
    seen: frozenset[_SymbolKey],
) -> _ResolvedClass | None:
    if depth >= _MAX_VALUE_DEPTH:
        return None
    module, _, name = qualified.rpartition(".")
    if (
        not module
        or (source := owner.source_module(module)) is None
        or source.facts.provenance.wildcard
        or source.context.dynamic_namespace
    ):
        return None
    key = _SymbolKey(source.context.path.resolve(), name)
    if key in seen or name in source.facts.provenance.mutated | source.facts.provenance.external_bindings:
        return None
    bindings = source.facts.provenance.bindings.get(source.context.tree, {}).get(name, ())
    if len(bindings) != 1:
        return None
    match bindings[0]:
        case ast.ClassDef() as declaration:
            return _ResolvedClass(source, declaration)
        case ast.alias() as binding if (reexported := _reexported_name(name, binding, source)) is not None:
            return _resolve_imported_class(reexported, source, depth=depth + 1, seen=seen | {key})
        case _:
            return None


def _reexported_name(name: str, binding: ast.alias, owner: OpaqueContractFacts) -> str | None:
    parent = owner.context.parents.get(binding)
    index = owner.facts.imports.get(parent) if isinstance(parent, ast.Import | ast.ImportFrom) else None
    return index.resolved_qualified_name(ast.Name(id=name, ctx=ast.Load())) if index is not None else None


def _concrete_cell(annotation: ast.expr, opaque: OpaqueContractFacts) -> bool:
    return _cell_matches(annotation, opaque, enum_only=False, depth=0, seen=frozenset())


def _scalar_enum_cell(annotation: ast.expr, opaque: OpaqueContractFacts) -> bool:
    return _cell_matches(annotation, opaque, enum_only=True, depth=0, seen=frozenset())


def _cell_matches(
    annotation: ast.expr,
    opaque: OpaqueContractFacts,
    *,
    enum_only: bool,
    depth: int,
    seen: frozenset[_SymbolKey],
    at: ast.expr | None = None,
) -> bool:
    if depth >= _MAX_VALUE_DEPTH:
        return False
    facts = opaque.facts
    if (resolved := facts.resolve_annotation(annotation, at=at)) is None:
        return False
    if (unwrapped := _unwrap_cell_wrapper(resolved.expression, facts, resolved.at)) is not None:
        return _cell_matches(unwrapped, opaque, enum_only=enum_only, at=resolved.at, depth=depth + 1, seen=seen)
    node = resolved.expression
    if not isinstance(node, ast.Name | ast.Attribute):
        return False
    if (
        not enum_only
        and isinstance(node, ast.Name)
        and any(builtin_symbol(node, kind, facts, resolved.at) for kind in _SCALAR_TYPE_NAMES)
    ):
        return True
    if (qualified := facts.qualified(node, resolved.at)) is not None:
        return _imported_cell_matches(qualified, opaque, enum_only=enum_only, depth=depth, seen=seen)
    if not isinstance(node, ast.Name):
        return False
    return _local_binding_matches(
        node.id, facts.binding(node.id, resolved.at), opaque, enum_only=enum_only, depth=depth, seen=seen
    )


def _unwrap_cell_wrapper(node: ast.expr, facts: MappingShapeFacts, at: ast.expr) -> ast.expr | None:
    match node:
        case ast.BinOp(left=scalar, op=ast.BitOr(), right=ast.Constant(value=None)):
            return scalar
        case ast.BinOp(left=ast.Constant(value=None), op=ast.BitOr(), right=scalar):
            return scalar
        case ast.Subscript(value=origin, slice=inner):
            wrapper = facts.qualified(origin, at)
            if wrapper in _OPTIONALS:
                return inner
            if wrapper in _ANNOTATED:
                return inner.elts[0] if isinstance(inner, ast.Tuple) and inner.elts else inner
            return None
        case _:
            return None


def _imported_cell_matches(
    qualified: str,
    opaque: OpaqueContractFacts,
    *,
    enum_only: bool,
    depth: int,
    seen: frozenset[_SymbolKey],
) -> bool:
    if not enum_only and qualified in _CONCRETE_QUALIFIED_TYPES:
        return True
    if qualified in _OPAQUE_QUALIFIED:
        return False
    module, _, name = qualified.rpartition(".")
    if (
        not module
        or (source := opaque.source_module(module)) is None
        or source.facts.provenance.wildcard
        or source.context.dynamic_namespace
    ):
        return False
    key = _SymbolKey(source.context.path.resolve(), name)
    if key in seen or name in source.facts.provenance.mutated | source.facts.provenance.external_bindings:
        return False
    bindings = source.facts.provenance.bindings.get(source.context.tree, {}).get(name, ())
    if len(bindings) != 1:
        return False
    return _local_binding_matches(name, bindings[0], source, enum_only=enum_only, depth=depth + 1, seen=seen)


def _local_binding_matches(
    name: str,
    binding: ast.AST | None,
    owner: OpaqueContractFacts,
    *,
    enum_only: bool,
    depth: int,
    seen: frozenset[_SymbolKey],
) -> bool:
    if depth >= _MAX_VALUE_DEPTH or binding is None:
        return False
    key = _SymbolKey(owner.context.path.resolve(), name)
    if key in seen:
        return False
    next_seen = seen | {key}
    match binding:
        case ast.ClassDef() if (
            name not in owner.facts.provenance.mutated | owner.facts.provenance.external_bindings
            and owner.facts.provenance.scope(binding) is owner.context.tree
        ):
            return (
                _is_scalar_enum_class(binding, owner)
                if enum_only
                else not _is_generic_class(binding, owner, depth=depth, seen=next_seen)
            )
        case ast.alias():
            if (reexported := _reexported_name(name, binding, owner)) is None:
                return False
            return _imported_cell_matches(reexported, owner, enum_only=enum_only, depth=depth + 1, seen=next_seen)
        case ast.Name() if name not in owner.facts.provenance.mutated | owner.facts.provenance.external_bindings:
            if (target := _alias_target(binding, owner)) is None:
                return False
            return _cell_matches(target, owner, enum_only=enum_only, depth=depth + 1, seen=next_seen)
        case _:
            return False


def _alias_target(binding: ast.Name, owner: OpaqueContractFacts) -> ast.expr | None:
    if (
        owner.facts.provenance.scope(binding) is not owner.context.tree
        or len(owner.facts.provenance.bindings.get(owner.context.tree, {}).get(binding.id, ())) != 1
    ):
        return None
    match owner.context.parents.get(binding):
        case ast.TypeAlias(name=target, value=value, type_params=[]) if target is binding:
            return value
        case ast.AnnAssign(target=target, annotation=annotation, value=value) if (
            target is binding and value is not None and owner.facts.qualified(annotation, annotation) in _TYPE_ALIASES
        ):
            return value
        case ast.Assign(targets=[target], value=value) if target is binding:
            return _assigned_type_target(value, owner.facts)
        case _:
            return None


def _assigned_type_target(value: ast.expr, facts: MappingShapeFacts) -> ast.expr | None:
    if (
        isinstance(value, ast.Call)
        and facts.qualified(value.func, value) in _NEW_TYPES
        and len(value.args) == _PAIR
        and not value.keywords
    ):
        return value.args[1]
    if isinstance(value, ast.Subscript | ast.Name | ast.Attribute) or (
        isinstance(value, ast.BinOp) and isinstance(value.op, ast.BitOr)
    ):
        return value
    return None


def _is_generic_class(
    declaration: ast.ClassDef,
    owner: OpaqueContractFacts,
    *,
    depth: int,
    seen: frozenset[_SymbolKey],
) -> bool:
    if declaration.type_params:
        return True
    for base in declaration.bases:
        origin = base.value if isinstance(base, ast.Subscript) else base
        if owner.facts.qualified(origin, declaration) in _GENERICS:
            return True
        if isinstance(base, ast.Subscript):
            args = base.slice.elts if isinstance(base.slice, ast.Tuple) else (base.slice,)
            if not all(_cell_matches(arg, owner, enum_only=False, depth=depth + 1, seen=seen) for arg in args):
                return True
    return False


def _is_scalar_enum_class(
    declaration: ast.ClassDef,
    owner: OpaqueContractFacts,
    *,
    depth: int = 0,
    seen: frozenset[int] = frozenset(),
) -> bool:
    if (
        depth >= _MAX_VALUE_DEPTH
        or id(declaration) in seen
        or _is_generic_class(declaration, owner, depth=depth, seen=frozenset())
        or _overrides_enum_value(declaration)
        or len(declaration.bases) != 1
    ):
        return False
    base = declaration.bases[0]
    if owner.facts.qualified(base, declaration) in _SCALAR_ENUM_BASES:
        return True
    if (resolved := _resolve_class(base, owner, at=declaration)) is None:
        return False
    return _is_scalar_enum_class(resolved.declaration, resolved.owner, depth=depth + 1, seen=seen | {id(declaration)})


def _overrides_enum_value(declaration: ast.ClassDef) -> bool:
    return not {"value", "__new__", "__init__", "__getattribute__"}.isdisjoint(scope_bound_names(declaration.body))


def _derived_cell(item: ast.expr, owner: ast.FunctionDef, opaque: OpaqueContractFacts) -> bool:
    facts = opaque.facts
    if isinstance(item, ast.IfExp) and isinstance(item.orelse, ast.Constant) and item.orelse.value is None:
        item = item.body
    match item:
        case ast.Call(func=callee):
            return facts.qualified(callee, item) == "json.dumps" or any(
                builtin_symbol(callee, name, facts, item) for name in _SCALAR_TYPE_NAMES
            )
        case ast.Name(id=name):
            return _concrete_local(name, owner, opaque)
        case ast.Constant(value=value):
            return value is None or isinstance(value, _SCALAR_TYPES)
        case _:
            return False


def _concrete_local(name: str, owner: ast.FunctionDef, opaque: OpaqueContractFacts) -> bool:
    facts = opaque.facts
    if name in facts.provenance.external_bindings:
        return False
    bindings = facts.provenance.bindings.get(owner, {}).get(name, ())
    has_direct_annotation = False
    for binding in bindings:
        declaration = facts.context.parents.get(binding)
        if isinstance(declaration, ast.AnnAssign) and declaration.target is binding:
            if not _concrete_cell(declaration.annotation, opaque):
                return False
            if facts.context.parents.get(declaration) is owner:
                has_direct_annotation = True
        elif not (isinstance(binding, ast.Name) and isinstance(declaration, ast.Assign)):
            return False
    return has_direct_annotation


def _unchecked_tuple_arity(annotation: ast.expr, facts: MappingShapeFacts) -> bool:
    if (resolved := facts.resolve_annotation(annotation)) is None:
        return False
    match resolved.expression:
        case ast.Subscript(value=origin, slice=ast.Tuple(elts=[item, ast.Constant(value=marker)])):
            return (
                marker is Ellipsis
                and builtin_symbol(origin, "tuple", facts, resolved.at)
                and builtin_object(item, facts, resolved.at)
            )
        case _:
            return False


def _literal_shape(value: ast.expr | None, *, tuple_arity: bool = False, depth: int = 0) -> bool | None:
    if depth >= _MAX_VALUE_DEPTH:
        return None
    match value:
        case None | ast.Constant(value=None):
            return False
        case ast.Constant(value=constant) if isinstance(constant, _SCALAR_TYPES):
            return True
        case ast.UnaryOp(op=ast.UAdd() | ast.USub(), operand=ast.Constant(value=int() | float() | complex())):
            return True
        case ast.Dict() | ast.DictComp():
            return _fixed_record_shape(value)
        case ast.Tuple(elts=items) if tuple_arity and all(not isinstance(item, ast.Starred) for item in items):
            return bool(items)
        case ast.IfExp(body=left, orelse=right):
            first = _literal_shape(left, tuple_arity=tuple_arity, depth=depth + 1)
            second = _literal_shape(right, tuple_arity=tuple_arity, depth=depth + 1)
            return first or second if first is not None and second is not None else None
        case _:
            return None


def _fixed_record_shape(value: ast.Dict | ast.DictComp) -> bool | None:
    match value:
        case ast.Dict(keys=keys) if all(_string_key(key) for key in keys):
            return bool(keys)
        case ast.DictComp(
            key=ast.Name(id=name),
            generators=[
                ast.comprehension(
                    target=ast.Name(id=target),
                    iter=ast.Tuple(elts=keys) | ast.List(elts=keys),
                    ifs=[],
                    is_async=0,
                )
            ],
        ) if target == name and all(_string_key(key) for key in keys):
            return bool(keys)
        case _:
            return None


def _string_key(value: ast.expr | None) -> bool:
    return isinstance(value, ast.Constant) and isinstance(value.value, str)


def _return_value(
    result: ast.Return, owner: ast.FunctionDef | ast.AsyncFunctionDef, facts: MappingShapeFacts
) -> ast.expr | None:
    value = result.value
    if not isinstance(value, ast.Name):
        return value
    binding = facts.provenance.runtime_binding(value.id, value)
    if (
        not isinstance(binding, ast.Name)
        or facts.context.dynamic_namespace
        or all_binding_reads(value.id, binding, facts.provenance) != [value]
    ):
        return value
    match facts.context.parents.get(binding):
        case (
            ast.Assign(targets=[target], value=assigned) | ast.AnnAssign(target=target, value=assigned)
        ) as statement if (
            target is binding
            and facts.context.parents.get(statement) is owner
            and (statement.lineno, statement.col_offset) < (result.lineno, result.col_offset)
        ):
            return assigned
        case _:
            return value


def _uses_named_scalar_field(
    owner: ast.FunctionDef | ast.AsyncFunctionDef,
    parameter: ast.arg,
    annotation: ast.expr,
    opaque: OpaqueContractFacts,
) -> bool:
    facts = opaque.facts
    if owner.returns is None or not facts.annotation(annotation, annotation, mapping=True):
        return False
    result = facts.resolve_annotation(owner.returns)
    if result is None:
        return False
    scalar = next(
        (name for name in _SCALAR_TYPE_NAMES if builtin_symbol(result.expression, name, facts, result.at)), None
    )
    return scalar is not None and any(
        facts.provenance.scope(read) is owner and _scalar_field_return(read, owner, scalar, opaque)
        for read in facts.provenance.binding_reads(parameter.arg, parameter)
    )


def _scalar_field_return(
    read: ast.Name, owner: ast.FunctionDef | ast.AsyncFunctionDef, scalar: str, opaque: OpaqueContractFacts
) -> bool:
    context = opaque.context
    facts = opaque.facts
    match context.parents.get(read):
        case ast.Subscript(value=receiver, slice=key, ctx=ast.Load()) as lookup if receiver is read and _string_key(
            key
        ):
            field = lookup
        case ast.Attribute(value=receiver, attr="get", ctx=ast.Load()) as method if receiver is read:
            call = context.parents.get(method)
            if (
                not isinstance(call, ast.Call)
                or call.func is not method
                or not call.args
                or not _string_key(call.args[0])
            ):
                return False
            field = call
        case _:
            return False
    result = context.parents.get(field)
    match result:
        case ast.Call(args=[target, argument], keywords=[]) if (
            argument is field
            and facts.qualified(result.func, result) in {"typing.cast", "typing_extensions.cast"}
            and builtin_symbol(target, scalar, facts, result)
        ):
            field = result
            result = context.parents.get(field)
        case _:
            pass
    return isinstance(result, ast.Return) and result.value is field and opaque.reachable(result, owner)


def _literal_test_argument(
    owner: ast.FunctionDef | ast.AsyncFunctionDef, parameter: ast.arg, facts: MappingShapeFacts
) -> bool:
    for decorator in owner.decorator_list:
        match decorator:
            case ast.Call(args=[ast.Constant(value=name), ast.List(elts=cases) | ast.Tuple(elts=cases)]) if (
                name == parameter.arg
                and facts.qualified(decorator.func, decorator) == "pytest.mark.parametrize"
                and all(keyword.arg == "ids" for keyword in decorator.keywords)
                and _has_shared_test_field(cases)
            ):
                return True
            case _:
                continue
    return False


def _has_shared_test_field(cases: Sequence[ast.expr]) -> bool:
    keys = [_test_record_keys(case) for case in cases]
    if None in keys:
        return False
    nonempty = [record for record in keys if record]
    return bool(nonempty and nonempty[0].intersection(*nonempty[1:]))


def _test_record_keys(case: ast.expr) -> set[str] | None:
    if not isinstance(case, ast.Dict) or not all(
        isinstance(value, ast.Constant) and (value.value is None or isinstance(value.value, _SCALAR_TYPES))
        for value in case.values
    ):
        return None
    keys = {key.value for key in case.keys if isinstance(key, ast.Constant) and isinstance(key.value, str)}
    return keys if len(keys) == len(case.keys) else None


def _has_object(
    annotation: ast.expr,
    context: PythonFileContext,
    facts: MappingShapeFacts,
    *,
    at: ast.expr,
    depth: int = 0,
    aliases: dict[str, int] | None = None,
) -> bool:
    if depth >= _MAX_TYPE_DEPTH:
        return False
    node = context.annotation_semantics.parse(annotation)
    if node is None or (isinstance(node, ast.Name) and facts.shadowed(node.id, at)):
        return False
    if aliases is None:
        aliases = {}
    if isinstance(node, ast.Name) and node.id in context.annotation_semantics.aliases:
        value = facts.alias_value(node, at)
        if value is None or depth >= aliases.get(node.id, _MAX_TYPE_DEPTH):
            return False
        aliases[node.id] = depth
        return _has_object(value, context, facts, at=value, depth=depth + 1, aliases=aliases)
    members = _type_arguments(node, facts, at)
    if members is None:
        return _opaque(node, facts, at)
    return any(_has_object(member, context, facts, at=at, depth=depth + 1, aliases=aliases) for member in members)


def _type_arguments(node: ast.expr, facts: MappingShapeFacts, at: ast.expr) -> list[ast.expr] | None:
    match node:
        case ast.Subscript():
            wrapper = facts.qualified(node.value, at)
            if wrapper in {"typing.Literal", "typing_extensions.Literal"}:
                return []
            members = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
            if wrapper in {"typing.Annotated", "typing_extensions.Annotated"}:
                return members[:1]
            if len(members) == 1 and (
                builtin_symbol(node.value, "type", facts, at)
                or (isinstance(node.value, ast.Name) and wrapper == "builtins.type")
                or wrapper in {"typing.Type", "typing_extensions.Type"}
            ):
                argument = facts.resolve_annotation(members[0], at=at)
                if argument is not None and _opaque(argument.expression, facts, argument.at):
                    return []
            return members
        case ast.BinOp(op=ast.BitOr()):
            return [node.left, node.right]
        case ast.List() | ast.Tuple():
            return node.elts
        case _:
            return None


def _opaque(node: ast.expr, facts: MappingShapeFacts, at: ast.AST) -> bool:
    return builtin_object(node, facts, at)


def _framework(function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext) -> bool:
    owner = context.parents.get(function)
    return isinstance(owner, ast.ClassDef) and (
        function.name in _FRAMEWORK_METHODS
        or (
            bool(owner.bases)
            and any(
                context.imports.resolves(node, sources=_TYPING, symbol="override") for node in function.decorator_list
            )
        )
    )


def _refinement_boundary(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    annotation: ast.expr,
    context: PythonFileContext,
    facts: MappingShapeFacts,
) -> bool:
    guard = context.annotation_semantics.parse(function.returns)
    if not isinstance(guard, ast.Subscript) or (
        function.returns is None or facts.qualified(guard.value, function.returns) not in REFINEMENT_TYPES
    ):
        return False
    if annotation is function.returns:
        return True
    positional = (*function.args.posonlyargs, *function.args.args)
    bound = isinstance(context.parents.get(function), ast.ClassDef) and not any(
        facts.builtin(decorator, "staticmethod", decorator) for decorator in function.decorator_list
    )
    index = int(bound)
    if len(positional) <= index:
        return False
    if annotation is positional[index].annotation:
        parsed = context.annotation_semantics.parse(annotation)
        return parsed is not None and _opaque(parsed, facts, annotation)
    return False


def _module_getattr_result(
    function: ast.FunctionDef | ast.AsyncFunctionDef, annotation: ast.expr, context: PythonFileContext
) -> bool:
    return (
        annotation is function.returns
        and context.parents.get(function) is context.tree
        and isinstance(function, ast.FunctionDef)
        and function.name == "__getattr__"
        and len((*function.args.posonlyargs, *function.args.args)) == 1
        and not function.args.kwonlyargs
        and function.args.vararg is None
        and function.args.kwarg is None
        and not function.decorator_list
    )
