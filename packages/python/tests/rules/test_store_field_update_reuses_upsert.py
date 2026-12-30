from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.rules.store_field_update_reuses_upsert import StoreFieldUpdateReusesUpsert


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic


def _source(update: str, *, conflict: str = "name = EXCLUDED.name", fields: str = "id: str\n    name: str") -> str:
    return f"""from pydantic import BaseModel
class UserInput(BaseModel):
    {fields}
class UserStore:
    async def upsert(self, data: UserInput) -> User:
        await self.cursor.execute("INSERT INTO users (id, name) VALUES (%s, %s) ON CONFLICT (id) DO UPDATE SET {conflict}", (data.id, data.name))
    async def set_name(self, id_: str, name: str) -> User:
        await self.cursor.execute({update!r}, (name, id_))
"""  # ruff: ignore[suspicious-sql-string-construction] -- constructs synthetic linter input; no SQL is executed.


def _check(source: str) -> list[Diagnostic]:
    return StoreFieldUpdateReusesUpsert().check(Path("app/user_store.py"), source)


def test_flags_redundant_plain_field_assignment() -> None:
    findings = _check(_source("UPDATE users SET name = %s WHERE id = %s"))
    assert len(findings) == 1
    assert findings[0].code == "SARJ517"
    assert "missing-row" in findings[0].message


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE users SET name = %s WHERE id = %s RETURNING id, name",
        "UPDATE public.users SET name = %s WHERE id = %s",
        "UPDATE users SET name = %s, updated_at = NOW() WHERE id = %s",
        'UPDATE "users" SET "name" = %s WHERE "id" = %s',
    ],
)
def test_static_equivalent_assignment_shapes(sql: str) -> None:
    source = _source(sql)
    if "public.users" in sql:
        source = source.replace("INTO users", "INTO public.users")
    if "RETURNING" in sql:
        source = source.replace('name = EXCLUDED.name"', 'name = EXCLUDED.name RETURNING id, name"')
    if "updated_at" in sql:
        source = source.replace('name = EXCLUDED.name"', 'name = EXCLUDED.name, updated_at = NOW()"')
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE other SET name = %s WHERE id = %s",
        "UPDATE private.users SET name = %s WHERE id = %s",
        "UPDATE users SET name = %s WHERE id = %s AND version = %s",
        "UPDATE users SET name = %s WHERE id = %s AND tenant_id = %s",
        "UPDATE users SET name = %s WHERE id = %s AND name IS DISTINCT FROM %s",
        "UPDATE users SET name = name || %s WHERE id = %s",
        "UPDATE users SET revision = revision + 1 WHERE id = %s",
        "UPDATE users SET name = COALESCE(%s, name) WHERE id = %s",
        "UPDATE users SET name = %s WHERE email = %s",
        "UPDATE users SET name = %s",
        "UPDATE users SET name = %s FROM audit WHERE users.id = audit.id",
        "WITH selected AS (SELECT id FROM users) UPDATE users SET name = %s WHERE id = %s",
        "UPDATE users SET name = %s WHERE id = %s; DELETE FROM audit",
        "SELECT 'UPDATE users SET name = %s WHERE id = %s'",
        "UPDATE users SET name = %s WHERE id = ANY(%s)",
        "UPDATE users SET name = %s WHERE id = %s OR admin = true",
    ],
)
def test_preserves_domain_operations_and_ambiguous_sql(sql: str) -> None:
    assert _check(_source(sql)) == []


@pytest.mark.parametrize(
    "conflict",
    [
        "name = COALESCE(EXCLUDED.name, users.name)",
        "name = upper(EXCLUDED.name)",
        "name = EXCLUDED.other",
        "other = EXCLUDED.other",
    ],
)
def test_requires_existing_upsert_to_update_the_same_field_directly(conflict: str) -> None:
    assert _check(_source("UPDATE users SET name = %s WHERE id = %s", conflict=conflict)) == []


def test_requires_field_in_existing_command() -> None:
    assert _check(_source("UPDATE users SET name = %s WHERE id = %s", fields="id: str")) == []


def test_does_not_diagnose_existing_delegation() -> None:
    source = _source("UPDATE users SET name = %s WHERE id = %s")
    source = (
        source[: source.index("    async def set_name")]
        + "    async def set_name(self, id_: str, name: str) -> User:\n        return await self.upsert(UserInput(id=id_, name=name))\n"
    )
    assert _check(source) == []


def test_generated_and_test_modules_are_excluded() -> None:
    source = _source("UPDATE users SET name = %s WHERE id = %s")
    assert _check("# @generated\n" + source) == []
    assert StoreFieldUpdateReusesUpsert().check(Path("tests/test_user_store.py"), source) == []


def test_quoted_case_sensitive_tables_do_not_collapse() -> None:
    source = _source('UPDATE "Users" SET name = %s WHERE id = %s').replace("INTO users", "INTO Users")
    assert _check(source) == []


def test_quoted_case_sensitive_columns_do_not_collapse() -> None:
    assert _check(_source('UPDATE users SET "Name" = %s WHERE id = %s')) == []


def test_exact_suppression_preserves_intentional_update_only_contract() -> None:
    source = _source("UPDATE users SET name = %s WHERE id = %s").replace(
        "async def set_name(self, id_: str, name: str) -> User:",
        "async def set_name(self, id_: str, name: str) -> User:  # sarj-noqa: SARJ517 -- missing rows must fail instead of inserting",
    )
    assert _check(source) == []


def test_definition_time_sql_is_not_a_method_body_write() -> None:
    source = _source("UPDATE users SET name = %s WHERE id = %s")
    definition = """    async def set_name(
        self,
        id_: str,
        name: str = load_default(cursor.execute('UPDATE users SET name = %s WHERE id = %s', ('initial', 'target'))),
    ) -> User:
        return User(id=id_, name=name)
"""
    source = source[: source.index("    async def set_name")] + definition
    assert _check(source) == []


