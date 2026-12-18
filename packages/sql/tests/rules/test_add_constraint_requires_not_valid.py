from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_sql_lint.rules.add_constraint_requires_not_valid import AddConstraintRequiresNotValid


if TYPE_CHECKING:
    from sarj_sql_lint.rule_base import Diagnostic, RuleExample


P = Path("supabase/migrations/001.sql")


def _check(source: str, path: Path = P) -> list[Diagnostic]:
    return AddConstraintRequiresNotValid().check(path, source)


_PUBLIC_EXAMPLES = AddConstraintRequiresNotValid.public_examples()


@pytest.mark.parametrize("example", tuple(_PUBLIC_EXAMPLES.values()), ids=tuple(_PUBLIC_EXAMPLES))
def test_public_documentation_examples_are_executable_probe(example: RuleExample) -> None:
    assert (
        len(AddConstraintRequiresNotValid().check(Path(example.focus_path), example.focus_source))
        == example.expected_count
    )


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("ALTER TABLE users ADD CONSTRAINT check_age CHECK (age >= 18);", id="direct-check"),
        pytest.param(
            "do $$ begin alter table child add /* reference */ foreign key (parent_id) references parent(id); end $$;",
            id="lowercase-guarded-foreign-key",
        ),
    ],
)
def test_constraint_without_not_valid_is_reported(source: str) -> None:
    diags = _check(source)
    assert len(diags) == 1
    assert diags[0].code == "SARJ111"


def test_not_valid_silences_the_check_constraint() -> None:
    assert _check("ALTER TABLE users ADD CONSTRAINT check_age CHECK (age >= 18) NOT VALID;") == []


def test_not_valid_silences_foreign_key_constraint() -> None:
    source = "ALTER TABLE child ADD FOREIGN KEY (parent_id) REFERENCES parent(id) NOT VALID;"
    assert _check(source) == []


@pytest.mark.parametrize(
    "reference",
    [
        "parent",
        'app."Parent Directory"',
        "parent ON DELETE CASCADE",
        "parent ON UPDATE SET NULL",
        "parent MATCH FULL",
        "parent DEFERRABLE INITIALLY DEFERRED",
        "parent NOT DEFERRABLE",
        "parent ENFORCED",
    ],
)
def test_foreign_key_can_use_the_referenced_primary_key(reference: str) -> None:
    assert len(_check(f"ALTER TABLE child ADD FOREIGN KEY (parent_id) REFERENCES {reference};")) == 1


@pytest.mark.parametrize(
    "action",
    [
        "FOREIGN KEY (parent_id) REFERENCES parent NOT VALID",
        "FOREIGN KEY (parent_id) REFERENCES parent NOT ENFORCED",
        "FOREIGN KEY (parent_id) REFERENCES parent(id) NOT ENFORCED",
        "CHECK (age >= 18) NOT ENFORCED",
    ],
)
def test_constraint_that_performs_no_validation_is_exempt(action: str) -> None:
    assert _check(f"ALTER TABLE child ADD {action};") == []


def test_implicit_primary_key_on_a_fresh_child_needs_no_deferred_validation() -> None:
    assert (
        _check("CREATE TABLE child(parent_id int); ALTER TABLE child ADD FOREIGN KEY (parent_id) REFERENCES parent;")
        == []
    )


@pytest.mark.parametrize("reference", ["", "parent.", "parent unexpected", "parent()"])
def test_incomplete_or_unsupported_reference_is_not_inferred(reference: str) -> None:
    assert _check(f"ALTER TABLE child ADD FOREIGN KEY (parent_id) REFERENCES {reference};") == []


def test_non_enforced_expression_words_do_not_disable_constraint_validation() -> None:
    assert len(_check('ALTER TABLE child ADD CHECK ("NOT" <> "ENFORCED");')) == 1


def test_sqlite_migration_is_not_given_postgres_advice() -> None:
    source = "-- dialect: sqlite\nALTER TABLE users ADD CONSTRAINT check_age CHECK (age >= 18);"
    assert _check(source, Path("db/migrations/001.sql")) == []


def test_generated_migration_is_not_reported() -> None:
    source = "--> statement-breakpoint\nALTER TABLE users ADD CHECK (age >= 18);"
    assert _check(source) == []


