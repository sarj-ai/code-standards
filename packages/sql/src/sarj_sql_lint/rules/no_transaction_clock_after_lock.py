from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from itertools import pairwise
import re
from typing import TYPE_CHECKING, final, override

from sarj_sql_lint._postgres_ctas import mask_copy_input
from sarj_sql_lint.rule_base import (
    POSTGRES_IDENTIFIER_PART,
    AutofixPolicy,
    DefaultLevel,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    dbmate_section_boundaries,
    dbmate_transactional,
    dollar_quoted_spans,
    is_dump_file,
    is_migration_source,
    mask_sql_literals_and_comments,
    source_location,
    sql_code_matches,
)
from sarj_sql_lint.rules._review_scan import depth_zero_matches, scope_end, statement_spans


if TYPE_CHECKING:
    from pathlib import Path


_NAME = rf"{POSTGRES_IDENTIFIER_PART}(?:\s*\.\s*{POSTGRES_IDENTIFIER_PART})*"
_LOCK = re.compile(
    r"\bFOR\s+(?:NO\s+KEY\s+)?UPDATE\b"
    rf"|\bLOCK\s+(?:TABLE\s+)?(?:ONLY\s+)?{_NAME}(?:\s*,\s*{_NAME})*(?=\s+IN\b|\s*;|\s*\Z|\s+NOWAIT\b)"
    r"|\bpg_advisory_(?:xact_)?lock(?:_shared)?\s*\(",
    re.IGNORECASE,
)
_NO_WAIT = re.compile(
    rf"\s*(?:OF\s+{_NAME}(?:\s*,\s*{_NAME})*\s*)?(?:SKIP\s+LOCKED|NOWAIT)\b",
    re.IGNORECASE,
)
_LOCK_TABLE_NOWAIT = re.compile(r"[^;]*?\bNOWAIT\b", re.IGNORECASE)
_POLICY_STATEMENT = re.compile(r"\b(?:CREATE|ALTER)\s+POLICY\b", re.IGNORECASE)
_STATEMENT_START = re.compile(r"(?:\A|;|\b(?:AS|BEGIN|THEN|ELSE|LOOP))\s*\Z", re.IGNORECASE)
_TRANSACTION_END = re.compile(
    r"\b(?:COMMIT|ROLLBACK)(?:\s+(?:WORK|TRANSACTION))?(?:\s+AND\s+(?:NO\s+)?CHAIN)?\s*(?=;|\Z)", re.IGNORECASE
)
_COMPARED_BEFORE = re.compile(r"(?:(?<![=\-<>|&@])(?:<>|[<>]=?|!=)|\bBETWEEN)\s*\Z", re.IGNORECASE)
_COMPARED_AFTER = re.compile(
    r"\s*(?:[-+]\s*(?:(?!\b(?:THEN|ELSE|END|WHEN|AND|OR|WHERE|FROM|RETURNING)\b)[^,;()<>=!])*)?(?:<>|(?<!-)[<>]=?(?![<>])|!=|\bBETWEEN\b)",
    re.IGNORECASE,
)
_CLOCK = re.compile(
    r"\bNOW\s*\(\s*\)|\bCURRENT_TIMESTAMP\b(?:\s*\(\s*\d*\s*\))?|\bLOCALTIMESTAMP\b"
    r"|\b(?:transaction|statement)_timestamp\s*\(\s*\)",
    re.IGNORECASE,
)
_SET = re.compile(
    r"\bSET\b(?!\s+(?:LOCAL|SESSION|CONSTRAINTS|ROLE|TRANSACTION|SCHEMA|SEARCH_PATH|NULL|NOT|DEFAULT)\b)", re.IGNORECASE
)
_VALUES = re.compile(r"\bVALUES\b", re.IGNORECASE)
_SET_END = re.compile(r"\bWHERE\b|\bFROM\b|\bRETURNING\b", re.IGNORECASE)
_VALUES_END = re.compile(r"\bWHERE\b|\bRETURNING\b|\bON\s+CONFLICT\b", re.IGNORECASE)
_INSERT = re.compile(r"\bINSERT\s+INTO\b", re.IGNORECASE)
_SELECT = re.compile(r"\bSELECT\b", re.IGNORECASE)
_SELECT_END = re.compile(
    r"\bFROM\b|\bWHERE\b|\bRETURNING\b|\bON\s+CONFLICT\b|\bGROUP\b|\bORDER\b|\bLIMIT\b|\bUNION\b",
    re.IGNORECASE,
)
_NEW_ASSIGN = re.compile(r"\bNEW\s*\.\s*[A-Za-z_\"][\w\"]*\s*(?P<op>:=|=)(?!=)", re.IGNORECASE)
_ASSIGN_CONTEXT = re.compile(r"(?:\A|;|\bBEGIN|\bTHEN|\bELSE|\bLOOP)\s*\Z", re.IGNORECASE)
_DEFAULT = re.compile(r"\bDEFAULT\b", re.IGNORECASE)


