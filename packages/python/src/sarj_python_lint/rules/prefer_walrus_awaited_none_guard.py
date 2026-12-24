from __future__ import annotations

import ast
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, Literal, NamedTuple, final, override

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
from sarj_python_lint.rules._ast_index import object_list, walk as walk_ast
from sarj_python_lint.rules._comments import comment_line_numbers


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._ast_index import NodeIndex


_MAX_COMBINED_LINE_LENGTH = 120
_COMPACT_LINE_LENGTH = 100
_REGEX_MATCH_METHODS = frozenset({"search", "match", "fullmatch"})
type _NameFlow = Literal["ambiguous", "loaded", "none", "rebound", "terminal"]


class _WalrusCandidate(NamedTuple):
    name: str
    value: ast.expr
    is_not_none: bool


@dataclass(frozen=True)
class NoneGuardCandidate:
    assignment: ast.Assign
    guard: ast.If
    name: str
    binding: str
    is_not_none: bool


@dataclass(frozen=True)
class _ContextGuard:
    lookup: ast.Assign
    name: str
    is_not_none: bool


@final
class PreferWalrusAwaitedNoneGuard(Rule):
    id = "prefer-walrus-awaited-none-guard"
    code = "SARJ432"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Bind a compact lookup in its immediately following terminal None guard.",
        rationale=(
            "When a lookup and its terminal None guard are adjacent, binding it where it is tested keeps "
            "the operation, branch decision, and temporary name together."
        ),
        remediation=(
            "Bind a compact lookup directly in its guard using `if (value := await lookup()) is None: return`. "
            "When the terminal branch returns or raises with the bound value, use "
            "`if (value := await lookup()) is not None:`. A short message assignment or log call may remain inside the guard "
            "before the terminal statement. Keep two statements when the awaited assignment is an intentional "
            "debugging or tracing boundary."
        ),
        category=RuleCategory.STYLE,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Safe fixes preserve the original condition, lookup expression, body and sentinel. The assignment and guard header must both be free of comments so a coverage pragma or other directive cannot change which code it applies to.",
            "The fix keeps the assignment when its removal would leave a single nested if and neither if has an alternate branch, which Ruff flags as SIM102.",
            "One-line awaited calls followed immediately by an exact `is None` or `is not None` guard ending in return, raise or continue are checked. Guards that end in continue are warnings; return and raise are errors. SARJ077 owns a `while True` lookup that breaks on None. Synchronous calls, including calls through a subscripted dispatch table, are checked for the `is None` form; SARJ589 owns their `is not None` form and SARJ081 owns regex matches. Falsy guards such as `if not value:` are excluded because they conflate empty with missing.",
            "Statements before the terminal operation must be simple assignments or expression statements such as a log call; compound control flow is excluded.",
            "An `is None` guard requires a later use on the surviving path and must not use or rebind the name inside the guard; an `is not None` guard must consume the binding inside the terminal branch and leave no later use before rebinding.",
            "The lookup must contain exactly one call, and the combined guard line, including a trailing guard comment, must fit 100 columns. A comment on the assignment line, comments inside the guard condition, else branches, ambiguous name flow, generated files, and broader assignment-expression preferences are excluded.",
            "A final awaited one-line call assignment in a with/async-with block followed by an outer terminal None guard receives a manual-review warning. Keep the await inside its resource context; folding the guard inward must preserve context-manager exit, exception suppression and return semantics. This cross-context form is never automatically fixed.",
        ),
        examples={
            "awaited-optional-lookup": RuleExample(
                title="An awaited lookup is split from its absence guard",
                outcome=ExampleOutcome.MATCH,
                files={
                    "service.py": "async def load(store, item_id):\n"
                    "    item = await store.get(item_id)\n"
                    "    if item is None:\n"
                    "        return\n"
                    "    return item.name\n"
                },
                focus_path="service.py",
                expected_count=1,
                public=True,
            ),
            "guard-bound-lookup": RuleExample(
                title="An explicit identity guard binds the awaited lookup once",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "service.py": "async def load(store, item_id):\n"
                    "    if (item := await store.get(item_id)) is None:\n"
                    "        return\n"
                    "    return item.name\n"
                },
                focus_path="service.py",
                expected_count=0,
                public=True,
            ),
            "safe-autofix-subset": RuleExample(
                title="A proven subset has a convergent automatic fix",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/service.py": "async def load(store):\n"
                    "    item = await store.get()\n"
                    "    if item is not None:\n"
                    "        return item.name\n"
                    "    return 'missing'\n"
                },
                fixed_files={
                    "app/service.py": "async def load(store):\n"
                    "    if (item := await store.get()) is not None:\n"
                    "        return item.name\n"
                    "    return 'missing'\n"
                },
                focus_path="app/service.py",
                expected_count=1,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        source = context.source
        if path.suffix == ".pyi" or context.generated:
            return []
        if any(token not in source for token in ("None", "if", "=")):
            return []
        tree = context.tree
        if tree is None:
            return []
        comment_lines = comment_line_numbers(source)
        diagnostics: list[Diagnostic] = []

        for body in _statement_lists(tree, node_index=context.node_index):
            diagnostics.extend(
                scoped
                for index in range(len(body) - 1)
                if (scoped := self._context_diagnostic(body, index, context, comment_lines)) is not None
            )
        diagnostics.extend(
            self._split_guard_diagnostic(path, candidate)
            for candidate in (
                *none_guard_candidates(context, self.code, comment_lines, awaited=True, compact=True),
                *(
                    candidate
                    for candidate in none_guard_candidates(
                        context, self.code, comment_lines, awaited=False, compact=True
                    )
                    if not candidate.is_not_none
                ),
            )
        )
        if diagnostics and context.session.python_target.has_declared_support_before(path, (3, 8)):
            return []
        return sorted(diagnostics, key=lambda item: (item.line, item.col))

    def _split_guard_diagnostic(self, path: Path, candidate: NoneGuardCandidate) -> Diagnostic:
        return Diagnostic(
            path=path,
            line=candidate.assignment.lineno,
            col=candidate.assignment.col_offset + 1,
            code=self.code,
            severity=Severity.ERROR
            if isinstance(candidate.guard.body[-1], ast.Return | ast.Raise)
            else Severity.WARNING,
            message=none_guard_message(
                candidate, "an awaited lookup" if isinstance(candidate.assignment.value, ast.Await) else "a lookup"
            ),
        )

    def _context_diagnostic(
        self, body: Sequence[ast.stmt], index: int, context: PythonFileContext, comment_lines: frozenset[int]
    ) -> Diagnostic | None:
        statement, guard = body[index : index + 2]
        if (candidate := _context_guard(statement, guard, context.source, context.source_lines, comment_lines)) is None:
            return None
        flow = name_flow(body[index + 2 :], candidate.name)
        if (candidate.is_not_none and flow in {"ambiguous", "loaded"}) or (
            not candidate.is_not_none and flow != "loaded"
        ):
            return None
        if any(context.suppressions.is_suppressed(node.lineno, self.code) for node in (candidate.lookup, guard)):
            return None
        return Diagnostic(
            context.path,
            candidate.lookup.lineno,
            candidate.lookup.col_offset + 1,
            self.code,
            f"Review binding `{candidate.name}` in its None guard inside the resource context. Keep the await inside that context and preserve context-manager exit and exception/return behavior; this form has no automatic fix.",
            severity=Severity.WARNING,
        )


