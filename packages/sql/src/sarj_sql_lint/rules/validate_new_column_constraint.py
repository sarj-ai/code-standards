from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache
from operator import attrgetter
import re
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
    dollar_quoted_spans,
    is_dump_file,
    is_generated_migration,
    is_postgres_migration,
    mask_sql_comments,
    mask_sql_literals_and_comments,
    source_location,
)
from sarj_sql_lint.rules._constraint_analysis import (
    Token,
    consume,
    identifier,
    matching_paren,
    sequence,
    table_actions,
    tokenize,
    top_level_tokens,
    valid_identifier_list,
)
from sarj_sql_lint.rules._later_checks import is_rollback
from sarj_sql_lint.rules._org_schema import (
    is_authored_migration,
    relation_key,
    relation_name,
    sibling_migrations,
)
from sarj_sql_lint.rules.require_fk_index import up_statements


if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Mapping, Sequence
    from pathlib import Path


_RELEVANT_STMT = re.compile(
    r"\b(?:(?:ALTER|DROP)\s+TABLE|CREATE\s+(?:(?:GLOBAL|LOCAL|TEMP|TEMPORARY|UNLOGGED)\s+)*TABLE"
    r"|ALTER\s+SCHEMA|SET\s+(?:(?:LOCAL|SESSION)\s+)?(?:SEARCH_PATH|SCHEMA))\b",
    re.IGNORECASE,
)
_LATER_STMT = re.compile(
    r"\b(?:(?:ALTER|DROP)\s+TABLE|ALTER\s+SCHEMA|SET\s+(?:(?:LOCAL|SESSION)\s+)?(?:SEARCH_PATH|SCHEMA))\b",
    re.IGNORECASE,
)
_NOT_VALID_WORDS = re.compile(r"\bNOT\s+VALID\b", re.IGNORECASE)
_SET_CONFIG_SEARCH_PATH = re.compile(r"\bset_config\s*\(\s*'search_path'", re.IGNORECASE)
_ALTER_SCHEMA_FAST = re.compile(r"\balter\s+schema\b", re.IGNORECASE)
_DO_PREFIX = re.compile(r"""\bDO(?:\s+LANGUAGE\s+(?:'[^']*'|"[^"]*"|\w+))?\s*$""", re.IGNORECASE)
_DOLLAR_TAG = re.compile(r"\$[A-Za-z_0-9]*\$")
_SIMPLE_LITERAL = re.compile(r"\s*(?P<lit>'(?:[^']|'')*'|-?\d+(?:\.\d+)?|\b(?:TRUE|FALSE)\b)\s*", re.IGNORECASE)
_NON_NEWLINE = re.compile(r"[^\r\n]")
_SERIAL_TYPES = frozenset({"SMALLSERIAL", "SERIAL", "BIGSERIAL", "SERIAL2", "SERIAL4", "SERIAL8"})
_NON_VALUE_DEFAULTS = frozenset({"SET", "STORAGE", "COMPRESSION", "BY"})
_NON_COLUMN_ADD_STARTS = frozenset({"CONSTRAINT", "CHECK", "FOREIGN", "PRIMARY", "UNIQUE", "EXCLUDE", "NOT"})
_CHECK_OPEN_INDEX = 1
_FK_OPEN_INDEX = 2
_MAX_CREATE_TABLE_MODIFIERS = 4
_DEFAULT_KEYWORD_LEN = len("DEFAULT")
_SQL_KEYWORDS = frozenset(
    {
        "ALL",
        "AND",
        "ANY",
        "ARRAY",
        "AS",
        "BETWEEN",
        "CASE",
        "CAST",
        "CHECK",
        "COLLATE",
        "CURRENT_DATE",
        "CURRENT_TIME",
        "CURRENT_TIMESTAMP",
        "DEFAULT",
        "DISTINCT",
        "ELSE",
        "END",
        "EXISTS",
        "EXTRACT",
        "FALSE",
        "FOR",
        "FROM",
        "ILIKE",
        "IN",
        "IS",
        "ISNULL",
        "LIKE",
        "NOT",
        "NOTNULL",
        "NULL",
        "OR",
        "SIMILAR",
        "SOME",
        "THEN",
        "TO",
        "TRUE",
        "UNKNOWN",
        "WHEN",
    }
)


class _NullOutcome(StrEnum):
    PROVEN_TRUE = "true"
    SAFE = "safe"
    MAY_FAIL = "may_fail"


class _LaterEventKind(StrEnum):
    SCHEMA_RENAME = "schema_rename"
    RESOLUTION_CHANGE = "resolution_change"
    DROP_TABLE = "drop_table"
    ALTER_TABLE = "alter_table"


@dataclass(frozen=True, slots=True)
class _AddedColumn:
    has_value: bool
    literal_default: str | None


@dataclass(frozen=True, slots=True)
class _ParsedColumn:
    name: str
    has_value: bool
    literal_default: str | None


@dataclass(frozen=True, slots=True)
class _RenamePair:
    old_name: str
    new_name: str


@dataclass(frozen=True, slots=True)
class _SingleIdent:
    name: str
    end: int


@dataclass(frozen=True, slots=True)
class _ForwardStatement:
    offset: int
    tokens: tuple[Token, ...]


@dataclass(frozen=True, slots=True)
class _DoBlockBody:
    start: int
    text: str


@dataclass(slots=True)
class _PendingConstraint:
    table: str
    name: str
    columns: tuple[str, ...]
    offset: int
    unqualified_table: bool


@dataclass(frozen=True, slots=True)
class _NotValidConstraint:
    name: str
    columns: tuple[str, ...]
    check_condition: tuple[Token, ...]
    is_not_null_constraint: bool
    is_match_full_fk: bool


@dataclass(frozen=True, slots=True)
class _LaterEvent:
    kind: _LaterEventKind
    tables: tuple[tuple[str, ...], ...]
    actions: tuple[tuple[Token, ...], ...]
    schema_rename: _RenamePair | None


