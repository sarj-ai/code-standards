from __future__ import annotations

import ast
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import TYPE_CHECKING, ClassVar, Literal, final, override
from weakref import WeakKeyDictionary

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_index import children as child_nodes, comprehension_results, walk as walk_ast
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._imports import ImportIndex
from sarj_python_lint.rules._ownerless_sql import empties_tables_or_reads_server
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._sql import is_statement_template
from sarj_python_lint.rules._suppression_comments import node_is_suppressed as _node_is_suppressed


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from sarj_python_lint._file_context import PythonFileContext


type _NativeKind = Literal["pool", "connection", "cursor"]

_POOL_MODULES = frozenset({"psycopg_pool"})
_POOL_TYPES = frozenset({"AsyncConnectionPool", "ConnectionPool"})
_CONNECTION_MODULES = frozenset({"psycopg"})
_PSYCOPG_MODULES = _POOL_MODULES | _CONNECTION_MODULES
_CONNECTION_TYPES = frozenset({"AsyncConnection", "Connection"})
_CURSOR_TYPES = frozenset({"AsyncCursor", "Cursor", "AsyncServerCursor", "ServerCursor", "AsyncRawCursor", "RawCursor"})
_EXECUTE_METHODS = frozenset({"execute", "executemany"})
_OWNED_METHODS = _EXECUTE_METHODS | {"copy", "stream"}
_QUERY_RENDERERS = frozenset({"as_string", "as_bytes"})
_TEMPLATE_MODULES = frozenset({"string.templatelib"})
_REFLECTIVE_WRITE_ARG_COUNT = 2
_LANGUAGE_ROOT_PATH_DEPTH = 2
_PACKAGE_ROOT_PATH_DEPTH = 3
_OPERATIONAL_ROOTS = frozenset({"backfill", "backfills", "bin", "scripts", "tools"})
_DECLARED_ALIAS_KINDS: WeakKeyDictionary[ast.Module, dict[str, str]] = WeakKeyDictionary()


class _Origin(StrEnum):
    INJECTED = "injected"
    EXTERNAL = "external"


@dataclass(frozen=True, slots=True)
class _TypeIndex:
    imports: ImportIndex
    aliases: Mapping[str, ast.expr]
    ambiguous: frozenset[str]
    globals: frozenset[str]
    imported_kinds: Mapping[str, str]


@dataclass(frozen=True, slots=True)
class _ClassOwnership:
    injected: frozenset[str]
    external: frozenset[str]


@dataclass(frozen=True, slots=True)
class _FunctionScope:
    function: ast.FunctionDef | ast.AsyncFunctionDef
    owner: ast.ClassDef | None


@final
class NoPsycopgExecutionOutsideInjectedOwner(ProjectRule):
    id = "no-psycopg-execution-outside-injected-owner"
    code = "SARJ415"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        summary="Psycopg execution occurs outside a constructor-injected persistence owner.",
        rationale=(
            "Free helpers and locally created clients can split query and transaction ownership across unrelated "
            "call sites, making persistence behavior harder to change consistently."
        ),
        remediation=(
            "Move the operation behind a store, repository, or narrow transaction owner that receives its Psycopg "
            "pool or connection through the constructor. Use an exact SARJ415 suppression when direct execution is "
            "the deliberate behavior under test."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        aliases=("sql-requires-injected-pool-owner",),
        limitations=(
            "Only import-proven psycopg connection/cursor and psycopg_pool ConnectionPool or AsyncConnectionPool flows are classified. A free helper receiving an imported Cursor or AsyncCursor retains external execution ownership.",
            "Execution covers execute, executemany, stream, and copy, including on the connection a cursor exposes. Module type aliases are followed, also inside a TYPE_CHECKING block and when an absolute import names them from the first-party module that declares them. Relative imports, module-qualified names, re-exported aliases and aliases of imported aliases are not followed. An imported alias replaced at run time by another module or by setattr keeps its declared type.",
            "A call that hands a pool, connection or cursor together with a t-string that starts with an uppercase SQL verb, a local bound to one, or a parameter annotated as string.templatelib.Template, to a function counts as an execution at the call. Other query types passed to a function are not followed.",
            "A module function that takes both a database and the Template it runs, and uses no module-level database, is not reported: the call that hands them over is the execution. That call is not reported when its Template comes from another function or a conditional expression, or when its pool comes from another module.",
            "Straightforward constructor injection, connection and cursor context managers, aliases, rebindings, and conservative control-flow joins are followed. A function used as a context manager whose first positional argument is an injected pool, connection or cursor is assumed to lend a connection; what it yields is not checked. Classes, tuple targets, keyword arguments and external pools abstain. Mutated module namespaces and class-local annotation shadows abstain. Cursor parameters of class methods have unknown interprocedural ownership and do not establish an external execution origin.",
            "Collected test modules, conftest.py, migrations, generated files, conventional operational-script roots, and literal SELECT 1 probes are excluded. Shared test-support helpers must use an injected owner.",
            "In shared test-support helpers, a single TRUNCATE written as one literal or a psycopg.sql.SQL literal with formatted names, and a SELECT written as one literal that reads only information_schema, listed PostgreSQL catalogs or server functions, is not reported: no store owns the whole database or the server. Other schema statements, constants, f-strings and every statement that reads or writes rows of an application table stay reported. A semicolon anywhere in the formatted statement keeps the finding; apart from that, what a formatted name holds is not checked.",
        ),
        examples={
            "free-psycopg-helper": RuleExample(
                title="Do not execute persistence operations in a free helper",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/retry_rows.py": "from psycopg_pool import AsyncConnectionPool\n\nasync def mark(pool: AsyncConnectionPool):\n    async with pool.connection() as conn:\n        await conn.execute('UPDATE call SET retry = true')\n"
                },
                focus_path="app/retry_rows.py",
                expected_count=1,
                public=True,
            ),
            "injected-store-psycopg": RuleExample(
                title="Execute through an injected persistence owner",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/store.py": "from psycopg_pool import AsyncConnectionPool\n\nclass Store:\n    def __init__(self, pool: AsyncConnectionPool):\n        self.pool = pool\n\n    async def save(self):\n        async with self.pool.connection() as conn:\n            await conn.execute('UPDATE call SET retry = true')\n"
                },
                focus_path="app/store.py",
                expected_count=0,
                public=True,
            ),
            "test-cleanup-truncates": RuleExample(
                scenario="test-cleanup",
                title="A shared fixture empties the test database, which no store owns",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "tests/fixtures/database.py": "from psycopg import AsyncConnection\n\nasync def empty(conn: AsyncConnection) -> None:\n    await conn.execute('TRUNCATE job, job_event')\n"
                },
                focus_path="tests/fixtures/database.py",
                expected_count=0,
                public=True,
            ),
            "test-cleanup-deletes-rows": RuleExample(
                scenario="test-cleanup",
                title="A shared fixture deletes rows of a table that its store owns",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/fixtures/database.py": "from psycopg import AsyncConnection\n\nasync def empty(conn: AsyncConnection) -> None:\n    await conn.execute('DELETE FROM job WHERE finished')\n"
                },
                focus_path="tests/fixtures/database.py",
                expected_count=1,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        path_parts = {part.lower() for part in path.parts}
        collected_test = path.name == "conftest.py" or path.name.startswith("test_") or path.name.endswith("_test.py")
        if (
            context.generated
            or collected_test
            or not path_parts.isdisjoint({"migration", "migrations"})
            or not _may_execute(context)
        ):
            return []
        imported_kinds = _imported_alias_kinds(context)
        calls = _psycopg_operation_calls(
            context,
            include_injected=False,
            include_probes=False,
            operations=_OWNED_METHODS,
            imported_kinds=imported_kinds,
        )
        if not calls or _is_operational_path(context):
            return []
        source_lines = context.source_lines
        unique = {(call.lineno, call.col_offset): call for call in calls}
        lent_queries = (
            _lent_queries(context.tree, context, imported_kinds) if context.tree is not None else frozenset[ast.arg]()
        )
        test_support = is_test_path(path) or is_test_support_path(path)
        return [
            Diagnostic(
                path=path,
                line=call.lineno,
                col=call.col_offset + 1,
                code=self.code,
                severity=Severity.ERROR,
                message=(
                    "Psycopg execution is outside a constructor-injected persistence owner; route it through the "
                    "owning store, repository, or transaction API"
                ),
            )
            for call in sorted(unique.values(), key=lambda item: (item.lineno, item.col_offset))
            if not _node_is_suppressed(source_lines, call, self.code)
            and not _runs_a_parameter(call, lent_queries, context)
            and not (test_support and empties_tables_or_reads_server(call, context))
        ]