def _units(source: str, *, migration: bool) -> list[tuple[int, int, bool]]:
    bodies = sorted(dollar_quoted_spans(source))
    units = [(start, end, True) for start, end in bodies]
    cuts = [0, *(offset for offset, _ in dbmate_section_boundaries(source)), len(source)]
    for left, right in pairwise(cuts):
        cursor = left
        in_transaction = migration and dbmate_transactional(source, left) is not False
        for start, end in bodies:
            if end <= cursor or start >= right:
                continue
            units.append((cursor, max(start, cursor), in_transaction))
            cursor = end
        units.append((cursor, right, in_transaction))
    return units


def _clock_after_lock(masked: str, start: int, end: int, *, across_statements: bool) -> list[int]:
    locks = [m.start() for m in sql_code_matches(_LOCK, masked[start:end]) if _waits(masked, start, m)]
    if not locks:
        return []
    locks = [start + offset for offset in locks]
    released = [match.start() for match in _TRANSACTION_END.finditer(masked, locks[0], end)]
    ends = [(left, right) for left, right in statement_spans(masked) if right > start and left < end]
    hits: list[int] = []
    stamped = _stamped_spans(masked, start, end)
    for clock in sql_code_matches(_CLOCK, masked[start:end]):
        position = start + clock.start()
        in_write = any(left <= position < right for left, right in stamped)
        if not in_write or _in_default(masked, position) or _is_compared(masked, position, start + clock.end()):
            continue
        if _locked_before(position, locks, released, ends, across_statements=across_statements):
            hits.append(position)
    return hits


def _is_compared(masked: str, start: int, end: int) -> bool:
    return bool(_COMPARED_BEFORE.search(masked, max(0, start - 64), start) or _COMPARED_AFTER.match(masked, end))


def _waits(masked: str, start: int, match: re.Match[str]) -> bool:
    text = match.group(0).upper()
    begin = start + match.start()
    if text.startswith("FOR"):
        statement = masked.rfind(";", 0, begin) + 1
        return not (_NO_WAIT.match(masked, start + match.end()) or _POLICY_STATEMENT.search(masked, statement, begin))
    if text.startswith("LOCK"):
        gap = begin
        while gap and masked[gap - 1].isspace():
            gap -= 1
        starts_statement = _STATEMENT_START.search(masked, max(0, gap - 8), begin)
        return starts_statement is not None and _LOCK_TABLE_NOWAIT.match(masked, start + match.end()) is None
    return True


def _in_default(masked: str, position: int) -> bool:
    statement = masked.rfind(";", 0, position) + 1
    defaults = list(_DEFAULT.finditer(masked, statement, position))
    if not defaults:
        return False
    last = defaults[-1]
    depth = 0
    for char in masked[last.end() : position]:
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth < 0:
                return False
        elif char == "," and depth == 0:
            return False
    return True


def _stamped_spans(masked: str, start: int, end: int) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for match in sql_code_matches(_SET, masked[start:end]):
        begin = start + match.end()
        stop = next(depth_zero_matches(masked, begin, _SET_END), None)
        spans.append((begin, min(end, scope_end(masked, begin), stop.start() if stop else end)))
    for match in sql_code_matches(_VALUES, masked[start:end]):
        begin = start + match.end()
        stop = next(depth_zero_matches(masked, begin, _VALUES_END), None)
        spans.append((begin, min(end, scope_end(masked, begin), stop.start() if stop else end)))
    for match in sql_code_matches(_INSERT, masked[start:end]):
        select = next(depth_zero_matches(masked, start + match.end(), _SELECT), None)
        if select is None:
            continue
        stop = next(depth_zero_matches(masked, select.end(), _SELECT_END), None)
        spans.append((select.end(), min(end, scope_end(masked, select.end()), stop.start() if stop else end)))
    for match in sql_code_matches(_NEW_ASSIGN, masked[start:end]):
        before = masked[start : start + match.start()]
        if match.group("op") == ":=" or _ASSIGN_CONTEXT.search(before):
            begin = start + match.end()
            spans.append((begin, min(end, scope_end(masked, begin))))
    return spans


