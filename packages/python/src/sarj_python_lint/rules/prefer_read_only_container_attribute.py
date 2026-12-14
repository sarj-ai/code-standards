import ast
from dataclasses import dataclass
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
from sarj_python_lint.rules._paths import is_generated, is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


_TYPING_MODULES: Final = frozenset({"typing", "typing_extensions"})
_CONTAINERS: Final[Mapping[str, str]] = {
    "dict": "dict",
    "Dict": "dict",
    "list": "list",
    "List": "list",
    "set": "set",
    "Set": "set",
}
_READ_ONLY: Final[Mapping[str, str]] = {"dict": "Mapping[K, V]", "list": "Sequence[T]", "set": "AbstractSet[T]"}
_DISPLAYS: Final[Mapping[type[ast.expr], str]] = {
    ast.Dict: "dict",
    ast.DictComp: "dict",
    ast.List: "list",
    ast.ListComp: "list",
    ast.Set: "set",
    ast.SetComp: "set",
}
_READ_METHODS: Final = frozenset(
    {
        "copy",
        "count",
        "difference",
        "get",
        "index",
        "intersection",
        "isdisjoint",
        "issubset",
        "issuperset",
        "items",
        "keys",
        "symmetric_difference",
        "union",
        "values",
    }
)
_COPYING_METHODS: Final = frozenset({"extend", "join", "update"})
_READING_CALLS: Final = frozenset(
    {
        "all",
        "any",
        "bool",
        "dict",
        "enumerate",
        "frozenset",
        "iter",
        "len",
        "list",
        "max",
        "min",
        "reversed",
        "set",
        "sorted",
        "sum",
        "tuple",
        "zip",
    }
)
_READ_ONLY_RETURNS: Final = frozenset({"AbstractSet", "Collection", "Iterable", "Mapping", "Sequence"})

_BAD = """\
class Router:
    def __init__(self, routes: list[tuple[str, str]]) -> None:
        self._routes: dict[str, str] = dict(routes)

    def target(self, path: str) -> str | None:
        return self._routes.get(path)
"""
_GOOD = """\
from collections.abc import Mapping


class Router:
    def __init__(self, routes: list[tuple[str, str]]) -> None:
        self._routes: Mapping[str, str] = dict(routes)

    def target(self, path: str) -> str | None:
        return self._routes.get(path)
"""


