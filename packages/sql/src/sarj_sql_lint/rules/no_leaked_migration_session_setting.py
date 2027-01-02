from dataclasses import dataclass
from enum import StrEnum
import re
from typing import TYPE_CHECKING, Final, final, override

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
    dbmate_directives,
    is_dump_file,
    is_explicit_dump_file,
    is_generated_migration,
    is_postgres,
    is_postgres_migration,
    mask_sql_comments,
    source_location,
)
from sarj_sql_lint.rules._constraint_analysis import Token, consume, matching_paren, sequence, tokenize
from sarj_sql_lint.rules._copy_input import mask_top_level_sql


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from sarj_sql_lint.rule_base import DbmateDirective


_FAST_SET = re.compile(r"\b(?:SET|set_config)\b", re.IGNORECASE)
_FAST_SECTION = re.compile(r"\b(?:SET|RESET|DISCARD|set_config|ROLLBACK|ABORT)\b", re.IGNORECASE)
_GOOSE_DIRECTIVE = re.compile(r"^[ \t]*--[ \t]*\+goose[ \t]+(up|down)\b[^\n]*", re.IGNORECASE | re.MULTILINE)
_GOOSE_NO_TX = re.compile(r"^[ \t]*--[ \t]*\+goose[ \t]+NO[ \t]+TRANSACTION\b", re.IGNORECASE | re.MULTILINE)
_STRING_LITERAL = re.compile(
    r"^'((?:[^']|'')*)'(?:\s*::\s*(?:pg_catalog\.)?(?:text|varchar|character\s+varying))?$",
    re.IGNORECASE,
)
_FALSE_OR_NULL_LITERAL = re.compile(
    r"^(?:false|null|'(?:false|f|0|off|no|n)')(?:\s*::\s*(?:pg_catalog\.)?bool(?:ean)?)?$",
    re.IGNORECASE,
)
_NULL_LITERAL = re.compile(r"^null(?:\s*::\s*(?:pg_catalog\.)?(?:text|varchar|character\s+varying))?$", re.IGNORECASE)
_QUOTED_NONE_LITERAL = re.compile(r"^'none'$", re.IGNORECASE)
_TEST_DIRS = frozenset({"test", "tests", "__tests__"})
_NON_RESET_ALL_SETTINGS = frozenset({"role", "session_authorization"})
_NON_EXEC_CREATE_TARGETS = frozenset({"FUNCTION", "PROCEDURE", "VIEW", "RULE", "POLICY"})
_MIN_SAVEPOINT_TOKENS = 2
_MIN_SET_STATEMENT_TOKENS = 2
_MIN_SET_TOKENS = 3
_RESET_ONE_ARG_TOKENS = 2
_RESET_TWO_ARG_TOKENS = 3
_DISCARD_ALL_TOKENS = 2
_PG_CATALOG_PREFIX_TOKENS = 2
_SET_CONFIG_COMMAS = 2
_SESSION_CHARACTERISTICS_PREFIX = 5
_DOUBLE_SESSION_AUTH_INDEX = 3
_SINGLE_SESSION_AUTH_INDEX = 2

_CANONICAL_ALIASES: Final[Mapping[str, str]] = {
    "time zone": "timezone",
    "schema": "search_path",
    "names": "client_encoding",
    "xml option": "xmloption",
    "session authorization": "session_authorization",
}


class _ActionKind(StrEnum):
    SET = "set"
    RESET = "reset"
    RESET_ALL = "reset_all"
    DISCARD_ALL = "discard_all"


class _TxControl(StrEnum):
    BEGIN = "begin"
    SAVEPOINT = "savepoint"
    RELEASE = "release"
    ROLLBACK_TO = "rollback_to"
    ROLLBACK = "rollback"
    ROLLBACK_CHAIN = "rollback_chain"
    COMMIT = "commit"
    COMMIT_CHAIN = "commit_chain"


@dataclass(frozen=True, slots=True)
class _Section:
    transactional: bool
    offset: int
    text: str


@dataclass(frozen=True, slots=True)
class _Action:
    kind: _ActionKind
    setting: str
    offset: int
    is_set_config: bool = False


@dataclass(frozen=True, slots=True)
class _PendingSet:
    offset: int
    setting: str
    in_transaction: bool
    is_set_config: bool


@dataclass(frozen=True, slots=True)
class _Savepoint:
    name: str
    pending: Mapping[str, tuple[_PendingSet, ...]]


