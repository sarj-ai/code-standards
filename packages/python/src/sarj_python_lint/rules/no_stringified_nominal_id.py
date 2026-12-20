import ast
from dataclasses import dataclass, field
import re
from typing import Final, final, override

from sarj_python_lint._file_context import PythonFileContext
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
    _ArgumentResolver,  # pyright: ignore[reportPrivateUsage] -- reuse the first-party call slot resolver.
    _plain_text,  # pyright: ignore[reportPrivateUsage] -- same `str` slot test and open-text names.
)
from sarj_python_lint.rules.no_erased_nominal_argument import (
    _guarded,  # pyright: ignore[reportPrivateUsage] -- same presence-guard check as SARJ789.
    _ValueSources,  # pyright: ignore[reportPrivateUsage] -- same first-party value brand resolver as SARJ789.
)
from sarj_python_lint.rules.no_nominal_rebrand import (
    _NominalBindings,  # pyright: ignore[reportPrivateUsage] -- reuse the scoped NewType resolver.
)


_ID_SLOT: Final = re.compile(r"(^|_)id$")
_PATH: Final = "app/shipments.py"
_BAD: Final = """\
from typing import NewType
from uuid import UUID

from pydantic import BaseModel

ShipmentId = NewType("ShipmentId", UUID)


class DispatchMessage(BaseModel):
    shipment_id: str


class LabelUpdate(BaseModel):
    shipment_id: str | None = None


def dispatch(shipment_id: ShipmentId) -> DispatchMessage:
    return DispatchMessage(shipment_id=str(shipment_id))


def relabel(shipment_id: ShipmentId | None) -> LabelUpdate:
    return LabelUpdate(shipment_id=str(shipment_id) if shipment_id is not None else None)


def stamp(shipment_id: ShipmentId | None) -> LabelUpdate | None:
    if shipment_id is not None:
        return LabelUpdate(shipment_id=str(shipment_id))
    return None
"""
_GOOD: Final = """\
from typing import NewType
from uuid import UUID

from pydantic import BaseModel

ShipmentId = NewType("ShipmentId", UUID)


class DispatchMessage(BaseModel):
    shipment_id: ShipmentId
    note: str


class LabelUpdate(BaseModel):
    shipment_id: ShipmentId | None = None


def dispatch(shipment_id: ShipmentId) -> DispatchMessage:
    return DispatchMessage(shipment_id=shipment_id, note=str(shipment_id))


def relabel(shipment_id: ShipmentId | None) -> LabelUpdate:
    return LabelUpdate(shipment_id=shipment_id)


def stamp(shipment_id: ShipmentId | None) -> LabelUpdate | None:
    if shipment_id is not None:
        return LabelUpdate(shipment_id=shipment_id)
    return None
"""


