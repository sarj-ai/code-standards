from pathlib import Path
from textwrap import dedent

import pytest

from sarj_python_lint.rule_base import AutofixPolicy, RuleExample, Severity
from sarj_python_lint.rules.prefer_immutable_module_constant import PreferImmutableModuleConstant
from tests.illustrative_examples import illustrative_examples


@pytest.mark.parametrize(
    ("source", "replacement"),
    [
        pytest.param("VALUES = [1, 2, 3]", "tuple", id="list"),
        pytest.param("KINDS = {'a', 'b'}", "frozenset", id="set"),
        pytest.param("VALUES = list(runtime_values)", "tuple", id="populated-list-constructor"),
        pytest.param("KINDS = set(runtime_values)", "frozenset", id="populated-set-constructor"),
        pytest.param("LABELS = dict(runtime_items)", "Final", id="populated-dict-constructor"),
        pytest.param("_VALUES = [1, 2, 3]", "tuple", id="private-constant"),
        pytest.param("X = [1, 2, 3]", "tuple", id="single-letter-constant"),
        pytest.param("VALUES = [runtime_value]", "tuple", id="dynamic-list-element"),
        pytest.param("LABELS = {'value': runtime_value}", "Final", id="dynamic-dict-value"),
        pytest.param("VALUES = [value for value in runtime_values]", "tuple", id="list-comprehension"),
        pytest.param("KINDS = {value for value in runtime_values}", "frozenset", id="set-comprehension"),
        pytest.param(
            "LABELS = {value.code: value for value in runtime_values}",
            "Final",
            id="dict-comprehension",
        ),
        pytest.param("VALUES = [*runtime_values]", "tuple", id="dynamic-list-spread"),
        pytest.param("VALUES = [1]\ndef mutate(VALUES):\n    VALUES.append(1)", "tuple", id="parameter-shadow"),
        pytest.param("VALUES = [1]\ndef mutate():\n    VALUES = []\n    VALUES.append(1)", "tuple", id="local-shadow"),
        pytest.param("VALUES = [1]\ntuple({'values': VALUES})", "tuple", id="nested-inside-safe-call"),
        pytest.param(
            "VALUES = [1]\nconsume([value for value in VALUES])",
            "tuple",
            id="comprehension-copies-elements",
        ),
        pytest.param("VALUES = [1]\nconsume({'first': VALUES[0]})", "tuple", id="element-only-escapes"),
        pytest.param("KINDS = {'a'}\nconsume(*KINDS)", "frozenset", id="star-expands-elements"),
    ],
)
def test_warns_for_literal_mutable_module_constants(source: str, replacement: str) -> None:
    findings = PreferImmutableModuleConstant().check(Path("service.py"), source)

    assert len(findings) == 1
    assert findings[0].code == "SARJ096"
    assert findings[0].severity is Severity.ERROR
    assert replacement in findings[0].message


def test_accepts_final_dictionary_bindings(subtests: pytest.Subtests) -> None:
    for case, source in [
        (
            "annotated-final-list",
            "from typing import Annotated, Final\nVALUES: Annotated[Final[list[str]], 'documented'] = ['item']",
        ),
        (
            "nested-annotated-final-set",
            "from typing import Annotated as A, Final as F\nVALUES: A[A[F[set[str]], 'inner'], 'outer'] = {'item'}",
        ),
        ("bare", "from typing import Final\nLABELS: Final = {'a': 'A'}"),
        ("typed", "from typing import Final\nLABELS: Final[dict[str, str]] = {'a': 'A'}"),
        ("alias", "from typing import Final as F\nLABELS: F[dict[str, str]] = {'a': 'A'}"),
        ("qualified", "import typing\nLABELS: typing.Final = {'a': 'A'}"),
        ("module-alias", "import typing as t\nLABELS: t.Final[dict[str, str]] = {'a': 'A'}"),
        ("extensions", "from typing_extensions import Final\nLABELS: Final = {'a': 'A'}"),
        ("extensions-module-alias", "import typing_extensions as t\nLABELS: t.Final = {'a': 'A'}"),
        ("quoted", "from typing import Final\nLABELS: 'Final[dict[str, str]]' = {'a': 'A'}"),
        ("quoted-module-alias", "import typing as t\nLABELS: 't.Final' = {'a': 'A'}"),
        ("mapping", "from typing import Final, Mapping\nLABELS: Final[Mapping[str, str]] = {'a': 'A'}"),
        (
            "type-only-import",
            "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from typing import Final\nLABELS: Final = {'a': 'A'}",
        ),
        (
            "parameter-shadow",
            "from typing import Final\ndef unrelated(Final):\n    return Final\nLABELS: Final = {'a': 'A'}",
        ),
        (
            "local-shadow",
            "from typing import Final\ndef unrelated():\n    Final = object()\nLABELS: Final = {'a': 'A'}",
        ),
    ]:
        with subtests.test(case):
            assert PreferImmutableModuleConstant().check(Path("service.py"), source) == []


