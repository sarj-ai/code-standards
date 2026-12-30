from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_repeated_string_literal import NoRepeatedStringLiteral


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic, RuleExample

_LONG_SQL = "\n                SELECT id, name, created_at FROM organization\n            "
assert len(_LONG_SQL) >= 40


def _check(source: str, filename: str = "module.py") -> list[Diagnostic]:
    return NoRepeatedStringLiteral().check(Path(filename), source)


_PUBLIC_EXAMPLES = {
    name: example for name, example in NoRepeatedStringLiteral.public_examples().items() if len(example.files) == 1
}


@pytest.mark.parametrize("example", tuple(_PUBLIC_EXAMPLES.values()), ids=tuple(_PUBLIC_EXAMPLES))
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:
    assert len(_check(example.focus_source, str(example.focus_path))) == example.expected_count


@pytest.mark.parametrize("example", tuple(_PUBLIC_EXAMPLES.values()), ids=tuple(_PUBLIC_EXAMPLES))
def test_deep_annotation_preserves_literal_scope_examples(example: RuleExample) -> None:
    annotation = " | ".join(["str"] * 3001 + ["None"])
    source = f"{example.focus_source}\nclass AnnotationCarrier:\n    payload: {annotation}\n"
    assert len(_check(source, str(example.focus_path))) == example.expected_count


def test_flags_structured_sql_repeated_across_functions():
    src = f'''
def insert():
    return """{_LONG_SQL}"""

def fetch():
    return """{_LONG_SQL}"""

def upsert():
    return """{_LONG_SQL}"""
'''
    diags = _check(src)
    assert len(diags) == 2
    assert diags[0].code == "SARJ024"
    assert all(diagnostic.severity is Severity.ERROR for diagnostic in diags)
    assert "first use at line 3" in diags[0].message


def test_flags_each_repeat_beyond_the_first():
    src = f'''
A = 0
def a():
    return """{_LONG_SQL}"""
def b():
    return """{_LONG_SQL}"""
def c():
    return """{_LONG_SQL}"""
'''
    diags = _check(src)
    assert len(diags) == 2


def test_two_distinct_functions_is_enough():
    two = f'''
def a():
    return """{_LONG_SQL}"""
def b():
    return """{_LONG_SQL}"""
'''
    assert len(_check(two)) == 1
    three = f'''
def a():
    return """{_LONG_SQL}"""
def b():
    return """{_LONG_SQL}"""
def c():
    return """{_LONG_SQL}"""
'''
    assert len(_check(three)) == 2


def test_does_not_couple_long_identifiers_without_canonical_owner():
    constraint = "custom_scenario_organization_id_name_key"
    assert len(constraint) >= 40
    src = f"""
class Store:
    def upsert(self):
        return "{constraint}"
    def update(self):
        return "{constraint}"
    def delete(self):
        return "{constraint}"
"""
    assert _check(src) == []


def test_allows_single_occurrence():
    src = f'def x():\n    return """{_LONG_SQL}"""\n'
    assert _check(src) == []


def test_allows_repeated_short_literal():
    src = """
def a():
    return "utf-8"
def b():
    return "utf-8"
"""
    assert _check(src) == []


def test_ignores_unstructured_prose_across_functions():
    msg = "Phone number must contain only digits and an optional leading plus sign"
    assert len(msg) >= 40
    src = f"""
def a():
    raise ValueError("{msg}")
def b():
    raise ValueError("{msg}")
"""
    assert _check(src) == []


def test_ignores_coincidental_error_message_pair_same_function():
    shared = "The AI generated an invalid response format. Please try again."
    src = f"""
def get_user_error_message(code):
    return {{
        "JSON_PARSE_ERROR": "{shared}",
        "VALIDATION_FAILED": "{shared}",
    }}[code]
"""
    assert _check(src) == []


def test_ignores_lowercase_from_in_prose():
    prose = "Extract success criteria from the system prompt and evaluate them"
    assert len(prose) >= 40
    src = f"""
def a():
    return "{prose}"
def b():
    return "{prose}"
"""
    assert _check(src) == []