def test_table_created_earlier_in_same_migration_needs_no_deferred_validation() -> None:
    source = "CREATE TABLE users (age INTEGER);\nALTER TABLE users ADD CONSTRAINT check_age CHECK (age >= 18);"
    assert _check(source) == []


def test_reports_unnamed_check_and_foreign_key_constraints() -> None:
    source = (
        "ALTER TABLE users ADD CHECK (age >= 18);\nALTER TABLE users ADD FOREIGN KEY (team_id) REFERENCES teams(id);"
    )
    assert len(_check(source)) == 2


def test_reports_multiline_add_constraint() -> None:
    source = "ALTER TABLE users\nADD CONSTRAINT check_age\nCHECK (age >= 18);"
    diags = _check(source)
    assert len(diags) == 1
    assert diags[0].line == 2


def test_unique_constraint_is_not_a_validating_constraint() -> None:
    assert _check("ALTER TABLE t ADD CONSTRAINT uq UNIQUE (check);") == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "ALTER TABLE IF EXISTS users ADD CONSTRAINT users_age CHECK (age >= 18);",
            id="if-exists",
        ),
        pytest.param(
            "ALTER TABLE ONLY users ADD CONSTRAINT users_age CHECK (age >= 18);",
            id="only",
        ),
        pytest.param(
            "ALTER TABLE users * ADD CONSTRAINT users_age CHECK (age >= 18);",
            id="including-descendants",
        ),
        pytest.param(
            "ALTER TABLE IF EXISTS ONLY users * ADD FOREIGN KEY (team_id) REFERENCES teams(id);",
            id="if-exists-only-including-descendants",
        ),
    ],
)
def test_reports_supported_alter_table_variants(source: str) -> None:
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            'ALTER TABLE app."User Accounts" ADD CONSTRAINT "valid age" CHECK (age >= 18);',
            id="schema-qualified-space",
        ),
        pytest.param(
            'ALTER TABLE "tenant.schema"."user""accounts" ADD CHECK (age >= 18);',
            id="quoted-dot-and-escaped-quote",
        ),
        pytest.param(
            'ALTER TABLE "MixedCase" ADD FOREIGN KEY (team_id) REFERENCES "Team Directory"(id);',
            id="case-sensitive-table",
        ),
    ],
)
def test_reports_schema_qualified_and_quoted_identifiers(source: str) -> None:
    assert len(_check(source)) == 1


