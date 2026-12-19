from pathlib import Path
from textwrap import indent
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.rule_base import Severity, is_suppressed
from sarj_python_lint.rules.service_singleton_delegates_to_bulk import ServiceSingletonDelegatesToBulk
from sarj_python_lint.rules.store_get_delegates_to_bulk_read import StoreGetDelegatesToBulkRead


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic, RuleExample


PATH = Path("app/user_store.py")

_UPSERTS = """class UserStore:
    async def upsert(self, data: UserInput) -> User:
        return await self.write_one(data)
    async def upsert_many(self, rows: list[UserInput]) -> list[User]:
        return await self.write_batch(rows)
"""


def test_upsert_uses_bulk_as_the_canonical_primitive() -> None:
    findings = _check(_UPSERTS)
    assert len(findings) == 1
    assert findings[0].line == 2
    assert "upsert_many" in findings[0].message


@pytest.mark.parametrize(
    "body",
    [
        "return (await self.upsert_many([data]))[0]",
        "rows = await self.upsert_many([data])\n        return rows[0]",
        "rows = await self.upsert_many(rows=[data])\n        return rows[0]",
    ],
)
def test_single_upsert_delegates_without_duplicate_write_path(body: str) -> None:
    assert _check(_UPSERTS.replace("return await self.write_one(data)", body)) == []


@pytest.mark.parametrize(
    "body",
    [
        "return (await self.upsert_many([other]))[0]",
        "return (await self.upsert_many([data, other]))[0]",
        "return self.upsert_many([data])",
        "if False:\n            return (await self.upsert_many([data]))[0]\n        return await self.write_one(data)",
    ],
)
def test_upsert_delegation_preserves_the_same_command(body: str) -> None:
    assert len(_check(_UPSERTS.replace("return await self.write_one(data)", body))) == 1


def test_bulk_upsert_must_not_be_a_loop_over_singletons() -> None:
    source = _UPSERTS.replace("return await self.write_batch(rows)", "return [await self.upsert(row) for row in rows]")
    assert len(_check(source)) == 1


def test_mutual_upsert_delegation_does_not_satisfy_canonical_write_contract() -> None:
    source = _UPSERTS.replace(
        "return await self.write_one(data)", "return (await self.upsert_many([data]))[0]"
    ).replace("return await self.write_batch(rows)", "return [await self.upsert(row) for row in rows]")
    assert len(_check(source)) == 1


@pytest.mark.parametrize("delegates", [False, True], ids=["distinct-lock-contract", "cycle-with-lock"])
def test_upsert_retains_distinct_locking_without_accepting_a_delegation_cycle(delegates: bool) -> None:
    write = "return (await self.upsert_many([data]))[0]" if delegates else "return await self.write_one(data)"
    source = _UPSERTS.replace(
        "return await self.write_one(data)", f"async with self.lock:\n            {write}"
    ).replace("return await self.write_batch(rows)", "return [await self.upsert(row) for row in rows]")
    assert len(_check(source)) == int(delegates)


@pytest.mark.parametrize(
    "replacement",
    [
        ("list[UserInput]", "list[OtherInput]"),
        ("list[User]", "list[Other]"),
        ("async def upsert_many", "def upsert_many"),
        ("rows: list[UserInput]", "rows: list[UserInput], tenant: str"),
    ],
    ids=["different-input", "different-output", "sync-mismatch", "extra-context"],
)
def test_upsert_signatures_must_prove_compatible_models(replacement: tuple[str, str]) -> None:
    assert _check(_UPSERTS.replace(*replacement)) == []


@pytest.mark.parametrize(
    "body",
    [
        "command = data\n        return (await self.upsert_many([command]))[0]",
        "batch = [data]\n        return (await self.upsert_many(batch))[0]",
        "command: UserInput = data\n        batch = (command,)\n        return (await self.upsert_many(batch))[0]",
        "command = data\n        data = other\n        return (await self.upsert_many([command]))[0]",
        "data.name = name\n        return (await self.upsert_many([data]))[0]",
        "batch = [data]\n        rows = await self.upsert_many(batch)\n        del batch\n        return rows[0]",
        "batch = [data]\n        other = [data]\n        other[0] = replacement\n        return (await self.upsert_many(batch))[0]",
        "command = data\n        del data\n        return (await self.upsert_many([command]))[0]",
        "data.fields += fields\n        return (await self.upsert_many([data]))[0]",
    ],
    ids=[
        "command",
        "batch",
        "annotated-chain",
        "captured-command",
        "model-field",
        "after-delegation",
        "other-batch",
        "deleted-original-binding",
        "augmented-model-field",
    ],
)
def test_stable_aliases_preserve_original_upsert_command(body: str) -> None:
    assert _check(_UPSERTS.replace("return await self.write_one(data)", body)) == []


