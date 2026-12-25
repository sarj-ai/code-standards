import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Fix,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
    TextEdit,
)
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import root_name
from sarj_python_lint.rules._declared_contracts import DeclaredContracts
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules.no_nominal_rebrand import (
    _NominalBindings,  # pyright: ignore[reportPrivateUsage] -- reuse the scoped NewType resolver.
    _unwrap_fix,  # pyright: ignore[reportPrivateUsage] -- the same edit removes a NewType wrap.
)
from sarj_python_lint.rules.prefer_aware_datetime_input import (
    _client_parameters,  # pyright: ignore[reportPrivateUsage] -- same client-supplied route parameters.
    _route_decorator,  # pyright: ignore[reportPrivateUsage] -- same FastAPI route decorator test.
)


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import SourceUnit
    from sarj_python_lint.rules.no_nominal_rebrand import _Brand  # pyright: ignore[reportPrivateUsage] -- the resolver returns the shared brand.


_PATH: Final = "app/shipments.py"
_BAD: Final = """\
from typing import Annotated, NewType
from uuid import UUID

from fastapi import APIRouter, Path

ShipmentId = NewType("ShipmentId", str)
LabelId = NewType("LabelId", UUID)
ShipmentIdPath = Annotated[str, Path(description="Shipment id.")]

router = APIRouter()


def load(shipment_id: ShipmentId) -> None: ...


def cancel(shipment_id: ShipmentId) -> None: ...


def print_label(label_id: LabelId) -> None: ...


@router.post("/shipments/{shipment_id}/cancel")
async def cancel_shipment(shipment_id: ShipmentIdPath) -> None:
    load(ShipmentId(shipment_id))
    cancel(ShipmentId(shipment_id))


@router.post("/labels/{label_id}/print")
async def print_shipment_label(label_id: Annotated[UUID, Path()]) -> None:
    print_label(LabelId(label_id))
"""
_GOOD: Final = (
    _BAD.replace(
        'Annotated[str, Path(description="Shipment id.")]', 'Annotated[ShipmentId, Path(description="Shipment id.")]'
    )
    .replace("ShipmentId(shipment_id)", "shipment_id")
    .replace("label_id: Annotated[UUID, Path()]", "label_id: Annotated[LabelId, Path()]")
    .replace("LabelId(label_id)", "label_id")
)
_NEGATIVES: Final = """\
from typing import NewType

from fastapi import APIRouter

ShipmentId = NewType("ShipmentId", str)
CarrierId = NewType("CarrierId", str)

router = APIRouter()


def load(shipment_id: ShipmentId) -> None: ...


def track(carrier_id: CarrierId) -> None: ...


@router.get("/shipments/{shipment_id}")
async def show(shipment_id: str) -> str:
    load(ShipmentId(shipment_id))
    return shipment_id


@router.get("/lookup/{key}")
async def lookup(key: str) -> None:
    load(ShipmentId(key))
    track(CarrierId(key))


def helper(shipment_id: str) -> None:
    load(ShipmentId(shipment_id))
"""
_DIRECT: Final = """\
from typing import Annotated, NewType

from fastapi import APIRouter, Path

ShipmentId = NewType("ShipmentId", int)

router = APIRouter()


def load(shipment_id: ShipmentId) -> None: ...


@router.get("/shipments/{shipment_id}")
async def show_shipment(shipment_id: Annotated[int, Path(ge=1)]) -> None:
    load(ShipmentId(shipment_id))
"""
_DIRECT_FIXED: Final = _DIRECT.replace("Annotated[int,", "Annotated[ShipmentId,").replace(
    "ShipmentId(shipment_id)", "shipment_id"
)
_MAX_ALIAS_DEPTH: Final = 4
_BUILTIN_CARRIERS: Final = frozenset({"str", "int"})
_BUILTINS: Final = frozenset({"builtins"})
_UUID: Final = frozenset({"uuid"})
_FASTAPI: Final = frozenset({"fastapi", "fastapi.param_functions", "fastapi.params"})
_INJECTORS: Final = frozenset({"Depends", "Security"})


