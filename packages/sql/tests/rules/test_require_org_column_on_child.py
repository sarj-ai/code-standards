from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from sarj_sql_lint.rule_base import DefaultLevel
from sarj_sql_lint.rules.require_org_column_on_child import RequireOrgColumnOnChild


if TYPE_CHECKING:
    from pathlib import Path


_RULE = RequireOrgColumnOnChild()
_PARENT = "CREATE TABLE note (id UUID PRIMARY KEY, organization_id UUID NOT NULL);\n"


def _check(tmp_path: Path, source: str, *, earlier: str | None = None) -> list[tuple[str, int]]:
    root = tmp_path / "migrations"
    root.mkdir(parents=True)
    if earlier is not None:
        (root / "001_parent.sql").write_text("-- migrate:up\n" + earlier, encoding="utf-8")
    path = root / "002_child.sql"
    text = f"-- migrate:up\n{source}"
    path.write_text(text, encoding="utf-8")
    return [(hit.code, hit.line) for hit in _RULE.check(path, text)]


def test_severity_is_warning(tmp_path: Path) -> None:
    path = tmp_path / "migrations" / "001.sql"
    path.parent.mkdir()
    text = "-- migrate:up\n" + _PARENT + "CREATE TABLE tag (note_id UUID REFERENCES note (id));\n"
    path.write_text(text, encoding="utf-8")
    assert [hit.severity for hit in _RULE.check(path, text)] == [DefaultLevel.WARNING]


@pytest.mark.parametrize(
    "child",
    [
        pytest.param("CREATE TABLE tag (note_id UUID NOT NULL REFERENCES note (id));\n", id="inline"),
        pytest.param(
            "CREATE TABLE tag (note_id UUID NOT NULL, FOREIGN KEY (note_id) REFERENCES note (id));\n", id="table-level"
        ),
        pytest.param(
            "CREATE TABLE IF NOT EXISTS public.tag (note_id UUID, CONSTRAINT f FOREIGN KEY (note_id) REFERENCES public.note);\n",
            id="schema-qualified",
        ),
        pytest.param('CREATE TABLE "tag" ("note_id" UUID REFERENCES "note" ("id"));\n', id="quoted"),
    ],
)
def test_reports_new_child_without_organization(tmp_path: Path, child: str) -> None:
    assert _check(tmp_path, _PARENT + child) == [("SARJ136", 3)]


def test_parent_declared_in_an_earlier_migration(tmp_path: Path) -> None:
    assert _check(tmp_path, "CREATE TABLE tag (note_id UUID REFERENCES note (id));\n", earlier=_PARENT) == [
        ("SARJ136", 2)
    ]


def test_parent_organization_added_by_alter(tmp_path: Path) -> None:
    parent = (
        "CREATE TABLE note (id UUID PRIMARY KEY);\n"
        "ALTER TABLE note ADD COLUMN organization_id UUID;\n"
        "ALTER TABLE note ALTER COLUMN organization_id SET NOT NULL;\n"
    )
    assert [
        code for code, _ in _check(tmp_path, parent + "CREATE TABLE tag (note_id UUID REFERENCES note (id));\n")
    ] == ["SARJ136"]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("CREATE TABLE tag (note_id UUID PRIMARY KEY REFERENCES note (id));\n", id="inline-primary-key"),
        pytest.param(
            "CREATE TABLE tag (note_id UUID NOT NULL REFERENCES note (id), PRIMARY KEY (note_id));\n",
            id="table-primary-key",
        ),
    ],
)
def test_accepts_tables_addressed_by_the_parent_key(tmp_path: Path, source: str) -> None:
    assert _check(tmp_path, _PARENT + source) == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            _PARENT + "CREATE TABLE tag (organization_id UUID NOT NULL, note_id UUID REFERENCES note (id));\n",
            id="declares-organization",
        ),
        pytest.param(
            "CREATE TABLE note (id UUID PRIMARY KEY, organization_id UUID);\n"
            "CREATE TABLE tag (note_id UUID REFERENCES note (id));\n",
            id="parent-organization-is-nullable-shared-rows",
        ),
        pytest.param(_PARENT + "CREATE TABLE tag (note_id UUID REFERENCES other (id));\n", id="unknown-parent"),
        pytest.param(
            _PARENT + "CREATE TABLE tag (LIKE note INCLUDING ALL, FOREIGN KEY (id) REFERENCES note (id));\n",
            id="like-copies-columns",
        ),
        pytest.param(
            _PARENT + "CREATE TABLE note_node (id UUID PRIMARY KEY, parent_id UUID REFERENCES note_node (id));\n",
            id="self-reference-only",
        ),
        pytest.param(
            _PARENT + "ALTER TABLE tag ADD COLUMN note_id UUID REFERENCES note (id);\n", id="alter-is-not-create"
        ),
        pytest.param(
            "-- migrate:down\n" + _PARENT + "CREATE TABLE tag (note_id UUID REFERENCES note (id));\n",
            id="down-section",
        ),
        pytest.param(
            _PARENT + "CREATE TABLE tag (note_id UUID REFERENCES note (id)) PARTITION BY HASH (note_id);\n",
            id="partitioned-parent-table-unparsed",
        ),
    ],
)
def test_accepts_scoped_or_unknown_children(tmp_path: Path, source: str) -> None:
    assert _check(tmp_path, source) == []


