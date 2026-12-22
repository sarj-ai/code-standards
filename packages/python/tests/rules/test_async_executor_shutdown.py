import json
from pathlib import Path

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze, main
from sarj_python_lint.rule_base import Rule, Severity
from sarj_python_lint.rules.async_executor_shutdown import AsyncExecutorShutdown
from sarj_python_lint.rules.async_subprocess_cancellation_cleanup import AsyncSubprocessCancellationCleanup
from sarj_python_lint.rules.cancel_owned_task_without_join import CancelOwnedTaskWithoutJoin


_BASE = "from concurrent.futures import ThreadPoolExecutor\n\nasync def close():\n    executor = ThreadPoolExecutor()\n    executor.shutdown(wait=True)\n"
CASES = (
    EvaluationCase("direct-wait", Language.PYTHON, _BASE, ExpectedOutcome.MATCH),
    EvaluationCase("default-wait", Language.PYTHON, _BASE.replace("wait=True", ""), ExpectedOutcome.MATCH),
    EvaluationCase("positional-wait", Language.PYTHON, _BASE.replace("wait=True", "True"), ExpectedOutcome.MATCH),
    EvaluationCase(
        "cancel-futures", Language.PYTHON, _BASE.replace("wait=True", "cancel_futures=True"), ExpectedOutcome.MATCH
    ),
    EvaluationCase(
        "process-pool",
        Language.PYTHON,
        _BASE.replace("ThreadPoolExecutor", "ProcessPoolExecutor"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "annotated-binding",
        Language.PYTHON,
        _BASE.replace("executor =", "executor: ThreadPoolExecutor ="),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "ordinary-argument-use",
        Language.PYTHON,
        _BASE.replace("    executor.shutdown", "    queue = EncodeQueue(executor)\n    executor.shutdown"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "module-alias",
        Language.PYTHON,
        _BASE.replace("from concurrent.futures import ThreadPoolExecutor", "import concurrent.futures as cf").replace(
            "= ThreadPoolExecutor()", "= cf.ThreadPoolExecutor()"
        ),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "constructor-alias",
        Language.PYTHON,
        _BASE.replace("ThreadPoolExecutor", "Pool").replace("import Pool", "import ThreadPoolExecutor as Pool"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase("nonwaiting", Language.PYTHON, _BASE.replace("wait=True", "wait=False")),
    EvaluationCase("synchronous", Language.PYTHON, _BASE.replace("async def", "def")),
    EvaluationCase("dynamic-wait", Language.PYTHON, _BASE.replace("wait=True", "wait=policy")),
    EvaluationCase("unknown-keywords", Language.PYTHON, _BASE.replace("wait=True", "**policy")),
    EvaluationCase("unknown-factory", Language.PYTHON, _BASE.replace("= ThreadPoolExecutor()", "= make_executor()")),
    EvaluationCase("custom-shutdown", Language.PYTHON, _BASE.replace("= ThreadPoolExecutor()", "= CustomExecutor()")),
    EvaluationCase(
        "reassigned",
        Language.PYTHON,
        _BASE.replace("    executor.shutdown", "    executor = CustomExecutor()\n    executor.shutdown"),
    ),
    EvaluationCase(
        "method-replaced",
        Language.PYTHON,
        _BASE.replace("    executor.shutdown", "    executor.shutdown = custom\n    executor.shutdown"),
    ),
    EvaluationCase(
        "bound-setter",
        Language.PYTHON,
        _BASE.replace("    executor.shutdown", "    executor.__setattr__('shutdown', custom)\n    executor.shutdown"),
    ),
    EvaluationCase(
        "receiver-alias",
        Language.PYTHON,
        _BASE.replace(
            "    executor.shutdown", "    alias = executor\n    alias.shutdown = custom\n    executor.shutdown"
        ),
    ),
    EvaluationCase(
        "namespace-alias",
        Language.PYTHON,
        _BASE.replace("async def", "Pool = ThreadPoolExecutor\nPool.shutdown = custom\n\nasync def"),
    ),
    EvaluationCase(
        "other-import-mutation",
        Language.PYTHON,
        _BASE.replace(
            "async def",
            "from concurrent.futures import ThreadPoolExecutor as Pool\nPool.shutdown = custom\n\nasync def",
        ),
    ),
    EvaluationCase("shadowed-constructor", Language.PYTHON, _BASE.replace("close()", "close(ThreadPoolExecutor)")),
    EvaluationCase(
        "borrowed-receiver",
        Language.PYTHON,
        _BASE.replace("close()", "close(executor)").replace("    executor = ThreadPoolExecutor()\n", ""),
    ),
    EvaluationCase(
        "nested-sync-callback",
        Language.PYTHON,
        _BASE.replace("    executor.shutdown(wait=True)", "    def callback():\n        executor.shutdown(wait=True)"),
    ),
    EvaluationCase(
        "nested-lambda",
        Language.PYTHON,
        _BASE.replace("    executor.shutdown(wait=True)", "    callback = lambda: executor.shutdown(wait=True)"),
    ),
    EvaluationCase(
        "suppressed",
        Language.PYTHON,
        _BASE.replace("wait=True)", "wait=True)  # sarj-noqa: SARJ540 -- explicit shutdown boundary"),
    ),
    EvaluationCase("generated", Language.PYTHON, "# @generated\n" + _BASE),
    EvaluationCase(
        "reflection",
        Language.PYTHON,
        _BASE.replace("async def", "globals()['ThreadPoolExecutor'] = custom\n\nasync def"),
    ),
    EvaluationCase("wildcard", Language.PYTHON, "from custom import *\n" + _BASE),
    EvaluationCase(
        "conditional-import",
        Language.PYTHON,
        _BASE.replace(
            "from concurrent.futures import ThreadPoolExecutor",
            "if enabled:\n    from concurrent.futures import ThreadPoolExecutor",
        ),
    ),
    EvaluationCase("malformed", Language.PYTHON, "async def close(:"),
)


@pytest.mark.parametrize("case", CASES, ids=tuple(case.case_id for case in CASES))
def test_labeled_cases(case: EvaluationCase) -> None:
    findings = AsyncExecutorShutdown().check(Path("app/lifecycle.py"), case.source)
    assert len(findings) == (1 if case.expected is ExpectedOutcome.MATCH else 0)
    assert all(finding.severity is Severity.ERROR and not finding.fixes for finding in findings)


def test_shutdown_offloaded_to_a_thread() -> None:
    source = "import asyncio\n" + _BASE.replace(
        "    executor.shutdown(wait=True)", "    await asyncio.to_thread(executor.shutdown, wait=True)"
    )
    assert not AsyncExecutorShutdown().check(Path("app/lifecycle.py"), source)


def test_closure_receiver_retains_its_proven_constructor() -> None:
    source = "from concurrent.futures import ThreadPoolExecutor\n\ndef create_app():\n    executor = ThreadPoolExecutor(max_workers=1)\n    queue = EncodeQueue(executor)\n    async def lifespan():\n        executor.shutdown(wait=True)\n    return lifespan\n"
    findings = AsyncExecutorShutdown().check(Path("app/lifecycle.py"), source)
    assert [(finding.line, finding.code, finding.severity) for finding in findings] == [(7, "SARJ540", Severity.ERROR)]


_ATTRIBUTE = """import asyncio
from concurrent.futures import ThreadPoolExecutor


class Encoder:
    def __init__(self) -> None:
        self._pool = ThreadPoolExecutor(max_workers=1)

    async def encode(self, text: str) -> bytes:
        return await asyncio.get_running_loop().run_in_executor(self._pool, text.encode)

    async def close(self) -> None:
        self._pool.shutdown(wait=True)
"""


def test_private_attribute_executor_is_reported() -> None:
    findings = AsyncExecutorShutdown().check(Path("app/encoder.py"), _ATTRIBUTE)
    assert [(finding.line, finding.code, finding.severity) for finding in findings] == [(13, "SARJ540", Severity.ERROR)]


def test_annotated_private_attribute_executor_is_reported() -> None:
    source = _ATTRIBUTE.replace("self._pool = ", "self._pool: ThreadPoolExecutor = ")
    assert len(AsyncExecutorShutdown().check(Path("app/encoder.py"), source)) == 1


@pytest.mark.parametrize(
    ("before", "after"),
    [
        pytest.param(
            "self._pool.shutdown(wait=True)", "await asyncio.to_thread(self._pool.shutdown, wait=True)", id="offloaded"
        ),
        pytest.param("wait=True", "wait=False", id="nonwaiting"),
        pytest.param("async def close", "def close", id="synchronous-method"),
        pytest.param("self._pool", "self.pool", id="public-attribute"),
        pytest.param("ThreadPoolExecutor(max_workers=1)", "make_pool()", id="unknown-factory"),
        pytest.param("    async def close", "    _pool = None\n\n    async def close", id="class-default"),
        pytest.param(
            "    async def close",
            "    def reset(self) -> None:\n        self._pool = make_pool()\n\n    async def close",
            id="replaced-by-another-method",
        ),
        pytest.param(
            "    async def close",
            "    def clear(self) -> None:\n        del self._pool\n\n    async def close",
            id="deleted",
        ),
        pytest.param(
            "    async def close",
            "    def patch(self) -> None:\n        self._pool.shutdown = custom\n\n    async def close",
            id="method-replaced",
        ),
    ],
)
def test_private_attribute_boundaries(before: str, after: str) -> None:
    assert before in _ATTRIBUTE
    findings = AsyncExecutorShutdown().check(Path("app/encoder.py"), _ATTRIBUTE.replace(before, after))
    assert not findings


@pytest.mark.parametrize(
    "addition",
    [
        pytest.param("\n\ndef swap(encoder, pool):\n    encoder._pool = pool\n", id="written-from-outside"),
        pytest.param("\n\ndef swap(encoder, pool):\n    setattr(encoder, '_pool', pool)\n", id="reflected-name"),
        pytest.param("\n\ndef swap(encoder, name, pool):\n    setattr(encoder, name, pool)\n", id="reflected-any"),
        pytest.param(
            "\n\nclass Shared(Encoder):\n    def __init__(self, pool) -> None:\n        self._pool = pool\n",
            id="subclass-replaces",
        ),
    ],
)
def test_attribute_replaced_outside_its_class_abstains(addition: str) -> None:
    assert not AsyncExecutorShutdown().check(Path("app/encoder.py"), _ATTRIBUTE + addition)


def test_message_names_the_offloaded_call() -> None:
    [finding] = AsyncExecutorShutdown().check(Path("app/lifecycle.py"), _BASE)
    assert "await asyncio.to_thread(executor.shutdown, ...)" in finding.message


def test_ordinary_keyword_argument_use_preserves_constructor_identity() -> None:
    source = _BASE.replace("    executor.shutdown", "    queue = EncodeQueue(executor=executor)\n    executor.shutdown")
    assert len(AsyncExecutorShutdown().check(Path("app/lifecycle.py"), source)) == 1


def test_waiting_shutdown_is_reported_after_nonwaiting_and_dynamic_calls() -> None:
    source = _BASE.replace(
        "    executor.shutdown(wait=True)",
        "    executor.shutdown(wait=False)\n    executor.shutdown(wait=policy)\n    executor.shutdown()",
    )
    findings = AsyncExecutorShutdown().check(Path("app/lifecycle.py"), source)
    assert [(finding.line, finding.code) for finding in findings] == [(7, "SARJ540")]


def test_documented_examples() -> None:
    verify_native_rule(AsyncExecutorShutdown, analyze)


@pytest.mark.parametrize(
    ("rule_type", "example_id"),
    [
        (AsyncExecutorShutdown, "waiting-shutdown-in-async"),
        (CancelOwnedTaskWithoutJoin, "cancel-without-settlement"),
        (AsyncSubprocessCancellationCleanup, "async-wait-without-cancellation-cleanup"),
    ],
)
def test_lifecycle_errors_block_and_support_explicit_error_baselines(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    rule_type: type[Rule],
    example_id: str,
) -> None:
    example = rule_type.public_examples()[example_id]
    target = tmp_path / "lifecycle.py"
    target.write_text(example.focus_source)
    baseline = tmp_path / "baseline.json"
    command = ["check", "--rule", rule_type.id]
    assert main([*command, str(target)]) == 1
    output = capsys.readouterr().out
    assert rule_type.code in output
    assert "warning:" not in output
    assert main([*command, "--update-baseline", str(baseline), str(target)]) == 0
    assert json.loads(baseline.read_text()) == {str(target): {rule_type.code: 1}}
    assert main([*command, "--baseline", str(baseline), str(target)]) == 0
