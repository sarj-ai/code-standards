from pathlib import Path
import subprocess
import sys
from textwrap import dedent
import time
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.opaque_parametrize_case_needs_id import OpaqueParametrizeCaseNeedsId


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic, RuleExample


TEST_PATH = "python/app/tests/stores/test_call_flag_store.py"


def _check(source: str, path: str = TEST_PATH) -> list[Diagnostic]:
    return OpaqueParametrizeCaseNeedsId().check(Path(path), dedent(source))


_PUBLIC_EXAMPLES = OpaqueParametrizeCaseNeedsId.public_examples()


@pytest.mark.parametrize("example", tuple(_PUBLIC_EXAMPLES.values()), ids=tuple(_PUBLIC_EXAMPLES))
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:
    assert len(_check(example.focus_source, str(example.focus_path))) == example.expected_count


_OPAQUE_TABLE = """
import pytest

@pytest.mark.parametrize("payload", [{"a": 1}, {"a": 2}])
def test_thing(payload):
    assert handle(payload)
"""


@pytest.mark.parametrize("path", ["test_x.py", "x_test.py", "conftest.py", "a/tests/h.py"])
def test_fires_in_test_paths(path: str):
    assert len(_check(_OPAQUE_TABLE, path)) == 1


@pytest.mark.parametrize("path", ["src/service.py", "a/testing/thing.py"])
def test_skips_non_test_paths(path: str):
    assert _check(_OPAQUE_TABLE, path) == []


@pytest.mark.parametrize(
    "case",
    [
        '{"a": 1}',
        "{1, 2}",
        "Config(x=1)",
        "[k for k in keys]",
        "{k: 1 for k in keys}",
        "{k for k in keys}",
        "(k for k in keys)",
    ],
)
def test_flags_opaque_case_values(case: str):
    src = f"""
import pytest

@pytest.mark.parametrize("payload", [{case}, {case}])
def test_thing(payload):
    assert payload
"""
    assert len(_check(src)) == 1


def test_flags_case_whose_columns_are_all_opaque():
    src = """
import pytest

@pytest.mark.parametrize(("cfg", "other"), [(Config(1), Config(2)), (Config(3), Config(4))])
def test_thing(cfg, other):
    assert run(cfg, other)
"""
    assert len(_check(src)) == 1


@pytest.mark.parametrize(
    "case",
    [
        "(Config(1), True)",
        '("0.0", Decimal("0.0"))',
        '(datetime(2012, 4, 9), "2012-04-09")',
        '(UUID("ebcdab58-6eb8-46fb-a190-d07a33e9eac8"), 1)',
        '(Err("too short"), "input is too short")',
    ],
)
def test_one_nameable_column_is_enough(case: str):
    src = f"""
import pytest

@pytest.mark.parametrize(("a", "b"), [{case}, {case}])
def test_thing(a, b):
    assert run(a, b)
"""
    assert _check(src) == []


def test_flags_unnamed_pytest_param_with_opaque_payload():
    src = """
import pytest

@pytest.mark.parametrize("cfg", [pytest.param(Config(1)), pytest.param(Config(2))])
def test_thing(cfg):
    assert cfg
"""
    assert len(_check(src)) == 1


def test_unnamed_pytest_param_with_one_nameable_column_is_exempt():
    src = """
import pytest

@pytest.mark.parametrize(("label", "cfg"), [pytest.param("on", Config(1)), pytest.param("off", Config(2))])
def test_thing(label, cfg):
    assert label and cfg
"""
    assert _check(src) == []


def test_message_reports_how_many_cases_are_unnameable():
    src = """
import pytest

@pytest.mark.parametrize("payload", [{"a": 1}, "scalar", {"b": 2}, {"c": 3}])
def test_thing(payload):
    assert payload
"""
    [diag] = _check(src)
    assert "3 cases lack" in diag.message
    assert "payload0" in diag.message


def test_one_diagnostic_per_table_not_per_case():
    src = """
import pytest

@pytest.mark.parametrize("payload", [{"a": 1}, {"a": 2}, {"a": 3}, {"a": 4}, {"a": 5}])
def test_thing(payload):
    assert payload
"""
    assert len(_check(src)) == 1


def test_decorator_level_ids_exempts_the_whole_table():
    src = """
import pytest

@pytest.mark.parametrize("payload", [{"a": 1}, {"a": 2}], ids=["one", "two"])
def test_thing(payload):
    assert payload
"""
    assert _check(src) == []


def test_callable_ids_exempts_the_table():
    src = """
import pytest

@pytest.mark.parametrize("payload", [{"a": 1}, {"a": 2}], ids=repr)
def test_thing(payload):
    assert payload
"""
    assert _check(src) == []


def test_per_case_pytest_param_id_is_exempt():
    src = """
import pytest

@pytest.mark.parametrize(
    "cfg",
    [pytest.param(Config(1), id="enabled"), pytest.param(Config(2), id="disabled")],
)
def test_thing(cfg):
    assert cfg
"""
    assert _check(src) == []


def test_bare_param_alias_id_is_exempt():
    src = """
from pytest import param, mark

@mark.parametrize("cfg", [param(Config(1), id="a"), param(Config(2), id="b")])
def test_thing(cfg):
    assert cfg
"""
    assert _check(src) == []


def test_partially_named_table_still_flags_the_unnamed_cases():
    src = """
import pytest

@pytest.mark.parametrize(
    "cfg",
    [pytest.param(Config(1), id="named"), pytest.param(Config(2))],
)
def test_thing(cfg):
    assert cfg
"""
    [diag] = _check(src)
    assert "1 case lacks" in diag.message


@pytest.mark.parametrize(
    "case",
    ['"text"', "429", "True", "None", "3.5", "Language.AR", "b'bytes'"],
)
def test_scalar_cases_are_exempt(case: str):
    src = f"""
import pytest

@pytest.mark.parametrize("value", [{case}, {case}])
def test_thing(value):
    assert value is not ...
"""
    assert _check(src) == []


@pytest.mark.parametrize(
    "case",
    ["float('nan')", "int(1e10)", "type(None)", "str(raw)", "bytes(raw)"],
)
def test_builtin_scalar_constructor_cases_are_exempt(case: str):
    src = f"""
import pytest

@pytest.mark.parametrize("value", [{case}, {case}])
def test_thing(value):
    assert value is not ...
"""
    assert _check(src) == []


@pytest.mark.parametrize(
    "case",
    ["Decimal('0.0')", "datetime(2012, 4, 9)", "dict(a=1)", "timedelta(hours=10)"],
)
def test_other_constructor_cases_still_flag(case: str):
    src = f"""
import pytest

@pytest.mark.parametrize("value", [{case}, {case}])
def test_thing(value):
    assert value is not ...
"""
    assert len(_check(src)) == 1


def test_scalar_constructor_next_to_an_opaque_column_is_enough():
    src = """
import pytest

@pytest.mark.parametrize(
    ("kwargs", "input_value", "expected"),
    [({'lt': 0}, float('nan'), Err('x')), ({'gt': 0}, float('inf'), Decimal('inf'))],
)
def test_thing(kwargs, input_value, expected):
    assert run(kwargs, input_value) == expected
"""
    assert _check(src) == []


def test_parametrize_call_outside_a_decorator_is_exempt():
    src = """
parametrize(
    (
        {},
        {},
    ),
    (
        {},
        {},
    ),
)
"""
    assert _check(src) == []


def test_parametrize_decorating_a_class_still_fires():
    src = """
import pytest

@pytest.mark.parametrize("payload", [{"a": 1}, {"a": 2}])
class TestThing:
    def test_thing(self, payload):
        assert payload
"""
    assert len(_check(src)) == 1


def test_invalid_bare_parametrize_import_is_not_treated_as_pytest():
    src = """
from pytest import parametrize

@parametrize("payload", [{"a": 1}, {"a": 2}])
def test_thing(payload):
    assert payload
"""
    assert _check(src) == []