def test_skips_dumps(tmp_path: Path) -> None:
    dump = tmp_path / "migrations" / "schema.sql"
    dump.parent.mkdir()
    text = "-- migrate:up\n" + _PARENT + "CREATE TABLE tag (note_id UUID REFERENCES note (id));\n"
    dump.write_text(text, encoding="utf-8")
    assert _RULE.check(dump, text) == []


@pytest.mark.parametrize(
    "child",
    [
        pytest.param(
            "CREATE TABLE tag (note_id UUID NOT NULL REFERENCES note (id), seq INT NOT NULL, PRIMARY KEY (note_id, seq));\n",
            id="item-table",
        ),
        pytest.param(
            "CREATE TABLE tag (note_id UUID NOT NULL REFERENCES note (id), tag_id UUID NOT NULL, PRIMARY KEY (note_id, tag_id));\n",
            id="join-table",
        ),
    ],
)
def test_key_that_only_contains_the_parent_column_is_still_checked(tmp_path: Path, child: str) -> None:
    assert [code for code, _ in _check(tmp_path, _PARENT + child)] == ["SARJ136"]


def test_parent_in_another_schema_is_a_different_table(tmp_path: Path) -> None:
    assert _check(tmp_path, "CREATE TABLE tag (note_id UUID REFERENCES auth.note (id));\n", earlier=_PARENT) == []
    assert _check(
        tmp_path / "q", "CREATE TABLE tag (note_id UUID REFERENCES public.note (id));\n", earlier=_PARENT
    ) == [("SARJ136", 2)]


def test_migrations_are_ordered_numerically_and_down_files_are_ignored(tmp_path: Path) -> None:
    root = tmp_path / "migrations"
    root.mkdir(parents=True)
    (root / "2_parent.sql").write_text("-- migrate:up\n" + _PARENT, encoding="utf-8")
    (root / "10_child.up.sql").write_text("-- migrate:up\n", encoding="utf-8")
    child = root / "10_child.sql"
    text = "-- migrate:up\nCREATE TABLE tag (note_id UUID REFERENCES note (id));\n"
    child.write_text(text, encoding="utf-8")
    assert [hit.code for hit in _RULE.check(child, text)] == ["SARJ136"]
    (root / "2_parent.sql").unlink()
    (root / "05_parent.down.sql").write_text("-- migrate:up\n" + _PARENT, encoding="utf-8")
    assert _RULE.check(child, text) == []


def test_organization_added_by_alter_in_the_same_file_or_temporary_table(tmp_path: Path) -> None:
    added = "CREATE TABLE tag (note_id UUID REFERENCES note (id));\nALTER TABLE tag ADD COLUMN organization_id UUID;\n"
    assert _check(tmp_path, _PARENT + added) == []
    assert _check(tmp_path / "q", _PARENT + "CREATE TEMP TABLE tag (note_id UUID REFERENCES note (id));\n") == []


