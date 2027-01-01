from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_sql_lint.rule_base import DefaultLevel
from sarj_sql_lint.rules._index_analysis import parse_indexes
from sarj_sql_lint.rules.no_duplicate_index import NoDuplicateIndex


if TYPE_CHECKING:
    from sarj_sql_lint.rule_base import Diagnostic, RuleExample


MIGRATION = Path("db/migrations/002_indexes.sql")


def _check(source: str, path: Path = MIGRATION) -> list[Diagnostic]:
    return NoDuplicateIndex().check(path, source)


@pytest.mark.parametrize(
    "example",
    tuple(NoDuplicateIndex.public_examples().values()),
    ids=tuple(NoDuplicateIndex.public_examples()),
)
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:
    assert len(_check(example.focus_source, Path(example.focus_path))) == example.expected_count


def test_normalizes_table_method_whitespace_order_and_operator_class() -> None:
    source = """
CREATE INDEX first_idx ON public.event USING BTREE (owner_id DESC NULLS LAST, name text_pattern_ops);
CREATE INDEX second_idx ON PUBLIC.event ( owner_id desc nulls last, name TEXT_PATTERN_OPS );
"""
    [finding] = _check(source)
    assert finding.line == 3
    assert "second_idx" in finding.message
    assert "first_idx" in finding.message


def test_equivalent_btree_column_order_reports_one_exact_duplicate(subtests: pytest.Subtests) -> None:
    for first, second in [
        ("a, b DESC", "a ASC, b DESC NULLS FIRST"),
        ('"desc", "a""b"', '"desc"ASC /* default */ NULLS LAST, "a""b"NULLS LAST'),
        ("a NULLS FIRST, b", "a ASC NULLS FIRST, b ASC NULLS LAST"),
        ("name text_pattern_ops", "name text_pattern_ops ASC"),
        ("name text_pattern_ops", "name text_pattern_ops ASC NULLS LAST"),
        ("name text_pattern_ops DESC", "name text_pattern_ops DESC NULLS FIRST"),
        ('name COLLATE "C"', 'name COLLATE "C"ASC'),
        ('name "text_pattern_ops"', 'name"text_pattern_ops"ASC'),
        ('name COLLATE "C" text_pattern_ops', 'name COLLATE"C"text_pattern_ops ASC'),
        (
            '"name" COLLATE pg_catalog."C" pg_catalog.text_pattern_ops DESC, id',
            'name COLLATE pg_catalog."C" /* comment */ pg_catalog.text_pattern_ops DESC NULLS FIRST, id ASC',
        ),
        ('"desc" "asc"', '"desc" "asc" ASC NULLS LAST'),
        ('name "a""b"', 'name "a""b"ASC'),
        ('name COLLATE "desc"', 'name COLLATE "desc" NULLS LAST'),
        ("name ops$tag DESC", "name ops$tag DESC NULLS FIRST"),
    ]:
        with subtests.test(first=first, second=second):
            [finding] = _check(
                f"CREATE INDEX first_idx ON event({first});\nCREATE INDEX second_idx ON event({second});"
            )
            assert (finding.line, finding.col, finding.severity) == (2, 1, DefaultLevel.ERROR)
            assert "duplicates" in finding.message


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("(a)", "(a NULLS FIRST)"),
        ("(a DESC)", "(a DESC NULLS LAST)"),
        ("(a, b DESC)", "(a ASC, b ASC)"),
        ("(a)", "(a ASC NULLS)"),
        ("(a)", "(a asc$tag)"),
        ("(a)", "(a ASC text_pattern_ops)"),
        ("(a)", '(a COLLATE "C" ASC)'),
        ("(a)", "((lower(a)) ASC)"),
        ("(a) WHERE status = 'open'", "(a ASC) WHERE status = 'Open'"),
        ("USING hash (a)", "USING hash (a ASC)"),
        ("(name text_pattern_ops)", "(name text_pattern_ops NULLS FIRST)"),
        ("(name text_pattern_ops DESC)", "(name text_pattern_ops DESC NULLS LAST)"),
        ("(name text_pattern_ops)", "(name text_ops ASC)"),
        ('(name COLLATE "C")', '(name COLLATE "POSIX" ASC)'),
        ('(name COLLATE "C")', '(name COLLATE "c" ASC)'),
        ('("Name" text_pattern_ops)', "(name text_pattern_ops ASC)"),
        ("(name)", '(name "asc")'),
        ('(name "asc")', '(name "desc" ASC)'),
        ('(name "a""b")', '(name "a" "b" ASC)'),
        ("(name)", "(name asc$tag)"),
        ("(name text_pattern_ops)", "(name text_pattern_ops ASC NULLS)"),
        ("(name text_pattern_ops)", "(name text_pattern_ops(option=1) ASC)"),
        ("((lower(name)) text_pattern_ops)", "((lower(name)) text_pattern_ops ASC)"),
        ("(name text_pattern_ops) INCLUDE (id)", "(name text_pattern_ops ASC)"),
        ("(name text_pattern_ops) WITH (fillfactor=90)", "(name text_pattern_ops ASC) WITH (fillfactor=80)"),
        ("(name text_pattern_ops) WHERE active", "(name text_pattern_ops ASC) WHERE NOT active"),
        ("USING gin (name gin_trgm_ops)", "USING gin (name gin_trgm_ops ASC)"),
    ],
)
def test_btree_order_comparison_keeps_other_index_details(first: str, second: str) -> None:
    assert _check(f"CREATE INDEX first_idx ON event {first};\nCREATE INDEX second_idx ON event {second};") == []


