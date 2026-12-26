from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from sarj_sql_lint.__main__ import analyze
from sarj_sql_lint.rule_base import DefaultLevel
from sarj_sql_lint.rules.require_org_composite_fk import RequireOrgCompositeFk


if TYPE_CHECKING:
    from pathlib import Path


_RULE = RequireOrgCompositeFk()
_PARENT = "CREATE TABLE template (id UUID PRIMARY KEY, organization_id UUID NOT NULL, UNIQUE (organization_id, id));\n"


def _check(tmp_path: Path, source: str, *, earlier: str | None = None) -> list[tuple[str, int]]:
    root = tmp_path / "migrations"
    root.mkdir(parents=True)
    if earlier is not None:
        (root / "001_parent.sql").write_text("-- migrate:up\n" + earlier, encoding="utf-8")
    path = root / "002_child.sql"
    text = f"-- migrate:up\n{source}"
    path.write_text(text, encoding="utf-8")
    return [(hit.code, hit.line) for hit in _RULE.check(path, text)]


def test_severity_is_error(tmp_path: Path) -> None:
    path = tmp_path / "migrations" / "001.sql"
    path.parent.mkdir()
    text = (
        "-- migrate:up\n"
        + _PARENT
        + "CREATE TABLE child (organization_id UUID NOT NULL, t UUID REFERENCES template (id));\n"
    )
    path.write_text(text, encoding="utf-8")
    assert [hit.severity for hit in _RULE.check(path, text)] == [DefaultLevel.ERROR]


@pytest.mark.parametrize(
    "child",
    [
        pytest.param(
            "CREATE TABLE child (organization_id UUID NOT NULL, t UUID REFERENCES template (id));\n", id="inline"
        ),
        pytest.param(
            "CREATE TABLE child (organization_id UUID NOT NULL, t UUID, FOREIGN KEY (t) REFERENCES template (id));\n",
            id="table-level",
        ),
        pytest.param(
            "CREATE TABLE child (organization_id UUID NOT NULL, t UUID, CONSTRAINT c FOREIGN KEY (t) REFERENCES public.template);\n",
            id="named-schema-qualified-implicit-column",
        ),
        pytest.param(
            'CREATE TABLE "Child" ("organization_id" UUID NOT NULL, "t" UUID REFERENCES "template" ("id"));\n',
            id="quoted",
        ),
        pytest.param(
            "CREATE TABLE child (organization_id UUID NOT NULL);\n"
            "ALTER TABLE child ADD COLUMN t UUID REFERENCES template (id);\n",
            id="alter-add-column",
        ),
        pytest.param(
            "CREATE TABLE child (organization_id UUID NOT NULL, t UUID);\n"
            "ALTER TABLE child ADD CONSTRAINT c FOREIGN KEY (t) REFERENCES template (id) ON DELETE CASCADE;\n",
            id="alter-add-constraint",
        ),
    ],
)
def test_reports_single_column_reference(tmp_path: Path, child: str) -> None:
    assert [code for code, _ in _check(tmp_path, _PARENT + child)] == ["SARJ135"]


def test_parent_declared_in_an_earlier_migration(tmp_path: Path) -> None:
    child = "CREATE TABLE child (organization_id UUID NOT NULL, t UUID REFERENCES template (id));\n"
    assert _check(tmp_path, child, earlier=_PARENT) == [("SARJ135", 2)]


def test_parent_key_added_in_a_do_block(tmp_path: Path) -> None:
    parent = (
        "CREATE TABLE template (id UUID PRIMARY KEY, organization_id UUID NOT NULL);\n"
        "DO $$ BEGIN\n  ALTER TABLE template ADD CONSTRAINT k UNIQUE (organization_id, id);\nEND $$;\n"
    )
    child = "CREATE TABLE child (organization_id UUID NOT NULL, t UUID REFERENCES template (id));\n"
    assert [code for code, _ in _check(tmp_path, parent + child)] == ["SARJ135"]


