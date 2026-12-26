from __future__ import annotations

from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass
import re
from types import MappingProxyType
from typing import TYPE_CHECKING, NamedTuple, final, override

from sarj_rule_contracts import TextEdit, apply_edits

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
    is_suppressed,
    mask_sql,
    mask_sql_comments,
    mask_sql_literals_and_comments,
    source_location,
)
from sarj_sql_lint.rules._constraint_analysis import (
    Statement,
    TableKey,
    Token,
    consume,
    fresh_create_table,
    has_tool_directive,
    identifier,
    is_identifier_token,
    is_validating_add_action,
    matching_paren,
    migration_section_lines,
    sequence,
    split_actions,
    table_actions,
    tokenize,
    top_level_tokens,
)


_UNIQUE_INDEX_PREFIX_TOKENS = 3
_MIN_ADD_ACTION_TOKENS = 2


if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping, Sequence
    from pathlib import Path


_NON_NEWLINE = re.compile(r"[^\r\n]")
_NON_PRODUCTION = frozenset({"test", "tests", "testing", "__tests__", "fixtures", "vendor", "node_modules"})
_MAX_RELATION_PARTS = 2
_DEFAULT_NAMES = MappingProxyType(
    {
        "PRIMARY": re.compile(r"_(?:pkey|not_null)[0-9]*\"?$", re.IGNORECASE),
        "UNIQUE": re.compile(r"_key[0-9]*\"?$", re.IGNORECASE),
        "CHECK": re.compile(r"_check[0-9]*\"?$", re.IGNORECASE),
        "FOREIGN": re.compile(r"_fkey[0-9]*\"?$", re.IGNORECASE),
    }
)


class _StatementSpan(NamedTuple):
    statement: Statement
    end: int


@dataclass(frozen=True, slots=True)
class _ParsedCreate:
    table: TableKey
    info: _FreshTable
    close_paren: int


@dataclass(frozen=True, slots=True)
class _CreatedTable:
    table: TableKey
    statement: Statement
    close_paren: int
    end: int


@dataclass(frozen=True, slots=True)
class _PlainAddAction:
    table: TableKey
    constraint_start: int


@dataclass(frozen=True, slots=True)
class _InlineEdits:
    close_edit: TextEdit
    header_edit: TextEdit
    insert_edit: TextEdit

    def as_tuple(self) -> tuple[TextEdit, ...]:
        return (self.close_edit, self.header_edit, self.insert_edit)

    def next_close_paren(self) -> int:
        delta = (
            len(self.close_edit.replacement)
            - (self.close_edit.end - self.close_edit.start)
            + len(self.header_edit.replacement)
            - (self.header_edit.end - self.header_edit.start)
        )
        return self.insert_edit.start + delta


@dataclass(frozen=True, slots=True)
class _SectionTable:
    section: int
    table: TableKey


@dataclass(frozen=True, slots=True)
class _CandidateContext:
    source: str
    masked_copy: str
    view: str
    fresh: Mapping[TableKey, _FreshTable]
    definitions: Mapping[_SectionTable, tuple[_Definition, ...]]
    consumers: _IndexConsumers
    is_parseable: Callable[[str], bool]


class _FreshTable(NamedTuple):
    columns: frozenset[str]
    start: int


class _Definition(NamedTuple):
    start: int
    columns: frozenset[str] | None


class _UniqueIndex(NamedTuple):
    name: TableKey
    table: TableKey
    columns: frozenset[str]


class _IndexConsumers(NamedTuple):
    exact: Mapping[TableKey, int]
    by_name: Mapping[str, int]


