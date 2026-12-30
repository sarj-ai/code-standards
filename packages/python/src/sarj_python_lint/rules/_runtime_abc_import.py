import ast
from dataclasses import dataclass
from io import StringIO
from itertools import pairwise
import textwrap
from typing import TYPE_CHECKING, Final

from sarj_python_lint.rule_base import TextEdit
from sarj_python_lint.rules._abc_import_edit import may_have_comment, runtime_abc_import
from sarj_python_lint.rules._ast_index import walk as walk_ast


if TYPE_CHECKING:
    from collections.abc import Collection, Sequence, Set as AbstractSet

    from sarj_python_lint._file_context import PythonFileContext


_ABC_MODULE: Final = "collections.abc"
_TYPING_MODULE: Final = "typing"
_TYPE_CHECKING: Final = "TYPE_CHECKING"


@dataclass(frozen=True, slots=True)
class _Gap:
    before: int
    after: int


@dataclass(frozen=True, slots=True)
class _Touched:
    statement: ast.ImportFrom
    gone: Sequence[ast.alias]


def move_to_runtime(
    moved: AbstractSet[str], missing: AbstractSet[str], context: PythonFileContext, *, before_line: int
) -> tuple[TextEdit, ...] | None:
    tree = context.tree
    if tree is None:
        return None
    removal = _Removal(context, tree)
    aliases = [removal.checker_alias(name) for name in sorted(moved)]
    removed = removal.edits([alias for alias in aliases if alias is not None])
    added = runtime_abc_import(sorted(moved | missing), context, before_line=before_line)
    if None in aliases or removed is None or added is None:
        return None
    return _joined(added, removed)


def _joined(added: Sequence[TextEdit], removed: Sequence[TextEdit]) -> tuple[TextEdit, ...] | None:
    edits: list[TextEdit] = []
    for edit in sorted((*added, *removed), key=_position):
        if edits and _position(edits[-1])[:2] == _position(edit)[:2]:
            previous = edits.pop()
            edits.append(
                TextEdit(
                    edit.start_line,
                    edit.start_col,
                    edit.end_line,
                    edit.end_col,
                    previous.replacement + edit.replacement,
                )
            )
        else:
            edits.append(edit)
    crossing = any(_position(second)[:2] < _position(first)[2:] for first, second in pairwise(edits))
    return None if crossing else tuple(edits)


def _position(edit: TextEdit) -> tuple[int, int, int, int]:
    return edit.start_line, edit.start_col, edit.end_line, edit.end_col