def test_parametrize_decorating_an_async_function_still_fires():
    src = """
import pytest

@pytest.mark.parametrize("payload", [{"a": 1}, {"a": 2}])
async def test_thing(payload):
    assert payload
"""
    assert len(_check(src)) == 1


@pytest.mark.parametrize(
    "assignment",
    [
        'cases: tuple[dict[str, int], ...] = ({}, {"other": 3})',
        'cases: list[dict[str, int]] = [{}, {"other": 3}]',
    ],
)
def test_counts_named_dictionary_cases_at_the_decorator(assignment: str) -> None:
    source = f"""
import pytest
{assignment}

@pytest.mark.parametrize("payload", cases)
def test_default(payload):
    assert payload.get("count", 0) == 0
"""
    [diagnostic] = _check(source)
    assert diagnostic.line == 5
    assert "2 cases lack" in diagnostic.message


def test_shared_list_counts_only_literal_containers_without_ids_at_each_use() -> None:
    source = """
from pytest import mark as m, param

def label():
    return "one"

cases = [label(), "ok", None, {}, [1], (1,), {1}, param({}, id="empty")]

@m.parametrize(argnames="payload", argvalues=cases)
def test_all(payload):
    assert valid(payload)

@m.parametrize("payload", cases, ids=[None, None, None, "blank", "items", "tuple", None, None])
def test_partial(payload):
    assert allowed(payload)

@m.parametrize("payload", cases, ids=repr)
def test_named(payload):
    assert supported(payload)
"""
    full, partial = _check(source)
    assert "4 cases lack" in full.message
    assert "1 case lacks" in partial.message


def test_other_reads_cannot_replace_rows_of_a_tuple() -> None:
    source = """
import pytest as pt
cases = ({}, {"enabled": False})
expected = tuple(map(len, cases))

@pt.mark.parametrize("payload", cases, False, [None, "disabled"])
async def test_disabled(payload):
    assert not payload.get("enabled")
"""
    [diagnostic] = _check(source)
    assert "1 case lacks" in diagnostic.message


@pytest.mark.parametrize("ids", ["ids=[*labels, None, *extra]", "False, (*labels, None, *extra)"])
def test_unpacked_ids_can_shift_the_unnamed_row(ids: str) -> None:
    source = f"""
import pytest
cases = ({{}}, {{"other": 2}}, "absent")
labels = ("empty", "unrelated")
extra = ()

@pytest.mark.parametrize("row", cases, {ids})
def test_missing(row):
    assert "count" not in row
"""
    assert _check(source) == []


def test_named_table_can_receive_ids_from_marker_mutation() -> None:
    source = """
import pytest
cases = ({"kind": "ready"}, {"kind": "pending"})

@pytest.mark.parametrize("case", cases)
def test_status(case):
    assert case["kind"].islower()

test_status.pytestmark[0].kwargs["ids"] = lambda row: row["kind"]
"""
    assert _check(source) == []


def test_module_generation_hook_can_supply_ids_for_named_tables() -> None:
    source = """
import pytest
cases = ({}, {"other": 2})

@pytest.hookimpl(tryfirst=True)
def pytest_generate_tests(metafunc):
    for marker in metafunc.definition.iter_markers(name="parametrize"):
        marker.kwargs.setdefault("ids", ["empty", "unrelated"])

@pytest.mark.parametrize("row", cases)
def test_missing(row):
    assert "count" not in row
"""
    assert _check(source) == []


def test_inherited_generation_hook_can_set_the_ids() -> None:
    source = """
import pytest
cases = ({},)

class Base:
    def pytest_generate_tests(self, metafunc):
        metafunc.definition.get_closest_marker("parametrize").kwargs["ids"] = ["empty"]

@pytest.mark.parametrize("row", cases)
class TestRows(Base):
    def test_empty(self, row):
        assert not row
"""
    assert _check(source) == []


def test_class_generation_hook_only_excludes_its_own_named_table() -> None:
    source = """
import pytest
cases = [{}]

@pytest.mark.parametrize("row", cases)
class TestRows:
    def pytest_generate_tests(self, metafunc):
        metafunc.definition.get_closest_marker("parametrize").kwargs["ids"] = ["empty"]

    def test_empty(self, row):
        assert not row

@pytest.mark.parametrize("row", cases)
def test_missing(row):
    assert "count" not in row
"""
    [diagnostic] = _check(source)
    assert diagnostic.line == 13


def test_uncertain_named_tables_do_not_warn(subtests: pytest.Subtests) -> None:
    for setup in [
        "cases = [build_name(), other_name()]",
        "cases = [pytest.param({}, id='blank')]",
        "cases = [{}, *more]",
        "cases = build_cases()",
        "cases = alias = [{}]",
        "cases = [{}]\ncases = ['empty']",
        "cases = [{}]\nif enabled:\n    cases = ['empty']",
        "cases = [{}]\nfrom other import cases",
        "cases = [{}]\nfrom other import *",
        "cases = [{}]\ncases[0] = 'empty'",
        "cases = [{}]\ncases.clear()",
        "cases = [{}]\nrewrite(cases)",
        "cases = [{}]\nalias = cases",
        "cases = [{}]\nglobals()['cases'] = ['empty']",
        "cases = ({},)\npytest.mark.parametrize = custom",
        "cases = ({},)\ndef replace():\n    global cases\n    cases = ('empty',)\nreplace()",
    ]:
        with subtests.test(setup):
            source = f"""
import pytest
{setup}

@pytest.mark.parametrize("payload", cases)
def test_payload(payload):
    assert valid(payload)
"""
            assert _check(source) == []


@pytest.mark.parametrize(
    "arguments",
    [
        '("payload",), cases',
        '["payload"], cases',
        "names, cases",
        '"payload", cases, ids=["first", "second"]',
        '"payload", cases, **options',
        '"payload", cases, *options',
    ],
)
def test_named_tables_can_unpack_rows_or_supply_ids(arguments: str) -> None:
    source = f"""
import pytest
cases = [("left",), ("right",)]

@pytest.mark.parametrize({arguments})
def test_payload(payload):
    assert payload
"""
    assert _check(source) == []


def test_named_table_with_a_readable_column_is_exempt() -> None:
    source = """
import pytest
cases = [("empty", {}), ("missing", {"other": 1})]

@pytest.mark.parametrize("label,payload", cases)
def test_payload(label, payload):
    assert label and "count" not in payload
"""
    assert _check(source) == []


def test_class_binding_shadows_module_table() -> None:
    source = """
import pytest
cases = ({},)

class TestPayload:
    cases = ("empty",)

    @pytest.mark.parametrize("payload", cases)
    def test_payload(self, payload):
        assert payload
"""
    assert _check(source) == []


def test_local_table_in_a_factory_is_outside_module_analysis() -> None:
    source = """
import pytest
cases = ({},)

def make_test():
    cases = [{}]

    @pytest.mark.parametrize("payload", cases)
    def test_payload(payload):
        assert "key" not in payload

    return test_payload
"""
    assert _check(source) == []


def test_list_can_change_after_decoration_before_collection() -> None:
    source = """
import pytest
cases = [{}]

@pytest.mark.parametrize("payload", cases)
def test_payload(payload):
    assert payload

cases[:] = ["named"]
"""
    assert _check(source) == []


def test_unresolved_values_argument_is_exempt():
    src = """
import pytest

@pytest.mark.parametrize("payload", CASES)
def test_thing(payload):
    assert payload
"""
    assert _check(src) == []


def test_values_built_by_a_call_is_exempt():
    src = """
import pytest

@pytest.mark.parametrize("payload", build_cases())
def test_thing(payload):
    assert payload
"""
    assert _check(src) == []


def test_empty_table_is_exempt():
    src = """
import pytest

@pytest.mark.parametrize("payload", [])
def test_thing(payload):
    assert payload
"""
    assert _check(src) == []


