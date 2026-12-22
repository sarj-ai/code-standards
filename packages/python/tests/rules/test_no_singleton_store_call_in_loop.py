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


_LISTING_CONTRACT = _CONTRACT + (
    "    @abc.abstractmethod\n"
    "    async def list_logins(self, user_id: str) -> list[LoginEntry]: ...\n"
    "    @abc.abstractmethod\n"
    "    async def list_page(self, user_id: str, limit: int) -> list[LoginEntry]: ...\n"
)


@pytest.mark.parametrize(
    "body",
    [
        "[Profile(user=item, logins=await store.list_logins(item.id)) for item in items]",
        "{item.id: Profile(await store.get_by_email(item.email)) for item in items}",
        "[(await store.get_by_email(item)) or fallback for item in items]",
        "{**await store.get_by_email(item) for item in items}",
    ],
    ids=["constructor-list", "dictionary-value", "boolean-fallback", "unpacked-dictionary"],
)
def test_reads_nested_in_a_comprehension_element_are_reported(body: str) -> None:
    assert len(_check(body, _LISTING_CONTRACT)) == 1


@pytest.mark.parametrize(
    "body",
    [
        "[Outcome(await store.claim(item)) for item in items]",
        "[[await store.get_by_email(email) for email in FIXED] for item in items]",
        "[(lambda: item, await store.get_by_email(fixed)) for item in items]",
        "[await store.list_page(item.id, 10) for item in items]",
        "[await store.list_by_group(item) for item in items]",
    ],
    ids=["nested-write-result", "inner-bounded-comprehension", "no-item-input", "paged-list", "list-by-attribute"],
)
def test_nested_awaits_without_a_batchable_read_are_skipped(body: str) -> None:
    assert _check(body, _LISTING_CONTRACT) == []


_SKIP_MISSING = """
for item in items:
    try:
        {call}
    except {error}:
        {handler}
"""


@pytest.mark.parametrize("error", ["UserNotFoundError", "errors.NotFoundError", "(KeyError, NotFoundError)"])
def test_a_try_that_only_skips_missing_rows_does_not_isolate_the_read(error: str) -> None:
    body = _SKIP_MISSING.format(call="found.append(await store.get_by_email(item))", error=error, handler="continue")

    assert len(_check(body)) == 1


@pytest.mark.parametrize(
    ("call", "error", "handler"),
    [
        ("await store.record_login(item)", "NotFoundError", "continue"),
        ("found.append(await store.get_by_email(item))", "Exception", "continue"),
        ("found.append(await store.get_by_email(item))", "NotFoundError", "log(item)"),
    ],
    ids=["write", "any-failure", "handled-failure"],
)
def test_other_per_item_handlers_still_isolate_the_call(call: str, error: str, handler: str) -> None:
    assert _check(_SKIP_MISSING.format(call=call, error=error, handler=handler)) == []


@pytest.mark.parametrize("error", ["FileNotFoundError", "ModuleNotFoundError"])
def test_missing_files_and_modules_are_not_missing_rows(error: str) -> None:
    body = _SKIP_MISSING.format(call="found.append(await store.get_by_email(item))", error=error, handler="continue")

    assert _check(body) == []


@pytest.mark.parametrize("peer", ["list_logins_for_users", "list_logins_by_user_ids"])
def test_list_read_with_a_bulk_peer_for_many_owners_is_skipped(peer: str) -> None:
    contract = (
        _LISTING_CONTRACT + f"    async def {peer}(self, user_ids: list[str]) -> dict[str, list[LoginEntry]]: ...\n"
    )

    assert _check("[Profile(await store.list_logins(item.id)) for item in items]", contract) == []


@pytest.mark.parametrize(
    ("parameter", "result", "expected"),
    [
        ("place_call", "CallId", 0),
        ("delete_user", "int", 0),
        ("dispatch", "Receipt", 0),
        ("publish", "MessageId", 0),
        ("budget", "Budget", 0),
        ("get_or_create_user", "User", 0),
        ("read_and_delete", "User", 0),
        ("load_into_warehouse", "Receipt", 0),
        ("start_job", "DocumentLoader", 0),
        ("get_user", "User", 1),
        ("user_loader", "User", 1),
        ("find_user", "User | None", 1),
        ("find_user", "bool | None", 0),
        ("find_user", "'None'", 0),
    ],
)
def test_only_callbacks_named_as_reads_are_reported(parameter: str, result: str, expected: int) -> None:
    source = (
        "from collections.abc import Awaitable, Callable\n\n"
        f"async def run({parameter}: Callable[[UserId], Awaitable[{result}]], items):\n"
        f"    return [await {parameter}(item) for item in items]\n"
    )

    assert len(NoSingletonStoreCallInLoop().check(Path("app/service.py"), source)) == expected


