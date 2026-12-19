import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, final, override
from weakref import WeakKeyDictionary

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._alias_structures import structure
from sarj_python_lint.rules._imports import TYPING_SOURCES, ImportIndex
from sarj_python_lint.rules._paths import is_generated, is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Mapping

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


_MINIMUM_FIELDS: Final = 2
_MINIMUM_MODULES: Final = 1
_PYDANTIC_MODELS: Final = frozenset({"pydantic.BaseModel", "pydantic.main.BaseModel"})


@dataclass(frozen=True, slots=True)
class _Declaration:
    module: str
    pydantic: bool


_PROJECT_RECORDS: WeakKeyDictionary[ProjectIndexSet, Mapping[str, tuple[_Declaration, ...]]] = WeakKeyDictionary()

_ORIGINAL = """\
import pydantic


class _IssueView(pydantic.BaseModel):
    \"\"\"An issue without the rejected input.\"\"\"

    kind: str
    location: tuple[str | int, ...]
    text: str
"""
_COPY = """\
from pydantic import BaseModel


class _IssueView(BaseModel):
    \"\"\"Issue without input.\"\"\"

    kind: str
    location: tuple[str | int, ...]
    text: str
"""
_DIFFERENT = _COPY.replace("    text: str\n", "    text: str\n    hint: str | None = None\n")
_SHARED: Final = {
    "pyproject.toml": '[project]\nname = "example"\n',
    "app/__init__.py": '"""Application."""\n',
    "app/keys.py": _ORIGINAL,
}


@final
class NoDuplicateRecordClass(ProjectRule):
    id = "no-duplicate-record-class"
    code = "SARJ793"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Import one shared record class instead of redeclaring the same class in another module.",
        rationale=(
            "Two modules that each declare a class with the same name, bases and fields hold two copies of one "
            "record type. A later change to one copy, such as a new field or a stricter annotation, silently leaves "
            "the other behind, and values of the two types do not interchange under a type checker."
        ),
        remediation=(
            "Keep one definition in a module both users can import (move it to a shared module if neither is the "
            "natural owner), import it where the copy was, and delete the copy."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Compares module-level classes with at least two annotated, non-ClassVar fields in non-test, "
                "non-generated modules of the analyzed project. Name, decorators, bases and every statement except "
                "docstrings must match; imported names are compared by their qualified origin."
            ),
            (
                "A Pydantic model whose module imports from the module that holds the other copy is left to "
                "no-mirror-model. Classes that differ in any field, default, method or base are not reported."
            ),
            "The definition in the first module by dotted name is treated as the shared one; every other copy is reported.",
        ),
        examples={
            "copied-record": RuleExample(
                title="A second module redeclares a private record class",
                outcome=ExampleOutcome.MATCH,
                files={**_SHARED, "app/routes.py": _COPY},
                focus_path="app/routes.py",
                expected_count=1,
                public=True,
            ),
            "different-record": RuleExample(
                title="The second record declares a different field set",
                outcome=ExampleOutcome.NO_MATCH,
                files={**_SHARED, "app/routes.py": _DIFFERENT},
                focus_path="app/routes.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        project = self.project_indexes
        if (
            project is None
            or context.tree is None
            or not _production(context)
            or (unit := project.unit(context.path)) is None
            or unit.module is None
        ):
            return []
        imports = ImportIndex.from_tree(context.tree, module_scope_only=True)
        local = [
            (declared, key)
            for declared in context.tree.body
            if isinstance(declared, ast.ClassDef)
            and not context.suppressions.is_suppressed(declared.lineno, self.code)
            and (key := _record_key(declared, imports)) is not None
        ]
        if not local:
            return []
        records = _project_records(project)
        findings: list[Diagnostic] = []
        for declared, key in local:
            copies = records.get(key)
            if copies is None or copies[0].module == unit.module:
                continue
            original = copies[0]
            if original.pydantic and _imports_from(unit, original.module):
                continue
            findings.append(
                Diagnostic(
                    context.path,
                    declared.lineno,
                    declared.col_offset + 1,
                    self.code,
                    f"`{declared.name}` repeats the class of the same name in `{original.module}`; "
                    "import that definition instead of redeclaring it.",
                    severity=Severity.ERROR,
                )
            )
        return findings


def _production(context: PythonFileContext) -> bool:
    return not (context.generated or is_test_path(context.path) or is_test_support_path(context.path))


def _project_records(project: ProjectIndexSet) -> Mapping[str, tuple[_Declaration, ...]]:
    if (cached := _PROJECT_RECORDS.get(project)) is not None:
        return cached
    grouped: dict[str, list[_Declaration]] = {}
    for unit in project.source_units:
        if (
            unit.tree is None
            or unit.module is None
            or is_test_path(unit.path)
            or is_test_support_path(unit.path)
            or is_generated(unit.path, unit.source)
        ):
            continue
        imports = ImportIndex.from_tree(unit.tree, module_scope_only=True)
        for declared in unit.tree.body:
            if isinstance(declared, ast.ClassDef) and (key := _record_key(declared, imports)) is not None:
                pydantic = any(imports.resolved_qualified_name(base) in _PYDANTIC_MODELS for base in declared.bases)
                grouped.setdefault(key, []).append(_Declaration(unit.module, pydantic))
    built = {
        key: tuple(sorted(items, key=lambda item: item.module))
        for key, items in grouped.items()
        if len({item.module for item in items}) > _MINIMUM_MODULES
    }
    _PROJECT_RECORDS[project] = built
    return built


def _record_key(declared: ast.ClassDef, imports: ImportIndex) -> str | None:
    body = [statement for statement in declared.body if not _docstring(statement)]
    fields = [
        statement
        for statement in body
        if isinstance(statement, ast.AnnAssign)
        and isinstance(statement.target, ast.Name)
        and not _class_var(statement.annotation, imports)
    ]
    if len(fields) < _MINIMUM_FIELDS or declared.keywords or declared.type_params:
        return None
    parts = [
        declared.name,
        *(f"@{structure(decorator, imports)}" for decorator in declared.decorator_list),
        *(f"<{structure(base, imports)}" for base in declared.bases),
        *(_statement(statement, imports) for statement in body),
    ]
    return "\n".join(parts)


def _statement(statement: ast.stmt, imports: ImportIndex) -> str:
    match statement:
        case ast.AnnAssign(target=ast.Name(id=name), annotation=annotation, value=value):
            rendered = structure(annotation, imports)
            return f"{name}: {rendered} = {structure(value, imports)}" if value is not None else f"{name}: {rendered}"
        case ast.Assign(targets=[ast.Name(id=name)], value=value):
            return f"{name} = {structure(value, imports)}"
        case _:
            return ast.dump(statement, annotate_fields=False)


def _docstring(statement: ast.stmt) -> bool:
    return (
        isinstance(statement, ast.Expr)
        and isinstance(statement.value, ast.Constant)
        and isinstance(statement.value.value, str)
    )


def _class_var(annotation: ast.expr, imports: ImportIndex) -> bool:
    target = annotation.value if isinstance(annotation, ast.Subscript) else annotation
    return imports.resolves(target, sources=TYPING_SOURCES, symbol="ClassVar")


def _imports_from(unit: SourceUnit, module: str) -> bool:
    return any(reference.module == module for reference in unit.imports.values())