def psycopg_execution_calls(
    context: PythonFileContext, *, include_injected: bool, include_probes: bool
) -> list[ast.Call]:
    return _psycopg_operation_calls(
        context,
        include_injected=include_injected,
        include_probes=include_probes,
        operations=_EXECUTE_METHODS,
        imported_kinds={},
    )


def execution_query(call: ast.Call, context: PythonFileContext) -> ast.expr | None:
    if (handed := helper_query(call, context)) is not None:
        return handed
    return call.args[0] if call.args else next((item.value for item in call.keywords if item.arg == "query"), None)


def helper_query(call: ast.Call, context: PythonFileContext) -> ast.expr | None:
    called = terminal_name(call.func)
    if (
        called is None
        or called in _QUERY_RENDERERS
        or called.lstrip("_")[:1].isupper()
        or (called in _OWNED_METHODS and not _names_a_module_function(call.func, context))
    ):
        return None
    return next((argument for argument in _call_arguments(call) if _is_template(argument, context)), None)


def _names_a_module_function(function: ast.expr, context: PythonFileContext) -> bool:
    match function:
        case ast.Name():
            return True
        case ast.Attribute(value=ast.Name(id=module)):
            return module in context.module_imports.bindings
        case _:
            return False


def _call_arguments(call: ast.Call) -> tuple[ast.expr, ...]:
    return (*call.args, *(keyword.value for keyword in call.keywords))


def _is_template(argument: ast.expr, context: PythonFileContext) -> bool:
    match argument:
        case ast.TemplateStr() | ast.BinOp():
            return is_statement_template(argument)
        case ast.Name(id=name):
            provenance = context.static_resource_provenance
            return _is_template_parameter(provenance.binding(name, argument), context) or any(
                is_statement_template(value) for value in provenance.assigned_values(name, argument)
            )
        case _:
            return False


def _is_template_parameter(binding: ast.AST | None, context: PythonFileContext) -> bool:
    return (
        isinstance(binding, ast.arg)
        and binding.annotation is not None
        and context.annotation_imports.resolves(binding.annotation, sources=_TEMPLATE_MODULES, symbol="Template")
    )


def _runs_a_parameter(call: ast.Call, parameters: frozenset[ast.arg], context: PythonFileContext) -> bool:
    query = execution_query(call, context)
    return isinstance(query, ast.Name) and context.static_resource_provenance.binding(query.id, query) in parameters


def _lent_queries(
    tree: ast.Module, context: PythonFileContext, imported_kinds: Mapping[str, str]
) -> frozenset[ast.arg]:
    types = _type_index(tree, context.module_imports, frozenset(), imported_kinds)
    return frozenset(
        argument
        for function in tree.body
        if isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef)
        and any(_database_annotation(argument.annotation, types) for argument in _arguments(function))
        and not any(
            (isinstance(node, ast.Name) and node.id in types.globals)
            or (isinstance(node, ast.Call) and _database_creator(node, types))
            for node in walk_ast(function)
        )
        for argument in _required_arguments(function)
        if _is_template_parameter(argument, context)
    )


