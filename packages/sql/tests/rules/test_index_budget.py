from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_sql_lint.rules.index_budget import IndexBudget


if TYPE_CHECKING:
    from sarj_sql_lint.rule_base import Diagnostic, RuleExample


MIGRATION = Path("db/migrations/004_indexes.sql")


def _check(source: str, path: Path = MIGRATION) -> list[Diagnostic]:
    return IndexBudget().check(path, source)


@pytest.mark.parametrize(
    "example",
    tuple(IndexBudget.public_examples().values()),
    ids=tuple(IndexBudget.public_examples()),
)
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:
    assert len(_check(example.focus_source, Path(example.focus_path))) == example.expected_count


def test_reports_every_index_beyond_per_table_budget() -> None:
    source = "\n".join(f"CREATE INDEX event_{column}_idx ON event({column});" for column in "abcdef")
    assert [finding.line for finding in _check(source)] == [4, 5, 6]


def test_reports_indexes_beyond_file_budget_across_tables() -> None:
    source = "\n".join(f"CREATE INDEX table_{i}_idx ON table_{i}(owner_id);" for i in range(1, 11))
    assert [finding.line for finding in _check(source)] == [9, 10]


@pytest.mark.parametrize(
    "comment",
    [
        "-- index-justification: app-read: delivery queue; query: app/event_store.py#claim; explain: https://metrics.example.test/reads/812",
        "-- index-justification: referential-action: ON DELETE CASCADE",
        "-- index-justification: referential-action: SET NULL",
    ],
)
@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
def test_former_justification_comments_cannot_waive_budget(comment: str, newline: str) -> None:
    source = (
        "CREATE INDEX a_idx ON event(a);\nCREATE INDEX b_idx ON event(b);\nCREATE INDEX c_idx ON event(c);\n"
        f"{comment}\nCREATE INDEX d_idx ON event(d);\n"
    )
    assert len(_check(source.replace("\n", newline))) == 1


def test_explicit_unique_indexes_consume_the_physical_index_budget() -> None:
    source = "\n".join(f"CREATE UNIQUE INDEX event_{column}_key ON event({column});" for column in "abcdefghi")
    assert [finding.line for finding in _check(source)] == [4, 5, 6, 7, 8, 9]


def test_unique_index_comment_cannot_waive_budget() -> None:
    prefix = "CREATE INDEX a_idx ON event(a);\nCREATE INDEX b_idx ON event(b);\nCREATE INDEX c_idx ON event(c);\n"
    comment = "-- index-justification: uniqueness-constraint: external account identity; ticket: APP-812\n"
    [finding] = _check(f"{prefix}{comment}CREATE UNIQUE INDEX d_idx ON event(d);\n")
    assert "inline UNIQUE constraints" in finding.message
    assert "comment" not in finding.message


def test_exact_table_and_file_boundaries_are_allowed() -> None:
    source = "\n".join(f"CREATE INDEX table_{i}_idx ON table_{i}(owner_id);" for i in range(1, 9))
    assert _check(source) == []


def test_duplicate_shapes_and_same_name_replacements_do_not_consume_budget() -> None:
    source = """
CREATE INDEX event_a_idx ON event(a);
CREATE INDEX duplicate_a_idx ON event(a);
CREATE INDEX event_b_idx ON event(b);
CREATE INDEX event_c_idx ON event(c);
DROP INDEX event_a_idx;
CREATE INDEX event_a_idx ON event(a, created_at);
"""
    assert _check(source) == []


@pytest.mark.parametrize("alias_key", ["a", '"a" ASC NULLS LAST'])
def test_replacing_duplicate_index_name_preserves_table_budget(alias_key: str) -> None:
    source = (
        "CREATE INDEX a_idx ON event(a);\n"
        f"CREATE INDEX alias_idx ON event({alias_key});\n"
        "CREATE INDEX b_idx ON event(b);\n"
        "CREATE INDEX c_idx ON event(c);\n"
        "DROP INDEX alias_idx;\n"
        "DROP INDEX a_idx;\n"
        "CREATE INDEX alias_idx ON event(d);\n"
    )
    assert _check(source) == []
    [finding] = _check(source + "DROP INDEX alias_idx;\nCREATE INDEX d_idx ON event(d);\n")
    assert (finding.line, finding.col) == (9, 1)