@pytest.mark.parametrize(
    "second",
    [
        "CREATE INDEX second_idx ON event(b, a);",
        "CREATE INDEX second_idx ON event(a DESC, b);",
        "CREATE INDEX second_idx ON event(a int4_ops, b);",
        "CREATE INDEX second_idx ON event(a, b) INCLUDE (payload);",
        "CREATE INDEX second_idx ON event(a, b) WHERE active;",
        "CREATE INDEX second_idx ON event USING hash (a, b);",
        "CREATE INDEX second_idx ON other_event(a, b);",
    ],
)
def test_distinct_structural_shape_is_not_reported(second: str) -> None:
    assert _check(f"CREATE INDEX first_idx ON event(a, b);\n{second}\n") == []


def test_identical_include_and_predicate_are_reported() -> None:
    source = """
CREATE INDEX first_idx ON event(owner_id) INCLUDE (payload, created_at) WHERE status = 'open';
CREATE INDEX second_idx ON event (owner_id) INCLUDE(payload, created_at) WHERE status = 'open';
"""
    assert len(_check(source)) == 1


def test_string_literal_case_is_preserved_in_predicate_identity() -> None:
    source = """
CREATE INDEX first_idx ON event(owner_id) WHERE status = 'Open';
CREATE INDEX second_idx ON event(owner_id) WHERE status = 'open';
"""
    assert _check(source) == []


def test_three_equivalent_indexes_report_only_each_later_definition() -> None:
    source = "\n".join(f"CREATE INDEX index_{i} ON event(owner_id);" for i in range(3))
    assert [finding.line for finding in _check(source)] == [2, 3]


def test_duplicate_unique_indexes_and_nonunique_copy_are_reported() -> None:
    source = """
CREATE UNIQUE INDEX unique_a ON event(external_id);
CREATE UNIQUE INDEX unique_b ON event(external_id);
CREATE INDEX lookup_a ON event(external_id);
"""

    findings = _check(source)
    assert [finding.line for finding in findings] == [3, 4]
    assert "unique access path" in findings[1].message


def test_reports_later_unique_index_when_it_covers_an_existing_nonunique_copy() -> None:
    source = """
CREATE INDEX lookup_a ON event(external_id);
CREATE UNIQUE INDEX unique_a ON event(external_id ASC NULLS LAST);
"""

    [finding] = _check(source)
    assert finding.line == 3
    assert finding.severity is DefaultLevel.WARNING
    assert "lookup_a" in finding.message
    assert "unique_a" in finding.message


def test_reports_strict_nonunique_btree_left_prefix_overlap() -> None:
    source = """
CREATE INDEX event_owner ON event(owner_id);
CREATE INDEX event_owner_created ON event(owner_id ASC, created_at DESC);
"""
    [finding] = _check(source)
    assert finding.line == 3
    assert "left prefix" in finding.message


def test_does_not_guess_unsafe_prefix_coverage(subtests: pytest.Subtests) -> None:
    for definitions in [
        "CREATE UNIQUE INDEX short_idx ON event(owner_id);\nCREATE INDEX long_idx ON event(owner_id, created_at);",
        "CREATE INDEX short_idx ON event(owner_id DESC);\nCREATE INDEX long_idx ON event(owner_id, created_at);",
        "CREATE INDEX short_idx ON event(owner_id) WHERE active;\nCREATE INDEX long_idx ON event(owner_id, created_at);",
        "CREATE INDEX short_idx ON event USING hash(owner_id);\nCREATE INDEX long_idx ON event(owner_id, created_at);",
        "CREATE INDEX short_idx ON event(owner_id) INCLUDE(payload);\nCREATE INDEX long_idx ON event(owner_id, created_at);",
    ]:
        with subtests.test(definitions=definitions):
            assert _check(definitions) == []


@pytest.mark.parametrize(
    ("path", "prefix"),
    [
        (Path("structure.sql"), "-- Dumped by pg_dump version 16\n"),
        (Path("queries/read.sql"), ""),
        (Path("db/migrations/002.sql"), "--> statement-breakpoint\n"),
    ],
)
def test_excludes_dump_non_migration_and_generated_sources(path: Path, prefix: str) -> None:
    source = f"{prefix}CREATE INDEX first_idx ON event(a);\nCREATE INDEX second_idx ON event(a);\n"
    assert _check(source, path) == []


def test_comments_and_strings_do_not_form_duplicate_indexes() -> None:
    source = """
-- CREATE INDEX fake_idx ON event(owner_id);
SELECT 'CREATE INDEX fake_idx ON event(owner_id)';
CREATE INDEX real_idx ON event(owner_id);
"""
    assert _check(source) == []


def test_shared_parser_supports_quoted_and_unnamed_indexes() -> None:
    source = """
CREATE INDEX ON "audit" . "Event Log"("owner id");
CREATE INDEX ON "audit"."Event Log"("owner id");
"""
    assert [finding.line for finding in _check(source)] == [3]


def test_shared_parser_ignores_stored_routine_body_text() -> None:
    source = """
CREATE PROCEDURE build_indexes() LANGUAGE plpgsql AS $body$
BEGIN
  CREATE INDEX first_idx ON event(owner_id);
  CREATE INDEX second_idx ON event(owner_id);
END
$body$;
"""
    assert _check(source) == []


def test_dollar_quoted_predicate_semicolon_does_not_truncate_signature() -> None:
    source = """
CREATE INDEX first_idx ON event(owner_id) WHERE value = $q$x;y$q$;
CREATE INDEX second_idx ON event(owner_id) WHERE value = $q$x;z$q$;
"""
    assert _check(source) == []


