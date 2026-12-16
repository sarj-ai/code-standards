import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, Final, Literal, final, override

from sarj_python_lint._file_context import PythonFileContext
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
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._binding_inventory import binding_names
from sarj_python_lint.rules._paths import is_generated, is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence
    from pathlib import Path

    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


type _ContainerKind = Literal["dict", "list", "set"]

_TYPING_MODULES: Final = frozenset({"typing", "typing_extensions"})
_CONTAINERS: Final[Mapping[str, _ContainerKind]] = {
    "dict": "dict",
    "Dict": "dict",
    "list": "list",
    "List": "list",
    "set": "set",
    "Set": "set",
}
_READ_ONLY: Final[Mapping[_ContainerKind, str]] = {
    "dict": "Mapping[K, V]",
    "list": "Sequence[T]",
    "set": "AbstractSet[T]",
}
_DISPLAYS: Final[Mapping[type[ast.expr], _ContainerKind]] = {
    ast.Dict: "dict",
    ast.DictComp: "dict",
    ast.List: "list",
    ast.ListComp: "list",
    ast.Set: "set",
    ast.SetComp: "set",
}
_READ_METHODS: Final[Mapping[_ContainerKind, frozenset[str]]] = {
    "dict": frozenset({"get", "items", "keys", "values"}),
    "list": frozenset({"count", "index"}),
    "set": frozenset({"isdisjoint"}),
}
_COPYING_METHODS: Final = frozenset({"extend", "update"})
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
        "set",
        "sorted",
        "sum",
        "tuple",
        "zip",
    }
)
_READ_ONLY_RETURNS: Final = frozenset(
    {
        *(
            f"{module}.{name}"
            for module in (*_TYPING_MODULES, "collections.abc")
            for name in ("Collection", "Iterable", "Mapping", "Sequence")
        ),
        "collections.abc.Set",
        "typing.AbstractSet",
        "typing_extensions.AbstractSet",
    }
)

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
        default_level=Severity.ERROR,
        summary="Type a private list/dict/set attribute that is built in __init__ and only read as read-only.",
        rationale=(
            "A private container that `__init__` builds once and every later method only reads is a fixed table "
            "for the object's lifetime. Typed as `dict`, `list` or `set` it still accepts in-place writes, so a "
            "later edit can change it for every caller without the type checker noticing. `Mapping`, `Sequence` "
            "or `AbstractSet` (or a tuple or frozenset) states the contract at no runtime cost."
        ),
        remediation=(
            "Use `Mapping[K, V]` or `Sequence[T]` from `collections.abc`, or `AbstractSet[T]` from `typing`. "
            "Keep the concrete type when code needs its API, or store a tuple or frozenset where compatible."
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
                "only names an intermediate base is not seen. A write, deletion, or use that may pass the "
                "container to code requiring its concrete type keeps the rule silent. A direct return counts "
                "as a read when the annotation resolves to a supported standard read-only interface."
            ),
            (
                "Direct method reads are `Mapping.get/items/keys/values`, `Sequence.count/index`, and "
                "`AbstractSet.isdisjoint`. Concrete `.copy()`, named set operations such as `.union()`, and "
                "list slices keep the rule silent. Explicit copying via `dict(...)`, `list(...)` or `set(...)` "
                "counts as a read, as does `reversed(...)` on a list."
            ),
            (
                "`defaultdict`, `Counter`, `OrderedDict` and `deque` values are not reported: a `defaultdict` "
                "lookup inserts. Dunder and public attributes and attributes never read are not reported."
            ),
            "Tests, test support and generated files are excluded. The replacement annotation needs an import.",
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
        kinds: dict[str, _ContainerKind] = {attribute.name: attribute.kind for attribute in declared}
        written = _written_names([context], kinds, declarations=1)
        read = _loaded_names(tree, frozenset(kinds))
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
            severity=Severity.ERROR,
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
        contexts = (
            PythonFileContext(unit.path, unit.source, context.session)
            for unit in self._units[root]
            if unit.tree is not None
            and attribute.owner in unit.source
            and attribute.name in unit.source
            and unit.path.resolve() != own
        )
        return attribute.name in _written_names(contexts, {attribute.name: attribute.kind}, declarations=0)


@dataclass(frozen=True, slots=True)
class _Attribute:
    node: ast.Assign | ast.AnnAssign
    owner: str
    name: str
    kind: _ContainerKind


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
    if (init := _init_method(owner)) is None:
        return []
    parameters = init.args.posonlyargs or init.args.args
    if not parameters or (init.args.posonlyargs and init.decorator_list):
        return []
    receiver = parameters[0].arg
    body_kinds: dict[str, _ContainerKind | None] = {
        node.target.id: _annotation_kind(node.annotation)
        for node in owner.body
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
    }
    stores = (_container_store(node, owner.name, receiver, body_kinds) for node in _statements(init.body, receiver))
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
    node: ast.stmt, owner: str, receiver: str, body_kinds: Mapping[str, _ContainerKind | None]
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


