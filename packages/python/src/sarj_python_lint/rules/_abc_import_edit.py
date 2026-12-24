import ast
from io import StringIO
from itertools import pairwise
import sys
import tokenize
from typing import TYPE_CHECKING, Final

from sarj_python_lint.rule_base import TextEdit
from sarj_python_lint.rules._scalar_rewrites import import_edit


if TYPE_CHECKING:
    from collections.abc import Sequence

    from sarj_python_lint._file_context import PythonFileContext


_ABC_MODULE: Final = "collections.abc"
_ABC_SOURCES: Final = frozenset({_ABC_MODULE, "typing", "typing_extensions"})
_FUTURE_MODULE: Final = "__future__"


def missing_abc_import(symbol: str, context: PythonFileContext, *, before_line: int) -> TextEdit | None:
    tree = context.tree
    if tree is None or _name_taken(symbol, context):
        return None
    existing = next(
        (
            statement
            for statement in tree.body
            if isinstance(statement, ast.ImportFrom) and statement.module == _ABC_MODULE and statement.level == 0
        ),
        None,
    )
    if existing is not None:
        return _extended_import(existing, symbol, context) if existing.lineno < before_line else None
    return _new_import(symbol, tree.body, context)


def _name_taken(symbol: str, context: PythonFileContext) -> bool:
    inventory = context.binding_inventory
    return (
        inventory.wildcard
        or symbol in inventory.reads
        or symbol in inventory.external_bindings
        or symbol in context.type_parameter_names
        or any(symbol in names for names in inventory.bindings.values())
        or any(
            alias.name == symbol
            for statement in context.nodes(ast.ImportFrom)
            if statement.module in _ABC_SOURCES
            for alias in statement.names
        )
    )


def _extended_import(statement: ast.ImportFrom, symbol: str, context: PythonFileContext) -> TextEdit | None:
    names = statement.names
    if statement.end_lineno == statement.lineno:
        return import_edit(names, symbol)
    lines = context.source_lines
    if _has_comment(lines[statement.lineno - 1 : statement.end_lineno]) or any(
        alias.end_lineno != alias.lineno for alias in names
    ):
        return None
    rows = [statement.lineno, *(alias.lineno for alias in names)]
    last_line = lines[(statement.end_lineno or statement.lineno) - 1].encode("utf-8")
    parenthesized = last_line[: statement.end_col_offset].endswith(b")")
    if not parenthesized or any(first >= second for first, second in pairwise(rows)):
        return import_edit(names, symbol)
    if (following := next((alias for alias in names if alias.name > symbol), None)) is None:
        last = names[-1]
        end = (last.end_col_offset or 0) + 1
        line = lines[last.lineno - 1]
        return _insert(last.lineno, end, f",{_newline(context)}{line[: len(line) - len(line.lstrip())]}{symbol}")
    line = lines[following.lineno - 1]
    indent = line[: len(line) - len(line.lstrip())]
    return _insert(following.lineno, following.col_offset + 1, f"{symbol},{_newline(context)}{indent}")


def _has_comment(lines: Sequence[str]) -> bool:
    text = "\n".join(line.rstrip("\r\n") for line in lines)
    return any(token.type == tokenize.COMMENT for token in tokenize.generate_tokens(StringIO(text).readline))


def _new_import(symbol: str, body: Sequence[ast.stmt], context: PythonFileContext) -> TextEdit | None:
    header = _header_imports(body)
    if not header or _shares_a_line(body):
        return None
    newline = _newline(context)
    text = f"from {_ABC_MODULE} import {symbol}{newline}"
    standard = [statement for statement in header if _standard_library(statement)]
    if standard:
        return _among_standard_imports(standard, text, context)
    futures = [item for item in header if _module(item) == _FUTURE_MODULE]
    if futures:
        return _insert_after(futures[-1], f"{newline}{text}", context)
    return _insert_before(header[0], f"{text}{newline}", context)


def _header_imports(body: Sequence[ast.stmt]) -> list[ast.Import | ast.ImportFrom]:
    header: list[ast.Import | ast.ImportFrom] = []
    for position, statement in enumerate(body):
        match statement:
            case ast.Import() | ast.ImportFrom():
                header.append(statement)
            case ast.Expr(value=ast.Constant(value=str())) if position == 0:
                continue
            case _:
                break
    return header


def _among_standard_imports(
    standard: Sequence[ast.Import | ast.ImportFrom], text: str, context: PythonFileContext
) -> TextEdit | None:
    peers = standard if _sorted_by_module(standard) else [item for item in standard if isinstance(item, ast.ImportFrom)]
    if (previous := _last_smaller(peers)) is not None:
        return _insert_after(previous, text, context)
    return _insert_before((peers or standard)[0], text, context)


def _shares_a_line(body: Sequence[ast.stmt]) -> bool:
    return any((first.end_lineno or first.lineno) >= second.lineno for first, second in pairwise(body))


def _module(statement: ast.Import | ast.ImportFrom) -> str:
    if isinstance(statement, ast.Import):
        return statement.names[0].name
    return statement.module or ""


def _standard_library(statement: ast.Import | ast.ImportFrom) -> bool:
    if isinstance(statement, ast.ImportFrom) and statement.level:
        return False
    root = _module(statement).partition(".")[0]
    return root != _FUTURE_MODULE and root in sys.stdlib_module_names


def _sorted_by_module(statements: Sequence[ast.Import | ast.ImportFrom]) -> bool:
    names = [_module(statement).lower() for statement in statements]
    return names == sorted(names)


def _last_smaller(statements: Sequence[ast.Import | ast.ImportFrom]) -> ast.Import | ast.ImportFrom | None:
    previous = None
    for statement in statements:
        if _module(statement).lower() > _ABC_MODULE:
            break
        previous = statement
    return previous


def _insert_after(statement: ast.stmt, text: str, context: PythonFileContext) -> TextEdit | None:
    line = (statement.end_lineno or statement.lineno) + 1
    return _insert(line, 1, text) if line <= len(context.source_lines) else None


def _insert_before(statement: ast.stmt, text: str, context: PythonFileContext) -> TextEdit | None:
    above = context.source_lines[statement.lineno - 2].strip() if statement.lineno > 1 else ""
    if above.startswith("#") or (statement.lineno == 1 and context.source.startswith("\ufeff")):
        return None
    return _insert(statement.lineno, 1, text)


def _newline(context: PythonFileContext) -> str:
    return "\r\n" if "\r\n" in context.source else "\n"


def _insert(line: int, col: int, text: str) -> TextEdit:
    return TextEdit(line, col, line, col, text)
