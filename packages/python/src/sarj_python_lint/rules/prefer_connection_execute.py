import ast
from bisect import bisect_right
from dataclasses import dataclass
from itertools import accumulate, pairwise
import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Fix,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
    TextEdit,
)
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import dotted_name, enclosing_scope, root_name
from sarj_python_lint.rules._comments import comment_line_numbers
from sarj_python_lint.rules.no_psycopg_execution_outside_injected_owner import psycopg_cursor_calls


if TYPE_CHECKING:
    from collections.abc import Sequence, Set as AbstractSet

    from sarj_python_lint._file_context import PythonFileContext


type _With = ast.With | ast.AsyncWith

_MESSAGE: Final = (
    "This cursor runs one statement and nobody reads its result; call execute() on the connection, "
    "which opens the cursor itself."
)
_SCOPES: Final = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef, ast.Module)
_EXECUTE_KEYWORDS: Final = frozenset({"params", "prepare"})
_MAXIMUM_POSITIONAL: Final = 2
_BEFORE_ITEMS: Final = re.compile(r"(?:async[ \t]+)?with\s*\(?\s*")
_BETWEEN_ITEMS: Final = re.compile(r"\s*,\s*")
_AFTER_ITEMS: Final = re.compile(r"\s*,?\s*\)?[ \t]*:")
_ONLY_ITEM_HEADER: Final = re.compile(r"(?:async[ \t]+)?with[ \t]+[^\r\n]+:[ \t]*(?:\r\n|\r|\n)[ \t]*")
_PATH: Final = "app/store.py"
_STORE: Final = """\
from psycopg_pool import AsyncConnectionPool


class RunStore:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def finish(self, run_id: str) -> None:
{body}
"""
_CURSOR: Final = _STORE.format(
    body=(
        "        async with self._pool.connection() as conn, conn.cursor() as cursor:\n"
        "            await cursor.execute(\"UPDATE run SET status = 'done' WHERE id = %s\", (run_id,))"
    )
)
_CONNECTION: Final = _STORE.format(
    body=(
        "        async with self._pool.connection() as conn:\n"
        "            await conn.execute(\"UPDATE run SET status = 'done' WHERE id = %s\", (run_id,))"
    )
)
_READ: Final = _STORE.format(
    body=(
        "        async with self._pool.connection() as conn, conn.cursor() as cursor:\n"
        "            await cursor.execute(\"UPDATE run SET status = 'done' WHERE id = %s\", (run_id,))\n"
        "            if cursor.rowcount == 0:\n"
        "                raise LookupError(run_id)"
    )
)


