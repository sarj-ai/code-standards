from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_sql_lint.rules.index_concurrently import IndexConcurrently


if TYPE_CHECKING:
    from sarj_sql_lint.rule_base import Diagnostic, RuleExample


def _check(source: str, path: Path = Path("migration.sql")) -> list[Diagnostic]:
    return IndexConcurrently().check(path, source)


_PUBLIC_EXAMPLES = IndexConcurrently.public_examples()


@pytest.mark.parametrize("example", tuple(_PUBLIC_EXAMPLES.values()), ids=tuple(_PUBLIC_EXAMPLES))
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:
    assert len(IndexConcurrently().check(Path(example.focus_path), example.focus_source)) == example.expected_count


def test_flags_create_index_without_concurrently():
    src = "CREATE INDEX idx_orders_user ON orders(user_id);"
    diags = _check(src)
    assert len(diags) == 1
    assert "CONCURRENTLY" in diags[0].message


def test_flags_unnamed_index_on_existing_table():
    source = "-- dialect: postgres\nCREATE INDEX ON users(email);"
    assert len(_check(source)) == 1


def test_dbmate_transactional_migration_gets_compatible_paired_guidance() -> None:
    source = "-- migrate:up\nSET LOCAL lock_timeout = '2s';\nCREATE INDEX idx ON users(email);\n"

    (finding,) = _check(source)

    assert "transaction:false" in finding.message
    assert "SET`/`RESET" in finding.message


@pytest.mark.parametrize(
    "source",
    [
        "SELECT '-- migrate:up';\nCREATE INDEX idx ON users(email);\n",
        "-- documentation mentions -- migrate:up\nCREATE INDEX idx ON users(email);\n",
        "DO $body$\n-- migrate:up\n$body$;\nCREATE INDEX idx ON users(email);\n",
    ],
)
def test_dbmate_guidance_requires_an_exact_live_directive(source: str) -> None:
    (finding,) = _check(source)
    assert "dbmate" not in finding.message


def test_flags_create_unique_index_without_concurrently():
    src = "CREATE UNIQUE INDEX idx_orders_user ON orders(user_id);"
    assert len(_check(src)) == 1


def test_flags_create_index_if_not_exists_without_concurrently():
    src = "CREATE INDEX IF NOT EXISTS idx_orders_user ON orders(user_id);"
    assert len(_check(src)) == 1


def test_allows_create_index_concurrently():
    src = "CREATE INDEX CONCURRENTLY idx_orders_user ON orders(user_id);"
    assert _check(src) == []


def test_allows_create_unique_index_concurrently_if_not_exists():
    src = "CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS idx_u ON orders(user_id);"
    assert _check(src) == []


def test_is_case_insensitive():
    src = "create index idx_orders_user on orders(user_id);"
    assert len(_check(src)) == 1


def test_ignores_drop_index():
    src = "DROP INDEX CONCURRENTLY IF EXISTS idx_orders_user;"
    assert _check(src) == []


def test_skips_comment_lines():
    src = """
-- CREATE INDEX idx ON orders(user_id);
/* CREATE INDEX idx2 ON orders(note); */
"""
    assert _check(src) == []


def test_allows_index_on_table_created_in_the_same_file():
    src = """
CREATE TABLE orders (id BIGSERIAL PRIMARY KEY, user_id BIGINT);
CREATE INDEX idx_orders_user ON orders (user_id);
"""
    assert _check(src) == []


def test_allows_index_on_quoted_table_created_in_the_same_file():
    src = """
CREATE TABLE "Workflow" ("id" TEXT NOT NULL, "userId" INTEGER);
CREATE INDEX "Workflow_userId_idx" ON "Workflow"("userId");
"""
    assert _check(src) == []


def test_allows_index_on_schema_qualified_table_created_in_the_same_file():
    src = """
CREATE TABLE IF NOT EXISTS public.orders (id BIGSERIAL PRIMARY KEY, user_id BIGINT);
CREATE INDEX idx_orders_user ON public.orders (user_id);
"""
    assert _check(src) == []


