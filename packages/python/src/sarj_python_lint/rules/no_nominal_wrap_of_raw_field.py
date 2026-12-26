import ast
from typing import TYPE_CHECKING, Final, NamedTuple, final, override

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
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import root_node
from sarj_python_lint.rules._declared_contracts import DeclaredContracts
from sarj_python_lint.rules._enum_declarations import closed_enum_class, stdlib_enum_base
from sarj_python_lint.rules.no_nominal_rebrand import (
    _NominalBindings,  # pyright: ignore[reportPrivateUsage] -- reuse the scoped NewType resolver.
)
from sarj_python_lint.rules.no_optional_nominal_rewrap import (
    _AnnotatedSources,  # pyright: ignore[reportPrivateUsage] -- reuse the first-party field resolver.
)


if TYPE_CHECKING:
    from collections.abc import Mapping


_PATH: Final = "app/invoices.py"
_BAD: Final = """\
from typing import NewType

from pydantic import BaseModel

InvoiceId = NewType("InvoiceId", str)


class Invoice(BaseModel):
    id: str
    total: int


def archive(invoice_id: InvoiceId) -> None: ...


def close(invoice: Invoice) -> None:
    archive(InvoiceId(invoice.id))
"""

_BAD_ENUM: Final = """\
from enum import StrEnum

from pydantic import BaseModel


class Outcome(StrEnum):
    SENT = "sent"
    FAILED = "failed"


class Attempt(BaseModel):
    outcome: str


def report(outcome: Outcome) -> None: ...


def close(attempt: Attempt) -> None:
    report(Outcome(attempt.outcome))
"""


