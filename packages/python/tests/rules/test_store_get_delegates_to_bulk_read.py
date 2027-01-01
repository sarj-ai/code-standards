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
    [finding] = _check(_UPSERTS)
    assert finding.line == 2
    assert "upsert_many" in finding.message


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


def test_stable_aliases_preserve_original_upsert_command(subtests: pytest.Subtests) -> None:
    for case, body in [
        ("command", "command = data\n        return (await self.upsert_many([command]))[0]"),
        ("batch", "batch = [data]\n        return (await self.upsert_many(batch))[0]"),
        (
            "annotated-chain",
            "command: UserInput = data\n        batch = (command,)\n        return (await self.upsert_many(batch))[0]",
        ),
        (
            "captured-command",
            "command = data\n        data = other\n        return (await self.upsert_many([command]))[0]",
        ),
        ("model-field", "data.name = name\n        return (await self.upsert_many([data]))[0]"),
        (
            "after-delegation",
            "batch = [data]\n        rows = await self.upsert_many(batch)\n        del batch\n        return rows[0]",
        ),
        (
            "other-batch",
            "batch = [data]\n        other = [data]\n        other[0] = replacement\n        return (await self.upsert_many(batch))[0]",
        ),
        (
            "deleted-original-binding",
            "command = data\n        del data\n        return (await self.upsert_many([command]))[0]",
        ),
        ("augmented-model-field", "data.fields += fields\n        return (await self.upsert_many([data]))[0]"),
    ]:
        with subtests.test(case):
            assert _check(_UPSERTS.replace("return await self.write_one(data)", body)) == []


def test_rebound_and_mutated_aliases_do_not_prove_upsert_delegation(subtests: pytest.Subtests) -> None:
    for case, body in [
        ("rebound-command", "data = other\n        return (await self.upsert_many([data]))[0]"),
        ("wrong-command", "command = other\n        return (await self.upsert_many([command]))[0]"),
        ("rebound-batch", "batch = [data]\n        batch = []\n        return (await self.upsert_many(batch))[0]"),
        ("subscript", "batch = [data]\n        batch[0] = other\n        return (await self.upsert_many(batch))[0]"),
        (
            "mutated-alias",
            "batch = [data]\n        alias = batch\n        alias[0] = other\n        return (await self.upsert_many(batch))[0]",
        ),
        ("augmented", "batch = [data]\n        batch += [other]\n        return (await self.upsert_many(batch))[0]"),
        (
            "augmented-alias",
            "batch = [data]\n        alias = batch\n        alias += [other]\n        return (await self.upsert_many(batch))[0]",
        ),
        ("deletion", "batch = [data]\n        del batch[0]\n        return (await self.upsert_many(batch))[0]"),
    ]:
        with subtests.test(case):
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


def _user_store(
    get_body: str = "return await self.query_one(user_id)",
    *,
    many_name: str = "get_many",
    many_body: str = "return await self.query_many(user_ids)",
    class_name: str = "UserStore",
) -> str:
    many_ret = "dict[UserId, User]" if many_name == "get_by_ids" else "list[User]"
    return (
        f"class {class_name}:\n"
        f"    async def get(self, user_id: UserId) -> User | None:\n{indent(get_body, '        ')}\n\n"
        f"    async def {many_name}(self, user_ids: list[UserId]) -> {many_ret}:\n{indent(many_body, '        ')}\n"
    )


def _task_store(
    failed_body: str = "return await self._update_status(task_id, TaskStatus.FAILED)",
    *,
    extra: str = "",
    bulk_sig: str = "task_ids: Collection[str], status: TaskStatus",
    bulk_body: str = "return await self._update_many(task_ids, status)",
) -> str:
    prefix = f"{indent(extra, '    ')}\n\n" if extra else ""
    return (
        "class TaskStore:\n"
        f"{prefix}"
        f"    async def set_to_failed(self, task_id: str) -> Task:\n{indent(failed_body, '        ')}\n\n"
        f"    async def set_many_to_status(self, {bulk_sig}) -> list[Task]:\n{indent(bulk_body, '        ')}\n"
    )


