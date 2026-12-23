from __future__ import annotations

import ast
from collections.abc import Mapping, Sequence, Set as AbstractSet
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Self, final, override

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
from sarj_python_lint.rules._ast_index import children as child_nodes, walk as walk_ast
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_SPEECH_METHODS: Final = frozenset({"say", "generate_reply"})
_SESSION_NAMES: Final = frozenset({"session", "_session"})
_WAIT_METHODS: Final = frozenset({"wait_for_playout"})
_ACTION_VERBS: Final = frozenset(
    {
        "commit",
        "delete",
        "disconnect",
        "end",
        "hangup",
        "insert",
        "mark",
        "persist",
        "remove",
        "save",
        "shutdown",
        "store",
        "terminate",
        "transfer",
        "transition",
        "upsert",
    }
)
_MESSAGE = (
    "This waits for speech and never checks whether it was heard, then `{action}` acts as if it was. "
    "A failed or interrupted utterance completes the wait normally, and a failed say() leaves handle.exception() None. "
    "Before `{action}`, check that handle.exception() is None, handle.interrupted is False and handle.chat_items "
    "is not empty."
)
_BAD = """\
async def confirm(session) -> None:
    handle = session.say("Your transfer is ready")
    await handle
    mark_confirmed()
"""
_GOOD = """\
async def confirm(session) -> None:
    handle = session.say("Your transfer is ready")
    await handle
    if handle.exception() is not None or handle.interrupted or not handle.chat_items:
        return
    mark_confirmed()
"""
_EXCEPTION_ONLY = """\
async def confirm(session) -> None:
    handle = session.say("Your transfer is ready")
    await handle
    if handle.exception() is not None:
        return
    mark_confirmed()
"""
_RECORD_STORED = """\
async def read_quote(self, line: str, fee: float) -> None:
    await self.session.say(line)
    self.quote = Quote(fee=fee)
"""
_LAST_LINE = """\
async def ask_amount(self) -> None:
    await self.session.say("How much would you like to send?")
    self.asked = "amount"
"""


