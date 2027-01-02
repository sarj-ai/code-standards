import re
from typing import TYPE_CHECKING

from sarj_python_lint.rules._postgres import parse_postgres


if TYPE_CHECKING:
    from sqlglot import exp


_CATALOGS = frozenset(
    {
        "pg_attribute",
        "pg_class",
        "pg_constraint",
        "pg_depend",
        "pg_database",
        "pg_index",
        "pg_indexes",
        "pg_locks",
        "pg_namespace",
        "pg_proc",
        "pg_settings",
        "pg_stat_activity",
        "pg_stat_user_indexes",
        "pg_stat_user_tables",
        "pg_tables",
        "pg_trigger",
        "pg_type",
    }
)
_SERVER_FUNCTIONS = frozenset(
    {
        "clock_timestamp",
        "current_setting",
        "pg_backend_pid",
        "pg_blocking_pids",
        "pg_cancel_backend",
        "pg_stat_clear_snapshot",
        "pg_stat_force_next_flush",
        "pg_terminate_backend",
        "statement_timestamp",
        "transaction_timestamp",
    }
)
_FORWARD_AMOUNT = re.compile(r"(?!.*\bago\b)[\w\s.:]+", re.IGNORECASE)


def uses_only_server_state(sql: str) -> bool:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    if (query := _only_query(sql)) is None:
        return False
    unsafe = (
        exp.Command,
        exp.Delete,
        exp.Dot,
        exp.Insert,
        exp.Into,
        exp.Lock,
        exp.Merge,
        exp.Operator,
        exp.Update,
    )
    if (
        query.find(*unsafe) is not None
        or any(identifier.quoted for identifier in query.find_all(exp.Identifier))
        or not all(_is_read_only_builtin(function) for function in query.find_all(exp.Func))
    ):
        return False
    tables = [table for table in query.find_all(exp.Table) if not _names_visible_cte(table)]
    if tables:
        return all(_is_catalog(table) for table in tables)
    return any(_asks_the_server(function) for function in query.find_all(exp.Func))


def only_locks_rows(sql: str) -> bool:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    match _only_query(sql):
        case exp.Select(expressions=[exp.Literal()]) as query:
            pass
        case _:
            return False
    return (
        query.find(exp.Lock) is not None
        and query.find(exp.With, exp.Subquery, exp.Into, exp.Dot, exp.Operator, exp.Command) is None
        and sum(1 for _ in query.find_all(exp.Select)) == 1
        and all(isinstance(function, (exp.Any, exp.Cast, exp.Connector)) for function in query.find_all(exp.Func))
    )


def selects_only_constants(sql: str) -> bool:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    query = _only_query(sql)
    if not isinstance(query, exp.Select):
        return False
    values: list[exp.Expr] = query.expressions
    return (
        bool(values)
        and _has_only(query, "expressions")
        and all(isinstance(value, (exp.Literal, exp.Placeholder)) for value in values)
    )


def only_ages_rows(sql: str) -> bool:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    update = _only_statement(sql)
    if not isinstance(update, exp.Update) or (table := update.find(exp.Table)) is None:
        return False
    assignments: list[exp.Expr] = update.expressions
    return (
        bool(assignments)
        and _has_only(update, "this", "expressions", "where")
        and update.find(exp.Query, exp.Dot, exp.Operator, exp.Command) is None
        and all(_moves_back_in_time(assignment, table) for assignment in assignments)
        and all(
            isinstance(function, (exp.Any, exp.Cast, exp.Connector, exp.MakeInterval))
            for function in update.find_all(exp.Func)
        )
    )


def _has_only(statement: exp.Expr, *parts: str) -> bool:
    return all(name in parts for name in statement.args if statement.args[name])


def _moves_back_in_time(assignment: exp.Expr, table: exp.Table) -> bool:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    if not (isinstance(assignment, exp.EQ) and isinstance(assignment.right, exp.Sub)):
        return False
    target, stored, amount = assignment.left, assignment.right.left, assignment.right.right
    return (
        isinstance(target, exp.Column)
        and isinstance(stored, exp.Column)
        and target.name == stored.name
        and stored.table in {"", table.alias_or_name}
        and _is_forward_interval(amount)
    )


def _is_forward_interval(amount: exp.Expr) -> bool:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    return (
        (
            isinstance(amount, (exp.Interval, exp.MakeInterval))
            or (isinstance(amount, exp.Cast) and amount.is_type(exp.DType.INTERVAL))
        )
        and amount.find(exp.Column, exp.Neg) is None
        and all(_FORWARD_AMOUNT.fullmatch(literal.name) is not None for literal in amount.find_all(exp.Literal))
    )


def _only_query(sql: str) -> exp.Query | None:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    match _only_statement(sql):
        case exp.Query() as query:
            return query
        case _:
            return None


def _only_statement(sql: str) -> exp.Expr | None:
    from sqlglot.errors import SqlglotError  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    try:
        statements = parse_postgres(sql)
    except SqlglotError, RecursionError:
        return None
    return statements[0] if len(statements) == 1 else None


def _asks_the_server(function: exp.Func) -> bool:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    if isinstance(function, exp.Anonymous):
        return function.name.lower() in _SERVER_FUNCTIONS
    return isinstance(function, (exp.CurrentDatabase, exp.CurrentSchema, exp.CurrentTimestamp))


def _is_read_only_builtin(function: exp.Func) -> bool:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    return _asks_the_server(function) or isinstance(
        function, (exp.Any, exp.Cast, exp.Coalesce, exp.Connector, exp.Count, exp.Exists, exp.Max, exp.Min, exp.Sum)
    )


def _is_catalog(table: exp.Table) -> bool:
    if table.catalog:
        return False
    schema = table.db.lower()
    return schema == "information_schema" or (schema in {"", "pg_catalog"} and table.name.lower() in _CATALOGS)


def _names_visible_cte(table: exp.Table) -> bool:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    if table.db:
        return False
    name = table.name.lower()
    defining: exp.CTE | None = None
    node: exp.Expr = table
    while (parent := node.parent) is not None:
        match parent:
            case exp.CTE():
                defining = parent
            case exp.With() if name in _names_visible_from(parent, defining):
                return True
            case _ if not isinstance(node, exp.With) and name in _own_cte_names(parent):
                return True
            case _:
                pass
        node = parent
    return False


def _names_visible_from(clause: exp.With, defining: exp.CTE | None) -> list[str]:
    names = _cte_names(clause)
    if clause.recursive or defining is None:
        return names
    return names[: names.index(defining.alias.lower())]


def _own_cte_names(query: exp.Expr) -> list[str]:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    return [name for clause in query.find_all(exp.With) if clause.parent is query for name in _cte_names(clause)]


def _cte_names(clause: exp.With) -> list[str]:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    return [cte.alias.lower() for cte in clause.find_all(exp.CTE) if cte.parent is clause]
