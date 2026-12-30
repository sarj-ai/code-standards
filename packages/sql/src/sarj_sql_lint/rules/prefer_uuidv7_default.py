from __future__ import annotations

from bisect import bisect_left
from collections.abc import Sequence
import re
from typing import TYPE_CHECKING, final, override

from sarj_sql_lint._postgres_ctas import mask_copy_input
from sarj_sql_lint.rule_base import (
    POSTGRES_IDENTIFIER_CONTINUATION,
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    is_dump_file,
    is_generated_migration,
    mask_sql_literals_and_comments,
    redirect_to_model,
    source_location,
    sql_code_matches,
)
from sarj_sql_lint.rules._later_checks import is_rollback, later_defaults
from sarj_sql_lint.rules._schema_invariants import (
    clean_column_key,
    column_source_offset,
    default_expression,
    is_authored_postgres_migration,
    parse_migration_schema,
)


if TYPE_CHECKING:
    from pathlib import Path


PATTERN = re.compile(
    rf'(?<!{POSTGRES_IDENTIFIER_CONTINUATION})(?:(?ai:gen_random_uuid|uuid_generate_v4|uuidv4)\b|(?-i:"gen_random_uuid"|"uuid_generate_v4"|"uuidv4"))[ \t\r\n\f\v]*\(',
    re.IGNORECASE,
)

_MESSAGE = (
    "`{name}()` generates a random UUIDv4 — use `uuidv7()` (Postgres 18). "
    "Random keys scatter inserts across every B-tree leaf page; UUIDv7 is "
    "time-ordered, so inserts append to the index's right edge."
)


_COLUMN_SEPARATORS = frozenset(",;")


def _replaced_defaults(path: Path, source: str, calls: Sequence[int]) -> set[int]:
    if not calls or not is_authored_postgres_migration(path, source):
        return set()
    replaced: set[int] = set()
    for declaration, column in parse_migration_schema(source).declared_columns():
        if (expression := default_expression(column)) is None:
            continue
        default = expression.sql(dialect="postgres", comments=False).lower()
        if PATTERN.search(default) is None:
            continue
        begin = column_source_offset(declaration.offset, column)
        index = bisect_left(calls, begin)
        if index == len(calls) or not _COLUMN_SEPARATORS.isdisjoint(source[begin : calls[index]]):
            continue
        live = later_defaults(path, source, declaration, clean_column_key(column), default)
        if not any(PATTERN.search(text) for text in live):
            replaced.add(calls[index])
    return replaced


@final
class PreferUuidv7Default(Rule):
    id = "prefer-uuidv7-default"
    code = "SARJ109"
    documentation = RuleDocumentation(
        summary="`gen_random_uuid()` emits a random UUIDv4 — use `uuidv7()` so keys are time-ordered.",
        rationale="Random UUID keys scatter inserts across a B-tree, while time-ordered UUIDv7 values preserve index locality.",
        remediation="Use the PostgreSQL uuidv7() function for generated UUID defaults and values. When the migration has already run, leave it unchanged and replace the default with ALTER TABLE ... ALTER COLUMN ... SET DEFAULT uuidv7() in a new migration.",
        category=RuleCategory.PERFORMANCE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "uuidv7() requires PostgreSQL 18 or an equivalent extension-provided function.",
            "PostgreSQL gen_random_uuid() and uuidv4(), and uuid-ossp uuid_generate_v4(), are covered.",
            "A CREATE TABLE or ADD COLUMN default is accepted when later migrations under the same migrations directory leave the column without a random default, or drop the column or table. Table renames and SET SCHEMA are followed, and so is a CREATE TABLE ... (LIKE ... INCLUDING DEFAULTS or ALL) copy once the original table is dropped; column renames and files over 1 MB are not.",
            "The only dynamic SQL followed is a DO block that runs ALTER TABLE %I.%I ALTER COLUMN %I SET DEFAULT for every information_schema.columns row with one table_schema and one column_default. Conditions around it are not evaluated.",
            "Rollback sections and down.sql files are skipped, because they restore an earlier schema.",
        ),
        examples={
            "random-uuid-default": RuleExample(
                title="Random UUID default",
                outcome=ExampleOutcome.MATCH,
                files={
                    "migrations/001_calls.sql": "CREATE TABLE call (id UUID PRIMARY KEY DEFAULT gen_random_uuid());\n",  # sarj-noqa: SARJ053 -- documented rejected example
                },
                focus_path="migrations/001_calls.sql",
                expected_count=1,
                public=True,
            ),
            "time-ordered-uuid-default": RuleExample(
                title="Time-ordered UUID default",
                outcome=ExampleOutcome.NO_MATCH,
                files={"migrations/001_calls.sql": "CREATE TABLE call (id UUID PRIMARY KEY DEFAULT uuidv7());\n"},
                focus_path="migrations/001_calls.sql",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        source = mask_copy_input(source)
        if is_dump_file(source, path):
            return []
        model_owned = is_generated_migration(path, source)
        matches = [
            match
            for match in sql_code_matches(PATTERN, mask_sql_literals_and_comments(source, mask_dollar_literals=True))
            if not is_rollback(path, source, match.start())
        ]
        replaced = _replaced_defaults(path, source, [match.start() for match in matches])
        diags: list[Diagnostic] = []
        for match in matches:
            if match.start() in replaced:
                continue
            location = source_location(source, match.start())
            diags.append(
                Diagnostic(
                    path=path,
                    line=location.line,
                    col=location.column,
                    code=self.code,
                    message=_MESSAGE.format(name=match.group().split("(", 1)[0].strip().strip('"').lower()),
                )
            )
        return redirect_to_model(diags, model_owned=model_owned)