def none_guard_message(candidate: NoneGuardCandidate, lookup: str) -> str:
    return f"Bind {lookup} in its terminal None guard as `{candidate.binding}`"


def none_guard_candidates(
    context: PythonFileContext, code: str, comment_lines: frozenset[int], *, awaited: bool, compact: bool = False
) -> list[NoneGuardCandidate]:
    if context.tree is None:
        return []
    return [
        candidate
        for body in _statement_lists(context.tree, node_index=context.node_index)
        for index in range(len(body) - 1)
        if (candidate := _guard_candidate(body, index, context, code, comment_lines, awaited=awaited, compact=compact))
        is not None
    ]


def _guard_candidate(
    body: Sequence[ast.stmt],
    index: int,
    context: PythonFileContext,
    code: str,
    comment_lines: frozenset[int],
    *,
    awaited: bool,
    compact: bool,
) -> NoneGuardCandidate | None:
    assignment, guard = body[index], body[index + 1]
    candidate = _candidate(
        assignment, guard, context.source, context.source_lines, comment_lines, awaited=awaited, compact=compact
    )
    if candidate is None or not isinstance(assignment, ast.Assign) or not isinstance(guard, ast.If):
        return None
    name, value, is_not_none = candidate
    later_flow = name_flow(body[index + 2 :], name)
    if (is_not_none and later_flow in {"ambiguous", "loaded"}) or (not is_not_none and later_flow != "loaded"):
        return None
    if any(is_suppressed(context.source_lines, node.lineno, code) for node in (assignment, guard)):
        return None
    if (expression := ast.get_source_segment(context.source, value)) is None:
        return None
    binding = f"if ({name} := {expression.strip()}) is {'not ' if is_not_none else ''}None:"
    return NoneGuardCandidate(assignment, guard, name, binding, is_not_none)