@dataclass(frozen=True, slots=True)
class _Carrier:
    name: str
    node: ast.expr


@dataclass(frozen=True, slots=True)
class _Wrapped:
    function: ast.FunctionDef | ast.AsyncFunctionDef
    parameter: ast.arg
    carrier: _Carrier
    brand: _Brand
    wraps: tuple[ast.Call, ...]


@final
class PreferNominalRouteParameter(ProjectRule):
    id = "prefer-nominal-route-parameter"
    code = "SARJ743"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Declare a route parameter with the NewType ID its handler wraps it in instead of the bare carrier.",
        rationale=(
            "FastAPI validates a path or query parameter against its declared type and hands the handler that "
            "type. When the handler only ever uses `ShipmentId(shipment_id)`, the declaration says `str` while "
            "the route really accepts a shipment ID: every use must remember the wrap, a new use can pass the raw "
            "string to a different ID slot, and the OpenAPI-facing signature hides the domain. A NewType over the "
            "same carrier keeps the request schema unchanged."
        ),
        remediation=(
            "Annotate the parameter with the NewType, keeping any validators and `Path`/`Query` metadata in "
            "`Annotated[...]` (for example `Annotated[ShipmentId, AfterValidator(...), Path()]`), and drop the wraps."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            (
                "Checks functions decorated with `<router>.get/post/put/patch/delete/head/options/api_route` called "
                "with a path, and their parameters not injected with `Depends` or `Security`."
            ),
            (
                "The parameter annotation must resolve (through `Annotated` and first-party type aliases) to exactly "
                "`str`, `int` or `uuid.UUID`, without `None`."
            ),
            (
                "Every read of the parameter must be the only argument of a call to one first-party `NewType` over "
                "that carrier. A parameter that is reassigned, shadowed, used raw or wrapped in two NewTypes is "
                "skipped, as are helpers, tests and generated files."
            ),
            (
                "The fix needs the carrier written in the signature, no default value, only route decorators, a handler "
                "the file does not otherwise use, and a NewType and `UUID` bound at module level above the handler. A dotted NewType is reported only. "
                "A carrier behind a type alias is reported only, because the alias can have other users."
            ),
        ),
        examples={
            "wrapped-route-id": RuleExample(
                title="Route handlers wrap their raw ID parameters at every use",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BAD},
                focus_path=_PATH,
                expected_count=2,
                public=True,
            ),
            "directly-annotated-route-id": RuleExample(
                title="A route handler wraps a parameter annotated with the carrier",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _DIRECT},
                focus_path=_PATH,
                expected_count=1,
                public=True,
                fixed_files={_PATH: _DIRECT_FIXED},
                scenario="direct-annotation",
            ),
            "directly-annotated-nominal-id": RuleExample(
                title="The parameter annotation names the NewType",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _DIRECT_FIXED},
                focus_path=_PATH,
                expected_count=0,
                public=True,
                scenario="direct-annotation",
            ),
            "nominal-route-id": RuleExample(
                title="The route parameters declare the NewType",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _GOOD},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "raw-or-mixed-use": RuleExample(
                title="A raw use, two NewTypes or a helper function",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _NEGATIVES},
                focus_path=_PATH,
                expected_count=0,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            (tree := context.tree) is None
            or context.generated
            or context.has_wildcard_import
            or context.dynamic_namespace
            or is_test_path(context.path)
        ):
            return []
        routes = [
            function
            for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
            if any(_route_decorator(decorator) for decorator in function.decorator_list)
        ]
        if not routes:
            return []
        bindings = _NominalBindings(context, tree)
        if not bindings.might_call_constructor():
            return []
        contracts = DeclaredContracts(context)
        if contracts.unit is None:
            return []
        found = [
            wrapped
            for function in routes
            for parameter in _client_parameters(function.args, imports=context.imports)
            if (wrapped := _wrapped(context, contracts, bindings, function, parameter)) is not None
        ]
        return [
            Diagnostic(
                context.path,
                item.parameter.lineno,
                item.parameter.col_offset + 1,
                self.code,
                (
                    f"Route parameter `{item.parameter.arg}` is declared `{item.carrier.name.rpartition('.')[2]}` but every use wraps it in "
                    f"`{item.brand.declaration.id}`; declare it `{item.brand.declaration.id}` (keep validators in "
                    "`Annotated`) and use it unchanged."
                ),
                severity=Severity.ERROR,
                fixes=_fixes(context, bindings, item),
            )
            for item in found
            if not context.suppressions.is_suppressed(item.parameter.lineno, self.code)
        ]


