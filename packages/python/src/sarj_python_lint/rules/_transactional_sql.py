from __future__ import annotations

import ast
from collections.abc import Collection
from dataclasses import dataclass
from functools import cached_property, lru_cache
from itertools import pairwise
import re
from typing import TYPE_CHECKING, final

from sarj_python_lint.rules._ast_index import walk
from sarj_python_lint.rules._sql import SQL_LITERALS, literal_node_ids, sql_string_value


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence

    from sqlglot import exp
    from sqlglot.tokenizer_core import Token, TokenType

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._nominal_project import NominalScope, NominalSource
    from sarj_python_lint.rules._resource_provenance import ResourceProvenance


_DRIVERS = (
    ("postgres", ("asyncpg", "psycopg", "psycopg2", "psycopg_pool", "sqlalchemy.dialects.postgresql")),
    ("sqlite", ("sqlite3", "aiosqlite", "sqlalchemy.dialects.sqlite")),
    ("mysql", ("mysql.connector", "pymysql", "aiomysql", "asyncmy", "sqlalchemy.dialects.mysql")),
    (
        "analytical",
        (
            "clickhouse_connect",
            "clickhouse_driver",
            "asynch",
            "google.cloud.bigquery",
            "duckdb",
            "snowflake.connector",
            "trino",
            "pyathena",
            "databricks.sql",
        ),
    ),
)
_CONNECTION_METHODS = frozenset({"connection", "cursor", "acquire"})
_QUERY_METHODS = frozenset(
    {"execute", "executemany", "fetch", "fetchall", "fetchone", "fetchrow", "fetchval", "prepare", "query", "command"}
)
_QUERY_KEYWORDS = frozenset({"query", "sql", "statement", "command", "operation"})
_NATIVE_CONNECTIONS = frozenset(
    {
        "asyncpg.connect",
        "asyncpg.create_pool",
        "asyncpg.Connection",
        "asyncpg.Pool",
        "psycopg.connect",
        "psycopg.Connection",
        "psycopg.Connection.connect",
        "psycopg.AsyncConnection",
        "psycopg.AsyncConnection.connect",
        "psycopg.Cursor",
        "psycopg.AsyncCursor",
        "psycopg2.connect",
        "psycopg2.extensions.connection",
        "psycopg2.extensions.cursor",
        "psycopg_pool.ConnectionPool",
        "psycopg_pool.AsyncConnectionPool",
        "sqlite3.connect",
        "sqlite3.Connection",
        "sqlite3.Cursor",
        "aiosqlite.connect",
        "aiosqlite.Connection",
        "aiosqlite.Cursor",
        "pymysql.connect",
        "pymysql.Connection",
        "pymysql.connections.Connection",
        "mysql.connector.connect",
        "mysql.connector.MySQLConnection",
        "mysql.connector.connection.MySQLConnection",
        "mysql.connector.pooling.MySQLConnectionPool",
        "aiomysql.connect",
        "aiomysql.create_pool",
        "aiomysql.Connection",
        "aiomysql.Pool",
        "asyncmy.connect",
        "asyncmy.create_pool",
        "asyncmy.Connection",
        "asyncmy.Pool",
    }
)
_SELECT = re.compile(r"\bSELECT\b", re.IGNORECASE)
_PATTERN_HINT = re.compile(r"\b(?:I?LIKE|SIMILAR)\b|~", re.IGNORECASE)
_PLACEHOLDER = re.compile(r"%(?:\([^)]+\))?s")
_POSTGRES_PLACEHOLDER = re.compile(r"%%|%(?:\([^)]+\))?[sbt]")
_FORMAT_HOLE = re.compile(r"(?<!\{)\{(?:[A-Za-z_]\w*|\d*)\}(?!\})")
_SQL_HOLE = "__sarj_sql_hole__"
_OVERRIDE_SOURCES = frozenset({"typing", "typing_extensions"})
_MAX_WRAPPER_DEPTH = 8


@dataclass(frozen=True, slots=True)
class TransactionalQuery:
    node: ast.expr
    sql: str
    dialect: str
    composed: bool


@dataclass(frozen=True, slots=True)
class _RecoveredQuery:
    node: ast.expr
    sql: str
    format_call: ast.Call | None = None