def _context_guard(
    statement: ast.stmt,
    guard: ast.stmt,
    source: str,
    source_lines: Sequence[str],
    comment_lines: frozenset[int],
) -> _ContextGuard | None:
    if not isinstance(statement, ast.With | ast.AsyncWith) or not statement.body or not isinstance(guard, ast.If):
        return None
    lookup = statement.body[-1]
    if (
        not isinstance(lookup, ast.Assign)
        or len(lookup.targets) != 1
        or not isinstance(lookup.targets[0], ast.Name)
        or not isinstance(lookup.value, ast.Await)
        or not isinstance(lookup.value.value, ast.Call)
    ):
        return None
    if (
        lookup.lineno != lookup.end_lineno
        or guard.lineno != (lookup.end_lineno or 0) + 1
        or guard.orelse
        or not guard.body
    ):
        return None
    if not isinstance(guard.body[-1], ast.Return | ast.Raise) or not all(
        isinstance(node, ast.Assign | ast.AnnAssign) for node in guard.body[:-1]
    ):
        return None
    name = lookup.targets[0].id
    kind = _none_guard_kind(guard.test, name)
    if kind is None or _loads_name(lookup.value, name):
        return None
    usage = _NameUsage(name)
    for node in guard.body:
        usage.visit(node)
    if (
        usage.rebound
        or kind != usage.loaded
        or comment_lines.intersection(range(lookup.lineno, (guard.end_lineno or guard.lineno) + 1))
    ):
        return None
    expression = ast.get_source_segment(source, lookup.value)
    indentation = source_lines[lookup.lineno - 1][: lookup.col_offset].expandtabs(8)
    if (
        expression is None
        or len(f"{indentation}if ({name} := {expression}) is {'not ' if kind else ''}None:") > _MAX_COMBINED_LINE_LENGTH
    ):
        return None
    return _ContextGuard(lookup, name, kind)


def _candidate(
    assignment: ast.stmt,
    guard: ast.stmt,
    source: str,
    source_lines: Sequence[str],
    comment_lines: frozenset[int],
    *,
    awaited: bool,
    compact: bool,
) -> _WalrusCandidate | None:
    if not (
        isinstance(assignment, ast.Assign)
        and len(assignment.targets) == 1
        and isinstance(assignment.targets[0], ast.Name)
        and _lookup_value(assignment.value, awaited=awaited)
        and assignment.end_lineno is not None
        and assignment.lineno == assignment.end_lineno
        and isinstance(guard, ast.If)
        and guard.lineno == assignment.end_lineno + 1
        and guard.col_offset == assignment.col_offset
        and guard.test.end_lineno == guard.lineno
        and not guard.orelse
        and guard.body
        and all(isinstance(statement, (ast.Assign, ast.AnnAssign, ast.Expr)) for statement in guard.body[:-1])
        and isinstance(guard.body[-1], (ast.Return, ast.Raise, ast.Continue))
        and not (compact and sum(isinstance(node, ast.Call) for node in walk_ast(assignment.value)) != 1)
    ):
        return None
    name = assignment.targets[0].id
    is_not_none = _none_guard_kind(guard.test, name)
    if is_not_none is None or _loads_name(assignment.value, name):
        return None
    usage = _NameUsage(name)
    for statement in guard.body:
        usage.visit(statement)
    if (
        usage.rebound
        or (is_not_none != usage.loaded)
        or comment_lines.intersection(range(assignment.lineno, guard.lineno))
    ):
        return None
    if (expression := ast.get_source_segment(source, assignment.value)) is None:
        return None
    original_line = source_lines[assignment.lineno - 1]
    indentation = original_line[: len(original_line) - len(original_line.lstrip())].expandtabs(8)
    combined = f"{indentation}if ({name} := {expression.strip()}) is {'not ' if is_not_none else ''}None:"
    suffix = _guard_inline_suffix(guard, source, source_lines, comment_lines)
    if suffix is None or len(combined) + len(suffix) > (_COMPACT_LINE_LENGTH if compact else _MAX_COMBINED_LINE_LENGTH):
        return None
    return _WalrusCandidate(name, assignment.value, is_not_none)


