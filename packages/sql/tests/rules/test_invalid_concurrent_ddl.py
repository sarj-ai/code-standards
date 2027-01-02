from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_sql_lint.__main__ import analyze
from sarj_sql_lint.rules.invalid_concurrent_ddl import InvalidConcurrentDdl


if TYPE_CHECKING:
    from sarj_sql_lint.rule_base import Diagnostic


_PATH = Path("migrations/001_change.sql")
_CREATE = "CREATE INDEX CONCURRENTLY account_email ON account(email);"
_DROP = "DROP INDEX CONCURRENTLY IF EXISTS account_email;"
_UP = "-- migrate:up transaction:false"
_DOWN = "-- migrate:down transaction:false"


def _check(source: str) -> list[Diagnostic]:
    return InvalidConcurrentDdl().check(_PATH, source)


def test_documented_examples() -> None:
    verify_native_rule(InvalidConcurrentDdl, analyze)


@pytest.mark.parametrize("command", [_CREATE, _DROP])
@pytest.mark.parametrize(
    "begin",
    [
        "BEGIN;",
        "begin work;",
        "BEGIN TRANSACTION;",
        "START TRANSACTION;",
        "BEGIN ISOLATION LEVEL REPEATABLE READ, READ ONLY;",
        "START TRANSACTION ISOLATION LEVEL SERIALIZABLE READ WRITE NOT DEFERRABLE;",
    ],
)
def test_concurrent_index_commands_reject_proved_transactions(begin: str, command: str) -> None:
    (finding,) = _check(f"{begin}\n{command}\nCOMMIT;")
    assert "inside a transaction block" in finding.message


@pytest.mark.parametrize("command", [_CREATE, _DROP])
@pytest.mark.parametrize("end", ["COMMIT", "END WORK", "ROLLBACK", "ABORT TRANSACTION", "COMMIT AND NO CHAIN"])
def test_transaction_end_releases_the_block(end: str, command: str) -> None:
    assert _check(f"BEGIN; {end}; {command}") == []


@pytest.mark.parametrize(
    "end", ["COMMIT AND CHAIN", "END TRANSACTION AND CHAIN", "ROLLBACK AND CHAIN", "ABORT AND CHAIN"]
)
def test_chained_transactions_keep_the_block(end: str) -> None:
    assert len(_check(f"BEGIN; {end}; {_CREATE}")) == 1


def test_chain_without_a_proven_prior_transaction_does_not_invent_one() -> None:
    assert _check(f"COMMIT AND CHAIN; {_CREATE}") == []


@pytest.mark.parametrize(
    "rollback", ["ROLLBACK TO point", "ROLLBACK TO SAVEPOINT point", 'ROLLBACK WORK TO SAVEPOINT "a;b"']
)
def test_savepoint_rollback_does_not_end_the_transaction(rollback: str) -> None:
    assert len(_check(f"BEGIN; SAVEPOINT point; {rollback}; {_CREATE}")) == 1


def test_preparing_the_transaction_ends_the_block() -> None:
    assert _check(f"BEGIN; PREPARE TRANSACTION 'prepared'; {_CREATE}") == []


@pytest.mark.parametrize("command", [_CREATE, _DROP])
def test_valid_dbmate_directive_proves_a_transaction(command: str) -> None:
    assert len(_check(f"-- migrate:up\n{command}")) == 1


@pytest.mark.parametrize("command", [_CREATE, _DROP])
def test_dbmate_nontransactional_section_does_not_invent_a_transaction(command: str) -> None:
    assert _check(f"-- migrate:up transaction:false\n{command}") == []


def test_explicit_begin_inside_nontransactional_runner_is_still_a_transaction() -> None:
    assert len(_check(f"-- migrate:up transaction:false\nBEGIN; {_CREATE}")) == 1


def test_explicit_commit_ends_the_runner_transaction_proof() -> None:
    assert _check(f"-- migrate:up\nCOMMIT; {_CREATE}") == []


def test_dbmate_up_down_sections_reset_transaction_state() -> None:
    source = f"-- migrate:up transaction:false\n{_CREATE}\n-- migrate:down\n{_DROP}\n"
    (finding,) = _check(source)
    assert finding.line == 4


def test_dbmate_nontransactional_down_resets_explicit_up_transaction() -> None:
    source = f"-- migrate:up transaction:false\nBEGIN; SELECT 1;\n-- migrate:down transaction:false\n{_DROP}\n"
    assert _check(source) == []


