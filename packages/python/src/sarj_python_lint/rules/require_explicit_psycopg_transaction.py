from __future__ import annotations

import ast
from dataclasses import dataclass, field
from functools import reduce
from typing import TYPE_CHECKING, ClassVar, Literal, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._imports import ImportIndex
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._sql import sql_string_value
from sarj_python_lint.rules._store_writes import sql_arg, sql_args, sql_identifier


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sqlglot import exp

    from sarj_python_lint._file_context import PythonFileContext


type _Function = ast.FunctionDef | ast.AsyncFunctionDef
type _Kind = Literal["pool", "connection", "cursor"]
_BLOCKING_ADVISORY_LOCKS = frozenset({"pg_advisory_xact_lock", "pg_advisory_xact_lock_shared"})
_SPLICE = "{spliced}"
_SPLICE_STAND_INS = (_SPLICE, "spliced", " ")
_BAD = 'from psycopg_pool import AsyncConnectionPool\nasync def save(pool: AsyncConnectionPool):\n    async with pool.connection() as conn:\n        await conn.execute("SELECT id FROM items FOR UPDATE")\n        await conn.execute("UPDATE items SET n = 1")\n'
_GOOD = _BAD.replace("as conn:", "as conn, conn.transaction():")
_ADVISORY = _BAD.replace("SELECT id FROM items FOR UPDATE", "SELECT pg_advisory_xact_lock(hashtext('items'))")