@pytest.mark.parametrize("delimiter", ["$$", "$q$"])
def test_dollar_quoted_predicate_body_case_is_preserved(delimiter: str) -> None:
    source = (
        f"CREATE INDEX first_idx ON event(owner_id) WHERE status = {delimiter}Open{delimiter};\n"
        f"CREATE INDEX second_idx ON event(owner_id) WHERE status = {delimiter}open{delimiter};\n"
    )
    assert _check(source) == []


@pytest.mark.parametrize("key", ["field$tag$Open$tag$", "field$$Open$$"])
def test_dollar_delimiter_text_inside_unquoted_identifier_is_not_a_literal(key: str) -> None:
    source = f"CREATE INDEX first_idx ON event({key});\nCREATE INDEX second_idx ON event({key.lower()});\n"
    assert [finding.line for finding in _check(source)] == [2]


@pytest.mark.parametrize("predicate", ["(active", "active)", '"unterminated'])
def test_unbalanced_partial_index_predicate_is_not_treated_as_an_index(predicate: str) -> None:
    source = f"CREATE INDEX first_idx ON event(owner_id) WHERE {predicate};\n"
    if predicate != '"unterminated':
        source += f"CREATE INDEX second_idx ON event(owner_id) WHERE {predicate};\n"
    assert parse_indexes(source) == ()
    assert _check(source) == []


def test_create_index_text_inside_quoted_identifier_is_not_an_operation() -> None:
    source = """SELECT "CREATE INDEX fake_a ON event(owner_id);";
SELECT "CREATE INDEX fake_b ON event(owner_id);";
"""
    assert parse_indexes(source) == ()
    assert _check(source) == []


def test_drop_index_text_inside_quoted_identifier_does_not_clear_active_index() -> None:
    source = """CREATE INDEX old_idx ON event(owner_id);
SELECT "DROP INDEX old_idx;";
CREATE INDEX new_idx ON event(owner_id);
"""
    assert [finding.line for finding in _check(source)] == [3]


def test_unreserved_clause_word_can_be_a_predicate_identifier() -> None:
    source = "\n".join(f"CREATE INDEX index_{column} ON event({column}) WHERE include;" for column in "abcd")
    assert len(_check(source)) == 0


def test_quoted_access_method_case_is_preserved() -> None:
    source = """
CREATE INDEX first_idx ON event USING "MyMethod" (owner_id);
CREATE INDEX second_idx ON event USING "mymethod" (owner_id);
"""
    assert _check(source) == []


def test_material_index_options_distinguish_signatures(subtests: pytest.Subtests) -> None:
    for case, definitions in [
        (
            "only-partitions",
            (
                "CREATE INDEX first_idx ON ONLY event(owner_id);",
                "CREATE INDEX second_idx ON event(owner_id);",
            ),
        ),
        (
            "storage-parameters",
            (
                "CREATE INDEX first_idx ON event(owner_id) WITH (fillfactor = 70);",
                "CREATE INDEX second_idx ON event(owner_id) WITH (fillfactor = 80);",
            ),
        ),
        (
            "tablespace",
            (
                "CREATE INDEX first_idx ON event(owner_id) TABLESPACE fast;",
                "CREATE INDEX second_idx ON event(owner_id) TABLESPACE slow;",
            ),
        ),
        (
            "nulls-mode",
            (
                "CREATE UNIQUE INDEX first_idx ON event(owner_id) NULLS DISTINCT;",
                "CREATE UNIQUE INDEX second_idx ON event(owner_id) NULLS NOT DISTINCT;",
            ),
        ),
    ]:
        with subtests.test(case):
            assert _check("\n".join(definitions)) == []


def test_explicit_default_nulls_distinct_matches_implicit_unique_default() -> None:
    source = """
CREATE UNIQUE INDEX first_idx ON event(owner_id);
CREATE UNIQUE INDEX second_idx ON event(owner_id) NULLS DISTINCT;
"""
    assert [finding.line for finding in _check(source)] == [3]


def test_drop_removes_index_from_duplicate_comparison() -> None:
    source = """
CREATE INDEX old_idx ON event(owner_id);
DROP INDEX old_idx;
CREATE INDEX new_idx ON event(owner_id);
"""
    assert _check(source) == []


@pytest.mark.parametrize(("up", "down"), [("migrate:up", "migrate:down"), ("+goose Up", "+goose Down")])
def test_rollback_drops_do_not_hide_apply_duplicates(up: str, down: str) -> None:
    source = (
        f"-- {up}\n"
        "CREATE INDEX first_idx ON event(owner_id);\n"
        "CREATE INDEX second_idx ON event(owner_id);\n"
        f"-- {down}\n"
        "DROP INDEX second_idx;\n"
        "DROP INDEX first_idx;\n"
    )
    [finding] = _check(source)
    assert (finding.line, finding.severity) == (3, DefaultLevel.ERROR)


def test_rollback_drop_does_not_hide_constraint_backed_copy() -> None:
    source = """
-- migrate:up
CREATE TABLE account (id uuid PRIMARY KEY, email text UNIQUE);
CREATE INDEX account_email_idx ON account(email);
-- migrate:down
DROP INDEX account_email_idx;
DROP TABLE account;
"""
    [finding] = _check(source)
    assert (finding.line, finding.severity) == (4, DefaultLevel.WARNING)
    assert "constraint access path" in finding.message


def test_rollback_indexes_are_compared_with_each_other() -> None:
    source = """
-- migrate:up
CREATE INDEX apply_idx ON event(owner_id);
-- migrate:down
DROP TABLE event;
CREATE TABLE event (owner_id bigint);
CREATE INDEX first_idx ON event(owner_id);
CREATE INDEX second_idx ON event(owner_id);
"""
    [finding] = _check(source)
    assert (finding.line, finding.severity) == (8, DefaultLevel.ERROR)
    assert "duplicates `first_idx`" in finding.message