def test_replacing_duplicate_index_name_preserves_migration_budget() -> None:
    source = "\n".join(f"CREATE INDEX table_{i}_idx ON table_{i}(owner_id);" for i in range(1, 9))
    source += (
        '\nCREATE INDEX alias_idx ON table_8("owner_id" ASC NULLS LAST);\n'
        "DROP INDEX alias_idx;\n"
        "DROP INDEX table_8_idx;\n"
        "CREATE INDEX alias_idx ON table_8(created_at);\n"
    )
    assert _check(source) == []
    [finding] = _check(source + "CREATE INDEX table_9_idx ON table_9(owner_id);\n")
    assert (finding.line, finding.col) == (13, 1)


def test_duplicate_index_names_remain_schema_scoped() -> None:
    source = (
        "CREATE INDEX a_idx ON one.event(a);\n"
        'CREATE INDEX "alias_idx" ON one.event(a);\n'
        "CREATE INDEX b_idx ON two.event(b);\n"
        "CREATE INDEX c_idx ON two.event(c);\n"
        "CREATE INDEX d_idx ON two.event(d);\n"
        "CREATE INDEX alias_idx ON two.event(a);\n"
    )
    [finding] = _check(source)
    assert (finding.line, finding.col) == (6, 1)


@pytest.mark.parametrize(
    ("first", "second"), [("language", '"language" ASC NULLS LAST'), ('"language" ASC NULLS LAST', "language")]
)
def test_equivalent_index_keys_share_one_table_budget_slot(first: str, second: str) -> None:
    source = (
        "CREATE INDEX idx_agent_profile_organization_id ON agent_profile(organization_id);\n"
        f"CREATE INDEX idx_agent_profile_language ON agent_profile({first});\n"
        f"CREATE INDEX equivalent_language ON agent_profile({second});\n"
        "CREATE INDEX idx_agent_profile_created_at ON agent_profile(created_at);\n"
    )
    assert _check(source) == []
    [finding] = _check(source + "CREATE INDEX idx_agent_profile_name ON agent_profile(name);\n")
    assert (finding.line, finding.col) == (5, 1)


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ('(name COLLATE "C" text_pattern_ops)', '(name COLLATE "C" text_pattern_ops ASC NULLS LAST)'),
        (
            '("name" COLLATE pg_catalog."C" pg_catalog.text_pattern_ops DESC, id)',
            '(name COLLATE pg_catalog."C" pg_catalog.text_pattern_ops DESC NULLS FIRST, id ASC)',
        ),
        ('(owner_id) INCLUDE ("payload")', "(owner_id ASC) INCLUDE (payload)"),
        ('USING hash ("owner_id")', "USING hash (owner_id)"),
    ],
)
def test_equivalent_index_modifiers_share_one_budget_slot(first: str, second: str) -> None:
    source = (
        f"CREATE INDEX first_idx ON event {first};\n"
        f"CREATE INDEX second_idx ON event {second};\n"
        "CREATE INDEX created_idx ON event(created_at);\n"
        "CREATE INDEX updated_idx ON event(updated_at);\n"
    )
    assert _check(source) == []


def test_equivalent_index_keys_share_one_migration_budget_slot() -> None:
    source = "\n".join(f"CREATE INDEX table_{i}_idx ON table_{i}(owner_id);" for i in range(1, 9))
    source += '\nCREATE INDEX ON table_8("owner_id" ASC NULLS LAST);\n'
    assert _check(source) == []
    [finding] = _check(source + "CREATE INDEX ON table_9(owner_id);\n")
    assert (finding.line, finding.col) == (10, 1)


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("(a, b)", "(a ASC, b DESC)"),
        ("(a)", "(a ASC NULLS FIRST)"),
        ("(a)", '("A")'),
        ("(a)", "(a, b)"),
        ("(a) WHERE active", "(a ASC) WHERE NOT active"),
        ("(a text_ops)", "(a text_pattern_ops ASC)"),
        ("(a) INCLUDE (b)", "(a ASC) INCLUDE (c)"),
        ("(a) WITH (fillfactor = 70)", "(a ASC) WITH (fillfactor = 80)"),
        ("(a) TABLESPACE fast", "(a ASC) TABLESPACE slow"),
    ],
)
def test_distinct_index_signatures_still_consume_separate_slots(first: str, second: str) -> None:
    source = (
        f"CREATE INDEX first_idx ON event {first};\n"
        f"CREATE INDEX second_idx ON event {second};\n"
        "CREATE INDEX created_idx ON event(created_at);\n"
        "  CREATE INDEX updated_idx ON event(updated_at);\n"
    )
    [finding] = _check(source)
    assert (finding.line, finding.col) == (4, 3)


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("CREATE UNIQUE INDEX first_idx ON event(a);", "CREATE INDEX second_idx ON event(a ASC);"),
        ("CREATE INDEX first_idx ON ONLY event(a);", "CREATE INDEX second_idx ON event(a ASC);"),
        ("CREATE INDEX first_idx ON event USING hash(a);", "CREATE INDEX second_idx ON event(a ASC);"),
        (
            "CREATE UNIQUE INDEX first_idx ON event(a) NULLS NOT DISTINCT;",
            "CREATE UNIQUE INDEX second_idx ON event(a ASC) NULLS DISTINCT;",
        ),
    ],
)
def test_distinct_index_options_still_consume_separate_slots(first: str, second: str) -> None:
    source = (
        f"{first}\n{second}\n"
        "CREATE INDEX created_idx ON event(created_at);\n"
        "CREATE INDEX updated_idx ON event(updated_at);\n"
    )
    assert [finding.line for finding in _check(source)] == [4]