def test_new_table_exemption_preserves_postgres_relation_identity(subtests: pytest.Subtests) -> None:
    for case, created, indexed, expected in [
        ("different-schemas", "scratch.items", "app.items", 1),
        ("quoted-schema-case", '"App".items', "app.items", 1),
        ("quoted-table-case", '"Items"', "items", 1),
        ("quoted-dot-is-not-qualification", '"app.items"', "app.items", 1),
        ("unicode-name-does-not-prove-prefix", "café", "caf", 1),
        ("same-unquoted-unicode", "café", "café", 0),
        ("unicode-folds-ascii-only", "CAFÉ", "cafÉ", 0),
        ("unicode-case-remains-distinct", "CAFÉ", "café", 1),
        ("quoted-unicode-equivalent", '"cafÉ"', "CAFÉ", 0),
        ("quoted-unicode-preserves-ascii-case", '"CAFÉ"', "CAFÉ", 1),
        ("unicode-combining-characters", '"नमस्ते"', "नमस्ते", 0),
        ("quoted-newline", '"item\nname"', '"item\nname"', 0),
        ("comment-does-not-truncate-qualification", "app /* explanation */ . items", "app", 1),
        ("qualified-create-may-be-unqualified-target", "public.items", "items", 0),
        ("unqualified-create-may-be-qualified-target", "items", "public.items", 0),
        ("catalog-qualified-create", "current_db.public.items", "public.items", 0),
        ("catalog-qualified-target", "public.items", "current_db.public.items", 0),
        ("quoted-catalog", '"current.db".public.items', "public.items", 0),
        ("catalog-distinct-schemas", "current_db.scratch.items", "current_db.app.items", 1),
        ("catalog-create-distinct-schema", "current_db.scratch.items", "app.items", 1),
        ("catalog-target-distinct-schema", "scratch.items", "current_db.app.items", 1),
        ("catalog-preserves-quoted-schema", 'current_db."App".items', "app.items", 1),
        ("temp-alias-create", "pg_temp.items", "pg_temp_3.items", 0),
        ("temp-alias-target", "pg_temp_3.items", "pg_temp.items", 0),
        ("quoted-numbered-temp-schema", '"pg_temp_3".items', "pg_temp.items", 0),
        ("catalog-temp-create", "current_db.pg_temp_3.items", "pg_temp.items", 0),
        ("catalog-temp-target", "pg_temp_3.items", "current_db.pg_temp.items", 0),
        ("explicit-temp-target-is-session-local", "public.items", "pg_temp_3.items", 0),
        ("temp-and-ordinary-schemas-differ", "pg_temp_3.items", "public.items", 1),
        ("temp-like-schema-is-not-numbered", "pg_temp.items", "pg_temp_custom.items", 1),
        ("quoted-uppercase-temp-like-schema", "pg_temp.items", '"PG_TEMP_3".items', 1),
        ("unquoted-case-folds", "APP.ITEMS", "app.items", 0),
        ("quoted-lowercase-equivalent", '"app"."items"', "app.items", 0),
        ("qualification-whitespace", "app . items", "app.items", 0),
        ("qualification-comments", "app /* explanation */ . items", "app.items", 0),
        ("same-quoted-case", '"App"."Items"', '"App"."Items"', 0),
        ("escaped-identifier-quotes", '"ap""p"."it""ems"', '"ap""p"."it""ems"', 0),
        ("quoted-identifier-spaces", '"app data"."item data"', '"app data"."item data"', 0),
        ("dollar-in-unquoted-identifier", "app.it$ems", "app.it$ems", 0),
    ]:
        with subtests.test(case):
            source = f"CREATE TABLE IF NOT EXISTS {created} (id bigint);\nCREATE INDEX IF NOT EXISTS items_idx ON {indexed}(id);\n"

            assert len(_check(source)) == expected


