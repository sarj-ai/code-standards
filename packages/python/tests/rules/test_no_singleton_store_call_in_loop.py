from pathlib import Path
from textwrap import dedent, indent
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_singleton_store_call_in_loop import NoSingletonStoreCallInLoop


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic


_CONTRACT = """\
import abc
import asyncio

class _UserReader(abc.ABC):
    @abc.abstractmethod
    async def get_by_email(self, email: str, *, after: str | None = None) -> User | None: ...

class UserStore(_UserReader, abc.ABC):
    @abc.abstractmethod
    async def record_login(self, entry: LoginEntry) -> None: ...
    @abc.abstractmethod
    async def claim(self, user: User) -> User | None: ...
    @abc.abstractmethod
    async def list_by_group(self, group: str) -> list[User]: ...
    @abc.abstractmethod
    async def save_log(self, entries: list[LoginEntry]) -> None: ...
"""

_LOOP = "for item in items:\n    await store.record_login(item)"


def _source(body: str, contract: str = _CONTRACT) -> str:
    return contract + "\nasync def run(store: UserStore, items):\n" + indent(dedent(body), "    ") + "\n"


def _check(body: str, contract: str = _CONTRACT, *, path: Path = Path("app/service.py")) -> list[Diagnostic]:
    return NoSingletonStoreCallInLoop().check(path, _source(body, contract))


def test_reports_discarded_write_among_other_statements() -> None:
    [finding] = _check(
        """
        for item in items:
            prepared = prepare(item)
            await store.record_login(prepared_entry(item, prepared))
            log(item)
        """
    )

    assert finding.code == "SARJ710"
    assert finding.severity is Severity.ERROR
    assert "`UserStore.record_login`" in finding.message
    assert "`record_login_many`" in finding.message


def test_reports_read_whose_result_is_used() -> None:
    [finding] = _check(
        """
        found = []
        for email in items:
            user = await store.get_by_email(email)
            found.append(user)
        return found
        """
    )

    assert "`UserStore.get_by_email`" in finding.message


@pytest.mark.parametrize(
    "body",
    [
        "await asyncio.gather(*(store.get_by_email(item) for item in items), return_exceptions=True)",
        "[await store.get_by_email(item) for item in items]",
        "{item: await store.get_by_email(item) for item in items}",
        "{await store.get_by_email(item) for item in items}",
        "async for item in items:\n    await store.record_login(item)",
    ],
    ids=["gather", "list", "dictionary", "set", "async-for"],
)
def test_repeated_awaits_include_comprehensions_and_async_iteration(body: str) -> None:
    assert len(_check(body)) == 1


@pytest.mark.parametrize(
    "body",
    [
        "async with asyncio.TaskGroup() as group:\n    for item in items:\n        group.create_task(store.record_login(item))",
        "async with asyncio.TaskGroup() as group:\n    tasks = [group.create_task(store.get_by_email(item)) for item in items]",
        "async with asyncio.TaskGroup() as group:\n    tasks = []\n    for item in items:\n        tasks.append(group.create_task(store.record_login(item)))",
        "tasks = [asyncio.create_task(store.get_by_email(item)) for item in items]",
        "for item in items:\n    asyncio.create_task(coro=store.record_login(item))",
    ],
    ids=[
        "task-group-loop-write",
        "task-group-comp-read",
        "task-group-append-write",
        "create-task-comp-read",
        "create-task-kwarg-write",
    ],
)
def test_task_group_and_create_task_fanout_are_reported(body: str) -> None:
    assert len(_check(body)) == 1


@pytest.mark.parametrize(
    "body",
    [
        "async with other_group() as group:\n    for item in items:\n        group.create_task(store.record_login(item))",
        "from other import asyncio\nasync with asyncio.TaskGroup() as group:\n    for item in items:\n        group.create_task(store.record_login(item))",
        "from other import asyncio\ntasks = [asyncio.create_task(store.get_by_email(item)) for item in items]",
    ],
    ids=["non-task-group", "shadowed-task-group", "shadowed-create-task"],
)
def test_unproven_task_schedulers_are_skipped(body: str) -> None:
    assert _check(body) == []


def test_imported_gather_alias_has_stdlib_provenance() -> None:
    body = "await fan_out(*(store.get_by_email(item) for item in items))"

    assert len(_check(body, _CONTRACT + "from asyncio import gather as fan_out\n")) == 1


