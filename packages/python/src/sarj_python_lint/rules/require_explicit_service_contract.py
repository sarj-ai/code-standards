from __future__ import annotations

import ast
from collections import defaultdict, deque
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, ClassVar, Final, final, override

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
from sarj_python_lint.rules._ast_names import self_field_root
from sarj_python_lint.rules._imports import ABC_SOURCES, TYPING_SOURCES, ImportIndex
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._service_http_callbacks import http_callback_dispatch
from sarj_python_lint.rules.require_port_for_service import (
    annotation_tail,
    class_methods,
    is_data_type,
    self_stored_parameters,
)


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


_EXECUTOR_CALLBACK_INDEX = 1


@dataclass(frozen=True, slots=True)
class _RetainedCollaborators:
    fields: frozenset[str]
    typed_fields: frozenset[str]


@final
class RequireExplicitServiceContract(ProjectRule):
    id = "require-explicit-service-contract"
    code = "SARJ465"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Require an explicit contract for services that invoke collaborators or perform HTTP operations.",
        rationale=(
            "A one-operation service can orchestrate other services without declaring "
            "the contract that callers consume and implementations and fakes satisfy. "
            "A class that owns a PostgreSQL pool makes every consumer and fake depend on PostgreSQL."
        ),
        remediation=(
            "Declare a focused ABC or Protocol covering the service operations and make that contract explicit "
            "on the implementation; reuse an existing contract instead of adding a nominal duplicate. "
            "For a PostgreSQL class, keep its name on the `abc.ABC`, which existing annotations already use, and "
            "move the SQL to a `Psql` implementation built at the composition root."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Module-level service, store, and provider roles qualify when a public operation invokes a directly retained constructor collaborator. A class also takes a service role, whatever its name or a final decorator, when its constructor retains a parameter annotated with a project-indexed first-party service, store, or provider type; a data value that only shares a module with services, classes with a nominal base, and third-party or unindexed annotations, do not establish it. Classes that dispatch retained callbacks through asyncio or issue requests through locally constructed httpx clients also qualify without a role name or directory.",
            "Resolvable inherited ABC and Protocol operations, including private and generic contracts, satisfy this policy; unresolved ancestry is not treated as a missing contract.",
            "Generated code, tests, data values, abstract declarations, descriptors, static/class helpers, and unknown rewriting decorators are excluded.",
            "The bounded analysis follows directly retained constructor parameters and private instance helpers; dynamic field aliases and structurally implemented Protocols declared only by external consumers are not inferred.",
            "An unannotated bare callback factory does not by itself establish a service collaborator. Called collaborator methods and proven native callback dispatch remain in scope.",
            "Executor dispatch requires a directly acquired or uniquely assigned asyncio event loop, or asyncio.to_thread, and an explicit callback argument. Wrapper dispatchers and ambiguous starred arguments are not inferred.",
            "HTTP client construction and request calls require stable native imports and an unescaped local client binding. An awaited typed callback invoked with a locally constructed first-party wrapper also qualifies when its active constructor or entered lifecycle reaches a source-proven native HTTP client factory. This establishes a resource dispatch boundary; the callback's network behavior is not inferred.",
            "First-party wrapper source may be generated, but must belong to the owning distribution or a declared workspace dependency. Unknown third-party wrappers, conditional or decorated lifecycle/helper dispatch, mere construction or cleanup without callback dispatch, mutated or escaped clients, and non-HTTP values abstain.",
            "A class retaining a psycopg connection, cursor or pool (dataclass field or stored constructor parameter) and calling it from a public operation is a PostgreSQL I/O boundary whatever its name, directory or dataclass decorator; it is reported at warning unless an inherited ABC or Protocol covers those operations. Router, middleware and script modules are excluded.",
            "A pool also counts when its type is imported only for type checking, or when it is passed to an awaited call or a context manager instead of being called. A connection or cursor does not, because such a class usually groups statements inside a transaction its caller owns.",
            "Method signatures are checked by the type checker. This explicit-contract policy has no automatic rewrite; preserve required framework boundaries with a reasoned exact-code exception.",
        ),
        examples={
            "single-operation-service-without-contract": RuleExample(
                title="One service operation still needs its contract",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/service.py": "class OrchestratorService:\n"
                    "    def __init__(self, worker: Worker) -> None:\n"
                    "        self.worker = worker\n"
                    "    def run(self) -> None:\n"
                    "        self.worker.run()\n"
                },
                focus_path="app/service.py",
                expected_count=1,
                public=True,
            ),
            "retained-first-party-store-without-contract": RuleExample(
                scenario="first-party-boundary",
                title="Retaining a first-party store makes a final class a service",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/__init__.py": "# package\n",
                    "app/stores/__init__.py": "# package\n",
                    "app/stores/task_store.py": "class TaskStore: ...\n",
                    "app/audio_cache.py": "from typing import final\n"
                    "from app.stores.task_store import TaskStore\n"
                    "@final\n"
                    "class AudioCache:\n"
                    "    def __init__(self, tasks: TaskStore) -> None:\n"
                    "        self._tasks = tasks\n"
                    "    async def preload(self, text: str) -> None:\n"
                    "        await self._tasks.create(text)\n",
                },
                focus_path="app/audio_cache.py",
                expected_count=1,
                public=True,
            ),
            "retained-first-party-store-with-contract": RuleExample(
                scenario="first-party-boundary",
                title="The store-backed service implements its ABC",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/__init__.py": "# package\n",
                    "app/stores/__init__.py": "# package\n",
                    "app/stores/task_store.py": "class TaskStore: ...\n",
                    "app/audio_cache.py": "from abc import ABC, abstractmethod\n"
                    "from typing import final\n"
                    "from app.stores.task_store import TaskStore\n"
                    "class AudioPreloader(ABC):\n"
                    "    @abstractmethod\n"
                    "    async def preload(self, text: str) -> None: ...\n"
                    "@final\n"
                    "class AudioCache(AudioPreloader):\n"
                    "    def __init__(self, tasks: TaskStore) -> None:\n"
                    "        self._tasks = tasks\n"
                    "    async def preload(self, text: str) -> None:\n"
                    "        await self._tasks.create(text)\n",
                },
                focus_path="app/audio_cache.py",
                expected_count=0,
                public=True,
            ),
            "retained-executor-callback-without-contract": RuleExample(
                scenario="executor-dispatch",
                title="Dispatching injected work establishes a service boundary",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/batching.py": "import asyncio\n"
                    "from collections.abc import Callable\n"
                    "class Batcher:\n"
                    "    def __init__(self, operation: Callable[[], None]) -> None:\n"
                    "        self.operation = operation\n"
                    "    async def run(self) -> None:\n"
                    "        await asyncio.get_running_loop().run_in_executor(None, self.operation)\n"
                },
                focus_path="app/batching.py",
                expected_count=1,
                public=True,
            ),
            "retained-executor-callback-with-contract": RuleExample(
                scenario="executor-dispatch",
                title="The dispatcher declares its public operation",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/batching.py": "import asyncio\n"
                    "from collections.abc import Callable\n"
                    "from typing import Protocol\n"
                    "class Operations(Protocol):\n"
                    "    async def run(self) -> None: ...\n"
                    "class Batcher(Operations):\n"
                    "    def __init__(self, operation: Callable[[], None]) -> None:\n"
                    "        self.operation = operation\n"
                    "    async def run(self) -> None:\n"
                    "        await asyncio.get_running_loop().run_in_executor(None, self.operation)\n"
                },
                focus_path="app/batching.py",
                expected_count=0,
                public=True,
            ),
            "postgres-pool-without-contract": RuleExample(
                scenario="postgres-pool",
                title="Consumers depend on the PostgreSQL implementation",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/policies.py": "from typing import TYPE_CHECKING, final\n"
                    "from app.postgres import read_only\n"
                    "if TYPE_CHECKING:\n"
                    "    from psycopg_pool import AsyncConnectionPool\n"
                    "@final\n"
                    "class HostPolicies:\n"
                    "    def __init__(self, pool: AsyncConnectionPool) -> None:\n"
                    "        self._pool = pool\n"
                    "    async def blocks(self, host: str) -> bool:\n"
                    "        async with read_only(self._pool) as connection:\n"
                    '            cursor = await connection.execute("SELECT 1 FROM blocked_host WHERE host = %s", (host,))\n'
                    "            return await cursor.fetchone() is not None\n"
                },
                focus_path="app/policies.py",
                expected_count=1,
                public=True,
            ),
            "postgres-pool-with-contract": RuleExample(
                scenario="postgres-pool",
                title="The ABC keeps the name; the PostgreSQL implementation is separate",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/policies.py": "from abc import ABC, abstractmethod\n"
                    "from typing import TYPE_CHECKING, final, override\n"
                    "from app.postgres import read_only\n"
                    "if TYPE_CHECKING:\n"
                    "    from psycopg_pool import AsyncConnectionPool\n"
                    "class HostPolicies(ABC):\n"
                    "    @abstractmethod\n"
                    "    async def blocks(self, host: str) -> bool: ...\n"
                    "@final\n"
                    "class PsqlHostPolicies(HostPolicies):\n"
                    "    def __init__(self, pool: AsyncConnectionPool) -> None:\n"
                    "        self._pool = pool\n"
                    "    @override\n"
                    "    async def blocks(self, host: str) -> bool:\n"
                    "        async with read_only(self._pool) as connection:\n"
                    '            cursor = await connection.execute("SELECT 1 FROM blocked_host WHERE host = %s", (host,))\n'
                    "            return await cursor.fetchone() is not None\n"
                },
                focus_path="app/policies.py",
                expected_count=0,
                public=True,
            ),
            "explicit-single-operation-contract": RuleExample(
                title="The service declares its operation",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/service.py": "from abc import ABC, abstractmethod\n"
                    "class Runner(ABC):\n"
                    "    @abstractmethod\n"
                    "    def run(self) -> None: ...\n"
                    "class OrchestratorService(Runner):\n"
                    "    def __init__(self, worker: Worker) -> None:\n"
                    "        self.worker = worker\n"
                    "    def run(self) -> None:\n"
                    "        self.worker.run()\n"
                },
                focus_path="app/service.py",
                expected_count=0,
                public=True,
            ),
            "explicit-protocol-contract": RuleExample(
                title="A focused Protocol already supplies the service contract",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/service.py": "from typing import Protocol\n"
                    "class _Runner(Protocol):\n"
                    "    def run(self) -> None: ...\n"
                    "class OrchestratorService(_Runner):\n"
                    "    def __init__(self, worker: Worker) -> None:\n"
                    "        self.worker = worker\n"
                    "    def run(self) -> None:\n"
                    "        self.worker.run()\n"
                },
                focus_path="app/service.py",
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        tree = context.tree
        if tree is None or context.generated or is_test_path(context.path):
            return []
        classes = {node.name: node for node in tree.body if isinstance(node, ast.ClassDef)}
        diagnostics: list[Diagnostic] = []
        for node in classes.values():
            if node.name.startswith("_") or _declares_abstract_operations(node, context.imports):
                continue
            legacy = _legacy_operations(node, context)
            operations = legacy or _psycopg_operations(node, context)
            if not operations:
                continue
            if _contract_status(node, operations, classes, context) is not False:
                continue
            start = min((decorator.lineno for decorator in node.decorator_list), default=node.lineno)
            if any(context.suppressions.is_suppressed(line, self.code) for line in range(start, node.lineno + 1)):
                continue
            diagnostics.append(_diagnostic(node, operations, context, legacy=bool(legacy)))
        return diagnostics