@dataclass(frozen=True, slots=True)
class _ParsedGuc:
    setting: str
    cursor: int


@dataclass(slots=True)
class _SequenceState:
    pending: dict[str, list[_PendingSet]]

    def clone_pending(self) -> dict[str, list[_PendingSet]]:
        return {key: list(items) for key, items in self.pending.items()}

    def snapshot_pending(self) -> Mapping[str, tuple[_PendingSet, ...]]:
        return {key: tuple(items) for key, items in self.pending.items()}

    def restore_pending(self, snapshot: Mapping[str, Sequence[_PendingSet]]) -> None:
        self.pending = {key: list(items) for key, items in snapshot.items()}

    def apply(self, action: _Action, *, in_transaction: bool) -> None:
        if action.kind is _ActionKind.DISCARD_ALL:
            self.pending.clear()
            return
        if action.kind is _ActionKind.RESET_ALL:
            self.pending = {key: items for key, items in self.pending.items() if key in _NON_RESET_ALL_SETTINGS}
            return
        if action.kind is _ActionKind.RESET:
            self.pending.pop(action.setting, None)
            if action.setting == "session_authorization":
                self.pending.pop("role", None)
            return
        if action.setting == "session_authorization":
            self.pending.pop("role", None)
        self.pending.setdefault(action.setting, []).append(
            _PendingSet(
                offset=action.offset,
                setting=action.setting,
                in_transaction=in_transaction,
                is_set_config=action.is_set_config,
            )
        )


@dataclass(slots=True)
class _SectionState:
    in_tx: bool
    tx_snapshot: dict[str, list[_PendingSet]] | None
    savepoints: list[_Savepoint]


