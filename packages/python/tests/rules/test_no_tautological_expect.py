from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_tautological_expect import NoTautologicalExpect


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic, RuleExample


_PUBLIC_EXAMPLES = NoTautologicalExpect.public_examples()


def _check(source: str, name: str = "tests/test_thing.py") -> list[Diagnostic]:
    return NoTautologicalExpect().check(Path(name), source)


@pytest.mark.parametrize(
    "example",
    tuple(_PUBLIC_EXAMPLES.values()),
    ids=tuple(_PUBLIC_EXAMPLES),
)
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:

    findings = NoTautologicalExpect().check(Path(example.focus_path), example.focus_source)

    assert len(findings) == example.expected_count


def _count(source: str) -> int:
    return len(_check(source))


# Positive: the assertion's outcome is decided by its own literals.


def test_flags_bare_assert_true():
    diags = _check("def test_placeholder():\n    assert True\n")
    assert len(diags) == 1
    assert diags[0].code == "SARJ057"
    assert diags[0].line == 2
    assert diags[0].severity is Severity.ERROR


def test_selector_names_the_python_construct_and_preserves_compatibility():
    assert NoTautologicalExpect.id == "no-statically-truthy-assertion"
    assert NoTautologicalExpect.documentation is not None
    assert NoTautologicalExpect.documentation.aliases == ("no-tautological-expect",)


@pytest.mark.parametrize("literal", ["True", "1", "-1", "0.5", "..."])
def test_flags_truthy_constants(literal: str):
    assert _count(f"def test_x():\n    assert {literal}\n") == 1, literal


def test_flags_set_display_wrapping_a_real_condition():
    src = (
        "def test_via_device_missing(caplog):\n"
        "    assert {\n"
        '        "calls `device_registry.async_get_or_create` "\n'
        '        "referencing a non existing `via_device` " in caplog.text\n'
        "    }\n"
    )
    diags = _check(src)
    assert len(diags) == 1
    assert "set display" in diags[0].message


def test_flags_list_display_that_lost_its_comparison():
    src = 'def test_read_remote_logs_not_found(ti):\n    assert [f"No logs found on hdfs for ti={ti}"]\n'
    diags = _check(src)
    assert len(diags) == 1
    assert "list display" in diags[0].message


@pytest.mark.parametrize(
    ("display", "kind"),
    [("[1]", "list"), ("{1}", "set"), ("{'a': 1}", "dict")],
)
def test_flags_every_non_empty_container_display(display: str, kind: str):
    diags = _check(f"def test_x():\n    assert {display}\n")
    assert len(diags) == 1, display
    assert kind in diags[0].message, display


def test_flags_container_holding_a_runtime_value():
    assert _count("def test_x(x):\n    assert [x]\n") == 1


@pytest.mark.parametrize(
    ("expression", "reason"),
    [
        pytest.param("(row.valid for row in rows)", "generator expression", id="generator"),
        pytest.param("(row.valid async for row in rows)", "generator expression", id="async-generator"),
        pytest.param("(lambda: check(rows))", "lambda expression", id="lambda"),
        pytest.param("(lambda value=build(): check(value))", "lambda expression", id="evaluated-default"),
    ],
)
def test_flags_deferred_conditions_without_execution(expression: str, reason: str) -> None:
    findings = _check(f"async def test_values(rows):\n    assert {expression}\n")

    assert [(finding.code, finding.line) for finding in findings] == [("SARJ057", 2)]
    assert reason in findings[0].message
    assert "if evaluation succeeds" in findings[0].message


@pytest.mark.parametrize(
    "expression",
    [
        pytest.param("all(row.valid for row in rows)", id="all-consumes-generator"),
        pytest.param("any(row.valid for row in rows)", id="any-consumes-generator"),
        pytest.param("list(row.valid for row in rows)", id="materialized-generator"),
        pytest.param("[row.valid for row in rows]", id="list-comprehension-can-be-empty"),
        pytest.param("{row.valid for row in rows}", id="set-comprehension-can-be-empty"),
        pytest.param("{row.id: row.valid for row in rows}", id="dict-comprehension-can-be-empty"),
        pytest.param("(lambda: check(rows))()", id="called-lambda"),
        pytest.param("callable(check)", id="runtime-callability-contract"),
        pytest.param("iterator", id="runtime-iterator-can-define-bool"),
    ],
)
def test_preserves_evaluated_conditions_and_runtime_truthiness(expression: str) -> None:
    assert _check(f"def test_values(rows, check, iterator):\n    assert {expression}\n") == []


def test_flags_value_that_slid_into_the_message_slot():
    src = 'def test_hue(cover_result_json):\n    assert True, cover_result_json[0]["success"]["on"]\n'
    diags = _check(src)
    assert len(diags) == 1
    assert "message is never displayed" in diags[0].message
    assert diags[0].severity is Severity.ERROR


@pytest.mark.parametrize("expr", ["1 == 1", '"a" == "a"', "None is None", "(1, 2) == (1, 2)", "-1 == -1"])
def test_leaves_literal_comparisons_to_ruff(expr: str):
    assert _count(f"def test_x():\n    assert {expr}\n") == 0, expr


def test_leaves_other_unittest_assertions_to_ruff():
    src = (
        "class TestThing(TestCase):\n"
        "    def test_x(self):\n"
        "        self.assertFalse(False)\n"
        "        self.assertEqual(1, 1)\n"
        '        self.assertIs("a", "a")\n'
    )
    assert _count(src) == 0