def test_decorator_with_only_argnames_is_exempt():
    src = """
import pytest

@pytest.mark.parametrize("payload")
def test_thing(payload):
    assert payload
"""
    assert _check(src) == []


def test_unrelated_decorator_is_not_flagged():
    src = """
import pytest

@pytest.mark.usefixtures("db")
def test_thing():
    assert handle({"a": 1})
"""
    assert _check(src) == []


@pytest.mark.parametrize("source", ["", "  \n\n ", "# comment\n"])
def test_empty_source_is_clean(source: str):
    assert _check(source) == []


def test_syntax_error_returns_no_diagnostics():
    assert _check('@pytest.mark.parametrize("a", [{:}])\ndef test_x(:\n') == []


def test_multiple_tables_in_one_file():
    src = """
import pytest

@pytest.mark.parametrize("a", [{"x": 1}, {"x": 2}])
def test_one(a):
    assert a

@pytest.mark.parametrize("b", ["s1", "s2"])
def test_two(b):
    assert b

@pytest.mark.parametrize("c", [{"y": 1}, {"y": 2}])
def test_three(c):
    assert c
"""
    assert len(_check(src)) == 2


def test_reports_line_and_column_of_the_decorator():
    src = """
import pytest

@pytest.mark.parametrize("payload", [{"a": 1}, {"a": 2}])
def test_thing(payload):
    assert payload
"""
    [diag] = _check(src)
    assert diag.line == 4
    assert diag.code == "SARJ042"


def test_diagnostics_are_sorted_by_position():
    src = """
import pytest

@pytest.mark.parametrize("a", [{"x": 1}, {"x": 2}])
def test_one(a):
    assert a

@pytest.mark.parametrize("b", [{"y": 1}, {"y": 2}])
def test_two(b):
    assert b
"""
    diags = _check(src)
    assert [d.line for d in diags] == sorted(d.line for d in diags)


def test_stacked_parametrize_decorators_both_fire():
    src = """
import pytest

@pytest.mark.parametrize("a", [{"x": 1}, {"x": 2}])
@pytest.mark.parametrize("b", [{"y": 1}, {"y": 2}])
def test_thing(a, b):
    assert a and b
"""
    assert len(_check(src)) == 2


@pytest.mark.parametrize(
    "decorator",
    [
        "@custom.parametrize('payload', [{}, {}])",
        "@parametrize('payload', [{}, {}])",
    ],
)
def test_unproven_parametrize_decorators_are_ignored(decorator: str) -> None:
    source = f"""
def parametrize(*args):
    return custom

{decorator}
def test_thing(payload):
    assert payload
"""
    assert _check(source) == []


@pytest.mark.parametrize(
    ("import_line", "decorator"),
    [
        ("import pytest as pt", "pt.mark.parametrize"),
        ("import pytest", "pytest.mark.ｐarametrize"),
        ("from pytest import mark as pytest_mark", "pytest_mark.parametrize"),
    ],
)
def test_import_proven_pytest_aliases_are_supported(import_line: str, decorator: str) -> None:
    source = f"""
{import_line}

@{decorator}("payload", [{{}}, {{"status": "invalid"}}])
def test_thing(payload):
    assert payload
"""
    assert len(_check(source)) == 1


def test_rebound_pytest_import_is_ignored() -> None:
    source = """
import pytest
pytest = custom_pytest

@pytest.mark.parametrize("payload", [{}, {}])
def test_thing(payload):
    assert payload
"""
    assert _check(source) == []


def test_keyword_argnames_and_argvalues_are_analyzed() -> None:
    source = """
import pytest

@pytest.mark.parametrize(argnames="payload", argvalues=[{}, {}])
def test_thing(payload):
    assert payload
"""
    assert len(_check(source)) == 1


def test_ids_none_does_not_exempt_cases() -> None:
    source = """
import pytest

@pytest.mark.parametrize("payload", [{}, {}], ids=None)
def test_thing(payload):
    assert payload
"""
    assert len(_check(source)) == 1


def test_literal_none_ids_leave_only_corresponding_cases_unnamed() -> None:
    source = """
import pytest

@pytest.mark.parametrize("payload", [{}, {}], ids=[None, "invalid-status"])
def test_thing(payload):
    assert payload
"""
    [diagnostic] = _check(source)
    assert "1 case lacks" in diagnostic.message


def test_positional_none_ids_leave_only_corresponding_cases_unnamed() -> None:
    source = """
import pytest

@pytest.mark.parametrize("payload", [{}, {}], False, [None, "invalid-status"])
def test_thing(payload):
    assert payload
"""
    [diagnostic] = _check(source)
    assert "1 case lacks" in diagnostic.message


def test_pytest_param_id_none_does_not_exempt_case() -> None:
    source = """
import pytest

@pytest.mark.parametrize("payload", [pytest.param({}, id=None), pytest.param({}, id="empty")])
def test_thing(payload):
    assert payload
"""
    [diagnostic] = _check(source)
    assert "1 case lacks" in diagnostic.message


@pytest.mark.parametrize("semantic_hook", [False, True])
def test_diagnostic_preserves_the_native_semantic_hook_owner(tmp_path: Path, *, semantic_hook: bool) -> None:
    source = _OPAQUE_TABLE.replace("assert handle(payload)", "assert payload['a'] in (1, 2)")
    [diagnostic] = _check(source)
    assert "Check the owning `pytest_make_parametrize_id` hook before adding IDs" in diagnostic.message
    (tmp_path / "test_payload.py").write_text(source)
    if semantic_hook:
        (tmp_path / "conftest.py").write_text(
            "def pytest_make_parametrize_id(val):\n    return {1: 'one', 2: 'two'}[val['a']]\n"
        )
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-vv", str(tmp_path)],
        capture_output=True,
        text=True,
        env={"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"},
        timeout=20,
        check=False,
    )
    assert result.returncode == 0, result.stderr + result.stdout
    assert "2 passed" in result.stdout
    expected = ("one", "two") if semantic_hook else ("payload0", "payload1")
    assert all(f"test_thing[{name}]" in result.stdout for name in expected)


def test_imported_pytest_param_alias_is_supported() -> None:
    source = """
from pytest import mark, param as case

@mark.parametrize("payload", [case({}, id="empty"), case({}, id="other")])
def test_thing(payload):
    assert payload
"""
    assert _check(source) == []


def test_foreign_param_id_does_not_claim_to_name_a_pytest_case() -> None:
    source = """
import pytest

@pytest.mark.parametrize("payload", [factory.param({}, id="empty"), factory.param({}, id="other")])
def test_thing(payload):
    assert payload
"""
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "value",
    [
        "compile('x = 1', '<test>', 'exec')",
        "codec.compile('x')",
        "...",
    ],
)
def test_non_scalar_calls_and_ellipsis_are_opaque(value: str) -> None:
    source = f"""
import pytest

@pytest.mark.parametrize("value", [{value}, {value}])
def test_thing(value):
    assert value
"""
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        """
        import pytest
        import re

        @pytest.mark.parametrize("value", [re.compile("a"), re.compile("b")])
        def test_thing(value):
            assert value
        """,
        """
        import pytest
        from re import compile as compile_pattern

        @pytest.mark.parametrize("value", [compile_pattern("a"), compile_pattern("b")])
        def test_thing(value):
            assert value
        """,
        """
        import pytest

        @pytest.mark.parametrize("value", ["a".encode(), "b".encode()])
        def test_thing(value):
            assert value
        """,
        """
        import pytest
        import textwrap

        @pytest.mark.parametrize("value", [textwrap.dedent("a").format(), textwrap.dedent("b").format()])
        def test_thing(value):
            assert value
        """,
    ],
)
def test_proven_scalar_calls_are_nameable(source: str) -> None:
    assert _check(source) == []


def test_shadowed_builtin_scalar_constructor_is_opaque() -> None:
    source = """
import pytest

class str:
    pass

@pytest.mark.parametrize("value", [str("a"), str("b")])
def test_thing(value):
    assert value
"""
    assert len(_check(source)) == 1


