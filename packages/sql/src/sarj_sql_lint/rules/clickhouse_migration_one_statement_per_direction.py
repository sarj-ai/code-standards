from __future__ import annotations

from typing import TYPE_CHECKING, final, override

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
    declared_dialect,
    mask_sql,
    source_location,
)
from sarj_sql_lint.rules._review_scan import statement_spans


if TYPE_CHECKING:
    from pathlib import Path


def _is_clickhouse(path: Path, source: str) -> bool:
    return (
        any(part.casefold() == "clickhouse" for part in path.parent.parts) or declared_dialect(source) == "clickhouse"
    )


def _second_statement(masked: str, start: int, end: int) -> int | None:
    section = masked[start:end]
    starts: list[int] = []
    for left, right in statement_spans(section):
        text = section[left:right]
        if text.strip():
            starts.append(start + left + len(text) - len(text.lstrip()))
    return starts[1] if len(starts) > 1 else None


@final
class ClickhouseMigrationOneStatementPerDirection(Rule):
    id = "clickhouse-migration-one-statement-per-direction"
    code = "SARJ142"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Keep each direction of a ClickHouse dbmate migration to a single statement.",
        rationale=(
            "dbmate sends each direction of a migration file to ClickHouse as one query, and ClickHouse rejects a "
            "query that holds more than one statement. A migration that creates a table and then fills it, or "
            "creates two views, fails when it runs and stops the deploy that applies it."
        ),
        remediation="Move every statement after the first into its own migration file, one statement per direction.",
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Only dbmate migrations with a migrate:up section are checked, and only when a directory in the "
                "path is named clickhouse or the file declares -- dialect: clickhouse."
            ),
            (
                "Statements are split on semicolons outside strings, comments and double-quoted identifiers; a "
                "semicolon inside a backtick-quoted identifier is counted as a separator."
            ),
        ),
        examples={
            "table-and-backfill-in-one-up": RuleExample(
                title="Table creation and backfill in one up section",
                outcome=ExampleOutcome.MATCH,
                files={
                    "clickhouse/migrations/20260101000000_daily.sql": "-- migrate:up\n"
                    "CREATE TABLE daily (day Date, n UInt64) ENGINE = MergeTree ORDER BY day;\n"
                    "INSERT INTO daily SELECT toDate(at), count() FROM event GROUP BY 1;\n"
                    "-- migrate:down\nDROP TABLE daily;\n"
                },
                focus_path="clickhouse/migrations/20260101000000_daily.sql",
                expected_count=1,
                public=True,
            ),
            "one-statement-per-direction": RuleExample(
                title="One statement in each direction",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "clickhouse/migrations/20260101000000_daily.sql": "-- migrate:up\n"
                    "CREATE TABLE daily (day Date, n UInt64) ENGINE = MergeTree ORDER BY day;\n"
                    "-- migrate:down\nDROP TABLE daily;\n"
                },
                focus_path="clickhouse/migrations/20260101000000_daily.sql",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        directives = dbmate_directives(source)
        if not directives or not _is_clickhouse(path, source):
            return []
        masked = mask_sql(source)
        ends = [item.match.start() for item in directives[1:]] + [len(source)]
        diags: list[Diagnostic] = []
        for directive, end in zip(directives, ends, strict=True):
            offset = _second_statement(masked, directive.match.start(), end)
            if offset is None:
                continue
            location = source_location(source, offset)
            diags.append(
                Diagnostic(
                    path=path,
                    line=location.line,
                    col=location.column,
                    code=self.code,
                    message=(
                        f"This migrate:{directive.section} section holds more than one statement; ClickHouse "
                        "rejects multi-statement queries, so move each later statement into its own migration file."
                    ),
                    severity=DefaultLevel.WARNING,
                )
            )
        return diags