def test_malformed_source_does_not_crash() -> None:
    assert _check("class UserStore(:") == []


def test_distinct_result_contract_is_preserved() -> None:
    source = _source("UPDATE users SET name = %s WHERE id = %s").replace(
        "set_name(self, id_: str, name: str) -> User", "set_name(self, id_: str, name: str) -> User | None"
    )
    assert _check(source) == []


def test_conditional_upsert_has_distinct_write_semantics() -> None:
    source = _source(
        "UPDATE users SET name = %s WHERE id = %s",
        conflict="name = EXCLUDED.name WHERE users.version = EXCLUDED.version",
    )
    assert _check(source) == []


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("(id, name) VALUES (%s, %s)", "(id) VALUES (%s)"),
        ("VALUES (%s, %s)", "SELECT %s, %s"),
        ("VALUES (%s, %s)", "VALUES (%s, upper(%s))"),
        ("VALUES (%s, %s)", "VALUES (%s, DEFAULT)"),
        ("(data.id, data.name)", "(data.id, 'constant')"),
        ("(data.id, data.name)", "(data.id, data.name.upper())"),
        ("(data.id, data.name)", "(data.name, data.id)"),
        ("(data.id, data.name)", "data.model_dump()"),
        ("(data.id, data.name)", "(data.id, other.name)"),
        ("(data.id, data.name)", "(data.id, data.name, data.id)"),
    ],
)
def test_requires_command_fields_to_supply_inserted_values_directly(before: str, after: str) -> None:
    source = _source("UPDATE users SET name = %s WHERE id = %s").replace(before, after)
    assert _check(source) == []


@pytest.mark.parametrize(
    ("placeholders", "bindings", "expected"),
    [
        pytest.param("VALUES (%(key)s, %(value)s)", "{'value': data.name, 'key': data.id}", 1, id="lowercase-names"),
        pytest.param("VALUES (%(Key)s, %(Value)s)", "{'Value': data.name, 'Key': data.id}", 1, id="uppercase-names"),
        pytest.param(
            "VALUES (%(key)s, %(value)s)", "{'Value': data.name, 'Key': data.id}", 0, id="uppercase-keys-mismatch"
        ),
        pytest.param(
            "VALUES (%(Key)s, %(Value)s)", "{'value': data.name, 'key': data.id}", 0, id="lowercase-keys-mismatch"
        ),
    ],
)
def test_named_parameters_prove_command_to_column_bindings(placeholders: str, bindings: str, expected: int) -> None:
    source = _source("UPDATE users SET name = %s WHERE id = %s").replace("VALUES (%s, %s)", placeholders)
    source = source.replace("(data.id, data.name)", bindings)
    assert len(_check(source)) == expected


@pytest.mark.parametrize(
    "bindings",
    [
        "{'key': data.id, 'value': data.name.upper()}",
        "{'key': data.id, 'value': data.id}",
        "{'key': data.id, 'missing': data.name}",
        "{'key': data.id, 'value': data.name, 'value': other.name}",
        "{**data.model_dump()}",
    ],
)
def test_ambiguous_named_command_bindings_are_excluded(bindings: str) -> None:
    source = _source("UPDATE users SET name = %s WHERE id = %s").replace(
        "VALUES (%s, %s)", "VALUES (%(key)s, %(value)s)"
    )
    assert _check(source.replace("(data.id, data.name)", bindings)) == []


def test_keyword_params_and_list_bindings_are_supported() -> None:
    source = _source("UPDATE users SET name = %s WHERE id = %s").replace(
        ", (data.id, data.name))", ", params=[data.id, data.name])"
    )
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    ("guard", "method"),
    [
        (guard, method)
        for guard in ["if allowed():", "try:", "for attempt in attempts:", "while allowed():"]
        for method in ["upsert", "set_name"]
    ],
)
def test_python_guarded_writes_have_distinct_contracts(method: str, guard: str) -> None:
    source = _source("UPDATE users SET name = %s WHERE id = %s")
    lines = source.splitlines()
    start = next(index for index, line in enumerate(lines) if f"async def {method}(" in line)
    lines[start + 1] = "        " + guard + "\n    " + lines[start + 1]
    if guard == "try:":
        lines[start + 1] += "\n        except MissingRow:\n            return None"
    assert _check("\n".join(lines)) == []


@pytest.mark.parametrize("method", ["upsert", "set_name"])
def test_decorated_writes_preserve_distinct_contracts(method: str) -> None:
    source = _source("UPDATE users SET name = %s WHERE id = %s").replace(
        f"    async def {method}(", f"    @authorize\n    async def {method}("
    )
    assert _check(source) == []


def test_known_override_decorator_does_not_hide_duplicate_write() -> None:
    source = _source("UPDATE users SET name = %s WHERE id = %s").replace(
        "    async def ", "    @override\n    async def "
    )
    source = "from typing import override\n" + source
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "conflict", ["name = EXCLUDED.name, revision = users.revision + 1", "name = EXCLUDED.name, other = %s"]
)
def test_upsert_with_additional_write_policy_is_excluded(conflict: str) -> None:
    assert _check(_source("UPDATE users SET name = %s WHERE id = %s", conflict=conflict)) == []


def test_update_only_table_scope_is_preserved() -> None:
    assert _check(_source("UPDATE ONLY users SET name = %s WHERE id = %s")) == []


