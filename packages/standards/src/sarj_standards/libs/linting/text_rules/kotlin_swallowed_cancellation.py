from bisect import bisect_left
from collections import Counter
import re
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, NamedTuple, final, override

from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path


_CODE: Final = "SARJ379"
_EXAMPLE_PATH: Final = "src/main/kotlin/SessionRepository.kt"
_NOT_CODE: Final = re.compile(
    r'"""[\s\S]*?(?:"""|\Z)|//[^\n]*|/\*[\s\S]*?(?:\*/|\Z)|"(?:\\.|[^"\\\n])*+"?|\'(?:\\[^\n][^\'\n]*|[^\'\\\n])\''
)
_NOT_NEWLINE: Final = re.compile(r"[^\n]")
_TRY: Final = re.compile(r"\btry\s*\{")
_CATCH: Final = re.compile(r"\s*catch\s*\(\s*(?:@\w+(?:\([^)]*\))?\s++)?\w+\s*:\s*(?P<type>[\w.]+)\s*\)\s*\{")
_RECEIVES: Final = frozenset(
    {"CancellationException", "Exception", "IllegalStateException", "RuntimeException", "Throwable"}
)
_LETS_CANCELLATION_PASS: Final = re.compile(
    r"\bthrow\b|\bisActive\b|[Cc]ancel|[Rr]ethrow|\bensureActive\b"
    r"|\b(?:completeExceptionally|resumeWithException|close)\s*\(\s*\w"
)
_ENSURES_ACTIVE: Final = re.compile(r"\bensureActive\s*\(")
_OWNER_NAME: Final = re.compile(r"(\w++)\s*+(?:<[^<>{}()]*>\s*+)?$")
_NAMED_ARGUMENT: Final = re.compile(r"\b\w+\s*=\s*$")
_SUSPEND_FUNCTION: Final = re.compile(
    r"\bsuspend\s+(?:\w+\s+){0,4}?fun\s+(?:<[^{}()\n]{0,200}?>\s*)?(?:[\w.<>?]+\.)?(\w+)\s*\("
)
_FUNCTION: Final = re.compile(r"\bfun\s+(?:<[^{}()\n]{0,200}?>\s*)?(?:[\w.<>?]+\.)?(\w+)\s*\(")
_NEVER_CANCELLED: Final = re.compile(r"\bwithContext\s*\([^(){}]*\bNonCancellable\b")
_COROUTINES_IMPORT: Final = re.compile(r"^import\s+kotlinx\.coroutines\.(\S+)", re.MULTILINE)
_BLOCKING_AWAIT: Final = re.compile(r"\b(?:CountDownLatch|CyclicBarrier|Condition|Phaser)\b")
_IMPORTED_CALLS: Final = (
    "awaitAll",
    "awaitCancellation",
    "coroutineScope",
    "delay",
    "joinAll",
    "supervisorScope",
    "suspendCancellableCoroutine",
    "withContext",
    "withTimeout",
    "withTimeoutOrNull",
)
_FLOW_CALL: Final = re.compile(r"\bemit(?:All)?\s*\(|\.\s*collect(?:Indexed|Latest)?\s*(?:\{|\((?!\s*Collectors\b))")
_TEST_FOLDER: Final = re.compile(r"\w*Test|test(?:[A-Z]\w*)?")
_BARE_CALL: Final = re.compile(r"(?<![\w.])(\w+)\s*\(")
_EMIT: Final = re.compile(r"(?<![\w.])emit(?:All)?\s*\(")
_AWAIT: Final = re.compile(r"\.\s*await(?:All)?\s*\(\s*\)")
_RUNS_IN_PLACE: Final = frozenset(
    {
        "also",
        "apply",
        "catch",
        "collect",
        "collectIndexed",
        "collectLatest",
        "coroutineScope",
        "do",
        "else",
        "finally",
        "fold",
        "for",
        "forEach",
        "forEachIndexed",
        "getOrElse",
        "if",
        "let",
        "onFailure",
        "onSuccess",
        "repeat",
        "run",
        "supervisorScope",
        "try",
        "use",
        "when",
        "while",
        "with",
        "withContext",
        "withLock",
        "withPermit",
        "withTimeout",
        "withTimeoutOrNull",
    }
)
_PAIRS: Final[Mapping[str, str]] = MappingProxyType({")": "(", "}": "{"})


def _example(body: str) -> str:
    return (
        "import kotlinx.coroutines.flow.Flow\n"
        "import kotlinx.coroutines.flow.catch\n"
        "import kotlinx.coroutines.flow.flow\n\n"
        "class SessionRepository(private val source: SessionSource) {\n"
        f"    fun delete(id: String): Flow<Result<Unit>> = flow {{\n{body}\n"
        "}\n"
    )


class _Owner(NamedTuple):
    name: str
    arguments: str = ""


class _Block(NamedTuple):
    start: int
    end: int
    owner: _Owner
    parent: int


class _Handler(NamedTuple):
    caught: str
    position: int
    body: str


class _Chain(NamedTuple):
    handlers: tuple[_Handler, ...]
    end: int