@pytest.mark.parametrize(
    ("up", "line"),
    [
        (f"SET lock_timeout = '5s';\n{_CREATE}", 3),
        ("SET LOCAL statement_timeout TO '60s'; CREATE UNIQUE INDEX CONCURRENTLY i ON account(email);", 2),
        (f"{_CREATE}\nRESET statement_timeout;", 2),
        (f"SET SESSION \"lock_timeout\" = '5s'; COMMIT; {_CREATE}", 2),
        (f"SET lock_timeout = '5s';\n{_CREATE.rstrip(';')}", 3),
    ],
)
def test_dbmate_timeout_batches_reject_concurrent_builds(up: str, line: int) -> None:
    (finding,) = _check(f"{_UP}\n{up}\n{_DOWN}\n{_DROP}\n")
    assert finding.line == line
    assert "implicit transaction" in finding.message


def test_dbmate_rollback_reports_all_concurrent_drop_restrictions_together() -> None:
    source = f"{_UP}\n{_CREATE}\n{_DOWN}\n  DROP INDEX CONCURRENTLY a, b CASCADE;\nRESET lock_timeout"
    (finding,) = _check(source)
    assert (finding.line, finding.col) == (4, 3)
    assert all(reason in finding.message for reason in ("implicit transaction", "one index", "CASCADE"))


def test_repeated_dbmate_sections_are_separate_batches() -> None:
    source = (
        f"{_UP}\nSET lock_timeout = '5s'\n{_DOWN}\nRESET lock_timeout;\n"
        f"{_UP}\n{_CREATE}\n{_DOWN}\n{_DROP}\n"
        f"{_UP}\n{_CREATE} RESET lock_timeout;\n{_DOWN}\n{_DROP}\n"
    )
    (finding,) = _check(source)
    assert finding.line == 10
    assert "implicit transaction" in finding.message


_SECOND = "CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS account_id ON account(id);"


@pytest.mark.parametrize(
    ("section", "lines"),
    [
        (f"{_UP}\n{_CREATE}\n{_SECOND}\n{_DOWN}\n{_DROP}\n", [2, 3]),
        (f"{_UP}\n{_CREATE} /* ; */ {_SECOND.rstrip(';')}\n{_DOWN}\n{_DROP}\n", [2, 2]),
        (f"{_UP}\n{_CREATE}\n-- {_DOWN}\n{_SECOND}\n{_DROP}\n{_DOWN}\n{_DROP}\n", [2, 4, 5]),
        (f"{_UP}\n{_CREATE}\n{_DOWN}\n{_DROP}\n{_UP}\n{_SECOND}\n{_DOWN}\n{_CREATE}\n{_SECOND}\n", [8, 9]),
    ],
)
def test_dbmate_sections_with_two_concurrent_builds_are_implicit_transactions(section: str, lines: list[int]) -> None:
    findings = _check(section)
    assert [finding.line for finding in findings] == lines
    assert all("Another statement" in finding.message for finding in findings)


_OTHER_DROP = "DROP INDEX CONCURRENTLY public.account_id;"


@pytest.mark.parametrize(
    ("section", "lines"),
    [
        (f"{_UP}\n{_CREATE}\n{_DROP}\n{_DOWN}\n{_DROP}\n", [2, 3]),
        (f"{_UP}\n{_DROP}\n{_CREATE}\n{_DOWN}\n{_DROP}\n", [2, 3]),
        (f"{_UP}\n{_CREATE}\n{_DOWN}\n{_DROP}\n{_OTHER_DROP}\n", [4, 5]),
        (f"{_UP}\n{_CREATE}\n{_DOWN}\n{_DROP}\ndrop index /* ; */ concurrently\naccount_id;\n", [4, 5]),
    ],
)
def test_dbmate_sections_with_concurrent_drops_are_implicit_transactions(section: str, lines: list[int]) -> None:
    findings = _check(section)
    assert [finding.line for finding in findings] == lines
    assert all("Another statement" in finding.message for finding in findings)


def test_batched_cascade_drop_reports_all_restrictions_once() -> None:
    create, drop = _check(f"{_UP}\n{_CREATE}\nDROP INDEX CONCURRENTLY a, b CASCADE;\n{_DOWN}\n{_DROP}\n")
    assert (create.line, drop.line) == (2, 3)
    assert drop.message == (
        "`DROP INDEX CONCURRENTLY` must run alone in its dbmate `transaction:false` section. "
        "Another statement in the same section puts the SQL batch in an implicit transaction. "
        "`DROP INDEX CONCURRENTLY` accepts only one index per statement. "
        "`DROP INDEX CONCURRENTLY` does not support `CASCADE`."
    )


@pytest.mark.parametrize("companion", [f"-- {_OTHER_DROP}", f"/* {_OTHER_DROP} */"])
def test_single_concurrent_drop_keeps_its_own_section(companion: str) -> None:
    assert _check(f"{_UP}\n{_CREATE}\n{_DOWN}\n{companion}\n{_DROP}\n") == []


