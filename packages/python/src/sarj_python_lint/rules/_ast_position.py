from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from sarj_python_lint.rule_base import TextEdit


if TYPE_CHECKING:
    import ast


@dataclass(frozen=True, order=True, slots=True)
class AstPosition:
    line: int
    column: int


def ast_position(node: ast.AST, *, missing: int) -> AstPosition:
    return AstPosition(
        line=getattr(  # sarj-noqa: SARJ557 -- Generic AST markers may omit source locations; preserve the caller fallback.
            node, "lineno", missing
        ),
        column=getattr(  # sarj-noqa: SARJ557 -- Generic AST markers may omit source locations; preserve the caller fallback.
            node, "col_offset", missing
        ),
    )


def node_start(node: ast.stmt | ast.expr) -> AstPosition:
    return AstPosition(node.lineno, node.col_offset)


def node_end(node: ast.stmt | ast.expr) -> AstPosition:
    return AstPosition(node.end_lineno or node.lineno, node.end_col_offset or node.col_offset)


def edit_between(start: AstPosition, end: AstPosition, replacement: str) -> TextEdit:
    return TextEdit(start.line, start.column + 1, end.line, end.column + 1, replacement)