@final
class NoLeakedMigrationSessionSetting(Rule):
    id = "no-leaked-migration-session-setting"
    code = "SARJ152"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Scope or reset PostgreSQL session settings in migrations.",
        rationale=(
            "Migration runners such as dbmate reuse a single PostgreSQL connection across migrations. "
            "A session-scoped SET statement (or set_config(..., false)) persists after COMMIT and leaks "
            "lock_timeout, statement_timeout, search_path, role, or other parameters into subsequent "
            "migrations—either cancelling later DDL unexpectedly or disabling timeouts with statement_timeout = 0."
        ),
        remediation=(
            "Use SET LOCAL (or set_config(..., true)) inside transactional migrations or explicit "
            "BEGIN ... COMMIT blocks so PostgreSQL resets the setting automatically when the transaction ends. "
            "In transaction:false sections where concurrent DDL requires session scope, add a matching RESET "
            "before the migration direction finishes."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks PostgreSQL migration files; dumps, generated migrations, test/fixture directories, "
                "non-migration scripts, dollar-quoted DO/function bodies, and COPY input are excluded."
            ),
            (
                "Tracks dbmate migrate:up sections in file order, dbmate migrate:down sections in reverse file "
                "order, Goose sections, and explicit BEGIN/SAVEPOINT/ROLLBACK/COMMIT blocks (including AND CHAIN); "
                "abstains on unparseable sections or BEGIN ATOMIC blocks."
            ),
            (
                "Recognizes SET, SET SESSION, RESET, RESET ALL, DISCARD ALL, SET ... TO DEFAULT, "
                "SET ROLE/SESSION AUTHORIZATION, SET TIME ZONE, SET SCHEMA, SET NAMES, SET XML OPTION, "
                "SET SESSION CHARACTERISTICS AS TRANSACTION, and literal set_config(..., false|null) calls; "
                "non-executing DDL/EXPLAIN queries and dynamic SQL inside EXECUTE are not analyzed."
            ),
        ),
        examples={
            "unreset-session-set": RuleExample(
                title="Session-scoped SET without LOCAL or RESET leaks into later migrations",
                outcome=ExampleOutcome.MATCH,
                files={
                    "migrations/001_add_index_setting.sql": (
                        "-- migrate:up\n"
                        "SET lock_timeout = '2s';\n"
                        "ALTER TABLE account ADD COLUMN label TEXT;\n"
                        "\n"
                        "-- migrate:down\n"
                        "ALTER TABLE account DROP COLUMN label;\n"
                    ),
                },
                focus_path="migrations/001_add_index_setting.sql",
                expected_count=1,
                public=True,
                scenario="migration-session-setting-leak",
            ),
            "set-local-in-transaction": RuleExample(
                title="SET LOCAL automatically resets when the migration transaction ends",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "migrations/001_add_index_setting.sql": (
                        "-- migrate:up\n"
                        "SET LOCAL lock_timeout = '2s';\n"
                        "ALTER TABLE account ADD COLUMN label TEXT;\n"
                        "\n"
                        "-- migrate:down\n"
                        "ALTER TABLE account DROP COLUMN label;\n"
                    ),
                },
                focus_path="migrations/001_add_index_setting.sql",
                expected_count=0,
                public=True,
                scenario="migration-session-setting-leak",
            ),
            "nontx-set-without-reset": RuleExample(
                title="Session-scoped SET in transaction:false without RESET leaks across migrations",
                outcome=ExampleOutcome.MATCH,
                files={
                    "migrations/002_drop_old_index.sql": (
                        "-- migrate:up transaction:false\n"
                        "SET lock_timeout = '2s';\n"
                        "\n"
                        "-- migrate:up transaction:false\n"
                        "DROP INDEX CONCURRENTLY IF EXISTS account_old_idx;\n"
                        "\n"
                        "-- migrate:down transaction:false\n"
                        "CREATE INDEX CONCURRENTLY account_old_idx ON account (label);\n"
                    ),
                },
                focus_path="migrations/002_drop_old_index.sql",
                expected_count=1,
                public=True,
                scenario="nontx-session-setting-reset",
            ),
            "nontx-set-with-reset": RuleExample(
                title="Session-scoped SET in transaction:false paired with RESET in a later section",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "migrations/002_drop_old_index.sql": (
                        "-- migrate:up transaction:false\n"
                        "SET lock_timeout = '2s';\n"
                        "\n"
                        "-- migrate:up transaction:false\n"
                        "DROP INDEX CONCURRENTLY IF EXISTS account_old_idx;\n"
                        "\n"
                        "-- migrate:up transaction:false\n"
                        "RESET lock_timeout;\n"
                        "\n"
                        "-- migrate:down transaction:false\n"
                        "RESET lock_timeout;\n"
                        "\n"
                        "-- migrate:down transaction:false\n"
                        "CREATE INDEX CONCURRENTLY account_old_idx ON account (label);\n"
                        "\n"
                        "-- migrate:down transaction:false\n"
                        "SET lock_timeout = '2s';\n"
                    ),
                },
                focus_path="migrations/002_drop_old_index.sql",
                expected_count=0,
                public=True,
                scenario="nontx-session-setting-reset",
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if _FAST_SET.search(source) is None or not _TEST_DIRS.isdisjoint(part.casefold() for part in path.parts):
            return []
        bom_offset = 1 if source.startswith("\ufeff") else 0
        cleaned = mask_copy_input(source[bom_offset:])
        if _FAST_SET.search(cleaned) is None or is_generated_migration(path, cleaned):
            return []
        has_migration_directives = bool(dbmate_directives(cleaned)) or _GOOSE_DIRECTIVE.search(cleaned) is not None
        dump = is_explicit_dump_file(cleaned, path) if has_migration_directives else is_dump_file(cleaned, path)
        if dump or not is_postgres(cleaned) or not is_postgres_migration(path, cleaned):
            return []
        leaked: list[_PendingSet] = []
        for sections in _execution_sequences(cleaned):
            leaked.extend(_analyze_sequence(sections))
        leaked.sort(key=lambda item: item.offset)
        return [_build_diagnostic(path, source, self.code, item, bom_offset=bom_offset) for item in leaked]


def _execution_sequences(source: str) -> tuple[tuple[_Section, ...], ...]:
    if directives := dbmate_directives(source):
        return _dbmate_sequences(source, directives)
    if goose_matches := tuple(_GOOSE_DIRECTIVE.finditer(source)):
        return _goose_sequences(source, goose_matches)
    return ((_Section(transactional=True, offset=0, text=source),),)


def _dbmate_sequences(source: str, directives: Sequence[DbmateDirective]) -> tuple[tuple[_Section, ...], ...]:
    up_sections: list[_Section] = []
    down_sections: list[_Section] = []
    for index, directive in enumerate(directives):
        start = directive.match.start()
        end = directives[index + 1].match.start() if index + 1 < len(directives) else None
        sec = _Section(transactional=directive.transactional, offset=start, text=source[start:end])
        if directive.section == "up":
            up_sections.append(sec)
        elif directive.section == "down":
            down_sections.append(sec)
    down_sections.reverse()
    return tuple(tuple(seq) for seq in (up_sections, down_sections) if seq)


