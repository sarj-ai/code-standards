import ast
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
from sarj_python_lint.rules._imports import TYPING_SOURCES
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules.no_erased_nominal_argument import (
    _ValueSources,  # pyright: ignore[reportPrivateUsage] -- same NewType value resolver.
)
from sarj_python_lint.rules.no_nominal_rebrand import (
    _NominalBindings,  # pyright: ignore[reportPrivateUsage] -- reuse the scoped NewType resolver.
)
from sarj_python_lint.rules.no_optional_nominal_rewrap import (
    _MAX_DEPTH,  # pyright: ignore[reportPrivateUsage] -- same resolution depth as the shared resolver.
)


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules.no_nominal_rebrand import _Brand  # pyright: ignore[reportPrivateUsage] -- the value resolver returns the shared brand.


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
        default_level=Severity.WARNING,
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
                "locals and first-party fields, to a `NewType` and this side is a parameter of the enclosing "
                "function or a first-party field annotated with that NewType's own carrier (`str`, `int`, "
                "`uuid.UUID`, optionally `| None`)."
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
        findings: list[Diagnostic] = []
        for compare in context.nodes(ast.Compare):
            match compare:
                case ast.Compare(left=left, ops=[ast.Eq() | ast.NotEq()], comparators=[right]):
                    pass
                case _:
                    continue
            for side, other in ((left, right), (right, left)):
                if (
                    context.suppressions.is_suppressed(side.lineno, self.code)
                    or (brand := sources.compared_brand(side, other)) is None
                ):
                    continue
                nominal = brand.declaration.id
                findings.append(
                    Diagnostic(
                        path=context.path,
                        line=side.lineno,
                        col=side.col_offset + 1,
                        code=self.code,
                        severity=Severity.WARNING,
                        message=(
                            f"`{ast.unparse(side)}` is compared with a `{nominal}` but declares the bare carrier; "
                            f"annotate it `{nominal}`."
                        ),
                    )
                )
        return findings


class _CarrierSources(_ValueSources):
    def compared_brand(self, side: ast.expr, other: ast.expr) -> _Brand | None:
        if (
            not isinstance(side, ast.Name | ast.Attribute)
            or not isinstance(other, ast.Name | ast.Attribute | ast.Call | ast.Await)
            or (carrier := self._raw_carrier(side)) is None
        ):
            return None
        found = self.value_brand(other)
        brand = found.brand if found is not None else None
        return brand if brand is not None and brand.carrier == carrier else None

    def _raw_carrier(self, side: ast.Name | ast.Attribute) -> str | None:
        source = self._value(side, _MAX_DEPTH)
        if source is None or source.returned or (contract := self._contract(source.reference, _MAX_DEPTH)) is None:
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


def _is_own_parameter(owner: PythonFileContext, annotation: ast.expr) -> bool:
    parameter = owner.parents.get(annotation)
    arguments = owner.parents.get(parameter) if parameter is not None else None
    function = owner.parents.get(arguments) if arguments is not None else None
    if not isinstance(parameter, ast.arg) or not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
        return False
    return not any(
        owner.module_imports.resolves(decorator, sources=TYPING_SOURCES, symbol="override")
        for decorator in function.decorator_list
    )
