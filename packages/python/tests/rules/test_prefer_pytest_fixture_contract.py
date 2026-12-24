from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._file_context import PythonFileContext
from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules._project_index import ProjectIndexSet
from sarj_python_lint.rules.prefer_pytest_fixture_contract import PreferPytestFixtureContract


_RULE_ID = PreferPytestFixtureContract.id
_CLASSES = "import pytest\nfrom abc import ABC, abstractmethod\nclass Store(ABC):\n    @abstractmethod\n    def read(self) -> int: ...\nclass SqlStore(Store):\n    def read(self) -> int: return 1\n    def explain(self) -> str: return 'query plan'\n"
_PROJECT_CONTRACT_SOURCES = {
    "app/__init__.py": "",
    "app/contracts.py": "from abc import ABC, abstractmethod\nclass Store(ABC):\n    @abstractmethod\n    def read(self) -> int: ...\n",
    "app/adapters.py": "from app.contracts import Store\nclass SqlStore(Store):\n    def read(self) -> int: return 1\n",
    "app/other.py": "class Store:\n    def read(self) -> int: return 0\n",
}


if TYPE_CHECKING:
    from collections.abc import Mapping

    from sarj_python_lint.rule_base import Diagnostic, ProjectRule, Rule


@pytest.fixture
def rule() -> ProjectRule:
    return PreferPytestFixtureContract()


def test_documented_examples() -> None:
    verify_native_rule(PreferPytestFixtureContract, analyze)


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("", id="empty"),
        pytest.param("def test_plain(): ...", id="no-parameters"),
        pytest.param("def test_plain(value): ...", id="unannotated-positional"),
        pytest.param("async def test_plain(value): ...", id="unannotated-async"),
        pytest.param("def test_plain(*, value): ...", id="unannotated-keyword-only"),
        pytest.param("def test_plain(value: object, /): ...", id="excluded-positional-only"),
        pytest.param("def test_plain(*values: object, **extras: object): ...", id="excluded-variadic"),
    ],
)
def test_irrelevant_files_do_not_require_project_contract_facts(rule: ProjectRule, source: str) -> None:
    context = PythonFileContext(Path("tests/test_plain.py"), source)
    assert context.tree is not None
    context.session.project = ProjectIndexSet({}, sealed=True)
    assert rule.check_context(context) == []


@pytest.mark.parametrize(
    ("annotation", "body", "expected"),
    [
        ("SqlStore", "return SqlStore()", 1),
        ('"SqlStore"', "return SqlStore()", 1),
        ("Store", "return SqlStore()", 0),
        ("type[SqlStore]", "return SqlStore", 0),
        ("list[SqlStore]", "return [SqlStore()]", 0),
        ("SqlStore | None", "return SqlStore()", 0),
    ],
    ids=["concrete", "forward", "abstract", "factory", "collection", "union"],
)
def test_fixture_instance_annotation(rule: Rule, annotation: str, body: str, expected: int) -> None:
    source = _CLASSES + f"@pytest.fixture\ndef store() -> {annotation}:\n    {body}\n"
    assert len(rule.check(Path("tests/conftest.py"), source)) == expected


@pytest.mark.parametrize("wrapper", ["Iterator", "AsyncIterator", "Generator", "AsyncGenerator"])
def test_yield_fixture_contract(rule: Rule, wrapper: str) -> None:
    source = (
        _CLASSES
        + f"from collections.abc import {wrapper}\n@pytest.fixture\ndef store() -> {wrapper}[SqlStore]:\n    yield SqlStore()\n"
    )
    assert len(rule.check(Path("tests/conftest.py"), source)) == 1


@pytest.mark.parametrize("member", ["read", "explain"])
def test_implementation_specific_local_consumers_keep_concrete_contract(rule: Rule, member: str) -> None:
    source = (
        _CLASSES
        + f"@pytest.fixture\ndef store() -> SqlStore:\n    return SqlStore()\ndef test_read(store: SqlStore):\n    assert store.{member}()\n"
    )
    assert len(rule.check(Path("tests/test_store.py"), source)) == (2 if member == "read" else 0)


def test_protocol_contract_and_renamed_fixture(rule: Rule) -> None:
    source = "import pytest\nfrom typing import Protocol\nclass Store(Protocol):\n    def read(self) -> int: ...\nclass SqlStore(Store):\n    def read(self) -> int: return 1\n@pytest.fixture(name='store')\ndef sql_store() -> SqlStore:\n    return SqlStore()\n"
    assert len(rule.check(Path("tests/conftest.py"), source)) == 1


@pytest.mark.parametrize(
    "replacement",
    [
        "def store() -> SqlStore:",
        "@custom\ndef store() -> SqlStore:",
        "@pytest.fixture\ndef store() -> Unknown:",
        "@pytest.fixture\ndef store() -> Store:",
    ],
)
def test_unresolved_and_nonfixture_contracts(rule: Rule, replacement: str) -> None:
    source = _CLASSES + replacement + "\n    return SqlStore()\n"
    assert rule.check(Path("tests/conftest.py"), source) == []


def test_plain_abc_without_abstract_members_is_not_a_service_contract(rule: Rule) -> None:
    source = (
        _CLASSES.replace("    @abstractmethod\n", "")
        + "@pytest.fixture\ndef store() -> SqlStore:\n    return SqlStore()\n"
    )
    assert rule.check(Path("tests/conftest.py"), source) == []


def test_fixture_retains_its_inherited_abstract_contract(rule: Rule) -> None:
    source = "import pytest\nfrom abc import ABC, abstractmethod\nclass Store(ABC):\n    @abstractmethod\n    def read(self) -> int: ...\nclass SpecializedStore(Store): pass\nclass SqlStore(SpecializedStore):\n    def read(self) -> int: return 1\n@pytest.fixture\ndef store() -> SpecializedStore:\n    return SqlStore()\n"
    assert rule.check(Path("tests/conftest.py"), source) == []


def test_concrete_fixture_uses_the_nearest_inherited_abstract_contract(rule: Rule) -> None:
    source = "import pytest\nfrom abc import ABC, abstractmethod\nclass Store(ABC):\n    @abstractmethod\n    def read(self) -> int: ...\nclass SpecializedStore(Store): pass\nclass SqlStore(SpecializedStore):\n    def read(self) -> int: return 1\n@pytest.fixture\ndef store() -> SqlStore:\n    return SqlStore()\n"
    [finding] = rule.check(Path("tests/conftest.py"), source)
    assert "`SpecializedStore` contract" in finding.message


def test_fixture_contract_suppression_and_generated_source(rule: Rule) -> None:
    source = (
        _CLASSES
        + "@pytest.fixture\ndef store() -> SqlStore:  # sarj-noqa: SARJ550 -- this fixture exposes SQL implementation hooks\n    return SqlStore()\n"
    )
    assert rule.check(Path("tests/conftest.py"), source) == []
    generated = "# Generated by protoc. Do not edit.\n" + source.replace(
        "  # sarj-noqa: SARJ550 -- this fixture exposes SQL implementation hooks", ""
    )
    assert rule.check(Path("tests/conftest.py"), generated) == []
    assert rule.check(Path("tests/conftest.py"), "def fixture(:") == []