def _diagnostic(
    node: ast.ClassDef, operations: frozenset[str], context: PythonFileContext, *, legacy: bool
) -> Diagnostic:
    listed = ", ".join(sorted(operations))
    contract = _POSTGRES_PREFIX.sub("", node.name)
    return Diagnostic(
        path=context.path,
        line=node.lineno,
        col=node.col_offset + 1,
        code=RequireExplicitServiceContract.code,
        severity=Severity.ERROR if legacy else Severity.WARNING,
        message=(
            f"`{node.name}` invokes a retained collaborator from {listed} without a declared ABC or "
            "Protocol covering its service operations."
            if legacy
            else f"`{node.name}` runs PostgreSQL I/O from {listed} without an interface: declare an "
            "`abc.ABC` with these abstract operations and implement it (`class PsqlXStore(XStore)`). "
            f"Name the ABC `{contract}` and the implementation `Psql{contract}`, so consumers and fakes depend only "
            "on the ABC."
        ),
    )


def _legacy_operations(node: ast.ClassDef, context: PythonFileContext) -> frozenset[str]:
    if (
        is_data_type(node)
        or not is_service_role(node, context)
        or not _known_decorators(node.decorator_list, context.imports)
    ):
        return frozenset()
    return _collaborator_operations(node, context)