def _required_arguments(function: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[ast.arg]:
    arguments = function.args
    positional = (*arguments.posonlyargs, *arguments.args)
    yield from positional[: len(positional) - len(arguments.defaults)]
    yield from (
        argument
        for argument, default in zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True)
        if default is None
    )


def psycopg_cursor_calls(context: PythonFileContext) -> list[ast.Call]:
    return _psycopg_operation_calls(
        context, include_injected=True, include_probes=True, operations=frozenset({"cursor"}), imported_kinds={}
    )


def _psycopg_operation_calls(
    context: PythonFileContext,
    *,
    include_injected: bool,
    include_probes: bool,
    operations: frozenset[str],
    imported_kinds: Mapping[str, str],
) -> list[ast.Call]:
    tree = context.tree
    if tree is None:
        return []
    imports = context.module_imports
    if not imported_kinds and _PSYCOPG_MODULES.isdisjoint(target.module for target in imports.bindings.values()):
        return []
    handed_queries = _calls_handed_a_query(context, operations)
    if not handed_queries and not _calls_method(context, operations):
        return []

    types = _type_index(tree, imports, _mutated_modules(context), imported_kinds)
    annotations = {node: _class_annotation_types(node, types) for node in context.nodes(ast.ClassDef)}
    ownership = {node: _class_ownership(node, types, annotations[node]) for node in context.nodes(ast.ClassDef)}
    calls: list[ast.Call] = []
    for scope in _function_scopes(tree):
        owned = ownership[scope.owner] if scope.owner is not None else _ClassOwnership(frozenset(), frozenset())
        calls.extend(
            _FunctionAnalyzer(
                types,
                owned,
                annotation_types=annotations[scope.owner] if scope.owner is not None else types,
                include_injected=include_injected,
                include_probes=include_probes,
                track_cursor_parameters=include_injected or scope.owner is None,
                constructor=scope.owner is not None and scope.function.name == "__init__",
                operations=operations,
                handed_queries=handed_queries,
            ).analyze(scope.function)
        )
    return calls


def _calls_handed_a_query(context: PythonFileContext, operations: frozenset[str]) -> frozenset[ast.Call]:
    if "execute" not in operations:
        return frozenset()
    return frozenset(call for call in context.nodes(ast.Call) if helper_query(call, context) is not None)


def _calls_method(context: PythonFileContext, names: frozenset[str]) -> bool:
    return any(isinstance(call.func, ast.Attribute) and call.func.attr in names for call in context.nodes(ast.Call))


def _may_execute(context: PythonFileContext) -> bool:
    return context.tree is not None and (
        _calls_method(context, _OWNED_METHODS)
        or bool(context.nodes(ast.TemplateStr))
        or any(target.module in {"string", *_TEMPLATE_MODULES} for target in context.module_imports.bindings.values())
    )


def _mutated_modules(context: PythonFileContext) -> frozenset[str] | None:
    if (project := context.session.project) is None:
        return frozenset()
    unit = project.unit(context.path)
    if unit is None or unit.source != context.source:
        return frozenset()
    return project.import_namespace_mutations.for_unit(unit)


def _imported_alias_kinds(context: PythonFileContext) -> dict[str, str]:
    if (project := context.session.project) is None:
        return {}
    kinds: dict[str, str] = {}
    for name, target in context.module_imports.bindings.items():
        if (
            target.symbol is None
            or (owner := project.source_unit(target.module)) is None
            or not project.unit_may_contain_all(owner, ("psycopg", target.symbol))
        ):
            continue
        if (
            owner.tree is not None
            and _assigns_name(owner.tree, target.symbol)
            and (kind := _declared_alias_kinds(owner.tree).get(target.symbol)) is not None
        ):
            kinds[name] = kind
    if not kinds or (mutated := _mutated_modules(context)) is None or not _PSYCOPG_MODULES.isdisjoint(mutated):
        return {}
    replaced = {node.attr for node in context.nodes(ast.Attribute) if isinstance(node.ctx, ast.Store | ast.Del)}
    return {name: kind for name, kind in kinds.items() if context.module_imports.bindings[name].symbol not in replaced}


def _assigns_name(tree: ast.Module, name: str) -> bool:
    return any(
        name in _target_names(target)
        for statement in _module_alias_statements(tree)
        for target in _assignment_targets(statement)
    )


def _assignment_targets(statement: ast.stmt) -> Sequence[ast.expr]:
    match statement:
        case ast.Assign(targets=targets):
            return targets
        case ast.AnnAssign(target=target) | ast.TypeAlias(name=target):
            return [target]
        case _:
            return []


def _declared_alias_kinds(tree: ast.Module) -> dict[str, str]:
    if (cached := _DECLARED_ALIAS_KINDS.get(tree)) is not None:
        return cached
    types = _type_index(tree, ImportIndex.from_tree(tree, module_scope_only=True), frozenset(), {})
    kinds = {name: kind for name in types.aliases if (kind := _annotation_kind(ast.Name(name), types)) is not None}
    _DECLARED_ALIAS_KINDS[tree] = kinds
    return kinds


def _type_index(
    tree: ast.Module,
    imports: ImportIndex,
    mutated_modules: frozenset[str] | None,
    imported_kinds: Mapping[str, str],
) -> _TypeIndex:
    counts = _module_binding_counts(tree)
    for name in _global_writes(tree):
        counts[name] = counts.get(name, 0) + 1
    preliminary = _TypeIndex(
        imports,
        (aliases := _module_type_aliases(tree, counts)),
        frozenset(name for name, count in counts.items() if count > 1)
        | _namespace_mutated_roots(tree, aliases, imports)
        | frozenset(
            name
            for name, target in imports.bindings.items()
            if name not in imported_kinds and (mutated_modules is None or target.module in mutated_modules)
        ),
        frozenset(),
        imported_kinds,
    )
    return replace(preliminary, globals=_module_database_globals(tree, counts, preliminary))