@pytest.mark.parametrize(
    "consumer",
    [
        "def test_read(store: SqlStore) -> None:\n    assert store.read() == 1\n",
        "async def test_read(*, store: SqlStore) -> None:\n    assert store.read() == 1\n",
        "@pytest.fixture\ndef result(store: SqlStore) -> int:\n    return store.read()\n",
        "def test_read(store: SqlStore) -> None:\n    alias = store\n    assert alias.read() == 1\n",
        "def test_read(store: SqlStore) -> None:\n    assert store is not None\n    assert store.read() == 1\n",
        "class TestRead:\n    def test_read(self, store: SqlStore) -> None:\n        assert store.read() == 1\n",
    ],
)
def test_injected_parameters_use_the_existing_consumed_contract(rule: Rule, consumer: str) -> None:
    findings = rule.check(Path("tests/test_store.py"), _CLASSES + consumer)
    [finding] = findings
    assert finding.severity is Severity.ERROR
    assert "Injected `store`" in finding.message
    assert "`Store` contract" in finding.message


@pytest.mark.parametrize(
    "consumer",
    [
        "def test_read(store: SqlStore = SqlStore()) -> None:\n    assert store.read() == 1\n",
        "def test_read(store: SqlStore, /) -> None:\n    assert store.read() == 1\n",
        "def helper(store: SqlStore) -> None:\n    assert store.read() == 1\n",
        "def test_plan(store: SqlStore) -> None:\n    assert store.explain() == 'query plan'\n",
        "@pytest.fixture\ndef plan(store: SqlStore) -> str:\n    return store.explain()\n",
        "def test_plan(store: SqlStore) -> None:\n    alias = store\n    assert alias.explain() == 'query plan'\n",
        "def test_read(store: SqlStore) -> None:\n    alias: SqlStore = store\n    assert alias.read() == 1\n",
        "def test_plan(store: SqlStore) -> None:\n    callback = lambda: store.explain()\n    assert callback()\n",
        "def test_read(store: SqlStore) -> None:\n    consume(store)\n    assert store.read() == 1\n",
        "def test_read(store: SqlStore) -> None:\n    assert isinstance(store, SqlStore)\n    assert store.read() == 1\n",
        "def test_read(store: SqlStore) -> None:\n    assert type(store) is SqlStore\n",
        "@pytest.mark.parametrize('store', [SqlStore()])\ndef test_read(store: SqlStore) -> None:\n    assert store.read() == 1\n",
        "pytestmark = pytest.mark.parametrize('store', [SqlStore()])\ndef test_read(store: SqlStore) -> None:\n    assert store.read() == 1\n",
        "class TestRead:\n    pytestmark = pytest.mark.parametrize('store', [SqlStore()])\n    def test_read(self, store: SqlStore) -> None:\n        assert store.read() == 1\n",
        "class Helper:\n    def test_read(self, store: SqlStore) -> None:\n        assert store.read() == 1\n",
        "class TestRead:\n    __test__ = False\n    def test_read(self, store: SqlStore) -> None:\n        assert store.read() == 1\n",
        "class TestRead:\n    def __init__(self) -> None: pass\n    def test_read(self, store: SqlStore) -> None:\n        assert store.read() == 1\n",
        "def test_read(store: SqlStore) -> None:\n    assert store.read() == 1\ntest_read.__test__ = False\n",
        "from collections.abc import Iterator\ndef test_read(stores: Iterator[SqlStore]) -> None:\n    assert next(stores).read() == 1\n",
        "@wrapper\ndef test_read(store: SqlStore) -> None:\n    assert store.read() == 1\n",
    ],
)
def test_noninjected_and_implementation_specific_parameters_remain_concrete(rule: Rule, consumer: str) -> None:
    assert rule.check(Path("tests/test_store.py"), _CLASSES + consumer) == []


@pytest.mark.parametrize(("contract_result", "concrete_result"), [("object", "str"), ("int", "str")])
def test_concrete_operation_postconditions_are_not_widened(
    rule: Rule, contract_result: str, concrete_result: str
) -> None:
    source = _CLASSES.replace("def read(self) -> int: ...", f"def read(self) -> {contract_result}: ...").replace(
        "def read(self) -> int: return 1", f"def read(self) -> {concrete_result}: return 'value'"
    )
    source += "def test_read(store: SqlStore) -> None:\n    assert store.read().upper() == 'VALUE'\n"
    assert rule.check(Path("tests/test_store.py"), source) == []


@pytest.mark.parametrize("call", ["Router(store)", "Router(store=store)"])
def test_composition_fixture_parameters_are_independent_of_the_return_contract(rule: Rule, call: str) -> None:
    source = _CLASSES + (
        "class Router:\n    def __init__(self, store: Store) -> None:\n        self.store = store\n"
        f"@pytest.fixture\ndef router(store: SqlStore) -> Router:\n    return {call}\n"
    )
    [finding] = rule.check(Path("tests/conftest.py"), source)
    assert "Injected `store`" in finding.message


@pytest.mark.parametrize("formal", ["Store", "SqlStore", "Unknown"])
def test_forwarding_resolves_the_callees_own_module(rule: ProjectRule, tmp_path: Path, formal: str) -> None:
    (tmp_path / "pyproject.toml").write_text(
        "[project]\nname = 'fixture-contract'\nversion = '0.0.0'\n", encoding="utf-8"
    )
    sources = {
        "app/__init__.py": "",
        "app/contracts.py": "from abc import ABC, abstractmethod\nclass Store(ABC):\n    @abstractmethod\n    def read(self) -> int: ...\n",
        "app/adapters.py": "from app.contracts import Store\nclass SqlStore(Store):\n    def read(self) -> int: return 1\n",
        "app/router.py": f"from app.contracts import Store\nfrom app.adapters import SqlStore\nclass Router:\n    def __init__(self, store: {formal}) -> None:\n        self.store = store\n",
        "tests/conftest.py": "import pytest\nfrom app.adapters import SqlStore as Backend\nfrom app.router import Router as Target\n@pytest.fixture\ndef router(store: Backend) -> Target:\n    return Target(store=store)\n",
    }
    paths: list[Path] = []
    for relative, source in sources.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        paths.append(path)
    rule.prepare(ProjectIndexSet.build(paths, {tmp_path / name: source for name, source in sources.items()}))
    focus = tmp_path / "tests/conftest.py"
    findings = rule.check(focus, sources["tests/conftest.py"])
    assert len(findings) == (1 if formal == "Store" else 0)