class _Removal:
    def __init__(self, context: PythonFileContext, tree: ast.Module) -> None:
        self._context = context
        self._tree = tree
        self._lines = StringIO(context.source, newline="").readlines()

    def checker_alias(self, name: str) -> ast.alias | None:
        match self._context.binding_inventory.bindings.get(self._tree, {}).get(name, ()):
            case [ast.alias(asname=None) as alias]:
                statement = self._context.parents.get(alias)
                if isinstance(statement, ast.ImportFrom) and statement.module == _ABC_MODULE:
                    return alias if isinstance(self._context.parents.get(statement), ast.If) else None
            case _:
                pass
        return None

    def edits(self, aliases: Sequence[ast.alias]) -> list[TextEdit] | None:
        edits: list[TextEdit] = []
        emptied = 0
        for block in self._tree.body:
            if not isinstance(block, ast.If):
                continue
            touched = _touched(block, aliases)
            if touched and len(touched) == len(block.body) and all(map(_is_emptied, touched)):
                emptied += 1
                removed = self._without_block(block)
            elif sum(map(_is_emptied, touched)) > 1:
                return None
            else:
                removed = [self._without_names(item.statement, item.gone, block.body) for item in touched]
            if removed is None or None in removed:
                return None
            edits.extend(edit for edit in removed if edit is not None)
        return edits if emptied <= 1 else None

    def _without_block(self, block: ast.If) -> list[TextEdit | None] | None:
        if self._ends_a_section(block):
            return None
        name = next((node for node in walk_ast(block.test) if isinstance(node, ast.Name)), None)
        if block.orelse or name is None or (gap := self._gap(block)) is None:
            return None
        first, last = block.lineno, _last_line(block)
        removed = (
            _rows_removed(first - gap.before, last)
            if gap.before <= gap.after
            else _rows_removed(first, last + gap.after)
        )
        if self._is_used_elsewhere(name):
            return [removed]
        match self._context.binding_inventory.bindings.get(self._tree, {}).get(_TYPE_CHECKING, ()):
            case [ast.alias(name="TYPE_CHECKING", asname=None) as alias]:
                statement = self._context.parents.get(alias)
            case _:
                return None
        if (
            not isinstance(statement, ast.ImportFrom)
            or statement.module != _TYPING_MODULE
            or self._context.parents.get(statement) is not self._tree
        ):
            return None
        return [self._without_names(statement, [alias], ()), removed]

    def _ends_a_section(self, block: ast.If) -> bool:
        following = next((item for item in self._tree.body if item.lineno > block.lineno), None)
        return following is None or isinstance(following, ast.Import | ast.ImportFrom)

    def _is_used_elsewhere(self, test: ast.Name) -> bool:
        return any(read is not test for read in self._context.binding_inventory.reads.get(test.id, ())) or any(
            node.value == test.id for node in self._context.nodes(ast.Constant)
        )

    def _without_names(
        self, statement: ast.ImportFrom, gone: Collection[ast.alias], body: Sequence[ast.stmt]
    ) -> TextEdit | None:
        kept = [alias for alias in statement.names if alias not in gone]
        if not kept:
            return self._without_statement(statement, body)
        first, last = statement.lineno, _last_line(statement)
        if not self._stands_alone(statement):
            return None
        if first == last:
            names = ", ".join(ast.unparse(alias) for alias in kept)
            return TextEdit(
                first,
                statement.col_offset + 1,
                last,
                (statement.end_col_offset or 0) + 1,
                f"from {statement.module} import {names}",
            )
        rows = [first, *(alias.lineno for alias in statement.names), last]
        dropped = sorted(alias.lineno for alias in gone)
        if any(above >= below for above, below in pairwise(rows)) or dropped[-1] - dropped[0] != len(dropped) - 1:
            return None
        return _rows_removed(dropped[0], dropped[-1])

    def _without_statement(self, statement: ast.ImportFrom, body: Sequence[ast.stmt]) -> TextEdit | None:
        if (gap := self._gap(statement)) is None:
            return None
        first, last = statement.lineno, _last_line(statement)
        if not body:
            return (
                None
                if gap.before and gap.after and first > 1 and not self._leads(statement)
                else _rows_removed(first, last)
            )
        if statement is body[0]:
            return _rows_removed(first, last + gap.after)
        if statement is body[-1] or gap.before <= gap.after:
            return _rows_removed(first - gap.before, last)
        return _rows_removed(first, last + gap.after)

    def _leads(self, statement: ast.stmt) -> bool:
        imports = (item for item in self._tree.body if isinstance(item, ast.Import | ast.ImportFrom))
        return next(imports, None) is statement

    def _gap(self, statement: ast.stmt) -> _Gap | None:
        if not self._stands_alone(statement):
            return None
        first, last = statement.lineno, _last_line(statement)
        above = [line.strip() for line in reversed(self._lines[: first - 1])]
        below = self._lines[last:]
        before = next((count for count, line in enumerate(above) if line), len(above))
        after = next((count for count, line in enumerate(below) if line.strip()), len(below))
        comment_above = before < len(above) and above[before].startswith("#")
        comment_below = after < len(below) and below[after][:1].isspace() and below[after].lstrip().startswith("#")
        return None if comment_above or comment_below else _Gap(before, after)

    def _stands_alone(self, statement: ast.stmt) -> bool:
        first, last = statement.lineno, _last_line(statement)
        rows = self._lines[first - 1 : last]
        return (
            not rows[0].encode()[: statement.col_offset].strip()
            and not rows[-1].encode()[statement.end_col_offset :].strip()
            and not any(row.rstrip("\r\n").endswith("\\") for row in rows)
            and not may_have_comment([textwrap.dedent("".join(rows))])
        )


def _last_line(statement: ast.stmt) -> int:
    return statement.end_lineno or statement.lineno


def _touched(block: ast.If, aliases: Sequence[ast.alias]) -> list[_Touched]:
    return [
        _Touched(statement, gone)
        for statement in block.body
        if isinstance(statement, ast.ImportFrom)
        if (gone := [alias for alias in statement.names if alias in aliases])
    ]


def _is_emptied(item: _Touched) -> bool:
    return len(item.gone) == len(item.statement.names)


def _rows_removed(first: int, last: int) -> TextEdit:
    return TextEdit(first, 1, last + 1, 1, "")
