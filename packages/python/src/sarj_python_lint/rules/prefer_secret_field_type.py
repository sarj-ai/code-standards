from __future__ import annotations

import ast
from typing import TYPE_CHECKING, Literal, final, override

from sarj_python_lint._secret_names import is_secret_name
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
from sarj_python_lint.rules._declared_contracts import SETTINGS_BASES, DeclaredClass, DeclaredContracts
from sarj_python_lint.rules._hidden_repr_fix import hidden_repr_fixes
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._value_models import value_model


if TYPE_CHECKING:
    from collections.abc import Iterator, Set as AbstractSet

    from sarj_python_lint._file_context import PythonFileContext


type _SecretType = Literal["SecretStr", "SecretBytes"]

_WORKER_SETTINGS = """from pydantic import BaseModel, Field{type_import}
from pydantic_settings import BaseSettings

class WorkerSarjOmniSettings(BaseModel):
    api_key: {text_type} = Field(min_length=1, alias="SARJ_OMNI_TTS_API_KEY")

class WorkerSettings(BaseSettings):
    sarj_omni: WorkerSarjOmniSettings
    slack_api_key: {text_type} | None = Field(default=None, alias="SLACK_API_KEY")
"""
_DATACLASS_EXAMPLE = """from dataclasses import dataclass{imports}

@dataclass(frozen=True)
class AcquiredToken:
    access_token: str{default}
"""
_SETTINGS_MESSAGE = "Declare {name} with Pydantic {preferred} to mask the credential in settings output."
_MODEL_MESSAGE = "Use Pydantic {preferred} for {name} to mask the validated credential by default."
_DATACLASS_MESSAGE = (
    "Declare {name} with field(repr=False), or {preferred}, so the dataclass repr does not print the credential."
)
_DATACLASSES = frozenset({"dataclasses"})
_PUBLIC_VALUE_SUFFIXES = frozenset(
    {"hash", "digest", "fingerprint", "url", "uri", "endpoint", "prefix", "hasher", "version"}
)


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
        autofix=AutofixPolicy.SUGGESTION,
        limitations=(
            "Reports errors on source-resolved Pydantic BaseSettings and Pydantic models directly annotated as their fields in the same module. Other source-resolved Pydantic model findings are warnings. Check the serialization contract before changing a field in a wire schema or database row.",
            "Uses the shared credential vocabulary on field names. Page tokens, token counts, digests, endpoints, visible prefixes, hasher and version fields are excluded.",
            "Only annotated instance fields declared directly in module-level models are inspected. Inherited fields are reported at their declaration. Function parameters, generated files, tests, and already typed credentials are excluded.",
            "Module-level standard-library dataclasses receive a warning unless the field or the decorator sets repr=False.",
            "A suggestion, never applied by a bulk fix, adds `repr=False` to a dataclass field. It needs a constant default, no default, or an existing `field(...)` call with plain keywords. It is not offered in `__init__.py`, when the class has bases, keywords, another decorator, `__slots__` or its own `__repr__`, when the class names the field again, or when `field` could mean something else in the file. Check that no cache key, comparison or parser uses the repr. Pydantic fields get no suggestion because callers must read a secret type with get_secret_value().",
            "Masking covers validated values. Settings classes can also use hide_input_in_errors to mask raw inputs on validation errors.",
            "SARJ613 takes precedence over SARJ530 at the same field. An exact SARJ613 suppression lets SARJ530 report the field.",
        ),
        examples={
            "plaintext-model-credential": RuleExample(
                title="Worker settings expose their Omni and Slack API keys",
                outcome=ExampleOutcome.MATCH,
                files={"app/settings.py": _WORKER_SETTINGS.format(type_import="", text_type="str")},
                focus_path="app/settings.py",
                expected_count=2,
                public=True,
            ),
            "dataclass-credential": RuleExample(
                scenario="dataclass-credential",
                title="A dataclass prints its access token",
                outcome=ExampleOutcome.MATCH,
                files={"app/auth.py": _DATACLASS_EXAMPLE.format(imports="", default="")},
                focus_path="app/auth.py",
                expected_count=1,
            ),
            "hidden-dataclass-credential": RuleExample(
                scenario="dataclass-credential",
                title="A dataclass hides its access token",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/auth.py": _DATACLASS_EXAMPLE.format(imports=", field", default=" = field(repr=False)")},
                focus_path="app/auth.py",
                expected_count=0,
            ),
            "masked-settings-credential": RuleExample(
                title="Worker settings mask their Omni and Slack API keys",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/settings.py": _WORKER_SETTINGS.format(type_import=", SecretStr", text_type="SecretStr")},
                focus_path="app/settings.py",
                expected_count=0,
                public=True,
            ),
        },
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
            if isinstance(field.target, ast.Name)
            and is_secret_name(field.target.id)
            and field.target.id.lower().rsplit("_", 1)[-1] not in _PUBLIC_VALUE_SUFFIXES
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
        findings.extend(_dataclass_findings(tree, secret_names, origins, self.code))
        return findings


def _dataclass_findings(
    tree: ast.Module, secret_names: AbstractSet[str], origins: AnnotationOrigins, code: str
) -> Iterator[Diagnostic]:
    context = origins.context
    for declaration in _shown_dataclasses(tree, context):
        for field in declaration.body:
            match field:
                case ast.AnnAssign(target=ast.Name(id=name), value=value) if name in secret_names and not _hides_repr(
                    value
                ):
                    preferred = _secret_type(field, origins)
                case _:
                    continue
            if preferred is not None and not context.suppressions.is_suppressed(field.lineno, code):
                yield Diagnostic(
                    context.path,
                    field.lineno,
                    field.col_offset + 1,
                    code,
                    _DATACLASS_MESSAGE.format(name=name, preferred=preferred),
                    severity=Severity.WARNING,
                    fixes=hidden_repr_fixes(field, declaration, context),
                )


def _shown_dataclasses(tree: ast.Module, context: PythonFileContext) -> Iterator[ast.ClassDef]:
    for declaration in tree.body:
        if not isinstance(declaration, ast.ClassDef):
            continue
        decorators = [
            decorator
            for decorator in declaration.decorator_list
            if context.module_imports.resolves(
                decorator.func if isinstance(decorator, ast.Call) else decorator,
                sources=_DATACLASSES,
                symbol="dataclass",
            )
        ]
        if len(decorators) == 1 and not _hides_repr(decorators[0]):
            yield declaration


def _hides_repr(call: ast.expr | None) -> bool:
    match call:
        case ast.Call(keywords=keywords):
            return any(
                keyword.arg == "repr" and isinstance(keyword.value, ast.Constant) and keyword.value.value is False
                for keyword in keywords
            )
        case _:
            return False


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


def _secret_type(field: ast.AnnAssign, origins: AnnotationOrigins) -> _SecretType | None:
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