def _guard_inline_suffix(
    guard: ast.If, source: str, source_lines: Sequence[str], comment_lines: frozenset[int]
) -> str | None:
    if guard.lineno in comment_lines:
        header = source_lines[guard.lineno - 1].encode("utf-8")
        colon = header.partition(b"#")[0].find(b":", guard.test.end_col_offset or 0)
        return None if colon == -1 else header[colon + 1 :].decode("utf-8").rstrip()
    terminal = guard.body[-1]
    if terminal.lineno != guard.lineno:
        return ""
    terminal_source = ast.get_source_segment(source, terminal)
    return None if terminal_source is None else f" {terminal_source.strip()}"


def _lookup_value(value: ast.expr, *, awaited: bool) -> bool:
    if awaited:
        return isinstance(value, ast.Await) and isinstance(value.value, ast.Call)
    return isinstance(value, ast.Call) and not (
        isinstance(value.func, ast.Attribute) and value.func.attr in _REGEX_MATCH_METHODS
    )


def _none_guard_kind(test: ast.expr, name: str) -> bool | None:
    match test:
        case (
            ast.Compare(
                left=ast.Name(id=checked),
                ops=[ast.Is() | ast.IsNot() as operator],
                comparators=[ast.Constant(value=None)],
            )
            | ast.Compare(
                left=ast.Constant(value=None),
                ops=[ast.Is() | ast.IsNot() as operator],
                comparators=[ast.Name(id=checked)],
            )
        ) if checked == name:
            return isinstance(operator, ast.IsNot)
        case _:
            return None


def _loads_name(node: ast.AST, name: str) -> bool:
    return any(
        isinstance(child, ast.Name) and isinstance(child.ctx, ast.Load) and child.id == name for child in walk_ast(node)
    )


def name_flow(statements: Sequence[ast.stmt], name: str) -> _NameFlow:
    for statement in statements:
        usage = _NameUsage(name)
        usage.visit(statement)
        if usage.loaded and usage.rebound:
            return "ambiguous"
        if usage.rebound:
            return "rebound"
        if usage.loaded:
            return "loaded"
        if isinstance(statement, (ast.Break, ast.Continue, ast.Raise, ast.Return)):
            return "terminal"
    return "none"


@final
class _NameUsage(ast.NodeVisitor):
    def __init__(self, name: str) -> None:
        self.name = name
        self.loaded = False
        self.rebound = False

    def visit_Name(self, node: ast.Name) -> None:
        if node.id != self.name:
            return
        if isinstance(node.ctx, ast.Load):
            self.loaded = True
        elif isinstance(node.ctx, (ast.Store, ast.Del)):
            self.rebound = True

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.rebound |= node.name == self.name

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.rebound |= node.name == self.name

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.rebound |= node.name == self.name

    @override
    def visit_Lambda(self, node: ast.Lambda) -> None:
        """Skip the deferred lambda body when tracking immediate name usage."""

    @override
    def visit_GeneratorExp(self, node: ast.GeneratorExp) -> None:
        """Skip the deferred generator body when tracking immediate name usage."""

    def visit_Import(self, node: ast.Import) -> None:
        self.rebound |= any((alias.asname or alias.name.split(".", maxsplit=1)[0]) == self.name for alias in node.names)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        self.rebound |= any((alias.asname or alias.name) == self.name for alias in node.names)

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        if node.name == self.name:
            self.rebound = True
            return
        self.generic_visit(node)

    def visit_MatchAs(self, node: ast.MatchAs) -> None:
        if node.name == self.name:
            self.rebound = True
            return
        self.generic_visit(node)

    def visit_MatchStar(self, node: ast.MatchStar) -> None:
        self.rebound |= node.name == self.name

    def visit_MatchMapping(self, node: ast.MatchMapping) -> None:
        if node.rest == self.name:
            self.rebound = True
            return
        self.generic_visit(node)

    def visit_Global(self, node: ast.Global) -> None:
        self.rebound |= self.name in node.names

    def visit_Nonlocal(self, node: ast.Nonlocal) -> None:
        self.rebound |= self.name in node.names


def _statement_lists(tree: ast.AST, *, node_index: NodeIndex | None = None) -> list[list[ast.stmt]]:
    result: list[list[ast.stmt]] = []
    for node in walk_ast(tree, index=node_index):
        for field in ("body", "orelse", "finalbody"):
            value: object = getattr(  # sarj-noqa: SARJ557 -- Inspect optional statement-list fields across heterogeneous AST node types.
                node, field, None
            )
            if not object_list(value):
                continue
            statements: list[ast.stmt] = []
            for item in value:
                if not isinstance(item, ast.stmt):
                    break
                statements.append(item)
            else:
                if statements:
                    result.append(statements)
    return result