@dataclass(frozen=True, slots=True)
class _ForwardedArgument:
    expression: ast.expr
    call: ast.Call
    owner: ast.ClassDef


@dataclass(frozen=True, slots=True)
class _ParsedStatement:
    expression: exp.Expr
    text: str


def query_signal(sql: str, *, dialect: str = "postgres") -> str | None:
    if _SELECT.search(sql) is None:
        return None
    for statement in _parsed_statements(sql, dialect) or ():
        if (signal := _statement_signal(statement.expression, statement.text, dialect)) is not None:
            return signal
    return None


@lru_cache(maxsize=1)
def _parsed_statements(sql: str, dialect: str) -> tuple[_ParsedStatement, ...] | None:
    from sarj_sql_lint.postgres_policy import parse_postgres  # ruff: ignore[import-outside-top-level] -- paired with the lazy parser.
    import sqlglot  # ruff: ignore[import-outside-top-level] -- SQL parsing is unnecessary for unrelated Python.
    from sqlglot.errors import SqlglotError  # ruff: ignore[import-outside-top-level] -- paired with the lazy parser.

    try:
        prepared = _prepared_sql(sql, dialect)
        return tuple(
            _ParsedStatement(statement, text)
            for text in _statement_texts(prepared, dialect)
            for statement in (parse_postgres(text) if dialect == "postgres" else sqlglot.parse(text, read=dialect))
            if statement is not None
        )
    except SqlglotError, RecursionError:
        return None


def unparsed_signal(query: TransactionalQuery) -> str | None:
    if not query.composed or _parsed_statements(query.sql, query.dialect) is not None:
        return None
    import sqlglot  # ruff: ignore[import-outside-top-level] -- tokenize only composed SQL that does not parse.
    from sqlglot.errors import SqlglotError  # ruff: ignore[import-outside-top-level] -- paired with the lazy tokenizer.
    from sqlglot.tokenizer_core import TokenType  # ruff: ignore[import-outside-top-level] -- paired with the lazy tokenizer.

    try:
        tokens = sqlglot.tokenize(_prepared_sql(query.sql, query.dialect), read=query.dialect)
    except SqlglotError, RecursionError:
        return None
    for index, (token, following) in enumerate(pairwise(tokens)):
        match token.token_type, following.token_type:
            case TokenType.SELECT, TokenType.DISTINCT:
                return "DISTINCT"
            case TokenType.GROUP_BY, _:
                return "GROUP BY"
            case ((TokenType.UNION | TokenType.INTERSECT | TokenType.EXCEPT), kind) if kind is not TokenType.ALL:
                return "deduplicating set operation"
            case kind, TokenType.L_PAREN if (
                kind is not TokenType.IDENTIFIER
                and (index == 0 or tokens[index - 1].token_type is not TokenType.DOT)
                and (signal := query_signal(f"SELECT {token.text}(value)")) is not None
            ):
                return signal
            case _:
                pass
    return None


def fills_template(template: str, sql: str) -> bool:
    position = 0
    for part in _FORMAT_HOLE.split(template):
        if (found := sql.find(part, position)) < 0:
            return False
        position = found + len(part)
    return True


def pattern_match_signal(sql: str) -> str | None:
    if _PATTERN_HINT.search(sql) is None:
        return None
    import sqlglot  # ruff: ignore[import-outside-top-level] -- tokenize only pattern candidates.
    from sqlglot.errors import SqlglotError  # ruff: ignore[import-outside-top-level] -- paired with the lazy tokenizer.
    from sqlglot.tokenizer_core import TokenType  # ruff: ignore[import-outside-top-level] -- paired with the lazy tokenizer.

    operators = {
        TokenType.LIKE: "LIKE",
        TokenType.ILIKE: "ILIKE",
        TokenType.SIMILAR_TO: "SIMILAR TO",
        TokenType.RLIKE: "regex match (~)",
        TokenType.IRLIKE: "regex match (~*)",
    }
    operand_starts = {
        TokenType.AND,
        TokenType.CASE,
        TokenType.ELSE,
        TokenType.HAVING,
        TokenType.NOT,
        TokenType.ON,
        TokenType.OR,
        TokenType.SELECT,
        TokenType.THEN,
        TokenType.WHEN,
        TokenType.WHERE,
    }
    try:
        tokens = sqlglot.tokenize(_POSTGRES_PLACEHOLDER.sub("?", sql), read="postgres")
    except SqlglotError, RecursionError:
        return None
    for index, token in enumerate(tokens):
        if (label := operators.get(token.token_type)) is None:
            continue
        before = tokens[max(index - 2, 0) : index]
        if before and before[-1].text == "!":
            before = before[:-1]
        if token.token_type is not TokenType.RLIKE or (before and _ends_operand(before[-1], operand_starts)):
            return label
    return None


