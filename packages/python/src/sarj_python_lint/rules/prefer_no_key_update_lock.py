import ast
import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Fix,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
    TextEdit,
)
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import root_name
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._sql import sql_string_value, strip_sql_noise
from sarj_python_lint.rules._store_sql import (
    imports_postgres_driver,
    relation_key,
    sql_child,
    sql_children,
    string_expressions,
)


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sqlglot import exp

    from sarj_python_lint._file_context import PythonFileContext


type _Relation = tuple[str, ...]

_LOCK: Final = re.compile(r"\b(FOR\s+)(UPDATE)\b", re.IGNORECASE)
_SOURCE_LOCK: Final = re.compile(rb"\bFOR(?P<gap>\s+)UPDATE\b", re.IGNORECASE)
_FORMAT_HOLE: Final = re.compile(r"(?<!\{)\{(?:[A-Za-z_]\w*|\d*)\}(?!\})")
_HOLE: Final = "__sarj_sql_hole__"
_HOLE_MARK: Final = "__sarj_"
_FUNCTIONS: Final = (ast.FunctionDef, ast.AsyncFunctionDef)
_REPEATED_OR_DEFERRED: Final = (
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.comprehension,
    ast.Lambda,
    ast.ClassDef,
)
_RESULT_READS: Final = frozenset({"description", "fetchall", "fetchmany", "fetchone", "rowcount", "statusmessage"})
_LOCKED_AND_UPDATED: Final = 2
_IDENTITY_COLUMNS: Final = frozenset({"id", "uuid"})
_PATH: Final = "app/job_store.py"
_STORE: Final = '''\
from psycopg_pool import AsyncConnectionPool


class JobStore:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def claim(self) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                """
                WITH due AS (
                    SELECT id FROM job WHERE claimed_at IS NULL ORDER BY id LIMIT 1 {lock} SKIP LOCKED
                )
                {write}
                """
            )
'''
_UPDATE: Final = "UPDATE job SET claimed_at = NOW() FROM due WHERE job.id = due.id"
_DELETE: Final = "DELETE FROM job USING due WHERE job.id = due.id"


@final
class PreferNoKeyUpdateLock(Rule):
    id = "prefer-no-key-update-lock"
    code = "SARJ816"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Lock rows with FOR NO KEY UPDATE when the statement only updates their non-key columns.",
        rationale=(
            "`FOR UPDATE` is the lock for deleting a row or changing its key. It conflicts with the `FOR KEY SHARE` "
            "lock that PostgreSQL takes on the parent row for every insert into a table that references it, so those "
            "inserts wait until the transaction ends, and `SKIP LOCKED` passes over a row while such an insert is "
            "open. An UPDATE of other columns takes `FOR NO KEY UPDATE` by itself. Locking with the same strength "
            "still excludes every other writer and every other `FOR UPDATE`, `FOR NO KEY UPDATE` or `FOR SHARE`."
        ),
        remediation=(
            "Write `FOR NO KEY UPDATE`. Keep `FOR UPDATE`, with a reason, when the transaction relies on no row being "
            "inserted that references the locked one."
        ),
        category=RuleCategory.PERFORMANCE,
        autofix=AutofixPolicy.SUGGESTION,
        limitations=(
            (
                "Checks each string literal, f-string and template string that parses as one PostgreSQL statement in "
                "modules that import psycopg, psycopg2, psycopg_pool or asyncpg, outside tests. It reports a `FOR "
                "UPDATE` when every table it locks is also the target of an UPDATE in the same statement and none is "
                "the target of a DELETE. Statements with MERGE are skipped."
            ),
            (
                "The statement must be the only one on a connection that the same function opens with `.connection()` "
                "or `.connect()`, because another one may count on new referencing rows waiting. Any other use of the "
                "connection or a cursor than reading the result, a loop, a `yield`, a "
                "connection from a caller or another helper, and SQL held in a name or built from parts stay silent. A "
                "pool object that hands out a connection its caller already holds is not recognized."
            ),
            (
                "With `SKIP LOCKED` or `NOWAIT` the lock also decides whether a row with an uncommitted referencing "
                "row is taken. Such a statement is reported only when it reads nothing but the locked table, once, "
                "compares no two columns of different names, calls no function the parser does not know in a WHERE or JOIN, and holds no "
                "composed part."
            ),
            (
                "Unique indexes are not known. Assigning `id`, `uuid`, a composed column or a column that a WHERE or "
                "JOIN compares with another column by a plain `=` is taken as a key change and stays silent; an UPDATE "
                "of another unique column raises the lock itself."
            ),
            (
                "The edit is a suggestion, because the schema and explicit `FOR KEY SHARE` locks elsewhere are not "
                "known. It is offered when the statement has one lock clause, written with only spaces or line breaks "
                "between its words."
            ),
        ),
        examples={
            "claim-with-update": RuleExample(
                title="A claim locks rows it only updates",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _STORE.format(lock="FOR UPDATE", write=_UPDATE)},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "claim-with-no-key-update": RuleExample(
                title="The lock has the strength of the update",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _STORE.format(lock="FOR NO KEY UPDATE", write=_UPDATE)},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "claim-then-delete": RuleExample(
                title="The locked rows are deleted",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _STORE.format(lock="FOR UPDATE", write=_DELETE)},
                focus_path=_PATH,
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.generated
            or context.tree is None
            or is_test_path(context.path)
            or not imports_postgres_driver(context)
        ):
            return []
        findings: dict[ast.expr, tuple[str, ...]] = {}
        for node in string_expressions(context):
            text = sql_string_value(node, interpolation_placeholder=_HOLE)
            if (
                text is not None
                and _LOCK.search(text)
                and _is_alone_in_its_transaction(node, context)
                and (tables := _overlocked_tables(text))
            ):
                findings[node] = tables
        return [
            Diagnostic(
                context.path,
                node.lineno,
                node.col_offset + 1,
                self.code,
                f"This statement only updates non-key columns of {', '.join(f'`{table}`' for table in tables)}, but "
                "FOR UPDATE also makes inserts of rows that reference the locked ones wait; lock with FOR NO KEY "
                "UPDATE.",
                severity=Severity.WARNING,
                fixes=_suggestion(node, context.source),
            )
            for node, tables in findings.items()
            if not context.suppressions.is_suppressed(node.lineno, self.code)
        ]