@pytest.mark.parametrize("value", ["{'a': 'A'}", "dict(runtime_items)", "{key: value for key, value in runtime_items}"])
def test_final_dictionary_expressions_are_accepted(value: str) -> None:
    source = f"from typing import Final\nLABELS: Final[dict[str, str]] = {value}"
    assert PreferImmutableModuleConstant().check(Path("service.py"), source) == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("LABELS: Final = {'a': 'A'}", id="unimported"),
        pytest.param("from custom import Final\nLABELS: Final = {'a': 'A'}", id="unrelated-import"),
        pytest.param("from typing import Final\nFinal = Custom\nLABELS: Final = {'a': 'A'}", id="rebound"),
        pytest.param("import typing as t\nt = Custom\nLABELS: t.Final = {'a': 'A'}", id="rebound-module"),
        pytest.param("def unrelated():\n    from typing import Final\nLABELS: Final = {'a': 'A'}", id="nested-import"),
        pytest.param("from typing import final\nLABELS: final = {'a': 'A'}", id="decorator"),
        pytest.param("from typing import Final\nLABELS: dict[str, Final[str]] = {'a': 'A'}", id="nested-final"),
        pytest.param("from typing import Final\nLABELS: Final[str, str] = {'a': 'A'}", id="multiple-arguments"),
        pytest.param("from typing import Final\nLABELS: 'Final[' = {'a': 'A'}", id="malformed-string"),
        pytest.param("from typing import Final\nLABELS: Final[dict] | None = {'a': 'A'}", id="union"),
        pytest.param(
            "from typing import Annotated, Final\nLABELS: Annotated[dict, Final] = {'a': 'A'}",
            id="metadata",
        ),
        pytest.param(
            "from typing import Final\nOTHER = (Final := Custom)\nLABELS: Final = {'a': 'A'}",
            id="walrus-shadow",
        ),
        pytest.param(
            "from typing import Final\ntry:\n    run()\nexcept Exception as Final:\n    pass\n"
            "LABELS: Final = {'a': 'A'}",
            id="exception-shadow",
        ),
        pytest.param(
            "from typing import Final\nmatch value:\n    case {'value': Final}:\n        pass\n"
            "LABELS: Final = {'a': 'A'}",
            id="pattern-shadow",
        ),
        pytest.param("LABELS: dict[str, str] = {'a': 'A'}", id="plain-dict-annotation"),
        pytest.param("from typing import Mapping\nLABELS: Mapping[str, str] = {'a': 'A'}", id="plain-mapping"),
    ],
)
def test_final_lookalikes_do_not_hide_dictionary_findings(source: str) -> None:
    findings = PreferImmutableModuleConstant().check(Path("service.py"), source)
    assert len(findings) == 1
    assert findings[0].severity is Severity.ERROR
    assert "Final[dict" in findings[0].message
    assert "does not freeze" in findings[0].message