def _ends_operand(token: Token, operand_starts: Collection[TokenType]) -> bool:
    from sqlglot.tokenizer_core import TokenType  # ruff: ignore[import-outside-top-level] -- paired with the lazy tokenizer.

    if token.token_type in operand_starts:
        return False
    return token.token_type is TokenType.STRING or token.text in {")", "]", "?"} or token.text[-1:].isalnum()


def _prepared_sql(sql: str, dialect: str) -> str:
    parameters = _POSTGRES_PLACEHOLDER if dialect == "postgres" else _PLACEHOLDER
    prepared = _FORMAT_HOLE.sub(
        _SQL_HOLE,
        parameters.sub(lambda match: ("%" if match.group() == "%%" else "?").ljust(len(match.group())), sql),
    )
    if dialect == "postgres":
        from sarj_sql_lint.postgres_policy import normalize_postgres_ctas  # ruff: ignore[import-outside-top-level] -- recover PostgreSQL temporary-table queries only after the SELECT gate.

        prepared = normalize_postgres_ctas(prepared)
        if "EXPLAIN" in prepared.upper():
            from sarj_sql_lint.postgres_policy import normalize_postgres_explain  # ruff: ignore[import-outside-top-level] -- only executing EXPLAIN needs native token normalization.

            prepared = normalize_postgres_ctas(normalize_postgres_explain(prepared))
    if "GROUP" in prepared.upper() and ("/*" in prepared or "--" in prepared):
        from sarj_sql_lint.postgres_policy import normalize_group_comments  # ruff: ignore[import-outside-top-level] -- paired with the lazy tokenizer.
        import sqlglot  # ruff: ignore[import-outside-top-level] -- tokenize only GROUP candidates with comments.

        return normalize_group_comments(prepared, sqlglot.tokenize(prepared, read=dialect))
    return prepared


def _statement_texts(sql: str, dialect: str) -> Iterator[str]:
    if ";" not in sql:
        yield sql
        return
    import sqlglot  # ruff: ignore[import-outside-top-level] -- split only multi-statement candidates.
    from sqlglot.tokenizer_core import TokenType  # ruff: ignore[import-outside-top-level] -- quoted semicolons are data.

    start = 0
    for token in sqlglot.tokenize(sql, read=dialect):
        if token.token_type is TokenType.SEMICOLON:
            yield sql[start : token.start]
            start = token.end + 1
    yield sql[start:]


def _statement_signal(statement: exp.Expr, sql: str, dialect: str) -> str | None:
    from sarj_sql_lint.postgres_policy import aggregate_name  # ruff: ignore[import-outside-top-level] -- paired with the lazy parser.
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- paired with the lazy parser.

    if isinstance(statement, exp.Describe) and statement.args.get("style") != "ANALYZE":
        return None
    for node in statement.walk():
        if isinstance(node, exp.SetOperation) and node.args.get("distinct") is not False:
            return "deduplicating set operation"
        if isinstance(node, exp.Select):
            if node.args.get("distinct") is not None:
                return "DISTINCT"
            if node.args.get("group") is not None:
                return "GROUP BY"
        if node.find_ancestor(exp.Select) is not None and (name := aggregate_name(node, sql, dialect)) is not None:
            return f"{name} aggregate"
    return None


def transactional_queries(context: PythonFileContext) -> Iterator[TransactionalQuery]:
    dialects = _imported_dialects(context)
    if not dialects or dialects == {"analytical"}:
        return
    queries = tuple(_recover_queries(context))
    if not queries:
        return
    if "analytical" not in dialects and _has_analytical_wrapper(context):
        dialects.add("analytical")
    single = next(iter(dialects)) if len(dialects) == 1 else None
    for candidate in queries:
        dialect = single or _executing_dialect(candidate.format_call or candidate.node, context)
        if dialect is None or dialect == "analytical":
            continue
        sql = _candidate_sql(candidate, dialect, context)
        if sql is not None and _SELECT.search(sql) is not None:
            composed = dialect == "postgres" and _is_composed(candidate.node, context)
            yield TransactionalQuery(candidate.node, sql, dialect, composed)