class _Try(NamedTuple):
    body: _Block
    handler: _Handler
    emits_again: bool


@final
class KotlinSwallowedCancellation(Rule):
    id = "kotlin-swallowed-cancellation"
    documentation = RuleMeta(
        code=_CODE,
        default_level=DefaultLevel.WARNING,
        summary="Let coroutine cancellation pass a broad catch around a suspending Kotlin call.",
        rationale=(
            "Kotlin stops a coroutine by throwing CancellationException from the suspending call it waits in, and "
            "`catch (e: Exception)` catches that too. Work the user has left goes on and is shown or logged as a "
            "failure. In a flow it also catches the signal with which `first()` stops, and errors of the collector. "
            "A handler that emits then fails with `Flow exception transparency is violated`."
        ),
        remediation=(
            "In a flow, drop the try and put the `catch` operator after the builder. It sees only errors from before "
            "it and never the cancellation of its own coroutine. Elsewhere call "
            "`currentCoroutineContext().ensureActive()` first in the handler. It throws only when this coroutine was "
            "cancelled, so a timeout inside the try, or awaited work that someone else cancelled, still counts as a "
            "failure. An earlier `catch (e: CancellationException) { throw e }` is accepted too."
        ),
        category=RuleCategory.CORRECTNESS,
        languages=frozenset({Language.KOTLIN}),
        file_patterns=("**/*.kt",),
        limitations=(
            (
                "Types are not resolved. A call counts as suspending when it is emit or collect of a flow, a function "
                "of kotlinx.coroutines such as delay or withContext, await, or a suspend function of the same file "
                "called without a receiver. A try that only calls suspend functions of other files is not reported."
            ),
            (
                "A call inside a lambda counts only when the lambda is known to run in place, so launch and async "
                "blocks inside the try abstain. So does work inside withContext(NonCancellable)."
            ),
            (
                "A handler that throws, mentions cancellation, checks isActive or ensureActive, or closes something "
                "with the error is accepted, and so is an ensureActive call later in the same block. A helper that "
                "throws is seen only when it is in the same file. Test sources, empty handlers and runCatching are not "
                "checked; detekt's SuspendFunSwallowedCancellation reports runCatching."
            ),
            (
                "The source is read as text. A nested block comment or a brace in a nested string can end the check of "
                "a file without a finding, and a commented-out call in a nested comment can be reported."
            ),
        ),
        references=(
            "https://kotlinlang.org/docs/cancellation-and-timeouts.html",
            "https://kotlinlang.org/docs/flow.html#exception-transparency",
        ),
        examples={
            "broad-catch-in-a-flow": RuleExample(
                title="The handler also receives the signal that ends the flow",
                outcome=ExpectedOutcome.MATCH,
                files={
                    _EXAMPLE_PATH: _example(
                        "        try {\n"
                        "            source.delete(id).collect { emit(it) }\n"
                        "        } catch (e: Exception) {\n"
                        "            emit(Result.failure(e))\n"
                        "        }\n"
                        "    }"
                    )
                },
                focus_path=_EXAMPLE_PATH,
                expected_count=1,
                public=True,
            ),
            "catch-operator": RuleExample(
                title="The catch operator sees only errors of the source",
                outcome=ExpectedOutcome.NO_MATCH,
                files={
                    _EXAMPLE_PATH: _example(
                        "        source.delete(id).collect { emit(it) }\n    }.catch { emit(Result.failure(it)) }"
                    )
                },
                focus_path=_EXAMPLE_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if path.suffix != ".kt" or "catch" not in source or _is_test(path):
            return []
        code = _NOT_CODE.sub(lambda match: _NOT_NEWLINE.sub(" ", match.group()), source)
        calls = tuple(call for call in _suspending_calls(code) if not _NEVER_CANCELLED.match(code, call))
        if not calls:
            return []
        blocks = _blocks(code)
        attempts = {attempt.body.start: attempt for attempt in _swallowing_tries(code, blocks)}
        starts = sorted(blocks)
        receivers = {_receiver(_around(call, blocks, starts), attempts) for call in calls}
        return [
            Finding(path, source.count("\n", 0, item.handler.position) + 1, _CODE, _message(item))
            for item in sorted((attempts[start] for start in receivers if start is not None), key=_position)
        ]


def _position(item: _Try) -> int:
    return item.handler.position


def _message(attempt: _Try) -> str:
    consequence = (
        "and then emits, which fails when the collector has stopped; use the `catch` operator of the flow"
        if attempt.emits_again
        else "so cancelled work goes on as if it had failed; call `currentCoroutineContext().ensureActive()` first"
    )
    return (
        f"`catch ({attempt.handler.caught})` also catches the CancellationException of a suspending call in this try, "
        f"{consequence}"
    )


def _is_test(path: Path) -> bool:
    return any(_TEST_FOLDER.fullmatch(folder) for folder in path.parent.parts)


def _suspending_calls(code: str) -> Iterator[int]:
    imports: frozenset[str] = frozenset(_COROUTINES_IMPORT.findall(code))
    names = [name for name in _IMPORTED_CALLS if name in imports or "*" in imports]
    functions: Counter[str] = Counter(_FUNCTION.findall(code))
    suspending: Counter[str] = Counter(_SUSPEND_FUNCTION.findall(code))
    names.extend(name for name, count in suspending.items() if functions[name] == count)
    if names:
        bare = re.compile(rf"(?<![\w.])(?<!fun )(?:{'|'.join(map(re.escape, names))})\s*(?:<[^<>()]*>\s*)?[({{]")
        yield from (match.start() for match in bare.finditer(code))
    if any(name.startswith("flow.") for name in imports) and not functions.keys() & {"collect", "emit"}:
        yield from (match.start() for match in _FLOW_CALL.finditer(code))
    if imports and not _BLOCKING_AWAIT.search(code):
        yield from (match.start() for match in _AWAIT.finditer(code))


def _blocks(code: str) -> Mapping[int, _Block]:
    opened: list[int] = []
    braces: list[int] = []
    blocks: dict[int, _Block] = {}
    for match in re.finditer(r"[(){}]", code):
        symbol, position = match.group(), match.start()
        if symbol in "({":
            opened.append(position)
            if symbol == "{":
                braces.append(position)
        elif opened and code[opened[-1]] == _PAIRS[symbol]:
            start = opened.pop()
            if symbol == "}":
                braces.pop()
                blocks[start] = _Block(start, position, _owner(code, start, opened), braces[-1] if braces else -1)
        else:
            return {}
    return blocks


def _owner(code: str, brace: int, opened: Sequence[int]) -> _Owner:
    before = code[max(0, brace - 400) : brace].rstrip()
    if before.endswith("->"):
        return _Owner("when")
    call = before
    if before.endswith(")"):
        call = before[: _opening_parenthesis(before)]
    elif (before.endswith(("(", ",")) or _NAMED_ARGUMENT.search(before)) and opened and code[opened[-1]] == "(":
        call = code[max(0, opened[-1] - 200) : opened[-1]]
    name = _OWNER_NAME.search(call)
    arguments = before[len(call) :]
    return _Owner("" if name is None or (name.group(1) == "catch" and not arguments) else name.group(1), arguments)


def _opening_parenthesis(text: str) -> int:
    depth = 0
    for position in range(len(text) - 1, -1, -1):
        depth += {")": 1, "(": -1}.get(text[position], 0)
        if depth == 0:
            return position
    return 0


def _swallowing_tries(code: str, blocks: Mapping[int, _Block]) -> Iterator[_Try]:
    throwing = _throwing_functions(code, blocks)
    for match in _TRY.finditer(code):
        if (body := blocks.get(match.end() - 1)) is None:
            continue
        chain = _chain(code, body, blocks)
        outer = blocks.get(body.parent)
        rest = code[chain.end : outer.end if outer else len(code)]
        handler = next((item for item in chain.handlers if item.caught.rpartition(".")[2] in _RECEIVES), None)
        if handler is not None and _swallows(handler, throwing) and not _ENSURES_ACTIVE.search(rest):
            in_flow = outer is not None and outer.owner.name == "flow"
            yield _Try(body, handler, in_flow and _EMIT.search(handler.body) is not None)


def _throwing_functions(code: str, blocks: Mapping[int, _Block]) -> frozenset[str]:
    return frozenset(
        block.owner.name
        for block in blocks.values()
        if block.owner.name not in _RUNS_IN_PLACE and _LETS_CANCELLATION_PASS.search(code, block.start, block.end)
    )


def _swallows(handler: _Handler, throwing: frozenset[str]) -> bool:
    return (
        not handler.caught.endswith("CancellationException")
        and bool(handler.body.strip("{} \n"))
        and not _LETS_CANCELLATION_PASS.search(handler.body)
        and throwing.isdisjoint(_BARE_CALL.findall(handler.body))
    )


def _chain(code: str, body: _Block, blocks: Mapping[int, _Block]) -> _Chain:
    handlers: list[_Handler] = []
    end = body.end + 1
    while (match := _CATCH.match(code, end)) and (block := blocks.get(match.end() - 1)):
        handlers.append(_Handler(match.group("type"), match.start("type"), code[block.start : block.end]))
        end = block.end + 1
    return _Chain(tuple(handlers), end)


def _around(position: int, blocks: Mapping[int, _Block], starts: Sequence[int]) -> tuple[_Block, ...]:
    around: list[_Block] = []
    index = bisect_left(starts, position) - 1
    start = starts[index] if index >= 0 else -1
    while (block := blocks.get(start)) is not None:
        if position < block.end:
            around.append(block)
        start = block.parent
    return tuple(around)


def _receiver(around: Sequence[_Block], attempts: Mapping[int, _Try]) -> int | None:
    if any("NonCancellable" in block.owner.arguments for block in around):
        return None
    for block in around:
        if block.start in attempts:
            return block.start
        if block.owner.name not in _RUNS_IN_PLACE:
            return None
    return None