@dataclass(frozen=True, slots=True)
class _LaterFileSummary:
    has_set_config_search_path: bool
    events: tuple[_LaterEvent, ...]


@final
class ValidateNewColumnConstraint(Rule):
    id = "validate-new-column-constraint"
    code = "SARJ151"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Validate NOT VALID constraints added for new columns in PostgreSQL migrations.",
        rationale=(
            "Adding a CHECK or foreign-key constraint with NOT VALID avoids scanning the table under an "
            "ACCESS EXCLUSIVE lock, but leaving the constraint unvalidated keeps pg_constraint.convalidated false "
            "indefinitely. PostgreSQL's planner cannot use unvalidated constraints for constraint exclusion or to "
            "prove IS NOT NULL, and forgetting the follow-up VALIDATE CONSTRAINT leaves permanent migration debt."
        ),
        remediation=(
            "Run ALTER TABLE ... VALIDATE CONSTRAINT <name> in a separate committed transaction under "
            "`-- migrate:up transaction:false` (after committing the ADD COLUMN and ADD CONSTRAINT ... NOT VALID "
            "transaction) or in a later migration file. Name the constraint explicitly so VALIDATE CONSTRAINT "
            "can target it."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks forward sections of authored PostgreSQL migrations; dumps, generated migrations, down sections, test/fixture directories, and COPY input are excluded.",
            "Only flags NOT VALID CHECK, foreign-key, or NOT NULL constraints that reference a column added to an existing table in the same migration. Retrospective NOT VALID constraints on pre-existing columns are excluded because validating them requires verifying live rows first.",
            "Exempts constraints on tables created in the same migration (excluding TEMP tables), NOT ENFORCED constraints, MATCH FULL foreign keys on newly added nullable columns without defaults, and NOT NULL or CHECK constraints that reject NULL on newly added nullable columns without defaults (which require a separate backfill before validation).",
            "A later VALIDATE CONSTRAINT, DROP CONSTRAINT, DROP COLUMN (for any referenced column), or DROP TABLE in the same migration or a later migration under the same migrations directory resolves the finding. Table renames, SET SCHEMA, ALTER SCHEMA RENAME TO, RENAME CONSTRAINT, and RENAME COLUMN are followed; search_path changes cause abstention on affected tables.",
        ),
        examples={
            "unvalidated-new-column-check": RuleExample(
                title="A NOT VALID constraint on a newly added column is never validated",
                outcome=ExampleOutcome.MATCH,
                files={
                    "migrations/002_add_status.sql": (
                        "-- migrate:up\n"
                        "ALTER TABLE account\n"
                        "  ADD COLUMN status TEXT NOT NULL DEFAULT 'active',\n"
                        "  ADD CONSTRAINT account_status_check CHECK (status IN ('active', 'closed')) NOT VALID;\n"
                    )
                },
                focus_path="migrations/002_add_status.sql",
                expected_count=1,
                public=True,
                scenario="new-column-not-valid",
            ),
            "validated-in-separate-transaction": RuleExample(
                title="Validating the constraint in a second committed transaction satisfies the rule",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "migrations/002_add_status.sql": (
                        "-- migrate:up transaction:false\n"
                        "BEGIN;\n"
                        "ALTER TABLE account\n"
                        "  ADD COLUMN status TEXT NOT NULL DEFAULT 'active',\n"
                        "  ADD CONSTRAINT account_status_check CHECK (status IN ('active', 'closed')) NOT VALID;\n"
                        "COMMIT;\n"
                        "BEGIN;\n"
                        "ALTER TABLE account VALIDATE CONSTRAINT account_status_check;\n"
                        "COMMIT;\n"
                    )
                },
                focus_path="migrations/002_add_status.sql",
                expected_count=0,
                public=True,
                scenario="new-column-not-valid",
            ),
            "validated-in-later-migration": RuleExample(
                title="Validating the constraint in a later migration file satisfies the rule",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "supabase/migrations/002_add_status.sql": (
                        "ALTER TABLE account\n"
                        "  ADD COLUMN status TEXT NOT NULL DEFAULT 'active',\n"
                        "  ADD CONSTRAINT account_status_check CHECK (status IN ('active', 'closed')) NOT VALID;\n"
                    ),
                    "supabase/migrations/003_validate_status.sql": (
                        "ALTER TABLE account VALIDATE CONSTRAINT account_status_check;\n"
                    ),
                },
                focus_path="supabase/migrations/002_add_status.sql",
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if _NOT_VALID_WORDS.search(source) is None or not is_authored_migration(path, source):
            return []
        cleaned = mask_copy_input(source)
        pending = _collect_unvalidated_in_file(path, cleaned)
        if not pending:
            return []
        unresolved = _resolve_in_later_migrations(path, pending)
        return [_to_diagnostic(path, cleaned, item, self.code) for item in unresolved]


def _collect_unvalidated_in_file(path: Path, source: str) -> list[_PendingConstraint]:
    uncommented = mask_sql_comments(source)
    fresh_tables: set[str] = set()
    added_columns: dict[str, dict[str, _AddedColumn]] = {}
    pending: list[_PendingConstraint] = []
    resolution_changed = _has_live_set_config_search_path(path, source, uncommented)
    for stmt in _executed_forward_statements(path, source, _RELEVANT_STMT):
        tokens = stmt.tokens
        if _is_schema_rename(tokens) is not None or _is_resolution_change_stmt(tokens):
            pending = _handle_in_file_resolution(
                tokens, fresh_tables=fresh_tables, added_columns=added_columns, pending=pending
            )
            resolution_changed = resolution_changed or _is_resolution_change_stmt(tokens)
            continue
        if (created := _created_permanent_table(tokens)) is not None:
            fresh_tables.add(created)
            continue
        if dropped := _dropped_tables(tokens):
            pending = _drop_in_file_tables(
                dropped, fresh_tables=fresh_tables, added_columns=added_columns, pending=pending
            )
            continue
        if (altered := table_actions(tokens)) is None:
            continue
        pending = _apply_alter_in_file(
            target=altered[0],
            actions=altered[1],
            stmt_base=stmt.offset - tokens[0].start,
            uncommented=uncommented,
            resolution_changed=resolution_changed,
            fresh_tables=fresh_tables,
            added_columns=added_columns,
            pending=pending,
        )
    return pending


