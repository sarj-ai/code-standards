from __future__ import annotations

from bisect import bisect_right
from collections.abc import Sequence, Set as AbstractSet
from itertools import pairwise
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
    StatementFragment,
    is_dump_file,
    is_generated_migration,
    is_postgres_migration,
    locate,
    mask_sql_literals_and_comments,
    split_statements,
)
from sarj_sql_lint.rules._constraint_analysis import (
    TableKey,
    Token,
    alter_table,
    consume,
    drop_table,
    embedded_alter_tokens,
    fresh_create_table,
    identifier,
    is_validating_add_action,
    migration_section_lines,
    sequence,
    table_actions,
    tokenize,
    top_level_tokens,
)


if TYPE_CHECKING:
    from pathlib import Path


_TABLE_CONSTRAINT_STARTS = ("CONSTRAINT", "CHECK", "FOREIGN")
_SERIAL_TYPES = ("SMALLSERIAL", "SERIAL", "BIGSERIAL", "SERIAL2", "SERIAL4", "SERIAL8")
_WORDS_BEFORE_OTHER_DEFAULTS = ("SET", "STORAGE", "COMPRESSION", "BY")
_TABLE_CONSTRAINT_MESSAGE = (
    "Add this CHECK or foreign-key constraint with `NOT VALID`, commit that "
    "migration or transaction, then run `VALIDATE CONSTRAINT` in a later one."
)
_COLUMN_CONSTRAINT_MESSAGE = (
    "This constraint inside `ADD COLUMN` makes PostgreSQL scan the existing table while it blocks reads and "
    "writes. Move it to its own `ADD CONSTRAINT ... NOT VALID` action in this `ALTER TABLE`, then run "
    "`VALIDATE CONSTRAINT` in a later migration."
)
_SAFE_BETWEEN_CREATE_AND_ALTER = frozenset({"COMMENT", "CREATE", "DROP", "GRANT", "REVOKE", "SET"})