@pytest.mark.parametrize("value", ["[1, 2]", "{1, 2}"])
def test_final_preserves_concrete_collection_contracts(value: str) -> None:
    source = f"from typing import Final\nVALUES: Final = {value}"
    findings = PreferImmutableModuleConstant().check(Path("service.py"), source)
    assert findings == []


@pytest.mark.parametrize(("annotation", "value"), [("list[int]", "[1, 2]"), ("set[int]", "{1, 2}")])
def test_typed_final_preserves_concrete_collection_contracts(annotation: str, value: str) -> None:
    source = f"from typing import Final\nVALUES: Final[{annotation}] = {value}"
    assert PreferImmutableModuleConstant().check(Path("service.py"), source) == []


def test_runtime_immutable_mapping_remains_accepted() -> None:
    source = "from types import MappingProxyType\nLABELS = MappingProxyType({'a': 'A'})"
    assert PreferImmutableModuleConstant().check(Path("service.py"), source) == []


def test_rule_retains_warning_and_no_autofix_policy() -> None:
    documentation = PreferImmutableModuleConstant.documentation
    assert documentation is not None
    assert documentation.default_level is Severity.ERROR
    assert documentation.autofix is AutofixPolicy.NONE


@illustrative_examples(PreferImmutableModuleConstant)
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:

    findings = PreferImmutableModuleConstant().check(Path(example.focus_path), example.focus_source)

    assert len(findings) == example.expected_count


def test_ignores_immutable_dynamic_nonconstant_and_intentionally_mutated_values(subtests: pytest.Subtests) -> None:
    for source in [
        "VALUES = (1, 2, 3)",
        "KINDS = frozenset({'a', 'b'})",
        "VALUES = []",
        "LABELS: dict = {}",
        "VALUES = list()",
        "LABELS = dict()",
        "KINDS = set()",
        "labels = {'a': 'A'}",
        "__all__ = ['public']",
        "VALUES = {'a'}\nVALUES.add('b')",
        "VALUES = {'a'}\nVALUES.difference_update({'b'})",
        "VALUES = [1]\nVALUES += [2]",
        "VALUES = [1]\nVALUES = [2]",
        "LABELS = {}\nLABELS['a'] = 'A'",
        "VALUES = [1]\ndef reset():\n    global VALUES\n    VALUES = []",
        "LABELS = {'a': []}\nLABELS['a'].append('A')",
        "LABELS = {'a': {'b': 'B'}}\nLABELS['a']['b'] = 'C'",
        "BG_TASKS = set()\nservice = Service(bg_tasks=BG_TASKS)",
        "BG_TASKS = {'task'}\ndef install(task):\n    task.add_done_callback(BG_TASKS.discard)",
        "VALUES = (value for value in runtime_values)",
        "VALUES = [value for value in runtime_values]\nVALUES.append(extra)",
        "KINDS = {value for value in runtime_values}\nKINDS.update(extra)",
        "LABELS = {value.code: value for value in runtime_values}\nconsume(LABELS)",
    ]:
        with subtests.test(source=source):
            assert PreferImmutableModuleConstant().check(Path("service.py"), source) == []


def test_ignores_test_and_generated_files() -> None:
    source = dedent("""\
        # generated by schema compiler
        VALUES = [1, 2, 3]
        """)

    rule = PreferImmutableModuleConstant()
    assert rule.check(Path("tests/test_service.py"), "VALUES = [1, 2, 3]") == []
    assert rule.check(Path("generated.py"), source) == []
    assert rule.check(Path("common/testing/builders.py"), "VALUES = [1, 2, 3]") == []


def test_generated_module_docstring_is_clean() -> None:
    source = '"""This file is generated. Do not edit it by hand."""\nMODULES = {"x": 1}\n'
    assert PreferImmutableModuleConstant().check(Path("builtins.py"), source) == []


