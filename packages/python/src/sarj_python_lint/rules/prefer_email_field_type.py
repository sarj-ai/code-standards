from __future__ import annotations

from typing import TYPE_CHECKING, final, override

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
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._declared_contracts import DeclaredContracts
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._scalar_aliases import plain_str
from sarj_python_lint.rules._value_models import declared_value_models


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_MESSAGE = "Declare this email field with EmailStr or a named alias that preserves the boundary's email format. A str accepts any text."


@final
class PreferEmailFieldType(ProjectRule):
    id = "prefer-email-field-type"
    code = "SARJ701"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Declare email-named model fields with a validated or named email type.",
        rationale="Pydantic can validate email text when it builds a record. A raw string leaves the contract unspecified.",
        remediation="Use EmailStr where Pydantic owns email validation. A copied wire payload can use a domain alias that preserves the provider's accepted text.",
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks bare str and optional str fields in source-proven Pydantic models and settings whose name ends in email, email_address or email_from.",
            "Existing semantic aliases and Annotated metadata are accepted. Tests, generated files and records outside Pydantic are excluded.",
            "EmailStr needs the email-validator dependency and can normalize the value. Preserve the wire contract where the producer uses a different format.",
        ),
        examples={
            "bare-email-field": RuleExample(
                title="An invite row leaves the recipient address untyped",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/models.py": "from pydantic import BaseModel\nclass OrganizationInvite(BaseModel):\n    email: str\n"
                },
                focus_path="app/models.py",
                expected_count=1,
                public=True,
            ),
            "typed-email-field": RuleExample(
                title="The model declares its email domain",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/models.py": "from pydantic import BaseModel, EmailStr\nclass OrganizationInvite(BaseModel):\n    email: EmailStr\n"
                },
                focus_path="app/models.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            "email" not in context.source.lower()
            or context.generated
            or context.tree is None
            or is_test_path(context.path)
        ):
            return []
        contracts = DeclaredContracts(context)
        origins = AnnotationOrigins(context)
        return [
            Diagnostic(context.path, field.lineno, field.col_offset + 1, self.code, _MESSAGE, severity=Severity.ERROR)
            for model in declared_value_models(contracts)
            for name, field in contracts.model_fields(model).items()
            if f"_{name.lower()}".endswith(("_email", "_email_address", "_email_from"))
            and not context.suppressions.is_suppressed(field.lineno, self.code)
            and plain_str(field.annotation, origins, contracts)
        ]
