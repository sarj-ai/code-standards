import ast
from itertools import pairwise
import re
from typing import TYPE_CHECKING, Final, Literal, NamedTuple, final, override

from sarj_python_lint._fixes import apply_fixes, python_source_hash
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
from sarj_python_lint.rules._abc_import_edit import missing_contextlib_import
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._binding_inventory import binding_names
from sarj_python_lint.rules._class_match_edits import lines_inside_strings
from sarj_python_lint.rules._comments import comment_line_numbers
from sarj_python_lint.rules._httpx_clients import ASYNC_CLIENTS, SYNC_CLIENTS
from sarj_python_lint.rules._imports import ambiguous_import_names
from sarj_python_lint.rules._runtime_names import RuntimeNames
from sarj_python_lint.rules._statement_blocks import statement_blocks


if TYPE_CHECKING:
    from collections.abc import Sequence

    from sarj_python_lint._file_context import PythonFileContext


type _With = ast.With | ast.AsyncWith

_ACLOSING_SINCE: Final = (3, 10)
_ASSIGNMENT_AND_TRY: Final = 2
_CLOSES_ITSELF: Final = (
    ASYNC_CLIENTS
    | SYNC_CLIENTS
    | {
        "contextlib.AsyncExitStack",
        "contextlib.ExitStack",
        "gzip.GzipFile",
        "gzip.open",
        "io.BytesIO",
        "io.StringIO",
        "livekit.api.LiveKitAPI",
        "socket.create_connection",
        "socket.socket",
        "tarfile.TarFile",
        "tarfile.open",
        "urllib.request.urlopen",
        "zipfile.ZipFile",
    }
)
_CLOSED_GENERATORS: Final = frozenset({"asynccontextmanager", "fixture"})
_CONTEXTLIB: Final = "contextlib"
_NAME_READERS: Final = frozenset({"eval", "exec", "locals", "vars"})
_ASSIGN: Final = re.compile(rb"[ \t]*=[ \t]*")
_ASSIGN_END: Final = re.compile(rb"[ \t]*(?P<comment>#[^\r\n]*)?")
_TRY: Final = re.compile(rb"[ \t]*try[ \t]*:")
_FINALLY: Final = re.compile(rb"[ \t]*finally[ \t]*:")
_PATH: Final = "app/speech.py"
_BY_HAND: Final = (
    "from collections.abc import AsyncGenerator\n\n\n"
    "async def play(frames_of: AsyncGenerator[bytes], out: list[bytes]) -> None:\n"
    "    frames = trimmed(frames_of)\n"
    "    try:\n"
    "        async for frame in frames:\n"
    "            out.append(frame)\n"
    "    finally:\n"
    "        await frames.aclose()\n"
)
_CLOSING: Final = (
    "from collections.abc import AsyncGenerator\n"
    "from contextlib import aclosing\n\n\n"
    "async def play(frames_of: AsyncGenerator[bytes], out: list[bytes]) -> None:\n"
    "    async with aclosing(trimmed(frames_of)) as frames:\n"
    "        async for frame in frames:\n"
    "            out.append(frame)\n"
)
_REBOUND: Final = (
    "def read(primary: Host, standby: Host) -> bytes:\n"
    "    connection = connect(primary)\n"
    "    try:\n"
    "        if not connection.ready:\n"
    "            connection.close()\n"
    "            connection = connect(standby)\n"
    "        return connection.read()\n"
    "    finally:\n"
    "        connection.close()\n"
)


