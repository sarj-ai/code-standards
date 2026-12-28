import ast
from collections.abc import Mapping, Sequence, Set as AbstractSet
from dataclasses import dataclass
from functools import cached_property
import re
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
from sarj_python_lint.rules._annotation_semantics import module_rebindings
from sarj_python_lint.rules._ast_index import children as child_nodes
from sarj_python_lint.rules._ast_names import argument_names, assignment_names
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_MUTATING_METHODS: Final = frozenset(
    {
        "__delitem__",
        "__setitem__",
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
        "move_to_end",
        "pop",
        "popitem",
        "popleft",
        "remove",
        "reverse",
        "rotate",
        "setdefault",
        "sort",
        "subtract",
        "symmetric_difference_update",
        "update",
    }
)
_BUILTIN_CONTAINERS: Final = frozenset({"bytearray", "dict", "list", "set"})
_COLLECTIONS_SOURCES: Final = frozenset({"collections"})
_MUTABLE_COLLECTIONS: Final = frozenset({"Counter", "OrderedDict", "defaultdict", "deque"})
_CALLABLE_TOKEN_RE: Final = re.compile(r"\b(?:def|lambda)\b")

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

_BAD_INITIALIZED_CONTAINER = """\
_overrides: dict[str, str] = {"mode": "default"}


def set_mode(mode: str) -> None:
    _overrides["mode"] = mode
"""

_GOOD_READONLY_CONTAINER = """\
from typing import Final

_DEFAULTS: Final[dict[str, str]] = {"mode": "default"}


def current_mode(key: str) -> str:
    return _DEFAULTS.get(key, "default")
"""


type _Binding = ast.Assign | ast.AnnAssign
type _ScopeNode = (
    ast.FunctionDef
    | ast.AsyncFunctionDef
    | ast.Lambda
    | ast.ClassDef
    | ast.ListComp
    | ast.SetComp
    | ast.DictComp
    | ast.GeneratorExp
)


@final
@dataclass(frozen=True, slots=True)
class _ScopeBindings:
    locals: frozenset[str]
    globals: frozenset[str]