@pytest.mark.parametrize(
    "consumer",
    [
        "pytestmark: object = pytest.mark.parametrize('store', [SqlStore()])\ndef test_read(store: SqlStore) -> None:\n    assert store.read() == 1\n",
        "class TestRead:\n    pytestmark: object = pytest.mark.parametrize('store', [SqlStore()])\n    def test_read(self, store: SqlStore) -> None:\n        assert store.read() == 1\n",
        "class TestOuter:\n    pytestmark = pytest.mark.parametrize('store', [SqlStore()])\n    class TestInner:\n        def test_read(self, store: SqlStore) -> None:\n            assert store.read() == 1\n",
        "def pytest_generate_tests(metafunc):\n    metafunc.parametrize('store', [SqlStore()])\ndef test_read(store: SqlStore) -> None:\n    assert store.read() == 1\n",
        "__test__: bool = False\ndef test_read(store: SqlStore) -> None:\n    assert store.read() == 1\n",
        "class TestRead:\n    __test__: bool = False\n    def test_read(self, store: SqlStore) -> None:\n        assert store.read() == 1\n",
        "def test_read(store: SqlStore) -> None:\n    assert store.read() == 1\ntest_read.__test__: bool = False\n",
        "@pytest.fixture\ndef result(store: SqlStore) -> int:\n    return store.read()\nresult = None\n",
        "@pytest.fixture\ndef result(store: SqlStore) -> int:\n    return store.read()\ndel result\n",
    ],
)
def test_collection_and_injection_review_boundaries(rule: Rule, consumer: str) -> None:
    assert rule.check(Path("tests/test_store.py"), _CLASSES + consumer) == []


@pytest.mark.parametrize(
    "consumer",
    [
        "def keep(function): return function\n@pytest.fixture\n@keep\ndef store() -> SqlStore:\n    return SqlStore()\n",
        "def keep(function): return function\n@pytest.fixture\ndef store() -> SqlStore:\n    return SqlStore()\n@keep\ndef test_plan(store: SqlStore) -> None:\n    assert store.explain()\n",
        "def keep(function): return function\n@pytest.fixture\ndef store() -> SqlStore:\n    return SqlStore()\n@pytest.fixture\n@keep\ndef plan(store: SqlStore) -> str:\n    return store.explain()\n",
        "EXPORTED_NAME = 'store'\n@pytest.fixture(name=EXPORTED_NAME)\ndef sql_store() -> SqlStore:\n    return SqlStore()\ndef test_plan(store: SqlStore) -> None:\n    assert store.explain()\n",
        "from collections.abc import Iterator\n@pytest.fixture\ndef stores() -> Iterator[SqlStore]:\n    return iter([SqlStore()])\n",
        "@pytest.fixture\ndef store() -> SqlStore:\n    return SqlStore()\n@pytest.mark.parametrize('store', ['sql'], indirect=True)\ndef test_plan(store: SqlStore) -> None:\n    assert store.explain()\n",
    ],
)
def test_fixture_exports_preserve_reviewed_concrete_consumers(rule: Rule, consumer: str) -> None:
    assert rule.check(Path("tests/test_store.py"), _CLASSES + consumer) == []


@pytest.mark.parametrize("indirect", ["True", "['store']", "('store',)"])
def test_literal_indirect_parametrization_is_fixture_injection(rule: Rule, indirect: str) -> None:
    source = _CLASSES + (
        f"@pytest.mark.parametrize('store', ['sql'], indirect={indirect})\n"
        "def test_read(store: SqlStore) -> None:\n    assert store.read() == 1\n"
    )
    [finding] = rule.check(Path("tests/test_store.py"), source)
    assert "Injected `store`" in finding.message


def test_constructor_new_keeps_its_concrete_input_requirement(rule: Rule) -> None:
    source = _CLASSES + (
        "class Router:\n"
        "    def __new__(cls, store: SqlStore):\n        store.explain()\n        return super().__new__(cls)\n"
        "    def __init__(self, store: Store) -> None:\n        self.store = store\n"
        "@pytest.fixture\ndef router(store: SqlStore) -> Router:\n    return Router(store)\n"
    )
    assert rule.check(Path("tests/conftest.py"), source) == []


@pytest.mark.parametrize("concrete_use", ["", "    store.explain()\n"])
def test_composition_checks_each_injected_collaborator_independently(rule: Rule, concrete_use: str) -> None:
    collaborators = [
        ("Store", "SqlStore", "store"),
        ("Prompt", "PromptImpl", "prompt"),
        ("Settings", "SettingsImpl", "settings"),
        ("Catalog", "MemoryCatalog", "catalog"),
    ]
    fragments = ["import pytest\nfrom abc import ABC, abstractmethod\n"]
    for contract, implementation, _name in collaborators:
        fragments.append(
            f"class {contract}(ABC):\n    @abstractmethod\n    def read(self) -> int: ...\n"
            f"class {implementation}({contract}):\n    def read(self) -> int: return 1\n"
            "    def explain(self) -> str: return 'implementation'\n"
        )
    source = "".join(fragments)
    inputs = ", ".join(f"{name}: {contract}" for contract, _implementation, name in collaborators)
    parameters = ", ".join(f"{name}: {implementation}" for _contract, implementation, name in collaborators)
    arguments = ", ".join(f"{name}={name}" for _contract, _implementation, name in collaborators)
    source += f"class Router:\n    def __init__(self, *, {inputs}) -> None: pass\n"
    source += f"@pytest.fixture\ndef router({parameters}) -> Router:\n{concrete_use}    return Router({arguments})\n"
    findings = rule.check(Path("tests/conftest.py"), source)
    expected = {name for _contract, _implementation, name in collaborators} - ({"store"} if concrete_use else set())
    assert len(findings) == len(expected)
    assert all(any(f"Injected `{name}`" in finding.message for finding in findings) for name in expected)


def test_forwarding_accepts_a_distant_abstract_ancestor(rule: Rule) -> None:
    source = (
        "import pytest\nfrom abc import ABC, abstractmethod\n"
        "class Root(ABC):\n    @abstractmethod\n    def read(self) -> int: ...\n"
        "class Middle(Root): pass\nclass Leaf(Middle): pass\n"
        "class SqlStore(Leaf):\n    def read(self) -> int: return 1\n"
        "def consume(store: Root) -> int:\n    return store.read()\n"
        "@pytest.fixture\ndef result(store: SqlStore) -> int:\n    return consume(store)\n"
    )
    [finding] = rule.check(Path("tests/conftest.py"), source)
    assert "`Leaf` contract" in finding.message


@pytest.mark.parametrize(
    "body",
    [
        "    def plan() -> str:\n        nonlocal store\n        return store.explain()\n    assert plan()\n",
        "    assert [store.explain() for store in [store]]\n",
        "    alias = store\n    def plan() -> str:\n        nonlocal alias\n        return alias.explain()\n    assert plan()\n",
    ],
)
def test_hidden_captures_do_not_prove_a_complete_contract(rule: Rule, body: str) -> None:
    source = _CLASSES + "def test_plan(store: SqlStore) -> None:\n    assert store.read() == 1\n" + body
    assert rule.check(Path("tests/test_store.py"), source) == []


