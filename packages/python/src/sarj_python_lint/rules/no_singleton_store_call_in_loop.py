import ast
from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, final, override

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
from sarj_python_lint.rules._annotation_semantics import (
    AnnotationSemantics,
    module_rebindings,
    scope_bound_names,
    union_members,
)
from sarj_python_lint.rules._ast_index import children as child_nodes
from sarj_python_lint.rules._ast_names import assignment_names
from sarj_python_lint.rules._ast_position import ast_position
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._store_writes import (
    StoreOwners,
    collection_item,
    decorator_name,
    depends_on_target,
    is_task_group_binding,
    known_single_iteration,
    methods,
    own_nodes,
)
from sarj_python_lint.rules._test_composition import direct_nodes


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


_ROLES = ("Store", "Repository")
_MARKER_BASES = frozenset({"abc.ABC", "typing.Protocol", "typing.Generic", "typing_extensions.Protocol"})
_METHOD_DECORATORS = frozenset(
    {"abc.abstractmethod", "typing.override", "typing_extensions.override", "typing.final", "typing_extensions.final"}
)
_READ_VERBS = frozenset({"get", "find", "fetch", "load", "read", "exists", "count", "has", "is", "lookup"})
_COLLECTION_PREFIXES = ("_", "list", "search", "find_all", "iter", "stream", "scan", "bulk_", "batch_")
_COLLECTION_SUFFIXES = ("_many", "_batch", "_by_ids", "_all")
_SINGULAR_LIST_SUFFIXES = ("_for_user", "_for_email", "_for_call", "_by_call", "_by_email", "_by_user", "_by_id")
_COLLECTION_TYPES = frozenset(
    {
        "list",
        "set",
        "frozenset",
        "tuple",
        "dict",
        "List",
        "Set",
        "FrozenSet",
        "Tuple",
        "Dict",
        "AbstractSet",
        "MutableSet",
        "Mapping",
        "MutableMapping",
        "Sequence",
        "MutableSequence",
        "Collection",
        "Iterable",
        "KeysView",
    }
)
_ITERABLE_WRAPPERS = frozenset({"enumerate", "sorted", "list", "tuple", "reversed", "set", "frozenset"})
_CALLABLES = frozenset({"collections.abc.Callable", "typing.Callable"})
_AWAITABLES = frozenset({"collections.abc.Awaitable", "typing.Awaitable"})
_COROUTINES = frozenset({"collections.abc.Coroutine", "typing.Coroutine"})
_MISSING_ROW_ERRORS = ("NotFound", "NotFoundError", "KeyError", "LookupError", "DoesNotExist")
_OTHER_MISSING_ERRORS = frozenset({"FileNotFoundError", "ModuleNotFoundError"})
_CALLBACK_ROLES = frozenset({"lookup", "reader", "loader", "fetcher", "getter", "finder"})
_COMPOUND_WORDS = frozenset({"and", "or", "into"})
_NESTED_EVALUATIONS = (
    ast.FunctionDef,
    ast.AsyncFunctionDef,
    ast.ClassDef,
    ast.Lambda,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.Try,
    ast.TryStar,
    ast.ListComp,
    ast.SetComp,
    ast.GeneratorExp,
    ast.DictComp,
)
_HELPER_BOUNDARIES = (
    ast.AsyncFor,
    ast.AsyncWith,
    ast.Try,
    ast.TryStar,
    ast.Raise,
    ast.Yield,
    ast.YieldFrom,
    ast.FunctionDef,
    ast.AsyncFunctionDef,
    ast.ClassDef,
)
_GROWING_METHODS = frozenset({"append", "extend", "add", "update", "insert", "setdefault"})
_MAX_ITERABLE_DEPTH = 4

