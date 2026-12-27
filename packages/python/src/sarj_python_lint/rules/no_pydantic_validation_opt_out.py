from __future__ import annotations

from typing import TYPE_CHECKING, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._pydantic_strictness import validation_opt_outs


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rule_base import Diagnostic


@final
class NoPydanticValidationOptOut(Rule):
    id = "no-pydantic-validation-opt-out"
    code = "SARJ614"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Report Pydantic strict-validation opt-outs.",
        rationale="Lax field, schema, or call settings can coerce a value even when the surrounding Pydantic model uses strict validation.",
        remediation=(
            "Remove explicit lax overrides to keep the enclosing validation policy, "
            "or narrow the opt-out to a field whose wire form needs lax parsing. "
            "Set strict=True in the validate_call or TypeAdapter configuration, or at the adapter validation call."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks import-proven Field, ConfigDict, Annotated Strict metadata, and explicit lax configuration on source-proven Pydantic classes. Model defaults are a model-level choice.",
            "Accepts Field(strict=False) on string enums, UUIDs, NewTypes over them, containers of them, and frozenset, set or tuple fields of strings, where lax validation only parses the canonical string or list form.",
            "Checks lax validate_call configuration and TypeAdapter defaults for known coercive built-in and standard library schemas. Strict direct uses and equivalent JSON-only uses of string and JsonValue schemas are accepted.",
            "Checks strict=False on native validation methods of models (including RootModel) and adapters, called directly or bound with functools.partial. Follows direct model imports from local source and declared workspace dependencies. Dynamic configuration, indirect method aliases, generated files, and tests are excluded.",
        ),
        examples={
            "lax-field": RuleExample(
                title="A field can opt out of strict model validation",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/models.py": "from pydantic import BaseModel, Field\n\n"
                    "class RetryPolicy(BaseModel, strict=True):\n    attempts: int = Field(strict=False)\n"
                },
                focus_path="app/models.py",
                expected_count=1,
                public=True,
            ),
            "inherits-field-strictness": RuleExample(
                title="The field inherits the model's strict validation",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/models.py": "from pydantic import BaseModel\n\n"
                    "class RetryPolicy(BaseModel, strict=True):\n    attempts: int\n"
                },
                focus_path="app/models.py",
                expected_count=0,
                public=True,
            ),
            "wire-form-field": RuleExample(
                title="A string enum field accepts its stored string value",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/models.py": "from enum import StrEnum\nfrom typing import Annotated\n\n"
                    "from pydantic import BaseModel, Field\n\n"
                    "class Status(StrEnum):\n    ACTIVE = 'active'\n\n"
                    "class Row(BaseModel, strict=True):\n    status: Annotated[Status, Field(strict=False)]\n"
                },
                focus_path="app/models.py",
                expected_count=0,
            ),
            "lax-adapter-call": RuleExample(
                scenario="adapter-validation",
                title="An adapter uses lax validation by default",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/models.py": "from pydantic import TypeAdapter\n\n"
                    "def parse_attempt(value: str | int) -> int:\n"
                    "    return TypeAdapter(int).validate_python(value)\n"
                },
                focus_path="app/models.py",
                expected_count=1,
                public=True,
            ),
            "strict-adapter-call": RuleExample(
                scenario="adapter-validation",
                title="An adapter can require strict validation at the call",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/models.py": "from pydantic import TypeAdapter\n\n"
                    "def parse_attempt(value: str | int) -> int:\n"
                    "    return TypeAdapter(int).validate_python(value, strict=True)\n"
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
        symbols = context.symbol_source
        explicit_override = "strict" in symbols and "False" in symbols
        validation_default = "pydantic" in symbols and any(
            signal in symbols for signal in ("Strict", "TypeAdapter", "validate_call")
        )
        if (
            not (explicit_override or validation_default)
            or is_test_path(context.path)
            or context.generated
            or context.tree is None
        ):
            return []
        return sorted(
            (
                finding
                for finding in validation_opt_outs(context, self.code)
                if not context.suppressions.is_suppressed(finding.line, self.code)
            ),
            key=lambda item: (item.line, item.col),
        )