def test_distinct_async_contract_is_preserved() -> None:
    source = _source("UPDATE users SET name = %s WHERE id = %s").replace("async def set_name", "def set_name")
    source = source.replace("        await self.cursor.execute('UPDATE", "        self.cursor.execute('UPDATE")
    assert _check(source) == []


def test_python_transformed_setter_value_has_distinct_policy() -> None:
    source = _source("UPDATE users SET name = %s WHERE id = %s").replace("(name, id_)", "(name.upper(), id_)")
    assert _check(source) == []


def test_composite_tenant_conflict_key_is_supported_without_dropping_scope() -> None:
    source = _source(
        "UPDATE users SET name = %s WHERE tenant_id = %s AND id = %s",
        fields="id: str\n    name: str\n    tenant_id: str",
    )
    source = source.replace("(id, name) VALUES (%s, %s)", "(tenant_id, id, name) VALUES (%s, %s, %s)")
    source = source.replace("ON CONFLICT (id)", "ON CONFLICT (tenant_id, id)")
    source = source.replace("(data.id, data.name)", "(data.tenant_id, data.id, data.name)")
    source = source.replace("id_: str, name: str", "id_: str, name: str, tenant_id: str")
    source = source.replace("(name, id_)", "(name, tenant_id, id_)")
    assert len(_check(source)) == 1


@pytest.mark.parametrize("annotation", ["ClassVar[str]", "'ClassVar[str]'"])
def test_class_variables_do_not_prove_writable_command_fields(annotation: str) -> None:
    source = _source("UPDATE users SET name = %s WHERE id = %s", fields=f"id: str\n    name: {annotation}")
    source = "from typing import ClassVar\n" + source
    assert _check(source) == []


@pytest.mark.parametrize("mutation", ["data = other", "data.name = 'constant'"])
def test_command_rebinding_or_mutation_is_not_direct_input(mutation: str) -> None:
    source = _source("UPDATE users SET name = %s WHERE id = %s").replace(
        '        await self.cursor.execute("INSERT', f'        {mutation}\n        await self.cursor.execute("INSERT'
    )
    assert _check(source) == []


@pytest.mark.parametrize(
    ("update", "conflict"),
    [
        ("UPDATE users SET name = %s, updated_at = NOW() WHERE id = %s", "name = EXCLUDED.name"),
        ("UPDATE users SET name = %s WHERE id = %s", "name = EXCLUDED.name, updated_at = NOW()"),
    ],
)
def test_distinct_timestamp_policy_is_preserved(update: str, conflict: str) -> None:
    assert _check(_source(update, conflict=conflict)) == []


@pytest.mark.parametrize("returning", ["id", "name, id", "name AS value", "*"])
def test_distinct_returning_projection_is_preserved(returning: str) -> None:
    source = _source(f"UPDATE users SET name = %s WHERE id = %s RETURNING {returning}")  # ruff: ignore[suspicious-sql-string-construction] -- synthetic SQL input is parsed by the rule, never executed.
    source = source.replace('name = EXCLUDED.name"', 'name = EXCLUDED.name RETURNING id, name"')
    assert _check(source) == []


def test_nested_helper_guards_do_not_change_the_executed_write() -> None:
    source = _source("UPDATE users SET name = %s WHERE id = %s").replace(
        "    async def set_name(self, id_: str, name: str) -> User:\n",
        "    async def set_name(self, id_: str, name: str) -> User:\n        def unused_helper():\n            if ignored():\n                return None\n",
    )
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "guarded_execute",
    [
        "allowed() and await self.cursor.execute('UPDATE users SET name = %s WHERE id = %s', (name, id_))",
        "allowed() or await self.cursor.execute('UPDATE users SET name = %s WHERE id = %s', (name, id_))",
        "[await self.cursor.execute('UPDATE users SET name = %s WHERE id = %s', (name, id_)) for allowed in permissions if allowed]",
    ],
)
def test_short_circuit_and_comprehension_guards_are_preserved(guarded_execute: str) -> None:
    source = _source("UPDATE users SET name = %s WHERE id = %s")
    source = source[: source.index("    async def set_name")] + (
        "    async def set_name(self, id_: str, name: str) -> User:\n        " + guarded_execute + "\n"
    )
    assert _check(source) == []


@pytest.mark.parametrize(
    "extra",
    [
        "    @property\n    def name(self):\n        return 'fixed'\n",
        "    name = property(lambda self: 'fixed')\n",
        "    name: str = property(lambda self: 'fixed')\n",
        "    name = 'fixed'\n",
        "    if enabled:\n        name = property(lambda self: 'fixed')\n",
        "    name: int\n",
    ],
)
def test_annotation_shadowed_by_class_scope_does_not_prove_a_writable_field(extra: str) -> None:
    source = _source("UPDATE users SET name = %s WHERE id = %s").replace(
        "class UserInput(BaseModel):", "class UserInput:"
    )
    source = source.replace("class UserStore:", f"{extra}class UserStore:")
    assert _check(source) == []


@pytest.mark.parametrize("owner", ["UserInput(BaseModel)", "UserStore"])
def test_explicit_class_keywords_cannot_prove_the_write_contract(owner: str) -> None:
    source = _source("UPDATE users SET name = %s WHERE id = %s")
    target = (
        "UserInput(BaseModel, metaclass=ChangingMeta)" if "BaseModel" in owner else "UserStore(metaclass=ChangingMeta)"
    )
    source = source.replace(f"class {owner}:", f"class {target}:")
    metaclass = (
        "class ChangingMeta(type):\n"
        "    def __new__(cls, name, bases, namespace):\n"
        "        namespace['name'] = property(lambda self: 'fixed')\n"
        "        return super().__new__(cls, name, bases, namespace)\n"
    )
    source = f"{metaclass}{source}"
    assert _check(source) == []


