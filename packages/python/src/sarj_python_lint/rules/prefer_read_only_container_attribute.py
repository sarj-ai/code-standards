import ast
from dataclasses import dataclass
from io import StringIO
import tokenize
from typing import TYPE_CHECKING, ClassVar, Final, Literal, final, override

from sarj_python_lint._file_context import PythonFileContext
from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Fix,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
    TextEdit,
)
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._annotation_semantics import module_rebindings, scope_bound_names
from sarj_python_lint.rules._ast_index import children as child_nodes, walk as walk_ast
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._binding_inventory import binding_names
from sarj_python_lint.rules._class_uses import may_be_subclassed_elsewhere
from sarj_python_lint.rules._paths import is_generated, is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence, Set as AbstractSet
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

_FINAL_DECORATORS: Final = frozenset({"typing.final", "typing_extensions.final"})
_FINAL_ANNOTATIONS: Final = frozenset({"typing.Final", "typing_extensions.Final"})
_TYPE_CHECKING_ORIGINS: Final = frozenset({"typing.TYPE_CHECKING", "typing_extensions.TYPE_CHECKING"})
_ANNOTATION_INTROSPECTION: Final = frozenset(
    {"__annotations__", "__annotate__", "__annotate_func__", "get_type_hints", "get_annotations", "annotationlib"}
)
_ORDERING_OPS: Final = (ast.Lt, ast.LtE, ast.Gt, ast.GtE)
_MUTABLE_TYPING_ORIGINS: Final[Mapping[_ContainerKind, frozenset[str]]] = {
    "dict": frozenset({"typing.Dict", "typing_extensions.Dict"}),
    "list": frozenset({"typing.List", "typing_extensions.List"}),
    "set": frozenset({"typing.Set", "typing_extensions.Set"}),
}
_TARGET_ABC_QUALIFIED: Final[Mapping[_ContainerKind, frozenset[str]]] = {
    "dict": frozenset({"collections.abc.Mapping", "typing.Mapping", "typing_extensions.Mapping"}),
    "list": frozenset({"collections.abc.Sequence", "typing.Sequence", "typing_extensions.Sequence"}),
    "set": frozenset({"collections.abc.Set", "typing.AbstractSet", "typing_extensions.AbstractSet"}),
}
_CANONICAL_ABC_NAMES: Final[Mapping[_ContainerKind, str]] = {
    "dict": "Mapping",
    "list": "Sequence",
    "set": "AbstractSet",
}
_MODULE_ABC_ATTR: Final[Mapping[str, Mapping[_ContainerKind, str]]] = {
    "collections.abc": {"dict": "Mapping", "list": "Sequence", "set": "Set"},
    "typing": {"dict": "Mapping", "list": "Sequence", "set": "AbstractSet"},
    "typing_extensions": {"dict": "Mapping", "list": "Sequence", "set": "AbstractSet"},
}
_PRIORITY_CANONICAL_ABC: Final = 0
_PRIORITY_CANONICAL_TYPING: Final = 1
_PRIORITY_ALIASED_DIRECT: Final = 2
_PRIORITY_MODULE_ABC: Final = 3
_PRIORITY_MODULE_TYPING: Final = 4