def _psycopg_operations(node: ast.ClassDef, context: PythonFileContext) -> frozenset[str]:
    pools = psycopg_handle_fields(node, context.annotation_imports, kinds=_PSYCOPG_POOLS)
    handles = pools | psycopg_handle_fields(node, context.imports)
    if (
        not handles
        or not _NON_SERVICE_DIRECTORIES.isdisjoint(context.path.parts)
        or node.name.endswith(_NON_SERVICE_SUFFIXES)
        or not all(
            _known_decorators([decorator], context.imports) or _dataclass_decorator(decorator, context.imports)
            for decorator in node.decorator_list
        )
    ):
        return frozenset()
    return operations_for_fields(node, handles, context.imports, handed_off=pools, context=context)


def psycopg_handle_fields(
    node: ast.ClassDef, imports: ImportIndex, *, kinds: Mapping[str, frozenset[str]] | None = None
) -> frozenset[str]:
    kinds = _PSYCOPG_HANDLES if kinds is None else kinds
    fields = {
        item.target.id
        for item in node.body
        if isinstance(item, ast.AnnAssign)
        and isinstance(item.target, ast.Name)
        and _psycopg_handle(item.annotation, imports, kinds)
    }
    constructor = next((method for method in class_methods(node) if method.name == "__init__"), None)
    if constructor is not None:
        stored = self_stored_parameters(constructor, imports).fields_by_parameter
        fields.update(
            field
            for parameter in (*constructor.args.posonlyargs, *constructor.args.args, *constructor.args.kwonlyargs)
            if _psycopg_handle(parameter.annotation, imports, kinds)
            for field in stored.get(parameter.arg, ())
        )
    return frozenset(fields)


