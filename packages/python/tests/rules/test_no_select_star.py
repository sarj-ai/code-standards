from pathlib import Path

import pytest

from sarj_python_lint.rule_base import Diagnostic, RuleExample, is_suppressed
from sarj_python_lint.rules.no_select_star import NoSelectStar


def _check(source: str, path: str = "call_store.py") -> list[Diagnostic]:
    return NoSelectStar().check(Path(path), source)


_PUBLIC_EXAMPLES = NoSelectStar.public_examples()


@pytest.mark.parametrize("example", tuple(_PUBLIC_EXAMPLES.values()), ids=tuple(_PUBLIC_EXAMPLES))
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:
    assert len(_check(example.focus_source, str(example.focus_path))) == example.expected_count


def _kept(source: str, path: str = "call_store.py") -> list[Diagnostic]:
    diags = _check(source, path)
    lines = source.splitlines()
    return [d for d in diags if not is_suppressed(lines, d.line, d.code)]


FIRES = {
    "basic": 'q = "SELECT * FROM call WHERE id = %s"\n',
    "qualified_alias": 'q = "SELECT c.* FROM call c"\n',
    "star_with_other_cols": 'q = "SELECT *, extra FROM call"\n',
    "distinct_star": 'q = "SELECT DISTINCT * FROM call"\n',
    "all_star": 'q = "SELECT ALL * FROM call"\n',
    "lowercase": 'q = "select * from call"\n',
    "mixed_case": 'q = "SeLeCt * FrOm call"\n',
    "tab_between": 'q = "SELECT\t* FROM call"\n',
    "triple_quoted_newlines": 'q = """SELECT\n*\nFROM call"""\n',
    "escaped_newline": 'q = "SELECT *\\nFROM call"\n',
    "subquery_star": 'q = "SELECT id FROM (SELECT * FROM call) t"\n',
    "with_cte_then_star": 'q = "WITH x AS (SELECT id FROM a) SELECT * FROM x"\n',
    "insert_select_star": 'q = "INSERT INTO b SELECT * FROM a"\n',
    "union_of_stars": 'q = "SELECT * FROM a UNION SELECT * FROM b"\n',
    "star_before_from_alias": 'q = "SELECT call.* FROM call"\n',
    "fstring_static_prefix": 'q = f"SELECT * FROM call WHERE id = {x}"\n',
    "fstring_from_after_interp": 'q = f"SELECT * FROM {t}"\n',
    "star_then_name_concat": 'q = "SELECT * FROM " + tbl\n',
    "newline_after_select": 'q = "SELECT\\n  * FROM call"\n',
}


@pytest.mark.parametrize("source", FIRES.values(), ids=list(FIRES))
def test_fires_one_diagnostic(source: str):
    assert len(_check(source)) == 1


ALLOWS = {
    "explicit_columns": 'q = "SELECT id, status FROM call WHERE id = %s"\n',
    "count_star": 'q = "SELECT COUNT(*) FROM call"\n',
    "count_distinct": 'q = "SELECT COUNT(DISTINCT org_id) FROM call"\n',
    "exists_select_star": 'q = "SELECT id FROM call c WHERE EXISTS (SELECT * FROM b WHERE b.id = c.b_id)"\n',
    "not_exists_select_star": 'q = "SELECT id FROM a WHERE NOT EXISTS (SELECT * FROM b)"\n',
    "exists_lowercase": 'q = "select id from a where exists (select * from b)"\n',
    "prose_star_no_from": 'msg = "select * everything you want"\n',
    "star_without_from": 'q = "SELECT * , 1"\n',
    "bytes_literal": 'q = b"SELECT * FROM call"\n',
    "block_comment_only": 'q = "/* SELECT * FROM call */ SELECT id FROM call"\n',
    "line_comment_only": 'q = "SELECT id FROM call -- SELECT * FROM x"\n',
    "mysql_hash_comment_only": 'q = "SELECT id FROM call # SELECT * FROM x"\n',
    "empty_string": 'q = ""\n',
    "unicode_columns": 'q = "SELECT naïve, café FROM call"\n',
    "prose_no_query_shape": 'msg = "This report is distinct from the last one."\n',
    "identifier_named_from": 'label = "star rating"\n',
}


