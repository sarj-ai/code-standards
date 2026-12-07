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
from sarj_python_lint.rules._alias_structures import module_aliases, project_aliases, structure
from sarj_python_lint.rules._declared_contracts import DeclaredContracts
from sarj_python_lint.rules._imports import TYPING_SOURCES, ImportIndex
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_COPIES = 2


_PYPROJECT = ExampleFile(PurePosixPath("pyproject.toml"), '[project]\nname = "example"\n')
_SHARED = ExampleFile.python(
    "app/types.py",
    "from typing import Annotated\nfrom pydantic import StringConstraints\n"
    "NonEmptyStr = Annotated[str, StringConstraints(min_length=1)]\n",
)


@final
class NoDuplicateTypeAlias(ProjectRule):
    id = "no-duplicate-type-alias"
    code = "SARJ644"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Import one shared type alias instead of redeclaring the same alias in another module.",
        rationale="Two modules that declare the same alias under the same name hold two copies of one domain. A later change to one copy, such as adding a pattern or a bound, silently leaves the other behind.",
        remediation="Keep one public definition in a module both callers can import, import it where the copy was, and delete the copy.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Compares module-level aliases (type statements, TypeAlias annotations and plain assignments of Annotated, Optional or Union) in non-test, non-generated modules of the analyzed project. Imported names are compared by their qualified origin and keyword order is ignored.",
            "Both the name and the structure must match: differently named aliases with equal structure can mark distinct domains, such as two NewType-like identifiers over the same constraint. Literal aliases are left to prefer-named-literal-alias.",
            "The definition in the first module by dotted name is treated as the shared one and every other copy is reported. Move it first when another module is the better home.",
        ),
        examples=(
            RuleExample(
                example_id="redeclared-alias",
                title="A second module redeclares a shared alias",
                outcome=ExampleOutcome.MATCH,
                files=(
                    _PYPROJECT,
                    _SHARED,
                    ExampleFile.python(
                        "app/verifier.py",
                        "from typing import Annotated\nimport pydantic\n"
                        "NonEmptyStr = Annotated[str, pydantic.StringConstraints(min_length=1)]\n",
                    ),
                ),
                focus_path=PurePosixPath("app/verifier.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="imported-alias",
                title="The second module imports the shared alias",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    _PYPROJECT,
                    _SHARED,
                    ExampleFile.python(
                        "app/verifier.py",
                        "from app.types import NonEmptyStr\ndef verify(token: NonEmptyStr) -> None: ...\n",
                    ),
                ),
                focus_path=PurePosixPath("app/verifier.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated or is_test_path(context.path) or "Annotated" not in context.source:
            return []
        contracts = DeclaredContracts(context)
        if contracts.unit is None or contracts.unit.module is None:
            return []
        imports = ImportIndex.from_tree(context.tree, module_scope_only=True)
        definitions = project_aliases(contracts.project)
        findings: list[Diagnostic] = []
        for name, value, statement in module_aliases(context.tree, imports):
            if context.suppressions.is_suppressed(statement.lineno, self.code):
                continue
            peers = [item for item in definitions.get(structure(value, imports), ()) if item.name == name]
            if len(peers) < _COPIES or peers[0].module == contracts.unit.module or _literal(value, imports):
                continue
            findings.append(
                Diagnostic(
                    context.path,
                    statement.lineno,
                    statement.col_offset + 1,
                    self.code,
                    f"This alias repeats `{name}` from `{peers[0].module}`; import that definition instead of redeclaring it.",
                    severity=Severity.WARNING,
                )
            )
        return findings


def _literal(value: ast.expr, imports: ImportIndex) -> bool:
    return isinstance(value, ast.Subscript) and imports.resolves(value.value, sources=TYPING_SOURCES, symbol="Literal")
