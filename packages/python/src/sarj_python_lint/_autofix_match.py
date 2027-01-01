import ast
from dataclasses import dataclass
from functools import cached_property
from io import StringIO
import re
import tokenize
from typing import TYPE_CHECKING, Final, NamedTuple, final

from sarj_rule_contracts import TextEdit

from sarj_python_lint._type_baseline import has_accepted_type_errors
from sarj_python_lint.rules._ast_index import walk
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._comments import owned_statement_lists
from sarj_python_lint.rules.prefer_match_type_dispatch import body_terminates


if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_ASSERT_NEVER: Final = frozenset({"typing.assert_never", "typing_extensions.assert_never"})
_STEP: Final = 4
_MIN_BRANCHES: Final = 2
_MODERN: Final = (3, 10)
_LINE_LIMITS: Final = (79, 88, 100, 120)
_ELSE: Final = re.compile(r"else[ \t]*(?=:)")
_PRAGMA: Final = re.compile(
    r"#\s*(?:noqa|nosec|nosemgrep|sarj-noqa|type:|pyright:|mypy:|pylint:|ruff:|ty:|fmt:|yapf:|isort:|pragma:)",
    re.IGNORECASE,
)
_LAYOUT_PRAGMA: Final = re.compile(r"#\s*(?:fmt:|yapf:|ruff:\s*(?:disable|enable))", re.IGNORECASE)
_STRING_STARTS: Final = frozenset({"FSTRING_START", "TSTRING_START"})
_STRING_ENDS: Final = frozenset({"FSTRING_END", "TSTRING_END"})


class Arm(NamedTuple):
    subject: str
    pattern: str
    values: tuple[ast.expr, ...]


class _Header(NamedTuple):
    line: int
    start: int
    end: int
    text: str


@dataclass(frozen=True, slots=True)
class _Tail:
    line: int
    statement: ast.Return | ast.Raise


@dataclass(frozen=True, slots=True)
class _Ladder:
    root: ast.If
    branches: tuple[ast.If, ...]
    tail: _Tail | None = None

    @property
    def fallback(self) -> list[ast.stmt]:
        return self.branches[-1].orelse

    @property
    def blocks(self) -> tuple[list[ast.stmt], ...]:
        return (*(branch.body for branch in self.branches), *((self.fallback,) if self.fallback else ()))

    def shift(self, line: int) -> int:
        return _STEP * 2 if self.tail is not None and line >= self.tail.line else _STEP


@dataclass(frozen=True, slots=True)
class _Branch:
    selector: ast.expr
    guard: ast.expr | None = None


@dataclass(frozen=True, slots=True)
class _Cases:
    subject: str
    headers: tuple[_Header, ...]
    covered: tuple[ast.expr, ...]