@pytest.mark.parametrize(
    ("alias", "expected"),
    [("UserLookup", 1), ("UserLoader", 1), ("RecordingUploader", 0), ("FileDownloader", 0), ("ButterSpreader", 0)],
)
def test_callback_alias_role_is_a_whole_word(alias: str, expected: int) -> None:
    source = (
        "from collections.abc import Awaitable, Callable\n\n"
        f"type {alias} = Callable[[UserId], Awaitable[User]]\n\n"
        f"async def run(act: {alias} | None, items):\n"
        "    return [await act(item) for item in items]\n"
    )

    assert len(NoSingletonStoreCallInLoop().check(Path("app/service.py"), source)) == expected


def _callback_findings(annotation: str, body: str) -> list[Diagnostic]:
    source = (
        "from collections.abc import Awaitable, Callable, Coroutine\n"
        f"type Lookup = {annotation}\n\n"
        "async def run(lookup: Lookup | None, organization_id: OrganizationId, items):\n"
        f"    {body}\n"
    )
    return NoSingletonStoreCallInLoop().check(Path("app/service.py"), source)


@pytest.mark.parametrize(
    "annotation",
    [
        "Callable[[OrganizationId, UserId], Awaitable[User]]",
        "Callable[[OrganizationId, 'UserId'], Coroutine[None, None, User]]",
    ],
    ids=["awaitable", "coroutine"],
)
def test_callback_that_looks_up_one_identifier_is_reported(annotation: str) -> None:
    [finding] = _callback_findings(annotation, "return [await lookup(organization_id, item) for item in items]")

    assert finding.code == "SARJ710"
    assert "`lookup`" in finding.message


@pytest.mark.parametrize(
    ("annotation", "body"),
    [
        (
            "Callable[[OrganizationId, Sequence[UserId]], Awaitable[list[User]]]",
            "return [await lookup(organization_id, item) for item in items]",
        ),
        (
            "Callable[[OrganizationId, UserId], Awaitable[None]]",
            "for item in items: x = await lookup(organization_id, item)",
        ),
        (
            "Callable[[OrganizationId, UserId], Awaitable[bool]]",
            "return [await lookup(organization_id, item) for item in items]",
        ),
        ("Callable[[OrganizationId, UserId], User]", "return [await lookup(organization_id, item) for item in items]"),
        (
            "Callable[[OrganizationId, bytes], Awaitable[User]]",
            "return [await lookup(organization_id, item) for item in items]",
        ),
        ("Callable[..., Awaitable[User]]", "return [await lookup(organization_id, item) for item in items]"),
        (
            "Callable[[OrganizationId, UserId], Awaitable[User]]",
            "return [await lookup(item, fixed_user) for item in FIXED]",
        ),
        (
            "Callable[[OrganizationId, UserId], Awaitable[User]]",
            "return [await lookup(organization_id, fixed) for item in items]",
        ),
        (
            "Callable[[OrganizationId, UserId], Awaitable[User]]",
            "for item in items: await lookup(organization_id, item)",
        ),
    ],
    ids=[
        "collection",
        "no-result",
        "predicate",
        "synchronous-result",
        "payload",
        "unknown-parameters",
        "bounded",
        "no-item-input",
        "discarded-result",
    ],
)
def test_callbacks_that_are_not_single_row_lookups_are_skipped(annotation: str, body: str) -> None:
    assert _callback_findings(annotation, body) == []


_HELPER_LOOP = "return [await view(store, item) for item in items]"


def _check_helper(helper: str, body: str = _HELPER_LOOP) -> list[Diagnostic]:
    contract = _LISTING_CONTRACT + "    async def list_runs(self, user_id: str, group_id: str) -> list[Run]: ...\n"
    return _check(body, contract + "\n" + dedent(helper))