@pytest.mark.parametrize(
    "body",
    [
        "data = other\n        return (await self.upsert_many([data]))[0]",
        "command = other\n        return (await self.upsert_many([command]))[0]",
        "batch = [data]\n        batch = []\n        return (await self.upsert_many(batch))[0]",
        "batch = [data]\n        batch[0] = other\n        return (await self.upsert_many(batch))[0]",
        "batch = [data]\n        alias = batch\n        alias[0] = other\n        return (await self.upsert_many(batch))[0]",
        "batch = [data]\n        batch += [other]\n        return (await self.upsert_many(batch))[0]",
        "batch = [data]\n        alias = batch\n        alias += [other]\n        return (await self.upsert_many(batch))[0]",
        "batch = [data]\n        del batch[0]\n        return (await self.upsert_many(batch))[0]",
    ],
    ids=[
        "rebound-command",
        "wrong-command",
        "rebound-batch",
        "subscript",
        "mutated-alias",
        "augmented",
        "augmented-alias",
        "deletion",
    ],
)
def test_rebound_and_mutated_aliases_do_not_prove_upsert_delegation(body: str) -> None:
    assert len(_check(_UPSERTS.replace("return await self.write_one(data)", body))) == 1


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (
            (
                "batch = (data,)\n        alias = batch\n        alias += (other,)\n"
                "        return (await self.upsert_many(batch))[0]"
            ),
            0,
        ),
        (
            "batch = (data,)\n        batch += (other,)\n        return (await self.upsert_many(batch))[0]",
            1,
        ),
        (
            (
                "batch = (data,)\n        alias = batch\n        alias += (other,)\n"
                "        return (await self.upsert_many(alias))[0]"
            ),
            1,
        ),
        (
            (
                "batch = [data]\n        alias = batch\n        alias += [other]\n"
                "        return (await self.upsert_many(batch))[0]"
            ),
            1,
        ),
        (
            (
                "batch = (data,)\n        alias = batch\n        alias = [data]\n        alias += [other]\n"
                "        return (await self.upsert_many(batch))[0]"
            ),
            0,
        ),
    ],
    ids=["tuple-alias", "tuple-rebound", "rebound-alias", "shared-list", "independent-list"],
)
def test_augmented_tuple_aliases_rebind_without_mutating_other_references(body: str, expected: int) -> None:
    upserts = _UPSERTS.replace("rows: list[UserInput]", "rows: Sequence[UserInput]")
    source = f"from collections.abc import Sequence\n{upserts}"
    assert len(_check(source.replace("return await self.write_one(data)", body))) == expected


def _check(source: str, path: Path = PATH) -> list[Diagnostic]:
    return StoreGetDelegatesToBulkRead().check(path, source)


@pytest.mark.parametrize(
    "example",
    tuple(StoreGetDelegatesToBulkRead.public_examples().values()),
    ids=tuple(StoreGetDelegatesToBulkRead.public_examples()),
)
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:
    assert len(_check(example.focus_source, Path(example.focus_path))) == example.expected_count


def test_flags_compatible_async_get_and_get_many() -> None:
    source = """class UserStore:
    async def get(self, user_id: UserId) -> User | None:
        return await self.query_one(user_id)

    async def get_many(self, user_ids: list[UserId]) -> list[User]:
        return await self.query_many(user_ids)
"""

    diagnostics = _check(source)

    assert len(diagnostics) == 1
    assert diagnostics[0].line == 2
    assert diagnostics[0].severity is Severity.ERROR
    assert "signatures suggest" in diagnostics[0].message


def test_flags_compatible_get_by_ids_mapping() -> None:
    source = """class UserStore:
    async def get(self, user_id: UserId) -> User | None:
        return await self.query_one(user_id)

    async def get_by_ids(self, user_ids: list[UserId]) -> dict[UserId, User]:
        return await self.query_many(user_ids)
"""

    diagnostics = _check(source)

    assert len(diagnostics) == 1
    assert "and `get_by_ids` expose the same keyed read" in diagnostics[0].message


