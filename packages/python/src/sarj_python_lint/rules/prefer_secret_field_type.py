from __future__ import annotations

import ast
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, final, override

from sarj_python_lint._secret_names import is_secret_name
from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._declared_contracts import SETTINGS_BASES, DeclaredClass, DeclaredContracts
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._value_models import value_model


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext


_WORKER_SETTINGS = """from pydantic import BaseModel, Field{type_import}
from pydantic_settings import BaseSettings

class WorkerSarjOmniSettings(BaseModel):
    api_key: {text_type} = Field(min_length=1, alias="SARJ_OMNI_TTS_API_KEY")

class WorkerSettings(BaseSettings):
    sarj_omni: WorkerSarjOmniSettings
    slack_api_key: {text_type} | None = Field(default=None, alias="SLACK_API_KEY")
"""
_SETTINGS_MESSAGE = "Declare {name} with Pydantic {preferred} to mask the credential in settings output."
_MODEL_MESSAGE = "Use Pydantic {preferred} for {name} to mask the validated credential by default."


@final
class PreferSecretFieldType(ProjectRule):
    id = "prefer-secret-field-type"
    code = "SARJ613"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Use Pydantic secret types for credential fields.",
        rationale="Plain credential fields expose their values in model representations and default JSON serialization. SecretStr and SecretBytes mask those values after validation.",
        remediation="Use SecretStr for text credentials and SecretBytes for byte credentials. Use get_secret_value() at boundaries that need the raw credential and preserve any required wire format explicitly.",
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reports errors on source-resolved Pydantic BaseSettings and Pydantic models directly annotated as their fields in the same module. Other source-resolved Pydantic model findings are warnings. Check the serialization contract before changing a field in a wire schema or database row.",
            "Uses the shared credential vocabulary on field names. Names such as page tokens and token counts are excluded. Naming can still match public values, hashes, or references.",
            "Only annotated instance fields declared directly in module-level models are inspected. Inherited fields are reported at their declaration. Dataclasses, function parameters, generated files, tests, and already typed credentials are excluded.",
            "Masking covers validated values. Settings classes can also use hide_input_in_errors to mask raw inputs on validation errors.",
            "SARJ613 takes precedence over SARJ530 at the same field. An exact SARJ613 suppression lets SARJ530 report the field.",
        ),
        examples=(
            RuleExample(
                example_id="plaintext-model-credential",
                title="Worker settings expose their Omni and Slack API keys",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.python(
                        "app/settings.py",
                        _WORKER_SETTINGS.format(type_import="", text_type="str"),
                    ),
                ),
                focus_path=PurePosixPath("app/settings.py"),
                expected_count=2,
                public=True,
            ),
            RuleExample(
                example_id="masked-settings-credential",
                title="Worker settings mask their Omni and Slack API keys",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.python(
                        "app/settings.py",
                        _WORKER_SETTINGS.format(type_import=", SecretStr", text_type="SecretStr"),
                    ),
                ),
                focus_path=PurePosixPath("app/settings.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        tree = context.tree
        if tree is None or context.generated or is_test_path(context.path):
            return []
        secret_names = {
            field.target.id
            for field in context.nodes(ast.AnnAssign)
            if isinstance(field.target, ast.Name) and is_secret_name(field.target.id)
        }
        if not secret_names:
            return []
        contracts = DeclaredContracts(context)
        origins = AnnotationOrigins(context)
        models = tuple(_pydantic_models(tree, contracts))
        settings_declarations = _settings_declarations(models, contracts)
        findings: list[Diagnostic] = []
        for model in models:
            severity, message = (
                (Severity.ERROR, _SETTINGS_MESSAGE)
                if model.declaration in settings_declarations
                else (Severity.WARNING, _MODEL_MESSAGE)
            )
            for name, field in contracts.model_fields(model).items():
                if name not in secret_names or context.suppressions.is_suppressed(field.lineno, self.code):
                    continue
                preferred = _secret_type(field, origins)
                if preferred is not None:
                    findings.append(
                        Diagnostic(
                            context.path,
                            field.lineno,
                            field.col_offset + 1,
                            self.code,
                            message.format(name=name, preferred=preferred),
                            severity=severity,
                        )
                    )
        return findings


def _settings_declarations(models: tuple[DeclaredClass, ...], contracts: DeclaredContracts) -> set[ast.ClassDef]:
    settings = tuple(
        model
        for model in models
        if contracts.class_type(ast.Name(id=model.declaration.name)) == model
        and contracts.inherits(model, SETTINGS_BASES)
    )
    groups = {
        child.declaration
        for owner in settings
        for field in contracts.model_fields(owner).values()
        if (child := contracts.annotation(field.annotation)) is not None and child.unit.path == owner.unit.path
    }
    return groups | {model.declaration for model in settings}


def _pydantic_models(tree: ast.Module, contracts: DeclaredContracts) -> Iterator[DeclaredClass]:
    unit = contracts.unit
    if unit is None:
        return
    for declaration in tree.body:
        if not isinstance(declaration, ast.ClassDef) or not declaration.bases:
            continue
        model = DeclaredClass(unit, declaration)
        if value_model(model, contracts, include_settings=True, include_dataclasses=False):
            yield model


def _secret_type(field: ast.AnnAssign, origins: AnnotationOrigins) -> str | None:
    members = tuple(
        member
        for member in origins.context.annotation_semantics.transparent_members(field.annotation)
        if not (isinstance(member, ast.Constant) and member.value is None)
    )
    match members:
        case (ast.Name(id=("str" | "bytes") as carrier) as member,) if origins.builtin(
            member, carrier, field.annotation
        ):
            return "SecretStr" if carrier == "str" else "SecretBytes"
        case _:
            return None