@pytest.mark.parametrize("source", ALLOWS.values(), ids=list(ALLOWS))
def test_does_not_fire(source: str):
    assert _check(source) == []


@pytest.mark.parametrize(
    "source",
    [
        'q = (\n  "SELECT * "\n  "FROM call WHERE id = %s"\n)\n',
        'q = "SELECT * " + "FROM call WHERE id = %s"\n',
        'q = "SELECT * " "FROM call"\n',
    ],
    ids=["implicit_adjacent_multiline", "explicit_plus_concat", "implicit_adjacent_inline"],
)
def test_flags_concatenated_queries(source: str):
    assert len(_check(source)) == 1


def test_message_and_code_fields():
    [diag] = _check('q = "SELECT * FROM call"\n')
    assert diag.code == "SARJ021"
    assert "SELECT projection uses a wildcard" in diag.message
    assert "result shape" in diag.message
    assert "sarj-noqa: SARJ021" in diag.message


def test_line_and_col_single():
    [diag] = _check('x = 1\nq = "SELECT * FROM call"\n')
    assert diag.line == 2
    assert diag.col == 5


def test_line_and_col_of_qualified_star():
    [diag] = _check('\n\nquery = "SELECT c.* FROM call c"\n')
    assert diag.line == 3
    assert diag.col == 9


def test_two_violations_sorted_by_line():
    diags = _check('query_a = "SELECT * FROM call"\nquery_b = "SELECT c.* FROM call c"\n')
    assert [(d.line, d.col) for d in diags] == [(1, 11), (2, 11)]


def test_two_violations_same_line_sorted_by_col():
    diags = _check('QUERIES = ("SELECT * FROM a", "SELECT * FROM b")\n')
    assert [(d.line, d.col) for d in diags] == [(1, 12), (1, 31)]


def test_reports_all_violations_in_file():
    src = (
        'query_a = "SELECT * FROM call"\n'
        'query_b = "SELECT id FROM call"\n'
        'query_c = "SELECT x.* FROM call x"\n'
        'query_d = "SELECT COUNT(*) FROM call"\n'
    )
    diags = _check(src)
    assert [d.line for d in diags] == [1, 3]


def test_outer_star_fires_while_inner_exists_exempt():
    src = 'q = "SELECT * FROM a WHERE EXISTS (SELECT * FROM b)"\n'
    diags = _check(src)
    assert len(diags) == 1


def test_earlier_exists_does_not_exempt_later_in_subquery_star():
    src = 'q = "SELECT id FROM a WHERE EXISTS (SELECT 1 FROM b) OR x IN (SELECT * FROM d)"\n'
    assert len(_check(src)) == 1


@pytest.mark.parametrize("path", ["call_store.py", "stores/call.py"])
def test_store_file_flagged(path: str):
    assert len(_check('q = "SELECT * FROM call"\n', path=path)) == 1


@pytest.mark.parametrize("path", ["app/views.py", "blog.py", "django/db/models/sql/compiler.py"])
def test_sql_literals_outside_store_modules_are_still_flagged(path: str):
    assert len(_check('q = "SELECT * FROM call"\n', path=path)) == 1


@pytest.mark.parametrize("path", ["tests/query_fixture.py", "test_query.py", "generated/client.py"])
def test_non_production_files_are_excluded(path: str):
    assert _check('q = "SELECT * FROM call"\n', path=path) == []


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ('q = "SELECT * FROM call"  # sarj-noqa\n', 1),
        ('q = "SELECT * FROM call"  # sarj-noqa: SARJ021\n', 0),
        ('q = "SELECT * FROM call"  # sarj-noqa: SARJ020, SARJ021\n', 0),
    ],
    ids=["bare", "exact_code", "multi_code"],
)
def test_respects_only_scoped_noqa(source: str, expected: int):
    assert len(_kept(source)) == expected