def _is_composed(node: ast.expr, context: PythonFileContext) -> bool:
    if isinstance(node, ast.TemplateStr):
        return True
    constructor = context.parents.get(node)
    return isinstance(constructor, ast.Call) and _sql_constructor_argument(constructor, context) is node


def _candidate_sql(candidate: _RecoveredQuery, dialect: str, context: PythonFileContext) -> str | None:
    if candidate.format_call is not None:
        return candidate.sql if dialect == "postgres" else None
    sql = candidate.sql
    if dialect == "postgres" and "{" in sql:
        sql = _psycopg_fields(candidate.node, sql, context)
    if isinstance(candidate.node, ast.Name) and (
        sql == candidate.sql
        or query_signal(candidate.sql) is not None
        or pattern_match_signal(candidate.sql) is not None
    ):
        return None
    return sql


def _psycopg_format_call(node: ast.expr, context: PythonFileContext) -> ast.Call | None:
    constructor = context.parents.get(node)
    if isinstance(node, ast.Name) and isinstance(constructor, ast.Attribute):
        method = constructor
    else:
        if not isinstance(constructor, ast.Call) or constructor.args != [node] or constructor.keywords:
            return None
        method = context.parents.get(constructor)
    if not isinstance(method, ast.Attribute) or method.attr != "format":
        return None
    call = context.parents.get(method)
    if not isinstance(call, ast.Call) or call.func is not method or any(item.arg is None for item in call.keywords):
        return None
    if isinstance(constructor, ast.Call):
        if context.static_resource_provenance.runtime_import_name(constructor.func) != "psycopg.sql.SQL":
            return None
    elif not isinstance(node, ast.Name) or _bound_sql_template(node, context) is None:
        return None
    return call


def forwarded_postgres_queries(
    queries: Iterable[TransactionalQuery], context: PythonFileContext
) -> Iterator[_RecoveredQuery]:
    forwarding = _Forwarding(context)
    for query in queries:
        sql = query.sql
        if (
            query.dialect != "postgres"
            or "{" not in sql
            or "{{" in sql
            or "}}" in sql
            or (call := _psycopg_format_call(query.node, context)) is None
        ):
            continue
        for item in call.keywords:
            hole = f"{{{item.arg}}}"
            if hole not in sql or (parameter := _sql_parameter(item.value, context)) is None:
                continue
            for literal in forwarding.literals(parameter):
                yield _RecoveredQuery(literal, sql.replace(hole, str(literal.value)))


def _sql_parameter(expression: ast.expr, context: PythonFileContext) -> ast.arg | None:
    match expression:
        case ast.Call(func=function, args=[ast.Name() as name], keywords=[]):
            provenance = context.static_resource_provenance
            if provenance.runtime_import_name(function) != "psycopg.sql.SQL" or name.id in provenance.mutated:
                return None
            binding = provenance.runtime_binding(name.id, name)
            return binding if isinstance(binding, ast.arg) else None
        case _:
            return None