def test_reports_each_validating_constraint_in_a_multi_action_statement() -> None:
    source = """
ALTER TABLE users
    ADD CONSTRAINT users_age CHECK (age >= 18),
    ADD CONSTRAINT users_team FOREIGN KEY (team_id) REFERENCES teams(id);
"""
    diags = _check(source)
    assert len(diags) == 2
    assert {(diag.line, diag.col) for diag in diags} == {(3, 5), (4, 5)}


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            """
ALTER TABLE users
    ADD CONSTRAINT users_age CHECK (age >= 18) NOT VALID,
    ADD CONSTRAINT users_team FOREIGN KEY (team_id) REFERENCES teams(id);
""",
            id="safe-check-before-validating-foreign-key",
        ),
        pytest.param(
            """
ALTER TABLE users
    ADD CONSTRAINT users_age CHECK (age >= 18),
    ADD CONSTRAINT users_team FOREIGN KEY (team_id) REFERENCES teams(id) NOT VALID;
""",
            id="validating-check-before-safe-foreign-key",
        ),
        pytest.param(
            """
ALTER TABLE users
    ALTER COLUMN age SET DEFAULT 18,
    ADD CONSTRAINT users_age CHECK (age >= 18);
""",
            id="unrelated-action-before-validating-check",
        ),
    ],
)
def test_not_valid_is_scoped_to_its_own_alter_action(source: str) -> None:
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("ALTER TABLE users ADD CONSTRAINT users_age CHECK;", id="check-without-expression"),
        pytest.param("ALTER TABLE users ADD CONSTRAINT users_age CHECK ();", id="empty-check-expression"),
        pytest.param("ALTER TABLE users ADD CHECK (age >= 18;", id="unterminated-check-expression"),
        pytest.param("ALTER TABLE users ADD FOREIGN KEY;", id="foreign-key-without-columns"),
        pytest.param(
            "ALTER TABLE users ADD FOREIGN KEY (team_id);",
            id="foreign-key-without-reference",
        ),
        pytest.param(
            "ALTER TABLE users ADD FOREIGN KEY () REFERENCES teams(id);",
            id="foreign-key-with-empty-columns",
        ),
        pytest.param(
            "ALTER TABLE users ADD CONSTRAINT app.users_age CHECK (age >= 18);",
            id="schema-qualified-constraint-name",
        ),
        pytest.param(
            "ALTER TABLE users ADD FOREIGN KEY (team_id + 1) REFERENCES teams(id);",
            id="foreign-key-expression-in-columns",
        ),
        pytest.param(
            "ALTER TABLE users ADD FOREIGN KEY (team_id) REFERENCES teams(id + 1);",
            id="foreign-key-expression-in-referenced-columns",
        ),
    ],
)
def test_malformed_constraint_syntax_is_ignored(source: str) -> None:
    assert _check(source) == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "CREATE TABLE users (age INTEGER); ALTER TABLE users ADD CHECK (age >= 18);",
            id="unqualified-table",
        ),
        pytest.param(
            'CREATE TABLE app."User Accounts" (age INTEGER); ALTER TABLE app."User Accounts" ADD CHECK (age >= 18);',
            id="schema-qualified-quoted-table",
        ),
        pytest.param(
            "CREATE UNLOGGED TABLE users (age INTEGER); ALTER TABLE users ADD CHECK (age >= 18);",
            id="unlogged-table",
        ),
    ],
)
def test_unconditional_fresh_empty_table_is_exempt(source: str) -> None:
    assert _check(source) == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "CREATE TABLE IF NOT EXISTS users (age INTEGER); ALTER TABLE users ADD CHECK (age >= 18);",
            id="create-if-not-exists-may-preserve-old-rows",
        ),
        pytest.param(
            "CREATE TABLE users AS SELECT age FROM old_users; ALTER TABLE users ADD CHECK (age >= 18);",
            id="create-table-as-select",
        ),
        pytest.param(
            "CREATE TABLE users (age INTEGER); INSERT INTO users VALUES (21); ALTER TABLE users ADD CHECK (age >= 18);",
            id="insert-values",
        ),
        pytest.param(
            "CREATE TABLE users (age INTEGER); INSERT INTO users SELECT age FROM old_users; "
            "ALTER TABLE users ADD CHECK (age >= 18);",
            id="insert-select-backfill",
        ),
        pytest.param(
            "CREATE TABLE users (age INTEGER); COPY users (age) FROM '/tmp/users.csv'; "
            "ALTER TABLE users ADD CHECK (age >= 18);",
            id="copy-from-backfill",
        ),
        pytest.param(
            "CREATE TABLE users (age INTEGER) PARTITION BY RANGE (age); "
            "ALTER TABLE users ATTACH PARTITION old_users FOR VALUES FROM (0) TO (100); "
            "ALTER TABLE users ADD CHECK (age >= 18);",
            id="attach-populated-partition",
        ),
    ],
)
def test_potentially_populated_table_is_not_treated_as_fresh(source: str) -> None:
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "-- ALTER TABLE users ADD CHECK (age >= 18);\nSELECT 1;",
            id="line-comment",
        ),
        pytest.param(
            "/* ALTER TABLE users ADD FOREIGN KEY (team_id) REFERENCES teams(id); */\nSELECT 1;",
            id="block-comment",
        ),
        pytest.param(
            "SELECT 'ALTER TABLE users ADD CHECK (age >= 18);';",
            id="single-quoted-string",
        ),
        pytest.param(
            "DO $$ BEGIN RAISE NOTICE 'ALTER TABLE users ADD CHECK (age >= 18);'; END $$;",
            id="dollar-quoted-body",
        ),
    ],
)
def test_non_executable_constraint_text_is_ignored(source: str) -> None:
    assert _check(source) == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "ALTER /* deployment comment */ TABLE users ADD CHECK (age >= 18);",
            id="comment-between-keywords",
        ),
        pytest.param(
            "ALTER TABLE users ADD CHECK (note <> 'NOT VALID');",
            id="not-valid-inside-string",
        ),
        pytest.param(
            "ALTER TABLE users ADD CHECK (note <> $$NOT VALID$$);",
            id="not-valid-inside-dollar-quoted-string",
        ),
        pytest.param(
            "ALTER TABLE users ADD CHECK (age >= 18) /* NOT VALID */;",
            id="not-valid-inside-comment",
        ),
    ],
)
def test_comments_and_strings_do_not_hide_a_validating_constraint(source: str) -> None:
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("ALTER TABLE users ADD CONSTRAINT users_email UNIQUE (email);", id="unique"),
        pytest.param("ALTER TABLE users ADD CONSTRAINT users_pk PRIMARY KEY (id);", id="primary-key"),
        pytest.param(
            "ALTER TABLE bookings ADD CONSTRAINT no_overlap EXCLUDE USING gist (room WITH =);",
            id="exclude",
        ),
    ],
)
def test_constraint_types_that_do_not_support_not_valid_are_excluded(source: str) -> None:
    assert _check(source) == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            'ALTER TABLE "users;archive" ADD CONSTRAINT positive_age CHECK (age > 0);',
            id="semicolon-in-table-identifier",
        ),
        pytest.param(
            'ALTER TABLE users ADD CONSTRAINT positive_age CHECK ("age;current" > 0);',
            id="semicolon-in-column-identifier",
        ),
    ],
)
def test_quoted_identifier_semicolons_do_not_split_an_existing_table_constraint(source: str) -> None:
    diagnostics = _check(source)

    assert len(diagnostics) == 1
    assert diagnostics[0].code == "SARJ111"


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            'CREATE TABLE "users;archive" (age integer);\n'
            'ALTER TABLE "users;archive" ADD CONSTRAINT positive_age CHECK (age > 0);',
            id="fresh-table",
        ),
        pytest.param(
            'ALTER TABLE "users;archive" ADD CONSTRAINT positive_age CHECK (age > 0) NOT VALID;',
            id="deferred-validation",
        ),
    ],
)
def test_quoted_identifier_semicolons_preserve_safe_constraint_boundaries(source: str) -> None:
    assert _check(source) == []