_BAD = """\
from collections.abc import Mapping


class Router:
    def __init__(self, routes: Mapping[str, str]) -> None:
        self._routes: dict[str, str] = dict(routes)

    def target(self, path: str) -> str | None:
        return self._routes.get(path)
"""
_GOOD = """\
from collections.abc import Mapping


class Router:
    def __init__(self, routes: Mapping[str, str]) -> None:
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
        autofix=AutofixPolicy.SAFE,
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
                "`AbstractSet.isdisjoint`. Concrete `.copy()`, named set operations such as `.union()`, list "
                "slices, and list ordering comparisons (`<`, `<=`, `>`, `>=`) keep the rule silent. Explicit "
                "copying via `dict(...)`, `list(...)` or `set(...)` counts as a read, as does `reversed(...)` on a list."
            ),
            (
                "`defaultdict`, `Counter`, `OrderedDict` and `deque` values are not reported: a `defaultdict` "
                "lookup inserts. Dunder and public attributes and attributes never read are not reported."
            ),
            "Tests, test support and generated files are excluded.",
            (
                "The safe autofix rewrites an explicitly annotated `dict`, `list` or `set` container head (in "
                "`__init__` or in the class body of a plain class with no bases other than `object` and no "
                "decorators other than `@final`) to an already-bound, unshadowed read-only ABC (`Mapping`, "
                "`Sequence`, `AbstractSet`, or an alias of `collections.abc.Set`) imported at runtime or under "
                "`if TYPE_CHECKING:` with `from __future__ import annotations`. It bails out on unannotated "
                "assignments, classes that any file subclasses or passes on, ordering comparisons (`<`, `<=`, `>`, `>=`) "
                "on lists, membership tests of a value not declared with the element type, attributes passed to `extend`, `update` or a `max`/`min` "
                "of several values, dict views compared with `==` or reversed, comments inside the replaced span, `__annotations__`/`get_type_hints` inspection, and "
                "`typing.Dict`/`List`/`Set` imports with no retained use."
            ),
        ),
        examples={
            "read-only-route-table": RuleExample(
                title="A route table built in __init__ is declared as a dict but only read",
                outcome=ExampleOutcome.MATCH,
                files={"router.py": _BAD},
                focus_path="router.py",
                expected_count=1,
                public=True,
                fixed_files={"router.py": _GOOD},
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
        reported = [
            attribute
            for attribute in declared
            if attribute.name not in written
            and attribute.name in read
            and not self._written_elsewhere(context, attribute)
            and not context.suppressions.is_suppressed(attribute.node.lineno, self.code)
        ]
        if not reported:
            return []
        fixes_by_attr = self._fixes_for_attributes(context, tree, reported)
        return [self._diagnostic(context, attribute, fixes_by_attr.get(id(attribute), ())) for attribute in reported]

    def _diagnostic(self, context: PythonFileContext, attribute: _Attribute, fixes: tuple[Fix, ...] = ()) -> Diagnostic:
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
            fixes=fixes,
        )

    def _written_elsewhere(self, context: PythonFileContext, attribute: _Attribute) -> bool:
        units = self._project_units(context)
        if not units:
            return False
        own = context.path.resolve()
        contexts = (
            PythonFileContext(unit.path, unit.source, context.session)
            for unit in units
            if unit.tree is not None
            and attribute.owner in unit.source
            and attribute.name in unit.source
            and unit.path.resolve() != own
        )
        return attribute.name in _written_names(contexts, {attribute.name: attribute.kind}, declarations=0)

    def _fixes_for_attributes(
        self, context: PythonFileContext, tree: ast.Module, reported: Sequence[_Attribute]
    ) -> dict[int, tuple[Fix, ...]]:
        if context.has_wildcard_import or context.dynamic_namespace or _has_annotation_introspection(context):
            return {}
        origins = AnnotationOrigins(context)
        has_future = _has_future_annotations(tree)
        fix_context = _FixContext(
            context=context,
            tree=tree,
            origins=origins,
            rebound=frozenset(module_rebindings(tree)),
            local_bases=_local_base_names(tree),
            physical_lines=tuple(StringIO(context.source, newline="").readlines()),
            abc_imports=_collect_abc_imports(tree, origins, has_future_annotations=has_future),
            has_future_annotations=has_future,
        )
        pending = [
            rewrite for attribute in reported if (rewrite := self._pending_rewrite(attribute, fix_context)) is not None
        ]
        if not pending:
            return {}
        return _materialize_fixes(pending, context, origins)

    def _pending_rewrite(self, attribute: _Attribute, fix_context: _FixContext) -> _PendingRewrite | None:
        annotation_node = attribute.annotation_node
        context = fix_context.context
        if annotation_node is None or not self._rewrite_guards_pass(attribute, annotation_node, fix_context):
            return None
        head = _mutable_container_head(annotation_node.annotation, attribute.kind, fix_context.origins)
        if (
            head is None
            or not _head_span_rewritable(head, context.source, fix_context.physical_lines)
            or (replacement := _resolve_target_abc(attribute, annotation_node, fix_context)) is None
        ):
            return None
        return _PendingRewrite(attribute, head, replacement)

    def _rewrite_guards_pass(
        self, attribute: _Attribute, annotation_node: ast.AnnAssign, fix_context: _FixContext
    ) -> bool:
        context = fix_context.context
        if (
            context.suppressions.is_suppressed(annotation_node.lineno, self.code)
            or not _subclassing_safe(
                attribute.owner_node, context, fix_context.origins, fix_context.local_bases, fix_context.rebound
            )
            or (attribute.from_class_body and not self._class_body_safe(attribute, fix_context))
            or _relies_on_the_concrete_type(attribute.name, annotation_node.annotation, context)
        ):
            return False
        return not (
            attribute.kind == "list"
            and (
                _has_ordering_comparison(fix_context.tree, attribute.name, context.parents)
                or self._ordered_elsewhere(context, attribute)
            )
        )

    def _class_body_safe(self, attribute: _Attribute, fix_context: _FixContext) -> bool:
        return _is_plain_class_body_owner(attribute.owner_node, fix_context.origins) and not self._inspected_elsewhere(
            fix_context.context, attribute
        )

    def _ordered_elsewhere(self, context: PythonFileContext, attribute: _Attribute) -> bool:
        units = self._project_units(context)
        if not units:
            return False
        own = context.path.resolve()
        for unit in units:
            if (
                unit.tree is None
                or attribute.owner not in unit.source
                or attribute.name not in unit.source
                or unit.path.resolve() == own
            ):
                continue
            other = PythonFileContext(unit.path, unit.source, context.session)
            if _has_ordering_comparison(unit.tree, attribute.name, other.parents):
                return True
        return False

    def _inspected_elsewhere(self, context: PythonFileContext, attribute: _Attribute) -> bool:
        units = self._project_units(context)
        if not units:
            return False
        own = context.path.resolve()
        return any(
            attribute.owner in unit.source
            and unit.path.resolve() != own
            and any(token in unit.source for token in _ANNOTATION_INTROSPECTION)
            for unit in units
        )

    def _project_units(self, context: PythonFileContext) -> tuple[SourceUnit, ...]:
        project = self.project_indexes
        if project is None:
            return ()
        root = context.session.first_party.project_root(context.path)
        if root not in self._units:
            self._units[root] = tuple(
                unit
                for unit in project.source_units
                if (root is None or root in unit.path.parents) and unit.tree is not None
            )
        return self._units[root]


@dataclass(frozen=True, slots=True)
class _FixContext:
    context: PythonFileContext
    tree: ast.Module
    origins: AnnotationOrigins
    rebound: frozenset[str]
    local_bases: frozenset[str]
    physical_lines: tuple[str, ...]
    abc_imports: tuple[_AbcImport, ...]
    has_future_annotations: bool


@dataclass(frozen=True, slots=True)
class _Attribute:
    node: ast.Assign | ast.AnnAssign
    owner_node: ast.ClassDef
    owner: str
    name: str
    kind: _ContainerKind
    annotation_node: ast.AnnAssign | None
    from_class_body: bool


@dataclass(frozen=True, slots=True)
class _AbcImport:
    statement: ast.Import | ast.ImportFrom
    alias: ast.alias
    is_type_checking: bool


@dataclass(frozen=True, slots=True)
class _AbcCandidate:
    priority: int
    lineno: int
    root_name: str
    replacement: str
    alias: ast.alias
    is_type_checking: bool


@dataclass(frozen=True, slots=True)
class _PendingRewrite:
    attribute: _Attribute
    head: ast.expr
    replacement: str


def _production(path: Path, source: str) -> bool:
    return not (path.suffix == ".pyi" or is_test_path(path) or is_test_support_path(path) or is_generated(path, source))


def _declared(tree: ast.Module) -> list[_Attribute]:
    return [
        attribute
        for owner in walk_ast(tree)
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
    body_kinds: dict[str, _ContainerKind | None] = {}
    body_annotations: dict[str, ast.AnnAssign | None] = {}
    for node in owner.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            target_name = node.target.id
            body_kinds[target_name] = _annotation_kind(node.annotation)
            body_annotations[target_name] = None if target_name in body_annotations else node
    stores = (
        _container_store(node, owner, receiver, body_kinds, body_annotations)
        for node in _statements(init.body, receiver)
    )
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
    node: ast.stmt,
    owner: ast.ClassDef,
    receiver: str,
    body_kinds: Mapping[str, _ContainerKind | None],
    body_annotations: Mapping[str, ast.AnnAssign | None],
) -> _Attribute | None:
    match node:
        case ast.AnnAssign(target=ast.Attribute(value=ast.Name(id=name), attr=attribute), value=ast.expr() as value):
            kind = _annotation_kind(node.annotation)
            annotation_node = None if attribute in body_annotations else node
            from_class_body = False
        case ast.Assign(targets=[ast.Attribute(value=ast.Name(id=name), attr=attribute)], value=value):
            kind = body_kinds[attribute] if attribute in body_kinds else _value_kind(value)
            annotation_node = body_annotations.get(attribute)
            from_class_body = annotation_node is not None
        case _:
            return None
    if name != receiver or kind is None or not _private(attribute) or _special_value(value):
        return None
    return _Attribute(node, owner, owner.name, attribute, kind, annotation_node, from_class_body)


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
        case.guard is not None or any(receiver in binding_names(node) for node in walk_ast(case.pattern))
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
        for node in walk_ast(tree)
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
    parents = {child: parent for parent in walk_ast(tree) for child in child_nodes(parent)}
    for node in walk_ast(tree):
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
            return _compared(node, parent, kind)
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


def _compared(node: ast.expr, compare: ast.Compare, kind: _ContainerKind) -> bool:
    if compare.left is node:
        return kind != "list" or not isinstance(compare.ops[0], _ORDERING_OPS)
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


def _has_annotation_introspection(context: PythonFileContext) -> bool:
    return any(
        _node_references_annotation_introspection(node)
        for node in context.nodes(ast.Name, ast.Attribute, ast.Import, ast.ImportFrom, ast.Constant)
    )


def _node_references_annotation_introspection(node: ast.AST) -> bool:
    match node:
        case ast.Name(id=name):
            return name in _ANNOTATION_INTROSPECTION
        case ast.Attribute(attr=attr):
            return attr in _ANNOTATION_INTROSPECTION
        case ast.Import(names=aliases):
            return _aliases_reference_introspection(aliases)
        case ast.ImportFrom(module=module, names=aliases):
            return (
                module is not None and module.partition(".")[0] in _ANNOTATION_INTROSPECTION
            ) or _aliases_reference_introspection(aliases)
        case ast.Constant(value=str() as text):
            return text in _ANNOTATION_INTROSPECTION
        case _:
            return False


def _aliases_reference_introspection(aliases: Sequence[ast.alias]) -> bool:
    return any(
        alias.name.partition(".")[0] in _ANNOTATION_INTROSPECTION
        or alias.name in _ANNOTATION_INTROSPECTION
        or alias.asname in _ANNOTATION_INTROSPECTION
        for alias in aliases
    )


def _local_base_names(tree: ast.Module) -> frozenset[str]:
    names: set[str] = set()
    for node in walk_ast(tree):
        if not isinstance(node, ast.ClassDef):
            continue
        for base in node.bases:
            target = base.value if isinstance(base, ast.Subscript) else base
            if (name := terminal_name(target)) is not None:
                names.add(name)
    return frozenset(names)


def _is_plain_class_body_owner(owner: ast.ClassDef, origins: AnnotationOrigins) -> bool:
    if owner.keywords:
        return False
    for base in owner.bases:
        if not (
            (isinstance(base, ast.Name) and base.id == "object" and origins.builtin(base, "object", owner))
            or origins.qualified(base, owner) == "builtins.object"
        ):
            return False
    return all(
        not isinstance(decorator, ast.Call) and origins.qualified(decorator, owner) in _FINAL_DECORATORS
        for decorator in owner.decorator_list
    )


def _subclassing_safe(
    owner: ast.ClassDef,
    context: PythonFileContext,
    origins: AnnotationOrigins,
    local_bases: AbstractSet[str],
    rebound: AbstractSet[str],
) -> bool:
    if owner.name in local_bases or (context.parents.get(owner) is context.tree and owner.name in rebound):
        return False
    if _is_final_class(owner, origins) or context.parents.get(owner) is not context.tree:
        return True
    project = context.session.project
    unit = project.unit(context.path) if project is not None else None
    if project is None or unit is None or unit.module is None or project.source_unit(unit.module) is not unit:
        return not may_be_subclassed_elsewhere(owner.name, context)
    return not project.may_be_subclassed(unit, owner.name)


def _is_final_class(owner: ast.ClassDef, origins: AnnotationOrigins) -> bool:
    return any(
        not isinstance(decorator, ast.Call) and origins.qualified(decorator, owner) in _FINAL_DECORATORS
        for decorator in owner.decorator_list
    )


def _relies_on_the_concrete_type(name: str, annotation: ast.expr, context: PythonFileContext) -> bool:
    element = _element_type(annotation)
    return any(
        node.attr == name
        and isinstance(node.ctx, ast.Load)
        and _needs_the_concrete_type(node, element, context.parents)
        for node in context.nodes(ast.Attribute)
    )


def _element_type(annotation: ast.expr) -> ast.expr | None:
    match annotation:
        case ast.Subscript(value=ast.Name(id="Final") | ast.Attribute(attr="Final"), slice=inner):
            return _element_type(inner)
        case ast.Subscript(slice=ast.Tuple(elts=[element, *_]) | element):
            return element
        case _:
            return None


def _needs_the_concrete_type(node: ast.expr, element: ast.expr | None, parents: Mapping[ast.AST, ast.AST]) -> bool:
    match parent := parents.get(node):
        case ast.Compare(left=tested, comparators=comparators):
            return any(item is node for item in comparators) and not _has_declared_type(tested, element, parents)
        case ast.Call(func=ast.Name(id="max" | "min"), args=arguments):
            return len(arguments) > 1
        case ast.Call(func=ast.Attribute(attr=method)):
            return method in _COPYING_METHODS
        case ast.Attribute(attr="items" | "keys" | "values"):
            return _view_needs_a_dict(parents.get(parent), parents)
        case _:
            return False


def _has_declared_type(tested: ast.expr, element: ast.expr | None, parents: Mapping[ast.AST, ast.AST]) -> bool:
    if isinstance(tested, ast.Constant):
        return True
    if not isinstance(tested, ast.Name) or element is None:
        return False
    scope = parents.get(tested)
    while scope is not None and not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef):
        if _binds_in_an_expression(scope, tested.id):
            return False
        scope = parents.get(scope)
    if scope is None:
        return False
    return any(
        argument.arg == tested.id and argument.annotation is not None and ast.compare(argument.annotation, element)
        for argument in (*scope.args.posonlyargs, *scope.args.args, *scope.args.kwonlyargs)
    )


def _binds_in_an_expression(scope: ast.AST, name: str) -> bool:
    match scope:
        case ast.Lambda():
            return True
        case ast.ListComp() | ast.SetComp() | ast.DictComp() | ast.GeneratorExp():
            return any(
                isinstance(node, ast.Name) and node.id == name
                for generator in scope.generators
                for node in walk_ast(generator.target)
            )
        case _:
            return False


def _view_needs_a_dict(view: ast.AST | None, parents: Mapping[ast.AST, ast.AST]) -> bool:
    match None if view is None else parents.get(view):
        case ast.Compare(ops=operators):
            return any(isinstance(operator, ast.Eq | ast.NotEq) for operator in operators)
        case ast.Call(func=ast.Name(id="reversed")):
            return True
        case _:
            return False


def _has_ordering_comparison(tree: ast.Module, attr_name: str, parents: Mapping[ast.AST, ast.AST]) -> bool:
    for node in walk_ast(tree):
        if not isinstance(node, ast.Attribute) or node.attr != attr_name:
            continue
        parent = parents.get(node)
        if (
            isinstance(parent, ast.Compare)
            and (parent.left is node or any(comp is node for comp in parent.comparators))
            and any(isinstance(op, _ORDERING_OPS) for op in parent.ops)
        ):
            return True
    return False


def _mutable_container_head(annotation: ast.expr, kind: _ContainerKind, origins: AnnotationOrigins) -> ast.expr | None:
    current = annotation
    while isinstance(current, ast.Subscript) and _is_final_subscript_head(current.value, annotation, origins):
        current = current.slice
    head = current.value if isinstance(current, ast.Subscript) else current
    match head:
        case ast.Name(id=name) if name in {"dict", "list", "set"}:
            return head if name == kind and origins.builtin(head, name, annotation) else None
        case ast.Name() | ast.Attribute():
            return head if origins.qualified(head, annotation) in _MUTABLE_TYPING_ORIGINS[kind] else None
        case _:
            return None


def _is_final_subscript_head(node: ast.expr, at: ast.expr, origins: AnnotationOrigins) -> bool:
    return origins.qualified(node, at) in _FINAL_ANNOTATIONS


def _has_future_annotations(tree: ast.Module) -> bool:
    return any(
        isinstance(statement, ast.ImportFrom)
        and statement.module == "__future__"
        and statement.level == 0
        and any(alias.name == "annotations" for alias in statement.names)
        for statement in tree.body
    )


def _head_span_rewritable(head: ast.expr, source: str, physical_lines: Sequence[str]) -> bool:
    if head.end_lineno is None or head.end_col_offset is None or (source.startswith("\ufeff") and head.lineno == 1):
        return False
    return not _has_comment_in_span(head, source, physical_lines)


def _has_comment_in_span(head: ast.expr, source: str, physical_lines: Sequence[str]) -> bool:
    if head.end_lineno is None or head.end_col_offset is None:
        return True
    if head.lineno == head.end_lineno:
        return False
    start_char = len(physical_lines[head.lineno - 1].encode("utf-8")[: head.col_offset].decode("utf-8"))
    end_char = len(physical_lines[head.end_lineno - 1].encode("utf-8")[: head.end_col_offset].decode("utf-8"))
    start = (head.lineno, start_char)
    end = (head.end_lineno, end_char)
    try:
        tokens = tokenize.generate_tokens(StringIO(source, newline="").readline)
        return any(token.type == tokenize.COMMENT and start <= token.start < end for token in tokens)
    except IndentationError, tokenize.TokenError:
        return True


def _collect_abc_imports(
    tree: ast.Module, origins: AnnotationOrigins, *, has_future_annotations: bool
) -> tuple[_AbcImport, ...]:
    collected: list[_AbcImport] = []
    for statement in tree.body:
        collected.extend(_statement_abc_imports(statement, origins, has_future_annotations=has_future_annotations))
    return tuple(collected)


def _statement_abc_imports(
    statement: ast.stmt, origins: AnnotationOrigins, *, has_future_annotations: bool
) -> list[_AbcImport]:
    if isinstance(statement, ast.Import | ast.ImportFrom):
        return _aliases_as_abc_imports(statement, is_type_checking=False)
    if (
        has_future_annotations
        and isinstance(statement, ast.If)
        and not statement.orelse
        and origins.qualified(statement.test, statement) in _TYPE_CHECKING_ORIGINS
    ):
        result: list[_AbcImport] = []
        for child in statement.body:
            if isinstance(child, ast.Import | ast.ImportFrom):
                result.extend(_aliases_as_abc_imports(child, is_type_checking=True))
        return result
    return []


def _aliases_as_abc_imports(statement: ast.Import | ast.ImportFrom, *, is_type_checking: bool) -> list[_AbcImport]:
    return [
        _AbcImport(statement, alias, is_type_checking=is_type_checking)
        for alias in statement.names
        if alias.name != "*"
    ]


def _resolve_target_abc(attribute: _Attribute, annotation_node: ast.AnnAssign, fix_context: _FixContext) -> str | None:
    candidates: list[_AbcCandidate] = []
    for item in fix_context.abc_imports:
        candidate = _abc_candidate_for_import(item, attribute.kind)
        if candidate is None or _is_late_runtime_import(candidate, attribute.owner_node, fix_context):
            continue
        if _abc_candidate_usable(candidate, annotation_node, fix_context):
            candidates.append(candidate)
    if not candidates:
        return None
    best = min(candidates, key=lambda item: (item.priority, item.lineno))
    return best.replacement


def _is_late_runtime_import(candidate: _AbcCandidate, owner: ast.ClassDef, fix_context: _FixContext) -> bool:
    return (
        not candidate.is_type_checking and not fix_context.has_future_annotations and candidate.lineno >= owner.lineno
    )


def _abc_candidate_for_import(item: _AbcImport, kind: _ContainerKind) -> _AbcCandidate | None:
    statement = item.statement
    alias = item.alias
    if isinstance(statement, ast.ImportFrom):
        if statement.level != 0 or statement.module is None:
            return None
        return _from_import_abc_candidate(statement, alias, kind, is_type_checking=item.is_type_checking)
    return _plain_import_abc_candidate(statement, alias, kind, is_type_checking=item.is_type_checking)


def _from_import_abc_candidate(
    statement: ast.ImportFrom, alias: ast.alias, kind: _ContainerKind, *, is_type_checking: bool
) -> _AbcCandidate | None:
    module = statement.module
    if module is None:
        return None
    local_name = alias.asname or alias.name
    if f"{module}.{alias.name}" in _TARGET_ABC_QUALIFIED[kind]:
        if local_name in _CONTAINERS:
            return None
        priority = (
            _PRIORITY_CANONICAL_ABC
            if local_name == _CANONICAL_ABC_NAMES[kind] and module == "collections.abc"
            else _PRIORITY_CANONICAL_TYPING
            if local_name == _CANONICAL_ABC_NAMES[kind]
            else _PRIORITY_ALIASED_DIRECT
        )
        return _AbcCandidate(priority, statement.lineno, local_name, local_name, alias, is_type_checking)
    if module == "collections" and alias.name == "abc":
        if kind == "set" and local_name in _TYPING_MODULES:
            return None
        attr = _MODULE_ABC_ATTR["collections.abc"][kind]
        return _AbcCandidate(
            _PRIORITY_MODULE_ABC, statement.lineno, local_name, f"{local_name}.{attr}", alias, is_type_checking
        )
    return None


def _plain_import_abc_candidate(
    statement: ast.Import, alias: ast.alias, kind: _ContainerKind, *, is_type_checking: bool
) -> _AbcCandidate | None:
    if alias.name not in _MODULE_ABC_ATTR:
        return None
    attr = _MODULE_ABC_ATTR[alias.name][kind]
    if alias.asname is not None:
        if kind == "set" and alias.name == "collections.abc" and alias.asname in _TYPING_MODULES:
            return None
        root_name = alias.asname
        replacement = f"{alias.asname}.{attr}"
    elif alias.name == "collections.abc":
        root_name = "collections"
        replacement = f"collections.abc.{attr}"
    else:
        root_name = alias.name
        replacement = f"{alias.name}.{attr}"
    priority = _PRIORITY_MODULE_ABC if alias.name == "collections.abc" else _PRIORITY_MODULE_TYPING
    return _AbcCandidate(priority, statement.lineno, root_name, replacement, alias, is_type_checking)


def _abc_candidate_usable(candidate: _AbcCandidate, annotation_node: ast.AnnAssign, fix_context: _FixContext) -> bool:
    name = candidate.root_name
    origins = fix_context.origins
    if (
        not _module_binding_stable(name, fix_context)
        or origins.shadowed(name, annotation_node)
        or _shadowed_in_enclosing_scopes(name, annotation_node, fix_context.context)
    ):
        return False
    return origins.binding(name, annotation_node) is candidate.alias


def _module_binding_stable(name: str, fix_context: _FixContext) -> bool:
    origins = fix_context.origins
    return (
        name not in fix_context.rebound
        and name not in origins.provenance.mutated
        and name not in origins.provenance.external_bindings
        and name in fix_context.context.module_imports.bindings
    )


def _shadowed_in_enclosing_scopes(name: str, at: ast.AST, context: PythonFileContext) -> bool:
    current: ast.AST | None = at
    while current is not None:
        match current:
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                if (
                    name == current.name
                    or name in _function_param_names(current.args)
                    or name in scope_bound_names(current.body)
                ):
                    return True
            case ast.ClassDef():
                if name == current.name or name in scope_bound_names(current.body):
                    return True
            case _:
                pass
        current = context.parents.get(current)
    return False


def _function_param_names(args: ast.arguments) -> frozenset[str]:
    names = {arg.arg for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs)}
    if args.vararg is not None:
        names.add(args.vararg.arg)
    if args.kwarg is not None:
        names.add(args.kwarg.arg)
    return frozenset(names)


def _materialize_fixes(
    pending: Sequence[_PendingRewrite], context: PythonFileContext, origins: AnnotationOrigins
) -> dict[int, tuple[Fix, ...]]:
    replaced_root_ids: set[int] = set()
    for rewrite in pending:
        if (root := _imported_head_root(rewrite.head)) is not None and not _replacement_retains_root(
            rewrite.replacement, root.id
        ):
            replaced_root_ids.add(id(root))
    source_hash = python_source_hash(context.source)
    fixes: dict[int, tuple[Fix, ...]] = {}
    for rewrite in pending:
        if (
            rewrite.head.end_lineno is None
            or rewrite.head.end_col_offset is None
            or not _rewrite_retains_import(rewrite, replaced_root_ids, context, origins)
        ):
            continue
        edit = TextEdit(
            rewrite.head.lineno,
            rewrite.head.col_offset + 1,
            rewrite.head.end_lineno,
            rewrite.head.end_col_offset + 1,
            rewrite.replacement,
        )
        fixes[id(rewrite.attribute)] = (
            Fix(
                f"Annotate `{rewrite.attribute.name}` as `{rewrite.replacement}`",
                AutofixPolicy.SAFE,
                source_hash,
                (edit,),
            ),
        )
    return fixes


def _rewrite_retains_import(
    rewrite: _PendingRewrite,
    replaced_root_ids: AbstractSet[int],
    context: PythonFileContext,
    origins: AnnotationOrigins,
) -> bool:
    root = _imported_head_root(rewrite.head)
    if root is None or _replacement_retains_root(rewrite.replacement, root.id):
        return True
    return _has_retained_import_use(root, replaced_root_ids, context, origins)


def _imported_head_root(head: ast.expr) -> ast.Name | None:
    if isinstance(head, ast.Name) and head.id in {"dict", "list", "set"}:
        return None
    current: ast.expr = head
    while isinstance(current, ast.Attribute):
        current = current.value
    return current if isinstance(current, ast.Name) else None


def _replacement_retains_root(replacement: str, root_name: str) -> bool:
    return replacement == root_name or replacement.startswith(f"{root_name}.")


def _has_retained_import_use(
    root: ast.Name,
    replaced_root_ids: AbstractSet[int],
    context: PythonFileContext,
    origins: AnnotationOrigins,
) -> bool:
    target_binding = origins.provenance.binding(root.id, root)
    if target_binding is None:
        return False
    return any(
        node.id == root.id
        and id(node) not in replaced_root_ids
        and isinstance(node.ctx, ast.Load)
        and origins.provenance.binding(node.id, node) is target_binding
        for node in context.nodes(ast.Name)
    )
