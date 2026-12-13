import ast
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
        default_level=Severity.WARNING,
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
                "`*`, or an argument to a builtin that only reads it (`len`, `sorted`, `dict`, `tuple`, ...)."
            ),
            (
                "Uses are matched by identifier (`NAME` and `module.NAME`), so any other use of the same name "
                "anywhere in the project (passing it to a function, returning it, a write, `del`, `global`, an "
                "`import ... as` alias, or an unrelated local of the same name) keeps the rule silent. Without a "
                "project index only private constants are checked, against their own module."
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
        if tree is None or "Final" not in context.source or not _production(context.path, context.source):
            return []
        constants = _dict_constants(tree)
        if not constants:
            return []
        project = self.project_indexes
        if project is None:
            written = _non_read_names([tree], frozenset(constants))
            constants = {name: node for name, node in constants.items() if name.startswith("_")}
        else:
            written = self._project_written(context, project) | _non_read_names([tree], frozenset(constants))
        findings: list[Diagnostic] = []
        for name, node in constants.items():
            if name in written or context.suppressions.is_suppressed(node.lineno, self.code):
                continue
            findings.append(
                Diagnostic(
                    path=context.path,
                    line=node.lineno,
                    col=node.col_offset + 1,
                    code=self.code,
                    severity=Severity.WARNING,
                    message=(
                        f"`{name}` is a `Final` dict constant that the project only reads; `Final` stops "
                        "rebinding, not in-place writes. Annotate it `Final[Mapping[K, V]]` so the type checker "
                        "rejects writes."
                    ),
                )
            )
        return findings

    def _project_written(self, context: PythonFileContext, project: ProjectIndexSet) -> frozenset[str]:
        root = context.session.first_party.project_root(context.path)
        if root not in self._written:
            units = [unit for unit in project.source_units if root is None or root in unit.path.parents]
            candidates = frozenset(name for unit in units for name in _unit_constants(unit))
            trees = [unit.tree for unit in units if unit.tree is not None and _mentions(unit.source, candidates)]
            self._written[root] = _non_read_names(trees, candidates)
        return self._written[root]


def _unit_constants(unit: SourceUnit) -> dict[str, ast.AnnAssign]:
    if unit.tree is None or "Final" not in unit.source or not _production(unit.path, unit.source):
        return {}
    return _dict_constants(unit.tree)


def _mentions(source: str, names: frozenset[str]) -> bool:
    return not names.isdisjoint(_IDENTIFIER.findall(source))


def _production(path: Path, source: str) -> bool:
    return not (path.suffix == ".pyi" or is_test_path(path) or is_test_support_path(path) or is_generated(path, source))


def _dict_constants(tree: ast.Module) -> dict[str, ast.AnnAssign]:
    final_names = _final_names(tree)
    return {
        node.target.id: node
        for node in tree.body
        if isinstance(node, ast.AnnAssign)
        and isinstance(node.target, ast.Name)
        and node.value is not None
        and _final_dict(node.annotation, final_names)
    }


def _final_names(tree: ast.Module) -> frozenset[str]:
    return frozenset(
        alias.asname or alias.name
        for node in tree.body
        if isinstance(node, ast.ImportFrom) and node.module in _TYPING_MODULES
        for alias in node.names
        if alias.name == "Final"
    )


def _final_dict(annotation: ast.expr, final_names: frozenset[str]) -> bool:
    match annotation:
        case ast.Subscript(value=ast.Name(id=final), slice=inner) if final in final_names:
            pass
        case ast.Subscript(value=ast.Attribute(value=ast.Name(id=module), attr="Final"), slice=inner) if (
            module in _TYPING_MODULES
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
    visible = {name for name in candidates if not name.startswith("_")} | set(_dict_constants(tree))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            visible.update(
                candidates if any(alias.name == "*" for alias in node.names) else (alias.name for alias in node.names)
            )
    return candidates.intersection(visible)


def _declaration(node: ast.expr, parents: Mapping[ast.AST, ast.AST]) -> bool:
    parent = parents.get(node)
    return isinstance(parent, ast.AnnAssign) and parent.target is node and isinstance(parents.get(parent), ast.Module)


def _read(node: ast.expr, parents: Mapping[ast.AST, ast.AST]) -> bool:
    parent = parents.get(node)
    match parent:
        case ast.Subscript(value=value, ctx=ast.Load()) if value is node:
            return True
        case ast.Attribute(value=value, attr=attribute) if value is node:
            call = parents.get(parent)
            return attribute in _READ_METHODS and isinstance(call, ast.Call) and call.func is parent
        case ast.Compare(comparators=comparators, ops=ops):
            return any(item is node for item in comparators) and all(isinstance(op, ast.In | ast.NotIn) for op in ops)
        case ast.For(iter=iterable) | ast.AsyncFor(iter=iterable) | ast.comprehension(iter=iterable):
            return iterable is node
        case ast.Call(func=ast.Name(id=function), args=args) if function in _READING_CALLS:
            return any(argument is node for argument in args)
        case ast.keyword(arg=None) | ast.Starred():
            return True
        case ast.Dict(keys=keys, values=values):
            return any(key is None and value is node for key, value in zip(keys, values, strict=True))
        case _:
            return False