def test_generated_test_source_is_excluded() -> None:
    assert _check("# @generated\n" + _OPAQUE_TABLE) == []


def test_reports_as_warning() -> None:
    assert _check(_OPAQUE_TABLE)[0].severity.value == "warning"


def test_flags_list_values_for_one_parameter():
    src = """
import pytest
@pytest.mark.parametrize("items", [[1, 2], [3, 4]])
def test_thing(items): assert items
"""
    assert len(_check(src)) == 1


def test_flags_tuple_values_for_one_parameter_even_with_scalar_members():
    src = """
import pytest
@pytest.mark.parametrize("pair", [("left", 1), ("right", 2)])
def test_thing(pair): assert pair
"""
    assert len(_check(src)) == 1


def test_list_rows_use_per_column_ids_for_multiple_parameters():
    src = """
import pytest
@pytest.mark.parametrize(["label", "cfg"], [["on", Config(1)], ["off", Config(2)]])
def test_thing(label, cfg): assert label and cfg
"""
    assert _check(src) == []


def test_bound_string_constants_and_pure_transforms_are_nameable(subtests: pytest.Subtests) -> None:
    for transform in (
        "upper()",
        "lower()",
        "casefold()",
        "title()",
        "capitalize()",
        "swapcase()",
        "strip()",
        "lstrip()",
        "rstrip()",
        "encode()",
        "format()",
    ):
        with subtests.test(transform=transform):
            source = f"""
from typing import Final
import pytest

_PLAIN = "start"
_FINAL: Final = "stop"

@pytest.mark.parametrize("word", [_PLAIN, _PLAIN.{transform}, _FINAL, _FINAL.{transform}])
def test_command(word: str | bytes) -> None:
    assert word
"""
            assert _check(source) == []


def test_bound_bytes_constant_and_decode_are_nameable() -> None:
    source = """
from typing import Final
import pytest

_RAW: Final = b"hello"

@pytest.mark.parametrize("text", [_RAW, _RAW.upper(), _RAW.decode()])
def test_bytes(text: bytes | str) -> None:
    assert text
"""
    assert _check(source) == []


def test_mutated_or_non_string_binding_transform_stays_opaque() -> None:
    source = """
import pytest

_LABEL = "start"
_LABEL = build_payload()

@pytest.mark.parametrize("word", [_LABEL.upper()])
def test_command(word: object) -> None:
    assert word
"""
    assert len(_check(source)) == 1


def test_short_replace_on_static_string_or_bytes_is_nameable() -> None:
    source = f"""
import pytest

_TEMPLATE = "key = old"
_RAW = b"key = old"
_EXACT_100 = "{"a" * 97}old"

@pytest.mark.parametrize(
    "value",
    [
        _TEMPLATE,
        _TEMPLATE.replace("old", "new"),
        _TEMPLATE.replace("old", "new", 1),
        _TEMPLATE.replace("old", "new").replace("key", "k"),
        _RAW.replace(b"old", b"new"),
        _EXACT_100.replace("old", "new"),
    ],
)
def test_short_replace(value: str | bytes) -> None:
    assert value
"""
    assert _check(source) == []


def test_long_or_dynamic_replace_stays_opaque() -> None:
    source = f"""
import pytest

_LONG = "{"a" * 98}old"
_SHORT = "key = old"

@pytest.mark.parametrize(
    "value",
    [
        _LONG.replace("old", "new"),
        _SHORT.replace("old", "x" * 100),
        _SHORT.replace("old", dynamic_replacement),
    ],
)
def test_long_replace(value: str) -> None:
    assert value
"""
    [diagnostic] = _check(source)
    assert "3 cases lack" in diagnostic.message


def test_local_scalar_newtype_and_transitive_newtype_are_nameable() -> None:
    source = """
from typing import NewType
import pytest

Label = NewType("Label", str)
SubLabel = NewType("SubLabel", Label)
Count = NewType("Count", int)

@pytest.mark.parametrize("value", [Label("on"), SubLabel(Label("off")), Count(1)])
def test_newtype(value: object) -> None:
    assert value
"""
    assert _check(source) == []


def test_non_scalar_newtype_remains_opaque() -> None:
    source = """
from typing import NewType
from uuid import UUID
import pytest

RecordId = NewType("RecordId", UUID)

@pytest.mark.parametrize("record_id", [RecordId(uid_a), RecordId(uid_b)])
def test_uuid_newtype(record_id: RecordId) -> None:
    assert record_id
"""
    assert len(_check(source)) == 1


