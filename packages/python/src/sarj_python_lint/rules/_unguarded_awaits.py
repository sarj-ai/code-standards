import ast
import re
from typing import TYPE_CHECKING, Final, final

from sarj_python_lint.rules._ast_index import children, own_scope, walk
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._docstrings import without_docstring
from sarj_python_lint.rules._logging import LOG_METHODS, is_logger_expr


if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Sequence

    from sarj_python_lint.rules._async_lifecycle import AsyncApiProof


_EVERY_ERROR: Final = frozenset({"BaseException", "Exception"})
_WAITS_WITHOUT_ARGUMENTS: Final = frozenset(
    {"Future", "acquire", "create_future", "get", "is_disconnected", "join", "wait"}
)
_PAUSES: Final = frozenset({"pause", "sleep", "sleep_forever"})
_GUARD_NAME: Final = re.compile(
    r"(?!.*(?:[Ll]ock|[Ss]pan|[Tt]imeout))"
    r".*(?:^|_|(?=[A-Z]))(?:[Cc]ontain|[Gg]uard|[Ii]gnore?|[Ss]uppress|[Ss]wallow)(?:ed|ing|s|d)?(?=_|[A-Z]|$)"
)


@final
class UnguardedAwaits:
    def __init__(
        self,
        proof: AsyncApiProof,
        resolve: Callable[[ast.expr, ast.AST], ast.AST | None],
        queues: Collection[str],
    ) -> None:
        self._proof = proof
        self._resolve = resolve
        self._queues = queues

    def may_fail(self, function: ast.AsyncFunctionDef) -> bool:
        match without_docstring(function.body):
            case [
                ast.Expr(value=ast.Await(value=ast.Call() as only))
                | ast.Return(value=ast.Await(value=ast.Call() as only))
            ]:
                if self._resolve(only.func, only) is None and not self._any_fails(children(only), {function}):
                    return False
            case _:
                pass
        return self._any_fails(function.body, {function})

    def _any_fails(self, nodes: Sequence[ast.AST], seen: set[ast.AST]) -> bool:
        pending = list(nodes)
        while pending:
            following = self._following(pending.pop(), seen)
            if following is None:
                return True
            pending.extend(following)
        return False

    def _following(self, node: ast.AST, seen: set[ast.AST]) -> Sequence[ast.AST] | None:
        match node:
            case ast.AsyncFunctionDef() | ast.ClassDef() | ast.FunctionDef() | ast.Lambda():
                return []
            case ast.Try() | ast.TryStar() if any(map(_handles_every_error, node.handlers)):
                return node.orelse
            case ast.With() | ast.AsyncWith() if any(self._absorbs(item.context_expr) for item in node.items):
                return []
            case ast.Await(value=step) | ast.AsyncFor(iter=step) | ast.comprehension(iter=step, is_async=1):
                if (callees := self._callees(step)) is None:
                    return None
                unread = callees - seen
                seen |= unread
                return [*(statement for callee in unread for statement in callee.body), *children(node)]
            case _:
                return children(node)

    def _callees(self, step: ast.expr) -> set[ast.AsyncFunctionDef] | None:
        callees: set[ast.AsyncFunctionDef] = set()
        pending = [step]
        while pending:
            call = pending.pop()
            if not isinstance(call, ast.Call):
                return None
            if self._is_asyncio(call, "wait") or _only_waits(call) or self._puts_in_queue(call):
                continue
            if self._is_asyncio(call, "gather"):
                pending.extend([] if returns_exceptions(call) else call.args)
            elif call.args and (self._is_asyncio(call, "wait_for") or self._is_asyncio(call, "shield")):
                pending.append(call.args[0])
            elif isinstance(callee := self._resolve(call.func, call), ast.AsyncFunctionDef):
                callees.add(callee)
            else:
                return None
        return callees

    def _puts_in_queue(self, call: ast.Call) -> bool:
        match call.func:
            case ast.Attribute(value=receiver, attr="put"):
                return terminal_name(receiver) in self._queues
            case _:
                return False

    def _absorbs(self, manager: ast.expr) -> bool:
        if not isinstance(manager, ast.Call):
            return False
        match self._manager_definition(manager):
            case ast.ClassDef(body=body):
                return any(
                    isinstance(node, ast.Return) and isinstance(node.value, ast.Constant) and node.value.value is True
                    for member in body
                    if isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef)
                    and member.name in {"__exit__", "__aexit__"}
                    for node in own_scope(member)
                )
            case ast.FunctionDef() | ast.AsyncFunctionDef() as function:
                return any(map(_absorbs_around_yield, own_scope(function)))
            case _:
                return _suppresses_every_error(manager) or _is_named_as_guard(manager)

    def _manager_definition(self, manager: ast.Call) -> ast.AST | None:
        match manager.func:
            case ast.Name(id=name):
                return self._proof.provenance.binding(name, manager)
            case ast.Attribute(value=ast.Name() as receiver, attr=attribute):
                owner = self._proof.method_class(receiver)
                return next(
                    (
                        member
                        for member in (owner.body if owner is not None else ())
                        if isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef) and member.name == attribute
                    ),
                    None,
                )
            case _:
                return None

    def _is_asyncio(self, call: ast.Call, name: str) -> bool:
        return self._proof.imported(call.func, f"asyncio.{name}")


