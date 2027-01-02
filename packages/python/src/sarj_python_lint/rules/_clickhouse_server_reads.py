from typing import TYPE_CHECKING


if TYPE_CHECKING:
    from sqlglot import exp


_SYSTEM_TABLES = frozenset(
    {
        "columns",
        "data_skipping_indices",
        "databases",
        "merges",
        "mutations",
        "parts",
        "processes",
        "query_log",
        "settings",
        "tables",
    }
)
_PURE_FUNCTIONS = frozenset({"tostring"})


def reads_only_system_tables(sql: str) -> bool:
    from sqlglot import exp, parse  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.
    from sqlglot.errors import SqlglotError  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    try:
        statements = parse(sql, read="clickhouse")
    except SqlglotError, RecursionError:
        return False
    match statements:
        case [exp.Select() as query]:
            tables = tuple(query.find_all(exp.Table))
            return (
                bool(tables)
                and all(_is_system_table(table) for table in tables)
                and query.find(exp.Command, exp.Into) is None
                and all(_lists_values(clause) for clause in query.find_all(exp.In))
                and all(_is_pure(function) for function in query.find_all(exp.Func))
            )
        case _:
            return False


def _is_system_table(table: exp.Table) -> bool:
    return not table.catalog and table.db == "system" and table.name in _SYSTEM_TABLES


def _lists_values(clause: exp.In) -> bool:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    values: list[exp.Expr] = clause.expressions
    return clause.args.get("query") is not None or (
        bool(values) and all(isinstance(value, exp.Literal) for value in values)
    )


def _is_pure(function: exp.Func) -> bool:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    if isinstance(function, exp.Anonymous):
        return function.name.lower() in _PURE_FUNCTIONS
    return isinstance(
        function, (exp.Cast, exp.Concat, exp.Connector, exp.Count, exp.CurrentDatabase, exp.Max, exp.Min, exp.Sum)
    )
