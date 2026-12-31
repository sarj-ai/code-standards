import ast
import builtins
import copy
import re
from typing import TYPE_CHECKING, Final, NamedTuple, override
from weakref import WeakKeyDictionary

from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import assigned_names, parameters_with_defaults
from sarj_python_lint.rules._fastapi import FastapiIndex
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from sarj_python_lint.rules._domain_boundaries import Function
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


_FUNCTIONS: Final = (ast.FunctionDef, ast.AsyncFunctionDef)
_BUILTINS: Final = frozenset(dir(builtins))
_REQUESTS: Final = frozenset({"fastapi.Request", "fastapi.requests.Request", "starlette.requests.Request"})
_ERRORS: Final = frozenset(
    {"fastapi.HTTPException", "fastapi.exceptions.HTTPException", "starlette.exceptions.HTTPException"}
)
_ANNOTATED: Final = frozenset({"typing.Annotated", "typing_extensions.Annotated"})
_MARKERS: Final = frozenset({"fastapi.Depends", "fastapi.Security"})
_ERROR: Final = re.compile(r"\bHTTPException\s*\(")
_ERROR_BYTES: Final = re.compile(rb"\bHTTPException\s*\(")
_OPAQUE: Final = (ast.Await, ast.Lambda, ast.NamedExpr, ast.comprehension, ast.Yield, ast.YieldFrom)


class _Check(NamedTuple):
    read: str
    condition: str
    status: int


class GuardFactory(NamedTuple):
    unit: SourceUnit
    name: str
    error: str
    check: _Check


class HandWrittenGuard(NamedTuple):
    function: Function
    statement: ast.stmt
    factories: Sequence[GuardFactory]


class _Refusal(NamedTuple):
    read: str
    condition: str
    error: ast.expr
    returns_only_the_value: bool


class _Error(NamedTuple):
    status: int
    detail: ast.expr


class _NotComparableError(Exception):
    pass


_FACTORIES: WeakKeyDictionary[ProjectIndexSet, Mapping[_Check, Sequence[GuardFactory]]] = WeakKeyDictionary()


def hand_written_guards(project: ProjectIndexSet, unit: SourceUnit, tree: ast.Module) -> Iterator[HandWrittenGuard]:
    if _ERROR.search(unit.source) is None or not (factories := _project_factories(project)):
        return
    module = _Module(unit, tree)
    for function in walk_ast(tree):
        if isinstance(function, _FUNCTIONS) and (check := module.hand_written(function)) is not None:
            usable = tuple(
                factory
                for factory in factories.get(check, ())
                if factory.unit.path != unit.path and not _imports(factory.unit, unit)
            )
            if usable:
                yield HandWrittenGuard(function, _statements(function)[0], usable)


def _project_factories(project: ProjectIndexSet) -> Mapping[_Check, Sequence[GuardFactory]]:
    if (cached := _FACTORIES.get(project)) is not None:
        return cached
    found: dict[_Check, list[GuardFactory]] = {}
    for unit in project.source_units:
        if (
            unit.module is None
            or _for_tests(unit)
            or not project.unit_may_match_regex(unit, _ERROR_BYTES, _ERROR)
            or project.is_generated_unit(unit)
            or (tree := unit.tree_without_keeping_it()) is None
        ):
            continue
        for factory in _Module(unit, tree).factories():
            found.setdefault(factory.check, []).append(factory)
    _FACTORIES[project] = found
    return found


def _for_tests(unit: SourceUnit) -> bool:
    return is_test_path(unit.path) or is_test_support_path(unit.path)


def _imports(source: SourceUnit, unit: SourceUnit) -> bool:
    return any(unit.module in {symbol.module, f"{symbol.module}.{symbol.name}"} for symbol in source.imports.values())


def _statements(function: Function) -> Sequence[ast.stmt]:
    return function.body[ast.get_docstring(function) is not None :]


