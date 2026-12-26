import ast
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_string_concat_in_loop import NoStringConcatInLoop


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic, RuleExample


def _check(source: str, path: str = "<t>.py") -> list[Diagnostic]:
    return NoStringConcatInLoop().check(Path(path), source)


def _count(source: str) -> int:
    return len(_check(source))


_PUBLIC_EXAMPLES = NoStringConcatInLoop.public_examples()


@pytest.mark.parametrize("example", tuple(_PUBLIC_EXAMPLES.values()), ids=tuple(_PUBLIC_EXAMPLES))
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:
    assert len(NoStringConcatInLoop().check(Path(example.focus_path), example.focus_source)) == example.expected_count


def test_reports_one_diagnostic_per_accumulator_per_loop() -> None:
    source = """
def render(items):
    output = ""
    for item in items:
        output += "<li>"
        output += str(item)
        output += "</li>"
    return output
"""
    assert _count(source) == 1


@pytest.mark.parametrize("arguments", ["1000000000000000000000000000000", "0, 1, 0"])
def test_range_cardinality_never_crashes_analysis(arguments: str) -> None:
    source = (
        'def render():\n    result = ""\n'
        f'    for item in range({arguments}):\n        result += "x"\n'
        "    return result\n"
    )
    assert _count(source) == 1


def test_assignment_facts_keep_function_and_accumulator_boundaries() -> None:
    source = (
        "def render(items):\n    text = ''\n    count = 0\n"
        "    for item in items:\n        text += str(item)\n        count += 1\n"
        "    text = []\n    for item in items:\n        text += [item]\n"
        "    return text\n\n"
        "def collect(items):\n    text = []\n"
        "    for item in items:\n        text += [item]\n    return text\n"
    )
    findings = _check(source)
    assert [finding.line for finding in findings] == [5]


# Positive — obviously-string RHS accumulated with `+=` fires exactly once.    #


_STRINGISH_RHS = [
    pytest.param('"literal"', id="rhs-str-constant"),
    pytest.param('f"row {x}"', id="rhs-fstring"),
    pytest.param('"prefix " + str(x)', id="rhs-binop-const-left"),
    pytest.param('str(x) + " suffix"', id="rhs-binop-const-right"),
    pytest.param('"a" + "b" + str(x)', id="rhs-binop-nested"),
    pytest.param('prefix + "x"', id="rhs-binop-name-plus-const"),
    pytest.param('"a" if x else "b"', id="rhs-ternary-both-str"),
    pytest.param('"row %s" % x', id="rhs-percent-format"),
    pytest.param('(y := f"{x}")', id="rhs-walrus-fstring"),
]


@pytest.mark.parametrize("rhs", _STRINGISH_RHS)
def test_flags_stringish_rhs_in_for(rhs: str):
    src = f"""
def f(items, dt, bits, prefix):
    s = ""
    for x in items:
        s += {rhs}
"""
    assert _count(src) == 1


@pytest.mark.parametrize("rhs", _STRINGISH_RHS)
def test_flags_stringish_rhs_in_while(rhs: str):
    src = f"""
def f(items, dt, bits, prefix):
    s = ""
    x = 0
    while x < 10:
        s += {rhs}
        x += 1
"""
    assert _count(src) == 1


# A proven string accumulator grows regardless of how each string is rendered. #


_NON_ACCUMULATION_RHS = [
    pytest.param("str(x)", id="rhs-str-call"),
    pytest.param("repr(x)", id="rhs-repr-call"),
    pytest.param("format(x)", id="rhs-format-builtin"),
    pytest.param('"{}".format(x)', id="rhs-format-method"),
    pytest.param('dt.strftime("%Y")', id="rhs-strftime-method"),
    pytest.param('",".join(bits)', id="rhs-join-method"),
    pytest.param("os.path.join(root, x)", id="rhs-ospath-join"),
]


@pytest.mark.parametrize("rhs", _NON_ACCUMULATION_RHS)
def test_flags_rendered_string_rhs_in_loop(rhs: str):
    src = f"""
def f(items, dt, bits, prefix, root, os):
    s = ""
    for x in items:
        s += {rhs}
"""
    assert _count(src) == 1


def test_unknown_name_and_attribute_targets_are_allowed() -> None:
    src = """
def f(self, items, fragment):
    for x in items:
        accumulator += fragment
        self.buf += f"{x}"
"""
    assert _check(src) == []


def test_class_initialized_string_attribute_is_flagged() -> None:
    src = """
class Renderer:
    def __init__(self):
        self.buf = ""

    def render(self, items):
        for item in items:
            self.buf += str(item)
"""
    assert _count(src) == 1


def test_nested_class_does_not_prove_outer_attribute_type() -> None:
    src = """
class Renderer:
    class Buffer:
        def __init__(self):
            self.buf = ""

    def render(self, items):
        for item in items:
            self.buf += str(item)
"""
    assert _check(src) == []


_SUBSCRIPT_TARGETS = [
    pytest.param('acc["k"]', id="target-subscript"),
    pytest.param("obj.rows[i]", id="target-attr-subscript"),
]


@pytest.mark.parametrize("target", _SUBSCRIPT_TARGETS)
def test_allows_subscript_targets(target: str):
    src = f"""
def f(items, acc, obj, i):
    for x in items:
        {target} += f"{{x}}"
"""
    assert _check(src) == []


def test_flags_for_over_comprehension_iterable():
    src = """
def f(items):
    s = ""
    for x in [i for i in items]:
        s += f"{x}"
    return s
"""
    assert _count(src) == 1


def test_allows_concat_in_for_else_clause():
    src = """
def f(items):
    s = ""
    for x in items:
        pass
    else:
        s += "done"
"""
    assert _check(src) == []


