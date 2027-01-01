import ast
import asyncio
from pathlib import Path

import pytest

from sarj_python_lint.rules.no_gathered_cancellation_as_success import NoGatheredCancellationAsSuccess


_GATHER = "await asyncio.gather(*(refresh(item) for item in items), return_exceptions=True)"


def _inside(*statements: str, imports: str = "import asyncio") -> str:
    body = "\n".join(f"    {line}" for statement in statements for line in statement.splitlines())
    return f"{imports}\n\n\nasync def sweep(items):\n{body}\n"


def _loop(*handling: str, head: str = "for result in results:") -> str:
    return _inside(f"results = {_GATHER}", head, *(f"    {line}" for line in handling))


_LOGGED = ("if isinstance(result, Exception):", "    log(result)")
_MATCHED = ("match result:", "    case Exception():", "        log(result)")
_ONE = "[outcome] = await asyncio.gather(refresh(items), return_exceptions=True)"

_REPORTED = {
    "loop": _loop(*_LOGGED),
    "zip": _loop(*_LOGGED, head="for item, result in zip(items, results, strict=True):"),
    "enumerate": _loop(*_LOGGED, head="for index, result in enumerate(results):"),
    "enumerate-zip": _loop(*_LOGGED, head="for index, (item, result) in enumerate(zip(items, results)):"),
    "direct-loop": _inside(f"for result in {_GATHER}:", *(f"    {line}" for line in _LOGGED)),
    "annotated": _loop(*_LOGGED).replace("results =", "results: list[object] ="),
    "tuple-of-classes": _loop("if isinstance(result, (ValueError, Exception)):", "    log(result)"),
    "negated": _loop("if not isinstance(result, Exception):", "    done(result)"),
    "match": _loop(*_MATCHED),
    "match-with-quiet-wildcard": _loop(*_MATCHED, "    case _:", "        done(result)"),
    "match-after-raised-known-failure": _loop(
        "match result:", "    case KeyError():", "        raise result", *_MATCHED[1:]
    ),
    "raised-only-when-ordinary": _loop("if isinstance(result, Exception):", "    raise result"),
    "comprehension": _inside(
        f"results = {_GATHER}", "return [item for item in results if not isinstance(item, Exception)]"
    ),
    "count": _inside(f"return sum(isinstance(item, Exception) for item in {_GATHER})"),
    "one-unpacked": _inside(_ONE, "if isinstance(outcome, Exception):", "    log(outcome)"),
    "one-indexed": _inside(
        "outcome = (await asyncio.gather(refresh(items), return_exceptions=True))[0]",
        "if isinstance(outcome, Exception):",
        "    log(outcome)",
    ),
    "two-unpacked": _inside(
        "first, second = await asyncio.gather(refresh(1), refresh(2), return_exceptions=True)",
        "if isinstance(second, Exception):",
        "    log(second)",
    ),
    "inline-task": _inside(
        _ONE.replace("refresh(items)", "asyncio.create_task(refresh(items))"),
        "if isinstance(outcome, Exception):",
        "    log(outcome)",
    ),
    "fallback-rebinds-afterwards": _inside(
        "user, plan = await asyncio.gather(load(1), load(2), return_exceptions=True)",
        "if isinstance(user, Exception):",
        "    user = None",
        "return user, plan",
    ),
    "unrelated-conditional-raise": _loop(*_LOGGED, "else:", "    if expired():", "        raise LookupError"),
    "known-failure-raised-first": _loop("if isinstance(result, KeyError):", "    raise result", *_LOGGED),
    "negated-with-raised-failure": _loop(
        "if not isinstance(result, Exception):", "    done(result)", "else:", "    raise result"
    ),
    "another-gather-is-complete": _inside(
        _ONE,
        "if isinstance(outcome, Exception):",
        "    log(outcome)",
        f"results = {_GATHER}",
        "return sum(isinstance(result, BaseException) for result in results)",
    ),
    "renamed-import": _inside(
        f"results = {_GATHER.replace('asyncio.gather', 'gather')}",
        "for result in results:",
        *(f"    {line}" for line in _LOGGED),
        imports="from asyncio import gather",
    ),
}

