from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, ClassVar, final, override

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
from sarj_python_lint.rules._annotation_semantics import AnnotationSemantics, scope_bound_names
from sarj_python_lint.rules._ast_names import root_name, terminal_name
from sarj_python_lint.rules._resource_provenance import import_name_for_binding
from sarj_python_lint.rules._sql import is_store_module, template_parameters
from sarj_python_lint.rules._store_sql import (
    StoreQuery,
    inserts_without_conflict_policy,
    relation_key,
    sql_child,
    store_queries,
)
from sarj_python_lint.rules._store_writes import (
    StoreOwners,
    executed_queries,
    method_parameters,
    methods,
    own_nodes,
    same_type,
    sql_arg,
    sql_args,
    sql_identifier,
    sql_table,
)


_MAX_UPSERT_CALL_DEPTH = 3
_MIN_FIELD_SETTERS = 2
_EXECUTIONS = frozenset({"copy", "execute", "executemany"})
_HANDLE_METHODS = frozenset({"connection", "cursor", "fetchall", "fetchmany", "fetchone", "pipeline", "transaction"})
_HANDLE_TYPES = frozenset({"AsyncConnection", "AsyncCursor", "Connection", "Cursor"})
_CONCURRENCY_COLUMNS = frozenset({"revision", "updated_at", "version"})
_LIFECYCLE_COLUMNS = frozenset({"state", "status"})
_LIFECYCLE_SUFFIXES = ("_state", "_status")
_BRANCH_STATEMENTS = (
    ast.If,
    ast.Match,
    ast.Try,
    ast.TryStar,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.Raise,
    ast.Assert,
)


if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Set as AbstractSet

    from sqlglot import exp

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex
    from sarj_python_lint.rules._store_writes import Function


_BAD = "from pydantic import BaseModel\nclass UserInput(BaseModel):\n    id: str\n    name: str\nclass UserStore:\n    async def upsert(self, data: UserInput) -> User:\n        await self.cursor.execute('INSERT INTO users (id, name) VALUES (%s, %s) ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name', (data.id, data.name))\n    async def set_name(self, id_: str, name: str) -> User:\n        await self.cursor.execute('UPDATE users SET name = %s WHERE id = %s', (name, id_))\n"

_FANOUT_BAD = """from psycopg import AsyncCursor
class ItemStore:
    def __init__(self, cursor: AsyncCursor):
        self.cursor = cursor
    async def upsert(self, item):
        await self.cursor.execute('INSERT INTO item(id, name) VALUES(%s, %s) ON CONFLICT(id) DO UPDATE SET name=EXCLUDED.name', (item.id, item.name))
    async def set_name_before_start(self, key, name):
        await self.cursor.execute('UPDATE item SET name=%s WHERE id=%s AND started_at IS NULL', (name, key))
"""

_INSERT_ONLY_BAD = """from psycopg import AsyncConnection
class ItemStore:
    def __init__(self, connection: AsyncConnection):
        self.connection = connection
    async def upsert(self, item):
        await self.connection.execute('INSERT INTO item (owner_id, name) VALUES (%s, %s)', (item.owner_id, item.name))
"""

_SETTERS_BAD = """from psycopg import AsyncConnection
class ItemStore:
    def __init__(self, connection: AsyncConnection):
        self.connection = connection
    async def set_name(self, item_id, name):
        await self.connection.execute('UPDATE item SET name = %s WHERE id = %s', (name, item_id))
    async def set_policy(self, item_id, policy):
        await self.connection.execute('UPDATE item SET policy = %s WHERE id = %s', (policy, item_id))
"""

_SETTERS_GOOD = """from typing import Self
from psycopg import AsyncConnection
from psycopg.types.json import Jsonb
from pydantic import MISSING, BaseModel, ConfigDict, model_validator
class UpdateItem(BaseModel):
    model_config = ConfigDict(frozen=True, extra='forbid')
    name: str | MISSING = MISSING
    policy: str | MISSING | None = MISSING
    @model_validator(mode='after')
    def _require_change(self) -> Self:
        if all(value is MISSING for value in dict[str, object](self).values()):
            raise ValueError('Set at least one field')
        return self
class ItemStore:
    def __init__(self, connection: AsyncConnection):
        self.connection = connection
    async def update(self, item_id: str, changes: UpdateItem) -> bool:
        updated = await self.connection.execute(
            'UPDATE item SET (name, policy) = (SELECT patch.name, patch.policy FROM jsonb_populate_record(item, %s) AS patch) WHERE id = %s',
            (Jsonb(changes.model_dump(mode='json')), item_id),
        )
        return updated.rowcount == 1
"""