def _locked_before(
    position: int,
    locks: Sequence[int],
    released: Sequence[int],
    spans: Sequence[tuple[int, int]],
    *,
    across_statements: bool,
) -> bool:
    if across_statements and (taken := bisect_left(locks, position)):
        ended = bisect_left(released, position)
        if not ended or released[ended - 1] < locks[taken - 1]:
            return True
    return _locked_in_statement(position, locks, spans)


def _locked_in_statement(position: int, locks: Sequence[int], spans: Sequence[tuple[int, int]]) -> bool:
    index = bisect_right([left for left, _ in spans], position) - 1
    left, right = spans[max(index, 0)]
    return any(left <= lock < right for lock in locks)


@final
class NoTransactionClockAfterLock(Rule):
    id = "no-transaction-clock-after-lock"
    code = "SARJ140"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary="After a row, table or advisory lock, read time with clock_timestamp() instead of NOW().",
        rationale=(
            "NOW(), CURRENT_TIMESTAMP and transaction_timestamp() return the time the transaction started, and "
            "statement_timestamp() the time the client's command started, not the time the lock was granted. A statement that waited for a lock and then stamps a row with NOW() writes "
            "a time earlier than events that committed while it waited, which breaks ordering, expiry and "
            "lease comparisons made against that column."
        ),
        remediation=(
            "Use clock_timestamp() for values written after FOR UPDATE, LOCK TABLE or an advisory "
            "lock in the same transaction. Keep NOW() where the transaction start time is the intended value."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "A lock covers later statements only inside a function or DO body, or in a migration file (one "
                "transaction by default); in other files a lock covers its own statement only."
            ),
            (
                "Only time written by an UPDATE or upsert SET list, INSERT VALUES, an INSERT ... SELECT list or a "
                "trigger assignment to NEW.<column> is reported; direct comparisons with <, >, <> or BETWEEN and column "
                "DEFAULT clauses are not, and locks taken by a called function are not seen."
            ),
            (
                "FOR UPDATE with SKIP LOCKED or NOWAIT, LOCK ... NOWAIT, pg_try_advisory_* and policy definitions do "
                "not wait and are not treated as locks. FOR SHARE is not a lock here; shared advisory locks are. "
                "Migrations marked transaction:false are checked per statement. COMMIT and ROLLBACK end a lock, "
                "but a lock in one branch still covers the other."
            ),
            (
                "A time held in a variable (v := now(), then SET at = v) is not followed, and a lock taken before a "
                "function definition does not cover statements after it."
            ),
            "The rule sees .sql files; statements embedded in application strings are not inspected.",
        ),
        examples={
            "now-after-row-lock": RuleExample(
                title="Transaction start time stamped after a row lock",
                outcome=ExampleOutcome.MATCH,
                files={
                    "queries/claim_job.sql": "UPDATE job SET claimed_at = NOW()\n"
                    "WHERE id = (SELECT id FROM job WHERE claimed_at IS NULL LIMIT 1 FOR UPDATE);\n"
                },
                focus_path="queries/claim_job.sql",
                expected_count=1,
                public=True,
            ),
            "clock-timestamp-after-row-lock": RuleExample(
                title="Wall-clock time stamped after a row lock",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "queries/claim_job.sql": "UPDATE job SET claimed_at = clock_timestamp()\n"
                    "WHERE id = (SELECT id FROM job WHERE claimed_at IS NULL LIMIT 1 FOR UPDATE);\n"
                },
                focus_path="queries/claim_job.sql",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        source = mask_copy_input(source)
        if is_dump_file(source, path) or path.name.lower().endswith(".down.sql"):
            return []
        masked = mask_sql_literals_and_comments(source, mask_dollar_literals=True)
        migration = is_migration_source(path, source)
        offsets = sorted(
            {
                offset
                for start, end, across in _units(source, migration=migration)
                for offset in _clock_after_lock(masked, start, end, across_statements=across)
            }
        )
        diags: list[Diagnostic] = []
        for offset in offsets:
            location = source_location(source, offset)
            diags.append(
                Diagnostic(
                    path=path,
                    line=location.line,
                    col=location.column,
                    code=self.code,
                    message=(
                        "Time read with NOW(), CURRENT_TIMESTAMP, transaction_timestamp() or statement_timestamp() after a lock in the same "
                        "transaction can be earlier than the moment the lock was granted; use clock_timestamp(), or an "
                        "exact SARJ140 suppression when the start time is intended."
                    ),
                    severity=DefaultLevel.ERROR,
                )
            )
        return diags