def test_leaves_unittest_falsy_and_literal_equality_variants_to_ruff():
    src = (
        "class TestThing(TestCase):\n"
        "    def test_x(self):\n"
        "        self.assertFalse(0)\n"
        "        self.assertFalse([])\n"
        "        self.assertEquals(-1, -1)\n"
    )
    assert _count(src) == 0


def test_flags_each_assertion_separately_and_sorts_by_position():
    src = "def test_x():\n    assert True\n    assert [1]\n    assert 2 == 2\n"
    diags = _check(src)
    assert [d.line for d in diags] == [2, 3]


def test_fires_outside_test_files_too():
    assert len(_check("def guard():\n    assert True\n", "src/app/service.py")) == 1


# SARJ057 owns literal-only tautologies; SARJ064 owns cross-statement construction.


@pytest.mark.parametrize(
    "condition",
    ["True", "1", "1.5", "...", "[1]", "[compute()]", "{1, 2}", "{'a': 1}"],
)
def test_flags_every_constant_condition_sarj064_ceded(condition: str):
    assert _count(f"def test_thing():\n    assert {condition}\n") == 1, condition


def test_flags_a_constant_condition_carrying_a_message():
    diags = _check('def test_thing():\n    assert True, "we got here"\n')
    assert len(diags) == 1
    assert "message is never displayed" in diags[0].message


@pytest.mark.parametrize("condition", ["not False", "not 0", "not ''", "not None", "not 0.0", "not b''"])
def test_flags_not_applied_to_a_falsy_constant(condition: str):
    diags = _check(f"def test_thing():\n    assert {condition}\n")
    assert len(diags) == 1, condition
    assert "constant truthy value" in diags[0].message, condition


@pytest.mark.parametrize("condition", ["not x", "not x.errors", "not f(x)", "not []", "not [*items]"])
def test_ignores_not_applied_to_a_runtime_value(condition: str):
    assert _count(f"def test_thing(x, items):\n    assert {condition}\n") == 0, condition


@pytest.mark.parametrize("condition", ["not True", "not 1", "not 'x'"])
def test_ignores_not_applied_to_a_truthy_constant(condition: str):
    assert _count(f"def test_thing():\n    assert {condition}\n") == 0, condition


@pytest.mark.parametrize("condition", ["False", "None", "0", "''", "[]", "{}", "()"])
def test_ignores_falsy_constant_conditions_sarj064_also_ignored(condition: str):
    assert _count(f"def test_thing():\n    assert {condition}\n") == 0, condition


def test_sole_except_body_does_not_hide_a_statically_truthy_assertion():
    src = (
        "def test_connect_failure(hass):\n"
        "    try:\n"
        "        connect()\n"
        "    except HomeAssistantError:\n"
        "        assert not False\n"
    )
    assert _count(src) == 1


def test_benchmark_fixture_does_not_hide_a_statically_truthy_assertion():
    src = "def test_speed(benchmark):\n    assert not False\n    benchmark(go)\n"
    assert _count(src) == 1


def test_benchmark_marker_does_not_hide_a_statically_truthy_assertion():
    src = "@pytest.mark.benchmark\ndef test_speed():\n    assert not False\n"
    assert _count(src) == 1


def test_the_moved_not_shape_obeys_the_failing_match_arm_carve_out():
    src = (
        "def test_wrong_password():\n"
        "    match go():\n"
        "        case Err():\n"
        "            assert not False\n"
        "        case _:\n"
        "            raise AssertionError\n"
    )
    assert _count(src) == 0


def test_the_construction_shapes_stay_sarj064s():
    echo = 'def test_thing():\n    u = User(name="bo")\n    assert u.name == "bo"\n'
    isinstance_check = "def test_thing():\n    u = User()\n    assert isinstance(u, User)\n"
    assert _count(echo) == 0
    assert _count(isinstance_check) == 0


# Negative: self-comparison of a real value.


@pytest.mark.parametrize("expr", ["i == i", "x is x", "obj == obj", "self.value is self.value"])
def test_ignores_identifier_self_comparison(expr: str):
    assert _count(f"def test_x(i, x, obj, self):\n    assert {expr}\n") == 0, expr


@pytest.mark.parametrize("expr", ["hash(o) == hash(o)", "f(1) == f(1)", "parse('a') is parse('a')"])
def test_ignores_call_self_comparison(expr: str):
    assert _count(f"def test_x(o):\n    assert {expr}\n") == 0, expr


def test_ignores_mixed_literal_and_identifier_comparison():
    assert _count("def test_x(result):\n    assert result == 1\n") == 0
    assert _count("def test_x(result):\n    assert 1 == result\n") == 0


@pytest.mark.parametrize("expr", ["1 == 1 == 1", "1 != 1", "1 is not 1", "1 <= 1", "1 >= 1"])
def test_ignores_chained_and_non_sameness_literal_comparisons(expr: str):
    assert _count(f"def test_x():\n    assert {expr}\n") == 0, expr


@pytest.mark.parametrize("expr", ["[value] == [value]", "{'key': value} == {'key': value}"])
def test_ignores_identical_containers_that_contain_runtime_values(expr: str):
    assert _count(f"def test_x(value):\n    assert {expr}\n") == 0, expr


def test_flags_unittest_self_comparison_of_a_name():
    src = "class TestThing(TestCase):\n    def test_x(self, i):\n        self.assertEqual(i, i)\n"
    diags = _check(src)
    assert [(d.code, d.line) for d in diags] == [("SARJ057", 3)]
    assert "`i` is compared with itself" in diags[0].message


# Negative: the carve-outs.


