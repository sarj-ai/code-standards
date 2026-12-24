import ast
from dataclasses import dataclass
from io import StringIO
import re
import tokenize
from typing import TYPE_CHECKING, ClassVar, Final, final, override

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
from sarj_python_lint.rules._abc_import_edit import missing_abc_import
from sarj_python_lint.rules._ast_index import nodes, share_module, walk as walk_ast
from sarj_python_lint.rules._paths import is_generated, is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._ast_index import NodeIndex
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


_IDENTIFIER: Final = re.compile(r"[A-Za-z_]\w*")
_TYPING_MODULES: Final = frozenset({"typing", "typing_extensions"})
_MAPPING_MODULES: Final = frozenset({"collections.abc", "typing"})
_TYPING_DICT_QUALIFIED: Final = frozenset({"typing.Dict", "typing_extensions.Dict"})
_TYPING_FINAL_QUALIFIED: Final = frozenset({"typing.final", "typing_extensions.final"})
_ANNOTATION_INTROSPECTION_NAMES: Final = frozenset(
    {"__annotations__", "get_type_hints", "get_annotations", "annotationlib"}
)
_DICT_NAMES: Final = frozenset({"dict", "Dict"})
_READ_METHODS: Final = frozenset({"get", "items", "keys", "values", "__getitem__", "__contains__"})
_VIEW_METHODS: Final = frozenset({"items", "keys", "values"})
_READING_CALLS: Final = frozenset(
    {
        "all",
        "any",
        "dict",
        "enumerate",
        "filter",
        "frozenset",
        "iter",
        "len",
        "list",
        "map",
        "max",
        "min",
        "set",
        "sorted",
        "sum",
        "tuple",
        "zip",
        "MappingProxyType",
    }
)

_BAD = """\
from collections.abc import Mapping
from typing import Final

_PRICE_PER_MILLION: Final[dict[str, float]] = {"small": 0.15, "large": 2.5}


def price(model: str, tokens: int) -> float | None:
    rate = _PRICE_PER_MILLION.get(model)
    return None if rate is None else rate * tokens / 1_000_000


def price_table() -> Mapping[str, float]:
    return _PRICE_PER_MILLION
"""
_GOOD = """\
from collections.abc import Mapping
from typing import Final

_PRICE_PER_MILLION: Final[Mapping[str, float]] = {"small": 0.15, "large": 2.5}


def price(model: str, tokens: int) -> float | None:
    rate = _PRICE_PER_MILLION.get(model)
    return None if rate is None else rate * tokens / 1_000_000


def price_table() -> Mapping[str, float]:
    return _PRICE_PER_MILLION
"""