@final
class _Forwarding:
    def __init__(self, context: PythonFileContext) -> None:
        self.context = context
        self.class_calls: dict[ast.ClassDef, dict[str, list[ast.Call]]] = {}

    @cached_property
    def provenance(self) -> ResourceProvenance:
        return self.context.static_resource_provenance

    @cached_property
    def written_attributes(self) -> frozenset[str] | None:
        if any(
            (isinstance(node.func, ast.Name) and node.func.id in {"setattr", "delattr"})
            or (isinstance(node.func, ast.Attribute) and node.func.attr in {"__setattr__", "__delattr__"})
            for node in self.context.nodes(ast.Call)
        ):
            return None
        return frozenset(
            node.attr for node in self.context.nodes(ast.Attribute) if isinstance(node.ctx, ast.Store | ast.Del)
        )

    def literals(self, parameter: ast.arg) -> Iterator[ast.Constant]:
        for argument in self.arguments(parameter):
            if (literal := self._class_literal(argument.expression, argument.call, argument.owner)) is not None:
                yield literal

    def arguments(self, parameter: ast.arg) -> Iterator[_ForwardedArgument]:
        arguments = self.context.parents.get(parameter)
        function = self.context.parents.get(arguments) if arguments is not None else None
        owner = self.context.parents.get(function) if function is not None else None
        if (
            not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef)
            or not isinstance(owner, ast.ClassDef)
            or function.decorator_list
            or function.args.vararg is not None
            or function.args.kwarg is not None
        ):
            return
        positional = (*function.args.posonlyargs, *function.args.args)
        if (
            not positional
            or parameter is positional[0]
            or len(self.provenance.bindings.get(owner, {}).get(function.name, ())) != 1
            or not self._unwritten(function.name)
        ):
            return
        for call in self._calls(owner).get(function.name, ()):
            if (argument := _bound_argument(call, function.args, parameter)) is not None:
                yield _ForwardedArgument(argument, call, owner)

    def _calls(self, owner: ast.ClassDef) -> Mapping[str, Sequence[ast.Call]]:
        if (calls := self.class_calls.get(owner)) is not None:
            return calls
        calls = self.class_calls[owner] = {}
        for method in owner.body:
            if (receiver := self._method_receiver(method)) is None:
                continue
            for call in walk(method):
                if (
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)
                    and self._is_receiver(call.func.value, receiver)
                ):
                    calls.setdefault(call.func.attr, []).append(call)
        return calls

    def _method_receiver(self, node: ast.stmt) -> ast.arg | None:
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) or any(
            not self.context.imports.resolves(decorator, sources=_OVERRIDE_SOURCES, symbol="override")
            for decorator in node.decorator_list
        ):
            return None
        positional = (*node.args.posonlyargs, *node.args.args)
        return positional[0] if positional else None

    def _is_receiver(self, expression: ast.expr, receiver: ast.AST | None) -> bool:
        return (
            isinstance(expression, ast.Name)
            and receiver is not None
            and self.provenance.runtime_binding(expression.id, expression) is receiver
        )

    def _class_literal(self, argument: ast.expr, call: ast.Call, owner: ast.ClassDef) -> ast.Constant | None:
        if (
            not isinstance(argument, ast.Attribute)
            or not isinstance(caller := call.func, ast.Attribute)
            or not isinstance(receiver := caller.value, ast.Name)
            or not self._is_receiver(argument.value, self.provenance.runtime_binding(receiver.id, receiver))
            or not self._unwritten(argument.attr)
        ):
            return None
        bindings = self.provenance.bindings.get(owner, {}).get(argument.attr, ())
        statement = self.context.parents.get(bindings[0]) if len(bindings) == 1 else None
        if (
            not isinstance(statement, ast.Assign | ast.AnnAssign)
            or self.context.parents.get(statement) is not owner
            or (isinstance(statement, ast.Assign) and len(statement.targets) != 1)
        ):
            return None
        value = statement.value
        return value if isinstance(value, ast.Constant) and isinstance(value.value, str) else None

    def _unwritten(self, name: str) -> bool:
        return (written := self.written_attributes) is not None and name not in written


def _bound_argument(call: ast.Call, arguments: ast.arguments, parameter: ast.arg) -> ast.expr | None:
    if any(isinstance(item, ast.Starred) for item in call.args) or any(item.arg is None for item in call.keywords):
        return None
    positional = (*arguments.posonlyargs, *arguments.args)
    if len(call.args) >= len(positional):
        return None
    bound = {argument.arg: value for argument, value in zip(positional[1:], call.args, strict=False)}
    keywords = {argument.arg for argument in (*arguments.args, *arguments.kwonlyargs)} - {positional[0].arg}
    for item in call.keywords:
        if item.arg is None or item.arg not in keywords or item.arg in bound:
            return None
        bound[item.arg] = item.value
    required = positional[1 : len(positional) - len(arguments.defaults)]
    if any(argument.arg not in bound for argument in required) or any(
        argument.arg not in bound and default is None
        for argument, default in zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True)
    ):
        return None
    return bound.get(parameter.arg)


def _psycopg_fields(node: ast.expr, sql: str, context: PythonFileContext) -> str:
    if (call := _psycopg_format_call(node, context)) is None:
        return sql
    return _format_fields(call, sql, context)