_RETENTION_STORE = (
    "from abc import ABC, abstractmethod\n\n"
    "class DataRetentionStore(ABC):\n"
    "    @abstractmethod\n"
    "    async def record_deletion(self, entry: DeletionLogEntry) -> None: ...\n"
)
_RETENTION_SERVICE = (
    "\nclass DataRetentionService:\n"
    "    def __init__(self, store: DataRetentionStore, targets: Sequence[RetentionTarget]) -> None:\n"
    "        self.store = store\n"
    "        self.targets = targets\n\n"
    "    async def process_organization(self, organization: Organization) -> None:\n"
)
_PER_TARGET_WRITE = (
    _RETENTION_STORE
    + _RETENTION_SERVICE
    + (
        "        for target in self.targets:\n"
        "            result = await self._process_target(target, organization.id)\n"
        "            await self.store.record_deletion(DeletionLogEntry(target.category, result.rows_deleted))\n"
    )
)
_COLLECTED_WRITE = (
    _RETENTION_STORE
    + ("    @abstractmethod\n    async def record_deletions(self, entries: list[DeletionLogEntry]) -> None: ...\n")
    + _RETENTION_SERVICE
    + (
        "        entries: list[DeletionLogEntry] = []\n"
        "        try:\n"
        "            for target in self.targets:\n"
        "                result = await self._process_target(target, organization.id)\n"
        "                entries.append(DeletionLogEntry(target.category, result.rows_deleted))\n"
        "        finally:\n"
        "            await self.store.record_deletions(entries)\n"
    )
)
_READ_STORE = "class AgentProfileStore:\n    async def get(self, profile_id: str) -> AgentProfile | None: ...\n"
_FAN_OUT_READ = (
    "import asyncio\n\n"
    + _READ_STORE
    + (
        "\nasync def load(store: AgentProfileStore, profile_ids: list[str]):\n"
        "    return await asyncio.gather(*(store.get(profile_id) for profile_id in profile_ids))\n"
    )
)
_TASK_GROUP_READ = (
    "import asyncio\n\n"
    + _READ_STORE
    + (
        "\nasync def load(store: AgentProfileStore, profile_ids: list[str]):\n"
        "    async with asyncio.TaskGroup() as group:\n"
        "        tasks = [group.create_task(store.get(profile_id)) for profile_id in profile_ids]\n"
        "    return [task.result() for task in tasks]\n"
    )
)
_CONNECTOR_TYPES = (
    "from collections.abc import Awaitable, Callable, Sequence\n"
    "from typing import NewType\n\n"
    'ConnectorId = NewType("ConnectorId", str)\n\n'
)
_CALLBACK_READ = _CONNECTOR_TYPES + (
    "type ConnectorLookup = Callable[[ConnectorId], Awaitable[Connector]]\n\n"
    "async def input_rules(connectors: ConnectorLookup, connector_ids: Sequence[ConnectorId]):\n"
    "    found = []\n"
    "    for connector_id in connector_ids:\n"
    "        try:\n"
    "            found.append(await connectors(connector_id))\n"
    "        except NotFoundError:\n"
    "            continue\n"
    "    return found\n"
)
_BULK_CALLBACK_READ = _CONNECTOR_TYPES + (
    "type ConnectorLookup = Callable[[Sequence[ConnectorId]], Awaitable[Sequence[Connector]]]\n\n"
    "async def input_rules(connectors: ConnectorLookup, connector_ids: Sequence[ConnectorId]):\n"
    "    return await connectors(connector_ids)\n"
)
_BULK_READ = _READ_STORE + (
    "    async def get_many(self, profile_ids: list[str]) -> list[AgentProfile | None]: ...\n\n"
    "async def load(store: AgentProfileStore, profile_ids: list[str]):\n"
    "    return await store.get_many(profile_ids)\n"
)
_HELPER_READ = _READ_STORE + (
    "\nasync def view(store: AgentProfileStore, setting: LanguageSetting) -> LanguageView:\n"
    "    profile = await store.get(setting.profile_id)\n"
    "    return LanguageView(setting.language, profile)\n\n"
    "async def views(store: AgentProfileStore, settings: list[LanguageSetting]) -> list[LanguageView]:\n"
    "    return [await view(store, setting) for setting in settings]\n"
)
_READ_BEFORE_HELPER = _READ_STORE + (
    "    async def get_many(self, profile_ids: list[str]) -> list[AgentProfile | None]: ...\n\n"
    "def view(setting: LanguageSetting, profile: AgentProfile | None) -> LanguageView:\n"
    "    return LanguageView(setting.language, profile)\n\n"
    "async def views(store: AgentProfileStore, settings: list[LanguageSetting]) -> list[LanguageView]:\n"
    "    profiles = await store.get_many([setting.profile_id for setting in settings])\n"
    "    return [view(setting, profile) for setting, profile in zip(settings, profiles, strict=True)]\n"
)


@dataclass(frozen=True, slots=True)
class _RepeatedCall:
    call: ast.Call
    target: ast.expr
    iterable: ast.expr
    effect_only_or_collected: bool
    loop: ast.For | ast.AsyncFor | None = None
    reads_only: bool = False


