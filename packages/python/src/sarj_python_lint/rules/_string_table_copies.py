import ast
from collections import Counter
from typing import TYPE_CHECKING, Final, NamedTuple
from weakref import WeakKeyDictionary

from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._binding_inventory import binding_names
from sarj_python_lint.rules._comments import script_metadata_lines, standalone_comments
from sarj_python_lint.rules._repeated_statements import is_reusable_module


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


_MIN_DISTINCT: Final = 4
_FROZEN_COPIES: Final = frozenset({"alembic", "patches"})


def _reusable(path: Path, source: str) -> bool:
    if (
        not path.stem.isidentifier()
        or not _FROZEN_COPIES.isdisjoint(part.casefold() for part in path.parts)
        or not is_reusable_module(path)
    ):
        return False
    if "# /// script" not in source:
        return True
    comments, _ = standalone_comments(source)
    return not script_metadata_lines(source, comments)


class TableCopy(NamedTuple):
    name: str
    statement: ast.stmt
    path: Path


class _Table(NamedTuple):
    name: str
    values: tuple[str, ...] | frozenset[str]


class _Declaration(NamedTuple):
    table: _Table
    name: str
    statement: ast.stmt


class _Reads(NamedTuple):
    names: frozenset[str]
    builtin_frozenset: bool

    def includes(self, table: _Table, name: str) -> bool:
        return name in self.names and (self.builtin_frozenset or isinstance(table.values, tuple))


def _reads(tree: ast.Module) -> _Reads:
    loaded: set[str] = set()
    bindings = Counter[str]()
    for node in walk_ast(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            loaded.add(node.id)
        else:
            for name in binding_names(node):
                bindings[name] += 1
    if "*" in bindings:
        return _Reads(frozenset(), builtin_frozenset=False)
    return _Reads(frozenset(name for name in loaded if bindings[name] == 1), "frozenset" not in bindings)


def _used_tables(tree: ast.Module) -> dict[_Table, str]:
    declarations = tuple(_tables(tree))
    if not declarations:
        return {}
    reads = _reads(tree)
    return {table: name for table, name, _ in declarations if reads.includes(table, name)}


class _Peers:
    def __init__(self, project: ProjectIndexSet) -> None:
        self.siblings: dict[Path, list[SourceUnit]] = {}
        for unit in sorted(project.source_units, key=lambda unit: unit.path):
            self.siblings.setdefault(unit.path.parent, []).append(unit)
        self._read: dict[Path, dict[_Table, str]] = {}

    def matching_name(self, unit: SourceUnit, table: _Table, project: ProjectIndexSet) -> str | None:
        if (tables := self._read.get(unit.path)) is None:
            if (
                not project.unit_may_contain_all(unit, (table.name,))
                or project.is_generated_unit(unit)
                or not _reusable(unit.path, unit.source)
            ):
                return None
            tree = unit.tree_without_keeping_it()
            tables = {} if tree is None else _used_tables(tree)
            self._read[unit.path] = tables
        return tables.get(table)


_PROJECTS: WeakKeyDictionary[ProjectIndexSet, _Peers] = WeakKeyDictionary()


def tables_in_other_modules(context: PythonFileContext, project: ProjectIndexSet) -> Iterator[TableCopy]:
    if context.tree is None:
        return
    declarations = tuple(_tables(context.tree))
    if not declarations or not _reusable(context.path, context.source):
        return
    if (peers := _PROJECTS.get(project)) is None:
        peers = _PROJECTS[project] = _Peers(project)
    here = context.path.resolve()
    imported = dict.fromkeys(_imports(context.tree, project))
    candidates = dict.fromkeys((*imported, *peers.siblings.get(here.parent, ())))
    reads: _Reads | None = None
    for table, name, statement in declarations:
        private_set = isinstance(table.values, frozenset) and name.startswith("_")
        for unit in candidates:
            if (
                unit.path == here
                or (other := peers.matching_name(unit, table, project)) is None
                or (private_set and other.startswith("_") and unit not in imported)
            ):
                continue
            if reads is None:
                reads = _reads(context.tree)
            if reads.includes(table, name):
                yield TableCopy(name, statement, unit.path)
            break


def _imports(tree: ast.Module, project: ProjectIndexSet) -> Iterator[SourceUnit]:
    for statement in tree.body:
        match statement:
            case ast.Import(names=names):
                for alias in names:
                    if (unit := project.source_unit(alias.name)) is not None:
                        yield unit
            case ast.ImportFrom(module=str(module), level=0):
                if (unit := project.source_unit(module)) is not None:
                    yield unit
            case _:
                continue


def _tables(tree: ast.Module) -> Iterator[_Declaration]:
    for statement in tree.body:
        match statement:
            case (
                ast.Assign(targets=[ast.Name(id=name)], value=value)
                | ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value)
            ) if name.isupper():
                if (table := _table(name.lstrip("_"), value)) is not None:
                    yield _Declaration(table, name, statement)
            case _:
                continue


def _table(name: str, value: ast.expr) -> _Table | None:
    match value:
        case ast.Tuple(elts=items):
            pass
        case ast.Call(
            func=ast.Name(id="frozenset"),
            args=[ast.Tuple(elts=items) | ast.List(elts=items) | ast.Set(elts=items)],
            keywords=[],
        ):
            pass
        case _:
            return None
    values = tuple(item.value for item in items if isinstance(item, ast.Constant) and isinstance(item.value, str))
    if len(values) != len(items) or len(set(values)) < _MIN_DISTINCT:
        return None
    return _Table(name, values if isinstance(value, ast.Tuple) else frozenset(values))