def _module_database_globals(tree: ast.Module, counts: Mapping[str, int], types: _TypeIndex) -> frozenset[str]:
    globals_ = {
        target.id
        for statement in tree.body
        if isinstance(statement, ast.Assign) and _database_creator(statement.value, types)
        for target in statement.targets
        if isinstance(target, ast.Name) and counts.get(target.id) == 1
    }
    globals_.update(
        statement.target.id
        for statement in tree.body
        if isinstance(statement, ast.AnnAssign)
        and isinstance(statement.target, ast.Name)
        and statement.value is not None
        and _database_creator(statement.value, types)
        and counts.get(statement.target.id) == 1
    )
    return frozenset(globals_)


def _class_annotation_types(cls: ast.ClassDef, types: _TypeIndex) -> _TypeIndex:
    bindings = _module_binding_counts(ast.Module(body=cls.body, type_ignores=[]))
    return replace(types, ambiguous=types.ambiguous | frozenset(bindings))


def _namespace_mutated_roots(tree: ast.Module, aliases: Mapping[str, ast.expr], imports: ImportIndex) -> frozenset[str]:
    roots: set[str] = set()
    pending_nodes: list[ast.AST] = [tree]
    while pending_nodes:
        node = pending_nodes.pop()
        if root := _namespace_mutation_root(node):
            roots.add(root)
        pending_nodes.extend(child_nodes(node))
    pending = list(roots)
    while pending:
        root = pending.pop()
        origin = _root_name(aliases.get(root))
        if origin and origin not in roots:
            roots.add(origin)
            pending.append(origin)
    return frozenset(roots) | _related_import_roots(roots, imports)


def _related_import_roots(roots: Collection[str], imports: ImportIndex) -> frozenset[str]:
    modules = {target.module for root in roots if (target := imports.bindings.get(root)) is not None}
    return frozenset(name for name, target in imports.bindings.items() if target.module in modules)


def _namespace_mutation_root(node: ast.AST) -> str:
    match node:
        case ast.Attribute(ctx=ast.Store() | ast.Del()):
            return _root_name(node)
        case ast.Call(func=ast.Name(id="setattr" | "delattr"), args=args) if len(args) >= _REFLECTIVE_WRITE_ARG_COUNT:
            return _root_name(args[0])
        case _:
            return ""


def _database_annotation(node: ast.expr | None, types: _TypeIndex, seen: frozenset[str] = frozenset()) -> bool:
    return _annotation_kind(node, types, seen) is not None


def _compatible_union_kind(elements: Iterable[ast.expr], types: _TypeIndex, seen: frozenset[str]) -> str | None:
    kinds = {
        kind
        for element in elements
        if not _is_none_annotation(element)
        if (kind := _annotation_kind(element, types, seen)) is not None
    }
    required = [element for element in elements if not _is_none_annotation(element)]
    if len(kinds) != 1 or any(_annotation_kind(element, types, seen) is None for element in required):
        return None
    return next(iter(kinds))


def _is_none_annotation(node: ast.expr) -> bool:
    return (isinstance(node, ast.Constant) and node.value is None) or (isinstance(node, ast.Name) and node.id == "None")


def _annotation_kind(
    node: ast.expr | None,
    types: _TypeIndex,
    seen: frozenset[str] = frozenset(),
) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return _string_annotation_kind(node.value, types, seen)
    if _root_name(node) in types.ambiguous:
        return None
    if isinstance(node, ast.Name) and node.id in types.aliases and node.id not in seen:
        return _annotation_kind(types.aliases[node.id], types, seen | {node.id})
    if node is not None and (kind := _native_annotation_kind(node, types)) is not None:
        return kind
    match node:
        case ast.Subscript(value=value, slice=content):
            return _subscript_annotation_kind(value, content, types, seen)
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            return _compatible_union_kind([left, right], types, seen)
        case ast.Name(id=name):
            return types.imported_kinds.get(name)
        case _:
            return None


def _native_annotation_kind(node: ast.expr, types: _TypeIndex) -> _NativeKind | None:
    if any(types.imports.resolves(node, sources=_POOL_MODULES, symbol=name) for name in _POOL_TYPES):
        return "pool"
    if any(types.imports.resolves(node, sources=_CONNECTION_MODULES, symbol=name) for name in _CONNECTION_TYPES):
        return "connection"
    if any(types.imports.resolves(node, sources=_CONNECTION_MODULES, symbol=name) for name in _CURSOR_TYPES):
        return "cursor"
    return None


def _class_ownership(cls: ast.ClassDef, types: _TypeIndex, annotation_types: _TypeIndex) -> _ClassOwnership:
    constructors = [
        node
        for node in cls.body
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == "__init__"
    ]
    injected: set[str] = set()
    external: set[str] = set()
    if len(constructors) == 1:
        _constructor_ownership(constructors[0], types, annotation_types, injected, external)
    methods = [
        method
        for method in cls.body
        if isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef) and method.name != "__init__"
    ]
    if any(_has_dynamic_reflective_self_write(method) for method in methods):
        return _ClassOwnership(frozenset(), frozenset())
    mutated = {attribute for method in methods for attribute in _self_attribute_writes(method)}
    return _ClassOwnership(frozenset(injected - mutated), frozenset(external - mutated))


