import ast
from collections import defaultdict
from dataclasses import dataclass
import re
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
    _Argument,  # pyright: ignore[reportPrivateUsage] -- same resolved argument record.
    _ArgumentResolver,  # pyright: ignore[reportPrivateUsage] -- reuse the first-party call slot resolver.
    _Owner,  # pyright: ignore[reportPrivateUsage] -- same slot owner record.
    _signature_slots,  # pyright: ignore[reportPrivateUsage] -- same argument-to-parameter matching.
    _Slot,  # pyright: ignore[reportPrivateUsage] -- same slot record.
)
from sarj_python_lint.rules.no_nominal_rebrand import (
    _NominalBindings,  # pyright: ignore[reportPrivateUsage] -- reuse the scoped NewType resolver.
)
from sarj_python_lint.rules.no_optional_nominal_rewrap import (
    _MAX_DEPTH,  # pyright: ignore[reportPrivateUsage] -- same resolution depth as the shared resolver.
    _AnnotatedSources,  # pyright: ignore[reportPrivateUsage] -- reuse the first-party value resolver.
)


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules.no_nominal_rebrand import _Brand  # pyright: ignore[reportPrivateUsage] -- the value resolver returns the shared brand.


_ID_SLOT: Final = re.compile(r"(^|_)id$")
_PATH: Final = "app/shipments.py"
_BAD: Final = """\
from typing import NewType

from pydantic import BaseModel

CarrierId = NewType("CarrierId", str)


class Shipment(BaseModel):
    carrier_id: CarrierId | None = None


class Label(BaseModel):
    carrier_id: str


def book(carrier_id: str) -> None: ...


class Dispatcher:
    def send(self, shipment: Shipment) -> Label | None:
        if shipment.carrier_id is not None:
            self._check(shipment.carrier_id)
            book(shipment.carrier_id)
            return Label(carrier_id=shipment.carrier_id)
        return None

    @staticmethod
    def _check(carrier_id: str) -> None: ...
"""
_GOOD: Final = (
    _BAD.replace("carrier_id: str", "carrier_id: CarrierId")
    .replace("def book(carrier_id: str)", "def book(carrier_id: CarrierId)")
    .replace("_check(carrier_id: str)", "_check(carrier_id: CarrierId)")
)


@dataclass(frozen=True, slots=True)
class _Carrier:
    qualified: str
    optional: bool


@dataclass(frozen=True, slots=True)
class _Erased:
    brand: _Brand | None
    carrier: str

    @property
    def key(self) -> str | None:
        if self.brand is None:
            return None
        declaration = self.brand.declaration
        return f"{declaration.id}:{declaration.lineno}:{declaration.col_offset}"


@dataclass(frozen=True, slots=True)
class _Received:
    argument: ast.expr
    slot: _Slot
    erased: _Erased


@dataclass(frozen=True, slots=True)
class _Method:
    function: ast.FunctionDef | ast.AsyncFunctionDef
    skip: int


@dataclass(frozen=True, slots=True)
class _Found:
    brand: _Brand | None
    optional: bool


class _ValueSources(_AnnotatedSources):
    def value_brand(self, value: ast.expr) -> _Found | None:
        source = self._value(value, _MAX_DEPTH)
        contract = self._contract(source.reference, _MAX_DEPTH) if source is not None else None
        if contract is None or (bindings := self._bindings(contract.reference.owner)) is None:
            return None
        _, member, at = contract.reference
        return _Found(bindings.brand(member, at or member), contract.optional)


@final
class NoErasedNominalArgument(ProjectRule):
    id = "no-erased-nominal-argument"
    code = "SARJ789"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Type an `id` parameter or field with the NewType ID its callers pass instead of the bare carrier.",
        rationale=(
            "A NewType ID is a subtype of its carrier, so `check(shipment.carrier_id)` type-checks even when "
            "`check` declares `carrier_id: str`. The receiver silently forgets which ID it holds: any other string "
            "fits the slot, and its own readers must re-wrap the value. Name-based checks miss these slots when the "
            "parameter name does not match the type or several ID types share the name."
        ),
        remediation=(
            "Annotate the parameter or field with the NewType (or `NewType | None`) the caller passes. Values from "
            "an external API that fill the same slot are wrapped once where they enter."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks the callables SARJ776 resolves (dataclass, Pydantic model, NamedTuple or TypedDict keyword "
                "arguments, a class with an undecorated `__init__`, an undecorated module-level function) plus "
                "`self.method(...)` / `cls.method(...)` calls of a method defined in the enclosing class body."
            ),
            (
                "The receiving slot must be named `id` or `*_id` and annotated exactly with the NewType's carrier "
                "(`str`, `int`, `uuid.UUID`) or that carrier `| None`."
            ),
            (
                "The argument is passed unchanged (a name, attribute or call result) and resolves through "
                "parameters, locals and first-party fields to a `NewType` over that carrier. An optional value must "
                "go to an optional slot or sit in the body of an `if x` / `if x is not None` test. `str(x)` is left "
                "to SARJ775. Tests and generated files are skipped."
            ),
        ),
        examples={
            "erased-carrier-id": RuleExample(
                title="A carrier ID is passed to `str` slots unchanged",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BAD},
                focus_path=_PATH,
                expected_count=3,
                public=True,
            ),
            "typed-carrier-id": RuleExample(
                title="The receivers declare the NewType",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _GOOD},
                focus_path=_PATH,
                expected_count=0,
                public=True,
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
        sources = _ValueSources(context, _NominalBindings(context, tree))
        findings: list[Diagnostic] = []
        for values in _received(context, sources).values():
            if len({item.erased.key for item in values}) != 1 or values[0].erased.key is None:
                continue
            findings.extend(
                self._diagnostic(context, item)
                for item in values
                if not context.suppressions.is_suppressed(item.argument.lineno, self.code)
            )
        return findings

    def _diagnostic(self, context: PythonFileContext, item: _Received) -> Diagnostic:
        erased = item.erased
        nominal = erased.brand.declaration.id if erased.brand is not None else erased.carrier
        return Diagnostic(
            path=context.path,
            line=item.argument.lineno,
            col=item.argument.col_offset + 1,
            code=self.code,
            severity=Severity.WARNING,
            message=(
                f"`{item.slot.owner}` parameter `{item.slot.name}` is `{erased.carrier}` but receives `{nominal}` "
                f"here; annotate it `{nominal}` so the ID type survives."
            ),
        )


