from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from itertools import starmap
from pathlib import PurePosixPath
import re
from typing import TYPE_CHECKING, Self, final, override

from sarj_sql_lint._postgres_ctas import mask_copy_input
from sarj_sql_lint.rule_base import (
    POSTGRES_IDENTIFIER_CONTINUATION,
    POSTGRES_IDENTIFIER_PART,
    AutofixPolicy,
    DefaultLevel,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    dbmate_section_boundaries,
    dollar_quoted_spans,
    is_dump_file,
    is_generated_migration,
    is_postgres_migration,
    mask_sql_literals_and_comments,
    normalize_sql_identifier,
    redirect_to_model,
    source_location,
    sql_code_matches,
)


if TYPE_CHECKING:
    from pathlib import Path


_QUALIFIED = rf"{POSTGRES_IDENTIFIER_PART}(?:\s*\.\s*{POSTGRES_IDENTIFIER_PART})*"
_IDENTIFIER_LIST = rf"\(\s*{POSTGRES_IDENTIFIER_PART}(?:\s*,\s*{POSTGRES_IDENTIFIER_PART})*\s*\)"
_REFERENCES = re.compile(
    rf"(?<!{POSTGRES_IDENTIFIER_CONTINUATION})REFERENCES\s+(?P<target>{_QUALIFIED})"
    rf"(?:\s*\(\s*(?:PERIOD\s+)?{POSTGRES_IDENTIFIER_PART}(?:\s*,\s*(?:PERIOD\s+)?{POSTGRES_IDENTIFIER_PART})*\s*\))?",
    re.IGNORECASE,
)
_ACTION = rf"(?:NO\s+ACTION|RESTRICT|CASCADE|SET\s+(?:NULL|DEFAULT)(?:\s*{_IDENTIFIER_LIST})?)"
_TAIL_ITEM = re.compile(
    rf"\s*(?:(?P<event>ON\s+(?P<kind>DELETE|UPDATE)\s+{_ACTION})|MATCH\s+(?:FULL|PARTIAL|SIMPLE)|"
    r"NOT\s+DEFERRABLE|DEFERRABLE|INITIALLY\s+(?:DEFERRED|IMMEDIATE)|NOT\s+VALID|NOT\s+ENFORCED|ENFORCED)"
    rf"(?!{POSTGRES_IDENTIFIER_CONTINUATION})",
    re.IGNORECASE,
)
_BLOCK_PREFIX = (
    r"(?:\s*DO\b(?:\s+LANGUAGE\s+\w+)?)?"
    r"(?:\s*(?:BEGIN|DECLARE|THEN|ELSE|LOOP)\b|\s*(?:ELS(?:E\s*)?IF|IF|(?:EXCEPTION\s+)?WHEN)\b[\s\S]*?\bTHEN\b)*"
)
_TABLE_DDL = re.compile(
    rf"{_BLOCK_PREFIX}\s*(?:CREATE\s+(?:(?:GLOBAL|LOCAL)\s+)?(?:(?:TEMP(?:ORARY)?|UNLOGGED)\s+)?TABLE|ALTER\s+TABLE)\b",
    re.IGNORECASE,
)
_STATEMENT_END = re.compile(r";")
_DO_STATEMENT = re.compile(r"\s*DO\b", re.IGNORECASE)
_DOWN_FILE = re.compile(r"\.down\.sql$", re.IGNORECASE)

_MESSAGE = (
    "Foreign key to {target} has no ON DELETE action, so parent deletes get NO ACTION by omission. "
    "State ON DELETE CASCADE, SET NULL, RESTRICT or NO ACTION to record the intended behavior."
)


