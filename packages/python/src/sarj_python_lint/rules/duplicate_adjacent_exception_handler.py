from __future__ import annotations

import ast
import builtins
from collections.abc import Sequence
from copy import deepcopy
from types import MappingProxyType
from typing import (
    TYPE_CHECKING,
    ClassVar,
    final,
    override,
)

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
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import root_name
from sarj_python_lint.rules._closed_helpers import dynamic_namespace, stable_class
from sarj_python_lint.rules._paths import is_generated
from sarj_python_lint.rules._project_index import ProjectIndexSet
from sarj_python_lint.rules._suppression_comments import scan_comments


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rule_base import DiagnosticSeverity
    from sarj_python_lint.rules._project_index import SourceUnit, SymbolRef
    from sarj_python_lint.rules._resource_provenance import ResourceProvenance
    from sarj_python_lint.rules._suppression_comments import Comment


_BUILTIN_NAMESPACE = MappingProxyType[str, object](vars(builtins))
_BUILTIN_EXCEPTIONS = frozenset(
    name for name, value in _BUILTIN_NAMESPACE.items() if isinstance(value, type) and issubclass(value, Exception)
)
_MESSAGES = MappingProxyType[Severity, str](
    {
        Severity.ERROR: "Adjacent exception handlers have identical translations; consider one tuple handler, preserving intentional separate error contracts.",
        Severity.WARNING: "Adjacent handlers repeat a translation. Combine them only if you can safely evaluate all types eagerly and build a flat tuple of exception classes.",
    }
)
_BAD = "try:\n    action()\nexcept ValueError as error:\n    raise RuntimeError('invalid') from error\nexcept TypeError as error:\n    raise RuntimeError('invalid') from error\n"
_GOOD = "try:\n    action()\nexcept (ValueError, TypeError) as error:\n    raise RuntimeError('invalid') from error\n"


