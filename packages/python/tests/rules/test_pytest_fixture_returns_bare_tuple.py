import ast
from pathlib import Path
import tracemalloc
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.rules import pytest_fixture_returns_bare_tuple as fixture_rule
from sarj_python_lint.rules.pytest_fixture_returns_bare_tuple import (
    PytestFixtureReturnsBareTuple,
    fixture_declarations,
)


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic, RuleExample


TEST_PATH = "python/app/tests/fixtures/stores.py"


def _check(source: str, path: str = TEST_PATH) -> list[Diagnostic]:
    return PytestFixtureReturnsBareTuple().check(Path(path), source)


_PUBLIC_EXAMPLES = PytestFixtureReturnsBareTuple.public_examples()


@pytest.mark.parametrize("example", tuple(_PUBLIC_EXAMPLES.values()), ids=tuple(_PUBLIC_EXAMPLES))
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:
    assert len(_check(example.focus_source, str(example.focus_path))) == example.expected_count


_BARE_TUPLE_FIXTURE = """
import pytest

@pytest.fixture
def orgs_and_users():
    return org_store, user_store
"""


# Test-path gating.                                                            #


@pytest.mark.parametrize("path", ["conftest.py", "test_x.py", "a/tests/fixtures.py"])
def test_fires_in_test_paths(path: str):
    assert len(_check(_BARE_TUPLE_FIXTURE, path)) == 1


@pytest.mark.parametrize("path", ["src/service.py", "a/testing/thing.py"])
def test_skips_non_test_paths(path: str):
    assert _check(_BARE_TUPLE_FIXTURE, path) == []


# Positive: every fixture-decorator spelling and result form.                  #


@pytest.mark.parametrize(
    "decorator",
    [
        "@pytest.fixture",
        "@pytest.fixture(scope='session')",
        "@fixture",
        "@pytest_asyncio.fixture",
        "@pytest_asyncio.fixture(loop_scope='session')",
    ],
)
def test_flags_every_fixture_spelling(decorator: str):
    src = f"""
import pytest
import pytest_asyncio
from pytest import fixture

{decorator}
def pair():
    return a, b
"""
    assert len(_check(src)) == 1


def test_unimported_or_unrelated_fixture_decorators_are_ignored():
    src = """
class framework:
    @staticmethod
    def fixture(fn):
        return fn

@fixture
def first():
    return a, b

@framework.fixture
def second():
    return a, b
"""
    assert _check(src) == []


def test_flags_yielded_bare_tuple():
    src = """
import pytest

@pytest.fixture
def pair():
    yield org, user
"""
    assert len(_check(src)) == 1


def test_flags_async_fixture():
    src = """
import pytest_asyncio

@pytest_asyncio.fixture
async def pair():
    return await make_org(), await make_user()
"""
    assert len(_check(src)) == 1


def test_flags_tuple_returned_from_inside_control_flow():
    src = """
import pytest

@pytest.fixture
def pair(flag):
    if flag:
        return a, b
    return c, d
"""
    assert len(_check(src)) == 1


def test_message_reports_fixture_name_and_field_count():
    src = """
import pytest

@pytest.fixture
def triple():
    return a, b, c
"""
    [diag] = _check(src)
    assert "fixture `triple`" in diag.message
    assert "3-value record" in diag.message


# FP guard: the named alternative and the factory-closure shape.               #


def test_namedtuple_construction_is_exempt():
    src = """
import pytest

@pytest.fixture
def pair():
    return OrgAndUser(org=org, user=user)
"""
    assert _check(src) == []


def test_dataclass_construction_is_exempt():
    src = """
import pytest

@pytest.fixture
def pair():
    return Seeded(org, user)
"""
    assert _check(src) == []


def test_factory_closure_returning_a_tuple_is_attributed_to_the_closure():
    src = """
import pytest

@pytest.fixture
def make_pair():
    def _make():
        return org, user
    return _make
"""
    assert _check(src) == []


def test_single_element_tuple_is_exempt():
    src = """
import pytest

@pytest.fixture
def one():
    return (value,)
"""
    assert _check(src) == []


def test_starred_tuple_is_exempt():
    src = """
import pytest

@pytest.fixture
def spread():
    return *pair, extra
"""
    assert _check(src) == []


def test_scalar_return_is_exempt():
    src = """
import pytest

@pytest.fixture
def store():
    return PsqlOrgStore(pool)
"""
    assert _check(src) == []


