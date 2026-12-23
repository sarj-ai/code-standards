from __future__ import annotations

from functools import lru_cache
import re
from typing import TYPE_CHECKING, NamedTuple, final, override

from sarj_sql_lint.rule_base import (
    POSTGRES_IDENTIFIER_CONTINUATION,
    POSTGRES_IDENTIFIER_PART,
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    in_dbmate_down_section,
    is_dump_file,
    is_generated_migration,
    is_postgres_source,
    locate,
    mask_sql,
    mask_sql_literals_and_comments,
    redirect_to_model,
    split_statements,
    sql_code_matches,
    sql_relation_key,
)
from sarj_sql_lint.rules._copy_input import mask_top_level_sql, sql_before_copy_input


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


_INTRODUCE_TRIGGER = re.compile(
    rf"(?<!{POSTGRES_IDENTIFIER_CONTINUATION})(?:CREATE\s+(?:(?:OR\s+REPLACE|CONSTRAINT|EVENT)\s+)?TRIGGER|"
    r"ALTER\s+TRIGGER|ALTER\s+EVENT\s+TRIGGER\s+[^;]+?\s+(?:ENABLE|RENAME|OWNER)|"
    r"ALTER\s+TABLE\s+[^;]+?\s+ENABLE\s+(?:(?:ALWAYS|REPLICA)\s+)?TRIGGER)"
    rf"(?!{POSTGRES_IDENTIFIER_CONTINUATION})",
    re.ASCII | re.IGNORECASE | re.DOTALL,
)

_TRIGGER_ON_TABLE = (
    rf"(?P<name>{POSTGRES_IDENTIFIER_PART})\s+{{events}}ON\s+"
    rf"(?P<table>{POSTGRES_IDENTIFIER_PART}(?:\s*\.\s*{POSTGRES_IDENTIFIER_PART})*)"
    rf"(?!{POSTGRES_IDENTIFIER_CONTINUATION}|\s*\.)"
)
_CREATE_NAMED_TRIGGER = re.compile(
    rf"(?<!{POSTGRES_IDENTIFIER_CONTINUATION})CREATE\s+(?:OR\s+REPLACE\s+)?(?:CONSTRAINT\s+)?TRIGGER\s+"
    + _TRIGGER_ON_TABLE.format(events=r'(?:BEFORE|AFTER|INSTEAD\s+OF)\s(?:"[^"]*"|[^;"]){0,1000}?\s'),
    re.ASCII | re.IGNORECASE,
)
_DROP_NAMED_TRIGGER = re.compile(
    r"(?:\A|;)\s*(?P<drop>DROP)\s+TRIGGER\s+(?:IF\s+EXISTS\s+)?"
    + _TRIGGER_ON_TABLE.format(events="")
    + r"\s*(?:CASCADE\s*|RESTRICT\s*)?(?=;|\Z)",
    re.ASCII | re.IGNORECASE,
)
_OTHER_DOWN_SECTION = re.compile(r"^[ \t]*--[ \t]*\+(?:goose|migrate)\s+down\b", re.IGNORECASE | re.MULTILINE)
_NUMBERED_MIGRATION = re.compile(r"\d+(?=\D)", re.ASCII)


class _TriggerKey(NamedTuple):
    name: tuple[str, ...]
    table: tuple[str, ...]


def _trigger_key(match: re.Match[str]) -> _TriggerKey:
    return _TriggerKey(sql_relation_key(match.group("name")), sql_relation_key(match.group("table")))


def _without_retired_triggers(path: Path, source: str, masked: str) -> str:
    created = tuple(
        sql_code_matches(_CREATE_NAMED_TRIGGER, mask_sql_literals_and_comments(source, mask_dollar_literals=True))
    )
    if not created:
        return masked
    dropped_here = _dropped_triggers(source)
    dropped_later = frozenset(key for later in _later_migrations(path) for key in _dropped_triggers(later))
    characters = list(masked)
    for match in created:
        dropped = dropped_here if in_dbmate_down_section(source, match.start()) else dropped_later
        if _trigger_key(match) in dropped:
            characters[match.start()] = " "
    return "".join(characters)


@lru_cache(maxsize=600)
def _dropped_triggers(source: str) -> frozenset[_TriggerKey]:
    if (
        "trigger" not in source.lower()
        or _OTHER_DOWN_SECTION.search(source) is not None
        or sql_before_copy_input(source) != source
    ):
        return frozenset()
    return frozenset(
        _trigger_key(match)
        for match in sql_code_matches(_DROP_NAMED_TRIGGER, mask_top_level_sql(source), group="drop")
        if not in_dbmate_down_section(source, match.start("drop"))
    )