@final
class NoStringifiedNominalId(ProjectRule):
    id = "no-stringified-nominal-id"
    code = "SARJ775"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Type a `str` field or parameter with the NewType ID it receives instead of passing `str(id)`.",
        rationale=(
            "`Message(shipment_id=str(shipment_id))` turns a typed `ShipmentId` into plain text because the "
            "first-party receiver declares `str`. The receiver forgets which ID it holds, any other string fits the "
            "slot, and readers must wrap the value again. Name-based checks miss these slots when the NewType has "
            "another carrier (`UUID`) or the slot name differs from the type."
        ),
        remediation=(
            "Annotate the field or parameter with the NewType (or `NewType | None`) and pass the ID unchanged. "
            "Pydantic serializes a `UUID` NewType as the same JSON string."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks the same first-party callables as SARJ776: a dataclass, Pydantic model, NamedTuple or "
                "TypedDict (keyword arguments), a class with an undecorated `__init__`, or an undecorated "
                "module-level function, local or imported, and `self`/`cls` calls of a method in the enclosing class. "
                "Other method calls, loggers and third-party callables are out of scope."
            ),
            (
                "The receiving slot must be named `id` or `*_id` and annotated exactly `str` or `str | None`; "
                "other names (note, message, room_name, ...) may hold text that merely contains the ID."
            ),
            (
                "The argument must be `str(x)`, or a conditional whose non-None branches are `str(x)`, where x "
                "resolves through parameters, locals and first-party fields to a `NewType`. An optional x must sit "
                "in such a conditional or in the body of an `if x` / `if x is not None` test (also as one `and` "
                "operand); other optional values are left to SARJ711. Tests and generated files are skipped."
            ),
        ),
        examples={
            "stringified-shipment-id": RuleExample(
                title="A shipment ID is passed to `str` fields as text",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BAD},
                focus_path=_PATH,
                expected_count=3,
                public=True,
            ),
            "typed-shipment-id": RuleExample(
                title="The receivers declare the NewType; a note that is not an ID slot keeps `str`",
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
        resolver = _ArgumentResolver(context)
        findings: list[Diagnostic] = []
        for call in context.nodes(ast.Call):
            for found_slot in resolver.slots(call):
                argument, slot = found_slot.value, found_slot.slot
                if (
                    not _ID_SLOT.search(slot.name)
                    or not _plain_text(slot)
                    or context.suppressions.is_suppressed(argument.lineno, self.code)
                    or (found := _stringified(argument, sources, resolver)) is None
                ):
                    continue
                findings.append(
                    Diagnostic(
                        path=context.path,
                        line=argument.lineno,
                        col=argument.col_offset + 1,
                        code=self.code,
                        severity=Severity.ERROR,
                        message=(
                            f"`{slot.owner}` parameter `{slot.name}` is `str` but receives `str({found.text})` of "
                            f"`{found.nominal}`; annotate it `{found.nominal}` and pass the ID unchanged."
                        ),
                    )
                )
        return findings


@dataclass(frozen=True, slots=True)
class _Erased:
    text: str
    nominal: str
    optional: bool
    value: ast.expr = field(compare=False)


def _stringified(argument: ast.expr, sources: _ValueSources, resolver: _ArgumentResolver) -> _Erased | None:
    match argument:
        case ast.IfExp(body=body, orelse=orelse):
            found = [_erased(branch, sources, resolver) for branch in (body, orelse) if not _is_none(branch)]
            first = found[0] if found else None
            return first if first is not None and all(item == first for item in found) else None
        case _:
            erased = _erased(argument, sources, resolver)
            if erased is None or (erased.optional and not _guarded(argument, resolver, erased.value)):
                return None
            return erased


_STR_CONVERSION: Final = ord("s")


def _erased(argument: ast.expr, sources: _ValueSources, resolver: _ArgumentResolver) -> _Erased | None:
    if (
        (value := _stringified_value(argument, resolver)) is None
        or (found := sources.value_brand(value)) is None
        or found.brand is None
    ):
        return None
    return _Erased(ast.unparse(value), found.brand.declaration.id, found.optional, value)


def _stringified_value(argument: ast.expr, resolver: _ArgumentResolver) -> ast.expr | None:
    match argument:
        case ast.Call(func=function, args=[value], keywords=[]) if _is_str_builtin(function, argument, resolver):
            return value
        case ast.Call(func=function, args=[], keywords=[ast.keyword(arg="object", value=value)]) if _is_str_builtin(
            function, argument, resolver
        ):
            return value
        case ast.JoinedStr(values=[ast.FormattedValue(value=value, conversion=conversion, format_spec=None)]) if (
            conversion in {-1, _STR_CONVERSION}
        ):
            return value
        case _:
            return None


def _is_str_builtin(function: ast.expr, at: ast.expr, resolver: _ArgumentResolver) -> bool:
    return (isinstance(function, ast.Name) and resolver.local.builtin(function, "str", at)) or resolver.local.qualified(
        function, at
    ) == "builtins.str"


def _is_none(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value is None