def test_ignores_same_function_duplicate():
    src = f'''
def only_here():
    first = """{_LONG_SQL}"""
    second = """{_LONG_SQL}"""
    return first, second
'''
    assert _check(src) == []


def test_ignores_module_level_only_duplicate():
    src = f'''
A = """{_LONG_SQL}"""
B = """{_LONG_SQL}"""
'''
    assert _check(src) == []


def test_allows_repeated_fstring_fragments():
    src = """
def a(x):
    return f"SELECT * FROM task WHERE organization_id = {x} AND status = 'x'"

def b(x):
    return f"SELECT * FROM task WHERE organization_id = {x} AND status = 'x'"
"""
    assert _check(src) == []


def test_flags_repeated_format_template_across_functions():
    template = "SELECT {fields} FROM task WHERE organization_id = %(org)s"
    src = f"""
def get():
    return "{template}".format(fields="id")

def list_all():
    return "{template}".format(fields="id, status")

def count():
    return "{template}".format(fields="count(*)")
"""
    assert len(_check(src)) == 2


def test_excludes_function_docstrings():
    doc = "SELECT id, name, created_at FROM organization WHERE active = true"
    src = f'''
def a():
    """{doc}"""

def b():
    """{doc}"""
'''
    assert _check(src) == []


def test_module_and_class_docstrings_do_not_add_occurrences():
    src = f'''"""{_LONG_SQL}"""
class Store:
    """{_LONG_SQL}"""

def a():
    return """{_LONG_SQL}"""

def b():
    return """{_LONG_SQL}"""
'''
    diags = _check(src)
    assert len(diags) == 1


def test_excludes_description_scaffolding_across_functions():
    desc = "Tool identifier. Valid values: transfer-to-human, end-call, custom-api"
    src = f"""
def a():
    return Field(description="{desc}")

def b():
    return Field(description="{desc}")
"""
    assert _check(src) == []


def test_excludes_examples_scaffolding_across_functions():
    src = f"""
def a():
    return Field(examples=["{_LONG_SQL}"])

def b():
    return Field(examples=["{_LONG_SQL}"])
"""
    assert _check(src) == []


def test_excludes_title_and_summary_scaffolding_across_functions():
    text = "SELECT id FROM organization ORDER BY created_at DESC"
    src = f"""
def a():
    return Field(title="{text}")

def b():
    return Field(title="{text}")

def c():
    return Field(summary="{text}")

def d():
    return Field(summary="{text}")
"""
    assert _check(src) == []


def test_skips_test_files_and_conftest():
    src = f'''
def a():
    return """{_LONG_SQL}"""
def b():
    return """{_LONG_SQL}"""
'''
    assert _check(src, filename="test_module.py") == []
    assert _check(src, filename="conftest.py") == []
    assert _check(src, filename="tests/factories.py") == []


def test_skips_generated_files_by_header_and_path():
    src = f'''
def a():
    return """{_LONG_SQL}"""
def b():
    return """{_LONG_SQL}"""
'''
    assert _check(f"# Code generated by protoc. DO NOT EDIT.\n{src}") == []
    assert _check(src, filename="src/generated/client.py") == []


def test_syntax_error_returns_no_diagnostics():
    assert _check("def broken(:\n") == []


def test_message_previews_are_truncated():
    long_value = "SELECT " + "x" * 120 + " FROM organization"
    src = f"""
def a():
    return "{long_value}"
def b():
    return "{long_value}"
def c():
    return "{long_value}"
"""
    diags = _check(src)
    assert len(diags) == 2
    assert "x" * 41 not in diags[0].message


def test_flags_newline_sql_across_two_methods():
    src = f'''
class Store:
    def a(self):
        return """{_LONG_SQL}"""
    def b(self):
        return """{_LONG_SQL}"""
    def c(self):
        return """{_LONG_SQL}"""
'''
    assert len(_check(src)) == 2


def test_does_not_couple_dotted_identifiers_across_functions():
    ident = "organization.custom_scenario.name_index.key_x"
    assert len(ident) >= 40
    src = f"""
def a():
    return "{ident}"
def b():
    return "{ident}"
def c():
    return "{ident}"
"""
    assert _check(src) == []


