from __future__ import annotations

from typing import TYPE_CHECKING, final, override

from sarj_sql_lint._postgres_ctas import mask_copy_input
from sarj_sql_lint.rule_base import (
    AutofixPolicy,
    DefaultLevel,
    Diagnostic,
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
    TableFacts,
    is_authored_migration,
    known_org_tables,
    relation_key,
    relation_name,
    table_facts,
)


if TYPE_CHECKING:
    from pathlib import Path


_ORG_KEY_COLUMNS = frozenset({ORG_COLUMN, "id"})


@final
class RequireOrgCompositeFk(Rule):
    id = "require-org-composite-fk"
    code = "SARJ135"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary="Foreign keys to organization-scoped parents should pair the child and parent organization_id columns.",
        rationale=(
            "A single-column foreign key only proves the parent row exists, not that it belongs to the same organization. "
            "PostgreSQL matches composite foreign-key columns by position. A crossed mapping can reject valid ownership pairs."
        ),
        remediation=(
            "Add UNIQUE (organization_id, id) to the parent and declare FOREIGN KEY (organization_id, x) "
            "REFERENCES parent (organization_id, id) on the child. The organization_id columns must occupy the same position. "
            "For an applied migration, add and validate the constraint in forward migrations."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only authored PostgreSQL migrations are checked; dumps, generated migrations and fixtures are excluded.",
            "The child must be known to declare an organization_id column and the parent a UNIQUE (organization_id, id) key, in the same file or a sibling migration under the same migrations directory; unknown parents and parents without that key are silent.",
            (
                "A sibling composite foreign key in the same file can cover a single-column reference to the same parent. "
                "An explicit target must pair the organization_id columns, and when both targets list their columns, the child's reference must map to the same parent column."
            ),
            "The position check requires explicit two-column lists containing the child's organization_id and the parent's organization_id and id. It does not infer the referenced primary-key order.",
            "The column name organization_id is fixed. Renamed or dropped columns, schema search paths and later migrations that replace the constraint are not evaluated.",
            "Single-column references with ON DELETE SET NULL are skipped: a composite key could null the child's organization_id.",
            "Other parents that intentionally hold shared rows need a suppression with a reason.",
        ),
        examples={
            "single-column-reference": RuleExample(
                title="Child references an organization-scoped parent by id alone",
                outcome=ExampleOutcome.MATCH,
                files={
                    "migrations/001_templates.sql": "-- migrate:up\n"
                    "CREATE TABLE template (id UUID PRIMARY KEY, organization_id UUID NOT NULL, UNIQUE (organization_id, id));\n"
                    "CREATE TABLE template_default (\n"
                    "  organization_id UUID NOT NULL,\n"
                    "  template_id UUID NOT NULL REFERENCES template (id)\n"
                    ");\n"
                },
                focus_path="migrations/001_templates.sql",
                expected_count=1,
                public=True,
            ),
            "composite-reference": RuleExample(
                title="Child references the parent by organization and id",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "migrations/001_templates.sql": "-- migrate:up\n"
                    "CREATE TABLE template (id UUID PRIMARY KEY, organization_id UUID NOT NULL, UNIQUE (organization_id, id));\n"
                    "CREATE TABLE template_default (\n"
                    "  organization_id UUID NOT NULL,\n"
                    "  template_id UUID NOT NULL,\n"
                    "  FOREIGN KEY (organization_id, template_id) REFERENCES template (organization_id, id)\n"
                    ");\n"
                },
                focus_path="migrations/001_templates.sql",
                expected_count=0,
                public=True,
            ),
            "crossed-composite-reference": RuleExample(
                title="A composite reference pairs the organization with the parent's id",
                outcome=ExampleOutcome.MATCH,
                files={
                    "migrations/001_templates.sql": "-- migrate:up\n"
                    "CREATE TABLE template (id UUID PRIMARY KEY, organization_id UUID NOT NULL, UNIQUE (organization_id, id));\n"
                    "CREATE TABLE template_default (\n"
                    "  organization_id UUID NOT NULL,\n"
                    "  template_id UUID NOT NULL,\n"
                    "  FOREIGN KEY (organization_id, template_id) REFERENCES template (id, organization_id)\n"
                    ");\n"
                },
                focus_path="migrations/001_templates.sql",
                expected_count=1,
            ),
        },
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
                if relation_key(key.target) not in org_tables.keyed:
                    continue
                target = relation_name(key.target)
                if _has_crossed_organization_column(key):
                    message = (
                        f"Composite foreign key on `{name}` pairs `{ORG_COLUMN}` with `id` on `{target}`. "
                        f"Put `{ORG_COLUMN}` in the same position in both column lists."
                    )
                elif _is_unscoped(key, fact, facts):
                    message = (
                        f"Foreign key `{key.columns[0]}` on `{name}` references organization-scoped "
                        f"`{target}` by a single column; use a composite foreign key "
                        f"(`{ORG_COLUMN}`, `{key.columns[0]}`) to (`{ORG_COLUMN}`, id) so the parent row "
                        "must belong to the same organization."
                    )
                else:
                    continue
                location = source_location(source, key.start)
                findings.append(
                    Diagnostic(path, location.line, location.column, self.code, message, DefaultLevel.ERROR)
                )
        return findings


def _has_crossed_organization_column(key: ForeignKey) -> bool:
    return (
        len(key.columns) == len(key.referenced_columns) == len(_ORG_KEY_COLUMNS)
        and key.columns.count(ORG_COLUMN) == 1
        and set(key.referenced_columns) == _ORG_KEY_COLUMNS
        and key.columns.index(ORG_COLUMN) != key.referenced_columns.index(ORG_COLUMN)
    )


def _is_unscoped(key: ForeignKey, fact: TableFacts, facts: tuple[TableFacts, ...]) -> bool:
    if key.set_null or len(key.columns) != 1 or key.columns[0] == ORG_COLUMN:
        return False
    return not any(
        _covers_reference(other, key)
        for sibling in facts
        if relation_key(sibling.table) == relation_key(fact.table)
        for other in sibling.foreign_keys
    )


def _covers_reference(composite: ForeignKey, single: ForeignKey) -> bool:
    column = single.columns[0]
    if (
        ORG_COLUMN not in composite.columns
        or column not in composite.columns
        or relation_key(composite.target) != relation_key(single.target)
    ):
        return False
    if not composite.referenced_columns:
        return True
    return composite.referenced_columns[composite.columns.index(ORG_COLUMN)] == ORG_COLUMN and (
        not single.referenced_columns
        or composite.referenced_columns[composite.columns.index(column)] == single.referenced_columns[0]
    )