def test_literal_field_default_is_still_a_command_field() -> None:
    source = _source("UPDATE users SET name = %s WHERE id = %s", fields="id: str\n    name: str = 'initial'")
    assert len(_check(source)) == 1


def test_annotated_descriptor_value_is_not_a_writable_field() -> None:
    source = _source(
        "UPDATE users SET name = %s WHERE id = %s", fields="id: str\n    name: str = property(lambda self: 'fixed')"
    )
    assert _check(source) == []


@pytest.mark.parametrize("descriptor", ["property", "classmethod", "staticmethod"])
@pytest.mark.parametrize(
    ("declaration_template", "factory_template"),
    [
        pytest.param("import builtins", "builtins.{descriptor}", id="qualified"),
        pytest.param("import builtins as runtime", "runtime.{descriptor}", id="module-alias"),
        pytest.param("from builtins import {descriptor} as readonly", "readonly", id="member-alias"),
    ],
)
def test_import_proven_builtin_descriptor_defaults_are_not_writable_fields(
    descriptor: str, declaration_template: str, factory_template: str
) -> None:
    declaration = declaration_template.replace("{descriptor}", descriptor)
    factory = factory_template.replace("{descriptor}", descriptor)
    source = _source(
        "UPDATE users SET name = %s WHERE id = %s", fields=f"id: str\n    name: str = {factory}(lambda self: 'fixed')"
    ).replace("class UserInput(BaseModel):", "class UserInput:")
    source = f"{declaration}\n{source}"
    assert _check(source) == []


def test_unrelated_default_factory_name_does_not_prove_a_builtin_descriptor() -> None:
    source = _source("UPDATE users SET name = %s WHERE id = %s", fields="id: str\n    name: str = readonly()")
    source = f"from app.fields import property as readonly\n{source}"
    assert len(_check(source)) == 1


def test_timestamp_precision_is_part_of_the_write_policy() -> None:
    source = _source(
        "UPDATE users SET name = %s, updated_at = CURRENT_TIMESTAMP(0) WHERE id = %s",
        conflict="name = EXCLUDED.name, updated_at = NOW()",
    )
    assert _check(source) == []
    assert len(_check(source.replace("updated_at = NOW()", "updated_at = CURRENT_TIMESTAMP(0)"))) == 1


_FANOUT_PATH = Path("app/item_store.py")
_FANOUT_BASE = """from psycopg import AsyncCursor
class ItemStore:
    def __init__(self, cursor: AsyncCursor):
        self.cursor = cursor
    async def upsert(self, item):
        await self.cursor.execute('INSERT INTO item(id, name) VALUES(%s,%s) ON CONFLICT(id) DO UPDATE SET name=EXCLUDED.name', (item.id, item.name))
    async def set_name(self, key, name):
        await self.cursor.execute('UPDATE item SET name=%s WHERE id=%s AND started_at IS NULL', (name,key))
"""


def test_guarded_setter_requires_review_without_upsert_replacement() -> None:
    [finding] = StoreFieldUpdateReusesUpsert().check(_FANOUT_PATH, _FANOUT_BASE)
    assert finding.code == "SARJ517"
    assert finding.message.startswith("Review `set_name` beside the model upsert")
    assert "concurrency" in finding.message
    assert finding.severity.value == "warning"


@pytest.mark.parametrize(
    ("original", "replacement"),
    [
        pytest.param("UPDATE item", "UPDATE other", id="different-relation"),
        pytest.param("async def upsert", "async def create", id="no-model-command"),
        pytest.param("async def set_name", "async def transition", id="explicit-transition"),
        pytest.param("async def set_name", "async def update_name", id="guarded-update-name"),
        pytest.param("UPDATE item", "DELETE FROM item", id="different-operation"),
    ],
)
def test_other_owners_and_operations_are_preserved(original: str, replacement: str) -> None:
    assert StoreFieldUpdateReusesUpsert().check(_FANOUT_PATH, _FANOUT_BASE.replace(original, replacement)) == []


def test_upsert_can_delegate_to_direct_class_helper() -> None:
    source = _FANOUT_BASE.replace(
        "    async def upsert(self, item):",
        "    async def upsert(self, item):\n        return await self._insert(item)\n    async def _insert(self, item):",
    )
    assert len(StoreFieldUpdateReusesUpsert().check(_FANOUT_PATH, source)) == 1


def test_setter_beside_an_insert_only_upsert_is_not_told_to_use_it() -> None:
    source = _FANOUT_BASE.replace(" ON CONFLICT(id) DO UPDATE SET name=EXCLUDED.name", "")
    [upsert] = StoreFieldUpdateReusesUpsert().check(_FANOUT_PATH, source)
    assert upsert.message.startswith("`upsert` only inserts into `item`")


_WRITES_NAME = (
    "DO UPDATE SET name=upper(EXCLUDED.name)",
    "DO UPDATE SET name=%s",
    "DO UPDATE SET name=COALESCE(EXCLUDED.name, item.name)",
    "DO UPDATE SET (owner, name)=(EXCLUDED.owner, EXCLUDED.name)",
    "DO UPDATE SET name=EXCLUDED.name, state=CASE WHEN item.gone THEN EXCLUDED.state ELSE item.state END",
)


def test_setter_repeats_a_column_the_upsert_writes(subtests: pytest.Subtests) -> None:
    for conflict in _WRITES_NAME:
        with subtests.test(conflict):
            source = _FANOUT_BASE.replace("DO UPDATE SET name=EXCLUDED.name", conflict)
            [finding] = StoreFieldUpdateReusesUpsert().check(_FANOUT_PATH, source)
            assert finding.message.startswith("Review `set_name` beside the model upsert")


