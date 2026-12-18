import ast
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
from sarj_python_lint.rules._paths import is_generated, is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


_IDENTIFIER: Final = re.compile(r"[A-Za-z_]\w*")
_TYPING_MODULES: Final = frozenset({"typing", "typing_extensions"})
_DICT_NAMES: Final = frozenset({"dict", "Dict"})
_READ_METHODS: Final = frozenset({"get", "items", "keys", "values", "__getitem__", "__contains__"})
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
from typing import Final

_PRICE_PER_MILLION: Final[dict[str, float]] = {"small": 0.15, "large": 2.5}


def price(model: str, tokens: int) -> float | None:
    rate = _PRICE_PER_MILLION.get(model)
    return None if rate is None else rate * tokens / 1_000_000
"""
_GOOD = """\
from collections.abc import Mapping
from typing import Final

_PRICE_PER_MILLION: Final[Mapping[str, float]] = {"small": 0.15, "large": 2.5}


def price(model: str, tokens: int) -> float | None:
    rate = _PRICE_PER_MILLION.get(model)
    return None if rate is None else rate * tokens / 1_000_000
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
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports a module-level `NAME: Final[dict[K, V]] = ...` (or `typing.Final`, `Dict`) in production "
                "code when every load of `NAME` in the indexed first-party project, tests included, is a read: a "
                "subscript load, `get`/`items`/`keys`/`values`, a membership test, iteration, unpacking with `**` or "
                "`*`, an `==`/`!=` comparison, the argument of a literal separator's `join`, or an argument to a builtin "
                "that only reads it (`len`, `sorted`, `dict`, `map`, `zip`, ...)."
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
                "A module-level `NAME: Final = {...}` (a dict display or comprehension under a bare `Final`) is a "
                "warning under the same conditions: the type checker infers `dict` for it. Bare `Final` with any "
                "other value, and bare `ClassVar`, are not reported."
            ),
            "Tests, test support and generated files are not reported. No autofix: the import must be added.",
        ),
        examples={
            "read-only-price-table": RuleExample(
                title="A price table is declared as a dict but only read",
                outcome=ExampleOutcome.MATCH,
                files={"pricing.py": _BAD},
                focus_path="pricing.py",
                expected_count=1,
                public=True,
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

    @override
    def prepare(self, indexes: ProjectIndexSet) -> None:
        super().prepare(indexes)
        self._written.clear()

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
        return [
            self._diagnostic(context, constant)
            for constant in declared
            if constant.name not in written and not context.suppressions.is_suppressed(constant.node.lineno, self.code)
        ]

    def _diagnostic(self, context: PythonFileContext, constant: _Constant) -> Diagnostic:
        if constant.inferred:
            return Diagnostic(
                path=context.path,
                line=constant.node.lineno,
                col=constant.node.col_offset + 1,
                code=self.code,
                severity=Severity.WARNING,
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
        )

    def _project_written(self, context: PythonFileContext, project: ProjectIndexSet) -> frozenset[str]:
        root = context.session.first_party.project_root(context.path)
        if root not in self._written:
            units = [unit for unit in project.source_units if root is None or root in unit.path.parents]
            candidates = frozenset(name for unit in units for name in _unit_constants(unit))
            trees = [unit.tree for unit in units if unit.tree is not None and _mentions(unit.source, candidates)]
            self._written[root] = _non_read_names(trees, candidates)
        return self._written[root]


def _unit_constants(unit: SourceUnit) -> frozenset[str]:
    if unit.tree is None or not _qualified(unit.source) or not _production(unit.path, unit.source):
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
    inferred: bool = False


def _declared(tree: ast.Module) -> list[_Constant]:
    constants = _final_constants(tree)
    class_var_names = _typing_names(tree, "ClassVar")
    constants.extend(
        _Constant(node, node.target.id, f"{owner.name}.{node.target.id}", "ClassVar")
        for owner in ast.walk(tree)
        if isinstance(owner, ast.ClassDef)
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
        parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
        bare = _bare_names(tree, candidates)
        for node in ast.walk(tree):
            written.update(_unread_names(node, parents, bare, candidates))
    return frozenset(written)


def _unread_names(
    node: ast.AST, parents: Mapping[ast.AST, ast.AST], bare: frozenset[str], candidates: frozenset[str]
) -> frozenset[str]:
    match node:
        case ast.Name(id=name, ctx=ast.Load()) if name in bare:
            unread = not _read(node, parents)
        case ast.Attribute(attr=name, ctx=ast.Load()) if name in candidates:
            unread = not _read(node, parents)
        case ast.Name(id=name, ctx=ast.Store() | ast.Del()) if name in bare:
            unread = not _declaration(node, parents)
        case ast.Attribute(attr=name, ctx=ast.Store() | ast.Del()) if name in candidates:
            unread = True
        case ast.Global(names=names) | ast.Nonlocal(names=names):
            return candidates.intersection(names)
        case ast.ImportFrom(names=aliases):
            return candidates.intersection(alias.name for alias in aliases if alias.asname not in {None, alias.name})
        case _:
            return frozenset()
    return frozenset({name}) if unread else frozenset()


def _bare_names(tree: ast.Module, candidates: frozenset[str]) -> frozenset[str]:
    visible = {name for name in candidates if not name.startswith("_")}
    visible.update(constant.name for constant in _declared(tree))
    for node in ast.walk(tree):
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


def _read(node: ast.expr, parents: Mapping[ast.AST, ast.AST]) -> bool:
    parent = parents.get(node)
    match parent:
        case ast.Subscript(value=value, ctx=ast.Load()) if value is node:
            return True
        case ast.Attribute(value=value, attr=attribute) if value is node:
            call = parents.get(parent)
            return attribute in _READ_METHODS and isinstance(call, ast.Call) and call.func is parent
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
        case ast.keyword(arg=None) | ast.Starred():
            return True
        case ast.Dict(keys=keys, values=values):
            return any(key is None and value is node for key, value in zip(keys, values, strict=True))
        case ast.Return():
            return _returns_mapping(parent, parents)
        case _:
            return False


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