@final
class RequireExplicitPsycopgTransaction(Rule):
    id = "require-explicit-psycopg-transaction"
    code = "SARJ462"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Make Psycopg locking reads and related writes explicitly transactional.",
        rationale="Pool checkout does not start a transaction in autocommit mode, and a commit between statements ends the transaction. Locks can then expire before use and earlier writes can survive a later failure.",
        remediation="Enclose the complete atomic operation in the same connection's transaction() context, or use one atomic SQL statement. Document intentionally independent writes with an exact suppression.",
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reports import-proven Psycopg connections and cursors from typed parameters or constructor-injected pools. Dynamic factories, interprocedural SQL, and untyped ownership are not inferred.",
            "Inspects literal SQL, f-strings, t-strings, simple local/module constants, and psycopg.sql.SQL wrappers. The contents of a spliced part are not read, and a query that splices parts of different kinds, such as a table name and a WHERE clause, can be missed. Unsupported SQL syntax is excluded.",
            "A locking SELECT followed by a write on the same connection outside transaction() is reported; a single statement containing a mutation is treated as atomic. Multiple writes on a reachable local path are a warning because independent writes can be intentional.",
            "Advisory locking reads are limited to a bare SELECT with one direct blocking transaction-lock call as its projection. Unqualified calls are assumed to resolve to PostgreSQL built-ins. Try-lock results and argument values are not analyzed.",
            "A later commit() on the same connection is taken as proof of an implicit non-autocommit transaction and exempts the preceding statements; a write after a commit that followed an earlier write or lock is reported. Autocommit configured elsewhere cannot be seen, so a needless commit() on an autocommit connection is missed.",
            "A context manager counts as this connection's transaction when the connection is passed to a function or class whose name ends in transaction, such as PipelineTransaction(conn).opened(). The helper's body is not checked.",
            "Loops, match statements, comprehensions, and nested closures are not analyzed as execution paths. A try statement is followed through its body, else and finally blocks; each exception handler starts from the state before the try merged with the state at each raise statement in the body, so a lock or write inside the body is paired with a handler statement only through an explicit raise. Manual BEGIN statements are not inferred. Tests, support fixtures, and generated files are excluded.",
            "The rule cannot prove isolation level, database constraints, or application-level atomicity; fault-injection integration tests remain necessary.",
        ),
        examples={
            "unprotected-lock": RuleExample(
                title="A pool checkout alone does not retain a lock",
                outcome=ExampleOutcome.MATCH,
                files={"repository.py": _BAD},
                focus_path="repository.py",
                expected_count=1,
                public=True,
            ),
            "explicit-lock-transaction": RuleExample(
                title="Retain locks for the atomic operation",
                outcome=ExampleOutcome.NO_MATCH,
                files={"repository.py": _GOOD},
                focus_path="repository.py",
                expected_count=0,
                public=True,
            ),
            "unprotected-advisory-lock": RuleExample(
                title="Retain a transaction advisory lock through the write",
                outcome=ExampleOutcome.MATCH,
                files={"repository.py": _ADVISORY},
                focus_path="repository.py",
                expected_count=1,
                scenario="advisory-lock",
                public=True,
            ),
            "explicit-advisory-lock-transaction": RuleExample(
                title="Hold the advisory lock for the complete operation",
                outcome=ExampleOutcome.NO_MATCH,
                files={"repository.py": _ADVISORY.replace("as conn:", "as conn, conn.transaction():")},
                focus_path="repository.py",
                expected_count=0,
                scenario="advisory-lock",
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            "execute" not in context.symbol_source
            or context.generated
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        tree = context.tree
        if tree is None:
            return []
        imports = ImportIndex.from_tree(tree, module_scope_only=True)
        constants = _constants(tree.body)
        findings: dict[int, ast.Call] = {}
        for function, attributes in _functions(tree.body, imports):
            bindings = attributes | _parameters(function, imports)
            if not bindings:
                continue
            parameter_names = {
                arg.arg for arg in (*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs)
            }
            analysis = _Analysis(
                imports, {name: value for name, value in constants.items() if name not in parameter_names}, findings
            )
            final = analysis.block(function.body, _State(bindings=bindings))
            if final is not None:
                analysis.flush(final)
        return [
            Diagnostic(
                path=context.path,
                line=node.lineno,
                col=node.col_offset + 1,
                code=self.code,
                severity=Severity.ERROR,
                message="Locking read or multiple writes without a shared explicit transaction; wrap the atomic operation in this connection's transaction() context.",
            )
            for node in sorted(findings.values(), key=lambda item: (item.lineno, item.col_offset))
            if not context.suppressions.is_suppressed(node.lineno, self.code)
        ]


@dataclass(frozen=True)
class _Binding:
    kind: _Kind
    connection: int


@dataclass
class _State:
    bindings: dict[str, _Binding] = field(default_factory=dict)
    writes: set[int] = field(default_factory=set)
    locks: dict[int, ast.Call] = field(default_factory=dict)
    transactions: set[int] = field(default_factory=set)
    constants: dict[str, ast.expr] = field(default_factory=dict)
    pending: dict[int, ast.Call] = field(default_factory=dict)
    committed: set[int] = field(default_factory=set)

    def copy(self) -> _State:
        return _State(
            bindings=self.bindings.copy(),
            writes=self.writes.copy(),
            locks=self.locks.copy(),
            transactions=self.transactions.copy(),
            constants=self.constants.copy(),
            pending=self.pending.copy(),
            committed=self.committed.copy(),
        )


def _key(node: ast.expr) -> str:
    return ast.dump(node, include_attributes=False)


def _parameters(function: _Function, imports: ImportIndex) -> dict[str, _Binding]:
    return {
        _key(ast.Name(id=arg.arg, ctx=ast.Load())): _Binding(kind, id(arg))
        for arg in (*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs)
        if (kind := _annotation(arg.annotation, imports)) is not None
    }


def _annotation(node: ast.expr | None, imports: ImportIndex) -> _Kind | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        try:
            node = ast.parse(node.value, mode="eval").body
        except SyntaxError:
            return None
    if isinstance(node, ast.Subscript):
        node = node.value
    if node is None:
        return None
    if imports.resolved_symbol(node, sources=frozenset({"psycopg_pool"})) in {"AsyncConnectionPool", "ConnectionPool"}:
        return "pool"
    if imports.resolved_symbol(node, sources=frozenset({"psycopg"})) in {"AsyncConnection", "Connection"}:
        return "connection"
    return None


def _functions(statements: Sequence[ast.stmt], imports: ImportIndex) -> Iterator[tuple[_Function, dict[str, _Binding]]]:
    for statement in statements:
        match statement:
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                yield statement, {}
            case ast.ClassDef():
                attributes = _class_bindings(statement, imports)
                for method in statement.body:
                    if isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef):
                        yield method, attributes
            case _:
                pass


def _class_bindings(owner: ast.ClassDef, imports: ImportIndex) -> dict[str, _Binding]:
    constructor = next(
        (method for method in owner.body if isinstance(method, ast.FunctionDef) and method.name == "__init__"), None
    )
    if constructor is None:
        return {}
    parameters = _parameters(constructor, imports)
    if not parameters:
        return {}
    attributes: dict[str, _Binding] = {}
    for assignment in constructor.body:
        if not isinstance(assignment, ast.Assign):
            continue
        binding = parameters.get(_key(assignment.value))
        if binding is None:
            continue
        for target in assignment.targets:
            if isinstance(target, ast.Attribute):
                attributes[_load_key(target)] = binding
    return attributes


def _load_key(node: ast.expr) -> str:
    match node:
        case ast.Name():
            return _key(ast.Name(id=node.id, ctx=ast.Load()))
        case ast.Attribute():
            return _key(ast.Attribute(value=node.value, attr=node.attr, ctx=ast.Load()))
        case _:
            pass
    return _key(node)


def _constants(statements: Sequence[ast.stmt]) -> dict[str, ast.expr]:
    values: dict[str, ast.expr] = {}
    for statement in statements:
        if isinstance(statement, ast.Assign):
            for target in statement.targets:
                if isinstance(target, ast.Name):
                    values[target.id] = statement.value
        elif isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name) and statement.value:
            values[statement.target.id] = statement.value
    return values