@final
class PreferReadOnlyMappingConstant(ProjectRule):
    id = "prefer-read-only-mapping-constant"
    code = "SARJ736"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Annotate a module dict constant that the project only reads as Final[Mapping[K, V]].",
        rationale=(
            "`Final` stops a module constant from being rebound but leaves the dictionary writable: any caller can "
            "add, replace or delete entries and change what every later reader in the process sees. When no code "
            "writes to the constant, `Mapping[K, V]` states that contract and lets the type checker reject a future "
            "in-place write, with no runtime change."
        ),
        remediation=(
            "Annotate the constant `Final[Mapping[K, V]]` (from `collections.abc`). Keep `Final[dict[K, V]]` only "
            "when code needs the concrete dict API, and pass the constant to that code explicitly."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            (
                "Reports a module-level `NAME: Final[dict[K, V]] = ...` (or `typing.Final`, `Dict`) in production "
                "code when every load of `NAME` in the indexed first-party project, tests included, is a read: a "
                "subscript load, `get`/`items`/`keys`/`values`, a membership test, iteration, unpacking with `**` or "
                "`*`, an `==`/`!=` comparison, the argument of a literal separator's `join`, or an argument to a "
                "builtin that only reads it (`len`, `sorted`, `dict`, `map`, `zip`, ...). `reversed` over the constant "
                "or one of its views needs a `dict` and is not a read."
            ),
            (
                "A branch of a conditional expression counts as a read when the whole expression is read. `local = NAME` "
                "in a function counts when every use of that local is a read and every assignment to it is a plain "
                "name, attribute or conditional expression; an alias of that local is not followed."
            ),
            (
                "Some type checkers narrow the constant back to `dict` inside its own module, so there `Mapping` "
                "documents the contract and writes are rejected only from other modules."
            ),
            (
                "Uses are matched by identifier (`NAME` and `module.NAME`), so any other use of the same name "
                "anywhere in the project (passing it to a function, returning it, a write, `del`, `global`, an "
                "`import ... as` alias, or an unrelated local of the same name) keeps the rule silent. Without a "
                "project index only private constants are checked, against their own module."
            ),
            (
                "Also reports a class-body `NAME: ClassVar[dict[K, V]] = ...` under the same conditions, matching "
                "every `obj.NAME` attribute use in the project; class-body redeclarations in subclasses are "
                "declarations, and each one is reported because a `ClassVar` override must keep the base's type."
            ),
            (
                "Returning the constant from a function annotated `-> Mapping[...]` counts as a read. A `ClassVar` "
                "dict that overrides a third-party base attribute is not recognised and may need a suppression."
            ),
            (
                "A module-level `NAME: Final = {...}` (a dict display or comprehension under a bare `Final`) is "
                "reported under the same conditions: the type checker infers `dict` for it. Bare `Final` with any "
                "other value, and bare `ClassVar`, are not reported."
            ),
            "Tests, test support and generated files are not reported.",
            (
                "Safe autofix replaces `dict`, `Dict`, or `typing.Dict` with `Mapping` only when `Mapping` "
                "(`collections.abc.Mapping` or `typing.Mapping`) is already imported and unshadowed at module scope "
                "(at runtime before the declaration, or under `if TYPE_CHECKING:` with "
                "`from __future__ import annotations`), or when the module neither binds nor reads the name and has an "
                "import at its top, so that a runtime import from `collections.abc` can be added. Module-level `Final` fixes apply only to private non-exported "
                "`_NAME` constants; `ClassVar` fixes require an unsubclassed `@final` or private class with no bases "
                "other than `object`. Bare inferred `Final = {...}`, single-use `Dict`/`typing` imports that would "
                "become unused, comments inside the replaced head span, wildcard or dynamic namespaces, and modules "
                "inspecting `__annotations__` or `get_type_hints` remain manual."
            ),
        ),
        examples={
            "read-only-price-table": RuleExample(
                title="A price table is declared as a dict but only read",
                outcome=ExampleOutcome.MATCH,
                files={"pricing.py": _BAD},
                focus_path="pricing.py",
                expected_count=1,
                public=True,
                fixed_files={"pricing.py": _GOOD},
            ),
            "read-only-mapping-price-table": RuleExample(
                title="The price table is declared as a read-only Mapping",
                outcome=ExampleOutcome.NO_MATCH,
                files={"pricing.py": _GOOD},
                focus_path="pricing.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    def __init__(self) -> None:
        self._written: dict[Path | None, frozenset[str]] = {}
        self._subclassed: dict[Path | None, frozenset[str]] = {}

    @override
    def prepare(self, indexes: ProjectIndexSet) -> None:
        super().prepare(indexes)
        self._written.clear()
        self._subclassed.clear()

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        tree = context.tree
        if tree is None or not _qualified(context.source) or not _production(context.path, context.source):
            return []
        declared = _declared(tree)
        if not declared:
            return []
        local = frozenset(constant.name for constant in declared)
        project = self.project_indexes
        if project is None:
            written = _non_read_names([tree], local)
            declared = [constant for constant in declared if constant.name.startswith("_")]
        else:
            written = self._project_written(context, project) | _non_read_names([tree], local)
        reported = [
            constant
            for constant in declared
            if constant.name not in written and not context.suppressions.is_suppressed(constant.node.lineno, self.code)
        ]
        if not reported:
            return []
        subclassed = _subclassed_names([tree])
        if project is not None:
            subclassed |= self._project_subclassed(context, project)
        fixes_by_node = _build_fixes(reported, tree, context, subclassed)
        return [self._diagnostic(context, constant, fixes_by_node.get(id(constant.node), ())) for constant in reported]

    def _diagnostic(self, context: PythonFileContext, constant: _Constant, fixes: tuple[Fix, ...] = ()) -> Diagnostic:
        if constant.inferred:
            return Diagnostic(
                path=context.path,
                line=constant.node.lineno,
                col=constant.node.col_offset + 1,
                code=self.code,
                severity=Severity.ERROR,
                message=(
                    f"`{constant.label}` is a bare `Final` dict literal that the project only reads; the type checker "
                    "infers `dict`, so in-place writes stay legal. Annotate it `Final[Mapping[K, V]]` with its key "
                    "and value types so the type checker rejects writes."
                ),
            )
        return Diagnostic(
            path=context.path,
            line=constant.node.lineno,
            col=constant.node.col_offset + 1,
            code=self.code,
            severity=Severity.ERROR,
            message=(
                f"`{constant.label}` is a `{constant.wrapper}` dict constant that the project only reads; "
                f"`{constant.wrapper}` stops rebinding, not in-place writes. Annotate it "
                f"`{constant.wrapper}[Mapping[K, V]]` so the type checker rejects writes."
            ),
            fixes=fixes,
        )

    def _project_written(self, context: PythonFileContext, project: ProjectIndexSet) -> frozenset[str]:
        root = context.session.first_party.project_root(context.path)
        if root not in self._written:
            units = [unit for unit in project.source_units if root is None or root in unit.path.parents]
            candidates = frozenset(name for unit in units for name in _unit_constants(unit))
            trees = [tree for unit in units if _mentions(unit.source, candidates) and (tree := unit.tree) is not None]
            self._written[root] = _non_read_names(trees, candidates)
        return self._written[root]

    def _project_subclassed(self, context: PythonFileContext, project: ProjectIndexSet) -> frozenset[str]:
        root = context.session.first_party.project_root(context.path)
        if root not in self._subclassed:
            trees = [
                tree
                for unit in project.source_units
                if (root is None or root in unit.path.parents)
                and "class" in unit.source
                and (tree := unit.tree) is not None
            ]
            self._subclassed[root] = _subclassed_names(trees)
        return self._subclassed[root]


def _unit_constants(unit: SourceUnit) -> frozenset[str]:
    if not _qualified(unit.source) or not _production(unit.path, unit.source) or unit.tree is None:
        return frozenset()
    return frozenset(constant.name for constant in _declared(unit.tree))


def _qualified(source: str) -> bool:
    return "Final" in source or "ClassVar" in source


def _mentions(source: str, names: frozenset[str]) -> bool:
    return not names.isdisjoint(_IDENTIFIER.findall(source))


def _production(path: Path, source: str) -> bool:
    return not (path.suffix == ".pyi" or is_test_path(path) or is_test_support_path(path) or is_generated(path, source))


@dataclass(frozen=True, slots=True)
class _Constant:
    node: ast.AnnAssign
    name: str
    label: str
    wrapper: str
    owner: ast.ClassDef | None = None
    inferred: bool = False


def _declared(tree: ast.Module) -> list[_Constant]:
    constants = _final_constants(tree)
    class_var_names = _typing_names(tree, "ClassVar")
    constants.extend(
        _Constant(node, node.target.id, f"{owner.name}.{node.target.id}", "ClassVar", owner=owner)
        for owner in nodes(tree, ast.ClassDef)
        for node in owner.body
        if isinstance(node, ast.AnnAssign)
        and isinstance(node.target, ast.Name)
        and node.value is not None
        and _wrapped_dict(node.annotation, "ClassVar", class_var_names)
    )
    return constants


def _final_constants(tree: ast.Module) -> list[_Constant]:
    final_names = _typing_names(tree, "Final")
    constants: list[_Constant] = []
    for node in tree.body:
        if not (isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None):
            continue
        name = node.target.id
        if _wrapped_dict(node.annotation, "Final", final_names):
            constants.append(_Constant(node, name, name, "Final"))
        elif _bare_qualifier(node.annotation, "Final", final_names) and isinstance(node.value, ast.Dict | ast.DictComp):
            constants.append(_Constant(node, name, name, "Final", inferred=True))
    return constants


def _bare_qualifier(annotation: ast.expr, qualifier: str, local_names: frozenset[str]) -> bool:
    match annotation:
        case ast.Name(id=name):
            return name in local_names
        case ast.Attribute(value=ast.Name(id=module), attr=attribute):
            return module in _TYPING_MODULES and attribute == qualifier
        case _:
            return False


def _typing_names(tree: ast.Module, qualifier: str) -> frozenset[str]:
    return frozenset(
        alias.asname or alias.name
        for node in tree.body
        if isinstance(node, ast.ImportFrom) and node.module in _TYPING_MODULES
        for alias in node.names
        if alias.name == qualifier
    )


def _wrapped_dict(annotation: ast.expr, qualifier: str, local_names: frozenset[str]) -> bool:
    match annotation:
        case ast.Subscript(value=ast.Name(id=wrapper), slice=inner) if wrapper in local_names:
            pass
        case ast.Subscript(value=ast.Attribute(value=ast.Name(id=module), attr=wrapper), slice=inner) if (
            module in _TYPING_MODULES and wrapper == qualifier
        ):
            pass
        case _:
            return False
    match inner:
        case ast.Subscript(value=ast.Name(id=name)) if name in _DICT_NAMES:
            return True
        case ast.Subscript(value=ast.Attribute(value=ast.Name(id=module), attr="Dict")) if module in _TYPING_MODULES:
            return True
        case _:
            return False


def _non_read_names(trees: Iterable[ast.Module], candidates: frozenset[str]) -> frozenset[str]:
    written: set[str] = set()
    for tree in trees if candidates else ():
        index = share_module(tree).index
        bare = _bare_names(tree, index, candidates)
        for node in index.query((ast.Name, ast.Attribute, ast.Global, ast.Nonlocal, ast.ImportFrom)):
            written.update(_unread_names(node, index, bare, candidates))
    return frozenset(written)


def _unread_names(node: ast.AST, index: NodeIndex, bare: frozenset[str], candidates: frozenset[str]) -> frozenset[str]:
    match node:
        case ast.Name(id=name, ctx=ast.Load()) if name in bare:
            unread = not _read(node, index.parents)
        case ast.Attribute(attr=name, ctx=ast.Load()) if name in candidates:
            unread = not _read(node, index.parents)
        case ast.Name(id=name, ctx=ast.Store() | ast.Del()) if name in bare:
            unread = not _declaration(node, index.parents)
        case ast.Attribute(attr=name, ctx=ast.Store() | ast.Del()) if name in candidates:
            unread = True
        case ast.Global(names=names) | ast.Nonlocal(names=names):
            return candidates.intersection(names)
        case ast.ImportFrom(names=aliases):
            return candidates.intersection(alias.name for alias in aliases if alias.asname not in {None, alias.name})
        case _:
            return frozenset()
    return frozenset({name}) if unread else frozenset()


def _bare_names(tree: ast.Module, index: NodeIndex, candidates: frozenset[str]) -> frozenset[str]:
    visible = {name for name in candidates if not name.startswith("_")}
    visible.update(constant.name for constant in _declared(tree))
    for node in index.query((ast.ImportFrom,)):
        if isinstance(node, ast.ImportFrom):
            visible.update(
                candidates if any(alias.name == "*" for alias in node.names) else (alias.name for alias in node.names)
            )
    return candidates.intersection(visible)


def _declaration(node: ast.expr, parents: Mapping[ast.AST, ast.AST]) -> bool:
    match parents.get(node):
        case ast.AnnAssign(target=target) as statement if target is node:
            return isinstance(parents.get(statement), ast.Module | ast.ClassDef)
        case ast.Assign(targets=targets) as statement if any(target is node for target in targets):
            return isinstance(parents.get(statement), ast.ClassDef)
        case _:
            return False


def _read(node: ast.expr, parents: Mapping[ast.AST, ast.AST], *, aliased: bool = False) -> bool:
    parent = parents.get(node)
    match parent:
        case ast.Subscript(value=value, ctx=ast.Load()) if value is node:
            return True
        case ast.Attribute(value=value, attr=attribute) if value is node:
            call = parents.get(parent)
            return (
                attribute in _READ_METHODS
                and isinstance(call, ast.Call)
                and call.func is parent
                and not _reversed_view(call, attribute, parents)
            )
        case ast.Compare(ops=[ast.Eq() | ast.NotEq()]):
            return True
        case ast.Compare(comparators=comparators, ops=ops):
            return any(item is node for item in comparators) and all(isinstance(op, ast.In | ast.NotIn) for op in ops)
        case ast.For(iter=iterable) | ast.AsyncFor(iter=iterable) | ast.comprehension(iter=iterable):
            return iterable is node
        case ast.Call(func=ast.Name(id=function), args=args) if function in _READING_CALLS:
            return any(argument is node for argument in args)
        case ast.Call(func=ast.Attribute(value=ast.Constant(value=str()), attr="join"), args=[argument]):
            return argument is node
        case ast.IfExp(test=test):
            return test is not node and _read(parent, parents, aliased=aliased)
        case ast.Assign(targets=[ast.Name(id=alias)]):
            return not aliased and _alias_read(alias, parent, parents)
        case ast.keyword(arg=None) | ast.Starred():
            return True
        case ast.Dict(keys=keys, values=values):
            return any(key is None and value is node for key, value in zip(keys, values, strict=True))
        case ast.Return():
            return _returns_mapping(parent, parents)
        case _:
            return False


def _reversed_view(call: ast.Call, method: str, parents: Mapping[ast.AST, ast.AST]) -> bool:
    match parents.get(call):
        case ast.Call(func=ast.Name(id="reversed")):
            return method in _VIEW_METHODS
        case _:
            return False


def _alias_read(alias: str, statement: ast.Assign, parents: Mapping[ast.AST, ast.AST]) -> bool:
    scope = parents.get(statement)
    while scope is not None and not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
        scope = parents.get(scope)
    if not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef):
        return False
    return all(_keeps_alias_read_only(node, alias, parents) for node in walk_ast(scope))


def _keeps_alias_read_only(node: ast.AST, alias: str, parents: Mapping[ast.AST, ast.AST]) -> bool:
    match node:
        case ast.Name(id=name, ctx=ast.Load()) if name == alias:
            return _read(node, parents, aliased=True)
        case ast.Name(id=name) if name == alias:
            match parents.get(node):
                case ast.Assign(targets=[_], value=ast.Name() | ast.Attribute() | ast.IfExp()):
                    return True
                case _:
                    return False
        case ast.arg(arg=name):
            return name != alias
        case ast.Global(names=names) | ast.Nonlocal(names=names):
            return alias not in names
        case _:
            return True


def _returns_mapping(statement: ast.Return, parents: Mapping[ast.AST, ast.AST]) -> bool:
    scope = parents.get(statement)
    while scope is not None and not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
        scope = parents.get(scope)
    if not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef):
        return False
    match scope.returns:
        case ast.Subscript(value=ast.Name(id="Mapping") | ast.Attribute(attr="Mapping")) | (
            ast.Name(id="Mapping") | ast.Attribute(attr="Mapping")
        ):
            return True
        case _:
            return False