def _constructor_ownership(
    constructor: ast.FunctionDef | ast.AsyncFunctionDef,
    types: _TypeIndex,
    annotation_types: _TypeIndex,
    injected: set[str],
    external: set[str],
) -> None:
    parameters = {
        argument.arg
        for argument in _arguments(constructor)
        if _database_annotation(argument.annotation, annotation_types)
    }
    origins = dict.fromkeys(parameters, _Origin.INJECTED)
    for statement in constructor.body:
        _apply_constructor_statement(statement, types, origins, injected, external)


def _apply_constructor_statement(
    statement: ast.stmt,
    types: _TypeIndex,
    origins: dict[str, _Origin],
    injected: set[str],
    external: set[str],
) -> None:
    _assign_constructor_attribute(statement, types, origins, injected, external)
    if not isinstance(statement, ast.Assign):
        if not isinstance(statement, ast.AnnAssign) or statement.value is None:
            return
        value = statement.value
        targets = [statement.target]
    else:
        value = statement.value
        targets = statement.targets
    origin = origins.get(value.id) if isinstance(value, ast.Name) else None
    origin = _Origin.EXTERNAL if origin is None and _database_creator(value, types) else origin
    for target in targets:
        for name in _target_names(target):
            if origin is None:
                origins.pop(name, None)
            else:
                origins[name] = origin


def _assign_constructor_attribute(
    statement: ast.stmt,
    types: _TypeIndex,
    origins: Mapping[str, _Origin],
    injected: set[str],
    external: set[str],
) -> None:
    assignment = _self_attribute_assignment(statement)
    if assignment is not None:
        attribute, value = assignment
        injected.discard(attribute)
        external.discard(attribute)
        origin = origins.get(value.id) if isinstance(value, ast.Name) else None
        origin = _Origin.EXTERNAL if origin is None and _database_creator(value, types) else origin
        if origin is _Origin.INJECTED:
            injected.add(attribute)
        elif origin is _Origin.EXTERNAL:
            external.add(attribute)


def _self_attribute_assignment(statement: ast.stmt) -> tuple[str, ast.expr] | None:
    match statement:
        case ast.Assign(targets=[ast.Attribute(value=ast.Name(id="self"), attr=attribute)], value=value):
            return attribute, value
        case ast.AnnAssign(
            target=ast.Attribute(value=ast.Name(id="self"), attr=attribute),
            value=value,
        ) if value is not None:
            return attribute, value
        case _:
            return None


def _self_attribute_writes(function: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    attributes: set[str] = set()
    for node in _scope_nodes(function):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "self"
            and isinstance(node.ctx, ast.Store | ast.Del)
        ):
            attributes.add(node.attr)
        if (attribute := _reflective_self_write(node)) is not None:
            attributes.add(attribute)
    return attributes


def _reflective_self_write(node: ast.AST) -> str | None:
    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
        return None
    if node.func.id not in {"delattr", "setattr"} or len(node.args) < _REFLECTIVE_WRITE_ARG_COUNT:
        return None
    owner, attribute = node.args[:_REFLECTIVE_WRITE_ARG_COUNT]
    if not isinstance(owner, ast.Name) or owner.id != "self":
        return None
    return attribute.value if isinstance(attribute, ast.Constant) and isinstance(attribute.value, str) else None