def _goose_sequences(source: str, matches: Sequence[re.Match[str]]) -> tuple[tuple[_Section, ...], ...]:
    transactional = _GOOSE_NO_TX.search(source) is None
    up_sections: list[_Section] = []
    down_sections: list[_Section] = []
    for index, match in enumerate(matches):
        start = match.start()
        end = matches[index + 1].start() if index + 1 < len(matches) else None
        sec = _Section(transactional=transactional, offset=start, text=source[start:end])
        if match.group(1).lower() == "up":
            up_sections.append(sec)
        else:
            down_sections.append(sec)
    return tuple(tuple(seq) for seq in (up_sections, down_sections) if seq)


def _analyze_sequence(sections: Sequence[_Section]) -> list[_PendingSet]:
    state = _SequenceState(pending={})
    for section in sections:
        if _FAST_SECTION.search(section.text) is None:
            continue
        masked = mask_top_level_sql(section.text)
        tokens = tokenize(masked)
        if tokens is None or any(sequence(tokens, index, ("BEGIN", "ATOMIC")) for index in range(len(tokens))):
            return []
        _analyze_section(state, section, tokens, mask_sql_comments(section.text), len(masked))
    return [item for items in state.pending.values() for item in items]


def _analyze_section(
    state: _SequenceState,
    section: _Section,
    tokens: Sequence[Token],
    uncommented: str,
    masked_len: int,
) -> None:
    sec_state = _SectionState(
        in_tx=section.transactional,
        tx_snapshot=state.clone_pending() if section.transactional else None,
        savepoints=[],
    )
    first = 0
    depth = 0
    for index, token in enumerate((*tokens, Token(";", masked_len))):
        if token.quoted:
            continue
        if token.text == "(":
            depth += 1
        elif token.text == ")":
            depth -= 1
        elif token.text == ";" and depth == 0:
            if stmt := tokens[first:index]:
                _process_statement(
                    state,
                    sec_state,
                    section_offset=section.offset,
                    stmt=stmt,
                    uncommented=uncommented,
                    stmt_end=token.start,
                )
            first = index + 1


def _process_statement(
    state: _SequenceState,
    sec_state: _SectionState,
    *,
    section_offset: int,
    stmt: Sequence[Token],
    uncommented: str,
    stmt_end: int,
) -> None:
    if (tx_kind := _transaction_control(stmt)) is not None:
        _apply_transaction_control(state, sec_state, stmt, tx_kind)
        return
    if consume(stmt, 0, "DISCARD"):
        if len(stmt) == _DISCARD_ALL_TOKENS and consume(stmt, 1, "ALL"):
            state.apply(
                _Action(_ActionKind.DISCARD_ALL, "all", section_offset + stmt[0].start), in_transaction=sec_state.in_tx
            )
        return
    if consume(stmt, 0, "RESET"):
        if (action := _parse_reset(stmt, section_offset)) is not None:
            state.apply(action, in_transaction=sec_state.in_tx)
        return
    if consume(stmt, 0, "SET"):
        for action in _parse_set(stmt, uncommented, stmt_end, section_offset):
            state.apply(action, in_transaction=sec_state.in_tx)
        return
    if _skips_set_config(stmt):
        return
    for action in _parse_set_config_calls(stmt, uncommented, section_offset):
        state.apply(action, in_transaction=sec_state.in_tx)


def _skips_set_config(stmt: Sequence[Token]) -> bool:
    if consume(stmt, 0, "PREPARE"):
        return True
    if consume(stmt, 0, "EXPLAIN"):
        return not any(consume(stmt, index, "ANALYZE") for index in range(1, len(stmt)))
    if not consume(stmt, 0, "CREATE"):
        return False
    cursor = 1
    if sequence(stmt, cursor, ("OR", "REPLACE")):
        cursor += 2
    while consume(stmt, cursor, "TEMP") or consume(stmt, cursor, "TEMPORARY") or consume(stmt, cursor, "RECURSIVE"):
        cursor += 1
    if cursor < len(stmt) and not stmt[cursor].quoted and stmt[cursor].text.upper() in _NON_EXEC_CREATE_TARGETS:
        return True
    if sequence(stmt, cursor, ("MATERIALIZED", "VIEW")):
        return any(sequence(stmt, index, ("WITH", "NO", "DATA")) for index in range(cursor + 2, len(stmt)))
    return False


