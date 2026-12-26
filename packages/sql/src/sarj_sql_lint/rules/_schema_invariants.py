from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
import re
from typing import TYPE_CHECKING

from sqlglot import exp
from sqlglot.errors import SqlglotError

from sarj_sql_lint._postgres import NULLS_DISTINCT_META, parse_postgres
from sarj_sql_lint.rule_base import (
    dbmate_section_boundaries,
    dollar_quoted_spans,
    is_dump_file,
    is_generated_migration,
    is_postgres_migration,
    mask_sql,
    normalize_sql_identifier,
)
from sarj_sql_lint.rules._column_contracts import child, column_offset, unparenthesize
from sarj_sql_lint.rules._copy_input import sql_before_copy_input


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


type TableKey = tuple[str, str]

_TABLE_DDL_HEAD = re.compile(
    r"^\s*(?:CREATE\s+(?:(?:GLOBAL|LOCAL)\s+)?(?:(?:TEMP(?:ORARY)?|UNLOGGED)\s+)?TABLE|ALTER\s+TABLE)\b",
    re.IGNORECASE,
)
_NON_NEWLINE = re.compile(r"[^\r\n]")
_DOWN_FILE = re.compile(r"\.down\.sql$", re.IGNORECASE)
_SERIAL_TYPES = frozenset({exp.DataType.Type.SERIAL, exp.DataType.Type.SMALLSERIAL, exp.DataType.Type.BIGSERIAL})
_TEXT_TYPES = frozenset(
    {
        exp.DataType.Type.TEXT,
        exp.DataType.Type.VARCHAR,
        exp.DataType.Type.NVARCHAR,
        exp.DataType.Type.CHAR,
        exp.DataType.Type.NCHAR,
        exp.DataType.Type.BPCHAR,
    }
)
_TEMPORAL_TYPES = frozenset(
    {
        exp.DataType.Type.TIMESTAMP,
        exp.DataType.Type.TIMESTAMPTZ,
        exp.DataType.Type.DATE,
        exp.DataType.Type.TIME,
        exp.DataType.Type.TIMETZ,
    }
)
_NUMERIC_TYPES = frozenset(
    {
        exp.DataType.Type.SMALLINT,
        exp.DataType.Type.INT,
        exp.DataType.Type.BIGINT,
        exp.DataType.Type.DECIMAL,
        exp.DataType.Type.FLOAT,
        exp.DataType.Type.DOUBLE,
    }
)


@dataclass(frozen=True, slots=True)
class UniqueSpec:
    columns: tuple[str, ...]
    has_explicit_nulls: bool
    offset: int


@dataclass(frozen=True, slots=True)
class TableDef:
    table_key: TableKey
    offset: int
    columns: Mapping[str, exp.ColumnDef]
    column_order: tuple[exp.ColumnDef, ...]
    pk_columns: frozenset[str]
    table_uniques: tuple[UniqueSpec, ...]
    checks: tuple[exp.Expr, ...]


@dataclass(frozen=True, slots=True)
class AddedColumn:
    table_key: TableKey
    offset: int
    column: exp.ColumnDef


@dataclass(frozen=True, slots=True)
class AlteredDefault:
    table_key: TableKey
    offset: int
    column: exp.AlterColumn


@dataclass(frozen=True, slots=True)
class MigrationSchema:
    tables: tuple[TableDef, ...]
    added_columns: tuple[AddedColumn, ...]
    altered_defaults: tuple[AlteredDefault, ...]
    checks_by_table: Mapping[TableKey, list[exp.Expr]]
    set_not_null_by_table: Mapping[TableKey, set[str]]
    alter_uniques_by_table: Mapping[TableKey, list[UniqueSpec]]

    def declared_columns(self) -> Iterator[tuple[TableDef | AddedColumn, exp.ColumnDef]]:
        for table in self.tables:
            for column in table.column_order:
                yield table, column
        for added in self.added_columns:
            yield added, added.column

    def all_checks(self, key: TableKey) -> list[exp.Expr]:
        return self.checks_by_table.get(key, [])

    def is_set_not_null_later(self, key: TableKey, column: str) -> bool:
        return column in self.set_not_null_by_table.get(key, ())

    def alter_uniques(self, key: TableKey) -> list[UniqueSpec]:
        return self.alter_uniques_by_table.get(key, [])


