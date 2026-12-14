import ast
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules.no_erased_enum_argument import (
    _ArgumentResolver,  # pyright: ignore[reportPrivateUsage] -- reuse the first-party resolver for annotation origins.
    _Slot,  # pyright: ignore[reportPrivateUsage] -- the return annotation is checked like an argument slot.
)
from sarj_python_lint.rules.no_erased_nominal_argument import (
    _guarded,  # pyright: ignore[reportPrivateUsage] -- same `if x` / `if x is not None` guard.
    _is_conversion,  # pyright: ignore[reportPrivateUsage] -- `str(x)` and `int(x)` are explicit conversions.
    _slot_carrier,  # pyright: ignore[reportPrivateUsage] -- same bare-carrier annotation test.
    _ValueSources,  # pyright: ignore[reportPrivateUsage] -- same NewType value resolver.
)
from sarj_python_lint.rules.no_nominal_rebrand import (
    _NominalBindings,  # pyright: ignore[reportPrivateUsage] -- reuse the scoped NewType resolver.
)


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules.no_erased_nominal_argument import (
        _Carrier,  # pyright: ignore[reportPrivateUsage] -- the shared bare-carrier record.
    )
    from sarj_python_lint.rules.no_nominal_rebrand import _Brand  # pyright: ignore[reportPrivateUsage] -- the value resolver returns the shared brand.


type _Function = ast.FunctionDef | ast.AsyncFunctionDef

_PATH: Final = "app/shipments.py"
_BAD: Final = """\
from typing import NewType

from pydantic import BaseModel

CarrierId = NewType("CarrierId", str)


class Shipment(BaseModel):
    carrier_id: CarrierId | None = None


class Booking(BaseModel):
    shipment: Shipment

    def carrier(self) -> str | None:
        return self.shipment.carrier_id

    def required_carrier(self) -> str:
        if self.shipment.carrier_id is not None:
            return self.shipment.carrier_id
        raise LookupError
"""
_GOOD: Final = _BAD.replace("-> str | None:", "-> CarrierId | None:").replace("-> str:", "-> CarrierId:")
_NEGATIVE: Final = """\
from typing import NewType

CarrierId = NewType("CarrierId", str)


def label(carrier_id: CarrierId, fallback: str) -> str:
    if carrier_id:
        return carrier_id
    return fallback


def text(carrier_id: CarrierId) -> str:
    return str(carrier_id)
"""


@dataclass(frozen=True, slots=True)
class _Returned:
    value: ast.expr
    brand: _Brand


def _declaration_key(brand: _Brand) -> str:
    declaration = brand.declaration
    return f"{brand.declaration_path}:{declaration.id}:{declaration.lineno}:{declaration.col_offset}"


@dataclass(frozen=True, slots=True)
class _Resolvers:
    sources: _ValueSources
    bindings: _NominalBindings
    calls: _ArgumentResolver

    def brand(self, value: ast.expr, carrier: _Carrier) -> _Brand | None:
        if not isinstance(value, ast.IfExp):
            return self._direct_brand(value, carrier)
        required = replace(carrier, optional=False)
        pending: list[ast.expr] = [value]
        first: _Brand | None = None
        while pending:
            branch = pending.pop()
            if isinstance(branch, ast.IfExp):
                pending.extend((branch.orelse, branch.body))
                continue
            if (brand := self._direct_brand(branch, required)) is None:
                return None
            if first is None:
                first = brand
            elif _declaration_key(first) != _declaration_key(brand):
                return None
        return first

    def _direct_brand(self, value: ast.expr, carrier: _Carrier) -> _Brand | None:
        if not isinstance(value, ast.Name | ast.Attribute | ast.Call | ast.Await) or _is_conversion(value, self.calls):
            return None
        brand = _constructed(value, self.bindings)
        if brand is None and (found := self.sources.value_brand(value)) is not None:
            if found.optional and not carrier.optional and not _guarded(value, self.calls):
                return None
            brand = found.brand
        return brand if brand is not None and brand.carrier == carrier.qualified else None