@final
class PreferReadOnlyContainerAttribute(ProjectRule):
    id = "prefer-read-only-container-attribute"
    code = "SARJ746"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Type a private list/dict/set attribute that is built in __init__ and only read as read-only.",
        rationale=(
            "A private container that `__init__` builds once and every later method only reads is a fixed table "
            "for the object's lifetime. Typed as `dict`, `list` or `set` it still accepts in-place writes, so a "
            "later edit can change it for every caller without the type checker noticing. `Mapping`, `Sequence` "
            "or `AbstractSet` (or a tuple or frozenset) states the contract at no runtime cost."
        ),
        remediation=(
            "Annotate the attribute `Mapping[K, V]`, `Sequence[T]` or `AbstractSet[T]` (from `collections.abc`), "
            "or store a tuple or frozenset. Keep the concrete type when code needs the mutable API."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports `self._name = ...` in a production class's `__init__` when the value is a list, dict or "
                "set display or comprehension, a `list(...)`/`dict(...)`/`set(...)` call, or is annotated (there "
                "or in the class body) as `list`, `dict` or `set`, and `__init__` holds the only store."
            ),
            (
                "Uses are matched by attribute name in the declaring module and in every indexed first-party "
                "module (tests included) that mentions the owning class by name, so a write from a subclass that "
                "only names an intermediate base is not seen. Any other store or `del`, a mutating method, a subscript write, an augmented assignment, passing it to "
                "a call that is not a known read (`len`, `sorted`, `dict`, `str.join`, `list.extend`, ...), "
                "binding it to another name or returning it keeps the rule silent. Returning it from a function "
                "annotated `Mapping`, `Sequence`, `AbstractSet`, `Collection` or `Iterable` counts as a read."
            ),
            (
                "`defaultdict`, `Counter`, `OrderedDict` and `deque` values are not reported: a `defaultdict` "
                "lookup inserts. Dunder and public attributes and attributes never read are not reported."
            ),
            "Tests, test support and generated files are not reported. No autofix: the import must be added.",
        ),
        examples={
            "read-only-route-table": RuleExample(
                title="A route table built in __init__ is declared as a dict but only read",
                outcome=ExampleOutcome.MATCH,
                files={"router.py": _BAD},
                focus_path="router.py",
                expected_count=1,
                public=True,
            ),
            "mapping-route-table": RuleExample(
                title="The route table is declared as a read-only Mapping",
                outcome=ExampleOutcome.NO_MATCH,
                files={"router.py": _GOOD},
                focus_path="router.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    def __init__(self) -> None:
        self._units: dict[Path | None, tuple[SourceUnit, ...]] = {}

    @override
    def prepare(self, indexes: ProjectIndexSet) -> None:
        super().prepare(indexes)
        self._units.clear()

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        tree = context.tree
        if tree is None or not _production(context.path, context.source):
            return []
        declared = _declared(tree)
        if not declared:
            return []
        names = frozenset(attribute.name for attribute in declared)
        written = _written_names([tree], names, declarations=1)
        read = _loaded_names(tree, names)
        return [
            self._diagnostic(context, attribute)
            for attribute in declared
            if attribute.name not in written
            and attribute.name in read
            and not self._written_elsewhere(context, attribute)
            and not context.suppressions.is_suppressed(attribute.node.lineno, self.code)
        ]

    def _diagnostic(self, context: PythonFileContext, attribute: _Attribute) -> Diagnostic:
        return Diagnostic(
            path=context.path,
            line=attribute.node.lineno,
            col=attribute.node.col_offset + 1,
            code=self.code,
            severity=Severity.WARNING,
            message=(
                f"`{attribute.owner}.{attribute.name}` is a {attribute.kind} built in `__init__` and only read "
                f"afterwards; annotate it `{_READ_ONLY[attribute.kind]}` (or store a tuple/frozenset) so the "
                "type checker rejects in-place writes."
            ),
        )

    def _written_elsewhere(self, context: PythonFileContext, attribute: _Attribute) -> bool:
        project = self.project_indexes
        if project is None:
            return False
        root = context.session.first_party.project_root(context.path)
        if root not in self._units:
            self._units[root] = tuple(
                unit
                for unit in project.source_units
                if unit.tree is not None and (root is None or root in unit.path.parents)
            )
        own = context.path.resolve()
        trees = [
            unit.tree
            for unit in self._units[root]
            if unit.tree is not None
            and attribute.owner in unit.source
            and attribute.name in unit.source
            and unit.path.resolve() != own
        ]
        return attribute.name in _written_names(trees, frozenset({attribute.name}), declarations=0)


@dataclass(frozen=True, slots=True)
class _Attribute:
    node: ast.Assign | ast.AnnAssign
    owner: str
    name: str
    kind: str


def _production(path: Path, source: str) -> bool:
    return not (path.suffix == ".pyi" or is_test_path(path) or is_test_support_path(path) or is_generated(path, source))


def _declared(tree: ast.Module) -> list[_Attribute]:
    return [
        attribute
        for owner in ast.walk(tree)
        if isinstance(owner, ast.ClassDef)
        for attribute in _class_attributes(owner)
    ]


def _class_attributes(owner: ast.ClassDef) -> list[_Attribute]:
    init = _init_method(owner)
    if init is None or not init.args.args:
        return []
    receiver = init.args.args[0].arg
    body_kinds = {
        node.target.id: _annotation_kind(node.annotation)
        for node in owner.body
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
    }
    stores = (_container_store(node, owner.name, receiver, body_kinds) for node in _statements(init.body))
    return [store for store in stores if store is not None]


def _init_method(owner: ast.ClassDef) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    return next(
        (
            node
            for node in owner.body
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == "__init__"
        ),
        None,
    )


def _container_store(
    node: ast.stmt, owner: str, receiver: str, body_kinds: Mapping[str, str | None]
) -> _Attribute | None:
    match node:
        case ast.AnnAssign(target=ast.Attribute(value=ast.Name(id=name), attr=attribute), value=ast.expr() as value):
            kind = _annotation_kind(node.annotation)
        case ast.Assign(targets=[ast.Attribute(value=ast.Name(id=name), attr=attribute)], value=value):
            kind = body_kinds[attribute] if attribute in body_kinds else _value_kind(value)
        case _:
            return None
    if name != receiver or kind is None or not _private(attribute) or _special_value(value):
        return None
    return _Attribute(node, owner, attribute, kind)


def _statements(body: Iterable[ast.stmt]) -> Iterable[ast.stmt]:
    for statement in body:
        yield statement
        yield from _statements(_nested(statement))


def _nested(statement: ast.stmt) -> list[ast.stmt]:
    match statement:
        case (
            ast.If(body=body, orelse=orelse)
            | ast.For(body=body, orelse=orelse)
            | ast.While(body=body, orelse=orelse)
            | ast.AsyncFor(body=body, orelse=orelse)
        ):
            return [*body, *orelse]
        case ast.With(body=body) | ast.AsyncWith(body=body):
            return body
        case (
            ast.Try(body=body, handlers=handlers, orelse=orelse, finalbody=final)
            | ast.TryStar(body=body, handlers=handlers, orelse=orelse, finalbody=final)
        ):
            return [*body, *(item for handler in handlers for item in handler.body), *orelse, *final]
        case _:
            return []


def _private(name: str) -> bool:
    return name.startswith("_") and not name.startswith("__")


def _annotation_kind(annotation: ast.expr) -> str | None:
    match annotation:
        case ast.Subscript(value=ast.Name(id="Final") | ast.Attribute(attr="Final"), slice=inner):
            return _annotation_kind(inner)
        case ast.Subscript(value=base) | base:
            pass
    match base:
        case ast.Name(id=name) if name in _CONTAINERS:
            return _CONTAINERS[name]
        case ast.Attribute(value=ast.Name(id=module), attr=name) if module in _TYPING_MODULES and name in _CONTAINERS:
            return _CONTAINERS[name]
        case _:
            return None


def _value_kind(value: ast.expr) -> str | None:
    match value:
        case ast.Call(func=ast.Name(id="dict" | "list" | "set" as name)):
            return name
        case _:
            return _DISPLAYS.get(type(value))


def _special_value(value: ast.expr | None) -> bool:
    match value:
        case ast.Call(func=ast.Name(id=name) | ast.Attribute(attr=name)):
            return name in {"defaultdict", "Counter", "OrderedDict", "deque"}
        case _:
            return False


def _loaded_names(tree: ast.Module, names: frozenset[str]) -> frozenset[str]:
    return frozenset(
        node.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load) and node.attr in names
    )


def _written_names(trees: Iterable[ast.Module], candidates: frozenset[str], *, declarations: int) -> frozenset[str]:
    written: set[str] = set()
    stores: dict[str, int] = {}
    for tree in trees if candidates else ():
        _collect_uses(tree, candidates, written, stores)
    written.update(name for name, count in stores.items() if count > declarations)
    return frozenset(written)


def _collect_uses(tree: ast.Module, candidates: frozenset[str], written: set[str], stores: dict[str, int]) -> None:
    parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Attribute) or node.attr not in candidates:
            continue
        if _plain_store(node, parents):
            stores[node.attr] = stores.get(node.attr, 0) + 1
        elif not (isinstance(node.ctx, ast.Load) and _read(node, parents)):
            written.add(node.attr)