@pytest.mark.parametrize(
    ("created", "altered", "expected"),
    [
        ('"users"', "users", 0),
        ("USERS", '"users"', 0),
        ('"app"."users"', "app.users", 0),
        ('"Users"', "users", 1),
        ('"app.users"', "app.users", 1),
        ('"user""accounts"', '"user""accounts"', 0),
    ],
)
def test_fresh_table_identity_obeys_postgres_identifier_folding(created: str, altered: str, expected: int) -> None:
    source = f"CREATE TABLE {created} (age integer);\nALTER TABLE {altered} ADD CHECK (age >= 18);"

    assert len(_check(source)) == expected


def test_equivalent_quoted_name_does_not_preserve_freshness_after_a_write() -> None:
    source = (
        'CREATE TABLE "users" (age integer);\nINSERT INTO users VALUES (21);\nALTER TABLE users ADD CHECK (age >= 18);'
    )

    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        "CREATE TABLE scratch (id bigint);\nALTER TABLE scratch RENAME TO scratch_empty;\nALTER TABLE old_existing RENAME TO scratch;\nALTER TABLE scratch ADD CONSTRAINT positive_id CHECK (id > 0);\n",
        "CREATE TABLE app.scratch (id bigint);\nALTER TABLE app.scratch RENAME TO scratch_empty;\nALTER TABLE app.old_existing RENAME TO scratch;\nALTER TABLE app.scratch ADD CHECK (id > 0);",
        'CREATE TABLE "Scratch" (id bigint);\nALTER TABLE "Scratch" RENAME TO scratch_empty;\nALTER TABLE old_existing RENAME TO "Scratch";\nALTER TABLE "Scratch" ADD CHECK (id > 0);',
    ],
)
def test_relation_rename_reuse_does_not_lend_freshness(source: str) -> None:
    diagnostics = _check(source)
    assert len(diagnostics) == 1
    assert diagnostics[0].code == "SARJ111"