def test_undecorated_function_returning_a_tuple_is_exempt():
    src = """
def helper():
    return a, b
"""
    assert _check(src) == []


def test_test_function_returning_a_tuple_is_exempt():
    src = """
def test_thing():
    return a, b
"""
    assert _check(src) == []


# Edge cases.                                                                  #


@pytest.mark.parametrize("source", ["", "  \n\n ", "# comment\n"])
def test_empty_source_is_clean(source: str):
    assert _check(source) == []


def test_syntax_error_returns_no_diagnostics():
    assert _check("@pytest.fixture\ndef pair(:\n    return a, b\n") == []


def test_multiple_fixtures_in_one_file():
    src = """
import pytest

@pytest.fixture
def one():
    return a, b

@pytest.fixture
def two():
    return Named(a=1)

@pytest.fixture
def three():
    yield c, d
"""
    assert len(_check(src)) == 2


def test_reports_line_and_column_of_the_tuple():
    src = """
import pytest

@pytest.fixture
def pair():
    return org, user
"""
    [diag] = _check(src)
    assert diag.line == 6
    assert diag.code == "SARJ044"


def test_diagnostics_are_sorted_by_position():
    src = """
import pytest

@pytest.fixture
def a_fix(flag):
    if flag:
        return a, b
    yield c, d
"""
    diags = _check(src)
    assert [d.line for d in diags] == sorted(d.line for d in diags)


def test_distinctly_typed_tuple_annotation_still_requires_named_fields():
    src = """
import pytest

@pytest.fixture
def setup_orgs_and_users() -> tuple[PsqlOrganizationStore, PsqlUserStore]:
    return org_store, user_store
"""
    assert len(_check(src)) == 1


def test_repeated_type_in_annotation_still_fires():
    # `tuple[str, str]` is exactly the silent-reorder case the rule exists for.
    src = """
import pytest

@pytest.fixture
def ids() -> tuple[str, str]:
    return org_id, user_id
"""
    assert len(_check(src)) == 1


def test_unannotated_fixture_still_fires():
    src = """
import pytest

@pytest.fixture
def pair():
    return org, user
"""
    assert len(_check(src)) == 1


def test_homogeneous_variadic_tuple_annotation_is_a_sequence_and_is_clean():
    src = """
import pytest

@pytest.fixture
def names() -> tuple[str, ...]:
    return first, second
"""
    assert _check(src) == []


@pytest.mark.parametrize("annotation", ["tuple[*Ts]", "tuple[Unpack[Ts]]", "typing.Tuple[typing.Unpack[Ts]]"])
def test_variadic_tuple_annotation_does_not_invent_a_fixed_record(annotation: str) -> None:
    src = f"""\
import pytest
import typing
from typing import Unpack

@pytest.fixture
def values() -> {annotation}:
    return existing_values
"""

    assert _check(src) == []


def test_typing_tuple_annotation_still_requires_named_fields():
    src = """
import pytest
import typing

@pytest.fixture
def pair() -> typing.Tuple[OrgStore, UserStore]:
    return org, user
"""
    assert len(_check(src)) == 1


def test_tuple_return_annotation_catches_returned_alias():
    src = """
import pytest

@pytest.fixture
def pair() -> tuple[OrgStore, UserStore]:
    return existing_pair
"""
    assert len(_check(src)) == 1


def test_generator_tuple_annotation_catches_yielded_alias():
    src = """
import pytest
from collections.abc import Iterator

@pytest.fixture
def pair() -> Iterator[tuple[OrgStore, UserStore]]:
    yield existing_pair
"""
    assert len(_check(src)) == 1


@pytest.mark.parametrize("wrapper", ["Iterable", "Iterator", "AsyncIterable", "AsyncIterator"])
def test_collection_of_tuples_returned_as_a_value_is_not_the_fixture_tuple(wrapper: str):
    src = f"""
import pytest

@pytest.fixture
def rows() -> {wrapper}[tuple[OrgStore, UserStore]]:
    return existing_rows
"""
    assert _check(src) == []


def test_stringized_tuple_annotation_catches_returned_alias():
    src = """
import pytest

@pytest.fixture
def pair() -> "tuple[OrgStore, UserStore]":
    return existing_pair
"""
    assert len(_check(src)) == 1


