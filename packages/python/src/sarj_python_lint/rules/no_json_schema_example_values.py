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
from sarj_python_lint.rules._model_scope import pydantic_models
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext


_CALLS: Final = frozenset(
    {
        "pydantic.Field",
        "pydantic.fields.Field",
        "pydantic.ConfigDict",
        "pydantic.config.ConfigDict",
        "pydantic_settings.SettingsConfigDict",
        "pydantic_settings.main.SettingsConfigDict",
    }
)
_EXAMPLE_KEYS: Final = frozenset({"example", "examples"})
_MESSAGE = (
    "`json_schema_extra` carries `{key}`. Hand-written example values drift from the model and are not validated; "
    "use `Field(examples=[...])` for a field, or build documentation examples from a validated instance."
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
        summary="Do not carry example values in Pydantic json_schema_extra.",
        rationale=(
            "Values placed in `json_schema_extra` are copied into the schema without validation, so they go stale "
            "when the field type or constraints change and can advertise values the API rejects."
        ),
        remediation=(
            "Use `Field(examples=[...])` for field examples, and keep other schema extras free of `example` and "
            "`examples` keys."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reported are `json_schema_extra` arguments of source-proven Pydantic `Field`, `ConfigDict` and "
                "`SettingsConfigDict` calls, and `json_schema_extra` class keywords or `model_config` dict entries of "
                "same-file Pydantic models, whose value is a dict literal or `dict(...)` call with an `example` or "
                "`examples` key."
            ),
            (
                "Callable `json_schema_extra` values and dicts built elsewhere are not inspected. Functions that "
                "synthesize example values from annotations are not detected."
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
            yield from _extras(call.keywords)
    for model in pydantic_models(context).values():
        yield from _extras(model.node.keywords)
        for statement in model.node.body:
            if isinstance(statement, ast.Assign | ast.AnnAssign) and _assigns_config(statement):
                yield from _dict_extras(statement.value)


def _extras(keywords: list[ast.keyword]) -> Iterator[tuple[ast.expr, str]]:
    for keyword in keywords:
        if keyword.arg == "json_schema_extra" and (key := _example_key(keyword.value)) is not None:
            yield keyword.value, key


def _dict_extras(value: ast.expr | None) -> Iterator[tuple[ast.expr, str]]:
    if not isinstance(value, ast.Dict):
        return
    for name, item in zip(value.keys, value.values, strict=True):
        if isinstance(name, ast.Constant) and name.value == "json_schema_extra" and (key := _example_key(item)):
            yield item, key


def _assigns_config(statement: ast.Assign | ast.AnnAssign) -> bool:
    targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
    return any(isinstance(target, ast.Name) and target.id == "model_config" for target in targets)


def _example_key(value: ast.expr) -> str | None:
    match value:
        case ast.Dict(keys=keys):
            names = [key.value for key in keys if isinstance(key, ast.Constant) and isinstance(key.value, str)]
        case ast.Call(func=ast.Name(id="dict"), keywords=keywords):
            names = [keyword.arg for keyword in keywords if keyword.arg is not None]
        case _:
            return None
    return next((name for name in names if name in _EXAMPLE_KEYS), None)
