from __future__ import annotations

import ast
from collections.abc import Sequence
from dataclasses import dataclass
import re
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
    is_suppressed,
)
from sarj_python_lint.rules._ast_index import statement_blocks
from sarj_python_lint.rules._comments import is_protected, split_identifier, stem
from sarj_python_lint.rules._docstrings import (
    VALUE_MARKER_RE,
    may_publish_docstrings_to_model,
    name_words,
    restates_function_name,
    signature_stems,
)
from sarj_python_lint.rules.no_unnecessary_docstring import FASTAPI_ROUTE_METHODS, route_docstring_owners


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


_DOCSTRING_TOKEN_RE = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)?|\d+")
_GRAMMATICAL_FILLER = frozenset({"a", "an", "function", "method", "the"})
_MULTI_PARAMETER_MIN = 2
_PROPERTY_DECORATORS = frozenset({"property", "functools.cached_property"})
_ABSTRACT_DECORATOR = "abc.abstractmethod"
_NEUTRAL_DECORATORS = frozenset({"classmethod", "staticmethod", "typing.override", "typing_extensions.override"})


@dataclass(slots=True)
class _ScanContext:
    path: Path
    source_lines: list[str]
    consumed_docstrings: frozenset[str]
    diagnostics: list[Diagnostic]


class RedundantDocstring(Rule):
    id: str = "redundant-docstring"
    code: str = "SARJ050"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Function or plain-method docstring only repeats its declaration.",
        rationale="Restating a clear name and signature creates maintenance work without helping callers.",
        remediation=(
            "Remove the restatement after confirming `__doc__` is not an external contract, and write `...` as "
            "the body of an abstract method that has nothing else. Clarify author-controlled names or types, and keep prose that documents constraints, side effects, or failure modes."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        aliases=("function-docstring-restates-declaration",),
        limitations=(
            "Safe fixes remove exact error-level name restatements only from unescaped private nested synchronous nongenerator functions, with no decorators or namespace hazards and a matching native no-consumer finding. Public/escaped functions and meaningful or ambiguous prose remain review-only. Known frame and metadata capabilities, their import aliases and metadata field access prevent fixes.",
            "Containing callables must also be ordinary synchronous nongenerators with proven inert execution; unknown callouts, properties, overloads, reachable frame-exporting exceptions, and helper references crossing additional function, class, lambda, or comprehension scopes prevent fixes.",
            "Properties, FastAPI routes and abstract methods whose whole body is the docstring are warnings and are never fixed automatically: FastAPI derives the operation summary from the function name, and `...` is enough of a body. Every word must come from the function name, the name of the class around it or, after `by`, a parameter, with at least one from the function name; words such as get, data and information add nothing, while a digit or sign keeps the docstring.",
            "Those three kinds stay silent under any other decorator and in files that import an agent, MCP or language-model library or read docstrings at runtime, because a model may read the text.",
            "Other decorated functions, methods on decorated or inherited classes, recognized in-file runtime docstring reads, generated files, and docstring-only bodies are excluded.",
            "Every non-grammatical Unicode word or number must already occur in the function name, parameters, or annotations; multi-parameter prose must include a distinguishing word from every parameter.",
            "ERROR is limited to exact ordered function-name restatements with grammatical filler and an optional terminal period; directional punctuation, reordered words and broader stem-set matches retain WARNING.",
        ),
        examples={
            "safe-private-autofix-subset": RuleExample(
                title="Unescaped private helper keeps its behavioral contract",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/service.py": "def outer(value):\n"
                    "    def _normalize(item):\n"
                    '        """Normalize."""\n'
                    "        return item\n"
                    "    return _normalize(value)\n"
                },
                fixed_files={
                    "app/service.py": "def outer(value):\n"
                    "    def _normalize(item):\n"
                    "        return item\n"
                    "    return _normalize(value)\n"
                },
                focus_path="app/service.py",
                expected_count=1,
            ),
            "signature-restatement": RuleExample(
                title="Function docstring only repeats its declaration",
                outcome=ExampleOutcome.MATCH,
                files={
                    "service.py": 'def update_message(message_id: str):\n    """Update the message."""\n    return None\n'
                },
                focus_path="service.py",
                expected_count=1,
                public=True,
            ),
            "abstract-restatement": RuleExample(
                scenario="abstract-stub",
                title="Abstract method docstring only repeats its name",
                outcome=ExampleOutcome.MATCH,
                files={
                    "store.py": "import abc\n\n"
                    "class RoleStore(abc.ABC):\n"
                    "    @abc.abstractmethod\n"
                    "    async def get_by_slug(self, slug: str) -> str:\n"
                    '        """Get a role by slug."""\n'
                },
                focus_path="store.py",
                expected_count=1,
                public=False,
            ),
            "abstract-contract": RuleExample(
                scenario="abstract-stub",
                title="Abstract method docstring states the contract",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "store.py": "import abc\n\n"
                    "class RoleStore(abc.ABC):\n"
                    "    @abc.abstractmethod\n"
                    "    async def get_by_slug(self, slug: str) -> str:\n"
                    '        """Raise LookupError for a deleted role."""\n'
                },
                focus_path="store.py",
                expected_count=0,
                public=False,
            ),
            "behavioral-docstring": RuleExample(
                title="Function docstring adds an atomicity guarantee",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "service.py": 'def update_message(message_id: str):\n    """Replace any existing draft atomically."""\n    return None\n'
                },
                focus_path="service.py",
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
        tree = context.tree
        if tree is None:
            return []
        source_lines = context.source_lines
        consumed_docstrings = context.consumed_docstring_names
        diags: list[Diagnostic] = []
        analysis_context = _ScanContext(path, source_lines, consumed_docstrings, diags)
        self._walk(tree.body, analysis_context)
        diags.extend(self._published_restatements(context))
        return sorted(diags, key=lambda d: d.line)

    def _published_restatements(self, context: PythonFileContext) -> list[Diagnostic]:
        candidates = [
            node
            for node in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
            if node.decorator_list and _repeats_published_name(node, context.parents.get(node))
        ]
        if not candidates or may_publish_docstrings_to_model(context):
            return []
        routes = route_docstring_owners(context)
        return [
            Diagnostic(
                path=context.path,
                line=node.body[0].lineno,
                col=node.body[0].col_offset + 1,
                code=self.code,
                message=_published_message(node),
                severity=Severity.WARNING,
            )
            for node in candidates
            if (_is_property_or_abstract_stub(node, context.imports) or (id(node) in routes and _is_plain_route(node)))
            and not any(
                is_suppressed(context.source_lines, line, self.code)
                for line in (node.lineno, node.body[0].lineno, node.body[0].end_lineno or node.body[0].lineno)
            )
        ]

    def _walk(
        self,
        statements: list[ast.stmt],
        context: _ScanContext,
    ) -> None:
        for block in statement_blocks(statements):
            for statement in block:
                match statement:
                    case ast.FunctionDef() | ast.AsyncFunctionDef():
                        self._check_function(statement, context)
                        self._walk(statement.body, context)
                    case ast.ClassDef() if not (statement.bases or statement.keywords or statement.decorator_list):
                        self._walk(statement.body, context)
                    case _:
                        pass

    def _check_function(
        self,
        node: ast.FunctionDef | ast.AsyncFunctionDef,
        context: _ScanContext,
    ) -> None:
        docstring = ast.get_docstring(node, clean=True)
        if not docstring or VALUE_MARKER_RE.search(docstring) or is_protected(docstring):
            return
        if len(node.body) == 1:
            return
        if node.decorator_list or node.name in context.consumed_docstrings:
            return
        known_stems = signature_stems(node, None)
        if node.name.startswith("set_"):
            known_stems.add(stem("update"))
        content = [
            word
            for match in _DOCSTRING_TOKEN_RE.finditer(docstring)
            if (word := match.group(0).lower()) not in _GRAMMATICAL_FILLER
        ]
        content_stems = {stem(word) for word in content}
        parameter_stems = _parameter_stem_groups(node)
        if (
            not content
            or not content_stems <= known_stems
            or not _parameters_are_distinguished(parameter_stems, content_stems)
        ):
            return
        expr = node.body[0]
        if any(
            is_suppressed(context.source_lines, line, self.code)
            for line in (node.lineno, expr.lineno, expr.end_lineno or expr.lineno)
        ):
            return
        context.diagnostics.append(
            Diagnostic(
                path=context.path,
                line=expr.lineno,
                col=expr.col_offset + 1,
                code=self.code,
                message=self.description,
                severity=Severity.ERROR if _ordered_name_restatement(node.name, docstring) else Severity.WARNING,
            )
        )


