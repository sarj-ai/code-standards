import ast
import builtins
from typing import TYPE_CHECKING, Final, NamedTuple

from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import assigned_names


if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

    from sarj_python_lint.rules._project_index import SourceUnit


_BUILTINS: Final = frozenset(dir(builtins))
_MINIMUM_NODES: Final = 16

type _Meaning = _Value | str


class _Value(NamedTuple):
    expression: str
    names: tuple[_Meaning, ...]
    literal: bool


class ShortCopy(NamedTuple):
    differing_constant: str | None


def is_substantial(body: Sequence[ast.stmt]) -> bool:
    nodes = 0
    for statement in body:
        for node in walk_ast(statement):
            nodes += not isinstance(node, ast.expr_context)
            if nodes >= _MINIMUM_NODES:
                return True
    return False


def short_copy(names: Collection[str], unit: SourceUnit, other: SourceUnit) -> ShortCopy | None:
    differing: list[str] = []
    for name in sorted(names):
        match _meaning(unit, name), _meaning(other, name):
            case (None, _) | (_, None):
                return None
            case (here, there) if here == there:
                continue
            case (_Value(literal=True), _Value(literal=True)):
                differing.append(name)
            case _:
                return None
    if len(differing) > 1:
        return None
    return ShortCopy(differing[0] if differing else None)


def _meaning(unit: SourceUnit, name: str, *, inside: frozenset[str] = frozenset()) -> _Meaning | None:
    if unit.tree is None or name in inside:
        return None
    match [statement for statement in unit.tree.body if name in _bound_by(statement)]:
        case []:
            return _imported_or_builtin(unit, name)
        case [
            ast.Assign(targets=[ast.Name()], value=value) | ast.AnnAssign(target=ast.Name(), value=ast.expr() as value)
        ]:
            return _value(unit, value, inside=inside | {name})
        case _:
            return None


def _imported_or_builtin(unit: SourceUnit, name: str) -> str | None:
    if (symbol := unit.imports.get(name)) is not None:
        return f"{symbol.module}.{symbol.name}".rstrip(".")
    return name if name in _BUILTINS else None


def _value(unit: SourceUnit, value: ast.expr, *, inside: frozenset[str]) -> _Value | None:
    names: list[_Meaning] = []
    for name in sorted({node.id for node in walk_ast(value) if isinstance(node, ast.Name)}):
        if (meaning := _meaning(unit, name, inside=inside)) is None:
            return None
        names.append(meaning)
    return _Value(ast.dump(value), tuple(names), isinstance(value, ast.Constant))


def _bound_by(statement: ast.stmt) -> Collection[str]:
    match statement:
        case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
            return (name,)
        case _:
            return frozenset(assigned_names(walk_ast(statement)))