def test_marker_inside_dollar_quoted_body_does_not_change_direction() -> None:
    source = """
-- migrate:up
CREATE INDEX first_idx ON event(owner_id);
DO $$
BEGIN
    -- migrate:down
    PERFORM 1;
END;
$$;
CREATE INDEX second_idx ON event(owner_id);
DROP INDEX second_idx;
"""
    assert _check(source) == []


def test_same_name_idempotent_create_preserves_existing_definition() -> None:
    source = (
        "CREATE INDEX original ON event(owner_id);\n"
        "CREATE INDEX IF NOT EXISTS original ON event(created_at);\n"
        "CREATE INDEX duplicate ON event(owner_id);\n"
    )
    assert [finding.line for finding in _check(source)] == [3]


def test_create_before_drop_leaves_only_the_replacement_active() -> None:
    source = """
CREATE INDEX old_idx ON event(owner_id);
CREATE INDEX new_idx ON event(owner_id);
DROP INDEX old_idx;
"""
    assert _check(source) == []


def test_transient_duplicate_dropped_before_migration_end_is_not_reported() -> None:
    source = """
CREATE INDEX durable_idx ON event(owner_id);
CREATE INDEX transient_idx ON event(owner_id);
DROP INDEX transient_idx;
"""
    assert _check(source) == []


def test_only_surviving_duplicate_pair_is_reported() -> None:
    source = """
CREATE INDEX first_idx ON event(owner_id);
CREATE INDEX transient_idx ON event(owner_id);
CREATE INDEX last_idx ON event(owner_id);
DROP INDEX transient_idx;
"""
    assert [finding.line for finding in _check(source)] == [4]


def test_schema_qualified_drop_removes_only_matching_index() -> None:
    source = """
CREATE INDEX old_idx ON one.event(owner_id);
CREATE INDEX old_idx ON two.event(owner_id);
DROP INDEX one.old_idx;
CREATE INDEX new_idx ON one.event(owner_id);
"""
    assert _check(source) == []


def test_quoted_clause_words_and_parentheses_preserve_duplicate_signature() -> None:
    source = """
CREATE INDEX first_idx ON event("a)b") INCLUDE ("where") WHERE "include";
CREATE INDEX second_idx ON event("a)b") INCLUDE ("where") WHERE "include";
"""
    assert [finding.line for finding in _check(source)] == [3]


def test_quoted_comma_and_semicolon_index_name_can_be_dropped() -> None:
    source = """
CREATE INDEX "a,b;index" ON event(owner_id);
DROP INDEX "a,b;index";
CREATE INDEX replacement ON event(owner_id);
"""
    assert _check(source) == []


@pytest.mark.parametrize(
    "second",
    [
        "CREATE INDEX b ON event(owner_id /* owner */ DESC) INCLUDE (payload /* included */) WHERE status = /* active */ 'open';",
        "CREATE /* start */ INDEX b ON event(owner_id DESC) INCLUDE (/* data */ payload) WHERE /* filter */ status = 'open';",
        "CREATE INDEX b ON event(owner_id DESC) INCLUDE (payload) WHERE status = 'open' /* different comment */;",
    ],
)
def test_comments_do_not_change_index_signature(second: str) -> None:
    source = "CREATE INDEX a ON event(owner_id DESC) INCLUDE (payload) WHERE status = 'open';\n" + second
    assert len(_check(source)) == 1


@pytest.mark.parametrize("value", ["'/* not a comment */'", "'-- not a comment'", "$tag$/* data */$tag$"])
def test_comment_shaped_literal_values_remain_distinct(value: str) -> None:
    source = f"CREATE INDEX a ON event(owner_id) WHERE status = {value};\nCREATE INDEX b ON event(owner_id) WHERE status = 'open';"
    assert _check(source) == []


def test_commas_inside_comments_do_not_split_index_keys() -> None:
    source = "CREATE INDEX a ON event(owner_id);\nCREATE INDEX b ON event(owner_id /* (, ) */);"
    assert len(_check(source)) == 1


@pytest.mark.parametrize(("left", "right"), [('"a . b"', '"a.b"'), ('"Status"', "status"), ('"a.b"', "a.b")])
def test_distinct_quoted_tables_do_not_share_an_index_signature(left: str, right: str) -> None:
    source = f"CREATE INDEX first_idx ON {left} (id); CREATE INDEX second_idx ON {right} (id);"
    assert _check(source) == []


@pytest.mark.parametrize(("left", "right", "expected"), [("Ä", "ä", 0), ("Ä", "Ä", 1), ("Owner_ID", "owner_id", 1)])
def test_unquoted_index_keys_only_fold_ascii_case(left: str, right: str, expected: int) -> None:
    source = f"CREATE INDEX first_idx ON event({left}); CREATE INDEX second_idx ON event({right});"
    assert len(_check(source)) == expected