@pytest.mark.parametrize(
    "example",
    tuple(StoreGetDelegatesToBulkRead.public_examples().values()),
    ids=tuple(StoreGetDelegatesToBulkRead.public_examples()),
)
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:
    assert len(_check(example.focus_source, Path(example.focus_path))) == example.expected_count


def test_flags_compatible_async_get_and_get_many() -> None:
    [diagnostic] = _check(_user_store())

    assert diagnostic.line == 2
    assert diagnostic.severity is Severity.ERROR
    assert "signatures suggest" in diagnostic.message


def test_flags_compatible_get_by_ids_mapping() -> None:
    diagnostics = _check(_user_store(many_name="get_by_ids"))

    assert len(diagnostics) == 1
    assert "and `get_by_ids` expose the same keyed read" in diagnostics[0].message


@pytest.mark.parametrize(
    "projection",
    [
        "rows = await self.get_many([user_id])\nreturn rows[0] if rows else None",
        "rows = await self.get_by_ids([user_id])\nreturn rows.get(user_id)",
        "rows = await self.get_many([*[user_id]])\nreturn rows[0] if rows else None",
        "rows = await self.get_many([*(user_id,)])\nreturn rows[0] if rows else None",
        "rows = await self.get_many([*[], user_id])\nreturn rows[0] if rows else None",
    ],
)
def test_allows_singleton_delegation(projection: str) -> None:
    bulk_name = "get_by_ids" if "get_by_ids" in projection else "get_many"
    assert _check(_user_store(projection, many_name=bulk_name)) == []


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
    source = _user_store(
        "if user_id in self.cache:\n    return self.cache[user_id]\nreturn await self.query_one(user_id)"
    )
    assert _check(source) == []


def test_ignores_conditional_expression_singleton_contract() -> None:
    source = _user_store("return self.cache[user_id] if user_id in self.cache else await self.query_one(user_id)")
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
    source = _user_store(many_body="return [user for user_id in user_ids if (user := await self.get(user_id))]")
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
    assert _check(_user_store(), path) == []


def test_exact_suppression_applies_on_reported_method_line() -> None:
    source = _user_store().replace(
        "async def get(self, user_id: UserId) -> User | None:",
        "async def get(self, user_id: UserId) -> User | None:  # sarj-noqa: SARJ421 — singleton uses a locking read",
    )
    diagnostic = _check(source)[0]

    assert is_suppressed(source.splitlines(), diagnostic.line, diagnostic.code)


def test_malformed_source_is_ignored() -> None:
    assert _check("class UserStore:\n  async def get(") == []


def test_common_private_read_helper_is_already_one_canonical_path() -> None:
    source = _user_store(
        "rows = await self._read([user_id])\nreturn rows.get(user_id)", many_body="return await self._read(user_ids)"
    )
    assert _check(source.replace("-> list[User]:", "-> dict[UserId, User]:")) == []


@pytest.mark.parametrize(
    "singleton_body",
    [
        "return await self.query_one(user_id, for_update=True)",
        "return await self.query_one('SELECT * FROM users FOR UPDATE', user_id)",
        "async with self.db.transaction():\n    return await self.query_one(user_id)",
        "return await self.query_one(user_id, prepare=False)",
    ],
)
def test_distinct_singleton_access_semantics_are_not_assumed_equivalent(singleton_body: str) -> None:
    assert _check(_user_store(singleton_body)) == []


def test_operational_decorator_mismatch_is_not_assumed_equivalent() -> None:
    source = _user_store().replace("    async def get(", "    @read_your_writes\n    async def get(")
    assert _check(source) == []


def test_multi_statement_not_implemented_stub_is_not_concrete() -> None:
    source = _user_store('message = "not implemented"\nraise NotImplementedError(message)')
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
    assert _check(_user_store(class_name="UserRepository")) == []