def _psycopg_handle(annotation: ast.expr | None, imports: ImportIndex, kinds: Mapping[str, frozenset[str]]) -> bool:
    reference = annotation.value if isinstance(annotation, ast.Subscript) else annotation
    if reference is None:
        return False
    module, _, name = (imports.resolved_qualified_name(reference) or "").rpartition(".")
    return name in kinds.get(module, ())


def _dataclass_decorator(decorator: ast.expr, imports: ImportIndex) -> bool:
    target = decorator.func if isinstance(decorator, ast.Call) else decorator
    return imports.resolves(target, sources=frozenset({"dataclasses"}), symbol="dataclass")


BOUNDARY_SUFFIXES = (
    "Service",
    "ServiceImpl",
    "Store",
    "Repository",
    "Provider",
    "Executor",
    "Enqueuer",
    "Runner",
    "Platform",
    "Manager",
    "ManagerImpl",
    "Control",
    "Refresher",
    "Reader",
    "Settlement",
    "Retry",
    "Stop",
    "Catalog",
    "DAO",
)
_NON_SERVICE_SUFFIXES = ("Router", "Middleware", "Builder", "Factory")
_POSTGRES_PREFIX = re.compile(r"^(?:Psql|Postgres)(?=[A-Z])")
_PSYCOPG_POOLS: Final[Mapping[str, frozenset[str]]] = {
    "psycopg_pool": frozenset(
        {"AsyncConnectionPool", "ConnectionPool", "AsyncNullConnectionPool", "NullConnectionPool"}
    ),
}
_PSYCOPG_HANDLES: Final[Mapping[str, frozenset[str]]] = {
    "psycopg": frozenset(
        {"AsyncConnection", "Connection", "AsyncCursor", "Cursor", "AsyncServerCursor", "ServerCursor"}
    ),
    **_PSYCOPG_POOLS,
}
BOUNDARY_DIRECTORIES = frozenset({"services", "stores", "providers", "repositories"})
_NON_SERVICE_DIRECTORIES = frozenset({"routers", "middleware", "scripts"})
_BUILTIN_VALUES = frozenset(
    {
        "str",
        "int",
        "bool",
        "float",
        "complex",
        "bytes",
        "bytearray",
        "object",
        "None",
        "list",
        "dict",
        "set",
        "frozenset",
        "tuple",
        "type",
    }
)
_VALUE_SOURCES = frozenset(
    {
        "typing",
        "typing_extensions",
        "collections.abc",
        "pathlib",
        "uuid",
        "datetime",
        "decimal",
        "fractions",
        "re",
        "logging",
    }
)
_IMPORTED_VALUES = frozenset(
    {
        "Any",
        "List",
        "Dict",
        "Set",
        "FrozenSet",
        "Tuple",
        "Type",
        "Text",
        "Sequence",
        "Mapping",
        "MutableMapping",
        "Iterable",
        "Iterator",
        "Collection",
        "Path",
        "PurePath",
        "UUID",
        "datetime",
        "date",
        "time",
        "timedelta",
        "Decimal",
        "Fraction",
        "Pattern",
        "TextIO",
        "BinaryIO",
        "Literal",
        "Logger",
    }
)


def is_service_role(node: ast.ClassDef, context: PythonFileContext) -> bool:
    parts = frozenset(context.path.parts)
    if not _NON_SERVICE_DIRECTORIES.isdisjoint(parts) or node.name.endswith(_NON_SERVICE_SUFFIXES):
        return False
    for keyword in node.keywords:
        if keyword.arg is None:
            return False
        if keyword.arg != "metaclass":
            continue
        if context.imports.resolves(keyword.value, sources=ABC_SOURCES, symbol="ABCMeta"):
            continue
        if (
            isinstance(keyword.value, ast.Name)
            and keyword.value.id == "type"
            and context.imports.builtin_is_unshadowed("type")
        ):
            continue
        return False
    return (
        not BOUNDARY_DIRECTORIES.isdisjoint(parts)
        or node.name.endswith(BOUNDARY_SUFFIXES)
        or _retains_first_party_boundary(node, context)
        or (
            any(marker in context.source for marker in ("run_in_executor", "to_thread", "httpx", "Callable"))
            and bool(_collaborator_operations(node, context, boundary_only=True))
        )
    )


