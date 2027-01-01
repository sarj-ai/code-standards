import ast
from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_index import children, has_own_yield, own_scope, walk as walk_ast
from sarj_python_lint.rules._ast_names import enclosing_scope, terminal_name
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_ASSIGNED_AND_LOOPED_OVER: Final = 2
_LIVEKIT_AGENTS: Final = frozenset({"livekit.agents", "livekit.agents.voice", "livekit.agents.voice.agent"})
_LIVEKIT_STREAMS: Final = frozenset({"llm_node", "stt_node", "tts_node"})
_PLAIN_DECORATORS: Final = frozenset({"classmethod", "final", "override", "staticmethod"})
_SCOPES: Final = (ast.AsyncFunctionDef, ast.FunctionDef, ast.ClassDef, ast.Module)
_WITHOUT_CLEANUP: Final = frozenset({"fail_after", "move_on_after", "nullcontext", "suppress", "timeout", "timeout_at"})
_MESSAGE: Final = (
    "Closing this generator returns before `{name}` has cleaned up, because `async for` does not close the generator "
    "it reads. Keep `{name}(...)` in a name, loop over it in a `try` and await its `aclose()` in the `finally`."
)

_FRAMES: Final = """\
from collections.abc import AsyncGenerator


async def frames(voice: Voice) -> AsyncGenerator[bytes]:
    connection = await voice.connect()
    try:
        while frame := await connection.read():
            yield frame
    finally:
        await connection.close()


"""
_UNCLOSED: Final = (
    _FRAMES
    + """\
async def louder(voice: Voice) -> AsyncGenerator[bytes]:
    async for frame in frames(voice):
        yield amplify(frame)
"""
)
_CLOSED: Final = (
    _FRAMES
    + """\
async def louder(voice: Voice) -> AsyncGenerator[bytes]:
    quiet = frames(voice)
    try:
        async for frame in quiet:
            yield amplify(frame)
    finally:
        await quiet.aclose()
"""
)