@dataclass
class _Analysis:
    imports: ImportIndex
    constants: dict[str, ast.expr]
    findings: dict[int, ast.Call]
    raised: list[_State] | None = None

    def block(self, statements: Sequence[ast.stmt], state: _State) -> _State | None:
        for statement in statements:
            match statement:
                case ast.With() | ast.AsyncWith():
                    result = self.with_block(statement, state)
                case ast.If():
                    result = self.branches(statement, state)
                case ast.Try() | ast.TryStar():
                    result = self.try_block(statement, state)
                case ast.Raise() if self.raised is not None:
                    self.executions(statement, state)
                    self.raised.append(state.copy())
                    return None
                case ast.Return() | ast.Raise():
                    self.executions(statement, state)
                    self.flush(state)
                    return None
                case ast.Expr() | ast.Assign() | ast.AnnAssign():
                    self.simple(statement, state)
                    result = state
                case ast.Pass():
                    result = state
                case _:
                    self.flush(state)
                    result = _State(transactions=state.transactions.copy())
            if result is None:
                return None
            state = result
        return state

    def with_block(self, statement: ast.With | ast.AsyncWith, state: _State) -> _State | None:
        prior_transactions = state.transactions.copy()
        for item in statement.items:
            call = item.context_expr
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute):
                binding = state.bindings.get(_key(call.func.value))
                if binding and call.func.attr == "transaction" and binding.kind == "connection":
                    state.transactions.add(binding.connection)
            state.transactions.update(
                binding.connection
                for argument in _transaction_helper_arguments(call)
                if (binding := state.bindings.get(_key(argument))) and binding.kind == "connection"
            )
            if item.optional_vars:
                self.bind(item.optional_vars, call, state)
        result = self.block(statement.body, state)
        if result is not None:
            result.transactions = prior_transactions
        return result

    def branches(self, statement: ast.If, state: _State) -> _State | None:
        if isinstance(statement.test, ast.Constant):
            return self.block(statement.body if statement.test.value else statement.orelse, state)
        return _merge(self.block(statement.body, state.copy()), self.block(statement.orelse, state.copy()))

    def try_block(self, statement: ast.Try | ast.TryStar, state: _State) -> _State | None:
        rebound = {
            _load_key(node)
            for child in statement.body
            for node in ast.walk(child)
            if isinstance(node, ast.Name | ast.Attribute) and not isinstance(node.ctx, ast.Load)
        }
        entry = state.copy()
        entry.bindings = {key: value for key, value in entry.bindings.items() if key not in rebound}
        entry.constants = {
            name: value for name, value in entry.constants.items() if _load_key(ast.Name(id=name)) not in rebound
        }
        caught: list[_State] = []
        outer, self.raised = self.raised, caught if statement.handlers else self.raised
        normal = self.block(statement.body, state)
        self.raised = outer
        entry = reduce(_join, caught, entry)
        if normal is not None:
            normal = self.block(statement.orelse, normal)
        normal = _merge(normal, *(self.block(handler.body, entry.copy()) for handler in statement.handlers))
        return self.block(statement.finalbody, normal) if normal is not None else None

    def simple(self, statement: ast.stmt, state: _State) -> None:
        self.executions(statement, state)
        match statement:
            case ast.Assign():
                for target in statement.targets:
                    self.bind(target, statement.value, state)
            case ast.AnnAssign() if statement.value:
                self.bind(statement.target, statement.value, state)
            case _:
                pass

    def bind(self, target: ast.expr, value: ast.expr, state: _State) -> None:
        binding = state.bindings.get(_key(value))
        if isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute):
            parent = state.bindings.get(_key(value.func.value))
            if parent and parent.kind == "pool" and value.func.attr == "connection":
                binding = _Binding("connection", id(value))
            elif parent and parent.kind == "connection" and value.func.attr == "cursor":
                binding = _Binding("cursor", parent.connection)
        key = _load_key(target)
        state.bindings.pop(key, None)
        if binding:
            state.bindings[key] = binding
        if isinstance(target, ast.Name):
            state.constants[target.id] = value

    def executions(self, statement: ast.stmt, state: _State) -> None:
        if not state.bindings:
            return
        for node in _eager_nodes(statement):
            match node:
                case ast.Call(func=ast.Attribute(value=receiver, attr=method)) as call:
                    binding = state.bindings.get(_key(receiver))
                case _:
                    continue
            if not binding or binding.kind == "pool" or binding.connection in state.transactions:
                continue
            match method:
                case "commit" if binding.kind == "connection":
                    self.commit(binding.connection, state)
                case "execute" | "executemany" if call.args:
                    self.execute(call, binding.connection, state)
                case _:
                    pass

    def execute(self, node: ast.Call, connection: int, state: _State) -> None:
        sql = self.sql(node.args[0], state, frozenset())
        if sql is None:
            return
        effects = _sql_effects(sql)
        if effects.mutation and (connection in state.writes or connection in state.locks):
            first = state.locks.get(connection, node)
            if connection in state.committed:
                self.findings.setdefault(connection, first)
            else:
                state.pending.setdefault(connection, first)
        if effects.locking and not effects.mutation:
            state.locks.setdefault(connection, node)
        if effects.mutation:
            state.writes.add(connection)

    @staticmethod
    def commit(connection: int, state: _State) -> None:
        state.pending.pop(connection, None)
        if connection in state.writes or connection in state.locks:
            state.committed.add(connection)

    def flush(self, state: _State) -> None:
        for connection, node in state.pending.items():
            self.findings.setdefault(connection, node)
        state.pending.clear()

    def sql(self, node: ast.expr, state: _State, seen: frozenset[str]) -> str | None:
        match node:
            case ast.Name():
                if node.id in seen:
                    return None
                value = state.constants.get(node.id, self.constants.get(node.id))
                return self.sql(value, state, seen | {node.id}) if value else None
            case ast.Call():
                if self.imports.resolves(node.func, sources=frozenset({"psycopg.sql"}), symbol="SQL") and node.args:
                    return self.sql(node.args[0], state, seen)
                if isinstance(node.func, ast.Attribute) and node.func.attr == "format":
                    return self.sql(node.func.value, state, seen)
                return None
            case _:
                pass
        return sql_string_value(node, interpolation_placeholder=_SPLICE)