def test_flags_assert_true_as_sole_except_body():
    src = (
        "def test_connect_failure(hass, entry):\n"
        "    try:\n"
        "        assert await hass.config_entries.async_setup(entry.entry_id)\n"
        "    except HomeAssistantError:\n"
        "        assert True\n"
        '    assert "Failed to connect" in caplog.text\n'
    )
    assert _count(src) == 1


def test_flags_assert_true_that_is_not_the_whole_except_body():
    src = "def test_x():\n    try:\n        f()\n    except ValueError:\n        assert True\n        cleanup()\n"
    assert _count(src) == 1


def test_flags_statically_truthy_assertion_in_benchmark_callable():
    src = (
        "def test_core_validation_error(benchmark):\n"
        "    def validate_with_expected_error():\n"
        "        try:\n"
        "            v.validate_python(2)\n"
        "            assert False\n"
        "        except CoreValidationError:\n"
        "            assert True\n"
        "\n"
        "    benchmark(validate_with_expected_error)\n"
    )
    assert _count(src) == 1


def test_flags_statically_truthy_assertion_in_benchmark_marker_body():
    src = "@pytest.mark.benchmark\ndef test_speed():\n    assert True\n"
    assert _count(src) == 1


def test_flags_statically_truthy_assertion_in_benchmark_marker_with_arguments():
    src = '@pytest.mark.benchmark(group="parse")\ndef test_speed():\n    assert [1]\n'
    assert _count(src) == 1


def test_does_not_treat_an_unrelated_mark_as_a_benchmark():
    src = "@pytest.mark.asyncio\ndef test_speed():\n    assert True\n"
    assert _count(src) == 1


def test_does_not_treat_a_declared_but_unused_benchmark_param_as_a_benchmark():
    src = "def test_speed(benchmark):\n    assert True\n"
    assert _count(src) == 1


# Negative: assertions whose truth the code decides.


def test_ignores_assert_false():
    assert _count('def test_x():\n    assert False, "unreachable"\n') == 0


@pytest.mark.parametrize("display", ["[]", "()", "{}"])
def test_ignores_empty_container(display: str):
    assert _count(f"def test_x():\n    assert {display}\n") == 0, display


def test_ignores_splatted_container():
    assert _count("def test_x(items):\n    assert [*items]\n") == 0
    assert _count("def test_x(extra):\n    assert {**extra}\n") == 0


@pytest.mark.parametrize(
    "display",
    ["[*items, expected]", "{*items, expected}", '{**extra, "status": expected}'],
)
def test_flags_display_that_is_definitely_nonempty_despite_unpacking(display: str):
    assert _count(f"def test_x(items, extra, expected):\n    assert {display}\n") == 1


def test_leaves_nonempty_tuple_to_ruff():
    assert _count("def test_x(value):\n    assert (*value, 1)\n") == 0


def test_ignores_fstring():
    assert _count('def test_x(value):\n    assert f"{value}"\n') == 0


@pytest.mark.parametrize("literal", ['"text"', "b'bytes'"])
def test_leaves_string_literals_to_ruff(literal: str):
    assert _count(f"def test_x():\n    assert {literal}\n") == 0


def test_ignores_ordinary_assertions():
    src = (
        "def test_x(client, payload):\n"
        "    response = client.post(payload)\n"
        "    assert response.status == 200\n"
        '    assert response.json() == {"ok": True}\n'
        "    assert not response.errors\n"
        '    assert "id" in response.json()\n'
    )
    assert _count(src) == 0


def test_ignores_non_assertion_literals():
    src = 'def build():\n    values = [1]\n    check(True)\n    return {"a": 1}\n'
    assert _count(src) == 0


def test_leaves_unittest_equality_carrying_only_a_msg_keyword_to_ruff():
    src = "class T(TestCase):\n    def test_x(self):\n        self.assertEqual(1, 1, msg='x')\n"
    assert _count(src) == 0


def test_ignores_a_look_alike_method_taking_other_keywords():
    src = "class T(TestCase):\n    def test_x(self):\n        self.assertEqual(1, 1, places=3)\n"
    assert _count(src) == 0


def test_ignores_custom_and_free_assertion_apis():
    src = (
        "def test_x(recorder):\n    recorder.assertEqual(1, 1)\n    assertEqual(1, 1)\n    recorder.assertTrue(True)\n"
    )
    assert _count(src) == 0


def test_ignores_invalid_unittest_arity():
    src = "class T:\n    def test_x(self):\n        self.assertEqual(1, 1, 'message', 'extra')\n"
    assert _count(src) == 0


@pytest.mark.parametrize("expr", ["[] is []", "(1,) is (1,)", "1000 is 1000"])
def test_leaves_literal_identity_to_ruff(expr: str):
    assert _count(f"def test_x():\n    assert {expr}\n") == 0


def test_excludes_generated_python():
    source = "# Generated by schema compiler. DO NOT EDIT.\ndef test_x():\n    assert True\n"
    assert _check(source, "generated/test_models.py") == []


def test_ignores_syntax_error():
    assert _count("def broken(:\n") == 0


def test_ignores_empty_source():
    assert _count("") == 0


# `match` arms.


def test_ignores_assert_true_marking_a_match_arm_beside_a_raising_arm():
    src = (
        "def test_wrong_password(tmpdir):\n"
        "    match PROCESSOR.process(source_file=protected, password='not right'):\n"
        "        case PDFProcessError(error=DecryptionError.INCORRECT_PASSWORD):\n"
        "            assert True\n"
        "        case _:\n"
        "            raise AssertionError\n"
    )
    assert _count(src) == 0


