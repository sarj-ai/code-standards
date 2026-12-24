from __future__ import annotations

import ast
import builtins
from typing import TYPE_CHECKING, Final, final, override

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
from sarj_python_lint.rules._annotation_semantics import module_rebindings
from sarj_python_lint.rules._definition_equality import DefinitionComparer
from sarj_python_lint.rules._first_party import distribution_root
from sarj_python_lint.rules._imports import TYPING_SOURCES, ImportIndex
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._project_index import ProjectIndexSet
from sarj_python_lint.rules._scalar_rewrites import import_edit
from sarj_python_lint.rules._suppression_comments import comment_lines


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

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
            "Both the name and the structure must match: differently named aliases with equal structure can mark distinct domains, such as two NewType-like identifiers over the same constraint. A module-level name inside the alias is followed to its definition when it has one plain definition; relative and wildcard imports and names bound in other ways are compared as written. Literal aliases are left to prefer-named-literal-alias.",
            "Copies are ordered so that a module comes after the copies it already imports from and after those only it can import, then by dotted module name. Each copy after the first is reported with an earlier one it can import, so a chain of distributions can name more than one home. An import cycle through a third module is not detected.",
            "A module can import a copy it already imports from, one in its own distribution, or one in a distribution its [project] dependencies declare. A nested pyproject.toml marks a separate distribution. A copy in a `scripts` directory is offered only to modules in that directory. Otherwise the copy is not reported.",
            "The safe autofix adds the name to an existing top-level `from` import of the shared module and deletes the copy. It applies when both copies are the same kind of statement, every name in the alias is a builtin or an absolute import, the shared module does not import from this one, the alias is public and used here, and no comment or docstring touches it. Imports it leaves unused are for the unused-import rule.",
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
                    fixes=_import_fix(context, context.tree, statement, shared)
                    if homes.replaceable(statement, value, shared, unit.module)
                    else (),
                )
            )
        return findings


@final
class _Homes:
    def __init__(self, context: PythonFileContext, project: ProjectIndexSet) -> None:
        self._context = context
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
        homes = [item for item in self._before(own, same) if self._can_import(own, item)]
        return next((item for item in homes if self._imports_from(own, item)), homes[0] if homes else None)

    def _before(self, own: AliasDefinition, copies: Sequence[AliasDefinition]) -> list[AliasDefinition]:
        earlier: list[AliasDefinition] = []
        pending = sorted(copies, key=lambda item: item.module)
        while (following := self._first(pending)) is not own:
            earlier.append(following)
            pending = [item for item in pending if item is not following]
        return earlier

    def _first(self, pending: Sequence[AliasDefinition]) -> AliasDefinition:
        return next((item for item in pending if not any(self._follows(item, other) for other in pending)), pending[0])

    def _follows(self, copy: AliasDefinition, other: AliasDefinition) -> bool:
        return (self._can_import(copy, other) and not self._can_import(other, copy)) or (
            self._imports_from(copy, other) and not self._imports_from(other, copy)
        )

    def _can_import(self, copy: AliasDefinition, shared: AliasDefinition) -> bool:
        if self._imports_from(copy, shared):
            return True
        if shared.path.parent.name == "scripts" and copy.path.parent != shared.path.parent:
            return False
        facts = self._session.first_party
        own = distribution_root(copy.path, facts=facts)
        return (
            own is None
            or own == distribution_root(shared.path, facts=facts)
            or self._session.nominal_project.owns_source(copy.path, shared.path, facts)
        )

    def _imports_from(self, copy: AliasDefinition, shared: AliasDefinition) -> bool:
        unit = self._project.unit(copy.path)
        return unit is not None and any(reference.module == shared.module for reference in unit.imports.values())

    def replaceable(self, copy: ast.stmt, value: ast.expr, shared: AliasDefinition, module: str) -> bool:
        unit = self._project.unit(shared.path)
        return (
            type(copy) is type(shared.node)
            and unit is not None
            and unit.tree is not None
            and self._context.tree is not None
            and all(reference.module != module for reference in unit.imports.values())
            and _outside_names_only(value, self._context.tree)
            and _outside_names_only(value, unit.tree)
        )


def _outside_names_only(value: ast.expr, tree: ast.Module) -> bool:
    imports = ImportIndex.from_tree(tree, module_scope_only=True)
    rebound = module_rebindings(tree)
    wildcard = any(isinstance(statement, ast.ImportFrom) and statement.names[0].name == "*" for statement in tree.body)
    return not wildcard and all(
        node.id not in rebound
        and (node.id in imports.bindings or (node.id in vars(builtins) and imports.builtin_is_unshadowed(node.id)))
        for node in ast.walk(value)
        if isinstance(node, ast.Name)
    )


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
        or shared.name.startswith("_")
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
        (statement is not copy and statement.lineno <= end and (statement.end_lineno or 0) >= copy.lineno)
        or (previous is copy and isinstance(statement, ast.Expr))
        for previous, statement in zip((None, *tree.body), tree.body, strict=False)
    )


def _literal(value: ast.expr, imports: ImportIndex) -> bool:
    return isinstance(value, ast.Subscript) and imports.resolves(value.value, sources=TYPING_SOURCES, symbol="Literal")