def _handle_in_file_resolution(
    tokens: Sequence[Token],
    *,
    fresh_tables: set[str],
    added_columns: dict[str, dict[str, _AddedColumn]],
    pending: Sequence[_PendingConstraint],
) -> list[_PendingConstraint]:
    if (schema_rename := _is_schema_rename(tokens)) is not None:
        _apply_schema_rename_state(
            schema_rename, fresh_tables=fresh_tables, added_columns=added_columns, pending=pending
        )
        return list(pending)
    fresh_tables.intersection_update({table for table in fresh_tables if not table.startswith("public.")})
    return [item for item in pending if not item.unqualified_table]


def _drop_in_file_tables(
    dropped: Sequence[tuple[str, ...]],
    *,
    fresh_tables: set[str],
    added_columns: dict[str, dict[str, _AddedColumn]],
    pending: Sequence[_PendingConstraint],
) -> list[_PendingConstraint]:
    keys = {relation_key(table) for table in dropped}
    for key in keys:
        fresh_tables.discard(key)
        added_columns.pop(key, None)
    return [item for item in pending if item.table not in keys]


def _apply_alter_in_file(
    *,
    target: tuple[str, ...],
    actions: Sequence[Sequence[Token]],
    stmt_base: int,
    uncommented: str,
    resolution_changed: bool,
    fresh_tables: set[str],
    added_columns: dict[str, dict[str, _AddedColumn]],
    pending: list[_PendingConstraint],
) -> list[_PendingConstraint]:
    table = relation_key(target)
    unqualified = len(target) == 1
    table_cols = added_columns.setdefault(table, {})
    for action in actions:
        if (added := _parse_added_column(action, stmt_base=stmt_base, uncommented=uncommented)) is not None:
            table_cols[added.name] = _AddedColumn(has_value=added.has_value, literal_default=added.literal_default)
    pending = _apply_drops(table, actions, pending)
    if table not in fresh_tables and table_cols and not (resolution_changed and unqualified):
        table_basename = relation_name(target)
        for action in actions:
            if (
                found := _new_column_not_valid_constraint(
                    action,
                    table_cols,
                    table_basename=table_basename,
                    stmt_base=stmt_base,
                    uncommented=uncommented,
                )
            ) is not None:
                pending.append(
                    _PendingConstraint(
                        table=table,
                        name=found.name,
                        columns=found.columns,
                        offset=stmt_base + action[0].start,
                        unqualified_table=unqualified,
                    )
                )
    pending = _apply_validations(table, actions, pending)
    _apply_renames(table, actions, fresh_tables=fresh_tables, added_columns=added_columns, pending=pending)
    return pending


def _resolve_in_later_migrations(path: Path, pending: Sequence[_PendingConstraint]) -> list[_PendingConstraint]:
    remaining = list(pending)
    for version in sibling_migrations(path).later_versions:
        if not remaining:
            break
        try:
            raw_source = version.path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if (
            not _may_affect_pending(raw_source, remaining)
            or is_dump_file(raw_source, version.path)
            or is_generated_migration(version.path, raw_source)
            or not is_postgres_migration(version.path, raw_source)
        ):
            continue
        summary = _parse_later_file_cached(version.path, version.ctime_ns, version.mtime_ns)
        remaining = _apply_later_summary(summary, remaining)
    return remaining


def _may_affect_pending(raw_source: str, pending: Sequence[_PendingConstraint]) -> bool:
    if _ALTER_SCHEMA_FAST.search(raw_source) is not None:
        return True
    folded = raw_source.lower()
    if "table" not in folded:
        return False
    return any(
        item.table.rpartition(".")[2].lower() in folded or (item.name and item.name.lower() in folded)
        for item in pending
    )


@lru_cache(maxsize=512)
def _parse_later_file_cached(path: Path, _ctime_ns: int, _mtime_ns: int) -> _LaterFileSummary:
    try:
        raw_source = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return _LaterFileSummary(has_set_config_search_path=False, events=())
    cleaned = mask_copy_input(raw_source)
    has_set_config = _has_live_set_config_search_path(path, cleaned, mask_sql_comments(cleaned))
    events: list[_LaterEvent] = []
    for stmt in _executed_forward_statements(path, cleaned, _LATER_STMT):
        tokens = stmt.tokens
        if (schema_rename := _is_schema_rename(tokens)) is not None:
            events.append(_LaterEvent(_LaterEventKind.SCHEMA_RENAME, (), (), schema_rename))
        elif _is_resolution_change_stmt(tokens):
            events.append(_LaterEvent(_LaterEventKind.RESOLUTION_CHANGE, (), (), None))
        elif dropped := _dropped_tables(tokens):
            events.append(_LaterEvent(_LaterEventKind.DROP_TABLE, dropped, (), None))
        elif (altered := table_actions(tokens)) is not None:
            events.append(
                _LaterEvent(_LaterEventKind.ALTER_TABLE, (altered[0],), tuple(tuple(a) for a in altered[1]), None)
            )
    return _LaterFileSummary(has_set_config_search_path=has_set_config, events=tuple(events))


