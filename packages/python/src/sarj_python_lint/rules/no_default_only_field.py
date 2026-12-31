import ast
from collections import Counter
from dataclasses import dataclass
import re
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
    from collections.abc import Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_PATH: Final = "settings.py"
_MODEL: Final = """\
from pydantic import BaseModel, Field


class RetryPolicy(BaseModel):
    attempts: int = Field(default=3, ge=1)
"""
_WRAPPED: Final = _MODEL + "    jitter: bool = Field(default=True)\n"
_DIRECT: Final = _MODEL + "    jitter: bool = True\n"
_BASES: Final = frozenset(
    {
        "pydantic.BaseModel",
        "pydantic.main.BaseModel",
        "pydantic_settings.BaseSettings",
        "pydantic_settings.main.BaseSettings",
    }
)
_FIELDS: Final = frozenset({"pydantic.Field", "pydantic.fields.Field"})
_CREDENTIAL_NAME: Final = re.compile(r"pas+wo?r?d|pass|pwd|token|secret", re.IGNORECASE)
_SUPPRESSES: Final = re.compile(r"#.*(?:ignore|noqa)", re.IGNORECASE)
_SUPPRESSES_A_REGION: Final = re.compile(r"#\s*(?:ruff|flake8)\s*:\s*(?:noqa|disable|file-ignore)", re.IGNORECASE)
_SCALARS: Final = frozenset({"str", "bool", "int", "float"})


@dataclass(frozen=True, slots=True)
class _WrappedField:
    name: str
    import_name: str
    call: ast.Call
    default: ast.Constant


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
        autofix=AutofixPolicy.SAFE,
        limitations=(
            (
                "Checks public fields of undecorated top-level classes directly inheriting BaseModel or BaseSettings. "
                "Only single-line calls with one literal default matching str, int, float or bool are considered. "
                "The annotation can also allow None with `| None`."
            ),
            (
                "Skips names read in the class body. Suppress the rule where custom namespace inspection or tooling "
                "requires explicit Field calls."
            ),
            (
                "Safe autofix replaces the call. It stays a suggestion when no other use of the `Field` import would be "
                "left, when a comment on that line, on the line above or for a whole region silences another check, "
                "when the default is positional, which type checkers read as a required field, and for text in a "
                "field named like a credential, which Ruff would report as a hardcoded password."
            ),
        ),
        examples={
            "literal": RuleExample(
                title="A plain default wrapped in Field",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _WRAPPED},
                fixed_files={_PATH: _DIRECT},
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
        wrapped = [
            field
            for field in _wrapped_fields(context, ambiguous)
            if not context.suppressions.is_suppressed(field.call.lineno, self.code)
        ]
        if not wrapped:
            return []
        uses = Counter(node.id for node in context.nodes(ast.Name) if isinstance(node.ctx, ast.Load))
        uses.subtract(field.import_name for field in wrapped)
        return [
            self._diagnostic(
                context,
                field.call,
                field.default,
                safe=uses[field.import_name] > 0
                and field.import_name not in context.type_parameter_names
                and _leaves_no_finding(field, context.source_lines),
            )
            for field in wrapped
        ]

    def _diagnostic(
        self, context: PythonFileContext, call: ast.Call, default: ast.Constant, *, safe: bool
    ) -> Diagnostic:
        end = call.end_col_offset or call.col_offset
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
                    "Assign the default directly",
                    AutofixPolicy.SAFE if safe else AutofixPolicy.SUGGESTION,
                    python_source_hash(context.source),
                    (edit,),
                ),
            ),
        )


def _leaves_no_finding(field: _WrappedField, lines: Sequence[str]) -> bool:
    if (
        field.call.args
        or any(map(_SUPPRESSES_A_REGION.search, lines))
        or (isinstance(field.default.value, str) and field.default.value and _CREDENTIAL_NAME.search(field.name))
    ):
        return False
    match field.call.func:
        case ast.Name() | ast.Attribute(value=ast.Name()):
            return not any(map(_SUPPRESSES.search, lines[max(0, field.call.lineno - 2) : field.call.lineno]))
        case _:
            return False


def _wrapped_fields(context: PythonFileContext, ambiguous: frozenset[str]) -> Iterator[_WrappedField]:
    if context.tree is None:
        return
    for model in context.tree.body:
        if isinstance(model, ast.ClassDef) and _direct_model(model, context, ambiguous):
            yield from _wrapped_model_fields(model, context, ambiguous)


def _wrapped_model_fields(
    model: ast.ClassDef, context: PythonFileContext, ambiguous: frozenset[str]
) -> Iterator[_WrappedField]:
    reads = {node.id for node in walk_ast(model) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)}
    for field in field_statements(model):
        if (
            not isinstance(field.target, ast.Name)
            or field.target.id in reads
            or not isinstance(field.value, ast.Call)
            or (import_name := root_name(field.value.func)) is None
            or (default := _literal(field.value, field.annotation, context, ambiguous)) is None
        ):
            continue
        yield _WrappedField(field.target.id, import_name, field.value, default)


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