def _format_fields(call: ast.Call, sql: str, context: PythonFileContext) -> str:
    fields = {
        item.arg: text
        for item in call.keywords
        if item.arg is not None
        and f"{{{item.arg}}}" in sql
        and (text := _order_direction(item.value, context) or _sql_fragment(item.value, context)) is not None
    }
    return _FORMAT_HOLE.sub(lambda match: fields.get(match.group()[1:-1], match.group()), sql) if fields else sql


def _sql_fragment(expression: ast.expr, context: PythonFileContext) -> str | None:
    if (argument := _sql_constructor_argument(expression, context)) is None:
        return None
    if isinstance(argument, ast.Name):
        if (value := _unmutated_assignment(argument, context)) is None:
            return None
        argument = value
    match argument:
        case ast.Constant(value=str() as text) if query_signal(text) is None and pattern_match_signal(text) is None:
            return text
        case _:
            return None


def _sql_constructor_argument(expression: ast.expr, context: PythonFileContext) -> ast.expr | None:
    match expression:
        case ast.Call(func=function, args=[argument], keywords=[]) if (
            context.static_resource_provenance.runtime_import_name(function) == "psycopg.sql.SQL"
        ):
            return argument
        case _:
            return None


def _unmutated_assignment(node: ast.Name, context: PythonFileContext) -> ast.expr | None:
    provenance = context.static_resource_provenance
    if (
        provenance.wildcard
        or provenance.dynamic_namespace
        or node.id in provenance.mutated
        or not isinstance(binding := provenance.runtime_binding(node.id, node), ast.Name)
    ):
        return None
    return provenance.assignment_value(binding, node)


def _bound_sql_template(node: ast.Name, context: PythonFileContext) -> ast.Constant | None:
    match _unmutated_assignment(node, context):
        case ast.Call(func=function, args=[ast.Constant(value=str()) as literal], keywords=[]) if (
            context.static_resource_provenance.runtime_import_name(function) == "psycopg.sql.SQL"
        ):
            return literal
        case _:
            return None


def _order_direction(expression: ast.expr, context: PythonFileContext) -> str | None:
    provenance = context.static_resource_provenance
    if isinstance(expression, ast.Name):
        binding = provenance.runtime_binding(expression.id, expression)
        if not isinstance(binding, ast.Name) or (value := provenance.assignment_value(binding, expression)) is None:
            return None
        expression = value
    if isinstance(expression, ast.IfExp):
        if _literal_order_direction(expression.orelse, context) is None:
            return None
        expression = expression.body
    return _literal_order_direction(expression, context)


def _literal_order_direction(expression: ast.expr, context: PythonFileContext) -> str | None:
    match expression:
        case ast.Call(func=function, args=[ast.Constant(value=str() as direction)], keywords=[]):
            if (
                direction.upper() in {"ASC", "DESC"}
                and context.static_resource_provenance.runtime_import_name(function) == "psycopg.sql.SQL"
            ):
                return direction
        case _:
            pass
    return None


def _recover_queries(context: PythonFileContext) -> Iterator[_RecoveredQuery]:
    consumed: set[int] = set()
    for node in context.nodes(*SQL_LITERALS):
        if id(node) in consumed or id(node) in context.docstring_node_ids:
            continue
        sql = _query_text(node)
        if sql is None:
            continue
        consumed |= literal_node_ids(node)
        if _SELECT.search(sql) is None and ("{" not in sql or _psycopg_format_call(node, context) is None):
            continue
        yield _RecoveredQuery(node, sql)
    yield from _recover_bound_templates(context)


def _recover_bound_templates(context: PythonFileContext) -> Iterator[_RecoveredQuery]:
    forwarding = _Forwarding(context)
    for call in context.nodes(ast.Call):
        if (
            not isinstance(call.func, ast.Attribute)
            or call.func.attr != "format"
            or not call.keywords
            or any(item.arg is None for item in call.keywords)
        ):
            continue
        match call.func.value:
            case ast.Call(args=[ast.Name() as node], keywords=[]) as constructor if (
                context.static_resource_provenance.runtime_import_name(constructor.func) == "psycopg.sql.SQL"
            ):
                literal = _unmutated_assignment(node, context)
            case ast.Name() as node:
                literal = _bound_sql_template(node, context)
                if literal is None:
                    yield from _recover_forwarded_templates(node, call, forwarding)
            case _:
                continue
        if isinstance(literal, ast.Constant) and isinstance(literal.value, str) and "{" in literal.value:
            yield _RecoveredQuery(node, literal.value)