def test_parent_key_added_by_unique_index(tmp_path: Path) -> None:
    parent = (
        "CREATE TABLE template (id UUID PRIMARY KEY, organization_id UUID NOT NULL);\n"
        "CREATE UNIQUE INDEX template_org_id ON template (organization_id, id);\n"
    )
    child = "CREATE TABLE child (organization_id UUID NOT NULL, t UUID REFERENCES template (id));\n"
    assert [code for code, _ in _check(tmp_path, parent + child)] == ["SARJ135"]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            _PARENT + "CREATE TABLE child (organization_id UUID NOT NULL, t UUID, "
            "FOREIGN KEY (organization_id, t) REFERENCES template (organization_id, id));\n",
            id="composite",
        ),
        pytest.param(
            _PARENT
            + "CREATE TABLE child (organization_id UUID NOT NULL, t UUID REFERENCES template (id) ON DELETE SET NULL);\n",
            id="set-null-would-null-the-organization",
        ),
        pytest.param(
            "CREATE TABLE template (id UUID PRIMARY KEY, organization_id UUID NOT NULL);\n"
            "CREATE TABLE child (organization_id UUID NOT NULL, t UUID REFERENCES template (id));\n",
            id="parent-has-no-composite-key",
        ),
        pytest.param(
            _PARENT + "CREATE TABLE child (t UUID REFERENCES template (id));\n",
            id="child-not-organization-scoped",
        ),
        pytest.param(
            _PARENT + "CREATE TABLE child (organization_id UUID NOT NULL REFERENCES template (organization_id));\n",
            id="organization-column-itself",
        ),
        pytest.param(
            _PARENT + "CREATE TABLE child (organization_id UUID NOT NULL, t UUID REFERENCES elsewhere (id));\n",
            id="unknown-parent",
        ),
        pytest.param(
            "-- migrate:down\n"
            + _PARENT
            + "CREATE TABLE child (organization_id UUID NOT NULL, t UUID REFERENCES template (id));\n",
            id="down-section",
        ),
        pytest.param(
            _PARENT + "CREATE TABLE child (organization_id UUID NOT NULL, t UUID, "
            "FOREIGN KEY (organization_id, t) REFERENCES template (organization_id, id), "
            "FOREIGN KEY (t) REFERENCES template (id));\n",
            id="composite-already-present-for-the-same-column",
        ),
    ],
)
def test_accepts_scoped_or_unknown_references(tmp_path: Path, source: str) -> None:
    assert _check(tmp_path, source) == []


def test_later_parent_key_does_not_count(tmp_path: Path) -> None:
    root = tmp_path / "migrations"
    root.mkdir(parents=True)
    (root / "009_later.sql").write_text("-- migrate:up\n" + _PARENT, encoding="utf-8")
    path = root / "002_child.sql"
    text = "-- migrate:up\nCREATE TABLE child (organization_id UUID NOT NULL, t UUID REFERENCES template (id));\n"
    path.write_text(text, encoding="utf-8")
    assert _RULE.check(path, text) == []


def test_skips_dumps_and_fixture_paths(tmp_path: Path) -> None:
    child = "CREATE TABLE child (organization_id UUID NOT NULL, t UUID REFERENCES template (id));\n"
    dump = tmp_path / "migrations" / "structure.sql"
    dump.parent.mkdir()
    text = "-- migrate:up\n" + _PARENT + child
    dump.write_text(text, encoding="utf-8")
    assert _RULE.check(dump, text) == []
    fixture = tmp_path / "tests" / "migrations" / "001.sql"
    fixture.parent.mkdir(parents=True)
    fixture.write_text(text, encoding="utf-8")
    assert _RULE.check(fixture, text) == []


