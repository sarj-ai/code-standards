import ast
from pathlib import Path

import pytest

from sarj_python_lint._file_context import PythonFileContext
from sarj_python_lint.rules._sql import composed_sql_text, is_store_module, sql_string_value, strip_sql_noise
from sarj_python_lint.rules._store_sql import store_queries


def _expr(source: str) -> ast.expr:
    parsed = ast.parse(source, mode="eval")
    return parsed.body


@pytest.mark.parametrize(
    "path",
    ["app/stores/widget.py", "app/widget_store.py", "app/store.py", "app/stores/nested/thing.py"],
)
def test_the_store_layer_is_recognised_by_name_and_by_directory(path: str) -> None:
    assert is_store_module(Path(path))


@pytest.mark.parametrize(
    "path",
    ["app/views/widget.py", "app/storefront.py"],
)
def test_non_store_modules_are_out_of_scope(path: str) -> None:
    assert not is_store_module(Path(path))


@pytest.mark.parametrize(
    "path",
    [
        "tests/test_widget_store.py",
        "app/stores/conftest.py",
        "app/tests/widget_store.py",
        "app/stores/tests/helpers.py",
    ],
)
def test_a_test_file_is_never_a_store_module(path: str) -> None:
    assert not is_store_module(Path(path))


def test_a_plain_string_literal_is_read_as_sql() -> None:
    assert sql_string_value(_expr('"SELECT 1"')) == "SELECT 1"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ('t"SELECT id FROM item WHERE id = {item_id}"', "SELECT id FROM item WHERE id = %s"),
        ('t"SELECT id FROM item WHERE id = {item_id:b}"', "SELECT id FROM item WHERE id = %s"),
        ('t"SELECT {fields:q} FROM {table:i}"', "SELECT <spliced> FROM <spliced>"),
    ],
)
def test_a_t_string_binds_values_and_splices_sql(source: str, expected: str) -> None:
    assert sql_string_value(_expr(source), interpolation_placeholder="<spliced>") == expected


def test_a_t_string_is_static_until_it_splices_sql() -> None:
    assert sql_string_value(_expr('t"id = {item_id}"'), interpolation_placeholder=None) == "id = %s"
    assert sql_string_value(_expr('t"id = {condition:q}"'), interpolation_placeholder=None) is None


def test_composed_text_keeps_a_t_string_splice_and_rejects_an_f_string() -> None:
    assert composed_sql_text(_expr('t"id = {condition:q}"')) == "id = {spliced}"
    assert composed_sql_text(_expr('f"id = {condition}"')) is None


def test_a_concatenated_literal_is_reassembled() -> None:
    assert sql_string_value(_expr('"SELECT a " + "FROM t " + "JOIN u ON 1"')) == "SELECT a FROM t JOIN u ON 1"


@pytest.mark.parametrize(
    "source",
    ['"SELECT " + name', "name", '"SELECT %s" % name', '"a" * 3'],
)
def test_a_runtime_value_is_not_a_readable_literal(source: str) -> None:
    assert sql_string_value(_expr(source)) is None


def test_a_keyword_inside_a_string_value_is_masked() -> None:
    assert "join" not in strip_sql_noise("SELECT a FROM t WHERE p = 'join'").lower().replace("from t ", "")
    assert "JOIN" not in strip_sql_noise("SELECT a FROM t WHERE p = 'JOIN u ON 1'")


def test_projection_star_and_on_conflict_inside_values_are_masked() -> None:
    stripped = strip_sql_noise("SELECT '*' FROM t WHERE note = 'on conflict'")
    assert "*" not in stripped
    assert "on conflict" not in stripped.lower()


def test_a_comment_marker_inside_a_string_value_does_not_start_a_comment() -> None:
    stripped = strip_sql_noise("SELECT '--' AS dashes, COUNT(*) FROM t")
    assert "COUNT" in stripped


def test_a_quote_inside_a_comment_does_not_open_a_string() -> None:
    stripped = strip_sql_noise("-- don't scan this\nSELECT COUNT(*) FROM t")
    assert "COUNT" in stripped
    assert "scan" not in stripped


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("SELECT 'it''s a JOIN' AS s, COUNT(*) FROM t", id="single-quoted-value"),
        pytest.param('SELECT "a "" JOIN b" AS s, COUNT(*) FROM t', id="double-quoted-value"),
        pytest.param("SELECT /* JOIN u ON 1 */ COUNT(*) FROM t", id="block-comment"),
    ],
)
def test_sql_noise_is_blanked_out(source: str) -> None:
    stripped = strip_sql_noise(source)
    assert "JOIN" not in stripped
    assert "COUNT" in stripped


def test_masking_preserves_line_offsets() -> None:
    text = "SELECT 'a\nmultiline\nvalue' -- trailing\nFROM t\n"
    stripped = strip_sql_noise(text)
    assert len(stripped) == len(text)
    assert stripped.count("\n") == text.count("\n")
    assert stripped.splitlines()[3] == "FROM t"


@pytest.mark.parametrize(
    "source",
    [
        r"SELECT E'escaped \' ; CREATE FUNCTION example()'",
        r"SELECT e'escaped \' ; CREATE TRIGGER example'",
    ],
)
def test_escape_string_contents_remain_masked(source: str) -> None:
    assert "CREATE" not in strip_sql_noise(source)


def test_standard_string_backslash_does_not_escape_a_quote() -> None:
    assert "CREATE FUNCTION" in strip_sql_noise(r"SELECT 'backslash \' ; CREATE FUNCTION example()")