def test_flags_independent_singleton_and_exact_many_write_paths() -> None:
    source = """class TaskStore:
    async def set_to_failed(self, task_id: str) -> Task:
        return await self._update_status(task_id, TaskStatus.FAILED)

    async def set_many_to_failed(self, task_ids: Collection[str]) -> None:
        await self._update_many(task_ids, TaskStatus.FAILED)
"""

    [diagnostic] = _check(source, Path("app/task_store.py"))

    assert diagnostic.line == 2
    assert "set_to_failed" in diagnostic.message
    assert "set_many_to_failed" in diagnostic.message


def test_flags_independent_specialized_status_write_path() -> None:
    source = _task_store(bulk_sig="task_ids: collections.abc.Collection[str], status: TaskStatus")
    diagnostics = _check(source, Path("app/task_store.py"))

    assert len(diagnostics) == 1
    assert "set_many_to_status" in diagnostics[0].message


def test_allows_status_singletons_to_reach_bulk_through_thin_helper() -> None:
    source = _task_store(
        "return await self._set_to_status(task_id, TaskStatus.FAILED)",
        extra=(
            "async def _set_to_status(self, task_id: str, status: TaskStatus) -> Task:\n"
            "    rows = await self.set_many_to_status([task_id], status)\n    return rows[0]"
        ),
    )
    assert _check(source, Path("app/task_store.py")) == []


def test_allows_direct_single_result_projection_from_bulk() -> None:
    source = _task_store("return (await self.set_many_to_status([task_id], TaskStatus.FAILED))[0]")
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
    source = _task_store(bulk_sig=bulk_signature, bulk_body="return await self._update_many()")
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
    source = "import abc\n" + _task_store(
        extra=(
            "async def set_many_to_failed(self, task_ids: Collection[str]) -> None:\n"
            "    await self._update_many(task_ids, TaskStatus.FAILED)"
        ),
        bulk_body="raise NotImplementedError",
    ).replace("    async def set_many_to_status(", "    @abc.abstractmethod\n    async def set_many_to_status(")
    assert len(_check(source, Path("app/task_store.py"))) == 2


def test_sync_wrapper_does_not_pair_with_async_bulk() -> None:
    source = _task_store().replace(
        "async def set_to_failed(self, task_id: str) -> Task:\n        return await ",
        "def set_to_failed(self, task_id: str) -> Task:\n        return ",
    )
    assert _check(source, Path("app/task_store.py")) == []


def test_allows_all_status_wrappers_to_share_parameterized_bulk() -> None:
    source = _task_store(
        "return await self._set_to_status(task_id, TaskStatus.FAILED)",
        extra=(
            "async def _set_to_status(self, task_id: str, status: TaskStatus) -> Task:\n"
            "    if tasks := await self.set_many_to_status([task_id], status):\n        return tasks[0]\n"
            "    raise ValueError(task_id)\n\n"
            "async def set_many_to_failed(self, task_ids: Collection[str]) -> None:\n"
            "    await self.set_many_to_status(task_ids, TaskStatus.FAILED)"
        ),
    )
    assert _check(source, Path("app/task_store.py")) == []


@pytest.mark.parametrize(
    "delegation",
    [
        "await self.set_many_to_status([], TaskStatus.FAILED)",
        "await self.set_many_to_status([task_id], TaskStatus.CANCELLED)",
        "if False:\n    await self.set_many_to_status([task_id], TaskStatus.FAILED)",
    ],
)
def test_wrong_or_dead_status_delegation_does_not_satisfy_rule(delegation: str) -> None:
    source = _task_store(f"{delegation}\nreturn await self._update_status(task_id, TaskStatus.FAILED)")
    assert len(_check(source, Path("app/task_store.py"))) == 1