@dataclass(frozen=True, slots=True)
class _MappingBinding:
    available: bool
    runtime_end_line: int | None
    import_edits: tuple[TextEdit, ...] = ()


@dataclass(frozen=True, slots=True)
class _CommentPosition:
    line: int
    byte_col: int


@dataclass(frozen=True, slots=True)
class _FixCandidate:
    constant: _Constant
    head: ast.expr
    import_root: ast.Name | None


@dataclass(frozen=True, slots=True)
class _FixEnvironment:
    context: PythonFileContext
    has_future_annotations: bool
    mapping_binding: _MappingBinding
    exported_names: frozenset[str]
    subclassed: frozenset[str]
    comment_positions: tuple[_CommentPosition, ...]


def _build_fixes(
    reported: Sequence[_Constant],
    tree: ast.Module,
    context: PythonFileContext,
    subclassed: frozenset[str],
) -> dict[int, tuple[Fix, ...]]:
    if context.has_wildcard_import or context.dynamic_namespace or _has_annotation_introspection(context):
        return {}
    has_future = _has_future_annotations(tree)
    mapping_binding = _mapping_binding_or_import(reported, tree, context, has_future_annotations=has_future)
    if not mapping_binding.available or (comments := _comment_positions(context.source)) is None:
        return {}
    env = _FixEnvironment(
        context=context,
        has_future_annotations=has_future,
        mapping_binding=mapping_binding,
        exported_names=_exported_names(tree),
        subclassed=subclassed,
        comment_positions=comments,
    )
    candidates = [candidate for constant in reported if (candidate := _dict_head_candidate(constant, env)) is not None]
    if not candidates:
        return {}
    replaced_root_ids = frozenset(
        id(candidate.import_root) for candidate in candidates if candidate.import_root is not None
    )
    digest = python_source_hash(context.source)
    fixes: dict[int, tuple[Fix, ...]] = {}
    for candidate in candidates:
        if candidate.import_root is not None and not _retained_import_use(
            candidate.import_root, context, replaced_root_ids
        ):
            continue
        head = candidate.head
        if head.end_lineno is None or head.end_col_offset is None:
            continue
        edit = TextEdit(head.lineno, head.col_offset + 1, head.end_lineno, head.end_col_offset + 1, "Mapping")
        fixes[id(candidate.constant.node)] = (
            Fix(
                f"Annotate `{candidate.constant.label}` with `Mapping`",
                AutofixPolicy.SAFE,
                digest,
                (*mapping_binding.import_edits, edit),
            ),
        )
    return fixes