def _later_migrations(path: Path) -> Iterator[str]:
    current = _NUMBERED_MIGRATION.match(path.name)
    if current is None:
        return
    for sibling in path.parent.glob("*.sql"):
        version = _NUMBERED_MIGRATION.match(sibling.name)
        if (
            sibling.name.lower().endswith(".down.sql")
            or version is None
            or len(version.group()) != len(current.group())
            or version.group() <= current.group()
        ):
            continue
        try:
            yield sibling.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue


@final
class NoCreateTrigger(Rule):
    id = "no-database-triggers"
    code = "SARJ114"
    documentation = RuleDocumentation(
        summary="Keep behavioral logic in application code, not database triggers.",
        rationale=(
            "Under a single-writer application architecture, triggers hide writes and state transitions from "
            "engineers reading application code and make the behavior difficult to exercise through ordinary "
            "unit-test seams. Migrations must express integrity through declarative constraints and explicit application transactions."
        ),
        remediation=(
            "Use a declarative database constraint where possible or explicit transactional application behavior; "
            "migrations cannot waive the trigger ban with inline suppressions."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reports PostgreSQL CREATE [OR REPLACE] TRIGGER, CREATE CONSTRAINT TRIGGER, CREATE EVENT TRIGGER, all ALTER TRIGGER statements, ALTER EVENT TRIGGER ENABLE/RENAME/OWNER, and ALTER TABLE ENABLE TRIGGER. DROP TRIGGER/EVENT TRIGGER and ALTER TABLE/EVENT TRIGGER DISABLE remain valid cleanup.",
            "This is an organization-specific single-writer architecture policy, not a claim that triggers are invalid.",
            "Dump files and non-PostgreSQL dialects are excluded.",
            "Scalar and nested dollar-quoted values are excluded; executable DO and routine bodies remain visible.",
            "A created trigger is not reported when a later migration in the same directory drops it at the top level of its up section. The numeric filename prefixes must have equal length, and the trigger and table names must match exactly; renames, DROP TABLE, drops inside dollar-quoted bodies, and drops in files with COPY input or Goose or sql-migrate down sections are not followed.",
            "A dbmate down section may recreate a trigger that its own up section drops.",
            "Generated migrations report against their owning model when one can be identified.",
            "Analysis stops at COPY FROM STDIN; raw payloads and commands following their terminator are not modeled.",
        ),
        aliases=("no-create-trigger",),
        examples={
            "postgres-trigger": RuleExample(
                title="Hidden trigger behavior",
                outcome=ExampleOutcome.MATCH,
                files={
                    "supabase/migrations/001.sql": "CREATE TRIGGER update_timestamp BEFORE UPDATE ON calls EXECUTE FUNCTION set_timestamp();\n"
                },
                focus_path="supabase/migrations/001.sql",
                expected_count=1,
                public=True,
            ),
            "declarative-constraint": RuleExample(
                title="Declarative database invariant",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "supabase/migrations/001.sql": "ALTER TABLE child ADD CONSTRAINT child_tenant_fk "
                    "FOREIGN KEY (organization_id, parent_id) REFERENCES parent (organization_id, id);\n"
                },
                focus_path="supabase/migrations/001.sql",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if "trigger" not in source.lower():
            return []
        source = sql_before_copy_input(source)
        if is_dump_file(source, path) or not is_postgres_source(path, source):
            return []
        model_owned = is_generated_migration(path, source)
        diagnostics: list[Diagnostic] = []
        masked = _without_retired_triggers(path, source, mask_sql(source, mask_dollar_literals=True))
        for statement in split_statements(masked):
            text = "\n".join(fragment for _, fragment in statement)
            match = _INTRODUCE_TRIGGER.search(text)
            if match is None:
                continue
            line, col = locate(statement, match.start())
            diagnostics.append(
                Diagnostic(
                    path=path,
                    line=line,
                    col=col,
                    code=self.code,
                    message=(
                        "Project architecture keeps database behavior explicit; use a declarative constraint or "
                        "transactional application behavior. Inline migration suppressions are not allowed."
                    ),
                )
            )
        return redirect_to_model(diagnostics, model_owned=model_owned)