@pytest.mark.parametrize(
    "body",
    [
        "self.set_many_to_status([task_id], TaskStatus.FAILED)\nreturn await self._update_status(task_id, TaskStatus.FAILED)",
        "False and await self.set_many_to_status([task_id], TaskStatus.FAILED)\nreturn await self._update_status(task_id, TaskStatus.FAILED)",
        "return (await self.set_many_to_status([task_id], TaskStatus.FAILED) if False else await self._update_status(task_id, TaskStatus.FAILED))",
        "return await self._update_status(task_id, TaskStatus.FAILED)\nawait self.set_many_to_status([task_id], TaskStatus.FAILED)",
        "callback = lambda: self.set_many_to_status([task_id], TaskStatus.FAILED)\nreturn await self._update_status(task_id, TaskStatus.FAILED)",
        "await self.set_many_to_status([task_id], TaskStatus.FAILED)\nreturn await self._update_status(task_id, TaskStatus.FAILED)",
    ],
)
def test_noncanonical_bulk_call_shapes_do_not_satisfy_rule(body: str) -> None:
    assert len(_check(_task_store(body), Path("app/task_store.py"))) == 1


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
    source = _task_store(
        "return await self.set_many_to_status([task_id], TaskStatus.FAILED)",
        extra=(
            "async def set_many_to_state(self, task_ids: Collection[str], state: State) -> list[Task]:\n"
            "    return await self._update_many_state(task_ids, state)"
        ),
    )
    assert _check(source, Path("app/task_store.py")) == []


def test_second_nonlocal_mutation_call_does_not_satisfy_rule() -> None:
    source = _task_store(
        "rows = await self.set_many_to_status([task_id], TaskStatus.FAILED)\n"
        "await cursor.execute(\"UPDATE task SET status = 'failed' WHERE id = %s\", (task_id,))\n"
        "return rows[0]"
    )
    assert len(_check(source, Path("app/task_store.py"))) == 1


def test_try_finally_wrapper_is_outside_the_narrow_control_flow_grammar() -> None:
    source = _task_store(
        "try:\n    rows = await self.set_many_to_status([task_id], TaskStatus.FAILED)\n    return rows[0]\n"
        'finally:\n    metrics.increment("failed")'
    )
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


_ONE = "SELECT {_FIELDS:q} FROM orders WHERE shop_id = {shop_id} AND id = {order_id}"
_MANY = "SELECT {_FIELDS:q} FROM orders WHERE shop_id = {shop_id} AND id = ANY({order_ids}::uuid[]) ORDER BY id"


def _order_store(one: str = _ONE, many: str = _MANY, *, result: str = "Order | None", tail: str = "") -> str:
    return f"""from psycopg import AsyncConnection
class OrderStore:
    def __init__(self, connection: AsyncConnection[Order]) -> None:
        self.connection = connection
    async def get_by_order_id(self, shop_id: ShopId, order_id: OrderId) -> {result}:
        rows = await self.connection.execute(t"{one}")
        {tail}
        return await rows.fetchone()
    async def list_by_order_ids(self, shop_id: ShopId, order_ids: list[OrderId]) -> list[Order]:
        rows = await self.connection.execute(t"{many}")
        return await rows.fetchall()
"""


def test_warns_when_differently_named_reads_share_one_query() -> None:
    [finding] = _check(_order_store())
    assert finding.line == 5
    assert finding.severity is Severity.WARNING
    assert "`OrderStore.get_by_order_id` repeats the `orders` query of `list_by_order_ids`" in finding.message


def test_differently_named_reads_that_differ_are_not_reported(subtests: pytest.Subtests) -> None:
    sources = {
        "other-fragment": _order_store(one=_ONE.replace("_FIELDS", "_SUMMARY_FIELDS")),
        "other-columns": _order_store(one=_ONE.replace("{_FIELDS:q}", "id, total")),
        "extra-filter": _order_store(one=_ONE + " AND deleted_at IS NULL"),
        "other-table": _order_store(one=_ONE.replace("FROM orders", "FROM archived_orders")),
        "other-key-column": _order_store(one=_ONE.replace("AND id =", "AND parent_id =")),
        "newest-row": _order_store(one=_ONE + " ORDER BY created_at DESC"),
        "row-limit": _order_store(one=_ONE + " LIMIT 1"),
        "row-lock": _order_store(one=_ONE + " FOR UPDATE"),
        "limited-list": _order_store(many=_MANY + " LIMIT 10"),
        "keys-from-a-query": _order_store(
            many=_MANY.replace("ANY({order_ids}::uuid[])", "ANY(ARRAY(SELECT order_id FROM recent_orders))")
        ),
        "other-row-type": _order_store(result="OrderSummary | None"),
        "second-statement": _order_store(tail='await self.connection.execute("SELECT 1")'),
        "concatenated-sql": _order_store().replace('t"SELECT {_FIELDS:q}', '"SELECT " + _FIELDS + t"'),
        "not-a-store": _order_store().replace("class OrderStore", "class OrderReader"),
    }
    for difference, source in sources.items():
        with subtests.test(difference):
            assert _check(source) == []


