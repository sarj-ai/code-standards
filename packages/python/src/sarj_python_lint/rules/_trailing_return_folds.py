import ast
import builtins
from collections.abc import Sequence
import re
from typing import TYPE_CHECKING, Final, NamedTuple


if TYPE_CHECKING:
    from collections.abc import Iterator


_TRAILING_COMMA: Final = re.compile(r",(?=[)\]}])")
_SIMPLE: Final = (
    ast.AnnAssign,
    ast.Assert,
    ast.Assign,
    ast.AugAssign,
    ast.Delete,
    ast.Expr,
    ast.Import,
    ast.ImportFrom,
    ast.Raise,
)
_ORDERED: Final = (ast.Lt, ast.LtE, ast.Gt, ast.GtE)


class ClosingBlock(NamedTuple):
    owner: ast.stmt
    body: Sequence[ast.stmt]
    arms_become_equal: bool


def closing_blocks(
    block: Sequence[ast.stmt], lines: Sequence[str], *, arms_become_equal: bool = False
) -> Iterator[ClosingBlock]:
    match block:
        case [*_, ast.If(body=body, orelse=orelse) as owner]:
            inner = [body, orelse]
            arms_become_equal = arms_become_equal or _arms_become_equal(owner, lines)
        case [*_, (ast.With(body=body) | ast.AsyncWith(body=body)) as owner]:
            inner = [body]
        case [*_, ast.Try(body=body, handlers=handlers, orelse=orelse) as owner]:
            inner = [orelse or body, *(handler.body for handler in handlers)]
        case _:
            return
    for nested in inner:
        yield ClosingBlock(owner, nested, arms_become_equal)
        yield from closing_blocks(nested, lines, arms_become_equal=arms_become_equal)


def folds_without_return(closing: ClosingBlock, lines: Sequence[str]) -> bool:
    only = _only_statement(closing.body)
    return closing.arms_become_equal or (only is not None and (_is_empty(only) or _folds_into(closing, only, lines)))


def _only_statement(block: Sequence[ast.stmt]) -> ast.stmt | None:
    match block:
        case [only] | [only, ast.Return(value=None)]:
            return only
        case _:
            return None


def _is_empty(statement: ast.stmt) -> bool:
    match statement:
        case ast.Pass() | ast.Expr(value=ast.Constant(value=builtins.Ellipsis)):
            return True
        case _:
            return False


def _folds_into(closing: ClosingBlock, only: ast.stmt, lines: Sequence[str]) -> bool:
    match closing.owner:
        case ast.If() as owner:
            return _folds_into_branch(owner, closing.body, only, lines)
        case ast.With():
            return isinstance(only, ast.With)
        case ast.AsyncWith():
            return isinstance(only, ast.AsyncWith)
        case ast.Try(body=body, handlers=[ast.ExceptHandler(body=[ignored])], orelse=[], finalbody=[]):
            return closing.body is body and _is_empty(ignored) and isinstance(only, _SIMPLE)
        case _:
            return False


def _folds_into_branch(owner: ast.If, block: Sequence[ast.stmt], only: ast.stmt, lines: Sequence[str]) -> bool:
    match only:
        case ast.If(orelse=orelse):
            return block is owner.orelse or not (owner.orelse or orelse)
        case ast.Assign(targets=[target], value=value):
            other = owner.orelse if block is owner.body else owner.body
            return (
                _assigns_same_name(target, _only_statement(other))
                or _keeps_the_larger(owner.test, target, value, lines)
                or _removes_an_affix(owner.test, value)
            )
        case ast.Delete() | ast.Expr(value=ast.Call(func=ast.Attribute(attr="remove"))):
            return isinstance(owner.test, ast.Compare) and isinstance(owner.test.ops[0], ast.In)
        case _:
            return False


def _assigns_same_name(target: ast.expr, other: ast.stmt | None) -> bool:
    match target, other:
        case ast.Name(id=name), ast.Assign(targets=[ast.Name(id=second)]):
            return name == second
        case _:
            return False


def _keeps_the_larger(test: ast.expr, target: ast.expr, value: ast.expr, lines: Sequence[str]) -> bool:
    match test:
        case ast.Compare(left=left, ops=[operator], comparators=[right]) if isinstance(operator, _ORDERED):
            return {_text(left, lines), _text(right, lines)} == {_text(target, lines), _text(value, lines)}
        case _:
            return False


def _text(node: ast.expr, lines: Sequence[str]) -> str:
    first, *rest = lines[node.lineno - 1 : node.end_lineno]
    if not rest:
        return _without_layout(first.encode()[node.col_offset : node.end_col_offset].decode())
    last = rest.pop()
    return _without_layout(
        "".join((first.encode()[node.col_offset :].decode(), *rest, last.encode()[: node.end_col_offset].decode()))
    )


def _without_layout(text: str) -> str:
    return _TRAILING_COMMA.sub("", "".join(text.split()).replace("'", '"'))


def _removes_an_affix(test: ast.expr, value: ast.expr) -> bool:
    match test, value:
        case (
            ast.Call(func=ast.Attribute(attr="startswith" | "endswith")),
            ast.Subscript(slice=ast.Slice()),
        ):
            return True
        case _:
            return False


def _arms_become_equal(branch: ast.If, lines: Sequence[str]) -> bool:
    match branch.orelse:
        case [ast.If(body=following)]:
            return _text_without_returns(branch.body, lines) == _text_without_returns(following, lines)
        case _:
            return False


def _text_without_returns(arm: Sequence[ast.stmt], lines: Sequence[str]) -> str:
    kept = lines[arm[0].lineno - 1 : arm[-1].end_lineno]
    return _without_layout("".join(line for line in kept if line.strip() != "return"))
