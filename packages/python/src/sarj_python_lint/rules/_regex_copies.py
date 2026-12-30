import ast
from typing import TYPE_CHECKING, Final, NamedTuple
from weakref import WeakKeyDictionary

from sarj_python_lint.rules._repeated_statements import is_reusable_module


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


_MIN_PATTERN_LENGTH: Final = 16


class RegexCopy(NamedTuple):
    name: str
    statement: ast.stmt
    path: Path


class _Regex(NamedTuple):
    name: str
    pattern: str | bytes
    options: str


class _RegexConstant(NamedTuple):
    regex: _Regex
    name: str
    statement: ast.stmt


class _Regexes:
    def __init__(self, project: ProjectIndexSet) -> None:
        self._units: Sequence[SourceUnit] = tuple(
            unit
            for unit in project.source_units
            if is_reusable_module(unit.path)
            and project.unit_may_contain_all(unit, ("compile",))
            and not project.is_generated_unit(unit)
        )
        self._read: dict[Path, frozenset[_Regex]] = {}

    def copies(self, regex: _Regex, project: ProjectIndexSet) -> Iterator[Path]:
        for unit in self._units:
            if project.unit_may_contain_all(unit, (regex.name,)) and regex in self._regexes(unit):
                yield unit.path

    def _regexes(self, unit: SourceUnit) -> frozenset[_Regex]:
        if (read := self._read.get(unit.path)) is None:
            tree = unit.tree_without_keeping_it()
            read = frozenset[_Regex]() if tree is None else frozenset(item.regex for item in _regex_constants(tree))
            self._read[unit.path] = read
        return read


_PROJECTS: WeakKeyDictionary[ProjectIndexSet, _Regexes] = WeakKeyDictionary()


def regexes_in_other_modules(context: PythonFileContext, project: ProjectIndexSet) -> Iterator[RegexCopy]:
    if context.tree is None or not is_reusable_module(context.path):
        return
    here = context.path.resolve()
    session = context.session
    for constant in _regex_constants(context.tree):
        if (regexes := _PROJECTS.get(project)) is None:
            regexes = _PROJECTS[project] = _Regexes(project)
        for path in regexes.copies(constant.regex, project):
            other = path.resolve()
            if other != here and not session.nominal_project.proves_unlinked(here, other, session.first_party, project):
                yield RegexCopy(constant.name, constant.statement, path)
                break


def _regex_constants(tree: ast.Module) -> Iterator[_RegexConstant]:
    for statement in tree.body:
        match statement:
            case (
                ast.Assign(targets=[ast.Name(id=name)], value=value)
                | ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value)
            ) if name.isupper():
                if (regex := _regex(name, value)) is not None:
                    yield _RegexConstant(regex, name, statement)
            case _:
                continue


def _regex(name: str, value: ast.expr) -> _Regex | None:
    match value:
        case ast.Call(
            func=ast.Attribute(value=ast.Name(id="re"), attr="compile"),
            args=[ast.Constant(value=str() | bytes() as pattern), *flags],
            keywords=keywords,
        ) if len(pattern) >= _MIN_PATTERN_LENGTH:
            options = ", ".join(ast.unparse(option) for option in (*flags, *(keyword.value for keyword in keywords)))
            return _Regex(name.strip("_"), pattern, options)
        case _:
            return None