@final
class NoSingletonStoreCallInLoop(ProjectRule):
    id = "no-singleton-store-call-in-loop"
    code = "SARJ710"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Add a bulk store operation instead of awaiting a singleton store method once per item.",
        rationale="Repeated singleton operations can scale database round trips with input size. Eager fan-out can also increase contention for pooled connections. When the store lacks a bulk operation, reducing round trips requires changing its contract.",
        remediation="Declare a bulk store method that takes a bounded collection and call it once per batch. Preserve result order, missing rows, transaction semantics and failure isolation. Keep a per-item call with a reasoned exact suppression when each item needs separate durability.",
        category=RuleCategory.PERFORMANCE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks directly awaited calls in for and async for bodies, awaited calls inside a list, set or generator element or a dictionary value, including conditional ones, raw comprehension elements unpacked into import-proven asyncio.gather, and calls scheduled inside loops or comprehensions via import-proven asyncio.create_task or an enclosing asyncio.TaskGroup's create_task. Comprehensions require a single generator without filters.",
            "Receivers resolve to typed parameters or constructor-injected attributes, directly, through a local assigned once, or through the fields of frozen dataclasses, on first-party Store or Repository contracts. The method and any bases that can declare a bulk peer must be visible in the declaring module. A bulk-style name or collection parameter can already indicate a bulk operation.",
            "A list-prefixed read counts as a singleton when its name selects one owner or it takes only identifiers and one of them changes per item. An awaited callback counts when its parameter starts with a read verb and contains no and, or, or into, or its parameter or type alias ends in a role such as lookup or loader, and its parameter is typed as a Callable, directly or through a type statement in the same module, that returns an awaitable value other than None or bool and receives the item as an Id-suffixed type.",
            "Known bulk member names include a plural, a many or batch suffix, a bulk prefix, a by_ids suffix, and many after the leading verb. For list reads, a sibling extending the name with by or for and taking a collection also counts. Loops with a per-item try other than one that only skips a missing row, an early exit, an else clause, or a visible loop-carried call argument are excluded.",
            "A call to a module function or an underscore-prefixed method of the same class counts when that helper takes the item, awaits only store reads, and awaits at least one singleton read of the item. Helpers that raise, handle errors, repeat an await in their own loop, assign attributes or subscripts, or await anything else are excluded, and only one helper level is followed.",
            "Literal containers, constant ranges, enum-style class names, uppercase names, and stable locals bound to such expressions are treated as bounded. Known mutations of a local literal can invalidate that evidence.",
            "Results of singleton reads may be consumed in each iteration. Writes must be discarded or collected by the comprehension. Enclosing loops, tests, test support and generated sources are outside the proof. The source shape alone cannot establish round trips or transaction equivalence.",
        ),
        examples={
            "per-item-store-write": RuleExample(
                scenario="retention-write",
                title="Save one retention log row per target",
                outcome=ExampleOutcome.MATCH,
                files={"app/retention.py": _PER_TARGET_WRITE},
                focus_path="app/retention.py",
                expected_count=1,
                public=True,
            ),
            "collected-bulk-write": RuleExample(
                scenario="retention-write",
                title="Save completed targets with one bulk call",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/retention.py": _COLLECTED_WRITE},
                focus_path="app/retention.py",
                expected_count=0,
                public=True,
            ),
            "fan-out-store-read": RuleExample(
                scenario="profile-read",
                title="Gather a singleton read for every profile",
                outcome=ExampleOutcome.MATCH,
                files={"app/profiles.py": _FAN_OUT_READ},
                focus_path="app/profiles.py",
                expected_count=1,
                public=True,
            ),
            "task-group-store-read": RuleExample(
                scenario="task-group-read",
                title="Schedule a singleton read per profile in a TaskGroup",
                outcome=ExampleOutcome.MATCH,
                files={"app/profiles.py": _TASK_GROUP_READ},
                focus_path="app/profiles.py",
                expected_count=1,
                public=True,
            ),
            "task-group-bulk-read": RuleExample(
                scenario="task-group-read",
                title="Read the profiles in one bulk call instead of TaskGroup fan-out",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/profiles.py": _BULK_READ},
                focus_path="app/profiles.py",
                expected_count=0,
                public=True,
            ),
            "per-item-callback-read": RuleExample(
                scenario="callback-read",
                title="Await an injected lookup once per connector",
                outcome=ExampleOutcome.MATCH,
                files={"app/connectors.py": _CALLBACK_READ},
                focus_path="app/connectors.py",
                expected_count=1,
                public=True,
            ),
            "bulk-callback-read": RuleExample(
                scenario="callback-read",
                title="Inject a lookup that takes every connector",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/connectors.py": _BULK_CALLBACK_READ},
                focus_path="app/connectors.py",
                expected_count=0,
                public=True,
            ),
            "per-item-helper-read": RuleExample(
                scenario="helper-read",
                title="Await a helper that reads one profile per language",
                outcome=ExampleOutcome.MATCH,
                files={"app/languages.py": _HELPER_READ},
                focus_path="app/languages.py",
                expected_count=1,
                public=True,
            ),
            "bulk-read-before-helper": RuleExample(
                scenario="helper-read",
                title="Read every profile first and pass each one to the helper",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/languages.py": _READ_BEFORE_HELPER},
                focus_path="app/languages.py",
                expected_count=0,
                public=True,
            ),
            "bulk-store-read": RuleExample(
                scenario="profile-read",
                title="Read the profiles through one bulk call",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/profiles.py": _BULK_READ},
                focus_path="app/profiles.py",
                expected_count=0,
                public=True,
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
            or is_test_support_path(context.path)
        ):
            return []
        containers = context.nodes(ast.For, ast.AsyncFor, ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)
        if not containers:
            return []
        owners = StoreOwners(context)
        if owners.provenance.dynamic_namespace or owners.provenance.wildcard:
            return []
        return sorted(
            (
                finding
                for container in containers
                for candidate in _repeated_calls(container, owners)
                if (finding := self._diagnostic(candidate, owners)) is not None
            ),
            key=lambda finding: (finding.line, finding.col),
        )

    def _diagnostic(self, candidate: _RepeatedCall, owners: StoreOwners) -> Diagnostic | None:
        call = candidate.call
        if owners.context.suppressions.is_suppressed(call.lineno, self.code):
            return None
        arguments = [*call.args, *(keyword.value for keyword in call.keywords)]
        if (
            not any(depends_on_target(argument, candidate.target) for argument in arguments)
            or _bounded(candidate.iterable, owners)
            or _loop_carried(candidate, arguments)
        ):
            return None
        match call.func:
            case ast.Name():
                message = _callback_message(call.func, candidate, owners)
            case ast.Attribute():
                message = _store_message(call.func, candidate, owners)
            case _:
                message = None
        if message is None and (message := _helper_message(candidate, owners)) is None:
            return None
        return Diagnostic(
            path=owners.context.path,
            line=call.lineno,
            col=call.col_offset + 1,
            code=self.code,
            severity=Severity.ERROR,
            message=message,
        )


def _store_message(function: ast.Attribute, candidate: _RepeatedCall, owners: StoreOwners) -> str | None:
    name = function.attr
    if not _may_be_singleton(name, candidate):
        return None
    owner = owners.reached_receiver(function.value)
    if owner is None or not _declares_singleton(owners, owner[0], owner[1], candidate.call, candidate.target):
        return None
    declaration, _ = owner
    suggested = f"{name}s" if _is_singular_list_read(name) else f"{name}_many"
    return (
        f"`{declaration.name}.{name}` runs once per item of this loop and `{declaration.name}` declares no bulk form. "
        f"Add `{suggested}` that takes the collection in one statement and call it once per bounded batch. "
        "Keep the per-item call with a reasoned exact suppression when each item needs its own transaction, failure isolation, or durability."
    )


def _may_be_singleton(name: str, candidate: _RepeatedCall) -> bool:
    if _names_a_bulk_operation(name):
        return False
    if name.startswith("list_"):
        return True
    is_write = name.partition("_")[0] not in _READ_VERBS
    return not is_write or (candidate.effect_only_or_collected and not candidate.reads_only)


def _names_a_bulk_operation(name: str) -> bool:
    return name.endswith(_COLLECTION_SUFFIXES) or (
        name.startswith(_COLLECTION_PREFIXES) and not name.startswith("list_")
    )


def _callback_message(function: ast.Name, candidate: _RepeatedCall, owners: StoreOwners) -> str | None:
    parameter = owners.provenance.binding(function.id, function)
    if (
        not isinstance(parameter, ast.arg)
        or isinstance(owners.context.parents.get(owners.context.parents.get(candidate.call, function)), ast.Expr)
        or not _names_a_read(function.id, parameter.annotation, owners.context.annotation_imports)
        or not _looks_up_one_identifier(parameter.annotation, candidate, owners)
    ):
        return None
    return (
        f"`{function.id}` looks up one identifier and runs once per item of this loop, which hides a query per item behind a callback. "
        "Type it to take the collection, pass a bulk read, and await it once per bounded batch. "
        "Keep the per-item call with a reasoned exact suppression when the source has no bulk form."
    )


def _helper_message(candidate: _RepeatedCall, owners: StoreOwners) -> str | None:
    helper = _local_helper(candidate.call.func, owners)
    if helper is None or (varying := _varying_names(helper, candidate)) is None:
        return None
    reads = _only_store_reads(helper, owners)
    repeated = [
        f"`{read.declaration.name}.{_method_name(read.call)}`" for read in reads if read.repeats(varying, owners)
    ]
    if not repeated:
        return None
    return (
        f"`{helper.name}` runs once per item of this loop and each run awaits {', '.join(dict.fromkeys(repeated))}, which hides a query per item behind a helper. "
        "Read the rows for the whole collection with one bulk store call before the loop and pass them to the helper. "
        "Keep the per-item call with a reasoned exact suppression when each item needs a fresh read."
    )


@dataclass(frozen=True, slots=True)
class _StoreRead:
    declaration: ast.ClassDef
    imports: ImportIndex
    call: ast.Call

    def repeats(self, varying: ast.expr, owners: StoreOwners) -> bool:
        if _names_a_bulk_operation(_method_name(self.call)):
            return False
        arguments = [*self.call.args, *(keyword.value for keyword in self.call.keywords)]
        return any(depends_on_target(argument, varying) for argument in arguments) and _declares_singleton(
            owners, self.declaration, self.imports, self.call, varying, behind_helper=True
        )


def _only_store_reads(helper: ast.AsyncFunctionDef, owners: StoreOwners) -> list[_StoreRead]:
    reads: list[_StoreRead] = []
    for node in _body_nodes(helper):
        if isinstance(node, _HELPER_BOUNDARIES) or _stores_in_place(node):
            return []
        if isinstance(node, ast.Await):
            if not _runs_once(node, helper, owners) or (read := _store_read(node.value, owners)) is None:
                return []
            reads.append(read)
    return reads


def _body_nodes(helper: ast.AsyncFunctionDef) -> list[ast.AST]:
    return [node for statement in helper.body for node in own_nodes(statement)]


def _stores_in_place(node: ast.AST) -> bool:
    return isinstance(node, ast.Attribute | ast.Subscript) and isinstance(node.ctx, ast.Store | ast.Del)


def _runs_once(node: ast.AST, helper: ast.AsyncFunctionDef, owners: StoreOwners) -> bool:
    child, parent = node, owners.context.parents.get(node)
    while parent is not None and parent is not helper:
        match parent:
            case ast.For(iter=iterable) | ast.comprehension(iter=iterable):
                if child is not iterable:
                    return False
            case (
                ast.ListComp(generators=[first, *_])
                | ast.SetComp(generators=[first, *_])
                | ast.DictComp(generators=[first, *_])
                | ast.GeneratorExp(generators=[first, *_])
            ):
                if child is not first:
                    return False
            case ast.While():
                return False
            case _:
                pass
        child, parent = parent, owners.context.parents.get(parent)
    return True


def _local_helper(function: ast.expr, owners: StoreOwners) -> ast.AsyncFunctionDef | None:
    match function:
        case ast.Name(id=name):
            helper = owners.provenance.binding(name, function)
            owner = owners.context.tree
        case ast.Attribute(attr=name, value=ast.Name(id="self") as receiver) if name.startswith("_"):
            parent: ast.AST | None = owners.provenance.binding("self", receiver)
            if not isinstance(parent, ast.arg):
                return None
            while parent is not None and not isinstance(parent, ast.ClassDef):
                parent = owners.context.parents.get(parent)
            if parent is None:
                return None
            owner, helper = parent, methods(parent).get(name)
        case _:
            return None
    if (
        not isinstance(helper, ast.AsyncFunctionDef)
        or owners.context.parents.get(helper) is not owner
        or helper.decorator_list
        or helper.args.vararg
        or helper.args.kwarg
    ):
        return None
    return helper


def _varying_names(helper: ast.AsyncFunctionDef, candidate: _RepeatedCall) -> ast.expr | None:
    call = candidate.call
    if any(isinstance(argument, ast.Starred) for argument in call.args) or None in {
        keyword.arg for keyword in call.keywords
    }:
        return None
    positional = [*helper.args.posonlyargs, *helper.args.args]
    if isinstance(call.func, ast.Attribute):
        positional = positional[1:]
    names = [
        *(
            parameter.arg
            for parameter, argument in zip(positional, call.args, strict=False)
            if depends_on_target(argument, candidate.target)
        ),
        *(
            keyword.arg
            for keyword in call.keywords
            if keyword.arg is not None and depends_on_target(keyword.value, candidate.target)
        ),
    ]
    return _derived_names(helper, names)


def _derived_names(helper: ast.AsyncFunctionDef, parameters: Sequence[str]) -> ast.expr | None:
    nodes = _body_nodes(helper)
    stored = Counter(
        node.id for node in nodes if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store | ast.Del)
    )
    derived = [parameter for parameter in parameters if not stored[parameter]]
    if not derived:
        return None
    assignments = [node for node in nodes if isinstance(node, ast.Assign | ast.NamedExpr)]
    for assignment in sorted(assignments, key=lambda node: ast_position(node, missing=-1)):
        target = assignment.target if isinstance(assignment, ast.NamedExpr) else assignment.targets[0]
        if (
            isinstance(target, ast.Name)
            and stored[target.id] == 1
            and depends_on_target(assignment.value, _name_targets(derived))
        ):
            derived.append(target.id)
    return _name_targets(derived)