def test_dropped_child_table_in_later_migration_is_retired_while_recreated_table_is_checked(tmp_path: Path) -> None:
    root = tmp_path / "migrations"
    root.mkdir(parents=True)
    (root / "001_parent.sql").write_text("-- migrate:up\n" + _PARENT, encoding="utf-8")
    first = root / "002_first.sql"
    first_text = (
        "-- migrate:up\n"
        "CREATE TABLE old_item (note_id UUID REFERENCES note (id));\n"
        "CREATE TABLE tag (note_id UUID REFERENCES note (id));\n"
    )
    first.write_text(first_text, encoding="utf-8")
    second = root / "003_replace.sql"
    second_text = (
        "-- migrate:up\n"
        "DROP TABLE IF EXISTS old_item, tag CASCADE;\n"
        "CREATE TABLE tag (note_id UUID REFERENCES note (id));\n"
    )
    second.write_text(second_text, encoding="utf-8")
    assert _RULE.check(first, first_text) == []
    assert [(hit.code, hit.line) for hit in _RULE.check(second, second_text)] == [("SARJ136", 3)]


def test_child_organization_added_or_redropped_in_later_migrations(tmp_path: Path) -> None:
    root = tmp_path / "migrations"
    root.mkdir(parents=True)
    (root / "001_parent.sql").write_text("-- migrate:up\n" + _PARENT, encoding="utf-8")
    child = root / "002_child.sql"
    child_text = "-- migrate:up\nCREATE TABLE tag (note_id UUID REFERENCES note (id));\n"
    child.write_text(child_text, encoding="utf-8")
    (root / "003_add_org.sql").write_text(
        "-- migrate:up\nALTER TABLE tag ADD COLUMN organization_id UUID NOT NULL;\n", encoding="utf-8"
    )
    assert _RULE.check(child, child_text) == []
    (root / "004_drop_org.sql").write_text(
        "-- migrate:up\nALTER TABLE tag DROP COLUMN organization_id;\n", encoding="utf-8"
    )
    assert [(hit.code, hit.line) for hit in _RULE.check(child, child_text)] == [("SARJ136", 2)]


def test_tracks_table_rename_in_do_block_and_schema_move(tmp_path: Path) -> None:
    root = tmp_path / "migrations"
    root.mkdir(parents=True)
    (root / "001_parent.sql").write_text("-- migrate:up\n" + _PARENT, encoding="utf-8")
    child = root / "002_child.sql"
    child_text = "-- migrate:up\nCREATE TABLE old_tag (note_id UUID REFERENCES note (id));\n"
    child.write_text(child_text, encoding="utf-8")
    (root / "003_rename.sql").write_text(
        "-- migrate:up\nDO $$\nBEGIN\n  ALTER TABLE old_tag RENAME TO new_tag;\nEND $$;\n",
        encoding="utf-8",
    )
    (root / "004_move.sql").write_text(
        "-- migrate:up\nALTER TABLE new_tag SET SCHEMA archive;\n",
        encoding="utf-8",
    )
    (root / "005_scope.sql").write_text(
        "-- migrate:up\nALTER TABLE archive.new_tag ADD COLUMN organization_id UUID;\n",
        encoding="utf-8",
    )
    assert _RULE.check(child, child_text) == []


def test_parent_made_nullable_earlier_retires_finding(tmp_path: Path) -> None:
    root = tmp_path / "migrations"
    root.mkdir(parents=True)
    (root / "001_parent.sql").write_text("-- migrate:up\n" + _PARENT, encoding="utf-8")
    (root / "002_nullable.sql").write_text(
        "-- migrate:up\nALTER TABLE note ALTER COLUMN organization_id DROP NOT NULL;\n", encoding="utf-8"
    )
    later_child = root / "003_child.sql"
    later_text = "-- migrate:up\nCREATE TABLE tag (note_id UUID REFERENCES note (id));\n"
    later_child.write_text(later_text, encoding="utf-8")
    assert _RULE.check(later_child, later_text) == []