def _retains_first_party_boundary(node: ast.ClassDef, context: PythonFileContext) -> bool:
    constructor = next((method for method in class_methods(node) if method.name == "__init__"), None)
    project = context.session.project
    if constructor is None or project is None or not all(_neutral_base(base, context.imports) for base in node.bases):
        return False
    stored = self_stored_parameters(constructor, context.imports).fields_by_parameter
    for parameter in (*constructor.args.posonlyargs, *constructor.args.args, *constructor.args.kwonlyargs):
        if parameter.annotation is None or not stored.get(parameter.arg):
            continue
        module, _, name = (context.module_imports.resolved_qualified_name(parameter.annotation) or "").rpartition(".")
        unit = project.source_unit(module)
        if unit is not None and (
            name.endswith(BOUNDARY_SUFFIXES)
            or (not BOUNDARY_DIRECTORIES.isdisjoint(module.split(".")) and not _declares_data_type(unit, name))
        ):
            return True
    return False


def _declares_data_type(unit: SourceUnit, name: str) -> bool:
    if unit.tree is None:
        return False
    imports = ImportIndex.from_tree(unit.tree, module_scope_only=True)
    return any(
        isinstance(item, ast.ClassDef)
        and item.name == name
        and is_data_type(item)
        and not psycopg_handle_fields(item, imports)
        for item in unit.tree.body
    )


def _collaborator_operations(
    node: ast.ClassDef, context: PythonFileContext, *, boundary_only: bool = False
) -> frozenset[str]:
    constructor = next((method for method in class_methods(node) if method.name == "__init__"), None)
    if constructor is not None and not _known_decorators(constructor.decorator_list, context.imports):
        return frozenset()
    retained = (
        _collaborator_fields(constructor, context)
        if constructor is not None
        else _RetainedCollaborators(frozenset(), frozenset())
    )
    return operations_for_fields(
        node,
        retained.fields,
        context.imports,
        typed_fields=retained.typed_fields,
        boundary_only=boundary_only,
        context=context,
    )


def _collaborator_fields(
    constructor: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext
) -> _RetainedCollaborators:
    stored = self_stored_parameters(constructor, context.imports)
    value_names: set[str] = (
        {item.name for item in context.tree.body if isinstance(item, ast.ClassDef) and is_data_type(item)}
        if context.tree is not None
        else set()
    )
    fields: set[str] = set()
    typed_fields: set[str] = set()
    for parameter in (*constructor.args.posonlyargs, *constructor.args.args, *constructor.args.kwonlyargs):
        if _is_value_parameter(parameter.annotation, context.imports, value_names):
            continue
        fields.update(stored.fields_by_parameter.get(parameter.arg, ()))
        if parameter.annotation is not None:
            typed_fields.update(stored.fields_by_parameter.get(parameter.arg, ()))
    return _RetainedCollaborators(frozenset(fields), frozenset(typed_fields))


def _is_value_parameter(annotation: ast.expr | None, imports: ImportIndex, value_names: Collection[str]) -> bool:
    name = annotation_tail(annotation)
    if name in value_names:
        return True
    if name is not None and name in _BUILTIN_VALUES and imports.builtin_is_unshadowed(name):
        return True
    reference = annotation.value if isinstance(annotation, ast.Subscript) else annotation
    return reference is not None and imports.resolved_symbol(reference, sources=_VALUE_SOURCES) in _IMPORTED_VALUES


def operations_for_fields(
    node: ast.ClassDef,
    fields: frozenset[str],
    imports: ImportIndex,
    *,
    typed_fields: frozenset[str] | None = None,
    boundary_only: bool = False,
    handed_off: frozenset[str] = frozenset(),
    context: PythonFileContext | None = None,
) -> frozenset[str]:
    if not fields and (context is None or not any(marker in context.source for marker in ("httpx", "Callable"))):
        return frozenset()
    methods = [method for method in class_methods(node) if _instance_operation(method, imports)]
    callers: dict[str, set[str]] = defaultdict(set)
    reaches_collaborator: set[str] = set()
    for method in methods:
        visitor = _CollaboratorCalls(
            fields,
            imports,
            typed_fields=fields if typed_fields is None else typed_fields,
            boundary_only=boundary_only,
            handed_off=handed_off,
            context=context,
        )
        visitor.visit_statements(method.body)
        if visitor.invalidated:
            continue
        if visitor.found:
            reaches_collaborator.add(method.name)
        for callee in visitor.calledclass_methods:
            callers[callee].add(method.name)
    return _reachable_public_operations(methods, callers, reaches_collaborator)


