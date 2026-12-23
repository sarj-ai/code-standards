from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.rules.repeated_kwarg_heavy_call_in_test import RepeatedKwargHeavyCallInTest


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic, RuleExample


TEST_PATH = "python/app/tests/store/test_call_store.py"

_NINE_KWARGS = ", ".join(f"f{i}={i}" for i in range(9))
_EIGHT_KWARGS = ", ".join(f"f{i}={i}" for i in range(8))
_SIX_KWARGS = ", ".join(f"f{i}={i}" for i in range(6))


def _check(source: str, path: str = TEST_PATH) -> list[Diagnostic]:
    return RepeatedKwargHeavyCallInTest().check(Path(path), source)


_PUBLIC_EXAMPLES = RepeatedKwargHeavyCallInTest.public_examples()


@pytest.mark.parametrize("example", tuple(_PUBLIC_EXAMPLES.values()), ids=tuple(_PUBLIC_EXAMPLES))
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:
    assert len(_check(example.focus_source, str(example.focus_path))) == example.expected_count


_WIDE_IN_TEST = f"""
def test_thing():
    row = UpsertCall({_NINE_KWARGS})
    assert row

def test_other():
    other = UpsertCall({_NINE_KWARGS})
    assert other
"""


@pytest.mark.parametrize("path", ["test_x.py", "x_test.py", "conftest.py", "a/tests/h.py"])
def test_fires_in_test_paths(path: str):
    assert len(_check(_WIDE_IN_TEST, path)) == 2


@pytest.mark.parametrize("path", ["src/service.py", "a/testing/thing.py"])
def test_skips_non_test_paths(path: str):
    assert _check(_WIDE_IN_TEST, path) == []


def test_flags_nine_keywords():
    assert len(_check(_WIDE_IN_TEST)) == 2


def test_six_keywords_is_at_the_threshold():
    src = f"""
def test_thing():
    row = UpsertCall({_SIX_KWARGS})
    assert row
"""
    assert _check(src) == []


def test_message_reports_the_keyword_count():
    message = _check(_WIDE_IN_TEST)[0].message
    assert "9-keyword call" in message
    assert "shares 9 keyword names across 2 calls" in message


def test_flags_construction_nested_in_control_flow():
    src = f"""
def test_thing(flag):
    if flag:
        row = UpsertCall({_NINE_KWARGS})
        assert row

def test_other():
    assert UpsertCall({_NINE_KWARGS})
"""
    assert len(_check(src)) == 2


def test_flags_async_test():
    src = f"""
async def test_thing():
    row = await store.upsert(UpsertCall({_NINE_KWARGS}))
    assert row

async def test_other():
    assert await store.upsert(UpsertCall({_NINE_KWARGS}))
"""
    assert len(_check(src)) == 2


def test_module_level_builder_is_exempt():
    src = f"""
def _build_call(**overrides):
    return UpsertCall({_NINE_KWARGS})

def test_thing():
    assert _build_call()
"""
    assert _check(src) == []


def test_fixture_is_exempt():
    src = f"""
import pytest

@pytest.fixture
def call_row():
    return UpsertCall({_NINE_KWARGS})
"""
    assert _check(src) == []


def test_nested_helper_inside_a_test_is_exempt():
    src = f"""
def test_thing():
    def _make():
        return UpsertCall({_NINE_KWARGS})
    assert _make()
"""
    assert _check(src) == []


@pytest.mark.parametrize("parent", ["helper", "test_parent"])
def test_nested_test_named_closures_are_exempt(parent: str) -> None:
    source = f"""
def {parent}():
    def test_one():
        return UpsertCall({_NINE_KWARGS})
    def test_two():
        return UpsertCall({_NINE_KWARGS})
    return test_one, test_two
"""
    assert _check(source) == []


@pytest.mark.parametrize(
    ("imports", "decorator"),
    [
        ("import pytest_asyncio", "pytest_asyncio.fixture"),
        ("import pytest_asyncio as pa", "pa.fixture()"),
        ("from pytest_asyncio import fixture", "fixture"),
        ("from pytest_asyncio import fixture as af", "af()"),
    ],
)
def test_async_fixture_with_test_name_is_exempt(imports: str, decorator: str) -> None:
    source = f"""
{imports}

@{decorator}
async def test_records():
    first = UpsertCall({_NINE_KWARGS})
    second = UpsertCall({_NINE_KWARGS})
    return first, second
"""
    assert _check(source) == []


