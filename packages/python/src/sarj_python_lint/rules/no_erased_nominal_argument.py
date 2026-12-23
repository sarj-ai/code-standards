import ast
from collections import defaultdict
from dataclasses import dataclass
from itertools import chain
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
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._binding_inventory import enclosing_scope
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._project_index import ProjectIndexSet
from sarj_python_lint.rules._suite_flow import previous_statements
from sarj_python_lint.rules.no_erased_enum_argument import (
    _Argument,  # pyright: ignore[reportPrivateUsage] -- same resolved argument record.
    _ArgumentResolver,  # pyright: ignore[reportPrivateUsage] -- reuse the first-party call slot resolver.
    _Owner,  # pyright: ignore[reportPrivateUsage] -- same slot owner record.
    _ProjectCalls,  # pyright: ignore[reportPrivateUsage] -- same project call-site index as SARJ776.
    _receiver,  # pyright: ignore[reportPrivateUsage] -- same cross-module slot identity as SARJ776.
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
    from collections.abc import Iterable, Iterator, Mapping
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._enum_resolver import ResolvedClass
    from sarj_python_lint.rules._project_index import SourceUnit
    from sarj_python_lint.rules.no_erased_enum_argument import _Receiver  # pyright: ignore[reportPrivateUsage] -- the shared slot identity.
    from sarj_python_lint.rules.no_nominal_rebrand import _Brand  # pyright: ignore[reportPrivateUsage] -- the value resolver returns the shared brand.


_ID_SLOT: Final = re.compile(r"(^|_)id$")
_SAFE_METHOD_DECORATORS: Final = frozenset(
    {"typing.final", "typing.override", "typing_extensions.final", "typing_extensions.override"}
)
_PLAIN: Final = "plain"
_CONVERSION_DEPTH: Final = 2
_WORD: Final = re.compile(r"[A-Z]+(?![a-z])|[A-Z][a-z0-9]*|[a-z0-9]+")
_UUID_FACTORIES: Final = frozenset({"uuid.UUID", "uuid.uuid1", "uuid.uuid3", "uuid.uuid4", "uuid.uuid5", "uuid.uuid7"})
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
    def key(self) -> str:
        if self.brand is None:
            return _PLAIN
        declaration = self.brand.declaration
        return f"{self.brand.declaration_path.resolve()}:{declaration.lineno}:{declaration.col_offset}"


@dataclass(frozen=True, slots=True)
class _Received:
    argument: ast.expr
    slot: _Slot
    key: str
    erased: _Erased | None = None


@dataclass(frozen=True, slots=True)
class _Module:
    resolver: _ArgumentResolver
    sources: _ValueSources


_FULL_ASSIGN_SCAN_THRESHOLD: Final = 32


@final
class _Writers:
    def __init__(self, project: ProjectIndexSet) -> None:
        self.calls = _ProjectCalls(project)
        self._assigns: Mapping[str, tuple[SourceUnit, ...]] | None = None
        self._assigns_by_name: dict[str, tuple[SourceUnit, ...]] = {}
        self._modules: dict[Path, _Module | None] = {}

    def called(self, context: PythonFileContext, slot: _Slot, receiver: _Receiver) -> Iterator[_Received]:
        for site in self.calls.slot_sites(context, slot):
            if (module := self._module(site.resolver)) is None:
                continue
            for found in _slots(site.call, site.resolver):
                if _receiver(found.slot) == receiver and (item := _writer(module, found.value, found.slot)) is not None:
                    yield item

    def assigned(self, context: PythonFileContext, receiver: _Receiver) -> Iterator[_Received]:
        here = context.path.resolve()
        for unit in self._assigning_units(receiver.name):
            if unit.path.resolve() != here and (caller := self.calls.caller(unit, context)) is not None:
                module = self._module(caller.resolver)
                yield from _assigned(module, receiver) if module is not None else ()

    def _assigning_units(self, name: str) -> tuple[SourceUnit, ...]:
        if self._assigns is not None:
            return self._assigns.get(name, ())
        if (cached := self._assigns_by_name.get(name)) is not None:
            return cached
        if len(self._assigns_by_name) >= _FULL_ASSIGN_SCAN_THRESHOLD:
            self._assigns = _units_assigning(self.calls.project.source_units)
            return self._assigns.get(name, ())
        found = _units_assigning_name(self.calls.project.source_units, name)
        self._assigns_by_name[name] = found
        return found

    def _module(self, resolver: _ArgumentResolver) -> _Module | None:
        path = resolver.local.context.path
        if path not in self._modules:
            self._modules[path] = _module(resolver)
        return self._modules[path]


@dataclass(frozen=True, slots=True)
class _Method:
    function: ast.FunctionDef | ast.AsyncFunctionDef
    skip: int


@dataclass(frozen=True, slots=True)
class _Found:
    brand: _Brand | None
    optional: bool


class _ValueSources(_AnnotatedSources):
    def __init__(self, context: PythonFileContext, bindings: _NominalBindings) -> None:
        super().__init__(context, bindings)
        self.typed_list_rows = True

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
        default_level=Severity.ERROR,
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
                "`self.method(...)` / `cls.method(...)` calls of a method defined in the enclosing class body. "
                "Calls on a resolved first-party class also check a directly declared method decorated only "
                "with the builtin `classmethod`."
            ),
            (
                "The receiving slot must be named `id` or `*_id` and annotated exactly with the NewType's carrier "
                "(`str`, `int`, `uuid.UUID`) or that carrier `| None`."
            ),
            (
                "The argument is passed unchanged (a name, attribute or call result) and resolves through "
                "parameters, locals, first-party fields and `for` or comprehension targets over a `list[...]` of a "
                "first-party model to a `NewType` over that carrier. An optional value must go to an optional slot "
                "or have a recognized presence guard, such as `if x is not None`. An immediately preceding "
                "identity comparison with `None` in an `and` or `or` expression can also guard a name passed as "
                "the first argument of a bare-name call in a function body, including constructor calls. "
                "`str(x)` is left to SARJ775. Tests and generated files are skipped."
            ),
            (
                "A slot stays silent when another writer outside tests, a call anywhere in the project (also of a "
                "direct subclass of the declaring record) or an assignment to the field, passes a different "
                "NewType, also through `str(x)` or `UUID(x)`: a generic slot that callers feed several ID kinds "
                "cannot take any one of them. Raw values (literals, values "
                "typed with the bare carrier, conversions of raw values) silence it when they come from the same "
                "module, or when the slot's name does not name the NewType (`task_id` receiving `RunId`). A slot "
                "named for its NewType (`run_id` receiving `RunId`, or `id`) keeps firing: its raw writers wrap the "
                "value once where it enters. Writers whose value does not resolve are not counted."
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

    def __init__(self) -> None:
        self._writers: _Writers | None = None

    @override
    def prepare(self, indexes: ProjectIndexSet) -> None:
        super().prepare(indexes)
        self._writers = None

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
        local = _Module(_ArgumentResolver(context), _ValueSources(context, _NominalBindings(context, tree)))
        findings: list[Diagnostic] = []
        for values in _received(context, local).values():
            reported = [(item, erased) for item in values if (erased := item.erased) is not None]
            if (
                not reported
                or len({item.key for item in values}) != 1
                or self._fed_elsewhere(context, local, *reported[0])
            ):
                continue
            findings.extend(
                self._diagnostic(context, item, erased)
                for item, erased in reported
                if not context.suppressions.is_suppressed(item.argument.lineno, self.code)
            )
        return findings

    def _fed_elsewhere(self, context: PythonFileContext, local: _Module, item: _Received, erased: _Erased) -> bool:
        slot, receiver = item.slot, _receiver(item.slot)
        field = isinstance(slot.declaration, ast.ClassDef)
        if field and _differs(_assigned(local, receiver), item, tolerate_plain=False):
            return True
        project = self.project_indexes
        if project is None:
            return False
        if self._writers is None or self._writers.calls.project is not project:
            self._writers = _Writers(project)
        writers = self._writers
        values = chain(writers.called(context, slot, receiver), writers.assigned(context, receiver) if field else ())
        return _differs(values, item, tolerate_plain=_names(slot.name, erased))

    def _diagnostic(self, context: PythonFileContext, item: _Received, erased: _Erased) -> Diagnostic:
        nominal = erased.brand.declaration.id if erased.brand is not None else erased.carrier
        slot = _slot_carrier(item.slot)
        optional = " | None" if slot is not None and slot.optional else ""
        return Diagnostic(
            path=context.path,
            line=item.argument.lineno,
            col=item.argument.col_offset + 1,
            code=self.code,
            severity=Severity.ERROR,
            message=(
                f"`{item.slot.owner}` parameter `{item.slot.name}` is `{erased.carrier}{optional}` but "
                f"receives `{nominal}` here; annotate it `{nominal}{optional}` so the ID type survives."
            ),
        )


def _received(context: PythonFileContext, module: _Module) -> dict[int, list[_Received]]:
    received: defaultdict[int, list[_Received]] = defaultdict(list)
    for call in context.nodes(ast.Call):
        for found in _slots(call, module.resolver):
            argument, slot = found.value, found.slot
            if not _ID_SLOT.search(slot.name) or slot.facts.context.generated:
                continue
            if (item := _writer(module, argument, slot)) is not None:
                received[id(slot.annotation)].append(item)
    return received


def _units_assigning(units: Iterable[SourceUnit]) -> Mapping[str, tuple[SourceUnit, ...]]:
    found: dict[str, list[SourceUnit]] = {}
    for unit in units:
        if is_test_path(unit.path) or not ProjectIndexSet.unit_may_contain_all(unit, (".", "=")) or unit.tree is None:
            continue
        names = {
            node.attr
            for node in walk_ast(unit.tree)
            if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store)
        }
        for name in names:
            found.setdefault(name, []).append(unit)
    return {name: tuple(writers) for name, writers in found.items()}