def test_explicit_temporary_targets_need_no_same_file_creation_proof(subtests: pytest.Subtests) -> None:
    for case, target, expected in [
        ("current-temp-alias", "pg_temp.items", 0),
        ("numbered-temp-schema", "pg_temp_3.items", 0),
        ("quoted-temp-alias", '"pg_temp".items', 0),
        ("catalog-temp-target", "current_db.pg_temp.items", 0),
        ("uppercase-schema-is-distinct", '"PG_TEMP".items', 1),
        ("uppercase-numbered-schema-is-distinct", '"PG_TEMP_3".items', 1),
        ("temp-like-name-is-ordinary", "pg_temp_custom.items", 1),
        ("quoted-dot-is-an-ordinary-table-name", '"pg_temp.items"', 1),
        ("ordinary-table-still-requires-concurrency", "public.items", 1),
    ]:
        with subtests.test(case):
            source = f"CREATE TABLE scratch.items(id int);\nCREATE INDEX items_idx ON {target}(id);\n"

            assert len(_check(source)) == expected


@pytest.mark.parametrize("search_path", ["public", "another_schema"])
def test_search_path_does_not_override_ambiguous_qualification_abstention(search_path: str) -> None:
    source = (
        f"SET search_path={search_path};\nCREATE TABLE public.items(id int);\nCREATE INDEX items_idx ON items(id);\n"
    )

    assert _check(source) == []


def test_on_inside_a_quoted_index_name_does_not_replace_the_real_target() -> None:
    source = 'CREATE TABLE items(id int);\nCREATE INDEX IF NOT EXISTS "name ON unrelated" ON items(id);\n'

    assert _check(source) == []


@pytest.mark.parametrize(("target", "expected"), [("existing", 1), ('"on"', 0)])
def test_on_inside_an_unquoted_unicode_index_name_is_not_a_keyword(target: str, expected: int) -> None:
    source = f'CREATE TABLE "on"(id int);\nCREATE INDEX name_🐈ON ON {target}(id);\n'

    assert len(_check(source)) == expected


def test_allows_index_whose_on_clause_is_on_a_later_line():
    src = """
CREATE TABLE orders (id BIGSERIAL PRIMARY KEY, user_id BIGINT);
CREATE INDEX idx_orders_user
    ON orders (user_id);
"""
    assert _check(src) == []


def test_flags_index_on_a_table_not_created_in_this_file():
    src = """
CREATE TABLE orders (id BIGSERIAL PRIMARY KEY);
CREATE INDEX idx_users_email ON users (email);
"""
    diags = _check(src)
    assert len(diags) == 1
    assert diags[0].line == 3


def test_flags_index_created_before_its_table_in_the_same_file():
    src = """
CREATE INDEX idx_orders_user ON orders (user_id);
CREATE TABLE orders (id BIGSERIAL PRIMARY KEY, user_id BIGINT);
"""
    assert len(_check(src)) == 1


def test_flags_index_when_only_a_commented_out_create_table_precedes_it():
    src = """
-- CREATE TABLE orders (id BIGSERIAL PRIMARY KEY);
CREATE INDEX idx_orders_user ON orders (user_id);
"""
    assert len(_check(src)) == 1


def test_allows_plain_create_index_in_sqlite():
    src = "CREATE INDEX `i` ON `users` (`email`);"
    assert _check(src) == []


def test_allows_plain_create_index_in_mysql():
    src = """
CREATE TABLE `users` (`id` int UNSIGNED NOT NULL AUTO_INCREMENT) ENGINE=InnoDB;
CREATE INDEX `email_idx` ON `sessions` (`email`);
"""
    assert _check(src) == []


def test_flags_plain_create_index_with_no_dialect_marker():
    src = 'CREATE INDEX idx_users_email ON "users" (email);'
    assert len(_check(src)) == 1


def test_reports_each_blocking_index_build() -> None:
    source = 'CREATE INDEX idx_users_email ON "users" (email);\nCREATE INDEX idx_users_name ON "users" (name);\n'

    assert [finding.line for finding in _check(source)] == [1, 2]


def test_each_dbmate_section_gets_its_own_native_transaction_guidance() -> None:
    source = "-- migrate:up transaction:false\nCREATE INDEX first_idx ON public_example(first);\n-- migrate:down transaction:true\nCREATE INDEX second_idx ON public_example(second);\n"
    first, second = _check(source)
    assert "transaction:false" not in first.message
    assert "transaction:false" in second.message


