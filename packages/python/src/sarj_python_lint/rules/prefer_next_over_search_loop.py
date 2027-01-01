from __future__ import annotations

import ast
from dataclasses import dataclass
from io import StringIO
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Fix,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
    TextEdit,
)
from sarj_python_lint.rules._ast_index import children as child_nodes, object_list, walk as walk_ast
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._comments import comment_line_numbers


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._resource_provenance import ResourceProvenance


type _Function = ast.FunctionDef | ast.AsyncFunctionDef

_MAX_COMBINED_LINE_LENGTH: Final = 120
_DEFERRED_EFFECTS = (ast.Await, ast.Yield, ast.YieldFrom, ast.NamedExpr)
_EAGER_EXCLUSIONS = (ast.Yield, ast.YieldFrom, ast.NamedExpr)
_NEEDS_PARENTHESES = (ast.Tuple, ast.IfExp, ast.Lambda)
_LOCALS_OR_VARS: Final = frozenset({"locals", "vars"})
_GENERATOR_HAZARD_NAMES: Final = frozenset({"super", "__class__", "next"})
_NEXT_ATTR_NAMES: Final = frozenset({"next", "__next__"})
_STOP_OR_RUNTIME_EXCEPTIONS: Final = frozenset({"StopIteration", "RuntimeError", "Exception", "BaseException"})


@dataclass(frozen=True, slots=True)
class _SearchMatch:
    loop: ast.For
    condition: ast.expr
    found: ast.expr
    fallback: ast.Return
    suggestion: str