def _reachable_public_operations(
    methods: Sequence[ast.FunctionDef | ast.AsyncFunctionDef],
    callers: Mapping[str, set[str]],
    reaches_collaborator: set[str],
) -> frozenset[str]:
    pending = deque(reaches_collaborator)
    while pending:
        for caller in callers[pending.popleft()] - reaches_collaborator:
            reaches_collaborator.add(caller)
            pending.append(caller)
    return frozenset(
        method.name for method in methods if not method.name.startswith("_") and method.name in reaches_collaborator
    )


@final
class _CollaboratorCalls(ast.NodeVisitor):
    def __init__(
        self,
        fields: frozenset[str],
        imports: ImportIndex,
        *,
        typed_fields: frozenset[str],
        boundary_only: bool,
        handed_off: frozenset[str],
        context: PythonFileContext | None,
    ) -> None:
        self.fields = fields
        self.typed_fields = typed_fields
        self.imports = imports
        self.boundary_only = boundary_only
        self.handed_off = handed_off
        self.context = context
        self.found = False
        self.invalidated = False
        self.calledclass_methods: set[str] = set()

    def visit_Name(self, node: ast.Name) -> None:
        if node.id == "self" and isinstance(node.ctx, ast.Store | ast.Del):
            self.invalidated = True

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if (
            isinstance(node.ctx, ast.Store | ast.Del)
            and isinstance(node.value, ast.Name)
            and node.value.id == "self"
            and node.attr in self.fields
        ):
            self.invalidated = True
        self.generic_visit(node)

    def visit_statements(self, statements: Sequence[ast.stmt]) -> bool:
        for statement in statements:
            if isinstance(statement, ast.If):
                self.visit(statement.test)
                if isinstance(statement.test, ast.Constant):
                    branch = statement.body if statement.test.value else statement.orelse
                    falls_through = self.visit_statements(branch)
                else:
                    body_falls_through = self.visit_statements(statement.body)
                    else_falls_through = self.visit_statements(statement.orelse)
                    falls_through = body_falls_through or else_falls_through
                if not falls_through:
                    return False
                continue
            self.visit(statement)
            if isinstance(statement, ast.Return | ast.Raise | ast.Break | ast.Continue):
                return False
        return True

    def visit_Call(self, node: ast.Call) -> None:
        callback = _executor_callback(node, self.imports, self.context)
        if (
            (not self.boundary_only and self._calls_retained(node.func))
            or (callback is not None and self_field_root(callback) in self.fields)
            or _http_boundary_call(node, self.context)
        ):
            self.found = True
        if (
            isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "self"
        ):
            self.calledclass_methods.add(node.func.attr)
        self.generic_visit(node)

    def _calls_retained(self, function: ast.expr) -> bool:
        field = self_field_root(function)
        if field not in self.fields:
            return False
        if isinstance(function, ast.Attribute) and isinstance(function.value, ast.Name):
            return field in self.typed_fields
        return True

    def visit_Await(self, node: ast.Await) -> None:
        self.found |= self._hands_off_field(node.value)
        self.generic_visit(node)

    def _hands_off_field(self, node: ast.expr) -> bool:
        return isinstance(node, ast.Call) and any(
            isinstance(argument, ast.Attribute)
            and isinstance(argument.value, ast.Name)
            and argument.value.id == "self"
            and argument.attr in self.handed_off
            for argument in (*node.args, *(keyword.value for keyword in node.keywords))
        )

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        pass

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        pass

    def visit_Lambda(self, node: ast.Lambda) -> None:
        pass

    def visit_If(self, node: ast.If) -> None:
        self.visit_statements([node])

    def visit_While(self, node: ast.While) -> None:
        self.visit(node.test)
        if not isinstance(node.test, ast.Constant) or node.test.value:
            self.visit_statements(node.body)
        self.visit_statements(node.orelse)

    def visit_With(self, node: ast.With | ast.AsyncWith) -> None:
        for item in node.items:
            self.found |= self._hands_off_field(item.context_expr)
            self.visit(item.context_expr)
            if item.optional_vars is not None:
                self.visit(item.optional_vars)
        self.visit_statements(node.body)

    def visit_AsyncWith(self, node: ast.AsyncWith) -> None:
        self.visit_With(node)

    def visit_BoolOp(self, node: ast.BoolOp) -> None:
        for value in node.values:
            self.visit(value)
            if not isinstance(value, ast.Constant):
                continue
            if isinstance(node.op, ast.And) and not value.value:
                break
            if isinstance(node.op, ast.Or) and value.value:
                break

    def visit_IfExp(self, node: ast.IfExp) -> None:
        self.visit(node.test)
        if isinstance(node.test, ast.Constant):
            self.visit(node.body if node.test.value else node.orelse)
            return
        self.visit(node.body)
        self.visit(node.orelse)

    def visit_Try(self, node: ast.Try) -> None:
        body_falls_through = self.visit_statements(node.body)
        for handler in node.handlers:
            self.visit_statements(handler.body)
        if body_falls_through:
            self.visit_statements(node.orelse)
        self.visit_statements(node.finalbody)

    def visit_GeneratorExp(self, node: ast.GeneratorExp) -> None:
        self.visit(node.generators[0].iter)