def _is_alone_in_its_transaction(node: ast.expr, context: PythonFileContext) -> bool:
    ancestors = list(_ancestors(node, context))
    function = context.parents.get(ancestors[-1]) if ancestors else None
    call = _execution_of(node, context)
    kept = None if call is None else _kept_result(call, context)
    if (
        call is None
        or kept is None
        or function is None
        or any(isinstance(ancestor, _REPEATED_OR_DEFERRED) for ancestor in ancestors)
    ):
        return False
    items = [
        item for ancestor in ancestors if isinstance(ancestor, ast.With | ast.AsyncWith) for item in ancestor.items
    ]
    handles = _own_connection(call, items)
    known = _opening_names(items, handles) | {id(name) for name in (*_names(call.func), *kept)}
    names = handles | {name.id for name in kept}
    return bool(handles) and not any(_continues(other, names, known, context) for other in walk_ast(function))


def _opening_names(items: Sequence[ast.withitem], handles: frozenset[str]) -> frozenset[int]:
    return frozenset(
        id(name)
        for item in items
        if _opens_a_handle(item, handles) or _is_transaction(item.context_expr)
        for name in _names(item)
    )


def _continues(node: ast.AST, handles: frozenset[str], known: frozenset[int], context: PythonFileContext) -> bool:
    match node:
        case ast.Yield() | ast.YieldFrom():
            return True
        case ast.Name(id=name) if name in handles and id(node) not in known:
            return not _reads_result(node, context)
        case _:
            return False


def _ancestors(node: ast.AST, context: PythonFileContext) -> Iterator[ast.AST]:
    parent = context.parents.get(node)
    while parent is not None and not isinstance(parent, _FUNCTIONS):
        yield parent
        parent = context.parents.get(parent)


def _execution_of(node: ast.expr, context: PythonFileContext) -> ast.Call | None:
    query = node
    while True:
        match context.parents.get(query):
            case ast.Call(func=ast.Attribute(attr="execute"), args=[first, *_]) as call if first is query:
                return call
            case ast.Call(func=ast.Name(id="SQL") | ast.Attribute(attr="SQL"), args=[first]) as call if first is query:
                query = call
            case ast.Attribute(attr="format", value=value) as method if value is query:
                query = method
            case ast.Call(func=function) as call if function is query and isinstance(query, ast.Attribute):
                query = call
            case _:
                return None


