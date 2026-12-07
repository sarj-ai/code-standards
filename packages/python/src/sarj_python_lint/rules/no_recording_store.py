from __future__ import annotations

import ast
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit, SymbolRef


_CONTRACT = (
    "from abc import ABC, abstractmethod\n\n\nclass TaskStore(ABC):\n"
    "    @abstractmethod\n    async def upsert(self, task: str) -> None: ...\n"
)
_PSQL = (
    "from app.contract import TaskStore\n\n\nclass PsqlTaskStore(TaskStore):\n"
    "    def __init__(self, pool) -> None:\n        self.pool = pool\n\n"
    "    async def upsert(self, task: str) -> None:\n        await self.pool.execute(task)\n"
)
_BAD = (
    "from app.contract import TaskStore\n\n\nclass RecordingTaskStore(TaskStore):\n"
    "    def __init__(self) -> None:\n        self.upserts: list[str] = []\n\n"
    "    async def upsert(self, task: str) -> None:\n        self.upserts.append(task)\n"
)
_GOOD = (
    "from unittest.mock import Mock\n\nfrom app.psql import PsqlTaskStore\n\n\n"
    "async def test_schedule(pool, scheduler_for) -> None:\n"
    "    spy = Mock(spec_set=PsqlTaskStore, wraps=PsqlTaskStore(pool))\n"
    "    await scheduler_for(spy).schedule('task')\n    spy.upsert.assert_awaited_once_with('task')\n"
)
_MUTATORS = frozenset(
    {
        "append",
        "appendleft",
        "extend",
        "insert",
        "add",
        "update",
        "setdefault",
        "pop",
        "popitem",
        "remove",
        "discard",
        "clear",
    }
)
_RECORDERS = frozenset({"append", "appendleft", "extend"})
_COLLECTIONS = frozenset({"list", "dict", "set", "defaultdict", "OrderedDict", "Counter", "deque"})
_COLLECTION_TYPES = _COLLECTIONS | {
    "frozenset",
    "tuple",
    "Mapping",
    "MutableMapping",
    "Sequence",
    "MutableSequence",
    "Set",
    "AbstractSet",
    "Collection",
}
_SQL_PREFIXES = ("Psql", "Postgres")