_ONE_OPEN = "SELECT id FROM orders WHERE status = %s AND id = %s"
_MANY_OPEN = "SELECT id FROM orders WHERE status = %s AND id = ANY(%s)"
_ONE_NAMED = "SELECT id FROM orders WHERE status = %(status)s AND id = %(id)s"
_MANY_NAMED = "SELECT id FROM orders WHERE id = ANY(%(ids)s) AND status = %(wanted)s"


def test_other_filters_must_be_given_the_same_values(subtests: pytest.Subtests) -> None:
    cases = {
        "same-literal": (f"'{_ONE_OPEN}', ('open', order_id)", f"'{_MANY_OPEN}', ('open', order_ids)", 1),
        "other-literal": (f"'{_ONE_OPEN}', ('open', order_id)", f"'{_MANY_OPEN}', ('closed', order_ids)", 0),
        "same-constant": (f"'{_ONE_OPEN}', params=[OPEN, order_id]", f"'{_MANY_OPEN}', params=[OPEN, order_ids]", 1),
        "same-parameter": (f"'{_ONE_OPEN}', (shop_id, order_id)", f"'{_MANY_OPEN}', (shop_id, order_ids)", 1),
        "same-named-value": (
            f"'{_ONE_NAMED}', {{'status': OPEN, 'id': order_id}}",
            f"'{_MANY_NAMED}', {{'ids': order_ids, 'wanted': OPEN}}",
            1,
        ),
        "other-named-value": (
            f"'{_ONE_NAMED}', {{'status': OPEN, 'id': order_id}}",
            f"'{_MANY_NAMED}', {{'ids': order_ids, 'wanted': CLOSED}}",
            0,
        ),
        "other-template-value": (
            't"SELECT id FROM orders WHERE status = {OPEN} AND id = {order_id}"',
            't"SELECT id FROM orders WHERE status = {CLOSED} AND id = ANY({order_ids})"',
            0,
        ),
        "values-from-a-call": (f"'{_ONE_OPEN}', one_values(order_id)", f"'{_MANY_OPEN}', many_values(order_ids)", 0),
        "unpacked-values": (f"'{_ONE_OPEN}', (*shared, order_id)", f"'{_MANY_OPEN}', (*shared, order_ids)", 0),
        "merged-values": (
            f"'{_ONE_NAMED}', {{**shared, 'id': order_id}}",
            f"'{_MANY_NAMED}', {{**shared, 'ids': order_ids}}",
            0,
        ),
        "only-the-key-is-bound": (
            "'SELECT id FROM orders WHERE id = %s', one_values(order_id)",
            "'SELECT id FROM orders WHERE id = ANY(%s)', many_values(order_ids)",
            1,
        ),
        "escaped-percent": (
            "\"SELECT id FROM orders WHERE code LIKE 'A%%' AND status = %s AND id = %s\", ('open', order_id)",
            "\"SELECT id FROM orders WHERE code LIKE 'A%%' AND status = %s AND id = ANY(%s)\", ('open', order_ids)",
            1,
        ),
    }
    for case, (one, many, expected) in cases.items():
        with subtests.test(case):
            source = _order_store().replace(f't"{_ONE}"', one).replace(f't"{_MANY}"', many)
            assert len(_check(source)) == expected


def test_a_local_value_is_not_assumed_to_be_the_same() -> None:
    source = (
        _order_store()
        .replace(f't"{_ONE}"', f"'{_ONE_OPEN}', (status, order_id)")
        .replace(f't"{_MANY}"', f"'{_MANY_OPEN}', (status, order_ids)")
        .replace("        rows = await", "        status = 'open'\n        rows = await", 1)
        .replace("list[Order]:\n", "list[Order]:\n        status = 'closed'\n")
    )
    assert _check(source) == []