def _executor_callback(node: ast.Call, imports: ImportIndex, context: PythonFileContext | None) -> ast.expr | None:
    if imports.resolved_qualified_name(node.func) == "asyncio.to_thread":
        return node.args[0] if node.args and not isinstance(node.args[0], ast.Starred) else None
    if not isinstance(node.func, ast.Attribute) or node.func.attr != "run_in_executor":
        return None
    if not _is_asyncio_loop(node.func.value, imports, context):
        return None
    return _run_in_executor_callback(node)


def _is_asyncio_loop(receiver: ast.expr, imports: ImportIndex, context: PythonFileContext | None) -> bool:
    loop: ast.expr | None = receiver
    if isinstance(loop, ast.Name) and context is not None:
        provenance = context.static_resource_provenance
        loop = provenance.constructor(loop, receiver) if provenance.unescaped(loop, receiver) else None
    return (
        isinstance(loop, ast.Call)
        and not loop.args
        and not loop.keywords
        and imports.resolved_qualified_name(loop.func) in {"asyncio.get_running_loop", "asyncio.get_event_loop"}
    )


def _run_in_executor_callback(node: ast.Call) -> ast.expr | None:
    if any(isinstance(argument, ast.Starred) for argument in node.args[: _EXECUTOR_CALLBACK_INDEX + 1]) or any(
        keyword.arg is None for keyword in node.keywords
    ):
        return None
    if len(node.args) > _EXECUTOR_CALLBACK_INDEX:
        return node.args[_EXECUTOR_CALLBACK_INDEX] if all(keyword.arg != "func" for keyword in node.keywords) else None
    if not node.args and all(keyword.arg != "executor" for keyword in node.keywords):
        return None
    return next((keyword.value for keyword in node.keywords if keyword.arg == "func"), None)


_HTTP_OPERATIONS = frozenset({"request", "get", "post", "put", "patch", "delete", "head", "options", "send", "stream"})


def _http_boundary_call(node: ast.Call, context: PythonFileContext | None) -> bool:
    if http_callback_dispatch(node, context):
        return True
    if (
        context is None
        or not isinstance(node.func, ast.Attribute)
        or node.func.attr not in _HTTP_OPERATIONS
        or not isinstance(node.func.value, ast.Name)
        or "httpx" not in context.source
    ):
        return False
    receiver = node.func.value
    provenance = context.static_resource_provenance
    constructor = provenance.constructor(receiver, node)
    return (
        constructor is not None
        and provenance.runtime_import_name(constructor.func) in {"httpx.Client", "httpx.AsyncClient"}
        and provenance.unescaped(receiver, node, allow_context=True)
    )


def _known_decorators(decorators: Sequence[ast.expr], imports: ImportIndex) -> bool:
    return all(
        imports.resolved_symbol(decorator, sources=TYPING_SOURCES) in {"final", "override", "runtime_checkable"}
        or imports.resolves(decorator, sources=ABC_SOURCES, symbol="abstractmethod")
        for decorator in decorators
    )


def _instance_operation(method: ast.FunctionDef | ast.AsyncFunctionDef, imports: ImportIndex) -> bool:
    positional = [*method.args.posonlyargs, *method.args.args]
    return bool(positional) and positional[0].arg == "self" and _known_decorators(method.decorator_list, imports)


def _declares_abstract_operations(node: ast.ClassDef, imports: ImportIndex) -> bool:
    return any(
        imports.resolves(decorator, sources=ABC_SOURCES, symbol="abstractmethod")
        for method in class_methods(node)
        for decorator in method.decorator_list
    )


