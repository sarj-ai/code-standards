import ast
from collections.abc import Mapping, Sequence
import re
from typing import TYPE_CHECKING, Final, NamedTuple
from weakref import WeakKeyDictionary

from sarj_python_lint.rules._ast_index import children
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._sql import sql_string_value


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


_MIN_COPIES: Final = 2
_MIN_WORDS: Final = 9
_VERBS: Final = r"(?:SELECT|INSERT\s+INTO|UPDATE|DELETE\s+FROM|WITH)\s"
_STATEMENT: Final = re.compile(r"INSERT INTO |DELETE FROM |(?:SELECT|UPDATE|WITH) .*\b(?:FROM|INTO|SET) ", re.DOTALL)
_VERB_TEXT: Final = re.compile(rf"\b{_VERBS}")
_VERB_BYTES: Final = re.compile(_VERB_TEXT.pattern.encode("ascii"))
_LEXEME: Final = re.compile(
    r"""(?P<quoted>'(?:[^']|'')*'|"[^"]*")|(?P<value>%(?:\(\w+\))?[sbt])|(?P<gap>(?:\s|--[^\n]*|/\*.*?\*/)+)""",
    re.DOTALL,
)
_QUOTED: Final = re.compile(r"""'(?:[^']|'')*'|"[^"]*\"""")
_WORD: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_]{3,}")
NON_PRODUCTION_DIRECTORIES: Final = frozenset(
    {
        "benchmark",
        "benchmarks",
        "example",
        "examples",
        "fixture",
        "fixtures",
        "migration",
        "migrations",
        "snapshots",
    }
)
_ONE_OFF_DIRECTORIES: Final = NON_PRODUCTION_DIRECTORIES | {"scripts"}


class RepeatedStatement(NamedTuple):
    node: ast.expr
    text: str
    path: Path
    line: int


class _Statement(NamedTuple):
    node: ast.expr
    text: str
    scope: ast.AST | None
    inserted: str


class _Visit(NamedTuple):
    node: ast.AST
    scope: ast.AST | None
    inserted: str


class _Lines(NamedTuple):
    path: Path
    by_text: Mapping[str, int]


class _Statements:
    def __init__(self, project: ProjectIndexSet) -> None:
        self._units: Sequence[SourceUnit] = tuple(
            unit
            for unit in project.source_units
            if is_reusable_module(unit.path)
            and project.unit_may_match_regex(unit, _VERB_BYTES, _VERB_TEXT)
            and not project.is_generated_unit(unit)
        )
        self._read: dict[Path, _Lines] = {}

    def copies(self, text: str, project: ProjectIndexSet) -> Iterator[tuple[Path, int]]:
        words = tuple(sorted({word.group() for word in _WORD.finditer(_QUOTED.sub(" ", text))}, key=len, reverse=True))
        for unit in self._units:
            if project.unit_may_contain_all(unit, words) and (line := self._lines(unit).by_text.get(text)) is not None:
                yield unit.path, line

    def _lines(self, unit: SourceUnit) -> _Lines:
        if (read := self._read.get(unit.path)) is None:
            tree = unit.tree_without_keeping_it()
            read = _Lines(unit.path, {} if tree is None else _first_lines(tree))
            self._read[unit.path] = read
        return read


_PROJECTS: WeakKeyDictionary[ProjectIndexSet, _Statements] = WeakKeyDictionary()


def statements_written_again(context: PythonFileContext) -> Iterator[RepeatedStatement]:
    if (
        context.tree is None
        or not is_reusable_module(context.path)
        or len(_VERB_TEXT.findall(context.source)) < _MIN_COPIES
    ):
        return
    first: dict[str, _Statement] = {}
    for statement in _statements(context.tree):
        earlier = first.setdefault(statement.text + statement.inserted, statement)
        if statement.scope is not None and statement.scope is not earlier.scope:
            yield RepeatedStatement(statement.node, statement.text, context.path, earlier.node.lineno)


def statements_in_other_modules(context: PythonFileContext, project: ProjectIndexSet) -> Iterator[RepeatedStatement]:
    if context.tree is None or not is_reusable_module(context.path):
        return
    here = context.path.resolve()
    seen: set[str] = set()
    for node, text, _scope, inserted in _statements(context.tree):
        if inserted or text in seen:
            continue
        seen.add(text)
        if (statements := _PROJECTS.get(project)) is None:
            statements = _PROJECTS[project] = _Statements(project)
        session = context.session
        for path, line in statements.copies(text, project):
            other = path.resolve()
            if other != here and not session.nominal_project.proves_unlinked(here, other, session.first_party, project):
                yield RepeatedStatement(node, text, path, line)
                break


def is_reusable_module(path: Path) -> bool:
    return not (
        path.suffix == ".pyi"
        or is_test_path(path)
        or is_test_support_path(path)
        or any(part.lower() in _ONE_OFF_DIRECTORIES for part in path.parts)
    )


def _first_lines(tree: ast.Module) -> Mapping[str, int]:
    lines: dict[str, int] = {}
    for node, text, _scope, inserted in _statements(tree):
        if not inserted:
            lines.setdefault(text, node.lineno)
    return lines


def _statements(tree: ast.Module) -> Iterator[_Statement]:
    pending = [_Visit(tree, scope=None, inserted="")]
    while pending:
        visit = pending.pop()
        if isinstance(visit.node, ast.Constant | ast.TemplateStr):
            if (statement := _statement(visit.node, visit)) is not None:
                yield statement
        else:
            pending.extend(reversed(_inside(visit)))


def _statement(node: ast.expr, visit: _Visit) -> _Statement | None:
    if (text := _normalized(node)) is None:
        return None
    if "{" not in _QUOTED.sub("", text):
        return _Statement(node, text, visit.scope, inserted="")
    return _Statement(node, text, visit.scope, visit.inserted) if visit.inserted else None


def _inside(visit: _Visit) -> Sequence[_Visit]:
    node, scope, inserted = visit
    match node:
        case ast.Expr(value=ast.Constant()) | ast.JoinedStr():
            return ()
        case ast.BinOp():
            return [_Visit(side, scope, "") for side in (node.left, node.right) if not _is_text(side)]
        case ast.Call(func=ast.Attribute(value=template, attr="format"), args=args, keywords=keywords):
            arguments = " ".join(ast.dump(part) for part in (*args, *keywords))
            values = (*args, *(keyword.value for keyword in keywords))
            return [_Visit(template, scope, arguments), *(_Visit(value, scope, "") for value in values)]
        case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.Lambda():
            return [_Visit(child, node, "") for child in children(node)]
        case _:
            return [_Visit(child, scope, inserted) for child in children(node)]


def _is_text(node: ast.expr) -> bool:
    return isinstance(node, ast.TemplateStr) or (isinstance(node, ast.Constant) and isinstance(node.value, str))


def _normalized(node: ast.expr) -> str | None:
    if (text := sql_string_value(node, interpolation_placeholder=None)) is None:
        return None
    normalized = _LEXEME.sub(_plain, text).strip(" ;")
    if _STATEMENT.match(normalized) is None or len(normalized.split()) < _MIN_WORDS:
        return None
    return normalized


def _plain(lexeme: re.Match[str]) -> str:
    match lexeme.lastgroup:
        case "value":
            return "?"
        case "gap":
            return " "
        case _:
            return lexeme.group()