def test_later_migration_adding_a_reference_without_mentioning_organization(tmp_path: Path) -> None:
    root = tmp_path / "migrations"
    root.mkdir(parents=True)
    (root / "001_parent.sql").write_text(
        "-- migrate:up\n" + _PARENT + "CREATE TABLE child (organization_id UUID NOT NULL);\n", encoding="utf-8"
    )
    path = root / "002_later.sql"
    text = "-- migrate:up\nALTER TABLE child ADD COLUMN t UUID REFERENCES template (id);\n"
    path.write_text(text, encoding="utf-8")
    assert [hit.code for hit in _RULE.check(path, text)] == ["SARJ135"]


def test_parent_in_another_schema_is_a_different_table(tmp_path: Path) -> None:
    child = "CREATE TABLE child (organization_id UUID NOT NULL, t UUID REFERENCES auth.template (id));\n"
    assert _check(tmp_path, child, earlier=_PARENT) == []
    other = "CREATE TABLE child (organization_id UUID NOT NULL, t UUID REFERENCES public.template (id));\n"
    assert _check(tmp_path / "q", other, earlier=_PARENT) == [("SARJ135", 2)]


def test_composite_key_added_by_alter_matches_the_schema_qualified_child(tmp_path: Path) -> None:
    source = (
        _PARENT
        + "CREATE TABLE public.child (organization_id UUID NOT NULL, t UUID REFERENCES template (id));\n"
        + "ALTER TABLE child ADD FOREIGN KEY (organization_id, t) REFERENCES template (organization_id, id);\n"
    )
    assert _check(tmp_path, source) == []


def test_crossed_quoted_alter_reference_to_earlier_parent(tmp_path: Path) -> None:
    parent = _PARENT.replace("TABLE template", 'TABLE "data"."Template"')
    source = (
        'CREATE TABLE "data"."Child" ("organization_id" UUID NOT NULL, "t" UUID);\n'
        'ALTER TABLE "data"."Child" ADD CONSTRAINT k FOREIGN KEY ("t", "organization_id") '
        'REFERENCES "data"."Template" ("organization_id", "id");\n'
    )
    assert _check(tmp_path, source, earlier=parent) == [("SARJ135", 3)]


@pytest.mark.parametrize(
    ("reference", "expected_lines"),
    [
        pytest.param("template (id, organization_id)", [3, 4], id="crossed"),
        pytest.param("template (organization_id, id)", [], id="aligned"),
    ],
)
def test_only_aligned_explicit_mapping_covers_the_singleton(
    tmp_path: Path, reference: str, expected_lines: list[int]
) -> None:
    source = (
        "CREATE TABLE child (organization_id UUID NOT NULL,\n"
        "  t UUID REFERENCES template (id),\n"
        f"  FOREIGN KEY (organization_id, t) REFERENCES {reference});\n"
    )
    assert [line for _, line in _check(tmp_path, source, earlier=_PARENT)] == expected_lines


@pytest.mark.parametrize(
    ("columns", "parent_columns", "expected_lines"),
    [
        pytest.param("organization_id, t", "organization_id, alternate_id", [3], id="different-parent-id"),
        pytest.param("organization_id, t", "alternate_id, id", [3], id="different-parent-organization"),
        pytest.param("t, organization_id", "id, organization_id", [], id="same-parent-columns-in-reverse-order"),
    ],
)
def test_covering_key_pairs_the_same_parent_values(
    tmp_path: Path, columns: str, parent_columns: str, expected_lines: list[int]
) -> None:
    parent = _PARENT + (
        "ALTER TABLE template ADD COLUMN alternate_id UUID NOT NULL, "
        "ADD UNIQUE (organization_id, alternate_id), ADD UNIQUE (alternate_id, id);\n"
    )
    source = (
        "CREATE TABLE child (organization_id UUID NOT NULL,\n"
        "  t UUID REFERENCES template (id),\n"
        f"  FOREIGN KEY ({columns}) REFERENCES template ({parent_columns}));\n"
    )
    assert [line for _, line in _check(tmp_path, source, earlier=parent)] == expected_lines