def test_flags_concat_after_walrus_condition():
    src = """
def f(it):
    s = ""
    while (n := next(it, None)) is not None:
        s += f"{n}"
    return s
"""
    assert _count(src) == 1


# Nesting — each concat is flagged once, never once per ancestor loop.         #


def test_nested_for_for_reports_once():
    src = """
def f(rows):
    s = ""
    for row in rows:
        for cell in row:
            s += f"{cell}"
    return s
"""
    diags = _check(src)
    assert len(diags) == 1
    assert diags[0].code == "SARJ002"


def test_nested_while_for_reports_once():
    src = """
def f(rows, n):
    s = ""
    while n > 0:
        for cell in rows:
            s += f"{cell}"
        n -= 1
"""
    assert _count(src) == 1


def test_deeply_nested_three_levels_reports_once():
    src = """
def f(a):
    s = ""
    for i in a:
        for j in a:
            for k in a:
                s += f"{k}"
    return s
"""
    assert _count(src) == 1


def test_two_sibling_loops_report_two_diagnostics():
    src = """
def f(a, b):
    s = ""
    for x in a:
        s += f"{x}"
    for y in b:
        s += f"{y}"
    return s
"""
    assert _count(src) == 2


def test_multiple_concats_in_one_loop_flag_each():
    src = """
def f(items):
    s = ""
    t = ""
    for x in items:
        s += f"{x}"
        t += f"{x!r}"
    return s, t
"""
    assert _count(src) == 2


# Diagnostic content — line, col (1-based), code, message.                     #


def test_reports_line_and_one_based_column():
    src = 'def f(it):\n    s = ""\n    for x in it:\n        s += f"{x}"\n'
    (diag,) = _check(src)
    assert (diag.line, diag.col) == (4, 9)
    assert diag.code == "SARJ002"
    assert "can become quadratic" in diag.message


def test_reports_distinct_positions_in_source_order():
    src = 'def f(a, b):\n    s = ""\n    for x in a:\n        s += f"{x}"\n    for y in b:\n        s += f"{y}"\n'
    positions = [(d.line, d.col) for d in _check(src)]
    assert positions == [(4, 9), (6, 9)]


# Recall — bare-name accumulation of a string-typed accumulator now fires.     #


def test_flags_bare_name_augassign_when_target_is_string():
    src = """
def f(lines):
    buf = ""
    for line in lines:
        buf += line
    return buf
"""
    assert _count(src) == 1


def test_flags_bare_name_self_add_when_target_is_string():
    src = """
def f(chunks):
    out = ""
    for chunk in chunks:
        out = out + chunk
    return out
"""
    assert _count(src) == 1


def test_allows_bare_name_augassign_when_target_is_numeric():
    src = """
def f(items):
    total = 0
    for x in items:
        total += x
    return total
"""
    assert _check(src) == []


def test_allows_bare_name_augassign_with_unknown_target_type():
    src = """
def f(items, chunk, s):
    for x in items:
        s += chunk
    return s
"""
    assert _check(src) == []


@pytest.mark.parametrize("annotation", ["str", "builtins.str", "Annotated[str, 'text']"])
def test_flags_annotated_string_parameter_with_unknown_fragment(annotation: str) -> None:
    src = f"""
def render(seed: {annotation}, parts):
    for part in parts:
        seed += part
    return seed
"""
    assert _count(src) == 1


def test_flags_stably_annotated_string_local_with_unknown_fragment() -> None:
    src = """
def render(parts):
    output: str = make_prefix()
    for part in parts:
        output += part
    return output
"""
    assert _count(src) == 1


@pytest.mark.parametrize("annotation", ["object", "Any"])
def test_allows_non_string_annotated_parameter_with_unknown_fragment(annotation: str) -> None:
    src = f"""
def render(seed: {annotation}, parts):
    for part in parts:
        seed += part
    return seed
"""
    assert _check(src) == []


def test_allows_string_parameter_rebound_before_loop() -> None:
    src = """
def render(seed: str, parts):
    seed = make_accumulator()
    for part in parts:
        seed += part
    return seed
"""
    assert _check(src) == []


# Real-world false-positive regressions (Flask / requests / Django sweep).     #


def test_allows_join_reassignment_in_loop():
    src = """
def f(parts):
    url = ""
    for scheme in parts:
        url = ":".join([scheme, url])
    return url
"""
    assert _check(src) == []


def test_allows_os_path_join_reassignment_in_loop():
    src = """
def build(segments):
    import os
    f = ""
    for root in segments:
        f = os.path.join(root, f)
    return f
"""
    assert _check(src) == []


def test_allows_str_coercion_reassignment_in_loop():
    src = """
def f(rows):
    val = ""
    for _ in rows:
        val = str(val)
    return val
"""
    assert _check(src) == []


def test_allows_loop_local_target_rebound_before_concat():
    src = """
def f(objs):
    for obj in objs:
        desc = obj.__class__.__name__
        if obj:
            desc += f": {obj.entity_id}"
        emit(desc)
"""
    assert _check(src) == []


def test_allows_loop_local_target_from_tuple_unpack():
    src = """
def f(q):
    while q:
        obj, obj_path = q.popleft()
        obj_path += f"({obj})"
        emit(obj_path)
"""
    assert _check(src) == []


def test_flags_before_loop_accumulator_not_rebound_in_body():
    src = """
def f(lines):
    msg = ""
    for line in lines:
        msg += line
    return msg
"""
    assert _count(src) == 1


def test_flags_inner_loop_accumulator_reset_in_outer_body_only():
    src = """
def f(rows):
    for row in rows:
        buf = ""
        for cell in row:
            buf += f"{cell}"
        emit(buf)
"""
    assert _count(src) == 1


