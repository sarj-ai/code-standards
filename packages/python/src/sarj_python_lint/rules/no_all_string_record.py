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
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext


_MIN_FIELDS = 5
_MESSAGE = (
    "Give this record's known formats and choices named field types. "
    "Validate parsed data at a Pydantic boundary and preserve the accepted wire values."
)
_MATRIX_RAW = (
    "from typing import TypedDict\nclass DeploymentMatrixEntry(TypedDict):\n"
    "    env: str\n    project: str\n    project_number: str\n    workspace: str\n"
    "    configuration_ref: str\n    deployment_service_account: str\n    identity_provider: str\n"
    "    state_bucket: str\n    state_prefix: str\n    artifacts_bucket: str\n"
)
_MATRIX_TYPED = (
    "from typing import Annotated, Literal, TypedDict\n"
    "from pydantic import StringConstraints\n"
    "type GcpProjectId = Annotated[str, StringConstraints(pattern=r'^[a-z][a-z0-9-]{4,28}[a-z0-9]$')]\n"
    "type GcpProjectNumber = Annotated[str, StringConstraints(pattern=r'^[0-9]+$')]\n"
    "type ServiceAccountEmail = Annotated[str, StringConstraints(pattern=r'^[a-z][a-z0-9-]{4,28}[a-z0-9]@[a-z][a-z0-9-]{4,28}[a-z0-9]\\.iam\\.gserviceaccount\\.com$')]\n"
    "type BucketName = Annotated[str, StringConstraints(pattern=r'^[a-z0-9][a-z0-9._-]{1,61}[a-z0-9]$')]\n"
    "class DeploymentMatrixEntry(TypedDict):\n    env: Literal['dev', 'preview', 'prod']\n"
    "    project: GcpProjectId\n    project_number: GcpProjectNumber\n    workspace: str\n"
    "    configuration_ref: str\n    deployment_service_account: ServiceAccountEmail\n    identity_provider: str\n"
    "    state_bucket: BucketName\n    state_prefix: str\n    artifacts_bucket: BucketName\n"
)


@final
class NoAllStringRecord(ProjectRule):
    id = "no-all-string-record"
    code = "SARJ703"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Give all-string records explicit types for fields with known domains.",
        rationale="A record made entirely of raw strings often flattens identifiers, formats and choices into the same carrier.",
        remediation="Use names that carry the field domain, such as validated string aliases, nominal identifiers or Literal choices. Validate parsed records where they enter the application.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks source-proven records with at least five effective fields when each field uses a bare or optional str. Tests, generated code and multiple inheritance are excluded.",
            "A class with an existing field domain is outside this advisory tier. On a Python record a field annotation documents the domain. Parsing through Pydantic enforces its validation metadata.",
        ),
        examples={
            "bare-matrix-fields": RuleExample(
                title="A deployment matrix erases project and resource domains",
                outcome=ExampleOutcome.MATCH,
                files={"app/matrix.py": _MATRIX_RAW},
                focus_path="app/matrix.py",
                expected_count=1,
                public=True,
            ),
            "typed-matrix-fields": RuleExample(
                title="The matrix states its known project and resource formats",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/matrix.py": _MATRIX_TYPED},
                focus_path="app/matrix.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            "str" not in context.symbol_source
            or context.generated
            or context.tree is None
            or is_test_path(context.path)
        ):
            return []
        return list(self._records(context))

    def _records(self, context: PythonFileContext) -> Iterator[Diagnostic]:
        contracts = DeclaredContracts(context)
        origins = AnnotationOrigins(context)
        for model in declared_value_models(contracts, include_typing_records=True, include_dataclasses=True):
            owner = model.declaration
            if len(owner.bases) > 1 or context.suppressions.is_suppressed(owner.lineno, self.code):
                continue
            fields = contracts.model_fields(model, inherited=True)
            if len(fields) >= _MIN_FIELDS and all(
                plain_str(field.annotation, origins, contracts) for field in fields.values()
            ):
                yield Diagnostic(
                    context.path, owner.lineno, owner.col_offset + 1, self.code, _MESSAGE, severity=Severity.WARNING
                )