@pytest.mark.parametrize(
    "constraint",
    [
        pytest.param("(t, organization_id) REFERENCES template (id, organization_id)", id="aligned-reverse-order"),
        pytest.param(
            "(t, organization_id) REFERENCES template (id, organization_id) ON DELETE SET NULL (t)",
            id="aligned-with-targeted-set-null",
        ),
        pytest.param("(t, organization_id) REFERENCES template", id="implicit-primary-key-order"),
        pytest.param("(t, organization_id) REFERENCES auth.template (organization_id, id)", id="different-schema"),
        pytest.param("(t, organization_id) REFERENCES template (organization_id, id,)", id="malformed-target"),
    ],
)
def test_no_crossed_column_finding_without_an_explicit_crossed_mapping(tmp_path: Path, constraint: str) -> None:
    source = f"CREATE TABLE child (organization_id UUID NOT NULL, t UUID, FOREIGN KEY {constraint});\n"
    assert _check(tmp_path, source, earlier=_PARENT) == []


def test_crossed_column_finding_can_be_suppressed(tmp_path: Path) -> None:
    path = tmp_path / "migrations" / "001.sql"
    path.parent.mkdir()
    text = (
        "-- migrate:up\n" + _PARENT + "CREATE TABLE child (organization_id UUID NOT NULL, t UUID,\n"
        "  FOREIGN KEY (organization_id, t) REFERENCES template (id, organization_id) "
        "-- sarj-noqa: SARJ135 -- fixture exercises column order\n"
        ");\n"
    )
    path.write_text(text, encoding="utf-8")
    assert [hit.code for hit in _RULE.check(path, text)] == ["SARJ135"]
    assert analyze([_RULE.id], [path]) == []


def test_migrations_are_ordered_numerically_and_down_files_are_ignored(tmp_path: Path) -> None:
    root = tmp_path / "migrations"
    root.mkdir(parents=True)
    (root / "2_parent.sql").write_text("-- migrate:up\n" + _PARENT, encoding="utf-8")
    child = root / "10_child.sql"
    text = "-- migrate:up\nCREATE TABLE child (organization_id UUID NOT NULL, t UUID REFERENCES template (id));\n"
    child.write_text(text, encoding="utf-8")
    assert [hit.code for hit in _RULE.check(child, text)] == ["SARJ135"]
    (root / "2_parent.sql").unlink()
    (root / "05_parent.down.sql").write_text("-- migrate:up\n" + _PARENT, encoding="utf-8")
    assert _RULE.check(child, text) == []


def test_parent_key_in_a_do_block_comment_or_partial_index_does_not_count(tmp_path: Path) -> None:
    commented = (
        "CREATE TABLE template (id UUID PRIMARY KEY, organization_id UUID NOT NULL);\n"
        "DO $$ BEGIN\n  -- ALTER TABLE template ADD CONSTRAINT k UNIQUE (organization_id, id);\nEND $$;\n"
    )
    child = "CREATE TABLE child (organization_id UUID NOT NULL, t UUID REFERENCES template (id));\n"
    assert _check(tmp_path, commented + child) == []
    partial = (
        "CREATE TABLE template (id UUID PRIMARY KEY, organization_id UUID NOT NULL);\n"
        "CREATE UNIQUE INDEX k ON template (organization_id, id) WHERE id IS NOT NULL;\n"
    )
    assert _check(tmp_path / "q", partial + child) == []


def test_same_file_rename_and_quoted_do_language_preserve_sarj135(tmp_path: Path) -> None:
    parent = (
        "CREATE TABLE template (id UUID PRIMARY KEY, organization_id UUID NOT NULL);\n"
        "DO LANGUAGE 'plpgsql' $$ BEGIN\n"
        "  ALTER TABLE template ADD CONSTRAINT k UNIQUE (organization_id, id);\n"
        "END $$;\n"
    )
    child = (
        "CREATE TABLE child (organization_id UUID NOT NULL, t UUID REFERENCES template (id));\n"
        "ALTER TABLE child RENAME TO child_v2;\n"
    )
    assert [code for code, _ in _check(tmp_path, parent + child)] == ["SARJ135"]
