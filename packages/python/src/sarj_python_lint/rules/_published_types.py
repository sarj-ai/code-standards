import ast
from collections import defaultdict
from typing import TYPE_CHECKING, Final, final
from weakref import WeakKeyDictionary

from sarj_python_lint.rules._annotation_semantics import AnnotationSemantics
from sarj_python_lint.rules._api_contract import call_argument
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import root_name
from sarj_python_lint.rules._binding_inventory import BindingInventory
from sarj_python_lint.rules._fastapi import HTTP_METHODS, FastapiIndex
from sarj_python_lint.rules._imports import TYPING_SOURCES
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence, Set as AbstractSet
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext


_PUBLISHED: Final = ""
_MODELS: Final = frozenset({"pydantic.BaseModel", "pydantic.RootModel"})
_TYPED_DICTS: Final = frozenset({"typing.TypedDict", "typing_extensions.TypedDict"})
_DATACLASSES: Final = frozenset({"dataclasses.dataclass", "pydantic.dataclasses.dataclass"})
_INJECTIONS: Final = frozenset({"Depends", "Security"})
_OUTSIDE_THE_SCHEMA: Final = frozenset({"ClassVar", "Literal"})


@final
class _ProjectReaders:
    def __init__(self, project: ProjectIndexSet) -> None:
        self.by_path: dict[Path, Mapping[str, AbstractSet[str]]] = {}
        self.fastapi_modules = frozenset(
            unit.module for unit in project.source_units if project.unit_may_contain_all(unit, ("fastapi",))
        )


_PROJECTS: WeakKeyDictionary[ProjectIndexSet, _ProjectReaders] = WeakKeyDictionary()


@final
class PublishedTypes:
    def __init__(self, context: PythonFileContext) -> None:
        project = context.session.project
        unit = None if project is None else project.unit(context.path)
        if project is None or unit is None or unit.module is None or unit.source != context.source:
            unit = SourceUnit.lazy(context.path, context.path.stem, context.source)
            project = ProjectIndexSet({context.path: unit})
        self._context = context
        self._project = project
        self._unit = unit

    def includes(self, owner: ast.AST) -> bool:
        if (
            not isinstance(owner, ast.ClassDef)
            or self._context.parents.get(owner) is not self._context.tree
            or not self._is_record(owner)
        ):
            return False
        pending = [f"{self._unit.module}.{owner.name}"]
        seen = set(pending)
        while pending:
            target = pending.pop()
            for unit in self._project.source_units:
                if not self._may_read(unit, target.rpartition(".")[2]):
                    continue
                readers = self._readers_in(unit).get(target, frozenset[str]())
                if _PUBLISHED in readers:
                    return True
                pending.extend(readers - seen)
                seen.update(readers)
        return False

    def _is_record(self, owner: ast.ClassDef) -> bool:
        decorators = (item.func if isinstance(item, ast.Call) else item for item in owner.decorator_list)
        return any(
            _qualified(self._unit, item) in _DATACLASSES for item in decorators
        ) or self._project.class_inherits_from(self._unit, owner.name, _TYPED_DICTS)

    def _may_read(self, unit: SourceUnit, name: str) -> bool:
        return (
            unit.module is not None
            and (unit is self._unit or not (is_test_path(unit.path) or is_test_support_path(unit.path)))
            and self._project.unit_may_contain_all(unit, (name,))
        )

    def _readers_in(self, unit: SourceUnit) -> Mapping[str, AbstractSet[str]]:
        if (known := _PROJECTS.get(self._project)) is None:
            known = _PROJECTS[self._project] = _ProjectReaders(self._project)
        if (readers := known.by_path.get(unit.path)) is None:
            readers = known.by_path[unit.path] = _readers(unit, self._project, known.fastapi_modules)
        return readers


@final
class _Module:
    def __init__(self, unit: SourceUnit, tree: ast.Module) -> None:
        self.unit = unit
        self.tree = tree
        self.fastapi = FastapiIndex(tree)
        self.bindings = BindingInventory.from_tree(tree)

    def is_local(self, reference: ast.expr) -> bool:
        name = root_name(reference)
        scope = self.bindings.scope(reference)
        while scope is not None and scope is not self.tree:
            if name in self.bindings.bindings.get(scope, {}):
                return True
            scope = self.bindings.scope(scope)
        return False

    def is_injection(self, node: ast.expr | None) -> bool:
        return node is not None and (marker := self.fastapi.marker(node)) is not None and marker.name in _INJECTIONS


def _readers(
    unit: SourceUnit, project: ProjectIndexSet, fastapi_modules: AbstractSet[str | None]
) -> Mapping[str, AbstractSet[str]]:
    readers: defaultdict[str, set[str]] = defaultdict(set)
    if (tree := unit.tree) is None:
        return readers
    for local, symbol in unit.imports.items():
        readers[f"{symbol.module}.{symbol.name}"].add(f"{unit.module}.{local}")
    module = _Module(unit, tree)
    for statement in tree.body:
        match statement:
            case ast.ClassDef(name=name):
                annotations = _field_types(statement)
            case (
                ast.Assign(targets=[ast.Name(id=name)], value=value)
                | ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value)
                | ast.TypeAlias(name=ast.Name(id=name), value=value)
            ):
                annotations = iter((value,))
            case _:
                continue
        reader = _PUBLISHED if project.class_inherits_from(unit, name, _MODELS) else f"{unit.module}.{name}"
        for used in _type_names(annotations, module):
            readers[used].add(reader)
    for used in _type_names(_published_types(module, fastapi_modules), module):
        readers[used].add(_PUBLISHED)
    return readers