@final
class PreferContextlibClosing(Rule):
    id = "prefer-contextlib-closing"
    code = "SARJ819"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Close an object with `with closing(...)` or `async with aclosing(...)`, not with try/finally.",
        rationale=(
            "`x = open_it()`, `try:` and `finally: x.close()` spread one lifetime over three places. A statement added "
            "between the assignment and the `try` can fail and leak the object. `with closing(open_it()) as x:` does "
            "exactly the same, ties the close to the opening, and is three lines shorter."
        ),
        remediation=(
            "Write `with contextlib.closing(open_it()) as x:`, or `async with contextlib.aclosing(open_it()) as x:` "
            "when the `finally` awaits `x.aclose()`. If the object is itself a context manager that closes on exit, "
            "such as `httpx.Client`, use its own `with httpx.Client() as x:`. Check what its exit does first: a "
            "`sqlite3` connection ends a transaction there and stays open."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            (
                "Reports an assignment to one local name directly before a `try` without `except` or `else` whose "
                "`finally` is only `name.close()` or `await name.aclose()`, without arguments. Production and test "
                "files are read. `return`, or `yield` in a plain generator, changes nothing."
            ),
            (
                "Stays silent when the block binds or deletes the name again, when any scope of the file declares it "
                "`global` or `nonlocal`, when other statements stand between or in the `finally`, for a `try` with "
                "`except` or `else`, where the place of the `with` is a choice, and for `aclose` in projects that "
                "support Python older than 3.10."
            ),
            (
                "Stays silent in an async generator that yields inside the block, unless it is a pytest fixture or an "
                "`@asynccontextmanager`. Ruff's ASYNC119 rejects a `with` there, so this rule would only trade one "
                "finding for another. `contextlib.aclosing` belongs around the loop that consumes that generator."
            ),
            (
                "`await name.close()` is not reported: the standard library has no context manager that awaits "
                "`close()`. `shutdown()`, `stop()` and `release()` have none either."
            ),
            (
                "Safe autofix always uses `closing` or `aclosing`, because the exit of the object's own context "
                "manager can do more. It keeps the block's text and adds the import. Of two such blocks nested directly in "
                "each other, the inner one is rewritten first. A `with` of the same kind that would be left as the only statement around or inside the new one is joined with it. The fix is "
                "withheld for a class known to close itself in its own `with` (files, HTTPX clients, exit stacks, "
                "`LiveKitAPI`, sockets, ZIP and tar files), where the message names that `with`. It is also withheld "
                "for an annotated assignment, for a comment that would lose its place, for two such joins "
                "at once, and when the import cannot be added safely."
            ),
        ),
        examples={
            "closed-in-finally": RuleExample(
                title="An async generator closed by hand",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BY_HAND},
                fixed_files={_PATH: _CLOSING},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "name-is-bound-again": RuleExample(
                title="The block replaces the connection, so the finally closes another object",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _REBOUND},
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
        findings: list[Diagnostic] = []
        for block in statement_blocks(context.tree, include_module=True):
            for assignment, guarded in pairwise(block):
                if (
                    (closed := _closed_by_hand(assignment, guarded, context)) is None
                    or (closed.is_async and self.has_declared_python_support_before(context.path, _ACLOSING_SINCE))
                    or context.suppressions.is_suppressed(assignment.lineno, self.code)
                ):
                    continue
                findings.append(
                    Diagnostic(
                        context.path,
                        assignment.lineno,
                        assignment.col_offset + 1,
                        self.code,
                        closed.message,
                        severity=Severity.WARNING,
                        fixes=_build_fix(closed, context),
                    )
                )
        return sorted(findings, key=lambda finding: (finding.line, finding.col))


class _Closed(NamedTuple):
    name: str
    is_async: bool
    assignment: ast.Assign | ast.AnnAssign
    value: ast.expr
    guarded: ast.Try
    own: str | None

    @property
    def helper(self) -> Literal["aclosing", "closing"]:
        return "aclosing" if self.is_async else "closing"

    @property
    def keyword(self) -> Literal["async with", "with"]:
        return "async with" if self.is_async else "with"

    @property
    def message(self) -> str:
        if self.own is not None:
            return (
                f"`{self.own}` closes itself at the end of a `with`. Write "
                f"`{self.keyword} {self.own}(...) as {self.name}:` instead of `try`/`finally`."
            )
        return (
            f"This `try`/`finally` only closes `{self.name}`. Write "
            f"`{self.keyword} contextlib.{self.helper}(...) as {self.name}:`, or the object's own `{self.keyword}` "
            "when it has one that closes it."
        )


def _closed_by_hand(assignment: ast.stmt, guarded: ast.stmt, context: PythonFileContext) -> _Closed | None:
    match assignment, guarded:
        case (
            ast.Assign(targets=[ast.Name(id=name)], value=value)
            | ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value),
            ast.Try(body=body, handlers=[], finalbody=[ast.Expr(value=closer)]),
        ) if not isinstance(value, ast.Yield | ast.YieldFrom | ast.Tuple):
            pass
        case _:
            return None
    match closer:
        case ast.Call(func=ast.Attribute(value=ast.Name(id=closed), attr="close"), args=[], keywords=[]):
            is_async = False
        case ast.Await(
            value=ast.Call(func=ast.Attribute(value=ast.Name(id=closed), attr="aclose"), args=[], keywords=[])
        ):
            is_async = True
        case _:
            return None
    if (
        closed != name
        or name in context.binding_inventory.external_bindings
        or _binds(body, name)
        or _yields_from_async_generator(guarded, context)
    ):
        return None
    return _Closed(name, is_async, assignment, value, guarded, _own_context_manager(value, context))