def test_other_statement_batches_a_concurrent_drop(subtests: pytest.Subtests) -> None:
    for companion in [
        "SELECT 1;",
        "DROP INDEX account_id;",
        "REFRESH MATERIALIZED VIEW CONCURRENTLY account_summary;",
        f"SELECT '{_OTHER_DROP}';",
        f"SELECT $body${_OTHER_DROP}$body$;",
        f"DO $$ BEGIN EXECUTE '{_OTHER_DROP}'; END $$;",
        "DROP INDEX CONCURRENTLY;",
        "DROP INDEX CONCURRENTLY account_id,;",
    ]:
        with subtests.test(companion=companion):
            (finding,) = _check(f"{_UP}\n{_CREATE}\n{_DOWN}\n{companion}\n{_DROP}\n")
            assert finding.line == 5
            assert "Another statement" in finding.message


@pytest.mark.parametrize(
    "source",
    [
        f"{_CREATE}\n{_DROP}\n{_OTHER_DROP}\n",
        f"{_UP}\n{_DROP}\n{_OTHER_DROP}",
        f"{_UP}\n{_DROP}\n{_DOWN}\n{_DOWN}\n{_DROP}\n{_OTHER_DROP}",
    ],
)
def test_drop_batch_proof_requires_complete_dbmate_boundaries(source: str) -> None:
    assert _check(source) == []


@pytest.mark.parametrize("companion", [f"-- {_SECOND}", f"/* {_SECOND} */"])
def test_single_parseable_concurrent_build_keeps_its_own_section(companion: str) -> None:
    assert _check(f"{_UP}\n{companion}\n{_CREATE}\n{_DOWN}\n{_DROP}\n") == []


@pytest.mark.parametrize(
    "companion",
    [
        "SELECT 1;",
        "SELECT 1; COMMIT;",
        f"SELECT '{_SECOND}';",
        f"DO $$ BEGIN EXECUTE '{_SECOND}'; END $$;",
        f"SELECT $body${_SECOND}$body$;",
        "CREATE INDEX CONCURRENTLY account_id ON account;",
        "CREATE INDEX account_id ON account(id);",
    ],
)
def test_other_statement_batches_a_concurrent_build(companion: str) -> None:
    (finding,) = _check(f"{_UP}\n{companion}\n{_CREATE}\n{_DOWN}\n{_DROP}\n")
    assert finding.line == 3
    assert "Another statement" in finding.message


@pytest.mark.parametrize(
    "source",
    [
        f"{_UP}\n{_CREATE.rstrip(';')}\n{_DOWN}\n{_DROP}",
        f"{_UP}\n{_CREATE}\n\n;;\n{_DOWN}\n{_DROP}\n",
        f"{_UP}\n{_CREATE}\n-- migrate:down\nSELECT 1;\nDROP INDEX account_email;\n",
        f"{_UP}\nSELECT 1;\n{_CREATE}\nSELECT $$\n{_DOWN}\n$$;",
        f"{_UP}\nCREATE PROCEDURE p() LANGUAGE SQL BEGIN ATOMIC SELECT 1; END;\n{_CREATE}\n{_DOWN}\n{_DROP}\n",
        f"{_UP}\n{_CREATE}\nCOPY account FROM STDIN;\nrow;\n\\.\n{_DOWN}\n{_DROP}\n",
    ],
)
def test_lone_concurrent_commands_and_unproved_sections_stay_clean(source: str) -> None:
    assert _check(source) == []


def test_transactional_section_keeps_the_explicit_transaction_message() -> None:
    (finding,) = _check(f"-- migrate:up\nSELECT 1;\n{_CREATE}\n{_DOWN}\n{_DROP}\n")
    assert finding.line == 3
    assert "inside a transaction block" in finding.message


@pytest.mark.parametrize(
    "source",
    [
        f"{_UP}\n{_CREATE}\n{_SECOND}",
        f"{_UP}\n{_CREATE}\n{_DOWN}\n{_DOWN}\n{_SECOND}\n{_CREATE}",
        f"{_UP}\n{_CREATE}\n/*\n{_DOWN}\n*/\n{_SECOND}",
        f"{_UP}\n{_CREATE}\n{_DOWN}\n{_SECOND}\nCOPY account FROM STDIN;\n{_CREATE}\n\\.\n",
    ],
)
def test_build_batch_proof_requires_complete_dbmate_boundaries(source: str) -> None:
    assert _check(source) == []