def _transaction_helper_arguments(node: ast.expr) -> Iterator[ast.expr]:
    while isinstance(node, ast.Call | ast.Attribute):
        match node:
            case ast.Call(func=ast.Name(id=name) | ast.Attribute(attr=name)) if name.lower().endswith("transaction"):
                yield from (*node.args, *(keyword.value for keyword in node.keywords))
            case _:
                pass
        node = node.func if isinstance(node, ast.Call) else node.value


def _merge(*states: _State | None) -> _State | None:
    reached = [state for state in states if state is not None]
    return reduce(_join, reached) if reached else None


def _join(left: _State, right: _State) -> _State:
    return _State(
        bindings={key: value for key, value in left.bindings.items() if right.bindings.get(key) == value},
        writes=left.writes | right.writes,
        locks=left.locks | right.locks,
        transactions=left.transactions & right.transactions,
        constants={key: value for key, value in left.constants.items() if right.constants.get(key) is value},
        pending=left.pending | right.pending,
        committed=left.committed | right.committed,
    )


def _eager_nodes(node: ast.AST) -> Iterator[ast.AST]:
    if isinstance(
        node, ast.Lambda | ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp | ast.IfExp | ast.BoolOp
    ):
        return
    yield node
    for child in ast.iter_child_nodes(node):
        yield from _eager_nodes(child)