def _kept_result(call: ast.Call, context: PythonFileContext) -> tuple[ast.Name, ...] | None:
    result = context.parents.get(call)
    if isinstance(result, ast.Await):
        result = context.parents.get(result)
    match result:
        case ast.Expr():
            return ()
        case ast.Assign(targets=[ast.Name() as name]):
            return (name,)
        case ast.Attribute(attr=attribute) if attribute in _RESULT_READS:
            return ()
        case _:
            return None


def _own_connection(call: ast.Call, items: Sequence[ast.withitem]) -> frozenset[str]:
    opened = {item.optional_vars.id: item.context_expr for item in items if isinstance(item.optional_vars, ast.Name)}
    handles: set[str] = set()
    name = root_name(call.func)
    while name is not None and name not in handles:
        handles.add(name)
        match opened.get(name):
            case ast.Call(func=ast.Attribute(attr="connection" | "connect")):
                return frozenset(handles)
            case ast.Call(func=ast.Attribute(attr="cursor") as function):
                name = root_name(function)
            case _:
                break
    return frozenset()


def _opens_a_handle(item: ast.withitem, handles: frozenset[str]) -> bool:
    return isinstance(item.optional_vars, ast.Name) and item.optional_vars.id in handles


def _is_transaction(node: ast.expr) -> bool:
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "transaction"


def _names(node: ast.AST) -> list[ast.Name]:
    return [name for name in walk_ast(node) if isinstance(name, ast.Name)]


def _reads_result(name: ast.Name, context: PythonFileContext) -> bool:
    match context.parents.get(name):
        case ast.Attribute(attr=attribute):
            return attribute in _RESULT_READS
        case ast.AsyncFor(iter=iterated) | ast.For(iter=iterated) | ast.comprehension(iter=iterated):
            return iterated is name
        case _:
            return False


def _overlocked_tables(text: str) -> tuple[str, ...]:
    from sqlglot.errors import SqlglotError  # ruff: ignore[import-outside-top-level] -- malformed SQL abstains.

    from sarj_python_lint.rules._postgres import parse_postgres  # ruff: ignore[import-outside-top-level] -- preserve private SQL logging policy.

    try:
        statements = parse_postgres(_FORMAT_HOLE.sub(_HOLE, text))
    except SqlglotError, RecursionError:
        return ()
    match statements:
        case [statement] if statement is not None:
            return _overlocked(statement)
        case _:
            return ()


def _overlocked(statement: exp.Expr) -> tuple[str, ...]:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    if statement.find(exp.Merge) is not None or _changes_key(statement):
        return ()
    locks = [lock for lock in statement.find_all(exp.Lock) if lock.args.get("update") and not lock.args.get("key")]
    relations = [relation for lock in locks for relation in _locked_relations(lock)]
    locked = dict.fromkeys(relation for relation in relations if relation is not None)
    may_skip = any(lock.args.get("wait") is not None for lock in locks) and _reads_more_than_the_locked_rows(statement)
    if (
        not locked
        or None in relations
        or may_skip
        or not locked.keys() <= _written_relations(statement, exp.Update)
        or locked.keys() & _written_relations(statement, exp.Delete)
    ):
        return ()
    return tuple(relation[-1] for relation in locked)


def _locked_relations(lock: exp.Expr) -> tuple[_Relation | None, ...]:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    select = lock.parent
    if not isinstance(select, exp.Select):
        return (None,)
    sources = [source for source in _sources(select) if not isinstance(source, exp.Unnest)]
    if names := [table.alias_or_name for table in sql_children(lock, "expressions")]:
        sources = [source for source in sources if source.alias_or_name in names]
        if len(sources) != len(names):
            return (None,)
    ctes = _cte_names(select.root())
    return tuple(None if source.name in ctes else _public_key(source) for source in sources) or (None,)


def _sources(select: exp.Expr) -> list[exp.Expr]:
    clauses = [*sql_children(select, "from_"), *sql_children(select, "joins")]
    return [source for clause in clauses if (source := sql_child(clause, "this")) is not None]


def _cte_names(statement: exp.Expr) -> frozenset[str]:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    return frozenset(cte.alias for cte in statement.find_all(exp.CTE))


