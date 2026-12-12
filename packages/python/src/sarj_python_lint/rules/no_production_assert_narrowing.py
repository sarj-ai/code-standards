from __future__ import annotations

import ast
from pathlib import PurePosixPath
import re
from typing import TYPE_CHECKING, Final, final, override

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
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_SCRIPT_PATH: Final = re.compile(r"(?:^|/)(?:scripts?|tools|bin|release|benchmark)/")

_BAD_EXAMPLE: Final = """\
def format_user(name: str | None) -> str:
    assert name is not None
    return name.upper()
"""

_GOOD_EXAMPLE: Final = """\
def format_user(name: str) -> str:
    return name.upper()
"""


@final
class NoProductionAssertNarrowing(Rule):
    id = "no-production-assert-narrowing"
    code = "SARJ727"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Narrow types via contracts or explicit `match` instead of `assert x is not None` or `assert isinstance(...)` in production code.",
        rationale=(
            "Using `assert x is not None` or `assert isinstance(x, T)` in production code erases the proof at "
            "runtime under `python -O` and papers over a wider-than-necessary parameter, state, or union contract."
        ),
        remediation=(
            "Narrow the parameter or state type so the witness is already proven at the call site, pass the "
            "narrowed value directly, or dispatch exhaustively with `match` and raise an explicit error if needed."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports `assert` statements in production modules whose condition (or an `and`-conjunct of its "
                "condition) checks `<expr> is not None`, `isinstance(<expr>, <Type>)`, or `not isinstance(...)`."
            ),
            "Excludes test files, test-support modules, generated files, and script/tools/bin/release/benchmark paths.",
        ),
        examples={
            "assert-is-not-none-narrowing": RuleExample(
                title="Production function uses assert is not None to silence a nullable contract",
                outcome=ExampleOutcome.MATCH,
                files={"app/users.py": _BAD_EXAMPLE},
                focus_path="app/users.py",
                expected_count=1,
                public=True,
            ),
            "narrowed-parameter-type": RuleExample(
                title="Function accepts the narrowed non-null contract directly",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/users.py": _GOOD_EXAMPLE},
                focus_path="app/users.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.tree is None
            or context.generated
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        if _SCRIPT_PATH.search(PurePosixPath(str(context.path)).as_posix()):
            return []
        diagnostics: list[Diagnostic] = []
        for stmt in context.nodes(ast.Assert):
            if context.suppressions.is_suppressed(stmt.lineno, self.code):
                continue
            kind = _narrowing_kind(stmt.test)
            if kind is None:
                continue
            message = (
                f"Avoid production `assert` {kind} for type narrowing (stripped under `python -O`); "
                "narrow the parameter or state type, pass the proven witness directly, or use exhaustive `match`."
            )
            diagnostics.append(
                Diagnostic(context.path, stmt.lineno, stmt.col_offset + 1, self.code, message, Severity.WARNING)
            )
        return sorted(diagnostics, key=lambda item: (item.line, item.col))


def _narrowing_kind(test: ast.expr) -> str | None:
    for conjunct in _and_conjuncts(test):
        if _is_not_none_compare(conjunct):
            return "`is not None`"
        if _is_isinstance_check(conjunct):
            return "`isinstance(...)`"
    return None


def _and_conjuncts(node: ast.expr) -> list[ast.expr]:
    if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.And):
        result: list[ast.expr] = []
        for value in node.values:
            result.extend(_and_conjuncts(value))
        return result
    return [node]


def _is_not_none_compare(node: ast.expr) -> bool:
    match node:
        case ast.Compare(left=left, ops=[ast.IsNot()], comparators=[right]):
            return (isinstance(right, ast.Constant) and right.value is None) or (
                isinstance(left, ast.Constant) and left.value is None
            )
        case _:
            return False


def _is_isinstance_check(node: ast.expr) -> bool:
    match node:
        case ast.Call(func=func) if terminal_name(func) == "isinstance":
            return True
        case ast.UnaryOp(op=ast.Not(), operand=ast.Call(func=func)) if terminal_name(func) == "isinstance":
            return True
        case _:
            return False