def test_construction_inside_a_lambda_in_a_test_is_exempt():
    src = f"""
def test_thing():
    build = lambda: UpsertCall({_NINE_KWARGS})
    assert build()
"""
    assert _check(src) == []


def test_dict_literal_call_is_exempt():
    src = f"""
def test_thing():
    payload = dict({_NINE_KWARGS})
    assert payload
"""
    assert _check(src) == []


def test_dict_display_is_exempt():
    src = """
def test_thing():
    payload = {
        "f0": 0, "f1": 1, "f2": 2, "f3": 3, "f4": 4,
        "f5": 5, "f6": 6, "f7": 7, "f8": 8,
    }
    assert payload
"""
    assert _check(src) == []


def test_positional_arguments_are_not_counted():
    src = """
def test_thing():
    row = UpsertCall(1, 2, 3, 4, 5, 6, 7, 8, 9, 10)
    assert row
"""
    assert _check(src) == []


def test_kwargs_forwarding_is_not_counted_as_a_keyword():
    src = f"""
def test_thing(overrides):
    row = UpsertCall({_SIX_KWARGS}, **overrides)
    other = UpsertCall({_SIX_KWARGS}, **overrides)
    assert row and other
"""
    assert _check(src) == []


def test_wide_call_inside_narrow_wrapper_still_forms_a_repeat() -> None:
    source = f"""
def test_one():
    assert transform(UpsertCall({_NINE_KWARGS}))

def test_two():
    assert transform(UpsertCall({_NINE_KWARGS}))
"""
    assert [(diag.line, diag.col) for diag in _check(source)] == [(3, 22), (6, 22)]


def test_non_test_function_is_exempt():
    src = f"""
def helper_thing():
    return UpsertCall({_NINE_KWARGS})
"""
    assert _check(src) == []


def test_module_level_construction_is_exempt():
    src = f"""
ROW = UpsertCall({_NINE_KWARGS})
"""
    assert _check(src) == []


@pytest.mark.parametrize("source", ["", "  \n\n ", "# comment\n"])
def test_empty_source_is_clean(source: str):
    assert _check(source) == []


def test_syntax_error_returns_no_diagnostics():
    assert _check("def test_x(:\n    UpsertCall(a=1)\n") == []


def test_multiple_hits_in_one_file():
    src = f"""
def test_one():
    assert UpsertCall({_NINE_KWARGS})

def test_two():
    assert UpsertCall({_SIX_KWARGS})

def test_three():
    assert UpsertCall({_NINE_KWARGS})
"""
    assert len(_check(src)) == 2


def test_reports_line_and_column_of_the_call():
    src = f"""
def test_thing():
    row = UpsertCall({_NINE_KWARGS})
    assert row

def test_other():
    assert UpsertCall({_NINE_KWARGS})
"""
    diag = _check(src)[0]
    assert (diag.line, diag.col) == (3, 11)
    assert diag.code == "SARJ045"


def test_diagnostics_are_sorted_by_position():
    src = f"""
def test_thing():
    a = UpsertCall({_NINE_KWARGS})
    b = UpsertCall({_NINE_KWARGS})
    assert a and b
"""
    diags = _check(src)
    assert [d.line for d in diags] == sorted(d.line for d in diags)


def test_mapping_update_is_data_not_a_construction():
    src = """
def test_placement_table_box_elements():
    table = Table(box=box.ASCII)
    table.box.__dict__.update(
        top_left="a", top="b", top_divider="c", top_right="d", head_left="1",
        head_vertical="2", head_right="3", head_row_left="e", head_row_cross="g",
    )
    assert render(table)
"""
    assert _check(src) == []


def test_wide_construction_next_to_an_update_still_fires():
    src = next(iter(_PUBLIC_EXAMPLES.values())).focus_source
    assert len(_check(src)) == 2


def test_single_construction_in_the_file_is_exempt():
    src = f"""
def test_thing():
    batch = Batch({_NINE_KWARGS})
    assert batch
"""
    assert _check(src) == []


def test_second_construction_of_the_same_callee_arms_the_rule():
    src = f"""
def test_one():
    assert Batch({_NINE_KWARGS})

def test_two():
    assert Batch({_NINE_KWARGS})
"""
    assert len(_check(src)) == 2