def test_ignores_a_match_arm_marker_beside_a_pytest_fail_arm():
    src = (
        "def test_x():\n"
        "    match go():\n"
        "        case Err():\n"
        "            assert True\n"
        "        case _:\n"
        "            pytest.fail('wrong shape')\n"
    )
    assert _count(src) == 0


def test_ignores_a_match_arm_marker_beside_an_assert_false_arm():
    src = (
        "def test_x():\n"
        "    match go():\n"
        "        case Err():\n"
        "            assert True\n"
        "        case _:\n"
        "            assert False\n"
    )
    assert _count(src) == 0


def test_flags_a_match_arm_marker_when_no_arm_can_fail():
    src = (
        "def test_x():\n"
        "    match go():\n"
        "        case Err():\n"
        "            assert True\n"
        "        case _:\n"
        "            pass\n"
    )
    assert _count(src) == 1


def test_flags_a_container_condition_even_as_the_sole_success_arm_statement():
    src = (
        "def test_x():\n"
        "    match go():\n"
        "        case Ok(value):\n"
        "            assert [value > 0]\n"
        "        case _:\n"
        "            raise AssertionError\n"
    )
    assert _count(src) == 1


def test_flags_a_constant_assert_outside_the_match_that_has_a_failing_arm():
    src = (
        "def test_x():\n"
        "    match go():\n"
        "        case Err():\n"
        "            assert True\n"
        "        case _:\n"
        "            raise AssertionError\n"
        "    assert True\n"
    )
    assert _count(src) == 1


@pytest.mark.parametrize(
    ("body", "lines"),
    [
        pytest.param("ready = True\nassert ready", [3], id="bound-boolean"),
        pytest.param("checks = (row.valid for row in rows)\nassert checks", [3], id="bound-generator"),
        pytest.param("checks = (row.valid async for row in rows)\nassert checks", [3], id="bound-async-generator"),
        pytest.param("checks = (row.valid for row in rows)\ncopy = checks\nassert copy", [4], id="generator-alias"),
        pytest.param("check = lambda: validate(rows)\nassert check", [3], id="bound-lambda"),
        pytest.param("check = lambda: validate(rows)\ncopy = check\nassert copy", [4], id="lambda-alias"),
        pytest.param(
            "check = lambda: validate(rows)\nassert check, check()\nassert check",
            [3, 4],
            id="deferred-message-not-called",
        ),
        pytest.param(
            "ready = True\ncheck = lambda value=(ready := False): value\nassert ready\nassert check",
            [],
            id="lambda-default-clears-setup",
        ),
        pytest.param(
            "ready = True\nchecks = (row for row in (ready := rows))\nassert ready\nassert checks",
            [],
            id="generator-iterable-clears-setup",
        ),
        pytest.param(
            "ready = True\ncheck = lambda value=(ready := False): value\nassert check",
            [4],
            id="created-object-still-truthy",
        ),
        pytest.param("checks = (row.valid for row in rows)\nassert all(checks)\nassert checks", [], id="consumed"),
        pytest.param("check = lambda: validate(rows)\nassert check()", [], id="invoked"),
        pytest.param("checks = (row.valid for row in rows)\nchecks = build(rows)\nassert checks", [], id="rebound"),
        pytest.param(
            "checks = (row.valid for row in rows)\ncopy = checks\nassert copy == checks",
            [],
            id="deferred-equality-contract",
        ),
        pytest.param("check = lambda: validate(rows)\nassert check is not None", [], id="deferred-identity-contract"),
        pytest.param("checks = (row.valid for row in rows)\nassert checks != True", [], id="opaque-marker-not-scalar"),
        pytest.param("count = 7\nassert (row for row in [count])", [3], id="direct-generator-no-duplicate"),
        pytest.param("count = 7\nassert count == 7", [3], id="bound-equality"),
        pytest.param("original = 'ok'\ncopy = original\nassert copy == 'ok'", [4], id="scalar-alias"),
        pytest.param("missing = None\nassert missing is None", [3], id="none-identity"),
        pytest.param("count = 1\nassert count is not None", [3], id="known-scalar-not-none"),
        pytest.param("count = 1\nassert count is not True", [3], id="integer-is-not-boolean"),
        pytest.param("count = 1\nassert count is True", [], id="failing-integer-boolean-identity"),
        pytest.param("count = 1000\nassert count is 1000", [], id="scalar-allocation-identity-excluded"),
        pytest.param("ready = False\nassert not ready", [3], id="negated-scalar"),
        pytest.param("count = -2\nassert count != 0", [3], id="negative-number"),
        pytest.param("count = 7\nassert count > 3", [3], id="ordered-count"),
        pytest.param("count = 7\nassert 3 < count <= 7", [3], id="chained-count"),
        pytest.param("ready = True\nassert ready >= 1.0", [3], id="native-boolean-numeric-order"),
        pytest.param(
            "count = 9007199254740993\nassert count > 9007199254740992.0", [3], id="precise-large-int-float-order"
        ),
        pytest.param("limit = 1e309\nassert limit >= 1e309", [3], id="literal-infinity-order"),
        pytest.param("first = 'a'\nassert first < 'b'", [3], id="string-order"),
        pytest.param("first = b'a'\nassert first <= b'b'", [3], id="bytes-order"),
        pytest.param("ready = True\ncount = 2\nassert ready and count == 2", [4], id="combined-scalars"),
        pytest.param("ready = False\ncount = 2\nassert ready or count == 2", [4], id="disjoined-scalars"),
        pytest.param("missing = None\nassert not (missing is not None)", [3], id="negated-comparison"),
        pytest.param("status = 'ok'\nassert status\nassert status == 'ok'", [3, 4], id="repeated-scalar-checks"),
        pytest.param("ready = True\nassert ready, mutate()\nassert ready", [3, 4], id="true-message-not-evaluated"),
        pytest.param("ready = True\nassert True\nassert ready", [3, 4], id="true-literal-preserves-setup"),
        pytest.param("count = 7\nassert count < 3", [], id="failing-order"),
        pytest.param("count = 1\nassert 0 < count < 1", [], id="failing-chain"),
        pytest.param("count = 1\nassert count < '2'", [], id="incompatible-order"),
        pytest.param("count = None\nassert count < 3", [], id="none-not-orderable"),
        pytest.param("ready = True\nassert ready and read()", [], id="runtime-boolean-member"),
        pytest.param("ready = True\nassert ready or read()", [], id="unknown-short-circuit-excluded"),
        pytest.param("name = ''\ncount = 0\nassert name or count", [], id="failing-boolean-composition"),
        pytest.param("ready = True\nassert (ready := False) or ready", [], id="condition-writes-scalar"),
        pytest.param("value = float('nan')\nassert value >= 0", [], id="runtime-nan-excluded"),
        pytest.param("ready = True\nassert check()\nassert ready", [], id="runtime-assert-clears-setup"),
        pytest.param("value = 1\nassert repr(value) == '1'", [], id="representation-contract"),
        pytest.param("ready = read()\nassert ready", [], id="produced-value"),
        pytest.param("ready = True\nready = read()\nassert ready", [], id="reassigned"),
        pytest.param("ready = True\nrun()\nassert ready", [], id="unknown-call"),
        pytest.param("ready = True\nif condition:\n    ready = False\nassert ready", [], id="branch"),
        pytest.param("values = [1]\nassert values == [1]", [], id="mutable-input"),
        pytest.param("ready = False\nassert ready", [], id="deliberate-failure"),
        pytest.param("count = 1\nassert count == 2", [], id="failing-comparison"),
        pytest.param("global ready\nready = True\nassert ready", [], id="global-state"),
        pytest.param(
            "ready = True\ndef mutate():\n    nonlocal ready\n    ready = False\nmutate()\nassert ready",
            [],
            id="closure-write",
        ),
        pytest.param("assert 1 == 1", [], id="ruff-owned-comparison"),
    ],
)
def test_tracks_only_proven_local_setup_assertions(body: str, lines: list[int]) -> None:
    source = "def test_result():\n" + "\n".join("    " + line for line in body.splitlines()) + "\n"
    findings = _check(source)
    assert [finding.line for finding in findings] == lines
    assert all(finding.code == "SARJ057" for finding in findings)


