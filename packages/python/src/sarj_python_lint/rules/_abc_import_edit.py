import ast
from io import StringIO
from itertools import pairwise
import sys
import tokenize
from typing import TYPE_CHECKING, Final

from sarj_python_lint.rule_base import TextEdit
from sarj_python_lint.rules._scalar_rewrites import following_name, import_edit


if TYPE_CHECKING:
    from collections.abc import Sequence

    from sarj_python_lint._file_context import PythonFileContext


_ABC_MODULE: Final = "collections.abc"
_TYPING_MODULE: Final = "typing"
_SOURCES: Final = frozenset({_ABC_MODULE, _TYPING_MODULE, "typing_extensions"})
_CONTEXTLIB_MODULE: Final = "contextlib"
_FUTURE_MODULE: Final = "__future__"
_BLANK_LINES_BEFORE_A_DEFINITION: Final = 2


def missing_abc_import(symbol: str, context: PythonFileContext, *, before_line: int) -> TextEdit | None:
    return _missing_import(_ABC_MODULE, symbol, context, before_line=before_line)


def missing_typing_import(symbol: str, context: PythonFileContext, *, before_line: int) -> TextEdit | None:
    return _missing_import(_TYPING_MODULE, symbol, context, before_line=before_line)


def missing_contextlib_import(symbol: str, context: PythonFileContext, *, before_line: int) -> TextEdit | None:
    return _missing_import(_CONTEXTLIB_MODULE, symbol, context, before_line=before_line)


def missing_from_import(module: str, symbol: str, context: PythonFileContext, *, before_line: int) -> TextEdit | None:
    if context.tree is None or _name_taken(symbol, context):
        return None
    existing = _from_import(module, context.tree)
    return _extended_import(existing, symbol, context) if existing and existing.lineno < before_line else None


def _missing_import(module: str, symbol: str, context: PythonFileContext, *, before_line: int) -> TextEdit | None:
    tree = context.tree
    if tree is None or _name_taken(symbol, context):
        return None
    if (existing := _from_import(module, tree)) is not None:
        return _extended_import(existing, symbol, context) if existing.lineno < before_line else None
    return _new_import(module, symbol, tree.body, context)


def runtime_abc_import(
    symbols: Sequence[str], context: PythonFileContext, *, before_line: int
) -> tuple[TextEdit, ...] | None:
    tree = context.tree
    if tree is None:
        return None
    if (existing := _from_import(_ABC_MODULE, tree)) is None:
        added = _new_import(_ABC_MODULE, ", ".join(symbols), tree.body, context)
        return None if added is None else (added,)
    wanted = frozenset(symbols)
    if existing.lineno >= before_line or any(alias.asname and alias.name in wanted for alias in existing.names):
        return None
    texts: dict[tuple[int, int], str] = {}
    for symbol in symbols:
        if (edit := _extended_import(existing, symbol, context)) is None:
            return None
        point = (edit.start_line, edit.start_col)
        texts[point] = texts.get(point, "") + edit.replacement
    return tuple(_insert(line, column, text) for (line, column), text in texts.items())


def _from_import(module: str, tree: ast.Module) -> ast.ImportFrom | None:
    return next(
        (
            statement
            for statement in tree.body
            if isinstance(statement, ast.ImportFrom) and statement.module == module and statement.level == 0
        ),
        None,
    )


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
            if statement.module in _SOURCES
            for alias in statement.names
        )
    )


def _extended_import(statement: ast.ImportFrom, symbol: str, context: PythonFileContext) -> TextEdit | None:
    names = statement.names
    if statement.end_lineno == statement.lineno:
        return import_edit(names, symbol)
    lines = context.source_lines
    if may_have_comment(lines[statement.lineno - 1 : statement.end_lineno]) or any(
        alias.end_lineno != alias.lineno for alias in names
    ):
        return None
    rows = [statement.lineno, *(alias.lineno for alias in names)]
    last_line = lines[(statement.end_lineno or statement.lineno) - 1].encode("utf-8")
    parenthesized = last_line[: statement.end_col_offset].endswith(b")")
    if not parenthesized or any(first >= second for first, second in pairwise(rows)):
        return import_edit(names, symbol)
    if (following := following_name(names, symbol)) is None:
        last = names[-1]
        end = (last.end_col_offset or 0) + 1
        line = lines[last.lineno - 1]
        return _insert(last.lineno, end, f",{_newline(context)}{line[: len(line) - len(line.lstrip())]}{symbol}")
    line = lines[following.lineno - 1]
    indent = line[: len(line) - len(line.lstrip())]
    return _insert(following.lineno, following.col_offset + 1, f"{symbol},{_newline(context)}{indent}")


def may_have_comment(lines: Sequence[str]) -> bool:
    text = "\n".join(line.rstrip("\r\n") for line in lines)
    try:
        return any(token.type == tokenize.COMMENT for token in tokenize.generate_tokens(StringIO(text).readline))
    except SyntaxError, tokenize.TokenError:
        return True


def _new_import(module: str, symbol: str, body: Sequence[ast.stmt], context: PythonFileContext) -> TextEdit | None:
    header = _header_imports(body)
    if _shares_a_line(body):
        return None
    newline = _newline(context)
    text = f"from {module} import {symbol}{newline}"
    if not header:
        return _first_import(text, body, context)
    standard = [statement for statement in header if _standard_library(statement)]
    if standard:
        return _among_standard_imports(module, standard, text, context)
    futures = [item for item in header if _module(item) == _FUTURE_MODULE]
    if futures:
        return _insert_after(futures[-1], f"{newline}{text}", context)
    return _insert_before(header[0], f"{text}{newline}", context)


def _first_import(text: str, body: Sequence[ast.stmt], context: PythonFileContext) -> TextEdit | None:
    newline = _newline(context)
    match body:
        case [
            ast.Expr(value=ast.Constant(value=str())) as docstring,
            ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef() as following,
            *_,
        ]:
            between = context.source_lines[docstring.end_lineno or docstring.lineno : _first_line(following) - 1]
            if any(line.strip() for line in between) or len(between) != _BLANK_LINES_BEFORE_A_DEFINITION:
                return None
            return _insert_after(docstring, f"{newline}{text}", context)
        case [ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef() as definition, *_] if _first_line(
            definition
        ) == 1 and not context.source.startswith("\ufeff"):
            return _insert(1, 1, f"{text}{newline}{newline}")
        case _:
            return None


def _first_line(statement: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> int:
    return min([statement.lineno, *(decorator.lineno for decorator in statement.decorator_list)])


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
    module: str, standard: Sequence[ast.Import | ast.ImportFrom], text: str, context: PythonFileContext
) -> TextEdit | None:
    peers = standard if _sorted_by_module(standard) else [item for item in standard if isinstance(item, ast.ImportFrom)]
    if (previous := _last_smaller(module, peers)) is not None:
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


def _last_smaller(module: str, statements: Sequence[ast.Import | ast.ImportFrom]) -> ast.Import | ast.ImportFrom | None:
    previous = None
    for statement in statements:
        if _module(statement).lower() > module:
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