def _apply_later_summary(summary: _LaterFileSummary, pending: Sequence[_PendingConstraint]) -> list[_PendingConstraint]:
    remaining = list(pending)
    resolution_changed = summary.has_set_config_search_path
    for event in summary.events:
        if event.kind is _LaterEventKind.SCHEMA_RENAME and event.schema_rename is not None:
            _apply_schema_rename_state(event.schema_rename, fresh_tables=None, added_columns=None, pending=remaining)
        elif event.kind is _LaterEventKind.RESOLUTION_CHANGE:
            resolution_changed = True
        elif event.kind is _LaterEventKind.DROP_TABLE:
            remaining = _drop_table_pending(remaining, event.tables, resolution_changed=resolution_changed)
        elif event.kind is _LaterEventKind.ALTER_TABLE and event.tables:
            remaining = _apply_later_alter(
                event.tables[0], event.actions, remaining, resolution_changed=resolution_changed
            )
    return remaining


def _drop_table_pending(
    pending: Sequence[_PendingConstraint],
    dropped: Sequence[tuple[str, ...]],
    *,
    resolution_changed: bool,
) -> list[_PendingConstraint]:
    keys = {relation_key(table) for table in dropped}
    basenames = {relation_name(table) for table in dropped}
    return [
        item
        for item in pending
        if item.table not in keys and not (resolution_changed and item.table.rpartition(".")[2] in basenames)
    ]


def _apply_later_alter(
    target: tuple[str, ...],
    actions: Sequence[Sequence[Token]],
    pending: Sequence[_PendingConstraint],
    *,
    resolution_changed: bool,
) -> list[_PendingConstraint]:
    if resolution_changed:
        basename = relation_name(target)
        return [item for item in pending if item.table.rpartition(".")[2] != basename]
    table = relation_key(target)
    remaining = _apply_drops(table, actions, pending)
    remaining = _apply_validations(table, actions, remaining)
    _apply_renames(table, actions, fresh_tables=None, added_columns=None, pending=remaining)
    return remaining


def _executed_forward_statements(path: Path, source: str, pattern: re.Pattern[str]) -> list[_ForwardStatement]:
    top_level_source = _blank_dollar_quoted_spans(source)
    statements: list[_ForwardStatement] = [
        _ForwardStatement(offset=offset, tokens=tuple(tokens))
        for offset, tokens in up_statements(top_level_source, pattern, mask_dollar_literals=True)
        if not is_rollback(path, source, offset)
    ]
    for block in _do_block_bodies(source):
        if is_rollback(path, source, block.start) or pattern.search(block.text) is None:
            continue
        statements.extend(_plpgsql_body_statements(block.text, block.start, pattern))
    statements.sort(key=attrgetter("offset"))
    return statements


def _blank_dollar_quoted_spans(source: str) -> str:
    spans = dollar_quoted_spans(source)
    if not spans:
        return source
    chars = list(source)
    for start, end in spans:
        chars[start:end] = _NON_NEWLINE.sub(" ", source[start:end])
    return "".join(chars)


def _do_block_bodies(source: str) -> Iterator[_DoBlockBody]:
    spans = dollar_quoted_spans(source)
    if not spans:
        return
    masked = mask_sql_literals_and_comments(source, mask_dollar_literals=True)
    for start, end in spans:
        if _DO_PREFIX.search(masked[:start]) is None or (tag := _DOLLAR_TAG.match(source, start)) is None:
            continue
        tag_len = len(tag.group(0))
        if end - start >= tag_len * 2:
            yield _DoBlockBody(start=start + tag_len, text=source[start + tag_len : end - tag_len])


def _plpgsql_body_statements(body: str, base_offset: int, pattern: re.Pattern[str]) -> Iterator[_ForwardStatement]:
    masked = mask_sql_literals_and_comments(body, mask_dollar_literals=True)
    pos = 0
    for semi in re.finditer(r";", masked):
        chunk = masked[pos : semi.start()]
        if pattern.search(chunk) is not None and (tokens := tokenize(chunk)) is not None:
            trimmed = _trim_plpgsql_prefix(tokens)
            if trimmed:
                yield _ForwardStatement(offset=base_offset + pos + trimmed[0].start, tokens=tuple(trimmed))
        pos = semi.end()


def _trim_plpgsql_prefix(tokens: list[Token]) -> list[Token]:
    depth = 0
    for index, token in enumerate(tokens):
        if token.text == "(":
            depth += 1
        elif token.text == ")":
            depth -= 1
        elif (
            depth == 0
            and _starts_ddl(tokens, index)
            and (index == 0 or tokens[index - 1].text.upper() in {"BEGIN", "THEN", "ELSE", "LOOP", "DECLARE"})
        ):
            return tokens[index:]
    return tokens


def _starts_ddl(tokens: Sequence[Token], index: int) -> bool:
    return (
        sequence(tokens, index, ("ALTER", "TABLE"))
        or sequence(tokens, index, ("DROP", "TABLE"))
        or sequence(tokens, index, ("ALTER", "SCHEMA"))
        or (
            consume(tokens, index, "CREATE")
            and any(consume(tokens, index + k, "TABLE") for k in range(1, _MAX_CREATE_TABLE_MODIFIERS))
        )
        or (consume(tokens, index, "SET") and index + 1 < len(tokens))
    )


def _has_live_set_config_search_path(path: Path, source: str, uncommented: str) -> bool:
    return any(not is_rollback(path, source, match.start()) for match in _SET_CONFIG_SEARCH_PATH.finditer(uncommented))


def _is_resolution_change_stmt(tokens: Sequence[Token]) -> bool:
    if sequence(tokens, 0, ("ALTER", "SCHEMA")) and _is_schema_rename(tokens) is None:
        return True
    if not consume(tokens, 0, "SET"):
        return False
    cursor = 2 if consume(tokens, 1, "LOCAL") or consume(tokens, 1, "SESSION") else 1
    return consume(tokens, cursor, "SEARCH_PATH") or consume(tokens, cursor, "SCHEMA")


def _is_schema_rename(tokens: Sequence[Token]) -> _RenamePair | None:
    if (
        not sequence(tokens, 0, ("ALTER", "SCHEMA"))
        or (old := _single_ident(tokens, 2)) is None
        or not sequence(tokens, old.end, ("RENAME", "TO"))
        or (new := _single_ident(tokens, old.end + 2)) is None
    ):
        return None
    return _RenamePair(old_name=old.name, new_name=new.name)