def _wrapped(
    context: PythonFileContext,
    contracts: DeclaredContracts,
    bindings: _NominalBindings,
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    parameter: ast.arg,
) -> _Wrapped | None:
    unit = contracts.unit
    if parameter.annotation is None or unit is None:
        return None
    if (carrier := _carrier(contracts, parameter.annotation, unit, 0)) is None:
        return None
    brand: _Brand | None = None
    wraps: list[ast.Call] = []
    for use in _reads(function, parameter.arg):
        match context.parents.get(use):
            case ast.Call(func=constructor, args=[argument], keywords=[]) as wrap if argument is use:
                target = bindings.brand(constructor, constructor, runtime=True)
            case _:
                return None
        if (
            target is None
            or target.carrier != carrier.name
            or (brand is not None and brand.declaration is not target.declaration)
        ):
            return None
        brand = target
        wraps.append(wrap)
    return _Wrapped(function, parameter, carrier, brand, tuple(wraps)) if brand is not None else None


def _fixes(context: PythonFileContext, bindings: _NominalBindings, item: _Wrapped) -> tuple[Fix, ...]:
    if (
        _has_default(item.function.args, item.parameter)
        or _used_elsewhere(context, item.function)
        or not _names_resolve(context, bindings, item)
        or (declaration := _declaration_edit(context, item)) is None
    ):
        return ()
    edits = [declaration]
    for wrap in item.wraps:
        unwrapped = _unwrap_fix(context, wrap, wrap.args[0])
        if not unwrapped:
            return ()
        edits.extend(unwrapped[0].edits)
    return (
        Fix(
            f"Declare the parameter `{item.brand.declaration.id}`",
            AutofixPolicy.SAFE,
            python_source_hash(context.source),
            tuple(sorted(edits, key=lambda edit: (edit.start_line, edit.start_col))),
        ),
    )


def _declaration_edit(context: PythonFileContext, item: _Wrapped) -> TextEdit | None:
    annotation, carrier, constructor = item.parameter.annotation, item.carrier.node, item.wraps[0].func
    name = ast.get_source_segment(context.source, constructor)
    written = annotation is not None and any(part is carrier for part in walk_ast(annotation))
    multiline = constructor.lineno != constructor.end_lineno or carrier.lineno != carrier.end_lineno
    if name is None or carrier.end_col_offset is None or multiline or not written:
        return None
    return TextEdit(carrier.lineno, carrier.col_offset + 1, carrier.lineno, carrier.end_col_offset + 1, name)


def _has_default(arguments: ast.arguments, parameter: ast.arg) -> bool:
    if parameter in arguments.kwonlyargs:
        return arguments.kw_defaults[arguments.kwonlyargs.index(parameter)] is not None
    positional = [*arguments.posonlyargs, *arguments.args]
    return positional.index(parameter) >= len(positional) - len(arguments.defaults)