def test_imported_and_reexported_scalar_newtypes_are_nameable(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'demo'\nversion = '0.1.0'\n", encoding="utf-8")
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("from .contracts import RuleId as RuleId\n", encoding="utf-8")
    (tmp_path / "pkg" / "contracts.py").write_text(
        "from typing import NewType\nfrom uuid import UUID\nRuleId = NewType('RuleId', str)\nOpaqueId = NewType('OpaqueId', UUID)\n",
        encoding="utf-8",
    )
    test_file = tmp_path / "tests" / "test_newtype.py"
    test_file.parent.mkdir()
    test_file.write_text(
        dedent(
            """
            import pytest
            from pkg import RuleId
            from pkg.contracts import OpaqueId

            _RULE = RuleId("r1")

            @pytest.mark.parametrize("rule_id", [_RULE, RuleId(_RULE.upper())])
            def test_rule(rule_id: RuleId) -> None:
                assert rule_id

            @pytest.mark.parametrize("opaque", [OpaqueId(a), OpaqueId(b)])
            def test_opaque(opaque: OpaqueId) -> None:
                assert opaque
            """
        ),
        encoding="utf-8",
    )
    findings = analyze([OpaqueParametrizeCaseNeedsId.id], [tmp_path])
    assert [(f.path, f.line) for f in findings] == [(test_file, 12)]


def test_base64_encode_decode_is_nameable() -> None:
    source = """
import base64
import pytest

@pytest.mark.parametrize("signature", ["", base64.b64encode(b"not-google").decode()])
def test_signature(signature: str) -> None:
    assert signature.isascii()
"""
    assert _check(source) == []


def test_local_helper_with_explicit_scalar_return_annotation_is_nameable() -> None:
    source = """
from __future__ import annotations
import pytest

def _csv(row: str) -> bytes:
    return f"name\\n{row}".encode()

def _label(raw: str) -> str:
    return raw.strip()

def _count(n: int) -> int:
    return n + 1

@pytest.mark.parametrize("payload", [_csv("Sara"), _csv("Ali").decode(), _label("x"), _count(1)])
def test_helpers(payload: bytes | str | int) -> None:
    assert payload
"""
    assert _check(source) == []


def test_non_scalar_async_generator_or_unannotated_helpers_remain_opaque() -> None:
    source = """
from contextlib import contextmanager
import pytest

async def _async_bytes() -> bytes:
    return b"x"

def _gen_bytes() -> bytes:
    yield b"x"

@contextmanager
def _ctx() -> bytes:
    yield b"x"

def _unannotated(x: str):
    return x

def _dict_helper(x: str) -> dict[str, str]:
    return {"x": x}

@pytest.mark.parametrize("v", [_async_bytes(), _gen_bytes(), _ctx(), _unannotated("a"), _dict_helper("a")])
def test_helpers(v: object) -> None:
    assert v
"""
    [diagnostic] = _check(source)
    assert "5 cases lack" in diagnostic.message


def test_enum_and_http_status_constructors_are_nameable() -> None:
    source = """
from enum import Enum, IntEnum, StrEnum, unique
from http import HTTPStatus
import pytest

@unique
class _Color(Enum):
    RED = "r"

class _Code(IntEnum):
    OK = 1

class _Mode(StrEnum):
    FAST = "fast"

@pytest.mark.parametrize("value", [HTTPStatus(200), _Color("r"), _Code(1), _Mode("fast")])
def test_enums(value: object) -> None:
    assert value
"""
    assert _check(source) == []


def test_inline_kwargs_and_starred_ids_are_exempt() -> None:
    source = """
import pytest

_OPTIONS = {"ids": ["empty", "named"]}
_LABELS = ("empty", "named")
_EXTRA: tuple[str, ...] = ()

@pytest.mark.parametrize("payload", [{}, {"name": "a"}], **_OPTIONS)
def test_kwargs(payload: dict[str, str]) -> None:
    assert isinstance(payload, dict)

@pytest.mark.parametrize("value", [{}, {"name": "a"}, "scalar"], ids=[*_LABELS, None, *_EXTRA])
def test_starred_ids(value: dict[str, str] | str) -> None:
    assert value is not None
"""
    assert _check(source) == []


def test_named_table_flags_opaque_basemodel_dataclass_and_exception_constructors() -> None:
    source = """
from dataclasses import dataclass
from pydantic import BaseModel
import pytest

class _Failure(BaseModel):
    reason: str

@dataclass(frozen=True, slots=True)
class _Case:
    state: str

class _CustomError(Exception):
    pass

_FAILURES = (_Failure(reason="delayed"), _Failure(reason="lost"))
_CASES = [_Case(state="a"), _Case(state="b")]
_ERRORS = (ValueError("bad"), _CustomError("worse"))

@pytest.mark.parametrize("failure", _FAILURES)
def test_failures(failure: _Failure) -> None:
    assert failure

@pytest.mark.parametrize("case", _CASES)
def test_cases(case: _Case) -> None:
    assert case

@pytest.mark.parametrize("err", _ERRORS)
def test_errors(err: Exception) -> None:
    assert err

@pytest.mark.parametrize("failure", _FAILURES, ids=["delayed", "lost"])
def test_named_failures(failure: _Failure) -> None:
    assert failure
"""
    findings = _check(source)
    assert [(f.line, "2 cases lack" in f.message) for f in findings] == [(20, True), (24, True), (28, True)]


def test_named_table_flags_imported_basemodel_across_init_package_root(tmp_path: Path) -> None:
    lib = tmp_path / "libraries" / "common"
    (lib / "sarj" / "vb" / "common").mkdir(parents=True)
    (lib / "pyproject.toml").write_text("[project]\nname = 'common'\nversion = '0.1.0'\n", encoding="utf-8")
    (lib / "__init__.py").write_text("", encoding="utf-8")
    (lib / "sarj" / "vb" / "common" / "ids.py").write_text(
        "from typing import NewType\nMfaToken = NewType('MfaToken', str)\n", encoding="utf-8"
    )
    (lib / "sarj" / "vb" / "common" / "models.py").write_text(
        "import pydantic\nclass _Frozen(pydantic.BaseModel):\n    pass\nclass BankError(_Frozen):\n    code: str\n",
        encoding="utf-8",
    )
    api = tmp_path / "apps" / "api"
    (api / "tests").mkdir(parents=True)
    (api / "pyproject.toml").write_text("[project]\nname = 'api'\nversion = '0.1.0'\n", encoding="utf-8")
    test_file = api / "tests" / "test_outcomes.py"
    test_file.write_text(
        dedent(
            """
            from typing import Final
            import pytest
            from sarj.vb.common.ids import MfaToken
            from sarj.vb.common.models import BankError

            EXPIRED_CODES: Final = [BankError(code="a"), BankError(code="b")]

            @pytest.mark.parametrize("expired", EXPIRED_CODES)
            def test_expired(expired: BankError) -> None:
                assert expired

            @pytest.mark.parametrize("held", [MfaToken("replacement"), None])
            def test_token(held: MfaToken | None) -> None:
                assert held is None or held
            """
        ),
        encoding="utf-8",
    )
    findings = analyze([OpaqueParametrizeCaseNeedsId.id], [tmp_path])
    assert [(f.path, f.line) for f in findings] == [(test_file, 9)]


def test_named_table_traps_newtype_namedtuple_and_dunder_name_stay_silent() -> None:
    source = """
from dataclasses import dataclass
from http import HTTPStatus
import re
from typing import NamedTuple, NewType
import pytest

RuleId = NewType("RuleId", str)
_RULES = (RuleId("first-rule"), RuleId("second-rule"))

class _Endpoint(NamedTuple):
    method: str
    path: str
    payload: dict[str, str] | None

_ENDPOINTS = [_Endpoint("GET", "/v1/a", None), _Endpoint("POST", "/v1/b", {"x": "1"})]

@dataclass(frozen=True, slots=True)
class _NamedCase:
    __name__: str

class _NamedError(Exception):
    def __init__(self, label: str) -> None:
        self.__name__ = label

_READABLE_CALLS = (str(42), re.compile(r"^beta$"), HTTPStatus(200), _NamedCase("gamma"), _NamedError("delta"))

@pytest.mark.parametrize("rule_id", _RULES)
def test_rules(rule_id: RuleId) -> None:
    assert rule_id

@pytest.mark.parametrize(("method", "path", "payload"), _ENDPOINTS)
def test_endpoints(method: str, path: str, payload: dict[str, str] | None) -> None:
    assert method and path and (payload is None or payload)

@pytest.mark.parametrize("item", _READABLE_CALLS)
def test_readable(item: object) -> None:
    assert item is not None
"""
    assert _check(source) == []


def test_multiple_unnamed_lambda_cases_are_flagged() -> None:
    source = """
import pytest

@pytest.mark.parametrize("build", [lambda: int("a"), lambda: int("b")])
def test_two_lambdas(build) -> None:
    assert build

@pytest.mark.parametrize("build", [pytest.param(lambda: 1), pytest.param(lambda: 2)])
def test_two_param_lambdas(build) -> None:
    assert build

@pytest.mark.parametrize("value", [lambda: 1, lambda: 2, {}])
def test_lambdas_and_opaque(value) -> None:
    assert value

@pytest.mark.parametrize(("build", "payload"), [(lambda: 1, {}), (lambda: 2, {})])
def test_multicolumn_lambda_opaque(build, payload) -> None:
    assert build and payload is not None
"""
    findings = _check(source)
    assert [(f.line, f.message.split(" ", 2)[:2]) for f in findings] == [
        (4, ["2", "cases"]),
        (8, ["2", "cases"]),
        (12, ["3", "cases"]),
        (16, ["2", "cases"]),
    ]


def test_single_or_named_lambda_cases_stay_silent() -> None:
    source = """
import pytest

def _helper() -> int:
    return 1

@pytest.mark.parametrize("build", [lambda: 1])
def test_single_lambda(build) -> None:
    assert build

@pytest.mark.parametrize("build", [lambda: 1, _helper])
def test_one_lambda_and_named_fn(build) -> None:
    assert build

@pytest.mark.parametrize("build", [pytest.param(lambda: 1, id="first"), lambda: 2])
def test_one_named_one_unnamed_lambda(build) -> None:
    assert build

@pytest.mark.parametrize(("label", "build"), [("a", lambda: 1), ("b", lambda: 2)])
def test_multicolumn_readable_label(label: str, build) -> None:
    assert label and build

@pytest.mark.parametrize("value", [lambda: 1, {}])
def test_one_lambda_with_dict_only_counts_dict(value) -> None:
    assert value is not None
"""
    [diagnostic] = _check(source)
    assert diagnostic.line == 23
    assert "1 case lacks" in diagnostic.message


def test_named_table_flags_two_or_more_unnamed_lambda_cases() -> None:
    source = """
from collections.abc import Callable
import pytest

_LIST_TRANSFORMS: list[Callable[[int], int]] = [lambda v: v + 1, lambda v: v * 2]
_TUPLE_TRANSFORMS = (lambda v: v + 1, lambda v: v * 2)
_PARAM_TRANSFORMS = [pytest.param(lambda v: v + 1), pytest.param(lambda v: v * 2)]
_SINGLE_LAMBDA = [lambda v: v + 1]
_NAMED_TRANSFORMS = [
    pytest.param(lambda v: v + 1, id="increment"),
    pytest.param(lambda v: v * 2, id="double"),
]

@pytest.mark.parametrize("transform", _LIST_TRANSFORMS)
def test_list_lambdas(transform: Callable[[int], int]) -> None:
    assert transform(2) > 0

@pytest.mark.parametrize("transform", _TUPLE_TRANSFORMS)
def test_tuple_lambdas(transform: Callable[[int], int]) -> None:
    assert transform(2) > 0

@pytest.mark.parametrize("transform", _PARAM_TRANSFORMS)
def test_param_lambdas(transform: Callable[[int], int]) -> None:
    assert transform(2) > 0

@pytest.mark.parametrize("transform", _SINGLE_LAMBDA)
def test_single_lambda(transform: Callable[[int], int]) -> None:
    assert transform(2) > 0

@pytest.mark.parametrize("transform", _NAMED_TRANSFORMS)
def test_named_lambdas(transform: Callable[[int], int]) -> None:
    assert transform(2) > 0

@pytest.mark.parametrize("transform", _TUPLE_TRANSFORMS, ids=["inc", "dbl"])
def test_decorator_ids_lambdas(transform: Callable[[int], int]) -> None:
    assert transform(2) > 0
"""
    findings = _check(source)
    assert [(f.line, "2 cases lack" in f.message) for f in findings] == [(14, True), (18, True), (22, True)]


def test_pytest_param_keyword_unpacking_is_exempt_while_other_keywords_still_flag() -> None:
    source = """
import pytest

_OPTS = {"id": "empty-payload"}

@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({}, **_OPTS),
        pytest.param({"status": "invalid"}, **{"id": "invalid-status"}),
    ],
)
def test_unpacked_kwargs_exempt(payload: dict[str, str]) -> None:
    assert isinstance(payload, dict)

@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({}, marks=pytest.mark.slow),
        pytest.param({"status": "invalid"}, id=None),
    ],
)
def test_non_id_keywords_still_flag(payload: dict[str, str]) -> None:
    assert isinstance(payload, dict)
"""
    [diagnostic] = _check(source)
    assert diagnostic.line == 16
    assert "2 cases lack" in diagnostic.message


def test_frozen_dataclass_setting_dunder_name_via_setattr_is_exempt(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'demo'\nversion = '0.1.0'\n", encoding="utf-8")
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "pkg" / "models.py").write_text(
        dedent(
            """
            from dataclasses import dataclass

            @dataclass(frozen=True)
            class NamedCase:
                label: str
                payload: dict[str, int]

                def __post_init__(self) -> None:
                    object.__setattr__(self, "__name__", self.label)

            @dataclass(frozen=True)
            class SetattrNamedCase:
                label: str

                def __post_init__(self) -> None:
                    setattr(self, "__name__", self.label)

            @dataclass(frozen=True)
            class UnnamedFrozenCase:
                label: str

                def __post_init__(self) -> None:
                    object.__setattr__(self, "normalized", self.label.lower())
            """
        ),
        encoding="utf-8",
    )
    test_file = tmp_path / "pkg" / "test_frozen.py"
    test_file.write_text(
        dedent(
            """
            import pytest
            from pkg.models import NamedCase, SetattrNamedCase, UnnamedFrozenCase

            _NAMED = (NamedCase("alpha", {"a": 1}), NamedCase("beta", {"b": 2}))
            _SETATTR_NAMED = (SetattrNamedCase("alpha"), SetattrNamedCase("beta"))
            _UNNAMED = (UnnamedFrozenCase("alpha"), UnnamedFrozenCase("beta"))

            @pytest.mark.parametrize("case", _NAMED)
            def test_named(case: NamedCase) -> None:
                assert case.payload

            @pytest.mark.parametrize("case", _SETATTR_NAMED)
            def test_setattr_named(case: SetattrNamedCase) -> None:
                assert case.label

            @pytest.mark.parametrize("case", _UNNAMED)
            def test_unnamed(case: UnnamedFrozenCase) -> None:
                assert case.label
            """
        ),
        encoding="utf-8",
    )
    findings = analyze([OpaqueParametrizeCaseNeedsId.id], [tmp_path])
    assert [(f.path, f.line) for f in findings] == [(test_file, 17)]


def test_named_table_constructor_with_kwargs_unpacking_is_exempt() -> None:
    source = """
from typing import ClassVar
from pydantic import BaseModel, ConfigDict
import pytest

class _ExtraCase(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="allow")
    value: int

_UNPACKED = (
    _ExtraCase(value=1, **{"__name__": "alpha"}),
    _ExtraCase(value=2, **{"__name__": "beta"}),
)
_PLAIN = (_ExtraCase(value=1), _ExtraCase(value=2))

@pytest.mark.parametrize("case", _UNPACKED)
def test_unpacked(case: _ExtraCase) -> None:
    assert case.value > 0

@pytest.mark.parametrize("case", _PLAIN)
def test_plain(case: _ExtraCase) -> None:
    assert case.value > 0
"""
    [diagnostic] = _check(source)
    assert diagnostic.line == 20
    assert "2 cases lack" in diagnostic.message


def test_scalar_subclass_and_newtype_alias_are_nameable_inline() -> None:
    source = """
from typing import NewType
import pytest

class RuleCode(str):
    pass

class Counter(int):
    pass

class OpaqueBox:
    def __init__(self, value: str) -> None:
        self.value = value

RuleId = NewType("RuleId", str)
AliasId = RuleId
AliasCode = RuleCode

@pytest.mark.parametrize(
    "value",
    [RuleCode("A001"), RuleCode("A002").lower(), Counter(1), AliasId("r1"), AliasCode("A003")],
)
def test_scalar_subclasses(value: object) -> None:
    assert value is not None

@pytest.mark.parametrize("box", [OpaqueBox("a"), OpaqueBox("b")])
def test_non_scalar_class_flags(box: OpaqueBox) -> None:
    assert box.value
"""
    [diagnostic] = _check(source)
    assert diagnostic.line == 26
    assert "2 cases lack" in diagnostic.message


def test_str_and_bytes_enum_member_transforms_are_nameable() -> None:
    source = """
from enum import Enum, IntEnum, StrEnum
from http import HTTPMethod
import pytest

class Status(StrEnum):
    ACTIVE = "active"
    PAUSED = "paused"

class LegacyStatus(str, Enum):
    READY = "ready"

class RawToken(bytes, Enum):
    ALPHA = b"alpha"

class PlainEnum(Enum):
    ONE = object()

class Code(IntEnum):
    OK = 1

@pytest.mark.parametrize(
    "token",
    [Status.ACTIVE.upper(), HTTPMethod.GET.lower(), LegacyStatus.READY.strip(), RawToken.ALPHA.decode()],
)
def test_str_enum_transforms(token: str) -> None:
    assert token

@pytest.mark.parametrize("bad", [PlainEnum.ONE.upper(), Code.OK.upper()])
def test_non_str_enum_transforms_stay_opaque(bad: object) -> None:
    assert bad is not None
"""
    [diagnostic] = _check(source)
    assert diagnostic.line == 29
    assert "2 cases lack" in diagnostic.message


def test_local_helper_literal_union_and_pattern_annotations() -> None:
    source = """
import re
from typing import Annotated, Any, Literal, Optional, Union
import pytest

def _mode(fast: bool) -> Literal["fast", "slow"]:
    return "fast" if fast else "slow"

def _optional_label(present: bool) -> str | None:
    return "present" if present else None

def _union_scalar(flag: bool) -> Union[int, str, None]:
    return 1 if flag else "one"

def _opt_typing(flag: bool) -> Optional[str]:
    return "x" if flag else None

def _pattern(raw: str) -> re.Pattern[str]:
    return re.compile(raw)

def _annotated(raw: str) -> Annotated[str, "tag"]:
    return raw

def _bad_union() -> str | dict[str, int]:
    return {}

def _bad_any() -> str | Any:
    return {}

def _bad_match() -> re.Match[str]:
    return re.match("a", "a")  # type: ignore[return-value]

@pytest.mark.parametrize(
    "value",
    [
        _mode(True),
        _mode(False).upper(),
        _optional_label(True),
        _union_scalar(True),
        _opt_typing(True),
        _pattern(r"^alpha$"),
        _annotated("ok").upper(),
    ],
)
def test_readable_helper_annotations(value: object) -> None:
    assert value is None or value is not None

@pytest.mark.parametrize(
    "value",
    [
        _bad_union(),
        _bad_any(),
        _bad_match(),
        _optional_label(True).upper(),
        _pattern(r"^alpha$").upper(),
    ],
)
def test_non_readable_or_non_str_receiver_helpers_flag(value: object) -> None:
    assert value is not None
"""
    [diagnostic] = _check(source)
    assert diagnostic.line == 48
    assert "5 cases lack" in diagnostic.message


def test_static_string_repetition_and_short_fstring_replace() -> None:
    source = """
import pytest

_PREFIX = "api"
_LONG = "a" * 100

@pytest.mark.parametrize("token", [("a" * 5).upper(), ("b" * 5).encode(), (5 * b"c").decode()])
def test_repeated_scalar_transforms(token: str | bytes) -> None:
    assert len(token) == 5

@pytest.mark.parametrize(
    "slug",
    [
        f"{_PREFIX}/alpha".replace("/", "-"),
        f"{_PREFIX}/beta".replace("/", "-"),
        ("a" * 5).replace("a", "b"),
    ],
)
def test_short_fstring_and_repeat_replace(slug: str) -> None:
    assert slug

@pytest.mark.parametrize(
    "bad",
    [
        ("a" * 1_000_000).upper(),
        ("a" * -1).upper(),
        f"{dynamic}/alpha".replace("/", "-"),
        f"{_PREFIX:>120}/alpha".replace("/", "-"),
        f"{_LONG}/alpha".replace("/", "-"),
        ("a" * 101).replace("a", "b"),
    ],
)
def test_unbounded_or_long_transforms_stay_opaque(bad: str) -> None:
    assert bad is not None
"""
    [diagnostic] = _check(source)
    assert diagnostic.line == 22
    assert "6 cases lack" in diagnostic.message


def test_inline_dunder_name_constructors_and_simple_namespace_are_exempt() -> None:
    source = """
from dataclasses import dataclass
import types
from typing import ClassVar
from pydantic import BaseModel, ConfigDict
import pytest

@dataclass(frozen=True)
class _FrozenNamedCase:
    label: str
    payload: dict[str, int]

    def __post_init__(self) -> None:
        object.__setattr__(self, "__name__", self.label)

class _PropNamedCase:
    def __init__(self, label: str, payload: dict[str, int]) -> None:
        self._label = label
        self.payload = payload

    @property
    def __name__(self) -> str:
        return self._label

class _ExtraCase(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="allow")
    value: int

class _PlainCase:
    def __init__(self, value: int) -> None:
        self.value = value

@pytest.mark.parametrize("case", [_FrozenNamedCase("a", {"x": 1}), _FrozenNamedCase("b", {"x": 2})])
def test_frozen_inline(case: _FrozenNamedCase) -> None:
    assert case.payload

@pytest.mark.parametrize("case", [_PropNamedCase("a", {"x": 1}), _PropNamedCase("b", {"x": 2})])
def test_prop_inline(case: _PropNamedCase) -> None:
    assert case.payload

@pytest.mark.parametrize("case", [_ExtraCase(value=1, **{"__name__": "a"}), _ExtraCase(value=2, **{"__name__": "b"})])
def test_extra_inline(case: _ExtraCase) -> None:
    assert case.value > 0

@pytest.mark.parametrize(
    "case",
    [types.SimpleNamespace(__name__="a", value=1), types.SimpleNamespace(__name__="b", value=2)],
)
def test_simple_namespace_named(case: types.SimpleNamespace) -> None:
    assert case.value > 0

@pytest.mark.parametrize(
    "case",
    [_PlainCase(1), types.SimpleNamespace(value=1), dict(__name__="a"), dict(**{"__name__": "b"})],
)
def test_unnamed_objects_and_dict_still_flag(case: object) -> None:
    assert case is not None
"""
    [diagnostic] = _check(source)
    assert diagnostic.line == 52
    assert "4 cases lack" in diagnostic.message


def test_pure_str_bytes_methods_fromhex_and_strenum_replace() -> None:
    source = """
from enum import StrEnum, auto
from http import HTTPMethod
import pytest

class Status(StrEnum):
    IN_PROGRESS = "in_progress"
    ON_HOLD = auto()
    TOO_LONG = "a" * 105

@pytest.mark.parametrize(
    "value",
    [
        "/".join(["api", "v1"]),
        "pre_alpha".removeprefix("pre_"),
        "beta.py".removesuffix(".py"),
        "7".zfill(3),
        "a".ljust(4, "-"),
        "a".rjust(4),
        "a".center(4),
        "a\\tb".expandtabs(),
        "a\\tb".expandtabs(4),
        b"\\xde\\xad".hex(),
        bytes.fromhex("6162"),
        bytes.fromhex("6364").decode(),
        Status.IN_PROGRESS.replace("_", "-"),
        Status.ON_HOLD.replace("_", "-"),
        HTTPMethod.GET.replace("G", "P"),
    ],
)
def test_pure_transforms_and_strenum_replace(value: str | bytes) -> None:
    assert value

@pytest.mark.parametrize(
    "bad",
    [
        "7".zfill(10**9),
        "a".ljust(10**9),
        Status.TOO_LONG.replace("a", "b"),
        Status.IN_PROGRESS.replace("_", dynamic_sep),
    ],
)
def test_unbounded_width_or_long_strenum_replace_flags(bad: str) -> None:
    assert bad
"""
    [diagnostic] = _check(source)
    assert diagnostic.line == 34
    assert "4 cases lack" in diagnostic.message


def test_nested_enum_aliased_enum_newtype_carriers_and_scalar_alias() -> None:
    source = """
from enum import Enum
from http import HTTPMethod
import re
from typing import NewType
import pytest

class Mode(Enum):
    FAST = 1
    SLOW = 2

ModeAlias = Mode
HttpVerb = NewType("HttpVerb", HTTPMethod)
CompiledPattern = NewType("CompiledPattern", re.Pattern[str])
ModeId = NewType("ModeId", Mode)
Text = str

class TestNestedEnum:
    class LocalMode(Enum):
        A = 1
        B = 2

    @pytest.mark.parametrize("mode", [LocalMode(1), LocalMode(2)])
    def test_nested(self, mode: LocalMode) -> None:
        assert mode.value > 0

@pytest.mark.parametrize(
    "item",
    [
        ModeAlias(1),
        HttpVerb(HTTPMethod.GET),
        HttpVerb(HTTPMethod.POST).lower(),
        CompiledPattern(re.compile(r"^a$")),
        ModeId(Mode.FAST),
        Text("alpha"),
        Text("beta").upper(),
    ],
)
def test_enum_and_scalar_aliases(item: object) -> None:
    assert item is not None
"""
    assert _check(source) == []


def test_type_annotations_plain_type_aliases_and_annotated_str_vars() -> None:
    source = """
import os
from typing import Annotated, Literal, Type
import pytest

ModeChoice = Literal["fast", "slow"]
CycleA = CycleB
CycleB = CycleA

_LIT_PREFIX: Literal["api", "web"] = os.environ.get("USE_API", "web")
_ANN_PREFIX: Annotated[str, "env-prefix"] = os.environ.get("ANN_PREFIX", "web")
_OPT_PREFIX: str | None = os.environ.get("OPT_PREFIX")

def _exc_type(kind: str) -> type[Exception]:
    return ValueError if kind == "value" else KeyError

def _legacy_exc_type(kind: str) -> Type[Exception]:
    return ValueError if kind == "value" else KeyError

def _pick_mode(flag: bool) -> ModeChoice:
    return "fast" if flag else "slow"

def _cycle() -> CycleA:
    return {}

@pytest.mark.parametrize(
    "value",
    [
        _exc_type("value"),
        _legacy_exc_type("key"),
        _pick_mode(True),
        _pick_mode(False).upper(),
        _LIT_PREFIX.upper(),
        _ANN_PREFIX.upper(),
    ],
)
def test_type_aliases_and_annotated_str(value: object) -> None:
    assert value

@pytest.mark.parametrize("bad", [_exc_type("value").upper(), _OPT_PREFIX.upper(), _cycle()])
def test_negative_controls_for_type_and_annotated_vars(bad: object) -> None:
    assert bad
"""
    [diagnostic] = _check(source)
    assert diagnostic.line == 40
    assert "3 cases lack" in diagnostic.message


def test_huge_int_literals_in_replace_and_fstring_do_not_crash() -> None:
    huge_limit = 10**30
    huge_hex = "0x" + "f" * 5000
    source = f"""
import pytest

@pytest.mark.parametrize(
    "token",
    [
        "a".replace("a", "b", {huge_limit}),
        "a".replace("a", "b", -{huge_limit}),
        "c",
    ],
)
def test_huge_replace_limit(token: str) -> None:
    assert token in {{"b", "c"}}

@pytest.mark.parametrize("token", [f"{{{huge_hex}}}".replace("9", "8")])
def test_huge_fstring_int_does_not_crash(token: str) -> None:
    assert token
"""
    [diagnostic] = _check(source)
    assert diagnostic.line == 15
    assert "1 case lacks" in diagnostic.message


def test_deep_concat_dag_evaluates_in_linear_time() -> None:
    lines = ["import pytest", "", '_S0 = ""']
    lines.extend(f"_S{i} = _S{i - 1} + _S{i - 1}" for i in range(1, 31))
    lines.extend(
        [
            "",
            '@pytest.mark.parametrize("token", [(_S30 + "a").upper(), (_S30 + "b").replace("b", "c")])',
            "def test_concat_dag(token: str) -> None:",
            '    assert token in {"A", "c"}',
        ]
    )
    source = "\n".join(lines) + "\n"
    started = time.perf_counter()
    diagnostics = _check(source)
    elapsed = time.perf_counter() - started
    assert diagnostics == []
    assert elapsed < 0.2, f"Expected linear-time DAG evaluation, took {elapsed:.3f}s"


def test_cyclic_strenum_member_and_cyclic_local_classes_do_not_recurse() -> None:
    source = """
from enum import StrEnum
import pytest

def _unused_cyclic_strenum() -> None:
    class Status(StrEnum):
        SELF_REF = Status.SELF_REF

    @pytest.mark.parametrize("token", [Status.SELF_REF.replace("a", "b"), "ok"])
    def test_inner(token: str) -> None:
        assert token

def _unused_cyclic_local_classes() -> None:
    class First(Second):
        pass

    class Second(First):
        pass

    @pytest.mark.parametrize("token", [First.LABEL.upper(), "ok"])
    def test_inner(token: str) -> None:
        assert token
"""
    findings = _check(source)
    assert [(f.line, "1 case lacks" in f.message) for f in findings] == [(9, True), (20, True)]


def test_strenum_member_concat_dag_evaluates_in_linear_time() -> None:
    lines = ["from enum import StrEnum", "import pytest", "", "class _DagEnum(StrEnum):", '    S0 = ""']
    lines.extend(f"    S{i} = _DagEnum.S{i - 1} + _DagEnum.S{i - 1}" for i in range(1, 26))
    lines.extend(
        [
            "",
            '@pytest.mark.parametrize("token", [(_DagEnum.S25 + "a").replace("a", "b"), "ok"])',
            "def test_strenum_dag(token: str) -> None:",
            "    assert token",
        ]
    )
    started = time.perf_counter()
    diagnostics = _check("\n".join(lines) + "\n")
    elapsed = time.perf_counter() - started
    assert diagnostics == []
    assert elapsed < 0.2, f"Expected linear-time StrEnum DAG evaluation, took {elapsed:.3f}s"


def test_update_wrapper_and_dunder_dict_name_assignment_are_nameable(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'demo'\nversion = '0.1.0'\n", encoding="utf-8")
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "cases.py").write_text(
        """
from dataclasses import dataclass

@dataclass(frozen=True)
class DictNamedCase:
    label: str

    def __post_init__(self) -> None:
        self.__dict__["__name__"] = self.label
""",
        encoding="utf-8",
    )
    test_file = package / "test_cases.py"
    test_file.write_text(
        """
from collections.abc import Callable
from dataclasses import dataclass
import functools
import pytest
from pkg.cases import DictNamedCase

@dataclass
class NamedTransform:
    fn: Callable[[int], int]

    def __post_init__(self) -> None:
        functools.update_wrapper(self, self.fn)

def add_one(x: int) -> int:
    return x + 1

def double(x: int) -> int:
    return x * 2

TRANSFORMS = (NamedTransform(add_one), NamedTransform(double))
CROSS_CASES = (DictNamedCase("one"), DictNamedCase("two"))

@pytest.mark.parametrize("transform", TRANSFORMS)
def test_transform(transform: NamedTransform) -> None:
    assert transform.fn(1) > 1

@pytest.mark.parametrize("case", CROSS_CASES)
def test_case(case: DictNamedCase) -> None:
    assert case.label
""",
        encoding="utf-8",
    )
    assert analyze([OpaqueParametrizeCaseNeedsId.id], [tmp_path]) == []


def test_chained_codec_join_strenum_newtype_and_fstring_int_replace() -> None:
    source = """
from enum import Enum, StrEnum
from typing import NewType
import pytest

RuleId = NewType("RuleId", str)

class Role(StrEnum):
    ADMIN = "super-admin"
    READ_ONLY = "read-only"

@pytest.mark.parametrize(
    ("label", "transform"),
    [
        ("inc-a".encode().replace(b"-", b"_"), lambda x: x + 1),
        ("dbl-b".encode().replace(b"-", b"_"), lambda x: x * 2),
    ],
)
def test_encoded_replace_with_lambdas(label: bytes, transform: object) -> None:
    assert label and transform

@pytest.mark.parametrize(
    "value",
    [
        b"hello-a".decode().replace("-", "_"),
        "-".join(["a", "b"]).replace("-", "_"),
        Role("super-admin").replace("-", "_"),
        bytes.fromhex("612d62").replace(b"-", b"_"),
        f"v{1}/a".replace("/", "-"),
        RuleId("a/b").replace("/", "-"),
    ],
)
def test_chained_short_replaces(value: str | bytes) -> None:
    assert value

class TestNestedStrEnum:
    class MyStr(str):
        pass

    class NestedRole(MyStr, Enum):
        ADMIN = "admin"
        GUEST = "guest"

    @pytest.mark.parametrize("role", [NestedRole.ADMIN.upper(), NestedRole.GUEST.upper()])
    def test_nested_role(self, role: str) -> None:
        assert role
"""
    assert _check(source) == []


def test_invalid_codec_null_char_and_oversized_join_do_not_crash() -> None:
    source = (
        "import pytest\n"
        '@pytest.mark.parametrize("x", ["abc".encode("ascii\\x00").replace(b"a", b"b"), '
        '"-".join(["a"] * 200).replace("-", "_")])\n'
        "def test_edge(x: object) -> None:\n"
        "    assert x is not None\n"
    )
    [diagnostic] = _check(source)
    assert diagnostic.line == 2
    assert "2 cases lack" in diagnostic.message