def is_authored_postgres_migration(path: Path, source: str) -> bool:
    return (
        not path.name.lower().endswith(".generated.sql")
        and _DOWN_FILE.search(path.name) is None
        and not is_dump_file(source, path)
        and not is_generated_migration(path, source)
        and is_postgres_migration(path, source)
    )


@dataclass(slots=True)
class _MigrationBuilder:
    tables: list[TableDef]
    added_columns: list[AddedColumn]
    altered_defaults: list[AlteredDefault]
    checks_by_table: dict[TableKey, list[exp.Expr]]
    set_not_null_by_table: dict[TableKey, set[str]]
    alter_uniques_by_table: dict[TableKey, list[UniqueSpec]]

    def collect_alter(self, statement: exp.Alter, offset: int) -> None:
        key = table_key(child(statement, "this"))
        if key is None:
            return
        for action in statement.iter_expressions():
            if action.arg_key != "actions":
                continue
            self._collect_alter_action(key, action, offset)

    def _collect_alter_action(self, key: TableKey, action: exp.Expr, offset: int) -> None:
        match action:
            case exp.ColumnDef():
                if clean_column_key(action):
                    self.added_columns.append(AddedColumn(key, offset, action))
                self._collect_checks(key, action)
            case exp.AlterColumn():
                if action.args.get("allow_null") is False and (name := clean_column_key(action)):
                    self.set_not_null_by_table[key].add(name)
                if child(action, "default") is not None and clean_column_key(action):
                    self.altered_defaults.append(AlteredDefault(key, offset, action))
            case exp.AddConstraint():
                self._collect_checks(key, action)
                self._collect_alter_uniques(key, action, offset)
            case _:
                self._collect_checks(key, action)

    def _collect_checks(self, key: TableKey, node: exp.Expr) -> None:
        for check in node.find_all(exp.CheckColumnConstraint):
            if (expression := child(check, "this")) is not None:
                self.checks_by_table[key].append(expression)

    def _collect_alter_uniques(self, key: TableKey, action: exp.AddConstraint, offset: int) -> None:
        for item in action.iter_expressions():
            for unique, anchor in _iter_unique_constraints(item):
                spec = _unique_spec(unique, anchor, offset)
                if spec is not None:
                    self.alter_uniques_by_table[key].append(spec)


def _iter_unique_constraints(item: exp.Expr) -> Iterator[tuple[exp.UniqueColumnConstraint, exp.Expr]]:
    match item:
        case exp.UniqueColumnConstraint():
            yield item, item
        case exp.Constraint():
            for expr in item.iter_expressions():
                if isinstance(expr, exp.UniqueColumnConstraint):
                    yield expr, item
        case _:
            return


def parse_migration_schema(source: str) -> MigrationSchema:
    builder = _MigrationBuilder(
        tables=[],
        added_columns=[],
        altered_defaults=[],
        checks_by_table=defaultdict(list),
        set_not_null_by_table=defaultdict(set),
        alter_uniques_by_table=defaultdict(list),
    )

    for offset, statement in _iter_ddl_statements(source):
        if isinstance(statement, exp.Create) and statement.kind == "TABLE":
            table_def = _parse_create_table(statement, offset)
            if table_def is not None:
                builder.tables.append(table_def)
                builder.checks_by_table[table_def.table_key].extend(table_def.checks)
        elif isinstance(statement, exp.Alter) and statement.kind == "TABLE":
            builder.collect_alter(statement, offset)

    return MigrationSchema(
        tables=tuple(builder.tables),
        added_columns=tuple(builder.added_columns),
        altered_defaults=tuple(builder.altered_defaults),
        checks_by_table=dict(builder.checks_by_table),
        set_not_null_by_table=dict(builder.set_not_null_by_table),
        alter_uniques_by_table=dict(builder.alter_uniques_by_table),
    )


def _iter_ddl_statements(source: str) -> Iterator[tuple[int, exp.Expr]]:
    trimmed = sql_before_copy_input(source)
    masked = mask_sql(trimmed, mask_dollar_literals=True)
    for span_start, span_end in dollar_quoted_spans(trimmed):
        masked = masked[:span_start] + _NON_NEWLINE.sub(" ", masked[span_start:span_end]) + masked[span_end:]
    down_sections = _down_sections(trimmed)
    start = 0
    for separator in (*[match.start() for match in re.finditer(r";", masked)], len(masked)):
        chunk_masked = masked[start:separator]
        stmt_offset = start + (len(chunk_masked) - len(chunk_masked.lstrip()))
        if _TABLE_DDL_HEAD.match(chunk_masked) is not None and not _in_sections(stmt_offset, down_sections):
            try:
                statements = parse_postgres(trimmed[start:separator])
            except SqlglotError, RecursionError:
                statements = []
            for statement in statements:
                if statement is not None and statement.find(exp.Command) is None:
                    yield start, statement
        start = separator + 1


