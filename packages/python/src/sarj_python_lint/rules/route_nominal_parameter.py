import ast
from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, NamedTuple, final, override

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
from sarj_python_lint.rules._closed_helpers import direct_call
from sarj_python_lint.rules._constant_uses import is_used_elsewhere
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
    from collections.abc import Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import SourceUnit
    from sarj_python_lint.rules.no_nominal_rebrand import _Brand  # pyright: ignore[reportPrivateUsage] -- the resolver returns the shared brand.

    type _Function = ast.FunctionDef | ast.AsyncFunctionDef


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
_REPEATED: Final = """\
from typing import Annotated, NewType
from uuid import UUID

from fastapi import APIRouter, Path

ShipmentId = NewType("ShipmentId", str)

router = APIRouter()


def load(shipment_id: ShipmentId) -> None: ...


def cancel(shipment_id: ShipmentId) -> None: ...


@router.get("/shipments/{shipment_id}")
async def show_shipment(shipment_id: Annotated[UUID, Path()]) -> None:
    load(ShipmentId(str(shipment_id)))


@router.post("/shipments/{shipment_id}/cancel")
async def cancel_shipment(shipment_id: Annotated[UUID, Path()]) -> None:
    cancel(ShipmentId(str(shipment_id)))
"""
_REPEATED_FIXED: Final = """\
from typing import Annotated, NewType
from uuid import UUID

from fastapi import APIRouter, Path
from pydantic import AfterValidator, WithJsonSchema

ShipmentId = NewType("ShipmentId", str)


def canonical_uuid(value: str) -> str:
    return str(UUID(value))


ValidatedShipmentId = Annotated[
    ShipmentId, AfterValidator(canonical_uuid), WithJsonSchema({"type": "string", "format": "uuid"})
]

router = APIRouter()


def load(shipment_id: ShipmentId) -> None: ...


def cancel(shipment_id: ShipmentId) -> None: ...


@router.get("/shipments/{shipment_id}")
async def show_shipment(shipment_id: Annotated[ValidatedShipmentId, Path()]) -> None:
    load(shipment_id)


@router.post("/shipments/{shipment_id}/cancel")
async def cancel_shipment(shipment_id: Annotated[ValidatedShipmentId, Path()]) -> None:
    cancel(shipment_id)
"""
_HELPER: Final = """\
from typing import Annotated, NewType
from uuid import UUID

from fastapi import APIRouter, Path

ShipmentId = NewType("ShipmentId", str)

router = APIRouter()


def find(shipment_id: ShipmentId) -> None: ...


def readable(shipment_id: UUID) -> None:
    return find(ShipmentId(str(shipment_id)))


@router.get("/shipments/{shipment_id}")
async def show_shipment(shipment_id: Annotated[UUID, Path()]) -> None:
    readable(shipment_id)


@router.post("/shipments/{shipment_id}/cancel")
async def cancel_shipment(shipment_id: Annotated[UUID, Path()]) -> None:
    readable(shipment_id)
"""
_MAX_ALIAS_DEPTH: Final = 4
_FUNCTIONS: Final = (ast.FunctionDef, ast.AsyncFunctionDef)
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
class _Wrap:
    call: ast.Call
    brand: _Brand
    rendered: bool
    helper: str | None = None


@dataclass(frozen=True, slots=True)
class _Wrapped:
    function: ast.FunctionDef | ast.AsyncFunctionDef
    parameter: ast.arg
    carrier: _Carrier
    brand: _Brand
    wraps: tuple[ast.Call, ...]
    rendered: bool
    helper: str | None


class _Callee(NamedTuple):
    function: _Function
    receivers: int