def test_formatted_queries_compare_the_values_put_into_them() -> None:
    source = _order_store().replace('t"SELECT {_FIELDS:q}', 'SQL("SELECT {fields}').replace("{shop_id}", "%s")
    source = (
        source.replace("{order_id}", "%s")
        .replace("{order_ids}", "%s")
        .replace("from psycopg ", "from psycopg.sql import SQL\nfrom psycopg ")
    )
    same = source.replace('id = %s")', 'id = %s").format(fields=_FIELDS), (shop_id, order_id))')
    same = same.replace('ORDER BY id")', 'ORDER BY id").format(fields=_FIELDS), (shop_id, order_ids))')
    assert len(_check(same)) == 1
    assert _check(same.replace("fields=_FIELDS", "fields=_SUMMARY_FIELDS", 1)) == []


_ADD_ONE = "INSERT INTO orders (shop_id, total) VALUES (%s, %s) ON CONFLICT (shop_id) DO NOTHING"
_ADD_MANY = (
    "INSERT INTO orders (shop_id, total) SELECT shop_id, total FROM unnest(%s::uuid[], %s::int[]) "
    "WITH ORDINALITY AS new (shop_id, total, position) ORDER BY position ON CONFLICT (shop_id) DO NOTHING"
)


def _insert_store(first: str = _ADD_ONE, second: str = _ADD_MANY, *, header: str = "") -> str:
    def literal(query: str) -> str:
        return query if query.isidentifier() or query.startswith(("t'", "SQL(")) else repr(query)

    return f"""from psycopg import AsyncConnection
from psycopg.sql import SQL
{header}
class OrderStore:
    def __init__(self, connection: AsyncConnection) -> None:
        self.connection = connection
    async def add(self, values) -> None:
        await self.connection.execute({literal(first)}, values)
    async def import_rows(self, values) -> None:
        await self.connection.execute({literal(second)}, values)
"""


def test_warns_when_two_methods_run_the_same_insert(subtests: pytest.Subtests) -> None:
    pairs = {
        "one-row-and-arrays": (_ADD_ONE, _ADD_MANY),
        "two-arrays": (_ADD_MANY, _ADD_MANY.replace("new", "added")),
        "other-returning": (_ADD_ONE + " RETURNING id", _ADD_MANY),
        "other-column-order": (_ADD_ONE.replace("shop_id, total", "total, shop_id"), _ADD_MANY),
        "template": ("t'" + _ADD_ONE.replace("%s", "{values}") + " RETURNING {FIELDS:q}'", _ADD_MANY),
        "composed-returning": (f"SQL('{_ADD_ONE} RETURNING {{fields}}').format(fields=FIELDS)", _ADD_MANY),
        "same-fixed-value": (
            _ADD_ONE.replace("(%s, %s)", "(%s, 0)"),
            _ADD_MANY.replace("SELECT shop_id, total", "SELECT shop_id, 0"),
        ),
        "no-conflict-clause": tuple(query.partition(" ON CONFLICT")[0] for query in (_ADD_ONE, _ADD_MANY)),
    }
    for shape, (first, second) in pairs.items():
        with subtests.test(shape):
            [finding] = _check(_insert_store(first, second))
            assert finding.severity is Severity.WARNING
            assert "`OrderStore.import_rows` repeats the `orders` INSERT of `add`" in finding.message


