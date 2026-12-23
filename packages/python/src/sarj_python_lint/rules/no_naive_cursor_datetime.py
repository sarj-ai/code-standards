from __future__ import annotations

import ast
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
from sarj_python_lint.rules._ast_index import children as child_nodes
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._model_scope import parse_annotation, union_members
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_PATH = "app/pagination.py"
_BAD = """from datetime import datetime
from typing import NamedTuple


class PageCursor(NamedTuple):
    created_at: datetime
    row_id: str

    @staticmethod
    def decode(cursor: str) -> PageCursor:
        created_at, _, row_id = cursor.rpartition("|")
        return PageCursor(datetime.fromisoformat(created_at), row_id)
"""
_GOOD = _BAD.replace(
    "        return PageCursor(datetime.fromisoformat(created_at), row_id)\n",
    "        after = PageCursor(datetime.fromisoformat(created_at), row_id)\n"
    "        if after.created_at.tzinfo is None:\n"
    '            raise ValueError("cursor timestamp needs an offset")\n'
    "        return after\n",
)
_OFFSET_ATTRIBUTES = frozenset({"tzinfo", "utcoffset", "astimezone"})
_DATETIME = frozenset({"datetime"})


@final
class NoNaiveCursorDatetime(Rule):
    id = "no-naive-cursor-datetime"
    code = "SARJ704"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Reject offset-less timestamps when decoding a page cursor.",
        rationale=(
            "A cursor is client text. `datetime.fromisoformat` accepts a timestamp without an offset and returns "
            "a naive value, which then raises when compared with aware rows or binds as the server's local time."
        ),
        remediation="Reject the cursor when the parsed value's `tzinfo` is None.",
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports `datetime.fromisoformat` inside a function, or a method of a class, whose name contains "
                "`cursor` or that takes a `str` parameter so named, when that function reads no `tzinfo`, "
                "`utcoffset` or `astimezone`."
            ),
            "Tests and generated files are excluded.",
        ),
        examples={
            "naive-cursor": RuleExample(
                title="A cursor timestamp is accepted without an offset",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BAD},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "aware-cursor": RuleExample(
                title="A cursor timestamp without an offset is rejected",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _GOOD},
                focus_path=_PATH,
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
            or "fromisoformat" not in context.symbol_source
        ):
            return []
        return [
            Diagnostic(
                context.path,
                call.lineno,
                call.col_offset + 1,
                self.code,
                f"`{ast.unparse(call)}` accepts a cursor timestamp without an offset; reject it when `tzinfo` is None.",
                severity=Severity.ERROR,
            )
            for call in context.nodes(ast.Call)
            if isinstance(call.func, ast.Attribute)
            and call.func.attr == "fromisoformat"
            and context.module_imports.resolves(call.func.value, sources=_DATETIME, symbol="datetime")
            and _unchecked_cursor_decoder(context, call)
            and not context.suppressions.is_suppressed(call.lineno, self.code)
        ]


def _unchecked_cursor_decoder(context: PythonFileContext, call: ast.Call) -> bool:
    function = context.parents.get(call)
    while function is not None and not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
        function = context.parents.get(function)
    if function is None:
        return False
    owner = _enclosing_class(context, function)
    arguments = function.args
    named = (
        "cursor" in function.name.lower()
        or (owner is not None and "cursor" in owner.name.lower())
        or any(
            "cursor" in argument.arg.lower() and argument.annotation is not None and _includes_str(argument.annotation)
            for argument in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs)
        )
    )
    return named and not _has_offset_check(function)


def _has_offset_check(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    pending: list[ast.AST] = list(function.body)
    while pending:
        match pending.pop():
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef() | ast.Lambda():
                continue
            case ast.Attribute(attr=attr) if attr in _OFFSET_ATTRIBUTES:
                return True
            case node:
                pending.extend(child_nodes(node))
    return False


def _enclosing_class(context: PythonFileContext, node: ast.AST) -> ast.ClassDef | None:
    parent = context.parents.get(node)
    while parent is not None:
        if isinstance(parent, ast.ClassDef):
            return parent
        parent = context.parents.get(parent)
    return None


def _includes_str(annotation: ast.expr) -> bool:
    pending: list[ast.expr] = [annotation]
    while pending:
        current = parse_annotation(pending.pop())
        match current:
            case ast.Name(id="str") | ast.Attribute(value=ast.Name(id="builtins"), attr="str"):
                return True
            case ast.BinOp(op=ast.BitOr()):
                pending.extend(union_members(current))
            case ast.Subscript(value=wrapper, slice=inner):
                name = terminal_name(wrapper)
                if name in {"Optional", "Union"}:
                    pending.extend(union_members(current))
                elif name == "Annotated" and isinstance(inner, ast.Tuple) and inner.elts:
                    pending.append(inner.elts[0])
            case _:
                continue
    return False