@final
class MatchFixes:
    def __init__(self, context: PythonFileContext) -> None:
        self._context = context
        self._lines = StringIO(context.source, newline="").readlines()

    def edits(
        self,
        root: ast.If,
        arm: Callable[[ast.expr], Arm | None],
        *,
        exhausts: Callable[[Sequence[ast.expr]], bool],
        leaves_others: Callable[[Sequence[ast.expr]], bool] | None = None,
    ) -> list[TextEdit]:
        ladder = self._ladder(root)
        if len(ladder.branches) < _MIN_BRANCHES or not self._modern or (cases := self._cases(ladder, arm)) is None:
            return []
        end = self._last_line(ladder)
        if (
            not self._movable(ladder, cases.headers, range(root.lineno, end + 1))
            or self._asserts_never(ladder)
            or exhausts(cases.covered)
            or _adds_unreachable_case(ladder, cases.covered, leaves_others)
            or has_accepted_type_errors(self._context.path)
        ):
            return []
        return [self._edit(ladder, cases, end)]

    def _asserts_never(self, ladder: _Ladder) -> bool:
        width = 1 if ladder.root.orelse else len(ladder.branches)
        rest = ladder.fallback or _following(self._context.parents.get(ladder.root), ladder.root)[width : width + 1]
        return any(
            isinstance(node, ast.Call)
            and (
                terminal_name(node.func) == "assert_never"
                or self._context.imports.resolved_qualified_name(node.func) in _ASSERT_NEVER
            )
            for statement in rest
            for node in walk(statement)
        )

    def _cases(self, ladder: _Ladder, arm: Callable[[ast.expr], Arm | None]) -> _Cases | None:
        subjects: set[str] = set()
        headers: list[_Header | None] = []
        covered: list[ast.expr] = []
        for branch in ladder.branches:
            written = _split_guard(branch.test, is_last=branch is ladder.branches[-1])
            if (parsed := arm(written.selector)) is None:
                return None
            subjects.add(parsed.subject)
            guard = "" if written.guard is None else f" if {self._text(written.guard)}"
            covered.extend(parsed.values if written.guard is None else ())
            headers.append(self._branch_header(branch, f"case {parsed.pattern}{guard}"))
        if ladder.fallback:
            headers.append(self._else_header(ladder.branches[-1]))
        found = tuple(header for header in headers if header is not None)
        if len(subjects) != 1 or len(found) != len(headers):
            return None
        return _Cases(subjects.pop(), found, tuple(covered))

    @cached_property
    def _modern(self) -> bool:
        return bool(self._context.nodes(ast.Match)) or self._context.session.python_target.has_declared_minimum(
            self._context.path, _MODERN
        )

    @cached_property
    def _tokens(self) -> tuple[tokenize.TokenInfo, ...]:
        return tuple(tokenize.generate_tokens(StringIO(self._context.source, newline="").readline))

    @cached_property
    def _comments(self) -> dict[int, tokenize.TokenInfo]:
        return {token.start[0]: token for token in self._tokens if token.type == tokenize.COMMENT}

    @cached_property
    def _string_lines(self) -> frozenset[int]:
        inside: set[int] = set()
        opened: list[int] = []
        for token in self._tokens:
            name = tokenize.tok_name[token.type]
            if token.type == tokenize.STRING:
                inside.update(range(token.start[0] + 1, token.end[0] + 1))
            elif name in _STRING_STARTS:
                opened.append(token.start[0])
            elif name in _STRING_ENDS:
                inside.update(range(opened.pop() + 1, token.end[0] + 1))
        return frozenset(inside)

    def _ladder(self, root: ast.If) -> _Ladder:
        if not root.orelse:
            return self._siblings(root)
        branches = [root]
        while (
            len(branches[-1].orelse) == 1
            and isinstance(child := branches[-1].orelse[0], ast.If)
            and self._lines[child.lineno - 1].lstrip().startswith("elif")
        ):
            branches.append(child)
        match _following(self._context.parents.get(root), root)[1:2]:
            case [ast.Return() | ast.Raise() as statement] if not branches[-1].orelse and all(
                body_terminates(branch.body) for branch in branches
            ):
                return _Ladder(root, tuple(branches), _Tail(self._tail_line(branches[-1], statement), statement))
            case _:
                return _Ladder(root, tuple(branches))

    def _siblings(self, root: ast.If) -> _Ladder:
        branches: list[ast.If] = []
        for statement in _following(self._context.parents.get(root), root):
            match statement:
                case ast.If(orelse=[], body=body) if body_terminates(body):
                    branches.append(statement)
                case ast.Return() | ast.Raise() if branches:
                    tail = _Tail(self._tail_line(branches[-1], statement), statement)
                    return _Ladder(root, tuple(branches), tail)
                case ast.If():
                    return _Ladder(root, (root,))
                case _:
                    break
        return _Ladder(root, tuple(branches))

    def _tail_line(self, branch: ast.If, statement: ast.stmt) -> int:
        first = statement.lineno
        for line in range(self._end(branch.body[-1]) + 1, statement.lineno):
            comment = self._comments.get(line)
            if comment is not None and comment.start[1] <= branch.col_offset:
                first = line
                break
        return first

    def _branch_header(self, branch: ast.If, text: str) -> _Header | None:
        test = branch.test
        if test.lineno != branch.lineno or test.end_lineno != branch.lineno:
            return None
        line = self._lines[branch.lineno - 1]
        raw = line.encode("utf-8")
        after = raw[test.end_col_offset :].decode("utf-8").lstrip(" \t")
        if raw[branch.col_offset : test.col_offset].strip() not in {b"if", b"elif"} or not after.startswith(":"):
            return None
        return _Header(branch.lineno, branch.col_offset, len(line) - len(after), text)

    def _else_header(self, last: ast.If) -> _Header | None:
        for number in range(self._end(last.body[-1]) + 1, last.orelse[0].lineno + 1):
            line = self._lines[number - 1]
            if (found := _ELSE.match(line, last.col_offset)) is not None and not line[: last.col_offset].strip():
                return _Header(number, last.col_offset, found.end(), "case _")
        return None

    def _movable(self, ladder: _Ladder, headers: Sequence[_Header], lines: range) -> bool:
        root = ladder.root
        header_lines = {header.line for header in headers}
        return (
            not self._lines[root.lineno - 1][: root.col_offset].strip(" ")
            and not self._lines[root.lineno - 1].startswith("elif", root.col_offset)
            and not any(map(self._has_suppression_above, header_lines))
            and all(
                block[0].lineno in header_lines or block[0].col_offset == root.col_offset + _STEP
                for block in ladder.blocks
            )
            and not any(
                _has_multiline_docstring(node)
                for block in ladder.blocks
                for statement in block
                for node in ast.walk(statement)
            )
            and all(
                self._line_is_movable(line, shift=ladder.shift(line), is_header=line in header_lines) for line in lines
            )
        )

    def _has_suppression_above(self, number: int) -> bool:
        for line in range(number - 1, 0, -1):
            text = self._lines[line - 1].strip()
            if text and (line not in self._comments or not text.startswith("#")):
                return False
            if text and _PRAGMA.search(text):
                return True
        return False

    def _line_is_movable(self, number: int, *, shift: int, is_header: bool) -> bool:
        line = self._lines[number - 1]
        if number not in self._string_lines and "\t" in line[: len(line) - len(line.lstrip())]:
            return False
        comment = self._comments.get(number)
        if comment is None or _PRAGMA.search(comment.string) is None:
            return True
        if is_header or _LAYOUT_PRAGMA.search(comment.string):
            return False
        width = len(line[: comment.start[1]].rstrip())
        if not width and number < len(self._lines):
            width = len(self._lines[number].rstrip())
        return not any(width <= limit < width + shift for limit in _LINE_LIMITS)

    def _edit(self, ladder: _Ladder, cases: _Cases, end: int) -> TextEdit:
        first = ladder.root.lineno - 1
        margin = " " * ladder.root.col_offset
        step = " " * _STEP
        newline = "\r\n" if self._lines[first].endswith("\r\n") else "\n"
        headers = {header.line: header for header in cases.headers}
        moved = [f"{margin}match {cases.subject}:{newline}"]
        for number, original in enumerate(self._lines[first:end], start=first + 1):
            line = original
            if ladder.tail is not None and number == ladder.tail.line:
                moved.append(f"{margin}{step}case _:{newline}")
            if (header := headers.get(number)) is not None:
                line = f"{line[: header.start]}{header.text}{line[header.end :]}"
            kept = number in self._string_lines or not line.strip()
            moved.append(line if kept else f"{' ' * ladder.shift(number)}{line}")
        if not ladder.fallback and ladder.tail is None:
            if not moved[-1].endswith("\n"):
                moved.append(newline)
            moved.append(f"{margin}{step}case _:{newline}{margin}{step * 2}pass{newline}")
        start = sum(map(len, self._lines[:first]))
        return TextEdit(start, start + sum(map(len, self._lines[first:end])), "".join(moved))

    def _text(self, node: ast.expr) -> str:
        return ast.get_source_segment(self._context.source, node) or ast.unparse(node)

    def _last_line(self, ladder: _Ladder) -> int:
        if ladder.tail is not None:
            return self._end(ladder.tail.statement)
        end = self._end(ladder.blocks[-1][-1])
        for number in range(end + 1, len(self._lines) + 1):
            comment = self._comments.get(number)
            if (
                comment is not None
                and comment.start[1] > ladder.root.col_offset
                and comment.line.lstrip().startswith("#")
            ):
                end = number
            elif self._lines[number - 1].strip():
                break
        return end

    @staticmethod
    def _end(node: ast.stmt) -> int:
        return node.end_lineno or node.lineno


def _adds_unreachable_case(
    ladder: _Ladder, covered: Sequence[ast.expr], leaves_others: Callable[[Sequence[ast.expr]], bool] | None
) -> bool:
    return leaves_others is not None and not ladder.fallback and ladder.tail is None and not leaves_others(covered)


def _split_guard(test: ast.expr, *, is_last: bool) -> _Branch:
    match test:
        case ast.BoolOp(op=ast.And(), values=[selector, guard]) if is_last:
            return _Branch(selector, guard)
        case _:
            return _Branch(test)


def _following(parent: ast.AST | None, statement: ast.stmt) -> Sequence[ast.stmt]:
    if parent is not None:
        for statements in owned_statement_lists(parent):
            if statement in statements:
                return statements[statements.index(statement) :]
    return ()


def _has_multiline_docstring(node: ast.AST) -> bool:
    match node:
        case (
            ast.FunctionDef(body=[ast.Expr(value=ast.Constant(value=str())) as first, *_])
            | ast.AsyncFunctionDef(body=[ast.Expr(value=ast.Constant(value=str())) as first, *_])
            | ast.ClassDef(body=[ast.Expr(value=ast.Constant(value=str())) as first, *_])
        ):
            return first.end_lineno != first.lineno
        case _:
            return False
