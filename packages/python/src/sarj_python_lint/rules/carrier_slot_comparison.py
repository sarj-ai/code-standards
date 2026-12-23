import ast
from collections import defaultdict
from typing import TYPE_CHECKING, Final, NamedTuple, final, override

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
from sarj_python_lint.rules._annotation_semantics import union_members
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._imports import TYPING_SOURCES
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules.no_erased_nominal_argument import (
    _ValueSources,  # pyright: ignore[reportPrivateUsage] -- same NewType value resolver.
)
from sarj_python_lint.rules.no_nominal_rebrand import (
    _NominalBindings,  # pyright: ignore[reportPrivateUsage] -- reuse the scoped NewType resolver.
)
from sarj_python_lint.rules.no_optional_nominal_rewrap import (
    _COMPREHENSIONS,  # pyright: ignore[reportPrivateUsage] -- same comprehension scopes as the shared resolver.
    _MAX_DEPTH,  # pyright: ignore[reportPrivateUsage] -- same resolution depth as the shared resolver.
    _Contract,  # pyright: ignore[reportPrivateUsage] -- same resolved annotation record.
    _is_none,  # pyright: ignore[reportPrivateUsage] -- same optional member test.
    _Model,  # pyright: ignore[reportPrivateUsage] -- same resolved record.
    _Reference,  # pyright: ignore[reportPrivateUsage] -- same annotation reference record.
    _Source,  # pyright: ignore[reportPrivateUsage] -- same resolved value record.
)


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
    from sarj_python_lint.rules.no_nominal_rebrand import _Brand  # pyright: ignore[reportPrivateUsage] -- the value resolver returns the shared brand.


_BUILTIN_CONTAINERS: Final = ("list", "set", "frozenset", "tuple", "dict")
_COLLECTIONS: Final = frozenset(
    {
        "list",
        "set",
        "frozenset",
        "List",
        "Set",
        "FrozenSet",
        "AbstractSet",
        "MutableSet",
        "Sequence",
        "MutableSequence",
        "Collection",
        "Container",
        "Iterable",
        "KeysView",
    }
)
_MAPPINGS: Final = frozenset({"dict", "Dict", "Mapping", "MutableMapping"})
_PATTERN_METHODS: Final = frozenset({"search", "match", "fullmatch", "findall", "finditer"})
_PATH: Final = "app/shipments.py"
_BAD: Final = """\
from dataclasses import dataclass
from typing import NewType

CarrierId = NewType("CarrierId", str)


@dataclass
class Shipment:
    carrier_id: CarrierId | None = None


@dataclass
class Booking:
    carrier_pin: str


def is_assigned(shipment: Shipment, carrier: str) -> bool:
    return shipment.carrier_id == carrier


def is_booked(shipment: Shipment, booking: Booking) -> bool:
    return shipment.carrier_id == booking.carrier_pin
"""
_GOOD: Final = _BAD.replace("carrier: str", "carrier: CarrierId").replace("carrier_pin: str", "carrier_pin: CarrierId")
_NEGATIVE: Final = """\
from dataclasses import dataclass
from typing import NewType, override

CarrierId = NewType("CarrierId", str)
Sequence = NewType("Sequence", int)


@dataclass
class Shipment:
    carrier_id: CarrierId | None = None
    label: str = ""
    sequence: Sequence = Sequence(0)


class Matcher:
    def matches(self, shipment: Shipment, carrier: str) -> bool:
        raise NotImplementedError


def is_named(shipment: Shipment, label: str) -> bool:
    return shipment.label == label


def normalized(shipment: Shipment, carrier: str) -> bool:
    carrier = carrier.strip()
    return shipment.carrier_id == carrier


def text_matches(shipment: Shipment, carrier: str) -> bool:
    return shipment.carrier_id == carrier.upper()


def same_position(shipment: Shipment, carrier: str) -> bool:
    return shipment.sequence == len(carrier)


class TrimmedMatcher(Matcher):
    @override
    def matches(self, shipment: Shipment, carrier: str) -> bool:
        return shipment.carrier_id == carrier
"""