@pytest.mark.parametrize("name", ["src/service.py", "tests/conftest.py"])
def test_local_scalar_tracking_is_test_only(name: str) -> None:
    assert _check("def test_result():\n    ready = True\n    assert ready\n", name) == []


@pytest.mark.parametrize(
    "else_stmt",
    [
        pytest.param("assert False", id="assert-false"),
        pytest.param('pytest.fail("expected error")', id="pytest-fail"),
        pytest.param('self.fail("expected error")', id="unittest-fail"),
        pytest.param("raise AssertionError('expected error')", id="raise"),
    ],
)
def test_ignores_sole_assert_true_in_except_when_else_always_fails(else_stmt: str) -> None:
    src = (
        "def test_expected_error():\n"
        "    try:\n"
        "        do_work()\n"
        "    except ValueError:\n"
        "        assert True\n"
        "    else:\n"
        f"        {else_stmt}\n"
    )
    assert _count(src) == 0


def test_ignores_sole_assert_true_in_except_star_when_else_always_fails() -> None:
    src = (
        "def test_expected_error_group():\n"
        "    try:\n"
        "        do_work()\n"
        "    except* ValueError:\n"
        "        assert True\n"
        "    else:\n"
        "        assert False\n"
    )
    assert _count(src) == 0


def test_ignores_sole_assert_true_in_else_when_all_handlers_always_fail() -> None:
    src = (
        "def test_no_error():\n"
        "    try:\n"
        "        do_work()\n"
        "    except ValueError:\n"
        "        assert False\n"
        "    except KeyError:\n"
        '        pytest.fail("unexpected key error")\n'
        "    else:\n"
        "        assert True\n"
    )
    assert _count(src) == 0


def test_ignores_sole_unittest_assert_true_marker_in_except_when_else_always_fails() -> None:
    src = (
        "class TestExpected(TestCase):\n"
        "    def test_raises(self):\n"
        "        try:\n"
        "            do_work()\n"
        "        except ValueError:\n"
        "            self.assertTrue(True)\n"
        "        else:\n"
        '            self.fail("should raise")\n'
    )
    assert _count(src) == 0