def _units_assigning_name(units: Iterable[SourceUnit], target: str) -> tuple[SourceUnit, ...]:
    pattern = re.compile(rf"\.\s*{re.escape(target)}\b") if target.isascii() else None
    bytes_pattern = re.compile(rf"\.\s*{re.escape(target)}\b".encode("ascii")) if target.isascii() else None
    found: list[SourceUnit] = []
    tokens = (target, ".", "=")
    for unit in units:
        if is_test_path(unit.path) or not ProjectIndexSet.unit_may_contain_all(unit, tokens):
            continue
        matches_target = (
            bytes_pattern is None
            or pattern is None
            or ProjectIndexSet.unit_may_match_regex(unit, bytes_pattern, pattern)
        )
        if not matches_target or unit.tree is None:
            continue
        if any(
            isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store) and node.attr == target
            for node in walk_ast(unit.tree)
        ):
            found.append(unit)
    return tuple(found)


def _module(resolver: _ArgumentResolver) -> _Module | None:
    context = resolver.local.context
    tree = context.tree
    if tree is None or context.generated or context.has_wildcard_import or context.dynamic_namespace:
        return None
    return _Module(resolver, _ValueSources(context, _NominalBindings(context, tree)))


def _assigned(module: _Module, receiver: _Receiver) -> Iterator[_Received]:
    resolver = module.resolver
    for node in resolver.local.context.nodes(ast.Assign, ast.AnnAssign):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        for target in targets:
            if node.value is None or not isinstance(target, ast.Attribute) or target.attr != receiver.name:
                continue
            model = _target_class(resolver, target.value)
            slot = _field(resolver, model, receiver.name) if model is not None else None
            if (
                slot is not None
                and _receiver(slot) == receiver
                and (item := _writer(module, node.value, slot)) is not None
            ):
                yield item