def _apply_schema_rename_state(
    renamed: _RenamePair,
    *,
    fresh_tables: set[str] | None,
    added_columns: dict[str, dict[str, _AddedColumn]] | None,
    pending: Sequence[_PendingConstraint],
) -> None:
    old_prefix = f"{renamed.old_name}."
    new_prefix = f"{renamed.new_name}."
    for item in pending:
        if item.table.startswith(old_prefix):
            item.table = new_prefix + item.table.removeprefix(old_prefix)
    if fresh_tables is not None:
        moved = {table for table in fresh_tables if table.startswith(old_prefix)}
        for table in moved:
            fresh_tables.discard(table)
            fresh_tables.add(new_prefix + table.removeprefix(old_prefix))
    if added_columns is not None:
        for table in [key for key in added_columns if key.startswith(old_prefix)]:
            added_columns[new_prefix + table.removeprefix(old_prefix)] = added_columns.pop(table)


def _apply_drops(
    table: str, actions: Sequence[Sequence[Token]], pending: Sequence[_PendingConstraint]
) -> list[_PendingConstraint]:
    dropped_constraints = {name for action in actions if (name := _dropped_constraint_name(action)) is not None}
    dropped_columns = {col for action in actions if (col := _dropped_column_name(action)) is not None}
    if not dropped_constraints and not dropped_columns:
        return list(pending)
    return [
        item
        for item in pending
        if item.table != table
        or (
            not _matches_constraint_name(item, dropped_constraints)
            and not any(col in dropped_columns for col in item.columns)
        )
    ]


def _apply_validations(
    table: str, actions: Sequence[Sequence[Token]], pending: Sequence[_PendingConstraint]
) -> list[_PendingConstraint]:
    validated = {name for action in actions if (name := _validated_constraint_name(action)) is not None}
    if not validated:
        return list(pending)
    return [item for item in pending if item.table != table or not _matches_constraint_name(item, validated)]


def _matches_constraint_name(item: _PendingConstraint, names: Collection[str]) -> bool:
    if item.name:
        return item.name in names
    prefix = f"{item.table.rpartition('.')[2]}_"
    return any(name.startswith(prefix) for name in names)


def _apply_renames(
    table: str,
    actions: Sequence[Sequence[Token]],
    *,
    fresh_tables: set[str] | None,
    added_columns: dict[str, dict[str, _AddedColumn]] | None,
    pending: Sequence[_PendingConstraint],
) -> None:
    for action in actions:
        if (renamed_c := _renamed_constraint(action)) is not None:
            _rename_constraint_in_pending(table, renamed_c, pending)
        elif (renamed_col := _renamed_column(action)) is not None:
            _rename_column_state(table, renamed_col, added_columns=added_columns, pending=pending)
        elif (new_table := _renamed_table(table, action)) is not None:
            _rename_table_state(
                old_table=table,
                new_table=new_table,
                fresh_tables=fresh_tables,
                added_columns=added_columns,
                pending=pending,
            )
            table = new_table


def _rename_constraint_in_pending(table: str, renamed: _RenamePair, pending: Sequence[_PendingConstraint]) -> None:
    prefix = f"{table.rpartition('.')[2]}_"
    for item in pending:
        if item.table == table and (
            item.name == renamed.old_name or (not item.name and renamed.old_name.startswith(prefix))
        ):
            item.name = renamed.new_name


def _rename_column_state(
    table: str,
    renamed: _RenamePair,
    *,
    added_columns: Mapping[str, dict[str, _AddedColumn]] | None,
    pending: Sequence[_PendingConstraint],
) -> None:
    if added_columns is not None and table in added_columns and renamed.old_name in added_columns[table]:
        added_columns[table][renamed.new_name] = added_columns[table].pop(renamed.old_name)
    for item in pending:
        if item.table == table and renamed.old_name in item.columns:
            item.columns = tuple(renamed.new_name if col == renamed.old_name else col for col in item.columns)


def _rename_table_state(
    *,
    old_table: str,
    new_table: str,
    fresh_tables: set[str] | None,
    added_columns: dict[str, dict[str, _AddedColumn]] | None,
    pending: Sequence[_PendingConstraint],
) -> None:
    for item in pending:
        if item.table == old_table:
            item.table = new_table
    if fresh_tables is not None and old_table in fresh_tables:
        fresh_tables.discard(old_table)
        fresh_tables.add(new_table)
    if added_columns is not None and old_table in added_columns:
        added_columns[new_table] = added_columns.pop(old_table)


def _new_column_not_valid_constraint(
    action: Sequence[Token],
    table_cols: Mapping[str, _AddedColumn],
    *,
    table_basename: str,
    stmt_base: int,
    uncommented: str,
) -> _NotValidConstraint | None:
    if (parsed := _parse_not_valid_constraint(action, table_basename=table_basename)) is None:
        return None
    matched_new = tuple(col for col in parsed.columns if col in table_cols)
    if not matched_new:
        return None
    nullable_new = frozenset(col for col in matched_new if not table_cols[col].has_value)
    if nullable_new and (
        parsed.is_not_null_constraint
        or parsed.is_match_full_fk
        or (
            bool(parsed.check_condition)
            and _evaluate_check_under_new_nulls(
                parsed.check_condition,
                nullable_new=nullable_new,
                table_cols=table_cols,
                stmt_base=stmt_base,
                uncommented=uncommented,
            )
            is _NullOutcome.MAY_FAIL
        )
    ):
        return None
    return parsed


