from pathlib import Path

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language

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


WARNING_CASES = (
    EvaluationCase(
        "awaited-local-with-logging-and-override",
        Language.PYTHON,
        """\
import asyncio
from typing import override

CONCURRENCY = 8

class Refresher:
    @override
    async def refresh_due(self, logger) -> None:
        due = await self.tokens.list_expiring()
        logger.info("candidates", count=len(due), ids=[item.id for item in due])
        if not due:
            return
        semaphore = asyncio.Semaphore(CONCURRENCY)

        async def refresh_one(item):
            async with semaphore:
                return await self.refresh(item)

        await asyncio.gather(*(refresh_one(item) for item in due), return_exceptions=True)
""",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "mapping-items-filtered-task-group",
        Language.PYTHON,
        """\
import asyncio
from collections.abc import Mapping

class Store:
    async def fetch_missing(self, versions: Mapping[str, int]) -> None:
        limit = asyncio.Semaphore(8)

        async def fetch(name: str, version: int) -> None:
            async with limit:
                await self.download(name, version)
            self.record(name, version)

        async with asyncio.TaskGroup() as group:
            for name, version in versions.items():
                if (name, version) not in self.cached:
                    group.create_task(fetch(name, version))
""",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "self-semaphore-from-init",
        Language.PYTHON,
        """\
import asyncio
from collections.abc import Awaitable, Iterable

CONCURRENCY = 4

class Runner:
    def __init__(self) -> None:
        self._limit = asyncio.Semaphore(CONCURRENCY)

    async def run_all(self, work: Iterable[Awaitable[None]]) -> None:
        async def bounded(step: Awaitable[None]) -> None:
            async with self._limit:
                await step

        async with asyncio.TaskGroup() as group:
            for step in work:
                group.create_task(bounded(step))
""",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "semaphore-parameter-sequence",
        Language.PYTHON,
        """\
import asyncio
from collections.abc import Sequence

async def process(items: Sequence[str], turn: asyncio.Semaphore, handle) -> list[str]:
    async def one(item: str) -> str:
        async with turn:
            return await handle(item)

    return await asyncio.gather(*(one(item) for item in items))
""",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "cartesian-comprehension-in-try-finally",
        Language.PYTHON,
        """\
import asyncio

async def evaluate(options, dataset, run_case) -> None:
    gate = asyncio.Semaphore(options.concurrency)
    cases = [case for case in dataset.cases if options.only is None or case.name in options.only]

    async def one(case, run: int) -> None:
        async with gate:
            await run_case(case, run)

    try:
        await asyncio.gather(*(one(case, run) for case in cases for run in range(options.runs)))
    finally:
        await options.close()
""",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "variadic-tuple-param",
        Language.PYTHON,
        """\
import asyncio

async def process(items: tuple[str, ...], handle) -> list[str]:
    limit = asyncio.Semaphore(4)

    async def one(item: str) -> str:
        async with limit:
            return await handle(item)

    return await asyncio.gather(*(one(item) for item in items))
""",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "task-group-dict-comprehension",
        Language.PYTHON,
        """\
import asyncio

async def load_all(keys: list[str], fetch) -> dict[str, object]:
    limit = asyncio.Semaphore(4)

    async def load(key: str) -> object:
        async with limit:
            return await fetch(key)

    async with asyncio.TaskGroup() as group:
        tasks = {key: group.create_task(load(key)) for key in keys}
    return {key: task.result() for key, task in tasks.items()}
""",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "awaited-local-with-limit-keyword",
        Language.PYTHON,
        """\
import asyncio

async def refresh_page(store, handle) -> None:
    due = await store.list_due(limit=20)
    semaphore = asyncio.Semaphore(4)

    async def work(item):
        async with semaphore:
            await handle(item)

    await asyncio.gather(*(work(item) for item in due))
""",
    ),
    EvaluationCase(
        "sliced-parameter-rebound",
        Language.PYTHON,
        """\
import asyncio
from collections.abc import Sequence

async def process(items: Sequence[str], handle) -> None:
    items = items[:10]
    limit = asyncio.Semaphore(4)

    async def one(item: str) -> None:
        async with limit:
            await handle(item)

    await asyncio.gather(*(one(item) for item in items))
""",
    ),
    EvaluationCase(
        "length-checked-parameter",
        Language.PYTHON,
        """\
import asyncio
from collections.abc import Sequence

async def process(items: Sequence[str], handle) -> None:
    if len(items) > 16:
        raise ValueError("too many")
    limit = asyncio.Semaphore(4)

    async def one(item: str) -> None:
        async with limit:
            await handle(item)

    await asyncio.gather(*(one(item) for item in items))
""",
    ),
    EvaluationCase(
        "method-mutated-before-dispatch",
        Language.PYTHON,
        """\
import asyncio

async def process(items: list[str], handle) -> None:
    items.clear()
    limit = asyncio.Semaphore(4)

    async def one(item: str) -> None:
        async with limit:
            await handle(item)

    await asyncio.gather(*(one(item) for item in items))
""",
    ),
    EvaluationCase(
        "reassigned-self-semaphore",
        Language.PYTHON,
        """\
import asyncio
from collections.abc import Sequence

class Runner:
    def __init__(self) -> None:
        self._limit = asyncio.Semaphore(4)

    def resize(self, n: int) -> None:
        self._limit = asyncio.Semaphore(n)

    async def run_all(self, items: Sequence[int], handle) -> None:
        async def one(item: int) -> None:
            async with self._limit:
                await handle(item)

        await asyncio.gather(*(one(item) for item in items))
""",
    ),
    EvaluationCase(
        "counter-capped-task-group-loop",
        Language.PYTHON,
        """\
import asyncio
from collections.abc import Sequence

async def run_capped(items: Sequence[int], handle) -> None:
    limit = asyncio.Semaphore(4)

    async def one(item: int) -> None:
        async with limit:
            await handle(item)

    sent = 0
    async with asyncio.TaskGroup() as group:
        for item in items:
            if sent >= 8:
                continue
            sent += 1
            group.create_task(one(item))
""",
    ),
    EvaluationCase(
        "unknown-outer-decorator",
        Language.PYTHON,
        """\
import asyncio
from collections.abc import Sequence

@custom_batcher
async def process(items: Sequence[str], handle) -> None:
    limit = asyncio.Semaphore(4)

    async def one(item: str) -> None:
        async with limit:
            await handle(item)

    await asyncio.gather(*(one(item) for item in items))
""",
    ),
    EvaluationCase(
        "batched-call-inside-task-group",
        Language.PYTHON,
        """\
import asyncio
from collections.abc import Sequence
from itertools import batched

async def process(items: Sequence[int], handle) -> None:
    limit = asyncio.Semaphore(4)

    async def one(batch: tuple[int, ...]) -> None:
        async with limit:
            await handle(batch)

    async with asyncio.TaskGroup() as group:
        [group.create_task(one(batch)) for batch in batched(items, 50, strict=False)]
""",
    ),
    EvaluationCase(
        "unknown-semaphore-attr-not-in-init",
        Language.PYTHON,
        """\
import asyncio
from collections.abc import Sequence

class Runner:
    async def run_all(self, items: Sequence[int], handle) -> None:
        async def one(item: int) -> None:
            async with self._limit:
                await handle(item)

        await asyncio.gather(*(one(item) for item in items))
""",
    ),
    EvaluationCase(
        "qualified-typing-override-decorator",
        Language.PYTHON,
        """\
import asyncio
import typing

class Refresher:
    @typing.override
    async def refresh_due(self) -> None:
        due = await self.tokens.list_expiring()
        semaphore = asyncio.Semaphore(4)

        async def work(item) -> None:
            async with semaphore:
                await self.refresh(item)

        await asyncio.gather(*(work(item) for item in due))
""",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "annotated-semaphore-parameter",
        Language.PYTHON,
        """\
import asyncio
from collections.abc import Sequence
from typing import Annotated

async def process(items: Sequence[str], turn: Annotated[asyncio.Semaphore, "limit"], handle) -> None:
    async def one(item: str) -> None:
        async with turn:
            await handle(item)

    await asyncio.gather(*(one(item) for item in items))
""",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "cyclic-comprehension-does-not-crash",
        Language.PYTHON,
        """\
import asyncio

async def process(handle) -> None:
    limit = asyncio.Semaphore(4)

    async def one(item) -> None:
        async with limit:
            await handle(item)

    a = [i for i in a]
    await asyncio.gather(*(one(i) for i in a))
""",
    ),
    EvaluationCase(
        "comprehension-shadows-same-function-param",
        Language.PYTHON,
        """\
import asyncio

async def inner(items: list[str], groups: tuple[tuple[str, str], tuple[str, str]], handle) -> None:
    limit = asyncio.Semaphore(4)

    async def one(x: str) -> None:
        async with limit:
            await handle(x)

    await asyncio.gather(*(one(x) for items in groups for x in items))
""",
    ),
    EvaluationCase(
        "closure-parameter-capped-in-outer",
        Language.PYTHON,
        """\
import asyncio
from collections.abc import Sequence

async def outer(items: Sequence[str], handle) -> None:
    if len(items) > 10:
        raise ValueError("too many")

    async def inner() -> None:
        limit = asyncio.Semaphore(4)

        async def one(item: str) -> None:
            async with limit:
                await handle(item)

        await asyncio.gather(*(one(item) for item in items))

    await inner()
""",
    ),
    EvaluationCase(
        "guard-inside-task-group-before-loop",
        Language.PYTHON,
        """\
import asyncio
from collections.abc import Sequence

async def process(items: Sequence[str], handle) -> None:
    limit = asyncio.Semaphore(4)

    async def one(item: str) -> None:
        async with limit:
            await handle(item)

    async with asyncio.TaskGroup() as group:
        if len(items) > 10:
            raise ValueError("too many")
        for item in items:
            group.create_task(one(item))
""",
    ),
    EvaluationCase(
        "stored-len-variable-guard",
        Language.PYTHON,
        """\
import asyncio
from collections.abc import Sequence

async def process(items: Sequence[str], handle) -> None:
    count = len(items)
    if count > 16:
        raise ValueError("too many")
    limit = asyncio.Semaphore(4)

    async def one(item: str) -> None:
        async with limit:
            await handle(item)

    await asyncio.gather(*(one(item) for item in items))
""",
    ),
    EvaluationCase(
        "same-line-semicolon-validation",
        Language.PYTHON,
        """\
import asyncio

async def process(store, validate, handle) -> None:
    due = await store.list_due(); validate(due)
    limit = asyncio.Semaphore(4)

    async def one(item) -> None:
        async with limit:
            await handle(item)

    await asyncio.gather(*(one(item) for item in due))
""",
    ),
    EvaluationCase(
        "task-group-if-len-tasks-cap",
        Language.PYTHON,
        """\
import asyncio
from collections.abc import Sequence

async def process(items: Sequence[str], handle) -> None:
    limit = asyncio.Semaphore(4)

    async def one(item: str) -> None:
        async with limit:
            await handle(item)

    tasks = []
    async with asyncio.TaskGroup() as group:
        for item in items:
            if len(tasks) < 10:
                tasks.append(group.create_task(one(item)))
""",
    ),
    EvaluationCase(
        "attribute-comp-source-length-guarded",
        Language.PYTHON,
        """\
import asyncio

async def process(dataset, handle) -> None:
    if len(dataset.cases) > 10:
        raise ValueError("too many")
    cases = [case for case in dataset.cases]
    limit = asyncio.Semaphore(4)

    async def one(case) -> None:
        async with limit:
            await handle(case)

    await asyncio.gather(*(one(case) for case in cases))
""",
    ),
    EvaluationCase(
        "annotated-constrained-list",
        Language.PYTHON,
        """\
import asyncio
from typing import Annotated

async def process(items: Annotated[list[str], Field(max_length=10)], handle) -> None:
    limit = asyncio.Semaphore(4)

    async def one(item: str) -> None:
        async with limit:
            await handle(item)

    await asyncio.gather(*(one(item) for item in items))
""",
    ),
    EvaluationCase(
        "fixed-arity-awaited-gather",
        Language.PYTHON,
        """\
import asyncio

async def process(get_a, get_b, handle) -> None:
    pair = await asyncio.gather(get_a(), get_b())
    limit = asyncio.Semaphore(4)

    async def one(item) -> None:
        async with limit:
            await handle(item)

    await asyncio.gather(*(one(item) for item in pair))
""",
    ),
    EvaluationCase(
        "fixed-tuple-annotated-awaited-local",
        Language.PYTHON,
        """\
import asyncio

async def process(fetch_pair, handle) -> None:
    pair: tuple[str, str] = await fetch_pair()
    limit = asyncio.Semaphore(4)

    async def one(item: str) -> None:
        async with limit:
            await handle(item)

    await asyncio.gather(*(one(item) for item in pair))
""",
    ),
    EvaluationCase(
        "self-attribute-comp-source-excluded",
        Language.PYTHON,
        """\
import asyncio

class Runner:
    async def process(self, handle) -> None:
        items = [x for x in self.fixed_pair]
        limit = asyncio.Semaphore(4)

        async def one(item) -> None:
            async with limit:
                await handle(item)

        await asyncio.gather(*(one(item) for item in items))
""",
    ),
    EvaluationCase(
        "classmethod-attribute-comp-source-excluded",
        Language.PYTHON,
        """\
import asyncio

class Runner:
    FIXED = (1, 2)

    @classmethod
    async def process(cls, handle) -> None:
        items = [x for x in cls.FIXED]
        limit = asyncio.Semaphore(4)

        async def one(item) -> None:
            async with limit:
                await handle(item)

        await asyncio.gather(*(one(item) for item in items))
""",
    ),
    EvaluationCase(
        "wait-for-bounded-awaited-call",
        Language.PYTHON,
        """\
import asyncio

async def process(store, handle) -> None:
    due = await asyncio.wait_for(store.list_due(limit=20), timeout=5.0)
    limit = asyncio.Semaphore(4)

    async def one(item) -> None:
        async with limit:
            await handle(item)

    await asyncio.gather(*(one(item) for item in due))
""",
    ),
    EvaluationCase(
        "multiply-bound-shadowed-list-type",
        Language.PYTHON,
        """\
import asyncio

if True:
    list = tuple
else:
    list = tuple

async def process(items: list[str], handle) -> None:
    limit = asyncio.Semaphore(4)

    async def one(item: str) -> None:
        async with limit:
            await handle(item)

    await asyncio.gather(*(one(item) for item in items))
""",
    ),
)


