from __future__ import annotations

import ast
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import AutofixPolicy, Fix, TextEdit


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_BASE_AND_CONSTRAINT = 2


@dataclass(frozen=True, slots=True)
class ConstraintRewrite:
    primitive: ast.Name | ast.Attribute
    keyword: ast.keyword
    call: ast.Call
    imports: tuple[TextEdit, ...] = ()


def constraint_fix(
    rewrite: ConstraintRewrite, name: str, owner: ast.stmt, context: PythonFileContext, title: str
) -> tuple[Fix, ...]:
    if (
        not _spans_source(rewrite.primitive, context.source_lines)
        or (edits := _edits(rewrite, name, owner, context)) is None
    ):
        return ()
    return (Fix(title, AutofixPolicy.SAFE, python_source_hash(context.source), (*rewrite.imports, *edits)),)


def annotation_fix(
    primitive: ast.Name | ast.Attribute, name: str, imports: Sequence[TextEdit], context: PythonFileContext, title: str
) -> tuple[Fix, ...]:
    edits = (*imports, _replace(primitive, name))
    return (Fix(title, AutofixPolicy.SUGGESTION, python_source_hash(context.source), edits),)


def following_name(names: Sequence[ast.alias], symbol: str) -> ast.alias | None:
    return next((alias for alias in names if _import_order(alias.name) > _import_order(symbol)), None)


def _import_order(name: str) -> str:
    if len(name) > 1 and name.isupper():
        return f"0{name}"
    return f"1{name}" if name[:1].isupper() else f"2{name}"


def import_edit(names: Sequence[ast.alias], symbol: str) -> TextEdit:
    if (following := following_name(names, symbol)) is not None:
        point = _Point(following.lineno, following.col_offset + 1)
        return _span(point, point, f"{symbol}, ")
    *_, last = names
    point = _Point(last.end_lineno or last.lineno, (last.end_col_offset or 0) + 1)
    return _span(point, point, f", {symbol}")


def _spans_source(node: ast.Name | ast.Attribute, lines: Sequence[str]) -> bool:
    if (
        not isinstance(node, ast.Name)
        or node.end_lineno != node.lineno
        or node.end_col_offset is None
        or not 0 < node.lineno <= len(lines)
    ):
        return False
    return lines[node.lineno - 1].encode("utf-8")[node.col_offset : node.end_col_offset] == node.id.encode("utf-8")


def _edits(
    rewrite: ConstraintRewrite, name: str, owner: ast.stmt, context: PythonFileContext
) -> tuple[TextEdit, ...] | None:
    call = rewrite.call
    others = sorted((*call.args, *(keyword for keyword in call.keywords if keyword is not rewrite.keyword)), key=_start)
    if others:
        return (_replace(rewrite.primitive, name), _keyword_removal(rewrite.keyword, others))
    if isinstance(owner, ast.AnnAssign) and call is owner.value:
        return (_replace(rewrite.primitive, name), _span(_end(owner.annotation), _end(call), ""))
    container = context.parents.get(call)
    subscript = context.parents.get(container) if isinstance(container, ast.Tuple) else None
    if not isinstance(subscript, ast.Subscript) or not isinstance(container, ast.Tuple):
        return None
    if len(container.elts) == _BASE_AND_CONSTRAINT:
        return (_replace(subscript, name),) if container.elts[0] is rewrite.primitive else None
    previous = container.elts[container.elts.index(call) - 1]
    return (_replace(rewrite.primitive, name), _span(_end(previous), _end(call), ""))


def _keyword_removal(keyword: ast.keyword, others: Sequence[ast.expr | ast.keyword]) -> TextEdit:
    following = [item for item in others if _start(item) > _start(keyword)]
    if following:
        return _span(_start(keyword), _start(following[0]), "")
    return _span(_end(others[-1]), _end(keyword), "")


@dataclass(frozen=True, slots=True, order=True)
class _Point:
    line: int
    col: int


def _start(node: ast.expr | ast.keyword) -> _Point:
    return _Point(node.lineno, node.col_offset + 1)


def _end(node: ast.expr | ast.keyword) -> _Point:
    return _Point(node.end_lineno or node.lineno, (node.end_col_offset or 0) + 1)


def _span(start: _Point, end: _Point, replacement: str) -> TextEdit:
    return TextEdit(start.line, start.col, end.line, end.col, replacement)


def _replace(node: ast.expr, replacement: str) -> TextEdit:
    return _span(_start(node), _end(node), replacement)