@pytest.mark.parametrize(
    "prefix",
    ["asyncio = proxy", "asyncio.gather = replacement", "from other import asyncio"],
    ids=["local-shadow", "mutation", "other-module"],
)
def test_unproven_gather_is_skipped(prefix: str) -> None:
    assert _check(f"{prefix}\nawait asyncio.gather(*(store.get_by_email(item) for item in items))") == []


def test_injected_store_resolves_inherited_singleton() -> None:
    source = _CONTRACT + dedent(
        """
        class Service:
            def __init__(self, store: UserStore):
                self.store = store

            async def load(self, items):
                return [await self.store.get_by_email(item) for item in items]
        """
    )

    [finding] = NoSingletonStoreCallInLoop().check(Path("app/service.py"), source)

    assert "`UserStore.get_by_email`" in finding.message


@pytest.mark.parametrize(
    ("singleton", "peer"),
    [
        ("record_login", "record_login_many"),
        ("record_login", "record_logins"),
        ("get_by_email", "get_many_by_email"),
        ("get_by_email", "get_by_emails"),
        ("record_login", "bulk_record_login"),
    ],
)
def test_declared_bulk_members_take_the_call_out_of_scope(singleton: str, peer: str) -> None:
    contract = _CONTRACT + f"    async def {peer}(self, values: list[str]) -> None: ...\n"

    assert _check(f"for item in items:\n    await store.{singleton}(item)", contract) == []


@pytest.mark.parametrize(
    "body",
    [
        "for item in items:\n    try:\n        await store.record_login(item)\n    except ValueError:\n        log(item)",
        _LOOP + "\n    if item.done: break",
        _LOOP + "\n    if item.done: return",
        _LOOP + "\n    if item.done: raise ValueError(item)",
        _LOOP + "\nelse:\n    log(items)",
        "[await store.get_by_email(item) for item in items if eligible(item)]",
        "[await store.get_by_email(item) for group in items for item in group]",
        "for item in items:\n    result = await store.claim(item)\n    if result: start(result)",
        "for item in items:\n    await store.record_login(fixed)",
    ],
    ids=["try", "break", "return", "raise", "else", "filter", "nested-generators", "write-result", "no-item-input"],
)
def test_iteration_isolation_and_workflow_boundaries(body: str) -> None:
    assert _check(body) == []


@pytest.mark.parametrize(
    ("prefix", "iterable"),
    [
        ("", "('a', 'b')"),
        ("", "range(3)"),
        ("", "range(_MAX)"),
        ("", "_DEFAULTS"),
        ("", "list(Language)"),
        ("cohorts = [a] if flag else [a, b]", "cohorts"),
    ],
    ids=["tuple", "constant-range", "named-range", "constant-name", "enum-wrapper", "conditional-literal"],
)
def test_bounded_iteration_is_skipped(prefix: str, iterable: str) -> None:
    contract = _CONTRACT + "\nfrom enum import Enum\nclass Language(Enum):\n    EN = 'en'\n"
    body = f"{prefix}\nfor item in {iterable}:\n    await store.record_login(item)".lstrip()

    assert _check(body, contract) == []


def test_bounded_literal_ignores_bindings_with_the_same_name_in_other_scopes() -> None:
    contract = (
        _CONTRACT + "\ndef prepare():\n    cohorts = list(dynamic())\n    cohorts.append('x')\n    return cohorts\n"
    )
    body = "cohorts = [a] if flag else [a, b]\nawait asyncio.gather(*(store.get_by_email(item) for item in cohorts))"

    assert _check(body, contract) == []


@pytest.mark.parametrize(
    "mutation",
    ["pending.append(item)", "pending.extend(item)", "pending[index] = item"],
    ids=["append", "extend", "subscript-write"],
)
def test_mutated_local_iterable_remains_a_candidate(mutation: str) -> None:
    body = f"pending = ['existing']\nfor item in items:\n    {mutation}\nfor item in pending:\n    await store.record_login(item)"

    assert len(_check(body)) == 1


def test_carried_argument_defers_read_batching() -> None:
    body = "previous = None\nfor item in items:\n    previous = await store.get_by_email(item, after=previous)"

    assert _check(body) == []


@pytest.mark.parametrize("expression", ["store.list_by_group(item)", "store.save_log([item])"])
def test_multi_row_operations_are_excluded(expression: str) -> None:
    assert _check(f"for item in items:\n    await {expression}") == []