def test_flags_forward_drop_index_without_concurrently_as_warning(subtests: pytest.Subtests) -> None:
    cases = [
        ("plain", "DROP INDEX idx_users_email;", "DROP INDEX CONCURRENTLY", False),
        ("if-exists", "DROP INDEX IF EXISTS public.idx_users_email;", "DROP INDEX CONCURRENTLY", False),
        ("restrict", "DROP INDEX IF EXISTS idx_users_email RESTRICT;", "DROP INDEX CONCURRENTLY", False),
        ("lowercase", "drop index if exists idx_users_email;", "DROP INDEX CONCURRENTLY", False),
        ("unquoted-cascade-name", "DROP INDEX cascade;", "DROP INDEX CONCURRENTLY", False),
        ("qualified-cascade-name", "DROP INDEX public.cascade;", "DROP INDEX CONCURRENTLY", False),
        ("if-exists-cascade-name", "DROP INDEX IF EXISTS cascade;", "DROP INDEX CONCURRENTLY", False),
        ("multi-target", "DROP INDEX IF EXISTS idx_a, idx_b;", "multiple indexes concurrently", False),
        ("multi-target-cascade-name", "DROP INDEX idx_a, cascade;", "multiple indexes concurrently", False),
        (
            "multi-target-fresh-plus-restrict-name",
            "CREATE TABLE items (id INT);\nCREATE INDEX idx_fresh ON items(id);\nDROP INDEX idx_fresh, restrict;\n",
            "multiple indexes concurrently",
            False,
        ),
        (
            "multi-target-fresh-plus-quoted-existing",
            'CREATE TABLE items (id INT);\nCREATE INDEX idx_fresh ON items(id);\nDROP INDEX idx_fresh, "idx_existing";\n',
            "multiple indexes concurrently",
            False,
        ),
        (
            "multi-target-temp-plus-quoted-existing",
            'DROP INDEX pg_temp.idx_tmp, "idx_existing";\n',
            "multiple indexes concurrently",
            False,
        ),
        (
            "cross-schema-fresh-index",
            "CREATE TABLE scratch.items (id INT);\nCREATE INDEX idx_items ON scratch.items(id);\nDROP INDEX app.idx_items;\n",
            "DROP INDEX CONCURRENTLY",
            False,
        ),
        (
            "temp-table-index-dropped-in-public",
            "CREATE INDEX idx_tmp ON pg_temp.items(id);\nDROP INDEX public.idx_tmp;\n",
            "DROP INDEX CONCURRENTLY",
            False,
        ),
        (
            "dbmate-transactional",
            "-- migrate:up\nDROP INDEX IF EXISTS idx_users_email;\n",
            "alone in its own dbmate `transaction:false`",
            True,
        ),
        (
            "dbmate-transactional-multi",
            "-- migrate:up\nDROP INDEX IF EXISTS idx_a, idx_b;\n",
            "multiple indexes concurrently",
            True,
        ),
        (
            "dollar-body",
            "DO $$ BEGIN DROP INDEX IF EXISTS idx_users_email; END $$;",
            "DROP INDEX CONCURRENTLY",
            False,
        ),
    ]
    for name, source, needle, expect_dbmate in cases:
        with subtests.test(case=name):
            (finding,) = _check(source)
            assert finding.severity == "warning"
            assert needle in finding.message
            assert ("transaction:false" in finding.message) is expect_dbmate


