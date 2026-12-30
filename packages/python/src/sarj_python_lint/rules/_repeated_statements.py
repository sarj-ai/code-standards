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


def statements_in_other_modules(context: PythonFileContext, project: ProjectIndexSet) -> Iterator[RepeatedStatement]:
    if context.tree is None or not is_reusable_module(context.path):
        return
    here = context.path.resolve()
    seen: set[str] = set()
    for node, text in _statements(context.tree):
        if text in seen:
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
    for node, text in _statements(tree):
        lines.setdefault(text, node.lineno)
    return lines


def _statements(tree: ast.Module) -> Iterator[_Statement]:
    pending: list[ast.AST] = [tree]
    while pending:
        match node := pending.pop():
            case ast.Constant(value=str()) | ast.TemplateStr():
                if (text := _normalized(node)) is not None:
                    yield _Statement(node, text)
            case ast.Expr(value=ast.Constant()) | ast.JoinedStr():
                pass
            case ast.BinOp():
                pending.extend(side for side in (node.right, node.left) if not _is_text(side))
            case _:
                pending.extend(reversed(children(node)))


def _is_text(node: ast.expr) -> bool:
    return isinstance(node, ast.TemplateStr) or (isinstance(node, ast.Constant) and isinstance(node.value, str))


def _normalized(node: ast.expr) -> str | None:
    if (text := sql_string_value(node, interpolation_placeholder=None)) is None:
        return None
    normalized = _LEXEME.sub(_plain, text).strip(" ;")
    if (
        _STATEMENT.match(normalized) is None
        or len(normalized.split()) < _MIN_WORDS
        or "{" in _QUOTED.sub("", normalized)
    ):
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