def test_wrong_noqa_code_not_suppressed():
    src = 'q = "SELECT * FROM call"  # sarj-noqa: SARJ020\n'
    assert len(_kept(src)) == 1


@pytest.mark.parametrize(
    "source",
    ["", "   \n\t\n", "# only a comment\n", "x = 1 + 2\n", 'name = "no sql here"\n'],
    ids=["empty", "whitespace", "comment_only", "no_strings", "plain_string"],
)
def test_boundary_inputs_return_empty(source: str):
    assert _check(source) == []


@pytest.mark.parametrize(
    "source",
    ["def (:\n", "q = 'SELECT * FROM call\n", "class A(:\n    pass\n"],
    ids=["bad_def", "unterminated_string", "bad_class"],
)
def test_syntax_error_returns_empty(source: str):
    assert _check(source) == []


def test_schema_qualified_star_should_fire():
    assert len(_check('q = "SELECT public.call.* FROM call"\n')) == 1


NEW_ALLOWS = {
    "arithmetic_star_multiply": 'q = "SELECT price * quantity FROM orders"\n',
    "star_in_sql_string_literal": "q = \"SELECT id FROM call WHERE note = '*'\"\n",
    "two_exists_both_exempt": 'q = "SELECT id FROM a WHERE EXISTS(SELECT * FROM b) AND EXISTS(SELECT * FROM c)"\n',
    "concat_reconstructs_count_star": 'q = "SELECT COUNT(" + "*) FROM call"\n',
    "count_star_then_arithmetic": 'q = "SELECT COUNT(*), price * qty FROM call"\n',
}


@pytest.mark.parametrize("source", NEW_ALLOWS.values(), ids=list(NEW_ALLOWS))
def test_new_does_not_fire(source: str):
    assert _check(source) == []


NEW_FIRES = {
    "star_split_before_star": 'q = "SELECT " + "* FROM call"\n',
    "star_split_after_star": 'q = "SELECT *" + " FROM call"\n',
    "mod_format_inner_constant": 'q = "SELECT * FROM %s" % tbl\n',
    "numeric_suffixed_alias_star": 'q = "SELECT t1.* FROM call t1"\n',
    "underscore_alias_star": 'q = "SELECT _c.* FROM call _c"\n',
}


@pytest.mark.parametrize("source", NEW_FIRES.values(), ids=list(NEW_FIRES))
def test_new_fires_one_diagnostic(source: str):
    assert len(_check(source)) == 1


def test_earlier_exists_does_not_exempt_later_real_star_in_union():
    src = 'q = "SELECT id FROM a WHERE EXISTS(SELECT * FROM b) UNION SELECT * FROM c"\n'
    assert len(_check(src)) == 1


def test_distinct_on_star_should_fire():
    assert len(_check('q = "SELECT DISTINCT ON (id) * FROM call"\n')) == 1


def test_star_in_non_first_projection_should_fire():
    assert len(_check('q = "SELECT id, * FROM call"\n')) == 1


def test_fstring_interp_between_star_and_from_should_fire():
    assert len(_check('q = f"SELECT * {cols} FROM call"\n')) == 1


def test_interpolation_cannot_manufacture_select_star_tokens():
    assert _check('q = f"{select_clause} {projection} FROM call"\n') == []


@pytest.mark.parametrize(
    "source",
    [
        'q = "SELECT COUNT(t.*) FROM t"\n',
        'q = "SELECT COUNT(DISTINCT t.*) FROM t"\n',
        'q = "SELECT json_agg(t.*) FROM t"\n',
        'q = "SELECT id FROM t ORDER BY t.*"\n',
        'q = "SELECT id FROM t GROUP BY t.*"\n',
        'q = "UPDATE t SET id = 1 RETURNING t.*"\n',
        'q = f"SELECT price * {quantity_column} FROM orders"\n',
    ],
    ids=[
        "count-qualified-row",
        "count-distinct-qualified-row",
        "json-aggregate-qualified-row",
        "order-by-qualified-row",
        "group-by-qualified-row",
        "returning-qualified-row",
        "interpolated-arithmetic-rhs",
    ],
)
def test_non_projection_stars_are_ignored(source: str) -> None:
    assert _check(source) == []