def test_incidental_generate_and_do_not_edit_prose_is_not_treated_as_generated() -> None:
    source = '"""Generate reports; do not edit runtime state."""\nVALUES = [1]\n'
    assert len(PreferImmutableModuleConstant().check(Path("reports.py"), source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        "VALUES = [1]\ndef mutate():\n    alias = VALUES\n    alias.append(2)",
        "VALUES = [1]\ndef mutate():\n    append = VALUES.append\n    append(2)",
        "VALUES = [1]\ndef mutate():\n    first, alias = (object(), VALUES)\n    alias.append(2)",
        "VALUES = [1]\ndef mutate():\n    VALUES.__setitem__(0, 2)",
        "VALUES = [1]\ndef snapshot():\n    return VALUES.copy()",
    ],
    ids=["direct-alias", "bound-mutator", "unpacked-alias", "dunder-mutation", "copy-api"],
)
def test_alias_mutation_and_concrete_collection_apis_are_clean(source: str) -> None:
    assert PreferImmutableModuleConstant().check(Path("service.py"), source) == []


@pytest.mark.parametrize(
    "source",
    [
        "VALUES = [1]\nAPPEND = VALUES.append",
        "VALUES = [1]\ndef callback():\n    return VALUES.append",
        "VALUES = [1]\ndef callback(append=VALUES.append):\n    return append",
    ],
    ids=["module-alias", "return", "default"],
)
def test_exported_bound_mutator_preserves_concrete_collection_contract(source: str) -> None:
    assert PreferImmutableModuleConstant().check(Path("service.py"), source) == []


def test_unrelated_bound_mutator_does_not_hide_module_finding() -> None:
    source = "VALUES = [1]\nAPPEND = unrelated.append"
    assert len(PreferImmutableModuleConstant().check(Path("service.py"), source)) == 1


def test_mutating_independent_local_copy_does_not_hide_module_finding() -> None:
    source = "VALUES = [1]\ndef mutate():\n    local = list(VALUES)\n    local.append(2)"
    assert len(PreferImmutableModuleConstant().check(Path("service.py"), source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        "VALUES = [[1], [2]]\ndef mutate():\n    first, second = VALUES\n    first.append(3)",
        "LABELS = {'a': 'A'}\ndef render():\n    label = LABELS['a']\n    consume(label)",
        "VALUES = [1]\ndef use():\n    unrelated, alias = (lambda: None, VALUES)\n    unrelated()",
    ],
    ids=["nested-element-mutation", "mapping-scalar-consumer", "unrelated-positional-element"],
)
def test_extracted_elements_do_not_hide_module_finding(source: str) -> None:
    assert len(PreferImmutableModuleConstant().check(Path("service.py"), source)) == 1


def test_positional_destructuring_tracks_whole_collection_alias() -> None:
    source = "VALUES = [1]\ndef mutate():\n    unrelated, alias = (lambda: None, VALUES)\n    alias.append(2)"
    assert PreferImmutableModuleConstant().check(Path("service.py"), source) == []


@pytest.mark.parametrize(
    "source",
    [
        "VALUES = [1]\ndef mutate():\n    alias, *rest = (VALUES, object())\n    alias.append(2)",
        "VALUES = [1]\ndef mutate():\n    *rest, alias = (object(), VALUES)\n    alias.append(2)",
    ],
    ids=["fixed-prefix", "fixed-suffix"],
)
def test_starred_destructuring_tracks_fixed_whole_collection_alias(source: str) -> None:
    assert PreferImmutableModuleConstant().check(Path("service.py"), source) == []


def test_starred_capture_conservatively_exempts_nested_whole_collection() -> None:
    source = "VALUES = [1]\ndef mutate():\n    first, *rest = (object(), VALUES)\n    rest[0].append(2)"
    assert PreferImmutableModuleConstant().check(Path("service.py"), source) == []


