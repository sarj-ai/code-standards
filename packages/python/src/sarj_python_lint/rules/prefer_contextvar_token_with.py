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
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._native_object_contracts import SourcePosition
from sarj_python_lint.rules._py314_projects import Py314Projects
from sarj_python_lint.rules._suite_flow import previous_statements


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_PYPROJECT: Final = '[project]\nname = "app"\nversion = "0.1.0"\nrequires-python = ">=3.14"\n'
_OLDER_PYPROJECT: Final = _PYPROJECT.replace("3.14", "3.13")
_PRELUDE: Final = 'from contextvars import ContextVar\n\n_tenant = ContextVar("tenant", default="")\n\n\n'
_BAD: Final = f"""{_PRELUDE}def serve(tenant, handler):
    token = _tenant.set(tenant)
    try:
        return handler()
    finally:
        _tenant.reset(token)
"""
_GOOD: Final = f"""{_PRELUDE}def serve(tenant, handler):
    with _tenant.set(tenant):
        return handler()
"""
_MORE_CLEANUP: Final = f"""{_PRELUDE}def serve(tenant, handler, report):
    token = _tenant.set(tenant)
    try:
        return handler()
    finally:
        _tenant.reset(token)
        report()
"""


@final
class PreferContextvarTokenWith(Rule):
    id = "prefer-contextvar-token-with"
    code = "SARJ802"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Use a ContextVar token as a context manager instead of resetting it in `finally`.",
        rationale=(
            "Since Python 3.14, the token that `ContextVar.set` returns restores the previous value when its `with` "
            "block ends. The hand-written `try`/`finally` takes four more lines, and a forgotten reset leaks the value "
            "into later work in the same context."
        ),
        remediation="Replace the assignment, `try` and `finally` with `with variable.set(value):`.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Checks files whose nearest `pyproject.toml` requires Python 3.14 or newer and does not pin them lower.",
            "Checks variables bound to `ContextVar(...)` in the same file; an imported variable is not reported.",
            (
                "Reports only a `finally` that does nothing but reset a token set on the line before `try` and used "
                "nowhere else."
            ),
            "Checks functions only, because other code can read a token stored by a module or a class.",
            "Does not fix a `try` with `except` or `else` clauses, or one that shares its lines with comments or other code.",
        ),
        examples={
            "reset-in-finally": RuleExample(
                title="A token is stored only to reset it",
                outcome=ExampleOutcome.MATCH,
                files={"pyproject.toml": _PYPROJECT, "app/serve.py": _BAD},
                focus_path="app/serve.py",
                expected_count=1,
                public=True,
                fixed_files={"app/serve.py": _GOOD},
            ),
            "token-as-context-manager": RuleExample(
                title="The token restores the previous value itself",
                outcome=ExampleOutcome.NO_MATCH,
                files={"pyproject.toml": _PYPROJECT, "app/serve.py": _GOOD},
                focus_path="app/serve.py",
                expected_count=0,
                public=True,
            ),
            "more-cleanup-after-reset": RuleExample(
                title="The `finally` block does more than reset the token",
                outcome=ExampleOutcome.NO_MATCH,
                files={"pyproject.toml": _PYPROJECT, "app/serve.py": _MORE_CLEANUP},
                focus_path="app/serve.py",
                expected_count=0,
                public=False,
            ),
            "older-python": RuleExample(
                title="The project still supports Python 3.13",
                outcome=ExampleOutcome.NO_MATCH,
                files={"pyproject.toml": _OLDER_PYPROJECT, "app/serve.py": _BAD},
                focus_path="app/serve.py",
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    def __init__(self) -> None:
        self._projects = Py314Projects()

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            "ContextVar" not in context.symbol_source
            or context.generated
            or context.tree is None
            or not (resets := list(_token_resets(context)))
            or not self._projects.includes(context.path)
        ):
            return []
        return [
            Diagnostic(
                context.path,
                reset.assignment.lineno,
                reset.assignment.col_offset + 1,
                self.code,
                f"Use `with {reset.variable}.set(...):`; the token restores the previous value when the block ends.",
                severity=Severity.WARNING,
                fixes=_build_fix(reset, context),
            )
            for reset in resets
        ]


@dataclass(frozen=True, slots=True)
class _TokenReset:
    variable: str
    assignment: ast.Assign
    value: ast.Call
    guarded: ast.Try
    reset: ast.Expr


def _token_resets(context: PythonFileContext) -> Iterator[_TokenReset]:
    for guarded in context.nodes(ast.Try):
        match guarded.finalbody, previous_statements(guarded, context.parents[guarded])[-1:]:
            case (
                [
                    ast.Expr(
                        value=ast.Call(
                            func=ast.Attribute(value=ast.Name(id=variable), attr="reset"),
                            args=[ast.Name(id=token)],
                            keywords=[],
                        )
                    ) as reset
                ],
                (
                    ast.Assign(
                        targets=[ast.Name(id=stored)],
                        value=ast.Call(
                            func=ast.Attribute(value=ast.Name(id=assigned) as receiver, attr="set"),
                            args=[_],
                            keywords=[],
                        ) as value,
                    ) as assignment,
                ),
            ) if (
                stored == token
                and assigned == variable
                and _is_context_variable(receiver, context)
                and not _token_is_used_elsewhere(token, assignment, guarded, reset, context)
            ):
                yield _TokenReset(variable, assignment, value, guarded, reset)
            case _:
                pass


def _is_context_variable(receiver: ast.Name, context: PythonFileContext) -> bool:
    provenance = context.resource_provenance
    if receiver.id in provenance.mutated:
        return False
    binding = provenance.runtime_binding(receiver.id, receiver)
    if not isinstance(binding, ast.Name):
        return False
    constructor = provenance.assignment_value(binding, receiver)
    return (
        isinstance(constructor, ast.Call)
        and provenance.runtime_import_name(constructor.func) == "contextvars.ContextVar"
    )


def _token_is_used_elsewhere(
    token: str, assignment: ast.Assign, guarded: ast.Try, reset: ast.Expr, context: PythonFileContext
) -> bool:
    own = {id(node) for statement in (assignment, reset) for node in walk_ast(statement)}
    scope = context.resource_provenance.scope(guarded)
    return not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef) or any(
        (isinstance(node, ast.Name) and node.id == token and id(node) not in own)
        or (isinstance(node, ast.Global | ast.Nonlocal) and token in node.names)
        for node in walk_ast(scope)
    )


