import ast
from dataclasses import dataclass, field
import re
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
from sarj_python_lint.rules._ast_names import is_main_guard
from sarj_python_lint.rules._definition_equality import DefinitionComparer
from sarj_python_lint.rules._imports import TYPING_SOURCES, ImportIndex
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from pathlib import Path

    from sarj_python_lint._analysis_session import AnalysisSession
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


_MINIMUM_FIELDS: Final = 2
_FULL_RECORD_SCAN_THRESHOLD: Final = 64
_PYDANTIC_MODELS: Final = frozenset({"pydantic.BaseModel", "pydantic.main.BaseModel"})


@dataclass(frozen=True, slots=True)
class _Declaration:
    node: ast.ClassDef
    module: str
    path: Path
    fields: tuple[str, ...]
    pydantic: bool


@dataclass(slots=True)
class _RecordIndex:
    by_name: dict[str, tuple[_Declaration, ...]] = field(default_factory=dict)
    complete: Mapping[str, tuple[_Declaration, ...]] | None = None


_PROJECT_RECORDS: WeakKeyDictionary[ProjectIndexSet, _RecordIndex] = WeakKeyDictionary()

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
_SHARED: Final[Mapping[str, str]] = {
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
                "non-generated modules of the analyzed project. Name, type parameters, decorators, bases, class "
                "keywords and every statement except docstrings must match."
            ),
            (
                "A name with one unconditional top-level definition in an analyzed module is followed to that "
                "definition, so an imported alias matches a local copy of it and same-named types with different "
                "definitions do not match. A named constant matches its value written inline, but not a constant with "
                "another name. An object imported from two different modules outside the project usually does not "
                "match. Quoted annotations and other module-level names are compared as written."
            ),
            (
                "A Pydantic model whose module imports from the module that holds the other copy is left to "
                "no-mirror-model. Classes that differ in any field, default, method or base are not reported."
            ),
            (
                "The first matching definition by dotted module name is treated as the shared one. A definition in a "
                "standalone script outside a package is only offered to modules in the same directory."
            ),
            (
                "Copies in two packages of one repository are ignored when nothing links the packages: their manifests "
                "are static, reach neither each other nor a shared repository package through runtime, optional or "
                "group dependencies, and neither package imports the other. If any pyproject.toml of the repository "
                "has neither a readable [project] table nor a uv workspace table, the copies are reported."
            ),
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
        comparer = DefinitionComparer(project)
        findings: list[Diagnostic] = []
        for copy in _records(unit, context.tree):
            declared = copy.node
            if context.suppressions.is_suppressed(declared.lineno, self.code):
                continue
            original = _original(context.session, comparer, copy)
            if original is None or (original.pydantic and _imports_from(unit, original.module)):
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


def _original(session: AnalysisSession, comparer: DefinitionComparer, copy: _Declaration) -> _Declaration | None:
    project = comparer.project
    index = _PROJECT_RECORDS.get(project)
    if index is None:
        index = _PROJECT_RECORDS[project] = _RecordIndex()
    return next(
        (
            candidate
            for candidate in _declarations(project, index, copy.node.name)
            if candidate.module < copy.module
            and candidate.fields == copy.fields
            and not _unimportable(project, copy.path, candidate.path)
            and comparer.same_definition(candidate.path, copy.path, copy.node.name)
            and not session.nominal_project.proves_unlinked(copy.path, candidate.path, session.first_party, project)
        ),
        None,
    )


def _declarations(project: ProjectIndexSet, index: _RecordIndex, name: str) -> tuple[_Declaration, ...]:
    if index.complete is None and name not in index.by_name:
        if len(index.by_name) < _FULL_RECORD_SCAN_THRESHOLD:
            index.by_name[name] = _project_records_for_name(project, name)
        else:
            index.complete = _project_records(project)
    return index.by_name.get(name, ()) if index.complete is None else index.complete.get(name, ())