def _plain_store(node: ast.Attribute, parents: Mapping[ast.AST, ast.AST]) -> bool:
    return isinstance(node.ctx, ast.Store) and not isinstance(parents.get(node), ast.AugAssign)


def _read(node: ast.expr, parents: Mapping[ast.AST, ast.AST]) -> bool:
    parent = parents.get(node)
    match parent:
        case ast.Subscript(value=value, ctx=ast.Load()) if value is node:
            return True
        case ast.Attribute(value=value, attr=attribute) if value is node:
            call = parents.get(parent)
            return attribute in _READ_METHODS and isinstance(call, ast.Call) and call.func is parent
        case ast.Compare():
            return _compared(node, parent)
        case ast.For(iter=iterable) | ast.AsyncFor(iter=iterable) | ast.comprehension(iter=iterable):
            return iterable is node
        case ast.Call():
            return _read_by_call(node, parent)
        case ast.keyword(arg=None) | ast.Starred() | ast.FormattedValue():
            return True
        case ast.Dict(keys=keys, values=values):
            return any(key is None and value is node for key, value in zip(keys, values, strict=True))
        case ast.Return():
            return _returns_read_only(parent, parents)
        case _:
            return _tested(node, parents)


def _compared(node: ast.expr, compare: ast.Compare) -> bool:
    if compare.left is node:
        return True
    return any(item is node for item in compare.comparators) and all(
        isinstance(op, ast.In | ast.NotIn) for op in compare.ops
    )


def _read_by_call(node: ast.expr, call: ast.Call) -> bool:
    match call.func:
        case ast.Name(id=function):
            reading = function in _READING_CALLS
        case ast.Attribute(attr=method):
            reading = method in _COPYING_METHODS
        case _:
            reading = False
    return reading and any(argument is node for argument in call.args)


def _tested(node: ast.expr, parents: Mapping[ast.AST, ast.AST]) -> bool:
    parent = parents.get(node)
    match parent:
        case ast.If(test=test) | ast.While(test=test) | ast.IfExp(test=test) | ast.Assert(test=test):
            return test is node
        case ast.UnaryOp(op=ast.Not()):
            return True
        case ast.BoolOp():
            return _tested(parent, parents)
        case _:
            return False


def _returns_read_only(statement: ast.Return, parents: Mapping[ast.AST, ast.AST]) -> bool:
    scope = parents.get(statement)
    while scope is not None and not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
        scope = parents.get(scope)
    if not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef):
        return False
    match scope.returns:
        case (
            ast.Subscript(value=ast.Name(id=name) | ast.Attribute(attr=name))
            | ast.Name(id=name)
            | ast.Attribute(attr=name)
        ):
            return name in _READ_ONLY_RETURNS
        case _:
            return False