def test_allows_safe_or_out_of_scope_drop_index(subtests: pytest.Subtests) -> None:
    cases = [
        ("concurrent", "DROP INDEX CONCURRENTLY idx_users_email;"),
        ("concurrent-if-exists", "DROP INDEX CONCURRENTLY IF EXISTS idx_users_email;"),
        ("cascade-forbidden-concurrently", "DROP INDEX IF EXISTS idx_users_email CASCADE;"),
        ("cascade-named-index-with-cascade", "DROP INDEX cascade CASCADE;"),
        ("pg-temp-schema", "DROP INDEX IF EXISTS pg_temp.idx_tmp_email;"),
        ("pg-temp-numbered", "DROP INDEX IF EXISTS pg_temp_3.idx_tmp_email;"),
        ("quoted-pg-temp-schema", 'DROP INDEX "pg_temp".idx_tmp;'),
        ("quoted-pg-temp-numbered", 'DROP INDEX "pg_temp_3".idx_tmp;'),
        (
            "same-file-fresh-table-index",
            "CREATE TABLE items (id INT);\nCREATE INDEX idx_items ON items(id);\nDROP INDEX idx_items;\n",
        ),
        (
            "same-file-fresh-table-quoted-index",
            'CREATE TABLE items (id INT);\nCREATE INDEX "Idx_Items" ON items(id);\nDROP INDEX "Idx_Items";\n',
        ),
        (
            "same-file-fresh-table-restrict-name",
            "CREATE TABLE items (id INT);\nCREATE INDEX restrict ON items(id);\nDROP INDEX IF EXISTS restrict;\n",
        ),
        (
            "same-file-fresh-table-qualified",
            "CREATE TABLE app.items (id INT);\nCREATE INDEX idx_items ON app.items(id);\nDROP INDEX app.idx_items;\n",
        ),
        ("dbmate-down-section", "-- migrate:up\nSELECT 1;\n-- migrate:down\nDROP INDEX IF EXISTS idx_users_email;\n"),
        ("commented-out", "-- DROP INDEX IF EXISTS idx_users_email;\n"),
        ("scalar-dollar-literal", "SELECT $data$DROP INDEX IF EXISTS idx_users_email;$data$;"),
        ("copy-stdin-payload", "COPY seed(body) FROM STDIN;\nDROP INDEX idx_users_email;\n\\.\n"),
        ("mysql-dialect", "CREATE TABLE `users` (`id` INT) ENGINE=InnoDB;\nDROP INDEX `idx_email` ON `users`;"),
        ("identifier-suffix", "SELECT foo_drop index FROM t;"),
    ]
    for name, source in cases:
        with subtests.test(case=name):
            assert _check(source) == []


def test_drop_index_down_sql_file_is_exempt() -> None:
    assert _check("DROP INDEX idx_users_email;\n", Path("migrations/001_email.down.sql")) == []


def test_drop_index_partial_fresh_multi_target_still_warns() -> None:
    source = "CREATE TABLE items (id INT);\nCREATE INDEX idx_fresh ON items(id);\nDROP INDEX idx_fresh, idx_existing;\n"
    (finding,) = _check(source)
    assert finding.severity == "warning"
    assert finding.line == 3
    assert "multiple indexes concurrently" in finding.message


def test_flags_forward_reindex_without_concurrently_as_warning(subtests: pytest.Subtests) -> None:
    cases = [
        ("reindex-index", "REINDEX INDEX idx_users_email;", False),
        ("reindex-table", "REINDEX TABLE public.users;", False),
        ("reindex-schema", "REINDEX SCHEMA public;", False),
        ("reindex-database", "REINDEX DATABASE app_db;", False),
        ("reindex-verbose-only", "REINDEX (VERBOSE) INDEX idx_users_email;", False),
        ("reindex-no-space-before-paren", "REINDEX(VERBOSE) INDEX idx_users_email;", False),
        ("reindex-concurrently-false", "REINDEX (CONCURRENTLY false) INDEX idx_users_email;", False),
        ("reindex-no-space-concurrently-false", "REINDEX(CONCURRENTLY false) INDEX idx_users_email;", False),
        ("reindex-concurrently-off-quoted", "REINDEX (CONCURRENTLY 'off') TABLE users;", False),
        ("reindex-concurrently-zero", "REINDEX (VERBOSE, CONCURRENTLY 0) INDEX idx_users_email;", False),
        ("reindex-tablespace", "REINDEX (TABLESPACE fast) INDEX idx_users_email;", False),
        (
            "reindex-quoted-tablespace-with-comma",
            'REINDEX (TABLESPACE "fast,CONCURRENTLY,x") INDEX idx_users_email;',
            False,
        ),
        (
            "reindex-quoted-tablespace-with-paren",
            'REINDEX (TABLESPACE "fast)space") INDEX idx_users_email;',
            False,
        ),
        (
            "reindex-cross-schema-fresh-index",
            "CREATE TABLE scratch.items (id INT);\nCREATE INDEX idx_items ON scratch.items(id);\nREINDEX INDEX app.idx_items;\n",
            False,
        ),
        ("reindex-dbmate-tx", "-- migrate:up\nREINDEX INDEX idx_users_email;\n", True),
        ("reindex-uppercase-pg-temp", 'REINDEX SCHEMA "PG_TEMP_3";', False),
    ]
    for name, source, expect_dbmate in cases:
        with subtests.test(case=name):
            (finding,) = _check(source)
            assert finding.severity == "warning"
            assert "REINDEX ... CONCURRENTLY" in finding.message
            assert ("transaction:false" in finding.message) is expect_dbmate