@pytest.mark.parametrize(
    "implementation",
    [
        "class Reader:\n    def sql_read(self) -> str: return 'value'\n    read = sql_read\nclass SqlStore(Reader, Store): pass\n",
        "class SqlStore(Store):\n    def sql_read(self) -> str: return 'value'\n    read, marker = sql_read, None\n",
        "class SqlStore(Store):\n    def sql_read(self) -> str: return 'value'\n    if True:\n        read = sql_read\n",
        "class SqlStore(Store):\n    def __init__(instance):\n        instance.read = instance.sql_read\n    def sql_read(self) -> str: return 'value'\n",
        "class SqlStore(Store):\n    def __init__(self):\n        instance = self\n        instance.read = instance.sql_read\n    def sql_read(self) -> str: return 'value'\n",
        "class SqlStore(Store):\n    def read(self) -> object: return object()\n    if True:\n        def read(self) -> str: return 'value'\n",
        "class SqlStore(Store):\n    def sql_read(self) -> str: return 'value'\n    try:\n        raise ValueError\n    except ValueError:\n        read = sql_read\n",
        "class SqlStore(Store):\n    def sql_read(self) -> str: return 'value'\n    match 1:\n        case 1:\n            read = sql_read\n",
        "def text_read(self) -> str: return 'value'\nclass SqlStore(Store):\n    def read(self) -> object: return object()\n    match (text_read,):\n        case (read,):\n            pass\n",
        "class TextReader:\n    def read(self) -> str: return 'value'\nclass SqlStore(TextReader, Store):\n    def read(self) -> object: return object()\n    try:\n        raise ValueError\n    except ValueError as read:\n        pass\n",
    ],
)
def test_member_masks_preserve_concrete_postconditions(rule: Rule, implementation: str) -> None:
    source = (
        "import pytest\nfrom typing import Protocol\nclass Store(Protocol):\n    def read(self) -> object: ...\n"
        + implementation
        + "def test_text(store: SqlStore) -> None:\n    assert store.read().upper() == 'VALUE'\n"
    )
    assert rule.check(Path("tests/test_store.py"), source) == []


def test_inherited_metaclass_constructor_retains_its_concrete_requirement(rule: Rule) -> None:
    source = _CLASSES + (
        "class Meta(type):\n    def __call__(cls, store: SqlStore):\n        store.explain()\n        return super().__call__(store)\n"
        "class Parent(metaclass=Meta): pass\nclass Router(Parent):\n    def __init__(self, store: Store) -> None: pass\n"
        "@pytest.fixture\ndef router(store: SqlStore) -> Router:\n    return Router(store)\n"
    )
    assert rule.check(Path("tests/conftest.py"), source) == []


