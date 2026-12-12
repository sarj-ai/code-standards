import ast
from typing import TYPE_CHECKING, ClassVar, Final, final, override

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
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._binding_inventory import BindingInventory


_MUTATING_METHODS: Final = frozenset(
    {
        "add",
        "append",
        "appendleft",
        "clear",
        "difference_update",
        "discard",
        "extend",
        "extendleft",
        "insert",
        "intersection_update",
        "pop",
        "popitem",
        "popleft",
        "remove",
        "reverse",
        "setdefault",
        "sort",
        "symmetric_difference_update",
        "update",
    }
)
_EMPTY_BUILTIN_CONTAINERS: Final = frozenset({"dict", "list", "set"})
_COLLECTIONS_SOURCES: Final = frozenset({"collections"})
_MUTABLE_COLLECTIONS: Final = frozenset({"Counter", "OrderedDict", "defaultdict", "deque"})

_BAD_GLOBAL = """\
_active_client: object | None = None


def configure(client: object) -> None:
    global _active_client
    _active_client = client
"""

_GOOD_OWNER = """\
class ClientRegistry:
    def __init__(self, client: object) -> None:
        self._client = client
"""

_BAD_CONTAINER = """\
_cache: dict[str, str] = {}


def remember(key: str, value: str) -> None:
    _cache[key] = value
"""

_GOOD_CONTAINER = """\
class ResponseCache:
    def __init__(self) -> None:
        self._entries: dict[str, str] = {}

    def remember(self, key: str, value: str) -> None:
        self._entries[key] = value
"""


