from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_sql_lint.rules.no_create_trigger import NoCreateTrigger


if TYPE_CHECKING:
    from sarj_sql_lint.rule_base import Diagnostic, RuleExample


def _check(source: str, path: str = "supabase/migrations/001.sql") -> list[Diagnostic]:
    return NoCreateTrigger().check(Path(path), source)


_PUBLIC_EXAMPLES = NoCreateTrigger.public_examples()


@pytest.mark.parametrize("example", tuple(_PUBLIC_EXAMPLES.values()), ids=tuple(_PUBLIC_EXAMPLES))
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:
    assert len(NoCreateTrigger().check(Path(example.focus_path), example.focus_source)) == example.expected_count


@pytest.mark.parametrize(
    "source",
    [
        "CREATE TRIGGER update_timestamp BEFORE UPDATE ON calls EXECUTE FUNCTION set_timestamp();",
        "create or replace trigger audit_call after insert on calls execute function audit_call();",
        "CREATE CONSTRAINT TRIGGER tenant_guard AFTER INSERT ON child DEFERRABLE EXECUTE FUNCTION check_tenant();",
        "CREATE EVENT TRIGGER ddl_audit ON ddl_command_start EXECUTE FUNCTION audit_ddl();",
    ],
)
def test_reports_postgres_trigger_creation(source: str) -> None:
    findings = _check(source)
    assert len(findings) == 1
    assert findings[0].code == "SARJ114"


@pytest.mark.parametrize(
    "source",
    [
        "ALTER TABLE calls ENABLE TRIGGER audit_call;",
        "ALTER TABLE calls ENABLE ALWAYS TRIGGER audit_call;",
        "ALTER TABLE calls ENABLE REPLICA TRIGGER audit_call;",
        "ALTER EVENT TRIGGER ddl_audit ENABLE ALWAYS;",
    ],
)
def test_reports_trigger_reenablement(source: str) -> None:
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        "ALTER TRIGGER audit_call ON calls RENAME TO next_audit;",
        "ALTER TRIGGER audit_call ON calls DEPENDS ON EXTENSION audit_extension;",
        "ALTER TRIGGER audit_call ON calls NO DEPENDS ON EXTENSION audit_extension;",
        "ALTER EVENT TRIGGER ddl_audit OWNER TO app;",
        'ALTER EVENT TRIGGER "ddl_audit" RENAME TO next_audit;',
    ],
)
def test_reports_trigger_definition_changes(source: str) -> None:
    [finding] = _check(source)
    assert finding.code == "SARJ114"


def test_ignores_non_executable_trigger_creation(subtests: pytest.Subtests) -> None:
    for source in [
        "-- CREATE TRIGGER is intentionally forbidden",
        "INSERT INTO docs(body) VALUES ('CREATE TRIGGER example');",
        "DROP TRIGGER IF EXISTS update_timestamp ON calls;",
        "ALTER TABLE calls DISABLE TRIGGER audit_call;",
        "ALTER EVENT TRIGGER ddl_audit DISABLE;",
        "DROP EVENT TRIGGER IF EXISTS ddl_audit;",
        "CREATE TABLE trigger_audit (id uuid PRIMARY KEY);",
        "SELECT $$CREATE TRIGGER example$$;",
        "SELECT $doc$; CREATE TRIGGER example$doc$;",
        "INSERT INTO docs VALUES ($doc$CREATE TRIGGER example$doc$);",
        "COMMENT ON TABLE docs IS $$ALTER TABLE batch ENABLE TRIGGER example$$;",
        "DO $$ BEGIN RAISE NOTICE $doc$CREATE TRIGGER example$doc$; END $$;",
        "CREATE FUNCTION docs() RETURNS text AS $body$ SELECT $doc$CREATE TRIGGER example$doc$; $body$ LANGUAGE SQL;",
        "-- ALTER TRIGGER audit_call ON calls RENAME TO next_audit;",
        "SELECT 'ALTER EVENT TRIGGER ddl_audit OWNER TO app;';",
        "SELECT $$ALTER EVENT TRIGGER ddl_audit RENAME TO next_audit;$$;",
    ]:
        with subtests.test(source=source):
            assert _check(source) == []


def test_skips_non_postgres_dialects() -> None:
    assert _check("-- dialect: mysql\nCREATE TRIGGER audit BEFORE INSERT ON calls FOR EACH ROW SET @x = 1;") == []