def _parse_not_valid_constraint(action: Sequence[Token], *, table_basename: str) -> _NotValidConstraint | None:
    if not consume(action, 0, "ADD"):
        return None
    name, cursor = "", 1
    if consume(action, 1, "CONSTRAINT"):
        if (parsed := _single_ident(action, 2)) is None:
            return None
        name, cursor = parsed.name, parsed.end
    body = action[cursor:]
    if not _is_not_valid_and_enforced(body):
        return None
    if consume(body, 0, "CHECK"):
        return _parse_check_constraint(name, body, table_basename=table_basename)
    if sequence(body, 0, ("FOREIGN", "KEY")):
        return _parse_fk_constraint(name, body)
    if sequence(body, 0, ("NOT", "NULL")) and (col := _single_ident(body, 2)) is not None:
        return _NotValidConstraint(
            name=name,
            columns=(col.name,),
            check_condition=(),
            is_not_null_constraint=True,
            is_match_full_fk=False,
        )
    return None


def _is_not_valid_and_enforced(body: Sequence[Token]) -> bool:
    top = top_level_tokens(body)
    has_not_valid = any(sequence(top, index, ("NOT", "VALID")) for index in range(len(top)))
    has_not_enforced = any(sequence(top, index, ("NOT", "ENFORCED")) for index in range(len(top)))
    return has_not_valid and not has_not_enforced


def _parse_check_constraint(name: str, body: Sequence[Token], *, table_basename: str) -> _NotValidConstraint | None:
    if (
        len(body) <= _CHECK_OPEN_INDEX + 1
        or body[_CHECK_OPEN_INDEX].text != "("
        or (closing := matching_paren(body, _CHECK_OPEN_INDEX)) is None
    ):
        return None
    condition = tuple(body[_CHECK_OPEN_INDEX + 1 : closing])
    cols = _referenced_identifiers(condition, table_basename=table_basename)
    if not cols:
        return None
    return _NotValidConstraint(
        name=name,
        columns=cols,
        check_condition=condition,
        is_not_null_constraint=False,
        is_match_full_fk=False,
    )


def _parse_fk_constraint(name: str, body: Sequence[Token]) -> _NotValidConstraint | None:
    if (
        len(body) <= _FK_OPEN_INDEX + 1
        or body[_FK_OPEN_INDEX].text != "("
        or (closing := matching_paren(body, _FK_OPEN_INDEX)) is None
    ):
        return None
    col_tokens = body[_FK_OPEN_INDEX + 1 : closing]
    if not valid_identifier_list(col_tokens):
        return None
    cols = tuple(_decode_identifier(token) for token in col_tokens if token.text != ",")
    top = top_level_tokens(body[closing + 1 :])
    is_match_full = any(sequence(top, index, ("MATCH", "FULL")) for index in range(len(top)))
    return _NotValidConstraint(
        name=name,
        columns=cols,
        check_condition=(),
        is_not_null_constraint=False,
        is_match_full_fk=is_match_full,
    )


def _referenced_identifiers(tokens: Sequence[Token], *, table_basename: str) -> tuple[str, ...]:
    seen: list[str] = []
    seen_set: set[str] = set()
    for index, token in enumerate(tokens):
        if _is_skipped_check_token(tokens, index, table_basename=table_basename):
            continue
        col = _decode_identifier(token)
        if col not in seen_set:
            seen_set.add(col)
            seen.append(col)
    return tuple(seen)


def _is_skipped_check_token(tokens: Sequence[Token], index: int, *, table_basename: str) -> bool:
    token = tokens[index]
    if not token.quoted and (
        (not token.text[0].isalpha() and token.text[0] != "_") or token.text.upper() in _SQL_KEYWORDS
    ):
        return True
    next_text = tokens[index + 1].text if index + 1 < len(tokens) else ""
    prev_text = tokens[index - 1].text if index > 0 else ""
    if (
        next_text in {"(", "."}
        or prev_text == ":"
        or (prev_text == "." and not _is_table_qualifier(tokens, index, table_basename))
    ):
        return True
    return index > 0 and consume(tokens, index - 1, "AS")


def _is_table_qualifier(tokens: Sequence[Token], index: int, table_basename: str) -> bool:
    if index < _FK_OPEN_INDEX:
        return False
    qualifier = tokens[index - 2]
    if qualifier.text in {")", "]"}:
        return False
    return _decode_identifier(qualifier) == table_basename


def _evaluate_check_under_new_nulls(
    condition: Sequence[Token],
    *,
    nullable_new: frozenset[str],
    table_cols: Mapping[str, _AddedColumn],
    stmt_base: int,
    uncommented: str,
) -> _NullOutcome:
    condition = _strip_outer_parens(condition)
    if not condition or any(consume(condition, at, "CASE") for at in range(len(condition))):
        return _NullOutcome.SAFE
    if len(branches := _split_operator(condition, "OR")) > 1:
        return _combine_or(
            _evaluate_check_under_new_nulls(
                branch,
                nullable_new=nullable_new,
                table_cols=table_cols,
                stmt_base=stmt_base,
                uncommented=uncommented,
            )
            for branch in branches
        )
    if len(terms := _split_operator(condition, "AND")) > 1:
        return _combine_and(
            _evaluate_check_under_new_nulls(
                term,
                nullable_new=nullable_new,
                table_cols=table_cols,
                stmt_base=stmt_base,
                uncommented=uncommented,
            )
            for term in terms
        )
    if consume(condition, 0, "NOT"):
        return _negate_outcome(
            _evaluate_check_under_new_nulls(
                _strip_outer_parens(condition[1:]),
                nullable_new=nullable_new,
                table_cols=table_cols,
                stmt_base=stmt_base,
                uncommented=uncommented,
            )
        )
    return _evaluate_atom_under_new_nulls(
        condition, nullable_new=nullable_new, table_cols=table_cols, stmt_base=stmt_base, uncommented=uncommented
    )


def _combine_or(outcomes: Iterator[_NullOutcome]) -> _NullOutcome:
    seen_fail = False
    for outcome in outcomes:
        if outcome is _NullOutcome.PROVEN_TRUE:
            return _NullOutcome.PROVEN_TRUE
        seen_fail = seen_fail or outcome is _NullOutcome.MAY_FAIL
    return _NullOutcome.MAY_FAIL if seen_fail else _NullOutcome.SAFE


