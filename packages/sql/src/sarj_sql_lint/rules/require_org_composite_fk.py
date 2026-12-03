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
    ForeignKey,
    OrgTables,
    TableFacts,
    is_authored_migration,
    known_org_tables,
    relation_key,
    relation_name,
    table_facts,
)


if TYPE_CHECKING:
    from pathlib import Path


@final
class RequireOrgCompositeFk(Rule):
    id = "require-org-composite-fk"
    code = "SARJ135"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Single-column foreign key to an organization-scoped parent should be composite with organization_id.",
        rationale=(
            "A single-column foreign key only proves the parent row exists, not that it belongs to the same organization. "
            "A child row can then point at another organization's parent row, which leaks or misgrants data across tenants."
        ),
        remediation=(
            "Add UNIQUE (organization_id, id) to the parent and declare FOREIGN KEY (organization_id, x) "
            "REFERENCES parent (organization_id, id) on the child instead of the single-column reference."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only authored PostgreSQL migrations are checked; dumps, generated migrations and fixtures are excluded.",
            "The child must be known to declare an organization_id column and the parent a UNIQUE (organization_id, id) key, in the same file or a sibling migration under the same migrations directory; unknown parents and parents without that key are silent.",
            "A table that also declares a composite foreign key containing organization_id and the same column to the same parent in the same file is accepted.",
            "The column name organization_id is fixed. Renamed or dropped columns, schema search paths and later migrations that replace the constraint are not evaluated.",
            "References with ON DELETE SET NULL are skipped: a composite key would null the child's organization_id.",
            "Other parents that intentionally hold shared rows need a suppression with a reason.",
        ),
        examples=(
            RuleExample(
                example_id="single-column-reference",
                title="Child references an organization-scoped parent by id alone",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.sql(
                        "migrations/001_templates.sql",
                        "-- migrate:up\n"
                        "CREATE TABLE template (id UUID PRIMARY KEY, organization_id UUID NOT NULL, UNIQUE (organization_id, id));\n"
                        "CREATE TABLE template_default (\n"
                        "  organization_id UUID NOT NULL,\n"
                        "  template_id UUID NOT NULL REFERENCES template (id)\n"
                        ");\n",
                    ),
                ),
                focus_path=PurePosixPath("migrations/001_templates.sql"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="composite-reference",
                title="Child references the parent by organization and id",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.sql(
                        "migrations/001_templates.sql",
                        "-- migrate:up\n"
                        "CREATE TABLE template (id UUID PRIMARY KEY, organization_id UUID NOT NULL, UNIQUE (organization_id, id));\n"
                        "CREATE TABLE template_default (\n"
                        "  organization_id UUID NOT NULL,\n"
                        "  template_id UUID NOT NULL,\n"
                        "  FOREIGN KEY (organization_id, template_id) REFERENCES template (organization_id, id)\n"
                        ");\n",
                    ),
                ),
                focus_path=PurePosixPath("migrations/001_templates.sql"),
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
        facts = tuple(table_facts(source))
        org_tables = known_org_tables(path, source)
        findings: list[Diagnostic] = []
        for fact in facts:
            name = relation_name(fact.table)
            if relation_key(fact.table) not in org_tables.declared:
                continue
            for key in fact.foreign_keys:
                if _is_unscoped(key, fact, facts, org_tables):
                    location = source_location(source, key.start)
                    findings.append(
                        Diagnostic(
                            path,
                            location.line,
                            location.column,
                            self.code,
                            f"Foreign key `{key.columns[0]}` on `{name}` references organization-scoped "
                            f"`{relation_name(key.target)}` by a single column; use a composite foreign key "
                            f"(`{ORG_COLUMN}`, `{key.columns[0]}`) to (`{ORG_COLUMN}`, id) so the parent row "
                            "must belong to the same organization.",
                            DefaultLevel.WARNING,
                        )
                    )
        return findings


def _is_unscoped(key: ForeignKey, fact: TableFacts, facts: tuple[TableFacts, ...], org_tables: OrgTables) -> bool:
    if (
        key.set_null
        or len(key.columns) != 1
        or key.columns[0] == ORG_COLUMN
        or relation_key(key.target) not in org_tables.keyed
    ):
        return False
    return not any(
        ORG_COLUMN in other.columns
        and key.columns[0] in other.columns
        and relation_key(other.target) == relation_key(key.target)
        for sibling in facts
        if relation_key(sibling.table) == relation_key(fact.table)
        for other in sibling.foreign_keys
    )