def _target_class(resolver: _ArgumentResolver, target: ast.expr) -> ResolvedClass | None:
    if (model := resolver.value_type(target)) is not None or not isinstance(target, ast.Name):
        return model
    match resolver.local.provenance.runtime_binding(target.id, target):
        case ast.arg(annotation=ast.expr() as annotation):
            return resolver.reference(annotation, resolver.local, annotation)
        case _:
            return None


def _field(resolver: _ArgumentResolver, model: ResolvedClass, name: str) -> _Slot | None:
    return resolver._fields(model, 0).get(name)  # pyright: ignore[reportPrivateUsage] -- the record fields SARJ776 resolves.


def _writer(module: _Module, value: ast.expr, slot: _Slot) -> _Received | None:
    if (erased := _erased(value, slot, module.sources, module.resolver)) is not None:
        return _Received(value, slot, erased.key, erased if erased.brand is not None else None)
    key = _plain_key(value, module, 0)
    return None if key is None else _Received(value, slot, key)


def _plain_key(value: ast.expr, module: _Module, depth: int) -> str | None:
    match value:
        case ast.Constant(value=bool() | None):
            return None
        case ast.Constant(value=str() | int()) | ast.JoinedStr() | ast.BinOp():
            return _PLAIN
        case ast.Call(func=function, args=args, keywords=[]) if (
            _is_conversion(value, module.resolver)
            or module.resolver.local.qualified(function, value) in _UUID_FACTORIES
        ):
            return _PLAIN if len(args) != 1 else _converted_key(args[0], module, depth + 1)
        case _:
            return None