@pytest.mark.parametrize(
    "projection",
    [
        "rows = await self.get_many([user_id])\n        return rows[0] if rows else None",
        "rows = await self.get_by_ids([user_id])\n        return rows.get(user_id)",
        "rows = await self.get_many([*[user_id]])\n        return rows[0] if rows else None",
        "rows = await self.get_many([*(user_id,)])\n        return rows[0] if rows else None",
        "rows = await self.get_many([*[], user_id])\n        return rows[0] if rows else None",
    ],
)
def test_allows_singleton_delegation(projection: str) -> None:
    bulk_name = "get_by_ids" if "get_by_ids" in projection else "get_many"
    bulk_result = "dict[UserId, User]" if bulk_name == "get_by_ids" else "list[User]"
    source = f"""class UserStore:
    async def get(self, user_id: UserId) -> User | None:
        {projection}

    async def {bulk_name}(self, user_ids: list[UserId]) -> {bulk_result}:
        return await self.query_many(user_ids)
"""

    assert _check(source) == []


@pytest.mark.parametrize(
    "delegation",
    [
        "await self.get_many([user_id])",
        "await self.get_many(user_ids=[user_id])",
        "await self.get_many((user_id,))",
        "await self.get_many(keys)",
        "await cls.get_many([user_id])",
    ],
)
def test_allows_any_direct_call_to_the_bulk_sibling(delegation: str) -> None:
    receiver = "cls" if delegation.startswith("await cls") else "self"
    decorator = "    @classmethod\n" if receiver == "cls" else ""
    source = f"""class UserStore:
{decorator}    async def get({receiver}, user_id: UserId) -> User | None:
        keys = [user_id]
        rows = {delegation}
        return rows[0] if rows else None

{decorator}    async def get_many({receiver}, user_ids: list[UserId]) -> list[User]:
        return await {receiver}.query_many(user_ids)
"""

    assert _check(source) == []


def test_ignores_singleton_contract_with_cache_specific_access() -> None:
    source = """class UserStore:
    async def get(self, user_id: UserId) -> User | None:
        if user_id in self.cache:
            return self.cache[user_id]
        return await self.query_one(user_id)

    async def get_many(self, user_ids: list[UserId]) -> list[User]:
        return await self.query_many(user_ids)
"""

    assert _check(source) == []


def test_ignores_conditional_expression_singleton_contract() -> None:
    source = """class UserStore:
    async def get(self, user_id: UserId) -> User | None:
        return self.cache[user_id] if user_id in self.cache else await self.query_one(user_id)

    async def get_many(self, user_ids: list[UserId]) -> list[User]:
        return await self.query_many(user_ids)
"""

    assert _check(source) == []


def test_flags_missing_row_branch_when_contracts_are_otherwise_compatible() -> None:
    source = """class UserStore:
    async def get(self, tenant: TenantId, user_id: UserId) -> User | None:
        row = await self.query_one(tenant, user_id)
        if row is None:
            return None
        return row

    async def get_many(self, tenant: TenantId, user_ids: list[UserId]) -> dict[UserId, User]:
        rows = await self.query_many(tenant, user_ids)
        return {row.id: row for row in rows}
"""

    assert len(_check(source)) == 1


def test_ignores_mismatched_shared_context_parameters() -> None:
    source = """class UserStore:
    async def get(self, tenant: TenantId, user_id: UserId) -> User | None:
        return await self.query_one(tenant, user_id)

    async def get_many(self, account: TenantId, user_ids: list[UserId]) -> dict[UserId, User]:
        return await self.query_many(account, user_ids)
"""

    assert _check(source) == []


def test_ignores_bulk_implementation_that_calls_get() -> None:
    source = """class UserStore:
    async def get(self, user_id: UserId) -> User | None:
        return await self.query_one(user_id)

    async def get_many(self, user_ids: list[UserId]) -> list[User]:
        return [user for user_id in user_ids if (user := await self.get(user_id))]
"""

    assert _check(source) == []


@pytest.mark.parametrize(
    ("singleton_key", "bulk_key", "singleton_result", "bulk_result"),
    [
        ("UserId", "str", "User | None", "list[User]"),
        ("UserId", "UserId", "Admin | None", "list[User]"),
        ("UserId", "UserId", "User", "list[User]"),
        ("UserId", "UserId", "User | None", "Sequence[User]"),
    ],
)
def test_ignores_incompatible_signatures(
    singleton_key: str,
    bulk_key: str,
    singleton_result: str,
    bulk_result: str,
) -> None:
    source = f"""class UserStore:
    async def get(self, user_id: {singleton_key}) -> {singleton_result}:
        return await self.query_one(user_id)

    async def get_many(self, user_ids: list[{bulk_key}]) -> {bulk_result}:
        return await self.query_many(user_ids)
"""

    assert _check(source) == []