@pytest.mark.parametrize(
    "annotation",
    [
        "tuple[int, str] | None",
        "None | tuple[int, str]",
        "Optional[tuple[int, str]]",
        "Union[tuple[int, str], None]",
    ],
)
def test_optional_tuple_annotation_is_still_positional(annotation: str) -> None:
    src = f"""\
import pytest
from typing import Optional, Union

@pytest.fixture
def pair() -> {annotation}:
    return make_pair()
"""
    assert len(_check(src)) == 1


def test_non_optional_union_annotation_is_ambiguous() -> None:
    src = """\
import pytest

@pytest.fixture
def pair() -> tuple[int, str] | list[str]:
    return make_pair()
"""
    assert _check(src) == []


def test_local_tuple_type_alias_catches_returned_alias():
    src = """
import pytest

Pair = tuple[OrgStore, UserStore]

@pytest.fixture
def pair() -> Pair:
    return existing_pair
"""
    assert len(_check(src)) == 1


@pytest.mark.parametrize("module", ["pytest", "pytest_asyncio"])
def test_imported_fixture_alias_is_recognized(module: str):
    src = f"""
from {module} import fixture as fx

@fx
def pair() -> tuple[OrgStore, UserStore]:
    return existing_pair
"""
    assert len(_check(src)) == 1


def test_generated_fixture_file_is_exempt():
    src = """
import pytest

@pytest.fixture
def pair() -> tuple[OrgStore, UserStore]:
    return org, user
"""
    assert _check(src, path="python/app/tests/generated/fixtures.py") == []


def test_generator_cleanup_return_is_not_the_exposed_fixture_value():
    src = """
import pytest

@pytest.fixture
def resource():
    yield resource
    return cleanup_a, cleanup_b
"""
    assert _check(src) == []


def test_assigned_yield_tuple_is_the_exposed_fixture_value():
    src = """
import pytest

@pytest.fixture
def resource():
    received = yield resource, cleanup
    assert received is None
"""
    assert len(_check(src)) == 1


def test_nested_fixture_factory_is_not_pytest_discoverable():
    src = """
import pytest

def build_fixture():
    @pytest.fixture
    def pair():
        return first, second
    return pair
"""
    assert _check(src) == []


def test_class_fixture_is_discoverable():
    src = """
import pytest

class TestService:
    @pytest.fixture
    def pair(self):
        return first, second
"""
    assert len(_check(src)) == 1


@pytest.mark.parametrize(
    "source",
    [
        "import pytest\npytest = framework\n\n@pytest.fixture\ndef pair():\n    return first, second\n",
        "from pytest import fixture\nfixture = framework.fixture\n\n@fixture\ndef pair():\n    return first, second\n",
    ],
)
def test_rebound_fixture_import_is_not_treated_as_pytest(source: str):
    assert _check(source) == []


def test_fixture_annotation_uses_the_alias_at_each_definition() -> None:
    source = """
import pytest

Pair = list[str]

@pytest.fixture
def before_rebind() -> Pair:
    return existing_values

Pair = tuple[int, str]

class TestPair:
    @pytest.fixture
    def after_rebind(self) -> Pair:
        return existing_values

Pair = list[str]

@pytest.fixture
def after_restore() -> Pair:
    return existing_values
"""
    diagnostics = _check(source)
    assert len(diagnostics) == 1
    assert "after_rebind" in diagnostics[0].message


def test_annotated_fixed_tuple_contract_is_reported():
    src = """
from typing import Annotated
import pytest

@pytest.fixture
def pair() -> Annotated[tuple[OrgStore, UserStore], "fixture contract"]:
    return existing_pair
"""
    assert len(_check(src)) == 1


def test_multiple_tuple_branches_report_once_with_all_arities():
    src = """
import pytest

@pytest.fixture
def values(flag):
    if flag:
        return first, second
    return first, second, third
"""
    [diagnostic] = _check(src)
    assert "2 or 3-value record" in diagnostic.message