def _name_targets(names: Sequence[str]) -> ast.expr:
    return ast.Tuple(elts=[ast.Name(id=name, ctx=ast.Store()) for name in names], ctx=ast.Store())


def _store_read(expression: ast.expr, owners: StoreOwners) -> _StoreRead | None:
    match expression:
        case ast.Call(func=ast.Attribute(value=receiver, attr=name)) if (
            name.startswith("list_") or name.partition("_")[0] in _READ_VERBS
        ):
            owner = owners.reached_receiver(receiver)
            return None if owner is None else _StoreRead(owner[0], owner[1], expression)
        case _:
            return None


def _method_name(call: ast.Call) -> str:
    return call.func.attr if isinstance(call.func, ast.Attribute) else ""


def _names_a_read(name: str, annotation: ast.expr | None, imports: ImportIndex) -> bool:
    words = name.strip("_").split("_")
    if words[-1] in _CALLBACK_ROLES or (words[0] in _READ_VERBS and _COMPOUND_WORDS.isdisjoint(words)):
        return True
    parsed = AnnotationSemantics.parse(annotation)
    if parsed is None:
        return False
    return any(
        isinstance(member, ast.Name) and _last_camel_word(member.id) in _CALLBACK_ROLES
        for member in union_members(parsed, imports) or [parsed]
    )