@pytest.mark.parametrize(
    "source",
    [
        "class UserStore:\n    async def get(self, user_id: UserId) -> User | None: ...\n",
        "class UserStore:\n    @abstractmethod\n    async def get(self, user_id: UserId) -> User | None: ...\n\n    async def get_many(self, user_ids: list[UserId]) -> list[User]: ...\n",
        "class UserStore:\n    async def get(self, user_id: UserId) -> User | None: return None\n\n    def get_many(self, user_ids: list[UserId]) -> list[User]: return []\n",
        "def get(user_id: UserId) -> User | None: return None\ndef get_many(user_ids: list[UserId]) -> list[User]: return []\n",
    ],
)
def test_ignores_non_concrete_or_non_owned_pairs(source: str) -> None:
    assert _check(source) == []


@pytest.mark.parametrize(
    "path",
    [
        Path("tests/test_user_store.py"),
        Path("app/user_service.py"),
        Path("generated/user_store.py"),
    ],
    ids=("test", "non-store", "generated"),
)
def test_ignores_excluded_paths(path: Path) -> None:
    source = """class UserStore:
    async def get(self, user_id: UserId) -> User | None:
        return await self.query_one(user_id)
    async def get_many(self, user_ids: list[UserId]) -> list[User]:
        return await self.query_many(user_ids)
"""

    assert _check(source, path) == []


def test_exact_suppression_applies_on_reported_method_line() -> None:
    source = """class UserStore:
    async def get(self, user_id: UserId) -> User | None:  # sarj-noqa: SARJ421 — singleton uses a locking read
        return await self.query_one(user_id)
    async def get_many(self, user_ids: list[UserId]) -> list[User]:
        return await self.query_many(user_ids)
"""

    diagnostic = _check(source)[0]

    assert is_suppressed(source.splitlines(), diagnostic.line, diagnostic.code)


def test_malformed_source_is_ignored() -> None:
    assert _check("class UserStore:\n  async def get(") == []


def test_common_private_read_helper_is_already_one_canonical_path() -> None:
    source = """class UserStore:
    async def get(self, user_id: UserId) -> User | None:
        rows = await self._read([user_id])
        return rows.get(user_id)

    async def get_many(self, user_ids: list[UserId]) -> dict[UserId, User]:
        return await self._read(user_ids)
"""
    assert _check(source) == []


@pytest.mark.parametrize(
    "singleton_body",
    [
        "return await self.query_one(user_id, for_update=True)",
        "return await self.query_one('SELECT * FROM users FOR UPDATE', user_id)",
        "async with self.db.transaction():\n            return await self.query_one(user_id)",
        "return await self.query_one(user_id, prepare=False)",
    ],
)
def test_distinct_singleton_access_semantics_are_not_assumed_equivalent(singleton_body: str) -> None:
    source = f"""class UserStore:
    async def get(self, user_id: UserId) -> User | None:
        {singleton_body}

    async def get_many(self, user_ids: list[UserId]) -> list[User]:
        return await self.query_many(user_ids)
"""
    assert _check(source) == []


def test_operational_decorator_mismatch_is_not_assumed_equivalent() -> None:
    source = """class UserStore:
    @read_your_writes
    async def get(self, user_id: UserId) -> User | None:
        return await self.query_one(user_id)

    async def get_many(self, user_ids: list[UserId]) -> list[User]:
        return await self.query_many(user_ids)
"""
    assert _check(source) == []


def test_multi_statement_not_implemented_stub_is_not_concrete() -> None:
    source = """class UserStore:
    async def get(self, user_id: UserId) -> User | None:
        message = "not implemented"
        raise NotImplementedError(message)

    async def get_many(self, user_ids: list[UserId]) -> list[User]:
        return await self.query_many(user_ids)
"""
    assert _check(source) == []


def test_same_python_type_with_different_key_domains_is_not_compatible() -> None:
    source = """class UserStore:
    async def get(self, email: str) -> User | None:
        return await self.query_by_email(email)

    async def get_many(self, user_ids: list[str]) -> list[User]:
        return await self.query_by_ids(user_ids)
"""
    assert _check(source) == []