def _has_dynamic_reflective_self_write(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    for node in _scope_nodes(function):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
            continue
        if node.func.id not in {"delattr", "setattr"} or len(node.args) < _REFLECTIVE_WRITE_ARG_COUNT:
            continue
        owner, attribute = node.args[:_REFLECTIVE_WRITE_ARG_COUNT]
        if (
            isinstance(owner, ast.Name)
            and owner.id == "self"
            and not (isinstance(attribute, ast.Constant) and isinstance(attribute.value, str))
        ):
            return True
    return False


def _function_scopes(tree: ast.Module) -> list[_FunctionScope]:
    scopes: list[_FunctionScope] = []
    pending: list[tuple[ast.AST, ast.ClassDef | None]] = [(tree, None)]
    while pending:
        node, owner = pending.pop()
        match node:
            case ast.Lambda():
                continue
            case ast.ClassDef():
                owner = node
                children = tuple(node.body)
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                scopes.append(_FunctionScope(node, owner))
                owner = None
                children = tuple(node.body)
            case _:
                children = tuple(child_nodes(node))
        pending.extend((child, owner) for child in reversed(children))
    return scopes


@final
class _FunctionAnalyzer:
    def __init__(
        self,
        types: _TypeIndex,
        ownership: _ClassOwnership,
        *,
        annotation_types: _TypeIndex,
        include_injected: bool,
        include_probes: bool,
        track_cursor_parameters: bool,
        constructor: bool,
        operations: frozenset[str],
        handed_queries: frozenset[ast.Call],
    ) -> None:
        self._types = types
        self._annotation_types = annotation_types
        self._ownership = ownership
        self._allowed_origins = frozenset(_Origin) if include_injected else frozenset({_Origin.EXTERNAL})
        self._include_probes = include_probes
        self._track_cursor_parameters = track_cursor_parameters
        self._constructor = constructor
        self._operations = operations
        self._handed_queries = handed_queries
        self._findings: list[ast.Call] = []
        self._shadowed: set[str] = set()

    def analyze(self, function: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.Call]:
        state = {
            argument.arg: _Origin.EXTERNAL
            for argument in _arguments(function)
            if (kind := _annotation_kind(argument.annotation, self._annotation_types)) is not None
            and (kind != "cursor" or self._track_cursor_parameters)
        }
        self._shadowed = {argument.arg for argument in _arguments(function)}
        if self._constructor:
            state = dict.fromkeys(state, _Origin.INJECTED)
        self._block(function.body, state)
        return self._findings

    def _block(self, statements: Iterable[ast.stmt], state: Mapping[str, _Origin]) -> dict[str, _Origin] | None:
        current = dict(state)
        for statement in statements:
            next_state = self._statement(statement, current)
            if next_state is None:
                return None
            current = next_state
        return current

    def _statement(self, statement: ast.stmt, state: Mapping[str, _Origin]) -> dict[str, _Origin] | None:
        current = dict(state)
        match statement:
            case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
                self._shadowed.add(name)
                current.pop(name, None)
                return current
            case ast.Import(names=aliases):
                for alias in aliases:
                    name = alias.asname or alias.name.split(".", maxsplit=1)[0]
                    self._shadowed.add(name)
                    current.pop(name, None)
                return current
            case ast.ImportFrom(names=aliases):
                for alias in aliases:
                    name = alias.asname or alias.name
                    self._shadowed.add(name)
                    current.pop(name, None)
                return current
            case ast.Assign(targets=targets, value=value):
                self._inspect(value, current)
                origin = self._expression_origin(value, current)
                for target in targets:
                    self._bind(target, origin, current)
                    self._shadowed.update(_target_names(target))
                return current
            case ast.AnnAssign(target=target, value=value):
                if value is None:
                    return current
                self._inspect(value, current)
                origin = self._expression_origin(value, current)
                self._bind(target, origin, current)
                self._shadowed.update(_target_names(target))
                return current
            case ast.AugAssign(target=target, value=value):
                self._inspect(value, current)
                self._bind(target, None, current)
                self._shadowed.update(_target_names(target))
                return current
            case ast.Delete(targets=targets):
                for target in targets:
                    self._bind(target, None, current)
                    self._shadowed.update(_target_names(target))
                return current
            case ast.With(items=items, body=body) | ast.AsyncWith(items=items, body=body):
                return self._with_statement(items, body, current)
            case _:
                return self._control_statement(statement, current)

    def _with_statement(
        self, items: Sequence[ast.withitem], body: Sequence[ast.stmt], current: dict[str, _Origin]
    ) -> dict[str, _Origin] | None:
        for item in items:
            self._inspect(item.context_expr, current)
            if item.optional_vars is not None:
                lent = (
                    self._context_origin(item.context_expr, current)
                    if isinstance(item.optional_vars, ast.Name)
                    else None
                )
                self._bind(item.optional_vars, lent, current)
                self._shadowed.update(_target_names(item.optional_vars))
        return self._block(body, current)

    def _control_statement(self, statement: ast.stmt, current: dict[str, _Origin]) -> dict[str, _Origin] | None:
        match statement:
            case ast.If(test=test, body=body, orelse=orelse):
                self._inspect(test, current)
                return _join_exits(self._block(body, current), self._block(orelse, current))
            case (
                ast.For(target=target, iter=iterator, body=body, orelse=orelse)
                | ast.AsyncFor(target=target, iter=iterator, body=body, orelse=orelse)
            ):
                self._inspect(iterator, current)
                body_state = dict(current)
                self._bind(target, None, body_state)
                self._shadowed.update(_target_names(target))
                body_exit = self._block(body, body_state)
                joined = _join_exits(current, body_exit)
                return current if joined is None else _join_exits(current, self._block(orelse, joined))
            case ast.While(test=test, body=body, orelse=orelse):
                self._inspect(test, current)
                joined = _join_exits(current, self._block(body, current))
                return current if joined is None else _join_exits(current, self._block(orelse, joined))
            case _:
                return self._complex_control_statement(statement, current)

    def _complex_control_statement(self, statement: ast.stmt, current: dict[str, _Origin]) -> dict[str, _Origin] | None:
        match statement:
            case (
                ast.Try(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
                | ast.TryStar(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
            ):
                return self._try_statement(body, handlers, orelse, finalbody, current)
            case ast.Match(subject=subject, cases=cases):
                self._inspect(subject, current)
                exits: list[dict[str, _Origin] | None] = [current]
                for case in cases:
                    case_state = dict(current)
                    pattern_names = _pattern_names(case.pattern)
                    for name in pattern_names:
                        case_state.pop(name, None)
                    self._shadowed.update(pattern_names)
                    if case.guard is not None:
                        self._inspect(case.guard, case_state)
                    exits.append(self._block(case.body, case_state))
                merged: dict[str, _Origin] | None = exits[0]
                for exit_state in exits[1:]:
                    merged = _join_exits(merged, exit_state)
                return merged
            case ast.Return() | ast.Raise():
                self._inspect(statement, current)
                return None
            case ast.Break() | ast.Continue():
                return None
            case _:
                self._inspect(statement, current)
                return current

    def _try_statement(
        self,
        body: Sequence[ast.stmt],
        handlers: Sequence[ast.ExceptHandler],
        orelse: Sequence[ast.stmt],
        finalbody: Sequence[ast.stmt],
        current: dict[str, _Origin],
    ) -> dict[str, _Origin] | None:
        body_exit = self._block(body, current)
        normal = None if body_exit is None else self._block(orelse, body_exit)
        exits: list[dict[str, _Origin] | None] = [normal]
        for handler in handlers:
            handler_state = dict(current)
            if handler.name is not None:
                handler_state.pop(handler.name, None)
                self._shadowed.add(handler.name)
            exits.append(self._block(handler.body, handler_state))
        merged = exits[0]
        for exit_state in exits[1:]:
            merged = _join_exits(merged, exit_state)
        final_exit = self._block(finalbody, merged or current)
        return None if merged is None else final_exit

    def _inspect(self, node: ast.AST, state: dict[str, _Origin]) -> None:
        analyzer = self

        class Visitor(ast.NodeVisitor):
            @override
            def visit_Call(self, node: ast.Call) -> None:
                if analyzer._operates_on_database(node, state) or analyzer._hands_database_to_helper(node, state):
                    analyzer._findings.append(node)
                self.generic_visit(node)

            @override
            def visit_ListComp(self, node: ast.ListComp) -> None:
                self._comprehension(node.generators, [node.elt])

            @override
            def visit_SetComp(self, node: ast.SetComp) -> None:
                self._comprehension(node.generators, [node.elt])

            @override
            def visit_GeneratorExp(self, node: ast.GeneratorExp) -> None:
                self._comprehension(node.generators, [node.elt])

            @override
            def visit_DictComp(self, node: ast.DictComp) -> None:
                self._comprehension(node.generators, comprehension_results(node))

            def _comprehension(self, generators: Sequence[ast.comprehension], results: Sequence[ast.expr]) -> None:
                saved_shadowed = set(analyzer._shadowed)
                saved_state = dict(state)
                for generator in generators:
                    self.visit(generator.iter)
                    names = _target_names(generator.target)
                    analyzer._shadowed.update(names)
                    for name in names:
                        state.pop(name, None)
                    for condition in generator.ifs:
                        self.visit(condition)
                for result in results:
                    self.visit(result)
                analyzer._shadowed = saved_shadowed
                state.clear()
                state.update(saved_state)

            @override
            def visit_NamedExpr(self, node: ast.NamedExpr) -> None:
                self.visit(node.value)
                origin = analyzer._expression_origin(node.value, state)
                analyzer._bind(node.target, origin, state)
                names = _target_names(node.target)
                analyzer._shadowed.update(names)

            @override
            def visit_Lambda(self, node: ast.Lambda) -> None:
                return

            @override
            def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
                return

            @override
            def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
                return

            @override
            def visit_ClassDef(self, node: ast.ClassDef) -> None:
                return

        Visitor().visit(node)

    def _operates_on_database(self, call: ast.Call, state: Mapping[str, _Origin]) -> bool:
        return (
            isinstance(call.func, ast.Attribute)
            and call.func.attr in self._operations
            and self._expression_origin(call.func.value, state) in self._allowed_origins
            and (self._include_probes or not _is_connection_probe(call))
        )

    def _hands_database_to_helper(self, call: ast.Call, state: Mapping[str, _Origin]) -> bool:
        return call in self._handed_queries and any(
            self._expression_origin(argument, state) in self._allowed_origins for argument in _call_arguments(call)
        )

    def _expression_origin(self, node: ast.expr | None, state: Mapping[str, _Origin]) -> _Origin | None:
        match node:
            case ast.NamedExpr():
                return self._expression_origin(node.value, state)
            case ast.Await(value=value):
                return self._expression_origin(value, state)
            case ast.Name():
                return state.get(node.id) or (
                    _Origin.EXTERNAL if node.id in self._types.globals and node.id not in self._shadowed else None
                )
            case ast.Attribute(value=ast.Name(id="self"), attr=attribute):
                if attribute in self._ownership.injected:
                    return _Origin.INJECTED
                return _Origin.EXTERNAL if attribute in self._ownership.external else None
            case ast.Attribute(value=cursor, attr="connection"):
                return self._expression_origin(cursor, state)
            case ast.Call() if _database_creator(node, self._types, self._shadowed):
                return _Origin.EXTERNAL
            case ast.Call() if isinstance(node.func, ast.Attribute) and node.func.attr in {"connection", "cursor"}:
                return self._expression_origin(node.func.value, state)
            case _:
                pass
        return None

    def _context_origin(self, node: ast.expr, state: Mapping[str, _Origin]) -> _Origin | None:
        if isinstance(node, ast.Await):
            return self._context_origin(node.value, state)
        if _database_creator(node, self._types, self._shadowed):
            return _Origin.EXTERNAL
        if not isinstance(node, ast.Call):
            return None
        called = terminal_name(node.func)
        if (
            isinstance(node.func, ast.Attribute)
            and called in {"connection", "cursor"}
            and (owner := self._expression_origin(node.func.value, state)) is not None
        ):
            return owner
        if called is None or called.lstrip("_")[:1].isupper() or not node.args:
            return None
        lending_pool = self._expression_origin(node.args[0], state)
        return lending_pool if lending_pool is _Origin.INJECTED else None

    @staticmethod
    def _bind(target: ast.expr, origin: _Origin | None, state: dict[str, _Origin]) -> None:
        for child in walk_ast(target):
            if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store | ast.Del):
                if origin is None:
                    state.pop(child.id, None)
                else:
                    state[child.id] = origin


def _database_creator(node: ast.expr | None, types: _TypeIndex, shadowed: Collection[str] | None = None) -> bool:
    if not isinstance(node, ast.Call):
        return False
    if _root_name(node.func) in types.ambiguous or (shadowed and _root_name(node.func) in shadowed):
        return False
    if _annotation_kind(node.func, types) is not None:
        return True
    if types.imports.resolves(node.func, sources=_CONNECTION_MODULES, symbol="connect"):
        return True
    return (
        isinstance(node.func, ast.Attribute)
        and node.func.attr == "connect"
        and _annotation_kind(node.func.value, types) == "connection"
    )


def _arguments(function: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.arg]:
    args = function.args
    return [
        *args.posonlyargs,
        *args.args,
        *args.kwonlyargs,
        *(item for item in (args.vararg, args.kwarg) if item is not None),
    ]


def _module_binding_counts(tree: ast.Module) -> dict[str, int]:
    counts: dict[str, int] = {}
    pending: list[ast.AST] = [tree]
    while pending:
        node = pending.pop()
        match node:
            case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
                counts[name] = counts.get(name, 0) + 1
                continue
            case ast.Import(names=aliases):
                names = [alias.asname or alias.name.split(".", maxsplit=1)[0] for alias in aliases]
                for name in names:
                    counts[name] = counts.get(name, 0) + 1
                continue
            case ast.ImportFrom(names=aliases):
                for alias in aliases:
                    name = alias.asname or alias.name
                    counts[name] = counts.get(name, 0) + 1
                continue
            case ast.Name(id=name, ctx=ast.Store() | ast.Del()):
                counts[name] = counts.get(name, 0) + 1
            case _:
                pass
        pending.extend(child_nodes(node))
    return counts


def _global_writes(tree: ast.Module) -> set[str]:
    written: set[str] = set()
    for scope in _function_scopes(tree):
        written.update(_scope_global_writes(scope.function))
    return written


def _scope_global_writes(function: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    nodes = _scope_nodes(function)
    declared = {name for node in nodes if isinstance(node, ast.Global) for name in node.names}
    if not declared:
        return set()
    return {name for node in nodes for name in _binding_names(node) if name in declared}


def _binding_names(node: ast.AST) -> set[str]:
    match node:
        case ast.Name(id=name, ctx=ast.Store() | ast.Del()):
            return {name}
        case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
            return {name}
        case ast.Import(names=aliases):
            return {alias.asname or alias.name.split(".", maxsplit=1)[0] for alias in aliases}
        case ast.ImportFrom(names=aliases):
            return {alias.asname or alias.name for alias in aliases}
        case ast.ExceptHandler(name=str() as name) | ast.MatchAs(name=str() as name):
            return {name}
        case _:
            return set()


def _target_names(target: ast.expr) -> set[str]:
    return {
        node.id for node in walk_ast(target) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store | ast.Del)
    }


def _scope_nodes(scope: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.AST]:
    nodes: list[ast.AST] = []
    pending: list[ast.AST] = list(reversed(scope.body))
    while pending:
        node = pending.pop()
        nodes.append(node)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Lambda):
            continue
        pending.extend(reversed(list(child_nodes(node))))
    return nodes


def _pattern_names(pattern: ast.pattern) -> set[str]:
    return {node.name for node in walk_ast(pattern) if isinstance(node, ast.MatchAs) and node.name is not None}


def _join_exits(left: dict[str, _Origin] | None, right: dict[str, _Origin] | None) -> dict[str, _Origin] | None:
    if left is None:
        return right
    if right is None:
        return left
    return _join(left, right)


def _join(left: Mapping[str, _Origin], right: Mapping[str, _Origin]) -> dict[str, _Origin]:
    return {name: origin for name, origin in left.items() if right.get(name) is origin}


def _subscript_annotation_kind(
    value: ast.expr, content: ast.expr, types: _TypeIndex, seen: frozenset[str]
) -> str | None:
    direct = _annotation_kind(value, types, seen)
    if direct is not None:
        return direct
    if _root_name(value) in types.ambiguous:
        return None
    wrapper = types.imports.resolved_symbol(value, sources=frozenset({"typing", "typing_extensions"}))
    match wrapper:
        case "Annotated":
            first = content.elts[0] if isinstance(content, ast.Tuple) and content.elts else content
            return _annotation_kind(first, types, seen)
        case "Optional":
            return _annotation_kind(content, types, seen)
        case "Union":
            elements = content.elts if isinstance(content, ast.Tuple) else [content]
            return _compatible_union_kind(elements, types, seen)
        case _:
            return None


def _root_name(node: ast.expr | None) -> str:
    current = node
    while isinstance(current, ast.Attribute | ast.Subscript):
        current = current.value
    return current.id if isinstance(current, ast.Name) else ""


def _is_operational_path(context: PythonFileContext) -> bool:
    path = context.path
    if path.is_absolute():
        root = context.session.first_party.project_root(path)
        if root is None or not path.is_relative_to(root):
            return False
        path = path.relative_to(root)
    parts = [part.lower() for part in path.parts if part not in {"", ".", "/"}]
    if parts and parts[0] in _OPERATIONAL_ROOTS:
        return True
    if len(parts) >= _LANGUAGE_ROOT_PATH_DEPTH and parts[0] in {"python", "typescript"}:
        return parts[1] in _OPERATIONAL_ROOTS
    return len(parts) >= _PACKAGE_ROOT_PATH_DEPTH and parts[0] == "packages" and parts[2] in _OPERATIONAL_ROOTS


def _is_connection_probe(call: ast.Call) -> bool:
    if not call.args:
        return False
    query = call.args[0]
    return isinstance(query, ast.Constant) and isinstance(query.value, str) and query.value.strip(" ;") == "SELECT 1"


def _module_type_aliases(tree: ast.Module, counts: Mapping[str, int]) -> dict[str, ast.expr]:
    aliases: dict[str, ast.expr] = {}
    for statement in _module_alias_statements(tree):
        match statement:
            case (
                ast.TypeAlias(name=ast.Name(id=name), value=value)
                | ast.Assign(
                    targets=[ast.Name(id=name)],
                    value=ast.Name() | ast.Attribute() | ast.Subscript() | ast.BinOp(op=ast.BitOr()) as value,
                )
                | ast.AnnAssign(
                    target=ast.Name(id=name),
                    annotation=ast.Name(id="TypeAlias") | ast.Attribute(attr="TypeAlias"),
                    value=ast.expr() as value,
                )
            ) if counts.get(name) == 1:
                aliases[name] = value
            case _:
                continue
    return aliases


def _module_alias_statements(tree: ast.Module) -> Iterator[ast.stmt]:
    for statement in tree.body:
        match statement:
            case ast.If(test=ast.Name(id="TYPE_CHECKING") | ast.Attribute(attr="TYPE_CHECKING"), body=body, orelse=[]):
                yield from body
            case _:
                yield statement


def _string_annotation_kind(value: str, types: _TypeIndex, seen: frozenset[str]) -> str | None:
    try:
        parsed = ast.parse(value, mode="eval")
    except SyntaxError, UnicodeError:
        return None
    return _annotation_kind(parsed.body, types, seen)
