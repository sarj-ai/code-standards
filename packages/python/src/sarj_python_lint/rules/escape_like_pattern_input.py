from __future__ import annotations

import ast
import re
from typing import TYPE_CHECKING, final, override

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
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_LIKE = re.compile(r"\b(?:I?LIKE|SIMILAR\s+TO)\b")

_BAD = """def title_filter(search: str, conditions: list[str], params: list[str]) -> None:
    conditions.append("title ILIKE %s")
    params.append(f"%{search}%")
"""
_GOOD = """def escape_like(value: str) -> str:
    return value.replace("\\\\", "\\\\\\\\").replace("%", "\\\\%").replace("_", "\\\\_")


def title_filter(search: str, conditions: list[str], params: list[str]) -> None:
    conditions.append("title ILIKE %s")
    params.append(f"%{escape_like(search)}%")
"""


@final
class EscapeLikePatternInput(Rule):
    id = "escape-like-pattern-input"
    code = "SARJ731"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Escape caller input before wrapping it in LIKE wildcards.",
        rationale=(
            '`f"%{search}%"` passes the caller\'s own `%` and `_` through as wildcards, so a search for `50%` or '
            "`a_b` matches rows that do not contain it, and a crafted pattern costs a full backtracking scan."
        ),
        remediation=(
            "Escape backslash, `%` and `_` in the input before adding the wildcards, for example "
            "`value.replace('\\\\', '\\\\\\\\').replace('%', '\\\\%').replace('_', '\\\\_')`. PostgreSQL, ClickHouse "
            "and MySQL treat backslash as the LIKE escape by default; elsewhere declare it with an ESCAPE clause."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports an f-string made only of a `%` wildcard and one interpolated value on either or both sides, "
                "in a production function that also contains an uppercase LIKE, ILIKE or SIMILAR TO SQL string, in "
                "any SQL dialect."
            ),
            (
                "The value must be a parameter of that function, or an attribute or subscript of one, that the "
                "function never rebinds; any call, including an escape helper, is treated as escaped. String "
                "concatenation, `str.format` and SQL-side `'%' || value` are not inferred."
            ),
        ),
        examples={
            "unescaped-like-input": RuleExample(
                title="Caller input becomes a LIKE pattern unescaped",
                outcome=ExampleOutcome.MATCH,
                files={"app/document_store.py": _BAD},
                focus_path="app/document_store.py",
                expected_count=1,
                public=True,
            ),
            "escaped-like-input": RuleExample(
                title="Caller input is escaped before the wildcards are added",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/document_store.py": _GOOD},
                focus_path="app/document_store.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            is_test_path(context.path)
            or ("%" not in context.source and "\\" not in context.source)
            or context.tree is None
            or context.generated
        ):
            return []
        findings: list[Diagnostic] = []
        for pattern in context.nodes(ast.JoinedStr):
            value = _wrapped_value(pattern)
            function = _enclosing_function(pattern, context)
            if value is None or function is None or not _caller_input(value, function) or not _queries_like(function):
                continue
            findings.append(
                Diagnostic(
                    context.path,
                    pattern.lineno,
                    pattern.col_offset + 1,
                    self.code,
                    f"`{ast.unparse(value)}` becomes a LIKE pattern unescaped, so its own `%` and `_` act as "
                    "wildcards. Escape backslash, `%` and `_` before adding the wildcards.",
                    severity=Severity.ERROR,
                )
            )
        return findings


def _wrapped_value(pattern: ast.JoinedStr) -> ast.expr | None:
    match pattern.values:
        case (
            [ast.Constant(value="%"), ast.FormattedValue() as formatted]
            | [ast.FormattedValue() as formatted, ast.Constant(value="%")]
            | [ast.Constant(value="%"), ast.FormattedValue() as formatted, ast.Constant(value="%")]
        ):
            return formatted.value if formatted.conversion == -1 and formatted.format_spec is None else None
        case _:
            return None


def _enclosing_function(node: ast.AST, context: PythonFileContext) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    current = context.parents.get(node)
    while current is not None and not isinstance(current, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
        current = context.parents.get(current)
    return current if isinstance(current, ast.FunctionDef | ast.AsyncFunctionDef) else None


def _caller_input(value: ast.expr, function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    root = value
    while isinstance(root, ast.Attribute | ast.Subscript):
        root = root.value
    if any(isinstance(node, ast.Call) for node in walk_ast(value)):
        return False
    match root:
        case ast.Name(id=name):
            arguments = function.args
            parameters = {
                argument.arg
                for argument in (
                    *arguments.posonlyargs,
                    *arguments.args,
                    *arguments.kwonlyargs,
                    arguments.vararg,
                    arguments.kwarg,
                )
                if argument is not None
            }
            return name in parameters and not any(
                isinstance(node, ast.Name) and node.id == name and not isinstance(node.ctx, ast.Load)
                for node in walk_ast(function)
            )
        case _:
            return False


def _queries_like(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(
        isinstance(node, ast.Constant) and isinstance(node.value, str) and _LIKE.search(node.value) is not None
        for node in walk_ast(function)
    )
