from __future__ import annotations

from dataclasses import dataclass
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
    ReferentialEvent,
    ReferentialSetAction,
    TableFacts,
    is_authored_migration,
    known_org_tables,
    relation_key,
    relation_name,
    table_facts,
)


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_sql_lint.rule_base import DiagnosticSeverity
    from sarj_sql_lint.rules._org_schema import OrgTables


_ORG_KEY_COLUMNS = frozenset({ORG_COLUMN, "id"})


@dataclass(frozen=True, slots=True)
class _ScopeFinding:
    message: str
    severity: DiagnosticSeverity


@final
class RequireOrgCompositeFk(Rule):
    id = "require-org-composite-fk"
    code = "SARJ135"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary="Foreign keys to organization-scoped parents should pair the child and parent organization_id columns.",
        rationale=(
            "A single-column foreign key only proves the parent row exists, not that it belongs to the same organization. "
            "PostgreSQL matches composite foreign-key columns by position. A crossed mapping can reject valid ownership pairs. "
            "On a composite foreign key that includes organization_id, ON DELETE SET NULL or SET DEFAULT without a column list "
            "(or listing organization_id) updates organization_id on parent delete, failing with a NOT NULL violation or clearing "
            "tenant ownership."
        ),
        remediation=(
            "Add UNIQUE (organization_id, id) to the parent and declare FOREIGN KEY (organization_id, x) "
            "REFERENCES parent (organization_id, id) on the child. The organization_id columns must occupy the same position. "
            "When an optional link clears on parent delete, list only the non-organization column(s) with ON DELETE SET NULL (x) "
            "or ON DELETE SET DEFAULT (x) (PostgreSQL 15+). Avoid ON UPDATE SET NULL/SET DEFAULT on composite organization foreign "
            "keys because PostgreSQL does not support a column list for ON UPDATE. "
            "For an applied migration, add and validate the constraint in forward migrations."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only authored PostgreSQL migrations are checked; dumps, generated migrations and fixtures are excluded.",
            "The single-column and crossed-position checks require the child to declare organization_id and the parent to declare UNIQUE (organization_id, id) in the same file or a sibling migration under the same migrations directory; unknown parents and parents without that key are silent.",
            "The composite SET NULL / SET DEFAULT check inspects any non-temporary composite foreign key whose column list includes organization_id and reports warnings; single-column ON DELETE SET NULL references to organization-scoped parents are also reported as warnings because PostgreSQL 15+ supports ON DELETE SET NULL (col) under default MATCH SIMPLE (MATCH FULL rejects mixed NULL and non-NULL composite keys).",
            (
                "A sibling composite foreign key in the same file can cover a single-column reference to the same parent. "
                "An explicit target must pair the organization_id columns, and when both targets list their columns, the child's reference must map to the same parent column."
            ),
            "The position check requires explicit two-column lists containing the child's organization_id and the parent's organization_id and id. It does not infer the referenced primary-key order.",
            "The column name organization_id is fixed. Renamed or dropped columns, schema search paths and later migrations that replace the constraint are not evaluated.",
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
            "composite-set-null-without-column-list": RuleExample(
                title="Composite ON DELETE SET NULL without a column list also nulls organization_id",
                outcome=ExampleOutcome.MATCH,
                files={
                    "migrations/001_templates.sql": "-- migrate:up\n"
                    "CREATE TABLE template (id UUID PRIMARY KEY, organization_id UUID NOT NULL, UNIQUE (organization_id, id));\n"
                    "CREATE TABLE template_default (\n"
                    "  organization_id UUID NOT NULL,\n"
                    "  template_id UUID,\n"
                    "  FOREIGN KEY (organization_id, template_id)\n"
                    "    REFERENCES template (organization_id, id)\n"
                    "    ON DELETE SET NULL\n"
                    ");\n"
                },
                focus_path="migrations/001_templates.sql",
                expected_count=1,
                public=True,
                scenario="composite-set-null",
            ),
            "composite-set-null-with-column-list": RuleExample(
                title="Composite ON DELETE SET NULL restricts nulling to the non-organization column",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "migrations/001_templates.sql": "-- migrate:up\n"
                    "CREATE TABLE template (id UUID PRIMARY KEY, organization_id UUID NOT NULL, UNIQUE (organization_id, id));\n"
                    "CREATE TABLE template_default (\n"
                    "  organization_id UUID NOT NULL,\n"
                    "  template_id UUID,\n"
                    "  FOREIGN KEY (organization_id, template_id)\n"
                    "    REFERENCES template (organization_id, id)\n"
                    "    ON DELETE SET NULL (template_id)\n"
                    ");\n"
                },
                focus_path="migrations/001_templates.sql",
                expected_count=0,
                public=True,
                scenario="composite-set-null",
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
        temp_tables: set[str] = set()
        for fact in facts:
            table_key = relation_key(fact.table)
            if fact.temporary:
                temp_tables.add(table_key)
            findings.extend(
                _table_fk_findings(
                    path,
                    source,
                    fact,
                    facts,
                    code=self.code,
                    org_tables=org_tables,
                    is_temp=table_key in temp_tables,
                    declared=table_key in org_tables.declared,
                )
            )
        return findings


def _table_fk_findings(
    path: Path,
    source: str,
    fact: TableFacts,
    facts: tuple[TableFacts, ...],
    *,
    code: str,
    org_tables: OrgTables,
    is_temp: bool,
    declared: bool,
) -> list[Diagnostic]:
    findings: list[Diagnostic] = []
    name = relation_name(fact.table)
    for key in fact.foreign_keys:
        target = relation_name(key.target)
        location = source_location(source, key.start)
        if not is_temp:
            findings.extend(
                Diagnostic(
                    path,
                    location.line,
                    location.column,
                    code,
                    _unsafe_set_action_message(name, target, key, action),
                    DefaultLevel.WARNING,
                )
                for action in _unsafe_org_set_actions(key)
            )
        if (
            declared
            and relation_key(key.target) in org_tables.keyed
            and (finding := _org_scope_finding(key, fact, facts)) is not None
        ):
            findings.append(Diagnostic(path, location.line, location.column, code, finding.message, finding.severity))
    return findings


def _org_scope_finding(key: ForeignKey, fact: TableFacts, facts: tuple[TableFacts, ...]) -> _ScopeFinding | None:
    name = relation_name(fact.table)
    target = relation_name(key.target)
    if _has_crossed_organization_column(key):
        return _ScopeFinding(
            f"Composite foreign key on `{name}` pairs `{ORG_COLUMN}` with `id` on `{target}`. "
            f"Put `{ORG_COLUMN}` in the same position in both column lists.",
            DefaultLevel.ERROR,
        )
    if not _is_unscoped(key, fact, facts):
        return None
    col = key.columns[0]
    if key.set_null:
        return _ScopeFinding(
            f"Foreign key `{col}` on `{name}` references organization-scoped `{target}` "
            f"by a single column with `ON DELETE SET NULL`; use a composite foreign key "
            f"(`{ORG_COLUMN}`, `{col}`) to (`{ORG_COLUMN}`, id) with `ON DELETE SET NULL ({col})` "
            f"(PostgreSQL 15+) so the parent row must belong to the same organization without "
            f"nulling `{ORG_COLUMN}`.",
            DefaultLevel.WARNING,
        )
    return _ScopeFinding(
        f"Foreign key `{col}` on `{name}` references organization-scoped "
        f"`{target}` by a single column; use a composite foreign key "
        f"(`{ORG_COLUMN}`, `{col}`) to (`{ORG_COLUMN}`, id) so the parent row "
        "must belong to the same organization.",
        DefaultLevel.ERROR,
    )


def _unsafe_org_set_actions(key: ForeignKey) -> tuple[ReferentialSetAction, ...]:
    if len(key.columns) <= 1 or ORG_COLUMN not in key.columns or all(col == ORG_COLUMN for col in key.columns):
        return ()
    return tuple(
        action
        for action in key.set_actions
        if action.event is ReferentialEvent.UPDATE or not action.columns or ORG_COLUMN in action.columns
    )


def _unsafe_set_action_message(name: str, target: str, key: ForeignKey, action: ReferentialSetAction) -> str:
    non_org_cols = tuple(dict.fromkeys(col for col in key.columns if col != ORG_COLUMN))
    non_org = ", ".join(non_org_cols)
    if action.event is ReferentialEvent.UPDATE:
        return (
            f"`ON UPDATE {action.action}` on composite foreign key on `{name}` updates `{ORG_COLUMN}` "
            f"when `{target}` changes, and PostgreSQL does not support a column list on `ON UPDATE`. "
            "Use `ON UPDATE NO ACTION`, `RESTRICT`, or `CASCADE` instead."
        )
    if not action.columns:
        return (
            f"`ON DELETE {action.action}` on composite foreign key on `{name}` omits a column list, "
            f"so deleting from `{target}` also updates `{ORG_COLUMN}` (which fails when `{ORG_COLUMN}` "
            f"is NOT NULL or clears tenant ownership). Use `ON DELETE {action.action} ({non_org})` (PostgreSQL 15+)."
        )
    remaining = tuple(dict.fromkeys(col for col in action.columns if col != ORG_COLUMN))
    suggested = ", ".join(remaining or non_org_cols)
    return (
        f"`ON DELETE {action.action}` on composite foreign key on `{name}` lists `{ORG_COLUMN}`, "
        f"so deleting from `{target}` updates `{ORG_COLUMN}` (which fails when `{ORG_COLUMN}` "
        f"is NOT NULL or clears tenant ownership). Omit `{ORG_COLUMN}` from the column list: "
        f"`ON DELETE {action.action} ({suggested})`."
    )


def _has_crossed_organization_column(key: ForeignKey) -> bool:
    return (
        len(key.columns) == len(key.referenced_columns) == len(_ORG_KEY_COLUMNS)
        and key.columns.count(ORG_COLUMN) == 1
        and set(key.referenced_columns) == _ORG_KEY_COLUMNS
        and key.columns.index(ORG_COLUMN) != key.referenced_columns.index(ORG_COLUMN)
    )


def _is_unscoped(key: ForeignKey, fact: TableFacts, facts: tuple[TableFacts, ...]) -> bool:
    if len(key.columns) != 1 or key.columns[0] == ORG_COLUMN:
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
