from __future__ import annotations

import ast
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


_DIGEST_NAMES = frozenset({"sha", "sha1", "sha224", "sha256", "sha384", "sha512", "md5"})
_FIELD_PROVIDERS = frozenset({"pydantic.Field", "pydantic.fields.Field"})
_MESSAGE = (
    "Declare this digest field with a named type that preserves its accepted representation, such as an "
    "Annotated str with StringConstraints for the hexadecimal width and case. Outside Pydantic the type documents the format."
)


@final
class PreferDigestFieldType(ProjectRule):
    id = "prefer-digest-field-type"
    code = "SARJ702"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Give digest-named fields a type that states the accepted format.",
        rationale="A primitive string annotation allows arbitrary values where a record carries a digest or Git object identifier.",
        remediation="Reuse or declare a named digest alias. Keep the supported encoding and full or abbreviated width, and validate parsed input where the record enters the application.",
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks a bare str or optional str field, or a required mapping to such text, with a final name token of md5, sha, sha1, sha224, sha256, sha384 or sha512 in a model, settings class, dataclass, NamedTuple or TypedDict.",
            "A mapping named by its key, such as path_by_sha256, and an optional mapping are excluded.",
            "Other hash, fingerprint and digest names can represent unrelated encodings. Tests, generated files, aliases, Annotated metadata and a Pydantic Field with a pattern are excluded.",
            "A Python annotation on an ordinary record documents the format. Use a Pydantic boundary when the format must be validated at run time.",
        ),
        examples={
            "bare-source-sha": RuleExample(
                title="Source evidence leaves its Git object ID untyped",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/evidence.py": "from typing import TypedDict\nclass OutcomeEvidence(TypedDict):\n    source_sha: str\n"
                },
                focus_path="app/evidence.py",
                expected_count=1,
                public=True,
            ),
            "typed-source-sha": RuleExample(
                title="Source evidence declares its full hexadecimal width",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/evidence.py": "from typing import Annotated, TypedDict\n"
                    "from pydantic import StringConstraints\n"
                    "type SourceCommit = Annotated[str, StringConstraints(pattern=r'^[0-9a-f]{40}$')]\n"
                    "class OutcomeEvidence(TypedDict):\n    source_sha: SourceCommit\n"
                },
                focus_path="app/evidence.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.generated or context.tree is None or is_test_path(context.path):
            return []
        if not any(token in context.source.lower() for token in _DIGEST_NAMES):
            return []
        contracts = DeclaredContracts(context)
        origins = AnnotationOrigins(context)
        return [
            Diagnostic(context.path, field.lineno, field.col_offset + 1, self.code, _MESSAGE, severity=Severity.ERROR)
            for model in declared_value_models(contracts, include_typing_records=True, include_dataclasses=True)
            for name, field in contracts.model_fields(model).items()
            if name.lower().rsplit("_", 1)[-1] in _DIGEST_NAMES
            and not context.suppressions.is_suppressed(field.lineno, self.code)
            and not _declares_pattern(field.value, origins)
            and plain_str(_digest_annotation(name, field.annotation, origins), origins, contracts)
        ]


def _digest_annotation(name: str, annotation: ast.expr, origins: AnnotationOrigins) -> ast.expr:
    if "by" in name.lower().split("_"):
        return annotation
    return origins.mapping_value(annotation) or annotation


def _declares_pattern(default: ast.expr | None, origins: AnnotationOrigins) -> bool:
    return (
        isinstance(default, ast.Call)
        and any(keyword.arg == "pattern" for keyword in default.keywords)
        and origins.qualified(default.func, default) in _FIELD_PROVIDERS
    )
