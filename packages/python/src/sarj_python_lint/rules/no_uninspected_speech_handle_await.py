from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Final, Self, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_SPEECH_METHODS: Final = frozenset({"say", "generate_reply"})
_SESSION_NAMES: Final = frozenset({"session", "_session"})
_WAIT_METHODS: Final = frozenset({"wait_for_playout"})
_MESSAGE = (
    "This waits for a speech handle and never looks at it again. "
    "A failed or interrupted utterance completes the wait normally, so the code carries on as if the caller heard it. "
    "After the wait, check handle.exception() is None and that speech actually started before continuing."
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
    if handle.exception() is not None or handle.interrupted:
        return
    mark_confirmed()
"""


@final
class NoUninspectedSpeechHandleAwait(Rule):
    id = "no-uninspected-speech-handle-await"
    code = "SARJ651"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Inspect a speech handle after awaiting it.",
        rationale=(
            "Awaiting a real-time session's speech handle returns when playback ends, including when it failed "
            "or never started. Code that continues straight after the await records success for speech the "
            "caller never heard."
        ),
        remediation=(
            "Keep the handle, and after the await continue only when handle.exception() is None and the speech "
            "started; otherwise take the failure path."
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
                "nested function, counts as inspection, including a helper that performs the checks."
            ),
            "Handles stored on self, passed to callbacks or returned are not followed. Tests and generated files are excluded.",
        ),
        examples=(
            RuleExample(
                example_id="speech-awaited-unchecked",
                title="The function continues without reading the failure",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("jobs/speech.py", "import livekit\n\n" + _BAD),),
                focus_path=PurePosixPath("jobs/speech.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="speech-awaited-checked",
                title="The function checks the exception first",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python("jobs/speech.py", "import livekit\n\n" + _GOOD),),
                focus_path=PurePosixPath("jobs/speech.py"),
                expected_count=0,
                public=True,
            ),
        ),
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
        return [
            Diagnostic(
                path=context.path,
                line=waiting.lineno,
                col=waiting.col_offset + 1,
                code=self.code,
                message=_MESSAGE,
                severity=Severity.WARNING,
            )
            for function in context.nodes(ast.AsyncFunctionDef)
            for waiting in _uninspected_waits(function)
            if not context.suppressions.is_suppressed(waiting.lineno, self.code)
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


@dataclass(frozen=True)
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


def _uninspected_waits(function: ast.AsyncFunctionDef) -> list[ast.Await]:
    nodes = _own_nodes(function)
    handles = _speech_handles(nodes)
    reads = [node for node in ast.walk(function) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)]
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


def _unread_handle(reads: list[ast.Name], loops: list[_Region], handles: set[str], wait: ast.Await) -> bool:
    name = _awaited_handle(wait.value)
    return name in handles and not _read_after(reads, loops, name, wait)


def _speech_handles(nodes: list[ast.AST]) -> set[str]:
    handles: set[str] = set()
    for node in nodes:
        match node:
            case ast.Assign(targets=targets, value=value) if _is_speech_call(value):
                handles.update(target.id for target in targets if isinstance(target, ast.Name))
            case ast.AnnAssign(target=ast.Name(id=name), value=ast.Call() as value) if _is_speech_call(value):
                handles.add(name)
            case ast.NamedExpr(target=ast.Name(id=name), value=value) if _is_speech_call(value):
                handles.add(name)
            case _:
                pass
    return handles


def _read_after(reads: list[ast.Name], loops: list[_Region], name: str | None, wait: ast.Await) -> bool:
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
    found: list[ast.AST] = []
    pending: list[ast.AST] = list(function.body)
    while pending:
        node = pending.pop()
        found.append(node)
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda | ast.ClassDef):
            pending.extend(ast.iter_child_nodes(node))
    return found


def _is_speech_call(value: ast.expr) -> bool:
    if not (
        isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute) and value.func.attr in _SPEECH_METHODS
    ):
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
