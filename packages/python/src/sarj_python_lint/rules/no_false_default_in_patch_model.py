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


_PARTIAL_SUFFIXES: Final = (
    "Patch",
    "Update",
    "Write",
    "Upsert",
    "PatchRequest",
    "UpdateRequest",
    "WriteRequest",
    "UpsertRequest",
)
_FIELD: Final = frozenset({"pydantic.Field", "pydantic.fields.Field"})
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
            "Only classes whose name ends in Patch, Update, Write or Upsert (optionally followed by Request), whose base chain reaches a Pydantic model through imports or same-file classes (subscripted bases such as Base[int] included), and whose fields all have a default are checked. A patch model with a required field, such as an identifier, is not checked, which keeps noun models like SoftwareUpdate quiet.",
            "The annotation, quoted or not, or the first argument of Annotated, must be a nullable bool written as bool | None, None | bool, Optional[bool] or Union[bool, None] (typing or typing_extensions), and the default must be the literal False, Field(default=False) or Field(False), either assigned or inside Annotated metadata.",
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
        sites = [site for model in context.nodes(ast.ClassDef) for site in _false_default_fields(model, context)]
        return warning_diagnostics(context, self.code, _MESSAGE, sites)


def _false_default_fields(model: ast.ClassDef, context: PythonFileContext) -> list[ast.stmt]:
    if not (model.name.endswith(_PARTIAL_SUFFIXES) and is_pydantic_model(model, context)):
        return []
    fields = [field for field in model.body if isinstance(field, ast.AnnAssign)]
    if any(_default(field, context) is None for field in fields):
        return []
    return [
        field
        for field in fields
        if _nullable_bool(field.annotation, context) and _false_default(_default(field, context), context)
    ]


def _annotation(node: ast.expr) -> ast.expr:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        try:
            return ast.parse(node.value.strip(), mode="eval").body
        except SyntaxError:
            return node
    return node


def _default(field: ast.AnnAssign, context: PythonFileContext) -> ast.expr | None:
    if field.value is not None:
        return field.value
    match _annotation(field.annotation):
        case ast.Subscript(value=head, slice=ast.Tuple(elts=[_, *metadata])) if (
            _typing_name(head, context) == "Annotated"
        ):
            return next(
                (
                    item
                    for item in metadata
                    if isinstance(item, ast.Call) and context.imports.resolved_qualified_name(item.func) in _FIELD
                ),
                None,
            )
        case _:
            return None


def _nullable_bool(annotation: ast.expr, context: PythonFileContext) -> bool:
    match _annotation(annotation):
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
    if qualified is None:
        return None
    for prefix in ("typing.", "typing_extensions."):
        if qualified.startswith(prefix):
            return qualified.removeprefix(prefix)
    return None


def _false_default(value: ast.expr | None, context: PythonFileContext) -> bool:
    match value:
        case ast.Constant(value=False):
            return True
        case ast.Call(func=func, args=args, keywords=keywords) if (
            context.imports.resolved_qualified_name(func) in _FIELD
        ):
            if args:
                return isinstance(args[0], ast.Constant) and args[0].value is False
            return any(
                keyword.arg == "default" and isinstance(keyword.value, ast.Constant) and keyword.value.value is False
                for keyword in keywords
            )
        case _:
            return False