@final
class NoMutableModuleState(Rule):
    id = "no-mutable-module-state"
    code = "SARJ733"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Disallow global statements and mutated module-level containers.",
        rationale=(
            "`global` statements and module-level mutable containers (`dict`, `list`, `set`, `defaultdict`) "
            "create hidden process-wide mutable state that leaks across requests, tasks, and tests, and can "
            "grow without bound."
        ),
        remediation=(
            "Pass state explicitly as parameters or own it on an injected stateful collaborator with an explicit "
            "lifecycle and size bound. For object-lifetime caches that must stay module-scoped, use "
            "`weakref.WeakKeyDictionary`, `WeakValueDictionary`, or `functools.lru_cache`."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reports `global` statements and module-level empty mutable containers (`{}`, `[]`, `dict()`, `list()`, `set()`, `defaultdict(...)`, `deque()`, `Counter()`, `OrderedDict()`) that are mutated inside functions or methods in the same module.",
            "Exempts `weakref.WeakKeyDictionary`, `WeakValueDictionary`, and `WeakSet`, as well as module-level containers never mutated inside functions (non-empty module constants are owned by `SARJ096`).",
            "Skips names shadowed by a local binding or parameter in the mutating function. Tests, test support, and generated files are excluded.",
        ),
        examples={
            "global-statement": RuleExample(
                scenario="global-statement",
                title="A function rebinds module-level state via global",
                outcome=ExampleOutcome.MATCH,
                files={"app/client.py": _BAD_GLOBAL},
                focus_path="app/client.py",
                expected_count=1,
                public=True,
            ),
            "injected-state-owner": RuleExample(
                scenario="global-statement",
                title="A dedicated collaborator owns the state explicitly",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/client.py": _GOOD_OWNER},
                focus_path="app/client.py",
                expected_count=0,
                public=True,
            ),
            "mutated-module-dict": RuleExample(
                scenario="module-container",
                title="A module-level dictionary is mutated from a function",
                outcome=ExampleOutcome.MATCH,
                files={"app/cache.py": _BAD_CONTAINER},
                focus_path="app/cache.py",
                expected_count=1,
                public=True,
            ),
            "instance-owned-dict": RuleExample(
                scenario="module-container",
                title="An instance owns the mutable dictionary",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/cache.py": _GOOD_CONTAINER},
                focus_path="app/cache.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.tree is None
            or context.generated
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        diagnostics: list[Diagnostic] = []

        for node in context.nodes(ast.Global):
            if context.suppressions.is_suppressed(node.lineno, self.code):
                continue
            names = ", ".join(node.names)
            diagnostics.append(
                Diagnostic(
                    path=context.path,
                    line=node.lineno,
                    col=node.col_offset + 1,
                    code=self.code,
                    severity=Severity.WARNING,
                    message=(
                        f"`global {names}` mutates hidden module-level state; pass state explicitly or own it on "
                        "an injected stateful collaborator."
                    ),
                )
            )

        containers = _module_empty_containers(context)
        if containers:
            mutated = _mutated_module_containers(containers, context)
            for name, statement in containers.items():
                if name not in mutated or context.suppressions.is_suppressed(statement.lineno, self.code):
                    continue
                diagnostics.append(
                    Diagnostic(
                        path=context.path,
                        line=statement.lineno,
                        col=statement.col_offset + 1,
                        code=self.code,
                        severity=Severity.WARNING,
                        message=(
                            f"Module-level mutable container `{name}` is mutated inside functions; own this state "
                            "on an injected collaborator or use a bounded/weak cache."
                        ),
                    )
                )

        return sorted(diagnostics, key=lambda item: (item.line, item.col))


def _module_empty_containers(context: PythonFileContext) -> dict[str, ast.stmt]:
    tree = context.tree
    if tree is None:
        return {}
    containers: dict[str, ast.stmt] = {}
    for statement in tree.body:
        match statement:
            case ast.Assign(targets=[ast.Name(id=name)], value=value) if _is_empty_mutable_container(value, context):
                containers[name] = statement
            case ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value) if _is_empty_mutable_container(
                value, context
            ):
                containers[name] = statement
            case _:
                continue
    return containers


def _is_empty_mutable_container(value: ast.expr, context: PythonFileContext) -> bool:
    match value:
        case ast.Dict(keys=[]) | ast.List(elts=[]):
            return True
        case ast.Call(func=ast.Name(id=builtin), args=[], keywords=[]) if (
            builtin in _EMPTY_BUILTIN_CONTAINERS and context.imports.builtin_is_unshadowed(builtin)
        ):
            return True
        case ast.Call(func=func):
            symbol = context.module_imports.resolved_symbol(func, sources=_COLLECTIONS_SOURCES)
            if symbol == "defaultdict":
                return True
            return symbol in _MUTABLE_COLLECTIONS and not value.args and not value.keywords
        case _:
            return False


def _mutated_module_containers(containers: dict[str, ast.stmt], context: PythonFileContext) -> frozenset[str]:
    names = frozenset(containers)
    mutated: set[str] = set()
    inventory = context.binding_inventory

    for fn in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
        for node in ast.walk(fn):
            candidate = _mutation_root_name(node)
            if candidate is None or candidate.id not in names:
                continue
            if _resolves_to_module(candidate, inventory):
                mutated.add(candidate.id)
    return frozenset(mutated)


def _mutation_root_name(node: ast.AST) -> ast.Name | None:
    match node:
        case ast.Subscript(value=value, ctx=ast.Store() | ast.Del()):
            return _subscript_root(value)
        case ast.Call(func=ast.Attribute(value=value, attr=method)) if method in _MUTATING_METHODS:
            return _subscript_root(value)
        case _:
            return None


def _subscript_root(expr: ast.expr) -> ast.Name | None:
    current = expr
    while isinstance(current, ast.Subscript):
        current = current.value
    return current if isinstance(current, ast.Name) else None


def _resolves_to_module(node: ast.Name, inventory: BindingInventory) -> bool:
    scope = inventory.scope(node)
    while scope is not None and not isinstance(scope, ast.Module):
        if not isinstance(scope, ast.ClassDef) and node.id in inventory.bindings.get(scope, {}):
            return False
        scope = inventory.scope(scope)
    return isinstance(scope, ast.Module)