class _Module:
    def __init__(self, unit: SourceUnit, tree: ast.Module) -> None:
        self._unit = unit
        self._tree = tree
        self._functions = {item.name: item for item in tree.body if isinstance(item, ast.FunctionDef)}
        self._own = _module_names(tree)
        self._local = _names_in_functions(tree)
        self._structured = _dictionary_names(tree)
        self._fastapi: FastapiIndex | None = None

    def factories(self) -> Iterator[GuardFactory]:
        for factory in self._functions.values():
            if factory.decorator_list or factory.name.startswith("_"):
                continue
            match _statements(factory):
                case [
                    (
                        ast.FunctionDef(name=name, decorator_list=[], args=ast.arguments(posonlyargs=[], kwonlyargs=[]))
                        | ast.AsyncFunctionDef(
                            name=name, decorator_list=[], args=ast.arguments(posonlyargs=[], kwonlyargs=[])
                        )
                    ) as guard,
                    ast.Return(value=ast.Name(id=returned)),
                ] if name == returned and len(guard.args.args) == 1:
                    pass
                case _:
                    continue
            if (
                (refusal := self._refusal(guard)) is not None
                and refusal.returns_only_the_value
                and (error := self._built_error(refusal.error)) is not None
                and (parameter := _only_required_text(factory, error.detail)) is not None
            ):
                check = _Check(refusal.read, refusal.condition, error.status)
                yield GuardFactory(self._unit, factory.name, parameter, check)

    def hand_written(self, function: Function) -> _Check | None:
        if (refusal := self._refusal(function)) is None or (error := self._http_error(refusal.error)) is None:
            return None
        match error.detail:
            case ast.Constant(value=str()):
                pass
            case ast.Name(id=name) if name in self._structured:
                return None
            case ast.Name() | ast.Attribute() as detail if self.qualified(detail) is not None:
                pass
            case _:
                return None
        return _Check(refusal.read, refusal.condition, error.status)

    def qualified(self, node: ast.expr) -> str | None:
        match node:
            case ast.Attribute(value=owner, attr=attribute):
                name = self.qualified(owner)
                return None if name is None else f"{name}.{attribute}"
            case ast.Name(id=name) if name not in self._local:
                symbol = self._unit.imports.get(name)
                if name in self._own:
                    return f"{self._unit.module}.{name}" if symbol is None else None
                if symbol is not None:
                    return f"{symbol.module}.{symbol.name}".rstrip(".")
                return name if name in _BUILTINS else None
            case _:
                return None

    def _refusal(self, function: Function) -> _Refusal | None:
        values: dict[str, ast.Call] = {}
        statements = _statements(function)
        match statements:
            case [
                ast.Assign(targets=[ast.Name(id=name)], value=ast.Call() as value)
                | ast.AnnAssign(target=ast.Name(id=name), value=ast.Call() as value),
                *_,
            ]:
                values[name] = value
                statements = statements[1:]
            case _:
                pass
        match statements:
            case [ast.If(test=test, body=[ast.Raise(exc=ast.expr() as error, cause=None)], orelse=[]), *rest]:
                pass
            case _:
                return None
        reader = _Reader(self, function, values)
        try:
            condition = ast.dump(reader.generic_visit(ast.Expr(copy.deepcopy(test))))
        except _NotComparableError:
            return None
        if len(reader.reads) != 1:
            return None
        [read] = reader.reads
        return _Refusal(read, condition, error, _returns_only_the_value(rest, reader))

    def requests(self, function: Function) -> frozenset[str]:
        return frozenset(
            parameter.arg
            for parameter, _ in parameters_with_defaults(function.args)
            if parameter.annotation is not None and self.qualified(parameter.annotation) in _REQUESTS
        )

    def injected(self, function: Function) -> Mapping[str, str]:
        found: dict[str, str] = {}
        for parameter, default in parameters_with_defaults(function.args):
            match parameter.annotation:
                case ast.Subscript(value=annotated, slice=ast.Tuple(elts=[_, marker])) if (
                    self.qualified(annotated) in _ANNOTATED
                ):
                    pass
                case _:
                    marker = default
            match marker:
                case ast.Call(func=called, args=[dependency], keywords=[]) if self.qualified(called) in _MARKERS:
                    name = self.qualified(dependency)
                case _:
                    name = None
            if name is not None:
                found[parameter.arg] = name
        return found

    def _built_error(self, error: ast.expr) -> _Error | None:
        match error:
            case ast.Call(func=ast.Name(id=name), args=[passed], keywords=[]) if (
                helper := self._functions.get(name)
            ) is not None:
                pass
            case _:
                return self._http_error(error)
        match helper.args, _statements(helper):
            case (
                ast.arguments(posonlyargs=[], args=[ast.arg(arg=parameter)], vararg=None, kwonlyargs=[], kwarg=None),
                [ast.Return(value=ast.expr() as built)],
            ) if (
                not helper.decorator_list
                and (result := self._http_error(built)) is not None
                and isinstance(result.detail, ast.Name)
                and result.detail.id == parameter
            ):
                return _Error(result.status, passed)
            case _:
                return None

    def _http_error(self, error: ast.expr) -> _Error | None:
        if not isinstance(error, ast.Call) or self.qualified(error.func) not in _ERRORS:
            return None
        given = [
            *zip(("status_code", "detail"), error.args, strict=False),
            *((keyword.arg, keyword.value) for keyword in error.keywords),
        ]
        values = {name: value for name, value in given if name is not None}
        if values.keys() != {"status_code", "detail"} or len(error.args) + len(error.keywords) != len(values):
            return None
        if self._fastapi is None:
            self._fastapi = FastapiIndex(self._tree, path=self._unit.path)
        status = self._fastapi.status_code(values["status_code"])
        return None if status is None else _Error(status, values["detail"])