def _converted_key(value: ast.expr, module: _Module, depth: int) -> str | None:
    if depth > _CONVERSION_DEPTH:
        return None
    if isinstance(value, ast.Call) and (key := _plain_key(value, module, depth)) is not None:
        return key
    if not isinstance(value, ast.Name | ast.Attribute | ast.Call | ast.Await):
        return _plain_key(value, module, depth)
    if (found := module.sources.value_brand(value)) is None:
        return None
    return _PLAIN if found.brand is None else _Erased(found.brand, "").key


def _differs(values: Iterable[_Received], item: _Received, *, tolerate_plain: bool) -> bool:
    return any(value.key not in {item.key, _PLAIN if tolerate_plain else item.key} for value in values)


def _names(slot: str, erased: _Erased) -> bool:
    brand = erased.brand
    head = slot.removesuffix("id").rstrip("_").rpartition("_")[2]
    if brand is None or not head:
        return brand is not None
    words = [match.group().lower() for match in _WORD.finditer(brand.declaration.id.removesuffix("Id"))]
    return bool(words) and words[-1] == head


def _slots(call: ast.Call, resolver: _ArgumentResolver) -> Iterator[_Argument]:
    if (target := _class_method(call, resolver)) is not None:
        function, owner = target
        arguments = function.args
        positional = [*arguments.posonlyargs, *arguments.args][1:]
        yield from _signature_slots(call, positional, arguments.kwonlyargs, owner)
        return
    if (method := _own_method(call, resolver)) is None:
        yield from resolver.slots(call)
        return
    function = method.function
    arguments = function.args
    positional = [*arguments.posonlyargs, *arguments.args][method.skip :]
    yield from _signature_slots(call, positional, arguments.kwonlyargs, _Owner(function.name, resolver.local, function))


def _class_method(
    call: ast.Call, resolver: _ArgumentResolver
) -> tuple[ast.FunctionDef | ast.AsyncFunctionDef, _Owner] | None:
    match call.func:
        case ast.Attribute(value=receiver, attr=name):
            pass
        case _:
            return None
    model = resolver.runtime_reference(receiver, resolver.local, receiver)
    if (
        model is None
        or model.node.keywords
        or model.node.name in model.facts.provenance.mutated
        or any(
            model.facts.qualified(decorator, decorator) not in {"typing.final", "typing_extensions.final"}
            for decorator in model.node.decorator_list
        )
    ):
        return None
    match model.facts.provenance.bindings.get(model.node, {}).get(name):
        case [ast.FunctionDef() | ast.AsyncFunctionDef() as method] if (
            model.facts.context.parents.get(method) is model.node
        ):
            pass
        case _:
            return None
    match method.decorator_list:
        case [ast.Name() as decorator] if model.facts.builtin(decorator, "classmethod", decorator):
            return method, _Owner(name, model.facts, method)
        case _:
            return None


def _own_method(call: ast.Call, resolver: _ArgumentResolver) -> _Method | None:
    if any(isinstance(argument, ast.Starred) for argument in call.args):
        return None
    return _resolve_own_method(call.func, resolver)


