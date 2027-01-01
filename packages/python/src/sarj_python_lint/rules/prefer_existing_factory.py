import ast
from dataclasses import dataclass, field
import re
from typing import TYPE_CHECKING, Final, NamedTuple, final, override
from weakref import WeakKeyDictionary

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
from sarj_python_lint.rules._ast_index import import_statements, walk as walk_ast
from sarj_python_lint.rules._ast_names import root_name, unqualified_name
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Mapping, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


_MINIMUM_PARTS: Final = 3
_SCOPES: Final = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
_COMPREHENSIONS: Final = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
_RETURNED_CLASS: Final = re.compile(r"\breturn\s*\(?\s*(?:\w+\s*\.\s*)*_*[A-Z]\w*\s*\(")
_RETURNED_CLASS_BYTES: Final = re.compile(rb"\breturn\s*\(?\s*(?:\w+\s*\.\s*)*_*[A-Z]\w*\s*\(")
_NOT_IMPORTABLE: Final = re.compile(r"^(?:conftest|test_.*|.*_test)\.py$|\.pyi$")
_BASE: Final[Mapping[str, str]] = {
    "pyproject.toml": '[project]\nname = "example"\nversion = "1"\n',
    "app/__init__.py": '"""Application."""\n',
    "app/stores.py": (
        "class OrderStore:\n    def __init__(self, pool) -> None:\n        self.pool = pool\n\n\n"
        "class StockStore:\n    def __init__(self, pool) -> None:\n        self.pool = pool\n\n\n"
        "class PriceStore:\n    def __init__(self, pool) -> None:\n        self.pool = pool\n"
    ),
    "app/checkout.py": (
        "from app.stores import OrderStore, PriceStore, StockStore\n\n\n"
        "class Checkout:\n    def __init__(self, orders, stock, prices) -> None:\n"
        "        self.orders = orders\n        self.stock = stock\n        self.prices = prices\n\n\n"
        "def build_checkout(pool) -> Checkout:\n"
        "    return Checkout(orders=OrderStore(pool), stock=StockStore(pool), prices=PriceStore(pool))\n"
    ),
}
_FOCUS: Final = "app/worker.py"
_COPIED: Final = (
    "from app.checkout import Checkout\nfrom app.stores import OrderStore, PriceStore, StockStore\n\n\n"
    "def start(db) -> None:\n"
    "    checkout = Checkout(orders=OrderStore(db), stock=StockStore(db), prices=PriceStore(db))\n"
    "    checkout.run()\n"
)
_CALLED: Final = "from app.checkout import build_checkout\n\n\ndef start(db) -> None:\n    checkout = build_checkout(db)\n    checkout.run()\n"
_OTHER_PARTS: Final = _COPIED.replace("stock=StockStore(db)", "stock=StockStore(db.replica)")


class _Factory(NamedTuple):
    unit: SourceUnit
    name: str
    parameters: frozenset[str]
    construction: ast.Call
    imported: frozenset[str]


_FACTORIES: WeakKeyDictionary[ProjectIndexSet, Mapping[str, Sequence[_Factory]]] = WeakKeyDictionary()
_SEARCHES: WeakKeyDictionary[ProjectIndexSet, int] = WeakKeyDictionary()
_MOST_SEARCHES: Final = 4