def test_reports_each_trigger_statement() -> None:
    source = """
CREATE TRIGGER first AFTER INSERT ON calls EXECUTE FUNCTION first_fn();
CREATE TRIGGER second AFTER UPDATE ON calls EXECUTE FUNCTION second_fn();
"""
    assert [finding.line for finding in _check(source)] == [2, 3]


def test_reports_mixed_case_trigger_after_comment_masking() -> None:
    source = (
        "DO $$ BEGIN\n"
        "    cReAtE /* migration note */ Or RePlAcE\n"
        "        TrIgGeR audit AFTER INSERT ON batch EXECUTE FUNCTION audit();\n"
        "END $$;\n"
    )
    [finding] = _check(source)
    assert (finding.code, finding.line, finding.col) == ("SARJ114", 2, 5)


@pytest.mark.parametrize(
    "source",
    [
        "DO $$ BEGIN CREATE TRIGGER audit AFTER INSERT ON batch EXECUTE FUNCTION audit(); END $$;",
        "DO LANGUAGE plpgsql $body$ BEGIN ALTER TABLE batch ENABLE TRIGGER audit; END $body$;",
        "DO LANGUAGE 'plpgsql' $body$ BEGIN ALTER TABLE batch ENABLE TRIGGER audit; END $body$;",
        'DO /* code */ LANGUAGE "plpgsql" $body$ BEGIN CREATE TRIGGER audit AFTER INSERT ON batch EXECUTE FUNCTION audit(); END $body$;',
        "SELECT $doc$CREATE TRIGGER example$doc$; CREATE TRIGGER audit AFTER INSERT ON batch EXECUTE FUNCTION audit();",
        "DO $$ BEGIN ALTER TRIGGER audit ON batch RENAME TO next_audit; END $$;",
        "DO $$ BEGIN ALTER EVENT TRIGGER ddl_audit OWNER TO app; END $$;",
    ],
)
def test_genuine_trigger_ddl_survives_dollar_literal_masking(source: str) -> None:
    assert len(_check(source)) == 1


def test_identifier_parts_are_not_trigger_keywords(subtests: pytest.Subtests) -> None:
    for source in [
        "SELECT x$CREATE TRIGGER FROM docs;",
        "SELECT x\u0301CREATE TRIGGER FROM docs;",
        "SELECT CREATE TRIGGER$label FROM docs;",
        "SELECT CREATE TRIGGER\u0301 FROM docs;",
        "SELECT CREATE TRİGGER FROM docs;",
        "SELECT x$ALTER TRIGGER FROM docs;",
        "SELECT x\u0301ALTER TRIGGER FROM docs;",
        "SELECT ALTER TRIGGER$label FROM docs;",
        "SELECT ALTER TRIGGER\u0301 FROM docs;",
    ]:
        with subtests.test(source=source):
            assert _check(source) == []


@pytest.mark.parametrize(
    "ddl",
    [
        "CREATE TRIGGER audit AFTER INSERT ON calls EXECUTE FUNCTION audit();",
        "ALTER EVENT TRIGGER ddl_audit RENAME TO next_audit;",
    ],
)
def test_copy_input_is_not_executable_trigger_ddl(ddl: str) -> None:
    source = f"COPY seed(body) FROM STDIN;\n{ddl}\n\\.\n{ddl}"
    assert _check(source) == []
    assert len(_check(f"{ddl}\n{source}")) == 1


_CREATE_AUDIT = "CREATE TRIGGER audit BEFORE INSERT OR UPDATE OF state ON public.calls EXECUTE FUNCTION audit();"
_DROP_AUDIT = "DROP TRIGGER IF EXISTS audit ON public.calls;"


def _check_created_then(
    tmp_path: Path, later: str, *, created: str = _CREATE_AUDIT, name: str = "20260201_b.sql"
) -> int:
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    first = migrations / "20260101_a.sql"
    first.write_text(created)
    (migrations / name).write_text(later)
    return len(NoCreateTrigger().check(first, created))


@pytest.mark.parametrize(
    ("created", "later"),
    [
        (_CREATE_AUDIT, _DROP_AUDIT),
        (_CREATE_AUDIT, f"-- migrate:up\nSELECT 1;\n{_DROP_AUDIT}\n-- migrate:down\n{_CREATE_AUDIT}"),
        (_CREATE_AUDIT, f"{_DROP_AUDIT}\n{_CREATE_AUDIT}"),
        (_CREATE_AUDIT, 'drop trigger AUDIT on "public".Calls cascade;'),
        ('CREATE TRIGGER "Audit" AFTER INSERT ON calls EXECUTE FUNCTION f();', 'DROP TRIGGER "Audit" ON calls;'),
        (f"DO $$ BEGIN\n{_CREATE_AUDIT}\nEND $$;", _DROP_AUDIT),
    ],
)
def test_trigger_dropped_by_a_later_migration_is_retired(tmp_path: Path, created: str, later: str) -> None:
    assert len(_check(created)) == 1
    assert _check_created_then(tmp_path, later, created=created) == 0