@pytest.mark.parametrize(
    ("helper", "body"),
    [
        (
            "async def view(store: UserStore, item):\n    return View(item, await store.get_by_email(item.email))",
            _HELPER_LOOP,
        ),
        (
            """
            async def view(store: UserStore, item, *, group_id):
                logins = [login for login in await store.list_logins(item.id) if login.valid]
                return View(logins, await store.list_runs(item.id, group_id))
            """,
            "for item in items:\n    views.append(await view(store, item, group_id=group))",
        ),
        (
            """
            async def view(store: UserStore, item):
                if item.email is None:
                    return None
                return await store.get_by_email(item.email)
            """,
            "return await asyncio.gather(*(view(store, item) for item in items))",
        ),
        (
            """
            async def view(store: UserStore, item):
                contact = item.contact
                return await store.get_by_email(email) if (email := normalized(contact.email)) is not None else None
            """,
            _HELPER_LOOP,
        ),
    ],
    ids=["comprehension", "loop-with-list-reads", "gather-with-guard", "derived-local"],
)
def test_read_behind_a_local_helper_is_reported_at_the_loop(helper: str, body: str) -> None:
    [finding] = _check_helper(helper, body)

    assert "`view` runs once per item" in finding.message
    assert "`UserStore." in finding.message


@pytest.mark.parametrize(
    "body",
    [
        "    return await store.get_by_email(fixed)",
        "    await store.record_login(item)\n    return await store.get_by_email(item)",
        "    await notify(item)\n    return await store.get_by_email(item)",
        "    user = await store.get_by_email(item)\n    if user is None:\n        raise Missing\n    return user",
        "    try:\n        return await store.get_by_email(item)\n    except Exception:\n        return None",
        "    cache[item] = await store.get_by_email(item)\n    return cache[item]",
        "    return [await store.get_by_email(email) for email in item.emails]",
        "    for email in item.emails:\n        await store.get_by_email(email)",
        "    while item.pending:\n        await store.get_by_email(item)",
        "    item = normalize(item)\n    return await store.get_by_email(item)",
        "    return await store.list_page(item.id, 10)",
        "    async with lock:\n        return await store.get_by_email(item)",
        "    async def read():\n        return await store.get_by_email(item)\n    return read",
    ],
    ids=[
        "no-item-read",
        "write",
        "other-await",
        "raises",
        "isolates-failure",
        "memoizes",
        "inner-comprehension",
        "inner-loop",
        "inner-while",
        "rebound-parameter",
        "paged-list",
        "locked",
        "nested-function",
    ],
)
def test_helpers_that_do_more_than_read_the_item_are_skipped(body: str) -> None:
    findings = _check_helper(f"async def view(store: UserStore, item):\n{body}")

    assert [finding for finding in findings if "`view`" in finding.message] == []


@pytest.mark.parametrize(
    ("helper", "call"),
    [
        ("@cached\nasync def view(store: UserStore, item):", "view(store, item)"),
        ("async def view(store: UserStore, *item):", "view(store, item)"),
        ("async def view(store: UserStore, item):", "view(store, *item)"),
        ("async def view(store: UserStore, item):", "view(store, **item)"),
        ("async def view(store: UserStore, item):", "view(store, items)"),
        ("async def view(store: UserStore, item):", "views[0](store, item)"),
    ],
    ids=["decorated", "variadic", "starred-argument", "unpacked-keywords", "same-argument", "unknown-callee"],
)
def test_unproven_helper_calls_are_skipped(helper: str, call: str) -> None:
    source = f"{helper}\n    return await store.get_by_email(item)"

    assert _check_helper(source, f"return [await {call} for item in items]") == []


@pytest.mark.parametrize(("method", "expected"), [("_view", 1), ("view", 0)])
def test_only_private_methods_of_the_same_class_are_followed(method: str, expected: int) -> None:
    source = _CONTRACT + dedent(
        f"""
        class Service:
            def __init__(self, store: UserStore) -> None:
                self.store = store

            async def views(self, items):
                return [await self.{method}(item) for item in items]

            async def {method}(self, item):
                return View(item, await self.store.get_by_email(item.email))
        """
    )

    assert len(NoSingletonStoreCallInLoop().check(Path("app/service.py"), source)) == expected