def test_allows_concurrent_or_exempt_reindex(subtests: pytest.Subtests) -> None:
    cases = [
        ("reindex-index-concurrently", "REINDEX INDEX CONCURRENTLY idx_users_email;"),
        ("reindex-table-concurrently", "REINDEX TABLE CONCURRENTLY users;"),
        ("reindex-schema-concurrently", "REINDEX SCHEMA CONCURRENTLY public;"),
        ("reindex-database-concurrently", "REINDEX DATABASE CONCURRENTLY app_db;"),
        ("reindex-option-concurrently", "REINDEX (CONCURRENTLY) INDEX idx_users_email;"),
        ("reindex-option-concurrently-true", "REINDEX (CONCURRENTLY true) TABLE users;"),
        ("reindex-option-no-space-quoted-true", "REINDEX (CONCURRENTLY'true') INDEX idx_users_email;"),
        ("reindex-option-verbose-concurrently", "REINDEX (VERBOSE, CONCURRENTLY 'on') INDEX idx_users_email;"),
        ("reindex-system-forbidden", "REINDEX SYSTEM postgres;"),
        ("reindex-fresh-table", "CREATE TABLE items (id INT);\nREINDEX TABLE items;\n"),
        ("reindex-fresh-quoted-table", 'CREATE TABLE "Items" (id INT);\nREINDEX TABLE "Items";\n'),
        (
            "reindex-fresh-index",
            "CREATE TABLE items (id INT);\nCREATE INDEX idx_items ON items(id);\nREINDEX INDEX idx_items;\n",
        ),
        (
            "reindex-fresh-quoted-index",
            'CREATE TABLE items (id INT);\nCREATE INDEX "Idx_Items" ON items(id);\nREINDEX INDEX "Idx_Items";\n',
        ),
        ("reindex-pg-temp-table", "REINDEX TABLE pg_temp.items;"),
        ("reindex-quoted-pg-temp-table", 'REINDEX TABLE "pg_temp".items;'),
        ("reindex-pg-temp-index", "REINDEX INDEX pg_temp_2.idx_items;"),
        ("reindex-pg-temp-schema", "REINDEX SCHEMA pg_temp_3;"),
        ("reindex-quoted-pg-temp-schema", 'REINDEX SCHEMA "pg_temp_3";'),
        ("reindex-dbmate-down", "-- migrate:up\nSELECT 1;\n-- migrate:down\nREINDEX INDEX idx_users_email;\n"),
        ("reindex-copy-stdin-payload", "COPY seed(body) FROM STDIN;\nREINDEX INDEX idx_users_email;\n\\.\n"),
        ("reindex-column-name", "SELECT reindex FROM jobs;"),
    ]
    for name, source in cases:
        with subtests.test(case=name):
            assert _check(source) == []


def test_reindex_down_sql_file_is_exempt() -> None:
    assert _check("REINDEX INDEX idx_users_email;\n", Path("migrations/001_email.down.sql")) == []


def test_reindex_unclosed_options_with_repeated_quotes_is_linear() -> None:
    source = "REINDEX (" + '"a"' * 40 + " INDEX idx_users_email;\n"
    assert _check(source) == []