@final
class NoUninspectedSpeechHandleAwait(Rule):
    id = "no-uninspected-speech-handle-await"
    code = "SARJ651"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Inspect a speech handle before acting as if the speech was heard.",
        rationale=(
            "Awaiting a real-time session's speech handle returns when playback ends, including when it failed, "
            "was interrupted or never started. When the same function then saves, commits, marks or removes "
            "something, or ends or transfers the call, it acts on speech the caller may never have heard: an "
            "unheard offer is stored as spoken, or a farewell cut short by the caller still hangs up."
        ),
        remediation=(
            "Keep the handle, and after the await take the consequential step only when handle.exception() is "
            "None, handle.interrupted is False and handle.chat_items is not empty; otherwise take the failure path. A "
            "generate_reply handle carries a model failure in exception(), and a failed synthesis marks its last "
            "message in chat_items interrupted. LiveKit records a say() line in "
            "chat_items only once it played, and leaves exception() None when its synthesis failed. With "
            "add_to_chat_ctx=False chat_items is always empty, so keep the line in the chat context."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Applies to files that import livekit. Matches an awaited say or generate_reply call on a receiver "
                "named session or _session (realtime-model sessions return futures, not speech handles), or a local "
                "name assigned from one (plain, annotated or walrus) and then awaited, directly or through "
                "wait_for_playout, when the name is not read again later in the function or elsewhere in an "
                "enclosing loop. Any later read, such as an attribute, a call argument, a return or a read in a "
                "nested function, counts as inspection, including a helper that performs the checks. The exception() "
                "of a say handle is the one read that does not count, because it is None after a failed synthesis."
            ),
            (
                "Reports only when a statement that can run after the wait, before the function returns, raises, "
                "breaks or continues, either assigns an object built from arguments to one attribute or item, such as "
                "self.quote = Quote(fee=fee).model_dump() or Quote.model_validate(data), or is a call whose result is "
                "discarded and whose name starts with commit, delete, disconnect, end, hangup, insert, mark, persist, "
                "remove, save, shutdown, store, terminate, transfer, transition or upsert. Speech that ends the turn, "
                "or is followed only by other assignments, logging or more speech, is not reported. An async function "
                "in the same file whose speech is unreported stands in for that speech where it is awaited as a "
                "statement by name or through self or cls, so a farewell helper followed by its caller's hang-up is "
                "reported at the speech."
            ),
            (
                "Objects are recognized by a capitalized class name that is not all capitals. Empty constructors, "
                "objects held in a local name first and objects inside a condition or collection are not reported. "
                "Handles stored on self, passed to callbacks or returned are not followed, nor are actions inside "
                "called helpers, callers in other files or calls named by other verbs. Tests and generated files "
                "are excluded."
            ),
        ),
        examples={
            "speech-awaited-unchecked": RuleExample(
                title="The function continues without reading the failure",
                outcome=ExampleOutcome.MATCH,
                files={"jobs/speech.py": "import livekit\n\n" + _BAD},
                focus_path="jobs/speech.py",
                expected_count=1,
                public=True,
            ),
            "speech-awaited-checked": RuleExample(
                title="The function checks that the line played in full first",
                outcome=ExampleOutcome.NO_MATCH,
                files={"jobs/speech.py": "import livekit\n\n" + _GOOD},
                focus_path="jobs/speech.py",
                expected_count=0,
                public=True,
            ),
            "speech-awaited-exception-only": RuleExample(
                title="The exception of a say handle stays None when the speech failed",
                outcome=ExampleOutcome.MATCH,
                files={"jobs/speech.py": "import livekit\n\n" + _EXCEPTION_ONLY},
                focus_path="jobs/speech.py",
                expected_count=1,
            ),
            "speech-then-record-stored": RuleExample(
                title="A quote the caller may not have heard is stored for their yes",
                outcome=ExampleOutcome.MATCH,
                files={"jobs/speech.py": "import livekit\n\n" + _RECORD_STORED},
                focus_path="jobs/speech.py",
                expected_count=1,
            ),
            "speech-ends-turn": RuleExample(
                title="Only a hint is recorded after the last line of the turn",
                outcome=ExampleOutcome.NO_MATCH,
                files={"jobs/speech.py": "import livekit\n\n" + _LAST_LINE},
                focus_path="jobs/speech.py",
                expected_count=0,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.tree is None
            or not _imports_livekit(context)
            or context.generated
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        functions = list(context.nodes(ast.AsyncFunctionDef))
        return [
            Diagnostic(
                path=context.path,
                line=unheard.speech.lineno,
                col=unheard.speech.col_offset + 1,
                code=self.code,
                message=_MESSAGE.format(action=unheard.action),
                severity=Severity.ERROR,
            )
            for unheard in _unheard_speech(functions)
            if not context.suppressions.is_suppressed(unheard.speech.lineno, self.code)
        ]


def _imports_livekit(context: PythonFileContext) -> bool:
    if "livekit" not in context.symbol_source:
        return False
    return any(_is_livekit_import(node) for node in context.nodes(ast.Import, ast.ImportFrom))


def _is_livekit_import(node: ast.Import | ast.ImportFrom) -> bool:
    match node:
        case ast.Import(names=aliases):
            return any(_is_livekit_name(alias.name) for alias in aliases)
        case ast.ImportFrom(module=module, level=0) if module is not None:
            return _is_livekit_name(module)
        case _:
            return False


def _is_livekit_name(name: str) -> bool:
    return name == "livekit" or name.startswith("livekit.")


_LINE_WIDTH: Final = 1_000_000


def _position(line: int, column: int) -> int:
    return line * _LINE_WIDTH + column


@dataclass(frozen=True, slots=True)
class _Region:
    start: int
    end: int

    @classmethod
    def of(cls, node: ast.expr | ast.stmt) -> Self:
        return cls(
            _position(node.lineno, node.col_offset),
            _position(node.end_lineno or node.lineno, node.end_col_offset or 0),
        )

    def contains(self, point: int) -> bool:
        return self.start <= point <= self.end


@dataclass(frozen=True, slots=True)
class _Unheard:
    speech: ast.Await
    action: str


@dataclass(frozen=True, slots=True)
class _Wait:
    node: ast.Await
    origins: frozenset[ast.Await]


@dataclass(frozen=True, slots=True)
class _Path:
    statements: tuple[ast.stmt, ...]
    exits: bool


type _Speaking = dict[str, frozenset[ast.Await]]


def _unheard_speech(functions: Sequence[ast.AsyncFunctionDef]) -> list[_Unheard]:
    direct = {
        id(function): [_Wait(wait, frozenset({wait})) for wait in _uninspected_waits(function)]
        for function in functions
    }
    speaking: _Speaking = {}
    reported: dict[int, _Unheard] = {}
    while True:
        unheard = _propagate(functions, direct, speaking, reported)
        if unheard == speaking:
            return list(reported.values())
        speaking = unheard


def _propagate(
    functions: Sequence[ast.AsyncFunctionDef],
    direct: Mapping[int, list[_Wait]],
    speaking: _Speaking,
    reported: dict[int, _Unheard],
) -> _Speaking:
    unheard: _Speaking = {}
    for function in functions:
        for wait in [*direct[id(function)], *_speaking_calls(function, speaking)]:
            action = _following_action(function, wait.node)
            if action is None:
                unheard[function.name] = unheard.get(function.name, frozenset()) | wait.origins
                continue
            for origin in wait.origins:
                reported.setdefault(id(origin), _Unheard(origin, action))
    return unheard


def _speaking_calls(function: ast.AsyncFunctionDef, speaking: _Speaking) -> list[_Wait]:
    return [
        _Wait(node.value, speaking[name])
        for node in _own_nodes(function)
        if isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Await)
        and (name := _local_callee(node.value.value)) in speaking
    ]


def _local_callee(value: ast.expr) -> str | None:
    match value:
        case (
            ast.Call(func=ast.Name(id=name))
            | ast.Call(func=ast.Attribute(value=ast.Name(id="self" | "cls"), attr=name))
        ):
            return name
        case _:
            return None


def _following_action(function: ast.AsyncFunctionDef, wait: ast.Await) -> str | None:
    found = _following(function.body, _position(wait.lineno, wait.col_offset))
    statements = found.statements if found is not None else ()
    actions = [
        name
        for statement in statements
        for node in _own_nodes_of(statement)
        if (name := _action_name(node)) is not None
    ]
    return actions[0] if actions else None


def _following(body: Sequence[ast.stmt], point: int) -> _Path | None:
    for index, statement in enumerate(body):
        if not _Region.of(statement).contains(point):
            continue
        inner = next(
            (found for block in _blocks(statement) if (found := _following(block, point)) is not None),
            _Path((), exits=False),
        )
        if inner.exits:
            return inner
        rest = _until_exit(body[index + 1 :])
        return _Path((*inner.statements, *rest.statements), exits=rest.exits)
    return None


def _until_exit(statements: Sequence[ast.stmt]) -> _Path:
    for index, statement in enumerate(statements):
        match statement:
            case ast.Return() | ast.Raise() | ast.Break() | ast.Continue():
                return _Path(tuple(statements[: index + 1]), exits=True)
            case _:
                pass
    return _Path(tuple(statements), exits=False)


def _blocks(statement: ast.stmt) -> list[list[ast.stmt]]:
    match statement:
        case ast.Match(cases=cases):
            return [case.body for case in cases]
        case (
            ast.Try(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
            | ast.TryStar(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
        ):
            return [body, *(handler.body for handler in handlers), orelse, finalbody]
        case (
            ast.If(body=body, orelse=orelse)
            | ast.For(body=body, orelse=orelse)
            | ast.AsyncFor(body=body, orelse=orelse)
            | ast.While(body=body, orelse=orelse)
        ):
            return [body, orelse]
        case ast.With(body=body) | ast.AsyncWith(body=body):
            return [body]
        case _:
            return []


def _action_name(node: ast.AST) -> str | None:
    match node:
        case ast.Expr(value=value):
            name = _discarded_call_name(value)
            return name if name is not None and _is_action(name) else None
        case (
            ast.Assign(targets=[ast.Attribute() | ast.Subscript() as target], value=ast.Call() as value)
            | ast.AnnAssign(target=ast.Attribute() | ast.Subscript() as target, value=ast.Call() as value)
        ) if _builds_record(value):
            return f"{ast.unparse(target)} = ..."
        case _:
            return None


def _builds_record(call: ast.Call) -> bool:
    match call.func:
        case ast.Attribute(value=ast.Call() as inner):
            return _builds_record(inner)
        case ast.Attribute(value=ast.Name(id=owner), attr=name):
            return _has_arguments(call) and (_is_class_name(name) or _is_class_name(owner))
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return _has_arguments(call) and _is_class_name(name)
        case _:
            return False


def _has_arguments(call: ast.Call) -> bool:
    return bool(call.args or call.keywords)


def _is_class_name(name: str) -> bool:
    return name.lstrip("_")[:1].isupper() and not name.isupper()


def _discarded_call_name(value: ast.expr) -> str | None:
    match value:
        case ast.Await(value=ast.Call(func=ast.Name(id=name) | ast.Attribute(attr=name))):
            return name
        case ast.Call(func=ast.Name(id=name) | ast.Attribute(attr=name)):
            return name
        case _:
            return None


def _is_action(name: str) -> bool:
    return name.lstrip("_").split("_", 1)[0].lower() in _ACTION_VERBS


def _uninspected_waits(function: ast.AsyncFunctionDef) -> list[ast.Await]:
    nodes = _own_nodes(function)
    handles = _speech_handles(nodes, _SPEECH_METHODS)
    uninformative = _exception_reads(function, handles - _speech_handles(nodes, _SPEECH_METHODS - {"say"}))
    reads = [
        node
        for node in walk_ast(function)
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and id(node) not in uninformative
    ]
    loops = [_Region.of(node) for node in nodes if isinstance(node, ast.For | ast.AsyncFor | ast.While)]
    discarded = {id(node.value) for node in nodes if isinstance(node, ast.Expr)}
    return [
        node
        for node in nodes
        if isinstance(node, ast.Await)
        and (
            (id(node) in discarded and _awaited_speech_call(node.value)) or _unread_handle(reads, loops, handles, node)
        )
    ]


def _unread_handle(
    reads: Sequence[ast.Name], loops: Sequence[_Region], handles: AbstractSet[str], wait: ast.Await
) -> bool:
    name = _awaited_handle(wait.value)
    return name in handles and not _read_after(reads, loops, name, wait)


def _exception_reads(function: ast.AsyncFunctionDef, said: AbstractSet[str]) -> set[int]:
    return {
        id(node.value)
        for node in walk_ast(function)
        if isinstance(node, ast.Attribute)
        and node.attr == "exception"
        and isinstance(node.value, ast.Name)
        and node.value.id in said
    }


def _speech_handles(nodes: Sequence[ast.AST], methods: AbstractSet[str]) -> set[str]:
    handles: set[str] = set()
    for node in nodes:
        match node:
            case ast.Assign(targets=targets, value=value) if _is_speech_call(value, methods):
                handles.update(target.id for target in targets if isinstance(target, ast.Name))
            case ast.AnnAssign(target=ast.Name(id=name), value=ast.Call() as value) if _is_speech_call(value, methods):
                handles.add(name)
            case ast.NamedExpr(target=ast.Name(id=name), value=value) if _is_speech_call(value, methods):
                handles.add(name)
            case _:
                pass
    return handles


def _read_after(reads: Sequence[ast.Name], loops: Sequence[_Region], name: str | None, wait: ast.Await) -> bool:
    waiting = _Region.of(wait)
    around = [loop for loop in loops if loop.contains(waiting.start) and loop.contains(waiting.end)]
    return any(
        not waiting.contains(point) and (point > waiting.end or any(loop.contains(point) for loop in around))
        for point in (_position(read.lineno, read.col_offset) for read in reads if read.id == name)
    )


def _awaited_speech_call(value: ast.expr) -> bool:
    match value:
        case ast.Call(func=ast.Attribute(value=receiver, attr=method)) if method in _WAIT_METHODS:
            return _is_speech_call(receiver)
        case _:
            return _is_speech_call(value)


def _own_nodes(function: ast.AsyncFunctionDef) -> list[ast.AST]:
    return [node for statement in function.body for node in _own_nodes_of(statement)]


def _own_nodes_of(statement: ast.stmt) -> list[ast.AST]:
    found: list[ast.AST] = []
    pending: list[ast.AST] = [statement]
    while pending:
        node = pending.pop()
        found.append(node)
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda | ast.ClassDef):
            pending.extend(child_nodes(node))
    return found


def _is_speech_call(value: ast.expr, methods: AbstractSet[str] = _SPEECH_METHODS) -> bool:
    if not (isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute) and value.func.attr in methods):
        return False
    match value.func.value:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name in _SESSION_NAMES
        case _:
            return False


def _awaited_handle(value: ast.expr) -> str | None:
    match value:
        case ast.Name(id=name):
            return name
        case ast.NamedExpr(target=ast.Name(id=name)):
            return name
        case ast.Call(func=ast.Attribute(value=ast.Name(id=name), attr=method)) if method in _WAIT_METHODS:
            return name
        case _:
            return None