def test_allows_when_rebind_comes_after_concat_before_backedge():
    src = """
def f(items):
    s = ""
    for x in items:
        s += f"{x}"
        s = base()
    return s
"""
    assert _check(src) == []


def test_allows_subscript_fstring_write_in_loop():
    src = """
def f(parts):
    for i in range(len(parts)):
        parts[i] = f"%{parts[i]}"
    return parts
"""
    assert _check(src) == []


# Negative / exempt — the correct patterns and out-of-scope shapes.            #


def test_allows_concat_outside_any_loop():
    src = """
def f(a, b):
    s = ""
    s += f"{a}"
    s += f"{b}"
    return s
"""
    assert _check(src) == []


def test_allows_module_level_concat():
    assert _check('s = "a"\ns += "b"\n') == []


@pytest.mark.parametrize(
    ("path", "header"),
    [
        pytest.param("app/service.py", "# Code generated by protoc. DO NOT EDIT.\n", id="header"),
        pytest.param("src/generated/service.py", "", id="generated-directory"),
    ],
)
def test_allows_generated_files(path: str, header: str):
    src = header + 's = ""\nfor x in items:\n    s += f"{x}"\n'
    assert _check(src, path) == []


def test_allows_list_append_in_loop():
    src = """
def f(items):
    parts = []
    for x in items:
        parts.append(str(x))
    return "".join(parts)
"""
    assert _check(src) == []


def test_allows_set_add_in_loop():
    src = """
def f(items):
    seen = set()
    for x in items:
        seen.add(str(x))
    return seen
"""
    assert _check(src) == []


_NON_STRING_AUGASSIGN = [
    pytest.param("total += 1", id="int-literal"),
    pytest.param("total += x", id="name-rhs-numeric-target"),
    pytest.param("total += len(x)", id="len-call-rhs"),
    pytest.param("total += x * 2", id="binop-mult-rhs"),
    pytest.param("acc += [x]", id="list-literal-rhs"),
    pytest.param("acc += (x,)", id="tuple-rhs"),
    pytest.param("total += 1.5", id="float-literal"),
]


@pytest.mark.parametrize("stmt", _NON_STRING_AUGASSIGN)
def test_allows_non_string_augassign_in_loop(stmt: str):
    src = f"""
def f(items):
    total = 0
    acc = []
    buf = b""
    for x in items:
        {stmt}
    return total
"""
    assert _check(src) == []


def test_allows_string_repeat_augassign():
    src = """
def f(items):
    s = "-"
    for _ in items:
        s *= 2
    return s
"""
    assert _check(src) == []


def test_allows_fresh_binop_assignment_each_iteration():
    src = """
def f(items):
    for x in items:
        line = "row " + str(x)
        emit(line)
"""
    assert _check(src) == []


# Edge — parse failures, empty input, comments-only.                          #


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("", id="empty"),
        pytest.param("   \n\t\n", id="whitespace-only"),
        pytest.param("# just a comment\n", id="comment-only"),
        pytest.param("def f(:\n    pass\n", id="syntax-error-signature"),
        pytest.param("for x in items\n    s += str(x)\n", id="syntax-error-missing-colon"),
        pytest.param("s += (\n", id="syntax-error-unclosed"),
    ],
)
def test_non_parseable_or_trivial_sources_yield_no_diagnostics(source: str):
    assert _check(source) == []


# False-positive guards — accumulators that only look adjacent to strings.     #


def test_numeric_accumulation_alongside_string_append_is_clean():
    src = """
def f(items):
    total = 0
    parts = []
    for x in items:
        total += len(x)
        parts.append(str(x))
    return total, "".join(parts)
"""
    assert _check(src) == []


def test_list_building_with_plus_equals_list_is_clean():
    src = """
def f(chunks):
    out = []
    for c in chunks:
        out += list(c)
    return out
"""
    assert _check(src) == []


# Previously known gaps — now fixed and asserted directly.                     #


def test_flags_string_concat_in_async_for():
    src = """
async def f(stream):
    s = ""
    async for chunk in stream:
        s += f"{chunk}"
    return s
"""
    assert _count(src) == 1


def test_flags_plain_reassignment_concat_in_loop():
    src = """
def f(items):
    s = ""
    for x in items:
        s = s + f"{x}"
    return s
"""
    assert _count(src) == 1


def test_ignores_concat_in_function_nested_in_loop():
    src = """
def f(items):
    for x in items:
        def build():
            s = ""
            s += str(x)
            return s
        build()
"""
    assert _check(src) == []


@pytest.mark.parametrize(
    "nested_scope",
    [
        pytest.param("def consume():\n            return s", id="function"),
        pytest.param("consume = lambda: s", id="lambda"),
    ],
)
def test_nested_scope_read_does_not_make_accumulator_a_probe(nested_scope: str):
    src = f"""
def f(items):
    s = ""
    for x in items:
        {nested_scope}
        s += f"{{x}}"
    return s
"""
    assert _count(src) == 1


@pytest.mark.parametrize(
    ("nested_scope", "expected"),
    [
        pytest.param("for value in values:\n            s = value", 0, id="loop-may-rebind-type"),
        pytest.param("class Holder:\n            s = value", 1, id="class-has-separate-scope"),
    ],
)
def test_nested_scope_rebind_affects_type_only_when_it_shares_scope(nested_scope: str, expected: int):
    src = f"""
def f(items, values, value):
    s = ""
    for x in items:
        {nested_scope}
        s += f"{{x}}"
    return s
"""
    assert _count(src) == expected


# Adversarial coverage — compound statements wrapping an in-loop concat. The visitor recurses via generic_visit, so
# loop_depth stays > 0 inside any nested block and the concat must still fire.


