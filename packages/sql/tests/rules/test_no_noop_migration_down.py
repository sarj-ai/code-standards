from pathlib import Path

import pytest

from sarj_sql_lint.rules.no_noop_migration_down import NoNoopMigrationDown


MIGRATION = Path("migrations/001.sql")
UP = "-- migrate:up\nCREATE TABLE IF NOT EXISTS work (id UUID PRIMARY KEY);\n"


@pytest.mark.parametrize(
    "body",
    [
        "",
        "-- Retain this table when rolling back.\n",
        "/* intentionally empty */",
        "SELECT 1;",
        "SELECT NULL, false, 'rollback', -1 AS result;",
        "SET LOCAL lock_timeout = '5s'; SET LOCAL statement_timeout = '60s';",
        "BEGIN; SELECT 1; COMMIT;",
        "DO $$ BEGIN NULL; END $$;",
        "DO $rollback$ BEGIN /* noop */ NULL; NULL; END $rollback$;",
        "DO LANGUAGE plpgsql $$ BEGIN NULL; END $$;",
        "DO $$ BEGIN NULL; END $$ LANGUAGE plpgsql;",
        "RESET ALL; SELECT 1;",
        'SELECT 1 AS "drop; table";',
    ],
)
def test_reports_proven_noop_down_sections(body: str) -> None:
    [finding] = NoNoopMigrationDown().check(MIGRATION, f"{UP}-- migrate:down\n{body}")
    assert finding.code == "SARJ127"
    assert finding.line == 3


@pytest.mark.parametrize(
    "body",
    [
        "DROP TABLE IF EXISTS work;",
        "DELETE FROM work WHERE id IS NOT NULL;",
        "UPDATE work SET id = NULL;",
        "SELECT rollback_work();",
        "SELECT pg_catalog.set_config('search_path', 'public', false);",
        "SELECT 1 FROM work;",
        "WITH deleted AS (DELETE FROM work RETURNING *) SELECT 1;",
        "DO $$ BEGIN RAISE EXCEPTION 'irreversible migration'; END $$;",
        "DO $$ BEGIN EXECUTE 'DROP TABLE work'; END $$;",
        "SELECT 1 / 0;",
        "SELECT invalid syntax !;",
        "SELECT 'unterminated;",
        "SELECT 1; DROP TABLE work;",
    ],
)
def test_preserves_substantive_or_unproven_down_sections(body: str) -> None:
    assert NoNoopMigrationDown().check(MIGRATION, f"{UP}-- migrate:down\n{body}") == []


@pytest.mark.parametrize("runner", ["+goose ", "+migrate "])
def test_supports_goose_and_sql_migrate_sections(runner: str) -> None:
    source = f"-- {runner}Up\nCREATE TABLE work (id UUID);\n-- {runner}Down\nSELECT 1;"
    assert len(NoNoopMigrationDown().check(MIGRATION, source)) == 1


def test_rollback_file_is_checked_without_a_section_marker() -> None:
    findings = NoNoopMigrationDown().check(Path("migrations/001.down.sql"), "SELECT 1;")
    assert len(findings) == 1


@pytest.mark.parametrize(
    "source",
    [
        "SELECT '-- migrate:down';",
        "SELECT $$\n-- migrate:down\nSELECT 1;\n$$;",
        "/*\n-- migrate:down\nSELECT 1;\n*/",
        "DO $$ BEGIN\n-- migrate:down\nNULL; END $$;",
        "SELECT 1; -- migrate:down\nSELECT 1;",
        "-- migrate:up\nSELECT 1;",
    ],
)
def test_data_comments_and_procedural_bodies_cannot_create_down_sections(source: str) -> None:
    assert NoNoopMigrationDown().check(MIGRATION, source) == []


def test_each_down_section_is_evaluated_independently() -> None:
    source = UP + "-- migrate:down\nSELECT 1;\n-- migrate:up\nSELECT 2;\n-- migrate:down\nDROP TABLE work;"
    findings = NoNoopMigrationDown().check(MIGRATION, source)
    assert [finding.line for finding in findings] == [3]


def test_noop_literal_with_semicolon_does_not_split_statements() -> None:
    assert len(NoNoopMigrationDown().check(MIGRATION, UP + "-- migrate:down\nSELECT ';';")) == 1


def test_schema_dump_is_excluded() -> None:
    assert NoNoopMigrationDown().check(Path("schema.sql"), "-- migrate:down\nSELECT 1;") == []


@pytest.fixture
def rule() -> NoNoopMigrationDown:
    return NoNoopMigrationDown()


@pytest.mark.parametrize(
    "up", ["", "SELECT 1;\n", "-- Version marker only.\nSELECT\n  1;\n", "SET LOCAL lock_timeout = '1s';\n"]
)
def test_noop_down_after_noop_up_has_nothing_to_reverse(up: str, rule: NoNoopMigrationDown) -> None:
    assert rule.check(MIGRATION, f"-- migrate:up\n{up}-- migrate:down\nSELECT 1;") == []