def _resolve_own_method(callee: ast.expr, resolver: _ArgumentResolver) -> _Method | None:
    match callee:
        case ast.Attribute(value=ast.Name(id=receiver) as name, attr=method):
            pass
        case _:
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
    remaining = [
        decorator
        for decorator in function.decorator_list
        if resolver.local.qualified(decorator, decorator) not in _SAFE_METHOD_DECORATORS
    ]
    match remaining:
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
        case ast.FunctionDef(args=args) | ast.AsyncFunctionDef(args=args) if isinstance(owner, ast.ClassDef):
            positional = (*args.posonlyargs, *args.args)
            return owner if positional and positional[0] is binding else None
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
        case ast.Call(func=function):
            return resolver.local.qualified(function, argument) in {"builtins.str", "builtins.int"}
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
    return _Carrier(qualified, optional) if qualified in {"builtins.str", "builtins.int", "uuid.UUID"} else None


def _guarded(node: ast.expr, resolver: _ArgumentResolver, value: ast.expr | None = None) -> bool:
    target = node if value is None else value
    parents = resolver.local.context.parents
    current: ast.AST = node
    while (parent := parents.get(current)) is not None:
        if _branch_guards_present(parent, current, target, parents) or (
            isinstance(current, ast.stmt)
            and any(_guard_statement(statement, target) for statement in previous_statements(current, parent))
        ):
            return True
        if isinstance(parent, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda | ast.ClassDef):
            return False
        current = parent
    return False


def _branch_guards_present(
    parent: ast.AST, current: ast.AST, target: ast.expr, parents: Mapping[ast.AST, ast.AST]
) -> bool:
    match parent:
        case ast.If(test=test, body=body) if current in body:
            return _asserts_present(test, target)
        case ast.If(test=test, orelse=orelse) if current in orelse:
            return _asserts_absent(test, target)
        case ast.IfExp(test=test, body=body) if current is body:
            return _asserts_present(test, target)
        case ast.IfExp(test=test, orelse=orelse) if current is orelse:
            return _asserts_absent(test, target)
        case ast.BoolOp() if isinstance(enclosing_scope(parents, parent), ast.FunctionDef | ast.AsyncFunctionDef):
            return _short_circuit_guards_present(parent, current, target)
        case _:
            return False


def _short_circuit_guards_present(expression: ast.BoolOp, current: ast.AST, target: ast.expr) -> bool:
    if not (isinstance(current, ast.Call) and isinstance(current.func, ast.Name) and isinstance(target, ast.Name)):
        return False
    index = expression.values.index(current)
    arguments = current.args or [keyword.value for keyword in current.keywords]
    if index == 0 or not arguments or arguments[0] is not target:
        return False
    guard = expression.values[index - 1]
    if not isinstance(guard, ast.Compare):
        return False
    return _asserts_present(guard, target) if isinstance(expression.op, ast.And) else _asserts_absent(guard, target)


def _guard_statement(statement: ast.stmt, value: ast.expr) -> bool:
    match statement:
        case ast.Assert(test=test):
            return _asserts_present(test, value)
        case ast.If(test=test, body=[*_, ast.Return() | ast.Raise() | ast.Continue() | ast.Break()]):
            return _asserts_absent(test, value)
        case _:
            return False


def _asserts_absent(test: ast.expr, value: ast.expr) -> bool:
    match test:
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return ast.compare(operand, value)
        case ast.Compare(left=left, ops=[ast.Is()], comparators=[ast.Constant(value=None)]):
            return ast.compare(left, value)
        case ast.Compare(left=ast.Constant(value=None), ops=[ast.Is()], comparators=[right]):
            return ast.compare(right, value)
        case _:
            return False


def _asserts_present(test: ast.expr, value: ast.expr) -> bool:
    match test:
        case ast.BoolOp(op=ast.And(), values=values):
            return any(_asserts_present(item, value) for item in values)
        case ast.Compare(left=left, ops=[ast.IsNot()], comparators=[ast.Constant(value=None)]):
            return ast.compare(left, value)
        case ast.Compare(left=ast.Constant(value=None), ops=[ast.IsNot()], comparators=[right]):
            return ast.compare(right, value)
        case _:
            return ast.compare(test, value)