def _received(context: PythonFileContext, sources: _ValueSources) -> dict[int, list[_Received]]:
    resolver = _ArgumentResolver(context)
    received: defaultdict[int, list[_Received]] = defaultdict(list)
    for call in context.nodes(ast.Call):
        for found in _slots(call, resolver):
            argument, slot = found.value, found.slot
            if not _ID_SLOT.search(slot.name) or slot.facts.context.generated:
                continue
            if (erased := _erased(argument, slot, sources, resolver)) is not None:
                received[id(slot.annotation)].append(_Received(argument, slot, erased))
    return received


def _slots(call: ast.Call, resolver: _ArgumentResolver) -> Iterator[_Argument]:
    if (method := _own_method(call, resolver)) is None:
        yield from resolver.slots(call)
        return
    function = method.function
    arguments = function.args
    positional = [*arguments.posonlyargs, *arguments.args][method.skip :]
    yield from _signature_slots(call, positional, arguments.kwonlyargs, _Owner(function.name, resolver.local, function))


def _own_method(call: ast.Call, resolver: _ArgumentResolver) -> _Method | None:
    match call:
        case ast.Call(func=ast.Attribute(value=ast.Name(id=receiver) as name, attr=method)):
            pass
        case _:
            return None
    if any(isinstance(argument, ast.Starred) for argument in call.args):
        return None
    owner = _receiver_class(resolver.local.provenance.runtime_binding(receiver, name), resolver)
    if owner is None:
        return None
    found = [
        statement
        for statement in owner.body
        if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef) and statement.name == method
    ]
    if len(found) != 1:
        return None
    function = found[0]
    match function.decorator_list:
        case []:
            return _Method(function, 1)
        case [ast.Name() as decorator] if resolver.local.builtin(decorator, "staticmethod", decorator):
            return _Method(function, 0)
        case [ast.Name() as decorator] if resolver.local.builtin(decorator, "classmethod", decorator):
            return _Method(function, 1)
        case _:
            return None


def _receiver_class(binding: ast.AST | None, resolver: _ArgumentResolver) -> ast.ClassDef | None:
    if not isinstance(binding, ast.arg):
        return None
    parents = resolver.local.context.parents
    arguments = parents.get(binding)
    caller = parents.get(arguments) if arguments is not None else None
    owner = parents.get(caller) if caller is not None else None
    match caller:
        case (
            ast.FunctionDef(args=ast.arguments(args=[first, *_]))
            | ast.AsyncFunctionDef(args=ast.arguments(args=[first, *_]))
        ) if first is binding and isinstance(owner, ast.ClassDef):
            return owner
        case _:
            return None


def _erased(argument: ast.expr, slot: _Slot, sources: _ValueSources, resolver: _ArgumentResolver) -> _Erased | None:
    carrier = _slot_carrier(slot)
    if (
        carrier is None
        or not isinstance(argument, ast.Name | ast.Attribute | ast.Call | ast.Await)
        or _is_conversion(argument, resolver)
        or (found := sources.value_brand(argument)) is None
    ):
        return None
    brand = found.brand
    if brand is None:
        return _Erased(None, carrier.qualified)
    if carrier.qualified != brand.carrier or (
        found.optional and not carrier.optional and not _guarded(argument, resolver)
    ):
        return None
    return _Erased(brand, carrier.qualified.rpartition(".")[2])


def _is_conversion(argument: ast.expr, resolver: _ArgumentResolver) -> bool:
    match argument:
        case ast.Call(func=ast.Name() as function):
            return any(resolver.local.builtin(function, name, argument) for name in ("str", "int"))
        case _:
            return False


def _slot_carrier(slot: _Slot) -> _Carrier | None:
    members = slot.facts.context.annotation_semantics.transparent_members(slot.annotation)
    present = [member for member in members if not (isinstance(member, ast.Constant) and member.value is None)]
    if len(present) != 1:
        return None
    member = present[0]
    optional = len(present) != len(members)
    if (
        isinstance(member, ast.Name)
        and member.id in {"str", "int"}
        and slot.facts.builtin(member, member.id, slot.annotation)
    ):
        return _Carrier(f"builtins.{member.id}", optional)
    qualified = slot.facts.qualified(member, slot.annotation)
    return _Carrier(qualified, optional) if qualified == "uuid.UUID" else None


def _guarded(node: ast.expr, resolver: _ArgumentResolver) -> bool:
    parents = resolver.local.context.parents
    current: ast.AST = node
    while (parent := parents.get(current)) is not None:
        match parent:
            case ast.If(test=test, body=body) if current in body and _asserts_present(test, node):
                return True
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.Lambda() | ast.ClassDef():
                return False
            case _:
                current = parent
    return False


def _asserts_present(test: ast.expr, value: ast.expr) -> bool:
    match test:
        case ast.BoolOp(op=ast.And(), values=values):
            return any(_asserts_present(item, value) for item in values)
        case ast.Compare(left=left, ops=[ast.IsNot()], comparators=[ast.Constant(value=None)]):
            return ast.compare(left, value)
        case _:
            return ast.compare(test, value)
