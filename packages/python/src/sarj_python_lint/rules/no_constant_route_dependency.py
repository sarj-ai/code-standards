import ast
from typing import TYPE_CHECKING, Final, NamedTuple, final, override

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
from sarj_python_lint.rules._ast_index import parent_map, walk
from sarj_python_lint.rules._ast_names import assigned_names, self_field, unqualified_name
from sarj_python_lint.rules._imports import ImportIndex
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._project_index import SymbolRef


if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


_FUNCTIONS: Final = (ast.FunctionDef, ast.AsyncFunctionDef)
_MARKERS: Final = ("Depends", "Security")
_FASTAPI: Final = frozenset({"fastapi", "fastapi.param_functions"})
_CONSTRUCTOR: Final = "__init__"
_FOCUS: Final = "app/routers/loans.py"
_BASE: Final[Mapping[str, str]] = {
    "app/__init__.py": '"""Application."""\n',
    "app/access.py": "def require_member() -> None: ...\n\n\ndef member_check(branch: str): ...\n",
    "app/routers/__init__.py": '"""Routers."""\n',
}
_TAKES_THE_CHECK: Final = """\
from collections.abc import Callable

from fastapi import APIRouter, Depends


class LoanRouter:
    def __init__(self, loans: LoanStore, *, check: Callable[..., None]) -> None:
        self.loans = loans
        self.check = check

    def build(self) -> APIRouter:
        router = APIRouter(prefix="/loans")

        @router.get("", dependencies=[Depends(self.check)])
        async def list_loans() -> list[Loan]:
            return await self.loans.list()

        return router
"""
_IMPORTS_THE_CHECK: Final = """\
from fastapi import APIRouter, Depends

from app.access import require_member


class LoanRouter:
    def __init__(self, loans: LoanStore) -> None:
        self.loans = loans

    def build(self) -> APIRouter:
        router = APIRouter(prefix="/loans")

        @router.get("", dependencies=[Depends(require_member)])
        async def list_loans() -> list[Loan]:
            return await self.loans.list()

        return router
"""
_PASSES_AN_IMPORT: Final = """\
from fastapi import FastAPI

from app.access import require_member
from app.routers.loans import LoanRouter


def create_app(loans: LoanStore) -> FastAPI:
    app = FastAPI()
    app.include_router(LoanRouter(loans, check=require_member).build())
    return app
"""
_PASSES_A_BUILT_CHECK: Final = """\
from fastapi import FastAPI

from app.access import member_check
from app.routers.loans import LoanRouter


def create_app(loans: LoanStore, branch: str) -> FastAPI:
    app = FastAPI()
    check = member_check(branch)
    app.include_router(LoanRouter(loans, check=check).build())
    return app
"""


class _Dependency(NamedTuple):
    parameter: ast.arg
    position: int | None