def _module_names(tree: ast.Module) -> frozenset[str]:
    defined = {item.name for item in tree.body if isinstance(item, (*_FUNCTIONS, ast.ClassDef))}
    assigned = (item for item in tree.body if isinstance(item, (ast.Assign, ast.AnnAssign, ast.TypeAlias)))
    return frozenset(defined.union(*(assigned_names(walk_ast(item)) for item in assigned)))


def _dictionary_names(tree: ast.Module) -> frozenset[str]:
    assigned = (item for item in tree.body if isinstance(item, (ast.Assign, ast.AnnAssign)))
    return frozenset[str]().union(
        *(assigned_names(walk_ast(item)) for item in assigned if isinstance(item.value, ast.Dict))
    )


def _names_in_functions(tree: ast.Module) -> frozenset[str]:
    functions = (node for node in walk_ast(tree) if isinstance(node, (*_FUNCTIONS, ast.Lambda)))
    return frozenset(name for function in functions for node in walk_ast(function) for name in _bound(node))


def _bound(node: ast.AST) -> Iterator[str]:
    match node:
        case (
            ast.arg(arg=name)
            | ast.Name(id=name, ctx=ast.Store())
            | ast.MatchAs(name=str() as name)
            | ast.ExceptHandler(name=str() as name)
        ):
            yield name
        case ast.Import(names=names) | ast.ImportFrom(names=names):
            yield from (alias.asname or alias.name.partition(".")[0] for alias in names)
        case _:
            pass


def _only_required_text(factory: ast.FunctionDef, detail: ast.expr) -> str | None:
    if factory.args.vararg is not None or factory.args.kwarg is not None:
        return None
    match [parameter for parameter, default in parameters_with_defaults(factory.args) if default is None], detail:
        case [ast.arg(arg=name, annotation=ast.Name(id="str"))], ast.Name(id=used) if name == used:
            return name
        case _:
            return None


def _returns_only_the_value(rest: Sequence[ast.stmt], reader: _Reader) -> bool:
    match rest:
        case [] | [ast.Return(value=None | ast.Constant(value=None))]:
            return True
        case [ast.Return(value=ast.expr() as value)]:
            return reader.read_by(value) in reader.reads
        case _:
            return False


class _Reader(ast.NodeTransformer):
    def __init__(self, module: _Module, function: Function, values: Mapping[str, ast.Call]) -> None:
        self.reads: set[str] = set()
        self._module = module
        self._requests = module.requests(function)
        self._injected = module.injected(function)
        self._values = values

    def read_by(self, node: ast.expr) -> str | None:
        match self._values.get(node.id, node) if isinstance(node, ast.Name) else node:
            case ast.Call(func=function, args=[ast.Name(id=name)], keywords=[]) if name in self._requests:
                return self._module.qualified(function)
            case ast.Name(id=name):
                return self._injected.get(name)
            case _:
                return None

    @override
    def generic_visit(self, node: ast.AST) -> ast.AST:
        if isinstance(node, _OPAQUE):
            raise _NotComparableError
        return super().generic_visit(node)

    def visit_Call(self, node: ast.Call) -> ast.AST:
        return self._value(node) or self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> ast.AST:
        name = self._module.qualified(node)
        return self.generic_visit(node) if name is None else ast.Name(name)

    def visit_Name(self, node: ast.Name) -> ast.Name:
        if (value := self._value(node)) is not None:
            return value
        if (name := self._module.qualified(node)) is None:
            raise _NotComparableError
        return ast.Name(name)

    def _value(self, node: ast.expr) -> ast.Name | None:
        if (read := self.read_by(node)) is None:
            return None
        self.reads.add(read)
        return ast.Name("<value>")