def _has_future_annotations(tree: ast.Module) -> bool:
    return any(
        isinstance(statement, ast.ImportFrom)
        and statement.module == "__future__"
        and statement.level == 0
        and any(alias.name == "annotations" for alias in statement.names)
        for statement in tree.body
    )


def _mapping_binding_or_import(
    reported: Sequence[_Constant], tree: ast.Module, context: PythonFileContext, *, has_future_annotations: bool
) -> _MappingBinding:
    existing = _mapping_binding_state(tree, context, has_future_annotations=has_future_annotations)
    if existing.available:
        return existing
    first_line = min((constant.node.lineno for constant in reported), default=0)
    if (added := missing_abc_import("Mapping", context, before_line=first_line)) is None:
        return existing
    return _MappingBinding(available=True, runtime_end_line=added.start_line - 1, import_edits=(added,))


def _mapping_binding_state(
    tree: ast.Module, context: PythonFileContext, *, has_future_annotations: bool
) -> _MappingBinding:
    if (
        "Mapping" in context.imports.shadowed_names
        or "Mapping" in context.type_parameter_names
        or _has_conflicting_mapping_import(context)
    ):
        return _MappingBinding(available=False, runtime_end_line=None)
    for statement in tree.body:
        if _imports_canonical_mapping(statement):
            return _MappingBinding(available=True, runtime_end_line=statement.end_lineno or statement.lineno)
    if has_future_annotations and _has_type_checking_mapping_import(tree, context):
        return _MappingBinding(available=True, runtime_end_line=None)
    return _MappingBinding(available=False, runtime_end_line=None)


