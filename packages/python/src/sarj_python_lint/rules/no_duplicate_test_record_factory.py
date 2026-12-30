import ast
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
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._paths import is_generated


if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ClassSummary, ProjectIndexSet, SourceUnit, SymbolRef


_MINIMUM_MODULES: Final = 3
_MINIMUM_KEYWORDS: Final = 3
_MINIMUM_FIXED_KEYWORDS: Final = 2
_TOP_LEVEL_PRIVATE_FUNCTION: Final = re.compile(r"(?:^|[\n\r\f\ufeff])def[ \t\f\\\r\n]+_")
_TOP_LEVEL_PRIVATE_FUNCTION_BYTES: Final = re.compile(rb"(?:^|[\n\r\f\xbf])def[ \t\f\\\r\n]+_")

_PROJECT_FACTORIES: WeakKeyDictionary[ProjectIndexSet, Mapping[SymbolRef, tuple[str, ...]]] = WeakKeyDictionary()

_RECORD = (
    "from dataclasses import dataclass\n\n\n@dataclass\nclass Order:\n    id: str\n    customer: str\n    total: int\n"
)
_FACTORY = "from app.orders import Order\n\n\ndef _order() -> Order:\n    return Order(id='{0}', customer='c-{0}', total={0})\n\n\ndef test_total_{0}() -> None:\n    assert _order().total == {0}\n"
_SHARED = "from app.orders import Order\n\n\ndef make_order(total: int = 1) -> Order:\n    return Order(id='o', customer='c', total=total)\n"
_IMPORTS = "from tests.factories import make_order\n\n\ndef test_total_{0}() -> None:\n    assert make_order({0}).total == {0}\n"
_BASE: Final[Mapping[str, str]] = {
    "pyproject.toml": '[project]\nname = "example"\n',
    "app/__init__.py": '"""Application."""\n',
    "app/orders.py": _RECORD,
    "tests/__init__.py": '"""Tests."""\n',
}


class _Factory(NamedTuple):
    node: ast.FunctionDef
    record: SymbolRef


