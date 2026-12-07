from __future__ import annotations

import ast
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, final, override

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
from sarj_python_lint.rules._ast_index import statement_blocks
from sarj_python_lint.rules._declared_contracts import MODEL_BASES, SETTINGS_BASES, DeclaredClass, DeclaredContracts
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_COMPUTED_FIELDS = frozenset({"pydantic.computed_field", "pydantic.fields.computed_field"})


@final
class NoFixedMessagePropertyOnModel(ProjectRule):
    id = "no-fixed-message-property-on-model"
    code = "SARJ632"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Move fixed display text from model properties to a formatter.",
        rationale="Fixed sentences couple the model to its presentation.",
        remediation=(
            "Move the text to a formatter outside the model. For tagged messages, use a total mapping keyed by "
            "the tag type so require-total-enum-mapping checks for missing members."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "F-string and other computed returns, token and path constants without whitespace, plain methods, "
                "and non-model classes are outside this check."
            ),
        ),
        examples=(
            RuleExample(
                example_id="fixed-text-on-model",
                title="A lifecycle deadline model renders its own failure message",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.python(
                        "app/models.py",
                        "from datetime import datetime\n"
                        "from typing import Literal\n"
                        "\nfrom pydantic import BaseModel\n\n\n"
                        "class LifecycleDeadlineFailure(BaseModel, frozen=True, extra='forbid', strict=True):\n"
                        "    code: Literal['stop_margin', 'materialization_deadline', 'workflow_deadline']\n"
                        "    observed_at: datetime\n"
                        "    deadline: datetime\n\n"
                        "    @property\n"
                        "    def rendered_message(self) -> str:\n"
                        "        match self.code:\n"
                        "            case 'stop_margin':\n"
                        "                return 'Stop missed its pre-due safety margin'\n"
                        "            case 'materialization_deadline':\n"
                        "                return 'Batch materialization missed Stop deadline'\n"
                        "            case _:\n"
                        "                return 'Workflow deadline exceeded'\n",
                    ),
                ),
                focus_path=PurePosixPath("app/models.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="formatter-with-typed-mapping",
                title="A formatter looks up every deadline message by its code",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.python(
                        "app/formatting.py",
                        "from collections.abc import Mapping\n"
                        "from datetime import datetime\n"
                        "from typing import Literal\n"
                        "\nfrom pydantic import BaseModel\n\n\n"
                        "type DeadlineCode = Literal['stop_margin', 'materialization_deadline', 'workflow_deadline']\n\n\n"
                        "class LifecycleDeadlineFailure(BaseModel, frozen=True, extra='forbid', strict=True):\n"
                        "    code: DeadlineCode\n"
                        "    observed_at: datetime\n"
                        "    deadline: datetime\n\n\n"
                        "_DEADLINE_MESSAGES: Mapping[DeadlineCode, str] = {\n"
                        "    'stop_margin': 'Stop missed its pre-due safety margin',\n"
                        "    'materialization_deadline': 'Batch materialization missed Stop deadline',\n"
                        "    'workflow_deadline': 'Workflow deadline exceeded',\n"
                        "}\n\n\n"
                        "def render_lifecycle_deadline_failure(code: DeadlineCode) -> str:\n"
                        "    return _DEADLINE_MESSAGES[code]\n",
                    ),
                ),
                focus_path=PurePosixPath("app/formatting.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        tree = context.tree
        if tree is None or is_test_path(context.path) or context.generated or context.has_wildcard_import:
            return []
        contracts = DeclaredContracts(context)
        if contracts.unit is None:
            return []
        models = [
            owner
            for owner in tree.body
            if isinstance(owner, ast.ClassDef)
            and owner.bases
            and contracts.inherits(DeclaredClass(contracts.unit, owner), MODEL_BASES | SETTINGS_BASES)
        ]
        if not models:
            return []
        origins = AnnotationOrigins(context)
        return [
            Diagnostic(
                context.path,
                annotation.lineno,
                annotation.col_offset + 1,
                self.code,
                "Move these fixed sentences to a formatter outside the model. For tagged messages, use a total "
                "mapping keyed by the tag type.",
                severity=Severity.ERROR,
            )
            for owner in models
            for member in owner.body
            if isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef)
            and (annotation := member.returns) is not None
            and not context.suppressions.is_suppressed(annotation.lineno, self.code)
            and (parsed := context.annotation_semantics.parse(annotation)) is not None
            and _is_builtin(parsed, "str", member, origins)
            and any(_property(decorator, member, origins) for decorator in member.decorator_list)
            and _returns_sentences(member)
        ]


def _is_builtin(
    expression: ast.expr,
    name: str,
    member: ast.FunctionDef | ast.AsyncFunctionDef,
    origins: AnnotationOrigins,
) -> bool:
    return origins.qualified(expression, member) == f"builtins.{name}" or (
        isinstance(expression, ast.Name)
        and expression.id == name
        and not origins.shadowed(name, member)
        and name not in origins.provenance.external_bindings
        and name not in origins.provenance.bindings.get(origins.provenance.scope(member), {})
        and name not in origins.provenance.bindings.get(origins.context.tree, {})
    )


def _property(decorator: ast.expr, member: ast.FunctionDef | ast.AsyncFunctionDef, origins: AnnotationOrigins) -> bool:
    match decorator:
        case ast.Call(func=target):
            return origins.qualified(target, member) in _COMPUTED_FIELDS
        case _:
            return _is_builtin(decorator, "property", member, origins) or origins.qualified(
                decorator, member
            ) in _COMPUTED_FIELDS | {"functools.cached_property"}


def _returns_sentences(member: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    values = [
        statement.value
        for block in statement_blocks(member.body)
        for statement in block
        if isinstance(statement, ast.Return)
    ]
    return bool(values) and all(map(_fixed_text, values))


def _fixed_text(value: ast.expr | None) -> bool:
    match value:
        case ast.IfExp(body=body, orelse=otherwise):
            return _fixed_text(body) and _fixed_text(otherwise)
        case ast.Subscript(value=ast.Dict() as mapping):
            return bool(mapping.values) and _sentence_mapping(mapping)
        case ast.Call(
            func=ast.Attribute(value=ast.Dict() as mapping, attr="get"), args=[key, *defaults], keywords=[]
        ) if not isinstance(key, ast.Starred) and len(defaults) <= 1:
            return _sentence_mapping(mapping) and (_fixed_text(defaults[0]) if defaults else bool(mapping.values))
        case _:
            return _sentence(value)


def _sentence_mapping(mapping: ast.Dict) -> bool:
    return all(key is not None for key in mapping.keys) and all(map(_sentence, mapping.values))


def _sentence(value: ast.expr | None) -> bool:
    match value:
        case ast.Constant(value=str() as text):
            return any(character.isspace() for character in text)
        case _:
            return False