def test_parent_made_nullable_later_retires_and_retighten_restores(tmp_path: Path) -> None:
    root = tmp_path / "migrations"
    root.mkdir(parents=True)
    (root / "001_parent.sql").write_text("-- migrate:up\n" + _PARENT, encoding="utf-8")
    child = root / "002_child.sql"
    child_text = "-- migrate:up\nCREATE TABLE tag (note_id UUID REFERENCES note (id));\n"
    child.write_text(child_text, encoding="utf-8")
    (root / "003_nullable.sql").write_text(
        "-- migrate:up\nALTER TABLE note ALTER COLUMN organization_id DROP NOT NULL;\n", encoding="utf-8"
    )
    assert _RULE.check(child, child_text) == []
    (root / "004_tighten.sql").write_text(
        "-- migrate:up\nALTER TABLE note ALTER COLUMN organization_id SET NOT NULL;\n", encoding="utf-8"
    )
    assert [(hit.code, hit.line) for hit in _RULE.check(child, child_text)] == [("SARJ136", 2)]


def test_other_org_scoped_parent_still_triggers_when_one_parent_becomes_nullable(tmp_path: Path) -> None:
    root = tmp_path / "migrations"
    root.mkdir(parents=True)
    (root / "001_parents.sql").write_text(
        "-- migrate:up\n" + _PARENT + "CREATE TABLE folder (id UUID PRIMARY KEY, organization_id UUID NOT NULL);\n",
        encoding="utf-8",
    )
    child = root / "002_child.sql"
    child_text = (
        "-- migrate:up\nCREATE TABLE item (note_id UUID REFERENCES note (id), folder_id UUID REFERENCES folder (id));\n"
    )
    child.write_text(child_text, encoding="utf-8")
    (root / "003_nullable_note.sql").write_text(
        "-- migrate:up\nALTER TABLE note ALTER COLUMN organization_id DROP NOT NULL;\n", encoding="utf-8"
    )
    hits = _RULE.check(child, child_text)
    assert len(hits) == 1
    assert "`folder`" in hits[0].message


def test_reports_foreign_key_added_by_same_file_alter_and_respects_alter_pk(tmp_path: Path) -> None:
    alter_fk = (
        "CREATE TABLE tag (id UUID PRIMARY KEY, note_id UUID NOT NULL);\n"
        "ALTER TABLE tag ADD CONSTRAINT fk_tag_note FOREIGN KEY (note_id) REFERENCES note (id);\n"
    )
    assert _check(tmp_path, _PARENT + alter_fk) == [("SARJ136", 3)]
    alter_pk = (
        "CREATE TABLE tag (note_id UUID NOT NULL);\n"
        "ALTER TABLE tag ADD PRIMARY KEY (note_id);\n"
        "ALTER TABLE tag ADD FOREIGN KEY (note_id) REFERENCES note (id);\n"
    )
    assert _check(tmp_path / "pk", _PARENT + alter_pk) == []


def test_skips_sql_migrate_down_section_and_down_directories(tmp_path: Path) -> None:
    assert (
        _check(tmp_path, "-- +migrate Down\n" + _PARENT + "CREATE TABLE tag (note_id UUID REFERENCES note (id));\n")
        == []
    )
    root = tmp_path / "dirs" / "migrations"
    down_dir = root / "down"
    down_dir.mkdir(parents=True)
    (root / "001_parent.sql").write_text("-- migrate:up\n" + _PARENT, encoding="utf-8")
    down_file = down_dir / "002_child.sql"
    down_text = "-- migrate:up\nCREATE TABLE tag (note_id UUID REFERENCES note (id));\n"
    down_file.write_text(down_text, encoding="utf-8")
    assert _RULE.check(down_file, down_text) == []