def test_non_store_class_in_store_module_is_not_owned() -> None:
    source = """class UserRepository:
    async def get(self, user_id: UserId) -> User | None:
        return await self.query_one(user_id)

    async def get_many(self, user_ids: list[UserId]) -> list[User]:
        return await self.query_many(user_ids)
"""
    assert _check(source) == []


def test_flags_independent_singleton_and_exact_many_write_paths() -> None:
    source = """class TaskStore:
    async def set_to_failed(self, task_id: str) -> Task:
        return await self._update_status(task_id, TaskStatus.FAILED)

    async def set_many_to_failed(self, task_ids: Collection[str]) -> None:
        await self._update_many(task_ids, TaskStatus.FAILED)
"""

    diagnostics = _check(source, Path("app/task_store.py"))

    assert len(diagnostics) == 1
    assert diagnostics[0].line == 2
    assert "set_to_failed" in diagnostics[0].message
    assert "set_many_to_failed" in diagnostics[0].message


def test_flags_independent_specialized_status_write_path() -> None:
    source = """class TaskStore:
    async def set_to_failed(self, task_id: str) -> Task:
        return await self._update_status(task_id, TaskStatus.FAILED)

    async def set_many_to_status(
        self, task_ids: collections.abc.Collection[str], status: TaskStatus
    ) -> list[Task]:
        return await self._update_many(task_ids, status)
"""

    diagnostics = _check(source, Path("app/task_store.py"))

    assert len(diagnostics) == 1
    assert "set_many_to_status" in diagnostics[0].message


def test_allows_status_singletons_to_reach_bulk_through_thin_helper() -> None:
    source = """class TaskStore:
    async def _set_to_status(self, task_id: str, status: TaskStatus) -> Task:
        rows = await self.set_many_to_status([task_id], status)
        return rows[0]

    async def set_to_failed(self, task_id: str) -> Task:
        return await self._set_to_status(task_id, TaskStatus.FAILED)

    async def set_many_to_status(
        self, task_ids: Collection[str], status: TaskStatus
    ) -> list[Task]:
        return await self._update_many(task_ids, status)
"""

    assert _check(source, Path("app/task_store.py")) == []


def test_allows_direct_single_result_projection_from_bulk() -> None:
    source = """class TaskStore:
    async def set_to_failed(self, task_id: str) -> Task:
        return (await self.set_many_to_status([task_id], TaskStatus.FAILED))[0]

    async def set_many_to_status(
        self, task_ids: Collection[str], status: TaskStatus
    ) -> list[Task]:
        return await self._update_many(task_ids, status)
"""

    assert _check(source, Path("app/task_store.py")) == []


def test_flags_inverted_many_write_that_loops_over_singletons() -> None:
    source = """class TaskStore:
    async def set_to_failed(self, task_id: str) -> Task:
        return await self._update_status(task_id, TaskStatus.FAILED)

    async def set_many_to_failed(self, task_ids: Collection[str]) -> None:
        for task_id in task_ids:
            await self.set_to_failed(task_id)
"""

    assert len(_check(source, Path("app/task_store.py"))) == 1


def test_shared_scalar_write_helper_does_not_prove_bulk_canonicalization() -> None:
    source = """class TaskStore:
    async def set_to_failed(self, task_id: str) -> Task:
        return await self._update_status(task_id, TaskStatus.FAILED)

    async def set_many_to_failed(self, task_ids: Collection[str]) -> None:
        await self._update_status(task_ids, TaskStatus.FAILED)
"""

    assert len(_check(source, Path("app/task_store.py"))) == 1


@pytest.mark.parametrize(
    "bulk_signature",
    [
        "task_ids: Collection[int], status: TaskStatus",
        "emails: Collection[str], status: TaskStatus",
        "task_ids: Collection[str], state: OtherStatus",
        "task_id: str, status: TaskStatus",
    ],
)
def test_ignores_incompatible_status_write_contracts(bulk_signature: str) -> None:
    source = f"""class TaskStore:
    async def set_to_failed(self, task_id: str) -> Task:
        return await self._update_status(task_id, TaskStatus.FAILED)

    async def set_many_to_status(self, {bulk_signature}) -> list[Task]:
        return await self._update_many()
"""

    assert _check(source, Path("app/task_store.py")) == []