@final
class NoNominalWrapOfRawField(ProjectRule):
    id = "no-nominal-wrap-of-raw-field"
    code = "SARJ777"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Declare a first-party field with the NewType or enum its readers wrap it in.",
        rationale=(
            "Wrapping `record.id` in `InvoiceId(...)` at a use site shows the field holds an `InvoiceId`, but the "
            "record declares the bare carrier. Every reader repeats the wrap, and any other value of the same "
            "carrier can be stored in the field without a type error. The same holds for `Status(row.status)`: "
            "the field holds a closed set but declares `str`, so a bad value fails only at the reader."
        ),
        remediation=(
            "Annotate the field with the NewType, for example `id: InvoiceId`, and pass `record.id` without the "
            "wrap. A NewType over `str`, `int` or `UUID` keeps the runtime value and the wire format unchanged. "
            "For an enum, annotate the field with the `StrEnum` or `IntEnum`; a dataclass or NamedTuple row that a "
            "database driver fills does not convert values, so make it a validating model (or build it from the "
            "enum) before dropping the wrap."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports a single-argument call of a `NewType` whose argument is an attribute read that resolves "
                "through first-party class fields to a field declared with that NewType's own carrier (`str`, `int`, "
                "`uuid.UUID` or a same-module class), directly or through a local alias."
            ),
            (
                "The field must be declared in the class body of a non-test, non-generated module and must not be "
                "optional; optional sources are left to SARJ782 and fields that already carry the NewType to SARJ608. "
                "Call sites in tests are reported because they wrap the same production field."
            ),
            (
                "A set or list comprehension over a first-party collection field is reported when its single unfiltered "
                "generator passes the original item directly to a `NewType` over the declared element carrier."
            ),
            (
                "A loop or first-generator comprehension target over a declared `list`, `set`, `frozenset`, "
                "`tuple[Record, ...]`, `Sequence` or other standard collection or iterator of `Record` resolves to `Record`; so do "
                "`mapping.get(key)`, `mapping.values()` and `mapping[key]` with a name, attribute or constant key on a "
                "declared `dict` or `Mapping`."
            ),
            (
                "Enum wraps are reported for a first-party `StrEnum` over a `str` field or an `IntEnum` over an `int` "
                "field, when the enum has at least two members. A wrap inside a `try` with handlers, or after or under an "
                "`in`/`not in` test of the same value is a parse of an open value and is not reported."
            ),
            (
                "A row read from a psycopg cursor opened with `row_factory=class_row(Row)` in a `with` item resolves "
                "to `Row`: `fetchone()` results (also through a generic `T | None -> T` helper such as `one(...)`), "
                "and `for`, `async for` and first-generator comprehension targets over the cursor, `fetchall()` or "
                "`fetchmany()`."
            ),
            "Direct wraps of parameters, other locals, call results, subscripts and fields assigned only in `__init__` are not checked.",
        ),
        examples={
            "wrapped-raw-field": RuleExample(
                title="A reader wraps the invoice's raw id in InvoiceId",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BAD},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "nominal-field": RuleExample(
                title="The invoice declares its id as InvoiceId",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _BAD.replace("id: str", "id: InvoiceId").replace("InvoiceId(invoice.id)", "invoice.id")},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "wrapped-raw-enum-field": RuleExample(
                title="A reader wraps the stored attempt's raw outcome in an enum",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BAD_ENUM},
                focus_path=_PATH,
                expected_count=1,
                public=False,
            ),
            "enum-field": RuleExample(
                title="The stored attempt declares its outcome as the enum",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    _PATH: _BAD_ENUM.replace("outcome: str", "outcome: Outcome").replace(
                        "Outcome(attempt.outcome)", "attempt.outcome"
                    )
                },
                focus_path=_PATH,
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.generated or (tree := context.tree) is None:
            return []
        candidate_calls = [
            call
            for call in context.nodes(ast.Call)
            if not call.keywords and len(call.args) == 1 and isinstance(call.args[0], ast.Name | ast.Attribute)
        ]
        if not candidate_calls:
            return []
        bindings = _NominalBindings(context, tree)
        sources = _AnnotatedSources(context, bindings)
        sources.typed_list_rows = True
        sources.container_rows = True
        nominal = bindings.might_call_constructor()
        findings: list[Diagnostic] = []
        for call in candidate_calls:
            match call:
                case ast.Call(args=[ast.Name() as item], keywords=[]):
                    finding = self._list_wrap(call, item, bindings, sources, nominal=nominal)
                case ast.Call(args=[ast.Attribute() as value], keywords=[]) if not context.suppressions.is_suppressed(
                    call.lineno, self.code
                ):
                    finding = self._attribute_wrap(call, value, bindings, sources, nominal=nominal)
                case _:
                    continue
            if finding is not None:
                findings.append(finding)
        return findings

    def _list_wrap(
        self,
        call: ast.Call,
        item: ast.Name,
        bindings: _NominalBindings,
        sources: _AnnotatedSources,
        *,
        nominal: bool,
    ) -> Diagnostic | None:
        context = bindings.context
        comprehension = context.parents.get(call)
        if (
            not isinstance(comprehension, ast.ListComp | ast.SetComp | ast.GeneratorExp)
            or comprehension.elt is not call
        ):
            return None
        match comprehension.generators:
            case [ast.comprehension(target=ast.Name(id=name), iter=ast.Attribute() as field, ifs=[], is_async=0)] if (
                name == item.id and root_node(field) is not None
            ):
                pass
            case _:
                return None
        constructor_root = root_node(call.func)
        if (
            constructor_root is None
            or constructor_root.id == name
            or context.suppressions.is_suppressed(call.lineno, self.code)
        ):
            return None
        in_generator = isinstance(comprehension, ast.GeneratorExp)
        if nominal and (brand := bindings.brand(call.func, comprehension, runtime=not in_generator)) is not None:
            carrier, target = brand.carrier, brand.declaration.id
        elif (
            enum := _closed_enum(
                call.func,
                sources.contracts,
                context,
                module_lookup=in_generator and not bindings.origins.shadowed(constructor_root.id, comprehension),
            )
        ) is not None and not _parse_guarded(call, item, context):
            carrier, target = enum.carrier, enum.name
        else:
            return None
        if (record := sources.raw_field(field, carrier, list_at=comprehension)) is None:
            return None
        return self._finding(
            context,
            call,
            f"`{record.name}.{field.attr}` has elements wrapped in `{target}`",
            f"its elements as `{target}`",
        )

    def _attribute_wrap(
        self,
        call: ast.Call,
        value: ast.Attribute,
        bindings: _NominalBindings,
        sources: _AnnotatedSources,
        *,
        nominal: bool,
    ) -> Diagnostic | None:
        context = bindings.context
        if nominal and (brand := bindings.brand(call.func, call.func, runtime=True)) is not None:
            record = sources.raw_field(value, brand.carrier)
            target = brand.declaration.id
        elif (enum := _closed_enum(call.func, sources.contracts, context)) is not None and not _parse_guarded(
            call, value, context
        ):
            record = sources.raw_field(value, enum.carrier)
            target = enum.name
        else:
            return None
        if record is None:
            return None
        return self._finding(
            context, call, f"`{record.name}.{value.attr}` is wrapped in `{target}`", f"the field as `{target}`"
        )

    def _finding(self, context: PythonFileContext, node: ast.expr, subject: str, annotation: str) -> Diagnostic:
        return Diagnostic(
            context.path,
            node.lineno,
            node.col_offset + 1,
            self.code,
            f"{subject} here but declares the bare carrier; annotate {annotation} and use it unchanged.",
            severity=Severity.ERROR,
        )