def _transaction_control(stmt: Sequence[Token]) -> _TxControl | None:
    if not stmt or stmt[0].quoted:
        return None
    head = stmt[0].text.upper()
    if head == "BEGIN" or (head == "START" and consume(stmt, 1, "TRANSACTION")):
        return _TxControl.BEGIN
    if head == "SAVEPOINT":
        return _TxControl.SAVEPOINT
    if head == "RELEASE":
        return _TxControl.RELEASE
    if head in {"COMMIT", "END"}:
        return None if consume(stmt, 1, "PREPARED") else _commit_tx_control(stmt)
    if head == "ABORT":
        return _abort_tx_control(stmt)
    if head == "ROLLBACK":
        return _rollback_tx_control(stmt)
    return None


def _commit_tx_control(stmt: Sequence[Token]) -> _TxControl:
    return _TxControl.COMMIT_CHAIN if _has_and_chain(stmt) else _TxControl.COMMIT


def _abort_tx_control(stmt: Sequence[Token]) -> _TxControl:
    return _TxControl.ROLLBACK_CHAIN if _has_and_chain(stmt) else _TxControl.ROLLBACK


def _rollback_tx_control(stmt: Sequence[Token]) -> _TxControl | None:
    if consume(stmt, 1, "PREPARED"):
        return None
    cursor = 2 if (consume(stmt, 1, "WORK") or consume(stmt, 1, "TRANSACTION")) else 1
    if consume(stmt, cursor, "TO"):
        return _TxControl.ROLLBACK_TO
    return _abort_tx_control(stmt)


def _has_and_chain(stmt: Sequence[Token]) -> bool:
    return any(sequence(stmt, index, ("AND", "CHAIN")) for index in range(1, len(stmt)))


def _apply_transaction_control(
    state: _SequenceState,
    sec_state: _SectionState,
    stmt: Sequence[Token],
    tx_kind: _TxControl,
) -> None:
    if tx_kind is _TxControl.BEGIN:
        if not sec_state.in_tx:
            sec_state.in_tx = True
            sec_state.tx_snapshot = state.clone_pending()
            sec_state.savepoints = []
        return
    if tx_kind is _TxControl.SAVEPOINT:
        if sec_state.in_tx and len(stmt) >= _MIN_SAVEPOINT_TOKENS:
            sec_state.savepoints.append(_Savepoint(_identifier_key(stmt[1]), state.snapshot_pending()))
        return
    if tx_kind is _TxControl.RELEASE:
        _release_savepoint(sec_state, stmt)
        return
    if tx_kind is _TxControl.ROLLBACK_TO:
        _rollback_to_savepoint(state, sec_state, stmt)
        return
    if tx_kind in {_TxControl.ROLLBACK, _TxControl.ROLLBACK_CHAIN} and sec_state.tx_snapshot is not None:
        state.restore_pending(sec_state.tx_snapshot)
    sec_state.savepoints = []
    if tx_kind in {_TxControl.COMMIT_CHAIN, _TxControl.ROLLBACK_CHAIN} and sec_state.in_tx:
        sec_state.tx_snapshot = state.clone_pending()
        return
    sec_state.in_tx = False
    sec_state.tx_snapshot = None


def _release_savepoint(sec_state: _SectionState, stmt: Sequence[Token]) -> None:
    if (name := _savepoint_name(stmt, start=1)) is None:
        return
    for index in range(len(sec_state.savepoints) - 1, -1, -1):
        if sec_state.savepoints[index].name == name:
            sec_state.savepoints = sec_state.savepoints[:index]
            return


def _rollback_to_savepoint(state: _SequenceState, sec_state: _SectionState, stmt: Sequence[Token]) -> None:
    cursor = 2 if (consume(stmt, 1, "WORK") or consume(stmt, 1, "TRANSACTION")) else 1
    if (name := _savepoint_name(stmt, start=cursor + 1)) is None:
        return
    for index in range(len(sec_state.savepoints) - 1, -1, -1):
        if sec_state.savepoints[index].name == name:
            state.restore_pending(sec_state.savepoints[index].pending)
            sec_state.savepoints = sec_state.savepoints[: index + 1]
            return


def _savepoint_name(stmt: Sequence[Token], *, start: int) -> str | None:
    cursor = start + 1 if consume(stmt, start, "SAVEPOINT") else start
    return _identifier_key(stmt[cursor]) if cursor < len(stmt) else None


def _identifier_key(token: Token) -> str:
    return _unquote(token) if token.quoted else token.text.casefold()