def _has_conflicting_mapping_import(context: PythonFileContext) -> bool:
    return any(_is_conflicting_mapping_import(node) for node in context.nodes(ast.Import, ast.ImportFrom))


def _is_conflicting_mapping_import(node: ast.Import | ast.ImportFrom) -> bool:
    match node:
        case ast.Import(names=aliases):
            return any((alias.asname or alias.name.partition(".")[0]) == "Mapping" for alias in aliases)
        case ast.ImportFrom(module=module, level=level, names=aliases):
            return any(
                (alias.asname or alias.name) == "Mapping"
                and (level != 0 or module not in _MAPPING_MODULES or alias.name != "Mapping")
                for alias in aliases
            )


def _imports_canonical_mapping(statement: ast.stmt) -> bool:
    match statement:
        case ast.ImportFrom(module=module, level=0, names=aliases) if module in _MAPPING_MODULES:
            return any(alias.name == "Mapping" and (alias.asname or alias.name) == "Mapping" for alias in aliases)
        case _:
            return False


def _has_type_checking_mapping_import(tree: ast.Module, context: PythonFileContext) -> bool:
    return any(
        isinstance(statement, ast.If)
        and context.imports.resolves(statement.test, sources=_TYPING_MODULES, symbol="TYPE_CHECKING")
        and any(_imports_canonical_mapping(child) for child in statement.body)
        for statement in tree.body
    )