def _used_elsewhere(context: PythonFileContext, function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    inventory = context.binding_inventory
    return (
        not all(map(_route_decorator, function.decorator_list))
        or function.name in inventory.reads
        or function.name in inventory.external_bindings
        or (
            not isinstance(context.parents.get(function), ast.FunctionDef | ast.AsyncFunctionDef)
            and any(node.attr == function.name for node in context.nodes(ast.Attribute))
        )
    )


def _names_resolve(context: PythonFileContext, bindings: _NominalBindings, item: _Wrapped) -> bool:
    provenance = bindings.origins.provenance
    return (
        all(provenance.runtime_binding(item.parameter.arg, wrap.args[0]) is item.parameter for wrap in item.wraps)
        and _carrier_resolves(context, bindings, item)
        and _constructor_resolves(context, bindings, item)
    )


def _carrier_resolves(context: PythonFileContext, bindings: _NominalBindings, item: _Wrapped) -> bool:
    origins, carrier = bindings.origins, item.carrier.node
    root = root_name(carrier)
    if root is None or root in origins.provenance.external_bindings:
        return False
    if root in _BUILTIN_CARRIERS:
        return origins.builtin(carrier, root, carrier)
    return origins.qualified(carrier, carrier) == "uuid.UUID" and _bound_above(
        context, item.function, origins.binding(root, carrier)
    )


def _constructor_resolves(context: PythonFileContext, bindings: _NominalBindings, item: _Wrapped) -> bool:
    signature, constructor = item.carrier.node, item.wraps[0].func
    in_signature = bindings.brand(constructor, signature)
    in_body = bindings.brand(constructor, signature, runtime=True)
    return (
        isinstance(constructor, ast.Name)
        and in_signature is not None
        and in_body is not None
        and in_signature.declaration is in_body.declaration is item.brand.declaration
        and _bound_above(context, item.function, bindings.origins.provenance.runtime_binding(constructor.id, signature))
    )


def _bound_above(
    context: PythonFileContext, function: ast.FunctionDef | ast.AsyncFunctionDef, binding: ast.AST | None
) -> bool:
    statement = context.parents.get(binding) if binding is not None else None
    return (
        isinstance(statement, ast.stmt)
        and context.parents.get(statement) is context.tree
        and (statement.end_lineno or statement.lineno) < function.lineno
    )


def _reads(function: ast.FunctionDef | ast.AsyncFunctionDef, name: str) -> list[ast.Name]:
    reads: list[ast.Name] = []
    for statement in function.body:
        for node in walk_ast(statement):
            match node:
                case ast.Name(id=found, ctx=ast.Load()) if found == name:
                    reads.append(node)
                case ast.Name(id=found) | ast.arg(arg=found) if found == name:
                    return []
                case ast.Global(names=names) | ast.Nonlocal(names=names) if name in names:
                    return []
                case _:
                    pass
    return reads


def _carrier(contracts: DeclaredContracts, annotation: ast.expr, unit: SourceUnit, depth: int) -> _Carrier | None:
    if depth > _MAX_ALIAS_DEPTH:
        return None
    semantics = contracts.semantics_for(unit)
    metadata: list[ast.expr] = []
    members = semantics.transparent_members(annotation, annotated_metadata=metadata)
    if len(members) != 1 or any(
        isinstance(item, ast.Call) and semantics.imports.resolved_symbol(item.func, sources=_FASTAPI) in _INJECTORS
        for item in metadata
    ):
        return None
    member = members[0]
    if semantics.imports.resolves(member, sources=_UUID, symbol="UUID"):
        return _Carrier("uuid.UUID", member)
    for builtin_name in _BUILTIN_CARRIERS:
        if semantics.imports.resolves(member, sources=_BUILTINS, symbol=builtin_name):
            return _Carrier(f"builtins.{builtin_name}", member)
    if (
        isinstance(member, ast.Name)
        and member.id in _BUILTIN_CARRIERS
        and member.id not in semantics.aliases
        and semantics.imports.resolved_qualified_name(member) is None
    ):
        return _Carrier(f"builtins.{member.id}", member)
    if not isinstance(member, ast.Name | ast.Attribute):
        return None
    alias = contracts.alias_value(member, unit)
    return _carrier(contracts, alias.expression, alias.unit, depth + 1) if alias is not None else None