def test_supports_quoted_qualified_identifiers_and_unnamed_indexes() -> None:
    source = """
CREATE INDEX "event a" ON "audit" . "Event Log"("owner id");
CREATE INDEX "event b" ON "audit"."Event Log"("created at");
CREATE INDEX ON "audit"."Event Log"("updated at");
CREATE INDEX "event d" ON "audit"."Event Log"("deleted at");
"""
    assert [finding.line for finding in _check(source)] == [5]


def test_each_unnamed_index_consumes_the_budget() -> None:
    source = "\n".join(f"CREATE INDEX ON event(column_{position});" for position in range(1, 5))
    assert [finding.line for finding in _check(source)] == [4]


def test_equivalent_quoted_lowercase_table_cannot_bypass_per_table_budget() -> None:
    source = """
CREATE INDEX event_a ON event(a);
CREATE INDEX event_b ON event(b);
CREATE INDEX event_c ON event(c);
CREATE INDEX event_d ON "event"(d);
"""
    assert [finding.line for finding in _check(source)] == [5]


def test_same_index_name_in_distinct_schemas_does_not_hide_table_budget() -> None:
    source = """
CREATE INDEX idx_status ON one.event(a);
CREATE INDEX idx_status ON two.event(a);
CREATE INDEX two_b ON two.event(b);
CREATE INDEX two_c ON two.event(c);
CREATE INDEX two_d ON two.event(d);
"""
    assert [finding.line for finding in _check(source)] == [6]


def test_ignores_create_index_text_in_stored_routine_bodies() -> None:
    source = """
CREATE FUNCTION build_indexes() RETURNS void AS $fn$
BEGIN
  CREATE INDEX body_a ON event(a);
  CREATE INDEX body_b ON event(b);
  CREATE INDEX body_c ON event(c);
  CREATE INDEX body_d ON event(d);
END
$fn$ LANGUAGE plpgsql;
"""
    assert _check(source) == []


def test_comment_before_anonymous_program_body_remains_irrelevant() -> None:
    source = """
-- CREATE FUNCTION fake() RETURNS void AS
DO $fn$
BEGIN
  CREATE INDEX body_a ON event(a);
  CREATE INDEX body_b ON event(b);
  CREATE INDEX body_c ON event(c);
  CREATE INDEX body_d ON event(d);
END
$fn$;
"""
    assert _check(source) == []


def test_does_not_infer_indexes_from_anonymous_program_body() -> None:
    source = """
DO $fn$
BEGIN
  CREATE INDEX body_a ON event(a);
  CREATE INDEX body_b ON event(b);
  CREATE INDEX body_c ON event(c);
  CREATE INDEX body_d ON event(d);
END
$fn$;
"""
    assert _check(source) == []


def test_ordinary_dollar_quoted_literal_cannot_create_indexes() -> None:
    source = """
COMMENT ON TABLE event IS $tag$
CREATE INDEX body_a ON event(a);
CREATE INDEX body_b ON event(b);
CREATE INDEX body_c ON event(c);
CREATE INDEX body_d ON event(d);
$tag$;
"""
    assert _check(source) == []


@pytest.mark.parametrize(
    "suffix",
    [
        "INCLUDE (payload) INCLUDE (created_at)",
        "WITH (fillfactor = 80) WITH (deduplicate_items = on)",
        "NULLS DISTINCT NULLS NOT DISTINCT",
        "TABLESPACE fast TABLESPACE slow",
    ],
)
def test_repeated_index_clauses_do_not_consume_budget(suffix: str) -> None:
    source = "\n".join(f"CREATE INDEX event_{column}_idx ON event({column}) {suffix};" for column in "abcdef")
    assert _check(source) == []