def test_build_batch_proof_preserves_timeout_and_explicit_transaction_messages() -> None:
    source = f"{_UP}\nSET lock_timeout = '5s';\n{_CREATE}\n{_SECOND}\n{_DOWN}\nBEGIN;\n{_CREATE}\n{_SECOND}\n"
    findings = _check(source)
    assert [finding.line for finding in findings] == [3, 4, 7, 8]
    assert [("timeout statement" in f.message, "transaction block" in f.message) for f in findings] == [
        (True, False),
        (True, False),
        (False, True),
        (False, True),
    ]


def test_real_cli_suppression_waives_one_build_of_a_batch(tmp_path: Path) -> None:
    directory = tmp_path / "migrations"
    directory.mkdir()
    path = directory / "001_index.sql"
    path.write_text(
        f"{_UP}\n{_CREATE} -- sarj-noqa: SARJ125 -- documented fixture\n{_SECOND}\n{_DOWN}\n{_DROP}\n",
        encoding="utf-8",
    )
    (finding,) = analyze([InvalidConcurrentDdl.id], [path])
    assert finding.line == 3


@pytest.mark.parametrize(
    "other_text", ["-- SET lock_timeout = '5s';", "/* SET lock_timeout = '5s'; */", ";; /* ; */ ;"]
)
def test_dbmate_timeout_lookalikes_do_not_create_batch_proof(other_text: str) -> None:
    assert _check(f"{_UP}\n{other_text}\n{_CREATE}\n{_DOWN}\n{_DROP}\n") == []


@pytest.mark.parametrize(
    "other_text",
    [
        "SELECT 'SET lock_timeout = ''5s'';';",
        'SELECT "SET statement_timeout = 5;";',
        "DO $$ BEGIN PERFORM 'RESET statement_timeout;'; END $$;",
        "SET TRANSACTION READ ONLY;",
    ],
)
def test_dbmate_timeout_lookalike_statements_batch_without_timeout_message(other_text: str) -> None:
    (finding,) = _check(f"{_UP}\n{other_text}\n{_CREATE}\n{_DOWN}\n{_DROP}\n")
    assert finding.line == 3
    assert "Another statement" in finding.message
    assert "timeout statement" not in finding.message


def test_timeout_batch_proof_requires_complete_dbmate_boundaries_and_concurrent_indexes(
    subtests: pytest.Subtests,
) -> None:
    for source in [
        f"{_UP}\nSET lock_timeout = '5s'; {_CREATE}",
        f"{_UP}\nSET lock_timeout = '5s'; {_CREATE}\n{_DOWN}\n{_DOWN}",
        f"{_UP}\nSET lock_timeout = '5s'; {_CREATE}\n/*\n{_DOWN}\n*/",
        f"{_UP}\nSET lock_timeout = '5s'; {_CREATE}\nSELECT $$\n{_DOWN}\n$$;",
        f"{_UP}\nSET lock_timeout = '5s'; {_CREATE}\nSELECT '\n{_DOWN}\n';",
        f"{_UP}\nSET lock_timeout = '5s'; {_CREATE}\n--\nmigrate:down",
        f"-- +goose Up\nSET lock_timeout = '5s'; {_CREATE}",
        "-- migrate:up\nSET LOCAL lock_timeout = '5s'; CREATE INDEX i ON account(email);\n-- migrate:down\n",
    ]:
        with subtests.test(source=source):
            assert _check(source) == []


def test_dbmate_timeout_batches_preserve_findings_before_copy_input() -> None:
    source = (
        f"{_UP}\nSET lock_timeout = '5s'; {_CREATE}\n{_DOWN}\n"
        "COPY account FROM STDIN;\nRESET lock_timeout;\nDROP INDEX CONCURRENTLY i;\n\\.\n"
    )
    (finding,) = _check(source)
    assert finding.line == 2
    assert "implicit transaction" in finding.message


def test_data_comments_and_unknown_runner_contexts_do_not_prove_transactions(subtests: pytest.Subtests) -> None:
    for source in [
        f"-- prose mentions -- migrate:up\n{_CREATE}",
        f"SELECT '-- migrate:up';\n{_CREATE}",
        f"/* -- migrate:up */\n{_CREATE}",
        f"-- +goose Up\n{_CREATE}",
        f"SELECT 'BEGIN;'; {_CREATE}",
        f'SELECT "BEGIN;"; {_CREATE}',
        f"-- BEGIN;\n{_CREATE}",
        f"/* BEGIN; */ {_CREATE}",
        f"SELECT $data$BEGIN; COMMIT AND CHAIN;$data$; {_CREATE}",
        f"DO $$ BEGIN PERFORM 1; END $$; {_CREATE}",
    ]:
        with subtests.test(source=source):
            assert _check(source) == []


