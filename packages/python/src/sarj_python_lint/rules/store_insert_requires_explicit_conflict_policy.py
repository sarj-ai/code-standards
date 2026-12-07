from __future__ import annotations

from pathlib import PurePosixPath
from typing import TYPE_CHECKING, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._sql import is_store_module
from sarj_python_lint.rules._store_sql import relation_key, sql_child, store_queries
from sarj_python_lint.rules.store_insert_requires_on_conflict import StoreInsertRequiresOnConflict


if TYPE_CHECKING:
    from sqlglot import exp

    from sarj_python_lint._file_context import PythonFileContext


_UNRESOLVED_SQL_IDENTIFIER = "__sarj_store_sql_hole__"


_BAD = """from psycopg import AsyncCursor
class RowsFixture:
    def __init__(self, cursor: AsyncCursor):
        self.cursor = cursor
    async def insert(self):
        await self.cursor.execute("INSERT INTO item(id) VALUES(%s)", (1,))
"""


@final
class StoreInsertRequiresExplicitConflictPolicy(Rule):
    id = "store-insert-requires-explicit-conflict-policy"
    code = "SARJ547"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Declare SQL conflict behavior for store INSERT statements, including fixture writes.",
        rationale="A visible SQL conflict policy makes retry and fixture behavior reviewable at the write boundary. Plain INSERT can intentionally reject duplicates; record that contract with an exact rule exception.",
        remediation="Declare the intended ON CONFLICT behavior, or add an exact SARJ547 exception explaining why duplicate rejection, append-only insertion, or deliberately invalid fixture data is required. With RETURNING, DO NOTHING returns no row for a conflicting input: use DO UPDATE ... RETURNING to get every row back, or compute conflicts as the inputs missing from a DO NOTHING RETURNING result. Preserve uniqueness, errors, return shape and transaction behavior; DO NOTHING is not an automatic replacement.",
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks recovered INSERT statements reaching import-proven Psycopg execution in recognized store modules or class-owned persistence helpers, including test fixtures and direct same-class forwarding wrappers. Generated Python and unresolved SQL identifiers outside an INSERT's own RETURNING expressions abstain. Unresolved fields wholly within its RETURNING expressions cannot supply a preceding ON CONFLICT clause and do not hide a missing policy; nested INSERTs establish their own RETURNING boundary.",
            "Each recovered INSERT, including one inside a data-modifying CTE, needs its own explicit PostgreSQL ON CONFLICT clause to declare a policy. This rule does not prove its target, concurrency correctness, replay behavior or side effects. SELECT-side existence checks alone do not establish a concurrency-safe duplicate policy.",
            "Plain INSERT remains a review finding when Python handles UniqueViolation or a fixture comment states invalid-row intent; preserve those contracts with an explained exact exception.",
            "Replay-named store INSERT findings already owned by SARJ018 take precedence. This broader policy remains a warning and requires an explained exact exception for intentional database-error fixtures.",
        ),
        examples=(
            RuleExample(
                example_id="fixture-insert-policy",
                title="Fixture inserts need an explicit duplicate decision",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("tests/fixtures/rows.py", _BAD),),
                focus_path=PurePosixPath("tests/fixtures/rows.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="fixture-declared-policy",
                title="A fixture declares its duplicate behavior",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.python(
                        "tests/fixtures/rows.py", _BAD.replace("VALUES(%s)", "VALUES(%s) ON CONFLICT DO NOTHING")
                    ),
                ),
                focus_path=PurePosixPath("tests/fixtures/rows.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.generated or context.tree is None or "INSERT" not in context.source.upper():
            return []
        replay_positions = {
            (finding.line, finding.col) for finding in StoreInsertRequiresOnConflict().check_context(context)
        }
        findings: dict[tuple[int, int], Diagnostic] = {}
        for query in store_queries(context):
            if (not is_store_module(context.path) and query.owner is None) or (
                query.node.lineno,
                query.node.col_offset + 1,
            ) in replay_positions:
                continue
            if (returning := _missing_policy_returns_rows(query.statement)) is None:
                continue
            node = query.node
            findings[node.lineno, node.col_offset] = Diagnostic(
                context.path,
                node.lineno,
                node.col_offset + 1,
                self.code,
                _RETURNING_ADVICE if returning else _PLAIN_ADVICE,
                severity=Severity.WARNING,
            )
        return sorted(findings.values(), key=lambda finding: (finding.line, finding.col))


_PLAIN_ADVICE = (
    "This store INSERT has no ON CONFLICT clause. When the row has a natural or unique key, make the write "
    "idempotent: ON CONFLICT (key) DO NOTHING if a replay should be a no-op, or DO UPDATE SET col = EXCLUDED.col "
    "if the latest write should win. When a duplicate must fail (an append-only row, a fresh generated key, or a "
    "reported conflict), add an exact SARJ547 exception saying so."
)
_RETURNING_ADVICE = (
    "This store INSERT has no ON CONFLICT clause. It uses RETURNING, and DO NOTHING returns no row on conflict: "
    "use ON CONFLICT (key) DO UPDATE SET col = EXCLUDED.col RETURNING to get every row back, or DO NOTHING "
    "RETURNING and treat the inputs missing from the result as the existing rows when the caller must tell them "
    "apart. When a duplicate must fail (an append-only row, a fresh generated key, or a reported conflict), add an "
    "exact SARJ547 exception saying so."
)


def _missing_policy_returns_rows(statement: exp.Expr) -> bool | None:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- parser types load only for recovered SQL queries.

    if not _requires_explicit_conflict_policy(statement):
        return None
    return any(
        insert.args.get("conflict") is None and insert.args.get("returning") is not None
        for insert in statement.find_all(exp.Insert)
    )


def _requires_explicit_conflict_policy(statement: exp.Expr) -> bool:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- parser types load only for recovered SQL queries.

    if not isinstance(statement, exp.Query | exp.Insert | exp.Update | exp.Delete | exp.Merge | exp.Copy):
        return False
    for identifier in statement.find_all(exp.Identifier):
        if _UNRESOLVED_SQL_IDENTIFIER not in identifier.name:
            continue
        boundary = identifier.find_ancestor(exp.Returning, exp.Insert)
        if not isinstance(boundary, exp.Returning) or not isinstance(boundary.parent, exp.Insert):
            return False
    for insert in statement.find_all(exp.Insert):
        if insert.args.get("conflict") is not None:
            continue
        relation = sql_child(insert, "this")
        relation = sql_child(relation, "this") if isinstance(relation, exp.Schema) else relation
        if relation_key(relation) is not None:
            return True
    return False