def _combine_and(outcomes: Iterator[_NullOutcome]) -> _NullOutcome:
    all_true = True
    for outcome in outcomes:
        if outcome is _NullOutcome.MAY_FAIL:
            return _NullOutcome.MAY_FAIL
        all_true = all_true and outcome is _NullOutcome.PROVEN_TRUE
    return _NullOutcome.PROVEN_TRUE if all_true else _NullOutcome.SAFE


def _negate_outcome(inner: _NullOutcome) -> _NullOutcome:
    if inner is _NullOutcome.PROVEN_TRUE:
        return _NullOutcome.MAY_FAIL
    return _NullOutcome.PROVEN_TRUE if inner is _NullOutcome.MAY_FAIL else _NullOutcome.SAFE


def _evaluate_atom_under_new_nulls(
    condition: Sequence[Token],
    *,
    nullable_new: frozenset[str],
    table_cols: Mapping[str, _AddedColumn],
    stmt_base: int,
    uncommented: str,
) -> _NullOutcome:
    if _matches_null_test(condition, nullable_new, ("IS", "NULL")) or _matches_null_test(
        condition, nullable_new, ("ISNULL",)
    ):
        return _NullOutcome.PROVEN_TRUE
    if _matches_null_test(condition, nullable_new, ("IS", "NOT", "NULL")) or _matches_null_test(
        condition, nullable_new, ("NOTNULL",)
    ):
        return _NullOutcome.MAY_FAIL
    if _matches_default_equality(condition, table_cols=table_cols, stmt_base=stmt_base, uncommented=uncommented):
        return _NullOutcome.PROVEN_TRUE
    return _NullOutcome.SAFE


def _matches_default_equality(
    condition: Sequence[Token],
    *,
    table_cols: Mapping[str, _AddedColumn],
    stmt_base: int,
    uncommented: str,
) -> bool:
    eq_idx = next((idx for idx, token in enumerate(condition) if token.text == "="), None)
    if eq_idx is None or eq_idx == 0:
        return False
    lhs = _strip_outer_parens(condition[:eq_idx])
    parsed = identifier(lhs, 0)
    if parsed is None or parsed[1] != len(lhs):
        return False
    col_info = table_cols.get(relation_name(parsed[0]))
    if col_info is None or col_info.literal_default is None:
        return False
    rhs_start = stmt_base + condition[eq_idx].start + 1
    rhs_tokens = condition[eq_idx + 1 :]
    if not rhs_tokens:
        match = _SIMPLE_LITERAL.match(uncommented, rhs_start)
        return match is not None and _normalize_literal(match.group("lit")) == col_info.literal_default
    last = rhs_tokens[-1]
    match = _SIMPLE_LITERAL.fullmatch(uncommented[rhs_start : stmt_base + last.start + len(last.text)])
    return match is not None and _normalize_literal(match.group("lit")) == col_info.literal_default


def _matches_null_test(condition: Sequence[Token], nullable_new: frozenset[str], test: tuple[str, ...]) -> bool:
    if len(condition) <= len(test) or not sequence(condition, len(condition) - len(test), test):
        return False
    operand = _strip_outer_parens(condition[: -len(test)])
    parsed = identifier(operand, 0)
    return parsed is not None and parsed[1] == len(operand) and relation_name(parsed[0]) in nullable_new


def _strip_outer_parens(tokens: Sequence[Token]) -> Sequence[Token]:
    start = 0
    end = len(tokens)
    while start < end and tokens[start].text == "(" and matching_paren(tokens[start:end], 0) == end - start - 1:
        start += 1
        end -= 1
    return tokens[start:end]


def _split_operator(tokens: Sequence[Token], operator: str) -> list[Sequence[Token]]:
    parts: list[Sequence[Token]] = []
    depth = start = 0
    for index, token in enumerate(tokens):
        if token.text == "(":
            depth += 1
        elif token.text == ")":
            depth -= 1
        elif depth == 0 and consume(tokens, index, operator):
            parts.append(tokens[start:index])
            start = index + 1
    parts.append(tokens[start:])
    return parts


def _created_permanent_table(tokens: Sequence[Token]) -> str | None:
    if not consume(tokens, 0, "CREATE"):
        return None
    table_index = next((index for index in range(1, len(tokens)) if consume(tokens, index, "TABLE")), None)
    if table_index is None or any(
        consume(tokens, idx, word) for idx in range(1, table_index) for word in ("TEMP", "TEMPORARY")
    ):
        return None
    cursor = table_index + 4 if sequence(tokens, table_index + 1, ("IF", "NOT", "EXISTS")) else table_index + 1
    if (parsed := identifier(tokens, cursor)) is None:
        return None
    return relation_key(parsed[0])


def _dropped_tables(tokens: Sequence[Token]) -> tuple[tuple[str, ...], ...]:
    if not sequence(tokens, 0, ("DROP", "TABLE")):
        return ()
    cursor = 4 if sequence(tokens, 2, ("IF", "EXISTS")) else 2
    tables: list[tuple[str, ...]] = []
    while (parsed := identifier(tokens, cursor)) is not None:
        tables.append(parsed[0])
        cursor = parsed[1]
        if cursor >= len(tokens) or tokens[cursor].text != ",":
            break
        cursor += 1
    return tuple(tables)


def _parse_added_column(action: Sequence[Token], *, stmt_base: int, uncommented: str) -> _ParsedColumn | None:
    if not consume(action, 0, "ADD") or any(consume(action, 1, word) for word in _NON_COLUMN_ADD_STARTS):
        return None
    cursor = 2 if consume(action, 1, "COLUMN") else 1
    if sequence(action, cursor, ("IF", "NOT", "EXISTS")):
        cursor += 3
    if (parsed := _single_ident(action, cursor)) is None:
        return None
    definition = top_level_tokens(action[parsed.end :])
    has_value = _column_has_value(definition, stmt_base=stmt_base, uncommented=uncommented)
    literal_default = _extract_literal_default(definition, stmt_base=stmt_base, uncommented=uncommented)
    return _ParsedColumn(name=parsed.name, has_value=has_value, literal_default=literal_default)