@pytest.mark.parametrize(
    "finally_body",
    [
        pytest.param("cleanup()", id="cleanup-call"),
        pytest.param("for item in items:\n            break", id="inner-loop-break"),
        pytest.param("def helper():\n            return 1", id="nested-function-return"),
    ],
)
def test_ignores_try_except_else_marker_with_non_jumping_finally(finally_body: str) -> None:
    src = (
        "def test_expected_error(items):\n"
        "    try:\n"
        "        do_work()\n"
        "    except ValueError:\n"
        "        assert True\n"
        "    else:\n"
        "        assert False\n"
        "    finally:\n"
        f"        {finally_body}\n"
    )
    assert _count(src) == 0


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "def test_finally_return():\n"
            "    try:\n"
            "        do_work()\n"
            "    except ValueError:\n"
            "        assert True\n"
            "    else:\n"
            "        assert False\n"
            "    finally:\n"
            "        return\n",
            id="finally-return-swallows-else-failure",
        ),
        pytest.param(
            "def test_finally_break(items):\n"
            "    for _ in items:\n"
            "        try:\n"
            "            do_work()\n"
            "        except ValueError:\n"
            "            assert True\n"
            "        else:\n"
            "            assert False\n"
            "        finally:\n"
            "            break\n",
            id="finally-break-swallows-else-failure",
        ),
        pytest.param(
            "def test_finally_continue(items):\n"
            "    for _ in items:\n"
            "        try:\n"
            "            do_work()\n"
            "        except ValueError:\n"
            "            assert True\n"
            "        else:\n"
            "            assert False\n"
            "        finally:\n"
            "            continue\n",
            id="finally-continue-swallows-else-failure",
        ),
        pytest.param(
            "def test_missing_else():\n    try:\n        do_work()\n    except ValueError:\n        assert True\n",
            id="missing-else",
        ),
        pytest.param(
            "def test_succeeding_else():\n"
            "    try:\n"
            "        do_work()\n"
            "    except ValueError:\n"
            "        assert True\n"
            "    else:\n"
            "        pass\n",
            id="else-can-succeed",
        ),
        pytest.param(
            "def test_extra_stmt_in_except():\n"
            "    try:\n"
            "        do_work()\n"
            "    except ValueError:\n"
            "        assert True\n"
            "        cleanup()\n"
            "    else:\n"
            "        assert False\n",
            id="handler-has-other-statements",
        ),
        pytest.param(
            "def test_container_in_except():\n"
            "    try:\n"
            "        do_work()\n"
            "    except ValueError:\n"
            "        assert [1]\n"
            "    else:\n"
            "        assert False\n",
            id="container-display-not-exempt",
        ),
        pytest.param(
            "def test_one_handler_can_succeed():\n"
            "    try:\n"
            "        do_work()\n"
            "    except ValueError:\n"
            "        assert False\n"
            "    except KeyError:\n"
            "        pass\n"
            "    else:\n"
            "        assert True\n",
            id="not-all-handlers-fail",
        ),
        pytest.param(
            "def test_assert_true_with_message_in_except(res):\n"
            "    try:\n"
            "        do_work()\n"
            "    except ValueError:\n"
            "        assert True, res == 42\n"
            "    else:\n"
            "        assert False\n",
            id="assert-true-with-message-in-except",
        ),
        pytest.param(
            "def test_assert_true_with_message_in_else(res):\n"
            "    try:\n"
            "        do_work()\n"
            "    except ValueError:\n"
            "        assert False\n"
            "    else:\n"
            "        assert True, res == 42\n",
            id="assert-true-with-message-in-else",
        ),
        pytest.param(
            "def test_try_body_return_skips_else():\n"
            "    try:\n"
            "        do_work()\n"
            "        return\n"
            "    except ValueError:\n"
            "        assert True\n"
            "    else:\n"
            "        assert False\n",
            id="try-body-return-skips-else",
        ),
        pytest.param(
            "def test_assert_true_outside_try():\n"
            "    try:\n"
            "        do_work()\n"
            "    except ValueError:\n"
            "        assert True\n"
            "    else:\n"
            "        assert False\n"
            "    assert True\n",
            id="assert-outside-try-still-flagged",
        ),
    ],
)
def test_flags_non_exempt_try_except_else_assert_true(source: str) -> None:
    assert _count(source) == 1


@pytest.mark.parametrize(
    ("call", "expected_fragment"),
    [
        pytest.param("self.assertTrue(True)", "`True` is a constant truthy value", id="true-literal"),
        pytest.param("self.assertTrue(1)", "`1` is a constant truthy value", id="int-literal"),
        pytest.param("self.assertTrue([value])", "list display", id="nonempty-list"),
        pytest.param(
            'self.assertTrue(("title", "a", "b"), data["changed"])',
            "tuple display",
            id="nonempty-tuple-with-second-arg",
        ),
        pytest.param("self.assertTrue((*items, 1))", "tuple display", id="nonempty-tuple-with-star"),
        pytest.param("self.assertTrue((x for x in items))", "generator expression", id="generator-arg"),
        pytest.param("self.assertTrue(lambda: check())", "lambda expression", id="lambda-arg"),
        pytest.param(
            'self.assertTrue(True, "always passes")', "`True` is a constant truthy value", id="truthy-with-str-msg"
        ),
        pytest.param(
            'self.assertTrue(True, msg="always passes")', "`True` is a constant truthy value", id="truthy-with-msg-kw"
        ),
        pytest.param("self.assertTrue(True, 200)", "`True` is a constant truthy value", id="both-a-and-b-single-diag"),
        pytest.param("self.assertTrue(response.status_code, 200)", "failure-message slot", id="int-second-arg"),
        pytest.param("self.assertTrue(len(price_rules), 1)", "failure-message slot", id="len-int-second-arg"),
        pytest.param("self.assertTrue(detail.min_qty, 4)", "failure-message slot", id="attr-int-second-arg"),
        pytest.param("self.assertTrue(balance, -10.5)", "failure-message slot", id="negative-float-second-arg"),
        pytest.param("self.assertTrue(delta, +1)", "failure-message slot", id="positive-unary-second-arg"),
        pytest.param("self.assertTrue(flag, True)", "failure-message slot", id="bool-second-arg"),
        pytest.param("self.assertTrue(parent, None)", "failure-message slot", id="none-second-arg"),
        pytest.param('self.assertTrue(items, ["a", "b"])', "failure-message slot", id="literal-list-second-arg"),
        pytest.param('self.assertTrue(pair, ("a", 1))', "failure-message slot", id="literal-tuple-second-arg"),
        pytest.param('self.assertTrue(meta, {"ok": True})', "failure-message slot", id="literal-dict-second-arg"),
        pytest.param('self.assertTrue(tags, {"x", "y"})', "failure-message slot", id="literal-set-second-arg"),
        pytest.param("self.assertFalse(flag, False)", "failure-message slot", id="assert-false-bool-second-arg"),
        pytest.param("self.assertFalse(count, 0)", "failure-message slot", id="assert-false-int-second-arg"),
        pytest.param("self.assertFalse(items, [])", "failure-message slot", id="assert-false-empty-list-second-arg"),
    ],
)
def test_flags_unittest_assert_true_and_false_tautologies(call: str, expected_fragment: str) -> None:
    src = f"class TestOrder(FrappeTestCase):\n    def test_case(self, value, data, items, response, price_rules, detail, balance, delta, flag, parent, pair, meta, tags, count):\n        {call}\n"
    diags = _check(src)
    assert [(d.code, d.line) for d in diags] == [("SARJ057", 3)]
    assert expected_fragment in diags[0].message
    assert "move it before the comma" not in diags[0].message