def test_a_narrow_sibling_does_not_prove_boilerplate_repetition():
    src = f"""
def test_one():
    assert Batch({_NINE_KWARGS})

def test_two():
    assert Batch(id="b2")
"""
    assert _check(src) == []


def test_construction_repeated_only_outside_a_test_does_not_arm_the_rule():
    src = f"""
def _seed():
    return Batch(id="seed")

def test_one():
    assert Batch({_NINE_KWARGS})
"""
    assert _check(src) == []


def test_distinct_callees_do_not_count_toward_each_other():
    src = f"""
def test_one():
    assert Batch({_NINE_KWARGS})

def test_two():
    assert Call({_NINE_KWARGS})
"""
    assert _check(src) == []


def test_disjoint_wide_keyword_sets_do_not_arm_the_rule():
    src = """
def test_one():
    assert Batch(a0=0, a1=1, a2=2, a3=3, a4=4, a5=5, a6=6)

def test_two():
    assert Batch(b0=0, b1=1, b2=2, b3=3, b4=4, b5=5, b6=6)
"""
    assert _check(src) == []


def test_six_shared_keyword_names_do_not_arm_the_rule():
    src = """
def test_one():
    assert Batch(a=0, b=1, c=2, d=3, e=4, f=5, first=6)

def test_two():
    assert Batch(a=0, b=1, c=2, d=3, e=4, f=5, second=6)
"""
    assert _check(src) == []


def test_only_calls_participating_in_seven_keyword_overlap_are_reported():
    src = """
def test_one():
    assert Batch(a=0, b=1, c=2, d=3, e=4, f=5, g=6)

def test_two():
    assert Batch(a=7, b=1, c=2, d=3, e=4, f=5, g=6, extra=True)

def test_three():
    assert Batch(a=0, b=1, c=2, d=3, e=4, f=5, other=True)
"""
    assert len(_check(src)) == 2


def test_same_self_callee_in_unrelated_classes_does_not_form_a_repeat():
    src = f"""
class TestOne:
    def test_one(self):
        self.factory.build({_NINE_KWARGS})

class TestTwo:
    def test_two(self):
        self.factory.build({_NINE_KWARGS})
"""
    assert _check(src) == []


def test_generated_test_file_is_ignored():
    assert _check(f"# @generated\n{_WIDE_IN_TEST}") == []


def test_pytest_fixture_named_like_a_test_is_ignored():
    src = f"""
import pytest

@pytest.fixture
def test_data():
    first = Batch({_NINE_KWARGS})
    second = Batch({_NINE_KWARGS})
    return first, second
"""
    assert _check(src) == []


@pytest.mark.parametrize(
    "import_line",
    [
        "from types import SimpleNamespace",
        "from types import SimpleNamespace as Record",
    ],
)
def test_imported_simple_namespace_is_data(import_line: str):
    callee = "Record" if " as Record" in import_line else "SimpleNamespace"
    src = f"""
{import_line}

def test_one():
    assert {callee}({_NINE_KWARGS})

def test_two():
    assert {callee}({_NINE_KWARGS})
"""
    assert _check(src) == []


def test_imported_mock_call_is_expected_data():
    src = f"""
from unittest.mock import call

def test_one():
    expected = [call({_NINE_KWARGS}), call({_NINE_KWARGS})]
    assert expected
"""
    assert _check(src) == []


def test_shadowed_data_callable_names_still_report():
    src = f"""
from types import SimpleNamespace
from unittest.mock import call

def SimpleNamespace(**values):
    return Model(**values)

def call(**values):
    return Model(**values)

def test_one():
    assert SimpleNamespace({_NINE_KWARGS})
    assert call({_NINE_KWARGS})

def test_two():
    assert SimpleNamespace({_NINE_KWARGS})
    assert call({_NINE_KWARGS})
"""
    assert len(_check(src)) == 4


@pytest.mark.parametrize(
    "method",
    ["assert_called_once_with", "assert_called_with", "assert_awaited_once_with", "assert_payload_matches"],
)
def test_mock_assertion_is_not_a_construction(method: str):
    src = f"""
def test_one(mock_hook):
    mock_hook.{method}({_NINE_KWARGS})

def test_two(mock_hook):
    mock_hook.{method}({_NINE_KWARGS})
"""
    assert _check(src) == []