def test_noop_down_is_judged_against_its_own_up_section(rule: NoNoopMigrationDown) -> None:
    source = UP + "-- migrate:down\nSELECT 1;\n-- migrate:up\nSELECT 2;\n-- migrate:down\nSELECT 1;"
    findings = rule.check(MIGRATION, source)
    assert [finding.line for finding in findings] == [3]


def test_noop_down_without_a_preceding_up_section_is_reported(rule: NoNoopMigrationDown) -> None:
    assert len(rule.check(MIGRATION, "-- migrate:down\nSELECT 1;\n-- migrate:up\nSELECT 1;")) == 1


@pytest.mark.parametrize(
    "body",
    [
        "DO $rollback$ BEGIN /* outer /* inner */ */ NULL; END; $rollback$;",
        "DO $$BEGIN NULL; END$$; SELECT 1;",
        "DO $$BEGIN NULL; END$$; -- trailing comment",
        "DO $$BEGIN NULL; END; -- final body comment $$;",
        "DO $$BEGIN NULL; END$$LANGUAGE plpgsql;",
        "DO $a\u0301$ BEGIN NULL; END $a\u0301$;",
    ],
)
def test_checks_complete_dollar_quoted_do_blocks(body: str, rule: NoNoopMigrationDown) -> None:
    [finding] = rule.check(MIGRATION, f"{UP}-- migrate:down\n{body}")
    assert finding.line == 3


@pytest.mark.parametrize(
    "body",
    [
        "DO BEGIN NULL; END;",
        "DO LANGUAGE plpgsql $$ BEGIN NULL; END $$ LANGUAGE plpgsql;",
        "DO $rollback$ BEGIN NULL; END $ROLLBACK$;",
        "DO $$ BEGIN NULL; END /* unclosed $$;",
        "DO $$BEGINEND$$;",
        "DO\u00a0$$BEGIN NULL; END;$$;",
        "DO $$BEGIN\u00a0NULL; END;$$;",
        "DO $$BEGIN NULL; END;$$\u00a0;",
        "DO $$BEGIN NULL; END;$$LANGUAGE plpg\u017fql;",
        "DO $$BEGIN NULL; END;$$; SELECT 1,;",
        "DO $$BEGIN NULL; END;$$; /* unclosed",
    ],
)
def test_leaves_invalid_do_blocks_unreported(body: str, rule: NoNoopMigrationDown) -> None:
    assert rule.check(MIGRATION, f"{UP}-- migrate:down\n{body}") == []


def test_first_exact_dollar_tag_ends_the_body_even_inside_a_body_comment(rule: NoNoopMigrationDown) -> None:
    source = UP + "-- migrate:down\nDO $$BEGIN NULL; END -- $$; DROP TABLE work; /*\n$$ -- */\n"
    assert rule.check(MIGRATION, source) == []


@pytest.mark.parametrize("body", ["DO $$BEGIN NULL; END;$$; /*/* */", "DO $$BEGIN NULL; END; /*/* */$$"])
def test_requires_closed_nested_block_comments(body: str, rule: NoNoopMigrationDown) -> None:
    assert rule.check(MIGRATION, f"{UP}-- migrate:down\n{body}") == []


def test_long_comment_between_body_and_terminator_keeps_noop_mixed_section(rule: NoNoopMigrationDown) -> None:
    comment = "explanation " * 100
    source = f"{UP}-- migrate:down\nDO $$BEGIN NULL; END$$ /* {comment} */; SELECT 1;\n"
    assert len(rule.check(MIGRATION, source)) == 1


@pytest.mark.parametrize(
    "body",
    [
        "DO $$ BEGIN NULL; END; $$; SELECT 1;",
        "SET LOCAL lock_timeout = '5s'; DO $$ BEGIN NULL; END; $$;",
        "SET LOCAL lock_timeout = '5s'; DO $$ BEGIN NULL; END; $$",
        "DO $$ BEGIN NULL; END; $$ LANGUAGE plpgsql; SELECT 1;",
        "DO $$ BEGIN RETURN; END; $$;",
        "DO $$ BEGIN NULL; RETURN; END; $$; SELECT 1;",
    ],
)
def test_reports_mixed_do_semicolons_and_return_blocks(body: str, rule: NoNoopMigrationDown) -> None:
    [finding] = rule.check(MIGRATION, f"{UP}-- migrate:down\n{body}")
    assert finding.code == "SARJ127"
    assert finding.line == 3


@pytest.mark.parametrize(
    "body",
    [
        "DO $$ BEGIN NULL; END; $$; DROP TABLE work;",
        "DO $$ BEGIN RETURN 1; END; $$;",
        "SELECT 1,;",
        "DO $$ BEGIN NULL; END; $$; /* unclosed",
    ],
)
def test_preserves_substantive_or_invalid_mixed_do_blocks(body: str, rule: NoNoopMigrationDown) -> None:
    assert rule.check(MIGRATION, f"{UP}-- migrate:down\n{body}") == []