def test_quoted_and_bare_btree_column_spellings_report_one_exact_duplicate(subtests: pytest.Subtests) -> None:
    for first, second in [
        ('"organization_id"', "organization_id"),
        ("organization_id", '"organization_id"'),
        ('"organization_id"', "ORGANIZATION_ID"),
        ('"a", "b" DESC', "a ASC, B DESC NULLS FIRST"),
        ('"a" DESC NULLS FIRST', "a desc"),
        ('"é"', "é"),
        ('"Ä"', "Ä"),
        ('"name" text_pattern_ops', "name text_pattern_ops"),
        ('"name" COLLATE "C"', 'name COLLATE "C"'),
        ('"name" text_pattern_ops DESC', "name text_pattern_ops desc"),
    ]:
        with subtests.test(first=first, second=second):
            [finding] = _check(
                f"CREATE INDEX first_idx ON event({first});\nCREATE INDEX second_idx ON event({second});"
            )
            assert (finding.line, finding.col, finding.severity) == (2, 1, DefaultLevel.ERROR)
            assert "duplicates `first_idx`" in finding.message


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ('"Organization_ID"', "organization_id"),
        ('"a desc"', "a DESC"),
        ('"a""b"', "ab"),
        ('"a.b"', "b"),
        ('"Ä"', "ä"),
        ('"ä"', "Ä"),
        ('"a" text_pattern_ops', "a"),
        ('"a" COLLATE "C"', "a"),
        ('"Name" text_pattern_ops', "name text_pattern_ops"),
        ('"a" COLLATE "C"', 'a COLLATE "POSIX"'),
        ('"a" text_pattern_ops DESC', "a text_pattern_ops"),
        ('"lower" (a)', "(lower(a))"),
        ('"lower" (a)', "lower (a)"),
        ('"pg_catalog" . lower(a)', "pg_catalog . lower(a)"),
        ('"a" NULLS', "a"),
        ('(lower("a"))', "(lower(a))"),
        ('"a") WHERE active', "a) WHERE (NOT active)"),
        ('"a") INCLUDE (b', "a"),
    ],
)
def test_quoted_btree_column_comparison_keeps_distinct_keys_and_details(first: str, second: str) -> None:
    assert _check(f"CREATE INDEX first_idx ON event({first});\nCREATE INDEX second_idx ON event({second});") == []


def test_quoted_btree_column_spelling_keeps_warning_comparisons(subtests: pytest.Subtests) -> None:
    for source, message in [
        ('CREATE UNIQUE INDEX u ON t("a");\nCREATE INDEX i ON t(a);', "unique access path"),
        ('CREATE TABLE t (a text UNIQUE);\nCREATE INDEX i ON t("a");', "constraint access path"),
        ('CREATE INDEX s ON t("a");\nCREATE INDEX l ON t(a, b);', "strict left prefix"),
        (
            'CREATE UNIQUE INDEX u ON t("name" text_pattern_ops);\nCREATE INDEX i ON t(name text_pattern_ops);',
            "unique access path",
        ),
        (
            "CREATE UNIQUE INDEX u ON t(name text_pattern_ops);\nCREATE INDEX i ON t(name text_pattern_ops ASC);",
            "unique access path",
        ),
        (
            'CREATE INDEX s ON t(name text_pattern_ops);\nCREATE INDEX l ON t("name" text_pattern_ops, id);',
            "strict left prefix",
        ),
        (
            "CREATE INDEX s ON t(name text_pattern_ops);\nCREATE INDEX l ON t(name text_pattern_ops ASC, id);",
            "strict left prefix",
        ),
    ]:
        with subtests.test(source=source, message=message):
            [finding] = _check(source)
            assert (finding.line, finding.severity) == (2, DefaultLevel.WARNING)
            assert message in finding.message


def test_quoted_btree_column_spelling_respects_drops_names_sources_and_methods(subtests: pytest.Subtests) -> None:
    for source, path in [
        ('CREATE INDEX a_idx ON t("a");\nDROP INDEX a_idx;\nCREATE INDEX b_idx ON t(a);', MIGRATION),
        ('CREATE INDEX i ON t("a");\nCREATE INDEX IF NOT EXISTS i ON t(a);', MIGRATION),
        ('CREATE INDEX a_idx ON t("a");\nCREATE INDEX b_idx ON t(a);', Path("queries/read.sql")),
        (
            'CREATE INDEX a_idx ON t USING gin ("a");\nDROP INDEX a_idx;\nCREATE INDEX b_idx ON t USING gin (a);',
            MIGRATION,
        ),
        ('CREATE INDEX a_idx ON t USING gin ("a");\nCREATE INDEX b_idx ON t USING gin (a);', Path("queries/read.sql")),
        ('CREATE INDEX a_idx ON t USING gin ("a");\nCREATE INDEX b_idx ON t USING gist (a);', MIGRATION),
        ('CREATE INDEX a_idx ON t ("a");\nCREATE INDEX b_idx ON t USING gin (a);', MIGRATION),
        (
            (
                'CREATE INDEX a_idx ON t("a" text_pattern_ops);\nDROP INDEX a_idx;\n'
                "CREATE INDEX b_idx ON t(a text_pattern_ops);"
            ),
            MIGRATION,
        ),
        (
            (
                '-- migrate:up\nCREATE INDEX a_idx ON t("a" text_pattern_ops);\n'
                "-- migrate:down\nCREATE INDEX b_idx ON t(a text_pattern_ops);"
            ),
            MIGRATION,
        ),
    ]:
        with subtests.test(source=source, path=path):
            assert _check(source, path) == []


