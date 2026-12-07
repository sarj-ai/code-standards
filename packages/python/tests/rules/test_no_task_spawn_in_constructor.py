from pathlib import Path

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_task_spawn_in_constructor import NoTaskSpawnInConstructor


_BAD = """\
import asyncio


class Relay:
    def __init__(self, queue) -> None:
        self._queue = queue
        asyncio.create_task(self._drain())

    async def _drain(self) -> None:
        await self._queue.get()
"""
_CASE_PATH = Path("jobs/relay.py")


CASES = (
    EvaluationCase("create-task", Language.PYTHON, _BAD, ExpectedOutcome.MATCH),
    EvaluationCase(
        "ensure-future",
        Language.PYTHON,
        _BAD.replace("asyncio.create_task", "asyncio.ensure_future"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "direct-import-alias",
        Language.PYTHON,
        _BAD.replace("import asyncio", "from asyncio import create_task as spawn").replace(
            "asyncio.create_task", "spawn"
        ),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "module-init-discarded",
        Language.PYTHON,
        "import asyncio\n\n\ndef init(work):\n    asyncio.create_task(work())\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "post-init",
        Language.PYTHON,
        _BAD.replace("def __init__", "def __post_init__"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "module-init-returned",
        Language.PYTHON,
        "import asyncio\n\n\ndef init(work):\n    return asyncio.create_task(work())\n",
    ),
    EvaluationCase(
        "module-init-awaited",
        Language.PYTHON,
        "import asyncio\n\n\nasync def init(work):\n    task = asyncio.create_task(work())\n    await task\n",
    ),
    EvaluationCase(
        "local-name-only",
        Language.PYTHON,
        _BAD.replace("asyncio.create_task", "pump = asyncio.create_task"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "set-add",
        Language.PYTHON,
        _BAD.replace("asyncio.create_task(self._drain())", "self._tasks.add(asyncio.create_task(self._drain()))"),
    ),
    EvaluationCase(
        "list-append",
        Language.PYTHON,
        _BAD.replace("asyncio.create_task(self._drain())", "self._tasks.append(asyncio.create_task(self._drain()))"),
    ),
    EvaluationCase(
        "list-literal",
        Language.PYTHON,
        _BAD.replace("asyncio.create_task(self._drain())", "self._tasks = [asyncio.create_task(self._drain())]"),
    ),
    EvaluationCase(
        "comprehension",
        Language.PYTHON,
        _BAD.replace(
            "asyncio.create_task(self._drain())", "self._tasks = [asyncio.create_task(self._drain()) for _ in range(2)]"
        ),
    ),
    EvaluationCase(
        "subscript",
        Language.PYTHON,
        _BAD.replace("asyncio.create_task(self._drain())", "self._tasks[0] = asyncio.create_task(self._drain())"),
    ),
    EvaluationCase(
        "tuple-target",
        Language.PYTHON,
        _BAD.replace(
            "asyncio.create_task(self._drain())", "self._a, self._b = asyncio.create_task(self._drain()), None"
        ),
    ),
    EvaluationCase(
        "local-then-attribute",
        Language.PYTHON,
        _BAD.replace(
            "asyncio.create_task(self._drain())", "pump = asyncio.create_task(self._drain())\n        self._pump = pump"
        ),
    ),
    EvaluationCase(
        "local-then-add",
        Language.PYTHON,
        _BAD.replace(
            "asyncio.create_task(self._drain())",
            "pump = asyncio.create_task(self._drain())\n        self._tasks.add(pump)",
        ),
    ),
    EvaluationCase(
        "walrus-then-attribute",
        Language.PYTHON,
        _BAD.replace(
            "asyncio.create_task(self._drain())",
            "(pump := asyncio.create_task(self._drain()))\n        self._pump = pump",
        ),
    ),
    EvaluationCase(
        "stored-on-attribute",
        Language.PYTHON,
        _BAD.replace("asyncio.create_task", "self._pump = asyncio.create_task"),
    ),
    EvaluationCase(
        "annotated-attribute",
        Language.PYTHON,
        _BAD.replace("asyncio.create_task", "self._pump: asyncio.Task[None] = asyncio.create_task"),
    ),
    EvaluationCase("start-method", Language.PYTHON, _BAD.replace("def __init__", "async def start")),
    EvaluationCase(
        "nested-callback",
        Language.PYTHON,
        _BAD.replace(
            "asyncio.create_task(self._drain())",
            "self._spawn = lambda: asyncio.create_task(self._drain())",
        ),
    ),
    EvaluationCase(
        "nested-function",
        Language.PYTHON,
        _BAD.replace(
            "asyncio.create_task(self._drain())",
            "def later():\n            return asyncio.create_task(self._drain())\n\n        self._later = later",
        ),
    ),
    EvaluationCase(
        "unrelated-create-task",
        Language.PYTHON,
        _BAD.replace("import asyncio", "import asyncio\nimport tasks").replace(
            "asyncio.create_task", "tasks.create_task"
        ),
    ),
    EvaluationCase(
        "shadowed-create-task",
        Language.PYTHON,
        "import asyncio\n\n\nclass Relay:\n    def __init__(self, asyncio) -> None:\n        asyncio.create_task(self._drain())\n",
    ),
    EvaluationCase(
        "exact-suppression",
        Language.PYTHON,
        _BAD.replace(
            "(self._drain())\n", "(self._drain())  # sarj-noqa: SARJ650 -- the task is cancelled by close()\n"
        ),
    ),
    EvaluationCase("generated", Language.PYTHON, "# @generated\n" + _BAD),
    EvaluationCase("malformed", Language.PYTHON, _BAD.replace("def __init__(", "def __init__:(")),
)


@pytest.mark.parametrize("case", CASES, ids=tuple(case.case_id for case in CASES))
def test_labeled_cases(case: EvaluationCase) -> None:
    findings = NoTaskSpawnInConstructor().check(_CASE_PATH, case.source)
    assert len(findings) == (1 if case.expected is ExpectedOutcome.MATCH else 0)
    assert all(finding.severity is Severity.WARNING and not finding.fixes for finding in findings)


def test_diagnostic_points_to_spawn_call() -> None:
    [finding] = NoTaskSpawnInConstructor().check(_CASE_PATH, _BAD)
    assert _BAD.splitlines()[finding.line - 1][finding.col - 1 :].startswith("asyncio.create_task(")


@pytest.mark.parametrize(
    "path",
    [pytest.param(Path("jobs/test_relay.py"), id="unit-test"), pytest.param(Path("jobs/conftest.py"), id="conftest")],
)
def test_test_sources_are_excluded(path: Path) -> None:
    assert NoTaskSpawnInConstructor().check(path, _BAD) == []


def test_documented_examples() -> None:
    verify_native_rule(NoTaskSpawnInConstructor, analyze)