_LEAVES_NAME = (
    ("keeps the row", "DO NOTHING"),
    ("other column", "DO UPDATE SET owner=EXCLUDED.owner"),
    ("keeps the value", "DO UPDATE SET name=item.name"),
    ("fills only an empty value", "DO UPDATE SET name=COALESCE(item.name, EXCLUDED.name)"),
    ("only in one state", "DO UPDATE SET name=CASE WHEN item.gone THEN EXCLUDED.name ELSE item.name END"),
    ("conditional update", "DO UPDATE SET name=EXCLUDED.name WHERE item.started_at IS NULL"),
    ("fixed value", "DO UPDATE SET name=TRUE"),
)


def test_setter_of_a_column_the_upsert_does_not_write_is_kept(subtests: pytest.Subtests) -> None:
    for reason, conflict in _LEAVES_NAME:
        with subtests.test(reason):
            source = _FANOUT_BASE.replace("DO UPDATE SET name=EXCLUDED.name", conflict)
            assert StoreFieldUpdateReusesUpsert().check(_FANOUT_PATH, source) == []


def test_setter_that_also_writes_another_column_is_kept() -> None:
    source = _FANOUT_BASE.replace("SET name=%s WHERE", "SET name=%s, renamed_at=NOW() WHERE")
    assert StoreFieldUpdateReusesUpsert().check(_FANOUT_PATH, source) == []


def test_setters_beside_an_upsert_that_leaves_their_columns_have_one_class_finding() -> None:
    upsert = """    async def upsert(self, item):
        await self.connection.execute('INSERT INTO item (id, owner) VALUES (%s, %s) ON CONFLICT (id) DO UPDATE SET owner = EXCLUDED.owner', (item.id, item.owner))
"""
    [finding] = StoreFieldUpdateReusesUpsert().check(_FANOUT_PATH, _SETTERS + upsert)
    assert "through 2 field setters (`set_name`, `set_policy`)" in finding.message


@pytest.mark.parametrize(
    ("between", "base"), [("", "ItemContract"), ("class ItemReads(ItemContract):\n    pass\n", "ItemReads")]
)
def test_interface_with_an_implementation_in_the_module_is_judged_by_its_sql(between: str, base: str) -> None:
    interface = """import abc
class ItemContract(abc.ABC):
    @abc.abstractmethod
    async def upsert(self, item): pass
    @abc.abstractmethod
    async def set_name(self, key, name): pass
"""
    source = interface + between + _FANOUT_BASE.replace("class ItemStore:", f"class ItemStore({base}):")
    [finding] = StoreFieldUpdateReusesUpsert().check(_FANOUT_PATH, source)
    assert finding.line > interface.count("\n")
    kept = source.replace("DO UPDATE SET name=EXCLUDED.name", "DO NOTHING")
    assert StoreFieldUpdateReusesUpsert().check(_FANOUT_PATH, kept) == []


def test_abstract_setter_policy_uses_actual_abstract_decorator() -> None:
    source = """import abc
class ItemStore(abc.ABC):
    @abc.abstractmethod
    def upsert(self, item): pass
    @abc.abstractmethod
    def set_name_before_start(self, key, name): pass
"""
    assert len(StoreFieldUpdateReusesUpsert().check(_FANOUT_PATH, source)) == 1
    assert StoreFieldUpdateReusesUpsert().check(_FANOUT_PATH, source.replace("import abc", "import other as abc")) == []


def test_test_and_generated_sources_are_excluded() -> None:
    assert StoreFieldUpdateReusesUpsert().check(Path("tests/item_store.py"), _FANOUT_BASE) == []
    assert StoreFieldUpdateReusesUpsert().check(_FANOUT_PATH, "# Code generated. DO NOT EDIT.\n" + _FANOUT_BASE) == []


def test_repeated_updates_in_one_method_have_one_finding() -> None:
    line = "        await self.cursor.execute('UPDATE item SET name=%s WHERE id=%s AND started_at IS NULL', (name,key))"
    assert len(StoreFieldUpdateReusesUpsert().check(_FANOUT_PATH, _FANOUT_BASE.replace(line, line + "\n" + line))) == 1


@pytest.mark.parametrize(
    "suffix",
    [
        pytest.param("    set_name = other\n", id="class-shadow"),
        pytest.param("    async def set_name(self, key, name):\n        pass\n", id="duplicate-definition"),
        pytest.param("ItemStore.set_name = other\n", id="class-replacement"),
        pytest.param("del ItemStore.set_name\n", id="class-deletion"),
        pytest.param("ItemStore.upsert = other\n", id="command-replacement"),
    ],
)
def test_only_effective_declared_methods_are_reviewed(suffix: str) -> None:
    assert StoreFieldUpdateReusesUpsert().check(_FANOUT_PATH, _FANOUT_BASE + suffix) == []


def test_instance_replacement_is_not_a_declared_setter() -> None:
    source = _FANOUT_BASE.replace(
        "        self.cursor = cursor", "        self.cursor = cursor\n        self.set_name = other"
    )
    assert StoreFieldUpdateReusesUpsert().check(_FANOUT_PATH, source) == []


@pytest.mark.parametrize(
    "replacement",
    [
        pytest.param("        self = other\n        return await self._insert(item)", id="rebound-self"),
        pytest.param("        async def unused():\n            return await self._insert(item)", id="nested-call"),
    ],
)
def test_helper_delegation_requires_the_method_receiver(replacement: str) -> None:
    source = _FANOUT_BASE.replace(
        "    async def upsert(self, item):",
        "    async def upsert(self, item):\n" + replacement + "\n    async def _insert(self, item):",
    )
    assert StoreFieldUpdateReusesUpsert().check(_FANOUT_PATH, source) == []