@final
class AddConstraintRequiresNotValid(Rule):
    id = "existing-table-check-or-foreign-key-requires-not-valid"
    code = "SARJ111"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary="CHECK and foreign-key constraints added to existing PostgreSQL tables should defer validation.",
        rationale=(
            "Validating a CHECK or foreign key while adding it scans existing rows while PostgreSQL holds locks "
            "that can block writes to the altered table and, for a foreign key, the referenced table. ADD COLUMN "
            "scans them too when the column carries its own CHECK, or a default with its own foreign key."
        ),
        remediation=(
            "Add the constraint with NOT VALID and commit that migration or transaction. Validate it in a later "
            "committed migration or transaction so the lower-lock validation scan does not inherit the ADD lock. "
            "A column constraint cannot be NOT VALID, so move it into its own ADD CONSTRAINT action; the same "
            "ALTER TABLE can still add the column. If the migration can run twice, put DROP CONSTRAINT IF EXISTS "
            "before it."
        ),
        category=RuleCategory.PERFORMANCE,
        autofix=AutofixPolicy.NONE,
        aliases=(
            "add-constraint-not-valid",
            "add-constraint-requires-not-valid",
            "existing-table-check-or-fk-requires-not-valid",
        ),
        limitations=(
            "Only PostgreSQL migration files and ALTER TABLE actions that directly add CHECK or foreign-key constraints are inspected.",
            "A constraint written inside ADD COLUMN is a warning. A foreign key there is reported only when the column has a default, a serial type or a stored generated value; PostgreSQL skips the scan when every new value is NULL. A default that differs per row rewrites the table even after the constraint is moved.",
            "Foreign keys may use the referenced table's implicit primary key; NOT VALID and NOT ENFORCED constraints do not require deferred validation advice.",
            "A table is treated as fresh only after an unconditional empty CREATE TABLE in the same migration section; ambiguous or populating statements revoke that exemption.",
            "Migration sections, executing table or materialized-view creation, extensions, and existing-table column rewrites revoke earlier empty-table proofs. Relation-resolution settings revoke unqualified proofs while preserving explicit schema identity; nonexecuting DDL retains them.",
            "Validation transactions are not inferred; the diagnostic explains that VALIDATE CONSTRAINT belongs in a later committed migration or transaction.",
        ),
        examples={
            "quoted-lowercase-fresh-table": RuleExample(
                title="Quoted lowercase names retain the fresh empty-table exemption",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "supabase/migrations/001_boundary.sql": 'CREATE TABLE "users" (age integer);\nALTER TABLE users ADD CHECK (age >= 18);\n'
                },
                focus_path="supabase/migrations/001_boundary.sql",
                expected_count=0,
                public=True,
                scenario="semantic-boundary",
            ),
            "quoted-mixed-case-distinct-table": RuleExample(
                title="A mixed-case quoted name does not exempt a different existing table",
                outcome=ExampleOutcome.MATCH,
                files={
                    "supabase/migrations/001_boundary.sql": 'CREATE TABLE "Users" (age integer);\nALTER TABLE users ADD CHECK (age >= 18);\n'
                },
                focus_path="supabase/migrations/001_boundary.sql",
                expected_count=1,
                public=True,
                scenario="semantic-boundary",
            ),
            "validating-check-constraint": RuleExample(
                title="Constraint validated while it is added",
                outcome=ExampleOutcome.MATCH,
                files={
                    "supabase/migrations/001_age.sql": "ALTER TABLE public.users ADD CONSTRAINT check_age CHECK (age >= 18);\n"
                },
                focus_path="supabase/migrations/001_age.sql",
                expected_count=1,
                public=True,
            ),
            "deferred-check-validation": RuleExample(
                title="Constraint validation is deferred to a later migration",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "supabase/migrations/001_age.sql": "ALTER TABLE public.users ADD CONSTRAINT check_age CHECK (age >= 18) NOT VALID;\n",
                    "supabase/migrations/002_validate_age.sql": "ALTER TABLE public.users VALIDATE CONSTRAINT check_age;\n",
                },
                focus_path="supabase/migrations/001_age.sql",
                expected_count=0,
                public=True,
            ),
            "check-inside-added-column": RuleExample(
                title="A CHECK inside ADD COLUMN scans the existing table",
                outcome=ExampleOutcome.MATCH,
                files={
                    "supabase/migrations/001_age.sql": "ALTER TABLE public.users ADD COLUMN age integer CHECK (age >= 18);\n"
                },
                focus_path="supabase/migrations/001_age.sql",
                expected_count=1,
                public=True,
                scenario="added-column",
            ),
            "deferred-check-beside-added-column": RuleExample(
                title="The column and its deferred CHECK are added together",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "supabase/migrations/001_age.sql": "ALTER TABLE public.users\n    ADD COLUMN age integer,\n    ADD CONSTRAINT check_age CHECK (age >= 18) NOT VALID;\n",
                    "supabase/migrations/002_validate_age.sql": "ALTER TABLE public.users VALIDATE CONSTRAINT check_age;\n",
                },
                focus_path="supabase/migrations/001_age.sql",
                expected_count=0,
                public=True,
                scenario="added-column",
            ),
            "renamed-existing-relation-reuses-fresh-name": RuleExample(
                title="An existing relation cannot inherit a former fresh spelling",
                outcome=ExampleOutcome.MATCH,
                files={
                    "supabase/migrations/001_renamed.sql": "CREATE TABLE scratch (id bigint);\nALTER TABLE scratch RENAME TO scratch_empty;\nALTER TABLE old_existing RENAME TO scratch;\nALTER TABLE scratch ADD CONSTRAINT positive_id CHECK (id > 0);\n"
                },
                focus_path="supabase/migrations/001_renamed.sql",
                expected_count=1,
                public=True,
                scenario="relation-rename-ownership",
            ),
            "renamed-existing-relation-defers-validation": RuleExample(
                title="A reused relation name safely defers constraint validation",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "supabase/migrations/001_renamed.sql": "CREATE TABLE scratch (id bigint);\nALTER TABLE scratch RENAME TO scratch_empty;\nALTER TABLE old_existing RENAME TO scratch;\nALTER TABLE scratch ADD CONSTRAINT positive_id CHECK (id > 0) NOT VALID;\n"
                },
                focus_path="supabase/migrations/001_renamed.sql",
                expected_count=0,
                public=True,
                scenario="relation-rename-ownership",
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if not _may_add_constraint(source):
            return []

        source = mask_copy_input(source)
        if (
            is_dump_file(source, path)
            or is_generated_migration(path, source)
            or not is_postgres_migration(path, source)
        ):
            return []

        diags: list[Diagnostic] = []
        masked = mask_sql_literals_and_comments(source)
        fresh_tables: set[TableKey] = set()
        sections = migration_section_lines(source)
        previous_section = -1
        in_do_body = False
        for statement in split_statements(masked):
            tokens = tokenize("\n".join(fragment for _, fragment in statement))
            if not tokens:
                fresh_tables.clear()
                continue
            section = bisect_right(sections, locate(statement, tokens[0].start).line)
            if section != previous_section:
                fresh_tables.clear()
                previous_section = section

            _update_fresh_table_proof(tokens, fresh_tables)
            altered = table_actions(tokens)
            if consume(tokens, 0, "DO"):
                in_do_body = True
            if altered is None and in_do_body:
                altered = table_actions(embedded_alter_tokens(tokens))
            if consume(tokens, 0, "END"):
                in_do_body = in_do_body and len(tokens) > 1 and tokens[1].text.upper() in {"IF", "LOOP", "CASE"}
            if altered is not None:
                table, actions = altered
                diags.extend(_constraint_action_findings(actions, table, fresh_tables, statement, path, code=self.code))

        return diags