@pytest.mark.parametrize(
    "source",
    [
        'q = "SELECT * EXCEPT(secret) FROM users"\n',
        'q = "SELECT * EXCLUDE(secret) FROM users"\n',
        'q = "SELECT * REPLACE(masked AS secret) FROM users"\n',
        'q = "SELECT * RENAME(old_name AS new_name) FROM users"\n',
        'q = "SELECT * INTO archived_users FROM users"\n',
        'q = "SELECT EXISTS(SELECT 1 FROM audit), * FROM users"\n',
    ],
    ids=["except", "exclude", "replace", "rename", "into", "outer-star-after-exists"],
)
def test_dialect_and_nested_projection_stars_are_flagged(source: str) -> None:
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    ("source", "path"),
    [
        ('"""Run SELECT * FROM users to inspect rows."""\n', "service.py"),
        ('message = "Never run SELECT * FROM users"\n', "service.py"),
        ('q = "SELECT * FROM users"\n', "migrations/001.py"),
        ('q = "SELECT * FROM users"\n', "fixtures/query.py"),
        ('q = "SELECT * FROM users"\n', "examples/query.py"),
    ],
    ids=["docstring", "prose", "migration", "fixture", "example"],
)
def test_non_executable_or_historical_sql_is_ignored(source: str, path: str) -> None:
    assert _check(source, path) == []


def test_direct_execute_literal_is_flagged() -> None:
    assert len(_check('cursor.execute("SELECT * FROM users")\n')) == 1


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ('SELECT "units" * "price" FROM entries', 0),
        ('SELECT DISTINCT "units" * "price" FROM entries', 0),
        ("SELECT αselect * 2 FROM entries", 0),
        ("SELECT \u017felect * 2 FROM entries", 0),
        ("SELECT COUNT(r.*) FROM runs r", 0),
        ("SELECT (SELECT 1), COUNT(r.*), EXTRACT(year FROM created_at) FROM runs r", 0),
        ("SELECT EXISTS((SELECT * FROM entries))", 0),
        ("SELECT EXISTS(SELECT * FROM a UNION SELECT * FROM b)", 0),
        ('SELECT"entries".*FROM entries', 1),
        ('SELECT DISTINCT ON("key")*FROM entries', 1),
        ("SELECT EXISTS((SELECT * FROM jobs)), * FROM runs", 1),
        ("-- comment\rSELECT * FROM entries", 1),
    ],
)
def test_projection_ownership_and_opaque_value_boundaries(query: str, expected: int) -> None:
    assert len(_check(f"query = {query!r}\n")) == expected


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT **amount FROM invoices",
        "SELECT @*amount FROM invoices",
        "SELECT *?amount FROM invoices",
        "SELECT ~*amount FROM invoices",
    ],
)
def test_custom_prefix_operator_is_not_a_projection_star(sql: str) -> None:
    assert _check(f"query = {sql!r}\n") == []


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT t.[*] FROM entries AS t",
        "SELECT t. [*] FROM entries AS t",
        "SELECT t.[a]]* FROM bogus] FROM entries AS t",
    ],
)
def test_qualified_bracket_identifiers_are_not_wildcards(sql: str) -> None:
    assert _check(f"query = {sql!r}\n") == []


def test_array_subqueries_keep_real_wildcard_coverage() -> None:
    assert len(_check("query = 'SELECT ARRAY[(SELECT * FROM entries)] FROM wrapper'\n")) == 1


def test_template_handed_to_a_query_helper_is_a_query() -> None:
    assert (
        len(_check('async def read(self):\n    return await fetch_all(self.pool, Row, t"SELECT * FROM item")\n')) == 1
    )
    assert _check('log("SELECT * FROM item")\n') == []
    assert len(_check('fetch_all(pool, query=t"SELECT * FROM item")\n')) == 1
    assert _check('log(t"Select * from the list {items}")\n') == []