@pytest.mark.parametrize(
    ("targets", "expected"),
    [
        ("first_idx, second_idx", 1),
        ('"first,idx"', 0),
        ('"first;idx"', 0),
        ('"a""b,c"', 0),
        ('public."a,b", private."x;y"', 1),
        ("public.नाम, other.नाम", 1),
        ('"CASCADE"', 0),
    ],
)
def test_concurrent_drop_counts_real_targets(targets: str, expected: int) -> None:
    assert len(_check(f"DROP INDEX CONCURRENTLY IF EXISTS {targets};")) == expected


@pytest.mark.parametrize("option", ["CASCADE", "cascade", "/* local note */ CASCADE"])
def test_concurrent_drop_forbids_cascade(option: str) -> None:
    (finding,) = _check(f"DROP INDEX CONCURRENTLY account_email {option};")
    assert "does not support `CASCADE`" in finding.message


def test_multiple_restrictions_share_one_command_diagnostic() -> None:
    (finding,) = _check("BEGIN; DROP INDEX CONCURRENTLY first_idx, second_idx CASCADE;")
    assert "transaction block" in finding.message
    assert "one index" in finding.message
    assert "CASCADE" in finding.message


def test_compatible_or_unproved_command_forms_remain_valid(subtests: pytest.Subtests) -> None:
    for source in [
        "BEGIN; CREATE INDEX account_email ON account(email); COMMIT;",
        "BEGIN; DROP INDEX first_idx, second_idx CASCADE; COMMIT;",
        "DROP INDEX CONCURRENTLY account_email RESTRICT;",
        "REFRESH MATERIALIZED VIEW summary WITH NO DATA;",
        "REFRESH MATERIALIZED VIEW CONCURRENTLY summary WITH DATA;",
        "REFRESH MATERIALIZED VIEW CONCURRENTLY summary;",
        'REFRESH MATERIALIZED VIEW CONCURRENTLY "WITH NO DATA";',
        'DROP INDEX CONCURRENTLY "CASCADE";',
        "BEGIN ATOMIC; CREATE INDEX CONCURRENTLY account_email ON account(email);",
    ]:
        with subtests.test(source=source):
            assert _check(source) == []


def test_concurrent_refresh_cannot_request_no_data(subtests: pytest.Subtests) -> None:
    for relation in ["summary", "public.summary", '"WITH NO DATA"', '"a;b"', "public.नाम"]:
        with subtests.test(relation=relation):
            (finding,) = _check(f"REFRESH MATERIALIZED VIEW CONCURRENTLY {relation} WITH NO DATA;")
            assert "cannot be combined" in finding.message


def test_incomplete_or_unsupported_commands_abstain(subtests: pytest.Subtests) -> None:
    for source in [
        "DROP INDEX CONCURRENTLY;",
        "DROP INDEX CONCURRENTLY first_idx,;",
        "DROP INDEX CONCURRENTLY first_idx extra CASCADE;",
        "DROP INDEX CONCURRENTLY first_idx 'CASCADE';",
        "REFRESH MATERIALIZED VIEW CONCURRENTLY WITH NO DATA;",
        "REFRESH MATERIALIZED VIEW CONCURRENTLY summary WITH NO DATA unexpected;",
        "BEGIN; CREATE INDEX CONCURRENTLY;",
        "BEGIN; CREATE INDEX CONCURRENTLY i ON;",
    ]:
        with subtests.test(source=source):
            assert _check(source) == []


@pytest.mark.parametrize("line_ending", ["\n", "\r\n", "\r"])
def test_locations_preserve_physical_lines_and_same_line_offsets(line_ending: str) -> None:
    source = f"BEGIN;{line_ending}  SELECT 1; {_CREATE}{line_ending}"
    (finding,) = _check(source)
    assert (finding.line, finding.col) == (2, 13)


@pytest.mark.parametrize(
    "path",
    [
        "tests/migrations/001.sql",
        "fixtures/migrations/001.sql",
        "migrations/schema.sql",
        "migrations/structure.sql",
        "queries/index.sql",
        "mysql/migrations/001.sql",
        "sqlite/migrations/001.sql",
    ],
)
def test_nonproduction_dumps_and_nonmigration_sources_are_excluded(path: str) -> None:
    assert InvalidConcurrentDdl().check(Path(path), f"BEGIN; {_CREATE}") == []


def test_declared_other_dialect_is_excluded() -> None:
    assert _check(f"-- dialect: sqlite\nBEGIN; {_CREATE}") == []


def test_generated_migration_is_excluded() -> None:
    assert _check(f"BEGIN;\n--> statement-breakpoint\n{_CREATE}") == []