def _declares_contract(node: ast.ClassDef, imports: ImportIndex) -> bool:
    bases = [base.value if isinstance(base, ast.Subscript) else base for base in node.bases]
    return any(
        imports.resolves(base, sources=ABC_SOURCES, symbol="ABC")
        or imports.resolves(base, sources=TYPING_SOURCES, symbol="Protocol")
        for base in bases
    ) or any(
        keyword.arg == "metaclass" and imports.resolves(keyword.value, sources=ABC_SOURCES, symbol="ABCMeta")
        for keyword in node.keywords
    )


def _neutral_base(base: ast.expr, imports: ImportIndex) -> bool:
    if isinstance(base, ast.Name) and base.id == "object" and imports.builtin_is_unshadowed("object"):
        return True
    return imports.resolves(base, sources=ABC_SOURCES, symbol="ABC") or imports.resolved_symbol(
        base, sources=TYPING_SOURCES
    ) in {"Generic", "Protocol"}


def _contract_status(
    node: ast.ClassDef,
    operations: frozenset[str],
    classes: dict[str, ast.ClassDef],
    context: PythonFileContext,
) -> bool | None:
    surfaces: set[str] = set()
    unknown = False
    project = context.session.project
    unit = project.unit(context.path) if project is not None else None
    for expression in node.bases:
        base = expression.value if isinstance(expression, ast.Subscript) else expression
        if _neutral_base(base, context.imports):
            continue
        resolved = _resolve_base(base, classes, context.imports, project, unit)
        if resolved is None:
            unknown = True
            continue
        declaration, source_unit, source_imports = resolved
        contract = _contract_surface(declaration, source_unit, source_imports, project, set(), classes=classes)
        surfaces.update(contract.operations)
        unknown |= contract.unresolved
    return True if operations <= surfaces else None if unknown else False


def _resolve_base(
    base: ast.expr,
    classes: Mapping[str, ast.ClassDef],
    imports: ImportIndex,
    project: ProjectIndexSet | None,
    unit: SourceUnit | None,
) -> tuple[ast.ClassDef, SourceUnit | None, ImportIndex] | None:
    base = base.value if isinstance(base, ast.Subscript) else base
    if isinstance(base, ast.Name) and base.id in classes:
        return classes[base.id], unit, imports
    if project is None or unit is None:
        return None
    summary = project.class_for(unit, base)
    if summary is None:
        return None
    if imports.resolved_qualified_name(base) != f"{summary.symbol.module}.{summary.symbol.name}":
        return None
    source_unit = project.source_unit(summary.symbol.module)
    if source_unit is None or source_unit.tree is None:
        return None
    declaration = next(
        (item for item in source_unit.tree.body if isinstance(item, ast.ClassDef) and item.name == summary.symbol.name),
        None,
    )
    if declaration is None:
        return None
    return declaration, source_unit, ImportIndex.from_tree(source_unit.tree, module_scope_only=True)


@dataclass(frozen=True)
class _ContractSurface:
    operations: frozenset[str]
    unresolved: bool


def _contract_surface(
    declaration: ast.ClassDef,
    unit: SourceUnit | None,
    imports: ImportIndex,
    project: ProjectIndexSet | None,
    seen: set[ast.ClassDef],
    *,
    classes: dict[str, ast.ClassDef],
) -> _ContractSurface:
    if declaration in seen or not _known_decorators(declaration.decorator_list, imports):
        return _ContractSurface(operations=frozenset(), unresolved=True)
    seen.add(declaration)
    bases = [base.value if isinstance(base, ast.Subscript) else base for base in declaration.bases]
    surface: set[str] = _public_operations(declaration, imports) if _declares_contract(declaration, imports) else set()
    unknown = False
    local_classes = (
        {item.name: item for item in unit.tree.body if isinstance(item, ast.ClassDef)}
        if unit is not None and unit.tree is not None
        else classes
    )
    for base in bases:
        if _neutral_base(base, imports):
            continue
        resolved = _resolve_base(base, local_classes, imports, project, unit)
        if resolved is None:
            unknown = True
            continue
        ancestor, ancestor_unit, ancestor_imports = resolved
        ancestor_surface = _contract_surface(
            ancestor, ancestor_unit, ancestor_imports, project, seen.copy(), classes=local_classes
        )
        surface.update(ancestor_surface.operations)
        unknown |= ancestor_surface.unresolved
    if surface and _declares_abstract_operations(declaration, imports):
        surface.update(_public_operations(declaration, imports))
    return _ContractSurface(operations=frozenset(surface), unresolved=unknown)


def _public_operations(declaration: ast.ClassDef, imports: ImportIndex) -> set[str]:
    return {
        method.name
        for method in class_methods(declaration)
        if not method.name.startswith("_") and _instance_operation(method, imports)
    }