@final
class PreferConnectionExecute(Rule):
    id = "prefer-connection-execute"
    code = "SARJ812"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Run a single statement whose result nobody reads on the Psycopg connection, not on a cursor of its own.",
        rationale=(
            "`connection.execute(...)` opens a cursor and runs the statement on it. A `with connection.cursor()` "
            "block around one `execute` whose rows and row count are never read adds a name and a context manager "
            "that say nothing. The SQL, its parameters and the transaction are the same."
        ),
        remediation=(
            "Drop the cursor from the `with` statement and call `execute` on the connection. Keep the cursor when "
            "the code reads rows, `rowcount` or `statusmessage`, runs more than one statement, or configures it."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            (
                "Reports a `with` or `async with` statement in a function whose last item is "
                "`<connection>.cursor() as <name>` on an import-proven Psycopg 3 connection, when the cursor call "
                "has no arguments, the connection is a name or dotted name, and one `execute` call that is a "
                "statement of its own directly in the block (awaited in `async with`) is the only mention of the "
                "cursor name in the function. A mention inside another `with` block that binds the name again and "
                "does not enclose this one is not counted. `execute` takes the query and optionally the "
                "parameters, positionally or as `params=`, and `prepare=`. When the cursor is the only item, the "
                "block is reported only if it holds nothing else and no string in it spans lines."
            ),
            (
                "Stays silent for named or configured cursors (`row_factory`, `binary`), `executemany`, `copy`, "
                "`stream`, a kept or returned result, an `execute` in a loop or a nested block, a cursor name "
                "mentioned anywhere else in the function or declared `global`/`nonlocal`, a connection name bound "
                "again in the block, and connections that are not proven to be Psycopg 3. Reads through `locals()` "
                "and whether the connection is synchronous or asynchronous are not checked."
            ),
            (
                "Connection.execute differs from the cursor block in three ways, none of which changes a "
                "statement, a row or a transaction: an error has a shorter traceback, a closed connection is "
                "noticed after the earlier statements of the block and the arguments have run instead of before, "
                "and the cursor is left to the garbage collector instead of being closed. A test double that "
                "implements `cursor()` but not `execute()`, or asserts on the cursor, needs the same change."
            ),
            (
                "Safe autofix removes the cursor item, or replaces an only-item block by its statement one level "
                "out, and rewrites the receiver. It is withheld when the header cannot be rebuilt from its items, such as "
                "a comment, a line continuation between items or parentheses around a kept item, and for an only "
                "item when the header spans lines or holds the statement, a comment sits in or directly below the "
                "block, or a continuation line is indented less than the block. Of two reportable blocks nested "
                "in each other with the same cursor name, the inner one is reported once the outer one is fixed."
            ),
        ),
        examples={
            "cursor-for-one-statement": RuleExample(
                title="A cursor opened to run one statement",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _CURSOR},
                fixed_files={_PATH: _CONNECTION},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "result-is-read": RuleExample(
                title="The row count is read from the cursor",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _READ},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.generated or context.tree is None:
            return []
        cursors = frozenset(psycopg_cursor_calls(context))
        if not cursors:
            return []
        findings: list[Diagnostic] = []
        for statement in context.nodes(ast.With, ast.AsyncWith):
            if (receiver := _single_execute_receiver(statement, cursors, context)) is None:
                continue
            cursor = statement.items[-1].context_expr
            if context.suppressions.is_suppressed(cursor.lineno, self.code):
                continue
            findings.append(
                Diagnostic(
                    context.path,
                    cursor.lineno,
                    cursor.col_offset + 1,
                    self.code,
                    _MESSAGE,
                    severity=Severity.WARNING,
                    fixes=_build_fix(statement, receiver, context),
                )
            )
        return sorted(findings, key=lambda finding: (finding.line, finding.col))


@dataclass(frozen=True, slots=True)
class _Position:
    line: int
    column: int


@final
class _SourceBytes:
    def __init__(self, source: str) -> None:
        self._raw = source.encode("utf-8")
        self._starts = [0, *accumulate(len(line) for line in self._raw.splitlines(keepends=True))]

    def offset(self, line: int, column: int) -> int:
        return self._starts[line - 1] + column

    def text(self, start: int, end: int) -> str:
        return self._raw[start:end].decode("utf-8")

    def position(self, offset: int) -> _Position:
        return _Position((line := bisect_right(self._starts, offset)), offset - self._starts[line - 1])

    def next_code_line(self, line: int) -> int:
        following = line + 1
        while following < len(self._starts) and self._line(following).strip()[:1] in {b"", b"#"}:
            following += 1
        return following

    def _line(self, line: int) -> bytes:
        return self._raw[self._starts[line - 1] : self._starts[line]]

    def indented(self, line: int, width: int) -> bool:
        prefix = self._raw[self._starts[line - 1] :][:width]
        return len(prefix) == width and not prefix.strip(b" \t")


def _single_execute_receiver(
    statement: _With, cursors: AbstractSet[ast.Call], context: PythonFileContext
) -> ast.Name | None:
    match statement.items[-1]:
        case ast.withitem(
            context_expr=ast.Call(func=ast.Attribute(value=connection, attr="cursor"), args=[], keywords=[]) as cursor,
            optional_vars=ast.Name(id=name),
        ) if cursor in cursors and dotted_name(connection) is not None:
            pass
        case _:
            return None
    receivers = [receiver for body in statement.body if (receiver := _execute_receiver(body, statement, name))]
    if (
        len(receivers) != 1
        or not _is_only_use(receivers[0], statement, context)
        or _rebinds(statement.body, root_name(connection))
        or _is_only_item_with_more(statement)
    ):
        return None
    return receivers[0]


def _is_only_item_with_more(statement: _With) -> bool:
    return len(statement.items) == 1 and (len(statement.body) != 1 or _has_multiline_string(statement.body[0]))


def _is_only_use(receiver: ast.Name, statement: _With, context: PythonFileContext) -> bool:
    scope = enclosing_scope(context.parents, statement, _SCOPES)
    if not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef):
        return False
    for node in walk_ast(scope):
        match node:
            case ast.Name(id=used) if used == receiver.id and node is not receiver:
                if not _belongs_to_another_with(node, statement, context):
                    return False
            case ast.Global(names=names) | ast.Nonlocal(names=names) if receiver.id in names:
                return False
            case _:
                pass
    return True


