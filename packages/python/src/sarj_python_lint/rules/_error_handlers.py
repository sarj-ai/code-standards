import ast
import builtins
from collections.abc import Collection, Iterator, Sequence
import copy
from typing import TYPE_CHECKING, Final, NamedTuple

from sarj_python_lint.rules._ast_index import children as child_nodes, walk as walk_ast
from sarj_python_lint.rules._ast_names import argument_names


if TYPE_CHECKING:
    from sarj_python_lint.rules._project_index import SourceUnit


type Function = ast.FunctionDef | ast.AsyncFunctionDef

BUILTINS: Final = frozenset(dir(builtins))
_FUNCTIONS: Final = (ast.AsyncFunctionDef, ast.FunctionDef)
_SCOPES: Final = (*_FUNCTIONS, ast.ClassDef, ast.Lambda)
_LEAVES_THE_CALLER: Final = (ast.Break, ast.Continue, ast.Return, ast.Yield, ast.YieldFrom)
_RECEIVERS: Final = frozenset({"cls", "self"})
_CONTEXT_MANAGERS: Final = frozenset({"contextlib.asynccontextmanager", "contextlib.contextmanager"})


class HandledErrors(NamedTuple):
    function: Function
    handlers: frozenset[str]
    is_context_manager: bool


class _NotComparableError(Exception):
    pass


class _Visit(NamedTuple):
    node: ast.AST
    hidden: frozenset[str]


class _Scope(NamedTuple):
    hidden: frozenset[str]
    parameters: frozenset[str]


def handled_errors(tree: ast.Module, unit: SourceUnit) -> Iterator[HandledErrors]:
    module_names = frozenset(_bound_names(own_nodes(tree.body)))
    pending = [_Visit(statement, frozenset()) for statement in tree.body]
    while pending:
        node, hidden = pending.pop()
        if isinstance(node, _FUNCTIONS):
            nodes = list(own_nodes(node.body))
            bound = frozenset(_bound_names(nodes))
            parameters = argument_names(node.args)
            scope = _Scope(hidden | bound | parameters, frozenset(parameters - bound - _RECEIVERS))
            manages = node in tree.body and _is_context_manager(node, unit)
            for attempt in nodes:
                if isinstance(attempt, ast.Try):
                    handlers = frozenset(_described_handlers(attempt, unit, module_names, scope))
                    yield HandledErrors(node, handlers, manages and _yields(attempt))
            hidden = scope.hidden
        pending.extend(_Visit(child, hidden) for child in child_nodes(node))


def own_nodes(body: Sequence[ast.stmt]) -> Iterator[ast.AST]:
    pending: list[ast.AST] = [*body]
    while pending:
        node = pending.pop()
        yield node
        if not isinstance(node, _SCOPES):
            pending.extend(child_nodes(node))


def imported_name(value: ast.expr, unit: SourceUnit) -> str | None:
    match value:
        case ast.Name(id=name):
            symbol = unit.imports.get(name)
            return f"{symbol.module}.{symbol.name}".rstrip(".") if symbol is not None else None
        case ast.Attribute(value=owner, attr=name):
            return f"{prefix}.{name}" if (prefix := imported_name(owner, unit)) is not None else None
        case _:
            return None


def _is_context_manager(function: Function, unit: SourceUnit) -> bool:
    return any(imported_name(decorator, unit) in _CONTEXT_MANAGERS for decorator in function.decorator_list)


def _yields(attempt: ast.Try) -> bool:
    return any(isinstance(node, ast.Yield) for node in own_nodes(attempt.body))


def _described_handlers(
    attempt: ast.Try, unit: SourceUnit, module_names: Collection[str], scope: _Scope
) -> Iterator[str]:
    for handler in attempt.handlers:
        match handler:
            case ast.ExceptHandler(type=ast.expr() as caught, body=[*_, ast.Raise(exc=ast.Call())]):
                if any(isinstance(node, _LEAVES_THE_CALLER) for node in own_nodes(handler.body)):
                    continue
                names = _HandlerNames(handler, unit, module_names, scope)
                try:
                    yield names.describe(caught, handler.body)
                except _NotComparableError:
                    continue
            case _:
                pass


def _bound_names(nodes: Iterator[ast.AST] | Sequence[ast.AST]) -> Iterator[str]:
    for node in nodes:
        match node:
            case (
                ast.Name(id=name, ctx=ast.Store() | ast.Del())
                | ast.AsyncFunctionDef(name=name)
                | ast.ClassDef(name=name)
                | ast.FunctionDef(name=name)
                | ast.ExceptHandler(name=str() as name)
                | ast.MatchAs(name=str() as name)
                | ast.MatchMapping(rest=str() as name)
                | ast.MatchStar(name=str() as name)
            ):
                yield name
            case ast.alias(name=name, asname=renamed):
                yield renamed or name.partition(".")[0]
            case _:
                pass


class _HandlerNames(ast.NodeTransformer):
    def __init__(
        self, handler: ast.ExceptHandler, unit: SourceUnit, module_names: Collection[str], scope: _Scope
    ) -> None:
        self._error = handler.name
        self._own = frozenset(_bound_names([node for statement in handler.body for node in walk_ast(statement)]))
        self._unit = unit
        self._module_names = module_names
        self._scope = scope

    def describe(self, caught: ast.expr, body: Sequence[ast.stmt]) -> str:
        types = caught.elts if isinstance(caught, ast.Tuple) else [caught]
        errors = sorted(ast.dump(self.generic_visit(ast.Expr(copy.deepcopy(item)))) for item in types)
        return f"{errors} {ast.dump(self.generic_visit(ast.Module(copy.deepcopy([*body]), [])))}"

    def visit_Attribute(self, node: ast.Attribute) -> ast.AST:
        root: ast.expr = node
        while isinstance(root, ast.Attribute):
            root = root.value
        if (
            isinstance(root, ast.Name)
            and not self._is_local(root.id)
            and (origin := imported_name(node, self._unit)) is not None
        ):
            return ast.Name(origin)
        return self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> ast.Name:
        name = node.id
        if name == self._error:
            return ast.Name("<error>")
        if name in self._own or name in self._scope.parameters:
            return ast.Name(f"<{name}>")
        if name in self._scope.hidden:
            raise _NotComparableError
        if (origin := imported_name(node, self._unit)) is not None:
            return ast.Name(origin)
        if name in self._module_names:
            return ast.Name(f"{self._unit.module}.{name}")
        if name in BUILTINS:
            return ast.Name(name)
        raise _NotComparableError

    def _is_local(self, name: str) -> bool:
        return name == self._error or name in self._own or name in self._scope.hidden