class _Handover(NamedTuple):
    call: ast.Call
    helper: _Function
    parameter: str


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
            "`Annotated[...]` (for example `Annotated[ShipmentId, AfterValidator(...), Path()]`), and drop the wraps. "
            "When the routes render a `UUID` into a string ID, declare one shared type whose validator still parses the "
            "UUID and returns `str(UUID(value))`; add `WithJsonSchema` if clients rely on the `uuid` format."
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
                "Warns on a `UUID` parameter whose every read is `ShipmentId(str(shipment_id))`, when two or more route "
                "parameters in the module render into the same `NewType` over `str`. A single conversion is not reported. "
                "This shape has no fix, because the shared type needs a validator."
            ),
            (
                "A read may also hand the `UUID` to a function of the same module, a nested function or a method of the "
                "same class whose every read of it is that conversion. A helper from another module, a decorated one "
                "and one that also uses the `UUID` itself are not followed."
            ),
            (
                "The fix needs the carrier written in the signature, no default value, only route decorators, a handler "
                "no file uses in another way, and a NewType and `UUID` bound at module level above the handler. A dotted NewType is reported only. "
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
            "repeated-uuid-rendering": RuleExample(
                title="Two routes render a UUID parameter into the same string ID",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _REPEATED},
                focus_path=_PATH,
                expected_count=2,
                public=True,
                scenario="uuid-rendering",
            ),
            "repeated-rendering-in-helper": RuleExample(
                title="Two routes pass a UUID parameter to a helper that renders it into a string ID",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _HELPER},
                focus_path=_PATH,
                expected_count=2,
                public=False,
                scenario="uuid-rendering",
            ),
            "shared-validated-id": RuleExample(
                title="The routes share one ID type that checks the UUID",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _REPEATED_FIXED},
                focus_path=_PATH,
                expected_count=0,
                public=True,
                scenario="uuid-rendering",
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
            _diagnostic(context, bindings, item)
            for item in _reportable(found)
            if not context.suppressions.is_suppressed(item.parameter.lineno, self.code)
        ]


def _diagnostic(context: PythonFileContext, bindings: _NominalBindings, item: _Wrapped) -> Diagnostic:
    return Diagnostic(
        context.path,
        item.parameter.lineno,
        item.parameter.col_offset + 1,
        PreferNominalRouteParameter.code,
        _message(item),
        severity=Severity.WARNING if item.rendered else Severity.ERROR,
        fixes=() if item.rendered else _fixes(context, bindings, item),
    )


def _reportable(found: Sequence[_Wrapped]) -> list[_Wrapped]:
    rendered = Counter(item.brand.declaration for item in found if item.rendered)
    return [item for item in found if not item.rendered or rendered[item.brand.declaration] > 1]


def _message(item: _Wrapped) -> str:
    nominal = item.brand.declaration.id
    if item.helper is not None:
        return (
            f"Route parameter `{item.parameter.arg}` is a `UUID` that `{item.helper}` only uses as `{nominal}(str(...))`, "
            f"and another route parameter here repeats that; share one `Annotated[{nominal}, AfterValidator(...)]` that "
            f"still checks the UUID, and drop the conversion behind `{item.helper}`."
        )
    if item.rendered:
        return (
            f"Route parameter `{item.parameter.arg}` is a `UUID` that is only used as `{nominal}(str(...))`, and another "
            f"route parameter here repeats that; share one `Annotated[{nominal}, AfterValidator(...)]` that still "
            "checks the UUID, and use the parameter unchanged."
        )
    return (
        f"Route parameter `{item.parameter.arg}` is declared `{item.carrier.name.rpartition('.')[2]}` but every use wraps it in "
        f"`{nominal}`; declare it `{nominal}` (keep validators in "
        "`Annotated`) and use it unchanged."
    )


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
    wraps = _agreeing_wraps(context, bindings, carrier, parameter.arg, (function,))
    if not wraps:
        return None
    calls = tuple(wrap.call for wrap in wraps)
    helper = next((wrap.helper for wrap in wraps if wrap.helper is not None), None)
    return _Wrapped(function, parameter, carrier, wraps[0].brand, calls, wraps[0].rendered, helper)


def _agreeing_wraps(
    context: PythonFileContext,
    bindings: _NominalBindings,
    carrier: _Carrier,
    name: str,
    followed: tuple[_Function, ...],
) -> list[_Wrap]:
    wraps: list[_Wrap] = []
    for use in _reads(followed[-1], name):
        wrap = _wrap(context, bindings, carrier, use) or _helper_wrap(context, bindings, carrier, use, followed)
        if wrap is None or (wraps and wrap.brand.declaration is not wraps[0].brand.declaration):
            return []
        wraps.append(wrap)
    return wraps