def _rebinds(body: Sequence[ast.stmt], name: str | None) -> bool:
    return any(_binds(node, name) for statement in body for node in walk_ast(statement))


def _binds(node: ast.AST, name: str | None) -> bool:
    match node:
        case ast.Name(id=bound, ctx=ast.Store() | ast.Del()):
            return bound == name
        case (
            ast.ExceptHandler(name=bound)
            | ast.MatchAs(name=bound)
            | ast.MatchStar(name=bound)
            | ast.MatchMapping(rest=bound)
            | ast.FunctionDef(name=bound)
            | ast.AsyncFunctionDef(name=bound)
            | ast.ClassDef(name=bound)
        ):
            return bound == name
        case ast.alias(name=imported, asname=alias):
            return (alias or imported.partition(".")[0]) == name
        case ast.Global(names=names) | ast.Nonlocal(names=names):
            return name in names
        case _:
            return False


def _belongs_to_another_with(node: ast.Name, statement: _With, context: PythonFileContext) -> bool:
    child: ast.AST = node
    parent = context.parents.get(child)
    while parent is not None and not isinstance(parent, _SCOPES):
        match parent:
            case ast.withitem(optional_vars=bound) if bound is node:
                return True
            case ast.With(items=items, body=body) | ast.AsyncWith(items=items, body=body) if (
                parent is not statement
                and child in body
                and not _encloses(parent, statement, context)
                and any(isinstance(item.optional_vars, ast.Name) and item.optional_vars.id == node.id for item in items)
            ):
                return True
            case _:
                pass
        child, parent = parent, context.parents.get(parent)
    return False


def _encloses(outer: ast.AST, statement: _With, context: PythonFileContext) -> bool:
    parent = context.parents.get(statement)
    while parent is not None and parent is not outer:
        parent = context.parents.get(parent)
    return parent is outer


def _execute_receiver(body: ast.stmt, statement: _With, name: str) -> ast.Name | None:
    match body, statement:
        case (ast.Expr(value=ast.Await(value=ast.Call() as call)), ast.AsyncWith()) | (
            ast.Expr(value=ast.Call() as call),
            ast.With(),
        ):
            pass
        case _:
            return None
    match call:
        case ast.Call(
            func=ast.Attribute(value=ast.Name(id=receiver) as node, attr="execute"), args=args, keywords=keywords
        ) if (
            receiver == name
            and 0 < len(args) <= _MAXIMUM_POSITIONAL
            and not any(isinstance(argument, ast.Starred) for argument in args)
            and all(keyword.arg in _EXECUTE_KEYWORDS for keyword in keywords)
        ):
            return node
        case _:
            return None