@pytest.mark.parametrize(
    ("module_setup", "class_setup", "decorator", "expected_count"),
    [
        pytest.param("from pytest import fixture", "fixture = custom", "fixture", 0, id="class-shadows-function"),
        pytest.param("import pytest", "pytest = custom", "pytest.fixture", 0, id="class-shadows-module"),
        pytest.param("", "from pytest import fixture as shared", "shared", 1, id="class-imports-function"),
        pytest.param("", "import pytest as shared", "shared.fixture", 1, id="class-imports-module"),
        pytest.param("", "from pytest_asyncio import fixture as shared", "shared", 1, id="class-imports-asyncio"),
        pytest.param(
            "from pytest import fixture",
            "fixture = custom\n    del fixture",
            "fixture",
            1,
            id="class-delete-restores-module-fallback",
        ),
        pytest.param(
            "from pytest import fixture",
            "def fixture(self):\n        return custom",
            "fixture",
            0,
            id="earlier-method-shadows-function",
        ),
    ],
)
def test_class_fixture_decorator_uses_its_definition_namespace(
    module_setup: str, class_setup: str, decorator: str, expected_count: int
) -> None:
    source = f"""\
{module_setup}
class TestHelpers:
    {class_setup}
    @{decorator}
    def pair(self):
        return left, right
"""
    diagnostics = _check(source)
    assert len(diagnostics) == expected_count
    if diagnostics:
        assert "fixture `pair` exposes an unnamed 2-value record" in diagnostics[0].message


def test_class_name_binds_after_its_decorated_members() -> None:
    source = """\
import pytest
class pytest:
    @pytest.fixture
    def pair(self):
        return left, right
"""
    [diagnostic] = _check(source)
    assert diagnostic.line == 5


def test_class_rebinding_does_not_change_module_or_earlier_method_provider() -> None:
    source = """\
from pytest import fixture
class TestHelpers:
    @fixture
    def first(self):
        return left, right
    fixture = custom
    @fixture
    def ordinary_helper(self):
        return left, right
@fixture
def second():
    return left, right
"""
    assert [diagnostic.line for diagnostic in _check(source)] == [5, 12]


@pytest.mark.parametrize(
    ("imports", "decorator", "expected_count"),
    [
        pytest.param("from .pytest import fixture", "fixture", 0, id="relative-pytest-is-unrelated"),
        pytest.param("from .pytest_asyncio import fixture", "fixture", 0, id="relative-asyncio-is-unrelated"),
        pytest.param("from pytest import fixture, hookimpl as fixture", "fixture", 0, id="last-symbol-wins"),
        pytest.param("from pytest import hookimpl as fixture, fixture", "fixture", 1, id="last-fixture-wins"),
        pytest.param("import pytest as shared, framework as shared", "shared.fixture", 0, id="last-module-wins"),
        pytest.param("import framework as shared, pytest as shared", "shared.fixture", 1, id="last-pytest-wins"),
    ],
)
def test_fixture_import_proof_tracks_absolute_provider_and_final_alias(
    imports: str, decorator: str, expected_count: int
) -> None:
    source = f"{imports}\n@{decorator}\ndef pair():\n    return left, right\n"
    assert len(_check(source)) == expected_count


@pytest.mark.parametrize(
    ("options", "fixture_name"),
    [
        pytest.param("name='stores'", "stores", id="public-name"),
        pytest.param("name=''", "_build_stores", id="empty-name-fallback"),
        pytest.param("name=fixture_name", "_build_stores", id="dynamic-name-fallback"),
        pytest.param("scope='module'", "_build_stores", id="implementation-name"),
    ],
)
def test_diagnostic_identifies_literal_public_fixture_name(options: str, fixture_name: str) -> None:
    source = f"from pytest import fixture as shared\n@shared({options})\ndef _build_stores():\n    return left, right\n"
    [diagnostic] = _check(source)
    assert f"fixture `{fixture_name}` exposes an unnamed 2-value record" in diagnostic.message


@pytest.mark.parametrize("mutation", ["pytest.fixture = custom", "del pytest.fixture"])
def test_explicit_fixture_attribute_replacement_removes_provider_proof(mutation: str) -> None:
    source = f"import pytest\n{mutation}\n@pytest.fixture\ndef pair():\n    return left, right\n"
    assert _check(source) == []


def test_unrelated_attribute_assignment_preserves_fixture_provider() -> None:
    source = "import pytest\npytest.cache = custom\n@pytest.fixture\ndef pair():\n    return left, right\n"
    [diagnostic] = _check(source)
    assert diagnostic.line == 5