def test_inserts_that_differ_are_not_reported(subtests: pytest.Subtests) -> None:
    sources = {
        "other-table": _insert_store(_ADD_ONE.replace("orders", "archived_orders")),
        "other-columns": _insert_store(_ADD_ONE.replace("(shop_id, total)", "(shop_id, tax)")),
        "other-conflict-key": _insert_store(_ADD_ONE.replace("CONFLICT (shop_id)", "CONFLICT (shop_id, total)")),
        "other-conflict-action": _insert_store(_ADD_ONE.replace("DO NOTHING", "DO UPDATE SET total = EXCLUDED.total")),
        "no-conflict-clause": _insert_store(_ADD_ONE.partition(" ON CONFLICT")[0]),
        "fixed-value-in-one": _insert_store(_ADD_ONE.replace("(%s, %s)", "(%s, 0)")),
        "value-in-conflict": _insert_store(
            *(query.replace("DO NOTHING", "DO UPDATE SET total = %s") for query in (_ADD_ONE, _ADD_MANY))
        ),
        "guarded": _insert_store(
            _ADD_ONE.replace("VALUES (%s, %s)", "SELECT %s, %s WHERE EXISTS (SELECT 1 FROM shops WHERE open)")
        ),
        "copied-from-a-table": _insert_store(
            *["INSERT INTO orders (shop_id, total) SELECT shop_id, total FROM carts WHERE id = %s"] * 2
        ),
        "computed-from-a-table": _insert_store(
            *[_ADD_ONE.replace("(%s, %s)", "(%s, (SELECT count(*) FROM orders))")] * 2
        ),
        "after-a-cte": _insert_store("WITH shop AS (SELECT 1) " + _ADD_ONE),
        "unknown-rows": _insert_store("SQL('INSERT INTO orders (shop_id, total) VALUES {rows}').format(rows=rows)"),
        "unknown-table": _insert_store(*[f"SQL('{_ADD_ONE.replace('orders', '{table}')}').format(table=table)"] * 2),
        "shared-constant": _insert_store("_ADD", "_ADD", header=f"_ADD = {_ADD_ONE!r}"),
        "one-column": _insert_store(*["INSERT INTO orders (shop_id) VALUES (%s)"] * 2),
        "other-class": _insert_store().replace(
            "    async def import_rows",
            "class ImportStore:\n    def __init__(self, connection: AsyncConnection) -> None:\n"
            "        self.connection = connection\n    async def import_rows",
        ),
        "same-method": _insert_store().replace("    async def import_rows(self, values) -> None:\n", ""),
    }
    for difference, source in sources.items():
        with subtests.test(difference):
            assert _check(source) == []


def test_a_named_upsert_pair_keeps_its_one_finding() -> None:
    upsert = "INSERT INTO orders (id, total) VALUES (%s, %s) ON CONFLICT (id) DO UPDATE SET total = EXCLUDED.total"
    source = f"""from psycopg import AsyncConnection
from pydantic import BaseModel
class OrderInput(BaseModel):
    id: str
    total: int
class OrderStore:
    def __init__(self, connection: AsyncConnection) -> None:
        self.connection = connection
    async def upsert(self, order: OrderInput) -> Order:
        return await self.connection.execute({upsert!r}, (order.id, order.total))
    async def upsert_many(self, orders: list[OrderInput]) -> list[Order]:
        return await self.connection.execute({upsert!r}, orders)
"""
    [finding] = _check(source)
    assert finding.severity is Severity.ERROR


def test_a_private_reader_given_its_connection_still_counts_one_query_per_method() -> None:
    source = """from string.templatelib import Template
from psycopg import AsyncConnection
class OrderStore:
    def __init__(self, conn: AsyncConnection) -> None:
        self._conn = conn
    async def _fetch_one(self, query: Template, conn: AsyncConnection):
        return await (await conn.execute(query)).fetchone()
    async def _fetch_all(self, query: Template, conn: AsyncConnection):
        return await (await conn.execute(query)).fetchall()
    async def get_by_order_id(self, order_id: OrderId) -> Order | None:
        return await self._fetch_one(t"SELECT id, total FROM orders WHERE id = {order_id}", conn=self._conn)
    async def list_by_order_ids(self, order_ids: list[OrderId]) -> dict[OrderId, Order]:
        rows = await self._fetch_all(t"SELECT id, total FROM orders WHERE id = ANY({order_ids})", conn=self._conn)
        return {row.id: row for row in rows}
"""
    [finding] = _check(source)
    assert "get_by_order_id" in finding.message