def _parse_reset(stmt: Sequence[Token], section_offset: int) -> _Action | None:
    if not stmt:
        return None
    offset = section_offset + stmt[0].start
    if len(stmt) == _RESET_ONE_ARG_TOKENS and consume(stmt, 1, "ALL"):
        return _Action(_ActionKind.RESET_ALL, "all", offset)
    if len(stmt) == _RESET_TWO_ARG_TOKENS and sequence(stmt, 1, ("TIME", "ZONE")):
        return _Action(_ActionKind.RESET, "timezone", offset)
    if len(stmt) == _RESET_TWO_ARG_TOKENS and sequence(stmt, 1, ("SESSION", "AUTHORIZATION")):
        return _Action(_ActionKind.RESET, "session_authorization", offset)
    if len(stmt) == _RESET_ONE_ARG_TOKENS and consume(stmt, 1, "ROLE"):
        return _Action(_ActionKind.RESET, "role", offset)
    if (parsed := _parse_guc_name(stmt, 1)) is None or parsed.cursor != len(stmt):
        return None
    return _Action(_ActionKind.RESET, parsed.setting, offset)


def _parse_set(stmt: Sequence[Token], uncommented: str, stmt_end: int, section_offset: int) -> list[_Action]:
    if (
        len(stmt) < _MIN_SET_STATEMENT_TOKENS
        or consume(stmt, 1, "LOCAL")
        or consume(stmt, 1, "TRANSACTION")
        or consume(stmt, 1, "CONSTRAINTS")
    ):
        return []
    offset = section_offset + stmt[0].start
    if sequence(stmt, 1, ("SESSION", "CHARACTERISTICS", "AS", "TRANSACTION")):
        return _parse_session_characteristics(stmt, offset)
    if sequence(stmt, 1, ("SESSION", "AUTHORIZATION")) or sequence(stmt, 1, ("SESSION", "SESSION", "AUTHORIZATION")):
        return _parse_session_authorization(stmt, uncommented, stmt_end, offset)
    cursor = 2 if consume(stmt, 1, "SESSION") else 1
    if cursor >= len(stmt):
        return []
    if consume(stmt, cursor, "ROLE"):
        return _parse_set_role(stmt, cursor, uncommented, stmt_end, offset)
    if sequence(stmt, cursor, ("TIME", "ZONE")):
        return _parse_set_time_zone(stmt, cursor + 2, uncommented, stmt_end, offset)
    if consume(stmt, cursor, "SCHEMA"):
        rhs = uncommented[stmt[cursor].start + len(stmt[cursor].text) : stmt_end].strip()
        return [_Action(_ActionKind.SET, "search_path", offset)] if rhs else []
    if consume(stmt, cursor, "NAMES"):
        return _parse_set_names(stmt, cursor + 1, uncommented, stmt_end, offset)
    if sequence(stmt, cursor, ("XML", "OPTION")):
        rhs = uncommented[stmt[cursor + 1].start + len(stmt[cursor + 1].text) : stmt_end].strip()
        return [_Action(_ActionKind.SET, "xmloption", offset)] if rhs else []
    return _parse_standard_guc_set(stmt, cursor, uncommented, stmt_end, offset)


def _parse_session_characteristics(stmt: Sequence[Token], offset: int) -> list[_Action]:
    settings: list[str] = []
    tail = stmt[_SESSION_CHARACTERISTICS_PREFIX:]
    for index in range(len(tail)):
        if sequence(tail, index, ("ISOLATION", "LEVEL")):
            settings.append("default_transaction_isolation")
        elif sequence(tail, index, ("READ", "ONLY")) or sequence(tail, index, ("READ", "WRITE")):
            settings.append("default_transaction_read_only")
        elif consume(tail, index, "DEFERRABLE"):
            settings.append("default_transaction_deferrable")
    unique = dict.fromkeys(settings) or {"default_transaction_isolation": None}
    return [_Action(_ActionKind.SET, setting, offset) for setting in unique]


def _parse_session_authorization(
    stmt: Sequence[Token],
    uncommented: str,
    stmt_end: int,
    offset: int,
) -> list[_Action]:
    keyword_index = (
        _DOUBLE_SESSION_AUTH_INDEX
        if sequence(stmt, 1, ("SESSION", "SESSION", "AUTHORIZATION"))
        else _SINGLE_SESSION_AUTH_INDEX
    )
    rhs = uncommented[stmt[keyword_index].start + len(stmt[keyword_index].text) : stmt_end].strip()
    if not rhs:
        return []
    if _is_unquoted_keyword_rhs(stmt, keyword_index + 1, rhs, frozenset({"DEFAULT"})):
        return [_Action(_ActionKind.RESET, "session_authorization", offset)]
    return [_Action(_ActionKind.SET, "session_authorization", offset)]