@pytest.mark.parametrize(
    ("setup", "decorator", "expected_count"),
    [
        pytest.param("pytest.fixture = custom\nimport pytest", "pytest.fixture", 0, id="cached-module-reimport"),
        pytest.param("pytest.fixture = custom\nimport pytest as shared", "shared.fixture", 0, id="new-root-alias"),
        pytest.param("import pytest as shared\npytest.fixture = custom", "shared.fixture", 0, id="existing-root-alias"),
        pytest.param("pytest.fixture = custom\nfrom pytest import fixture", "fixture", 0, id="new-function-capture"),
        pytest.param("from pytest import fixture\npytest.fixture = custom", "fixture", 1, id="cached-function-capture"),
        pytest.param("class Configure:\n    pytest.fixture = custom", "pytest.fixture", 0, id="executed-class-body"),
        pytest.param(
            "class Configure:\n    import pytest as shared\n    shared.fixture = custom",
            "pytest.fixture",
            0,
            id="class-local-module-alias",
        ),
        pytest.param(
            "class Configure:\n    pytest = framework\n    pytest.fixture = custom",
            "pytest.fixture",
            1,
            id="class-shadow-does-not-mutate-provider",
        ),
        pytest.param(
            "class Configure:\n    def later(self):\n        pytest.fixture = custom",
            "pytest.fixture",
            1,
            id="method-body-is-deferred",
        ),
        pytest.param(
            "pytest.fixture = custom\nimport pytest_asyncio", "pytest_asyncio.fixture", 1, id="other-provider"
        ),
    ],
)
def test_provider_mutation_order_preserves_only_captured_native_decorators(
    setup: str, decorator: str, expected_count: int
) -> None:
    source = f"import pytest\n{setup}\n@{decorator}\ndef pair():\n    return left, right\n"
    assert len(_check(source)) == expected_count


def test_allows_homogeneous_fixture_with_deep_optional_union() -> None:
    annotation = " | ".join(["tuple[int, ...]", *(["None"] * 1500)])
    source = f"""
import pytest

@pytest.fixture
def values() -> {annotation}:
    return 1, 2
"""
    assert _check(source) == []


def test_fixture_decorator_scope_is_scanned_once_per_statement(monkeypatch: pytest.MonkeyPatch) -> None:
    fixtures = 200
    module = "\n".join(f"@fixture\ndef pair_{index}():\n    return left, right" for index in range(fixtures))
    methods = "\n".join(
        f"    @fixture\n    def pair_{index}(self):\n        return left, right" for index in range(fixtures)
    )
    source = f"from pytest import fixture\n{module}\nclass TestPairs:\n{methods}\n    fixture = custom\n"
    scanned: list[ast.stmt] = []
    collect = fixture_rule._collect_fixture_imports  # pyright: ignore[reportPrivateUsage]  # ruff: ignore[private-member-access] -- count the real per-statement scan without replacing it.

    def observe(statement: ast.stmt, names: set[str], roots: dict[str, str], modified: set[str]) -> None:
        scanned.append(statement)
        collect(statement, names, roots, modified)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- count the real per-statement scan; quadratic rescans are the defect under test.
        fixture_rule, "_collect_fixture_imports", observe
    )
    assert len(_check(source)) == 2 * fixtures
    assert len(scanned) <= 2 * fixtures + 2


def test_fixture_decorator_scan_does_not_copy_aliases_per_statement() -> None:
    aliases = 1_400
    source = "\n".join(
        [
            *(f"from pytest import fixture as f{index}" for index in range(aliases)),
            *(f"v{index} = {index}" for index in range(aliases)),
            "@f0\ndef pair():\n    return 1, 2",
        ]
    )
    tree = ast.parse(source)
    tracemalloc.start()
    try:
        declarations = list(fixture_declarations(tree))
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert [declaration.name for declaration in declarations] == ["pair"]
    assert peak < 8 * 1024 * 1024


def test_fixture_decorator_scan_releases_alias_sets_as_decorators_rebind_them() -> None:
    aliases = 1_400
    source = "\n".join(
        [
            *(f"from pytest import fixture as f{index}" for index in range(aliases)),
            *(f"@f{index}\ndef f{index}():\n    return 1, 2" for index in range(aliases)),
        ]
    )
    tree = ast.parse(source)
    tracemalloc.start()
    try:
        declarations = list(fixture_declarations(tree))
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert [declaration.name for declaration in declarations] == [f"f{index}" for index in range(aliases)]
    assert peak < 8 * 1024 * 1024