def _last_camel_word(name: str) -> str:
    start = max((index for index, character in enumerate(name) if character.isupper()), default=0)
    return name[start:].lower()


def _looks_up_one_identifier(annotation: ast.expr | None, candidate: _RepeatedCall, owners: StoreOwners) -> bool:
    if owners.context.tree is None or candidate.call.keywords:
        return False
    imports = owners.context.annotation_imports
    semantics = AnnotationSemantics.from_imports(owners.context.tree, imports)
    resolved = semantics.resolve_alias(annotation)
    members = [resolved] if resolved is None else union_members(resolved, imports) or [resolved]
    present = [
        semantics.resolve_alias(member)
        for member in members
        if not (isinstance(member, ast.Constant) and member.value is None)
    ]
    match present:
        case [ast.Subscript(value=container, slice=ast.Tuple(elts=[ast.List(elts=parameters), result]))] if (
            imports.resolved_qualified_name(container) in _CALLABLES and _awaits_value(result, imports)
        ):
            varying = [
                parameter
                for parameter, argument in zip(parameters, candidate.call.args, strict=False)
                if depends_on_target(argument, candidate.target)
            ]
            return len(varying) == 1 and _is_identifier_type(varying[0])
        case _:
            return False


def _awaits_value(result: ast.expr, imports: ImportIndex) -> bool:
    match result:
        case ast.Subscript(value=container, slice=ast.Tuple(elts=[_, _, value])) if (
            imports.resolved_qualified_name(container) in _COROUTINES
        ):
            pass
        case ast.Subscript(value=container, slice=value) if imports.resolved_qualified_name(container) in _AWAITABLES:
            pass
        case _:
            return False
    parsed = AnnotationSemantics.parse(value)
    if parsed is None:
        return False
    return any(
        not (isinstance(member, ast.Constant) and member.value is None)
        and not (isinstance(member, ast.Name) and member.id == "bool" and imports.builtin_is_unshadowed("bool"))
        for member in union_members(parsed, imports) or [parsed]
    )