def test_flags_long_route_template_across_functions():
    route = "/api/v2/organizations/{organization_id}/memberships"
    assert len(route) >= 40
    src = f"""\
def get_memberships():
    return "{route}"

def replace_memberships():
    return "{route}"
"""
    assert len(_check(src)) == 1


def test_route_like_prose_with_whitespace_is_not_structured():
    text = "/api routes are intentionally described here for callers"
    assert len(text) >= 40
    src = f"""\
def first():
    return "{text}"

def second():
    return "{text}"
"""
    assert _check(src) == []


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("/" * 45, id="punctuation-divider"),
        pytest.param("a" * 39, id="identifier-below-length-floor"),
    ],
)
def test_unstructured_or_short_value_is_not_flagged(value: str):
    src = f"""\
def first():
    return "{value}"

def second():
    return "{value}"
"""
    assert _check(src) == []


def test_flags_lambda_bodies_in_two_functions():
    src = f'''
def a():
    return (lambda: """{_LONG_SQL}""")()
def b():
    return (lambda: """{_LONG_SQL}""")()
def c():
    return (lambda: """{_LONG_SQL}""")()
'''
    assert len(_check(src)) == 2


def test_flags_nested_function_versus_outer_body():
    src = f'''
def outer():
    def inner():
        return """{_LONG_SQL}"""
    return inner, """{_LONG_SQL}"""
def sibling():
    return """{_LONG_SQL}"""
'''
    assert len(_check(src)) == 2


def test_flags_two_module_level_lambdas():
    src = f'''
f = lambda: """{_LONG_SQL}"""
g = lambda: """{_LONG_SQL}"""
'''
    assert len(_check(src)) == 1


def test_scaffolding_exclusion_is_per_occurrence_not_per_value():
    text = "SELECT id FROM organization ORDER BY created_at DESC"
    src = f"""
def a():
    return Field(description="{text}")
def b():
    return "{text}"
def c():
    return "{text}"
def d():
    return "{text}"
"""
    assert len(_check(src)) == 2


def test_scaffolding_copy_plus_single_plain_copy_is_not_flagged():
    text = "SELECT id FROM organization ORDER BY created_at DESC"
    src = f"""
def a():
    return Field(description="{text}")
def b():
    return "{text}"
"""
    assert _check(src) == []


def test_length_alone_is_insufficient_without_structure():
    unstructured = "SomeMixedCaseThingWithoutSpacesFortyPlusXX"
    assert len(unstructured) >= 40
    src = f"""
def a():
    return "{unstructured}"
def b():
    return "{unstructured}"
"""
    assert _check(src) == []


def test_identifier_at_length_floor_is_not_structured_by_itself():
    ident40 = "a" * 40
    src = f"""
def a():
    return "{ident40}"
def b():
    return "{ident40}"
def c():
    return "{ident40}"
"""
    assert _check(src) == []


def test_module_level_plus_single_function_should_not_flag():
    src = f'''
A = """{_LONG_SQL}"""
def f():
    return """{_LONG_SQL}"""
'''
    assert _check(src) == []


_FORWARD_REF = "pkg.subpkg.models.orders.line_item_snapshot"
assert len(_FORWARD_REF) >= 40


def test_excludes_doc_metadata_in_parameter_annotations():
    src = f'''
def get(response_model: Annotated[str, Doc("""{_LONG_SQL}""")] = None): ...
def put(response_model: Annotated[str, Doc("""{_LONG_SQL}""")] = None): ...
def post(response_model: Annotated[str, Doc("""{_LONG_SQL}""")] = None): ...
'''
    assert _check(src) == []


def test_excludes_deprecated_metadata_in_parameter_annotations():
    src = f'''
def query(regex: Annotated[str, deprecated("""{_LONG_SQL}""")] = None): ...
def header(regex: Annotated[str, deprecated("""{_LONG_SQL}""")] = None): ...
'''
    assert _check(src) == []


def test_excludes_annotated_metadata_under_dotted_typing_alias():
    src = f'''
def a(x: typing.Annotated[str, Doc("""{_LONG_SQL}""")] = None): ...
def b(x: typing.Annotated[str, Doc("""{_LONG_SQL}""")] = None): ...
'''
    assert _check(src) == []