@pytest.mark.parametrize(
    "source",
    [
        "CREATE TABLE scratch (id bigint);\nALTER TABLE scratch RENAME TO scratch_empty;\nALTER TABLE old_existing RENAME TO scratch;\nALTER TABLE scratch ADD CONSTRAINT positive_id CHECK (id > 0) NOT VALID;\n",
        "CREATE TABLE scratch (id bigint);\nALTER TABLE scratch RENAME TO scratch_empty;\nALTER TABLE scratch_empty ADD CHECK (id > 0);",
        "CREATE TABLE app.scratch (id bigint);\nALTER TABLE app.scratch RENAME TO scratch_empty;\nALTER TABLE app.scratch_empty ADD CHECK (id > 0);",
        "CREATE TABLE scratch (id bigint);\nALTER TABLE scratch RENAME COLUMN id TO renamed_id;\nALTER TABLE scratch ADD CHECK (renamed_id > 0);",
        "CREATE TABLE scratch (id bigint);\nALTER TABLE IF EXISTS old_missing RENAME TO scratch;\nALTER TABLE scratch ADD CHECK (id > 0);",
        "CREATE TABLE scratch (id bigint CONSTRAINT positive CHECK (id > 0));\nALTER TABLE scratch RENAME CONSTRAINT positive TO renamed_positive;\nALTER TABLE scratch ADD CHECK (id < 10);",
    ],
)
def test_fresh_relation_rename_and_nonrelation_renames_keep_safe_ownership(source: str) -> None:
    assert _check(source) == []


@pytest.mark.parametrize("boundary", ["-- migrate:down", "-- +goose Down", "--changeset owner:2"])
def test_migration_sections_do_not_share_an_empty_table_proof(boundary: str) -> None:
    source = f"CREATE TABLE child(id int);\n{boundary}\nALTER TABLE child ADD CHECK(id > 0);"
    diagnostics = _check(source)
    assert len(diagnostics) == 1
    assert diagnostics[0].line == 3


@pytest.mark.parametrize(
    "between",
    [
        "SET search_path = other;",
        "SET LOCAL search_path = other;",
        'SET "search_path" = other;',
        "SET SCHEMA 'other';",
        "RESET search_path;",
        "RESET ROLE;",
        "RESET SESSION AUTHORIZATION;",
        "SET ROLE another;",
        "SET SESSION AUTHORIZATION another;",
        "SET session_authorization = 'another';",
        "CREATE TABLE snapshot AS SELECT populate_child();",
        "CREATE TEMP TABLE snapshot AS SELECT populate_child();",
        "CREATE MATERIALIZED VIEW snapshot AS SELECT populate_child();",
        "CREATE EXTENSION custom_extension;",
        "ALTER TABLE existing ALTER COLUMN id TYPE int USING populate_child();",
        "ALTER TABLE existing ALTER id SET DATA TYPE int;",
        "ALTER TABLE existing ADD COLUMN copied int DEFAULT populate_child();",
        "ALTER TABLE existing ADD COLUMN copied int GENERATED ALWAYS AS (populate_child()) STORED;",
    ],
)
def test_relation_resolution_and_executing_ddl_revoke_the_empty_table_proof(between: str) -> None:
    source = f"CREATE TABLE child(id int);\n{between}\nALTER TABLE child ADD CHECK(id > 0);"
    diagnostics = _check(source)
    assert len(diagnostics) == 1
    assert diagnostics[0].line == 3


@pytest.mark.parametrize(
    "between",
    [
        "COMMENT ON TABLE child IS '-- migrate:down';",
        "GRANT SELECT ON child TO reader;",
        "SET LOCAL lock_timeout = '5s';",
        "CREATE INDEX child_id ON child(id);",
        "CREATE TABLE snapshot AS SELECT populate_child() WITH NO DATA;",
        "CREATE MATERIALIZED VIEW snapshot AS SELECT populate_child() WITH NO DATA;",
        "ALTER TABLE existing ALTER COLUMN type SET STATISTICS 100;",
        "ALTER TABLE existing ALTER COLUMN id SET DEFAULT populate_child();",
    ],
)
def test_nonexecuting_ddl_preserves_fresh_table_ownership(between: str) -> None:
    source = f"CREATE TABLE child(id int);\n{between}\nALTER TABLE child ADD CHECK(id > 0);"
    assert _check(source) == []