@pytest.mark.parametrize(
    ("first", "second"),
    [
        *(
            (f'USING {method} ("tags")', f"USING {method} (tags)")
            for method in ("gin", "gist", "hash", "brin", "spgist")
        ),
        ("USING gin (TAGS)", 'USING gin ("tags")'),
        ('USING gin ("a", b)', 'USING gin (a, "b")'),
        ('USING gist ("span") INCLUDE ("payload")', "USING gist (span) INCLUDE (payload)"),
        ('USING gin ("tags" jsonb_path_ops)', "USING gin (tags jsonb_path_ops)"),
        ('USING gist ("span" gist_trgm_ops(siglen=32))', "USING gist (span gist_trgm_ops(siglen=32))"),
        (
            'USING gin ("tags" jsonb_path_ops, "name" gin_trgm_ops)',
            "USING gin (tags jsonb_path_ops, name gin_trgm_ops)",
        ),
    ],
)
def test_quoted_and_bare_non_btree_key_spellings_report_one_exact_duplicate(first: str, second: str) -> None:
    [finding] = _check(f"CREATE INDEX first_idx ON event {first};\nCREATE INDEX second_idx ON event {second};")
    assert (finding.line, finding.col, finding.severity) == (2, 1, DefaultLevel.ERROR)
    assert "duplicates `first_idx`" in finding.message


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ('USING gin ("Tags")', "USING gin (tags)"),
        ('USING gin ("tags" "jsonb_path_ops")', "USING gin (tags jsonb_path_ops)"),
        ("USING gin (tags jsonb_path_ops)", "USING gin (tags)"),
        ('USING gin ("tags")', "USING gist (tags)"),
        ("USING gin ((lower(name)))", "USING gin (name)"),
        ('USING gin ("a", b)', "USING gin (b, a)"),
        ('USING gin ("tags") WHERE active', "USING gin (tags) WHERE NOT active"),
        ('USING gin ("tags" jsonb_path_ops) WHERE active', "USING gin (tags jsonb_path_ops) WHERE NOT active"),
        ('USING gin ("span" gin_trgm_ops)', "USING gist (span gist_trgm_ops)"),
        ('USING gist ("span" gist_trgm_ops(siglen=32))', "USING gist (span gist_trgm_ops(siglen=64))"),
    ],
)
def test_non_btree_key_spelling_keeps_distinct_keys_and_details(first: str, second: str) -> None:
    assert _check(f"CREATE INDEX first_idx ON event {first};\nCREATE INDEX second_idx ON event {second};") == []


def test_quoted_and_bare_include_column_spellings_report_one_exact_duplicate(subtests: pytest.Subtests) -> None:
    for first, second in [
        ('(owner_id) INCLUDE ("payload")', "(owner_id) INCLUDE (payload)"),
        ("(owner_id) INCLUDE (PAYLOAD)", '(owner_id) INCLUDE ("payload")'),
        ('(owner_id) INCLUDE ("a", b)', '(owner_id) INCLUDE (a, "b")'),
        ('USING gist (span) INCLUDE ("payload")', "USING gist (span) INCLUDE (payload)"),
    ]:
        with subtests.test(first=first, second=second):
            [finding] = _check(f"CREATE INDEX first_idx ON event {first};\nCREATE INDEX second_idx ON event {second};")
            assert (finding.line, finding.severity) == (2, DefaultLevel.ERROR)
            assert "duplicates `first_idx`" in finding.message


@pytest.mark.parametrize(
    ("source", "message"),
    [
        (
            'CREATE UNIQUE INDEX u ON t(a) INCLUDE ("payload");\nCREATE INDEX i ON t(a) INCLUDE (payload);',
            "unique access path",
        ),
        (
            'CREATE INDEX s ON t(a) INCLUDE ("payload");\nCREATE INDEX l ON t(a, b) INCLUDE (payload);',
            "strict left prefix",
        ),
    ],
)
def test_quoted_include_column_spelling_keeps_warning_comparisons(source: str, message: str) -> None:
    [finding] = _check(source)
    assert (finding.line, finding.severity) == (2, DefaultLevel.WARNING)
    assert message in finding.message


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ('INCLUDE ("Payload")', "INCLUDE (payload)"),
        ("INCLUDE (x, y)", "INCLUDE (y, x)"),
        ('INCLUDE ("ä")', "INCLUDE (Ä)"),
        ('INCLUDE ("payload")', "INCLUDE (other)"),
        ('INCLUDE ("payload") WHERE active', "INCLUDE (payload)"),
        ('INCLUDE ("payload") TABLESPACE fast', "INCLUDE (payload)"),
    ],
)
def test_include_column_comparison_keeps_distinct_columns_order_and_details(first: str, second: str) -> None:
    assert _check(f"CREATE INDEX first_idx ON event(a) {first};\nCREATE INDEX second_idx ON event(a) {second};") == []


@pytest.mark.parametrize(
    ("first_prefix", "second_prefix", "path"),
    [
        ("", "", Path("tests/migrations/002_indexes.sql")),
        ("--> statement-breakpoint\n", "", MIGRATION),
        ("-- migrate:up\n", "-- migrate:down\n", MIGRATION),
    ],
)
def test_quoted_include_column_spelling_respects_sources_and_directions(
    first_prefix: str, second_prefix: str, path: Path
) -> None:
    first = f'{first_prefix}CREATE INDEX a_idx ON t(a) INCLUDE ("b");'
    second = f"{second_prefix}CREATE INDEX b_idx ON t(a) INCLUDE (b);"
    assert _check(f"{first}\n{second}", path) == []


def test_unicode_index_name_case_does_not_turn_if_not_exists_into_a_second_index() -> None:
    assert _check("CREATE INDEX CAFé_idx ON event(id); CREATE INDEX IF NOT EXISTS café_idx ON event(id);") == []


def test_unicode_space_in_index_names_and_keys_is_preserved() -> None:
    assert _check("CREATE INDEX a ON event(parent\u00a0id); CREATE INDEX b ON event(parent_id);") == []
    assert _check("CREATE INDEX a\u00a0 ON event(id); CREATE INDEX b ON event(id); DROP INDEX a\u00a0;") == []


def test_comments_are_trivia_in_keys_includes_and_predicates() -> None:
    source = (
        "CREATE/* creation */ INDEX first_idx ON event(owner_id DESC) INCLUDE(payload) WHERE active;\n"
        "CREATE INDEX second_idx ON event(owner_id DESC/* ordering */) "
        "INCLUDE(/* covering */ payload) WHERE /* filter */ active;\n"
    )
    [finding] = _check(source)
    assert finding.line == 2