@final
class NoUnclosedForwardedAsyncGenerator(Rule):
    id = "no-unclosed-forwarded-async-generator"
    code = "SARJ878"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Close an async generator whose items another async generator yields on.",
        rationale=(
            "`async for` does not close the generator it reads. When the outer generator is closed at its own `yield`, "
            "`await outer.aclose()` returns while the inner generator is still open. asyncio closes the inner one later, "
            "in a task that nobody awaits. Until then its connection stays open, the next turn can overlap with its "
            "cleanup, and an error in that cleanup reaches only the event loop's exception handler."
        ),
        remediation=(
            "Assign the inner generator to a name, put the loop in a `try` and await its `aclose()` in the `finally`. "
            "`async with contextlib.aclosing(...)` does the same, but Ruff's preview rule ASYNC119 rejects a `yield` inside it. "
            "Annotate the inner function as AsyncGenerator, because AsyncIterator and AsyncIterable have no `aclose`. "
            "Where the base class is LiveKit's own Agent, call `Agent.default.llm_node(self, ...)` instead of "
            "`super().llm_node(...)`: only the first is typed as an async generator."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reports an `async for` whose body yields, inside an async generator, over a direct call of another async generator. The called generator is a function in the same file or a method of the same class called on `self` or `cls`, or LiveKit's `llm_node`, `stt_node` or `tts_node` called on `Agent.default`, or on `super()` when the file imports livekit.agents and the base class comes from another file. A generator first assigned to a name is reported when the loop is the only use of that name.",
            "The called generator must have something to clean up: it yields inside `try`/`finally` or inside a `with` other than suppress, nullcontext and timeouts, or it forwards a generator that does. Generators without cleanup stay silent.",
            "Whether the reader ever closes the outer generator at its `yield` is not checked. Generators from other files, plain functions that return a generator, other calls on `super()`, calls on other objects, and iterables received as parameters are not followed. Neither are `break` and `return` in a function that does not yield.",
            "Functions with other decorators, such as `asynccontextmanager` and fixtures, are skipped. Tests, test support and generated files are excluded.",
        ),
        examples={
            "forwarded-generator-stays-open": RuleExample(
                title="The voice connection outlives the closed generator",
                outcome=ExampleOutcome.MATCH,
                files={"app/speech.py": _UNCLOSED},
                focus_path="app/speech.py",
                expected_count=1,
                public=True,
            ),
            "forwarded-generator-is-closed": RuleExample(
                title="Closing the outer generator also closes the voice connection",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/speech.py": _CLOSED},
                focus_path="app/speech.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            "async for" not in context.symbol_source
            or context.generated
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        generators = _Generators(context)
        return [
            Diagnostic(
                path=context.path,
                line=loop.lineno,
                col=loop.col_offset + 1,
                code=self.code,
                message=_MESSAGE.format(name=ast.unparse(opened.func)),
                severity=Severity.WARNING,
            )
            for loop in context.nodes(ast.AsyncFor)
            if (opened := generators.left_open(loop)) is not None
            and not context.suppressions.is_suppressed(loop.lineno, self.code)
        ]


@final
class _Generators:
    def __init__(self, context: PythonFileContext) -> None:
        self._context = context
        self._cleaning: dict[ast.AsyncFunctionDef, bool] = {}
        self._imports_agents = any(
            target.module in _LIVEKIT_AGENTS or target.module.startswith("livekit.agents.")
            for target in context.imports.bindings.values()
        )
        self._rebound = (
            {name.id for name in context.nodes(ast.Name) if isinstance(name.ctx, ast.Store | ast.Del)}
            | {argument.arg for argument in context.nodes(ast.arg)}
            | {
                bound.name
                for bound in context.nodes(ast.ExceptHandler, ast.MatchAs, ast.MatchStar)
                if bound.name is not None
            }
            | {
                alias.asname or alias.name.partition(".")[0]
                for statement in context.nodes(ast.Import, ast.ImportFrom)
                for alias in statement.names
            }
        )
        self._outer_names = frozenset(
            name for statement in context.nodes(ast.Global, ast.Nonlocal) for name in statement.names
        )
        self._uses: dict[ast.AsyncFunctionDef, _Uses] = {}

    def left_open(self, loop: ast.AsyncFor) -> ast.Call | None:
        owner = enclosing_scope(self._context.parents, loop, (ast.AsyncFunctionDef, ast.FunctionDef, ast.Lambda))
        if not isinstance(owner, ast.AsyncFunctionDef) or not _is_plain(owner) or not _yields(loop.body):
            return None
        opened = self._opened(loop.iter, owner)
        return opened if opened is not None and self._cleans_up(opened, owner) else None

    def _opened(self, iterable: ast.expr, owner: ast.AsyncFunctionDef) -> ast.Call | None:
        match iterable:
            case ast.Call():
                return iterable
            case ast.Name(id=name) if name not in self._outer_names:
                if owner not in self._uses:
                    self._uses[owner] = _uses(owner)
                uses = self._uses[owner]
                match uses.assigned.get(name):
                    case [ast.Call() as opened] if uses.mentions[name] == _ASSIGNED_AND_LOOPED_OVER:
                        return opened
                    case _:
                        return None
            case _:
                return None

    def _cleans_up(self, opened: ast.Call, owner: ast.AsyncFunctionDef) -> bool:
        if self._is_livekit_stream(opened.func, owner):
            return True
        called = self._called(opened.func, owner)
        if called is None or not has_own_yield(called) or not _is_plain(called):
            return False
        if called not in self._cleaning:
            self._cleaning[called] = False
            self._cleaning[called] = any(
                self._releases(node, called) for node in own_scope(called) if isinstance(node, ast.Yield | ast.AsyncFor)
            )
        return self._cleaning[called]

    def _releases(self, node: ast.Yield | ast.AsyncFor, owner: ast.AsyncFunctionDef) -> bool:
        if isinstance(node, ast.AsyncFor):
            return self.left_open(node) is not None
        return any(map(_has_cleanup, _ancestors(node, owner, self._context.parents)))

    def _is_livekit_stream(self, function: ast.expr, owner: ast.AsyncFunctionDef) -> bool:
        match function:
            case ast.Attribute(attr=stream) if stream not in _LIVEKIT_STREAMS:
                return False
            case ast.Attribute(value=ast.Attribute(value=agent, attr="default")):
                return self._context.imports.resolves(agent, sources=_LIVEKIT_AGENTS, symbol="Agent")
            case ast.Attribute(value=ast.Call(func=ast.Name(id="super"))):
                return self._imports_agents and self._inherits_from_another_file(owner)
            case _:
                return False

    def _inherits_from_another_file(self, owner: ast.AsyncFunctionDef) -> bool:
        owning = enclosing_scope(self._context.parents, owner, (ast.ClassDef,))
        local = {definition.name for definition in self._context.nodes(ast.ClassDef)}
        return (
            isinstance(owning, ast.ClassDef)
            and bool(owning.bases)
            and all(terminal_name(base) not in local for base in owning.bases)
        )

    def _called(self, function: ast.expr, owner: ast.AsyncFunctionDef) -> ast.AsyncFunctionDef | None:
        match function:
            case ast.Name(id=name) if name not in self._rebound:
                definitions = [
                    definition
                    for definition in self._context.nodes(ast.AsyncFunctionDef, ast.FunctionDef, ast.ClassDef)
                    if definition.name == name and self._is_visible(definition, owner)
                ]
            case ast.Attribute(value=ast.Name(id="self" | "cls"), attr=name):
                owning = enclosing_scope(self._context.parents, owner, (ast.ClassDef,))
                definitions = (
                    [
                        definition
                        for definition in owning.body
                        if isinstance(definition, ast.AsyncFunctionDef | ast.FunctionDef) and definition.name == name
                    ]
                    if isinstance(owning, ast.ClassDef)
                    else []
                )
            case _:
                return None
        match definitions:
            case [ast.AsyncFunctionDef() as called]:
                return called
            case _:
                return None

    def _is_visible(self, definition: ast.AST, owner: ast.AsyncFunctionDef) -> bool:
        scope = enclosing_scope(self._context.parents, definition, _SCOPES)
        seen: ast.AST | None = owner
        while seen is not None and seen is not scope:
            seen = enclosing_scope(self._context.parents, seen, _SCOPES)
        return seen is not None and not isinstance(scope, ast.ClassDef)


def _ancestors(node: ast.AST, owner: ast.AST, parents: Mapping[ast.AST, ast.AST]) -> Iterator[ast.AST]:
    child, parent = node, parents.get(node)
    while parent is not None and child is not owner:
        entered = not isinstance(child, ast.withitem)
        if entered and not (isinstance(parent, ast.Try | ast.TryStar) and child in parent.finalbody):
            yield parent
        child, parent = parent, parents.get(parent)


def _has_cleanup(node: ast.AST) -> bool:
    match node:
        case ast.Try(finalbody=cleanup) | ast.TryStar(finalbody=cleanup):
            return bool(cleanup)
        case ast.With(items=items) | ast.AsyncWith(items=items):
            return any(
                not isinstance(item.context_expr, ast.Call)
                or terminal_name(item.context_expr.func) not in _WITHOUT_CLEANUP
                for item in items
            )
        case _:
            return False


def _is_plain(function: ast.AsyncFunctionDef) -> bool:
    return all(terminal_name(decorator) in _PLAIN_DECORATORS for decorator in function.decorator_list)


def _yields(statements: Sequence[ast.stmt]) -> bool:
    pending: list[ast.AST] = list(statements)
    while pending:
        node = pending.pop()
        if isinstance(node, ast.Yield):
            return True
        if not isinstance(node, ast.AsyncFunctionDef | ast.FunctionDef | ast.Lambda | ast.ClassDef):
            pending.extend(children(node))
    return False


@dataclass(frozen=True, slots=True)
class _Uses:
    mentions: Mapping[str, int]
    assigned: Mapping[str, Sequence[ast.expr]]


def _uses(owner: ast.AsyncFunctionDef) -> _Uses:
    assigned: dict[str, list[ast.expr]] = {}
    for node in own_scope(owner):
        match node:
            case ast.Assign(targets=[ast.Name(id=name)], value=value):
                assigned.setdefault(name, []).append(value)
            case ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value):
                assigned.setdefault(name, []).append(value)
            case _:
                pass
    return _Uses(Counter(node.id for node in walk_ast(owner) if isinstance(node, ast.Name)), assigned)