def test_real_cli_suppression_only_waives_its_command(tmp_path: Path) -> None:
    directory = tmp_path / "migrations"
    directory.mkdir()
    path = directory / "001_index.sql"
    path.write_text(f"BEGIN;\n{_CREATE} -- sarj-noqa: SARJ125 -- documented fixture\n{_DROP}\n", encoding="utf-8")
    (finding,) = analyze([InvalidConcurrentDdl.id], [path])
    assert finding.line == 3
    assert finding.code == "SARJ125"


def test_sql_standard_routine_bodies_do_not_create_top_level_transaction_proof() -> None:
    source = (
        "BEGIN; CREATE PROCEDURE example() LANGUAGE SQL BEGIN ATOMIC "
        "SELECT 1; CREATE INDEX CONCURRENTLY i ON account(email); END; COMMIT;"
    )
    assert _check(source) == []


def test_many_dollar_literals_keep_linear_masking_and_original_ddl_location() -> None:
    values = "SELECT $value$; CONCURRENTLY /* data */$value$;\n" * 3000
    source = values + "BEGIN;\nDROP INDEX CONCURRENTLY a, b CASCADE;"
    [finding] = _check(source)
    assert finding.line == 3002
    assert "transaction block" in finding.message


@pytest.mark.parametrize(
    "command",
    [
        "CREATE INDEX CONCURRENTLY i ON account;",
        "CREATE INDEX CONCURRENTLY ON account;",
        "CREATE INDEX CONCURRENTLY i ON account();",
        "CREATE INDEX CONCURRENTLY i ON account( );",
        "CREATE INDEX CONCURRENTLY i ON account INCLUDE (email);",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ON account(email);",
    ],
)
def test_incomplete_index_definitions_abstain(command: str) -> None:
    assert _check(f"BEGIN; {command}") == []


def test_complete_index_definitions_keep_transaction_findings(subtests: pytest.Subtests) -> None:
    for command in [
        "CREATE INDEX CONCURRENTLY ON account(email);",
        "CREATE INDEX CONCURRENTLY i ON account ((lower(email)));",
        "CREATE INDEX CONCURRENTLY i ON account(email) WHERE email IS NOT NULL;",
        "CREATE INDEX CONCURRENTLY i ON account(email) INCLUDE (id);",
        "CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS i ON account(email);",
        "CREATE INDEX CONCURRENTLY i ON account(email) WITH (fillfactor = 70);",
    ]:
        with subtests.test(command=command):
            (finding,) = _check(f"BEGIN; {command}")
            assert "inside a transaction block" in finding.message
            assert _check(command) == []


@pytest.mark.parametrize(
    "copy",
    [
        "COPY seed(text) FROM STDIN;",
        'COPY public."seed;data" (text) FROM stdin;',
        "COPY seed FROM STDIN WITH (FORMAT csv);",
    ],
)
def test_copy_input_is_not_executable_ddl(copy: str) -> None:
    source = f"{copy}\nrow;\nDROP INDEX CONCURRENTLY a, b CASCADE;\n\\.\n"
    assert _check(source) == []


def test_copy_input_cannot_create_transaction_proof_for_later_commands() -> None:
    source = f"COPY seed(text) FROM STDIN;\nrow;\nBEGIN;\n\\.\nSELECT 1;\n{_CREATE}"
    assert _check(source) == []


def test_copy_native_boundary_preserves_earlier_findings() -> None:
    source = "DROP INDEX CONCURRENTLY a, b;\nCOPY seed FROM STDIN;\nrow;\nDROP INDEX CONCURRENTLY x, y;\n\\.\n"
    (finding,) = _check(source)
    assert (finding.line, finding.col) == (1, 1)
    assert "one index" in finding.message


def test_copy_near_misses_do_not_end_analysis(subtests: pytest.Subtests) -> None:
    for command in [
        "COPY seed TO STDOUT;",
        "COPY seed FROM 'STDIN';",
        "COPY seed FROM PROGRAM 'STDIN';",
        "SELECT 'COPY seed FROM STDIN';",
        "DO $$ BEGIN PERFORM 'COPY seed FROM STDIN'; END $$;",
    ]:
        with subtests.test(command=command):
            (finding,) = _check(f"{command}\nBEGIN; {_CREATE}")
            assert finding.line == 2
            assert "inside a transaction block" in finding.message