def _own_context_manager(value: ast.expr, context: PythonFileContext) -> str | None:
    if not isinstance(value, ast.Call):
        return None
    names = RuntimeNames(context)
    is_open = isinstance(value.func, ast.Name) and value.func.id == "open" and names.builtin(value.func)
    return ast.unparse(value.func) if is_open or names.imported_qualified(value.func) in _CLOSES_ITSELF else None


def _yields_from_async_generator(guarded: ast.stmt, context: PythonFileContext) -> bool:
    inventory = context.binding_inventory
    scope = inventory.scope(guarded)
    return (
        isinstance(scope, ast.AsyncFunctionDef)
        and not any(_decorator_name(decorator) in _CLOSED_GENERATORS for decorator in scope.decorator_list)
        and any(isinstance(node, ast.Yield) and inventory.scope(node) is scope for node in walk_ast(guarded))
    )


def _decorator_name(decorator: ast.expr) -> str | None:
    return terminal_name(decorator.func if isinstance(decorator, ast.Call) else decorator)


def _binds(body: Sequence[ast.stmt], name: str) -> bool:
    return any(name in binding_names(node) for statement in body for node in walk_ast(statement))


class _Helper(NamedTuple):
    name: str
    edits: tuple[TextEdit, ...] = ()


class _Opening(NamedTuple):
    item: str
    comment: str
    suite: int
    alone: bool


def _build_fix(closed: _Closed, context: PythonFileContext) -> tuple[Fix, ...]:
    if closed.own is not None or _waits_for_the_inner_fix(closed, context):
        return ()
    helper = _helper(closed, context)
    ending = _ending_edit(closed.guarded, context)
    if helper is None or ending is None or (opening := _opening(closed, helper.name, context)) is None:
        return ()
    kind = ast.AsyncWith if closed.is_async else ast.With
    outer = context.parents.get(closed.guarded)
    inner = closed.guarded.body[0]
    joins_outer = isinstance(outer, kind) and len(outer.body) == _ASSIGNMENT_AND_TRY
    joins_inner = isinstance(inner, kind) and len(closed.guarded.body) == 1
    match joins_outer, joins_inner:
        case True, False if isinstance(outer, kind):
            header = _joined_to_outer(closed, opening, outer, context)
        case False, True if isinstance(inner, kind):
            header = _joined_to_inner(closed, opening, inner, context)
        case False, False:
            header = (
                _replaced_opening(
                    closed,
                    closed.guarded.lineno,
                    opening.suite,
                    f"{closed.keyword} {opening.item}:{opening.comment}",
                ),
            )
        case _:
            header = None
    if header is None:
        return ()
    fix = Fix(
        f"Use {closed.helper}",
        AutofixPolicy.SAFE,
        python_source_hash(context.source),
        tuple(sorted((*helper.edits, *header, ending), key=lambda edit: (edit.start_line, edit.start_col))),
    )
    return (fix,) if _adds_one_item(fix, context) else ()