_WRAPPED_CONCAT_BODIES = [
    pytest.param(
        '        if x:\n            s += f"{x}"',
        id="if-guarded",
    ),
    pytest.param(
        '        if not x:\n            pass\n        else:\n            s += f"{x}"',
        id="else-guarded",
    ),
    pytest.param(
        '        try:\n            s += f"{x}"\n        except Exception:\n            pass',
        id="try-body",
    ),
    pytest.param(
        '        try:\n            pass\n        except Exception:\n            s += f"{x}"',
        id="except-body",
    ),
    pytest.param(
        '        try:\n            pass\n        finally:\n            s += f"{x}"',
        id="finally-body",
    ),
    pytest.param(
        "        with open('p') as _fh:\n            s += f\"{x}\"",
        id="with-body",
    ),
]


@pytest.mark.parametrize("body", _WRAPPED_CONCAT_BODIES)
def test_flags_concat_wrapped_in_compound_statement(body: str):
    src = f"""
def f(items):
    s = ""
    for x in items:
{body}
    return s
"""
    assert _count(src) == 1


def test_reports_accumulator_once_across_match_case_bodies_in_loop():
    src = """
def f(items):
    s = ""
    for x in items:
        match x:
            case 0:
                s += "zero"
            case _:
                s += f"{x}"
    return s
"""
    assert _count(src) == 1


def test_flags_concat_in_inner_while_in_for():
    src = """
def f(items):
    s = ""
    for x in items:
        while x:
            s += f"{x}"
            x -= 1
    return s
"""
    assert _count(src) == 1


def test_allows_concat_in_single_iteration_while_true_loop():
    src = """
def f(items):
    s = ""
    while True:
        s += f"{items}"
        break
    return s
"""
    assert _check(src) == []


def test_flags_concat_over_generator_expression_iterable():
    src = """
def f(gen):
    s = ""
    for x in (i for i in gen):
        s += f"{x}"
    return s
"""
    assert _count(src) == 1


def test_flags_async_for_concat_when_nested_in_sync_for():
    src = """
async def f(rows):
    s = ""
    for row in rows:
        async for cell in row:
            s += f"{cell}"
    return s
"""
    assert _count(src) == 1


def test_flags_sync_for_concat_when_nested_in_async_for():
    src = """
async def f(rows):
    s = ""
    async for row in rows:
        for cell in row:
            s += f"{cell}"
    return s
"""
    assert _count(src) == 1


def test_flags_implicit_adjacent_string_literal_concat():
    src = """
def f(items):
    s = ""
    for x in items:
        s += "a" "b"
    return s
"""
    assert _count(src) == 1


def test_allows_numeric_modulo_augassign_in_loop():
    src = """
def f(items):
    total = 0
    for n in items:
        total += n % 2
    return total
"""
    assert _check(src) == []


# Previously undetected string-valued RHS shapes — now recognised.             #


def test_flags_ternary_string_rhs_in_loop():
    src = """
def f(items, c):
    s = ""
    for x in items:
        s += "a" if c else "b"
    return s
"""
    assert _count(src) == 1


def test_flags_percent_format_string_rhs_in_loop():
    src = """
def f(items):
    s = ""
    for x in items:
        s += "row %s" % x
    return s
"""
    assert _count(src) == 1


def test_flags_walrus_wrapped_string_rhs_in_loop():
    src = """
def f(items):
    s = ""
    for x in items:
        s += (y := f"{x}")
    return s
"""
    assert _count(src) == 1


# FP-hardening (famous-repo sweep): while-loop probe targets are not O(n²)     #
# accumulators — the test reads the target, so join cannot express the loop.   #


def test_while_probe_target_is_exempt():
    # Minimized from pydantic's unique-name generation
    # (`_internal/_signature.py` / `v1/utils.py`).
    src = """
def merge(var_kw_name, fields):
    while var_kw_name in fields:
        var_kw_name += '_'
    return var_kw_name
"""
    assert _check(src) == []


def test_while_probe_setdefault_walk_is_exempt():
    # Minimized from pydantic's `create_model` reference-name walk.
    src = """
def register(reference_name, module_globals, created_model):
    object_by_reference = None
    while object_by_reference is not created_model:
        object_by_reference = module_globals.setdefault(reference_name, created_model)
        reference_name += '_'
"""
    assert _check(src) == []


@pytest.mark.parametrize(
    "read",
    [
        pytest.param("emit(s)", id="call-argument"),
        pytest.param("emit(cache[s])", id="subscript-key"),
        pytest.param("emit(s == expected)", id="comparison"),
    ],
)
def test_body_read_makes_target_a_probe(read: str):
    src = f"""
def f(items, cache, expected):
    s = ""
    for x in items:
        {read}
        s += "_"
    return s
"""
    assert _check(src) == []


def test_while_loop_not_reading_target_still_fires():
    src = """
def f(n):
    s = ''
    i = 0
    while i < n:
        s += 'x'
        i += 1
    return s
"""
    assert len(_check(src)) == 1


def test_for_loop_accumulation_still_fires_from_trio_shape():
    # Trio's repr assembly supplies this O(n²) string-growth example.
    src = """
def render(failed, indent_1):
    s = ''
    for item in failed:
        s += f'{indent_1}{item}'
    return s
"""
    assert len(_check(src)) == 1


def test_latest_definition_must_still_be_string() -> None:
    src = """
def collect(items):
    result = ""
    result = []
    for item in items:
        result += "ab"
"""
    assert _check(src) == []


def test_future_string_assignment_does_not_retype_earlier_loop() -> None:
    src = """
def collect(items, builder):
    result = builder
    for item in items:
        result += "ab"
    result = ""
"""
    assert _check(src) == []


def test_conditional_reset_does_not_hide_loop_carried_growth() -> None:
    src = """
def render(items, reset):
    result = ""
    for item in items:
        if reset:
            result = ""
        result += str(item)
"""
    assert _count(src) == 1


