from __future__ import annotations

import ast
import re
from typing import TYPE_CHECKING

from sarj_python_lint.rules._ast_index import children as child_nodes
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from pathlib import Path


_STATEMENT_START = re.compile(
    r"[\s(]*(?:SELECT|WITH|INSERT|UPDATE|DELETE|MERGE|VALUES|LOCK|SET|TRUNCATE|CREATE|ALTER|DROP|REFRESH)\b"
)
_SQL_LINE_END = re.compile(r"[\r\n]")
_CONTINUED_QUOTE = re.compile(r"[ \t\f\v]*(?:--[^\r\n]*)?[\r\n](?:[ \t\f\v\r\n]|--[^\r\n]*[\r\n])*'")
POSTGRES_IDENTIFIER_CONTINUATION = r"[A-Za-z0-9_$\u0080-\U0010ffff]"
POSTGRES_UNQUOTED_IDENTIFIER = rf"[A-Za-z_\u0080-\U0010ffff]{POSTGRES_IDENTIFIER_CONTINUATION}*"
SQL_LITERALS = (ast.Constant, ast.BinOp, ast.JoinedStr, ast.TemplateStr)
SQL_WHITESPACE = " \t\r\n\f\v"
_IDENTIFIER_CONTINUATION = re.compile(POSTGRES_IDENTIFIER_CONTINUATION)
_BOUND_VALUE = "%s"
_SPLICED_SQL = "{spliced}"
_DOLLAR_DELIMITER = re.compile(r"\$(?:[A-Za-z_\u0080-\U0010ffff][A-Za-z0-9_\u0080-\U0010ffff]*)?\$")


def is_store_module(path: Path) -> bool:
    if is_test_path(path):
        return False
    return path.name == "store.py" or path.name.endswith("_store.py") or "stores" in path.parts


def sql_string_value(node: ast.expr, *, interpolation_placeholder: str | None = " ") -> str | None:
    try:
        return _sql_string_value(node, interpolation_placeholder=interpolation_placeholder)
    except RecursionError:
        return None


def composed_sql_text(node: ast.expr) -> str | None:
    return sql_string_value(node, interpolation_placeholder=_SPLICED_SQL if _templates(node) else None)


def _sql_string_value(node: ast.expr, *, interpolation_placeholder: str | None) -> str | None:
    match node:
        case ast.Constant() if isinstance(node.value, str):
            return node.value
        case ast.BinOp() if isinstance(node.op, ast.Add):
            left = _sql_string_value(node.left, interpolation_placeholder=interpolation_placeholder)
            right = _sql_string_value(node.right, interpolation_placeholder=interpolation_placeholder)
            if left is not None and right is not None:
                return left + right
        case ast.JoinedStr() | ast.TemplateStr():
            return _joined_sql_value(node, interpolation_placeholder=interpolation_placeholder)
        case _:
            pass
    return None


def _joined_sql_value(node: ast.JoinedStr | ast.TemplateStr, *, interpolation_placeholder: str | None) -> str | None:
    pieces: list[str] = []
    for value in node.values:
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            pieces.append(value.value)
        elif isinstance(value, ast.Interpolation) and not splices_sql(value):
            pieces.append(_BOUND_VALUE)
        elif isinstance(value, ast.FormattedValue | ast.Interpolation):
            if interpolation_placeholder is None:
                return None
            pieces.append(interpolation_placeholder)
        else:  # pragma: no cover - the parser emits only these forms
            return None
    return "".join(pieces)


def is_statement_template(argument: ast.AST) -> bool:
    value = argument.value if isinstance(argument, ast.keyword) else argument
    if not isinstance(value, ast.expr) or not _templates(value):
        return False
    return _STATEMENT_START.match(strip_sql_noise(sql_string_value(value) or "")) is not None


def splices_sql(interpolation: ast.Interpolation) -> bool:
    match interpolation.format_spec:
        case None | ast.JoinedStr(values=[] | [ast.Constant(value="s" | "b" | "t")]):
            return False
        case _:
            return True


