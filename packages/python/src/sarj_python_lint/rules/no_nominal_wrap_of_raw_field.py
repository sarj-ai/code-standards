import ast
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
from sarj_python_lint.rules.no_nominal_rebrand import (
    _NominalBindings,  # pyright: ignore[reportPrivateUsage] -- reuse the scoped NewType resolver.
)
from sarj_python_lint.rules.no_optional_nominal_rewrap import (
    _AnnotatedSources,  # pyright: ignore[reportPrivateUsage] -- reuse the first-party field resolver.
)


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


@final
class NoNominalWrapOfRawField(ProjectRule):
    id = "no-nominal-wrap-of-raw-field"
    code = "SARJ777"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Declare a first-party field with the NewType its readers wrap it in.",
        rationale=(
            "Wrapping `record.id` in `InvoiceId(...)` at a use site shows the field holds an `InvoiceId`, but the "
            "record declares the bare carrier. Every reader repeats the wrap, and any other value of the same "
            "carrier can be stored in the field without a type error."
        ),
        remediation=(
            "Annotate the field with the NewType, for example `id: InvoiceId`, and pass `record.id` without the "
            "wrap. A NewType over `str`, `int` or `UUID` keeps the runtime value and the wire format unchanged."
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
            "Parameters, locals, call results, subscripts and fields assigned only in `__init__` are not checked.",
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
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.generated or (tree := context.tree) is None:
            return []
        bindings = _NominalBindings(context, tree)
        if not bindings.might_call_constructor():
            return []
        sources = _AnnotatedSources(context, bindings)
        findings: list[Diagnostic] = []
        for call in context.nodes(ast.Call):
            match call:
                case ast.Call(args=[ast.Attribute() as value], keywords=[]) if not context.suppressions.is_suppressed(
                    call.lineno, self.code
                ):
                    pass
                case _:
                    continue
            if (brand := bindings.brand(call.func, call.func, runtime=True)) is None or (
                record := sources.raw_field(value, brand.carrier)
            ) is None:
                continue
            nominal = brand.declaration.id
            findings.append(
                Diagnostic(
                    context.path,
                    call.lineno,
                    call.col_offset + 1,
                    self.code,
                    f"`{record.name}.{value.attr}` is wrapped in `{nominal}` here but declares the bare carrier; "
                    f"annotate the field as `{nominal}` and pass it unchanged.",
                    severity=Severity.WARNING,
                )
            )
        return findings