def _recover_forwarded_templates(
    receiver: ast.Name, call: ast.Call, forwarding: _Forwarding
) -> Iterator[_RecoveredQuery]:
    provenance = forwarding.provenance
    if (
        call.args
        or provenance.wildcard
        or provenance.dynamic_namespace
        or receiver.id in provenance.mutated
        or not isinstance(parameter := provenance.runtime_binding(receiver.id, receiver), ast.arg)
    ):
        return
    context = forwarding.context
    for argument in forwarding.arguments(parameter):
        if (template := _sql_constructor_argument(argument.expression, context)) is None:
            continue
        value = _unmutated_assignment(template, context) if isinstance(template, ast.Name) else template
        if not isinstance(value, ast.Constant) or not isinstance(value.value, str):
            continue
        sql = value.value
        if (
            "{" not in sql
            or not _valid_forwarded_format(sql, call)
            or query_signal(sql) is not None
            or pattern_match_signal(sql) is not None
        ):
            continue
        rendered = _format_fields(call, sql, context)
        if rendered != sql:
            yield _RecoveredQuery(template, rendered, call)


def _valid_forwarded_format(sql: str, call: ast.Call) -> bool:
    remaining = _FORMAT_HOLE.sub("", sql)
    if "{" in remaining or "}" in remaining:
        return False
    keywords = {f"{{{item.arg}}}" for item in call.keywords}
    return all(match.group() in keywords for match in _FORMAT_HOLE.finditer(sql))


def _driver_dialect(qualified: str) -> str | None:
    return next(
        (
            dialect
            for dialect, prefixes in _DRIVERS
            for prefix in prefixes
            if qualified == prefix or qualified.startswith(f"{prefix}.")
        ),
        None,
    )


def _imported_dialects(context: PythonFileContext) -> set[str]:
    dialects: set[str] = set()
    for node in context.nodes(ast.Import, ast.ImportFrom):
        if isinstance(node, ast.ImportFrom):
            if node.level:
                continue
            names = (f"{node.module}.{alias.name}" for alias in node.names)
        else:
            names = (alias.name for alias in node.names)
        dialects.update(dialect for name in names if (dialect := _driver_dialect(name)) is not None)
    return dialects


def _has_analytical_wrapper(context: PythonFileContext) -> bool:
    qualified: set[str] = set()
    for declaration in context.nodes(ast.arg, ast.AnnAssign):
        qualified.update(_annotation_references(declaration.annotation, context))
    if not qualified:
        return False
    scope = context.session.nominal_project.scope(
        context.path, context.session.first_party, include_generated=True, project=context.session.project
    )
    return any(_analytical_query_type(name, scope, frozenset()) for name in qualified)


def _annotation_references(annotation: ast.expr | None, context: PythonFileContext) -> set[str]:
    if annotation is None:
        return set()
    if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
        try:
            annotation = ast.parse(annotation.value, mode="eval").body
        except SyntaxError, ValueError, RecursionError:
            return set()
    qualified: set[str] = set()
    for node in walk(annotation):
        if (
            isinstance(node, ast.Name | ast.Attribute)
            and (name := _annotation_qualified_name(node, context)) is not None
        ):
            qualified.add(name)
    return qualified


def _annotation_qualified_name(node: ast.expr, context: PythonFileContext) -> str | None:
    root = node
    while isinstance(root, ast.Attribute):
        root = root.value
    if not isinstance(root, ast.Name) or context.has_wildcard_import or root.id in context.imports.shadowed_names:
        return None
    return context.module_imports.resolved_qualified_name(node)