def _written_relations(statement: exp.Expr, write: type[exp.Expr]) -> frozenset[_Relation]:
    targets = [_public_key(sql_child(node, "this")) for node in statement.find_all(write)]
    return frozenset(target for target in targets if target is not None)


def _public_key(source: exp.Expr | None) -> _Relation | None:
    key = relation_key(source)
    if key is None or any(_HOLE_MARK in part for part in key):
        return None
    return key[1:] if key[0] == "public" and len(key) > 1 else key


def _changes_key(statement: exp.Expr) -> bool:
    keys = _IDENTITY_COLUMNS | _compared_columns(statement)
    return any(name.lower() in keys or _HOLE_MARK in name for name in _assigned_columns(statement))


def _compared_columns(statement: exp.Expr) -> frozenset[str]:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    sides = [
        [side for side in equality.iter_expressions() if isinstance(side, exp.Column)]
        for equality in statement.find_all(exp.EQ)
        if equality.find_ancestor(exp.Where, exp.Join) is not None
    ]
    return frozenset(column.name.lower() for columns in sides if len(columns) > 1 for column in columns)


def _assigned_columns(statement: exp.Expr) -> frozenset[str]:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    targets = [
        sql_child(assignment, "this")
        for update in statement.find_all(exp.Update)
        for assignment in sql_children(update, "expressions")
    ]
    return frozenset(name.name for target in targets if target is not None for name in target.find_all(exp.Identifier))


def _reads_more_than_the_locked_rows(statement: exp.Expr) -> bool:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    ctes = _cte_names(statement)
    tables = [
        table for table in statement.find_all(exp.Table) if table.name not in ctes and table.arg_key != "expressions"
    ]
    return (
        len(tables) != _LOCKED_AND_UPDATED
        or any(where.find(exp.Anonymous) is not None for where in statement.find_all(exp.Where, exp.Join))
        or any(_HOLE_MARK in name.name for name in statement.find_all(exp.Identifier, exp.Literal))
        or any(_relates_columns(comparison) for comparison in statement.find_all(exp.Predicate))
    )


def _relates_columns(comparison: exp.Expr) -> bool:
    sides = (sql_child(comparison, "this"), sql_child(comparison, "query") or sql_child(comparison, "expression"))
    names = {name.lower() for side in sides if (name := _column_name(side)) is not None}
    return len(names) > 1


def _column_name(side: exp.Expr | None) -> str | None:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- only parsed queries need expression types.

    while isinstance(side, exp.Paren | exp.Any | exp.Subquery | exp.Cast):
        side = sql_child(side, "this")
    match side:
        case exp.Column():
            return side.name
        case exp.Select():
            return next((column.alias_or_name for column in sql_children(side, "expressions")), None)
        case _:
            return None


def _suggestion(node: ast.expr, source: str) -> tuple[Fix, ...]:
    text = sql_string_value(node)
    if (
        text is None
        or node.end_lineno is None
        or node.end_col_offset is None
        or len(_LOCK.findall(text)) != 1
        or len(_LOCK.findall(strip_sql_noise(text, mask_hash_comments=False))) != 1
    ):
        return ()
    lines = source.removeprefix("\ufeff").encode("utf-8").splitlines(keepends=True)
    start = sum(len(line) for line in lines[: node.lineno - 1]) + node.col_offset
    end = sum(len(line) for line in lines[: node.end_lineno - 1]) + node.end_col_offset
    locks = list(_SOURCE_LOCK.finditer(b"".join(lines), start, end))
    if len(locks) != 1:
        return ()
    before = b"".join(lines)[: locks[0].end("gap")]
    column = len(before) - max(before.rfind(b"\n"), before.rfind(b"\r"))
    line = len(before.splitlines()) + (column == 1)
    edited = before[start:] + b"NO KEY " + b"".join(lines)[locks[0].end("gap") : end]
    if _written_text(edited) != _LOCK.sub(r"\1NO KEY \2", text):
        return ()
    return (
        Fix(
            "Lock with FOR NO KEY UPDATE",
            AutofixPolicy.SUGGESTION,
            python_source_hash(source),
            (TextEdit(line, column, line, column, "NO KEY "),),
        ),
    )


def _written_text(literal: bytes) -> str | None:
    try:
        expression = ast.parse(b"(" + literal + b")", mode="eval")
    except SyntaxError:
        return None
    return sql_string_value(expression.body)