@pytest.mark.parametrize(
    "source",
    [
        "def tuple(value):\n    value.append(2)\nVALUES = [1]\ntuple(VALUES)",
        "VALUES = [1]\ndef mutate(tuple):\n    tuple(VALUES)",
    ],
    ids=["module-function", "function-parameter"],
)
def test_shadowed_non_escaping_builtin_can_receive_mutable_constant(source: str) -> None:
    assert PreferImmutableModuleConstant().check(Path("service.py"), source) == []


@pytest.mark.parametrize(
    "source",
    ["VALUES = [1]\nconsume(VALUES[0])", "VALUES = [1]\nconsume(VALUES[:])"],
    ids=["element", "slice"],
)
def test_passing_subscript_does_not_hide_module_finding(source: str) -> None:
    assert len(PreferImmutableModuleConstant().check(Path("service.py"), source)) == 1


@pytest.mark.parametrize("source", ["A = B = []\nA.append(1)", "A = B = {}\nconsume(B)", "A = B = set()"])
def test_chained_mutable_assignments_are_conservatively_exempt(source: str) -> None:
    assert PreferImmutableModuleConstant().check(Path("service.py"), source) == []


def test_ignores_constants_nested_in_literal_containers_passed_to_unknown_calls(subtests: pytest.Subtests) -> None:
    for source in [
        "OPTIONS = {'enabled': True}\nService(config={'options': OPTIONS})",
        "OPTIONS = {'enabled': True}\n@route(config={'options': OPTIONS})\ndef handler(): pass",
        "OPTIONS = {'enabled': True}\n@register(config={'options': OPTIONS})\nclass Handler: pass",
        "OPTIONS = {'enabled': True}\ndef handler(config=Factory({'options': OPTIONS})): pass",
        "OPTIONS = {'enabled': True}\nhandler = lambda config=Factory({'options': OPTIONS}): config",
        "VALUES = [1]\nconsume({'outer': [{'values': VALUES}]})",
        "KINDS = {'a'}\nconsume(*(KINDS,))",
        (
            "OPTIONS = {'enabled': True}\n"
            "def build():\n"
            "    turn_handling = {'preemptive': OPTIONS}\n"
            "    kwargs = {'turn_handling': turn_handling}\n"
            "    return Service(**kwargs)"
        ),
    ]:
        with subtests.test(source=source):
            assert PreferImmutableModuleConstant().check(Path("service.py"), source) == []


def test_ignores_mapping_embedded_in_a_module_document_passed_to_an_unknown_call() -> None:
    source = "TOOL_SCHEMA = {'type': 'object'}\nSCENARIO = {'tools': [TOOL_SCHEMA]}\njson.dump(SCENARIO, stream)\n"

    assert PreferImmutableModuleConstant().check(Path("service.py"), source) == []


def test_local_shadow_inside_escaping_container_does_not_hide_module_finding() -> None:
    source = "OPTIONS = {'module': True}\ndef build():\n    OPTIONS = {'local': True}\n    consume({'x': OPTIONS})"

    findings = PreferImmutableModuleConstant().check(Path("service.py"), source)

    assert len(findings) == 1
    assert findings[0].line == 1


@pytest.mark.parametrize(
    "compound",
    [
        "if enabled:\n        VALUES = []",
        "for _ in items:\n        VALUES = []",
        "try:\n        VALUES = []\n    except RuntimeError:\n        pass",
        "match value:\n        case 1:\n            VALUES = []",
        "with manager():\n        VALUES = []",
    ],
)
def test_nested_local_shadow_does_not_hide_module_finding(compound: str) -> None:
    source = f"VALUES = [1]\ndef mutate(enabled, items, value):\n    {compound}\n    VALUES.append(2)"

    findings = PreferImmutableModuleConstant().check(Path("service.py"), source)

    assert len(findings) == 1
    assert findings[0].line == 1


@pytest.mark.parametrize(
    "source",
    [
        "list = factory\nVALUES = list(runtime_values)",
        "from custom import dict\nVALUES = dict(runtime_values)",
        "def set(*values): return values\nVALUES = set(runtime_values)",
    ],
)
def test_ignores_constructor_calls_when_builtin_name_is_shadowed(source: str) -> None:
    assert PreferImmutableModuleConstant().check(Path("service.py"), source) == []