@pytest.mark.parametrize(
    "call",
    [
        pytest.param('self.assertTrue(response.ok, "expected ok")', id="str-msg"),
        pytest.param('self.assertTrue(response.ok, b"expected ok")', id="bytes-msg"),
        pytest.param('self.assertTrue(response.ok, f"status {response.status_code}")', id="fstring-msg"),
        pytest.param("self.assertTrue(response.ok, msg_var)", id="variable-msg"),
        pytest.param("self.assertTrue(response.ok, msg=200)", id="explicit-msg-keyword-int"),
        pytest.param("self.assertFalse(response.errors, 'unexpected errors')", id="assert-false-str-msg"),
        pytest.param('self.assertFalse(response.errors, f"errors: {response.errors}")', id="assert-false-fstring-msg"),
        pytest.param("self.assertFalse(response.errors, msg_var)", id="assert-false-variable-msg"),
        pytest.param("self.assertFalse(response.errors, msg=0)", id="assert-false-explicit-msg-keyword"),
        pytest.param('self.assertTrue(response.ok, data["error"])', id="subscript-msg"),
        pytest.param("self.assertTrue(response.ok, [msg_var])", id="non-literal-list-msg"),
        pytest.param("self.assertTrue(response.ok, (msg_var, 1))", id="non-literal-tuple-msg"),
        pytest.param("self.assertTrue(())", id="empty-tuple"),
        pytest.param("self.assertTrue((*items,))", id="starred-only-tuple"),
        pytest.param("self.assertTrue(response.ok, extra=200)", id="unknown-keyword"),
        pytest.param("self.assertTrue(response.ok, 200, 'extra')", id="invalid-arity"),
        pytest.param("self.assertTrue(*args)", id="starred-args"),
        pytest.param("self.assertTrue(*args, 200)", id="starred-args-with-int-second-arg"),
    ],
)
def test_ignores_valid_unittest_assert_true_and_false_calls(call: str) -> None:
    src = (
        f"class TestOrder(TestCase):\n    def test_case(self, response, msg_var, data, items, args):\n        {call}\n"
    )
    assert _count(src) == 0


def test_assert_false_non_string_second_arg_suggests_assert_not_equal() -> None:
    src = (
        "class TestOrder(TestCase):\n    def test_case(self, resp):\n        self.assertFalse(resp.status_code, 200)\n"
    )
    diags = _check(src)
    assert [(d.code, d.line) for d in diags] == [("SARJ057", 3)]
    assert "self.assertNotEqual" in diags[0].message
    assert "self.assertEqual" not in diags[0].message


def test_ignores_non_method_and_non_self_unittest_calls() -> None:
    src = (
        "def test_free(recorder, self, response):\n"
        "    recorder.assertTrue(True)\n"
        "    recorder.assertTrue(response.status_code, 200)\n"
        "    assertTrue(response.status_code, 200)\n"
        "    self.assertTrue(response.status_code, 200)\n"
        "    recorder.assertEqual(response.status_code, response.status_code)\n"
        "    assertEqual(response.status_code, response.status_code)\n"
        "class TestStatic(TestCase):\n"
        "    @staticmethod\n"
        "    def helper(self, response):\n"
        "        self.assertTrue(response.status_code, 200)\n"
        "        self.assertEqual(response.status_code, response.status_code)\n"
        "    def test_shadowed_self(self, response):\n"
        "        def run_check(self, response):\n"
        "            self.assertTrue(response.status_code, 200)\n"
        "        class LocalHelper:\n"
        "            @staticmethod\n"
        "            def check(self, resp):\n"
        "                self.assertTrue(resp.status_code, 200)\n"
        "        run_check(response, response)\n"
        "        LocalHelper.check(response, response)\n"
        "class RecordingAsserter:\n"
        "    def assertTrue(self, value, expected=True):\n"
        "        return value == expected\n"
        "    def check(self, response):\n"
        "        self.assertTrue(response.status_code, 200)\n"
    )
    assert _count(src) == 0