def test_list_read_scoped_by_a_fixed_identifier_is_reported() -> None:
    contract = _LISTING_CONTRACT + "    async def list_runs(self, user_id: str, group_id: str) -> list[Run]: ...\n"

    assert len(_check("return [await store.list_runs(item.id, group) for item in items]", contract)) == 1
    assert _check("return [await store.list_runs(item.id, item.group) for item in items]", contract) == []
    assert _check("return [await store.list_runs(*item) for item in items]", contract) == []


@pytest.mark.parametrize(
    ("name", "parameter"),
    [
        ("get_many", "keys: tuple[str, ...]"),
        ("get_users_batch", "keys: UserKeys"),
        ("get_by_ids", "keys: frozenset[str]"),
        ("get_users", "keys: set[str]"),
        ("fetch_users_by_id", "keys: AbstractSet[str]"),
        ("find_by_keys", "keys: collections.abc.Set[str]"),
        ("find_by_owner", "keys: Mapping[str, str]"),
        ("load_users", "keys: list[str] | None"),
        ("load_owners", "user_ids: UserIds"),
        ("get_users", "keys: tuple"),
    ],
)
def test_bulk_reads_behind_a_helper_are_skipped(name: str, parameter: str) -> None:
    contract = _CONTRACT + f"    async def {name}(self, {parameter}) -> dict[str, User]: ...\n"
    helper = f"\nasync def load_chunk(store: UserStore, chunk):\n    return await store.{name}(chunk)\n"
    body = "for chunk in batched(items, 500):\n    users.update(await load_chunk(store, chunk))"

    assert _check(body, contract + helper) == []


def test_a_fixed_collection_scope_does_not_make_a_read_bulk() -> None:
    contract = _CONTRACT + "    async def get_user(self, user_id: str, *, group_ids: set[str] | None) -> User: ...\n"
    helper = "\nasync def view(store: UserStore, item):\n    return await store.get_user(item.id, group_ids=GROUPS)\n"

    assert len(_check("return [await view(store, item) for item in items]", contract + helper)) == 1


@pytest.mark.parametrize("annotation", ["set[str]", "tuple[str, ...]", "Collection[str] | None"])
def test_list_read_with_a_collection_sibling_is_skipped(annotation: str) -> None:
    contract = _LISTING_CONTRACT + (
        "    async def list_runs(self, user_id: str, group_id: str) -> list[Run]: ...\n"
        f"    async def list_runs_for_users(self, users: {annotation}, group_id: str) -> list[Run]: ...\n"
    )

    assert _check("return [await store.list_runs(item.id, group) for item in items]", contract) == []


@pytest.mark.parametrize(
    ("member", "call"),
    [
        (
            "async def set_result(self, user_id: str, result: dict[str, str]) -> None: ...",
            "set_result(item.id, item.result)",
        ),
        ("async def save(self, user_id: str, tags: tuple[str, ...]) -> None: ...", "save(item.id, item.tags)"),
        ("async def save(self, user_id: str, data: Mapping[str, str] | None) -> None: ...", "save(item.id, item.data)"),
        ("async def get_config(self, key: tuple[str, str]) -> User: ...", "get_config(item.key)"),
    ],
    ids=["mapping-payload", "tuple-payload", "optional-payload", "composite-key"],
)
def test_direct_calls_with_one_row_in_a_container_are_reported(member: str, call: str) -> None:
    assert len(_check(f"for item in items:\n    await store.{call}", _CONTRACT + f"    {member}\n")) == 1


def test_singular_list_read_with_a_set_sibling_is_still_reported() -> None:
    contract = _LISTING_CONTRACT + (
        "    async def list_runs_for_user(self, user_id: str, group_id: str) -> list[Run]: ...\n"
        "    async def list_runs_for_user_by_state(self, states: set[str]) -> list[Run]: ...\n"
    )

    assert len(_check("return [await store.list_runs_for_user(item.id, group) for item in items]", contract)) == 1


def test_bulk_read_with_a_keyword_only_collection_behind_a_helper_is_skipped() -> None:
    contract = _CONTRACT + "    async def get_users(self, *, keys: set[str]) -> dict[str, User]: ...\n"
    helper = "\nasync def load_chunk(store: UserStore, chunk):\n    return await store.get_users(keys=chunk)\n"
    body = "for chunk in batched(items, 500):\n    users.update(await load_chunk(store, chunk))"

    assert _check(body, contract + helper) == []