def test_nested_self_add_tree_is_reported() -> None:
    src = """
def render(items):
    result = ""
    for item in items:
        result = "[" + result + "]"
"""
    assert _count(src) == 1


@pytest.mark.parametrize(
    "iterable", ["range(0)", "range(1)", "range(1, 0, -1)", "range(+0, +1)", "range(10, 10, -1)", "[]", "[item]"]
)
def test_statically_single_iteration_loops_are_allowed(iterable: str) -> None:
    src = f"""
def render(item):
    result = ""
    for value in {iterable}:
        result += str(value)
"""
    assert _check(src) == []


@pytest.mark.parametrize(
    ("prefix", "callable_name", "count"),
    [
        ("", "range", 0),
        ("from builtins import range as native_range\n", "native_range", 0),
        ("import builtins\n", "builtins.range", 0),
        ("def range(count):\n    return [1, 2, 3]\n", "range", 1),
        ("from custom import range\n", "range", 1),
    ],
)
def test_single_iteration_range_proof_follows_callable_identity(prefix: str, callable_name: str, count: int) -> None:
    source = (
        prefix + 'def render():\n    result = ""\n'
        f"    for item in {callable_name}(1):\n        result += str(item)\n"
        "    return result\n"
    )
    assert _count(source) == count


@pytest.mark.parametrize("iterable", ["[*items]", "(*items,)", "{*items}"])
def test_starred_collection_does_not_prove_a_single_iteration(iterable: str) -> None:
    source = (
        'def render(items):\n    result = ""\n'
        f"    for item in {iterable}:\n        result += str(item)\n"
        "    return result\n"
    )
    assert _count(source) == 1


def test_known_numeric_rhs_is_not_string_growth() -> None:
    src = """
def render(items):
    result = ""
    for item in items:
        result += len(item)
"""
    assert _check(src) == []


_NATIVE_LEXICAL_GROWTH_CASES = (
    pytest.param(
        'def render(items):\n    result = ""\n    for item in items:\n        result += item\n    return result\n',
        1,
        id="for-0",
    ),
    pytest.param(
        'def render(items):\n    result = ""\n    for\titem in items:\n        result += item\n    return result\n',
        1,
        id="for-1",
    ),
    pytest.param(
        'def render(items):\n    result = ""\n    for\x0citem in items:\n        result += item\n    return result\n',
        1,
        id="for-2",
    ),
    pytest.param(
        'def render(items):\n    result = ""\n    for(item) in items:\n        result += item\n    return result\n',
        1,
        id="for-3",
    ),
    pytest.param(
        'def render(items):\n    result = ""\n    for\\\n item in items:\n        result += item\n    return result\n',
        1,
        id="for-4",
    ),
    pytest.param(
        'def render(items):\n    result = ""\n    counter = 0\n    while counter < len(items):\n        result += items[counter]\n        counter += 1\n    return result\n',
        1,
        id="while-5",
    ),
    pytest.param(
        'def render(items):\n    result = ""\n    counter = 0\n    while\tcounter < len(items):\n        result += items[counter]\n        counter += 1\n    return result\n',
        1,
        id="while-6",
    ),
    pytest.param(
        'def render(items):\n    result = ""\n    counter = 0\n    while(counter < len(items)):\n        result += items[counter]\n        counter += 1\n    return result\n',
        1,
        id="while-7",
    ),
    pytest.param(
        'def render(items):\n    result = ""\n    counter = 0\n    while\\\n counter < len(items):\n        result += items[counter]\n        counter += 1\n    return result\n',
        1,
        id="while-8",
    ),
    pytest.param(
        "def render(items):\n    result = 0\n    for\titem in items:\n        result += item\n    return result\n",
        0,
        id="numeric-loop",
    ),
    pytest.param(
        'def render(items):\n    result = ""\n    for\titem in items:\n        def grow():\n            nonlocal result\n            result += item\n    return result\n',
        0,
        id="function-deferred-inside-loop",
    ),
    pytest.param('def render(items):\n    return "".join(items)\n', 0, id="join"),
    pytest.param(
        'def render(items):\n    result = ""\n    for item in items:\n        result = f"{result}{item}"\n    return result\n',
        1,
        id="fstring-no-plus",
    ),
    pytest.param(
        'def render(items):\n    marker = "+"\n    result = ""\n    for item in items:\n        result = f"{result}{item}"\n    return result\n',
        1,
        id="fstring-inert-plus-data",
    ),
    pytest.param(
        'def render(items):\n    result = ""\n    for item in items:\n        result = ""\n        result = f"{result}{item}"\n    return result\n',
        0,
        id="fstring-reset-per-iteration",
    ),
    pytest.param(
        'def render(items):\n    result = ""\n    seen = []\n    for item in items:\n        result = f"{result}{item}"\n        seen.append(result)\n    return seen\n',
        0,
        id="fstring-consumed-each-iteration",
    ),
)


@pytest.mark.parametrize(("source", "expected"), _NATIVE_LEXICAL_GROWTH_CASES)
def test_native_loop_lexical_boundaries_and_fstring_growth(source: str, expected: int) -> None:
    assert _count(source) == expected


def _loop(start: str, body: str, *, header: str = "for item in items:", after: str = "return kept") -> str:
    lines = "\n".join(f"        {line}" for line in body.splitlines())
    return f"async def collect(items, stream, sink, limit):\n    {start}\n    {header}\n{lines}\n    {after}\n"