def _waits_for_the_inner_fix(closed: _Closed, context: PythonFileContext) -> bool:
    match closed.guarded.body:
        case [assignment, guarded] if (nested := _closed_by_hand(assignment, guarded, context)) is not None:
            return nested.is_async is closed.is_async and bool(_build_fix(nested, context))
        case _:
            return False


def _adds_one_item(fix: Fix, context: PythonFileContext) -> bool:
    if context.tree is None:
        return False
    try:
        fixed = ast.parse(apply_fixes(context.source, (fix,)))
    except SyntaxError:
        return False
    return _count_with_items(fixed) == _count_with_items(context.tree) + 1


def _count_with_items(tree: ast.Module) -> int:
    return sum(isinstance(node, ast.withitem) for node in walk_ast(tree))


def _replaced_opening(closed: _Closed, line: int, column: int, text: str) -> TextEdit:
    return TextEdit(closed.assignment.lineno, closed.assignment.col_offset + 1, line, column + 1, text)


def _joined_to_outer(
    closed: _Closed, opening: _Opening, outer: _With, context: PythonFileContext
) -> tuple[TextEdit, ...] | None:
    first = closed.guarded.lineno + 1
    width = closed.guarded.body[0].col_offset - closed.guarded.col_offset
    body = _dedented(range(first, _end_line(closed.guarded.body[-1]) + 1), width, context)
    last = outer.items[-1].optional_vars or outer.items[-1].context_expr
    if body is None or opening.comment or not opening.alone:
        return None
    line, column = _end_line(last), (last.end_col_offset or 0) + 1
    return (
        TextEdit(line, column, line, column, f", {opening.item}"),
        TextEdit(closed.assignment.lineno, 1, first, 1, ""),
        *body,
    )


def _joined_to_inner(
    closed: _Closed, opening: _Opening, inner: _With, context: PythonFileContext
) -> tuple[TextEdit, ...] | None:
    first = inner.items[0].context_expr
    last = inner.items[-1].optional_vars or inner.items[-1].context_expr
    body = _dedented(
        range(_end_line(last) + 1, _end_line(inner) + 1), inner.body[0].col_offset - inner.col_offset, context
    )
    keyword = _line(inner.lineno, context)[inner.col_offset : first.col_offset]
    lines_between = range(closed.guarded.lineno + 1, inner.lineno)
    if (
        body is None
        or opening.comment
        or not opening.alone
        or keyword.split() != closed.keyword.encode().split()
        or any(_line(line, context).strip() for line in lines_between)
    ):
        return None
    return (
        _replaced_opening(closed, inner.lineno, first.col_offset, f"{closed.keyword} {opening.item}, "),
        *body,
    )


def _dedented(lines: range, width: int, context: PythonFileContext) -> tuple[TextEdit, ...] | None:
    inside_strings = lines_inside_strings(context.source)
    moved = [line for line in lines if line not in inside_strings and _line(line, context).strip()]
    if any(_line(line, context)[:width].strip() or len(_line(line, context)) <= width for line in moved):
        return None
    return tuple(TextEdit(line, 1, line, width + 1, "") for line in moved)


def _opening(closed: _Closed, helper: str, context: PythonFileContext) -> _Opening | None:
    assignment = closed.assignment
    if not isinstance(assignment, ast.Assign):
        return None
    first, last = _line(assignment.lineno, context), _line(_end_line(assignment), context)
    keyword = _line(closed.guarded.lineno, context)
    equals = _ASSIGN.match(first, assignment.targets[0].end_col_offset or 0)
    tail = _ASSIGN_END.fullmatch(last, assignment.end_col_offset or 0)
    opened = _TRY.match(keyword)
    if (
        equals is None
        or tail is None
        or opened is None
        or first[: assignment.col_offset].strip()
        or any(_line(line, context).strip() for line in range(_end_line(assignment) + 1, closed.guarded.lineno))
    ):
        return None
    alone = not keyword[opened.end() :].strip()
    comment = tail["comment"]
    if comment is not None and not alone:
        return None
    text = _text(assignment, equals.end(), context)
    if (closed.value.lineno, closed.value.col_offset) == (assignment.lineno, equals.end()):
        text = f"({text})"
    elif not text.startswith("("):
        return None
    target = f" as {closed.name}" if _is_read(closed, context) else ""
    note = "" if comment is None else f"  {comment.decode()}"
    return _Opening(f"{helper}{text}{target}", note, opened.end(), alone)