@pytest.mark.parametrize("gap", ["\n", "\r\n", "\n-- a comment\n", "\t-- a comment\r\n \t"])
@pytest.mark.parametrize("prefix", ["E", "e"])
def test_continued_escape_string_keeps_its_escape_mode(gap: str, prefix: str) -> None:
    hidden = r"'it\'s CREATE FUNCTION hidden()'"
    source = f"SELECT {prefix}'seed'{gap}{hidden}; CREATE FUNCTION visible()"
    masked = strip_sql_noise(source)
    assert len(masked) == len(source)
    assert masked.count("\n") == source.count("\n")
    assert "hidden" not in masked
    assert "CREATE FUNCTION visible" in masked


def test_escape_mode_does_not_cross_an_expression_operator() -> None:
    source = "SELECT E'seed' ||\n" + r"'backslash \' AS label; CREATE FUNCTION visible()"
    assert "CREATE FUNCTION visible" in strip_sql_noise(source)


@pytest.mark.parametrize("tag", ["текст", "a\u0301", "😀"])
def test_postgres_unicode_dollar_tags_keep_values_opaque(tag: str) -> None:
    source = f"SELECT ${tag}$CREATE FUNCTION hidden()${tag}$; CREATE FUNCTION visible()"
    masked = strip_sql_noise(source)
    assert "hidden" not in masked
    assert "CREATE FUNCTION visible" in masked


@pytest.mark.parametrize("prefix", ["α", "😀", "a\u0301"])
def test_unicode_identifier_dollars_do_not_hide_following_sql(prefix: str) -> None:
    source = f"SELECT {prefix}$body$ FROM docs; CREATE FUNCTION visible()"  # ruff: ignore[suspicious-sql-string-construction] -- fixed lexical fixtures are never executed.
    assert strip_sql_noise(source) == source


def test_dollar_in_identifier_does_not_swallow_following_ddl() -> None:
    source = "SELECT foo$body$ FROM docs; CREATE FUNCTION example() RETURNS int AS $body$ SELECT 1 $body$ LANGUAGE SQL"
    assert "CREATE FUNCTION" in strip_sql_noise(source)


@pytest.mark.parametrize(
    "source",
    [
        "SELECT 'one\rtwo', live FROM entries",
        "SELECT /* comment\rcontinuation */ live FROM entries",
        "-- commentary\rSELECT live FROM entries",
    ],
)
def test_all_sql_newline_offsets_survive_masking(source: str) -> None:
    masked = strip_sql_noise(source)
    assert len(masked) == len(source)
    assert "live" in masked
    assert [i for i, c in enumerate(masked) if c in "\r\n"] == [i for i, c in enumerate(source) if c in "\r\n"]


def test_projection_mode_keeps_quotes_as_opaque_tokens() -> None:
    source = 'SELECT"units" * "price" FROM entries'
    masked = strip_sql_noise(source, preserve_quoted_tokens=True)
    assert masked == "SELECT?       * ?       FROM entries"
    assert len(masked) == len(source)


def test_deep_literal_composition_abstains_instead_of_overflowing_recovery() -> None:
    expression = _expr('"SELECT id FROM item"' + ' + ""' * 1200)
    assert sql_string_value(expression) is None


def test_bounded_composition_preserves_order_and_interpolation_opacity() -> None:
    expression = _expr('"SELECT " + f"{projection} FROM " + "item"')
    assert sql_string_value(expression, interpolation_placeholder="__hole__") == "SELECT __hole__ FROM item"
    assert sql_string_value(_expr('"SELECT " + projection + " FROM item"')) is None


def test_native_query_recovery_contains_deep_source_visitor_overflow() -> None:
    expression = '"SELECT id FROM item"' + ' + ""' * 1200
    source = f"from psycopg import Cursor\ndef read(handle: Cursor):\n    handle.execute({expression})\n"
    context = PythonFileContext(Path("app/reader.py"), source)
    assert list(store_queries(context)) == []


def test_native_query_recovery_still_follows_stable_module_bindings() -> None:
    source = """from psycopg import Cursor
QUERY = "SELECT id FROM item WHERE id=%s"
def read(handle: Cursor):
    handle.execute(QUERY)
"""
    [query] = store_queries(PythonFileContext(Path("app/reader.py"), source))
    assert query.node.lineno == 2
    assert query.sql == "SELECT id FROM item WHERE id=%s"


@pytest.mark.parametrize(
    "expression",
    [
        "payload #> '{a}'",
        "payload #>> '{a}'",
        "payload #- '{a}'",
        "record_value #= extension_fields",
        "point_value ## segment_value",
        "flags # 2",
    ],
)
def test_postgres_hash_operators_leave_following_sql_visible(expression: str) -> None:
    source = "SELECT EXPRESSION FROM item ORDER BY id LIMIT 1".replace("EXPRESSION", expression)
    masked = strip_sql_noise(source, mask_hash_comments=False)
    assert expression.split()[1] in masked
    assert " FROM item ORDER BY id LIMIT 1" in masked
    assert len(masked) == len(source)


@pytest.mark.parametrize("comment", ["## LIMIT 1", "#>> '{a}' LIMIT 1", "#- WHERE id = 1", "#= ORDER BY id", "# 2"])
@pytest.mark.parametrize("prefix", ["", "SELECT id "])
def test_default_masking_keeps_mysql_hash_comments_including_operator_spellings(prefix: str, comment: str) -> None:
    source = prefix + comment + "\r\nSELECT id FROM item"
    assert strip_sql_noise(source) == prefix + " " * len(comment) + "\r\nSELECT id FROM item"


def test_postgres_mode_preserves_operators_and_masks_quotes_and_comments() -> None:
    source = "SELECT payload #>> '{a}' AS value -- ## LIMIT 1\r\nFROM item /* # 2 */"
    masked = strip_sql_noise(source, mask_hash_comments=False, preserve_quoted_tokens=True)
    assert masked == "SELECT payload #>> ?     AS value              \r\nFROM item          "