def test_excludes_annotated_metadata_in_return_annotations():
    src = f'''
def a() -> Annotated[str, Doc("""{_LONG_SQL}""")]: ...
def b() -> Annotated[str, Doc("""{_LONG_SQL}""")]: ...
'''
    assert _check(src) == []


def test_excludes_annotated_metadata_in_variable_annotations():
    src = f'''
def a():
    x: Annotated[str, Doc("""{_LONG_SQL}""")] = ""
def b():
    x: Annotated[str, Doc("""{_LONG_SQL}""")] = ""
'''
    assert _check(src) == []


def test_excludes_annotated_metadata_in_module_type_aliases():
    src = f'''
First = Annotated[str, Doc("""{_LONG_SQL}""")]
Second = Annotated[str, Doc("""{_LONG_SQL}""")]

def a():
    return """{_LONG_SQL}"""
'''
    assert _check(src) == []


def test_excludes_string_forward_reference_annotations():
    src = f"""
def a(x: "{_FORWARD_REF}"): ...
def b(x: "{_FORWARD_REF}"): ...
"""
    assert _check(src) == []


def test_annotation_guard_does_not_exempt_the_same_value_used_at_runtime():
    src = f'''
def a(x: Annotated[str, Doc("""{_LONG_SQL}""")] = None):
    return """{_LONG_SQL}"""
def b():
    return """{_LONG_SQL}"""
'''
    assert len(_check(src)) == 1


def test_annotation_guard_does_not_exempt_parameter_defaults():
    src = f'''
def a(sql: Annotated[str, Doc("doc")] = """{_LONG_SQL}"""): ...
def b(sql: Annotated[str, Doc("doc")] = """{_LONG_SQL}"""): ...
'''
    assert len(_check(src)) == 1


def test_runtime_forward_ref_string_does_not_imply_shared_ownership():
    src = f"""
def a():
    return "{_FORWARD_REF}"
def b():
    return "{_FORWARD_REF}"
"""
    assert _check(src) == []


def test_uppercase_sql_keyword_in_prose_does_not_flag():
    prose = "Please choose one option FROM the menu list below now"
    assert len(prose) >= 40
    src = f"""
def a():
    return "{prose}"
def b():
    return "{prose}"
def c():
    return "{prose}"
"""
    assert _check(src) == []


# Cross-package parity with the TS twin                                        # (`packages/typescript/src/rules/no-repeated-string-literal.ts`).


def test_exactly_two_occurrences_in_two_functions_fires():
    src = f'''
def submit_financial_info():
    return """{_LONG_SQL}"""

def submit_legal_info():
    return """{_LONG_SQL}"""
'''
    diags = _check(src)
    assert len(diags) == 1
    assert diags[0].code == "SARJ024"


def test_two_occurrences_inside_one_function_does_not_fire():
    src = f'''
def only_one():
    a = """{_LONG_SQL}"""
    b = """{_LONG_SQL}"""
    return a, b
'''
    assert _check(src) == []


def test_reuses_unique_public_module_constant_from_one_function():
    src = f'''QUERY = """{_LONG_SQL}"""

def load():
    return execute("""{_LONG_SQL}""")
'''
    [diagnostic] = _check(src)
    assert diagnostic.line == 6
    assert "`QUERY`" in diagnostic.message
    assert "reuse the canonical constant" in diagnostic.message


def test_annotated_public_module_constant_is_canonical():
    src = f'''QUERY: Final[str] = """{_LONG_SQL}"""

def load():
    return execute("""{_LONG_SQL}""")
'''
    [diagnostic] = _check(src)
    assert diagnostic.line == 6
    assert "`QUERY`" in diagnostic.message


def test_later_constant_is_not_recommended_to_an_earlier_function():
    src = f'''def load():
    return execute("""{_LONG_SQL}""")

QUERY = """{_LONG_SQL}"""
'''
    assert _check(src) == []


def test_every_function_copy_reuses_the_canonical_constant():
    src = f'''QUERY = """{_LONG_SQL}"""

def one():
    return execute("""{_LONG_SQL}""")

def two():
    return execute("""{_LONG_SQL}""")
'''
    diagnostics = _check(src)
    assert [diagnostic.line for diagnostic in diagnostics] == [6, 11]
    assert all("`QUERY`" in diagnostic.message for diagnostic in diagnostics)