def _text(assignment: ast.Assign, start: int, context: PythonFileContext) -> str:
    end = _end_line(assignment)
    lines = [_line(line, context) for line in range(assignment.lineno, end + 1)]
    lines[-1] = lines[-1][: assignment.end_col_offset]
    lines[0] = lines[0][start:]
    return (b"\r\n" if "\r\n" in context.source else b"\n").join(lines).decode()


def _is_read(closed: _Closed, context: PythonFileContext) -> bool:
    scope = context.binding_inventory.scope(closed.assignment)
    closer = {id(node) for node in walk_ast(closed.guarded.finalbody[0])}
    return not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef) or any(
        id(node) not in closer
        and isinstance(node, ast.Name)
        and node.id in {closed.name, *_NAME_READERS}
        and (isinstance(node.ctx, ast.Load | ast.Del) or isinstance(context.parents.get(node), ast.AugAssign))
        for node in walk_ast(scope)
    )


def _helper(closed: _Closed, context: PythonFileContext) -> _Helper | None:
    ambiguous = ambiguous_import_names(context)
    names = {
        target.symbol: local
        for local, target in context.imports.bindings.items()
        if target.module == _CONTEXTLIB and local not in ambiguous
    }
    if (local := names.get(closed.helper)) is not None:
        return _Helper(local) if _is_imported_before(local, closed, context) else None
    if (module := names.get(None)) is not None and _is_imported_before(module, closed, context):
        return _Helper(f"{module}.{closed.helper}")
    added = missing_contextlib_import(closed.helper, context, before_line=closed.assignment.lineno)
    return None if added is None else _Helper(closed.helper, (added,))


def _is_imported_before(name: str, closed: _Closed, context: PythonFileContext) -> bool:
    if isinstance(context.binding_inventory.scope(closed.assignment), ast.FunctionDef | ast.AsyncFunctionDef):
        return True
    return context.tree is not None and any(
        isinstance(node, ast.Import | ast.ImportFrom)
        and node.lineno < closed.assignment.lineno
        and any((alias.asname or alias.name) == name for alias in node.names)
        for node in walk_ast(context.tree)
    )


def _ending_edit(guarded: ast.Try, context: PythonFileContext) -> TextEdit | None:
    closer = guarded.finalbody[0]
    body_end, closer_end = _end_line(guarded.body[-1]), _end_line(closer)
    following = next(
        (line for line in range(closer_end + 1, len(context.source_lines) + 1) if _line(line, context).strip()), 0
    )
    comments = comment_line_numbers(context.source)
    if (
        not comments.isdisjoint(range(body_end + 1, closer_end + 1))
        or (following in comments and _indentation(following, context) > guarded.col_offset)
        or not any(_FINALLY.match(_line(line, context)) for line in range(body_end + 1, closer.lineno + 1))
        or _line(closer_end, context)[closer.end_col_offset or 0 :].strip()
    ):
        return None
    return TextEdit(body_end, len(_line(body_end, context)) + 1, closer_end, len(_line(closer_end, context)) + 1, "")


def _indentation(number: int, context: PythonFileContext) -> int:
    line = _line(number, context)
    return len(line) - len(line.lstrip())


def _end_line(node: ast.stmt | ast.expr) -> int:
    return node.end_lineno or node.lineno


def _line(number: int, context: PythonFileContext) -> bytes:
    return context.source_lines[number - 1].rstrip("\r\n").encode()