def _is_identifier_type(annotation: ast.expr) -> bool:
    match AnnotationSemantics.parse(annotation):
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name.endswith("Id")
        case _:
            return False


def _is_singular_list_read(name: str) -> bool:
    return name.startswith("list_") and name.endswith(_SINGULAR_LIST_SUFFIXES)


def _repeated_calls(
    node: ast.For | ast.AsyncFor | ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp, owners: StoreOwners
) -> Iterator[_RepeatedCall]:
    if isinstance(node, ast.For | ast.AsyncFor):
        yield from _loop_calls(node, owners)
        return
    if len(node.generators) != 1 or node.generators[0].ifs:
        return
    generator = node.generators[0]
    element = (node.value or node.key) if isinstance(node, ast.DictComp) else node.elt
    if isinstance(element, ast.Call) and _is_gather_argument(node, owners):
        yield _RepeatedCall(element, generator.target, generator.iter, effect_only_or_collected=True)
    elif isinstance(element, ast.Call) and (scheduled := _scheduled_store_call(element, owners)) is not None:
        yield _RepeatedCall(scheduled, generator.target, generator.iter, effect_only_or_collected=True)
    else:
        for awaited in _awaited_calls(element):
            yield _RepeatedCall(
                awaited,
                generator.target,
                generator.iter,
                effect_only_or_collected=owners.context.parents.get(awaited) is element,
            )


def _awaited_calls(element: ast.expr) -> Iterator[ast.Call]:
    pending: list[ast.AST] = [element]
    while pending:
        node = pending.pop()
        if isinstance(node, _NESTED_EVALUATIONS):
            continue
        if isinstance(node, ast.Await) and isinstance(node.value, ast.Call):
            yield node.value
        pending.extend(child_nodes(node))


def _is_gather_argument(comprehension: ast.AST, owners: StoreOwners) -> bool:
    starred = owners.context.parents.get(comprehension)
    if not isinstance(starred, ast.Starred):
        return False
    gather = owners.context.parents.get(starred)
    return (
        isinstance(gather, ast.Call)
        and starred in gather.args
        and owners.provenance.runtime_import_name(gather.func) == "asyncio.gather"
    )


def _scheduled_store_call(call: ast.Call, owners: StoreOwners) -> ast.Call | None:
    if not _is_task_scheduler(call, owners):
        return None
    if call.args:
        first = call.args[0]
        return first if isinstance(first, ast.Call) else None
    for keyword in call.keywords:
        if keyword.arg == "coro" and isinstance(keyword.value, ast.Call):
            return keyword.value
    return None


def _is_task_scheduler(call: ast.Call, owners: StoreOwners) -> bool:
    if owners.provenance.runtime_import_name(call.func) == "asyncio.create_task":
        return True
    return (
        isinstance(call.func, ast.Attribute)
        and call.func.attr == "create_task"
        and isinstance(call.func.value, ast.Name)
        and is_task_group_binding(call.func.value.id, call, owners)
    )


def _loop_calls(loop: ast.For | ast.AsyncFor, owners: StoreOwners) -> Iterator[_RepeatedCall]:
    if loop.orelse or any(isinstance(node, ast.Break | ast.Return | ast.Raise) for node in direct_nodes(loop)):
        return
    context = owners.context
    pending: list[ast.AST] = list(loop.body)
    skipping: set[ast.AST] = set()
    while pending:
        child = pending.pop()
        reads_only = child in skipping
        if isinstance(child, ast.Try) and _only_skips_missing_rows(child):
            guarded = (*child.body, *child.orelse)
            pending.extend(guarded)
            skipping.update(guarded)
            continue
        if isinstance(child, _NESTED_EVALUATIONS):
            continue
        if isinstance(child, ast.Await) and isinstance(child.value, ast.Call):
            yield _RepeatedCall(
                child.value,
                loop.target,
                loop.iter,
                effect_only_or_collected=isinstance(context.parents.get(child), ast.Expr),
                loop=loop,
                reads_only=reads_only,
            )
        elif isinstance(child, ast.Call) and (scheduled := _scheduled_store_call(child, owners)) is not None:
            yield _RepeatedCall(
                scheduled,
                loop.target,
                loop.iter,
                effect_only_or_collected=_is_collected_or_discarded(context.parents.get(child), child),
                loop=loop,
                reads_only=reads_only,
            )
            continue
        nested = list(child_nodes(child))
        pending.extend(nested)
        if reads_only:
            skipping.update(nested)


def _only_skips_missing_rows(node: ast.Try) -> bool:
    return not node.finalbody and all(
        _names_missing_row(handler.type)
        and len(handler.body) == 1
        and isinstance(handler.body[0], ast.Continue | ast.Pass)
        for handler in node.handlers
    )


