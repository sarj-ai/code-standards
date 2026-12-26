import ast
from collections.abc import Collection
from typing import TYPE_CHECKING, Final, NamedTuple, final

from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._declared_types import MAPPINGS


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._declared_types import DeclaredTypes


_COMPREHENSIONS: Final = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
_HARMLESS_CALLS: Final = frozenset(
    {
        "KeyError",
        "RuntimeError",
        "TypeError",
        "ValueError",
        "bool",
        "float",
        "int",
        "isinstance",
        "len",
        "range",
        "repr",
        "str",
    }
)
_ITERATING_CALLS: Final = frozenset(
    {"dict", "enumerate", "frozenset", "list", "max", "min", "reversed", "set", "sorted", "sum", "tuple", "zip"}
)
_LOG_LEVELS: Final = frozenset({"critical", "debug", "error", "exception", "info", "warning"})
_COMPARING_CALLS: Final = frozenset({"max", "min"})
_PASSIVE: Final = MAPPINGS | {
    "AbstractSet",
    "Literal",
    "Sequence",
    "Set",
    "bool",
    "bytes",
    "deque",
    "float",
    "frozenset",
    "int",
    "list",
    "range",
    "set",
    "str",
    "tuple",
}


class _Step(NamedTuple):
    parent: ast.AST
    child: ast.AST


@final
class EvaluationOrder:
    def __init__(
        self, root: ast.stmt, body: Sequence[ast.stmt], context: PythonFileContext, types: DeclaredTypes
    ) -> None:
        self._root = root
        self._context = context
        self._types = types
        self._acts: Sequence[ast.AST] = [
            node for statement in body for node in walk_ast(statement) if self._may_write(node)
        ]

    def may_change_before(self, read: ast.expr) -> bool:
        return any(self._runs_before(act, read) for act in self._acts)

    def _runs_before(self, act: ast.AST, read: ast.expr) -> bool:
        way = list(self._steps(read))
        branches = {step.parent: step.child for step in self._steps(act)}
        evaluated = {step.child for step in way}
        shared = [step for step in way if step.parent in branches or step.parent is act]
        if any(_repeats(step, evaluated) for step in shared):
            return True
        nearest = shared[0]
        if nearest.parent is act:
            return _enters(act, nearest.child)
        return _comes_first(nearest.parent, branches[nearest.parent], nearest.child, act, read)

    def _steps(self, node: ast.AST) -> Iterator[_Step]:
        child = node
        while child is not self._root and (parent := self._context.parents.get(child)) is not None:
            yield _Step(parent, child)
            child = parent

    def _may_write(self, node: ast.AST) -> bool:
        match node:
            case ast.Call(func=ast.Name(id=name)) if self._context.imports.builtin_is_unshadowed(name):
                return name not in _HARMLESS_CALLS and not self._is_passive_call(node)
            case ast.Call(func=ast.Attribute(value=ast.Name(id="logger" | "log" | "_logger"), attr=method)):
                return method not in _LOG_LEVELS
            case ast.Assign(targets=targets, value=value) if any(
                isinstance(target, ast.Tuple | ast.List) for target in targets
            ):
                return not self._is_passive(value)
            case ast.AugAssign(target=ast.Name(), op=ast.Add(), value=value):
                return not self._is_passive(value)
            case ast.Compare(ops=operators, comparators=comparators) if any(
                isinstance(operator, ast.In | ast.NotIn) for operator in operators
            ):
                return not all(self._is_passive(item) for item in comparators)
            case ast.FunctionDef(decorator_list=decorators) | ast.AsyncFunctionDef(decorator_list=decorators):
                return bool(decorators)
            case ast.ClassDef() | ast.Import() | ast.ImportFrom() | ast.Starred(ctx=ast.Load()):
                return True
            case ast.For(iter=iterable) | ast.comprehension(iter=iterable, is_async=0):
                return not self._is_passive(iterable)
            case (
                (ast.AugAssign(op=ast.BitOr()) | ast.comprehension())
                | (ast.Attribute(ctx=ast.Store() | ast.Del()) | ast.Subscript(ctx=ast.Store() | ast.Del()))
                | (
                    ast.Call()
                    | ast.Await()
                    | ast.Yield()
                    | ast.YieldFrom()
                    | ast.With()
                    | ast.AsyncWith()
                    | ast.AsyncFor()
                )
            ):
                return True
            case _:
                return False

    def _is_passive_call(self, node: ast.Call) -> bool:
        match node:
            case ast.Call(func=ast.Name(id=name), args=args, keywords=[]) if (
                name in _ITERATING_CALLS and self._context.imports.builtin_is_unshadowed(name)
            ):
                return (name in _COMPARING_CALLS and len(args) > 1) or all(self._is_passive(item) for item in args)
            case _:
                return False

    def _is_passive(self, iterable: ast.expr) -> bool:
        match iterable:
            case ast.List() | ast.Tuple() | ast.Set() | ast.Dict() | ast.ListComp() | ast.SetComp() | ast.DictComp():
                return True
            case ast.GeneratorExp(generators=generators):
                return all(not part.is_async and self._is_passive(part.iter) for part in generators)
            case ast.Call(func=ast.Attribute(value=receiver, attr="items" | "keys" | "values"), args=[]):
                known = self._types.of(receiver)
                return known is not None and known.head in MAPPINGS
            case ast.Call() if self._is_passive_call(iterable):
                return True
            case _:
                known = self._types.of(iterable)
                return known is not None and all(member.head in _PASSIVE for member in known.members)


def _enters(act: ast.AST, child: ast.AST) -> bool:
    match act:
        case ast.For(iter=iterable) | ast.AsyncFor(iter=iterable) | ast.comprehension(iter=iterable):
            return child is not iterable
        case _:
            return isinstance(act, ast.With | ast.AsyncWith)


def _repeats(step: _Step, evaluated: Collection[ast.AST]) -> bool:
    match step.parent:
        case ast.While():
            return True
        case ast.For(iter=iterable) | ast.AsyncFor(iter=iterable):
            return step.child is not iterable
        case ast.ListComp() | ast.SetComp() | ast.DictComp() | ast.GeneratorExp():
            return step.parent.generators[0].iter not in evaluated
        case _:
            return False


def _comes_first(parent: ast.AST, acting: ast.AST, reading: ast.AST, act: ast.AST, read: ast.expr) -> bool:
    match parent:
        case ast.Assign(value=first) | ast.AnnAssign(value=ast.expr() as first) | ast.IfExp(test=first):
            pass
        case ast.For(iter=first) | ast.AsyncFor(iter=first) | ast.comprehension(iter=first):
            pass
        case ast.Call(args=arguments) if isinstance(reading, ast.keyword) and acting in arguments:
            return True
        case ast.Call(args=arguments) if isinstance(acting, ast.keyword) and reading in arguments:
            return False
        case _ if isinstance(parent, _COMPREHENSIONS):
            return False
        case _:
            first = None
    if first is not None and first in {acting, reading}:
        return first is acting
    return _position(act) < _position(read)


class _Position(NamedTuple):
    line: int
    column: int


def _position(node: ast.AST) -> _Position:
    place = node.iter if isinstance(node, ast.comprehension) else node
    return _Position(place.lineno, place.col_offset) if isinstance(place, ast.stmt | ast.expr) else _Position(0, 0)