def test_construction_beside_a_mock_assertion_still_fires():
    src = f"""
def test_one(mock_hook):
    op = ListJobsOperator({_NINE_KWARGS})
    op.execute(context=None)
    mock_hook.assert_called_once_with({_NINE_KWARGS})

def test_two(mock_hook):
    op = ListJobsOperator({_NINE_KWARGS})
    op.execute(context=None)
    mock_hook.assert_called_once_with({_NINE_KWARGS})
"""
    diags = _check(src)
    assert len(diags) == 2
    assert [d.line for d in diags] == [3, 8]


def test_a_callee_merely_beginning_with_the_letters_assert_still_fires():
    src = f"""
def test_one():
    assert assertion_bundle({_NINE_KWARGS})

def test_two():
    assert assertion_bundle({_NINE_KWARGS})
"""
    assert len(_check(src)) == 2


def test_repeated_wide_call_to_same_module_helper_still_fires():
    src = f"""
def verify(**case):
    assert run(**case)

def test_one():
    verify({_NINE_KWARGS})

def test_two():
    verify({_NINE_KWARGS})
"""
    assert len(_check(src)) == 2


def test_repeated_wide_call_to_same_module_factory_still_fires():
    src = f"""
import pytest

@pytest.fixture
def make_order():
    def _make(**overrides):
        return Order(**overrides)
    return _make

def _order(**overrides):
    return Order(**overrides)

def test_one():
    assert _order({_NINE_KWARGS})

def test_two():
    assert _order({_NINE_KWARGS})
"""
    assert len(_check(src)) == 2


def test_call_to_a_callee_this_module_does_not_define_still_fires():
    src = f"""
from app.models import Order

def test_one():
    assert Order({_NINE_KWARGS})

def test_two():
    assert Order({_NINE_KWARGS})
"""
    assert len(_check(src)) == 2


def test_dotted_callee_sharing_a_local_def_name_still_fires():
    src = f"""
def build(**overrides):
    return Order(**overrides)

def test_one():
    assert helpers.build({_NINE_KWARGS})

def test_two():
    assert helpers.build({_NINE_KWARGS})
"""
    assert len(_check(src)) == 2


def test_unrelated_dotted_callees_with_same_terminal_name_do_not_form_a_repeat():
    src = f"""
def test_one():
    assert sales.Order({_NINE_KWARGS})

def test_two():
    assert support.Order({_NINE_KWARGS})
"""
    assert _check(src) == []


def test_same_dotted_callee_still_forms_a_repeat():
    src = f"""
def test_one():
    assert sales.models.Order({_NINE_KWARGS})

def test_two():
    assert sales.models.Order({_NINE_KWARGS})
"""
    assert len(_check(src)) == 2


def test_different_dotted_prefix_depths_do_not_collide():
    src = f"""
def test_one():
    assert models.Order({_NINE_KWARGS})

def test_two():
    assert app.models.Order({_NINE_KWARGS})
"""
    assert _check(src) == []


def test_dynamic_receiver_has_no_stable_repeat_identity():
    src = f"""
def test_one():
    assert factory().Order({_NINE_KWARGS})

def test_two():
    assert factory().Order({_NINE_KWARGS})
"""
    assert _check(src) == []


def test_dotted_mock_assertions_remain_exempt():
    src = f"""
def test_one(mock_hook):
    mock_hook.assert_called_once_with({_NINE_KWARGS})

def test_two(mock_hook):
    mock_hook.assert_called_once_with({_NINE_KWARGS})
"""
    assert _check(src) == []


def test_message_explains_repeated_scenario_setup():
    message = _check(_WIDE_IN_TEST)[0].message.lower()
    assert "scenario differences" in message
    assert "helper with defaults" in message


@pytest.mark.parametrize(
    "decorators",
    [
        f"@example({_NINE_KWARGS})\n@example({_NINE_KWARGS})",
        f'@pytest.mark.parametrize("order", [Order({_NINE_KWARGS}), Order({_NINE_KWARGS})])',
    ],
    ids=["hypothesis-example", "pytest-parametrize"],
)
def test_decorator_case_table_is_exempt(decorators: str) -> None:
    source = f"""
{decorators}
def test_order(order):
    assert order
"""
    assert _check(source) == []


def test_repeats_in_the_body_of_a_decorated_test_still_fire() -> None:
    source = f"""
@example(Order({_NINE_KWARGS}))
def test_order(order):
    assert order in (Order({_NINE_KWARGS}), Order({_NINE_KWARGS}))
"""
    assert [diag.line for diag in _check(source)] == [4, 4]