@pytest.mark.parametrize(
    ("start", "growth", "advice"),
    [
        pytest.param('kept = b""', "kept += item", "join(parts)", id="bytes-in-place"),
        pytest.param('kept = b""', "kept = kept + item + b'!'", "join(parts)", id="bytes-chained-add"),
        pytest.param("kept: bytes = await sink.head()", "kept += item", "join(parts)", id="bytes-annotation"),
        pytest.param("kept = bytes()", "kept += item", "join(parts)", id="bytes-call"),
        pytest.param('kept = b""', "kept += b'!'", "join(parts)", id="bytes-constant"),
        pytest.param("other = kept = b''", "kept += item", "join(parts)", id="bytes-chained-start"),
        pytest.param("kept = []", "kept = [*kept, item]", "`append`", id="list-spread"),
        pytest.param("kept = []", "kept = kept + [item]", "`append`", id="list-add"),
        pytest.param("kept: list[str] = []", "kept = [*kept, *item]", "`append`", id="list-annotated"),
        pytest.param("kept = list[str](sink)", "kept = [*kept, item]", "`append`", id="list-copy"),
        pytest.param("kept = [x for x in sink]", "kept = [*kept, item]", "`append`", id="list-comprehension"),
        pytest.param("kept = ()", "kept = (*kept, item)", "`tuple()`", id="tuple-spread"),
        pytest.param("kept = ()", "kept += (item,)", "`tuple()`", id="tuple-in-place"),
        pytest.param("kept: tuple[str, ...] = sink.head()", "kept += item", "`tuple()`", id="tuple-annotation"),
        pytest.param("kept = {}", "kept = {**kept, item: 1}", "`update`", id="dict-spread"),
        pytest.param("kept = {}", "kept = {**kept, **item}", "`update`", id="dict-merge"),
        pytest.param("kept = {}", "kept = kept | {item: 1}", "`update`", id="dict-union"),
        pytest.param("kept = {}", "kept = kept | item", "`update`", id="dict-union-name"),
        pytest.param("kept = {x: 1 for x in sink}", "kept = {**kept, item: 1}", "`update`", id="dict-comprehension"),
    ],
)
def test_warns_about_a_copied_accumulator(start: str, growth: str, advice: str) -> None:
    [finding] = _check(_loop(start, growth))
    assert (finding.line, finding.col, finding.severity) == (4, 9, Severity.WARNING)
    assert advice in finding.message
    assert not finding.fixes


def test_string_growth_keeps_its_severity_and_message() -> None:
    [finding] = _check(_loop('kept = ""', "kept += item"))
    assert finding.severity is Severity.ERROR
    assert finding.message == (
        "Repeated immutable-string growth in a loop can become quadratic — collect fragments and join once, "
        "or use `io.StringIO`."
    )


@pytest.mark.parametrize(
    ("parameters", "growth"),
    [
        pytest.param("items, audio: bytes", "audio += item", id="bytes-parameter"),
        pytest.param("items, audio: tuple[int, ...]", "audio += item", id="tuple-parameter"),
    ],
)
def test_parameters_can_prove_the_accumulator(parameters: str, growth: str) -> None:
    source = f"def collect({parameters}):\n    for item in items:\n        {growth}\n    return audio\n"
    assert _count(source) == 1


def test_variadic_annotation_is_not_the_accumulator_type() -> None:
    source = "def collect(items, *audio: bytes):\n    for item in items:\n        audio += (item,)\n    return audio\n"
    assert _count(source) == 0


_NOT_PROVEN_COPIES = {
    "unknown-start": ("kept = sink.head()", "kept += item"),
    "bytearray": ("kept = bytearray()", "kept += item"),
    "tuple-added-to-list": ("kept = []", "kept += (item, item)"),
    "list-in-place": ("kept = []", "kept += [item]"),
    "dict-in-place": ("kept = {}", "kept |= {item: 1}"),
    "number": ("kept = 0", "kept += item"),
    "other-operator": ("kept = ()", "kept *= 2"),
    "copy-without-growth": ("kept = []", "kept = [*kept]"),
    "prepended": ("kept = []", "kept = [item, *kept]"),
    "another-list": ("kept = []", "kept = [*sink, item]"),
    "bounded-window": ("kept = []", "kept = [*kept, item][-3:]"),
    "same-key": ("kept = {}", "kept = {**kept, 'page': item}"),
    "invariant-key": ("kept = {}", "kept = {**kept, limit: item}"),
    "older-value-wins": ("kept = {}", "kept = {item: 1, **kept}"),
    "borrowed-list": ("kept: list[str] = sink.items", "kept = [*kept, item]"),
    "second-reference": ("sink.kept = kept = []", "kept = [*kept, item]"),
    "kept-before-the-loop": ("kept = []\n    sink.kept = kept", "kept = [*kept, item]"),
    "rebound-before-the-loop": ("kept = []\n    kept = sink.items", "kept = [*kept, item]"),
    "old-list-inside-new-list": ("kept = []", "kept = [*kept, sink.wrap(kept)]"),
    "unpacked": ("kept, other = sink", "kept += item"),
    "shadowed-builtin": ("list = sink.items\n    kept = list()", "kept = [*kept, item]"),
    "attribute": ("sink.kept = b''", "sink.kept += item"),
    "subscript": ("sink['kept'] = b''", "sink['kept'] += item"),
}


def test_allows_growth_that_is_not_a_proven_copy(subtests: pytest.Subtests) -> None:
    for name, (start, growth) in _NOT_PROVEN_COPIES.items():
        with subtests.test(name):
            assert _count(_loop(start, growth)) == 0