def test_reports_collection_constants_in_module_conditionals(subtests: pytest.Subtests) -> None:
    for case, source, line in [
        ("if", "if enabled:\n    LABELS = {'a': 'A'}", 2),
        ("else", "if enabled:\n    pass\nelse:\n    LABELS = {'a': 'A'}", 4),
        ("try", "try:\n    LABELS = {'a': 'A'}\nexcept RuntimeError:\n    pass", 2),
        ("except", "try:\n    run()\nexcept RuntimeError:\n    LABELS = {'a': 'A'}", 4),
        ("except-star", "try:\n    run()\nexcept* RuntimeError:\n    LABELS = {'a': 'A'}", 4),
        ("try-else", "try:\n    run()\nexcept RuntimeError:\n    pass\nelse:\n    LABELS = {'a': 'A'}", 6),
        ("finally", "try:\n    run()\nfinally:\n    LABELS = {'a': 'A'}", 4),
        ("nested", "if enabled:\n    try:\n        LABELS = {'a': 'A'}\n    finally:\n        pass", 3),
        ("list", "if enabled:\n    VALUES = [1, 2]", 2),
        ("set", "if enabled:\n    KINDS = {'a', 'b'}", 2),
    ]:
        with subtests.test(case):
            findings = PreferImmutableModuleConstant().check(Path("service.py"), source)
            assert len(findings) == 1
            assert findings[0].line == line


def test_module_conditionals_preserve_final_and_mutation_exclusions(subtests: pytest.Subtests) -> None:
    for case, source in [
        ("annotated-branch", "if enabled:\n    LABELS: Final[dict[str, str]] = {'a': 'A'}"),
        ("prior-annotation", "LABELS: Final[dict[str, str]]\nif enabled:\n    LABELS = {'a': 'A'}"),
        ("branch-annotation", "if enabled:\n    LABELS: Final[dict[str, str]]\n    LABELS = {'a': 'A'}"),
        ("factory-final", "try:\n    LABELS: Final = dict.fromkeys(keys)\nexcept RuntimeError:\n    pass"),
        ("mutation", "if enabled:\n    VALUES = [1]\n    VALUES.append(2)"),
        ("escape", "if enabled:\n    LABELS = {'a': 'A'}\n    consume(LABELS)"),
        ("alternative-bindings", "if enabled:\n    VALUES = [1]\nelse:\n    VALUES = [2]"),
        ("reassignment", "VALUES = [1]\nif enabled:\n    VALUES = [2]"),
        ("chained-alias", "if enabled:\n    A = B = [1]\nB.append(2)"),
        ("function-scope", "if enabled:\n    def build():\n        VALUES = [1]"),
        ("class-scope", "if enabled:\n    class Config:\n        VALUES = [1]"),
        ("loop-out-of-scope", "if enabled:\n    for item in items:\n        VALUES = [1]"),
    ]:
        with subtests.test(case):
            assert (
                PreferImmutableModuleConstant().check(Path("service.py"), "from typing import Final\n" + source) == []
            )


@pytest.mark.parametrize("value", ["dict.fromkeys(keys)", "dict.fromkeys(('a', 'b'), 'A')"])
def test_reports_nonempty_fromkeys_dictionary_constants(value: str) -> None:
    findings = PreferImmutableModuleConstant().check(Path("service.py"), f"LABELS = {value}")
    assert len(findings) == 1
    assert "Final[dict" in findings[0].message


