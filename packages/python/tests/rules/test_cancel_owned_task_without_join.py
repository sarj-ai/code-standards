from pathlib import Path

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.cancel_owned_task_without_join import CancelOwnedTaskWithoutJoin
from sarj_python_lint.rules.no_unobserved_task_exception import NoUnobservedTaskException


_BASE = "import asyncio\nfrom contextlib import asynccontextmanager\n\n@asynccontextmanager\nasync def lifespan():\n    task = asyncio.create_task(work())\n    try:\n        yield\n    finally:\n        task.cancel()\n"
_GUARDED = _BASE.replace("        task.cancel()", "        if not task.done():\n            task.cancel()")
_FLAG = _BASE.replace("lifespan()", "lifespan(*, drain: bool)")
_JOIN = "await asyncio.gather(task, return_exceptions=True)\n"


CASES = (
    EvaluationCase("cancel-without-join", Language.PYTHON, _BASE, ExpectedOutcome.MATCH),
    EvaluationCase(
        "additional-finalizer", Language.PYTHON, _BASE + "        release_resources()\n", ExpectedOutcome.MATCH
    ),
    EvaluationCase(
        "module-alias",
        Language.PYTHON,
        _BASE.replace("import asyncio", "import asyncio as aio").replace("asyncio.", "aio."),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "task-factory-alias",
        Language.PYTHON,
        _BASE.replace("import asyncio", "from asyncio import create_task as spawn").replace(
            "asyncio.create_task", "spawn"
        ),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "decorator-alias",
        Language.PYTHON,
        _BASE.replace("from contextlib import asynccontextmanager", "import contextlib as ctx").replace(
            "@asynccontextmanager", "@ctx.asynccontextmanager"
        ),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase("await-after-cancel", Language.PYTHON, _BASE + "        await task\n"),
    EvaluationCase(
        "gather-after-cancel", Language.PYTHON, _BASE + "        await asyncio.gather(task, return_exceptions=True)\n"
    ),
    EvaluationCase("wait-after-cancel", Language.PYTHON, _BASE + "        await asyncio.wait([task])\n"),
    EvaluationCase("joined-before-cancel", Language.PYTHON, _GUARDED.replace("    try:", "    await task\n    try:")),
    EvaluationCase(
        "cancel-while-pending",
        Language.PYTHON,
        _GUARDED,
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "cancel-only-on-settled-path", Language.PYTHON, _GUARDED.replace("if not task.done():", "if task.done():")
    ),
    EvaluationCase("join-after-guard-preserves-owner-cancellation", Language.PYTHON, _GUARDED + "        " + _JOIN),
    EvaluationCase(
        "join-while-still-pending",
        Language.PYTHON,
        _GUARDED + "        if not task.done():\n            await task\n",
    ),
    EvaluationCase(
        "join-on-one-path",
        Language.PYTHON,
        _FLAG + "        if drain:\n            " + _JOIN,
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "join-flag-is-always-true",
        Language.PYTHON,
        (_FLAG + "        if drain:\n            " + _JOIN)
        .replace("import asyncio\n", "import asyncio\nfrom typing import Literal\n")
        .replace("drain: bool", "drain: Literal[True]"),
    ),
    EvaluationCase(
        "join-on-every-cancel-path",
        Language.PYTHON,
        _FLAG.replace(
            "        task.cancel()\n",
            "        if drain:\n            task.cancel()\n        if drain:\n            " + _JOIN,
        ),
    ),
    EvaluationCase(
        "taskgroup-owns-settlement",
        Language.PYTHON,
        _GUARDED.replace(
            "    task = asyncio.create_task(work())\n    try:\n        yield\n    finally:\n",
            "    async with asyncio.TaskGroup() as group:\n        task = group.create_task(work())\n        yield\n",
        ),
    ),
    EvaluationCase("cleanup-helper", Language.PYTHON, _BASE + "        await finish_task(task)\n"),
    EvaluationCase(
        "registered-supervision", Language.PYTHON, _BASE.replace("    try:", "    supervisor.add(task)\n    try:")
    ),
    EvaluationCase(
        "done-callback", Language.PYTHON, _BASE.replace("    try:", "    task.add_done_callback(cleanup)\n    try:")
    ),
    EvaluationCase("alias-escape", Language.PYTHON, _BASE.replace("    try:", "    alias = task\n    try:")),
    EvaluationCase(
        "external-task",
        Language.PYTHON,
        _BASE.replace("lifespan()", "lifespan(task)").replace("    task = asyncio.create_task(work())\n", ""),
    ),
    EvaluationCase(
        "ensure-existing-future",
        Language.PYTHON,
        _GUARDED.replace("asyncio.create_task(work())", "asyncio.ensure_future(existing)"),
    ),
    EvaluationCase("shadowed-task-factory", Language.PYTHON, _GUARDED.replace("lifespan()", "lifespan(asyncio)")),
    EvaluationCase(
        "opaque-join-with-shadowed-name",
        Language.PYTHON,
        (_FLAG + "        if drain:\n            " + _JOIN)
        .replace("lifespan(*,", "lifespan(gather, *,")
        .replace("asyncio.gather", "gather")
        .replace("import asyncio\n", "import asyncio\nfrom asyncio import gather\n"),
    ),
    EvaluationCase("unknown-factory", Language.PYTHON, _BASE.replace("asyncio.create_task(work())", "spawn(work())")),
    EvaluationCase("undecorated", Language.PYTHON, _BASE.replace("@asynccontextmanager\n", "")),
    EvaluationCase("other-decorator", Language.PYTHON, _BASE.replace("@asynccontextmanager", "@custom_contextmanager")),
    EvaluationCase(
        "multiple-decorators", Language.PYTHON, _BASE.replace("@asynccontextmanager", "@custom\n@asynccontextmanager")
    ),
    EvaluationCase("rebound-task", Language.PYTHON, _BASE.replace("    try:", "    task = other\n    try:")),
    EvaluationCase(
        "conditional-owner", Language.PYTHON, _BASE.replace("    task =", "    if enabled:\n        task =")
    ),
    EvaluationCase(
        "custom-task-factory", Language.PYTHON, _BASE.replace("    try:", "    loop.set_task_factory(custom)\n    try:")
    ),
    EvaluationCase("mutated-cancel", Language.PYTHON, _BASE.replace("    try:", "    task.cancel = custom\n    try:")),
    EvaluationCase(
        "namespace-mutation",
        Language.PYTHON,
        _BASE.replace("@asynccontextmanager", "asyncio.create_task = custom\n\n@asynccontextmanager"),
    ),
    EvaluationCase(
        "factory-namespace-alias",
        Language.PYTHON,
        _BASE.replace(
            "@asynccontextmanager",
            "from asyncio import create_task as spawn\nspawn.custom = True\n\n@asynccontextmanager",
        ),
    ),
    EvaluationCase(
        "nested-callback",
        Language.PYTHON,
        _BASE.replace("    try:", "    def callback():\n        task.cancel()\n    try:"),
    ),
    EvaluationCase("no-yield", Language.PYTHON, _BASE.replace("        yield", "        await work()")),
    EvaluationCase("invalid-factory-call", Language.PYTHON, _BASE.replace("create_task(work())", "create_task()")),
    EvaluationCase(
        "eager-task", Language.PYTHON, _BASE.replace("create_task(work())", "create_task(work(), eager_start=True)")
    ),
    EvaluationCase(
        "dynamic-eager-task",
        Language.PYTHON,
        _BASE.replace("create_task(work())", "create_task(work(), eager_start=policy)"),
    ),
    EvaluationCase(
        "opaque-task-keywords", Language.PYTHON, _BASE.replace("create_task(work())", "create_task(work(), **options)")
    ),
    EvaluationCase(
        "suppressed",
        Language.PYTHON,
        _GUARDED.replace(
            "task.cancel()", "task.cancel()  # sarj-noqa: SARJ536 -- supervisor settles at process boundary"
        ),
    ),
    EvaluationCase("generated", Language.PYTHON, "# @generated\n" + _BASE),
    EvaluationCase(
        "reflection",
        Language.PYTHON,
        _BASE.replace("@asynccontextmanager", "globals()['asyncio'] = custom\n\n@asynccontextmanager"),
    ),
    EvaluationCase("malformed", Language.PYTHON, "async def lifespan(:"),
)


@pytest.mark.parametrize("case", CASES, ids=tuple(case.case_id for case in CASES))
def test_labeled_cases_probe(case: EvaluationCase) -> None:
    findings = CancelOwnedTaskWithoutJoin().check(Path("app/lifecycle.py"), case.source)
    assert len(findings) == (1 if case.expected is ExpectedOutcome.MATCH else 0)
    assert all(finding.severity is Severity.ERROR and not finding.fixes for finding in findings)


def test_ensure_future_requires_a_new_local_coroutine() -> None:
    source = _BASE.replace(
        "@asynccontextmanager", "async def work():\n    await asyncio.sleep(1)\n\n@asynccontextmanager"
    ).replace("asyncio.create_task", "asyncio.ensure_future")
    assert len(CancelOwnedTaskWithoutJoin().check(Path("app/lifecycle.py"), source)) == 1


def test_repeated_cancel_reports_the_owned_task_once() -> None:
    assert len(CancelOwnedTaskWithoutJoin().check(Path("app/lifecycle.py"), _BASE + "        task.cancel()\n")) == 1


@pytest.mark.parametrize("target", ["task", "task: asyncio.Task[None]"])
def test_reports_only_the_lifecycle_diagnostic(tmp_path: Path, target: str) -> None:
    path = tmp_path / "lifecycle.py"
    source = _GUARDED.replace("task = asyncio.create_task", f"{target} = asyncio.create_task")
    path.write_text(source)
    findings = analyze([CancelOwnedTaskWithoutJoin.id, NoUnobservedTaskException.id], [path], root=tmp_path)
    assert [(finding.code, finding.line, finding.col) for finding in findings] == [("SARJ536", 11, 13)]


def test_custom_factory_keeps_the_outcome_diagnostic(tmp_path: Path) -> None:
    path = tmp_path / "lifecycle.py"
    path.write_text(_GUARDED.replace("    try:", "    loop.set_task_factory(custom)\n    try:"))
    findings = analyze([CancelOwnedTaskWithoutJoin.id, NoUnobservedTaskException.id], [path], root=tmp_path)
    assert [finding.code for finding in findings] == [NoUnobservedTaskException.code]


def test_documented_examples() -> None:
    verify_native_rule(CancelOwnedTaskWithoutJoin, analyze)