def test_concurrent_reindex_rejects_transactions(subtests: pytest.Subtests) -> None:
    for command in [
        "REINDEX INDEX CONCURRENTLY account_email;",
        "REINDEX INDEX CONCURRENTLY public.account_email;",
        "REINDEX INDEX CONCURRENTLY app_db.public.account_email;",
        "REINDEX TABLE CONCURRENTLY account;",
        "REINDEX SCHEMA CONCURRENTLY public;",
        "REINDEX DATABASE CONCURRENTLY app_db;",
        "REINDEX DATABASE CONCURRENTLY;",
        "REINDEX (CONCURRENTLY) INDEX account_email;",
        "REINDEX (CONCURRENTLY true) TABLE account;",
        "REINDEX (CONCURRENTLY on) INDEX account_email;",
        "REINDEX (CONCURRENTLY 1) INDEX account_email;",
        "REINDEX (CONCURRENTLY 'true') INDEX account_email;",
        "REINDEX (CONCURRENTLY'on') INDEX account_email;",
        'REINDEX (CONCURRENTLY "true") INDEX account_email;',
        "REINDEX (VERBOSE, CONCURRENTLY, TABLESPACE pg_default) INDEX account_email;",
        "REINDEX (TABLESPACE 'pg_default', CONCURRENTLY) INDEX account_email;",
        "REINDEX (TABLESPACE'pg_default', CONCURRENTLY) TABLE account;",
        'REINDEX (TABLESPACE "ts(1),2", CONCURRENTLY) TABLE account;',
        "REINDEX (CONCURRENTLY false, CONCURRENTLY true) INDEX account_email;",
        "REINDEX (CONCURRENTLY false) INDEX CONCURRENTLY account_email;",
        "REINDEX (CONCURRENTLY) DATABASE;",
        'REINDEX (CONCURRENTLY) INDEX "concurrently";',
        "REINDEX /* note */ (CONCURRENTLY /* note */ true) INDEX account_email;",
    ]:
        with subtests.test(command=command):
            (finding,) = _check(f"BEGIN;\n{command}\nCOMMIT;")
            assert finding.line == 2
            assert "`REINDEX ... CONCURRENTLY` cannot execute inside a transaction block." in finding.message
            assert _check(f"{_UP}\n-- note\n;;\n{command}\n{_DOWN}\nSELECT 1;") == []


def test_concurrent_reindex_rejects_dbmate_batches(subtests: pytest.Subtests) -> None:
    cases = [
        (
            f"{_UP}\nSET lock_timeout = '5s';\nREINDEX INDEX CONCURRENTLY account_email;\n{_DOWN}\nSELECT 1;\n",
            [3],
            ("timeout statement",),
        ),
        (
            f"{_UP}\nREINDEX INDEX CONCURRENTLY account_email;\nREINDEX TABLE CONCURRENTLY account;\n{_DOWN}\nSELECT 1;\n",
            [2, 3],
            ("Another statement",),
        ),
        (
            f"{_UP}\n{_CREATE}\nREINDEX INDEX CONCURRENTLY account_email;\n{_DOWN}\n{_DROP}\n",
            [2, 3],
            ("Another statement",),
        ),
        (
            f"{_UP}\nSELECT 1;\nREINDEX (CONCURRENTLY) TABLE account;\n{_DOWN}\nSELECT 1;\n",
            [3],
            ("Another statement",),
        ),
        (
            f"{_UP}\nSELECT 1;\nREINDEX SYSTEM CONCURRENTLY app_db;\n{_DOWN}\nSELECT 1;\n",
            [3],
            ("Another statement", "not supported on system catalogs"),
        ),
        (
            f"{_UP}\nSET lock_timeout = '5s';\nREINDEX SYSTEM CONCURRENTLY app_db;\n{_DOWN}\nSELECT 1;\n",
            [3],
            ("timeout statement", "not supported on system catalogs"),
        ),
    ]
    for source, lines, snippets in cases:
        with subtests.test(source=source):
            findings = _check(source)
            assert [finding.line for finding in findings] == lines
            assert all(all(snippet in finding.message for snippet in snippets) for finding in findings)


def test_concurrent_system_reindex_is_always_rejected(subtests: pytest.Subtests) -> None:
    for command in [
        "REINDEX SYSTEM CONCURRENTLY app_db;",
        "REINDEX SYSTEM CONCURRENTLY;",
        "REINDEX (CONCURRENTLY) SYSTEM app_db;",
        "REINDEX (CONCURRENTLY) SYSTEM;",
        "REINDEX (TABLESPACE pg_default, CONCURRENTLY true) SYSTEM app_db;",
        "REINDEX (TABLESPACE 'pg_default', CONCURRENTLY) SYSTEM app_db;",
        "REINDEX (CONCURRENTLY false) SYSTEM CONCURRENTLY app_db;",
    ]:
        with subtests.test(command=command):
            (finding,) = _check(command)
            assert finding.message == "`REINDEX SYSTEM CONCURRENTLY` is not supported on system catalogs."
            (tx_finding,) = _check(f"BEGIN;\n{command}\nCOMMIT;")
            assert "cannot execute inside a transaction block" in tx_finding.message
            assert "not supported on system catalogs" in tx_finding.message