@pytest.mark.parametrize("name", ["query", "Query", "QUERY_"])
def test_non_public_or_non_upper_snake_binding_is_not_canonical(name: str):
    src = f'''{name} = """{_LONG_SQL}"""

def load():
    return execute("""{_LONG_SQL}""")
'''
    assert _check(src) == []


def test_private_uppercase_module_constant_is_canonical():
    src = f'''_QUERY = """{_LONG_SQL}"""

def load():
    return execute("""{_LONG_SQL}""")
'''
    [diagnostic] = _check(src)
    assert "`_QUERY`" in diagnostic.message


def test_rebound_module_constant_is_not_recommended():
    src = f'''QUERY = """{_LONG_SQL}"""  # noqa: S608 -- builds the analyzer fixture
QUERY = object()

def load():
    return execute("""{_LONG_SQL}""")
'''
    assert _check(src) == []


def test_lowercase_complete_sql_is_structured():
    sql = "select id, name, created_at from organization where active = true"
    src = f"""def first():
    return "{sql}"

def second():
    return "{sql}"
"""
    assert len(_check(src)) == 1


def test_multiline_prose_is_not_structured_by_newline_alone():
    prose = "This is a deliberately long sentence.\nIt remains ordinary user-facing prose."
    src = f"""def first():
    return {prose!r}

def second():
    return {prose!r}
"""
    assert _check(src) == []


@pytest.mark.parametrize("filename", ["thing_test.py", "test/queries.py", "fixtures/queries.py", "migrations/v1.py"])
def test_skips_test_fixture_and_migration_paths(filename: str):
    src = f'''def first():
    return """{_LONG_SQL}"""
def second():
    return """{_LONG_SQL}"""
'''
    assert _check(src, filename=filename) == []


def test_match_case_literals_do_not_receive_constant_advice():
    value = "/api/v2/organizations/{organization_id}/memberships"
    src = f"""def first(subject):
    match subject:
        case "{value}":
            return 1

def second(subject):
    match subject:
        case "{value}":
            return 2
"""
    assert _check(src) == []


def test_ambiguous_canonical_constant_names_are_not_guessed():
    src = f'''QUERY = """{_LONG_SQL}"""
FALLBACK_QUERY = """{_LONG_SQL}"""

def load():
    return execute("""{_LONG_SQL}""")
'''
    assert _check(src) == []


def test_constant_inside_control_flow_is_not_a_module_canonical():
    src = f'''if enabled:
    QUERY = """{_LONG_SQL}"""

def load():
    return execute("""{_LONG_SQL}""")
'''
    assert _check(src) == []


def test_class_constant_is_not_a_module_canonical():
    src = f'''class Queries:
    QUERY = """{_LONG_SQL}"""

def load():
    return execute("""{_LONG_SQL}""")
'''
    assert _check(src) == []


def test_unstructured_public_constant_does_not_arm_reuse():
    value = "a deliberately long but otherwise ordinary prose sentence here"
    assert len(value) >= 40
    src = f"""MESSAGE = "{value}"

def load():
    return emit("{value}")
"""
    assert _check(src) == []


_RULE = "no-repeated-structured-string-literal"
_LOCK = "SELECT state, total FROM orders WHERE id = %s AND shop_id = %s FOR UPDATE"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "shop"
    _write(root, "pyproject.toml", "[project]\nname = 'shop'\nversion = '0.1.0'\n")
    _write(root, "app/__init__.py", "")
    return root


def _write(root: Path, name: str, source: str) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return path


def _query(literal: str) -> str:
    return f"def run(cursor, order, shop):\n    cursor.execute({literal})\n"


def test_warns_on_each_module_that_writes_the_same_statement(project: Path) -> None:
    first = _write(project, "app/orders.py", _query(repr(_LOCK)))
    second = _write(project, "app/refunds.py", "import json\n\n\n" + _query(repr(_LOCK)))
    findings = analyze([_RULE], [first, second])
    assert [(found.path.name, found.line, found.col, found.severity) for found in findings] == [
        ("orders.py", 2, 20, Severity.WARNING),
        ("refunds.py", 5, 20, Severity.WARNING),
    ]
    assert "is also written at refunds.py:5" in findings[0].message