@final
class DuplicateAdjacentExceptionHandler(ProjectRule):
    id = "duplicate-adjacent-exception-handler"
    code = "SARJ488"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Adjacent exception handlers repeat the same executable translation.",
        rationale="Repeating one translation for adjacent exception classes creates extra branches to maintain without different behavior.",
        remediation="Consider one tuple handler for the adjacent exception types. Preserve distinct messages, cleanup, ordering, and intentional independently maintained translations.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Safe fixes merge only comment-free adjacent handlers using proven unshadowed builtin exception names; first-party classes and documented translation seams remain review-only.",
            "Only ordinary try statements with adjacent handlers, matching executable bodies and comments are compared. Exception groups and bare re-raise/pass handlers are excluded.",
            "Errors require identical bindings and simple names or tuples of unshadowed builtin or statically resolved first-party Exception subclasses, with stable declarations/imports initialized before the enclosing module statement. Declarations after a callable's definition are unresolved and excluded.",
            "Warnings compare dotted types on stable imports with other such types or builtins, including flat tuples. Exception targets may differ when their reads are confined to the respective handlers. Verify all lookups are safe to evaluate eagerly. An imported attribute may itself be a tuple, so flatten it before combining.",
            "Dynamic namespace access, explicit builtin access, generated/vendor sources and intervening handlers are excluded. External mutations and the identity of imported attributes are not resolved.",
        ),
        examples={
            **{
                name: RuleExample(
                    title=title,
                    outcome=outcome,
                    files={"app/service.py": source},
                    focus_path="app/service.py",
                    expected_count=count,
                    public=True,
                )
                for name, title, outcome, source, count in (
                    (
                        "repeated-translation",
                        "Adjacent handlers translate identically",
                        ExampleOutcome.MATCH,
                        _BAD,
                        1,
                    ),
                    (
                        "one-tuple-handler",
                        "One handler owns the shared translation",
                        ExampleOutcome.NO_MATCH,
                        _GOOD,
                        0,
                    ),
                )
            },
            "safe-autofix-subset": RuleExample(
                title="A proven subset has a convergent automatic fix",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/service.py": "def translate(call):\n"
                    "    try:\n"
                    "        call()\n"
                    "    except ValueError as error:\n"
                    "        raise RuntimeError('invalid') from error\n"
                    "    except TypeError as error:\n"
                    "        raise RuntimeError('invalid') from error\n"
                },
                fixed_files={
                    "app/service.py": "def translate(call):\n"
                    "    try:\n"
                    "        call()\n"
                    "    except (ValueError, TypeError) as error:\n"
                    "        raise RuntimeError('invalid') from error\n"
                },
                focus_path="app/service.py",
                expected_count=1,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        tree = context.tree
        if context.generated or tree is None or "except" not in context.symbol_source or dynamic_namespace(context):
            return []
        statements = [statement for statement in context.nodes(ast.Try) if len(statement.handlers) > 1]
        if not statements:
            return []
        project = context.session.project or ProjectIndexSet.single(context.path, context.source)
        unit = project.unit_or_source(context.path, context.source, tree)
        provenance = context.resource_provenance
        if not provenance.builtin_namespace_untouched:
            return []
        comments = scan_comments(context.source)
        findings: list[Diagnostic] = []
        for statement in statements:
            previous: ast.ExceptHandler | None = None
            reported = None
            for handler in statement.handlers:
                safe = _safe_types(handler.type, context, provenance, project, unit, seen=set())
                current = handler if safe or _has_dotted_type(handler.type) else None
                level = _duplicate_level(previous, current, comments, provenance)
                if (
                    level is not None
                    and level != reported
                    and not context.suppressions.is_suppressed(handler.lineno, self.code)
                ):
                    findings.append(
                        Diagnostic(
                            path=context.path,
                            line=handler.lineno,
                            col=handler.col_offset + 1,
                            code=self.code,
                            severity=level,
                            message=_MESSAGES[level],
                        )
                    )
                reported = level
                previous = current
        return sorted(findings, key=lambda finding: (finding.line, finding.col))


def _has_dotted_type(expression: ast.expr | None) -> bool:
    return isinstance(expression, ast.Attribute) or (
        isinstance(expression, ast.Tuple) and any(isinstance(item, ast.Attribute) for item in expression.elts)
    )


def _duplicate_level(
    first: ast.ExceptHandler | None,
    second: ast.ExceptHandler | None,
    comments: list[Comment],
    provenance: ResourceProvenance,
) -> DiagnosticSeverity | None:
    if first is None or second is None or first.type is None or second.type is None or not first.body:
        return None
    if len(first.body) == 1 and (
        isinstance(first.body[0], ast.Pass) or (isinstance(first.body[0], ast.Raise) and first.body[0].exc is None)
    ):
        return None
    dotted = _has_dotted_type(first.type) or _has_dotted_type(second.type)
    if (
        (not dotted and first.name != second.name)
        or not _same_body(first, second, provenance)
        or any((first.end_lineno or first.lineno) < comment.line < second.lineno for comment in comments)
        or _comments(first, comments) != _comments(second, comments)
    ):
        return None
    if dotted:
        return _review_level(first.type, second.type, provenance)
    if not {node.id for node in walk_ast(first.type) if isinstance(node, ast.Name)}.isdisjoint(
        node.id for node in walk_ast(second.type) if isinstance(node, ast.Name)
    ):
        return None
    return Severity.ERROR


def _review_level(left: ast.expr, right: ast.expr, provenance: ResourceProvenance) -> DiagnosticSeverity | None:
    types = [
        _review_type(item, provenance)
        for expression in (left, right)
        for item in (expression.elts if isinstance(expression, ast.Tuple) else (expression,))
    ]
    return None if None in types or len(types) != len(set(types)) else Severity.WARNING


def _review_type(expression: ast.expr, provenance: ResourceProvenance) -> str | None:
    context = provenance.context
    if isinstance(expression, ast.Name) and is_builtin_exception_type(expression, context, provenance):
        return expression.id
    if not isinstance(expression, ast.Attribute) or (root := root_name(expression)) is None:
        return None
    binding = provenance.runtime_binding(root, expression)
    if not isinstance(binding, ast.alias) or not _initialized_before(binding, expression, context):
        return None
    return provenance.runtime_import_name(expression)


def _same_body(first: ast.ExceptHandler, second: ast.ExceptHandler, provenance: ResourceProvenance) -> bool:
    if len(first.body) != len(second.body) or type(first.body[0]) is not type(second.body[0]):
        return False
    replacements: dict[int, ast.Name] = {}
    if first.name != second.name:
        if (
            not first.name
            or not second.name
            or not _local_target(first, provenance)
            or not _local_target(second, provenance)
        ):
            return False
        replacements = {
            id(read): ast.Name(id=first.name, ctx=ast.Load()) for read in provenance.reads.get(second.name, ())
        }
    try:
        body = deepcopy(second.body, replacements) if replacements else second.body
        return ast.dump(ast.Module(body=first.body, type_ignores=[])) == ast.dump(
            ast.Module(body=body, type_ignores=[])
        )
    except RecursionError:
        return False


def _local_target(handler: ast.ExceptHandler, provenance: ResourceProvenance) -> bool:
    name = handler.name
    scope = provenance.scope(handler)
    return (
        name is not None
        and isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef)
        and provenance.runtime_binding(name, handler) is handler
        and all(
            provenance.scope(read) is scope and provenance.contains(handler, read)
            for read in provenance.reads.get(name, ())
        )
    )