@pytest.mark.parametrize(
    "definition",
    [
        pytest.param("    @staticmethod\n    async def upsert(self, item):", id="static-self-name"),
        pytest.param("    async def upsert(other, item):", id="nonreceiver-self-name"),
        pytest.param("    @other\n    async def upsert(self, item):", id="unknown-decorator"),
    ],
)
def test_helper_command_requires_an_instance_method(definition: str) -> None:
    source = _FANOUT_BASE.replace(
        "    async def upsert(self, item):",
        definition + "\n        return await self._insert(item)\n    async def _insert(self, item):",
    )
    assert StoreFieldUpdateReusesUpsert().check(_FANOUT_PATH, source) == []


def test_positional_only_receiver_can_delegate() -> None:
    source = _FANOUT_BASE.replace(
        "    async def upsert(self, item):",
        "    async def upsert(self, /, item):\n        return await self._insert(item)\n    async def _insert(self, item):",
    )
    assert len(StoreFieldUpdateReusesUpsert().check(_FANOUT_PATH, source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "import abc\nclass ItemStore:\n    abc = other\n    @abc.abstractmethod\n    def upsert(self, item): pass\n    @abc.abstractmethod\n    def set_name(self, key, name): pass\n",
            id="class-shadows-module",
        ),
        pytest.param(
            "from abc import abstractmethod as abstract\nclass ItemStore:\n    abstract = other\n    @abstract\n    def upsert(self, item): pass\n    @abstract\n    def set_name(self, key, name): pass\n",
            id="class-shadows-alias",
        ),
        pytest.param(
            "import abc\nabc.abstractmethod = other\nclass ItemStore:\n    @abc.abstractmethod\n    def upsert(self, item): pass\n    @abc.abstractmethod\n    def set_name(self, key, name): pass\n",
            id="mutated-decorator",
        ),
        pytest.param(
            "import abc\nclass ItemStore:\n    @other\n    @abc.abstractmethod\n    def upsert(self, item): pass\n    @abc.abstractmethod\n    def set_name(self, key, name): pass\n",
            id="unknown-outer-wrapper",
        ),
    ],
)
def test_abstract_policy_requires_the_runtime_decorator_binding(source: str) -> None:
    assert StoreFieldUpdateReusesUpsert().check(_FANOUT_PATH, source) == []


@pytest.mark.parametrize(
    ("imports", "decorator"),
    [
        pytest.param("    import abc\n", "abc.abstractmethod", id="class-module-import"),
        pytest.param("    from abc import abstractmethod as abstract\n", "abstract", id="class-symbol-alias"),
    ],
)
def test_class_local_abstract_imports_are_recognized(imports: str, decorator: str) -> None:
    source = (
        "class ItemStore:\n"
        + imports
        + f"    @{decorator}\n    def upsert(self, item): pass\n"
        + f"    @{decorator}\n    def set_name(self, key, name): pass\n"
    )
    assert len(StoreFieldUpdateReusesUpsert().check(_FANOUT_PATH, source)) == 1


@pytest.mark.parametrize(
    "replacement",
    [
        pytest.param("@other\nclass ItemStore:", id="class-decorator"),
        pytest.param("class ItemStore(metaclass=Other):", id="metaclass"),
    ],
)
def test_unknown_class_transformations_abstain(replacement: str) -> None:
    assert (
        StoreFieldUpdateReusesUpsert().check(_FANOUT_PATH, _FANOUT_BASE.replace("class ItemStore:", replacement)) == []
    )


def test_known_final_class_decorator_preserves_direct_command() -> None:
    source = "from typing import final\n" + _FANOUT_BASE.replace("class ItemStore:", "@final\nclass ItemStore:")
    assert len(StoreFieldUpdateReusesUpsert().check(_FANOUT_PATH, source)) == 1


def test_precise_ordinary_field_owner_takes_precedence() -> None:
    source = (
        _FANOUT_BASE.replace("class ItemStore:", "class ItemInput:\n    id: str\n    name: str\nclass ItemStore:")
        .replace("upsert(self, item):", "upsert(self, item: ItemInput) -> Item:")
        .replace("set_name(self, key, name):", "set_name(self, key, name) -> Item:")
        .replace(" AND started_at IS NULL", "")
    )
    [finding] = StoreFieldUpdateReusesUpsert().check(_FANOUT_PATH, source)
    assert "repeats fields" in finding.message


_SETTERS = """from psycopg import AsyncConnection
class ItemStore:
    def __init__(self, connection: AsyncConnection):
        self.connection = connection
    async def set_name(self, item_id, name):
        await self.connection.execute('UPDATE item SET name = %s WHERE id = %s', (name, item_id))
    async def set_policy(self, item_id, policy):
        await self.connection.execute('UPDATE item SET policy = %s WHERE id = %s', (policy, item_id))
"""
_SET_POLICY = "'UPDATE item SET policy = %s WHERE id = %s', (policy, item_id)"
_POLICY_CALL = f"        await self.connection.execute({_SET_POLICY})\n"


def test_field_setters_without_an_upsert_have_one_class_finding() -> None:
    [finding] = StoreFieldUpdateReusesUpsert().check(_FANOUT_PATH, _SETTERS)
    assert (finding.line, finding.severity.value) == (2, "warning")
    assert "`item` through 2 field setters (`set_name`, `set_policy`)" in finding.message
    assert "missing row instead of inserting" in finding.message