def _helper_wrap(
    context: PythonFileContext,
    bindings: _NominalBindings,
    carrier: _Carrier,
    use: ast.Name,
    followed: tuple[_Function, ...],
) -> _Wrap | None:
    if (
        carrier.name != "uuid.UUID"
        or (handover := _handover(context, bindings, use)) is None
        or handover.helper in followed
    ):
        return None
    wraps = _agreeing_wraps(context, bindings, carrier, handover.parameter, (*followed, handover.helper))
    if not wraps or not all(wrap.rendered for wrap in wraps):
        return None
    return _Wrap(handover.call, wraps[0].brand, rendered=True, helper=handover.helper.name)


def _handover(context: PythonFileContext, bindings: _NominalBindings, use: ast.Name) -> _Handover | None:
    parent = context.parents.get(use)
    call = context.parents.get(parent) if isinstance(parent, ast.keyword) else parent
    if (
        not isinstance(call, ast.Call)
        or not isinstance(call.func, ast.Name | ast.Attribute)
        or direct_call(call.func, context) is None
        or (callee := _local_function(context, bindings, call.func)) is None
        or not all(map(_route_decorator, callee.function.decorator_list))
    ):
        return None
    helper = callee.function
    positional = [*helper.args.posonlyargs, *helper.args.args][callee.receivers :]
    slots = [
        *(slot for slot, value in zip(positional, call.args, strict=False) if value is use),
        *(
            slot
            for slot in (*helper.args.args, *helper.args.kwonlyargs)
            if isinstance(parent, ast.keyword) and slot.arg == parent.arg
        ),
    ]
    return _Handover(call, helper, slots[0].arg) if len(slots) == 1 else None


def _local_function(
    context: PythonFileContext, bindings: _NominalBindings, callee: ast.Name | ast.Attribute
) -> _Callee | None:
    provenance = bindings.origins.provenance
    match callee:
        case ast.Name(id=name):
            function = provenance.runtime_binding(name, callee)
            return _Callee(function, 0) if isinstance(function, _FUNCTIONS) else None
        case ast.Attribute(value=ast.Name(id=receiver) as owner, attr=name):
            instance = provenance.runtime_binding(receiver, owner)
        case _:
            return None
    arguments = context.parents.get(instance) if isinstance(instance, ast.arg) else None
    method = context.parents.get(arguments) if isinstance(arguments, ast.arguments) else None
    declaring = context.parents.get(method) if isinstance(method, _FUNCTIONS) else None
    if (
        not isinstance(arguments, ast.arguments)
        or not isinstance(declaring, ast.ClassDef)
        or [*arguments.posonlyargs, *arguments.args][:1] != [instance]
    ):
        return None
    match provenance.bindings.get(declaring, {}).get(name):
        case [ast.FunctionDef() | ast.AsyncFunctionDef() as function]:
            return _Callee(function, 1)
        case _:
            return None


def _wrap(context: PythonFileContext, bindings: _NominalBindings, carrier: _Carrier, use: ast.Name) -> _Wrap | None:
    rendering = _rendering(context, bindings, use) if carrier.name == "uuid.UUID" else None
    wrapped = use if rendering is None else rendering
    match context.parents.get(wrapped):
        case ast.Call(func=constructor, args=[argument], keywords=[]) as call if argument is wrapped:
            brand = bindings.brand(constructor, constructor, runtime=True)
        case _:
            return None
    if brand is None or brand.carrier != (carrier.name if rendering is None else "builtins.str"):
        return None
    return _Wrap(call, brand, rendering is not None)


def _rendering(context: PythonFileContext, bindings: _NominalBindings, use: ast.Name) -> ast.Call | None:
    match context.parents.get(use):
        case ast.Call(func=ast.Name(id="str") as renderer, args=[argument], keywords=[]) as call if (
            argument is use and bindings.origins.builtin(renderer, "str", renderer)
        ):
            return call
        case _:
            return None


def _fixes(context: PythonFileContext, bindings: _NominalBindings, item: _Wrapped) -> tuple[Fix, ...]:
    if (
        _has_default(item.function.args, item.parameter)
        or _used_elsewhere(context, item.function)
        or not _names_resolve(context, bindings, item)
        or (declaration := _declaration_edit(context, item)) is None
        or is_used_elsewhere(item.function.name, context)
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
