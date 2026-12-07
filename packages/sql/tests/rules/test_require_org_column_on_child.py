from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_sql_lint.__main__ import analyze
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


def test_documented_examples() -> None:
    verify_native_rule(RequireOrgColumnOnChild, analyze)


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