@final
class NoDuplicateTestRecordFactory(ProjectRule):
    id = "no-duplicate-test-record-factory"
    code = "SARJ755"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Share one test factory for a first-party record instead of a private copy in each test module.",
        rationale=(
            "When several test modules each keep a private helper that only builds the same record from keyword "
            "arguments, every new required field or changed default must be repeated in each copy, and the copies "
            "drift into slightly different fixtures that hide which values a test depends on."
        ),
        remediation=(
            "Keep one public factory with defaults in shared test support, import it, and pass only the values a "
            "test asserts on."
        ),
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Considers undecorated private module-level functions in `test_*.py` and `*_test.py` modules whose "
                "body, after an optional docstring and plain assignments to local names, is one return of a keyword "
                "construction with at least three keywords, no unpacking, and at least two keyword values that use "
                "no parameter of the helper, directly or through those local names; one bare name passed to "
                "several keywords counts once."
            ),
            "The constructed class must resolve to a class declared in the analyzed project with annotated fields.",
            "Reports only when private factories for the same class exist in at least three test modules.",
        ),
        examples={
            "private-copies": RuleExample(
                title="Three test modules each keep a private factory for one record",
                outcome=ExampleOutcome.MATCH,
                files={**_BASE, **{f"tests/test_{n}.py": _FACTORY.format(n) for n in (1, 2, 3)}},
                focus_path="tests/test_1.py",
                expected_count=1,
                public=True,
            ),
            "shared-factory": RuleExample(
                title="Test modules import one shared factory",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    **_BASE,
                    "tests/factories.py": _SHARED,
                    **{f"tests/test_{n}.py": _IMPORTS.format(n) for n in (1, 2, 3)},
                },
                focus_path="tests/test_1.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        project = self.project_indexes
        if (
            project is None
            or context.tree is None
            or (unit := project.unit(context.path)) is None
            or not (factories := _private_factories(project, unit))
        ):
            return []
        record_names = (
            tuple(sorted({factory.record.name for factory in factories}))
            if context.session.single_file_analysis
            else ()
        )
        modules = _project_factories(project, record_names=record_names)
        findings: list[Diagnostic] = []
        for factory in factories:
            owners = modules.get(factory.record, ())
            if len(owners) < _MINIMUM_MODULES or context.suppressions.is_suppressed(factory.node.lineno, self.code):
                continue
            others = ", ".join(f"`{owner}`" for owner in owners if owner != unit.module)
            findings.append(
                Diagnostic(
                    context.path,
                    factory.node.lineno,
                    factory.node.col_offset + 1,
                    self.code,
                    f"`{factory.node.name}` privately builds `{factory.record.name}`, like {len(owners) - 1} other "
                    f"test modules ({others}); keep one shared factory with defaults in test support and import it.",
                    severity=Severity.ERROR,
                )
            )
        return findings


def _project_factories(
    project: ProjectIndexSet, *, record_names: tuple[str, ...]
) -> Mapping[SymbolRef, tuple[str, ...]]:
    if (cached := _PROJECT_FACTORIES.get(project)) is not None:
        return cached
    grouped: dict[SymbolRef, set[str]] = {}
    for unit in project.source_units:
        if record_names and (
            not _test_module(unit.path)
            or unit.module is None
            or not any(name in unit.prefilter_text for name in record_names)
        ):
            continue
        for factory in _private_factories(project, unit):
            grouped.setdefault(factory.record, set()).add(unit.module or "")
    built = {record: tuple(sorted(modules)) for record, modules in grouped.items()}
    if not record_names:
        _PROJECT_FACTORIES[project] = built
    return built


def _private_factories(project: ProjectIndexSet, unit: SourceUnit) -> list[_Factory]:
    if (
        not _test_module(unit.path)
        or unit.module is None
        or not project.unit_may_match_regex(unit, _TOP_LEVEL_PRIVATE_FUNCTION_BYTES, _TOP_LEVEL_PRIVATE_FUNCTION)
        or (tree := unit.tree_without_keeping_it()) is None
        or is_generated(unit.path, unit.source)
    ):
        return []
    return [
        _Factory(statement, record.symbol)
        for statement in tree.body
        if isinstance(statement, ast.FunctionDef) and (record := _factory_record(project, unit, statement)) is not None
    ]


def _factory_record(project: ProjectIndexSet, unit: SourceUnit, function: ast.FunctionDef) -> ClassSummary | None:
    if (
        function.name.startswith("_")
        and not function.decorator_list
        and (call := _returned_construction(function)) is not None
    ):
        record = project.class_for(unit, call.func)
        if record is not None and record.fields:
            return record
    return None


def _returned_construction(function: ast.FunctionDef) -> ast.Call | None:
    body = function.body
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
        body = body[1:]
    match body:
        case [*bindings, ast.Return(value=ast.Call(args=[], keywords=keywords) as call)] if (
            len(keywords) >= _MINIMUM_KEYWORDS
            and all(keyword.arg is not None for keyword in keywords)
            and (derived := _parameter_derived_names(function, bindings)) is not None
            and _fixed_values(keywords, derived) >= _MINIMUM_FIXED_KEYWORDS
        ):
            return call
        case _:
            return None


def _test_module(path: Path) -> bool:
    return path.name.startswith("test_") or path.name.endswith("_test.py")


def _parameter_derived_names(function: ast.FunctionDef, bindings: Sequence[ast.stmt]) -> set[str] | None:
    arguments = function.args
    derived = {
        argument.arg
        for argument in (
            *arguments.posonlyargs,
            *arguments.args,
            *arguments.kwonlyargs,
            arguments.vararg,
            arguments.kwarg,
        )
        if argument is not None
    }
    for binding in bindings:
        match binding:
            case (
                ast.Assign(targets=[ast.Name(id=name)], value=ast.expr() as value)
                | ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value)
            ):
                if _uses_name(value, derived):
                    derived.add(name)
                else:
                    derived.discard(name)
            case _:
                return None
    return derived


def _fixed_values(keywords: Sequence[ast.keyword], derived: Collection[str]) -> int:
    values = (keyword.value for keyword in keywords if not _uses_name(keyword.value, derived))
    return len({value.id if isinstance(value, ast.Name) else value for value in values})


def _uses_name(expression: ast.expr, names: Collection[str]) -> bool:
    return any(isinstance(node, ast.Name) and node.id in names for node in walk_ast(expression))