def test_comment_masking_preserves_literal_values_and_authored_source_scope() -> None:
    distinct_predicates = (
        "CREATE INDEX first_idx ON event(owner_id) WHERE status = '/* open */';\n"
        "CREATE INDEX second_idx ON event(owner_id) WHERE status = '/* closed */';\n"
    )
    assert _check(distinct_predicates) == []
    assert _check("-- dialect: mysql\nCREATE INDEX a ON event(id);\nCREATE INDEX b ON event(id);") == []
    assert _check("--> statement-breakpoint\nCREATE INDEX a ON event(id);\nCREATE INDEX b ON event(id);") == []


@pytest.mark.parametrize(
    "source",
    [
        "CREATE TABLE session (id uuid PRIMARY KEY, room_id text NOT NULL UNIQUE);\nCREATE INDEX idx_session_room_id ON session(room_id);\n",
        "CREATE TABLE cache (input_hash text, operation text, UNIQUE(input_hash, operation));\nCREATE INDEX idx_cache_lookup ON cache(input_hash, operation);\n",
        "CREATE TABLE t (a uuid, b text, UNIQUE(a, b));\nCREATE INDEX idx_lookup ON t(a ASC NULLS LAST, b ASC);\n",
        "ALTER TABLE organization ADD CONSTRAINT organization_domain_key UNIQUE (domain);\nCREATE INDEX idx_organization_domain ON organization(domain);\n",
        "CREATE TABLE t (id uuid PRIMARY KEY);\nCREATE INDEX idx_t_id ON t(id);\n",
    ],
)
def test_reports_constraint_backed_nonunique_copies(source: str) -> None:
    [finding] = _check(source)
    assert finding.line == 2
    assert finding.severity is DefaultLevel.WARNING
    assert "constraint access path" in finding.message


@pytest.mark.parametrize(
    "index",
    [
        "CREATE INDEX i ON t(a) WHERE a IS NOT NULL;",
        "CREATE INDEX i ON t(a DESC);",
        "CREATE INDEX i ON t(a ASC NULLS FIRST);",
        "CREATE INDEX i ON t(b, a);",
        "CREATE INDEX i ON t(a) INCLUDE (b);",
        "CREATE INDEX i ON t USING hash (a);",
        "CREATE INDEX i ON u(a);",
        "CREATE INDEX i ON t((lower(a)));",
        "CREATE INDEX i ON t(a text_pattern_ops);",
        'CREATE INDEX i ON t("a" text_pattern_ops);',
        "CREATE INDEX i ON ONLY t(a);",
        "CREATE INDEX i ON t(a) TABLESPACE fast;",
        "CREATE INDEX i ON t(a) WITH (fillfactor = 70);",
    ],
)
def test_distinct_constraint_access_paths_remain_allowed(index: str) -> None:
    assert _check(f"CREATE TABLE t (id uuid PRIMARY KEY, a text UNIQUE, b text, UNIQUE (a, b));\n{index}") == []


def test_constraint_order_sections_drops_and_strict_prefixes_remain_allowed(subtests: pytest.Subtests) -> None:
    for source in [
        "CREATE INDEX i ON t(a);\nALTER TABLE t ADD CONSTRAINT k UNIQUE (a);\n",
        "-- migrate:up\nALTER TABLE t ADD CONSTRAINT k UNIQUE (a);\n-- migrate:down\nALTER TABLE t DROP CONSTRAINT k;\nCREATE INDEX i ON t(a);\n",
        "CREATE TABLE t (a text UNIQUE);\nCREATE INDEX i ON t(a);\nDROP INDEX i;\n",
        "CREATE TABLE t (a text, b text, UNIQUE (a, b));\nCREATE INDEX i ON t(a);\n",
    ]:
        with subtests.test(source=source):
            assert _check(source) == []


def test_constraint_copy_preserves_existing_strict_prefix_diagnostic() -> None:
    source = (
        "CREATE TABLE t (a text UNIQUE, b text);\nCREATE INDEX short_idx ON t(a);\nCREATE INDEX long_idx ON t(a, b);"
    )
    findings = _check(source)
    assert [(finding.line, finding.severity) for finding in findings] == [
        (2, DefaultLevel.WARNING),
        (3, DefaultLevel.WARNING),
    ]
    assert findings[0].message == (
        "Non-unique index `short_idx` repeats a PRIMARY KEY or UNIQUE constraint access path on table `t`; "
        "remove the non-unique copy unless an exact query plan proves distinct value."
    )
    assert findings[1].message == (
        "Index `short_idx` is a strict left prefix of `long_idx` on table `t`; "
        "the pair may overlap, so verify the exact query plan before retaining both."
    )


@pytest.mark.parametrize(
    ("later", "expected"),
    [
        pytest.param("DROP INDEX CONCURRENTLY IF EXISTS account_email_idx;\n", 0, id="copy-dropped"),
        pytest.param("DROP INDEX public.account_email_idx;\n", 0, id="default-schema"),
        pytest.param("DROP INDEX other_idx, account_email_idx;\n", 0, id="one-of-several"),
        pytest.param("DROP INDEX audit.account_email_idx;\n", 1, id="other-schema"),
        pytest.param("DROP INDEX other_idx;\n", 1, id="other-index"),
        pytest.param("SELECT 1;\n-- migrate:down\nDROP INDEX account_email_idx;\n", 1, id="rollback-only"),
        pytest.param("-- DROP INDEX account_email_idx;\n", 1, id="comment"),
        pytest.param("ALTER TABLE account DROP CONSTRAINT IF EXISTS account_email_key;\n", 0, id="constraint-dropped"),
        pytest.param("ALTER TABLE other DROP CONSTRAINT account_email_key;\n", 1, id="constraint-of-other-table"),
        pytest.param(
            "SELECT 1;\n-- migrate:down\nALTER TABLE account DROP CONSTRAINT account_email_key;\n",
            1,
            id="constraint-rollback-only",
        ),
    ],
)
def test_index_dropped_by_a_later_migration_is_not_a_copy(tmp_path: Path, later: str, expected: int) -> None:
    created = _migration(
        tmp_path,
        "002_account.sql",
        "CREATE TABLE account (email text UNIQUE);\nCREATE INDEX account_email_idx ON account(email);\n",
    )
    _migration(tmp_path, "003_drop.sql", later)
    assert len(NoDuplicateIndex().check(created, created.read_text())) == expected