_SILENT = {
    "base-exception": _loop("if isinstance(result, BaseException):", "    log(result)"),
    "cancelled-in-classes": _loop("if isinstance(result, Exception | asyncio.CancelledError):", "    log(result)"),
    "cancelled-first": _loop("if isinstance(result, asyncio.CancelledError):", "    continue", *_LOGGED),
    "base-exception-afterwards": _loop(*_LOGGED, "elif isinstance(result, BaseException):", "    raise result"),
    "checked-in-another-loop": _inside(
        f"results = {_GATHER}",
        "if any(isinstance(result, asyncio.CancelledError) for result in results):",
        "    raise asyncio.CancelledError",
        "for result in results:",
        *(f"    {line}" for line in _LOGGED),
    ),
    "raised-when-not-none": _loop(*_LOGGED, "elif result is not None:", "    raise result"),
    "raised-after-return": _inside(
        _ONE, "if isinstance(outcome, Exception):", "    return", "if outcome is not None:", "    raise outcome"
    ),
    "match-base-exception": _loop(*_MATCHED, "    case BaseException():", "        raise result"),
    "match-wildcard-raises": _loop(*_MATCHED, "    case _:", "        raise result"),
    "match-capture-raises": _loop(*_MATCHED, "    case other:", "        raise other"),
    "match-never": _loop(*_MATCHED, "    case _:", "        assert_never(result)"),
    "success-class-first": _loop(
        "if isinstance(result, Account):", "    done(result)", "elif isinstance(result, Exception):", "    log(result)"
    ),
    "match-success-class": _loop("match result:", "    case Account():", "        done(result)", *_MATCHED[1:]),
    "not-the-success-class": _loop(
        "if isinstance(result, Exception) or not isinstance(result, Account):", "    log(result)"
    ),
    "wrapped-raise-afterwards": _loop(
        *_LOGGED, "    continue", "if result is not None:", "    raise RuntimeError('stopped') from result"
    ),
    "nested-pattern": _loop("match result:", "    case Outcome(error=Exception()):", "        log(result)"),
    "renamed-cancelled-error": _loop("if isinstance(result, Cancelled):", "    raise result", *_LOGGED).replace(
        "import asyncio", "import asyncio\nfrom asyncio import CancelledError as Cancelled"
    ),
    "rebound-item": _loop("result = restore(result)", *_LOGGED),
    "looked-up-tasks": _loop(*_LOGGED).replace("refresh(item) for", "running.pop(item) for"),
    "guarded-case": _loop("match result:", "    case Exception() if result.args:", "        log(result)"),
    "specific-failure": _loop("if isinstance(result, ValueError):", "    log(result)"),
    "expected-success": _loop("if isinstance(result, Account):", "    done(result)"),
    "named-tasks": _loop(*_LOGGED).replace("*(refresh(item) for item in items)", "*items"),
    "one-named-task": _inside(
        "items.cancel()",
        _ONE.replace("refresh(items)", "items"),
        "if isinstance(outcome, Exception):",
        "    log(outcome)",
    ),
    "shielded-named-task": _inside(
        _ONE.replace("refresh(items)", "asyncio.shield(items)"),
        "if isinstance(outcome, Exception):",
        "    log(outcome)",
    ),
    "failures-propagate": _loop(*_LOGGED).replace(", return_exceptions=True", ""),
    "other-gather": _loop(*_LOGGED).replace("import asyncio", "from toolkit import asyncio"),
    "rebound-result": _inside(
        _ONE, "outcome = restore(outcome)", "if isinstance(outcome, Exception):", "    log(outcome)"
    ),
    "other-value": _inside(f"results = {_GATHER}", "for result in items:", *(f"    {line}" for line in _LOGGED)),
    "own-exception-name": _loop(*_LOGGED).replace("import asyncio", "import asyncio\nfrom toolkit import Exception"),
}


@pytest.mark.parametrize("source", [pytest.param(source, id=name) for name, source in _REPORTED.items()])
def test_reports_a_check_that_misses_cancellation(source: str) -> None:
    ast.parse(source)
    [finding] = NoGatheredCancellationAsSuccess().check(Path("app/sweep.py"), source)
    assert "Exception" in source.splitlines()[finding.line - 1]
    assert "passes this check unnoticed" in finding.message


@pytest.mark.parametrize("source", [pytest.param(source, id=name) for name, source in _SILENT.items()])
def test_leaves_complete_checks_alone(source: str) -> None:
    ast.parse(source)
    assert NoGatheredCancellationAsSuccess().check(Path("app/sweep.py"), source) == []


def test_skips_tests() -> None:
    assert NoGatheredCancellationAsSuccess().check(Path("tests/test_sweep.py"), _REPORTED["loop"]) == []


def test_gather_returns_a_cancelled_child_as_a_value_that_is_not_an_exception() -> None:
    async def outcome_of_a_child_whose_shared_future_was_cancelled() -> object:
        shared: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        shared.cancel()

        async def refresh() -> None:
            await shared

        [outcome] = await asyncio.gather(refresh(), return_exceptions=True)
        return outcome

    outcome = asyncio.run(outcome_of_a_child_whose_shared_future_was_cancelled())
    assert isinstance(outcome, asyncio.CancelledError)
    assert not isinstance(outcome, Exception)