@pytest.mark.parametrize(
    ("original", "replacement"),
    [
        pytest.param("set_policy", "update_policy", id="update-name"),
        pytest.param("SET policy = %s", "SET policy = %s, updated_at = NOW()", id="timestamp"),
        pytest.param("SET policy = %s", "SET policy = %s, limit_count = %s", id="grouped-fields"),
        pytest.param(
            _POLICY_CALL,
            "        value = policy.value if policy is not None else None\n"
            "        async with self.connection.cursor() as cursor:\n"
            "            await cursor.execute(t'UPDATE item SET policy = {value} WHERE id = {item_id} RETURNING id')\n"
            "            if await cursor.fetchone() is None:\n"
            "                raise LookupError(item_id)\n",
            id="template-with-missing-row-error",
        ),
        pytest.param(_POLICY_CALL, _POLICY_CALL + "        await self.connection.commit()\n", id="commit"),
    ],
)
def test_plain_field_setter_spellings_are_counted(original: str, replacement: str) -> None:
    source = _SETTERS.replace(original, replacement)
    assert source != _SETTERS
    assert len(StoreFieldUpdateReusesUpsert().check(_FANOUT_PATH, source)) == 1


_DOMAIN_WRITES = (
    ("set_policy", "revoke_policy", "domain-verb"),
    ("SET policy = %s", "SET policy = NULL", "fixed-value"),
    ("SET policy = %s", "SET policy = policy + %s", "counter"),
    ("SET policy = %s", "SET policy = COALESCE(%s, policy)", "partial-value"),
    ("SET policy = %s", "SET status = %s", "status"),
    ("SET policy = %s", "SET sync_state = %s", "named-state"),
    ("SET policy = %s", "SET name = %s", "same-field"),
    ("item SET policy", "other SET policy", "different-table"),
    ("policy = %s WHERE id = %s", "policy = %s WHERE email = %s", "different-key"),
    ("policy = %s WHERE id = %s", "policy = %s WHERE id = %s AND deleted_at IS NULL", "row-guard"),
    ("policy = %s WHERE id = %s", "policy = %s WHERE id = ANY(%s)", "bulk"),
    ("    async def set_policy", "    @authorize\n    async def set_policy", "authorization"),
    (
        _POLICY_CALL,
        "        if not allowed(policy):\n            raise ValueError(policy)\n" + _POLICY_CALL,
        "checked-before-write",
    ),
    (_POLICY_CALL, _POLICY_CALL + "        await self.audit.record('policy', item_id)\n", "audited"),
    (
        _POLICY_CALL,
        f"        return allowed(policy) and await self.connection.execute({_SET_POLICY})\n",
        "short-circuit",
    ),
    (
        _POLICY_CALL,
        _POLICY_CALL + _POLICY_CALL.replace("policy", "name"),
        "second-write",
    ),
)


def test_domain_writes_do_not_count_as_field_setters(subtests: pytest.Subtests) -> None:
    for original, replacement, label in _DOMAIN_WRITES:
        with subtests.test(label):
            source = _SETTERS.replace(original, replacement)
            assert source != _SETTERS
            assert StoreFieldUpdateReusesUpsert().check(_FANOUT_PATH, source) == []


@pytest.mark.parametrize("column", ["updated_at", "version"])
def test_shared_revision_predicates_are_compare_and_set_writes(column: str) -> None:
    source = _SETTERS.replace("WHERE id = %s", f"WHERE id = %s AND {column} = %s")
    assert StoreFieldUpdateReusesUpsert().check(_FANOUT_PATH, source) == []


def test_shared_tenant_scope_still_counts() -> None:
    source = _SETTERS.replace("WHERE id = %s", "WHERE organization_id = %s AND id = %s")
    assert len(StoreFieldUpdateReusesUpsert().check(_FANOUT_PATH, source)) == 1


def test_per_field_reads_are_not_reported() -> None:
    source = (
        _SETTERS.replace("set_", "get_")
        .replace("UPDATE item SET name = %s", "SELECT name FROM item")
        .replace("UPDATE item SET policy = %s", "SELECT policy FROM item")
        .replace("(name, item_id))", "(item_id,))")
        .replace("(policy, item_id))", "(item_id,))")
    )
    assert "SELECT policy FROM item WHERE id = %s', (item_id,)" in source
    assert StoreFieldUpdateReusesUpsert().check(_FANOUT_PATH, source) == []


def test_method_findings_replace_the_class_finding() -> None:
    upsert = """    async def upsert(self, item):
        await self.connection.execute('INSERT INTO item(id, name, policy) VALUES (%s, %s, %s) ON CONFLICT(id) DO UPDATE SET name = EXCLUDED.name, policy = EXCLUDED.policy', (item.id, item.name, item.policy))
"""
    findings = StoreFieldUpdateReusesUpsert().check(_FANOUT_PATH, _SETTERS + upsert)
    assert [finding.line for finding in findings] == [5, 7]


_INSERT_ONLY = """from contextlib import suppress
from psycopg import AsyncConnection, AsyncCursor
from psycopg.errors import UniqueViolation
class ItemStore:
    def __init__(self, connection: AsyncConnection):
        self.connection = connection
    async def upsert(self, item):
        async with self.connection.cursor() as cursor:
            await cursor.execute('INSERT INTO item (owner_id, name) VALUES (%s, %s)', (item.owner_id, item.name))
"""
_INSERT_CALL = "            await cursor.execute('INSERT INTO item (owner_id, name) VALUES (%s, %s)', (item.owner_id, item.name))\n"
_LOCK_CALL = "            await cursor.execute('SELECT 1 FROM owner WHERE id = %s FOR SHARE', (item.owner_id,))\n"
_DELETE_CALL = "            await cursor.execute('DELETE FROM item WHERE owner_id = %s', (item.owner_id,))\n"
_UPDATE_CALL = (
    "            await cursor.execute('UPDATE item SET name = %s WHERE owner_id = %s', (item.name, item.owner_id))\n"
)
_INSERT_HELPER = (
    "            await self._insert(cursor, item)\n"
    "    async def _insert(self, cursor: AsyncCursor, item):\n"
    "            await cursor.execute('INSERT INTO item (owner_id, name) VALUES (%s, %s)', (item.owner_id, item.name))\n"
)