def _comments(handler: ast.ExceptHandler, comments: Sequence[Comment]) -> list[str]:
    return [
        comment.body for comment in comments if handler.lineno <= comment.line <= (handler.end_lineno or handler.lineno)
    ]


def _safe_types(
    expression: ast.expr | None,
    context: PythonFileContext,
    provenance: ResourceProvenance,
    project: ProjectIndexSet,
    unit: SourceUnit | None,
    *,
    seen: set[SymbolRef],
) -> bool:
    if isinstance(expression, ast.Tuple):
        return bool(expression.elts) and all(
            _safe_types(element, context, provenance, project, unit, seen=seen) for element in expression.elts
        )
    if not isinstance(expression, ast.Name):
        return False
    if is_builtin_exception_type(expression, context, provenance):
        return True
    return _first_party_exception(expression, context, provenance, project, unit, seen=seen)


def is_builtin_exception_type(expression: ast.Name, context: PythonFileContext, provenance: ResourceProvenance) -> bool:
    return (
        expression.id in _BUILTIN_EXCEPTIONS
        and context.imports.builtin_is_unshadowed(expression.id)
        and provenance.binding(expression.id, expression) is None
        and provenance.builtin_namespace_untouched
    )


def _first_party_exception(
    expression: ast.Name,
    context: PythonFileContext,
    provenance: ResourceProvenance,
    project: ProjectIndexSet,
    unit: SourceUnit | None,
    *,
    seen: set[SymbolRef],
) -> bool:
    from sarj_python_lint._file_context import PythonFileContext  # ruff: ignore[import-outside-top-level] -- defer until the rule registry finishes loading.

    binding = provenance.binding(expression.id, expression)
    if (
        not isinstance(binding, ast.ClassDef | ast.alias)
        or unit is None
        or not _initialized_before(binding, expression, context)
    ):
        return False
    if isinstance(binding, ast.alias):
        statement = context.parents.get(binding)
        if statement is None or context.parents.get(statement) is not context.tree:
            return False
    summary = project.class_for(unit, expression)
    if (
        summary is None
        or summary.symbol in seen
        or (owner := project.source_unit(summary.symbol.module)) is None
        or owner.tree is None
        or is_generated(owner.path, owner.source)
    ):
        return False
    definition_context = (
        context if owner.path == context.path else PythonFileContext(owner.path, owner.source, context.session)
    )
    definition_provenance = provenance if definition_context is context else definition_context.resource_provenance
    declaration = next(
        (node for node in definition_context.nodes(ast.ClassDef) if node.name == summary.symbol.name), None
    )
    return (
        declaration is not None
        and definition_provenance.builtin_namespace_untouched
        and stable_class(definition_context, declaration, definition_provenance)
        and len(declaration.bases) == 1
        and _safe_types(
            declaration.bases[0],
            definition_context,
            definition_provenance,
            project,
            owner,
            seen=seen | {summary.symbol},
        )
    )


def _initialized_before(binding: ast.ClassDef | ast.alias, read: ast.expr, context: PythonFileContext) -> bool:
    declaration = context.parents.get(binding) if isinstance(binding, ast.alias) else binding
    boundary: ast.AST = read
    while (parent := context.parents.get(boundary)) is not None and parent is not context.tree:
        boundary = parent
    return (
        isinstance(declaration, ast.stmt)
        and context.parents.get(declaration) is context.tree
        and isinstance(boundary, ast.stmt)
        and (declaration.end_lineno or declaration.lineno) < boundary.lineno
    )