def test_all_status_wrappers_must_delegate_to_parameterized_bulk() -> None:
    source = """class TaskStore:
    async def set_to_failed(self, task_id: str) -> Task:
        return await self._update_status(task_id, TaskStatus.FAILED)

    async def set_many_to_failed(self, task_ids: Collection[str]) -> None:
        await self._update_many(task_ids, TaskStatus.FAILED)

    async def set_many_to_status(
        self, task_ids: Collection[str], status: TaskStatus
    ) -> list[Task]:
        return await self._update_many(task_ids, status)
"""

    diagnostics = _check(source, Path("app/task_store.py"))

    assert len(diagnostics) == 2
    assert {diagnostic.line for diagnostic in diagnostics} == {2, 5}


def test_abstract_parameterized_bulk_still_requires_concrete_wrappers_to_delegate() -> None:
    source = """import abc
class TaskStore:
    async def set_to_failed(self, task_id: str) -> Task:
        return await self._update_status(task_id, TaskStatus.FAILED)

    async def set_many_to_failed(self, task_ids: Collection[str]) -> None:
        await self._update_many(task_ids, TaskStatus.FAILED)

    @abc.abstractmethod
    async def set_many_to_status(
        self, task_ids: Collection[str], status: TaskStatus
    ) -> list[Task]:
        raise NotImplementedError
"""

    assert len(_check(source, Path("app/task_store.py"))) == 2


def test_sync_wrapper_does_not_pair_with_async_bulk() -> None:
    source = """class TaskStore:
    def set_to_failed(self, task_id: str) -> Task:
        return self._update_status(task_id, TaskStatus.FAILED)

    async def set_many_to_status(
        self, task_ids: Collection[str], status: TaskStatus
    ) -> list[Task]:
        return await self._update_many(task_ids, status)
"""

    assert _check(source, Path("app/task_store.py")) == []


def test_allows_all_status_wrappers_to_share_parameterized_bulk() -> None:
    source = """class TaskStore:
    async def _set_to_status(self, task_id: str, status: TaskStatus) -> Task:
        if tasks := await self.set_many_to_status([task_id], status):
            return tasks[0]
        raise ValueError(task_id)

    async def set_to_failed(self, task_id: str) -> Task:
        return await self._set_to_status(task_id, TaskStatus.FAILED)

    async def set_many_to_failed(self, task_ids: Collection[str]) -> None:
        await self.set_many_to_status(task_ids, TaskStatus.FAILED)

    async def set_many_to_status(
        self, task_ids: Collection[str], status: TaskStatus
    ) -> list[Task]:
        return await self._update_many(task_ids, status)
"""

    assert _check(source, Path("app/task_store.py")) == []


@pytest.mark.parametrize(
    "delegation",
    [
        "await self.set_many_to_status([], TaskStatus.FAILED)",
        "await self.set_many_to_status([task_id], TaskStatus.CANCELLED)",
        "if False:\n            await self.set_many_to_status([task_id], TaskStatus.FAILED)",
    ],
)
def test_wrong_or_dead_status_delegation_does_not_satisfy_rule(delegation: str) -> None:
    source = f"""class TaskStore:
    async def set_to_failed(self, task_id: str) -> Task:
        {delegation}
        return await self._update_status(task_id, TaskStatus.FAILED)

    async def set_many_to_status(
        self, task_ids: Collection[str], status: TaskStatus
    ) -> list[Task]:
        return await self._update_many(task_ids, status)
"""

    assert len(_check(source, Path("app/task_store.py"))) == 1


@pytest.mark.parametrize(
    "body",
    [
        "self.set_many_to_status([task_id], TaskStatus.FAILED)\n        return await self._update_status(task_id, TaskStatus.FAILED)",
        "False and await self.set_many_to_status([task_id], TaskStatus.FAILED)\n        return await self._update_status(task_id, TaskStatus.FAILED)",
        "return (await self.set_many_to_status([task_id], TaskStatus.FAILED) if False else await self._update_status(task_id, TaskStatus.FAILED))",
        "return await self._update_status(task_id, TaskStatus.FAILED)\n        await self.set_many_to_status([task_id], TaskStatus.FAILED)",
        "callback = lambda: self.set_many_to_status([task_id], TaskStatus.FAILED)\n        return await self._update_status(task_id, TaskStatus.FAILED)",
        "await self.set_many_to_status([task_id], TaskStatus.FAILED)\n        return await self._update_status(task_id, TaskStatus.FAILED)",
    ],
)
def test_noncanonical_bulk_call_shapes_do_not_satisfy_rule(body: str) -> None:
    source = f"""class TaskStore:
    async def set_to_failed(self, task_id: str) -> Task:
        {body}

    async def set_many_to_status(
        self, task_ids: Collection[str], status: TaskStatus
    ) -> list[Task]:
        return await self._update_many(task_ids, status)
"""

    assert len(_check(source, Path("app/task_store.py"))) == 1