def _names_missing_row(exception: ast.expr | None) -> bool:
    match exception:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name.endswith(_MISSING_ROW_ERRORS) and name not in _OTHER_MISSING_ERRORS
        case ast.Tuple(elts=[_, *_] as members):
            return all(map(_names_missing_row, members))
        case _:
            return False


def _is_collected_or_discarded(parent: ast.AST | None, call: ast.Call) -> bool:
    if isinstance(parent, ast.Expr):
        return True
    return (
        isinstance(parent, ast.Call)
        and isinstance(parent.func, ast.Attribute)
        and parent.func.attr == "append"
        and call in parent.args
    )


def _declares_singleton(
    owners: StoreOwners,
    declaration: ast.ClassDef,
    imports: ImportIndex,
    call: ast.Call,
    target: ast.expr,
    *,
    behind_helper: bool = False,
) -> bool:
    if (tree := owners.declaring_module(declaration)) is None:
        return False
    ancestors = _local_ancestry(declaration, tree, imports)
    if not any(owner.name.endswith(_ROLES) for owner in ancestors):
        return False
    name = _method_name(call)
    peer_names = _bulk_names(name)
    any_container = behind_helper or (
        name.startswith("list_") and not _is_singular_list_read(name) and len(call.args) + len(call.keywords) > 1
    )
    member_found = False
    for owner in ancestors:
        members = scope_bound_names(owner.body)
        if not peer_names.isdisjoint(members) or _lists_for_many_owners(
            owner, name, imports, any_container=any_container
        ):
            return False
        if name in members and not member_found:
            if not _is_async_singleton(owner, name, imports) or _takes_many_items(
                methods(owner)[name], call, target, imports, any_container=any_container
            ):
                return False
            member_found = True
    return member_found


def _takes_many_items(
    method: ast.FunctionDef | ast.AsyncFunctionDef,
    call: ast.Call,
    target: ast.expr,
    imports: ImportIndex,
    *,
    any_container: bool,
) -> bool:
    varying = _varying_store_parameters(method, call, target)
    return (any_container and any(_takes_a_collection(parameter, imports) for parameter in varying)) or (
        _lists_several_owners(method, call, varying)
    )


def _lists_for_many_owners(owner: ast.ClassDef, name: str, imports: ImportIndex, *, any_container: bool) -> bool:
    if not name.startswith("list_"):
        return False
    return any(
        member.startswith((f"{name}_by_", f"{name}_for_"))
        and any(
            collection_item(parameter.annotation, imports) is not None
            or (any_container and _takes_a_collection(parameter, imports))
            for parameter in (*method.args.posonlyargs, *method.args.args, *method.args.kwonlyargs)
        )
        for member, method in methods(owner).items()
    )


def _varying_store_parameters(
    method: ast.FunctionDef | ast.AsyncFunctionDef, call: ast.Call, target: ast.expr
) -> list[ast.arg]:
    positional = [*method.args.posonlyargs, *method.args.args][1:]
    keywords = {keyword.arg: keyword.value for keyword in call.keywords}
    return [
        *(
            parameter
            for parameter, argument in zip(positional, call.args, strict=False)
            if depends_on_target(argument, target)
        ),
        *(
            parameter
            for parameter in (*positional, *method.args.kwonlyargs)
            if parameter.arg in keywords and depends_on_target(keywords[parameter.arg], target)
        ),
    ]


def _takes_a_collection(parameter: ast.arg, imports: ImportIndex) -> bool:
    if parameter.arg.endswith("_ids"):
        return True
    if (annotation := AnnotationSemantics.parse(parameter.annotation)) is None:
        return False
    for member in union_members(annotation, imports) or [annotation]:
        container = member.value if isinstance(member, ast.Subscript) else member
        match container:
            case ast.Name(id=name) | ast.Attribute(attr=name) if name in _COLLECTION_TYPES:
                return True
            case _:
                pass
    return False


def _lists_several_owners(
    method: ast.FunctionDef | ast.AsyncFunctionDef, call: ast.Call, varying: Sequence[ast.arg]
) -> bool:
    if not method.name.startswith("list_") or _is_singular_list_read(method.name):
        return False
    parameters = [*method.args.posonlyargs, *method.args.args, *method.args.kwonlyargs][1:]
    return (
        len(varying) != 1
        or any(isinstance(argument, ast.Starred) for argument in call.args)
        or not all(parameter.arg.endswith("_id") for parameter in parameters)
    )


def _bulk_names(name: str) -> frozenset[str]:
    verb, separator, rest = name.partition("_")
    return frozenset(
        {
            f"{name}_many",
            f"{name}s",
            f"{name}es",
            f"{name}_batch",
            f"bulk_{name}",
            f"{name}_by_ids",
            f"{verb}_many{separator}{rest}",
        }
    )


def _local_ancestry(declaration: ast.ClassDef, tree: ast.Module, imports: ImportIndex) -> list[ast.ClassDef]:
    rebound = module_rebindings(tree)
    classes = {node.name: node for node in tree.body if isinstance(node, ast.ClassDef) and node.name not in rebound}
    seen: set[ast.ClassDef] = set()
    ancestry: list[ast.ClassDef] = []
    pending = [declaration]
    while pending:
        owner = pending.pop()
        if owner in seen:
            continue
        if owner.keywords or owner.decorator_list or classes.get(owner.name) is not owner:
            return []
        seen.add(owner)
        ancestry.append(owner)
        if (parents := _local_parents(owner, classes, imports)) is None:
            return []
        pending.extend(reversed(parents))
    return ancestry