@final
class RequireFkOnDelete(Rule):
    id = "require-fk-on-delete"
    code = "SARJ133"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Foreign keys added by a migration should state their ON DELETE action.",
        rationale=(
            "Without ON DELETE, PostgreSQL applies NO ACTION: deleting a referenced parent row fails with a "
            "foreign key violation at the end of the statement. When the schema author meant the children to "
            "follow the parent, the omission surfaces later as failed deletes or as application code that "
            "removes children by hand, and fixing it needs another migration that drops and recreates the "
            "constraint."
        ),
        remediation=(
            "Add the intended action to the REFERENCES clause: ON DELETE CASCADE for owned children, "
            "ON DELETE SET NULL for optional links, or ON DELETE RESTRICT / NO ACTION when parent deletes "
            "must be blocked. Writing NO ACTION explicitly keeps the default and records the decision."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks REFERENCES clauses in CREATE TABLE and ALTER TABLE statements of authored PostgreSQL "
                "migrations; GRANT REFERENCES privileges, dumps and fixture, example or test-data paths are excluded."
            ),
            (
                "Statements in a dbmate migrate:down section and files named *.down.sql are excluded, because "
                "they restore an earlier constraint exactly."
            ),
            (
                "Static CREATE TABLE and ALTER TABLE statements inside DO blocks are checked; EXECUTE strings, function bodies "
                "and foreign keys declared by ORM models are not inspected."
            ),
            "The rule records that a choice was made; it cannot judge whether the stated action is the right one.",
        ),
        examples=(
            RuleExample(
                example_id="implicit-delete-action",
                title="Foreign key without a delete action",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.sql(
                        "migrations/002_order_line.sql",
                        "-- migrate:up\n"
                        "ALTER TABLE order_line ADD CONSTRAINT order_line_order_fk\n"
                        "    FOREIGN KEY (order_id) REFERENCES purchase_order (id) NOT VALID;\n",
                    ),
                ),
                focus_path=PurePosixPath("migrations/002_order_line.sql"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="explicit-delete-action",
                title="Foreign key with a stated delete action",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.sql(
                        "migrations/002_order_line.sql",
                        "-- migrate:up\n"
                        "ALTER TABLE order_line ADD CONSTRAINT order_line_order_fk\n"
                        "    FOREIGN KEY (order_id) REFERENCES purchase_order (id) ON DELETE CASCADE NOT VALID;\n",
                    ),
                ),
                focus_path=PurePosixPath("migrations/002_order_line.sql"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        source = mask_copy_input(source)
        if (
            is_dump_file(source, path)
            or not is_postgres_migration(path, source)
            or _DOWN_FILE.search(path.name) is not None
        ):
            return []
        masked = mask_sql_literals_and_comments(source, mask_dollar_literals=True)
        down = _down_sections(source)
        statements = _Statements.scan(source, masked)
        diags: list[Diagnostic] = []
        for match in sql_code_matches(_REFERENCES, masked):
            start = match.start()
            statement_start = statements.start_unless_in_function_body(start)
            if (
                any(section.contains(start) for section in down)
                or statement_start is None
                or _TABLE_DDL.match(masked, statement_start) is None
                or _has_delete_action(masked, match.end())
            ):
                continue
            location = source_location(source, start)
            diags.append(
                Diagnostic(
                    path=path,
                    line=location.line,
                    col=location.column,
                    code=self.code,
                    message=_MESSAGE.format(target=normalize_sql_identifier(match.group("target"))),
                    severity=DefaultLevel.WARNING,
                )
            )
        return redirect_to_model(diags, model_owned=is_generated_migration(path, source))


@dataclass(frozen=True, slots=True)
class _Statements:
    masked: str
    bodies: tuple[_Section, ...]
    ends: tuple[int, ...]
    outer_ends: tuple[int, ...]

    @classmethod
    def scan(cls, source: str, masked: str) -> Self:
        bodies = tuple(starmap(_Section, dollar_quoted_spans(source)))
        ends = tuple(match.end() for match in sql_code_matches(_STATEMENT_END, masked))
        outer_ends = tuple(end for end in ends if not any(body.contains(end - 1) for body in bodies))
        return cls(masked, bodies, ends, outer_ends)

    def start_unless_in_function_body(self, offset: int) -> int | None:
        if any(body.contains(offset) for body in self.bodies):
            outer = _preceding_end(self.outer_ends, offset)
            if _DO_STATEMENT.match(self.masked, outer) is None:
                return None
        return _preceding_end(self.ends, offset)


def _preceding_end(ends: tuple[int, ...], offset: int) -> int:
    index = bisect_right(ends, offset) - 1
    return ends[index] if index >= 0 else 0


def _has_delete_action(masked: str, cursor: int) -> bool:
    while (item := _TAIL_ITEM.match(masked, cursor)) is not None:
        if item.group("kind") is not None and item.group("kind").upper() == "DELETE":
            return True
        cursor = item.end()
    return False


@dataclass(frozen=True, slots=True)
class _Section:
    start: int
    end: int

    def contains(self, offset: int) -> bool:
        return self.start <= offset < self.end


def _down_sections(source: str) -> tuple[_Section, ...]:
    boundaries = dbmate_section_boundaries(source)
    sections: list[_Section] = []
    for position, (offset, directive) in enumerate(boundaries):
        if directive.group("section") != "down":
            continue
        end = boundaries[position + 1][0] if position + 1 < len(boundaries) else len(source)
        sections.append(_Section(offset, end))
    return tuple(sections)