def test_fromkeys_preserves_empty_shadowed_mutated_and_final_exclusions(subtests: pytest.Subtests) -> None:
    for source in [
        "LABELS = dict.fromkeys(())",
        "LABELS = dict.fromkeys([], 'A')",
        "LABELS = dict.fromkeys({})",
        "LABELS = dict.fromkeys('')",
        "LABELS = dict.fromkeys(b'')",
        "LABELS = dict.fromkeys()",
        "LABELS = dict.fromkeys(*keys)",
        "LABELS = dict.fromkeys(keys=keys)",
        "from custom import dict\nLABELS = dict.fromkeys(keys)",
        "from custom import *\nLABELS = dict.fromkeys(keys)",
        "if enabled:\n    dict = custom\nLABELS = dict.fromkeys(keys)",
        "LABELS = dict.fromkeys(keys)\nLABELS.update(extra)",
        "LABELS = dict.fromkeys(keys)\nconsume(LABELS)",
        "from typing import Final\nLABELS: Final = dict.fromkeys(keys)",
    ]:
        with subtests.test(source=source):
            assert PreferImmutableModuleConstant().check(Path("service.py"), source) == []


def test_conditional_final_lookalike_still_warns() -> None:
    source = "from custom import Final\nif enabled:\n    LABELS: Final = {'a': 'A'}"
    assert len(PreferImmutableModuleConstant().check(Path("service.py"), source)) == 1


@pytest.mark.parametrize("mutated", [False, True])
def test_deep_class_union_preserves_actual_module_constant_mutation(mutated: bool) -> None:
    annotation = " | ".join(["str"] * 3001 + ["None"])
    source = f"LABELS = {{'a': 'A'}}\nclass Model:\n    payload: {annotation}\n"
    if mutated:
        source += "LABELS['b'] = 'B'\n"
    assert len(PreferImmutableModuleConstant().check(Path("service.py"), source)) == int(not mutated)


def test_mutable_binary_collection_expressions(subtests: pytest.Subtests) -> None:
    for source, expected in [
        ("MERGED = {'a': 1} | {'b': 2}", 1),
        ("MERGED = {} | {'b': 2}", 1),
        ("MERGED = {} | {}", 0),
        ("ROLES = {'a'} | {'b'}", 1),
        ("ROLES = {'a', 'b'} - {'b'}", 1),
        ("ROLES = {'a', 'b'} & {'b'}", 1),
        ("ROLES = {'a'} ^ {'b'}", 1),
        ("ITEMS = ['a'] + ['b']", 1),
        ("ITEMS = [] + ['b']", 1),
        ("ITEMS = [] + []", 0),
        ("ZEROS = [0] * 4", 1),
        ("ZEROS = 4 * [0]", 1),
        ("ZEROS = [0] * 0", 0),
        ("ZEROS = [] * 4", 0),
        ("from typing import Final\nMERGED: Final = {'a': 1} | {'b': 2}", 0),
        ("MERGED = {'a': 1} | {'b': 2}\nMERGED['c'] = 3", 0),
        ("ROLES = {'a'} | BASE_ROLES", 1),
        ("ROLES = {'a'} - BASE_ROLES", 1),
        ("MERGED = {'a': 1} | BASE", 1),
        ("MERGED = {} | BASE", 1),
        ("ROLES = BASE_ROLES | {'a'}", 0),
        ("ROLES = frozenset({'a'}) | {'b'}", 0),
        ("ITEMS = ['a'] + BASE_ITEMS", 0),
    ]:
        with subtests.test(source=source, expected=expected):
            assert len(PreferImmutableModuleConstant().check(Path("service.py"), source)) == expected


