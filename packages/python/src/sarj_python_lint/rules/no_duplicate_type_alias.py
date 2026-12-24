from __future__ import annotations

import ast
from typing import TYPE_CHECKING, Final, final, override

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
from sarj_python_lint.rules._alias_structures import module_aliases, project_aliases_for_names, structure
from sarj_python_lint.rules._definition_equality import DefinitionComparer
from sarj_python_lint.rules._first_party import distribution_root
from sarj_python_lint.rules._imports import TYPING_SOURCES, ImportIndex
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._alias_structures import AliasDefinition
    from sarj_python_lint.rules._project_index import SourceUnit


_SHARED_FILES: Final[Mapping[str, str]] = {
    "pyproject.toml": '[project]\nname = "example"\n',
    "app/types.py": "from typing import Annotated\nfrom pydantic import StringConstraints\n"
    "NonEmptyStr = Annotated[str, StringConstraints(min_length=1)]\n",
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
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Compares module-level aliases (type statements, TypeAlias annotations and plain assignments of Annotated, Optional or Union) in non-test, non-generated modules of the analyzed project. Imported names are compared by their qualified origin and keyword order is ignored.",
            "Both the name and the structure must match: differently named aliases with equal structure can mark distinct domains, such as two NewType-like identifiers over the same constraint. A module-level name inside the alias is followed to its definition when it has one plain definition; relative and wildcard imports and names bound in other ways are compared as written. Literal aliases are left to prefer-named-literal-alias.",
            "A copy is reported with the first matching definition, by dotted module name, that its module can import: one in its own distribution or in a distribution its [project] dependencies declare. Within one distribution every copy after the first is reported; across distributions the dependent one is. Copies in distributions that cannot import each other are not reported. A nested pyproject.toml, setup.cfg or setup.py marks a separate distribution.",
            "Existing imports are not considered, so the named module may already import this one. Move the definition first when another module is the better home.",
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
        project = context.session.project
        if not local_aliases or project is None or (unit := project.unit(context.path)) is None or unit.module is None:
            return []
        definitions = project_aliases_for_names(project, frozenset(name for name, _, _ in local_aliases))
        comparer = DefinitionComparer(project)
        findings: list[Diagnostic] = []
        for name, value, statement in local_aliases:
            copies = [item for item in definitions.get(structure(value, imports), ()) if item.name == name]
            if (shared := _shared(context, comparer, unit, copies)) is None:
                continue
            findings.append(
                Diagnostic(
                    context.path,
                    statement.lineno,
                    statement.col_offset + 1,
                    self.code,
                    f"This alias repeats `{name}` from `{shared.module}`; import that definition instead of redeclaring it.",
                    severity=Severity.ERROR,
                )
            )
        return findings


def _shared(
    context: PythonFileContext, comparer: DefinitionComparer, own: SourceUnit, copies: Sequence[AliasDefinition]
) -> AliasDefinition | None:
    return next(
        (
            item
            for item in copies
            if item.path != own.path
            and _can_import(context, own.path, source=item.path)
            and (item.module < (own.module or "") or not _can_import(context, item.path, source=own.path))
            and comparer.same_definition(own.path, item.path, item.name)
        ),
        None,
    )


def _can_import(context: PythonFileContext, path: Path, *, source: Path) -> bool:
    facts = context.session.first_party
    root = distribution_root(path, facts=facts)
    return (
        root is None
        or root == distribution_root(source, facts=facts)
        or context.session.nominal_project.owns_source(path, source, facts)
    )


def _literal(value: ast.expr, imports: ImportIndex) -> bool:
    return isinstance(value, ast.Subscript) and imports.resolves(value.value, sources=TYPING_SOURCES, symbol="Literal")