def _may_add_constraint(source: str) -> bool:
    upper = source.upper()
    return "ALTER" in upper and "ADD" in upper and ("CHECK" in upper or "REFERENCES" in upper)


def _update_fresh_table_proof(tokens: Sequence[Token], fresh_tables: set[TableKey]) -> None:
    resolution_setting = _changes_relation_resolution(tokens)
    if resolution_setting:
        fresh_tables.intersection_update({table for table in fresh_tables if len(table) > 1})
    if _revokes_freshness(tokens, fresh_tables):
        fresh_tables.clear()
    if (created := fresh_create_table(tokens)) is not None:
        fresh_tables.add(created)
        return
    if (altered := alter_table(tokens)) is not None:
        table, _, can_attach_existing_rows, renamed_to = altered
        _update_fresh_tables_after_alter(
            fresh_tables, table, renamed_to=renamed_to, can_attach_existing_rows=can_attach_existing_rows
        )
        return
    if (dropped := drop_table(tokens)) is not None:
        fresh_tables.discard(dropped)
        return
    if tokens[0].text.upper() not in _SAFE_BETWEEN_CREATE_AND_ALTER and not resolution_setting:
        fresh_tables.clear()


def _changes_relation_resolution(tokens: Sequence[Token]) -> bool:
    if consume(tokens, 0, "SET") or consume(tokens, 0, "RESET"):
        cursor = 1
        if consume(tokens, cursor, "LOCAL") or consume(tokens, cursor, "SESSION"):
            cursor += 1
        setting = identifier(tokens, cursor)
        if setting is not None and setting[0][0].casefold() in {
            "search_path",
            "schema",
            "role",
            "authorization",
            "session_authorization",
            "all",
        }:
            return True
    return False


def _revokes_freshness(tokens: Sequence[Token], fresh_tables: AbstractSet[TableKey]) -> bool:
    if consume(tokens, 0, "CREATE"):
        return _creation_executes_query(tokens)
    altered = table_actions(tokens)
    return (
        altered is not None
        and altered[0] not in fresh_tables
        and any(_rewrites_existing_column(action) for action in altered[1])
    )