def _ordered_name_restatement(name: str, docstring: str) -> bool:
    prose = docstring.strip().removesuffix(".")
    if not prose or any(not (character.isalpha() or character.isspace()) for character in prose):
        return False
    words = [word for token in prose.split() if (word := token.lower()) not in _GRAMMATICAL_FILLER]
    return words == [part.lower() for part in split_identifier(name)]


def _repeats_published_name(node: ast.FunctionDef | ast.AsyncFunctionDef, owner: ast.AST | None) -> bool:
    docstring = ast.get_docstring(node)
    return docstring is not None and restates_function_name(
        docstring,
        node.name,
        owner_name=owner.name if isinstance(owner, ast.ClassDef) else "",
        lookup_names={word for name in _parameter_names(node) for word in name_words(name)},
    )


def _published_message(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    advice = "replace it with `...`" if len(node.body) == 1 else "delete it"
    return f"`{node.name}` docstring only repeats its name; {advice}."


def _is_property_or_abstract_stub(node: ast.FunctionDef | ast.AsyncFunctionDef, imports: ImportIndex) -> bool:
    decorators = {
        imports.resolved_qualified_name(decorator)
        or (decorator.id if isinstance(decorator, ast.Name) and imports.builtin_is_unshadowed(decorator.id) else "")
        for decorator in node.decorator_list
    }
    if not decorators <= _PROPERTY_DECORATORS | _NEUTRAL_DECORATORS | {_ABSTRACT_DECORATOR}:
        return False
    return not decorators.isdisjoint(_PROPERTY_DECORATORS) or (
        _ABSTRACT_DECORATOR in decorators and len(node.body) == 1
    )


def _is_plain_route(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return all(
        isinstance(decorator, ast.Call)
        and isinstance(decorator.func, ast.Attribute)
        and decorator.func.attr in FASTAPI_ROUTE_METHODS
        for decorator in node.decorator_list
    )


def _parameter_names(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    args = node.args
    parameters = [*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg]
    return [parameter.arg for parameter in parameters if parameter is not None and parameter.arg not in {"self", "cls"}]


def _parameter_stem_groups(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[set[str]]:
    return [{stem(part) for part in split_identifier(name)} for name in _parameter_names(node)]


def _parameters_are_distinguished(groups: Sequence[set[str]], content: set[str]) -> bool:
    if len(groups) < _MULTI_PARAMETER_MIN:
        return True
    for index, group in enumerate(groups):
        shared = {
            other_stem for other_index, other in enumerate(groups) if other_index != index for other_stem in other
        }
        distinguishing = group - shared
        if not distinguishing or distinguishing.isdisjoint(content):
            return False
    return True