_OTHER_USES = {
    "bytes-length": ('kept = b""', "kept += item", "if len(kept) > limit: raise ValueError", 1),
    "bytes-truth": ('kept = b""', "kept += item", "if kept and item: sink.ready()", 1),
    "bytes-returned": ('kept = b""', "kept += item", "if limit: return kept", 1),
    "bytes-raised": ('kept = b""', "kept += item", "if limit: raise ValueError(kept)", 1),
    "before-break": ('kept = b""', "kept += item", "if limit:\n    sink.write(kept)\n    break", 1),
    "before-return": ('kept = b""', "kept += item", "if limit:\n    sink.write(kept)\n    return", 1),
    "inner-break": ('kept = b""', "kept += item", "for x in sink:\n    sink.write(kept)\n    break", 0),
    "bytes-membership": ('kept = b""', "kept += item", "if item in kept: continue", 0),
    "bytes-probe": ('kept = b""', "kept += item", "if kept[-1] == 10: sink.ready()", 0),
    "bytes-consumed": ('kept = b""', "kept += item", "*lines, kept = kept.split(b'x')", 0),
    "bytes-flushed": ('kept = b""', "kept += item", "if len(kept) > limit: kept = b''", 0),
    "value-of-or": ('kept = b""', "kept += item", "value = kept or item", 0),
    "bytes-yielded": ('kept = b""', "kept += item", "yield kept", 0),
    "value-of-if": ('kept = b""', "kept += item", "sink.last = kept if limit else None", 0),
    "parsed-again-after-continue": (
        'kept = b""',
        "kept += item",
        "try:\n    if sink.parse(kept): return\nexcept ValueError:\n    continue\nreturn",
        0,
    ),
    "tuple-membership": ("kept = ()", "kept += (item,)", "if item in kept: continue", 1),
    "tuple-element": ("kept = ()", "kept += (item,)", "last = kept[-1]", 1),
    "tuple-slice": ("kept = ()", "kept += (item,)", "last = kept[1:]", 0),
    "tuple-comparison": ("kept = ()", "kept += (item,)", "if kept == limit: continue", 0),
    "tuple-key": ("kept = ()", "kept += (item,)", "node = sink.get(kept)", 0),
    "tuple-subscript-key": ("kept = ()", "kept += (item,)", "node = sink[kept]", 0),
    "tuple-iterated": ("kept = ()", "kept += (item,)", "for x in kept: sink.add(x)", 0),
    "list-element": ("kept = []", "kept = [*kept, item]", "last = kept[-1]", 1),
    "list-as-key": ("kept = []", "kept = [*kept, item]", "sink[kept] = 1", 0),
    "list-item-written": ("kept = []", "kept = [*kept, item]", "kept[0] = 1", 0),
    "list-item-deleted": ("kept = []", "kept = [*kept, item]", "del kept[0]", 0),
    "list-comparison": ("kept = []", "kept = [*kept, item]", "if kept == limit: continue", 0),
    "list-index": ("kept = []", "kept = [*kept, item]", "where = kept.index(item)", 0),
    "list-other-method": ("kept = []", "kept = [*kept, item]", "other = kept.copy()", 0),
    "list-iterated": ("kept = []", "kept = [*kept, item]", "for x in kept: sink.add(x)", 0),
    "list-comprehension": ("kept = []", "kept = [*kept, item]", "other = [x for x in kept]", 0),
    "list-lazy": ("kept = []", "kept = [*kept, item]", "sink.lazy = (x for x in kept)", 0),
    "list-passed": ("kept = []", "kept = [*kept, item]", "await sink.save(done=kept)", 0),
    "list-stored": ("kept = []", "kept = [*kept, item]", "sink.done = {'kept': kept}", 0),
    "list-captured": ("kept = []", "kept = [*kept, item]", "sink.later(lambda: len(kept))", 0),
    "list-yielded": ("kept = []", "kept = [*kept, item]", "yield kept", 0),
    "list-also-extended": ("kept = []", "kept = [*kept, item]", "kept += [item]", 1),
    "dict-get": ("kept = {}", "kept = {**kept, item: 1}", "if kept.get(item): continue", 0),
    "dict-view": ("kept = {}", "kept = {**kept, item: 1}", "sink.view = kept.items()", 0),
    "dict-also-updated": ("kept = {}", "kept = {**kept, item: 1}", "kept |= {item: 2}", 1),
    "dict-passed": ("kept = {}", "kept = {**kept, item: 1}", "sink.send(kept)", 0),
}


def test_other_uses_in_the_loop_decide(subtests: pytest.Subtests) -> None:
    for name, (start, growth, use, expected) in _OTHER_USES.items():
        with subtests.test(name):
            source = _loop(start, f"{growth}\n{use}", after="sink.close(kept)")
            ast.parse(source)
            assert _count(source) == expected


_LOOP_HEADERS = {
    "async-for": ("async for item in stream:", 1),
    "while-read": ("while item := sink.read():", 1),
    "until-length": ("while len(kept) < limit:", 1),
    "short-header": ("while len(kept) < 4:", 0),
    "until-first": ("while not kept:", 0),
    "until-first-and": ("while not kept and limit:", 0),
    "until-terminator": ("while not kept.endswith(b'x'):", 0),
    "literal-items": ("for item in (1, 2, 3):", 0),
    "literal-with-unpacking": ("for item in (1, *items):", 1),
    "short-range": ("for item in range(3):", 0),
    "long-range": ("for item in range(1000):", 1),
    "variable-range": ("for item in range(limit):", 1),
    "over-itself": ("for item in kept:", 0),
}


def test_loop_header_decides_whether_copies_repeat(subtests: pytest.Subtests) -> None:
    for name, (header, expected) in _LOOP_HEADERS.items():
        with subtests.test(name):
            assert _count(_loop('kept = b""', "kept += b'x'", header=header)) == expected