@final
class PreferNextOverSearchLoop(Rule):
    id = "prefer-next-over-search-loop"
    code = "SARJ590"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Replace a first-match search loop with next() over a generator expression.",
        rationale=(
            "A loop whose only job is to return the first matching item, followed by a fallback return, spreads "
            "one lookup over four statements. `next()` over a filtered generator states the search, the match "
            "condition and the fallback in one expression with the same laziness and short-circuiting."
        ),
        remediation=(
            "Rewrite `for item in items: if matches(item): return value(item)` followed by `return default` as "
            "`return next((value(item) for item in items if matches(item)), default)`. Keep the loop when the "
            "body grows side effects, logging or several exits."
        ),
        category=RuleCategory.STYLE,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Only a synchronous `for` loop without `else`, whose body is exactly one `if` without `else` whose body is exactly one `return <expression>`, immediately followed by `return`, `return None`, or `return` of a constant or a name not bound by the loop target, is checked.",
            "Loop targets must be names or nested tuples of names. Await in the outermost iterable is allowed because it is evaluated eagerly; await in the condition or result, and yield or assignment expressions anywhere, are excluded because a generator expression would change their scope or semantics.",
            "Constant match results are membership tests: boolean pairs belong to Ruff SIM110/SIM111 and other constants read better as `any()`. Comments in the span, multi-line pieces, suggestions over 120 columns, generated files and stub files are excluded.",
            "Safe autofix rewrites loops only when `next` is an unshadowed builtin without wildcard imports, dynamic namespace access, or frame/metadata observation; the fallback is `None`, a constant, or an unmutated, unrebound parameter of the enclosing function; loop target names are not referenced outside the loop or in its iterable; the result is not a lambda; neither the condition nor result uses `super`, `__class__`, or `next`; the loop is not inside a `try` handling `StopIteration`, `RuntimeError`, or broader exceptions; and no extra tokens share the loop start or fallback end line.",
        ),
        examples={
            "first-match-loop": RuleExample(
                title="A loop returns the first matching item with a fallback",
                outcome=ExampleOutcome.MATCH,
                files={
                    "service.py": "def find_admin(users):\n"
                    "    for user in users:\n"
                    "        if user.is_admin:\n"
                    "            return user\n"
                    "    return None\n"
                },
                focus_path="service.py",
                expected_count=1,
                public=True,
                fixed_files={
                    "service.py": "def find_admin(users):\n"
                    "    return next((user for user in users if user.is_admin), None)\n"
                },
            ),
            "next-over-generator": RuleExample(
                title="next() states the search and its fallback together",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "service.py": "def find_admin(users):\n    return next((user for user in users if user.is_admin), None)\n"
                },
                focus_path="service.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        source = context.source
        if path.suffix == ".pyi" or context.generated or context.tree is None:
            return []
        if any(token not in source for token in ("for", "return")):
            return []
        comment_lines = comment_line_numbers(source)
        physical_lines = StringIO(source, newline="").readlines()
        file_allows_autofix: bool | None = None
        source_hash: str | None = None
        diagnostics: list[Diagnostic] = []
        for loop in context.nodes(ast.For):
            matched = _match_search_loop(loop, _following_statement(loop, context.parents.get(loop)), physical_lines)
            if matched is None:
                continue
            indentation = context.source_lines[loop.lineno - 1][: loop.col_offset].expandtabs(8)
            end_line = matched.fallback.end_lineno or matched.fallback.lineno
            if (
                len(indentation) + len(matched.suggestion) > _MAX_COMBINED_LINE_LENGTH
                or comment_lines.intersection(range(loop.lineno, end_line + 1))
                or context.suppressions.is_suppressed(loop.lineno, self.code)
                or context.suppressions.is_suppressed(matched.fallback.lineno, self.code)
            ):
                continue
            if file_allows_autofix is None:
                file_allows_autofix = _file_allows_autofix(context)
            fixes: tuple[Fix, ...] = ()
            if file_allows_autofix:
                if source_hash is None:
                    source_hash = python_source_hash(source)
                fixes = _build_fix(matched, context, physical_lines, source_hash)
            diagnostics.append(
                Diagnostic(
                    path=path,
                    line=loop.lineno,
                    col=loop.col_offset + 1,
                    code=self.code,
                    severity=Severity.ERROR,
                    message=f"First-match search loop can be one expression: `{matched.suggestion}`",
                    fixes=fixes,
                )
            )
        return sorted(diagnostics, key=lambda item: (item.line, item.col))


def _following_statement(loop: ast.For, parent: ast.AST | None) -> ast.Return | None:
    if parent is None:
        return None
    for name in parent._fields:
        siblings: object = (
            getattr(  # sarj-noqa: SARJ557 -- Inspect statement-list fields across heterogeneous AST node types.
                parent, name, None
            )
        )
        if not object_list(siblings):
            continue
        for index, item in enumerate(siblings):
            if item is loop:
                following = siblings[index + 1] if index + 1 < len(siblings) else None
                return following if isinstance(following, ast.Return) else None
    return None


def _match_search_loop(
    loop: ast.For, fallback: ast.Return | None, physical_lines: Sequence[str]
) -> _SearchMatch | None:
    match loop:
        case ast.For(body=[ast.If(test=condition, body=[ast.Return(value=ast.expr() as found)], orelse=[])], orelse=[]):
            pass
        case _:
            return None
    if fallback is None or not _simple_target(loop.target) or not _single_line(loop, fallback):
        return None
    if isinstance(found, ast.Constant) or _has_deferred_effect(loop, condition, found):
        return None
    if (default_source := _default_source(fallback.value, loop.target, physical_lines)) is None:
        return None
    pieces = [_physical_segment(node, physical_lines) for node in (found, loop.target, loop.iter, condition)]
    if any(piece is None for piece in pieces):
        return None
    found_source, target_source, iterable_source, condition_source = (
        f"({piece})" if isinstance(node, _NEEDS_PARENTHESES) else piece
        for node, piece in zip((found, loop.target, loop.iter, condition), pieces, strict=True)
        if piece is not None
    )
    suggestion = (
        f"return next(({found_source} for {target_source} in {iterable_source} if {condition_source}), "
        f"{default_source})"
    )
    return _SearchMatch(loop=loop, condition=condition, found=found, fallback=fallback, suggestion=suggestion)


def _has_deferred_effect(loop: ast.For, condition: ast.expr, found: ast.expr) -> bool:
    deferred = (loop.target, condition, found)
    return any(isinstance(node, _DEFERRED_EFFECTS) for part in deferred for node in walk_ast(part)) or any(
        isinstance(node, _EAGER_EXCLUSIONS) for node in walk_ast(loop.iter)
    )


def _default_source(default: ast.expr | None, target: ast.expr, physical_lines: Sequence[str]) -> str | None:
    match default:
        case ast.Name(id=name) if name in _target_names(target):
            return None
        case ast.Constant() | ast.Name():
            return _physical_segment(default, physical_lines)
        case None:
            return "None"
        case _:
            return None


def _physical_segment(node: ast.expr, physical_lines: Sequence[str]) -> str | None:
    if (
        node.end_lineno is None
        or node.end_col_offset is None
        or node.lineno != node.end_lineno
        or node.lineno < 1
        or node.lineno > len(physical_lines)
    ):
        return None
    line_bytes = physical_lines[node.lineno - 1].encode("utf-8")
    if node.col_offset < 0 or node.end_col_offset < node.col_offset or node.end_col_offset > len(line_bytes):
        return None
    try:
        segment = line_bytes[node.col_offset : node.end_col_offset].decode("utf-8")
    except UnicodeDecodeError:
        return None
    return None if "\n" in segment or "\r" in segment else segment


def _single_line(loop: ast.For, fallback: ast.Return) -> bool:
    match loop.body:
        case [ast.If(body=[found]) as guard]:
            pass
        case _:
            return False
    return (
        all(node.lineno == node.end_lineno for node in (guard.test, found, fallback))
        and loop.iter.end_lineno == loop.lineno
        and guard.test.lineno == guard.lineno
    )


def _simple_target(target: ast.expr) -> bool:
    match target:
        case ast.Name():
            return True
        case ast.Tuple(elts=elements):
            return bool(elements) and all(_simple_target(element) for element in elements)
        case _:
            return False


def _file_allows_autofix(context: PythonFileContext) -> bool:
    from sarj_python_lint._autofix_docs import frame_metadata_observed  # ruff: ignore[import-outside-top-level] -- avoid rules/__init__ circular import.

    provenance = context.static_resource_provenance
    return (
        provenance.builtin_namespace_untouched
        and not context.has_wildcard_import
        and not provenance.wildcard
        and not context.dynamic_namespace
        and not provenance.mock_namespace_patching
        and not frame_metadata_observed(context)
        and not _uses_locals_or_vars(context)
    )


def _uses_locals_or_vars(context: PythonFileContext) -> bool:
    return any(node.id in _LOCALS_OR_VARS for node in context.nodes(ast.Name))


def _build_fix(
    matched: _SearchMatch,
    context: PythonFileContext,
    physical_lines: Sequence[str],
    source_hash: str,
) -> tuple[Fix, ...]:
    loop = matched.loop
    fallback = matched.fallback
    if (
        fallback.end_lineno is None
        or fallback.end_col_offset is None
        or not _clean_statement_boundaries(loop, fallback, physical_lines)
        or (enclosing_function := _enclosing_function(loop, context.parents)) is None
    ):
        return ()
    provenance = context.static_resource_provenance
    if (
        not _next_is_unshadowed(loop, context, provenance)
        or not _default_is_safe(fallback.value, enclosing_function, provenance)
        or not _target_is_confined(loop, enclosing_function)
        or _has_generator_scope_hazard(matched.condition, matched.found)
        or _in_stop_or_runtime_try(loop, context.parents, provenance)
    ):
        return ()
    edit = TextEdit(
        loop.lineno,
        loop.col_offset + 1,
        fallback.end_lineno,
        fallback.end_col_offset + 1,
        matched.suggestion,
    )
    return (Fix("Replace search loop with next()", AutofixPolicy.SAFE, source_hash, (edit,)),)


def _clean_statement_boundaries(loop: ast.For, fallback: ast.Return, physical_lines: Sequence[str]) -> bool:
    if (
        fallback.end_lineno is None
        or fallback.end_col_offset is None
        or not 1 <= loop.lineno <= len(physical_lines)
        or not 1 <= fallback.end_lineno <= len(physical_lines)
    ):
        return False
    loop_bytes = physical_lines[loop.lineno - 1].encode("utf-8")
    fallback_bytes = physical_lines[fallback.end_lineno - 1].encode("utf-8")
    if not 0 <= loop.col_offset <= len(loop_bytes) or not 0 <= fallback.end_col_offset <= len(fallback_bytes):
        return False
    try:
        prefix = loop_bytes[: loop.col_offset].decode("utf-8")
        suffix = fallback_bytes[fallback.end_col_offset :].decode("utf-8")
    except UnicodeDecodeError:
        return False
    return not prefix.strip(" \t") and not suffix.strip(" \t\r\n")


def _enclosing_function(node: ast.AST, parents: Mapping[ast.AST, ast.AST]) -> _Function | None:
    current = parents.get(node)
    while current is not None:
        match current:
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                return current
            case ast.ClassDef() | ast.Module():
                return None
            case _:
                current = parents.get(current)
    return None


def _next_is_unshadowed(loop: ast.For, context: PythonFileContext, provenance: ResourceProvenance) -> bool:
    if _has_enclosing_binding("next", loop, provenance):
        return False
    current = context.parents.get(loop)
    while current is not None:
        if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and any(
            param.name == "next"
            for param in current.type_params
            if isinstance(param, (ast.TypeVar, ast.ParamSpec, ast.TypeVarTuple))
        ):
            return False
        current = context.parents.get(current)
    return True


def _has_enclosing_binding(name: str, at: ast.AST, provenance: ResourceProvenance) -> bool:
    scope = provenance.scope(at)
    while scope is not None:
        if not isinstance(scope, ast.ClassDef) and provenance.bindings.get(scope, {}).get(name):
            return True
        scope = provenance.scope(scope)
    return False


def _default_is_safe(default: ast.expr | None, enclosing_function: _Function, provenance: ResourceProvenance) -> bool:
    match default:
        case None | ast.Constant():
            return True
        case ast.Name(id=name):
            param_arg = _parameter_named(enclosing_function, name)
            return (
                param_arg is not None
                and provenance.bindings.get(enclosing_function, {}).get(name) == (param_arg,)
                and _parameter_not_mutated(param_arg, enclosing_function, provenance)
            )
        case _:
            return False


def _parameter_named(function: _Function, name: str) -> ast.arg | None:
    arguments = function.args
    parameters = [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]
    if arguments.vararg is not None:
        parameters.append(arguments.vararg)
    if arguments.kwarg is not None:
        parameters.append(arguments.kwarg)
    return next((parameter for parameter in parameters if parameter.arg == name), None)


def _parameter_not_mutated(param_arg: ast.arg, enclosing_function: _Function, provenance: ResourceProvenance) -> bool:
    for node in walk_ast(enclosing_function):
        match node:
            case ast.Nonlocal(names=names) if param_arg.arg in names:
                return False
            case ast.Attribute(ctx=ast.Store() | ast.Del()) | ast.Subscript(ctx=ast.Store() | ast.Del()):
                root = _mutation_root(node)
                if (
                    isinstance(root, ast.Name)
                    and root.id == param_arg.arg
                    and provenance.binding(root.id, root) is param_arg
                ):
                    return False
            case _:
                pass
    return True


def _mutation_root(node: ast.expr) -> ast.expr:
    current = node
    while isinstance(current, (ast.Attribute, ast.Subscript)):
        current = current.value
    return current


def _target_is_confined(loop: ast.For, enclosing_function: _Function) -> bool:
    target_names = _target_names(loop.target)
    if any(isinstance(node, ast.Name) and node.id in target_names for node in walk_ast(loop.iter)):
        return False
    stack = list(child_nodes(enclosing_function))
    while stack:
        current = stack.pop()
        if current is loop:
            continue
        if _node_references_any(current, target_names):
            return False
        stack.extend(child_nodes(current))
    return True


def _node_references_any(node: ast.AST, names: frozenset[str]) -> bool:
    match node:
        case ast.Name(id=name) | ast.arg(arg=name):
            return name in names
        case ast.Global(names=declared) | ast.Nonlocal(names=declared):
            return bool(names.intersection(declared))
        case (
            ast.ExceptHandler(name=str() as name)
            | ast.MatchAs(name=str() as name)
            | ast.MatchStar(name=str() as name)
            | ast.MatchMapping(rest=str() as name)
            | ast.FunctionDef(name=name)
            | ast.AsyncFunctionDef(name=name)
            | ast.ClassDef(name=name)
        ):
            return name in names
        case ast.alias():
            bound = node.asname or node.name.partition(".")[0]
            return bound in names
        case _:
            return False


def _has_generator_scope_hazard(condition: ast.expr, found: ast.expr) -> bool:
    return isinstance(found, ast.Lambda) or any(
        _is_generator_scope_hazard(node) for part in (condition, found) for node in walk_ast(part)
    )


def _is_generator_scope_hazard(node: ast.AST) -> bool:
    match node:
        case ast.Name(id=name):
            return name in _GENERATOR_HAZARD_NAMES
        case ast.Call(func=ast.Attribute(attr=attr)):
            return attr in _NEXT_ATTR_NAMES
        case _:
            return False


def _in_stop_or_runtime_try(loop: ast.For, parents: Mapping[ast.AST, ast.AST], provenance: ResourceProvenance) -> bool:
    child: ast.AST = loop
    parent = parents.get(child)
    while parent is not None:
        if (
            isinstance(parent, (ast.Try, ast.TryStar))
            and child in parent.body
            and any(_handler_catches_stop_or_runtime(handler, provenance) for handler in parent.handlers)
        ):
            return True
        child = parent
        parent = parents.get(child)
    return False


def _handler_catches_stop_or_runtime(handler: ast.ExceptHandler, provenance: ResourceProvenance) -> bool:
    if handler.type is None:
        return True
    return _exception_expr_may_catch_stop_or_runtime(handler.type, provenance)


def _exception_expr_may_catch_stop_or_runtime(expr: ast.expr, provenance: ResourceProvenance) -> bool:
    match expr:
        case ast.Tuple(elts=elements):
            return any(_exception_expr_may_catch_stop_or_runtime(elt, provenance) for elt in elements)
        case ast.Name(id=name):
            if name in _STOP_OR_RUNTIME_EXCEPTIONS:
                return True
            if (binding := provenance.binding(name, expr)) is None:
                return _has_enclosing_binding(name, expr, provenance)
            return not isinstance(binding, ast.ClassDef)
        case ast.Attribute():
            return terminal_name(expr) in _STOP_OR_RUNTIME_EXCEPTIONS
        case _:
            return True


def _target_names(target: ast.expr) -> frozenset[str]:
    return frozenset(node.id for node in walk_ast(target) if isinstance(node, ast.Name))