def _down_sections(source: str) -> tuple[tuple[int, int], ...]:
    boundaries = dbmate_section_boundaries(source)
    sections: list[tuple[int, int]] = []
    for index, (offset, directive) in enumerate(boundaries):
        if directive.group("section") != "down":
            continue
        end = boundaries[index + 1][0] if index + 1 < len(boundaries) else len(source)
        sections.append((offset, end))
    return tuple(sections)


def _in_sections(offset: int, sections: tuple[tuple[int, int], ...]) -> bool:
    return any(start <= offset < end for start, end in sections)


@dataclass(slots=True)
class _TableAccumulator:
    offset: int
    columns: dict[str, exp.ColumnDef]
    column_order: list[exp.ColumnDef]
    pk_columns: set[str]
    table_uniques: list[UniqueSpec]

    def collect(self, item: exp.Expr) -> bool:
        match item:
            case exp.ColumnDef():
                col_name = clean_column_key(item)
                if not col_name or col_name in self.columns:
                    return False
                self.columns[col_name] = item
                self.column_order.append(item)
                if has_inline_primary_key(item):
                    self.pk_columns.add(col_name)
            case exp.PrimaryKey():
                self.pk_columns.update(_extract_key_columns(item))
            case exp.UniqueColumnConstraint():
                if (spec := _unique_spec(item, item, self.offset)) is not None:
                    self.table_uniques.append(spec)
            case exp.Constraint():
                self._collect_constraint(item)
            case _:
                pass
        return True

    def _collect_constraint(self, item: exp.Expr) -> None:
        for expr in item.iter_expressions():
            match expr:
                case exp.PrimaryKey():
                    self.pk_columns.update(_extract_key_columns(expr))
                case exp.UniqueColumnConstraint():
                    if (spec := _unique_spec(expr, item, self.offset)) is not None:
                        self.table_uniques.append(spec)
                case _:
                    pass


def _parse_create_table(statement: exp.Create, offset: int) -> TableDef | None:
    if statement.find(exp.InheritsProperty) is not None or not isinstance(
        schema := child(statement, "this"), exp.Schema
    ):
        return None
    if any(not identifier.name for identifier in schema.find_all(exp.Identifier)):
        return None
    if (key := table_key(child(schema, "this"))) is None:
        return None

    acc = _TableAccumulator(offset=offset, columns={}, column_order=[], pk_columns=set(), table_uniques=[])
    for item in schema.iter_expressions():
        if not acc.collect(item):
            return None

    checks = tuple(
        expression
        for check in schema.find_all(exp.CheckColumnConstraint)
        if (expression := child(check, "this")) is not None
    )
    return TableDef(
        table_key=key,
        offset=offset,
        columns=acc.columns,
        column_order=tuple(acc.column_order),
        pk_columns=frozenset(acc.pk_columns),
        table_uniques=tuple(acc.table_uniques),
        checks=checks,
    )


def _extract_key_columns(node: exp.PrimaryKey) -> list[str]:
    names: list[str] = []
    for expr in node.iter_expressions():
        if expr.arg_key != "expressions":
            continue
        target = child(expr, "this") if isinstance(expr, exp.Ordered) else expr
        if target is not None:
            name = normalize_sql_identifier(target.sql(dialect="postgres", comments=False))
            if name:
                names.append(name)
    return names


def _unique_spec(unique: exp.UniqueColumnConstraint, anchor: exp.Expr, statement_offset: int) -> UniqueSpec | None:
    inner = child(unique, "this")
    if not isinstance(inner, exp.Schema):
        return None
    cols: list[str] = []
    for expr in inner.iter_expressions():
        if expr.arg_key != "expressions":
            continue
        target = child(expr, "this") if isinstance(expr, exp.Ordered) else expr
        if not isinstance(target, exp.Identifier | exp.Column):
            return None
        name = normalize_sql_identifier(target.sql(dialect="postgres", comments=False))
        if not name:
            return None
        cols.append(name)
    if not cols:
        return None
    node_offset = _first_meta_offset(anchor)
    return UniqueSpec(
        columns=tuple(cols),
        has_explicit_nulls=unique.args.get("nulls") is True or NULLS_DISTINCT_META in unique.meta,
        offset=statement_offset + node_offset,
    )