def test_index_dropped_by_an_earlier_migration_is_still_a_copy(tmp_path: Path) -> None:
    _migration(tmp_path, "001_drop.sql", "DROP INDEX IF EXISTS second_idx;\n")
    created = _migration(
        tmp_path,
        "002_event.sql",
        "CREATE INDEX first_idx ON event(owner_id);\nCREATE INDEX second_idx ON event(owner_id);\n",
    )
    [finding] = NoDuplicateIndex().check(created, created.read_text())
    assert (finding.line, finding.severity) == (3, DefaultLevel.ERROR)


def test_remaining_copies_are_compared_after_a_later_drop(tmp_path: Path) -> None:
    created = _migration(
        tmp_path,
        "002_event.sql",
        "CREATE INDEX first_idx ON event(owner_id);\n"
        "CREATE INDEX second_idx ON event(owner_id);\n"
        "CREATE INDEX third_idx ON event(owner_id);\n",
    )
    _migration(tmp_path, "003_drop.sql", "DROP INDEX first_idx;\n")
    [finding] = NoDuplicateIndex().check(created, created.read_text())
    assert finding.message == "Index `third_idx` duplicates `second_idx` on table `event`; remove the later index."


def test_rollback_index_is_not_removed_by_a_later_drop(tmp_path: Path) -> None:
    created = _migration(
        tmp_path,
        "002_event.sql",
        "SELECT 1;\n-- migrate:down\nCREATE INDEX first_idx ON event(owner_id);\nCREATE INDEX second_idx ON event(owner_id);\n",
    )
    _migration(tmp_path, "003_drop.sql", "DROP INDEX second_idx;\n")
    assert len(NoDuplicateIndex().check(created, created.read_text())) == 1


@pytest.mark.parametrize(("dropped", "expected"), [("first_idx", 0), ("audit.first_idx", 0), ("public.first_idx", 1)])
def test_later_drop_finds_an_index_in_another_schema(tmp_path: Path, dropped: str, expected: int) -> None:
    created = _migration(
        tmp_path,
        "002_event.sql",
        "CREATE INDEX first_idx ON audit.event(owner_id);\nCREATE INDEX second_idx ON audit.event(owner_id);\n",
    )
    _migration(tmp_path, "003_drop.sql", f"DROP INDEX {dropped};\n")
    assert len(NoDuplicateIndex().check(created, created.read_text())) == expected


def _migration(root: Path, name: str, body: str) -> Path:
    path = root / "db" / "migrations" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"-- migrate:up\n{body}")
    return path


@pytest.mark.parametrize(
    ("name", "later", "expected"),
    [
        pytest.param("003_b.sql", "DROP INDEX b;\nCREATE INDEX b ON event(owner_id);\n", 1, id="created-again"),
        pytest.param("003_b.sql", "DROP INDEX b;\nCREATE INDEX b ON event(other_id);\n", 0, id="created-differently"),
        pytest.param("003_b.down.sql", "DROP INDEX b;\n", 1, id="rollback-file"),
        pytest.param("rollback/003_b.sql", "DROP INDEX b;\n", 1, id="rollback-directory"),
    ],
)
def test_only_a_lasting_drop_removes_a_copy(tmp_path: Path, name: str, later: str, expected: int) -> None:
    created = _migration(
        tmp_path, "002_event.sql", "CREATE INDEX a ON event(owner_id);\nCREATE INDEX b ON event(owner_id);\n"
    )
    _migration(tmp_path, name, later)
    assert len(NoDuplicateIndex().check(created, created.read_text())) == expected


@pytest.mark.parametrize(
    "later",
    [
        "DROP CONSTRAINT account_pkey",
        "DROP CONSTRAINT account_email_key, ADD CONSTRAINT account_email_key UNIQUE (email)",
        "DROP CONSTRAINT account_email_key, ADD UNIQUE (email)",
        "DROP CONSTRAINT account_email_key, ADD CONSTRAINT account_email_uq UNIQUE (email)",
        "DROP CONSTRAINT account_email_key, ADD PRIMARY KEY (email)",
    ],
)
def test_copy_of_a_constraint_that_stays_is_reported(tmp_path: Path, later: str) -> None:
    created = _migration(
        tmp_path,
        "002_account.sql",
        "CREATE TABLE account (id int PRIMARY KEY, email text UNIQUE);\nCREATE INDEX i ON account(email);\n",
    )
    _migration(tmp_path, "003_account.sql", f"ALTER TABLE account {later};\n")
    assert len(NoDuplicateIndex().check(created, created.read_text())) == 1


def test_dropped_constraint_does_not_hide_a_copy_in_a_rollback(tmp_path: Path) -> None:
    created = _migration(
        tmp_path,
        "002_account.sql",
        "SELECT 1;\n-- migrate:down\nCREATE TABLE account (email text UNIQUE);\nCREATE INDEX i ON account(email);\n",
    )
    _migration(tmp_path, "003_account.sql", "ALTER TABLE account DROP CONSTRAINT account_email_key;\n")
    assert len(NoDuplicateIndex().check(created, created.read_text())) == 1