def test_finds_the_copy_in_an_unselected_module(project: Path) -> None:
    _write(project, "app/orders.py", _query(repr(_LOCK)))
    second = _write(project, "app/refunds.py", _query(repr(_LOCK)))
    [found] = analyze([_RULE], [second])
    assert "is also written at orders.py:2" in found.message


@pytest.mark.parametrize(
    "copy",
    [
        pytest.param(
            '"""\n    SELECT state, total\n    FROM orders\n    WHERE id = %s AND shop_id = %s\n    FOR UPDATE;\n"""',
            id="other-line-breaks",
        ),
        pytest.param(
            repr("SELECT state, total FROM orders WHERE id = %(order)s AND shop_id = %(shop)s FOR UPDATE"),
            id="named-values",
        ),
        pytest.param(
            't"SELECT state, total FROM orders WHERE id = {order} AND shop_id = {shop} FOR UPDATE"', id="t-string"
        ),
        pytest.param(
            '"""\n-- one refund at a time\nSELECT state, total FROM orders /* row */ WHERE id = %s AND shop_id = %s FOR UPDATE"""',
            id="comments",
        ),
        pytest.param(
            '"SELECT state, total FROM orders "\n        "WHERE id = %s AND shop_id = %s FOR UPDATE"',
            id="split-literal",
        ),
    ],
)
def test_ignores_how_the_same_statement_is_written(project: Path, copy: str) -> None:
    _write(project, "app/orders.py", _query(repr(_LOCK)))
    assert len(analyze([_RULE], [_write(project, "app/refunds.py", _query(copy))])) == 1


def test_a_module_constant_is_a_copy_too(project: Path) -> None:
    _write(project, "app/orders.py", f"LOCK_ORDER = {_LOCK!r}\n")
    [found] = analyze([_RULE], [_write(project, "app/refunds.py", _query(repr(_LOCK)))])
    assert "is also written at orders.py:1" in found.message


@pytest.mark.parametrize(
    ("source", "copy"),
    [
        pytest.param(repr(_LOCK), repr(_LOCK.replace("FOR UPDATE", "FOR SHARE")), id="other-lock"),
        pytest.param(repr(_LOCK), repr(_LOCK.replace("state, total", "total, state")), id="other-column-order"),
        pytest.param(
            repr("SELECT id, total FROM orders WHERE state = 'open' AND shop_id = %s"),
            repr("SELECT id, total FROM orders WHERE state = 'Open' AND shop_id = %s"),
            id="other-quoted-value",
        ),
        pytest.param(
            repr("SELECT id, total FROM orders WHERE note = 'a  b' AND shop_id = %s"),
            repr("SELECT id, total FROM orders WHERE note = 'a b' AND shop_id = %s"),
            id="spaces-inside-a-quoted-value",
        ),
        pytest.param(
            repr("SELECT total FROM orders WHERE id = %s"),
            repr("SELECT total FROM orders WHERE id = %s"),
            id="one-column-by-one-key",
        ),
        pytest.param(f"f{_LOCK!r}", f"f{_LOCK!r}", id="f-string"),
        pytest.param(
            't"SELECT {columns:q} FROM orders WHERE id = {order} AND shop_id = {shop} FOR UPDATE"',
            't"SELECT {columns:q} FROM orders WHERE id = {order} AND shop_id = {shop} FOR UPDATE"',
            id="t-string-that-inserts-sql",
        ),
        pytest.param(
            'SQL("SELECT id, total FROM {} WHERE id = %s AND shop_id = %s").format(table)',
            'SQL("SELECT id, total FROM {} WHERE id = %s AND shop_id = %s").format(table)',
            id="format-template",
        ),
        pytest.param(f"{_LOCK!r} + tail", f"{_LOCK!r} + tail", id="joined-string"),
        pytest.param(
            repr("Select one of the open orders from the list and set its state"),
            repr("Select one of the open orders from the list and set its state"),
            id="prose",
        ),
    ],
)
def test_ignores_statements_that_are_not_the_same_or_not_whole(project: Path, source: str, copy: str) -> None:
    _write(project, "app/orders.py", _query(source))
    assert analyze([_RULE], [_write(project, "app/refunds.py", _query(copy))]) == []