def _parse_set_role(
    stmt: Sequence[Token],
    role_index: int,
    uncommented: str,
    stmt_end: int,
    offset: int,
) -> list[_Action]:
    next_index = role_index + 1
    if next_index < len(stmt) and (stmt[next_index].text == "=" or consume(stmt, next_index, "TO")):
        anchor_index = next_index
        val_index = next_index + 1
    else:
        anchor_index = role_index
        val_index = next_index
    rhs = uncommented[stmt[anchor_index].start + len(stmt[anchor_index].text) : stmt_end].strip()
    if not rhs:
        return []
    if _is_unquoted_keyword_rhs(stmt, val_index, rhs, frozenset({"NONE", "DEFAULT"})) or (
        val_index == len(stmt) and _QUOTED_NONE_LITERAL.fullmatch(rhs) is not None
    ):
        return [_Action(_ActionKind.RESET, "role", offset)]
    return [_Action(_ActionKind.SET, "role", offset)]


def _parse_set_time_zone(
    stmt: Sequence[Token],
    val_index: int,
    uncommented: str,
    stmt_end: int,
    offset: int,
) -> list[_Action]:
    rhs = uncommented[stmt[val_index - 1].start + len(stmt[val_index - 1].text) : stmt_end].strip()
    if not rhs:
        return []
    if _is_unquoted_keyword_rhs(stmt, val_index, rhs, frozenset({"DEFAULT", "LOCAL"})):
        return [_Action(_ActionKind.RESET, "timezone", offset)]
    return [_Action(_ActionKind.SET, "timezone", offset)]


def _parse_set_names(
    stmt: Sequence[Token],
    val_index: int,
    uncommented: str,
    stmt_end: int,
    offset: int,
) -> list[_Action]:
    rhs = uncommented[stmt[val_index - 1].start + len(stmt[val_index - 1].text) : stmt_end].strip()
    if not rhs or _is_unquoted_keyword_rhs(stmt, val_index, rhs, frozenset({"DEFAULT"})):
        return [_Action(_ActionKind.RESET, "client_encoding", offset)]
    return [_Action(_ActionKind.SET, "client_encoding", offset)]


def _parse_standard_guc_set(
    stmt: Sequence[Token],
    cursor: int,
    uncommented: str,
    stmt_end: int,
    offset: int,
) -> list[_Action]:
    if len(stmt) < _MIN_SET_TOKENS or (parsed := _parse_guc_name(stmt, cursor)) is None:
        return []
    op_index = parsed.cursor
    if op_index >= len(stmt) or not (stmt[op_index].text == "=" or consume(stmt, op_index, "TO")):
        return []
    rhs = uncommented[stmt[op_index].start + len(stmt[op_index].text) : stmt_end].strip()
    if not rhs:
        return []
    if _is_unquoted_keyword_rhs(stmt, op_index + 1, rhs, frozenset({"DEFAULT"})):
        return [_Action(_ActionKind.RESET, parsed.setting, offset)]
    return [_Action(_ActionKind.SET, parsed.setting, offset)]


def _parse_guc_name(stmt: Sequence[Token], cursor: int) -> _ParsedGuc | None:
    if cursor >= len(stmt) or not _is_name_token(stmt[cursor]):
        return None
    first_part = _unquote(stmt[cursor])
    if not first_part:
        return None
    parts = [first_part]
    cursor += 1
    if (
        cursor + 1 < len(stmt)
        and stmt[cursor].text == "."
        and not stmt[cursor].quoted
        and _is_name_token(stmt[cursor + 1])
    ):
        second_part = _unquote(stmt[cursor + 1])
        if not second_part:
            return None
        parts.append(second_part)
        cursor += 2
    name = ".".join(parts).lower()
    return _ParsedGuc(_CANONICAL_ALIASES.get(name, name), cursor)


def _is_name_token(token: Token) -> bool:
    return token.quoted or (token.text[0].isalpha() or token.text[0] == "_")


def _unquote(token: Token) -> str:
    return token.text[1:-1].replace('""', '"') if token.quoted else token.text


