from __future__ import annotations

import ast
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext


_CALLS: Final = frozenset({"pydantic.Field", "pydantic.fields.Field"})
_EXAMPLE_KEYS: Final = frozenset({"example", "examples"})
_MESSAGE = (
    "`json_schema_extra` of this field carries `{key}`. Field examples have one home, `Field(examples=[...])`, which "
    "OpenAPI tooling and readers look at; a second copy in `json_schema_extra` can disagree with it."
)
_BAD = (
    "from pydantic import BaseModel, Field\n"
    "class Greeting(BaseModel):\n"
    "    text: str = Field(json_schema_extra={'examples': ['hello']})\n"
)
_GOOD = "from pydantic import BaseModel, Field\nclass Greeting(BaseModel):\n    text: str = Field(examples=['hello'])\n"


@final
class NoJsonSchemaExampleValues(Rule):
    id = "no-json-schema-example-values"
    code = "SARJ685"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Do not carry field example values in Pydantic json_schema_extra; use Field(examples=).",
        rationale=(
            "Pydantic copies `examples` given to `Field` and `examples` hidden in `json_schema_extra` into the schema "
            "the same way and validates neither, so the second spelling adds no checking. It does give one field two "
            "places that can hold examples, and when both are present the `json_schema_extra` copy silently replaces "
            "the other in the generated schema."
        ),
        remediation=(
            "Move the values to `Field(examples=[...])` and keep the field's `json_schema_extra` free of `example` and "
            "`examples` keys."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reported are `json_schema_extra` arguments of source-proven Pydantic `Field` calls whose value is a "
                "dict literal or `dict(...)` call with an `example` or `examples` key. Model-level examples (a "
                "`ConfigDict` or `SettingsConfigDict` `json_schema_extra`, class keywords, `model_config` dicts or an "
                "inner `Config` class) are not reported: they describe a whole model and have no `Field` equivalent."
            ),
            (
                "Callable `json_schema_extra` values and dicts built elsewhere are not inspected. Neither spelling is "
                "validated against the field type, so this rule does not check the values."
            ),
            "Tests and generated files are excluded.",
        ),
        examples=(
            RuleExample(
                example_id="examples-in-schema-extra",
                title="Examples are placed in json_schema_extra",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("app/models.py", _BAD),),
                focus_path=PurePosixPath("app/models.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="field-examples",
                title="Examples use the Field examples argument",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python("app/models.py", _GOOD),),
                focus_path=PurePosixPath("app/models.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.tree is None
            or context.generated
            or is_test_path(context.path)
            or "json_schema_extra" not in context.symbol_source
        ):
            return []
        findings: list[Diagnostic] = []
        for node, key in _example_extras(context):
            if context.suppressions.is_suppressed(node.lineno, self.code):
                continue
            findings.append(
                Diagnostic(
                    context.path,
                    node.lineno,
                    node.col_offset + 1,
                    self.code,
                    _MESSAGE.format(key=key),
                    severity=Severity.WARNING,
                )
            )
        return sorted(findings, key=lambda item: item.line)


def _example_extras(context: PythonFileContext) -> Iterator[tuple[ast.expr, str]]:
    for call in context.nodes(ast.Call):
        if context.module_imports.resolved_qualified_name(call.func) in _CALLS:
            for keyword in call.keywords:
                if keyword.arg == "json_schema_extra" and (key := _example_key(keyword.value)) is not None:
                    yield keyword.value, key


def _example_key(value: ast.expr) -> str | None:
    match value:
        case ast.Dict(keys=keys):
            names = [key.value for key in keys if isinstance(key, ast.Constant) and isinstance(key.value, str)]
        case ast.Call(func=ast.Name(id="dict"), keywords=keywords):
            names = [keyword.arg for keyword in keywords if keyword.arg is not None]
        case _:
            return None
    return next((name for name in names if name in _EXAMPLE_KEYS), None)