@final
class NoConstantRouteDependency(ProjectRule):
    id = "no-constant-route-dependency"
    code = "SARJ842"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Import a route dependency instead of taking it as a constructor argument that is always the same function.",
        rationale=(
            "The router then says only that some callable guards its routes. A reader has to find where the application is put "
            "together to learn which check runs, and rules that compare the access checks of routers cannot see it either. "
            "Each new router copies the parameter, the attribute and the argument."
        ),
        remediation=(
            "Import the function in the router's module, pass it to Depends or Security there, and delete the parameter, "
            "the attribute and the argument. A test that needs another check can set app.dependency_overrides."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports a constructor parameter that the class only passes to FastAPI's Depends or Security, directly or "
                "through one attribute of self, when every construction of the class passes the same function."
            ),
            (
                "The function must be defined at the top of a project module and imported by name from there. A dependency that is "
                "built from settings or a store, a local function and a name that the calling module also binds stay silent."
            ),
            (
                "One construction that passes something else, leaves the argument out or unpacks its arguments keeps the parameter "
                "silent, also in a test. So does a class that has a base class, or whose name is used other than to "
                "create it, annotate with it or import it."
            ),
            (
                "Silent when the function's own module imports the router's module. A longer import cycle is not looked for."
            ),
            "Router functions, dataclass fields, tests, test support and generated files are not checked.",
        ),
        examples={
            "same-function-every-time": RuleExample(
                title="The router takes the access check that the application always passes",
                outcome=ExampleOutcome.MATCH,
                files={**_BASE, "app/main.py": _PASSES_AN_IMPORT, _FOCUS: _TAKES_THE_CHECK},
                focus_path=_FOCUS,
                expected_count=1,
                public=True,
                scenario="access-check",
            ),
            "imported-function": RuleExample(
                title="The router imports the access check",
                outcome=ExampleOutcome.NO_MATCH,
                files={**_BASE, _FOCUS: _IMPORTS_THE_CHECK},
                focus_path=_FOCUS,
                expected_count=0,
                public=True,
                scenario="access-check",
            ),
            "built-from-a-setting": RuleExample(
                title="The application builds the check from a setting",
                outcome=ExampleOutcome.NO_MATCH,
                files={**_BASE, "app/main.py": _PASSES_A_BUILT_CHECK, _FOCUS: _TAKES_THE_CHECK},
                focus_path=_FOCUS,
                expected_count=0,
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
            or not _is_checked(context)
            or (unit := project.unit(context.path)) is None
            or unit.module is None
        ):
            return []
        findings: list[Diagnostic] = []
        imports = ImportIndex.from_tree(context.tree, module_scope_only=True)
        for owner in context.tree.body:
            if not isinstance(owner, ast.ClassDef) or owner.bases or owner.keywords:
                continue
            dependencies = _dependencies(owner, imports)
            if not dependencies or (calls := _constructions(project, SymbolRef(unit.module, owner.name))) is None:
                continue
            for dependency in dependencies:
                line = dependency.parameter.lineno
                if (
                    function := _only_function(project, unit, calls, dependency)
                ) is None or context.suppressions.is_suppressed(line, self.code):
                    continue
                findings.append(
                    Diagnostic(
                        context.path,
                        line,
                        dependency.parameter.col_offset + 1,
                        self.code,
                        f"Every construction of `{owner.name}` passes `{function.name}` for `{dependency.parameter.arg}`; "
                        f"import it from `{function.module}` and remove the parameter.",
                        severity=Severity.WARNING,
                    )
                )
        return findings


class _Construction(NamedTuple):
    unit: SourceUnit
    call: ast.Call
    bound: frozenset[str]


def _is_checked(context: PythonFileContext) -> bool:
    return not context.generated and not _for_tests(context) and any(marker in context.source for marker in _MARKERS)


def _for_tests(source: PythonFileContext | SourceUnit) -> bool:
    return is_test_path(source.path) or is_test_support_path(source.path)


def _dependencies(owner: ast.ClassDef, imports: ImportIndex) -> list[_Dependency]:
    match [item for item in owner.body if isinstance(item, _FUNCTIONS) and item.name == _CONSTRUCTOR]:
        case [ast.FunctionDef(decorator_list=[]) as constructor]:
            pass
        case _:
            return []
    injected = {id(node) for node in _injected(owner, imports)}
    if not injected:
        return []
    arguments = constructor.args
    positional = [*arguments.posonlyargs, *arguments.args][1:]
    parameters = [
        *(_Dependency(parameter, position) for position, parameter in enumerate(positional)),
        *(_Dependency(parameter, None) for parameter in arguments.kwonlyargs),
    ]
    return [item for item in parameters if _is_only_injected(item.parameter.arg, owner, constructor, injected)]


def _injected(owner: ast.ClassDef, imports: ImportIndex) -> Iterator[ast.expr]:
    for node in walk(owner):
        if not isinstance(node, ast.Call) or not any(
            imports.resolves(node.func, sources=_FASTAPI, symbol=marker) for marker in _MARKERS
        ):
            continue
        yield from node.args[:1]
        yield from (keyword.value for keyword in node.keywords if keyword.arg == "dependency")


def _is_only_injected(name: str, owner: ast.ClassDef, constructor: ast.FunctionDef, injected: Collection[int]) -> bool:
    fields = _stored_fields(constructor)
    uses = [id(node) for node in walk(constructor) if isinstance(node, ast.Name) and node.id == name]
    match list(set(uses).difference(injected)):
        case []:
            return bool(uses)
        case [use] if use in fields:
            mentions = [id(node) for node in walk(owner) if self_field(node) == fields[use]]
            return len(mentions) > 1 and sum(mention not in injected for mention in mentions) == 1
        case _:
            return False


def _stored_fields(constructor: ast.FunctionDef) -> Mapping[int, str]:
    fields: dict[int, str] = {}
    for statement in constructor.body:
        match statement:
            case (
                ast.Assign(targets=[target], value=ast.Name() as value)
                | ast.AnnAssign(target=target, value=ast.Name() as value)
            ) if (field := self_field(target)) is not None:
                fields[id(value)] = field
            case _:
                pass
    return fields


def _constructions(project: ProjectIndexSet, owner: SymbolRef) -> Sequence[_Construction] | None:
    found: list[_Construction] = []
    for unit in project.source_units:
        if not project.unit_may_contain_all(unit, (owner.name,)) or (tree := unit.tree_without_keeping_it()) is None:
            continue
        if (calls := _unit_calls(project, unit, tree, owner)) is None:
            return None
        if calls:
            bound = _bound_names(tree)
            found.extend(_Construction(unit, call, bound) for call in calls)
    return found


def _unit_calls(
    project: ProjectIndexSet, unit: SourceUnit, tree: ast.Module, owner: SymbolRef
) -> Sequence[ast.Call] | None:
    if any(isinstance(node, ast.alias) and _renames(node, owner.name) for node in walk(tree)):
        return None
    parents = parent_map(tree)
    calls: list[ast.Call] = []
    for node in walk(tree):
        if not isinstance(node, ast.Name | ast.Attribute) or unqualified_name(node) != owner.name:
            continue
        symbol = _resolve(unit, node)
        if symbol is not None and symbol != owner and _defines(project, symbol, ast.ClassDef):
            continue
        parent = parents.get(node)
        if symbol == owner and isinstance(parent, ast.Call) and parent.func is node:
            calls.append(parent)
        elif symbol != owner or not _is_annotation(node, parents):
            return None
    return calls


def _renames(node: ast.alias, name: str) -> bool:
    return node.name == name and node.asname not in {None, name}


def _bound_names(tree: ast.Module) -> frozenset[str]:
    nodes = tuple(walk(tree))
    return frozenset(
        {
            *assigned_names(nodes),
            *(node.arg for node in nodes if isinstance(node, ast.arg)),
            *(node.name for node in nodes if isinstance(node, (*_FUNCTIONS, ast.ClassDef))),
        }
    )


def _is_annotation(node: ast.expr, parents: Mapping[ast.AST, ast.AST]) -> bool:
    current: ast.AST = node
    while isinstance(parent := parents.get(current), ast.expr) and not isinstance(parent, ast.Call):
        current = parent
    match parent:
        case ast.arg():
            return True
        case ast.AnnAssign(annotation=annotation) | ast.FunctionDef(returns=annotation):
            return annotation is current
        case ast.AsyncFunctionDef(returns=annotation):
            return annotation is current
        case _:
            return False


def _only_function(
    project: ProjectIndexSet, router: SourceUnit, calls: Sequence[_Construction], dependency: _Dependency
) -> SymbolRef | None:
    if all(_for_tests(item.unit) for item in calls):
        return None
    passed = {_passed_function(project, item, dependency) for item in calls}
    if len(passed) != 1 or (function := passed.pop()) is None:
        return None
    source = project.source_unit(function.module)
    return None if source is None or _imports_module(source, router.module) else function


def _passed_function(project: ProjectIndexSet, item: _Construction, dependency: _Dependency) -> SymbolRef | None:
    call = item.call
    if any(isinstance(argument, ast.Starred) for argument in call.args) or any(
        keyword.arg is None for keyword in call.keywords
    ):
        return None
    value = next((keyword.value for keyword in call.keywords if keyword.arg == dependency.parameter.arg), None)
    if value is None and dependency.position is not None and dependency.position < len(call.args):
        value = call.args[dependency.position]
    match value:
        case ast.Name(id=name) | ast.Attribute(value=ast.Name(id=name)) if (
            name in item.unit.imports.keys() - item.bound
        ):
            symbol = _resolve(item.unit, value)
        case _:
            return None
    return symbol if symbol is not None and _defines(project, symbol, *_FUNCTIONS) else None


def _resolve(unit: SourceUnit, node: ast.expr) -> SymbolRef | None:
    match node:
        case ast.Name(id=name):
            return unit.imports.get(name) or (None if unit.module is None else SymbolRef(unit.module, name))
        case ast.Attribute(value=ast.Name(id=name), attr=attribute) if (root := unit.imports.get(name)) is not None:
            return SymbolRef(".".join(part for part in (root.module, root.name) if part), attribute)
        case _:
            return None


def _defines(
    project: ProjectIndexSet,
    symbol: SymbolRef,
    *kinds: type[ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef],
) -> bool:
    unit = project.source_unit(symbol.module)
    tree = None if unit is None else unit.tree_without_keeping_it()
    return tree is not None and any(isinstance(item, kinds) and item.name == symbol.name for item in tree.body)


def _imports_module(source: SourceUnit, module: str | None) -> bool:
    return any(module in {symbol.module, f"{symbol.module}.{symbol.name}"} for symbol in source.imports.values())