def test_same_file_parent_rename_and_later_retighten_still_report(tmp_path: Path) -> None:
    renamed_parent = "CREATE TABLE tag (note_id UUID REFERENCES note (id));\nALTER TABLE note RENAME TO notes;\n"
    assert _check(tmp_path / "rename", _PARENT + renamed_parent) == [("SARJ136", 3)]
    root = tmp_path / "retighten" / "migrations"
    root.mkdir(parents=True)
    (root / "001_parent.sql").write_text("-- migrate:up\n" + _PARENT, encoding="utf-8")
    child = root / "002_child.sql"
    child_text = (
        "-- migrate:up\n"
        "CREATE TABLE tag (note_id UUID REFERENCES note (id));\n"
        "ALTER TABLE note ALTER COLUMN organization_id DROP NOT NULL;\n"
    )
    child.write_text(child_text, encoding="utf-8")
    (root / "003_tighten.sql").write_text(
        "-- migrate:up\nALTER TABLE note ALTER COLUMN organization_id SET NOT NULL;\n", encoding="utf-8"
    )
    assert [(hit.code, hit.line) for hit in _RULE.check(child, child_text)] == [("SARJ136", 2)]


def test_same_file_child_rename_before_alter_fk_is_still_checked(tmp_path: Path) -> None:
    source = (
        "CREATE TABLE old_tag (id UUID PRIMARY KEY, note_id UUID NOT NULL);\n"
        "ALTER TABLE old_tag RENAME TO tag;\n"
        "ALTER TABLE tag ADD FOREIGN KEY (note_id) REFERENCES note (id);\n"
    )
    assert _check(tmp_path, _PARENT + source) == [("SARJ136", 3)]


def test_do_block_comment_quoted_language_and_nested_dollar_string(tmp_path: Path) -> None:
    fake_do = "CREATE TABLE tag (note_id UUID REFERENCES note (id));\nSELECT -- what to DO\n$$ DROP TABLE tag; $$;\n"
    assert _check(tmp_path / "fake", _PARENT + fake_do) == [("SARJ136", 3)]
    long_comment = "-- " + ("retire the legacy tag table after verifying no live writers remain " * 2)
    commented_do = (
        "CREATE TABLE tag (note_id UUID REFERENCES note (id));\n"
        f"DO {long_comment}\nLANGUAGE 'plpgsql' $outer$\n"
        "BEGIN\n  PERFORM $inner$ ROLLBACK; $inner$;\n  DROP TABLE tag;\nEND $outer$;\n"
    )
    assert _check(tmp_path / "real", _PARENT + commented_do) == []


def test_parent_created_or_tightened_later_in_same_file_still_reports(tmp_path: Path) -> None:
    bottom_fk = (
        "CREATE TABLE tag (id UUID PRIMARY KEY, note_id UUID NOT NULL);\n"
        "CREATE TABLE note (id UUID PRIMARY KEY, organization_id UUID NOT NULL);\n"
        "ALTER TABLE tag ADD FOREIGN KEY (note_id) REFERENCES note (id);\n"
    )
    assert _check(tmp_path / "bottom", bottom_fk) == [("SARJ136", 2)]
    tightened = (
        "CREATE TABLE note (id UUID PRIMARY KEY, organization_id UUID);\n"
        "CREATE TABLE tag (note_id UUID REFERENCES note (id));\n"
        "ALTER TABLE note ALTER COLUMN organization_id SET NOT NULL;\n"
    )
    assert _check(tmp_path / "tighten", tightened) == [("SARJ136", 3)]


def test_dumps_and_test_fixtures_under_migrations_do_not_retire_findings(tmp_path: Path) -> None:
    root = tmp_path / "migrations"
    tests_dir = root / "tests"
    tests_dir.mkdir(parents=True)
    (root / "001_parent.sql").write_text("-- migrate:up\n" + _PARENT, encoding="utf-8")
    child = root / "002_child.sql"
    child_text = "-- migrate:up\nCREATE TABLE tag (note_id UUID REFERENCES note (id));\n"
    child.write_text(child_text, encoding="utf-8")
    (root / "schema.sql").write_text("DROP TABLE IF EXISTS tag;\n", encoding="utf-8")
    (tests_dir / "999_reset.sql").write_text("-- migrate:up\nDROP TABLE IF EXISTS tag;\n", encoding="utf-8")
    assert [(hit.code, hit.line) for hit in _RULE.check(child, child_text)] == [("SARJ136", 2)]