@pytest.mark.parametrize(
    "annotation_contract",
    [
        _CONTRACT + "\nUserStore = replacement\n",
        _CONTRACT.replace("class UserStore(_UserReader, abc.ABC)", "class UserStore(_UserReader, OtherStore)"),
        _CONTRACT.replace("class UserStore(", "class Collaborator(") + "\nUserStore = Collaborator\n",
        _CONTRACT.replace("class UserStore(_UserReader, abc.ABC)", "class UserStore(_UserReader, Other.ABC)"),
    ],
    ids=["rebound-class", "unseen-parent", "unproven-alias", "unproven-marker"],
)
def test_unknown_store_surfaces_are_skipped(annotation_contract: str) -> None:
    assert _check(_LOOP, annotation_contract) == []


def test_only_the_inner_loop_supplies_the_repeated_target() -> None:
    body = (
        "for group in items:\n"
        "    for item in group.members:\n"
        "        await store.record_login(item)\n"
        "    for item in ('fixed-a', 'fixed-b'):\n"
        "        await store.record_login(group)\n"
    )

    [finding] = _check(body)

    assert finding.line == _source(body).splitlines().index("            await store.record_login(item)") + 1


def test_test_and_generated_paths_are_outside_the_rule() -> None:
    assert _check(_LOOP, path=Path("tests/test_service.py")) == []
    assert _check(_LOOP, "# Generated file. Do not edit.\n" + _CONTRACT) == []


def test_exact_suppression_preserves_per_item_durability() -> None:
    assert _check(_LOOP + "  # sarj-noqa: SARJ710 -- each login commits before the next item") == []


def test_imported_store_contract_is_resolved_without_importing_application(tmp_path: Path) -> None:
    package = tmp_path / "app"
    package.mkdir()
    (tmp_path / "pyproject.toml").write_text('[project]\nname="example"\nversion="0.0.0"\n', encoding="utf-8")
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "store.py").write_text(_CONTRACT + "\nraise RuntimeError('source-only consumer')\n", encoding="utf-8")
    consumer = package / "service.py"
    consumer.write_text(_source(_LOOP, "from app.store import UserStore\n"), encoding="utf-8")

    [finding] = analyze([NoSingletonStoreCallInLoop.id], [consumer])

    assert (finding.code, finding.line) == ("SARJ710", 5)


def test_native_examples() -> None:
    verify_native_rule(NoSingletonStoreCallInLoop, analyze)


def _case_id(case: EvaluationCase) -> str:
    return case.case_id


@pytest.mark.parametrize(
    "case",
    [
        EvaluationCase("malformed-source", Language.PYTHON, "async def ("),
        EvaluationCase("unknown-store", Language.PYTHON, _source(_LOOP, "").replace("store: UserStore", "store")),
        EvaluationCase("singleton-write", Language.PYTHON, _source(_LOOP), ExpectedOutcome.MATCH),
    ],
    ids=_case_id,
)
def test_labeled_boundaries(case: EvaluationCase) -> None:
    findings = NoSingletonStoreCallInLoop().check(Path("app/service.py"), case.source)

    assert bool(findings) is (case.expected is ExpectedOutcome.MATCH)


def test_singular_list_read_in_loop_is_reported_when_no_plural_bulk_peer_exists() -> None:
    source = (
        "from abc import ABC, abstractmethod\n\n"
        "class InviteStore(ABC):\n"
        "    @abstractmethod\n"
        "    async def list_live_for_email(self, email: str) -> list[str]: ...\n\n"
        "async def check(store: InviteStore, users: list[str]) -> list[str]:\n"
        "    pending = []\n"
        "    for email in users:\n"
        "        if await store.list_live_for_email(email):\n"
        "            continue\n"
        "        pending.append(email)\n"
        "    return pending\n"
    )
    [finding] = NoSingletonStoreCallInLoop().check(Path("app/service.py"), source)
    assert finding.code == "SARJ710"
    assert "list_live_for_emails" in finding.message


def test_singular_list_read_stays_silent_when_plural_bulk_peer_exists() -> None:
    source = (
        "from abc import ABC, abstractmethod\n"
        "from collections.abc import Sequence\n\n"
        "class InviteStore(ABC):\n"
        "    @abstractmethod\n"
        "    async def list_live_for_email(self, email: str) -> list[str]: ...\n"
        "    @abstractmethod\n"
        "    async def list_live_for_emails(self, emails: Sequence[str]) -> dict[str, list[str]]: ...\n\n"
        "async def check(store: InviteStore, users: list[str]) -> list[str]:\n"
        "    pending = []\n"
        "    for email in users:\n"
        "        if await store.list_live_for_email(email):\n"
        "            continue\n"
        "        pending.append(email)\n"
        "    return pending\n"
    )
    assert NoSingletonStoreCallInLoop().check(Path("app/service.py"), source) == []