def _first_meta_offset(node: exp.Expr) -> int:
    if isinstance(start := node.meta.get("start"), int):
        return start
    for descendant in node.walk():
        if isinstance(start := descendant.meta.get("start"), int):
            return start
    return 0


def table_key(node: exp.Expr | None) -> TableKey | None:
    if not isinstance(node, exp.Table):
        return None
    table_ident = child(node, "this")
    if not isinstance(table_ident, exp.Identifier) or not table_ident.name:
        return None
    table_name = normalize_sql_identifier(table_ident.sql(dialect="postgres", comments=False))
    db_ident = child(node, "db")
    if isinstance(db_ident, exp.Identifier):
        if not db_ident.name:
            return None
        schema_name = normalize_sql_identifier(db_ident.sql(dialect="postgres", comments=False))
    else:
        schema_name = "public"
    return (schema_name, table_name)


def clean_column_key(node: exp.Column | exp.ColumnDef | exp.AlterColumn) -> str:
    if (identifier := child(node, "this")) is None:
        return ""
    return normalize_sql_identifier(identifier.sql(dialect="postgres", comments=False))


def has_not_null(column: exp.ColumnDef) -> bool:
    if any(
        isinstance(item.kind, exp.NotNullColumnConstraint) and item.kind.args.get("allow_null") is not True
        for item in column.constraints
    ):
        return True
    if isinstance(column.kind, exp.DataType):
        if column.kind.is_type(*_SERIAL_TYPES):
            return True
        if column.kind.is_type(exp.DataType.Type.ARRAY) and any(
            item.arg_key == "values" and isinstance(item, exp.Not) and isinstance(child(item, "this"), exp.Null)
            for item in column.kind.iter_expressions()
        ):
            return True
    return False


def has_inline_primary_key(column: exp.ColumnDef) -> bool:
    return any(isinstance(item.kind, exp.PrimaryKeyColumnConstraint) for item in column.constraints)


def has_inline_unique(column: exp.ColumnDef) -> bool:
    return any(isinstance(item.kind, exp.UniqueColumnConstraint) for item in column.constraints)


def is_generated_or_identity(column: exp.ColumnDef) -> bool:
    return any(
        isinstance(item.kind, (exp.ComputedColumnConstraint, exp.GeneratedAsIdentityColumnConstraint))
        for item in column.constraints
    )


def default_expression(column: exp.ColumnDef) -> exp.Expr | None:
    for item in column.constraints:
        if isinstance(item.kind, exp.DefaultColumnConstraint):
            return child(item.kind, "this")
    return None


def unwrap_cast_and_parens(expr: exp.Expr) -> exp.Expr:
    current = unparenthesize(expr)
    while isinstance(current, exp.Cast):
        inner = child(current, "this")
        if inner is None:
            break
        current = unparenthesize(inner)
    return current


def is_null_default(expr: exp.Expr) -> bool:
    return isinstance(unwrap_cast_and_parens(expr), exp.Null)


def string_literal_default(expr: exp.Expr) -> str | None:
    unwrapped = unwrap_cast_and_parens(expr)
    if isinstance(unwrapped, exp.Literal) and unwrapped.is_string:
        return unwrapped.name
    return None


def is_text_column(column: exp.ColumnDef) -> bool:
    return is_text_type(column.kind)


def is_text_type(kind: exp.Expr | None) -> bool:
    return isinstance(kind, exp.DataType) and kind.is_type(*_TEXT_TYPES)


def is_temporal_column(column: exp.ColumnDef) -> bool:
    return isinstance(column.kind, exp.DataType) and column.kind.is_type(*_TEMPORAL_TYPES)


def is_numeric_column(column: exp.ColumnDef) -> bool:
    return isinstance(column.kind, exp.DataType) and column.kind.is_type(*_NUMERIC_TYPES)


def check_references_column(check: exp.Expr, col_name: str) -> bool:
    return any(not column.table and clean_column_key(column) == col_name for column in check.find_all(exp.Column))


def column_source_offset(statement_offset: int, column: exp.ColumnDef | exp.AlterColumn) -> int:
    return statement_offset + column_offset(column)