def _column_has_value(definition: Sequence[Token], *, stmt_base: int, uncommented: str) -> bool:
    if not definition:
        return False
    if not definition[0].quoted and definition[0].text.upper() in _SERIAL_TYPES:
        return True
    return any(
        consume(definition, index, "GENERATED")
        or _is_non_null_default(definition, index, stmt_base=stmt_base, uncommented=uncommented)
        for index in range(1, len(definition))
    )


def _is_non_null_default(definition: Sequence[Token], index: int, *, stmt_base: int, uncommented: str) -> bool:
    if not consume(definition, index, "DEFAULT") or (
        not definition[index - 1].quoted and definition[index - 1].text.upper() in _NON_VALUE_DEFAULTS
    ):
        return False
    if not consume(definition, index + 1, "NULL"):
        return True
    between = uncommented[
        stmt_base + definition[index].start + _DEFAULT_KEYWORD_LEN : stmt_base + definition[index + 1].start
    ]
    return bool(between.strip())


def _extract_literal_default(definition: Sequence[Token], *, stmt_base: int, uncommented: str) -> str | None:
    for index in range(1, len(definition)):
        if not _is_non_null_default(definition, index, stmt_base=stmt_base, uncommented=uncommented):
            continue
        match = _SIMPLE_LITERAL.match(uncommented, stmt_base + definition[index].start + _DEFAULT_KEYWORD_LEN)
        if match is not None:
            return _normalize_literal(match.group("lit"))
    return None


def _normalize_literal(raw: str) -> str:
    return raw if raw.startswith("'") else raw.lower()


def _dropped_constraint_name(action: Sequence[Token]) -> str | None:
    if not sequence(action, 0, ("DROP", "CONSTRAINT")):
        return None
    cursor = 4 if sequence(action, 2, ("IF", "EXISTS")) else 2
    if (parsed := _single_ident(action, cursor)) is None:
        return None
    return parsed.name


def _dropped_column_name(action: Sequence[Token]) -> str | None:
    if not consume(action, 0, "DROP") or consume(action, 1, "CONSTRAINT"):
        return None
    cursor = 2 if consume(action, 1, "COLUMN") else 1
    if sequence(action, cursor, ("IF", "EXISTS")):
        cursor += 2
    if (parsed := _single_ident(action, cursor)) is None:
        return None
    return parsed.name


def _validated_constraint_name(action: Sequence[Token]) -> str | None:
    if not sequence(action, 0, ("VALIDATE", "CONSTRAINT")) or (parsed := _single_ident(action, 2)) is None:
        return None
    return parsed.name


def _renamed_constraint(action: Sequence[Token]) -> _RenamePair | None:
    if (
        not sequence(action, 0, ("RENAME", "CONSTRAINT"))
        or (old := _single_ident(action, 2)) is None
        or not consume(action, old.end, "TO")
        or (new := _single_ident(action, old.end + 1)) is None
    ):
        return None
    return _RenamePair(old_name=old.name, new_name=new.name)


def _renamed_column(action: Sequence[Token]) -> _RenamePair | None:
    if not consume(action, 0, "RENAME") or consume(action, 1, "TO") or consume(action, 1, "CONSTRAINT"):
        return None
    cursor = 2 if consume(action, 1, "COLUMN") else 1
    if (
        (old := _single_ident(action, cursor)) is None
        or not consume(action, old.end, "TO")
        or (new := _single_ident(action, old.end + 1)) is None
    ):
        return None
    return _RenamePair(old_name=old.name, new_name=new.name)


def _renamed_table(table: str, action: Sequence[Token]) -> str | None:
    if sequence(action, 0, ("RENAME", "TO")):
        if (parsed := _single_ident(action, 2)) is None:
            return None
        return f"{table.rpartition('.')[0]}.{parsed.name}"
    if sequence(action, 0, ("SET", "SCHEMA")):
        if (parsed := _single_ident(action, 2)) is None:
            return None
        return f"{parsed.name}.{table.rpartition('.')[2]}"
    return None


def _single_ident(tokens: Sequence[Token], cursor: int) -> _SingleIdent | None:
    if (parsed := identifier(tokens, cursor)) is None or len(parsed[0]) != 1:
        return None
    return _SingleIdent(name=parsed[0][0], end=parsed[1])


def _decode_identifier(token: Token) -> str:
    if token.quoted:
        return token.text[1:-1].replace('""', '"')
    return token.text.lower()


def _to_diagnostic(path: Path, source: str, item: _PendingConstraint, code: str) -> Diagnostic:
    location = source_location(source, item.offset)
    display_table = item.table.removeprefix("public.")
    if item.name:
        message = (
            f"Constraint `{item.name}` on `{display_table}` was added `NOT VALID` for a column created in this "
            f"migration, but no later `VALIDATE CONSTRAINT {item.name}` was found. Validate it in a separate "
            "committed transaction under `-- migrate:up transaction:false` or in a later migration so PostgreSQL "
            "marks it valid for the query planner."
        )
    else:
        message = (
            f"This constraint on `{display_table}` was added `NOT VALID` for a column created in this migration, "
            "but it has no explicit name and no later `VALIDATE CONSTRAINT` was found. Give it a name and run "
            "`VALIDATE CONSTRAINT` in a separate committed transaction under `-- migrate:up transaction:false` or "
            "in a later migration."
        )
    return Diagnostic(
        path=path,
        line=location.line,
        col=location.column,
        code=code,
        message=message,
        severity=DefaultLevel.WARNING,
    )