@dataclass(frozen=True)
class _SqlEffects:
    mutation: bool
    locking: bool


_NO_EFFECTS = _SqlEffects(mutation=False, locking=False)


def _sql_effects(sql: str) -> _SqlEffects:
    texts = dict.fromkeys(sql.replace(_SPLICE, stand_in) for stand_in in _SPLICE_STAND_INS)
    readings = map(_parsed_effects, texts)
    return next((effects for effects in readings if effects.mutation or effects.locking), _NO_EFFECTS)


def _parsed_effects(sql: str) -> _SqlEffects:
    import sqlglot  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- paired with the lazy parser.
    from sqlglot.errors import SqlglotError  # ruff: ignore[import-outside-top-level] -- paired with the lazy parser.

    try:
        queries = sqlglot.parse(sql, read="postgres")
    except SqlglotError:
        return _NO_EFFECTS
    mutations = (exp.Insert, exp.Update, exp.Delete, exp.Merge)
    mutation = False
    locking = False
    for query in queries:
        if query is not None:
            mutation = mutation or query.find(*mutations) is not None
            locking = locking or _takes_advisory_transaction_lock(query) or query.find(exp.Lock) is not None
    return _SqlEffects(mutation=mutation, locking=locking)


def _takes_advisory_transaction_lock(query: exp.Expr) -> bool:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- paired with the lazy parser.

    if not isinstance(query, exp.Select):
        return False
    children = tuple(query.iter_expressions())
    if len(children) != 1 or children[0].arg_key != "expressions":
        return False
    projection: exp.Expr | None = children[0]
    if isinstance(projection, exp.Alias):
        projection = sql_arg(projection, "this")
    if isinstance(projection, exp.Dot):
        schema = sql_arg(projection, "this")
        if not isinstance(schema, exp.Identifier) or sql_identifier(schema) != "pg_catalog":
            return False
        projection = sql_arg(projection, "expression")
    if not isinstance(projection, exp.Anonymous) or not projection.name.isascii():
        return False
    name = sql_identifier(sql_arg(projection, "this")) or projection.name.lower()
    return name in _BLOCKING_ADVISORY_LOCKS and len(sql_args(projection, "expressions")) in {1, 2}