def _dict_head_candidate(constant: _Constant, env: _FixEnvironment) -> _FixCandidate | None:
    if constant.inferred or not _mapping_available_at(constant.node.lineno, env):
        return None
    if constant.owner is None:
        if not _is_private_name(constant.name) or constant.name in env.exported_names:
            return None
    elif not _safe_classvar_owner(constant.owner, env):
        return None
    if not _wrapper_unshadowed(constant, env):
        return None
    head = _inner_dict_head(constant.node.annotation)
    if (
        head is None
        or _has_bom_on_head_line(head, env.context.source)
        or _comment_inside_head(head, env.comment_positions)
    ):
        return None
    return _validated_head_candidate(constant, head, env)


def _mapping_available_at(lineno: int, env: _FixEnvironment) -> bool:
    if not env.mapping_binding.available:
        return False
    if env.has_future_annotations:
        return True
    runtime_end_line = env.mapping_binding.runtime_end_line
    return runtime_end_line is not None and runtime_end_line < lineno


def _has_bom_on_head_line(head: ast.expr, source: str) -> bool:
    return head.lineno == 1 and source.startswith("\ufeff")


def _validated_head_candidate(constant: _Constant, head: ast.expr, env: _FixEnvironment) -> _FixCandidate | None:
    context = env.context
    match head:
        case ast.Name(id="dict"):
            if (
                context.imports.builtin_is_unshadowed("dict")
                and context.annotation_imports.builtin_is_unshadowed("dict")
                and "dict" not in context.type_parameter_names
                and context.resource_provenance.builtin_namespace_untouched
            ):
                return _FixCandidate(constant, head, None)
            return None
        case ast.Name(id="Dict") as root:
            pass
        case ast.Attribute(value=ast.Name() as root, attr="Dict"):
            pass
        case _:
            return None
    import_index = context.annotation_imports if env.has_future_annotations else context.imports
    if import_index.resolved_qualified_name(head) not in _TYPING_DICT_QUALIFIED:
        return None
    provenance = context.resource_provenance
    if (
        root.id in context.type_parameter_names
        or root.id in provenance.mutated
        or not isinstance(provenance.binding(root.id, root), ast.alias)
    ):
        return None
    return _FixCandidate(constant, head, root)


