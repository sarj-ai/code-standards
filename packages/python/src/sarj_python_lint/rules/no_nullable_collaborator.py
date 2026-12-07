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
from sarj_python_lint.rules._imports import TYPING_SOURCES
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


_DATA_BASES = frozenset(
    {
        "BaseModel",
        "RootModel",
        "BaseSettings",
        "TypedDict",
        "NamedTuple",
        "Enum",
        "StrEnum",
        "IntEnum",
        "Exception",
        "BaseException",
    }
)
_PATH = "app/create_app.py"
_CONTRACT = (
    "from abc import ABC, abstractmethod\n\n\nclass CanaryService(ABC):\n"
    "    @abstractmethod\n    async def run(self) -> None: ...\n"
)
_BAD = (
    "from app.canary import CanaryService\n\n\n"
    "def create_app(*, canary_service: CanaryService | None = None) -> object:\n"
    "    return {'canary': canary_service}\n"
)
_GOOD = (
    "from app.canary import CanaryService\n\n\n"
    "def create_app(*, canary_service: CanaryService) -> object:\n"
    "    return {'canary': canary_service}\n"
)


@final
class NoNullableCollaborator(ProjectRule):
    id = "no-nullable-collaborator"
    code = "SARJ751"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Pass a disabled implementation instead of None for a collaborator parameter.",
        rationale=(
            "A collaborator typed `Service | None` makes every consumer branch on absence, and the branches spread: "
            "platform's create_app turns three nullable canary services into 8 identity checks across 3 files. A "
            "disabled implementation of the same contract keeps every call site unconditional."
        ),
        remediation=(
            "Require the collaborator and pass a disabled implementation of its contract when the feature is off, "
            "for example a `DisabledCanaryService` whose operations report the disabled state. Keep `None` only "
            "when absence changes what the caller builds, such as a route that is not registered, and say so in "
            "an exact local exception."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks parameters of every function and method outside tests, test support, stubs and generated files "
                "annotated `X | None`, `None | X` or `Optional[X]`, where X resolves through the project index to a "
                "first-party class that declares at least one public method."
            ),
            (
                "Pydantic models and settings, TypedDict, NamedTuple, enums, exceptions and dataclasses are values, not "
                "collaborators, and are skipped, as are third-party types and unresolved names."
            ),
            (
                "SARJ468 keeps defaulted constructor parameters and constructed fallbacks. No autofix: a disabled "
                "implementation has to be written for the contract."
            ),
        ),
        examples=(
            RuleExample(
                example_id="nullable-service",
                title="An application factory accepts a nullable service",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.python("app/__init__.py", '"""Application."""\n'),
                    ExampleFile.python("app/canary.py", _CONTRACT),
                    ExampleFile.python(_PATH, _BAD),
                ),
                focus_path=PurePosixPath(_PATH),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="required-service",
                title="The factory requires the service; a disabled implementation stands for off",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.python("app/__init__.py", '"""Application."""\n'),
                    ExampleFile.python("app/canary.py", _CONTRACT),
                    ExampleFile.python(_PATH, _GOOD),
                ),
                focus_path=PurePosixPath(_PATH),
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
            or context.path.suffix == ".pyi"
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        project = self.project_indexes
        unit = project.unit(context.path) if project is not None else None
        if project is None or unit is None:
            return []
        diagnostics: list[Diagnostic] = []
        for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
            arguments = function.args
            for parameter in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs):
                member = _nullable_member(parameter.annotation, context)
                name = _collaborator(project, unit, member) if member is not None else None
                if name is None or context.suppressions.is_suppressed(parameter.lineno, self.code):
                    continue
                diagnostics.append(
                    Diagnostic(
                        path=context.path,
                        line=parameter.lineno,
                        col=parameter.col_offset + 1,
                        code=self.code,
                        severity=Severity.WARNING,
                        message=(
                            f"`{parameter.arg}` accepts None for collaborator `{name}`; require it and pass a "
                            f"disabled implementation of `{name}` so call sites stay unconditional."
                        ),
                    )
                )
        return diagnostics


def _nullable_member(annotation: ast.expr | None, context: PythonFileContext) -> ast.expr | None:
    match annotation:
        case (
            ast.BinOp(left=ast.Constant(value=None), op=ast.BitOr(), right=member)
            | ast.BinOp(left=member, op=ast.BitOr(), right=ast.Constant(value=None))
        ):
            return member
        case ast.Subscript(value=value, slice=member) if context.module_imports.resolves(
            value, sources=TYPING_SOURCES, symbol="Optional"
        ):
            return member
        case _:
            return None


def _collaborator(project: ProjectIndexSet, unit: SourceUnit, member: ast.expr) -> str | None:
    if not isinstance(member, ast.Name | ast.Attribute):
        return None
    summary = project.class_for(unit, member)
    if summary is None or summary.is_enum or any(base.name in _DATA_BASES for base in summary.bases):
        return None
    source = project.source_unit(summary.symbol.module)
    tree = source.tree if source is not None else None
    declaration = next(
        (
            item
            for item in (tree.body if tree is not None else ())
            if isinstance(item, ast.ClassDef) and item.name == summary.symbol.name
        ),
        None,
    )
    if declaration is None or any(_dataclass(decorator) for decorator in declaration.decorator_list):
        return None
    return summary.symbol.name if any(_public_operation(item) for item in declaration.body) else None


def _dataclass(decorator: ast.expr) -> bool:
    match decorator:
        case ast.Call(func=ast.Name(id=name) | ast.Attribute(attr=name)) | ast.Name(id=name) | ast.Attribute(attr=name):
            return name == "dataclass"
        case _:
            return False


def _public_operation(item: ast.stmt) -> bool:
    match item:
        case (
            ast.FunctionDef(name=name, decorator_list=decorators)
            | ast.AsyncFunctionDef(name=name, decorator_list=decorators)
        ):
            return not name.startswith("_") and not any(
                isinstance(decorator, ast.Name) and decorator.id in {"property", "staticmethod", "classmethod"}
                for decorator in decorators
            )
        case _:
            return False