def test_reports_collections_built_by_expressions(subtests: pytest.Subtests) -> None:
    for source, expected in [
        ("NAMES = sorted(runtime_names)", 1),
        ("NAMES = sorted(runtime_names, key=str.lower)", 1),
        ("NAMES = sorted(first) + sorted(second)", 1),
        ("NAMES = tuple(sorted(runtime_names))", 0),
        ("NAMES = sorted(runtime_names)\nNAMES.append('a')", 0),
        ("from custom import sorted\nNAMES = sorted(runtime_names)", 0),
        ("WORDS = 'zero one two'.split()", 1),
        ("WORDS = 'zero,one'.rsplit(',')", 1),
        ("WORDS = b'zero\\none'.splitlines()", 1),
        ("WORDS = tuple('zero one'.split())", 0),
        ("WORDS = ''.split()", 0),
        ("WORDS = series.split()", 0),
        ("WORDS = 'zero one'.partition(' ')", 0),
        ("ROLES = ['a'] if enabled else ['b']", 1),
        ("ROLES = ['a'] if enabled else []", 1),
        ("LABELS = {'a': 'A'} if enabled else {}", 1),
        ("ROLES = [] if enabled else []", 0),
        ("ROLES = ['a'] if enabled else None", 0),
        ("ROLES = ['a'] if enabled else ('b',)", 0),
        ("from typing import Final\nROLES: Final = ['a'] if enabled else ['b']", 0),
    ]:
        with subtests.test(source=source, expected=expected):
            assert len(PreferImmutableModuleConstant().check(Path("service.py"), source)) == expected


@pytest.mark.parametrize(
    "source",
    [
        "OPTIONS = {'a': 'A'}\nconsume(OPTIONS if enabled else None)",
        "OPTIONS = {'a': 'A'}\nconsume(overrides or OPTIONS)",
        "VALUES = [1]\ndef mutate():\n    alias = VALUES if enabled else other\n    alias.append(2)",
    ],
    ids=["conditional-argument", "fallback-argument", "conditional-alias"],
)
def test_constants_escaping_through_a_choice_are_clean(source: str) -> None:
    assert PreferImmutableModuleConstant().check(Path("service.py"), source) == []


def test_calls_that_only_read_a_constant_do_not_hide_it(subtests: pytest.Subtests) -> None:
    for use, expected in [
        ("names = list(map(str.upper, VALUES))", 1),
        ("names = list(filter(None, VALUES))", 1),
        ("pairs = list(zip(names, VALUES, strict=True))", 1),
        ("text = '|'.join(VALUES)", 1),
        ("text = '|'.join(map(re.escape, VALUES))", 1),
        ("blank = dict.fromkeys(VALUES)", 1),
        ("extra = names.union(VALUES)", 1),
        ("known = model.fields_set.intersection(VALUES)", 1),
        ("LABELS = MappingProxyType({**VALUES, 'b': 'B'})", 1),
        ("consume({**VALUES, 'b': 'B'})", 1),
        ("consume({'nested': VALUES})", 0),
        ("consume({**(VALUES if enabled else {}), 'b': 'B'})", 1),
        ("consume({**(overrides or VALUES)})", 1),
        ("consume({**{'nested': VALUES}})", 0),
        ("consume({**({'nested': VALUES} if enabled else {})})", 0),
        ("consume({**(extra or {'nested': VALUES})})", 0),
        ("def run():\n    body = {**({'nested': VALUES} if on else {})}\n    body['nested'].clear()", 0),
        ("list(map(mutate, [VALUES]))", 0),
        ("blank = dict.fromkeys(names, VALUES)", 0),
        ("path.join(VALUES)", 0),
        ("from custom import map\nmap(mutate, VALUES)", 0),
        ("from custom import dict\ndict.fromkeys(VALUES)", 0),
        ("def run(zip):\n    zip(VALUES)", 0),
    ]:
        source = f"VALUES = {{'a': 'A'}}\n{use}\n"
        with subtests.test(use=use, expected=expected):
            assert len(PreferImmutableModuleConstant().check(Path("service.py"), source)) == expected


def test_dictionary_message_recommends_a_read_only_mapping_first() -> None:
    [finding] = PreferImmutableModuleConstant().check(Path("service.py"), "LABELS = {'a': 'A'}")
    assert finding.message.index("Final[Mapping[K, V]]") < finding.message.index("Final[dict[K, V]]")


def test_long_operator_chain_does_not_repeat_operand_checks() -> None:
    source = "ROLES = {'a'}" + " | OTHER" * 200
    assert len(PreferImmutableModuleConstant().check(Path("service.py"), source)) == 1