@final
class NoErasedNominalReturn(ProjectRule):
    id = "no-erased-nominal-return"
    code = "SARJ790"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Annotate a function that returns a NewType ID with that ID instead of the bare carrier.",
        rationale=(
            "A NewType ID is a subtype of its carrier, so `def carrier(self) -> str: return shipment.carrier_id` "
            "type-checks. Every caller then receives a plain string: it can pass the value where another ID is "
            "expected, and must re-wrap it to call a typed API. Name-based checks only see functions named `*_id`."
        ),
        remediation=(
            "Annotate the return with the NewType (or `NewType | None`) the function returns. Keep the bare carrier "
            "only when some return path really produces an unbranded value, and convert explicitly with `str(x)` "
            "where the function's contract is display text."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "The return annotation must be exactly the NewType's carrier (`str`, `int`, `uuid.UUID`) or that "
                "carrier `| None`. Every `return` with a value in the function must resolve, through parameters, "
                "locals and first-party fields, to the same NewType (a bare `return None` is allowed with an "
                "optional annotation); one raw, unresolved or different-ID return keeps the function silent."
            ),
            "A conditional return expression qualifies when both alternatives prove the same present NewType.",
            (
                "An optional value returned under a non-optional annotation must sit in the body of an `if x` / "
                "`if x is not None` test. `str(x)` and `int(x)` returns are conversions and are not reported. "
                "Overrides of a method a base class declares, generators, tests and generated files are skipped."
            ),
        ),
        examples={
            "erased-carrier-return": RuleExample(
                title="Methods return a carrier ID as `str`",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BAD},
                focus_path=_PATH,
                expected_count=2,
                public=True,
            ),
            "typed-carrier-return": RuleExample(
                title="The return annotations declare the NewType",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _GOOD},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "mixed-or-converted-return": RuleExample(
                title="A raw fallback or an explicit conversion keeps the carrier",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _NEGATIVE},
                focus_path=_PATH,
                expected_count=0,
                public=False,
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
        bindings = _NominalBindings(context, tree)
        resolvers = _Resolvers(_ValueSources(context, bindings), bindings, _ArgumentResolver(context))
        findings: list[Diagnostic] = []
        for function in (*context.nodes(ast.FunctionDef), *context.nodes(ast.AsyncFunctionDef)):
            if (returns := function.returns) is None or _is_override(function, resolvers.calls):
                continue
            returned = _erased_returns(function, returns, resolvers)
            findings.extend(
                self._diagnostic(context, function, item)
                for item in returned
                if not context.suppressions.is_suppressed(item.value.lineno, self.code)
            )
        return findings

    def _diagnostic(self, context: PythonFileContext, function: _Function, item: _Returned) -> Diagnostic:
        nominal = item.brand.declaration.id
        return Diagnostic(
            path=context.path,
            line=item.value.lineno,
            col=item.value.col_offset + 1,
            code=self.code,
            severity=Severity.WARNING,
            message=(
                f"`{function.name}` returns `{nominal}` here but its return annotation erases it to the bare "
                f"carrier; annotate the return `{nominal}` so callers keep the ID type."
            ),
        )


def _erased_returns(function: _Function, returns: ast.expr, resolvers: _Resolvers) -> list[_Returned]:
    carrier = _slot_carrier(_Slot(function.name, "return", returns, resolvers.calls.local, function))
    if carrier is None:
        return []
    found: list[_Returned] = []
    for statement in _own_returns(function):
        value = statement.value
        if value is None or (isinstance(value, ast.Constant) and value.value is None):
            if not carrier.optional:
                return []
            continue
        if (brand := resolvers.brand(value, carrier)) is None:
            return []
        found.append(_Returned(value, brand))
    return found if len({_declaration_key(item.brand) for item in found}) == 1 else []


def _constructed(value: ast.expr, bindings: _NominalBindings) -> _Brand | None:
    match value:
        case ast.Call(func=constructor, args=[_], keywords=[]):
            return bindings.brand(constructor, constructor, runtime=True)
        case _:
            return None


def _own_returns(function: _Function) -> list[ast.Return]:
    returns: list[ast.Return] = []
    pending: list[ast.AST] = list(function.body)
    while pending:
        node = pending.pop()
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.Lambda() | ast.ClassDef():
                continue
            case ast.Yield() | ast.YieldFrom():
                return []
            case ast.Return():
                returns.append(node)
            case _:
                pass
        pending.extend(ast.iter_child_nodes(node))
    return returns


def _is_override(function: _Function, resolver: _ArgumentResolver) -> bool:
    owner = resolver.local.context.parents.get(function)
    if not isinstance(owner, ast.ClassDef):
        return False
    return bool(owner.bases) and any(
        isinstance(decorator, ast.Name | ast.Attribute) and ast.unparse(decorator).endswith("override")
        for decorator in function.decorator_list
    )