@pytest.mark.parametrize(
    "expr",
    [
        pytest.param("po.items[0].rate == po.items[0].rate", id="attr-subscript-attr"),
        pytest.param("obj.a.b == obj.a.b", id="chained-attrs"),
        pytest.param("self.value == self.value", id="self-attr"),
        pytest.param('data["rate"] == data["rate"]', id="const-str-subscript"),
        pytest.param("items[-1] == items[-1]", id="negative-int-subscript"),
        pytest.param("items[idx] == items[idx]", id="name-subscript"),
        pytest.param("items[:2] == items[:2]", id="slice-subscript"),
        pytest.param("grid[0, idx] == grid[0, idx]", id="tuple-subscript"),
    ],
)
def test_flags_pure_attribute_and_subscript_assert_self_comparisons(expr: str) -> None:
    src = f"def test_x(po, obj, self, data, items, idx, grid):\n    assert {expr}\n"
    diags = _check(src)
    assert [(d.code, d.line) for d in diags] == [("SARJ057", 2)]
    assert "compared with itself" in diags[0].message


@pytest.mark.parametrize(
    "expr",
    [
        pytest.param("x == x", id="bare-name-ruff-owned"),
        pytest.param("credentials.signer is credentials.signer", id="is-caching-check"),
        pytest.param("result.value != result.value", id="neq-nan-check"),
        pytest.param("obj.a <= obj.a", id="non-eq-comparison"),
        pytest.param("obj.a == obj.a == obj.a", id="chained-comparison"),
        pytest.param("obj.get() == obj.get()", id="method-call"),
        pytest.param("get_obj().a == get_obj().a", id="call-root"),
        pytest.param("po.items[get_idx()].rate == po.items[get_idx()].rate", id="call-in-subscript"),
        pytest.param("(await fetch()).rate == (await fetch()).rate", id="await-root"),
        pytest.param("(x := obj).a == (x := obj).a", id="walrus-root"),
        pytest.param("po.items[i := 0].rate == po.items[i := 0].rate", id="walrus-in-subscript"),
        pytest.param("[x for x in items] == [x for x in items]", id="comprehension"),
        pytest.param("obj.a == obj.b", id="different-attrs"),
        pytest.param("po.items[0].rate == po.items[1].rate", id="different-subscripts"),
    ],
)
def test_ignores_non_pure_and_non_eq_assert_self_comparisons(expr: str) -> None:
    src = f"async def test_x(x, credentials, result, obj, po, items):\n    assert {expr}\n"
    assert _count(src) == 0


def test_ignores_yield_in_assert_self_comparison() -> None:
    src = "def test_gen():\n    assert (yield).a == (yield).a\n"
    assert _count(src) == 0


@pytest.mark.parametrize(
    "call",
    [
        pytest.param("self.assertEqual(schedule.journal_entry, schedule.journal_entry)", id="attr-chain"),
        pytest.param("self.assertEqual(po.items[0].rate, po.items[0].rate)", id="subscript-attr-chain"),
        pytest.param("self.assertEqual(x, x)", id="bare-name"),
        pytest.param("self.assertEquals(x, x)", id="legacy-assert-equals"),
        pytest.param('self.assertEqual(x, x, "still tautological")', id="with-positional-msg"),
        pytest.param('self.assertEqual(x, x, msg="still tautological")', id="with-keyword-msg"),
    ],
)
def test_flags_unittest_assert_equal_self_comparisons(call: str) -> None:
    src = f"class TestLedger(TestCase):\n    def test_entry(self, schedule, po, x):\n        {call}\n"
    diags = _check(src)
    assert [(d.code, d.line) for d in diags] == [("SARJ057", 3)]
    assert "compared with itself" in diags[0].message
    assert "move it before the comma" not in diags[0].message


@pytest.mark.parametrize(
    "call",
    [
        pytest.param("self.assertEqual(x, y)", id="different-names"),
        pytest.param("self.assertEqual(po.items[0].rate, po.items[1].rate)", id="different-subscripts"),
        pytest.param("self.assertEqual(obj.get(), obj.get())", id="call"),
        pytest.param("self.assertEqual(po.items[get_idx()].rate, po.items[get_idx()].rate)", id="call-in-subscript"),
        pytest.param("self.assertEqual(await fetch(), await fetch())", id="await"),
        pytest.param("self.assertEqual((x := obj).a, (x := obj).a)", id="walrus"),
        pytest.param("self.assertEqual([v for v in items], [v for v in items])", id="comprehension"),
        pytest.param("self.assertIs(credentials.signer, credentials.signer)", id="assert-is-excluded"),
        pytest.param("self.assertNotEqual(x, x)", id="assert-not-equal-excluded"),
        pytest.param("self.assertEqual(x, x, places=3)", id="non-msg-keyword"),
        pytest.param("self.assertEqual(x, x, 'msg', 'extra')", id="invalid-arity"),
    ],
)
def test_ignores_non_pure_and_other_unittest_equal_calls(call: str) -> None:
    src = f"class TestLedger(TestCase):\n    async def test_entry(self, x, y, po, obj, items, credentials):\n        {call}\n"
    assert _count(src) == 0


@pytest.mark.parametrize("name", ["src/service.py", "tests/conftest.py"])
def test_unittest_and_self_comparison_checks_are_test_only(name: str) -> None:
    src = (
        "class Helper:\n"
        "    def run(self, response, po, x):\n"
        "        self.assertTrue(response.status_code, 200)\n"
        '        self.assertTrue(("a", "b"), response)\n'
        "        self.assertEqual(x, x)\n"
        "        assert po.items[0].rate == po.items[0].rate\n"
    )
    assert _check(src, name) == []
