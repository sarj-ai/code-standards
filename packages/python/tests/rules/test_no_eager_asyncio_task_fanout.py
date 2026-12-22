from pathlib import Path

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_eager_asyncio_task_fanout import NoEagerAsyncioTaskFanout


_SETUP = """\
import asyncio
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

CONCURRENCY = 4

async def publish(records: Iterator[int], send):
    limit = asyncio.Semaphore(CONCURRENCY)

    async def publish_one(record: int):
        async with limit:
            return await send(record)

"""
_FANOUT = (
    "await asyncio.gather(*(asyncio.create_task(publish_one(record)) for record in records), return_exceptions=True)"
)
_EAGER = _SETUP + "    return " + _FANOUT + "\n"
_IMPLICIT_FANOUT = _FANOUT.replace("asyncio.create_task(publish_one(record))", "publish_one(record)")
_IMPLICIT_EAGER = _SETUP + "    return " + _IMPLICIT_FANOUT + "\n"
_CASE_PATH = Path("jobs/publish.py")


CASES = (
    EvaluationCase("lazy-input", Language.PYTHON, _EAGER, ExpectedOutcome.MATCH),
    EvaluationCase("implicit-gather-tasks", Language.PYTHON, _IMPLICIT_EAGER, ExpectedOutcome.MATCH),
    EvaluationCase(
        "assigned-implicit-gather",
        Language.PYTHON,
        _IMPLICIT_EAGER.replace("return await", "results = await") + "    return len(results)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "annotated-explicit-gather",
        Language.PYTHON,
        _EAGER.replace("return await", "results: list[int] = await") + "    return len(results)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "assigned-gather-after-input-cap",
        Language.PYTHON,
        _IMPLICIT_EAGER.replace("    limit =", "    records = bounded(records)\n    limit =").replace(
            "return await", "results = await"
        )
        + "    return len(results)\n",
    ),
    EvaluationCase(
        "implicit-gather-aliased-import",
        Language.PYTHON,
        _IMPLICIT_EAGER.replace("import asyncio", "from asyncio import Semaphore as Limit, gather as join")
        .replace("asyncio.Semaphore", "Limit")
        .replace("asyncio.gather", "join"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "implicit-gather-starred-list",
        Language.PYTHON,
        _IMPLICIT_EAGER.replace("*(publish_one", "*[publish_one").replace("in records),", "in records],"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "implicit-gather-bounded",
        Language.PYTHON,
        "from itertools import batched\n"
        + _SETUP
        + "    for batch in batched(records, 16, strict=False):\n"
        + "        "
        + _IMPLICIT_FANOUT.replace(" in records", " in batch")
        + "\n",
    ),
    EvaluationCase(
        "implicit-gather-calls-another-worker",
        Language.PYTHON,
        _IMPLICIT_EAGER.replace("publish_one(record) for record", "send(record) for record"),
    ),
    EvaluationCase(
        "implicit-gather-shadowed-gather",
        Language.PYTHON,
        _IMPLICIT_EAGER.replace("import asyncio\n", "import asyncio\nfrom asyncio import gather\n")
        .replace(", send):", ", send, gather):")
        .replace("asyncio.gather", "gather"),
    ),
    EvaluationCase(
        "direct-import-aliases",
        Language.PYTHON,
        _EAGER.replace(
            "import asyncio", "from asyncio import BoundedSemaphore as Limit, create_task as spawn, gather as join"
        )
        .replace("asyncio.Semaphore", "Limit")
        .replace("asyncio.gather", "join")
        .replace("asyncio.create_task", "spawn"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "starred-list-comprehension",
        Language.PYTHON,
        _EAGER.replace("*(asyncio.create_task", "*[asyncio.create_task").replace("in records),", "in records],"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "awaited-statement",
        Language.PYTHON,
        _EAGER.replace("return await asyncio.gather", "await asyncio.gather"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "iterable-parameter",
        Language.PYTHON,
        _EAGER.replace("Iterator", "Iterable"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "chunked",
        Language.PYTHON,
        "from itertools import batched\n"
        + _SETUP
        + "    for batch in batched(records, 16, strict=False):\n"
        + "        "
        + _FANOUT.replace(" in records", " in batch")
        + "\n",
    ),
    EvaluationCase("fixed-tuple", Language.PYTHON, _EAGER.replace("in records", "in (1, 2)")),
    EvaluationCase("fixed-range", Language.PYTHON, _EAGER.replace("in records", "in range(4)")),
    EvaluationCase(
        "capped-stream",
        Language.PYTHON,
        "from itertools import islice\n" + _EAGER.replace("in records", "in islice(records, 4)"),
    ),
    EvaluationCase("fixed-tuple-annotation", Language.PYTHON, _EAGER.replace("Iterator[int]", "tuple[int, int]")),
    EvaluationCase(
        "outer-validation",
        Language.PYTHON,
        _EAGER.replace("    limit =", "    validate_capacity(records)\n    limit ="),
    ),
    EvaluationCase(
        "outer-rebinding",
        Language.PYTHON,
        "from itertools import islice\n"
        + _EAGER.replace("    limit =", "    records = islice(records, 4)\n    limit ="),
    ),
    EvaluationCase(
        "acquire-before-creating-task",
        Language.PYTHON,
        _SETUP.replace(
            "        async with limit:\n            return await send(record)",
            "        try:\n            return await send(record)\n        finally:\n            limit.release()",
        )
        + "    tasks = []\n"
        + "    for record in records:\n"
        + "        await limit.acquire()\n"
        + "        tasks.append(asyncio.create_task(publish_one(record)))\n"
        + "    return await asyncio.gather(*tasks, return_exceptions=True)\n",
    ),
    EvaluationCase(
        "decorated-worker",
        Language.PYTHON,
        _EAGER.replace("    async def publish_one", "    @wrap\n    async def publish_one"),
    ),
    EvaluationCase(
        "different-semaphore",
        Language.PYTHON,
        _EAGER.replace("async with limit:", "async with shared_limit:"),
    ),
    EvaluationCase(
        "dynamic-constructor-argument",
        Language.PYTHON,
        _EAGER.replace("asyncio.Semaphore(CONCURRENCY)", "asyncio.Semaphore(check_size(records))"),
    ),
    EvaluationCase(
        "async-work-during-expansion",
        Language.PYTHON,
        _EAGER.replace("publish_one(record)", "await build_awaitable(record)"),
    ),
    EvaluationCase("patched-task-creator", Language.PYTHON, _EAGER + "\nasyncio.create_task = custom\n"),
    EvaluationCase(
        "shadowed-gather",
        Language.PYTHON,
        _EAGER.replace("import asyncio\n", "import asyncio\nfrom asyncio import gather\n")
        .replace(", send):", ", send, gather):")
        .replace("asyncio.gather", "gather"),
    ),
    EvaluationCase(
        "exact-suppression",
        Language.PYTHON,
        _EAGER.rstrip("\n") + "  # sarj-noqa: SARJ624 -- input comes from a validated four-record packet\n",
    ),
    EvaluationCase(
        "unrelated-suppression",
        Language.PYTHON,
        _EAGER.rstrip("\n") + "  # sarj-noqa: SARJ574 -- outcomes are returned to the caller\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase("generated", Language.PYTHON, "# @generated\n" + _EAGER),
    EvaluationCase("malformed", Language.PYTHON, _EAGER.replace("async def publish(", "async def publish:(")),
    EvaluationCase(
        "task-group-loop-fanout",
        Language.PYTHON,
        _SETUP
        + "    async with asyncio.TaskGroup() as group:\n"
        + "        for record in records:\n"
        + "            group.create_task(publish_one(record))\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "task-group-comprehension-return",
        Language.PYTHON,
        _SETUP
        + "    async with asyncio.TaskGroup() as group:\n"
        + "        tasks = [group.create_task(publish_one(record)) for record in records]\n"
        + "    return [task.result() for task in tasks]\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "task-group-aliased-import",
        Language.PYTHON,
        _SETUP.replace("import asyncio", "import asyncio\nfrom asyncio import TaskGroup as Group")
        + "    async with Group() as group:\n"
        + "        for record in records:\n"
        + "            group.create_task(publish_one(record))\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "task-group-chunked",
        Language.PYTHON,
        "from itertools import batched\n"
        + _SETUP
        + "    for batch in batched(records, 16, strict=False):\n"
        + "        async with asyncio.TaskGroup() as group:\n"
        + "            for record in batch:\n"
        + "                group.create_task(publish_one(record))\n",
    ),
    EvaluationCase(
        "non-task-group-context",
        Language.PYTHON,
        _SETUP
        + "    async with custom_group() as group:\n"
        + "        for record in records:\n"
        + "            group.create_task(publish_one(record))\n",
    ),
)


@pytest.mark.parametrize("case", CASES, ids=tuple(case.case_id for case in CASES))
def test_labeled_cases(case: EvaluationCase) -> None:
    findings = NoEagerAsyncioTaskFanout().check(_CASE_PATH, case.source)
    assert len(findings) == (1 if case.expected is ExpectedOutcome.MATCH else 0)
    assert all(finding.severity is Severity.ERROR and not finding.fixes for finding in findings)


def test_diagnostic_points_to_task_creation() -> None:
    [finding] = NoEagerAsyncioTaskFanout().check(_CASE_PATH, _EAGER)
    task_line = _EAGER.splitlines()[finding.line - 1]
    assert task_line[finding.col - 1 :].startswith("asyncio.create_task(")


@pytest.mark.parametrize(
    "path",
    [
        pytest.param(Path("jobs/test_dispatch.py"), id="unit-test"),
        pytest.param(Path("jobs/conftest.py"), id="conftest"),
    ],
)
def test_test_sources_are_excluded(path: Path) -> None:
    assert NoEagerAsyncioTaskFanout().check(path, _EAGER) == []


def test_documented_examples() -> None:
    verify_native_rule(NoEagerAsyncioTaskFanout, analyze)
