import ast
from itertools import groupby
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
from sarj_python_lint.rules._ast_index import statement_blocks
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._runtime_names import RuntimeNames


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from sarj_python_lint._file_context import PythonFileContext


_YIELDS: Final = frozenset(
    {"asyncio.sleep", "anyio.sleep", "trio.sleep", "anyio.lowlevel.checkpoint", "trio.lowlevel.checkpoint"}
)
_MESSAGE: Final = (
    "This waits a guessed number of event-loop turns, so one more `await` in the code can break the test or hide a "
    "late event. Await the event, future or task that shows the work is done, under a timeout. In a fake, hold the "
    "answer on an event. To check that nothing happened, wait until the loop has no queued work."
)
_PATH: Final = "tests/test_mailer.py"
_TEST: Final = """\
import asyncio


async def test_cancelling_an_order_sends_a_message(mailer):
    mailer.cancel_order("A-1")
{wait}
    assert mailer.sent == ["A-1"]
"""


@final
class NoGuessedEventLoopTurns(Rule):
    id = "no-guessed-event-loop-turns"
    code = "SARJ851"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Don't wait a guessed number of event-loop turns in a test.",
        rationale=(
            "How many turns a task needs is a detail of the code under test. One more `await` there breaks a test that "
            "counted them. A test that checks that nothing happened keeps passing, although the unwanted event now "
            "comes one turn after the check."
        ),
        remediation=(
            "Await the event, future or task that shows the work is done, under a timeout such as `asyncio.timeout`. "
            "In a fake, hold the answer on an `asyncio.Event` that the test sets. To check that nothing happened, use "
            "one shared helper that yields until the ready queue of asyncio's standard loop is empty and raises at a "
            "cap; uvloop doesn't expose that queue. With trio, use `trio.testing.wait_all_tasks_blocked()`. "
            "`anyio.wait_all_tasks_blocked()` is not an equal replacement on asyncio: it looks only at tasks, ignores "
            "queued callbacks and can return too early. Swapping the loop for a short sleep is the same guess."
        ),
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "A yield is `sleep(0)` from asyncio, anyio or trio, or `lowlevel.checkpoint()` from anyio or trio. "
                "Reports two or more yields in a row, except directly inside a `while`, and `for ... in range(count)` "
                "that does nothing but yield at least twice. Only tests, conftest.py and test support code are checked."
            ),
            (
                "The count must be an integer or a name assigned once in the module to an integer. Other counts are "
                "silent, such as arithmetic, a class attribute, a parameter, `pytest.mark.parametrize`, Hypothesis or "
                "an imported name. So are `range` with a start or step, other iterables, a `while` with a counter and "
                "a comprehension."
            ),
            (
                "A single yield is silent, also in a loop that does anything else, such as sending data, checking a "
                "condition or cancelling again. A helper that takes one turn and is called several times in a row is "
                "not seen, and neither is a loop of very short sleeps such as `sleep(0.001)`."
            ),
            (
                "Can't tell a guessed wait from a coroutine that takes several turns because it is itself the thing "
                "under test, and doesn't see that a test replaced `sleep` with monkeypatch. Suppress such a finding "
                "and give the reason."
            ),
        ),
        examples={
            "counted-turns": RuleExample(
                title="The test guesses that five turns are enough",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _TEST.format(wait="    for _ in range(5):\n        await asyncio.sleep(0)")},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "awaited-event": RuleExample(
                title="The test awaits the event that shows the message was sent",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    _PATH: _TEST.format(
                        wait="    async with asyncio.timeout(5):\n        await mailer.message_sent.wait()"
                    )
                },
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        if (
            not ("sleep" in context.symbol_source or "checkpoint" in context.symbol_source)
            or not (is_test_path(path) or is_test_support_path(path))
            or context.generated
            or context.tree is None
            or not (candidates := _yield_candidates(context))
        ):
            return []
        guesses = sorted(_Turns(context, candidates).guesses(), key=lambda node: (node.lineno, node.col_offset))
        return [
            Diagnostic(path, node.lineno, node.col_offset + 1, self.code, _MESSAGE, severity=Severity.WARNING)
            for node in guesses
        ]


def _yield_candidates(context: PythonFileContext) -> dict[ast.Await, ast.expr]:
    candidates: dict[ast.Await, ast.expr] = {}
    has_checkpoint = "checkpoint" in context.symbol_source
    for node in context.nodes(ast.Await):
        match node.value:
            case (
                ast.Call(func=function, args=[ast.Constant(value=0), *_])
                | ast.Call(
                    func=function,
                    keywords=[ast.keyword(arg="delay" | "seconds", value=ast.Constant(value=0)), *_],
                )
            ):
                candidates[node] = function
            case ast.Call(func=function, args=[], keywords=[]) if has_checkpoint:
                candidates[node] = function
            case _:
                pass
    return candidates


@final
class _Turns:
    def __init__(self, context: PythonFileContext, candidates: Mapping[ast.Await, ast.expr]) -> None:
        self._context = context
        self._names = RuntimeNames(context)
        self._yields = frozenset(
            node for node, function in candidates.items() if self._names.qualified(function) in _YIELDS
        )

    def guesses(self) -> Iterator[ast.stmt]:
        loops = frozenset(loop for loop in self._context.nodes(ast.For) if self._repeats_only_yields(loop))
        yield from loops
        for function in self._context.nodes(ast.AsyncFunctionDef):
            for block in statement_blocks(function.body):
                for yields, statements in groupby(block, key=self._is_yield_statement):
                    first, *others = statements
                    owner = self._context.parents[first]
                    if yields and others and owner not in loops and not isinstance(owner, ast.While):
                        yield first

    def _is_yield_statement(self, statement: ast.stmt) -> bool:
        return isinstance(statement, ast.Expr) and statement.value in self._yields

    def _repeats_only_yields(self, loop: ast.For) -> bool:
        match loop.iter:
            case ast.Call(func=function, args=[count], keywords=[]) if all(map(self._is_yield_statement, loop.body)):
                return self._names.qualified(function) == "builtins.range" and self._is_at_least_two(count)
            case _:
                return False

    def _is_at_least_two(self, count: ast.expr) -> bool:
        if isinstance(count, ast.Name) and len(self._names.declarations(count)) == 1:
            count = self._names.assigned_value(count) or count
        match count:
            case ast.Constant(value=int() as number):
                return number > 1
            case _:
                return False