def template_parameters(query: ast.expr) -> ast.Tuple | None:
    templates = _templates(query)
    if not templates:
        return None
    return ast.Tuple(
        elts=[
            part.value
            for template in templates
            for part in template.values
            if isinstance(part, ast.Interpolation) and not splices_sql(part)
        ],
        ctx=ast.Load(),
    )


def spliced_sql(query: ast.expr) -> list[ast.expr]:
    templates = _templates(query)
    if not templates:
        return [query]
    return [
        part.value
        for template in templates
        for part in template.values
        if isinstance(part, ast.Interpolation) and splices_sql(part)
    ]


def _templates(query: ast.expr) -> list[ast.TemplateStr]:
    templates: list[ast.TemplateStr] = []
    pending = [query]
    while pending:
        match pending.pop():
            case ast.TemplateStr() as template:
                templates.append(template)
            case ast.BinOp(left=left, op=ast.Add(), right=right):
                pending += (left, right)
            case _:
                return []
    return templates


def literal_node_ids(node: ast.expr) -> set[int]:
    if isinstance(node, ast.Constant):
        return {id(node)}
    ids: set[int] = set()
    pending: list[ast.AST] = [node]
    while pending:
        current = pending.pop()
        ids.add(id(current))
        pending.extend(child for child in child_nodes(current) if not isinstance(child, ast.Interpolation))
    return ids


def strip_sql_noise(
    text: str,
    *,
    mask_dollar_quotes: bool = True,
    mask_double_quotes: bool = True,
    mask_hash_comments: bool = True,
    preserve_quoted_tokens: bool = False,
) -> str:
    out = list(text)
    i = 0
    while i < len(text):
        if text[i] == '"' and not mask_double_quotes:
            i = _quoted_sql_end(text, i)
            continue
        end = _sql_noise_end(text, i, mask_dollar_quotes=mask_dollar_quotes, mask_hash_comments=mask_hash_comments)
        if end is None:
            i += 1
            continue
        for offset in range(i, end):
            if text[offset] not in {"\n", "\r"}:
                out[offset] = " "
        if preserve_quoted_tokens and text[i] in {"'", '"', "$"}:
            out[i] = "?"
        i = end
    return "".join(out)


def _quoted_sql_end(text: str, start: int) -> int:
    quote = text[start]
    escape_string = (
        quote == "'"
        and start > 0
        and text[start - 1] in {"E", "e"}
        and (start == 1 or _IDENTIFIER_CONTINUATION.match(text, start - 2) is None)
    )
    i = start + 1
    while i < len(text):
        if escape_string and text[i] == "\\" and i + 1 < len(text):
            i += 2
            continue
        if text[i] != quote:
            i += 1
            continue
        i += 1
        if i < len(text) and text[i] == quote:
            i += 1
            continue
        if escape_string and (continuation := _CONTINUED_QUOTE.match(text, i)) is not None:
            i = continuation.end()
            continue
        break
    return i


def _sql_noise_end(text: str, start: int, *, mask_dollar_quotes: bool, mask_hash_comments: bool) -> int | None:
    ch = text[start]
    if ch in {"'", '"'}:
        return _quoted_sql_end(text, start)
    if text.startswith("--", start) or (mask_hash_comments and ch == "#" and (start == 0 or text[start - 1].isspace())):
        end = _SQL_LINE_END.search(text, start)
        return len(text) if end is None else end.start()
    if text.startswith("/*", start):
        return _block_comment_end(text, start)
    if mask_dollar_quotes and ch == "$":
        return _dollar_quote_end(text, start)
    return None


def _block_comment_end(text: str, start: int) -> int:
    depth = 1
    i = start + 2
    while i < len(text) and depth:
        if text.startswith("/*", i):
            depth += 1
            i += 2
        elif text.startswith("*/", i):
            depth -= 1
            i += 2
        else:
            i += 1
    return i


def _dollar_quote_end(text: str, start: int) -> int | None:
    if start > 0 and _IDENTIFIER_CONTINUATION.match(text, start - 1) is not None:
        return None
    match = _DOLLAR_DELIMITER.match(text, start)
    if match is None:
        return None
    delimiter = match[0]
    close = text.find(delimiter, match.end())
    return None if close == -1 else close + len(delimiter)