@final
class NoRecordingStore(ProjectRule):
    id = "no-recording-store"
    code = "SARJ544"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Use the PostgreSQL store in tests instead of a recording or in-memory store implementation.",
        rationale=(
            "A handwritten store double proves that a method was called, or simulates rows in a dict, but bypasses "
            "SQL, constraints, transactions and concurrency behavior. It can accept operations the real store rejects "
            "and drifts from the contract as the store grows."
        ),
        remediation=(
            "Inject the real PostgreSQL store on an isolated database fixture and assert state read back through the "
            "store. When the test must also prove an interaction, wrap the real store in a spec-checked spy, "
            "`Mock(spec_set=PsqlTaskStore, wraps=store)`, and inject the spy through the constructor; do not assign "
            "the spy onto the store (SARJ478). For pure orchestration, "
            "use `create_autospec(Contract, instance=True, spec_set=True)`."
        ),
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks test classes with one base that resolves through the project index to a contract with a direct "
                "subclass named Psql* or Postgres*, either the base itself or, for a test-local base such as a strict "
                "stub, that base's own first base."
            ),
            (
                "The class must initialize a collection on self in __init__ (a list, dict or set display, a call to "
                "list, dict, set, defaultdict, OrderedDict, Counter or deque, or a parameter annotated as a collection) "
                "and mutate it in another method through a "
                "collection method or a subscript write; or keep one row: a method assigns an attribute set in "
                "__init__ from its own arguments and another method returns that attribute."
            ),
            (
                "Subclasses of a Psql* or Postgres* store keep real persistence and are skipped, as are spies: classes "
                "that call super() or forward an operation to the same method of an object injected through __init__. "
                "Seeded collections passed to __init__ are rows, not injected objects. Unknown bases, dataclass fields "
                "and class-level collections are not inferred. One finding is emitted per class, with no automatic "
                "rewrite."
            ),
        ),
        examples=(
            RuleExample(
                example_id="recording-persistence",
                title="A recording class replaces the PostgreSQL store",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.python("app/__init__.py", '"""Application."""\n'),
                    ExampleFile.python("app/contract.py", _CONTRACT),
                    ExampleFile.python("app/psql.py", _PSQL),
                    ExampleFile.python("tests/__init__.py", '"""Tests."""\n'),
                    ExampleFile.python("tests/task_store.py", _BAD),
                ),
                focus_path=PurePosixPath("tests/task_store.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="injected-spy",
                title="The test spies on the real store",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.python("app/__init__.py", '"""Application."""\n'),
                    ExampleFile.python("app/contract.py", _CONTRACT),
                    ExampleFile.python("app/psql.py", _PSQL),
                    ExampleFile.python("tests/__init__.py", '"""Tests."""\n'),
                    ExampleFile.python("tests/test_task_store.py", _GOOD),
                ),
                focus_path=PurePosixPath("tests/test_task_store.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        indexes = self.project_indexes
        if indexes is None or context.generated or context.tree is None or not is_test_path(context.path):
            return []
        unit = indexes.unit(context.path)
        if unit is None:
            return []
        diagnostics: list[Diagnostic] = []
        for node in context.nodes(ast.ClassDef):
            if len(node.bases) != 1 or context.suppressions.is_suppressed(node.lineno, self.code):
                continue
            kind = _in_memory_kind(node)
            store = sql_store(indexes, unit, node.bases[0]) if kind is not None else None
            if store is None:
                continue
            diagnostics.append(
                Diagnostic(
                    context.path,
                    node.lineno,
                    node.col_offset + 1,
                    self.code,
                    f"`{node.name}` {kind} instead of exercising `{store}`; inject the PostgreSQL store on a test "
                    "database and assert stored state, wrapping the observed method in a spy when the interaction matters.",
                    severity=Severity.ERROR,
                )
            )
        return diagnostics


def sql_store(indexes: ProjectIndexSet, unit: SourceUnit, base: ast.expr) -> str | None:
    contract = indexes.class_for(unit, base)
    if contract is None or contract.symbol.name.startswith(_SQL_PREFIXES):
        return None
    for symbol in (contract.symbol, *contract.bases[:1]):
        store = _sql_subclass(indexes, symbol)
        if store is not None:
            return store
    return None


def _sql_subclass(indexes: ProjectIndexSet, symbol: SymbolRef) -> str | None:
    owner = indexes.source_unit(symbol.module)
    if owner is None:
        return None
    names = sorted(name for _, name in indexes.direct_subclasses(owner, symbol.name) if name.startswith(_SQL_PREFIXES))
    return names[0] if names else None


def _in_memory_kind(node: ast.ClassDef) -> str | None:
    methods = [item for item in node.body if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef)]
    init = next((method for method in methods if method.name == "__init__"), None)
    if init is None:
        return None
    collections = _collections(init)
    used = {mutation for method in methods if method is not init for mutation in _mutations(method, collections)}
    if _delegates(init, methods) or not (used or _stores_row(init, methods)):
        return None
    return "records calls" if used and used <= _RECORDERS else "keeps rows in memory"


def _collections(init: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    seeded = {argument.arg for argument in _init_arguments(init) if _collection_annotation(argument.annotation)}
    return {name for statement in init.body if (name := _initialized_collection(statement, seeded)) is not None}


def _stores_row(
    init: ast.FunctionDef | ast.AsyncFunctionDef, methods: list[ast.FunctionDef | ast.AsyncFunctionDef]
) -> bool:
    fields = {
        name
        for statement in init.body
        if isinstance(statement, ast.Assign | ast.AnnAssign) and (name := _self_target(statement)) is not None
    }
    others = [method for method in methods if method is not init]
    return any(
        name in fields and name in _returned_fields(reader)
        for writer in others
        for name in _stored_arguments(writer)
        for reader in others
        if reader is not writer
    )


def _stored_arguments(method: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    parameters = {argument.arg for argument in (*method.args.args[1:], *method.args.kwonlyargs)}
    return {
        name
        for node in ast.walk(method)
        if isinstance(node, ast.Assign)
        and (name := _self_target(node)) is not None
        and any(isinstance(item, ast.Name) and item.id in parameters for item in ast.walk(node.value))
    }


def _returned_fields(method: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    return {
        item.attr
        for node in ast.walk(method)
        if isinstance(node, ast.Return) and node.value is not None
        for item in ast.walk(node.value)
        if isinstance(item, ast.Attribute) and isinstance(item.value, ast.Name) and item.value.id == "self"
    }


def _mutations(method: ast.FunctionDef | ast.AsyncFunctionDef, collections: set[str]) -> set[str]:
    return {mutation for item in ast.walk(method) if (mutation := _mutation(item, collections)) is not None}


def _delegates(
    init: ast.FunctionDef | ast.AsyncFunctionDef, methods: list[ast.FunctionDef | ast.AsyncFunctionDef]
) -> bool:
    parameters = {argument.arg for argument in _init_arguments(init) if not _collection_annotation(argument.annotation)}
    injected = {
        name
        for statement in init.body
        if isinstance(statement, ast.Assign | ast.AnnAssign)
        and isinstance(statement.value, ast.Name)
        and statement.value.id in parameters
        and (name := _self_target(statement)) is not None
    }
    return any(
        _delegation(item, injected, method.name)
        for method in methods
        if method is not init
        for item in ast.walk(method)
    )


def _init_arguments(init: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[ast.arg, ...]:
    return (*init.args.args[1:], *init.args.kwonlyargs)


def _collection_annotation(annotation: ast.expr | None) -> bool:
    match annotation.value if isinstance(annotation, ast.Subscript) else annotation:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name in _COLLECTION_TYPES
        case _:
            return False


def _self_target(statement: ast.Assign | ast.AnnAssign) -> str | None:
    match statement:
        case (
            ast.Assign(targets=[ast.Attribute(value=ast.Name(id="self"), attr=name)])
            | ast.AnnAssign(target=ast.Attribute(value=ast.Name(id="self"), attr=name))
        ):
            return name
        case _:
            return None


def _delegation(node: ast.AST, injected: set[str], operation: str) -> bool:
    match node:
        case ast.Call(func=ast.Attribute(value=ast.Call(func=ast.Name(id="super")))):
            return True
        case ast.Call(func=ast.Attribute(value=ast.Attribute(value=ast.Name(id="self"), attr=name), attr=called)):
            return name in injected and called == operation
        case _:
            return False


def _initialized_collection(statement: ast.stmt, seeded: set[str]) -> str | None:
    match statement:
        case (
            ast.Assign(targets=[ast.Attribute(value=ast.Name(id="self"), attr=name)], value=value)
            | ast.AnnAssign(target=ast.Attribute(value=ast.Name(id="self"), attr=name), value=value)
        ) if value is not None and (_collection(value) or (isinstance(value, ast.Name) and value.id in seeded)):
            return name
        case _:
            return None


def _collection(value: ast.expr) -> bool:
    match value:
        case ast.List() | ast.Dict() | ast.Set() | ast.ListComp() | ast.DictComp() | ast.SetComp():
            return True
        case ast.Call(func=ast.Name(id=name) | ast.Attribute(attr=name)):
            return name in _COLLECTIONS
        case _:
            return False


def _mutation(node: ast.AST, collections: set[str]) -> str | None:
    match node:
        case ast.Call(func=ast.Attribute(value=ast.Attribute(value=ast.Name(id="self"), attr=name), attr=method)) if (
            name in collections and method in _MUTATORS
        ):
            return method
        case ast.Subscript(value=ast.Attribute(value=ast.Name(id="self"), attr=name), ctx=ast.Store() | ast.Del()) if (
            name in collections
        ):
            return "setitem"
        case _:
            return None