class _Enum(NamedTuple):
    name: str
    carrier: str


_MIN_MEMBERS: Final = 2
_CARRIERS: Final[Mapping[str, str]] = {"StrEnum": "builtins.str", "IntEnum": "builtins.int"}


def _closed_enum(
    expression: ast.expr, contracts: DeclaredContracts, context: PythonFileContext, *, module_lookup: bool = False
) -> _Enum | None:
    provenance = context.static_resource_provenance
    root = expression.value if isinstance(expression, ast.Attribute) else expression
    at: ast.AST = expression
    if module_lookup:
        if (
            not isinstance(root, ast.Name)
            or root.id in provenance.mutated | provenance.external_bindings
            or context.tree is None
            or not context.tree.body
        ):
            return None
        at = context.tree.body[0]
    else:
        while isinstance(
            scope := provenance.scope(at), ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp
        ) and not (isinstance(root, ast.Name) and root.id in provenance.bindings.get(scope, {})):
            at = scope
    if (enum := closed_enum_class(expression, contracts, at=at)) is None or len(enum.members) < _MIN_MEMBERS:
        return None
    declaration = enum.declared.declaration
    base = stdlib_enum_base(declaration.bases[0], contracts.imports_for(enum.declared.unit))
    carrier = _CARRIERS.get(base or "")
    return _Enum(declaration.name, carrier) if carrier is not None else None


def _parse_guarded(call: ast.Call, value: ast.expr, context: PythonFileContext) -> bool:
    text = ast.unparse(value)
    node: ast.AST = call
    while (parent := context.parents.get(node)) is not None and not isinstance(
        parent, ast.FunctionDef | ast.AsyncFunctionDef | ast.Module
    ):
        if (isinstance(parent, ast.Try | ast.TryStar) and node in parent.body and parent.handlers) or any(
            _tests_membership(guard, text) for guard in _enclosing_guards(parent, node)
        ):
            return True
        node = parent
    return parent is not None and _tests_membership(parent, text, before=call.lineno)


def _enclosing_guards(parent: ast.AST, child: ast.AST) -> list[ast.expr]:
    match parent:
        case ast.IfExp(test=test) if child is not test:
            return [test]
        case (
            ast.ListComp(generators=generators)
            | ast.SetComp(generators=generators)
            | ast.DictComp(generators=generators)
            | ast.GeneratorExp(generators=generators)
        ):
            return [test for generator in generators for test in generator.ifs]
        case _:
            return []


def _tests_membership(tree: ast.AST, text: str, *, before: int | None = None) -> bool:
    return any(
        isinstance(test, ast.Compare)
        and isinstance(test.ops[0], ast.In | ast.NotIn)
        and ast.unparse(test.left) == text
        and (before is None or test.lineno < before)
        for test in walk_ast(tree)
    )
