from __future__ import annotations

import ast
from typing import TYPE_CHECKING

from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import root_name as sequence_root
from sarj_python_lint.rules._binding_inventory import binding_names


if TYPE_CHECKING:
    from collections.abc import Collection, Sequence


_NESTED_SCOPES = (
    ast.FunctionDef,
    ast.AsyncFunctionDef,
    ast.ClassDef,
    ast.Lambda,
    ast.ListComp,
    ast.SetComp,
    ast.DictComp,
    ast.GeneratorExp,
)


def stable_iteration_nodes(body: Sequence[ast.AST], sequence: ast.expr, index: str) -> tuple[ast.AST, ...] | None:
    root = sequence_root(sequence)
    if root is None:
        return None
    nodes = tuple(node for statement in body for node in walk_ast(statement))
    if any(_captures_index(node, index) for node in nodes):
        return None
    if any(name in {root, index} for node in nodes for name in binding_names(node)):
        return None
    if any(
        isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store | ast.Del) and sequence_root(node) == root
        for node in nodes
    ):
        return None
    return nodes


def only_index_reads(nodes: Sequence[ast.AST], index: str, allowed: Collection[ast.Name]) -> bool:
    return all(
        node in allowed
        for node in nodes
        if isinstance(node, ast.Name) and node.id == index and isinstance(node.ctx, ast.Load)
    )


def _captures_index(node: ast.AST, index: str) -> bool:
    if not isinstance(node, _NESTED_SCOPES):
        return False
    eagerly_read = _enclosing_scope_nodes(node)
    return any(
        isinstance(child, ast.Name) and child.id == index and child not in eagerly_read for child in walk_ast(node)
    )


def _enclosing_scope_nodes(node: ast.AST) -> frozenset[ast.AST]:
    match node:
        case (
            ast.ListComp(generators=[first, *_])
            | ast.SetComp(generators=[first, *_])
            | ast.DictComp(generators=[first, *_])
            | ast.GeneratorExp(generators=[first, *_])
        ):
            return frozenset(walk_ast(first.iter))
        case _:
            return frozenset()