@pytest.mark.parametrize(
    "name", ["tests/test_orders.py", "app/migrations/orders.py", "scripts/seed_orders.py", "app/generated/orders.py"]
)
def test_ignores_copies_outside_production_modules(project: Path, name: str) -> None:
    other = _write(project, name, _query(repr(_LOCK)))
    assert analyze([_RULE], [_write(project, "app/refunds.py", _query(repr(_LOCK))), other]) == []


def test_ignores_a_docstring(project: Path) -> None:
    _write(project, "app/orders.py", f'def lock(cursor):\n    """{_LOCK}"""\n')
    assert analyze([_RULE], [_write(project, "app/refunds.py", _query(repr(_LOCK)))]) == []


def test_calling_the_module_that_owns_the_statement_is_silent(project: Path) -> None:
    first = _write(project, "app/orders.py", _query(repr(_LOCK)))
    second = _write(
        project, "app/refunds.py", "from app.orders import run\n\n\ndef refund(cursor):\n    run(cursor, 1, 2)\n"
    )
    assert analyze([_RULE], [first, second]) == []


def test_packages_that_nothing_links_may_repeat_a_statement(tmp_path: Path) -> None:
    root = tmp_path / "repository"
    (root / ".git").mkdir(parents=True)
    copies: list[Path] = []
    for package in ("shop", "warehouse"):
        _write(
            root, f"{package}/pyproject.toml", f"[project]\nname = '{package}'\nversion = '0.1.0'\ndependencies = []\n"
        )
        _write(root, f"{package}/{package}/__init__.py", "")
        copies.append(_write(root, f"{package}/{package}/orders.py", _query(repr(_LOCK))))
    assert analyze([_RULE], copies) == []
    _write(
        root,
        "warehouse/pyproject.toml",
        "[project]\nname = 'warehouse'\nversion = '0.1.0'\ndependencies = ['shop']\n",
    )
    assert len(analyze([_RULE], copies)) == 2


def test_a_suppressed_copy_is_silent(project: Path) -> None:
    _write(project, "app/orders.py", _query(repr(_LOCK)))
    second = _write(
        project,
        "app/refunds.py",
        f"def run(cursor):\n    cursor.execute({_LOCK!r})  # sarj-noqa: SARJ024 -- Refunds change this lock on their own.\n",
    )
    assert analyze([_RULE], [second]) == []


def test_repeats_within_a_module_keep_their_own_finding(project: Path) -> None:
    _write(project, "app/orders.py", _query(repr(_LOCK)))
    second = _write(
        project, "app/refunds.py", _query(repr(_LOCK)) + "\n\n" + _query(repr(_LOCK)).replace("run", "again")
    )
    assert [(found.line, found.severity) for found in analyze([_RULE], [second])] == [
        (2, Severity.WARNING),
        (6, Severity.ERROR),
    ]


def _two_queries(first: str, second: str) -> str:
    return _query(first) + "\n\n" + _query(second).replace("run", "again")


_COLUMNS_TEMPLATE = "SELECT {columns} FROM orders WHERE id = %s AND shop_id = %s"
_SPACED_TEMPLATE = _COLUMNS_TEMPLATE.replace(" FROM", "\n    FROM")


@pytest.mark.parametrize(
    ("first", "second"),
    [
        pytest.param(
            repr(_LOCK), f'"""\n    {_LOCK.replace(" FROM", chr(10) + "    FROM")};\n    """', id="line-breaks"
        ),
        pytest.param(repr(_LOCK), repr(_LOCK.replace("id = %s", "id = %(order)s", 1)), id="named-value"),
        pytest.param(repr(_LOCK), repr(_LOCK.replace(" FROM", " /* the order */ FROM")), id="comment"),
        pytest.param(
            repr(_LOCK),
            't"SELECT state, total FROM orders WHERE id = {order} AND shop_id = {shop} FOR UPDATE"',
            id="t-string",
        ),
        pytest.param(
            f"SQL({_COLUMNS_TEMPLATE!r}).format(columns=_COLUMNS)",
            f"SQL({_SPACED_TEMPLATE!r}).format(columns=_COLUMNS)",
            id="format-template-with-equal-arguments",
        ),
    ],
)
def test_warns_when_a_second_function_writes_the_statement_another_way(first: str, second: str) -> None:
    [found] = _check(_two_queries(first, second))
    assert (found.line, found.severity) == (6, Severity.WARNING)
    assert "is already written at line 2" in found.message