def test_nonconcurrent_or_incomplete_reindex_forms_abstain(subtests: pytest.Subtests) -> None:
    for source in [
        "BEGIN; REINDEX INDEX account_email; COMMIT;",
        "BEGIN; REINDEX (CONCURRENTLY false) INDEX account_email; COMMIT;",
        "BEGIN; REINDEX (CONCURRENTLY off) TABLE account; COMMIT;",
        "BEGIN; REINDEX (CONCURRENTLY 0) INDEX account_email; COMMIT;",
        "BEGIN; REINDEX (CONCURRENTLY 'false') INDEX account_email; COMMIT;",
        "BEGIN; REINDEX (CONCURRENTLY 'off') INDEX account_email; COMMIT;",
        'BEGIN; REINDEX (CONCURRENTLY "false") INDEX account_email; COMMIT;',
        "BEGIN; REINDEX (CONCURRENTLY $$false$$) INDEX account_email; COMMIT;",
        "BEGIN; REINDEX (CONCURRENTLY $$bogus$$) INDEX account_email; COMMIT;",
        "REINDEX (CONCURRENTLY $$false$$) SYSTEM app_db;",
        "BEGIN; REINDEX (CONCURRENTLY true, CONCURRENTLY false) INDEX account_email; COMMIT;",
        "REINDEX (CONCURRENTLY false) SYSTEM app_db;",
        "REINDEX SYSTEM app_db;",
        "BEGIN; REINDEX (CONCURRENTLY 'yes') INDEX account_email; COMMIT;",
        "BEGIN; REINDEX (CONCURRENTLY '1') INDEX account_email; COMMIT;",
        "BEGIN; REINDEX (CONCURRENTLY = true) INDEX account_email; COMMIT;",
        "BEGIN; REINDEX () INDEX CONCURRENTLY account_email; COMMIT;",
        "BEGIN; REINDEX (CONCURRENTLY, ) INDEX account_email; COMMIT;",
        "BEGIN; REINDEX (BOGUS, CONCURRENTLY) INDEX account_email; COMMIT;",
        "BEGIN; REINDEX (FOO bar baz, CONCURRENTLY) INDEX account_email; COMMIT;",
        "BEGIN; REINDEX (TABLESPACE) INDEX CONCURRENTLY account_email; COMMIT;",
        "BEGIN; REINDEX (VERBOSE maybe, CONCURRENTLY) INDEX account_email; COMMIT;",
        "BEGIN; REINDEX ((CONCURRENTLY)) INDEX account_email; COMMIT;",
        "BEGIN; REINDEX (CONCURRENTLY INDEX account_email; COMMIT;",
        "BEGIN; REINDEX INDEX CONCURRENTLY; COMMIT;",
        "BEGIN; REINDEX (CONCURRENTLY) INDEX; COMMIT;",
        "BEGIN; REINDEX (CONCURRENTLY) TABLE; COMMIT;",
        "BEGIN; REINDEX (CONCURRENTLY) SCHEMA; COMMIT;",
        "BEGIN; REINDEX (CONCURRENTLY) INDEX CONCURRENTLY; COMMIT;",
        "BEGIN; REINDEX TABLE CONCURRENTLY; COMMIT;",
        "BEGIN; REINDEX SCHEMA CONCURRENTLY; COMMIT;",
        "BEGIN; REINDEX SCHEMA CONCURRENTLY public.extra; COMMIT;",
        "BEGIN; REINDEX INDEX CONCURRENTLY a.b.c.d; COMMIT;",
        "BEGIN; REINDEX INDEX CONCURRENTLY account_email extra; COMMIT;",
        "BEGIN; REINDEX DATABASE CONCURRENTLY app_db extra; COMMIT;",
        "BEGIN; REINDEX DATABASE CONCURRENTLY CONCURRENTLY; COMMIT;",
        'BEGIN; REINDEX DATABASE "concurrently"; COMMIT;',
        f"{_UP}\nREINDEX INDEX CONCURRENTLY a;\nREINDEX INDEX CONCURRENTLY b;\n",
        f"{_UP}\nREINDEX (CONCURRENTLY false) INDEX account_email;\nSELECT 1;\n{_DOWN}\nSELECT 1;\n",
    ]:
        with subtests.test(source=source):
            assert _check(source) == []


def test_nonconcurrent_reindex_beside_concurrent_create_reports_only_create() -> None:
    source = f"{_UP}\nREINDEX (CONCURRENTLY false) INDEX account_email;\n{_CREATE}\n{_DOWN}\n{_DROP}\n"
    findings = _check(source)
    assert [finding.line for finding in findings] == [3]
