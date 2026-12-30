from __future__ import annotations

import ast
from typing import TYPE_CHECKING, ClassVar, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._comments import is_protected
from sarj_python_lint.rules._docstrings import (
    VALUE_MARKER_RE,
    identifier_stems,
    imports_any,
    may_publish_docstrings_to_model,
    restates_class_name,
    restates_names,
)
from sarj_python_lint.rules.no_unnecessary_docstring import schema_docstring_owners


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_BASE_FREE_MESSAGE = "Undecorated base-free class docstring only repeats the class name."
_COMMAND_LINE_PREFIXES = ("pydantic_settings.",)
_GRAMMATICAL_FILLER = frozenset({"a", "an", "class", "the"})


class RedundantClassDocstring(Rule):
    id: str = "redundant-class-docstring"
    code: str = "SARJ085"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        summary="Class docstring only repeats the class name.",
        rationale="A name-only restatement adds maintenance cost without documenting the class contract.",
        remediation=(
            "Remove the restatement after confirming `__doc__` is not an external contract. Keep schema descriptions that say more than the name, "
            "runtime-consumed prose, hidden invariants, lifetimes, and exclusions."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        aliases=("class-docstring-restates-name",),
        limitations=(
            "Base-free classes are errors. Classes that inherit a Pydantic model or enum in the same file are warnings: the schema title already carries the class name, but deleting the text changes the published schema, so nothing is fixed automatically.",
            "For those schema classes, words such as model, request, response and payload add nothing at the end of the docstring or before for, of or to, and neither do new after create, existing after update or querying after filters. Any other added word, digit, sign or code reference keeps the docstring, and so does a word that only the base class supplies.",
            "Schema classes are left alone in files that import an agent, MCP or language-model library or pydantic-settings, use `model_json_schema` or `with_structured_output`, or read docstrings at runtime, because a model or command-line help may show the text. A reader in another file is not detected.",
            "Decorated classes, other inherited classes, recognized in-file runtime docstring reads, generated files, and docstring-only class bodies are excluded.",
            "The rule compares conservative word stems from the class name; any non-grammatical novel term keeps the docstring.",
        ),
        examples={
            "class-name-restatement": RuleExample(
                title="Docstring only repeats the class name",
                outcome=ExampleOutcome.MATCH,
                files={"app/policy.py": 'class RetryPolicy:\n    """The retry policy."""\n\n    attempts: int = 3\n'},
                focus_path="app/policy.py",
                expected_count=1,
                public=True,
            ),
            "schema-name-restatement": RuleExample(
                scenario="schema-title",
                title="Schema docstring only repeats the model name",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/models.py": "from pydantic import BaseModel\n\n"
                    'class LoginRequest(BaseModel):\n    """Login request model."""\n\n    email: str\n'
                },
                focus_path="app/models.py",
                expected_count=1,
                public=False,
            ),
            "schema-constraint": RuleExample(
                scenario="schema-title",
                title="Schema docstring adds a rule",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/models.py": "from pydantic import BaseModel\n\n"
                    'class LoginRequest(BaseModel):\n    """Login request that also refreshes an expired session."""\n\n    email: str\n'
                },
                focus_path="app/models.py",
                expected_count=0,
                public=False,
            ),
            "class-invariant": RuleExample(
                title="Docstring adds a concrete constraint",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/policy.py": 'class RetryPolicy:\n    """Retry policy required because the upstream caps concurrency."""\n\n    attempts: int = 3\n'
                },
                focus_path="app/policy.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description: str = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        if context.generated:
            return []
        if context.tree is None:
            return []
        consumed_docstrings = context.consumed_docstring_names
        diags: list[Diagnostic] = []
        for node in context.nodes(ast.ClassDef):
            if node.name not in consumed_docstrings and self._is_ceremony(node):
                expr = node.body[0]
                if context.suppressions.is_suppressed(expr.lineno, self.code):
                    continue
                diags.append(
                    Diagnostic(
                        path=path,
                        line=expr.lineno,
                        col=expr.col_offset + 1,
                        code=self.code,
                        message=_BASE_FREE_MESSAGE,
                        severity=Severity.ERROR,
                    )
                )
        diags.extend(self._schema_restatements(context))
        return sorted(diags, key=lambda d: d.line)

    def _schema_restatements(self, context: PythonFileContext) -> list[Diagnostic]:
        candidates = [
            node
            for node in context.nodes(ast.ClassDef)
            if node.bases
            and not node.decorator_list
            and len(node.body) > 1
            and (docstring := ast.get_docstring(node))
            and restates_class_name(docstring, node.name)
        ]
        if not candidates or may_publish_docstrings_to_model(context) or imports_any(context, _COMMAND_LINE_PREFIXES):
            return []
        schemas = schema_docstring_owners(context)
        return [
            Diagnostic(
                path=context.path,
                line=node.body[0].lineno,
                col=node.body[0].col_offset + 1,
                code=self.code,
                message=f"`{node.name}` docstring only repeats the class name; delete it.",
                severity=Severity.WARNING,
            )
            for node in candidates
            if id(node) in schemas and not context.suppressions.is_suppressed(node.body[0].lineno, self.code)
        ]

    @staticmethod
    def _is_ceremony(node: ast.ClassDef) -> bool:
        docstring = ast.get_docstring(node, clean=True)
        if not docstring or VALUE_MARKER_RE.search(docstring) or is_protected(docstring):
            return False
        if len(node.body) == 1:
            return False
        if node.bases or node.keywords or node.decorator_list:
            return False
        return restates_names(docstring, identifier_stems(node.name), filler=_GRAMMATICAL_FILLER)