def catches_every_error(caught: ast.expr | None) -> bool:
    match caught:
        case ast.Tuple(elts=types):
            return any(map(catches_every_error, types))
        case ast.expr():
            return terminal_name(caught) in _EVERY_ERROR
        case None:
            return True


def returns_exceptions(gather: ast.Call) -> bool:
    return any(
        keyword.arg == "return_exceptions" and isinstance(keyword.value, ast.Constant) and keyword.value.value is True
        for keyword in gather.keywords
    )


def _handles_every_error(handler: ast.ExceptHandler) -> bool:
    nodes = [node for statement in handler.body for node in walk(statement)]
    raised = {node for statement in nodes if isinstance(statement, ast.Raise) for node in walk(statement)}
    return catches_every_error(handler.type) and (
        not raised
        or any(
            _logs(node) or (isinstance(node, ast.Name) and node.id == handler.name)
            for node in nodes
            if node not in raised
        )
    )


def _logs(node: ast.AST) -> bool:
    match node:
        case ast.Call(func=function) if "capture_exception" in (terminal_name(function) or ""):
            return True
        case ast.Call(func=ast.Attribute(value=logger, attr=method)):
            return method in LOG_METHODS and is_logger_expr(logger)
        case _:
            return False


def _suppresses_every_error(manager: ast.expr) -> bool:
    return (
        isinstance(manager, ast.Call)
        and terminal_name(manager.func) == "suppress"
        and any(map(catches_every_error, manager.args))
    )


def _is_named_as_guard(manager: ast.Call) -> bool:
    name = terminal_name(manager.func) or ""
    return name != "suppress" and _GUARD_NAME.match(name) is not None


def _absorbs_around_yield(node: ast.AST) -> bool:
    match node:
        case ast.Try(body=body, handlers=handlers):
            absorbs = any(map(_handles_every_error, handlers))
        case ast.With(items=items, body=body):
            absorbs = any(_suppresses_every_error(item.context_expr) for item in items)
        case _:
            return False
    return absorbs and any(isinstance(inner, ast.Yield) for statement in body for inner in walk(statement))


def queue_names(nodes: Iterable[ast.AST]) -> frozenset[str]:
    queues: set[str] = set()
    others: set[str] = set()
    for node in nodes:
        match node:
            case ast.arg(arg=name, annotation=ast.expr() as kind):
                pass
            case ast.AnnAssign(target=ast.Name(id=name) | ast.Attribute(attr=name), annotation=kind):
                pass
            case ast.Assign(targets=[ast.Name(id=name) | ast.Attribute(attr=name)], value=ast.Call(func=kind)):
                pass
            case _:
                continue
        (queues if _is_queue(kind) else others).add(name)
    return frozenset(queues - others)


def _is_queue(kind: ast.expr) -> bool:
    return terminal_name(kind.value if isinstance(kind, ast.Subscript) else kind) == "Queue"


def _only_waits(call: ast.Call) -> bool:
    name = terminal_name(call.func) or ""
    if name == "wait_for" and len(call.args) == 1 and isinstance(call.args[0], ast.Lambda):
        return True
    return name.strip("_") in _PAUSES or (name in _WAITS_WITHOUT_ARGUMENTS and not call.args and not call.keywords)