@pytest.mark.parametrize(
    "later",
    [
        "DROP TRIGGER other ON public.calls;",
        "DROP TRIGGER audit ON public.other;",
        "DROP TRIGGER audit ON calls;",
        'DROP TRIGGER "Audit" ON public.calls;',
        f"-- migrate:up\nSELECT 1;\n-- migrate:down\n{_DROP_AUDIT}",
        f"-- {_DROP_AUDIT}",
        f"SELECT '; {_DROP_AUDIT}';",
        f"DO $$ BEGIN IF false THEN {_DROP_AUDIT} END IF; END $$;",
        f"COPY seed(body) FROM STDIN;\n{_DROP_AUDIT}\n\\.\n",
    ],
)
def test_trigger_without_a_matching_later_drop_is_reported(tmp_path: Path, later: str) -> None:
    assert _check_created_then(tmp_path, later) == 1


@pytest.mark.parametrize("name", ["20251231_b.sql", "20260101_b.sql", "9_b.sql", "rollback.sql", "20260201_b.txt"])
def test_only_later_numbered_migrations_retire_a_trigger(tmp_path: Path, name: str) -> None:
    assert _check_created_then(tmp_path, _DROP_AUDIT, name=name) == 1


def test_one_dropped_trigger_does_not_hide_another(tmp_path: Path) -> None:
    created = f"{_CREATE_AUDIT}\n{_CREATE_AUDIT.replace('audit', 'other')}"
    assert _check_created_then(tmp_path, _DROP_AUDIT, created=created) == 1


def test_down_section_may_restore_only_a_trigger_its_up_section_drops() -> None:
    assert _check(f"-- migrate:up\n{_DROP_AUDIT}\n-- migrate:down\n{_CREATE_AUDIT}") == []
    assert len(_check(f"-- migrate:up\nSELECT 1;\n-- migrate:down\n{_CREATE_AUDIT}")) == 1
    assert len(_check(f"-- migrate:up\n{_DROP_AUDIT}\n{_CREATE_AUDIT}\n-- migrate:down\nSELECT 1;")) == 1


@pytest.mark.parametrize("separator", ["", " ", "\n"])
def test_dropped_trigger_does_not_hide_one_on_the_same_line(tmp_path: Path, separator: str) -> None:
    created = f"{_CREATE_AUDIT}{separator}{_CREATE_AUDIT.replace('audit', 'live')}"
    assert _check_created_then(tmp_path, _DROP_AUDIT, created=created) == 1


def test_recreated_trigger_is_reported_where_it_is_recreated() -> None:
    recreated = f"{_DROP_AUDIT}\n{_CREATE_AUDIT.replace('FUNCTION', 'PROCEDURE')}"
    assert [finding.line for finding in _check(recreated, "migrations/20260201_b.sql")] == [2]


@pytest.mark.parametrize(
    ("name", "later"),
    [
        ("20260201_b.down.sql", _DROP_AUDIT),
        ("20260201_b.sql", f"-- +goose Up\nSELECT 1;\n-- +goose Down\n{_DROP_AUDIT}"),
        ("20260201_b.sql", f"{_DROP_AUDIT}\nCOPY seed(body) FROM STDIN;\n\\.\n{_CREATE_AUDIT}"),
    ],
)
def test_rollback_or_unmodeled_files_do_not_retire_a_trigger(tmp_path: Path, name: str, later: str) -> None:
    assert _check_created_then(tmp_path, later, name=name) == 1


def test_quoted_column_text_is_not_the_trigger_table(tmp_path: Path) -> None:
    created = 'CREATE TRIGGER audit BEFORE UPDATE OF "x ON public.calls" ON other EXECUTE FUNCTION audit();'
    assert _check_created_then(tmp_path, _DROP_AUDIT, created=created) == 1


def test_escaped_quotes_in_a_column_name_do_not_backtrack() -> None:
    column = '"' + 'a""' * 200 + 'a"'
    assert len(_check(f"CREATE TRIGGER a BEFORE UPDATE OF {column}  EXECUTE FUNCTION f();")) == 1