def test_same_typed_context_does_not_confuse_the_key_binding() -> None:
    source = """class TaskStore:
    async def set_to_failed(self, organization_id: str, task_id: str) -> Task:
        return await self.set_many_to_status(organization_id, [task_id], TaskStatus.FAILED)

    async def set_many_to_status(
        self, organization_id: str, task_ids: Collection[str], status: TaskStatus
    ) -> list[Task]:
        return await self._update_many(organization_id, task_ids, status)
"""

    assert _check(source, Path("app/task_store.py")) == []


def test_other_parameterized_many_method_is_not_an_alternate_canonical_status_primitive() -> None:
    source = """class TaskStore:
    async def set_to_failed(self, task_id: str) -> Task:
        return await self.set_many_to_status([task_id], TaskStatus.FAILED)

    async def set_many_to_status(
        self, task_ids: Collection[str], status: TaskStatus
    ) -> list[Task]:
        return await self._update_many(task_ids, status)

    async def set_many_to_state(
        self, task_ids: Collection[str], state: State
    ) -> list[Task]:
        return await self._update_many_state(task_ids, state)
"""

    assert _check(source, Path("app/task_store.py")) == []


def test_second_nonlocal_mutation_call_does_not_satisfy_rule() -> None:
    source = """class TaskStore:
    async def set_to_failed(self, task_id: str) -> Task:
        rows = await self.set_many_to_status([task_id], TaskStatus.FAILED)
        await cursor.execute("UPDATE task SET status = 'failed' WHERE id = %s", (task_id,))
        return rows[0]

    async def set_many_to_status(
        self, task_ids: Collection[str], status: TaskStatus
    ) -> list[Task]:
        return await self._update_many(task_ids, status)
"""

    assert len(_check(source, Path("app/task_store.py"))) == 1


def test_try_finally_wrapper_is_outside_the_narrow_control_flow_grammar() -> None:
    source = """class TaskStore:
    async def set_to_failed(self, task_id: str) -> Task:
        try:
            rows = await self.set_many_to_status([task_id], TaskStatus.FAILED)
            return rows[0]
        finally:
            metrics.increment("failed")

    async def set_many_to_status(
        self, task_ids: Collection[str], status: TaskStatus
    ) -> list[Task]:
        return await self._update_many(task_ids, status)
"""

    assert _check(source, Path("app/task_store.py")) == []


@pytest.mark.parametrize("inherited", [False, True], ids=["own", "inherited"])
@pytest.mark.parametrize("external_base", [False, True], ids=["known-mro", "unknown-mro"])
@pytest.mark.parametrize("member", ["get", "get_many", "__class__"])
@pytest.mark.parametrize(
    "mutation",
    [
        "self.{member} = primitive",
        "del self.{member}",
        "setattr(self, '{member}', primitive)",
        "delattr(self, '{member}')",
    ],
    ids=["attribute-assignment", "attribute-deletion", "builtin-assignment", "builtin-deletion"],
)
def test_visible_member_masks_defer_strict_and_legacy_pairs(
    inherited: bool, external_base: bool, member: str, mutation: str
) -> None:
    initializer = f"    def __init__(self, primitive):\n        {mutation.format(member=member)}\n"
    source = "class Base:\n    pass\n" + (initializer if inherited else "")
    bases = "Base, External" if external_base else "Base"
    source += f"class UserStore({bases}):\n"
    source += "    def get(self, key: str) -> User | None:\n        return self.backend.fetch_one(key)\n"
    source += (
        "    def get_many(self, keys: list[str]) -> dict[str, User]:\n        return self.backend.fetch_many(keys)\n"
    )
    if not inherited:
        source += initializer
    assert ServiceSingletonDelegatesToBulk().check(PATH, source) == []
    assert _check(source) == []