@pytest.mark.parametrize(
    ("first", "second"),
    [
        pytest.param(repr(_LOCK), repr(_LOCK.replace(" FOR UPDATE", "  FOR SHARE")), id="other-lock"),
        pytest.param(repr(_LOCK), repr(_LOCK.replace(" FOR UPDATE", " ")), id="one-reads-without-the-lock"),
        pytest.param(repr(_LOCK), repr(_LOCK.replace("shop_id = %s", "shop_id  = 7")), id="fixed-value"),
        pytest.param(
            f"SQL({_COLUMNS_TEMPLATE!r}).format(columns=_COLUMNS)",
            f"SQL({_SPACED_TEMPLATE!r}).format(columns=_SUMMARY_COLUMNS)",
            id="format-template-with-other-arguments",
        ),
        pytest.param(repr(_COLUMNS_TEMPLATE), repr(_SPACED_TEMPLATE), id="template-filled-elsewhere"),
        pytest.param(
            't"SELECT {columns:q} FROM orders WHERE id = {order} AND shop_id = {shop} FOR UPDATE"',
            't"SELECT {columns:q}  FROM orders WHERE id = {order} AND shop_id = {shop} FOR UPDATE"',
            id="t-string-that-inserts-sql",
        ),
        pytest.param(f"f{_LOCK!r}", f"f{_LOCK.replace(' FROM', '  FROM')!r}", id="f-string"),
        pytest.param(
            repr("SELECT total FROM orders WHERE id = %s"),
            repr("SELECT total  FROM orders WHERE id = %s"),
            id="one-column-by-one-key",
        ),
    ],
)
def test_ignores_statements_in_one_module_that_differ_or_are_not_whole(first: str, second: str) -> None:
    assert _check(_two_queries(first, second)) == []


def test_a_quoted_format_field_needs_equal_arguments() -> None:
    template = 'SELECT state, total FROM "{shop}"."orders" WHERE id = %s AND region = %s'
    first, spaced = repr(template), repr(template.replace(" FROM", "  FROM"))
    assert _check(_two_queries(f"{first}.format(shop=_SHOP)", f"{spaced}.format(shop=_OTHER_SHOP)")) == []
    [found] = _check(_two_queries(f"{first}.format(shop=_SHOP)", f"{spaced}.format(shop=_SHOP)"))
    assert found.severity is Severity.WARNING


def test_warns_when_a_function_writes_a_constant_again() -> None:
    [found] = _check(f"LOCK_ORDER = {_LOCK!r}\n\n\n" + _query(repr(_LOCK.replace(" FROM", "  FROM"))))
    assert (found.line, found.severity) == (5, Severity.WARNING)


def test_one_function_and_the_constants_may_repeat_a_statement() -> None:
    spaced = _LOCK.replace(" FROM", "  FROM")
    assert _check(f"def run(cursor):\n    cursor.execute({_LOCK!r})\n    cursor.execute({spaced!r})\n") == []
    assert _check(f"LOCK_ORDER = {_LOCK!r}\nLOCK_REFUND = {spaced!r}\n") == []


def test_an_exact_copy_is_reported_once_beside_one_with_other_spacing() -> None:
    source = _two_queries(repr(_LOCK), repr(_LOCK)) + "\n\n" + _query(repr(_LOCK.replace(" FROM", "  FROM")))
    assert [(found.line, found.severity) for found in _check(source)] == [(6, Severity.ERROR), (10, Severity.WARNING)]


def test_a_scripts_directory_may_write_a_statement_another_way() -> None:
    source = _two_queries(repr(_LOCK), repr(_LOCK.replace(" FROM", "  FROM")))
    assert _check(source, "scripts/seed_orders.py") == []