def test_clause_words_and_parentheses_inside_quoted_identifiers_are_data() -> None:
    source = "\n".join(
        f'CREATE INDEX event_{column}_idx ON event("{column})value") INCLUDE ("where") WHERE "include";'
        for column in "abcdef"
    )
    assert [finding.line for finding in _check(source)] == [4, 5, 6]


def test_unreserved_clause_word_in_predicate_does_not_hide_index() -> None:
    source = "\n".join(f"CREATE INDEX event_{column}_idx ON event({column}) WHERE include;" for column in "abcd")
    assert [finding.line for finding in _check(source)] == [4]


@pytest.mark.parametrize("dialect", ["mysql", "sqlite"])
def test_explicit_non_postgres_dialects_are_excluded(dialect: str) -> None:
    source = f"-- dialect: {dialect}\n" + "\n".join(
        f"CREATE INDEX event_{column}_idx ON event({column});" for column in "abcdef"
    )
    assert _check(source) == []


def test_malformed_create_index_tail_does_not_consume_budget() -> None:
    source = "\n".join(f"CREATE INDEX event_{column}_idx ON event({column}) THIS IS NOT SQL;" for column in "abcdef")
    assert _check(source) == []


@pytest.mark.parametrize(
    "path",
    [
        pytest.param(Path("tests/migrations/001.sql"), id="tests-directory"),
        pytest.param(Path("__tests__/migrations/001.sql"), id="dunder-tests-directory"),
    ],
)
def test_test_migrations_are_excluded(path: Path) -> None:
    source = "\n".join(f"CREATE INDEX event_{column}_idx ON event({column});" for column in "abcdef")
    assert _check(source, path) == []


@pytest.mark.parametrize(
    ("path", "prefix"),
    [
        (Path("schema.sql"), "-- PostgreSQL database dump\n"),
        (Path("queries/read.sql"), ""),
        (Path("db/migrations/004.sql"), "--> statement-breakpoint\n"),
    ],
)
def test_excludes_dump_non_migration_and_generated_sources(path: Path, prefix: str) -> None:
    source = prefix + "\n".join(f"CREATE INDEX event_{column}_idx ON event({column});" for column in "abcdef")
    assert _check(source, path) == []


def test_comments_and_strings_cannot_create_indexes() -> None:
    source = """
-- CREATE INDEX fake_a ON event(a);
SELECT 'CREATE INDEX fake_b ON event(b)';
CREATE INDEX a_idx ON event(a);
CREATE INDEX b_idx ON event(b);
CREATE INDEX c_idx ON event(c);
CREATE INDEX d_idx ON event(d);
"""
    findings = _check(source)
    assert len(findings) == 1
    assert findings[0].line == 7


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
def test_blank_line_does_not_reuse_an_earlier_valid_justification(newline: str) -> None:
    source = (
        "CREATE INDEX a_idx ON event(a);\nCREATE INDEX b_idx ON event(b);\nCREATE INDEX c_idx ON event(c);\n"
        "-- index-justification: referential-action: ON DELETE CASCADE\n\n"
        "CREATE INDEX d_idx ON event(d);\n"
    )
    [finding] = _check(source.replace("\n", newline))
    assert finding.line == 6


def test_rollback_restored_indexes_do_not_consume_budget() -> None:
    restores = "\n".join(f"CREATE INDEX table_{i}_idx ON table_{i}(owner_id);" for i in range(1, 10))
    same_table = "\n".join(f"CREATE INDEX event_{column}_idx ON event({column});" for column in "abcd")
    drops = "\n".join(f"DROP INDEX IF EXISTS table_{i}_idx;" for i in range(1, 10))
    source = f"-- migrate:up\n{drops}\n-- migrate:down\n{restores}\n{same_table}\n"
    assert _check(source) == []


def test_apply_section_after_rollback_section_still_consumes_budget() -> None:
    apply = "\n".join(f"CREATE INDEX event_{column}_idx ON event({column});" for column in "abcd")
    source = f"-- migrate:up\nDROP INDEX IF EXISTS old_idx;\n-- migrate:down\nCREATE INDEX old_idx ON event(z);\n-- migrate:up\n{apply}\n"
    assert [finding.line for finding in _check(source)] == [9]