def _is_unquoted_keyword_rhs(
    stmt: Sequence[Token],
    val_index: int,
    rhs: str,
    keywords: frozenset[str],
) -> bool:
    return (
        val_index + 1 == len(stmt)
        and not stmt[val_index].quoted
        and stmt[val_index].text.upper() in keywords
        and rhs.upper() in keywords
    )


def _parse_set_config_calls(stmt: Sequence[Token], uncommented: str, section_offset: int) -> list[_Action]:
    actions: list[_Action] = []
    for index, token in enumerate(stmt):
        if (close := _set_config_close_index(stmt, index, token)) is None:
            continue
        if (action := _parse_single_set_config(stmt, index, close, uncommented, section_offset)) is not None:
            actions.append(action)
    return actions


def _set_config_close_index(stmt: Sequence[Token], index: int, token: Token) -> int | None:
    if (
        not _is_set_config_name(token)
        or index + 1 >= len(stmt)
        or stmt[index + 1].quoted
        or stmt[index + 1].text != "("
        or not _is_builtin_set_config(stmt, index)
    ):
        return None
    return matching_paren(stmt, index + 1)


def _is_set_config_name(token: Token) -> bool:
    return _unquote(token) == "set_config" if token.quoted else token.text.lower() == "set_config"


def _is_builtin_set_config(stmt: Sequence[Token], index: int) -> bool:
    if index == 0 or stmt[index - 1].quoted or stmt[index - 1].text != ".":
        return True
    if index < _PG_CATALOG_PREFIX_TOKENS:
        return False
    schema_tok = stmt[index - 2]
    return _unquote(schema_tok) == "pg_catalog" if schema_tok.quoted else schema_tok.text.lower() == "pg_catalog"


def _parse_single_set_config(
    stmt: Sequence[Token],
    name_index: int,
    close_index: int,
    uncommented: str,
    section_offset: int,
) -> _Action | None:
    open_index = name_index + 1
    commas: list[int] = []
    depth = 0
    for index in range(open_index + 1, close_index):
        tok = stmt[index]
        if tok.quoted:
            continue
        if tok.text == "(":
            depth += 1
        elif tok.text == ")":
            depth -= 1
        elif tok.text == "," and depth == 0:
            commas.append(tok.start)
    if (
        len(commas) != _SET_CONFIG_COMMAS
        or _FALSE_OR_NULL_LITERAL.fullmatch(uncommented[commas[1] + 1 : stmt[close_index].start].strip()) is None
        or (setting_match := _STRING_LITERAL.fullmatch(uncommented[stmt[open_index].start + 1 : commas[0]].strip()))
        is None
    ):
        return None
    raw_setting = setting_match.group(1).replace("''", "'").strip().lower()
    if not raw_setting:
        return None
    setting = _CANONICAL_ALIASES.get(raw_setting, raw_setting)
    offset = section_offset + stmt[name_index].start
    if _NULL_LITERAL.fullmatch(uncommented[commas[0] + 1 : commas[1]].strip()) is not None:
        return _Action(_ActionKind.RESET, setting, offset, is_set_config=True)
    return _Action(_ActionKind.SET, setting, offset, is_set_config=True)


def _build_diagnostic(path: Path, source: str, code: str, item: _PendingSet, *, bom_offset: int) -> Diagnostic:
    location = source_location(source, item.offset + bom_offset)
    if item.is_set_config:
        if item.in_transaction:
            message = (
                f"Session-scoped set_config('{item.setting}', ...) persists after COMMIT; "
                f"pass true for transaction-local scope or reset {item.setting} before the migration ends."
            )
        else:
            message = (
                f"Session-scoped set_config('{item.setting}', ...) persists across migrations; "
                f"wrap transactional statements in BEGIN; ... COMMIT; with is_local = true or reset "
                f"{item.setting} before the migration ends."
            )
    elif item.in_transaction:
        message = (
            f"Session-scoped SET for {item.setting} persists after COMMIT; "
            f"use SET LOCAL or add a matching RESET before the migration ends."
        )
    else:
        message = (
            f"Session-scoped SET for {item.setting} persists across migrations; "
            f"wrap transactional statements in BEGIN; SET LOCAL ...; COMMIT; or add a matching RESET "
            f"before the migration ends."
        )
    return Diagnostic(
        path=path,
        line=location.line,
        col=location.column,
        code=code,
        message=message,
        severity=DefaultLevel.WARNING,
    )
