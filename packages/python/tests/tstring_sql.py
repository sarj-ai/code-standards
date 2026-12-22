from __future__ import annotations

import ast
import re
from typing import TYPE_CHECKING, override


if TYPE_CHECKING:
    from collections.abc import Mapping


_SQL = re.compile(
    r"\b(SELECT\s|INSERT\s+INTO\s|UPDATE\s+\S+\s+SET\s|DELETE\s+FROM\s|WITH\s+\w+\s+AS\s"
    r"|CREATE\s+(?:OR\s+REPLACE\s+)?(?:TABLE|TRIGGER|FUNCTION)\s)",
)
_HOLE = re.compile(r"%s|%\((?P<named>\w+)\)s|(?<!\{)\{(?P<spliced>\w+)\}(?!\})")


def as_tstrings(source: str) -> str | None:
    rewriter = _TStrings()
    tree = ast.parse(source)
    rewriter.visit(tree)
    return ast.unparse(ast.fix_missing_locations(tree)) if rewriter.changed else None


class _TStrings(ast.NodeTransformer):
    def __init__(self) -> None:
        self.changed = False

    @override
    def visit_Call(self, node: ast.Call) -> ast.AST:
        match node:
            case ast.Call(func=ast.Attribute(attr="execute"), args=[query, parameters], keywords=[]) if (
                text := _query(query)
            ) is not None and (bound := _bound(parameters)) is not None:
                node.args = [self._template(text, bound)]
            case ast.Call(func=ast.Attribute(value=constructor, attr="format"), args=[]) if (
                text := _constructed(constructor)
            ) is not None:
                return self._template(text, {item.arg: item.value for item in node.keywords if item.arg is not None})
            case _ if (text := _constructed(node)) is not None:
                return self._template(text, {})
            case _:
                pass
        return self.generic_visit(node)

    @override
    def visit_Constant(self, node: ast.Constant) -> ast.AST:
        return node if (text := _query(node)) is None else self._template(text, {})

    @override
    def visit_JoinedStr(self, node: ast.JoinedStr) -> ast.AST:
        if _SQL.search("".join(str(part.value) for part in node.values if isinstance(part, ast.Constant))) is None:
            return node
        self.changed = True
        return ast.TemplateStr(
            [
                _interpolation(part.value, spliced=True) if isinstance(part, ast.FormattedValue) else part
                for part in node.values
            ]
        )

    @override
    def visit_TemplateStr(self, node: ast.TemplateStr) -> ast.AST:
        return node

    def _template(self, text: str, values: Mapping[str, ast.expr]) -> ast.TemplateStr:
        self.changed = True
        parts: list[ast.expr] = []
        end = 0
        for index, hole in enumerate(_HOLE.finditer(text)):
            name = hole["named"] or hole["spliced"] or str(index)
            value = values.get(name, ast.Name("value" if name.isdigit() else name))
            parts += (
                ast.Constant(text[end : hole.start()]),
                _interpolation(value, spliced=hole["spliced"] is not None),
            )
            end = hole.end()
        return ast.TemplateStr([*parts, ast.Constant(text[end:])])


def _query(node: ast.expr) -> str | None:
    match node:
        case ast.Constant(value=str() as text) if _SQL.search(text) is not None:
            return text
        case _:
            return _constructed(node)


def _constructed(node: ast.expr) -> str | None:
    match node:
        case ast.Call(
            func=ast.Name(id="SQL") | ast.Attribute(attr="SQL"), args=[ast.Constant(value=str() as text)], keywords=[]
        ):
            return text
        case _:
            return None


def _bound(parameters: ast.expr) -> dict[str, ast.expr] | None:
    match parameters:
        case ast.Tuple(elts=values) | ast.List(elts=values):
            return {str(index): value for index, value in enumerate(values)}
        case ast.Dict(keys=keys, values=values):
            return {
                key.value: value
                for key, value in zip(keys, values, strict=True)
                if isinstance(key, ast.Constant) and isinstance(key.value, str)
            }
        case _:
            return None


def _interpolation(value: ast.expr, *, spliced: bool) -> ast.Interpolation:
    spec = ast.JoinedStr([ast.Constant("q")]) if spliced else None
    return ast.Interpolation(value, ast.unparse(value), -1, spec)
