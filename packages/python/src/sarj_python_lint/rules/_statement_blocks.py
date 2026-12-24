from __future__ import annotations

import ast
from typing import TYPE_CHECKING, Final

from sarj_python_lint.rules._ast_index import nodes


if TYPE_CHECKING:
    from collections.abc import Sequence


_BLOCK_OWNERS: Final = (
    ast.Module,
    ast.FunctionDef,
    ast.AsyncFunctionDef,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.With,
    ast.AsyncWith,
    ast.If,
    ast.Try,
    ast.TryStar,
    ast.ExceptHandler,
    ast.match_case,
)


def statement_blocks(tree: ast.Module, *, include_module: bool = False) -> list[Sequence[ast.stmt]]:
    blocks: list[Sequence[ast.stmt]] = []
    for node in nodes(tree, *_BLOCK_OWNERS):
        blocks.extend(
            stmts
            for attr in ("body", "orelse", "finalbody")
            if (stmts := _stmt_list_attr(node, attr, include_module=include_module))
        )
    return blocks


def _stmt_list_attr(node: ast.AST, attr: str, *, include_module: bool) -> Sequence[ast.stmt] | None:
    match (node, attr):
        case (ast.Module(body=stmts), "body") if include_module:
            return stmts
        case (
            ast.FunctionDef(body=stmts)
            | ast.AsyncFunctionDef(body=stmts)
            | ast.For(body=stmts)
            | ast.AsyncFor(body=stmts)
            | ast.While(body=stmts)
            | ast.With(body=stmts)
            | ast.AsyncWith(body=stmts)
            | ast.If(body=stmts)
            | ast.Try(body=stmts)
            | ast.TryStar(body=stmts)
            | ast.ExceptHandler(body=stmts)
            | ast.match_case(body=stmts),
            "body",
        ):
            return stmts
        case (
            ast.For(orelse=stmts)
            | ast.AsyncFor(orelse=stmts)
            | ast.While(orelse=stmts)
            | ast.If(orelse=stmts)
            | ast.Try(orelse=stmts)
            | ast.TryStar(orelse=stmts),
            "orelse",
        ):
            return stmts
        case (ast.Try(finalbody=stmts) | ast.TryStar(finalbody=stmts), "finalbody"):
            return stmts
        case _:
            return None
