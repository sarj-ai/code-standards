from __future__ import annotations

import ast
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, ClassVar, Final, final, override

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
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._warning_sites import is_pydantic_model, warning_diagnostics


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_PARTIAL_SUFFIXES: Final = ("Patch", "Update", "Write", "Upsert")
_MESSAGE = (
    "This partial-update field is nullable but defaults to False, so an omitted value reads as an explicit False. "
    "Default it to None and write only fields that were set."
)
_PATCH = """\
from pydantic import BaseModel


class SettingsPatch(BaseModel):
    name: str | None = None
    notify: bool | None = False
"""
_UNSET = """\
from pydantic import BaseModel


class SettingsPatch(BaseModel):
    name: str | None = None
    notify: bool | None = None
"""


@final
class NoFalseDefaultInPatchModel(Rule):
    id = "no-false-default-in-patch-model"
    code = "SARJ670"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Default nullable booleans on partial-update models to None.",
        rationale=(
            "A Patch, Update, Write or Upsert model distinguishes a field the caller omitted from one the caller set. "
            "A nullable boolean that defaults to False makes every omitted field look like an explicit False, so a "
            "partial write silently turns the stored flag off."
        ),
        remediation=(
            "Default the field to None and build the stored change from model_fields_set or "
            "model_dump(exclude_unset=True). If False is the stored default, apply it where the row is created."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only classes whose name ends in Patch, Update, Write or Upsert and whose base chain reaches a Pydantic model through imports or same-file classes are checked.",
            "The annotation, or the first argument of Annotated, must be a nullable bool written as bool | None, None | bool, Optional[bool] or Union[bool, None], and the default must be the literal False or Field(default=False) or Field(False).",
            "The rule cannot see how the model is later written, so it does not confirm that the stored write ignores unset fields.",
            "Tests, test support and generated files are excluded.",
        ),
        examples=(
            RuleExample(
                example_id="nullable-bool-defaults-false",
                title="An omitted flag reads as an explicit False",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("app/schemas.py", _PATCH),),
                focus_path=PurePosixPath("app/schemas.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="nullable-bool-defaults-none",
                title="An omitted flag stays unset",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python("app/schemas.py", _UNSET),),
                focus_path=PurePosixPath("app/schemas.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            "False" not in context.symbol_source
            or context.tree is None
            or context.generated
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        sites: list[ast.stmt] = []
        for model in context.nodes(ast.ClassDef):
            if model.name.endswith(_PARTIAL_SUFFIXES) and is_pydantic_model(model, context):
                sites.extend(
                    field
                    for field in model.body
                    if isinstance(field, ast.AnnAssign)
                    and _nullable_bool(field.annotation, context)
                    and _false_default(field.value, context)
                )
        return warning_diagnostics(context, self.code, _MESSAGE, sites)


def _nullable_bool(annotation: ast.expr, context: PythonFileContext) -> bool:
    match annotation:
        case ast.Subscript(value=head, slice=ast.Tuple(elts=[inner, *_])) if _typing_name(head, context) == "Annotated":
            return _nullable_bool(inner, context)
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            return {_kind(left), _kind(right)} == {"bool", "none"}
        case ast.Subscript(value=head, slice=ast.Tuple(elts=[first, second])):
            return _typing_name(head, context) == "Union" and {_kind(first), _kind(second)} == {"bool", "none"}
        case ast.Subscript(value=head, slice=inner):
            return _typing_name(head, context) == "Optional" and _kind(inner) == "bool"
        case _:
            return False


def _kind(node: ast.expr) -> str:
    match node:
        case ast.Constant(value=None):
            return "none"
        case ast.Name(id="bool"):
            return "bool"
        case _:
            return ""


def _typing_name(node: ast.expr, context: PythonFileContext) -> str | None:
    qualified = context.imports.resolved_qualified_name(node)
    return qualified.removeprefix("typing.") if qualified is not None and qualified.startswith("typing.") else None


def _false_default(value: ast.expr | None, context: PythonFileContext) -> bool:
    match value:
        case ast.Constant(value=False):
            return True
        case ast.Call(func=func, args=[ast.Constant(value=False)], keywords=[]) if (
            context.imports.resolved_qualified_name(func) in {"pydantic.Field", "pydantic.fields.Field"}
        ):
            return True
        case ast.Call(func=func, args=[], keywords=keywords):
            qualified = context.imports.resolved_qualified_name(func)
            return qualified in {"pydantic.Field", "pydantic.fields.Field"} and any(
                keyword.arg == "default" and isinstance(keyword.value, ast.Constant) and keyword.value.value is False
                for keyword in keywords
            )
        case _:
            return False