@pytest.mark.parametrize(
    ("before", "decorator", "after", "expected"),
    [
        ("final = rewrite", "final", "", 0),
        ("if enabled:\n    final = rewrite", "final", "", 0),
        ("", "rewrite", "", 0),
        ("", "final()", "", 0),
        ("", "final", "final = rewrite", 1),
        ("def nested(final):\n    final = rewrite", "final", "", 1),
        ("", "final", "", 1),
    ],
    ids=[
        "class-rebind",
        "conditional-rebind",
        "opaque-identical",
        "unsupported-call",
        "later-rebind",
        "deferred-scope",
        "real-final",
    ],
)
def test_declaration_time_markers_guard_both_rule_owners(
    before: str, decorator: str, after: str, expected: int
) -> None:
    source = "from typing import final\ndef rewrite(fn):\n    return lambda *args: None\nclass UserStore:\n"
    if before:
        source += indent(before, "    ") + "\n"
    source += (
        f"    @{decorator}\n    def get(self, key: str) -> User | None:\n        return self.backend.fetch_one(key)\n"
    )
    source += f"    @{decorator}\n    def get_many(self, keys: list[str]) -> dict[str, User]:\n        return self.backend.fetch_many(keys)\n"
    if after:
        source += indent(after, "    ") + "\n"
    assert len(ServiceSingletonDelegatesToBulk().check(PATH, source)) == expected
    assert len(_check(source)) == expected


@pytest.mark.parametrize("marker", ["final", "override"])
def test_real_neutral_marker_on_one_method_preserves_legacy_advice(marker: str) -> None:
    source = f"from typing import {marker}\nclass UserStore:\n    @{marker}\n"
    source += "    def get(self, key: str) -> User | None:\n        return self.backend.fetch_one(key)\n"
    source += (
        "    def get_many(self, keys: list[str]) -> dict[str, User]:\n        return self.backend.fetch_many(keys)\n"
    )
    assert len(_check(source)) == 1


@pytest.mark.parametrize("binding", ["get = replacement", "get_many = replacement"])
def test_class_member_rebinding_defers_legacy_advice(binding: str) -> None:
    source = (
        "class UserStore:\n    def get(self, key: str) -> User | None:\n        return self.backend.fetch_one(key)\n"
    )
    source += (
        "    def get_many(self, keys: list[str]) -> dict[str, User]:\n        return self.backend.fetch_many(keys)\n"
    )
    source += f"    {binding}\n"
    assert ServiceSingletonDelegatesToBulk().check(PATH, source) == []
    assert _check(source) == []


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            (
                "class DelegatingUserStore:\n"
                "    async def get(self, key: str) -> User | None:\n"
                "        return await self.inner.get(key)\n"
                "    async def get_many(self, keys: list[str]) -> list[User]:\n"
                "        return await self.inner.get_many(keys)\n"
            ),
            0,
        ),
        (
            (
                "class SyncDelegatingUserStore:\n"
                "    def get(self, key: str) -> User | None:\n"
                "        return self.inner.get(key)\n"
                "    def get_many(self, keys: list[str]) -> list[User]:\n"
                "        return self.inner.get_many(keys)\n"
            ),
            0,
        ),
        (
            (
                "class SplitDelegateUserStore:\n"
                "    async def get(self, key: str) -> User | None:\n"
                "        return await self.read_inner.get(key)\n"
                "    async def get_many(self, keys: list[str]) -> list[User]:\n"
                "        return await self.bulk_inner.get_many(keys)\n"
            ),
            1,
        ),
        (
            (
                "class MixedDelegateUserStore:\n"
                "    async def get(self, key: str) -> User | None:\n"
                "        return await self.inner.get(key)\n"
                "    async def get_many(self, keys: list[str]) -> list[User]:\n"
                "        return await self.pool.fetch(keys)\n"
            ),
            1,
        ),
        (
            (
                "class StatefulWrapperUserStore:\n"
                "    async def get(self, key: str) -> User | None:\n"
                "        row = await self.inner.get(key)\n"
                "        return row\n"
                "    async def get_many(self, keys: list[str]) -> list[User]:\n"
                "        return await self.inner.get_many(keys)\n"
            ),
            1,
        ),
    ],
    ids=[
        "async-same-delegate",
        "sync-same-delegate",
        "different-delegates",
        "mixed-delegate-and-query",
        "extra-work-before-return",
    ],
)
def test_passthrough_delegate_proxy_exemption(source: str, expected: int) -> None:
    findings = _check(source)
    assert len(findings) == expected
    if expected:
        assert findings[0].severity is Severity.ERROR
