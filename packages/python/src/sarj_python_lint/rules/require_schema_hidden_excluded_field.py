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
from sarj_python_lint.rules._api_contract import is_checkable


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_FIELD_SOURCES: Final = frozenset({"pydantic", "pydantic.fields"})
_SKIP_SOURCES: Final = frozenset({"pydantic", "pydantic.json_schema"})
_NO_SCHEMA_TYPES: Final = frozenset(
    {"Callable", "Awaitable", "Coroutine", "Exception", "BaseException", "type", "Type", "Generator", "AsyncIterator"}
)
_MESSAGE = (
    "`Field(exclude=True)` keeps this field out of serialized output but not out of the JSON schema, so generated "
    "clients still see it. Annotate it with `SkipJsonSchema[...]`, or store the value in a private attribute."
)
_BAD = (
    "from pydantic import BaseModel, Field\n"
    "class Ticket(BaseModel):\n"
    "    internal_note: str | None = Field(default=None, exclude=True)\n"
)
_GOOD = (
    "from pydantic import BaseModel, Field\n"
    "from pydantic.json_schema import SkipJsonSchema\n"
    "class Ticket(BaseModel):\n"
    "    internal_note: SkipJsonSchema[str | None] = Field(default=None, exclude=True)\n"
)


@final
class RequireSchemaHiddenExcludedField(Rule):
    id = "require-schema-hidden-excluded-field"
    code = "SARJ693"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="A Pydantic field declared with `exclude=True` is also hidden from the JSON schema.",
        rationale=(
            "`exclude=True` only changes serialization. The field still appears in the generated OpenAPI schema, so "
            "clients are generated with a property the server never returns or never accepts as documented. "
            "`SkipJsonSchema` removes it from the schema, and a private attribute is not a field at all."
        ),
        remediation=(
            "Wrap the annotation in `SkipJsonSchema[...]` (from `pydantic.json_schema`) or move the value to a "
            "`PrivateAttr`."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports class-body annotated fields whose value is `Field(..., exclude=True)` or whose `Annotated` "
                "metadata contains that call, imported from pydantic. The field is accepted when its annotation "
                "contains `SkipJsonSchema`."
            ),
            (
                "Fields typed as a callable, coroutine, type object or exception are skipped, because a JSON schema "
                "cannot describe them. A schema hidden by `json_schema_extra`, a model-level schema hook or a custom `GenerateJsonSchema` "
                "is not recognized. A `Field` bound under another module is not resolved."
            ),
            "Tests and generated files are excluded.",
        ),
        examples=(
            RuleExample(
                example_id="excluded-visible-in-schema",
                title="An excluded field still appears in the schema",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("app/models.py", _BAD),),
                focus_path=PurePosixPath("app/models.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="excluded-and-schema-hidden",
                title="The excluded field is also skipped in the schema",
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
        if not is_checkable(context) or "exclude" not in context.symbol_source:
            return []
        return [
            Diagnostic(context.path, node.lineno, node.col_offset + 1, self.code, _MESSAGE, severity=Severity.WARNING)
            for node in context.nodes(ast.AnnAssign)
            if _is_reportable(node, context) and not context.suppressions.is_suppressed(node.lineno, self.code)
        ]


def _is_reportable(node: ast.AnnAssign, context: PythonFileContext) -> bool:
    return (
        isinstance(context.parents.get(node), ast.ClassDef)
        and _excludes(node, context)
        and not _skips_schema(node.annotation, context)
        and not _has_no_schema(node.annotation)
    )


def _excludes(node: ast.AnnAssign, context: PythonFileContext) -> bool:
    parts = [part for part in (node.value, *ast.walk(node.annotation)) if part is not None]
    return any(_is_excluding_field(part, context) for part in parts)


def _is_excluding_field(node: ast.AST, context: PythonFileContext) -> bool:
    return (
        isinstance(node, ast.Call)
        and context.imports.resolves(node.func, sources=_FIELD_SOURCES, symbol="Field")
        and _sets_exclude(node)
    )


def _sets_exclude(node: ast.Call) -> bool:
    return any(
        keyword.arg == "exclude" and isinstance(keyword.value, ast.Constant) and keyword.value.value is True
        for keyword in node.keywords
    )


def _skips_schema(annotation: ast.expr, context: PythonFileContext) -> bool:
    return any(
        isinstance(node, (ast.Name, ast.Attribute))
        and context.imports.resolves(node, sources=_SKIP_SOURCES, symbol="SkipJsonSchema")
        for node in ast.walk(annotation)
    )


def _has_no_schema(annotation: ast.expr) -> bool:
    names = (
        node.id if isinstance(node, ast.Name) else node.attr
        for node in ast.walk(annotation)
        if isinstance(node, (ast.Name, ast.Attribute))
    )
    return any(name in _NO_SCHEMA_TYPES or name.endswith(("Exception", "Error")) for name in names)