def _project_records_for_name(project: ProjectIndexSet, name: str) -> tuple[_Declaration, ...]:
    class_pattern = re.compile(rf"^[ \t]*class[ \t]+{re.escape(name)}\b", re.MULTILINE) if name.isascii() else None
    class_bytes_pattern = (
        re.compile(rf"^[ \t]*class[ \t]+{re.escape(name)}\b".encode("ascii"), re.MULTILINE) if name.isascii() else None
    )
    grouped: dict[str, list[_Declaration]] = {}
    for unit in project.source_units:
        if _record_unit_matches(unit, name, class_bytes_pattern, class_pattern, project):
            _collect_unit_records(unit, grouped, name=name)
    return _by_module(grouped).get(name, ())


def _record_unit_matches(
    unit: SourceUnit,
    name: str,
    class_bytes_pattern: re.Pattern[bytes] | None,
    class_pattern: re.Pattern[str] | None,
    project: ProjectIndexSet,
) -> bool:
    if (
        unit.module is None
        or is_test_path(unit.path)
        or is_test_support_path(unit.path)
        or not project.unit_may_contain_all(unit, (name, "class"))
    ):
        return False
    matches_class = (
        class_bytes_pattern is None
        or class_pattern is None
        or project.unit_may_match_regex(unit, class_bytes_pattern, class_pattern)
    )
    return matches_class and not project.is_generated_unit(unit)


def _collect_unit_records(unit: SourceUnit, grouped: dict[str, list[_Declaration]], *, name: str | None = None) -> None:
    for record in () if unit.tree is None else _records(unit, unit.tree):
        if name is None or record.node.name == name:
            grouped.setdefault(record.node.name, []).append(record)


def _by_module(grouped: Mapping[str, list[_Declaration]]) -> dict[str, tuple[_Declaration, ...]]:
    return {name: tuple(sorted(items, key=lambda item: item.module)) for name, items in grouped.items()}


def _project_records(project: ProjectIndexSet) -> Mapping[str, tuple[_Declaration, ...]]:
    grouped: dict[str, list[_Declaration]] = {}
    for unit in project.source_units:
        if (
            unit.module is None
            or is_test_path(unit.path)
            or is_test_support_path(unit.path)
            or not project.unit_may_contain_all(unit, ("class",))
            or project.is_generated_unit(unit)
        ):
            continue
        _collect_unit_records(unit, grouped)
    return _by_module(grouped)


def _records(unit: SourceUnit, tree: ast.Module) -> Iterator[_Declaration]:
    if unit.module is None:
        return
    imports = ImportIndex.from_tree(tree, module_scope_only=True)
    for declared in tree.body:
        if not isinstance(declared, ast.ClassDef):
            continue
        fields = tuple(
            statement.target.id
            for statement in declared.body
            if isinstance(statement, ast.AnnAssign)
            and isinstance(statement.target, ast.Name)
            and not _class_var(statement.annotation, imports)
        )
        if len(fields) >= _MINIMUM_FIELDS:
            pydantic = any(imports.resolved_qualified_name(base) in _PYDANTIC_MODELS for base in declared.bases)
            yield _Declaration(declared, unit.module, unit.path, fields, pydantic)


def _class_var(annotation: ast.expr, imports: ImportIndex) -> bool:
    target = annotation.value if isinstance(annotation, ast.Subscript) else annotation
    return imports.resolves(target, sources=TYPING_SOURCES, symbol="ClassVar")


def _unimportable(project: ProjectIndexSet, copy: Path, original: Path) -> bool:
    source = project.unit(original)
    return copy.parent != original.parent and source is not None and _standalone_script(source)


def _standalone_script(unit: SourceUnit) -> bool:
    if (unit.path.parent / "__init__.py").is_file():
        return False
    if unit.source.startswith("#!"):
        return True
    return unit.tree is not None and any(
        isinstance(statement, ast.If) and is_main_guard(statement.test) for statement in unit.tree.body
    )


def _imports_from(unit: SourceUnit, module: str) -> bool:
    return any(reference.module == module for reference in unit.imports.values())
