import ast
from collections import Counter, defaultdict
import re
from typing import TYPE_CHECKING, Final, NamedTuple
from weakref import WeakKeyDictionary

from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import assigned_names
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


_INCLUDE: Final = re.compile(r"\.include_router\s*\(")
_INCLUDE_BYTES: Final = re.compile(rb"\.include_router\s*\(")


class _Place(NamedTuple):
    path: Path
    function_line: int
    application: str


class RouterRegistration(NamedTuple):
    registered_in: _Place
    tags: frozenset[str]
    options: frozenset[str]


_REGISTRATIONS: WeakKeyDictionary[ProjectIndexSet, Mapping[Path, RouterRegistration]] = WeakKeyDictionary()


def router_registrations(project: ProjectIndexSet) -> Mapping[Path, RouterRegistration]:
    if (cached := _REGISTRATIONS.get(project)) is not None:
        return cached
    found: dict[Path, list[RouterRegistration | None]] = defaultdict(list)
    for unit in project.source_units:
        if _may_register(project, unit) and (tree := unit.tree_without_keeping_it()) is not None:
            for path, registration in _Registrations(project, unit, tuple(walk_ast(tree))).read():
                found[path].append(registration)
    registrations = {path: calls[0] for path, calls in found.items() if len(calls) == 1 and calls[0] is not None}
    _REGISTRATIONS[project] = registrations
    return registrations


def _may_register(project: ProjectIndexSet, unit: SourceUnit) -> bool:
    return (
        not is_test_path(unit.path)
        and not is_test_support_path(unit.path)
        and project.unit_may_match_regex(unit, _INCLUDE_BYTES, _INCLUDE)
        and not project.is_generated_unit(unit)
    )


def literal_tags(call: ast.Call) -> frozenset[str] | None:
    if any(keyword.arg is None for keyword in call.keywords):
        return None
    match next((keyword.value for keyword in call.keywords if keyword.arg == "tags"), None):
        case ast.List(elts=items):
            tags = [item.value for item in items if isinstance(item, ast.Constant) and isinstance(item.value, str)]
            return frozenset(tags) if len(tags) == len(items) else None
        case None:
            return frozenset()
        case _:
            return None


class _Registrations:
    def __init__(self, project: ProjectIndexSet, unit: SourceUnit, nodes: Sequence[ast.AST]) -> None:
        self._project = project
        self._unit = unit
        self._nodes = nodes
        self._assignments: Mapping[str, int] = Counter(assigned_names(nodes))
        self._values: Mapping[str, ast.expr] = {
            target.id: node.value
            for node in nodes
            if isinstance(node, ast.Assign)
            for target in node.targets
            if isinstance(target, ast.Name) and self._assignments[target.id] == 1
        }

    def read(self) -> Iterator[tuple[Path, RouterRegistration | None]]:
        function_lines = {
            inner: function.lineno
            for function in self._nodes
            if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef))
            for inner in walk_ast(function)
            if isinstance(inner, ast.Call)
        }
        for node in self._nodes:
            match node:
                case ast.Call(func=ast.Attribute(value=application, attr="include_router"), args=[router]):
                    if (path := self._module_of(router)) is not None:
                        place = _Place(self._unit.path, function_lines.get(node, 0), ast.unparse(application))
                        yield path, _registration(place, node)
                case _:
                    pass

    def _module_of(self, router: ast.expr) -> Path | None:
        values = dict(self._values)
        node = router
        while not isinstance(node, ast.Name) or node.id in values:
            match node:
                case ast.Call(func=inner) | ast.Attribute(value=inner):
                    node = inner
                case ast.Name(id=name):
                    node = values.pop(name)
                case _:
                    return None
        if node.id in self._assignments or (symbol := self._unit.imports.get(node.id)) is None:
            return None
        provider = self._project.source_unit(f"{symbol.module}.{symbol.name}") or self._project.source_unit(
            symbol.module
        )
        return None if provider is None else provider.path


def _registration(place: _Place, call: ast.Call) -> RouterRegistration | None:
    if (tags := literal_tags(call)) is None:
        return None
    options = frozenset(
        f"{keyword.arg}={ast.unparse(keyword.value)}" for keyword in call.keywords if keyword.arg != "tags"
    )
    return RouterRegistration(place, tags, options)