def _wrapper_unshadowed(constant: _Constant, env: _FixEnvironment) -> bool:
    if not isinstance(constant.node.annotation, ast.Subscript):
        return False
    import_index = env.context.annotation_imports if env.has_future_annotations else env.context.imports
    return import_index.resolved_symbol(constant.node.annotation.value, sources=_TYPING_MODULES) == constant.wrapper


def _inner_dict_head(annotation: ast.expr) -> ast.expr | None:
    match annotation:
        case ast.Subscript(slice=ast.Subscript(value=head)):
            return head
        case _:
            return None


def _is_private_name(name: str) -> bool:
    return name.startswith("_") and not (name.startswith("__") and name.endswith("__"))


def _safe_classvar_owner(owner: ast.ClassDef, env: _FixEnvironment) -> bool:
    if (
        owner.keywords
        or owner.name in env.subclassed
        or not all(_is_unshadowed_object_base(base, env.context) for base in owner.bases)
    ):
        return False
    return _is_private_name(owner.name) or _has_final_decorator(owner, env.context)


def _is_unshadowed_object_base(base: ast.expr, context: PythonFileContext) -> bool:
    return (
        isinstance(base, ast.Name)
        and base.id == "object"
        and context.imports.builtin_is_unshadowed("object")
        and context.annotation_imports.builtin_is_unshadowed("object")
        and "object" not in context.type_parameter_names
        and context.resource_provenance.builtin_namespace_untouched
    )


def _has_final_decorator(owner: ast.ClassDef, context: PythonFileContext) -> bool:
    return any(
        context.imports.resolved_qualified_name(decorator) in _TYPING_FINAL_QUALIFIED
        for decorator in owner.decorator_list
    )


def _subclassed_names(trees: Iterable[ast.Module]) -> frozenset[str]:
    names: set[str] = set()
    for tree in trees:
        names.update(_tree_subclassed_names(tree))
    return frozenset(names)


def _tree_subclassed_names(tree: ast.Module) -> set[str]:
    imported_aliases: set[str] = set()
    local_bases: set[str] = set()
    local_aliases: dict[str, set[str]] = {}
    for node in nodes(tree, ast.ClassDef, ast.Call, ast.ImportFrom, ast.Assign, ast.AnnAssign):
        _record_subclass_node(node, imported_aliases, local_bases, local_aliases)
    return imported_aliases | _expand_alias_closure(local_bases, local_aliases)


def _record_subclass_node(
    node: ast.AST,
    imported_aliases: set[str],
    local_bases: set[str],
    local_aliases: dict[str, set[str]],
) -> None:
    match node:
        case ast.ClassDef(bases=bases):
            for base in bases:
                local_bases.update(_expression_names(base))
        case ast.Call(func=ast.Name(id="type"), args=[_, bases_arg, _]):
            local_bases.update(_expression_names(bases_arg))
        case ast.ImportFrom(names=aliases):
            imported_aliases.update(alias.name for alias in aliases if alias.asname not in {None, alias.name})
        case ast.Assign(targets=targets, value=ast.Name(id=source)):
            for target in targets:
                if isinstance(target, ast.Name):
                    local_aliases.setdefault(target.id, set()).add(source)
        case ast.AnnAssign(target=ast.Name(id=target), value=ast.Name(id=source)):
            local_aliases.setdefault(target, set()).add(source)
        case _:
            pass