def _build_fix(found: _TokenReset, context: PythonFileContext) -> tuple[Fix, ...]:
    first, last = found.guarded.body[0], found.guarded.body[-1]
    lines = [line.encode() for line in StringIO(context.source, newline="").readlines()]
    reset_end = _end(found.reset)
    removed = (
        (SourcePosition(found.assignment.lineno, 0), _start(found.assignment), ""),
        (_end(found.assignment.targets[0]), _start(found.value), "="),
        (_end(found.value), _start(first), "try:"),
        (_end(last), _start(found.reset), "finally:"),
        (reset_end, SourcePosition(reset_end.line, len(lines[reset_end.line - 1])), ""),
    )
    if (
        found.guarded.handlers
        or found.guarded.orelse
        or any(_between(lines, start, end).strip() != expected for start, end, expected in removed)
    ):
        return ()
    body = SourcePosition(found.guarded.lineno, found.guarded.col_offset + len("try:"))
    return (
        Fix(
            "Use the token as a context manager",
            AutofixPolicy.SAFE,
            python_source_hash(context.source),
            (
                _edit(_start(found.assignment), _start(found.value), "with "),
                _edit(_end(found.value), body, ":"),
                _edit(_end(last), reset_end, ""),
            ),
        ),
    )


def _start(node: ast.stmt | ast.expr) -> SourcePosition:
    return SourcePosition(node.lineno, node.col_offset)


def _end(node: ast.stmt | ast.expr) -> SourcePosition:
    return SourcePosition(node.end_lineno or node.lineno, node.end_col_offset or node.col_offset)


def _between(lines: Sequence[bytes], start: SourcePosition, end: SourcePosition) -> str:
    covered = list(lines[start.line - 1 : end.line])
    covered[-1] = covered[-1][: end.column]
    covered[0] = covered[0][start.column :]
    return b"".join(covered).decode()


def _edit(start: SourcePosition, end: SourcePosition, replacement: str) -> TextEdit:
    return TextEdit(start.line, start.column + 1, end.line, end.column + 1, replacement)