_DEPENDENCIES = """
from dataclasses import dataclass

@dataclass(frozen=True, slots=True, kw_only=True)
class Dependencies:
    users: UserStore

@dataclass(frozen=True)
class Loading:
    dependencies: Dependencies
"""


@pytest.mark.parametrize(
    ("parameter", "body"),
    [
        ("deps: Dependencies", "[await deps.users.get_by_email(item) for item in items]"),
        ("loading: Loading", "[await loading.dependencies.users.get_by_email(item) for item in items]"),
        (
            "loading: Loading",
            "deps = loading.dependencies\nawait asyncio.gather(*(deps.users.get_by_email(item) for item in items))",
        ),
        ("deps: Dependencies", "users = deps.users\nfor item in items:\n    await users.record_login(item)"),
        ("store: UserStore", "users = store\nfor item in items:\n    await users.record_login(item)"),
    ],
    ids=["field", "nested-field", "aliased-holder", "aliased-field", "aliased-parameter"],
)
def test_stores_behind_frozen_dataclass_fields_and_aliases_are_reported(parameter: str, body: str) -> None:
    source = _source(body, _CONTRACT + _DEPENDENCIES).replace("store: UserStore, items", f"{parameter}, items")

    [finding] = NoSingletonStoreCallInLoop().check(Path("app/service.py"), source)

    assert "`UserStore." in finding.message


def test_a_method_of_a_frozen_dataclass_reaches_its_own_store_field() -> None:
    method = (
        "    async def run(self, items):\n"
        "        return [await self.dependencies.users.get_by_email(item) for item in items]\n"
    )

    assert len(NoSingletonStoreCallInLoop().check(Path("app/service.py"), _CONTRACT + _DEPENDENCIES + method)) == 1


@pytest.mark.parametrize(
    ("contract", "body"),
    [
        (_DEPENDENCIES.replace("(frozen=True, slots=True, kw_only=True)", ""), ""),
        (_DEPENDENCIES.replace("frozen=True, slots", "frozen=False, slots"), ""),
        (_DEPENDENCIES.replace("from dataclasses", "from other"), ""),
        (_DEPENDENCIES.replace("users: UserStore", "users: object"), ""),
        (_DEPENDENCIES.replace("users: UserStore", "accounts: UserStore"), ""),
        (_DEPENDENCIES, "deps = other(deps)\n"),
        (_DEPENDENCIES, "deps = Dependencies(users=other)\ndeps = replace(deps)\n"),
    ],
    ids=["mutable", "explicitly-mutable", "foreign-decorator", "untyped", "missing-field", "rebound", "reassigned"],
)
def test_unproven_dataclass_receivers_are_skipped(contract: str, body: str) -> None:
    source = _source(
        f"{body}for item in items:\n    await deps.users.record_login(item)", _CONTRACT + contract
    ).replace("store: UserStore, items", "deps: Dependencies, items")

    assert NoSingletonStoreCallInLoop().check(Path("app/service.py"), source) == []


def test_a_bulk_peer_on_a_store_behind_a_dataclass_is_respected() -> None:
    contract = _CONTRACT + "    async def get_by_emails(self, emails: list[str]) -> list[User]: ...\n" + _DEPENDENCIES
    source = _source("[await deps.users.get_by_email(item) for item in items]", contract).replace(
        "store: UserStore, items", "deps: Dependencies, items"
    )

    assert NoSingletonStoreCallInLoop().check(Path("app/service.py"), source) == []


def test_a_store_reached_through_imported_dataclasses_is_reported(tmp_path: Path) -> None:
    package = tmp_path / "app"
    package.mkdir()
    (tmp_path / "pyproject.toml").write_text('[project]\nname="example"\nversion="0.0.0"\n', encoding="utf-8")
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "store.py").write_text(_CONTRACT, encoding="utf-8")
    (package / "deps.py").write_text("from app.store import UserStore\n" + _DEPENDENCIES, encoding="utf-8")
    consumer = package / "service.py"
    consumer.write_text(
        "from app.deps import Loading\n\nasync def run(loading: Loading, items):\n"
        "    deps = loading.dependencies\n"
        "    return [await deps.users.get_by_email(item) for item in items]\n",
        encoding="utf-8",
    )

    [finding] = analyze([NoSingletonStoreCallInLoop.id], [consumer])

    assert (finding.code, finding.line) == ("SARJ710", 5)