def _build_fix(statement: _With, receiver: ast.Name, context: PythonFileContext) -> tuple[Fix, ...]:
    source = context.source
    cursor = statement.items[-1].context_expr
    if not isinstance(cursor, ast.Call) or not isinstance(cursor.func, ast.Attribute):
        return ()
    connection = dotted_name(cursor.func.value)
    if connection is None or receiver.end_col_offset is None:
        return ()
    edits = (
        _unwrap_edits(statement, _SourceBytes(source), source)
        if len(statement.items) == 1
        else _header_edits(statement, _SourceBytes(source), source)
    )
    if not edits:
        return ()
    renamed = TextEdit(
        receiver.lineno, receiver.col_offset + 1, receiver.lineno, receiver.end_col_offset + 1, connection
    )
    return (
        Fix("Run the statement on the connection", AutofixPolicy.SAFE, python_source_hash(source), (*edits, renamed)),
    )


def _header_edits(statement: _With, raw: _SourceBytes, source: str) -> tuple[TextEdit, ...]:
    items = statement.items
    body = statement.body[0]
    before = raw.text(raw.offset(statement.lineno, statement.col_offset), _item_start(items[0], raw))
    colon = _AFTER_ITEMS.match(raw.text(_item_end(items[-1], raw), raw.offset(body.lineno, body.col_offset)))
    gaps = [raw.text(_item_end(left, raw), _item_start(right, raw)) for left, right in pairwise(items)]
    if (
        _BEFORE_ITEMS.fullmatch(before) is None
        or colon is None
        or not all(_BETWEEN_ITEMS.fullmatch(gap) for gap in gaps)
    ):
        return ()
    header_end = raw.position(_item_end(items[-1], raw) + len(colon.group().encode("utf-8")))
    if not comment_line_numbers(source).isdisjoint(range(statement.lineno, header_end.line + 1)):
        return ()
    keyword = "async with" if isinstance(statement, ast.AsyncWith) else "with"
    kept = ", ".join(raw.text(_item_start(item, raw), _item_end(item, raw)) for item in items[:-1])
    header = f"{keyword} {kept}:"
    if not _keeps_items(header, items[:-1]):
        return ()
    return (TextEdit(statement.lineno, statement.col_offset + 1, header_end.line, header_end.column + 1, header),)


def _unwrap_edits(statement: _With, raw: _SourceBytes, source: str) -> tuple[TextEdit, ...]:
    body = statement.body[0]
    end_line = body.end_lineno or body.lineno
    header = raw.text(raw.offset(statement.lineno, statement.col_offset), raw.offset(body.lineno, 0))
    indent = body.col_offset - statement.col_offset
    if (
        _ONLY_ITEM_HEADER.fullmatch(header) is None
        or indent <= 0
        or not comment_line_numbers(source).isdisjoint(range(statement.lineno, raw.next_code_line(end_line)))
        or not all(raw.indented(line, indent) for line in range(body.lineno, end_line + 1))
    ):
        return ()
    return (
        TextEdit(statement.lineno, statement.col_offset + 1, body.lineno, body.col_offset + 1, ""),
        *(TextEdit(line, 1, line, indent + 1, "") for line in range(body.lineno + 1, end_line + 1)),
    )


def _has_multiline_string(body: ast.stmt) -> bool:
    return any(
        isinstance(node, ast.Constant | ast.JoinedStr | ast.TemplateStr) and node.end_lineno != node.lineno
        for node in walk_ast(body)
    )


def _item_start(item: ast.withitem, raw: _SourceBytes) -> int:
    return raw.offset(item.context_expr.lineno, item.context_expr.col_offset)


def _item_end(item: ast.withitem, raw: _SourceBytes) -> int:
    end = item.optional_vars if item.optional_vars is not None else item.context_expr
    return raw.offset(end.end_lineno or end.lineno, end.end_col_offset or 0)


def _keeps_items(header: str, kept: Sequence[ast.withitem]) -> bool:
    try:
        tree = ast.parse(f"async def _():\n {header} pass\n")
    except SyntaxError:
        return False
    match tree.body:
        case [ast.AsyncFunctionDef(body=[ast.With(items=items) | ast.AsyncWith(items=items)])]:
            return [ast.dump(item) for item in items] == [ast.dump(item) for item in kept]
        case _:
            return False
