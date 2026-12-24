from __future__ import annotations

import ast
from typing import TYPE_CHECKING, Final, NamedTuple, final, override

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Fix,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
    TextEdit,
)
from sarj_python_lint.rules._alias_structures import module_aliases, project_aliases_for_names, structure
from sarj_python_lint.rules._definition_equality import DefinitionComparer
from sarj_python_lint.rules._first_party import distribution_root
from sarj_python_lint.rules._imports import TYPING_SOURCES, ImportIndex
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._project_index import ProjectIndexSet
from sarj_python_lint.rules._scalar_rewrites import import_edit
from sarj_python_lint.rules._suppression_comments import comment_lines


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._alias_structures import AliasDefinition


_SHARED_FILES: Final[Mapping[str, str]] = {
    "pyproject.toml": '[project]\nname = "example"\n',
    "app/types.py": "from typing import Annotated\nfrom pydantic import StringConstraints\n"
    "NonEmptyStr = Annotated[str, StringConstraints(min_length=1)]\n",
}
_COPY: Final = (
    "from typing import Annotated\nfrom pydantic import StringConstraints\nfrom app.types import Name\n"
    "NonEmptyStr = Annotated[str, StringConstraints(min_length=1)]\n"
    "def verify(token: NonEmptyStr, name: Name) -> None: ...\n"
)
_COPY_FIXED: Final = (
    "from typing import Annotated\nfrom pydantic import StringConstraints\nfrom app.types import Name, NonEmptyStr\n"
    "def verify(token: NonEmptyStr, name: Name) -> None: ...\n"
)
_SHARED_WITH_NAME: Final[Mapping[str, str]] = {
    **_SHARED_FILES,
    "app/types.py": _SHARED_FILES["app/types.py"] + "Name = str\n",
}