@final
class NewTableInlineConstraints(Rule):
    id = "new-table-inline-constraints"
    code = "SARJ121"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary="Declare new-table constraints inside CREATE TABLE.",
        rationale=(
            "Splitting an empty table's primary key, uniqueness, foreign keys, and checks into later statements "
            "hides its complete integrity contract and adds avoidable ALTER TABLE operations."
        ),
        remediation=(
            "Move these constraints into the original CREATE TABLE, preserving their names and options. "
            "A plain unique column index can use a named UNIQUE constraint. Keep ordinary, partial, expression, "
            "and concurrent indexes separate; PostgreSQL cannot express those as equivalent table constraints."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Only authored PostgreSQL migrations and unconditional empty CREATE TABLE definitions are checked. Conditional creation, dumps, generated migrations, fixtures, LIKE, inheritance, and partition definitions are excluded.",
            "Unknown SQL, data statements, transaction or migration-section boundaries, and alterations other than inline constraint candidates revoke the empty-table proof. NOT VALID, NOT ENFORCED, and USING INDEX contracts remain separate.",
            "Foreign keys remain separate when their referenced table or matching unique key is declared after the child definition in the same section; cyclic table dependencies are not reordered. Unknown key expressions retain conservative ordering checks.",
            "Only plain unique indexes over original columns without guards, ordering, expressions, predicates, concurrency, or physical options are candidates for an inline UNIQUE constraint. Later named index attachment, alteration, or removal preserves the standalone index contract, including Down sections. No automatic rewrite changes catalog objects or migration behavior.",
            "Relation matching preserves explicit schemas and quoted identifier case; search_path, catalog-qualified foreign-key targets, and unsupported unquoted identifier spellings are not inferred.",
            "Safe autofix only inlines single-action ALTER TABLE ... ADD constraints immediately following a non-empty CREATE TABLE in the same migration section without ONLY, IF EXISTS, descendant modifiers, or comments overlapping the rewritten boundary. A key over columns that already have a PRIMARY KEY or UNIQUE constraint stays separate, because CREATE TABLE can merge the two. So does an unnamed constraint when the table gives its default name to a constraint of another kind. Standalone CREATE UNIQUE INDEX statements, multi-action or non-adjacent ALTER TABLE statements, and constructs unparseable after inlining require a manual fix.",
        ),
        examples={
            "separate-new-table-primary-key": RuleExample(
                title="The new table's primary key belongs in its definition",
                outcome=ExampleOutcome.MATCH,
                files={
                    "supabase/migrations/001_invite.sql": "CREATE TABLE invite (id UUID, email TEXT);\n"
                    "ALTER TABLE invite ADD CONSTRAINT invite_pkey PRIMARY KEY (id);\n"
                },
                focus_path="supabase/migrations/001_invite.sql",
                expected_count=1,
                fixed_files={
                    "supabase/migrations/001_invite.sql": "CREATE TABLE invite (id UUID, email TEXT,\n"
                    "    CONSTRAINT invite_pkey PRIMARY KEY (id));\n"
                },
                public=True,
            ),
            "inline-constraints-and-partial-index": RuleExample(
                title="Inline constraints and a separate partial expression index",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "supabase/migrations/001_invite.sql": "CREATE TABLE invite (id UUID PRIMARY KEY, email TEXT, accepted_at TIMESTAMPTZ);\n"
                    "CREATE UNIQUE INDEX invite_open_email ON invite (LOWER(email)) WHERE accepted_at IS NULL;\n"
                },
                focus_path="supabase/migrations/001_invite.sql",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        source = mask_copy_input(source)
        if not _is_eligible_source(path, source):
            return []
        statements = tuple(_statements(source))
        definitions = _definition_positions(statements)
        consumers = _index_consumers(statements)
        fresh: dict[TableKey, _FreshTable] = {}
        findings: list[Diagnostic] = []
        previous_section = -1
        for statement in statements:
            if statement.section != previous_section:
                fresh.clear()
                previous_section = statement.section
            if _track_creation(statement, fresh):
                continue
            if _has_inline_candidate(statement, fresh, definitions, consumers):
                location = source_location(source, statement.start + statement.tokens[0].start)
                findings.append(
                    Diagnostic(
                        path,
                        location.line,
                        location.column,
                        self.code,
                        "Declare this new table's constraints inside its `CREATE TABLE`; preserve constraint names "
                        "and options. Keep ordinary, partial, expression, and concurrent indexes separate.",
                    )
                )
            elif not _preserves_fresh_tables(statement.tokens):
                fresh.clear()
        return findings


def inline_new_table_constraints(
    path: Path,
    source: str,
    *,
    is_parseable: Callable[[str], bool],
) -> str:
    if not _is_eligible_source(path, mask_copy_input(source)):
        return source
    initial = _unsuppressed_finding_statements(path, source)
    if not initial:
        return source
    converged = _converge_all(path, source, is_parseable)
    if (
        converged != source
        and is_parseable(converged)
        and _no_new_findings(initial, _unsuppressed_finding_statements(path, converged))
    ):
        return converged
    return _converge_independent_chains(path, source, is_parseable)


def _is_eligible_source(path: Path, source: str) -> bool:
    return not (
        not _NON_PRODUCTION.isdisjoint(part.casefold() for part in path.parts)
        or is_dump_file(source, path)
        or is_generated_migration(path, source)
        or not is_postgres_migration(path, source)
    )


def _unsuppressed_finding_statements(path: Path, source: str) -> Counter[str]:
    masked_copy = mask_copy_input(source)
    if not _is_eligible_source(path, masked_copy):
        return Counter()
    spans = tuple(_statement_spans(masked_copy))
    statements = tuple(span.statement for span in spans)
    definitions = _definition_positions(statements)
    consumers = _index_consumers(statements)
    fresh: dict[TableKey, _FreshTable] = {}
    flagged: Counter[str] = Counter()
    previous_section = -1
    for span in spans:
        statement = span.statement
        if statement.section != previous_section:
            fresh.clear()
            previous_section = statement.section
        if _track_creation(statement, fresh):
            continue
        if _has_inline_candidate(statement, fresh, definitions, consumers):
            start = statement.start + statement.tokens[0].start
            if not is_suppressed(source, source_location(source, start).line, NewTableInlineConstraints.code):
                flagged[source[start : span.end]] += 1
        elif not _preserves_fresh_tables(statement.tokens):
            fresh.clear()
    return flagged


def _no_new_findings(before: Counter[str], after: Counter[str]) -> bool:
    return not (after - before) and after.total() < before.total()


def _converge_all(path: Path, source: str, is_parseable: Callable[[str], bool]) -> str:
    current = source
    for _ in range(max(1, source.count(";"))):
        groups = _candidate_edit_groups(path, current, is_parseable)
        if not groups:
            break
        current = apply_edits(current, [edit for group in groups for edit in group.as_tuple()])
    return current


def _converge_independent_chains(path: Path, source: str, is_parseable: Callable[[str], bool]) -> str:
    current = source
    blocked: set[int] = set()
    for _ in range(max(1, source.count(";"))):
        groups = [
            group
            for group in _candidate_edit_groups(path, current, is_parseable)
            if group.close_edit.start not in blocked
        ]
        if not groups:
            break
        before = _unsuppressed_finding_statements(path, current)
        progressed = False
        for group in groups:
            converged = _converge_single_chain(path, current, group, before, is_parseable)
            if converged is not None and is_parseable(converged):
                current = converged
                blocked.clear()
                progressed = True
                break
            blocked.add(group.close_edit.start)
        if not progressed:
            break
    return current


def _converge_single_chain(
    path: Path,
    source: str,
    group: _InlineEdits,
    before: Counter[str],
    is_parseable: Callable[[str], bool],
) -> str | None:
    current = apply_edits(source, group.as_tuple())
    expected_close = group.next_close_paren()
    for _ in range(max(1, current.count(";"))):
        matching = [
            item
            for item in _candidate_edit_groups(path, current, is_parseable)
            if item.close_edit.start == expected_close
        ]
        if not matching:
            break
        current = apply_edits(current, matching[0].as_tuple())
        expected_close = matching[0].next_close_paren()
    return current if _no_new_findings(before, _unsuppressed_finding_statements(path, current)) else None


def _candidate_edit_groups(path: Path, source: str, is_parseable: Callable[[str], bool]) -> list[_InlineEdits]:
    masked_copy = mask_copy_input(source)
    if not _is_eligible_source(path, masked_copy):
        return []
    spans = tuple(_statement_spans(masked_copy))
    statements = tuple(span.statement for span in spans)
    fresh: dict[TableKey, _FreshTable] = {}
    context = _CandidateContext(
        source=source,
        masked_copy=masked_copy,
        view=mask_sql_comments(source),
        fresh=fresh,
        definitions=_definition_positions(statements),
        consumers=_index_consumers(statements),
        is_parseable=is_parseable,
    )
    groups: list[_InlineEdits] = []
    previous_section = -1
    last_create: _CreatedTable | None = None
    for span in spans:
        statement = span.statement
        if statement.section != previous_section:
            fresh.clear()
            last_create = None
            previous_section = statement.section
        if (created := _parse_creation(statement)) is not None:
            fresh[created.table] = created.info
            last_create = _CreatedTable(created.table, statement, created.close_paren, span.end)
            continue
        if last_create is not None and (edits := _adjacent_inline_edits(context, last_create, span)) is not None:
            groups.append(edits)
            last_create = None
            continue
        last_create = None
        if not _has_inline_candidate(
            statement, fresh, context.definitions, context.consumers
        ) and not _preserves_fresh_tables(statement.tokens):
            fresh.clear()
    return groups


def _adjacent_inline_edits(
    context: _CandidateContext, created: _CreatedTable, alter_span: _StatementSpan
) -> _InlineEdits | None:
    if not _is_adjacent_semicolon_pair(context.source, created, alter_span):
        return None
    alter_stmt = alter_span.statement
    if (
        (parsed := _single_plain_add_action(alter_stmt.tokens)) is None
        or parsed.table != created.table
        or not _has_inline_candidate(alter_stmt, context.fresh, context.definitions, context.consumers)
    ):
        return None
    header_start = alter_stmt.start + alter_stmt.tokens[0].start
    header_end = alter_stmt.start + parsed.constraint_start
    if (
        not _has_clean_boundary(context, created, alter_span.end, header_start, header_end)
        or has_tool_directive(context.source, created.end, header_start)
        or _repeats_declared_key(created.statement.tokens, alter_stmt.tokens)
        or _default_name_may_clash(created.statement.tokens, alter_stmt.tokens)
    ):
        return None
    edits = _build_inline_edits(context.source, created, alter_span.end, header_start, header_end)
    snippet_start = created.statement.start + created.statement.tokens[0].start
    shifted = tuple(
        TextEdit(edit.start - snippet_start, edit.end - snippet_start, edit.replacement) for edit in edits.as_tuple()
    )
    return (
        edits
        if context.is_parseable(apply_edits(context.source[snippet_start : alter_span.end + 1], shifted))
        else None
    )


def _is_adjacent_semicolon_pair(source: str, created: _CreatedTable, alter_span: _StatementSpan) -> bool:
    alter_stmt = alter_span.statement
    if (
        alter_stmt.section != created.statement.section
        or created.end + 1 != alter_stmt.start
        or created.end >= len(source)
        or alter_span.end >= len(source)
    ):
        return False
    return source[created.close_paren] == ")" and source[created.end] == ";" and source[alter_span.end] == ";"


def _has_clean_boundary(
    context: _CandidateContext, created: _CreatedTable, alter_end: int, header_start: int, header_end: int
) -> bool:
    source = context.source
    return not (
        is_suppressed(source, source_location(source, header_start).line, NewTableInlineConstraints.code)
        or source[created.close_paren : created.end + 1] != context.view[created.close_paren : created.end + 1]
        or source[header_start:header_end] != context.view[header_start:header_end]
        or source[created.close_paren : alter_end + 1] != context.masked_copy[created.close_paren : alter_end + 1]
    )


def _build_inline_edits(
    source: str, created: _CreatedTable, alter_end: int, header_start: int, header_end: int
) -> _InlineEdits:
    close_replacement = "," + _NON_NEWLINE.sub("", source[created.close_paren : created.end + 1])
    header_replacement = _NON_NEWLINE.sub("", source[header_start:header_end])
    if header_start > 0 and source[header_start - 1] in "\r\n":
        header_replacement += "    "
    return _InlineEdits(
        close_edit=TextEdit(created.close_paren, created.end + 1, close_replacement),
        header_edit=TextEdit(header_start, header_end, header_replacement),
        insert_edit=TextEdit(alter_end, alter_end, ")"),
    )


def _single_plain_add_action(tokens: Sequence[Token]) -> _PlainAddAction | None:
    if not sequence(tokens, 0, ("ALTER", "TABLE")):
        return None
    cursor = 2
    if (
        sequence(tokens, cursor, ("IF", "EXISTS"))
        or consume(tokens, cursor, "ONLY")
        or (parsed := identifier(tokens, cursor)) is None
    ):
        return None
    table, cursor = parsed
    if cursor < len(tokens) and tokens[cursor].text == "*":
        return None
    segments = split_actions(tokens[cursor:])
    if segments is None or len(segments) != 1:
        return None
    action = segments[0]
    if not consume(action, 0, "ADD") or len(action) < _MIN_ADD_ACTION_TOKENS:
        return None
    return _PlainAddAction(table, action[1].start)


def _statements(source: str) -> Iterator[Statement]:
    for span in _statement_spans(source):
        yield span.statement


def _statement_spans(source: str) -> Iterator[_StatementSpan]:
    masked = mask_sql_literals_and_comments(source, mask_dollar_literals=True)
    for start, end in dollar_quoted_spans(source):
        masked = masked[:start] + _NON_NEWLINE.sub(" ", masked[start:end]) + masked[end:]
    sections = migration_section_lines(source)
    start = 0
    for end in (*[match.start() for match in re.finditer(r";", mask_sql(masked))], len(masked)):
        text = masked[start:end]
        tokens = tokenize(text)
        if tokens:
            line = source_location(source, start + tokens[0].start).line
            yield _StatementSpan(Statement(tuple(tokens), start, bisect_right(sections, line)), end)
        elif text.strip():
            yield _StatementSpan(Statement((), start, -1), end)
        start = end + 1


def _create_target(tokens: Sequence[Token]) -> tuple[TableKey, int] | None:
    if not consume(tokens, 0, "CREATE"):
        return None
    cursor = 1
    if consume(tokens, cursor, "GLOBAL") or consume(tokens, cursor, "LOCAL"):
        cursor += 1
    if any(consume(tokens, cursor, keyword) for keyword in ("TEMP", "TEMPORARY", "UNLOGGED")):
        cursor += 1
    if not consume(tokens, cursor, "TABLE"):
        return None
    cursor += 1
    if sequence(tokens, cursor, ("IF", "NOT", "EXISTS")):
        cursor += 3
    return identifier(tokens, cursor)


def _definition_positions(statements: tuple[Statement, ...]) -> dict[_SectionTable, tuple[_Definition, ...]]:
    definitions: dict[_SectionTable, tuple[_Definition, ...]] = {}
    for statement in statements:
        if (table := _definition_target(statement.tokens)) is not None:
            key = _SectionTable(statement.section, table)
            definitions[key] = (
                *definitions.get(key, ()),
                _Definition(statement.start, _defined_key_columns(statement.tokens)),
            )
    return definitions


def _repeats_declared_key(create_tokens: Sequence[Token], alter_tokens: Sequence[Token]) -> bool:
    added = _defined_key_columns(alter_tokens)
    target = _create_target(create_tokens)
    if added is None or target is None:
        return False
    segments = split_actions(create_tokens[target[1] + 1 : matching_paren(create_tokens, target[1])])
    return segments is None or any(_declared_key_columns(segment) == added for segment in segments)


def _default_name_may_clash(create_tokens: Sequence[Token], alter_tokens: Sequence[Token]) -> bool:
    altered = table_actions(alter_tokens)
    if altered is None:
        return False
    kind = next((kind for kind in _DEFAULT_NAMES if consume(altered[1][0], 1, kind)), None)
    if kind is None:
        return False
    same_kind = (kind, "REFERENCES") if kind == "FOREIGN" else (kind,)
    return any(
        consume(create_tokens, index, "CONSTRAINT")
        and _DEFAULT_NAMES[kind].search(name.text) is not None
        and not any(consume(create_tokens, index + 2, word) for word in same_kind)
        for index, name in enumerate(create_tokens[1:])
    )


def _declared_key_columns(segment: Sequence[Token]) -> frozenset[str] | None:
    if any(consume(segment, 0, word) for word in ("CONSTRAINT", "PRIMARY", "UNIQUE")):
        return _key_columns(segment, 2 if consume(segment, 0, "CONSTRAINT") else 0)
    column = identifier(segment, 0)
    top = top_level_tokens(segment)
    if column is None or not any(
        consume(top, index, "UNIQUE") or sequence(top, index, ("PRIMARY", "KEY")) for index in range(1, len(top))
    ):
        return None
    return frozenset(column[0])


def _key_columns(tokens: Sequence[Token], cursor: int) -> frozenset[str] | None:
    if sequence(tokens, cursor, ("PRIMARY", "KEY")):
        cursor += 2
    elif consume(tokens, cursor, "UNIQUE"):
        cursor = _after_unique_nulls(tokens, cursor + 1)
    else:
        return None
    columns = _column_list(tokens, cursor)
    return columns[0] if columns is not None else None


def _defined_key_columns(tokens: Sequence[Token]) -> frozenset[str] | None:
    if (indexed := _plain_unique_index(tokens)) is not None:
        return indexed.columns
    altered = table_actions(tokens)
    if altered is None or len(altered[1]) != 1:
        return None
    return _key_columns(action := altered[1][0], 3 if consume(action, 1, "CONSTRAINT") else 1)


def _definition_target(tokens: Sequence[Token]) -> TableKey | None:
    if (parsed := _create_target(tokens)) is not None:
        return parsed[0]
    if sequence(tokens, 0, ("CREATE", "UNIQUE", "INDEX")):
        on = next(
            (index for index in range(_UNIQUE_INDEX_PREFIX_TOKENS, len(tokens)) if consume(tokens, index, "ON")), None
        )
        if on is None:
            return None
        cursor = on + 1
        if consume(tokens, cursor, "ONLY"):
            cursor += 1
        indexed = identifier(tokens, cursor)
        return indexed[0] if indexed is not None else None
    altered = table_actions(tokens)
    if altered is None:
        return None
    table, actions = altered
    return table if any(_adds_unique_key(action) for action in actions) else None


def _adds_unique_key(action: Sequence[Token]) -> bool:
    if not consume(action, 0, "ADD"):
        return False
    cursor = 3 if consume(action, 1, "CONSTRAINT") else 1
    return sequence(action, cursor, ("PRIMARY", "KEY")) or consume(action, cursor, "UNIQUE")


def _track_creation(statement: Statement, fresh: dict[TableKey, _FreshTable]) -> bool:
    if (created := _parse_creation(statement)) is None:
        return False
    fresh[created.table] = created.info
    return True


def _parse_creation(statement: Statement) -> _ParsedCreate | None:
    tokens = statement.tokens
    table = fresh_create_table(tokens)
    parsed = _create_target(tokens)
    if table is None or parsed is None:
        return None
    _, opening = parsed
    closing = matching_paren(tokens, opening)
    if closing is None or closing != len(tokens) - 1 or closing <= opening + 1:
        return None
    segments = split_actions(tokens[opening + 1 : closing])
    if segments is None or any(consume(segment, 0, "LIKE") for segment in segments):
        return None
    columns = frozenset(
        parsed_column[0][0]
        for segment in segments
        if not any(
            consume(segment, 0, word) for word in ("CONSTRAINT", "PRIMARY", "UNIQUE", "FOREIGN", "CHECK", "EXCLUDE")
        )
        and (parsed_column := identifier(segment, 0)) is not None
        and len(parsed_column[0]) == 1
    )
    return _ParsedCreate(table, _FreshTable(columns, statement.start), statement.start + tokens[closing].start)


def _has_inline_candidate(
    statement: Statement,
    fresh: Mapping[TableKey, _FreshTable],
    definitions: Mapping[_SectionTable, tuple[_Definition, ...]],
    consumers: _IndexConsumers,
) -> bool:
    tokens = statement.tokens
    if (parsed := table_actions(tokens)) is not None:
        table, actions = parsed
        origin = fresh.get(table)
        return origin is not None and all(
            _inline_action(action, origin, statement.section, definitions) for action in actions
        )
    indexed = _plain_unique_index(tokens)
    return (
        indexed is not None
        and indexed.table in fresh
        and indexed.columns <= fresh[indexed.table].columns
        and not _has_later_index_consumer(indexed, statement.start, consumers)
    )


def _inline_action(
    action: list[Token],
    origin: _FreshTable,
    section: int,
    definitions: Mapping[_SectionTable, tuple[_Definition, ...]],
) -> bool:
    if not consume(action, 0, "ADD"):
        return False
    top = top_level_tokens(action)
    if any(
        sequence(top, index, pair)
        for index in range(len(top))
        for pair in (("NOT", "VALID"), ("NOT", "ENFORCED"), ("USING", "INDEX"))
    ):
        return False
    cursor = 1
    if consume(action, cursor, "CONSTRAINT"):
        name = identifier(action, cursor + 1)
        if name is None or len(name[0]) != 1:
            return False
        cursor = name[1]
    if sequence(action, cursor, ("FOREIGN", "KEY")):
        return _inline_foreign_key(action, cursor, origin, section=section, definitions=definitions)
    if consume(action, cursor, "CHECK"):
        return is_validating_add_action(action)
    if sequence(action, cursor, ("PRIMARY", "KEY")):
        cursor += 2
    elif consume(action, cursor, "UNIQUE"):
        cursor = _after_unique_nulls(action, cursor + 1)
    else:
        return False
    columns = _column_list(action, cursor)
    return columns is not None and columns[0] <= origin.columns


def _inline_foreign_key(
    action: list[Token],
    cursor: int,
    origin: _FreshTable,
    *,
    section: int,
    definitions: Mapping[_SectionTable, tuple[_Definition, ...]],
) -> bool:
    columns = _column_list(action, cursor + 2)
    if columns is None or not columns[0] <= origin.columns:
        return False
    reference = next((index for index in range(cursor, len(action)) if consume(action, index, "REFERENCES")), None)
    parsed_reference = identifier(action, reference + 1) if reference is not None else None
    if parsed_reference is None or not is_validating_add_action(action):
        return False
    target, end = parsed_reference
    referenced_columns = _column_list(action, end)
    return len(target) <= _MAX_RELATION_PARTS and _reference_precedes_origin(
        target, origin, section, definitions, referenced_columns[0] if referenced_columns is not None else None
    )


def _reference_precedes_origin(
    target: TableKey,
    origin: _FreshTable,
    section: int,
    definitions: Mapping[_SectionTable, tuple[_Definition, ...]],
    referenced_columns: frozenset[str] | None,
) -> bool:
    return not any(
        definition.start > origin.start
        and (referenced_columns is None or definition.columns is None or referenced_columns == definition.columns)
        for key, positions in definitions.items()
        if key.section == section
        and (
            key.table[-2:] == target[-2:] or (key.table[-1] == target[-1] and (len(key.table) == 1 or len(target) == 1))
        )
        for definition in positions
    )


def _after_unique_nulls(tokens: Sequence[Token], cursor: int) -> int:
    if sequence(tokens, cursor, ("NULLS", "NOT", "DISTINCT")):
        return cursor + 3
    return cursor + 2 if sequence(tokens, cursor, ("NULLS", "DISTINCT")) else cursor


def _column_list(tokens: Sequence[Token], opening: int) -> tuple[frozenset[str], int] | None:
    if opening >= len(tokens) or tokens[opening].text != "(":
        return None
    closing = matching_paren(tokens, opening)
    if closing is None:
        return None
    columns = tokens[opening + 1 : closing]
    if (
        not columns
        or any(
            not is_identifier_token(token) if index % 2 == 0 else token.text != ","
            for index, token in enumerate(columns)
        )
        or len(columns) % 2 == 0
    ):
        return None
    names = [identifier([token], 0) for token in columns[::2]]
    return frozenset(name[0][0] for name in names if name is not None), closing + 1


def _plain_unique_index(tokens: Sequence[Token]) -> _UniqueIndex | None:
    if not sequence(tokens, 0, ("CREATE", "UNIQUE", "INDEX")):
        return None
    name = identifier(tokens, 3)
    if name is None or len(name[0]) != 1 or not consume(tokens, name[1], "ON"):
        return None
    parsed = identifier(tokens, name[1] + 1)
    if parsed is None:
        return None
    table, opening = parsed
    columns = _column_list(tokens, opening)
    return _UniqueIndex(name[0], table, columns[0]) if columns is not None and columns[1] == len(tokens) else None


def _index_consumers(statements: tuple[Statement, ...]) -> _IndexConsumers:
    exact: dict[TableKey, int] = {}
    by_name: dict[str, int] = {}
    for statement in statements:
        for consumed in _consumed_indexes(statement.tokens):
            exact[consumed] = statement.start
            by_name[consumed[-1]] = statement.start
    return _IndexConsumers(exact, by_name)


def _has_later_index_consumer(indexed: _UniqueIndex, start: int, consumers: _IndexConsumers) -> bool:
    index_name = (*indexed.table[:-1], *indexed.name)
    if len(index_name) == 1:
        return consumers.by_name.get(index_name[0], -1) > start
    return max(consumers.exact.get(index_name, -1), consumers.exact.get(indexed.name, -1)) > start


def _consumed_indexes(tokens: Sequence[Token]) -> Iterator[TableKey]:
    if sequence(tokens, 0, ("ALTER", "INDEX")) or sequence(tokens, 0, ("DROP", "INDEX")):
        cursor = 2
        if consume(tokens, cursor, "CONCURRENTLY"):
            cursor += 1
        if sequence(tokens, cursor, ("IF", "EXISTS")):
            cursor += 2
        while (parsed := identifier(tokens, cursor)) is not None:
            yield parsed[0]
            cursor = parsed[1]
            if cursor >= len(tokens) or tokens[cursor].text != ",":
                break
            cursor += 1
    if table_actions(tokens) is not None:
        top = top_level_tokens(tokens)
        for cursor in range(len(top)):
            if sequence(top, cursor, ("USING", "INDEX")) and (parsed := identifier(top, cursor + 2)) is not None:
                yield parsed[0]


def _preserves_fresh_tables(tokens: Sequence[Token]) -> bool:
    return (
        sequence(tokens, 0, ("SET", "LOCAL", "LOCK_TIMEOUT"))
        or sequence(tokens, 0, ("SET", "LOCAL", "STATEMENT_TIMEOUT"))
        or sequence(tokens, 0, ("CREATE", "INDEX"))
        or sequence(tokens, 0, ("CREATE", "UNIQUE", "INDEX"))
    )