def _field_types(owner: ast.ClassDef) -> Iterator[ast.expr]:
    for base in owner.bases:
        if isinstance(base, ast.Subscript):
            yield base.slice
    for item in owner.body:
        match item:
            case ast.AnnAssign(target=ast.Name(id=name), annotation=annotation) if not name.startswith("_"):
                yield annotation
            case _:
                pass


def _published_types(module: _Module, fastapi_modules: AbstractSet[str | None]) -> Iterator[ast.expr]:
    nodes = tuple(walk_ast(module.tree))
    calls = [node for node in nodes if isinstance(node, ast.Call)]
    if any(isinstance(node, ast.Attribute) and node.attr == "json_schema" for node in nodes):
        yield from _adapted_types(calls, module)
    if any(
        symbol.module.partition(".")[0] == "fastapi" or symbol.module in fastapi_modules
        for symbol in module.unit.imports.values()
    ):
        yield from _response_types(calls)
        for node in nodes:
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                yield from _route_types(node, module)


def _response_types(calls: Iterable[ast.Call]) -> Iterator[ast.expr]:
    for call in calls:
        if not _is_hidden(call):
            yield from (item.value for item in call.keywords if item.arg in {"response_model", "responses"})


def _adapted_types(calls: Iterable[ast.Call], module: _Module) -> Iterator[ast.expr]:
    for call in calls:
        constructor = call.func.value if isinstance(call.func, ast.Subscript) else call.func
        if module.fastapi.imports.resolved_qualified_name(constructor) == "pydantic.TypeAdapter":
            adapted = call_argument(call, 0, "type")
            if adapted is not None:
                yield adapted


def _route_types(function: ast.FunctionDef | ast.AsyncFunctionDef, module: _Module) -> Iterator[ast.expr]:
    routes = [item for item in function.decorator_list if isinstance(item, ast.Call) and _is_published_route(item)]
    if not routes:
        return
    if function.returns is not None and any(
        all(keyword.arg != "response_model" for keyword in route.keywords) for route in routes
    ):
        yield function.returns
    yield from _parameter_types(function.args, module)


def _parameter_types(arguments: ast.arguments, module: _Module) -> Iterator[ast.expr]:
    positional = [*arguments.posonlyargs, *arguments.args]
    defaults = [*([None] * (len(positional) - len(arguments.defaults))), *arguments.defaults, *arguments.kw_defaults]
    for parameter, default in zip([*positional, *arguments.kwonlyargs], defaults, strict=True):
        if parameter.annotation is not None and not module.is_injection(default):
            yield parameter.annotation


def _is_published_route(decorator: ast.Call) -> bool:
    function = decorator.func
    return isinstance(function, ast.Attribute) and function.attr in HTTP_METHODS and not _is_hidden(decorator)


def _is_hidden(route: ast.Call) -> bool:
    return any(
        item.arg == "include_in_schema" and isinstance(item.value, ast.Constant) and item.value.value is False
        for item in route.keywords
    )


def _type_names(annotations: Iterable[ast.expr], module: _Module) -> Iterator[str]:
    pending = [*annotations]
    while pending:
        match AnnotationSemantics.parse(pending.pop()):
            case ast.Name() | ast.Attribute() as reference:
                name = _qualified(module.unit, reference)
                if name is not None and not module.is_local(reference):
                    yield name
            case ast.Subscript() as subscript:
                pending += _subscript_types(subscript, module)
            case ast.BinOp(left=left, right=right):
                pending += [left, right]
            case ast.Tuple(elts=members):
                pending += members
            case ast.Dict(values=values):
                pending += [value for value in values if not isinstance(value, ast.Constant)]
            case _:
                pass


def _subscript_types(subscript: ast.Subscript, module: _Module) -> Sequence[ast.expr]:
    if (annotated := module.fastapi.annotated_parts(subscript)) is not None:
        return () if any(module.is_injection(item) for item in annotated.metadata) else (annotated.value,)
    if module.fastapi.imports.resolved_symbol(subscript.value, sources=TYPING_SOURCES) in _OUTSIDE_THE_SCHEMA:
        return ()
    return (subscript.value, subscript.slice)


def _qualified(unit: SourceUnit, node: ast.expr) -> str | None:
    match node:
        case ast.Name(id=name):
            if (symbol := unit.imports.get(name)) is None:
                return f"{unit.module}.{name}"
            return f"{symbol.module}.{symbol.name}" if symbol.name else symbol.module
        case ast.Attribute(value=owner, attr=name):
            prefix = _qualified(unit, owner)
            return None if prefix is None else f"{prefix}.{name}"
        case _:
            return None