@final
class NoCarrierSlotComparedToNominal(ProjectRule):
    id = "no-carrier-slot-compared-to-nominal"
    code = "SARJ740"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Type a parameter or field with the NewType ID it is compared against instead of the bare carrier.",
        rationale=(
            "`shipment.carrier_id == carrier` only makes sense when `carrier` holds a `CarrierId`, yet a `str` "
            "parameter or field accepts any string: another ID or display text fits, and the comparison is "
            "silently false. A NewType compares equal to its carrier, so the type checker never reports it, and "
            "name-based checks miss slots such as `trunk_pin` or `profile_id` whose names differ from the type."
        ),
        remediation=(
            "Annotate the parameter or field with the NewType (or `NewType | None`) of the value it is compared "
            "with, and wrap raw values once where they enter the system. A NewType over `str`, `int` or `UUID` "
            "keeps the runtime value and the wire format unchanged."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports one side of an `==` or `!=` comparison when the other side resolves, through parameters, "
                "locals, first-party fields and a `for` or first comprehension target, to a `NewType` and this side is a "
                "parameter of the enclosing function or a first-party field annotated with that NewType's own "
                "carrier (`str`, `int`, `uuid.UUID`, optionally `| None`)."
            ),
            (
                "`in` and `not in` compare the value with each item of a set, tuple or list display, or with the "
                "declared elements (mapping keys) of a value typed as a collection such as `set[CarrierId]`. A "
                "collection of bare carriers stays silent because it may hold several ID kinds. So does a value "
                "searched for in a display unless every item other than `None` resolves to the NewType, and one that "
                "the same file also passes to that NewType's constructor or casts to it. A parameter of a `TypeGuard` "
                "or `TypeIs` function also stays silent."
            ),
            (
                "A parameter or field that the same file compares with different NewTypes stays silent. So does a "
                "`str` parameter that is an argument of a `search`, `match`, `fullmatch`, `findall` or `finditer` "
                "method, because it holds free text. That method is called in the parameter's own function, or in a "
                "first-party function called by its bare name or a first-party method that receives the parameter."
            ),
            (
                "Reassigned parameters, call results, converted values (`str(x)`, `x.upper()`), overrides "
                "(`@override`), fields declared in tests or generated modules, tests and generated files are "
                "skipped."
            ),
        ),
        examples={
            "compared-carrier-slots": RuleExample(
                title="A `str` parameter and a `str` field are compared with a carrier ID",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BAD},
                focus_path=_PATH,
                expected_count=2,
                public=True,
            ),
            "typed-slots": RuleExample(
                title="The parameter and the field declare the NewType",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _GOOD},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "raw-comparisons": RuleExample(
                title="Text comparisons, conversions, reassigned parameters and overrides stay silent",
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
        sources = _CarrierSources(context, _NominalBindings(context, tree))
        slots: defaultdict[ast.expr, list[_Comparison]] = defaultdict(list)
        for compare in context.nodes(ast.Compare):
            for operands in _operands(compare):
                for found in sources.compared(operands):
                    slots[found.slot].append(found)
        findings = [
            Diagnostic(
                path=context.path,
                line=side.lineno,
                col=side.col_offset + 1,
                code=self.code,
                severity=Severity.ERROR,
                message=(
                    f"`{ast.unparse(side)}` is compared with a `{nominal}` but declares the bare carrier; "
                    f"annotate it `{nominal}`."
                ),
            )
            for comparisons in slots.values()
            for side, nominal in _mistyped(comparisons).items()
            if not context.suppressions.is_suppressed(side.lineno, self.code)
        ]
        return sorted(findings, key=lambda finding: (finding.line, finding.col))


class _Comparison(NamedTuple):
    side: ast.expr
    slot: ast.expr
    brand: _Brand
    parses: bool


def _mistyped(comparisons: Sequence[_Comparison]) -> dict[ast.expr, str]:
    brands = {(item.brand.declaration_path, item.brand.declaration.id) for item in comparisons}
    if len(brands) != 1:
        return {}
    return {item.side: item.brand.declaration.id for item in comparisons if not item.parses}


class _Wrap(NamedTuple):
    nominal: ast.expr
    at: ast.expr
    value: ast.expr
    runtime: bool


class _Operands(NamedTuple):
    side: ast.expr
    others: Sequence[ast.expr]
    searched: bool = True
    elements: bool = False


def _operands(compare: ast.Compare) -> Iterator[_Operands]:
    for left, operator, right in zip(
        (compare.left, *compare.comparators), compare.ops, compare.comparators, strict=False
    ):
        match operator, right:
            case ((ast.Eq() | ast.NotEq()), _):
                yield _Operands(left, [right], searched=False)
                yield _Operands(right, [left], searched=False)
            case ((ast.In() | ast.NotIn()), (ast.Set(elts=items) | ast.Tuple(elts=items) | ast.List(elts=items))):
                yield _Operands(left, [item for item in items if not _is_none(item)])
                yield from (_Operands(item, [left]) for item in items)
            case ((ast.In() | ast.NotIn()), _):
                yield _Operands(left, [right], elements=True)
            case _:
                continue


class _CarrierSources(_ValueSources):
    def compared(self, operands: _Operands) -> list[_Comparison]:
        side = operands.side
        if (
            not isinstance(side, ast.Name | ast.Attribute)
            or (source := self._value(side, _MAX_DEPTH)) is None
            or (carrier := self._raw_carrier(side, source)) is None
            or (carrier == "builtins.str" and self._holds_text(source.reference))
        ):
            return []
        brands = [self._brand(other, elements=operands.elements) for other in operands.others]
        found = [brand for brand in brands if brand is not None and brand.carrier == carrier]
        if len(found) != len(brands):
            return []
        guards = self._guards(source.reference)
        return [
            _Comparison(
                side,
                source.reference.expression,
                brand,
                parses=guards or (operands.searched and self._wrapped(side, brand)),
            )
            for brand in found
        ]

    def _guards(self, reference: _Reference) -> bool:
        parameter = _parameter(reference.owner, reference.expression)
        returns = parameter.function.returns if parameter is not None else None
        node = reference.owner.annotation_semantics.parse(returns) if returns is not None else None
        return isinstance(node, ast.Subscript) and any(
            reference.owner.module_imports.resolves(node.value, sources=TYPING_SOURCES, symbol=symbol)
            for symbol in ("TypeGuard", "TypeIs")
        )

    def _wrapped(self, side: ast.expr, brand: _Brand) -> bool:
        bindings = self._bindings(self.context)
        return bindings is not None and any(
            any(ast.compare(node, side) for node in walk_ast(wrap.value))
            and (wrapper := bindings.brand(wrap.nominal, wrap.at, runtime=wrap.runtime)) is not None
            and wrapper.declaration.id == brand.declaration.id
            for call in self.context.nodes(ast.Call)
            if (wrap := self._wrap(call)) is not None
        )

    def _wrap(self, call: ast.Call) -> _Wrap | None:
        match call.args:
            case [value]:
                return _Wrap(call.func, call.func, value, runtime=True)
            case [target, value] if self.context.module_imports.resolves(
                call.func, sources=TYPING_SOURCES, symbol="cast"
            ):
                nominal = self.context.annotation_semantics.parse(target)
                return _Wrap(nominal, target, value, runtime=False) if nominal is not None else None
            case _:
                return None

    def _brand(self, value: ast.expr, *, elements: bool) -> _Brand | None:
        if (
            not isinstance(value, ast.Name | ast.Attribute | ast.Call | ast.Await)
            or (source := self._value(value, _MAX_DEPTH)) is None
            or (contract := (self._element if elements else self._contract)(source.reference, _MAX_DEPTH)) is None
            or (bindings := self._bindings(contract.reference.owner)) is None
        ):
            return None
        _, member, at = contract.reference
        return bindings.brand(member, at or member)

    def _raw_carrier(self, side: ast.Name | ast.Attribute, source: _Source) -> str | None:
        if source.returned or (contract := self._contract(source.reference, _MAX_DEPTH)) is None:
            return None
        owner, member, at = contract.reference
        if (
            owner.generated
            or is_test_path(owner.path)
            or (bindings := self._bindings(owner)) is None
            or (isinstance(side, ast.Name) and not _is_own_parameter(owner, source.reference.expression))
        ):
            return None
        at = at or member
        origins = bindings.origins
        if isinstance(member, ast.Name) and member.id in {"str", "int"} and origins.builtin(member, member.id, at):
            return f"builtins.{member.id}"
        return "uuid.UUID" if origins.qualified(member, at) == "uuid.UUID" else None

    def _holds_text(self, reference: _Reference) -> bool:
        parameter = _parameter(reference.owner, reference.expression)
        return parameter is not None and any(
            _pattern_matched(reader) for reader in (parameter, *self._forwarded(parameter))
        )

    def _forwarded(self, parameter: _Parameter) -> Iterator[_Parameter]:
        for call in _calls(parameter):
            if (definition := self._call_definition(call.func, _MAX_DEPTH)) is None:
                continue
            owner, callee = definition
            positional = [*callee.args.posonlyargs, *callee.args.args]
            if isinstance(owner.parents.get(callee), ast.ClassDef):
                positional = positional[1:]
            yield from (
                _Parameter(callee, received.arg)
                for received, argument in zip(positional, call.args, strict=False)
                if _reads(argument, parameter)
            )
            yield from (
                _Parameter(callee, keyword.arg)
                for keyword in call.keywords
                if keyword.arg is not None and _reads(keyword.value, parameter)
            )

    def _element(self, reference: _Reference, remaining: int) -> _Contract | None:
        owner, annotation, at = reference
        at = at or annotation
        if remaining <= 0 or (node := owner.annotation_semantics.parse(annotation)) is None:
            return None
        if (members := union_members(node, owner.module_imports)) is not None:
            present = [member for member in members if not _is_none(member)]
            return self._element(_Reference(owner, present[0], at), remaining - 1) if len(present) == 1 else None
        if isinstance(node, ast.Name | ast.Attribute):
            alias = self._alias(_Reference(owner, node, at))
            return self._element(alias, remaining - 1) if alias is not None else None
        if not isinstance(node, ast.Subscript) or (bindings := self._bindings(owner)) is None:
            return None
        if (
            owner.module_imports.resolves(node.value, sources=TYPING_SOURCES, symbol="Annotated")
            and isinstance(node.slice, ast.Tuple)
            and node.slice.elts
        ):
            return self._element(_Reference(owner, node.slice.elts[0], at), remaining - 1)
        item = _item_annotation(node, bindings.origins, at)
        return self._contract(_Reference(owner, item, at), remaining - 1) if item is not None else None

    @override
    def _name_value(self, expression: ast.Name, at: ast.expr, remaining: int) -> _Source | None:
        return super()._name_value(expression, self._reading_scope(expression.id, at), remaining)

    @override
    def _method_receiver(self, expression: ast.Name, at: ast.expr) -> _Model | None:
        return super()._method_receiver(expression, self._reading_scope(expression.id, at))

    def _reading_scope(self, name: str, at: ast.expr) -> ast.expr:
        provenance = self.context.static_resource_provenance
        while isinstance(scope := provenance.scope(at), _COMPREHENSIONS) and name not in (
            provenance.bindings.get(scope, {})
        ):
            at = scope
        return at

    @override
    def _typed_list_row(self, rows: ast.expr, at: ast.AST, remaining: int) -> _Source | None:
        source = self._value(rows, remaining, at=at if isinstance(at, _COMPREHENSIONS) else None)
        element = self._element(source.reference, remaining) if source is not None else None
        return _Source(element.reference) if element is not None and not element.optional else None


def _item_annotation(node: ast.Subscript, origins: AnnotationOrigins, at: ast.expr) -> ast.expr | None:
    name = next(
        (name for name in _BUILTIN_CONTAINERS if origins.builtin(node.value, name, at)),
        (origins.qualified(node.value, at) or "").removeprefix("collections.abc.").removeprefix("typing."),
    )
    match name, node.slice:
        case "tuple" | "Tuple", ast.Tuple(elts=[item, ast.Constant(value=value)]) if value is ...:
            return item
        case _, ast.Tuple(elts=[item, _]) if name in _MAPPINGS:
            return item
        case _, item if name in _COLLECTIONS:
            return item
        case _:
            return None


class _Parameter(NamedTuple):
    function: ast.FunctionDef | ast.AsyncFunctionDef
    name: str


def _parameter(owner: PythonFileContext, annotation: ast.expr) -> _Parameter | None:
    parameter = owner.parents.get(annotation)
    arguments = owner.parents.get(parameter) if parameter is not None else None
    function = owner.parents.get(arguments) if arguments is not None else None
    if not isinstance(parameter, ast.arg) or not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
        return None
    return _Parameter(function, parameter.arg)


def _reads(argument: ast.expr, parameter: _Parameter) -> bool:
    return isinstance(argument, ast.Name) and argument.id == parameter.name


def _calls(parameter: _Parameter) -> Iterator[ast.Call]:
    for node in walk_ast(parameter.function):
        if isinstance(node, ast.Call) and any(
            _reads(argument, parameter) for argument in (*node.args, *(keyword.value for keyword in node.keywords))
        ):
            yield node


def _pattern_matched(parameter: _Parameter) -> bool:
    return any(
        isinstance(call.func, ast.Attribute) and call.func.attr in _PATTERN_METHODS for call in _calls(parameter)
    )


def _is_own_parameter(owner: PythonFileContext, annotation: ast.expr) -> bool:
    parameter = _parameter(owner, annotation)
    return parameter is not None and not any(
        owner.module_imports.resolves(decorator, sources=TYPING_SOURCES, symbol="override")
        for decorator in parameter.function.decorator_list
    )