_CONTROL_FLOW = {
    "conditional": ("if item: kept = [*kept, item]", 1),
    "only-the-first": ("if not kept: kept = [*kept, item]", 0),
    "only-the-first-else": ("if kept: continue\nelse: kept = [*kept, item]", 0),
    "ordinary-else": ("if limit: continue\nelse: kept = [*kept, item]", 1),
    "constant-added-once": ("if 'meta' not in kept: kept = [*kept, 'meta']", 0),
    "unique-items": ("if item not in kept: kept = [*kept, item]", 1),
    "short-list": ("if len(kept) < 3: kept = [*kept, item]", 0),
    "short-list-or-error": ("if len(kept) > 3: raise ValueError\nkept = [*kept, item]", 0),
    "short-list-warning": ("if len(kept) > 3: sink.warn()\nkept = [*kept, item]", 1),
    "at-least-one": ("if len(kept) < 1: raise ValueError\nkept = [*kept, item]", 1),
    "only-long-lists": ("if len(kept) > 1: kept = [*kept, item]", 1),
    "variable-limit": ("if len(kept) > limit: raise ValueError\nkept = [*kept, item]", 1),
    "then-break": ("if item:\n    kept = [*kept, item]\n    break", 0),
    "then-return": ("if item:\n    kept = [*kept, item]\n    return kept", 0),
    "continue-before-break": ("if item:\n    kept = [*kept, item]\n    continue\nbreak", 1),
    "maybe-continue-before-break": ("kept = [*kept, item]\nif item: continue\nbreak", 1),
    "continue-of-another-loop": ("kept = [*kept, item]\nfor x in sink:\n    if x: continue\nbreak", 0),
    "continue-in-inner-else": (
        "kept = [*kept, item]\nfor x in sink:\n    pass\nelse:\n    if item: continue\nbreak",
        1,
    ),
    "reset": ("kept = []\nkept = [*kept, item]", 0),
    "shared-after-both": ("kept = [*kept, item]\nfor x in item:\n    kept = [*kept, x]\nsink.add(kept)", 0),
    "conditional-reset": ("if item: kept = []\nkept = [*kept, item]", 0),
    "inner-loop": ("for x in item:\n    kept = [*kept, x]", 1),
    "shared-by-outer-loop": ("for x in item:\n    kept = [*kept, x]\nsink.add(kept)", 0),
    "reset-by-outer-loop": ("kept = []\nfor x in item:\n    kept = [*kept, x]\nsink.add(kept)", 1),
    "one-per-outer-item": ("for x in item:\n    kept = [*kept, x]\n    break", 1),
    "else-in-outer-loop": ("for x in item:\n    pass\nelse:\n    kept = [*kept, item]", 1),
    "iterates-over-old-copy": ("for x in kept:\n    kept = [*kept, x]", 0),
    "try": ("try:\n    kept = [*kept, item]\nexcept ValueError:\n    continue", 1),
    "nested-function": ("def add():\n    nonlocal kept\n    kept = [*kept, item]", 0),
}


def test_control_flow_decides_whether_copies_repeat(subtests: pytest.Subtests) -> None:
    for name, (body, expected) in _CONTROL_FLOW.items():
        with subtests.test(name):
            source = _loop("kept = []", body)
            ast.parse(source)
            assert _count(source) == expected


def test_reports_the_first_copy_of_each_accumulator() -> None:
    source = _loop("kept = []\n    seen = ()", "kept = [*kept, item]\nseen += (item,)\nkept = [*kept, item]")
    assert [finding.line for finding in _check(source)] == [5, 6]


def test_function_that_rebinds_the_accumulator_keeps_it_silent() -> None:
    reset = "def reset():\n        nonlocal kept\n        kept = b''"
    assert _count(_loop(f"kept = b''\n    {reset}", "kept += item\nreset()")) == 0
    assert _count(_loop("kept = b''\n    reset = sink.reset", "kept += item\nreset()")) == 1


def test_keyword_arguments_under_another_name_are_not_a_new_dict() -> None:
    source = (
        "def collect(items, **extra):\n    kept = extra\n    for item in items:\n        kept = {**kept, item: 1}\n"
    )
    assert _count(source) == 0


def test_dict_keys_from_the_accumulator_itself_are_new() -> None:
    assert _count(_loop("kept = {}", "kept = {**kept, len(kept): 1}")) == 1


@pytest.mark.parametrize(
    "start",
    [
        pytest.param("kept = b''\n    sink.write(kept)", id="shared-bytes"),
        pytest.param("kept = b''\n    sink.write(kept)\n    kept = b''", id="shared-older-bytes"),
    ],
)
def test_sharing_immutable_bytes_before_the_loop_is_harmless(start: str) -> None:
    assert _count(_loop(start, "kept += item")) == 1


def test_sharing_an_older_list_before_the_loop_is_harmless() -> None:
    assert _count(_loop("kept = []\n    sink.add(kept)\n    kept = []", "kept = [*kept, item]")) == 1


def test_copy_in_loop_else_clause_runs_once() -> None:
    assert _count(_loop("kept = []", "pass", after="else:\n        kept = [*kept, 1]\n    return kept")) == 0


@pytest.mark.parametrize(
    "helper",
    [
        pytest.param("def current(): return kept", id="function"),
        pytest.param("current = lambda: kept", id="lambda"),
    ],
)
def test_earlier_closure_can_keep_the_old_list(helper: str) -> None:
    body = "kept = [*kept, item]\nsink.add(current())"
    assert _count(_loop(f"{helper}\n    kept = []", body)) == 0
    assert _count(_loop("current = sink.current\n    kept = []", body)) == 1


def test_growth_before_and_uses_after_the_loop_are_ignored() -> None:
    after = "sink.add(kept)\n    kept = tuple(kept)\n    return lambda: kept"
    assert _count(_loop("kept = []\n    kept = [*kept, 1]\n    kept += [2]", "kept = [*kept, item]", after=after)) == 1


def test_module_and_class_level_loops_are_out_of_scope() -> None:
    assert _count("kept = []\nfor item in items:\n    kept = [*kept, item]\n") == 0
    assert _count("class Kept:\n    kept = []\n    for item in items:\n        kept = [*kept, item]\n") == 0
