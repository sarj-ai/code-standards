from pathlib import Path
from textwrap import dedent, indent

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_swallowed_asyncio_cancellation import NoSwallowedAsyncioCancellation


def _source(handler: str, caught: str = "asyncio.CancelledError", imports: str = "import asyncio") -> str:
    return f"{imports}\n\nasync def worker():\n    try:\n        await operation()\n    except {caught}:\n{indent(handler, '        ')}\n"


CASES = (
    EvaluationCase("returns-none", Language.PYTHON, _source("return None"), ExpectedOutcome.MATCH),
    EvaluationCase("falls-through", Language.PYTHON, _source("pass"), ExpectedOutcome.MATCH),
    EvaluationCase(
        "logs-and-returns", Language.PYTHON, _source("logger.info('cancelled')\nreturn False"), ExpectedOutcome.MATCH
    ),
    EvaluationCase(
        "logs-and-falls-through", Language.PYTHON, _source("logger.info('cancelled')"), ExpectedOutcome.MATCH
    ),
    EvaluationCase("cleans-and-returns", Language.PYTHON, _source("await cleanup()\nreturn []"), ExpectedOutcome.MATCH),
    EvaluationCase(
        "module-alias",
        Language.PYTHON,
        _source("pass", "aio.CancelledError", "import asyncio as aio"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "symbol-alias",
        Language.PYTHON,
        _source("pass", "Cancelled", "from asyncio import CancelledError as Cancelled"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "tuple-catch", Language.PYTHON, _source("pass", "(TimeoutError, asyncio.CancelledError)"), ExpectedOutcome.MATCH
    ),
    EvaluationCase("reraises", Language.PYTHON, _source("raise")),
    EvaluationCase("cleanup-reraises", Language.PYTHON, _source("await cleanup()\nraise")),
    EvaluationCase("translates-exception", Language.PYTHON, _source("raise Shutdown()")),
    EvaluationCase(
        "guarded-reraise", Language.PYTHON, _source("if asyncio.current_task().cancelling():\n    raise\nreturn None")
    ),
    EvaluationCase("compound-handler", Language.PYTHON, _source("if stopped:\n    return None\nraise")),
    EvaluationCase("explicit-uncancel", Language.PYTHON, _source("asyncio.current_task().uncancel()\nreturn None")),
    EvaluationCase(
        "other-cancellation",
        Language.PYTHON,
        _source("pass", "CancelledError", "from concurrent.futures import CancelledError"),
    ),
    EvaluationCase("unproven-cancellation", Language.PYTHON, _source("pass", "CancelledError", "")),
    EvaluationCase(
        "shadowed-module", Language.PYTHON, _source("pass", imports="import asyncio\nasyncio = replacement")
    ),
    EvaluationCase(
        "synchronous-function",
        Language.PYTHON,
        _source("pass").replace("async def", "def").replace("await operation()", "operation()"),
    ),
    EvaluationCase(
        "malformed-input",
        Language.PYTHON,
        _source("pass", "asyncio.CancelledError  # sarj-noqa: SARJ458").replace("SARJ458:", "SARJ458"),
    ),
)


@pytest.mark.parametrize("case", CASES, ids=tuple(case.case_id for case in CASES))
def test_labeled_cases(case: EvaluationCase) -> None:
    diagnostics = NoSwallowedAsyncioCancellation().check(Path("worker.py"), case.source)
    assert len(diagnostics) == (1 if case.expected is ExpectedOutcome.MATCH else 0)
    assert all(item.severity is Severity.WARNING for item in diagnostics)


def test_documented_examples() -> None:
    verify_native_rule(NoSwallowedAsyncioCancellation, analyze)


@pytest.mark.parametrize("path", ["tests/test_worker.py", "conftest.py", "generated/worker_pb2.py"])
def test_excluded_files(path: str) -> None:
    assert not NoSwallowedAsyncioCancellation().check(Path(path), _source("pass"))


def test_exact_suppression_on_handler() -> None:
    source = _source("pass").replace(
        "except asyncio.CancelledError:", "except asyncio.CancelledError:  # sarj-noqa: SARJ458"
    )
    assert not NoSwallowedAsyncioCancellation().check(Path("worker.py"), source)


def test_unrelated_suppression_keeps_warning() -> None:
    source = _source("pass").replace(
        "except asyncio.CancelledError:", "except asyncio.CancelledError:  # sarj-noqa: SARJ411"
    )
    assert len(NoSwallowedAsyncioCancellation().check(Path("worker.py"), source)) == 1


def test_owned_child_cancel_then_await_is_cleanup() -> None:
    source = dedent("""
        import asyncio
        async def owner():
            task = asyncio.create_task(operation())
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
    """)
    assert not NoSwallowedAsyncioCancellation().check(Path("worker.py"), source)


def test_unowned_cancelled_task_is_not_inferred_cleanup() -> None:
    source = dedent("""
        import asyncio
        async def owner(task):
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
    """)
    assert len(NoSwallowedAsyncioCancellation().check(Path("worker.py"), source)) == 1


@pytest.mark.parametrize("finalizer", ["raise Shutdown()", "return None", "if cancelled:\n    raise Shutdown()"])
def test_control_transferring_finalizer_is_not_inferred(finalizer: str) -> None:
    source = _source("pass") + f"    finally:\n{indent(finalizer, '        ')}\n"
    assert not NoSwallowedAsyncioCancellation().check(Path("worker.py"), source)


def test_nested_sync_handler_is_not_an_async_handler() -> None:
    source = "import asyncio\nasync def outer():\n" + indent(
        _source("pass", imports="").replace("async def", "def").replace("await operation()", "operation()"), "    "
    )
    assert not NoSwallowedAsyncioCancellation().check(Path("worker.py"), source)


@pytest.mark.parametrize(
    "mutation",
    [
        "task = other",
        "task.cancel = other",
    ],
)
def test_rebound_task_does_not_prove_owned_cleanup(mutation: str) -> None:
    source = f"""import asyncio
async def owner():
    task = asyncio.create_task(operation())
    {mutation}
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
"""
    assert len(NoSwallowedAsyncioCancellation().check(Path("worker.py"), source)) == 1


def test_outer_finalizer_that_raises_excludes_nested_handler() -> None:
    source = (
        "import asyncio\nasync def worker():\n    try:\n"
        + indent("try:\n    await operation()\nexcept asyncio.CancelledError:\n    pass\n", "        ")
        + "    finally:\n        raise Shutdown()\n"
    )
    assert not NoSwallowedAsyncioCancellation().check(Path("worker.py"), source)


def test_nested_async_handler_is_reported_once() -> None:
    source = "import asyncio\nasync def outer():\n" + indent(_source("pass", imports=""), "    ")
    diagnostics = NoSwallowedAsyncioCancellation().check(Path("worker.py"), source)
    assert len(diagnostics) == 1
    assert diagnostics == NoSwallowedAsyncioCancellation().check(Path("worker.py"), source)


def test_cleanup_finalizer_preserves_warning() -> None:
    source = _source("return None") + "    finally:\n        close_resource()\n"
    assert len(NoSwallowedAsyncioCancellation().check(Path("worker.py"), source)) == 1


_DEFERRED_LOOP = """\
import asyncio as aio

async def worker(owned):
    saved: aio.CancelledError | None = None
    while not owned.done():
        try:
            await aio.wait((owned,))
        except aio.CancelledError as caught:
            saved = caught
"""

_RESULT_TAIL = """\
if saved is None:
    return owned.result()
raise saved from owned.exception()
"""

_SETTLEMENT_TAIL = """\
failure = owned.exception()
if failure is not None:
    if not isinstance(failure, Exception):
        raise failure
    if saved is not None:
        raise saved from None
    return
if saved is not None:
    raise saved
"""


@pytest.mark.parametrize("tail", [_RESULT_TAIL, _SETTLEMENT_TAIL], ids=["result", "settlement"])
def test_deferred_cancellation_preserves_saved_exception(tail: str) -> None:
    source = _DEFERRED_LOOP + indent(tail, "    ")
    assert not NoSwallowedAsyncioCancellation().check(Path("worker.py"), source)


@pytest.mark.parametrize(
    "tail",
    [
        _RESULT_TAIL.replace("raise saved from owned.exception()", "return None"),
        _RESULT_TAIL.replace("raise saved from owned.exception()", "raise RuntimeError"),
        _RESULT_TAIL.replace("saved is None", "saved == None"),
        _SETTLEMENT_TAIL.removesuffix("if saved is not None:\n    raise saved\n"),
        _SETTLEMENT_TAIL.replace("    if saved is not None:\n        raise saved from None\n", ""),
        _SETTLEMENT_TAIL.replace("raise saved from None", "raise failure"),
        "if premature:\n    return None\n" + _RESULT_TAIL,
        "if premature:\n    saved = None\n" + _RESULT_TAIL,
        "def clear():\n    nonlocal saved\n    saved = None\nclear()\n" + _RESULT_TAIL,
        "def decoy():\n    raise saved\n",
        "if False:\n    raise saved\n",
        "yield None\n" + _RESULT_TAIL.replace("return owned.result()", "return"),
    ],
    ids=[
        "missing-result-raise",
        "unrelated-exception",
        "equality-guard",
        "missing-success-raise",
        "missing-failure-raise",
        "failure-replaces-cancellation",
        "early-return",
        "reassigned",
        "mutated-by-closure",
        "nested-raise",
        "unreachable-raise",
        "yield-after-capture",
    ],
)
def test_unproven_deferred_cancellation_tail_remains_advisory(tail: str) -> None:
    source = _DEFERRED_LOOP + indent(tail, "    ")
    findings = NoSwallowedAsyncioCancellation().check(Path("worker.py"), source)
    assert [(item.line, item.severity) for item in findings] == [(8, Severity.WARNING)]


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (" = None", " = RuntimeError()"),
        ("    saved: aio.CancelledError | None = None", "    global saved\n    saved = None"),
        ("saved = caught", "saved = other"),
        ("saved = caught", "saved = caught\n            return None"),
        ("    while not owned.done():", "    while not owned.done():\n        if ready:\n            break"),
        ("            saved = caught", "            saved = caught\n    else:\n        return None"),
        ("import asyncio as aio", "import asyncio as aio\naio.CancelledError = Replacement"),
    ],
    ids=[
        "non-none-initializer",
        "global-binding",
        "different-exception",
        "return-in-handler",
        "break-in-loop",
        "loop-else",
        "replaced-cancellation-class",
    ],
)
def test_unproven_deferred_cancellation_capture_remains_advisory(old: str, new: str) -> None:
    source = _DEFERRED_LOOP.replace(old, new) + indent(_RESULT_TAIL, "    ")
    findings = NoSwallowedAsyncioCancellation().check(Path("worker.py"), source)
    assert [item.severity for item in findings] == [Severity.WARNING]


def test_generated_header_is_excluded() -> None:
    source = "# @generated\n" + _source("pass")
    assert not NoSwallowedAsyncioCancellation().check(Path("worker.py"), source)


def test_shadowed_import_parameter_is_not_asyncio_cancellation() -> None:
    source = _source("pass").replace("worker()", "worker(asyncio)")
    assert not NoSwallowedAsyncioCancellation().check(Path("worker.py"), source)