@final
class NoDuplicateTypeAlias(ProjectRule):
    id = "no-duplicate-type-alias"
    code = "SARJ644"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Import one shared type alias instead of redeclaring the same alias in another module.",
        rationale="Two modules that declare the same alias under the same name hold two copies of one domain. A later change to one copy, such as adding a pattern or a bound, silently leaves the other behind.",
        remediation="Keep one public definition in a module both callers can import, import it where the copy was, and delete the copy.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Compares module-level aliases (type statements, TypeAlias annotations and plain assignments of Annotated, Optional or Union) in non-test, non-generated modules of the analyzed project. Imported names are compared by their qualified origin and keyword order is ignored.",
            "Both the name and the structure must match: differently named aliases with equal structure can mark distinct domains, such as two NewType-like identifiers over the same constraint. A module-level name inside the alias is followed to its definition, so aliases over different local validators do not match. Literal aliases are left to prefer-named-literal-alias.",
            "One copy is treated as the shared one: the copy the most other copies can import, then the one the most of them already import from, then the first by dotted module name. A copy is not reported when its distribution does not declare a dependency on the shared one's, or when the shared one is in another `scripts` directory. An import cycle through a third module is not detected.",
            "The safe autofix applies when the module already has a top-level `from` import of the shared module above the copy, both are written as the same kind of statement, the module uses the alias, and no comment touches the copy. It adds the name to that import and deletes the copy; imports the copy leaves unused are for the unused-import rule.",
        ),
        examples={
            "redeclared-alias": RuleExample(
                title="A second module redeclares a shared alias",
                outcome=ExampleOutcome.MATCH,
                files={
                    **_SHARED_FILES,
                    "app/verifier.py": "from typing import Annotated\nimport pydantic\n"
                    "NonEmptyStr = Annotated[str, pydantic.StringConstraints(min_length=1)]\n",
                },
                focus_path="app/verifier.py",
                expected_count=1,
                public=True,
            ),
            "copy-beside-import": RuleExample(
                scenario="copy-beside-import",
                title="A module copies an alias from a module it already imports from",
                outcome=ExampleOutcome.MATCH,
                files={**_SHARED_WITH_NAME, "app/verifier.py": _COPY},
                focus_path="app/verifier.py",
                expected_count=1,
                public=True,
                fixed_files={**_SHARED_WITH_NAME, "app/verifier.py": _COPY_FIXED},
            ),
            "copy-beside-import-fixed": RuleExample(
                scenario="copy-beside-import",
                title="The existing import supplies the alias",
                outcome=ExampleOutcome.NO_MATCH,
                files={**_SHARED_WITH_NAME, "app/verifier.py": _COPY_FIXED},
                focus_path="app/verifier.py",
                expected_count=0,
                public=True,
            ),
            "imported-alias": RuleExample(
                title="The second module imports the shared alias",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    **_SHARED_FILES,
                    "app/verifier.py": "from app.types import NonEmptyStr\ndef verify(token: NonEmptyStr) -> None: ...\n",
                },
                focus_path="app/verifier.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated or is_test_path(context.path) or "Annotated" not in context.source:
            return []
        imports = ImportIndex.from_tree(context.tree, module_scope_only=True)
        local_aliases = [
            (name, value, statement)
            for name, value, statement in module_aliases(context.tree, imports)
            if not _literal(value, imports) and not context.suppressions.is_suppressed(statement.lineno, self.code)
        ]
        project = _project(context, context.tree, frozenset(name for name, _, _ in local_aliases))
        if project is None or (unit := project.unit(context.path)) is None or unit.module is None:
            return []
        definitions = project_aliases_for_names(project, frozenset(name for name, _, _ in local_aliases))
        homes = _Homes(context, project)
        findings: list[Diagnostic] = []
        for name, value, statement in local_aliases:
            copies = [item for item in definitions.get(structure(value, imports), ()) if item.name == name]
            if (shared := homes.shared(copies, unit.module)) is None:
                continue
            findings.append(
                Diagnostic(
                    context.path,
                    statement.lineno,
                    statement.col_offset + 1,
                    self.code,
                    f"This alias repeats `{name}` from `{shared.module}`; import that definition instead of redeclaring it.",
                    severity=Severity.ERROR,
                    fixes=_import_fix(context, context.tree, statement, shared),
                )
            )
        return findings


class _Rank(NamedTuple):
    unable_to_import: int
    importers: int
    module: str


@final
class _Homes:
    def __init__(self, context: PythonFileContext, project: ProjectIndexSet) -> None:
        self._session = context.session
        self._project = project
        self._comparer = DefinitionComparer(project)

    def shared(self, copies: Sequence[AliasDefinition], module: str) -> AliasDefinition | None:
        if (own := next((item for item in copies if item.module == module), None)) is None:
            return None
        same = [
            item
            for item in copies
            if item is own or (item.module != module and self._comparer.same_definition(own.path, item.path, own.name))
        ]
        ranked = sorted(same, key=lambda item: self._rank(item, same))
        return next((item for item in ranked[: ranked.index(own)] if self._can_import(own.path, item.path)), None)

    def _rank(self, item: AliasDefinition, copies: Sequence[AliasDefinition]) -> _Rank:
        others = [other for other in copies if other is not item]
        return _Rank(
            sum(not self._can_import(other.path, item.path) for other in others),
            -sum(self._imports_from(other.path, item.module) for other in others),
            item.module,
        )

    def _can_import(self, path: Path, shared: Path) -> bool:
        if shared.parent.name == "scripts" and path.parent != shared.parent:
            return False
        facts = self._session.first_party
        own = distribution_root(path, facts=facts)
        return (
            own is None
            or own == distribution_root(shared, facts=facts)
            or self._session.nominal_project.owns_source(path, shared, facts)
        )

    def _imports_from(self, path: Path, module: str) -> bool:
        unit = self._project.unit(path)
        return unit is not None and any(reference.module == module for reference in unit.imports.values())


def _project(context: PythonFileContext, tree: ast.Module, names: frozenset[str]) -> ProjectIndexSet | None:
    if not names:
        return None
    session = context.session
    if session.project is not None:
        return session.project
    scope = session.nominal_project.scope(context.path, session.first_party)
    imported = [
        source.text
        for statement in tree.body
        if isinstance(statement, ast.ImportFrom) and statement.module is not None and statement.level == 0
        if (source := scope.get(statement.module)) is not None
    ]
    if not any(name in text for name in names for text in imported):
        return None
    return ProjectIndexSet.build([context.path], {context.path: context.source})


def _import_fix(
    context: PythonFileContext, tree: ast.Module, copy: ast.stmt, shared: AliasDefinition
) -> tuple[Fix, ...]:
    end = copy.end_lineno or copy.lineno
    source = next(
        (
            statement
            for statement in tree.body[: tree.body.index(copy)]
            if isinstance(statement, ast.ImportFrom)
            and statement.level == 0
            and statement.module == shared.module
            and statement.names[0].name != "*"
        ),
        None,
    )
    if (
        source is None
        or end == len(context.source_lines)
        or type(copy) is not type(shared.node)
        or not any(node.id == shared.name and isinstance(node.ctx, ast.Load) for node in context.nodes(ast.Name))
        or not _alone(context, tree, copy, end)
    ):
        return ()
    edits = (import_edit(source.names, shared.name), TextEdit(copy.lineno, 1, end + 1, 1, ""))
    return (
        Fix(
            f"Import `{shared.name}` from `{shared.module}`",
            AutofixPolicy.SAFE,
            python_source_hash(context.source),
            edits,
        ),
    )


def _alone(context: PythonFileContext, tree: ast.Module, copy: ast.stmt, end: int) -> bool:
    comments = comment_lines(tuple(context.source_lines))
    return not any(line in comments for line in range(copy.lineno - 1, end + 1)) and not any(
        statement is not copy and statement.lineno <= end and (statement.end_lineno or 0) >= copy.lineno
        for statement in tree.body
    )


def _literal(value: ast.expr, imports: ImportIndex) -> bool:
    return isinstance(value, ast.Subscript) and imports.resolves(value.value, sources=TYPING_SOURCES, symbol="Literal")
