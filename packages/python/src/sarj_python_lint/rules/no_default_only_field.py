import ast
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Fix,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
    TextEdit,
)
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import root_name
from sarj_python_lint.rules._attribute_writes import attribute_writes
from sarj_python_lint.rules._imports import ambiguous_import_names
from sarj_python_lint.rules._model_scope import field_statements, is_none
from sarj_python_lint.rules._one_line import on_one_line


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_PATH: Final = "settings.py"
_MODEL: Final = """\
from pydantic import BaseModel, Field


class RetryPolicy(BaseModel):
    attempts: int = Field(default=3, ge=1)
"""
_BASES: Final = frozenset(
    {
        "pydantic.BaseModel",
        "pydantic.main.BaseModel",
        "pydantic_settings.BaseSettings",
        "pydantic_settings.main.BaseSettings",
    }
)
_FIELDS: Final = frozenset({"pydantic.Field", "pydantic.fields.Field"})
_SCALARS: Final = frozenset({"str", "bool", "int", "float"})


@final
class NoDefaultOnlyField(Rule):
    id = "no-default-only-field"
    code = "SARJ820"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Assign simple Pydantic defaults directly.",
        rationale=(
            "When every default uses `Field`, a reader has to inspect each call to find the fields with bounds, "
            "aliases or descriptions. A plain assignment gives a Pydantic model the same literal default."
        ),
        remediation=(
            "Write `attempts: int = 3` for a simple default. Keep `Field` for constraints, metadata and factories. "
            "Remove the import if this was its last use."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SUGGESTION,
        limitations=(
            (
                "Checks public fields of undecorated top-level classes directly inheriting BaseModel or BaseSettings. "
                "Only single-line calls with one literal default matching str, int, float or bool are considered. "
                "The annotation can also allow None with `| None`."
            ),
            (
                "Skips names read in the class body. Review the suggestion for custom namespace inspection or tooling "
                "that requires explicit Field calls. Automatic fixes leave these calls alone."
            ),
        ),
        examples={
            "literal": RuleExample(
                title="A plain default wrapped in Field",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _MODEL.replace(", ge=1", "")},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "constraint": RuleExample(
                title="Field also specifies a lower bound",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _MODEL},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.path.suffix == ".pyi"
            or context.tree is None
            or context.generated
            or "Field" not in context.symbol_source
        ):
            return []
        writes = attribute_writes(context.tree)
        if writes is None or not writes.isdisjoint({"Field", "BaseModel", "BaseSettings"}):
            return []
        ambiguous = ambiguous_import_names(context)
        if "*" in ambiguous or context.dynamic_namespace:
            return []
        findings: list[Diagnostic] = []
        for model in context.tree.body:
            if isinstance(model, ast.ClassDef) and _direct_model(model, context, ambiguous):
                findings.extend(self._model_fields(model, context, ambiguous))
        return findings

    def _model_fields(
        self, model: ast.ClassDef, context: PythonFileContext, ambiguous: frozenset[str]
    ) -> list[Diagnostic]:
        reads = {node.id for node in walk_ast(model) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)}
        findings: list[Diagnostic] = []
        for field in field_statements(model):
            if not isinstance(field.target, ast.Name) or field.target.id in reads:
                continue
            call = field.value
            if not isinstance(call, ast.Call) or call.end_col_offset is None:
                continue
            default = _literal(call, field.annotation, context, ambiguous)
            if default is not None and not context.suppressions.is_suppressed(call.lineno, self.code):
                findings.append(self._diagnostic(context, call, default, call.end_col_offset))
        return findings

    def _diagnostic(self, context: PythonFileContext, call: ast.Call, default: ast.Constant, end: int) -> Diagnostic:
        edit = TextEdit(call.lineno, call.col_offset + 1, call.lineno, end + 1, on_one_line(default, context.source))
        return Diagnostic(
            path=context.path,
            line=call.lineno,
            col=call.col_offset + 1,
            code=self.code,
            message="Assign the literal directly. This Field call only supplies a default.",
            severity=Severity.WARNING,
            fixes=(
                Fix(
                    "Assign the default directly", AutofixPolicy.SUGGESTION, python_source_hash(context.source), (edit,)
                ),
            ),
        )


def _direct_model(model: ast.ClassDef, context: PythonFileContext, ambiguous: frozenset[str]) -> bool:
    if model.decorator_list or model.keywords or len(model.bases) != 1:
        return False
    base = model.bases[0]
    return root_name(base) not in ambiguous and context.imports.resolved_qualified_name(base) in _BASES


def _literal(
    call: ast.Call, annotation: ast.expr, context: PythonFileContext, ambiguous: frozenset[str]
) -> ast.Constant | None:
    if (
        call.end_lineno != call.lineno
        or root_name(call.func) in ambiguous
        or context.imports.resolved_qualified_name(call.func) not in _FIELDS
    ):
        return None
    match call:
        case ast.Call(args=[], keywords=[ast.keyword(arg="default", value=ast.Constant() as default)]):
            pass
        case ast.Call(args=[ast.Constant() as default], keywords=[]):
            pass
        case _:
            return None
    scalar = annotation
    optional = False
    if isinstance(annotation, ast.BinOp) and isinstance(annotation.op, ast.BitOr) and is_none(annotation.right):
        scalar = annotation.left
        optional = True
    if (
        not isinstance(scalar, ast.Name)
        or scalar.id not in _SCALARS
        or scalar.id in ambiguous
        or not context.imports.builtin_is_unshadowed(scalar.id)
    ):
        return None
    if type(default.value).__name__ == scalar.id or (optional and default.value is None):
        return default
    return None