def _creation_executes_query(tokens: Sequence[Token]) -> bool:
    if consume(tokens, 1, "EXTENSION"):
        return True
    top = top_level_tokens(tokens)
    if not any(consume(top, cursor, "AS") for cursor in range(len(top))):
        return False
    if any(sequence(top, cursor, ("WITH", "NO", "DATA")) for cursor in range(len(top))):
        return False
    return any(consume(top, cursor, kind) for cursor in range(1, len(top)) for kind in ("TABLE", "MATERIALIZED"))


def _rewrites_existing_column(action: Sequence[Token]) -> bool:
    if consume(action, 0, "ALTER"):
        cursor = 2 if consume(action, 1, "COLUMN") else 1
        column = identifier(action, cursor)
        return column is not None and (
            consume(action, column[1], "TYPE") or sequence(action, column[1], ("SET", "DATA", "TYPE"))
        )
    if not consume(action, 0, "ADD"):
        return False
    top = top_level_tokens(action)
    return any(consume(top, cursor, word) for cursor in range(len(top)) for word in ("DEFAULT", "GENERATED"))


def _update_fresh_tables_after_alter(
    fresh_tables: set[TableKey],
    table: TableKey,
    *,
    renamed_to: TableKey | None,
    can_attach_existing_rows: bool,
) -> None:
    if renamed_to is not None and table in fresh_tables:
        fresh_tables.discard(table)
        fresh_tables.add(renamed_to)
    if can_attach_existing_rows:
        fresh_tables.discard(table)


def _constraint_action_findings(
    actions: Sequence[list[Token]],
    table: TableKey,
    fresh_tables: AbstractSet[TableKey],
    statement: list[StatementFragment],
    path: Path,
    *,
    code: str,
) -> list[Diagnostic]:
    if table in fresh_tables:
        return []
    diags: list[Diagnostic] = []
    for action in actions:
        if is_validating_add_action(action):
            if _action_skips_validation(action):
                continue
            offset, message, severity = action[0].start, _TABLE_CONSTRAINT_MESSAGE, DefaultLevel.ERROR
        elif (constraint := _scanning_column_constraint(action)) is not None:
            offset, message, severity = constraint.start, _COLUMN_CONSTRAINT_MESSAGE, DefaultLevel.WARNING
        else:
            continue
        location = locate(statement, offset)
        diags.append(Diagnostic(path, location.line, location.column, code, message, severity=severity))
    return diags


def _scanning_column_constraint(action: Sequence[Token]) -> Token | None:
    if not consume(action, 0, "ADD") or any(consume(action, 1, word) for word in _TABLE_CONSTRAINT_STARTS):
        return None
    cursor = 2 if consume(action, 1, "COLUMN") else 1
    if sequence(action, cursor, ("IF", "NOT", "EXISTS")):
        cursor += 3
    top = top_level_tokens(action[cursor + 1 :])
    has_values = _fills_existing_rows(top)
    starts = [index for index in range(len(top)) if consume(top, index, "CHECK") or consume(top, index, "REFERENCES")]
    for start, end in pairwise([*starts, len(top)]):
        scans = has_values or consume(top, start, "CHECK")
        if scans and not any(sequence(top[:end], index, ("NOT", "ENFORCED")) for index in range(start, end)):
            return top[start]
    return None


def _fills_existing_rows(definition: Sequence[Token]) -> bool:
    return any(consume(definition, 0, word) for word in _SERIAL_TYPES) or any(
        consume(definition, index, "STORED")
        or (
            consume(definition, index, "DEFAULT")
            and not any(consume(definition, index - 1, word) for word in _WORDS_BEFORE_OTHER_DEFAULTS)
        )
        for index in range(1, len(definition))
    )


def _action_skips_validation(action: Sequence[Token]) -> bool:
    depth = 0
    for index, token in enumerate(action[:-1]):
        if token.text == "(":
            depth += 1
            continue
        if token.text == ")":
            depth -= 1
            continue
        if depth == 0 and token.text.upper() == "NOT" and action[index + 1].text.upper() in {"VALID", "ENFORCED"}:
            return True
    return False