@final
class PreferExistingFactory(ProjectRule):
    id = "prefer-existing-factory"
    code = "SARJ832"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Call the factory that already builds this object.",
        rationale=(
            "A factory such as `build_checkout(pool)` exists so one place knows which parts an object needs. A caller "
            "that writes the same nested construction by hand needs the same edit whenever a part is added or "
            "replaced, and a caller that is missed runs or tests a different setup."
        ),
        remediation=(
            "Import the factory and pass it the values that differ. When the two are meant to change separately, "
            "suppress the finding and say why."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "A factory is a public, undecorated, synchronous module-level function whose body, after an optional "
                "docstring, is one return of a class construction with at least three arguments that construct "
                "classes themselves. Classes are recognized by their capitalized names."
            ),
            (
                "A copy has the same arguments, and every other name in it resolves to the same import. Keyword order "
                "does not matter. Each factory parameter stands for one expression, which must be the same wherever "
                "the parameter is used and must not contain a call when it is used more than once."
            ),
            (
                "A copy that passes parts it built earlier in local variables is not found, and neither are two copies "
                "when no factory exists."
            ),
            (
                "The factory must be in a package that the copy can already import, and its module must not import "
                "the module that holds the copy. A factory in a test module or conftest.py is ignored, and one in "
                "another file of a test directory is only suggested to tests."
            ),
        ),
        examples={
            "copied-construction": RuleExample(
                title="The worker rebuilds what the factory builds",
                outcome=ExampleOutcome.MATCH,
                files={**_BASE, _FOCUS: _COPIED},
                focus_path=_FOCUS,
                expected_count=1,
                public=True,
            ),
            "called-factory": RuleExample(
                title="The worker calls the factory",
                outcome=ExampleOutcome.NO_MATCH,
                files={**_BASE, _FOCUS: _CALLED},
                focus_path=_FOCUS,
                expected_count=0,
                public=True,
            ),
            "different-parts": RuleExample(
                title="One part reads from another pool, so the factory cannot build it",
                outcome=ExampleOutcome.NO_MATCH,
                files={**_BASE, _FOCUS: _OTHER_PARTS},
                focus_path=_FOCUS,
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        project = self.project_indexes
        if project is None or context.tree is None or context.generated or (unit := project.unit(context.path)) is None:
            return []
        calls = [call for call in context.nodes(ast.Call) if _has_enough_parts(call)]
        if not calls:
            return []
        factories = _factories_of(project, {_class_name(call, unit) for call in calls})
        findings: list[Diagnostic] = []
        for call in calls:
            factory = next(
                (
                    factory
                    for factory in factories.get(_class_name(call, unit), ())
                    if _builds(factory, call, unit, context) and _can_import(context, unit, factory)
                ),
                None,
            )
            if (
                factory is None
                or _returned_by_factory(call, context)
                or context.suppressions.is_suppressed(call.lineno, self.code)
            ):
                continue
            findings.append(
                Diagnostic(
                    context.path,
                    call.lineno,
                    call.col_offset + 1,
                    self.code,
                    f"`{factory.name}` in `{factory.unit.module}` already builds this "
                    f"`{_class_name(call, unit)}` from the same parts; call it instead.",
                    severity=Severity.WARNING,
                )
            )
        return findings


def _has_enough_parts(call: ast.Call) -> bool:
    values = (*call.args, *(keyword.value for keyword in call.keywords))
    return sum(isinstance(value, ast.Call) for value in values) >= _MINIMUM_PARTS


def _factories_of(project: ProjectIndexSet, class_names: Collection[str]) -> Mapping[str, Sequence[_Factory]]:
    if (cached := _FACTORIES.get(project)) is not None:
        return cached
    searches = _SEARCHES[project] = _SEARCHES.get(project, 0) + 1
    if searches > _MOST_SEARCHES or not all(name.isascii() for name in class_names):
        factories = _FACTORIES[project] = _factories_in(project, project.source_units)
        return factories
    names = tuple(filter(None, class_names))
    return _factories_in(project, (item for item in project.source_units if project.unit_may_contain_any(item, names)))


def _factories_in(project: ProjectIndexSet, units: Iterable[SourceUnit]) -> Mapping[str, Sequence[_Factory]]:
    found: dict[str, list[_Factory]] = {}
    for unit in units:
        if (
            unit.module is None
            or _NOT_IMPORTABLE.search(unit.path.name) is not None
            or not project.unit_may_match_regex(unit, _RETURNED_CLASS_BYTES, _RETURNED_CLASS)
            or project.is_generated_unit(unit)
            or (tree := unit.tree_without_keeping_it()) is None
        ):
            continue
        for statement in tree.body:
            if (
                isinstance(statement, ast.FunctionDef)
                and (construction := _factory_construction(statement)) is not None
            ):
                found.setdefault(_class_name(construction, unit), []).append(
                    _Factory(unit, statement.name, _parameters(statement), construction, _imported_modules(tree, unit))
                )
    return found


def _class_name(call: ast.Call, unit: SourceUnit) -> str:
    return "" if root_name(call.func) is None else _qualified(call.func, unit).rpartition(".")[2]


def _imported_modules(tree: ast.Module, unit: SourceUnit) -> frozenset[str]:
    return frozenset(
        {
            alias.name
            for statement in import_statements(tree)
            if isinstance(statement, ast.Import)
            for alias in statement.names
        }
        | {module for symbol in unit.imports.values() for module in (symbol.module, f"{symbol.module}.{symbol.name}")}
    )


def _factory_construction(node: ast.AST) -> ast.Call | None:
    match node:
        case ast.FunctionDef(
            name=name,
            args=ast.arguments(vararg=None, kwarg=None),
            decorator_list=[],
            body=[ast.Expr(value=ast.Constant(value=str())), ast.Return(value=ast.Call() as call)]
            | [ast.Return(value=ast.Call() as call)],
        ) if not name.startswith("_") and _constructs_class(call):
            values = [*call.args, *(keyword.value for keyword in call.keywords)]
            return call if sum(_constructs_class(value) for value in values) >= _MINIMUM_PARTS else None
        case _:
            return None


def _constructs_class(node: ast.expr) -> bool:
    return (
        isinstance(node, ast.Call)
        and (name := unqualified_name(node.func)) is not None
        and name.lstrip("_")[:1].isupper()
        and not name.isupper()
        and not any(isinstance(argument, ast.Starred) for argument in node.args)
        and all(keyword.arg is not None for keyword in node.keywords)
    )


def _parameters(function: ast.FunctionDef) -> frozenset[str]:
    arguments = function.args
    return frozenset(argument.arg for argument in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs))


def _returned_by_factory(call: ast.Call, context: PythonFileContext) -> bool:
    function = context.parents.get(context.parents.get(call, call))
    return (
        function is not None
        and isinstance(context.parents.get(function), ast.Module)
        and _factory_construction(function) is call
    )


def _can_import(context: PythonFileContext, unit: SourceUnit, factory: _Factory) -> bool:
    if unit.module in factory.imported or (_for_tests(factory.unit.path) and not _for_tests(context.path)):
        return False
    session = context.session
    return session.nominal_project.owns_source(context.path, factory.unit.path, session.first_party)


def _for_tests(path: Path) -> bool:
    return is_test_path(path) or is_test_support_path(path)


@dataclass(slots=True)
class _Comparison:
    factory: _Factory
    unit: SourceUnit
    values: dict[str, list[ast.expr]] = field(default_factory=dict)
    names: set[str] = field(default_factory=set)


def _builds(factory: _Factory, call: ast.Call, unit: SourceUnit, context: PythonFileContext) -> bool:
    comparison = _Comparison(factory, unit)
    return (
        _same(factory.construction, call, comparison)
        and all(_one_value(uses) for uses in comparison.values.values())
        and comparison.names.isdisjoint(_local_names(call, context))
    )


def _one_value(uses: Sequence[ast.expr]) -> bool:
    return len({ast.dump(use) for use in uses}) == 1 and (
        len(uses) == 1 or not any(isinstance(node, ast.Call | ast.Await) for node in walk_ast(uses[0]))
    )


def _local_names(call: ast.Call, context: PythonFileContext) -> set[str]:
    names: set[str] = set()
    node: ast.AST | None = call
    while (node := context.parents.get(node)) is not None:
        if isinstance(node, (*_SCOPES, *_COMPREHENSIONS)):
            names.update(
                inner.arg if isinstance(inner, ast.arg) else inner.id
                for inner in walk_ast(node)
                if isinstance(inner, ast.arg) or (isinstance(inner, ast.Name) and isinstance(inner.ctx, ast.Store))
            )
    return names


def _qualified(expression: ast.expr, unit: SourceUnit) -> str:
    match expression:
        case ast.Attribute(value=value, attr=attribute):
            return f"{_qualified(value, unit)}.{attribute}"
        case ast.Name(id=name):
            symbol = unit.imports.get(name)
            return f"{unit.module}.{name}" if symbol is None else f"{symbol.module}.{symbol.name}".rstrip(".")
        case _:
            return ast.dump(expression)


def _same(built: ast.expr, copied: ast.expr, comparison: _Comparison) -> bool:
    match built, copied:
        case ast.Name(id=name), _ if name in comparison.factory.parameters:
            comparison.values.setdefault(name, []).append(copied)
            return True
        case ast.Attribute(), ast.Attribute() if root_name(built) in comparison.factory.parameters:
            return built.attr == copied.attr and _same(built.value, copied.value, comparison)
        case ast.Name() | ast.Attribute(), ast.Name() | ast.Attribute() if (root := root_name(copied)) is not None:
            comparison.names.add(root)
            return _qualified(built, comparison.factory.unit) == _qualified(copied, comparison.unit)
        case ast.Constant(), ast.Constant():
            return ast.dump(built) == ast.dump(copied)
        case ast.Call(), ast.Call():
            return _same_call(built, copied, comparison)
        case _:
            return False


def _same_call(built: ast.Call, copied: ast.Call, comparison: _Comparison) -> bool:
    wanted = {keyword.arg: keyword.value for keyword in built.keywords}
    given = {keyword.arg: keyword.value for keyword in copied.keywords}
    return (
        len(built.args) == len(copied.args)
        and None not in given
        and wanted.keys() == given.keys()
        and _same(built.func, copied.func, comparison)
        and all(_same(left, right, comparison) for left, right in zip(built.args, copied.args, strict=True))
        and all(_same(value, given[name], comparison) for name, value in wanted.items())
    )