@final
class NoMutableModuleState(Rule):
    id = "no-mutable-module-state"
    code = "SARJ733"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Disallow module-level mutable containers that are mutated inside callables.",
        rationale=(
            "Mutating module-level containers (`dict`, `list`, `set`, `bytearray`, `defaultdict`, `deque`, "
            "`Counter`, `OrderedDict`) inside functions, methods, or lambdas creates hidden process-wide mutable "
            "state that leaks across requests, tasks, and tests, and can grow without bound."
        ),
        remediation=(
            "Pass state explicitly as parameters or own it on an injected stateful collaborator with an explicit "
            "lifecycle and size bound. For object-lifetime caches that must stay module-scoped, use "
            "`weakref.WeakKeyDictionary`, `WeakValueDictionary`, `WeakSet`, or `functools.lru_cache`."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reports direct module-level assignments and annotated assignments to mutable builtin or `collections` containers (`dict`, `list`, `set`, `bytearray`, `defaultdict`, `deque`, `Counter`, `OrderedDict`, literals, comprehensions, and parameterized constructors) that are mutated inside functions, methods, or lambdas in the same module.",
            "Ruff `PLW0602`, `PLW0603`, and `PLW0604` own the separate `global`-statement ban; this rule does not duplicate them.",
            "Exempts `weakref.WeakKeyDictionary`, `WeakValueDictionary`, and `WeakSet`, as well as module-level containers never mutated inside callables (unmutated uppercase module constants are owned by `SARJ096`).",
            "Skips names shadowed by a local binding, parameter, or enclosing callable scope (unless explicitly targeted with `global`). Tests, test support, and generated files are excluded.",
        ),
        examples={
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
            "mutated-initialized-dict": RuleExample(
                scenario="initialized-container",
                title="A pre-populated module dictionary is mutated from a function",
                outcome=ExampleOutcome.MATCH,
                files={"app/config.py": _BAD_INITIALIZED_CONTAINER},
                focus_path="app/config.py",
                expected_count=1,
                public=True,
            ),
            "readonly-module-dict": RuleExample(
                scenario="initialized-container",
                title="A module-level dictionary is only read from a function",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/config.py": _GOOD_READONLY_CONTAINER},
                focus_path="app/config.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if is_test_path(context.path) or is_test_support_path(context.path):
            return []
        source = context.source
        if _CALLABLE_TOKEN_RE.search(source) is None:
            return []
        tree = context.tree
        if tree is None:
            return []
        containers = _module_mutable_containers(tree, context, source)
        if not containers:
            return []
        candidates = {
            name: statement for name, statement in containers.items() if not name.isascii() or source.count(name) > 1
        }
        if not candidates or context.generated:
            return []
        visitor = _MutationVisitor(candidates, context)
        visitor.visit(tree)
        return [
            Diagnostic(
                path=context.path,
                line=statement.lineno,
                col=statement.col_offset + 1,
                code=self.code,
                severity=Severity.ERROR,
                message=(
                    f"Module-level mutable container `{name}` is mutated inside a callable; own this state "
                    "on an injected collaborator or use a bounded/weak cache."
                ),
            )
            for name, statement in candidates.items()
            if name in visitor.mutated and not context.suppressions.is_suppressed(statement.lineno, self.code)
        ]


def _module_mutable_containers(tree: ast.Module, context: PythonFileContext, source: str) -> dict[str, _Binding]:
    has_collections_token = any(token in source for token in _MUTABLE_COLLECTIONS)
    containers: dict[str, _Binding] = {}
    for statement in tree.body:
        match statement:
            case ast.Assign(targets=targets, value=value) if _is_mutable_container(
                value, context, has_collections_token=has_collections_token
            ):
                for target in targets:
                    match target:
                        case ast.Name(id=name):
                            containers[name] = statement
                        case _:
                            continue
            case ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value) if _is_mutable_container(
                value, context, has_collections_token=has_collections_token
            ):
                containers[name] = statement
            case _:
                continue
    return containers


def _is_mutable_container(value: ast.expr, context: PythonFileContext, *, has_collections_token: bool) -> bool:
    match value:
        case ast.Dict() | ast.DictComp() | ast.List() | ast.ListComp() | ast.Set() | ast.SetComp():
            return True
        case ast.Call(func=ast.Subscript(value=base)) | ast.Call(func=base):
            match base:
                case ast.Name(id=builtin) if builtin in _BUILTIN_CONTAINERS:
                    return context.module_imports.builtin_is_unshadowed(builtin)
                case _:
                    if not has_collections_token:
                        return False
                    return (
                        context.module_imports.resolved_symbol(base, sources=_COLLECTIONS_SOURCES)
                        in _MUTABLE_COLLECTIONS
                    )
        case _:
            return False


@final
class _MutationVisitor(ast.NodeVisitor):
    def __init__(self, targets: Mapping[str, _Binding], context: PythonFileContext) -> None:
        self._context = context
        self._targets = targets
        self.mutated: set[str] = set()
        self._fn_scopes: list[_ScopeNode] = []
        self._class_scope: ast.ClassDef | None = None
        self._bindings_cache: dict[int, _ScopeBindings] = {}

    @override
    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_function(node)

    @override
    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_function(node)

    @override
    def visit_Lambda(self, node: ast.Lambda) -> None:
        if len(self.mutated) == len(self._targets):
            return
        for default in node.args.defaults:
            self.visit(default)
        for default in node.args.kw_defaults:
            if default is not None:
                self.visit(default)
        prev_class_scope = self._class_scope
        self._class_scope = None
        self._fn_scopes.append(node)
        self.visit(node.body)
        self._fn_scopes.pop()
        self._class_scope = prev_class_scope

    @override
    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        if len(self.mutated) == len(self._targets):
            return
        for decorator in node.decorator_list:
            self.visit(decorator)
        for base in node.bases:
            self.visit(base)
        for keyword in node.keywords:
            self.visit(keyword.value)
        prev_class_scope = self._class_scope
        self._class_scope = node if self._fn_scopes else None
        for statement in node.body:
            if len(self.mutated) == len(self._targets):
                break
            self.visit(statement)
        self._class_scope = prev_class_scope

    @override
    def visit_ListComp(self, node: ast.ListComp) -> None:
        self._visit_comprehension(node, node.generators, (node.elt,))

    @override
    def visit_SetComp(self, node: ast.SetComp) -> None:
        self._visit_comprehension(node, node.generators, (node.elt,))

    @override
    def visit_DictComp(self, node: ast.DictComp) -> None:
        self._visit_comprehension(node, node.generators, (node.key, node.value))

    @override
    def visit_GeneratorExp(self, node: ast.GeneratorExp) -> None:
        self._visit_comprehension(node, node.generators, (node.elt,))

    @override
    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        if self._fn_scopes and isinstance(node.target, ast.Subscript):
            self._record_root(node.target)
        self.generic_visit(node)

    @override
    def visit_Subscript(self, node: ast.Subscript) -> None:
        if self._fn_scopes and isinstance(node.ctx, (ast.Store, ast.Del)):
            self._record_root(node.value)
        self.generic_visit(node)

    @override
    def visit_Call(self, node: ast.Call) -> None:
        if self._fn_scopes and isinstance(node.func, ast.Attribute) and node.func.attr in _MUTATING_METHODS:
            self._record_root(node.func.value)
        self.generic_visit(node)

    def _visit_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        if len(self.mutated) == len(self._targets):
            return
        for decorator in node.decorator_list:
            self.visit(decorator)
        for default in node.args.defaults:
            self.visit(default)
        for default in node.args.kw_defaults:
            if default is not None:
                self.visit(default)
        prev_class_scope = self._class_scope
        self._class_scope = None
        self._fn_scopes.append(node)
        for statement in node.body:
            if len(self.mutated) == len(self._targets):
                break
            self.visit(statement)
        self._fn_scopes.pop()
        self._class_scope = prev_class_scope

    def _visit_comprehension(
        self,
        node: ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp,
        generators: Sequence[ast.comprehension],
        outputs: tuple[ast.expr, ...],
    ) -> None:
        if len(self.mutated) == len(self._targets):
            return
        if not self._fn_scopes:
            self.generic_visit(node)
            return
        if generators:
            self.visit(generators[0].iter)
        self._fn_scopes.append(node)
        for index, generator in enumerate(generators):
            if index > 0:
                self.visit(generator.iter)
            for condition in generator.ifs:
                self.visit(condition)
        for output in outputs:
            self.visit(output)
        self._fn_scopes.pop()

    def _record_root(self, expr: ast.expr) -> None:
        current = expr
        only_slices = isinstance(current, ast.Subscript)
        while isinstance(current, ast.Subscript):
            only_slices = only_slices and isinstance(current.slice, ast.Slice)
            current = current.value
        match current:
            case ast.Name(id=name) if self._is_module_ref(name):
                if only_slices and name in self._copied_slices:
                    return
                self.mutated.add(name)
            case _:
                pass

    @cached_property
    def _copied_slices(self) -> frozenset[str]:
        tree = self._context.tree
        if tree is None or self._context.has_wildcard_import:
            return frozenset()
        rebound = module_rebindings(tree)
        for declaration in self._context.nodes(ast.Global):
            rebound.update(declaration.names)
        return frozenset(
            name for name, binding in self._targets.items() if name not in rebound and _slicing_copies(binding.value)
        )

    def _is_module_ref(self, name: str) -> bool:
        if not self._fn_scopes or name not in self._targets or name in self.mutated:
            return False
        if self._class_scope is not None:
            class_bindings = self._scope_bindings(self._class_scope)
            if name in class_bindings.globals:
                return True
            if name in class_bindings.locals:
                return False
        for scope_node in reversed(self._fn_scopes):
            bindings = self._scope_bindings(scope_node)
            if name in bindings.globals:
                return True
            if name in bindings.locals:
                return False
        return True

    def _scope_bindings(self, scope_node: _ScopeNode) -> _ScopeBindings:
        key = id(scope_node)
        if (cached := self._bindings_cache.get(key)) is not None:
            return cached
        bindings = _build_scope_bindings(scope_node)
        self._bindings_cache[key] = bindings
        return bindings


def _slicing_copies(initializer: ast.expr | None) -> bool:
    match initializer:
        case ast.List() | ast.ListComp():
            return True
        case ast.Call(func=ast.Subscript(value=base)) | ast.Call(func=base):
            return isinstance(base, ast.Name) and base.id in {"list", "bytearray"}
        case _:
            return False


def _build_scope_bindings(scope_node: _ScopeNode) -> _ScopeBindings:
    match scope_node:
        case ast.FunctionDef() | ast.AsyncFunctionDef():
            return _collect_scope_bindings(scope_node.body, initial_locals=argument_names(scope_node.args))
        case ast.Lambda(args=args):
            return _ScopeBindings(locals=frozenset(argument_names(args)), globals=frozenset())
        case ast.ClassDef(body=body):
            return _collect_scope_bindings(body)
        case (
            ast.ListComp(generators=generators)
            | ast.SetComp(generators=generators)
            | ast.DictComp(generators=generators)
            | ast.GeneratorExp(generators=generators)
        ):
            comp_locals: set[str] = set()
            for generator in generators:
                comp_locals.update(assignment_names(generator.target))
            return _ScopeBindings(locals=frozenset(comp_locals), globals=frozenset())


def _collect_scope_bindings(
    body: Sequence[ast.stmt], *, initial_locals: AbstractSet[str] | None = None
) -> _ScopeBindings:
    locals_: set[str] = set(initial_locals) if initial_locals is not None else set()
    globals_: set[str] = set()
    stack: list[ast.AST] = list(body)
    while stack:
        current = stack.pop()
        match current:
            case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
                locals_.add(name)
            case ast.Lambda():
                continue
            case ast.Global(names=names):
                globals_.update(names)
            case ast.Import() | ast.ImportFrom():
                _collect_import_names(current, locals_)
            case ast.ListComp() | ast.SetComp() | ast.DictComp() | ast.GeneratorExp():
                _collect_walrus_targets(current, locals_)
            case ast.Name(id=name, ctx=ast.Store() | ast.Del()):
                locals_.add(name)
            case (
                ast.ExceptHandler(name=str() as name)
                | ast.MatchAs(name=str() as name)
                | ast.MatchStar(name=str() as name)
                | ast.MatchMapping(rest=str() as name)
            ):
                locals_.add(name)
                stack.extend(child_nodes(current))
            case _:
                stack.extend(child_nodes(current))
    return _ScopeBindings(locals=frozenset(locals_ - globals_), globals=frozenset(globals_))


def _collect_import_names(node: ast.Import | ast.ImportFrom, locals_: set[str]) -> None:
    match node:
        case ast.Import(names=names):
            locals_.update(alias.asname or alias.name.partition(".")[0] for alias in names)
        case ast.ImportFrom(names=names):
            locals_.update(alias.asname or alias.name for alias in names if alias.name != "*")


def _collect_walrus_targets(root: ast.AST, locals_: set[str]) -> None:
    stack: list[ast.AST] = list(child_nodes(root))
    while stack:
        current = stack.pop()
        match current:
            case ast.Lambda():
                continue
            case ast.NamedExpr(target=ast.Name(id=name)):
                locals_.add(name)
                stack.extend(child_nodes(current))
            case _:
                stack.extend(child_nodes(current))