@final
class StoreFieldUpdateReusesUpsert(Rule):
    id = "store-field-update-reuses-upsert"
    code = "SARJ517"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        aliases=("store-mutation-command-fanout",),
        default_level=Severity.WARNING,
        summary="Write ordinary fields through one typed store command instead of one setter per field.",
        rationale="Each per-field SQL method repeats the same key, tenant scope, timestamp and missing-row handling, and every new field adds another method, fake and test. The copies drift, and callers that change two fields need two writes.",
        remediation="Declare the writable fields on one model and expose one command: `update(id, changes: UpdateItem)` when the row must already exist, or `upsert(item: UpsertItem)` when creating it is intended. Distinguish an omitted field, which stays unchanged, from an explicit null, for example with Pydantic's `MISSING` default, and let the model reject a change that sets nothing. Keep the existing WHERE scope and report a missing row instead of inserting it. Keep claims, revocations, status changes, counters, compare-and-set writes and separately authorized or audited writes as their own methods. Name a method that only adds rows `create`, not `upsert`.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only a single literal PostgreSQL UPDATE on the same table as a literal upsert is checked, with equality predicates exactly matching the conflict key and direct bound-value assignments already covered by EXCLUDED field assignments.",
            "The command's fields must resolve from a source-declared class and flow directly into one INSERT VALUES row through literal positional or named parameters. Shadowed annotations, explicit descriptors and class keywords do not prove writable fields. The setter and upsert must declare the same result type, RETURNING projection and updated_at policy. SQL composition, inherited fields, dynamic commands, conditional or transformed upserts, unknown decorators, Python branching, arithmetic, joins, CTEs and multiple statements are excluded.",
            "The finding is a consolidation review, not proof that INSERT ON CONFLICT preserves update-only behavior. A missing row must not be created accidentally; omitted fields must not be overwritten by defaults.",
            "Context-manager behavior and other surrounding effects are not proven equivalent. Share ordinary write implementation behind existing authorization or transaction wrappers while preserving those contracts.",
            "Generated and test sources are excluded. There is no automatic replacement and no requirement to expose immutable or privileged model fields.",
            "This is API consolidation advice, not proof that writes are equivalent. Checks non-test store modules with an `upsert` and a set_-named direct UPDATE of the same exactly qualified relation, and reports the setter only when every column it writes, apart from updated_at, is one the upsert's ON CONFLICT DO UPDATE sets from a given value: `EXCLUDED.name`, a bound parameter, an expression over only those, or a COALESCE that starts with one. A column the upsert leaves alone or changes only in some state, a DO UPDATE with a WHERE, DO NOTHING and a plain INSERT do not make a setter redundant, so the setter stays silent there and counts towards the class finding below. A bounded direct same-class helper call can establish the INSERT. Dynamic relation names, inherited upserts, unknown decorators or receivers, unknown owners and unrelated relations abstain. Duplicate or overwritten declarations and direct method attribute assignments are excluded; indirect runtime monkey-patching remains unsupported.",
            "Without an upsert, one finding per class and table reports two or more set_ or update_ methods that each run a single unconditional UPDATE, assign only bound values, and match the same key columns by equality. Status and state columns, revision predicates, computed assignments, extra predicates, branches or discarded calls around the write, helper-built SQL and unknown decorators are treated as separate operations. A lone setter and per-field getters are not reported: one method is not a fan-out, and a narrow read can be a deliberate projection. A class that already has a per-method finding gets no class finding.",
            "Also reviews source-visible abstract set_ methods declared beside an abstract upsert in a store interface. The explicit setter API spelling triggers this interface policy; it does not prove the method is redundant. An interface that a class in the same module implements with its own upsert is not reviewed, because the SQL there decides.",
            "Also reports an `upsert` or `upsert_*` method whose recovered SQL, including that of direct same-class instance helpers, inserts rows without any conflict clause and never updates, deletes or merges a row. Callers read the name as safe to repeat, and other checks on this rule treat the method as the place for field writes. An ON CONFLICT clause of either kind, a NOT EXISTS guard, an exception handler, SQL that cannot be recovered, class-method helpers, a call on another object the store holds, and a store, connection or cursor handed to other code are excluded, because the row may be kept or changed there. When one upsert method calls another, only the inner one is reported.",
            "The duplicate-field finding takes precedence at the same method; guarded and multi-statement setters can still be reported for review, one diagnostic per method, with no automatic edit.",
        ),
        examples={
            "duplicate-field-update": RuleExample(
                title="Consolidate an ordinary field write",
                outcome=ExampleOutcome.MATCH,
                files={"app/user_store.py": _BAD},
                focus_path="app/user_store.py",
                expected_count=1,
                public=True,
            ),
            "guarded-field-update": RuleExample(
                title="Keep an update with a distinct concurrency contract",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/user_store.py": _BAD.replace("WHERE id = %s'", "WHERE id = %s AND version = %s'")
                    .replace("name: str) -> User:", "name: str, version: int) -> User:")
                    .replace("(name, id_)", "(name, id_, version)")
                },
                focus_path="app/user_store.py",
                expected_count=0,
                public=True,
            ),
            "conditional-setter": RuleExample(
                scenario="setter-review",
                title="Review a separate guarded setter",
                outcome=ExampleOutcome.MATCH,
                files={"app/item_store.py": _FANOUT_BAD},
                focus_path="app/item_store.py",
                expected_count=1,
                public=True,
            ),
            "different-relation": RuleExample(
                scenario="setter-review",
                title="Different relation ownership is preserved",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/item_store.py": _FANOUT_BAD.replace("UPDATE item SET", "UPDATE other SET")},
                focus_path="app/item_store.py",
                expected_count=0,
                public=False,
            ),
            "column-the-upsert-leaves-alone": RuleExample(
                scenario="setter-review",
                title="Keep a setter for a column the upsert never writes",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/item_store.py": _FANOUT_BAD.replace(
                        "DO UPDATE SET name=EXCLUDED.name", "DO UPDATE SET owner=EXCLUDED.owner"
                    ).replace("item(id, name) VALUES", "item(id, owner) VALUES")
                },
                focus_path="app/item_store.py",
                expected_count=0,
                public=True,
            ),
            "field-setters-without-upsert": RuleExample(
                scenario="field-setter-fanout",
                title="Replace one setter per field",
                outcome=ExampleOutcome.MATCH,
                files={"app/item_store.py": _SETTERS_BAD},
                focus_path="app/item_store.py",
                expected_count=1,
                public=True,
            ),
            "insert-only-upsert": RuleExample(
                scenario="insert-only-upsert",
                title="An upsert that can only add rows",
                outcome=ExampleOutcome.MATCH,
                files={"app/item_store.py": _INSERT_ONLY_BAD},
                focus_path="app/item_store.py",
                expected_count=1,
                public=True,
            ),
            "insert-named-create": RuleExample(
                scenario="insert-only-upsert",
                title="The name says that a row is added",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/item_store.py": _INSERT_ONLY_BAD.replace("def upsert(", "def create(")},
                focus_path="app/item_store.py",
                expected_count=0,
                public=True,
            ),
            "typed-update-command": RuleExample(
                scenario="field-setter-fanout",
                title="Update existing rows through one typed command",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/item_store.py": _SETTERS_GOOD},
                focus_path="app/item_store.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.generated or not is_store_module(context.path) or context.tree is None:
            return []
        duplicates = tuple(_duplicate_field_setters(context))
        findings = [
            Diagnostic(
                path=context.path,
                line=method.lineno,
                col=method.col_offset + 1,
                code=self.code,
                severity=Severity.WARNING,
                message=f"`{method.name}` repeats fields already writable by `upsert`; consolidate the ordinary write command while preserving update-only/missing-row, omission/null, authorization and concurrency behavior.",
            )
            for method in duplicates
            if not context.suppressions.is_suppressed(method.lineno, self.code)
        ]
        queries = tuple(store_queries(context))
        declared = _declared_methods(context)
        selected = _update_setter_methods(queries, declared, _upsert_columns(queries, declared, context), context)
        selected.update(_abstract_setters(context, declared))
        precise = {finding.line for finding in findings}
        findings.extend(
            Diagnostic(
                context.path,
                method.lineno,
                method.col_offset + 1,
                self.code,
                f"Review `{method.name}` beside the model upsert; consolidate the typed mutation surface where possible while preserving its missing-row, authorization, transaction and concurrency contract.",
                severity=Severity.WARNING,
            )
            for method in sorted(selected, key=lambda node: (node.lineno, node.col_offset))
            if method.lineno not in precise
        )
        selected.update(duplicates)
        unreported = {owner: value for owner, value in declared.items() if selected.isdisjoint(value.values())}
        findings.extend(
            Diagnostic(
                context.path,
                fanout.owner.lineno,
                fanout.owner.col_offset + 1,
                self.code,
                f"`{fanout.owner.name}` updates `{fanout.table}` through {len(fanout.setters)} field setters ({', '.join(f'`{name}`' for name in fanout.setters)}); replace them with one `update(id, changes)` whose typed model declares the writable fields. Leave omitted fields unchanged and report a missing row instead of inserting it.",
                severity=Severity.WARNING,
            )
            for fanout in _field_setter_fanouts(queries, unreported, context)
        )
        findings.extend(
            Diagnostic(
                context.path,
                upsert.method.lineno,
                upsert.method.col_offset + 1,
                self.code,
                f"`{upsert.method.name}` only inserts into `{upsert.table}`: no statement it runs updates a row, so a second call adds a row or fails. Name it `{upsert.method.name.replace('upsert', 'create', 1)}`, or give the INSERT an `ON CONFLICT (key) DO UPDATE` when callers expect the row to change.",
                severity=Severity.WARNING,
            )
            for upsert in _insert_only_upserts(queries, declared, context)
        )
        return findings


@dataclass(frozen=True, slots=True)
class _SetterTarget:
    owner: ast.ClassDef
    relation: tuple[str, ...]
    keys: frozenset[str]


@dataclass(frozen=True, slots=True)
class _SetterFanout:
    owner: ast.ClassDef
    table: str
    setters: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _InsertOnlyUpsert:
    method: Function
    table: str


def _insert_only_upserts(
    queries: tuple[StoreQuery, ...],
    declared: Mapping[ast.ClassDef, dict[str, Function]],
    context: PythonFileContext,
) -> Iterator[_InsertOnlyUpsert]:
    if not queries:
        return
    by_method: defaultdict[Function, list[StoreQuery]] = defaultdict(list)
    for query in queries:
        if query.method is not None:
            by_method[query.method].append(query)
    for owned in declared.values():
        found: dict[Function, _InsertOnlyUpsert] = {}
        reached: dict[Function, set[Function]] = {}
        for name, method in owned.items():
            if name != "upsert" and not name.startswith("upsert_"):
                continue
            reached[method] = _reachable_methods(method, owned, context)
            table = _only_inserted_table(reached[method], by_method, context)
            if table is not None:
                found[method] = _InsertOnlyUpsert(method, table)
        for method, upsert in found.items():
            if found.keys().isdisjoint(reached[method] - {method}):
                yield upsert


def _only_inserted_table(
    reached: Collection[Function], by_method: Mapping[Function, list[StoreQuery]], context: PythonFileContext
) -> str | None:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    queries = sorted(
        (query for method in reached for query in by_method.get(method, ())), key=lambda query: query.execution.lineno
    )
    accounted = _AccountedCalls(
        frozenset(query.execution for query in queries), frozenset(method.name for method in reached), context
    )
    if any(_may_write_elsewhere(method, accounted) for method in reached):
        return None
    tables: list[str] = []
    for statement in (query.statement for query in queries):
        if not isinstance(statement, exp.Query | exp.Insert) or statement.find(
            exp.Update, exp.Delete, exp.Merge, exp.OnConflict
        ):
            return None
        if (insert := statement.find(exp.Insert)) is None:
            continue
        relation = sql_child(insert, "this")
        key = relation_key(sql_child(relation, "this") if isinstance(relation, exp.Schema) else relation)
        if key is None or statement.find(exp.Exists) or not inserts_without_conflict_policy(statement):
            return None
        tables.append(".".join(key))
    return tables[0] if tables else None


@dataclass(frozen=True, slots=True)
class _AccountedCalls:
    executions: frozenset[ast.Call]
    helpers: frozenset[str]
    context: PythonFileContext

    def includes(self, call: ast.Call, owned: AbstractSet[str], handles: AbstractSet[str]) -> bool:
        match call.func:
            case ast.Attribute(value=ast.Name(id="self"), attr=name):
                return name in self.helpers
            case ast.Attribute(attr=name) if name in _EXECUTIONS:
                return call in self.executions
            case ast.Attribute(value=receiver, attr=name) if (
                root_name(receiver) in owned and name not in _HANDLE_METHODS
            ):
                return False
            case _:
                arguments = (*call.args, *(item.value for item in call.keywords))
                return self.context.imports.resolved_qualified_name(
                    call.func
                ) != "contextlib.suppress" and handles.isdisjoint(map(root_name, arguments))


def _may_write_elsewhere(method: Function, accounted: _AccountedCalls) -> bool:
    nodes = tuple(own_nodes(method))
    if any(isinstance(node, ast.Try | ast.TryStar) and node.handlers for node in nodes):
        return True
    arguments = (*method.args.posonlyargs, *method.args.args, *method.args.kwonlyargs)
    handles = {argument.arg for argument in arguments if argument.annotation and _names_handle(argument.annotation)}
    handles.update(
        node.optional_vars.id
        for node in nodes
        if isinstance(node, ast.withitem) and isinstance(node.optional_vars, ast.Name)
    )
    owned = {"self", *_assigned_names(nodes, lambda value: root_name(value) == "self")}
    handles.update(owned, _assigned_names(nodes, _opens_handle))
    return any(isinstance(node, ast.Call) and not accounted.includes(node, owned, handles) for node in nodes)


def _assigned_names(nodes: tuple[ast.AST, ...], accepts: Callable[[ast.expr], bool]) -> set[str]:
    return {
        node.targets[0].id
        for node in nodes
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name) and accepts(node.value)
    }


def _opens_handle(value: ast.expr) -> bool:
    return isinstance(value, ast.Call) and terminal_name(value.func) in {"connection", "cursor"}


def _names_handle(annotation: ast.expr) -> bool:
    return any(terminal_name(node) in _HANDLE_TYPES for node in own_nodes(annotation) if isinstance(node, ast.expr))


def _field_setter_fanouts(
    queries: tuple[StoreQuery, ...],
    declared: Mapping[ast.ClassDef, dict[str, Function]],
    context: PythonFileContext,
) -> Iterator[_SetterFanout]:
    if not queries:
        return
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    groups: defaultdict[_SetterTarget, dict[str, frozenset[str]]] = defaultdict(dict)
    for query in queries:
        owner, method, statement = query.owner, query.method, query.statement
        if (
            owner is None
            or method is None
            or not isinstance(statement, exp.Update)
            or declared.get(owner, {}).get(method.name) is not method
            or not _is_field_setter(method, query.execution, context)
        ):
            continue
        relation = relation_key(sql_child(statement, "this"))
        keys, fields = _update_keys(statement), _assigned_fields(statement)
        if relation is not None and keys and fields and not _has_own_transition(keys, fields):
            groups[_SetterTarget(owner, relation, keys)][method.name] = fields
    for target, setters in groups.items():
        if len(setters) >= _MIN_FIELD_SETTERS and len(set(setters.values())) > 1:
            yield _SetterFanout(target.owner, ".".join(target.relation), tuple(setters))


def _is_field_setter(method: Function, execution: ast.Call, context: PythonFileContext) -> bool:
    return (
        method.name.startswith(("set_", "update_"))
        and _instance_method(method, context)
        and _only_writes(method, execution)
    )


def _has_own_transition(keys: frozenset[str], fields: frozenset[str]) -> bool:
    return bool(keys & (_CONCURRENCY_COLUMNS | fields)) or any(
        column in _LIFECYCLE_COLUMNS or column.endswith(_LIFECYCLE_SUFFIXES) for column in keys | fields
    )


def _only_writes(method: Function, execution: ast.Call) -> bool:
    if _execute_call(method) is not execution:
        return False
    for node in own_nodes(method):
        match node:
            case ast.stmt() if isinstance(node, _BRANCH_STATEMENTS) and node.lineno <= execution.lineno:
                return False
            case ast.IfExp() | ast.BoolOp() | ast.ListComp() | ast.SetComp() | ast.DictComp() | ast.GeneratorExp() if (
                execution in own_nodes(node)
            ):
                return False
            case ast.Expr(value=ast.Await(value=ast.Call() as call) | (ast.Call() as call)) if (
                call is not execution and terminal_name(call.func) != "commit"
            ):
                return False
            case _:
                continue
    return True


def _update_setter_methods(
    queries: tuple[StoreQuery, ...],
    declared: Mapping[ast.ClassDef, dict[str, Function]],
    upserts: Mapping[ast.ClassDef, Mapping[tuple[str, ...], AbstractSet[str]]],
    context: PythonFileContext,
) -> set[Function]:
    if not queries:
        return set()
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    selected: set[Function] = set()
    for query in queries:
        if (
            query.method is None
            or query.owner is None
            or not query.method.name.startswith("set_")
            or declared.get(query.owner, {}).get(query.method.name) is not query.method
            or not _instance_method(query.method, context)
        ):
            continue
        match query.statement:
            case exp.Update() as statement if _repeats_upsert(statement, upserts.get(query.owner, {})):
                selected.add(query.method)
            case _:
                continue
    return selected


def _repeats_upsert(update: exp.Update, upserts: Mapping[tuple[str, ...], AbstractSet[str]]) -> bool:
    relation = relation_key(sql_child(update, "this"))
    assigned = _set_columns(sql_args(update, "expressions")) - {"updated_at"}
    return relation is not None and bool(assigned) and assigned <= upserts.get(relation, frozenset())


def _set_columns(assignments: Iterable[exp.Expr]) -> frozenset[str]:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    targets = (target for assignment in assignments if (target := sql_arg(assignment, "this")) is not None)
    return frozenset(
        name for target in targets for column in target.find_all(exp.Column) if (name := sql_identifier(column))
    )


def _takes_given_value(assignment: exp.Expr) -> bool:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    value = sql_arg(assignment, "expression")
    if isinstance(value, exp.Coalesce):
        value = sql_arg(value, "this")
    if value is None or value.find(exp.Query) is not None:
        return False
    columns = tuple(value.find_all(exp.Column))
    return (bool(columns) or value.find(exp.Placeholder) is not None) and all(
        sql_identifier(sql_arg(column, "table")) == "excluded" for column in columns
    )


def _duplicate_field_setters(context: PythonFileContext) -> Iterator[Function]:
    if context.tree is None or "upsert" not in context.symbol_source:
        return
    owners = StoreOwners(context)
    for owner in (node for node in context.tree.body if isinstance(node, ast.ClassDef)):
        if owner.keywords:
            continue
        declared = methods(owner)
        upsert = declared.get("upsert")
        contract = _upsert_contract(upsert, owners, context) if upsert is not None else None
        if contract is not None:
            yield from _redundant_updates(declared, contract, context, owners)


@dataclass(frozen=True)
class _UpsertContract:
    table: tuple[str | None, ...]
    keys: frozenset[str]
    fields: frozenset[str]
    updated_at_policy: exp.Expr | None
    returning: exp.Expr | None


def _upsert_contract(method: Function, owners: StoreOwners, context: PythonFileContext) -> _UpsertContract | None:
    parameters = method_parameters(method)
    if (
        parameters is None
        or len(parameters) != 1
        or parameters[0].annotation is None
        or not _ordinary_method(method, context)
    ):
        return None
    command = owners.annotation(parameters[0].annotation)
    queries = executed_queries(method, context.imports)
    if command is None or command[0].keywords or len(queries) != 1:
        return None
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    if not isinstance(queries[0], exp.Insert):
        return None
    query = queries[0]
    conflict = sql_arg(query, "conflict")
    schema = sql_arg(query, "this")
    table = sql_table(sql_arg(schema, "this")) if isinstance(schema, exp.Schema) else None
    if (
        table is None
        or not isinstance(conflict, exp.OnConflict)
        or sql_arg(conflict, "where")
        or sql_arg(conflict, "index_predicate")
        or sql_arg(query, "with_")
    ):
        return None
    command_fields = _command_fields(*command)
    keys = _key_columns(sql_args(conflict, "conflict_keys"))
    fields = frozenset(
        column
        for assignment in sql_args(conflict, "expressions")
        if (column := _excluded_field(assignment)) is not None
    )
    timestamps = tuple(
        assignment for assignment in sql_args(conflict, "expressions") if _timestamp_assignment(assignment)
    )
    if len(timestamps) > 1:
        return None
    if (
        not keys
        or not fields
        or len(fields) + len(timestamps) != len(sql_args(conflict, "expressions"))
        or not (keys | fields) <= command_fields
        or not (keys | fields) <= _command_insert_fields(method, parameters[0], query, owners)
    ):
        return None
    timestamp_policy = sql_arg(timestamps[0], "expression") if timestamps else None
    return _UpsertContract(table, keys, fields, timestamp_policy, sql_arg(query, "returning"))


def _command_fields(owner: ast.ClassDef, imports: ImportIndex) -> frozenset[str]:
    declared: set[str] = set()
    shadowed: set[str] = set()
    for statement in owner.body:
        if not isinstance(statement, ast.AnnAssign) or not isinstance(statement.target, ast.Name):
            shadowed.update(scope_bound_names([statement]))
            continue
        name = statement.target.id
        if name in declared:
            shadowed.add(name)
        declared.add(name)
        if not _instance_field(statement.annotation, imports) or _descriptor_default(statement.value, imports):
            shadowed.add(name)
    return frozenset(declared - shadowed)


def _descriptor_default(value: ast.expr | None, imports: ImportIndex) -> bool:
    if not isinstance(value, ast.Call):
        return False
    if imports.resolved_qualified_name(value.func) in {
        "builtins.property",
        "builtins.classmethod",
        "builtins.staticmethod",
    }:
        return True
    return (
        isinstance(value.func, ast.Name)
        and value.func.id in {"property", "classmethod", "staticmethod"}
        and imports.builtin_is_unshadowed(value.func.id)
    )


def _instance_field(annotation: ast.expr, imports: ImportIndex) -> bool:
    parsed = AnnotationSemantics(imports, MappingProxyType({})).parse(annotation)
    return parsed is not None and not any(
        isinstance(node, ast.Subscript)
        and imports.resolved_qualified_name(node.value)
        in {"typing.ClassVar", "typing_extensions.ClassVar", "dataclasses.InitVar"}
        for node in own_nodes(parsed)
    )


def _ordinary_method(method: Function, context: PythonFileContext) -> bool:
    if any(
        context.imports.resolved_qualified_name(decorator) not in {"typing.override", "typing_extensions.override"}
        for decorator in method.decorator_list
    ):
        return False
    return not any(
        isinstance(node, (*_BRANCH_STATEMENTS, ast.IfExp, ast.BoolOp, ast.comprehension))
        for statement in method.body
        if not isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
        for node in own_nodes(statement)
    )


def _execute_call(method: Function) -> ast.Call | None:
    calls = [
        node
        for statement in method.body
        if not isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
        for node in own_nodes(statement)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in {"execute", "executemany"}
    ]
    if len(calls) != 1:
        return None
    call = calls[0]
    return call if isinstance(call.func, ast.Attribute) and call.func.attr == "execute" else None


def _bound_values(call: ast.Call) -> ast.expr | None:
    match call.args:
        case [_, parameters] if not any(keyword.arg == "params" for keyword in call.keywords):
            return parameters
        case [query]:
            return next(
                (keyword.value for keyword in call.keywords if keyword.arg == "params"), template_parameters(query)
            )
        case _:
            return None


def _command_insert_fields(
    method: Function, parameter: ast.arg, query: exp.Insert, owners: StoreOwners
) -> frozenset[str]:
    row = _insert_row(query)
    call = _execute_call(method)
    bound = _bound_values(call) if call is not None else None
    if row is None or bound is None:
        return frozenset()
    columns, expressions = row
    arguments = _insert_arguments(bound, expressions)
    if arguments is None:
        return frozenset()
    return frozenset(
        name
        for column, value in zip(columns, arguments, strict=True)
        if (name := sql_identifier(column)) is not None
        and isinstance(value, ast.Attribute)
        and isinstance(value.value, ast.Name)
        and value.attr == name
        and owners.provenance.binding(value.value.id, value) is parameter
        and value.value.id not in owners.provenance.mutated
    )


def _insert_row(query: exp.Insert) -> tuple[tuple[exp.Expr, ...], tuple[exp.Expr, ...]] | None:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    schema = sql_arg(query, "this")
    values = sql_arg(query, "expression")
    rows = sql_args(values, "expressions") if isinstance(values, exp.Values) else ()
    columns = sql_args(schema, "expressions") if isinstance(schema, exp.Schema) else ()
    if len(rows) != 1 or not isinstance(rows[0], exp.Tuple):
        return None
    expressions = sql_args(rows[0], "expressions")
    return (columns, expressions) if len(columns) == len(expressions) else None


def _insert_arguments(bound: ast.expr, expressions: tuple[exp.Expr, ...]) -> tuple[ast.expr, ...] | None:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    if isinstance(bound, ast.Tuple | ast.List):
        if len(bound.elts) != len(expressions):
            return None
        if any(not isinstance(value, exp.Placeholder) or sql_arg(value, "this") is not None for value in expressions):
            return None
        return tuple(bound.elts)
    return _named_insert_arguments(bound, expressions) if isinstance(bound, ast.Dict) else None


def _named_insert_arguments(bound: ast.Dict, expressions: tuple[exp.Expr, ...]) -> tuple[ast.expr, ...] | None:
    names = _placeholder_names(expressions)
    bindings = {
        key.value: value
        for key, value in zip(bound.keys, bound.values, strict=True)
        if isinstance(key, ast.Constant) and isinstance(key.value, str)
    }
    if names is None or len(bindings) != len(bound.keys) or any(name not in bindings for name in names):
        return None
    return tuple(bindings[name] for name in names)


def _placeholder_names(expressions: tuple[exp.Expr, ...]) -> tuple[str, ...] | None:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    names: list[str] = []
    for expression in expressions:
        if not isinstance(expression, exp.Placeholder):
            return None
        name = sql_arg(expression, "this")
        if not isinstance(name, exp.Identifier):
            return None
        names.append(name.name)
    return tuple(names)


def _key_columns(expressions: tuple[exp.Expr, ...]) -> frozenset[str]:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    columns = [sql_arg(node, "this") if isinstance(node, exp.Ordered) else node for node in expressions]
    names = [sql_identifier(node) if isinstance(node, exp.Column) else None for node in columns]
    return frozenset(name for name in names if name is not None) if None not in names else frozenset()


def _excluded_field(assignment: exp.Expr) -> str | None:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    left, right = sql_arg(assignment, "this"), sql_arg(assignment, "expression")
    if not isinstance(assignment, exp.EQ) or not isinstance(left, exp.Column) or not isinstance(right, exp.Column):
        return None
    return (
        sql_identifier(left)
        if sql_identifier(sql_arg(right, "table")) == "excluded" and sql_identifier(left) == sql_identifier(right)
        else None
    )


def _redundant_updates(
    declared: Mapping[str, Function], contract: _UpsertContract, context: PythonFileContext, owners: StoreOwners
) -> list[Function]:
    result: list[Function] = []
    for name, method in declared.items():
        if (
            not name.startswith(("set_", "update_"))
            or not same_type(method.returns, declared["upsert"].returns)
            or isinstance(method, ast.AsyncFunctionDef) != isinstance(declared["upsert"], ast.AsyncFunctionDef)
            or not _ordinary_method(method, context)
            or not _direct_setter_parameters(method, owners)
        ):
            continue
        queries = executed_queries(method, context.imports)
        if len(queries) == 1:
            from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

            if isinstance(queries[0], exp.Update) and _plain_update(queries[0], contract):
                result.append(method)
    return result


def _direct_setter_parameters(method: Function, owners: StoreOwners) -> bool:
    call = _execute_call(method)
    bound = _bound_values(call) if call is not None else None
    parameters = method_parameters(method)
    if parameters is None:
        return False
    if isinstance(bound, ast.Tuple | ast.List):
        values = bound.elts
    elif isinstance(bound, ast.Dict) and all(isinstance(key, ast.Constant) for key in bound.keys):
        values = bound.values
    else:
        return False
    return bool(values) and all(
        isinstance(value, ast.Name) and owners.provenance.binding(value.id, value) in parameters for value in values
    )


def _plain_update(query: exp.Update, contract: _UpsertContract) -> bool:
    if sql_table(sql_arg(query, "this")) != contract.table or _update_keys(query) != contract.keys:
        return False
    timestamps = tuple(
        sql_arg(assignment, "expression")
        for assignment in sql_args(query, "expressions")
        if _timestamp_assignment(assignment)
    )
    if len(timestamps) > 1:
        return False
    timestamp_policy = timestamps[0] if timestamps else None
    if sql_arg(query, "returning") != contract.returning or timestamp_policy != contract.updated_at_policy:
        return False
    assigned = _assigned_fields(query)
    return bool(assigned) and assigned <= contract.fields


def _update_keys(query: exp.Update) -> frozenset[str]:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    table, where = sql_arg(query, "this"), sql_arg(query, "where")
    condition = sql_arg(where, "this") if isinstance(where, exp.Where) else None
    if (
        condition is None
        or (isinstance(table, exp.Table) and table.args.get("only"))
        or sql_arg(query, "with_")
        or sql_arg(query, "from_")
    ):
        return frozenset()
    predicates = tuple(condition.flatten()) if isinstance(condition, exp.And) else (condition,)
    names = [name for node in predicates if (name := _bound_column(node)) is not None]
    return frozenset(names) if len(set(names)) == len(predicates) else frozenset()


def _assigned_fields(query: exp.Update) -> frozenset[str]:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    assigned: set[str] = set()
    for assignment in sql_args(query, "expressions"):
        left, right = sql_arg(assignment, "this"), sql_arg(assignment, "expression")
        if not isinstance(assignment, exp.EQ) or not isinstance(left, exp.Column):
            return frozenset()
        if _timestamp_assignment(assignment):
            continue
        if not isinstance(right, exp.Placeholder):
            return frozenset()
        name = sql_identifier(left)
        if name is None:
            return frozenset()
        assigned.add(name)
    return frozenset(assigned)


def _timestamp_assignment(assignment: exp.Expr) -> bool:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    left, right = sql_arg(assignment, "this"), sql_arg(assignment, "expression")
    return (
        isinstance(assignment, exp.EQ)
        and sql_identifier(left) == "updated_at"
        and isinstance(right, exp.CurrentTimestamp)
    )


def _bound_column(node: exp.Expr) -> str | None:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    left, right = sql_arg(node, "this"), sql_arg(node, "expression")
    return (
        sql_identifier(left)
        if isinstance(node, exp.EQ) and isinstance(left, exp.Column) and isinstance(right, exp.Placeholder)
        else None
    )


def _upsert_columns(
    queries: tuple[StoreQuery, ...], declared: Mapping[ast.ClassDef, dict[str, Function]], context: PythonFileContext
) -> dict[ast.ClassDef, dict[tuple[str, ...], frozenset[str]]]:
    if not queries:
        return {}
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    upserts: dict[ast.ClassDef, dict[tuple[str, ...], frozenset[str]]] = {}
    reachable = {
        owner: _reachable_methods(value["upsert"], value, context)
        for owner, value in declared.items()
        if "upsert" in value
    }
    for query in queries:
        match query:
            case StoreQuery(owner=owner, method=method, statement=exp.Insert() as statement) if (
                owner is not None and method in reachable.get(owner, set())
            ):
                relation = sql_child(statement, "this")
                if isinstance(relation, exp.Schema):
                    relation = sql_child(relation, "this")
                conflict = sql_child(statement, "conflict")
                key = relation_key(relation)
                if key is None or conflict is None or sql_child(conflict, "where") is not None:
                    continue
                columns = _set_columns(filter(_takes_given_value, sql_args(conflict, "expressions")))
                known = upserts.setdefault(owner, {})
                known[key] = known.get(key, frozenset()) | columns
            case _:
                continue
    return upserts


def _abstract_setters(context: PythonFileContext, owners: Mapping[ast.ClassDef, dict[str, Function]]) -> set[Function]:
    result: set[Function] = set()
    implemented = _contracts_implemented_here(context, owners)
    for owner, declared in owners.items():
        upsert = declared.get("upsert")
        if upsert is None or owner in implemented or not _abstract(upsert, context):
            continue
        result.update(
            method for name, method in declared.items() if name.startswith("set_") and _abstract(method, context)
        )
    return result


def _contracts_implemented_here(
    context: PythonFileContext, owners: Mapping[ast.ClassDef, dict[str, Function]]
) -> set[ast.ClassDef]:
    provenance = context.static_resource_provenance
    contracts: set[ast.ClassDef] = set()
    pending = [
        owner
        for owner, declared in owners.items()
        if "upsert" in declared and not _abstract(declared["upsert"], context)
    ]
    while pending:
        bases = (
            provenance.runtime_binding(base.id, base) for base in pending.pop().bases if isinstance(base, ast.Name)
        )
        found = {base for base in bases if isinstance(base, ast.ClassDef)} - contracts
        contracts |= found
        pending.extend(found)
    return contracts


def _abstract(method: Function, context: PythonFileContext) -> bool:
    return _instance_method(method, context) and any(
        _runtime_import_name(decorator, context) == "abc.abstractmethod" for decorator in method.decorator_list
    )


def _reachable_methods(start: Function, declared: Mapping[str, Function], context: PythonFileContext) -> set[Function]:
    if not _instance_method(start, context):
        return set()
    reachable = {start}
    for _ in range(_MAX_UPSERT_CALL_DEPTH):
        discovered = {
            declared[node.func.attr]
            for method in reachable
            for node in own_nodes(method)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "self"
            and node.func.attr in declared
            and _instance_method(declared[node.func.attr], context)
            and context.static_resource_provenance.runtime_binding("self", node)
            is [*method.args.posonlyargs, *method.args.args][0]
        }
        if discovered <= reachable:
            break
        reachable.update(discovered)
    return reachable


def _declared_methods(context: PythonFileContext) -> dict[ast.ClassDef, dict[str, Function]]:
    declared = {
        owner: methods(owner)
        for owner in context.nodes(ast.ClassDef)
        if not owner.keywords
        and all(
            _runtime_import_name(decorator, context) in {"typing.final", "typing_extensions.final"}
            for decorator in owner.decorator_list
        )
    }
    for node in context.nodes(ast.Attribute):
        match node:
            case ast.Attribute(ctx=ast.Store() | ast.Del(), value=ast.Name(id=name)):
                match context.static_resource_provenance.runtime_binding(name, node):
                    case ast.ClassDef() as binding if binding in declared:
                        declared[binding].pop(node.attr, None)
                    case _:
                        pass
            case _:
                continue
    return declared


def _instance_method(method: Function, context: PythonFileContext) -> bool:
    positional = [*method.args.posonlyargs, *method.args.args]
    return (
        bool(positional)
        and positional[0].arg == "self"
        and all(
            _runtime_import_name(decorator, context)
            in {
                "abc.abstractmethod",
                "typing.override",
                "typing_extensions.override",
                "typing.final",
                "typing_extensions.final",
            }
            for decorator in method.decorator_list
        )
    )


def _runtime_import_name(expression: ast.expr, context: PythonFileContext) -> str | None:
    root = expression
    while isinstance(root, ast.Attribute):
        root = root.value
    provenance = context.static_resource_provenance
    match root:
        case ast.Name(id=name) if not (
            provenance.wildcard or provenance.dynamic_namespace or name in provenance.mutated
        ):
            binding = provenance.runtime_binding(name, expression)
        case _:
            return None
    if isinstance(binding, ast.alias):
        return import_name_for_binding(expression, binding, context.parents.get(binding))
    return None