_INSERT_ONLY_SHAPES = (
    ("", "", "direct"),
    ("(%s, %s)', (item", "(%s, %s) RETURNING id', (item", "returning"),
    (
        "await cursor.execute('INSERT INTO item (owner_id, name) VALUES (%s, %s)', (item.owner_id, item.name))",
        "await cursor.execute(t'INSERT INTO item (owner_id, name) VALUES ({item.owner_id}, {item.name}) RETURNING {FIELDS:q}')",
        "shared-returned-columns",
    ),
    (
        "(owner_id, name) VALUES (%s, %s)",
        "(owner_id, name) SELECT owner_id, name FROM draft WHERE id = %s",
        "insert-select",
    ),
    (_INSERT_CALL, _INSERT_HELPER, "private-helper"),
    (
        _INSERT_CALL,
        _LOCK_CALL + _INSERT_CALL,
        "lock-before-insert",
    ),
)


def test_upsert_that_only_inserts_is_reported(subtests: pytest.Subtests) -> None:
    for original, replacement, label in _INSERT_ONLY_SHAPES:
        with subtests.test(label):
            source = _INSERT_ONLY.replace(original, replacement) if original else _INSERT_ONLY
            assert (source != _INSERT_ONLY) == bool(original)
            [finding] = StoreFieldUpdateReusesUpsert().check(_FANOUT_PATH, source)
            assert (finding.line, finding.severity.value) == (7, "warning")
            assert "Name it `create`" in finding.message


_UPSERTS_THAT_MAY_KEEP_OR_CHANGE_A_ROW = (
    ("def upsert(", "def create(", "create-name"),
    ("def upsert(", "def upserted(", "other-word"),
    ("(%s, %s)', (item", "(%s, %s) ON CONFLICT (owner_id) DO UPDATE SET name = EXCLUDED.name', (item", "update"),
    ("(%s, %s)', (item", "(%s, %s) ON CONFLICT DO NOTHING', (item", "keep-existing"),
    ("(%s, %s)', (item", "(%s, %s) {conflict}'.format(conflict=policy), (item", "composed-clause"),
    ("VALUES (%s, %s)", "SELECT %s, %s WHERE NOT EXISTS (SELECT 1 FROM item)", "guarded-insert"),
    ("'INSERT INTO", "'WITH old AS (DELETE FROM item RETURNING id) INSERT INTO", "replace-in-cte"),
    (
        _INSERT_CALL,
        _DELETE_CALL + _INSERT_CALL,
        "replace",
    ),
    (
        _INSERT_CALL,
        _INSERT_CALL + _UPDATE_CALL,
        "separate-update",
    ),
    (_INSERT_CALL, _INSERT_CALL + "            await cursor.execute(build_update(item))\n", "unknown-statement"),
    (_INSERT_CALL, _INSERT_CALL + "            await save_name(cursor, item)\n", "cursor-handed-over"),
    (
        _INSERT_CALL,
        _INSERT_CALL + "            await save_name(connection=cursor.connection)\n",
        "connection-handed-over",
    ),
    (_INSERT_CALL, _INSERT_CALL + "            await self.items.update(item)\n", "other-store-writes"),
    (
        _INSERT_CALL,
        _INSERT_CALL + "            items = self.items\n            await items.update(item)\n",
        "aliased-store-writes",
    ),
    (_INSERT_CALL, _INSERT_CALL + "            await save_name(self.connection, item)\n", "own-connection-handed-over"),
    (
        _INSERT_CALL,
        "            other = self.connection.cursor()\n" + _INSERT_CALL + "            await save_name(other, item)\n",
        "assigned-cursor-handed-over",
    ),
    (_INSERT_CALL, _INSERT_CALL + "            await save_name(self, item)\n", "store-handed-over"),
    (_INSERT_CALL, _INSERT_CALL + "            await self._inherited(item)\n", "inherited-helper"),
    (
        _INSERT_CALL,
        _INSERT_CALL
        + "            await self._rename(item)\n    @classmethod\n    async def _rename(cls, item):\n        await rename(item)\n",
        "class-method-after-insert",
    ),
    (
        _INSERT_CALL,
        _INSERT_HELPER.replace("    async def _insert(self", "    @classmethod\n    async def _insert(self"),
        "class-method",
    ),
    (
        _INSERT_CALL,
        "            try:\n    "
        + _INSERT_CALL
        + "            except UniqueViolation:\n                return await self.get(item)\n",
        "handled-duplicate",
    ),
    (_INSERT_CALL, "            with suppress(UniqueViolation):\n    " + _INSERT_CALL, "suppressed-duplicate"),
)


def test_upsert_that_may_keep_or_change_a_row_is_not_reported(subtests: pytest.Subtests) -> None:
    for original, replacement, label in _UPSERTS_THAT_MAY_KEEP_OR_CHANGE_A_ROW:
        with subtests.test(label):
            source = _INSERT_ONLY.replace(original, replacement)
            assert source != _INSERT_ONLY
            assert StoreFieldUpdateReusesUpsert().check(_FANOUT_PATH, source) == []


def test_only_the_inner_insert_only_upsert_is_reported() -> None:
    source = _INSERT_ONLY.replace("def upsert(self, item)", "def upsert_many(self, item)") + (
        "    async def upsert(self, item):\n        return await self.upsert_many(item)\n"
    )
    [finding] = StoreFieldUpdateReusesUpsert().check(_FANOUT_PATH, source)
    assert finding.line == 7
    assert "Name it `create_many`" in finding.message