def _expand_alias_closure(seeds: Iterable[str], aliases: Mapping[str, Iterable[str]]) -> set[str]:
    resolved: set[str] = set()
    pending = list(seeds)
    while pending:
        current = pending.pop()
        if current in resolved:
            continue
        resolved.add(current)
        pending.extend(aliases.get(current, ()))
    return resolved


def _expression_names(expression: ast.expr) -> set[str]:
    result: set[str] = set()
    for node in walk_ast(expression):
        match node:
            case ast.Name(id=name):
                result.add(name)
            case ast.Attribute(attr=attr):
                result.add(attr)
            case _:
                pass
    return result


def _exported_names(tree: ast.Module) -> frozenset[str]:
    names: set[str] = set()
    for statement in tree.body:
        if _targets_dunder_all(statement):
            names.update(
                node.value
                for node in walk_ast(statement)
                if isinstance(node, ast.Constant) and isinstance(node.value, str)
            )
    return frozenset(names)


def _targets_dunder_all(statement: ast.stmt) -> bool:
    match statement:
        case ast.Assign(targets=targets):
            return any(isinstance(target, ast.Name) and target.id == "__all__" for target in targets)
        case (ast.AnnAssign(target=ast.Name(id="__all__")) | ast.AugAssign(target=ast.Name(id="__all__"))) | ast.Expr(
            value=ast.Call(func=ast.Attribute(value=ast.Name(id="__all__")))
        ):
            return True
        case _:
            return False


def _retained_import_use(root: ast.Name, context: PythonFileContext, replaced_root_ids: frozenset[int]) -> bool:
    provenance = context.resource_provenance
    binding = provenance.binding(root.id, root)
    if not isinstance(binding, ast.alias):
        return False
    return any(
        node.id == root.id
        and id(node) not in replaced_root_ids
        and isinstance(node.ctx, ast.Load)
        and provenance.binding(node.id, node) is binding
        for node in context.nodes(ast.Name)
    )


def _comment_positions(source: str) -> tuple[_CommentPosition, ...] | None:
    physical_lines = StringIO(source, newline="").readlines()
    positions: list[_CommentPosition] = []
    try:
        for token in tokenize.generate_tokens(StringIO(source, newline="").readline):
            if token.type != tokenize.COMMENT:
                continue
            line, char_col = token.start
            positions.append(_CommentPosition(line, len(physical_lines[line - 1][:char_col].encode("utf-8"))))
    except IndentationError, tokenize.TokenError:
        return None
    return tuple(positions)


def _comment_inside_head(head: ast.expr, comments: Sequence[_CommentPosition]) -> bool:
    if head.end_lineno is None or head.end_col_offset is None:
        return True
    start = (head.lineno, head.col_offset)
    end = (head.end_lineno, head.end_col_offset)
    return any(start <= (comment.line, comment.byte_col) < end for comment in comments)


def _has_annotation_introspection(context: PythonFileContext) -> bool:
    return any(
        _node_references_annotation_introspection(node)
        for node in context.nodes(ast.Name, ast.Attribute, ast.Import, ast.ImportFrom, ast.Constant)
    )


def _node_references_annotation_introspection(node: ast.AST) -> bool:
    match node:
        case ast.Name(id=name):
            return name in _ANNOTATION_INTROSPECTION_NAMES
        case ast.Attribute(attr=attr):
            return attr in _ANNOTATION_INTROSPECTION_NAMES
        case ast.Import(names=aliases):
            return _aliases_reference_introspection(aliases)
        case ast.ImportFrom(module=module, names=aliases):
            return (
                module is not None and module.partition(".")[0] in _ANNOTATION_INTROSPECTION_NAMES
            ) or _aliases_reference_introspection(aliases)
        case ast.Constant(value=str() as text):
            return text in _ANNOTATION_INTROSPECTION_NAMES
        case _:
            return False


def _aliases_reference_introspection(aliases: Sequence[ast.alias]) -> bool:
    return any(
        alias.name.partition(".")[0] in _ANNOTATION_INTROSPECTION_NAMES
        or alias.name in _ANNOTATION_INTROSPECTION_NAMES
        or alias.asname in _ANNOTATION_INTROSPECTION_NAMES
        for alias in aliases
    )