def test_deep_comprehension_chain_and_dag_stay_linear() -> None:
    header = [
        "import asyncio",
        "async def f(handle) -> None:",
        "    limit = asyncio.Semaphore(4)",
        "    async def one(x):",
        "        async with limit:",
        "            await handle(x)",
        "    x0 = [1, 2]",
    ]
    dag = [
        *header,
        *(f"    x{i} = [a for a in x{i - 1} for b in x{i - 1}]" for i in range(1, 25)),
        "    await asyncio.gather(*(one(a) for a in x24))",
    ]
    assert NoEagerAsyncioTaskFanout().check(_CASE_PATH, "\n".join(dag) + "\n") == []

    chain = [
        *header,
        *(f"    x{i} = [a for a in x{i - 1}]" for i in range(1, 400)),
        "    await asyncio.gather(*(one(a) for a in x399))",
    ]
    assert NoEagerAsyncioTaskFanout().check(_CASE_PATH, "\n".join(chain) + "\n") == []


@pytest.mark.parametrize("case", WARNING_CASES, ids=tuple(case.case_id for case in WARNING_CASES))
def test_broad_warning_cases(case: EvaluationCase) -> None:
    findings = NoEagerAsyncioTaskFanout().check(_CASE_PATH, case.source)
    assert len(findings) == (1 if case.expected is ExpectedOutcome.MATCH else 0)
    assert all(finding.severity is Severity.WARNING and not finding.fixes for finding in findings)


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