def test_foreign_rebound_base_cannot_supply_a_contract(rule: ProjectRule, tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'rebound-base'\nversion = '0.0.0'\n", encoding="utf-8")
    sources = {
        "app/__init__.py": "",
        "app/contracts.py": "from abc import ABC, abstractmethod\nclass Store(ABC):\n    @abstractmethod\n    def read(self) -> int: ...\n",
        "app/adapters.py": "from app.contracts import Store\nclass Other:\n    def read(self) -> int: return 1\nStore = Other\nclass SqlStore(Store):\n    def read(self) -> int: return 1\n",
        "tests/test_store.py": "from app.adapters import SqlStore\ndef test_read(store: SqlStore) -> None:\n    assert store.read() == 1\n",
    }
    paths: list[Path] = []
    for relative, source in sources.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        paths.append(path)
    rule.prepare(ProjectIndexSet.build(paths, {tmp_path / name: source for name, source in sources.items()}))
    assert rule.check(tmp_path / "tests/test_store.py", sources["tests/test_store.py"]) == []


@pytest.mark.parametrize(
    "consumer",
    [
        "@pytest.fixture\ndef store() -> SqlStore:\n    return SqlStore()\nclass Base:\n    def test_plan(self, store: SqlStore) -> None:\n        assert store.explain()\nclass TestRead(Base): pass\n",
        "def test_read(store: SqlStore) -> None:\n    assert store.read() == 1\ntest_read.pytestmark = pytest.mark.parametrize('store', [SqlStore()])\n",
        "def test_read(store: SqlStore) -> None:\n    assert store.read() == 1\ntest_read.pytestmark.append(custom)\n",
    ],
)
def test_inherited_consumers_and_owned_marks_remain_conservative(rule: Rule, consumer: str) -> None:
    assert rule.check(Path("tests/test_store.py"), _CLASSES + consumer) == []


def test_unclassified_deep_branch_does_not_become_a_single_contract(rule: Rule) -> None:
    fragments = [
        _CLASSES,
        "class Other(ABC):\n    @abstractmethod\n    def other(self) -> int: ...\n",
        "class D0(Other):\n    def other(self) -> int: return 1\n",
    ]
    fragments.extend(f"class D{index}(D{index - 1}): pass\n" for index in range(1, 9))
    fragments.append(
        "class Impl(Store, D8):\n    def read(self) -> int: return 1\n"
        "@pytest.fixture\ndef instance() -> Impl:\n    return Impl()\n"
    )
    assert rule.check(Path("tests/conftest.py"), "".join(fragments)) == []


def test_generic_fixture_exports_remain_excluded(rule: Rule) -> None:
    source = _CLASSES.replace("class SqlStore(Store):", "class SqlStore[T](Store):")
    source += "@pytest.fixture\ndef store() -> SqlStore:\n    return SqlStore[int]()\n"
    assert rule.check(Path("tests/conftest.py"), source) == []


@pytest.mark.parametrize(
    "sources",
    [
        {
            "app/models.py": _CLASSES,
            "app/router.py": "from typing import TypeAlias\nfrom app.models import Store, SqlStore\nAccepted: TypeAlias = Store\nclass Router:\n    Accepted = SqlStore\n    def __init__(self, store: Accepted) -> None: pass\n",
            "tests/conftest.py": "import pytest\nfrom app.models import SqlStore\nfrom app.router import Router\n@pytest.fixture\ndef router(store: SqlStore) -> Router:\n    return Router(store)\n",
        },
        {
            "app/kinds.py": "from typing import Self as Current\n",
            "tests/conftest.py": "from abc import ABC, abstractmethod\nfrom app.kinds import Current\nclass Store(ABC):\n    @abstractmethod\n    def clone(self) -> Current: ...\nclass SqlStore(Store):\n    def clone(self) -> Current: return self\n    def explain(self) -> str: return 'plan'\ndef test_clone(store: SqlStore) -> None:\n    assert store.clone().explain()\n",
        },
    ],
    ids=["class-alias-shadowing", "re-exported-owner-relative-self"],
)
def test_opaque_annotation_origins_preserve_concrete_guarantees(
    rule: ProjectRule, tmp_path: Path, sources: dict[str, str]
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        "[project]\nname = 'annotation-origin'\nversion = '0.0.0'\n", encoding="utf-8"
    )
    sources = {"app/__init__.py": "", **sources}
    paths: list[Path] = []
    for relative, source in sources.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        paths.append(path)
    rule.prepare(ProjectIndexSet.build(paths, {tmp_path / name: source for name, source in sources.items()}))
    assert rule.check(tmp_path / "tests/conftest.py", sources["tests/conftest.py"]) == []


@pytest.mark.parametrize(
    ("kinds", "expected"),
    [
        pytest.param("from typing import NewType\nKind = NewType('Kind', str)\n", 1, id="new-type"),
        pytest.param("type Kind = dict[str, Kind] | list[Kind] | str | None\n", 1, id="recursive-type-statement"),
        pytest.param("from typing import Literal\ntype Kind = Literal['a', 'b']\n", 1, id="literal"),
        pytest.param("from typing import TypeAlias\nKind: TypeAlias = str\n", 1, id="explicit-alias"),
        pytest.param("class A: ...\nclass B: ...\nKind = A | B\n", 1, id="class-union"),
        pytest.param("from app.origin import Kind\n", 1, id="re-exported-new-type"),
        pytest.param("import app.origin as origin\ntype Kind = origin.Kind | None\n", 1, id="module-qualified"),
        pytest.param(
            "from dataclasses import dataclass\n@dataclass(frozen=True)\nclass Kind: ...\n", 1, id="decorated-class"
        ),
        pytest.param("from typing import Self\ntype Kind = Self\n", 0, id="self"),
        pytest.param("from typing import Self\ntype Inner = Self\ntype Kind = Inner | None\n", 0, id="nested-self"),
        pytest.param("from typing import Optional\nKind = Optional['Self']\n", 0, id="quoted-self"),
        pytest.param("from typing import TypeVar\nKind = TypeVar('Kind')\n", 0, id="type-variable"),
        pytest.param("type Kind = str\nKind = make()\n", 0, id="rebound-alias"),
        pytest.param("str = os.sep\ntype Kind = str\n", 0, id="shadowed-builtin"),
        pytest.param("type Kind = Missing\n", 0, id="unknown-name"),
        pytest.param("from uuid import UUID\ntype Kind = UUID | None\n", 1, id="standard-library"),
        pytest.param("from typing import Annotated\ntype Kind = Annotated[str, make('x')]\n", 1, id="annotated"),
        pytest.param(
            "import sys\nif sys.version_info >= (3, 11):\n    from typing import Self as Kind\nelse:\n    class Kind: ...\n",
            0,
            id="self-with-class-fallback",
        ),
        pytest.param(
            "from typing import Self as Kind\nclass Outer:\n    class Kind: ...\n", 0, id="self-beside-nested-class"
        ),
        pytest.param(
            "from typing import TYPE_CHECKING\nfrom typing_extensions import Self\nif TYPE_CHECKING:\n    from typing import Self\ntype Kind = Self\n",
            0,
            id="self-imported-twice",
        ),
        pytest.param("from typing import Optional, Self as Me\nKind = Optional['Me']\n", 0, id="quoted-renamed-self"),
        pytest.param("import app.origin\ntype Kind = app.origin.Kind\n", 0, id="dotted-module"),
        pytest.param("from typing import Annotated\ntype Kind = Annotated[()]\n", 0, id="empty-annotated"),
        pytest.param("from external import Me\ntype Kind = Me\n", 0, id="third-party"),
        pytest.param("from app.origin import *\n", 0, id="star-import"),
        pytest.param(
            "".join(
                f"type {name} = {' | '.join(f'list[{other}]' for other in ('Kind', *'ABCDEFGHIJKLMNOP'))}\n"
                for name in ("Kind", *"ABCDEFGHIJKLMNOP")
            ),
            1,
            id="mutually-recursive-aliases",
        ),
    ],
)
def test_imported_operation_types_match_unless_they_can_depend_on_the_owner(
    rule: ProjectRule, tmp_path: Path, kinds: str, expected: int
) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'kinds'\nversion = '0.0.0'\n", encoding="utf-8")
    sources = {
        "app/__init__.py": "",
        "app/origin.py": "from typing import NewType\nKind = NewType('Kind', str)\n",
        "app/kinds.py": f"import os\n{kinds}",
        "app/stores.py": "from abc import ABC, abstractmethod\nfrom app.kinds import Kind\nclass Store(ABC):\n    @abstractmethod\n    def read(self, kind: Kind) -> list[Kind]: ...\nclass SqlStore(Store):\n    def read(self, kind: Kind) -> list[Kind]: return [kind]\n",
        "tests/test_store.py": "from app.stores import SqlStore\ndef test_read(store: SqlStore) -> None:\n    assert store.read(None)\n",
    }
    paths: list[Path] = []
    for relative, source in sources.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        paths.append(path)
    rule.prepare(ProjectIndexSet.build(paths, {tmp_path / name: source for name, source in sources.items()}))
    assert len(rule.check(tmp_path / "tests/test_store.py", sources["tests/test_store.py"])) == expected


def test_signature_type_imported_twice_is_not_compared(rule: ProjectRule, tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'kinds'\nversion = '0.0.0'\n", encoding="utf-8")
    sources = {
        "app/__init__.py": "",
        "app/kinds.py": "from typing import NewType\nKind = NewType('Kind', str)\n",
        "app/stores.py": "import sys\nfrom abc import ABC, abstractmethod\nfrom app.kinds import Kind\nif sys.version_info >= (3, 11):\n    from typing import Self as Kind\nclass Store(ABC):\n    @abstractmethod\n    def read(self) -> Kind: ...\nclass SqlStore(Store):\n    def read(self) -> Kind: return self\n",
        "tests/test_store.py": "from app.stores import SqlStore\ndef test_read(store: SqlStore) -> None:\n    assert store.read()\n",
    }
    paths = [tmp_path / name for name in sources]
    for path, source in zip(paths, sources.values(), strict=True):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    rule.prepare(ProjectIndexSet.build(paths, dict(zip(paths, sources.values(), strict=True))))
    assert rule.check(paths[-1], sources["tests/test_store.py"]) == []


@pytest.mark.parametrize(("operation", "expected"), [("return source()", 1), ("yield 1", 0)])
def test_async_generator_shape_is_part_of_the_consumed_contract(rule: Rule, operation: str, expected: int) -> None:
    call = "await store.stream()" if expected else "store.stream()"
    source = (
        "from abc import ABC, abstractmethod\nfrom collections.abc import AsyncIterator\n"
        "async def source() -> AsyncIterator[int]:\n    yield 1\n"
        "class Store(ABC):\n    @abstractmethod\n    async def stream(self) -> AsyncIterator[int]: ...\n"
        f"class SqlStore(Store):\n    async def stream(self) -> AsyncIterator[int]:\n        {operation}\n"
        f"async def test_stream(store: SqlStore) -> None:\n    iterator = {call}\n    assert await anext(iterator) == 1\n"
    )
    assert len(rule.check(Path("tests/test_stream.py"), source)) == expected


def test_class_creation_hooks_keep_constructor_requirements_concrete(rule: Rule) -> None:
    source = _CLASSES + (
        "def concrete_init(self, store: SqlStore) -> None:\n    store.explain()\n"
        "class Parent:\n    def __init_subclass__(cls) -> None:\n        cls.__init__ = concrete_init\n"
        "class Router(Parent):\n    def __init__(self, store: Store) -> None: pass\n"
        "@pytest.fixture\ndef router(store: SqlStore) -> Router:\n    return Router(store)\n"
    )
    assert rule.check(Path("tests/conftest.py"), source) == []


@pytest.mark.parametrize(
    "replacement", ["class-import", "constructor-monkeypatch", "destructured-callee", "loop-callee", "match-callee"]
)
def test_foreign_binding_replacements_cannot_prove_consumed_contracts(
    rule: ProjectRule, tmp_path: Path, replacement: str
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        "[project]\nname = 'foreign-replacement'\nversion = '0.0.0'\n", encoding="utf-8"
    )
    sources = {
        "app/__init__.py": "",
        "app/models.py": _CLASSES,
        "app/router.py": "from app.models import Store, SqlStore\nclass Router:\n    def __init__(self, store: Store) -> None: pass\ndef concrete_init(self, store: SqlStore) -> None:\n    store.explain()\nRouter.__init__ = concrete_init\n",
        "app/replacements.py": "class SqlStore:\n    def read(self) -> int: return 1\n",
    }
    match replacement:
        case "class-import":
            sources["app/models.py"] += "from app.replacements import SqlStore\n"
            sources["tests/conftest.py"] = (
                "from app.models import SqlStore\ndef test_read(store: SqlStore) -> None:\n    assert store.read() == 1\n"
            )
        case "constructor-monkeypatch":
            sources["tests/conftest.py"] = (
                "import pytest\nfrom app.models import SqlStore\nfrom app.router import Router\n@pytest.fixture\ndef router(store: SqlStore) -> Router:\n    return Router(store)\n"
            )
        case _:
            rebindings = {
                "destructured-callee": "(consume,) = (concrete,)\n",
                "loop-callee": "for consume in (concrete,):\n    pass\n",
                "match-callee": "match (concrete,):\n    case (consume,):\n        pass\n",
            }
            sources["app/sink.py"] = (
                "from app.models import Store, SqlStore\ndef consume(value: Store) -> None: pass\ndef concrete(value: SqlStore) -> None:\n    value.explain()\n"
                + rebindings[replacement]
            )
            sources["tests/conftest.py"] = (
                "from app.models import SqlStore\nfrom app.sink import consume\ndef test_forward(store: SqlStore) -> None:\n    consume(store)\n"
            )
    paths: list[Path] = []
    for relative, source in sources.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        paths.append(path)
    rule.prepare(ProjectIndexSet.build(paths, {tmp_path / name: source for name, source in sources.items()}))
    assert rule.check(tmp_path / "tests/conftest.py", sources["tests/conftest.py"]) == []


def test_shared_wide_constructor_ancestry_closes_without_path_expansion(rule: Rule) -> None:
    fragments = [_CLASSES, "class Root: pass\n"]
    parents = ["Root"]
    for level in range(6):
        bases = ", ".join(parents)
        parents = [f"Layer{level}_{column}" for column in range(12)]
        fragments.extend(f"class {name}({bases}): pass\n" for name in parents)
    fragments.append(
        f"class Router({', '.join(parents)}):\n    def __init__(self, store: Store) -> None: pass\n"
        "@pytest.fixture\ndef router(store: SqlStore) -> Router:\n    return Router(store)\n"
    )
    [finding] = rule.check(Path("tests/conftest.py"), "".join(fragments))
    assert "Injected `store`" in finding.message


@pytest.mark.parametrize(
    "fixture",
    ["", "@pytest.fixture\ndef store() -> SqlStore:\n    return SqlStore()\n"],
)
def test_operation_annotations_keep_their_declaring_class_scope(rule: Rule, fixture: str) -> None:
    source = (
        "import pytest\nfrom abc import ABC, abstractmethod\nfrom typing import TypeAlias\n"
        "from builtins import object as ReadResult\n"
        "class Store(ABC):\n    ReadResult: TypeAlias = object\n    @abstractmethod\n    def read(self) -> ReadResult: ...\n"
        "class SqlStore(Store):\n    ReadResult: TypeAlias = str\n    def read(self) -> ReadResult: return 'value'\n"
        + fixture
        + "def test_text(store: SqlStore) -> None:\n    assert store.read().upper() == 'VALUE'\n"
    )
    assert rule.check(Path("tests/test_result.py"), source) == []


def test_external_class_collection_hook_does_not_prove_fixture_injection(rule: Rule) -> None:
    source = _CLASSES + (
        "class TestRead:\n    def test_read(self, store: SqlStore) -> None:\n        assert store.read() == 1\n"
        "def generate(metafunc):\n    metafunc.parametrize('store', [SqlStore()])\n"
        "TestRead.pytest_generate_tests = staticmethod(generate)\n"
    )
    assert rule.check(Path("tests/test_store.py"), source) == []


def _check_project_findings(
    rule: ProjectRule, tmp_path: Path, test_source: str, *, extra_sources: Mapping[str, str] | None = None
) -> list[Diagnostic]:
    (tmp_path / "pyproject.toml").write_text(
        "[project]\nname = 'fixture-contract-autofix'\nversion = '0.0.0'\n", encoding="utf-8"
    )
    sources = {**_PROJECT_CONTRACT_SOURCES, **(extra_sources or {}), "tests/test_store.py": test_source}
    paths: list[Path] = []
    for relative, content in sources.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        paths.append(path)
    rule.prepare(ProjectIndexSet.build(paths, {tmp_path / name: content for name, content in sources.items()}))
    return rule.check(tmp_path / "tests/test_store.py", test_source)


def test_autofix_public_example_is_exact_and_idempotent() -> None:
    documentation = PreferPytestFixtureContract.documentation
    assert documentation is not None
    example = documentation.examples["concrete-injected-collaborator"]
    path = Path(example.focus_path)
    fixed = fix_source(path, example.focus_source, rule_ids=[_RULE_ID])
    assert fixed == example.fixed_files[example.focus_path]
    assert PreferPytestFixtureContract().check(path, fixed) == []
    assert fix_source(path, fixed, rule_ids=[_RULE_ID]) == fixed
    assert fix_source(path, example.focus_source, rule_ids=[]) == example.focus_source


@pytest.mark.parametrize(
    ("before", "after"),
    [
        pytest.param(
            "def test_read(store: SqlStore) -> None:\n    assert store.read() == 1\n",
            "def test_read(store: Store) -> None:\n    assert store.read() == 1\n",
            id="top-level-test",
        ),
        pytest.param(
            "async def test_read(*, store: SqlStore) -> None:\n    assert store.read() == 1\n",
            "async def test_read(*, store: Store) -> None:\n    assert store.read() == 1\n",
            id="async-kwonly-test",
        ),
        pytest.param(
            "@pytest.fixture\ndef result(store: SqlStore) -> int:\n    return store.read()\n",
            "@pytest.fixture\ndef result(store: Store) -> int:\n    return store.read()\n",
            id="fixture-parameter",
        ),
        pytest.param(
            "class TestRead:\n    def test_read(self, store: SqlStore) -> None:\n        assert store.read() == 1\n",
            "class TestRead:\n    def test_read(self, store: Store) -> None:\n        assert store.read() == 1\n",
            id="test-class-method",
        ),
        pytest.param(
            "def test_both(first: SqlStore, second: SqlStore) -> None:\n    assert first.read() + second.read() == 2\n",
            "def test_both(first: Store, second: Store) -> None:\n    assert first.read() + second.read() == 2\n",
            id="multiple-parameters-same-line",
        ),
        pytest.param(
            "def test_café(café: SqlStore) -> None:\n    assert café.read() == 1\n",
            "def test_café(café: Store) -> None:\n    assert café.read() == 1\n",
            id="utf8-non-ascii-prefix",
        ),
        pytest.param(
            "def test_read(\n    store: SqlStore,\n    count: int,  # unrelated comment\n) -> None:\n    assert store.read() == count\n",
            "def test_read(\n    store: Store,\n    count: int,  # unrelated comment\n) -> None:\n    assert store.read() == count\n",
            id="multiline-signature-unrelated-comment",
        ),
    ],
)
def test_autofix_rewrites_safe_injected_parameters(before: str, after: str) -> None:
    path = Path("tests/test_store.py")
    source = _CLASSES + before
    expected = _CLASSES + after
    fixed = fix_source(path, source, rule_ids=[_RULE_ID])
    assert fixed == expected
    assert PreferPytestFixtureContract().check(path, fixed) == []
    assert fix_source(path, fixed, rule_ids=[_RULE_ID]) == fixed


def test_autofix_preserves_crlf_and_unrelated_unicode_separators() -> None:
    path = Path("tests/test_store.py")
    crlf_source = (_CLASSES + "def test_read(store: SqlStore) -> None:\n    assert store.read() == 1\n").replace(
        "\n", "\r\n"
    )
    crlf_fixed = fix_source(path, crlf_source, rule_ids=[_RULE_ID])
    assert crlf_fixed == crlf_source.replace("store: SqlStore", "store: Store")
    assert fix_source(path, crlf_fixed, rule_ids=[_RULE_ID]) == crlf_fixed

    sep_source = (
        'TEXT = "before\u2028after"\n'
        + _CLASSES
        + "def test_read(store: SqlStore) -> None:\n    assert store.read() == 1\n"
    )
    findings = PreferPytestFixtureContract().check(path, sep_source)
    [finding] = findings
    sep_fixed = apply_fixes(sep_source, finding.fixes)
    assert sep_fixed == sep_source.replace("store: SqlStore", "store: Store")
    assert 'TEXT = "before\u2028after"\n' in sep_fixed


def test_autofix_skips_fixture_return_warning_and_fixes_only_injected_parameter() -> None:
    path = Path("tests/test_store.py")
    return_only = _CLASSES + "@pytest.fixture\ndef store() -> SqlStore:\n    return SqlStore()\n"
    [warning_only] = PreferPytestFixtureContract().check(path, return_only)
    assert warning_only.severity is Severity.WARNING
    assert warning_only.fixes == ()
    assert fix_source(path, return_only, rule_ids=[_RULE_ID]) == return_only

    combined = return_only + "def test_read(store: SqlStore) -> None:\n    assert store.read() == 1\n"
    fixed = fix_source(path, combined, rule_ids=[_RULE_ID])
    assert fixed == return_only + "def test_read(store: Store) -> None:\n    assert store.read() == 1\n"
    assert fix_source(path, fixed, rule_ids=[_RULE_ID]) == fixed


@pytest.mark.parametrize(
    ("test_source", "expected_source"),
    [
        pytest.param(
            "import pytest\nfrom app.contracts import Store\nfrom app.adapters import SqlStore\n"
            "@pytest.fixture\ndef store() -> SqlStore:\n    return SqlStore()\n"
            "def test_read(store: SqlStore) -> None:\n    assert store.read() == 1\n",
            "import pytest\nfrom app.contracts import Store\nfrom app.adapters import SqlStore\n"
            "@pytest.fixture\ndef store() -> SqlStore:\n    return SqlStore()\n"
            "def test_read(store: Store) -> None:\n    assert store.read() == 1\n",
            id="runtime-import-with-retained-concrete-import",
        ),
        pytest.param(
            "from __future__ import annotations\nfrom typing import TYPE_CHECKING\n"
            "from app.adapters import SqlStore\n"
            "if TYPE_CHECKING:\n    from app.contracts import Store\n"
            "def make_store() -> SqlStore:\n    return SqlStore()\n"
            "def test_read(store: SqlStore) -> None:\n    assert store.read() == 1\n",
            "from __future__ import annotations\nfrom typing import TYPE_CHECKING\n"
            "from app.adapters import SqlStore\n"
            "if TYPE_CHECKING:\n    from app.contracts import Store\n"
            "def make_store() -> SqlStore:\n    return SqlStore()\n"
            "def test_read(store: Store) -> None:\n    assert store.read() == 1\n",
            id="type-checking-import-with-future-annotations",
        ),
        pytest.param(
            "import app.adapters as adapters\nfrom app.contracts import Store\n"
            "def make_store() -> adapters.SqlStore:\n    return adapters.SqlStore()\n"
            "def test_read(store: adapters.SqlStore) -> None:\n    assert store.read() == 1\n",
            "import app.adapters as adapters\nfrom app.contracts import Store\n"
            "def make_store() -> adapters.SqlStore:\n    return adapters.SqlStore()\n"
            "def test_read(store: Store) -> None:\n    assert store.read() == 1\n",
            id="attribute-annotation-with-retained-module-import",
        ),
    ],
)
def test_autofix_rewrites_imported_contracts_when_safe(
    rule: ProjectRule, tmp_path: Path, test_source: str, expected_source: str
) -> None:
    findings = _check_project_findings(rule, tmp_path, test_source)
    error_findings = [finding for finding in findings if finding.severity is Severity.ERROR]
    assert len(error_findings) == 1
    assert error_findings[0].fixes
    assert apply_fixes(test_source, error_findings[0].fixes) == expected_source


@pytest.mark.parametrize(
    "consumer",
    [
        pytest.param(
            'def test_read(store: "SqlStore") -> None:\n    assert store.read() == 1\n',
            id="string-annotation",
        ),
        pytest.param(
            "def test_read(\n    store: SqlStore,  # keep concrete\n) -> None:\n    assert store.read() == 1\n",
            id="comment-on-parameter-line",
        ),
        pytest.param(
            "def test_read(store: SqlStore) -> None:  # type: ignore[arg-type]\n    assert store.read() == 1\n",
            id="comment-on-signature-line",
        ),
        pytest.param(
            "def test_read(Store: int, store: SqlStore) -> None:\n    assert store.read() == 1\n",
            id="shadowed-by-parameter",
        ),
        pytest.param(
            "def test_read(store: SqlStore) -> None:\n    Store = 1\n    assert store.read() == 1\n",
            id="shadowed-by-local",
        ),
        pytest.param(
            "class TestRead:\n    Store = int\n    def test_read(self, store: SqlStore) -> None:\n        assert store.read() == 1\n",
            id="shadowed-by-enclosing-class",
        ),
        pytest.param(
            "class TestRead[Store]:\n    def test_read(self, store: SqlStore) -> None:\n        assert store.read() == 1\n",
            id="shadowed-by-class-type-param",
        ),
        pytest.param(
            "def test_read(store: SqlStore) -> None:\n    assert store.read() == 1\nHINTS = test_read.__annotations__\n",
            id="annotations-attribute-inspection",
        ),
        pytest.param(
            "def test_read(store: SqlStore) -> None:\n    assert store.read() == 1\nHINTS = getattr(test_read, '__annotations__')\n",
            id="annotations-getattr-inspection",
        ),
        pytest.param(
            "from typing import get_type_hints\ndef test_read(store: SqlStore) -> None:\n    assert store.read() == 1\nHINTS = get_type_hints(test_read)\n",
            id="get-type-hints-inspection",
        ),
        pytest.param(
            "from typing import get_type_hints as resolve_hints\ndef test_read(store: SqlStore) -> None:\n    assert store.read() == 1\nHINTS = resolve_hints(test_read)\n",
            id="aliased-get-type-hints-inspection",
        ),
        pytest.param(
            "import inspect\ndef test_read(store: SqlStore) -> None:\n    assert store.read() == 1\nSIG = inspect.signature(test_read)\n",
            id="inspect-signature-inspection",
        ),
        pytest.param(
            "from app.extra import *\ndef test_read(store: SqlStore) -> None:\n    assert store.read() == 1\n",
            id="wildcard-import",
        ),
    ],
)
def test_autofix_bails_out_on_local_safety_guards(consumer: str) -> None:
    path = Path("tests/test_store.py")
    source = _CLASSES + consumer
    findings = PreferPytestFixtureContract().check(path, source)
    assert len(findings) == 1
    assert findings[0].severity is Severity.ERROR
    assert findings[0].fixes == ()
    assert fix_source(path, source, rule_ids=[_RULE_ID]) == source


@pytest.mark.parametrize(
    "test_source",
    [
        pytest.param(
            "from app.adapters import SqlStore\n"
            "def make_store() -> SqlStore:\n    return SqlStore()\n"
            "def test_read(store: SqlStore) -> None:\n    assert store.read() == 1\n",
            id="contract-not-bound-in-module",
        ),
        pytest.param(
            "from app.adapters import SqlStore\nfrom app.other import Store\n"
            "def make_store() -> SqlStore:\n    return SqlStore()\n"
            "def test_read(store: SqlStore) -> None:\n    assert store.read() == 1\n",
            id="contract-name-resolves-to-different-class",
        ),
        pytest.param(
            "from app.adapters import SqlStore\n"
            "def make_store() -> SqlStore:\n    return SqlStore()\n"
            "def test_read(store: SqlStore) -> None:\n    assert store.read() == 1\n"
            "from app.contracts import Store\n",
            id="runtime-import-after-function-without-future",
        ),
        pytest.param(
            "from typing import TYPE_CHECKING\nfrom app.adapters import SqlStore\n"
            "if TYPE_CHECKING:\n    from app.contracts import Store\n"
            "def make_store() -> SqlStore:\n    return SqlStore()\n"
            "def test_read(store: SqlStore) -> None:\n    assert store.read() == 1\n",
            id="type-checking-import-without-future-annotations",
        ),
        pytest.param(
            "from __future__ import annotations\nTYPE_CHECKING = True\nfrom app.adapters import SqlStore\n"
            "if TYPE_CHECKING:\n    from app.contracts import Store\n"
            "def make_store() -> SqlStore:\n    return SqlStore()\n"
            "def test_read(store: SqlStore) -> None:\n    assert store.read() == 1\n",
            id="fake-type-checking-guard",
        ),
        pytest.param(
            "from app.contracts import Store\nfrom app.adapters import SqlStore\n"
            "def test_read(store: SqlStore) -> None:\n    assert store.read() == 1\n",
            id="single-use-imported-concrete-class-would-become-unused",
        ),
        pytest.param(
            "from app.contracts import Store\nfrom app.adapters import SqlStore\n"
            "def test_one(store: SqlStore) -> None:\n    assert store.read() == 1\n"
            "def test_two(store: SqlStore) -> None:\n    assert store.read() == 1\n",
            id="two-findings-would-leave-concrete-import-unused",
        ),
        pytest.param(
            "import app.adapters as adapters\nfrom app.contracts import Store\n"
            "def test_read(store: adapters.SqlStore) -> None:\n    assert store.read() == 1\n",
            id="attribute-annotation-would-leave-module-import-unused",
        ),
        pytest.param(
            "import app.adapters as adapters\nfrom app.contracts import Store\n"
            "def make_store() -> adapters.SqlStore:\n    return adapters.SqlStore()\n"
            "def test_read(\n    store: (\n        adapters\n        .SqlStore\n    ),\n) -> None:\n    assert store.read() == 1\n",
            id="multiline-attribute-annotation",
        ),
    ],
)
def test_autofix_bails_out_on_import_and_resolution_guards(rule: ProjectRule, tmp_path: Path, test_source: str) -> None:
    findings = _check_project_findings(rule, tmp_path, test_source)
    error_findings = [finding for finding in findings if finding.severity is Severity.ERROR]
    assert error_findings
    assert all(finding.fixes == () for finding in error_findings)


@pytest.mark.parametrize(
    "consumer",
    [
        pytest.param(
            "def test_read(store: SqlStore) -> None:  # sarj-noqa: SARJ550 -- reviewed\n    assert store.read() == 1\n",
            id="suppressed-on-function-line",
        ),
        pytest.param(
            "def test_read(\n    store: SqlStore,  # sarj-noqa: SARJ550 -- reviewed\n) -> None:\n    assert store.read() == 1\n",
            id="suppressed-on-parameter-line",
        ),
    ],
)
def test_autofix_respects_suppressions(consumer: str) -> None:
    path = Path("tests/test_store.py")
    source = _CLASSES + consumer
    assert PreferPytestFixtureContract().check(path, source) == []
    assert fix_source(path, source, rule_ids=[_RULE_ID]) == source