def _local_parents(
    owner: ast.ClassDef, classes: Mapping[str, ast.ClassDef], imports: ImportIndex
) -> list[ast.ClassDef] | None:
    parents: list[ast.ClassDef] = []
    for base in owner.bases:
        target = base.value if isinstance(base, ast.Subscript) else base
        if imports.resolved_qualified_name(target) in _MARKER_BASES or (
            isinstance(target, ast.Name) and target.id == "object" and imports.builtin_is_unshadowed("object")
        ):
            continue
        parent = classes.get(target.id) if isinstance(target, ast.Name) else None
        if parent is None or parent.lineno >= owner.lineno:
            return None
        parents.append(parent)
    return parents


def _is_async_singleton(owner: ast.ClassDef, name: str, imports: ImportIndex) -> bool:
    method = methods(owner).get(name)
    if (
        not isinstance(method, ast.AsyncFunctionDef)
        or method.args.vararg
        or method.args.kwarg
        or any(
            decorator_name(decorator, method, owner, imports) not in _METHOD_DECORATORS
            for decorator in method.decorator_list
        )
    ):
        return False
    positional = [*method.args.posonlyargs, *method.args.args]
    if not positional or positional[0].arg != "self":
        return False
    return all(
        collection_item(parameter.annotation, imports) is None
        for parameter in (*positional[1:], *method.args.kwonlyargs)
    )


def _bounded(iterable: ast.expr, owners: StoreOwners, depth: int = 0) -> bool:
    if depth >= _MAX_ITERABLE_DEPTH:
        return False
    if known_single_iteration(iterable):
        return True
    match iterable:
        case ast.List(elts=items) | ast.Tuple(elts=items) | ast.Set(elts=items):
            return not any(isinstance(item, ast.Starred) for item in items)
        case ast.Dict(keys=keys):
            return None not in keys
        case ast.IfExp(body=left, orelse=right):
            return _bounded(left, owners, depth + 1) and _bounded(right, owners, depth + 1)
        case ast.Call():
            return _bounded_call(iterable, owners, depth)
        case ast.Name(id=name):
            if name.lstrip("_").isupper():
                return True
            binding = owners.provenance.binding(name, iterable)
            if isinstance(binding, ast.ClassDef | ast.alias):
                return name[:1].isupper()
            value = _stable_local_iterable(name, binding, owners)
            return value is not None and _bounded(value, owners, depth + 1)
        case _:
            return False


def _bounded_call(call: ast.Call, owners: StoreOwners, depth: int) -> bool:
    match call.func:
        case ast.Name(id=name) if owners.provenance.runtime_binding(name, call.func) is None:
            if name == "range":
                return all(
                    isinstance(argument, ast.Constant)
                    or (isinstance(argument, ast.Name) and argument.id.lstrip("_").isupper())
                    for argument in call.args
                )
            if name in _ITERABLE_WRAPPERS and call.args:
                return _bounded(call.args[0], owners, depth + 1)
        case ast.Attribute(attr="items" | "values" | "keys", value=value) if not call.args and not call.keywords:
            return _bounded(value, owners, depth + 1)
        case _:
            pass
    return False


def _stable_local_iterable(name: str, binding: ast.AST | None, owners: StoreOwners) -> ast.expr | None:
    if not isinstance(binding, ast.Name) or owners.provenance.bindings.get(owners.provenance.scope(binding), {}).get(
        name
    ) != (binding,):
        return None
    for read in owners.provenance.binding_reads(name, binding):
        match owners.context.parents.get(read):
            case ast.Attribute(value=value, attr=attr) if value is read and attr in _GROWING_METHODS:
                return None
            case ast.Subscript(value=value, ctx=ast.Store() | ast.Del()) if value is read:
                return None
            case _:
                pass
    match owners.context.parents.get(binding):
        case ast.Assign(targets=[target], value=value) | ast.AnnAssign(target=target, value=value) if target is binding:
            return value
        case _:
            return None


def _loop_carried(candidate: _RepeatedCall, arguments: Sequence[ast.expr]) -> bool:
    loop = candidate.loop
    if loop is None:
        return False
    written = scope_bound_names(loop.body)
    initialized = assignment_names(loop.target)
    names = _loaded_names(arguments)
    if not initialized.isdisjoint(written & names):
        return True
    if written.isdisjoint(names):
        return False
    for statement in loop.body:
        if ast_position(statement, missing=-1) >= ast_position(candidate.call, missing=-1):
            break
        match statement:
            case ast.Assign(targets=[target], value=value) | ast.AnnAssign(target=target, value=ast.expr() as value):
                if isinstance(target, ast.Name) and _loaded_names([value]).isdisjoint(written - initialized):
                    initialized.add(target.id)
            case _:
                pass
    return not names.isdisjoint(written - initialized)


def _loaded_names(expressions: Iterable[ast.expr]) -> set[str]:
    return {
        node.id
        for expression in expressions
        for node in own_nodes(expression)
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
    }