def _statements(body: Iterable[ast.stmt], receiver: str) -> Iterable[ast.stmt]:
    for statement in body:
        yield statement
        yield from _statements(_nested(statement, receiver), receiver)


def _nested(statement: ast.stmt, receiver: str) -> list[ast.stmt]:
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
        case ast.Match(cases=cases):
            return _match_suites(cases, receiver)
        case (
            ast.Try(body=body, handlers=handlers, orelse=orelse, finalbody=final)
            | ast.TryStar(body=body, handlers=handlers, orelse=orelse, finalbody=final)
        ):
            return [*body, *(item for handler in handlers for item in handler.body), *orelse, *final]
        case _:
            return []


def _match_suites(cases: Sequence[ast.match_case], receiver: str) -> list[ast.stmt]:
    if any(
        case.guard is not None or any(receiver in binding_names(node) for node in ast.walk(case.pattern))
        for case in cases
    ):
        return []
    return [item for case in cases for item in case.body]


def _private(name: str) -> bool:
    return name.startswith("_") and not name.startswith("__")


def _annotation_kind(annotation: ast.expr) -> _ContainerKind | None:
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


def _value_kind(value: ast.expr) -> _ContainerKind | None:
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


def _written_names(
    contexts: Iterable[PythonFileContext], candidates: Mapping[str, _ContainerKind], *, declarations: int
) -> frozenset[str]:
    written: set[str] = set()
    stores: dict[str, int] = {}
    for context in contexts:
        _collect_uses(context, candidates, written, stores)
    written.update(name for name, count in stores.items() if count > declarations)
    return frozenset(written)


def _collect_uses(
    context: PythonFileContext, candidates: Mapping[str, _ContainerKind], written: set[str], stores: dict[str, int]
) -> None:
    tree = context.tree
    if tree is None:
        return
    parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Attribute) or node.attr not in candidates:
            continue
        if _plain_store(node, parents):
            stores[node.attr] = stores.get(node.attr, 0) + 1
        elif not (isinstance(node.ctx, ast.Load) and _read(node, parents, candidates[node.attr], context)):
            written.add(node.attr)


def _plain_store(node: ast.Attribute, parents: Mapping[ast.AST, ast.AST]) -> bool:
    return isinstance(node.ctx, ast.Store) and not isinstance(parents.get(node), ast.AugAssign)


def _read(node: ast.expr, parents: Mapping[ast.AST, ast.AST], kind: _ContainerKind, context: PythonFileContext) -> bool:
    parent = parents.get(node)
    match parent:
        case ast.Subscript(value=value, slice=index, ctx=ast.Load()) if value is node:
            return kind != "list" or not isinstance(index, ast.Slice)
        case ast.Attribute(value=value, attr=attribute) if value is node:
            call = parents.get(parent)
            return attribute in _READ_METHODS[kind] and isinstance(call, ast.Call) and call.func is parent
        case ast.Compare():
            return _compared(node, parent)
        case ast.For(iter=iterable) | ast.AsyncFor(iter=iterable) | ast.comprehension(iter=iterable):
            return iterable is node
        case ast.Call():
            return _read_by_call(node, parent, kind)
        case ast.keyword(arg=None) | ast.Starred() | ast.FormattedValue():
            return True
        case ast.Dict(keys=keys, values=values):
            return any(key is None and value is node for key, value in zip(keys, values, strict=True))
        case ast.Return():
            return _returns_read_only(parent, parents, context)
        case _:
            return _tested(node, parents)


def _compared(node: ast.expr, compare: ast.Compare) -> bool:
    if compare.left is node:
        return True
    return any(item is node for item in compare.comparators) and all(
        isinstance(op, ast.In | ast.NotIn) for op in compare.ops
    )


def _read_by_call(node: ast.expr, call: ast.Call, kind: _ContainerKind) -> bool:
    match call.func:
        case ast.Name(id="reversed"):
            reading = kind == "list"
        case ast.Name(id=function):
            reading = function in _READING_CALLS
        case ast.Attribute(value=ast.Constant(value=str() | bytes()) | ast.JoinedStr(), attr="join"):
            reading = True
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


def _returns_read_only(statement: ast.Return, parents: Mapping[ast.AST, ast.AST], context: PythonFileContext) -> bool:
    scope = parents.get(statement)
    while scope is not None and not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
        scope = parents.get(scope)
    if not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef) or scope.returns is None:
        return False
    origin = scope.returns.value if isinstance(scope.returns, ast.Subscript) else scope.returns
    return isinstance(origin, ast.Name | ast.Attribute) and (
        AnnotationOrigins(context).qualified(origin, scope.returns) in _READ_ONLY_RETURNS
    )
