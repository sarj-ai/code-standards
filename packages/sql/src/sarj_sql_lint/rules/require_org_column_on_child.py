from __future__ import annotations

from pathlib import PurePosixPath
from typing import TYPE_CHECKING, final, override

from sarj_sql_lint._postgres_ctas import mask_copy_input
from sarj_sql_lint.rule_base import (
    AutofixPolicy,
    DefaultLevel,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    source_location,
)
from sarj_sql_lint.rules._org_schema import (
    ORG_COLUMN,
    is_authored_migration,
    known_org_tables,
    relation_key,
    relation_name,
    table_facts,
)


if TYPE_CHECKING:
    from pathlib import Path


@final
class RequireOrgColumnOnChild(Rule):
    id = "require-org-column-on-child"
    code = "SARJ136"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="A new table referencing an organization-scoped table should declare organization_id itself.",
        rationale=(
            "A child table without its own organization column can only be scoped to a tenant by joining through its "
            "parent, so queries and policies that filter by organization either skip the filter or pay for the join, "
            "and a missed join leaks rows across organizations."
        ),
        remediation=(
            "Add a NOT NULL organization_id column to the new table and reference the parent with a composite "
            "foreign key (organization_id, parent_id)."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only CREATE TABLE in authored PostgreSQL migrations is checked; dumps, generated migrations and fixtures are excluded.",
            "The referenced table must be known to declare a NOT NULL organization_id in the same file or a sibling migration under the same migrations directory; unknown parents are silent.",
            "References made by the whole primary key are skipped: one-to-one extension tables need no organization column of their own; join and item tables whose key merely includes the parent column are still checked. Temporary tables, and tables that gain organization_id through an ALTER TABLE in the same file, are skipped. Tables defined with LIKE are skipped because their columns are not visible. The column name organization_id is fixed. Tables that are deliberately organization-agnostic need a suppression with a reason.",
        ),
        examples=(
            RuleExample(
                example_id="child-without-organization",
                title="New table references an organization-scoped table but has no organization column",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.sql(
                        "migrations/001_notes.sql",
                        "-- migrate:up\n"
                        "CREATE TABLE note (id UUID PRIMARY KEY, organization_id UUID NOT NULL);\n"
                        "CREATE TABLE note_tag (note_id UUID NOT NULL REFERENCES note (id), tag TEXT NOT NULL);\n",
                    ),
                ),
                focus_path=PurePosixPath("migrations/001_notes.sql"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="child-with-organization",
                title="New table declares its own organization column",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.sql(
                        "migrations/001_notes.sql",
                        "-- migrate:up\n"
                        "CREATE TABLE note (id UUID PRIMARY KEY, organization_id UUID NOT NULL);\n"
                        "CREATE TABLE note_tag (\n"
                        "  organization_id UUID NOT NULL,\n"
                        "  note_id UUID NOT NULL REFERENCES note (id),\n"
                        "  tag TEXT NOT NULL\n"
                        ");\n",
                    ),
                ),
                focus_path=PurePosixPath("migrations/001_notes.sql"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        source = mask_copy_input(source)
        if "references" not in source.casefold() or not is_authored_migration(path, source):
            return []
        org_tables = known_org_tables(path, source)
        findings: list[Diagnostic] = []
        facts = tuple(table_facts(source))
        scoped_later = {relation_key(fact.table) for fact in facts if not fact.created and ORG_COLUMN in fact.columns}
        for fact in facts:
            if (
                not fact.created
                or fact.temporary
                or fact.copies_columns
                or ORG_COLUMN in fact.columns
                or relation_key(fact.table) in scoped_later
            ):
                continue
            parent = next(
                (
                    relation_name(key.target)
                    for key in fact.foreign_keys
                    if set(key.columns) != set(fact.primary_key)
                    and relation_key(key.target) in org_tables.required
                    and relation_key(key.target) != relation_key(fact.table)
                ),
                None,
            )
            if parent is not None:
                location = source_location(source, fact.start)
                findings.append(
                    Diagnostic(
                        path,
                        location.line,
                        location.column,
                        self.code,
                        f"New table `{relation_name(fact.table)}` references organization-scoped `{parent}` but "
                        f"declares no `{ORG_COLUMN}` column; add it and use a composite foreign key so the table is "
                        "scoped to its organization directly.",
                        DefaultLevel.WARNING,
                    )
                )
        return findings