def _analytical_query_type(qualified: str, sources: NominalScope, seen: frozenset[str]) -> bool:
    if qualified in seen or len(seen) >= _MAX_WRAPPER_DEPTH:
        return False
    module, _, symbol = qualified.rpartition(".")
    source = sources.get(module)
    if source is None or source.tree is None:
        return False
    seen |= {qualified}
    reference = ast.Name(id=symbol, ctx=ast.Load())
    exported = source.imports.resolved_qualified_name(reference)
    if exported is not None and exported != qualified:
        return _analytical_query_type(exported, sources, seen)
    declaration = next(
        (node for node in source.tree.body if isinstance(node, ast.ClassDef) and node.name == symbol), None
    )
    if declaration is None:
        return False
    if _declares_query(declaration) and _has_analytical_driver(source.tree):
        return True
    return any(
        _analytical_query_type(_base_qualified(base, module, source), sources, seen) for base in declaration.bases
    )


def _declares_query(node: ast.ClassDef) -> bool:
    return any(
        isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef) and member.name in _QUERY_METHODS
        for member in node.body
    )


def _has_analytical_driver(tree: ast.Module) -> bool:
    for node in walk(tree):
        match node:
            case ast.Import():
                names = (alias.name for alias in node.names)
            case ast.ImportFrom() if not node.level:
                names = (f"{node.module}.{alias.name}" for alias in node.names)
            case _:
                continue
        if any(_driver_dialect(name) == "analytical" for name in names):
            return True
    return False


def _base_qualified(base: ast.expr, module: str, source: NominalSource) -> str:
    base = base.value if isinstance(base, ast.Subscript) else base
    imported = source.imports.resolved_qualified_name(base)
    if imported is not None:
        return imported
    return f"{module}.{base.id}" if isinstance(base, ast.Name) else ""


def _query_text(node: ast.expr) -> str | None:
    value = sql_string_value(node, interpolation_placeholder=_SQL_HOLE)
    if value is not None:
        return value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _query_text(node.left), _query_text(node.right)
        if left is not None or right is not None:
            return (left or _SQL_HOLE) + (right or _SQL_HOLE)
    return None


def _executing_dialect(node: ast.expr, context: PythonFileContext) -> str | None:
    current: ast.AST = node
    while (parent := context.parents.get(current)) is not None:
        if isinstance(parent, ast.Call) and isinstance(parent.func, ast.Attribute):
            argument = _query_argument(parent)
            if argument is current or (isinstance(current, ast.keyword) and argument is current.value):
                return _receiver_dialect(parent.func.value, context, seen=frozenset())
        if isinstance(parent, ast.stmt):
            return None
        current = parent
    return None


def _query_argument(call: ast.Call) -> ast.expr | None:
    if not isinstance(call.func, ast.Attribute) or call.func.attr not in _QUERY_METHODS:
        return None
    if call.args:
        return call.args[0]
    return next((item.value for item in call.keywords if item.arg in _QUERY_KEYWORDS), None)


def _receiver_dialect(node: ast.expr, context: PythonFileContext, *, seen: frozenset[int]) -> str | None:
    if id(node) in seen:
        return None
    seen |= {id(node)}
    if isinstance(node, ast.Await):
        return _receiver_dialect(node.value, context, seen=seen)
    provenance = context.static_resource_provenance
    match node:
        case ast.Name():
            if not provenance.unescaped(node, node, allow_context=True):
                return None
            binding = provenance.runtime_binding(node.id, node)
            if isinstance(binding, ast.arg) and binding.annotation is not None:
                return _annotation_dialect(binding.annotation, context)
            if isinstance(binding, ast.Name) and (value := provenance.assignment_value(binding, node)) is not None:
                return _receiver_dialect(value, context, seen=seen)
            constructor = provenance.constructor(node, node)
            return _receiver_dialect(constructor, context, seen=seen) if constructor is not None else None
        case ast.Call():
            qualified = provenance.runtime_import_name(node.func)
            if qualified in _NATIVE_CONNECTIONS:
                return _driver_dialect(qualified)
            if isinstance(node.func, ast.Attribute) and node.func.attr in _CONNECTION_METHODS:
                return _receiver_dialect(node.func.value, context, seen=seen)
        case _:
            pass
    return None


def _annotation_dialect(node: ast.expr, context: PythonFileContext) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        try:
            node = ast.parse(node.value, mode="eval").body
        except SyntaxError, ValueError, RecursionError:
            return None
    annotation = node.value if isinstance(node, ast.Subscript) else node
    qualified = _annotation_qualified_name(annotation, context)
    return _driver_dialect(qualified) if qualified in _NATIVE_CONNECTIONS else None