@pytest.mark.parametrize("relation", ["child", "public.child", '"public"."child"'])
@pytest.mark.parametrize(
    "setting",
    [
        "SET LOCAL search_path = other;",
        "SET SCHEMA 'other';",
        "SET ROLE another;",
        "SET SESSION AUTHORIZATION another;",
        "RESET search_path;",
        "RESET ROLE;",
        "RESET SESSION AUTHORIZATION;",
        "RESET ALL;",
    ],
)
def test_resolution_settings_preserve_explicitly_qualified_relation_identity(relation: str, setting: str) -> None:
    source = f"CREATE TABLE {relation}(id int);\n{setting}\nALTER TABLE {relation} ADD CHECK(id > 0);"
    assert len(_check(source)) == (1 if relation == "child" else 0)


def test_reports_first_guarded_constraint_in_do_body() -> None:
    source = "DO $$\nBEGIN\n  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'c') THEN\n    ALTER TABLE users ADD CONSTRAINT c CHECK (age > 0);\n  END IF;\nEND $$;"
    [finding] = _check(source)
    assert finding.line == 4


def test_reports_first_constraint_in_do_exception_block() -> None:
    source = "DO $$ BEGIN ALTER TABLE child ADD CONSTRAINT child_parent_fk FOREIGN KEY (parent_id) REFERENCES parent (id); EXCEPTION WHEN duplicate_object THEN NULL; END $$;"
    assert len(_check(source)) == 1


def test_reports_two_consecutive_guarded_constraints_in_do_body() -> None:
    source = """DO $$ BEGIN
IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'first_fk') THEN
ALTER TABLE first_child ADD CONSTRAINT first_fk FOREIGN KEY (parent_id) REFERENCES parent (id);
END IF;
IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'second_fk') THEN
ALTER TABLE second_child ADD CONSTRAINT second_fk FOREIGN KEY (parent_id) REFERENCES parent (id);
END IF;
END $$;"""
    assert [finding.line for finding in _check(source)] == [3, 6]


@pytest.mark.parametrize(
    "source",
    [
        "DO $$\nBEGIN\n  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'c') THEN\n    ALTER TABLE users ADD CONSTRAINT c CHECK (age > 0) NOT VALID;\n  END IF;\nEND $$;",
        "DO $$ BEGIN IF true THEN EXECUTE 'ALTER TABLE users ADD CONSTRAINT c CHECK (age > 0)'; END IF; END $$;",
        "DO $$ BEGIN IF true THEN ALTER TABLE users ADD CONSTRAINT u UNIQUE (email); END IF; END $$;",
        "CREATE FUNCTION f() RETURNS void AS $$ BEGIN ALTER TABLE users ADD CONSTRAINT c CHECK (age > 0); END $$ LANGUAGE plpgsql;",
        "CREATE PROCEDURE f() LANGUAGE plpgsql AS $$ BEGIN ALTER TABLE users ADD CONSTRAINT c CHECK (age > 0); END $$;",
        "DO $$ BEGIN ALTER TABLE users ADD CONSTRAINT c CHECK (age > 0) NOT ENFORCED; END $$;",
        "DO $$ BEGIN ALTER TABLE users ADD CONSTRAINT p PRIMARY KEY (id); END $$;",
        "DO $$ BEGIN /* ALTER TABLE users ADD CHECK (age > 0); */ PERFORM 1; END $$;",
    ],
)
def test_do_body_precision_boundaries_remain_allowed(source: str) -> None:
    assert _check(source) == []


def test_existing_constraint_after_do_body_semicolon_is_preserved() -> None:
    source = "DO $$ BEGIN PERFORM 1; ALTER TABLE users ADD CONSTRAINT c CHECK (age > 0); END $$;"
    [finding] = _check(source)
    assert finding.line == 1
    assert finding.col == 20


@pytest.mark.parametrize("prefix", ["IF true THEN", "IF false THEN NULL; ELSE", "LOOP"])
def test_reports_constraint_after_do_control_flow_boundary(prefix: str) -> None:
    assert len(_check(f"DO $$ BEGIN {prefix} ALTER TABLE users ADD CHECK (age > 0); END $$;")) == 1
