import ast
import builtins
from collections import defaultdict
import copy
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
from sarj_python_lint.rules._ast_names import assigned_names, parameters_with_defaults, self_field
from sarj_python_lint.rules._imports import ImportIndex
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


type _Function = ast.FunctionDef | ast.AsyncFunctionDef

_FUNCTIONS: Final = (ast.FunctionDef, ast.AsyncFunctionDef)
_BUILTINS: Final = frozenset(dir(builtins))
_OPAQUE: Final = (
    *_FUNCTIONS,
    ast.ClassDef,
    ast.Global,
    ast.Import,
    ast.ImportFrom,
    ast.Lambda,
    ast.Nonlocal,
    ast.Yield,
    ast.YieldFrom,
)
_MARKERS: Final = ("Depends", "Security")
_FASTAPI: Final = frozenset({"fastapi", "fastapi.param_functions"})
_MARKER: Final = re.compile(r"\b(?:Depends|Security)\s*\(")
_MARKER_BYTES: Final = re.compile(rb"\b(?:Depends|Security)\s*\(")
_BASE: Final[Mapping[str, str]] = {
    "app/__init__.py": '"""Application."""\n',
    "app/flags.py": "class Flag:\n    def on(self) -> bool: ...\n",
    "app/tenant.py": "def current_tenant() -> str: ...\n",
    "app/routers/__init__.py": '"""Routers."""\n',
}
_ROUTER: Final = (
    "from fastapi import APIRouter, Depends, HTTPException\n\n"
    "from app.flags import Flag\nfrom app.tenant import current_tenant\n\n\n"
    "class {name}Router:\n    def __init__(self, enabled: Flag) -> None:\n        self.enabled = enabled\n\n"
    "    async def _require_enabled(self) -> None:\n        if not self.enabled.on(current_tenant()):\n"
    "            raise HTTPException(404, '{name} are off')\n\n"
    "    def build(self) -> APIRouter:\n"
    "        return APIRouter(prefix='/{name}', dependencies=[Depends(self._require_enabled)])\n"
)
_SHARED: Final = (
    "from fastapi import APIRouter, Depends\n\nfrom app.flags import Flag, require_flag\n\n\n"
    "class RefundsRouter:\n    def __init__(self, enabled: Flag) -> None:\n        self.enabled = enabled\n\n"
    "    def build(self) -> APIRouter:\n"
    "        guard = require_flag(self.enabled, detail='Refunds are off')\n"
    "        return APIRouter(prefix='/refunds', dependencies=[Depends(guard)])\n"
)
_FOCUS: Final = "app/routers/refunds.py"


class _Guard(NamedTuple):
    path: Path
    function: _Function
    check: str


class _NotComparableError(Exception):
    pass


class _CopiedGuard(NamedTuple):
    guard: _Guard
    copies: Sequence[_Guard]


type _CopiedGuards = Mapping[Path, Sequence[_CopiedGuard]]

_COPIED_GUARDS: WeakKeyDictionary[ProjectIndexSet, _CopiedGuards] = WeakKeyDictionary()


@final
class NoCopiedRouteGuard(ProjectRule):
    id = "no-copied-route-guard"
    code = "SARJ836"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Write an access check that several routers share once.",
        rationale=(
            "Each new router that brings its own copy of an access check adds a place to change when the check does. "
            "A copy that is missed lets requests through that the other routers refuse, and nothing fails."
        ),
        remediation=(
            "Write one function that takes what differs, such as the flag and the error, and returns the dependency. "
            "Pass its result to Depends in each router and delete the copies."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Only checks that a module passes to FastAPI's Depends or Security by name are compared: its "
                "undecorated module-level functions, and methods passed as self.method inside their own class. The "
                "check must raise and must use at least one imported name."
            ),
            (
                "Everything but the raised error must be equal. Parameters keep their names, annotations and "
                "defaults, because FastAPI reads the request from them. Local variables may have other names, and "
                "async def equals def."
            ),
            (
                "Names are compared by the import they come from, and attributes of self by the annotation of the "
                "constructor parameter or class field that sets them. A check that uses another name of its own "
                "module, another method or an attribute without such an annotation is not compared."
            ),
            (
                "Copies in one module, in tests, in generated files and in packages that nothing links are not "
                "reported. Module-level copies of three or more statements that also raise the same error are "
                "reported by SARJ760 too."
            ),
        ),
        examples={
            "copied-flag-check": RuleExample(
                title="Two routers carry the same flag check",
                outcome=ExampleOutcome.MATCH,
                files={
                    **_BASE,
                    "app/routers/invoices.py": _ROUTER.format(name="Invoices"),
                    _FOCUS: _ROUTER.format(name="Refunds"),
                },
                focus_path=_FOCUS,
                expected_count=1,
                public=True,
            ),
            "shared-flag-check": RuleExample(
                title="One function makes the check for each router",
                outcome=ExampleOutcome.NO_MATCH,
                files={**_BASE, "app/routers/invoices.py": _ROUTER.format(name="Invoices"), _FOCUS: _SHARED},
                focus_path=_FOCUS,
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
            or context.generated
            or _for_tests(context.path)
            or _MARKER.search(context.source) is None
            or (unit := project.unit(context.path)) is None
        ):
            return []
        findings: list[Diagnostic] = []
        for guard, copies in _copied_guards(project).get(unit.path, ()):
            line = guard.function.lineno
            original = next((other for other in copies if _shares_code(context, project, guard, other)), None)
            if original is None or context.suppressions.is_suppressed(line, self.code):
                continue
            findings.append(
                Diagnostic(
                    context.path,
                    line,
                    guard.function.col_offset + 1,
                    self.code,
                    f"`{guard.function.name}` makes the same check as `{original.function.name}` in "
                    f"`{original.path.name}`; share one dependency that takes the error to raise.",
                    severity=Severity.WARNING,
                )
            )
        return findings


def _for_tests(path: Path) -> bool:
    return is_test_path(path) or is_test_support_path(path)


def _shares_code(context: PythonFileContext, project: ProjectIndexSet, guard: _Guard, other: _Guard) -> bool:
    session = context.session
    return other.path != guard.path and not session.nominal_project.proves_unlinked(
        guard.path, other.path, session.first_party, project
    )


def _copied_guards(project: ProjectIndexSet) -> _CopiedGuards:
    if (cached := _COPIED_GUARDS.get(project)) is not None:
        return cached
    found: dict[str, list[_Guard]] = defaultdict(list)
    for unit in project.source_units:
        if (
            _for_tests(unit.path)
            or not project.unit_may_match_regex(unit, _MARKER_BYTES, _MARKER)
            or project.is_generated_unit(unit)
            or (tree := unit.tree_without_keeping_it()) is None
        ):
            continue
        for guard in _ModuleReader(unit, tree).read():
            found[guard.check].append(guard)
    copied: dict[Path, list[_CopiedGuard]] = defaultdict(list)
    for guards in found.values():
        copies = sorted(guards, key=lambda item: (str(item.path), item.function.lineno))
        for guard in copies:
            copied[guard.path].append(_CopiedGuard(guard, copies))
    _COPIED_GUARDS[project] = copied
    return copied


class _ModuleReader:
    def __init__(self, unit: SourceUnit, tree: ast.Module) -> None:
        self._unit = unit
        self._tree = tree
        self._own_names = frozenset(_own_names(tree))
        self._imports = ImportIndex.from_tree(tree, module_scope_only=True)

    def read(self) -> Iterator[_Guard]:
        functions = {node.id for node in self._injected(self._tree) if isinstance(node, ast.Name)}
        for statement in self._tree.body:
            match statement:
                case ast.FunctionDef() | ast.AsyncFunctionDef():
                    yield from self._guards([statement], functions, None)
                case ast.ClassDef(body=body):
                    methods = {name for node in self._injected(statement) if (name := self_field(node)) is not None}
                    yield from self._guards(body, methods, statement)
                case _:
                    pass

    def resolve(self, name: str) -> str:
        if name in self._own_names:
            raise _NotComparableError
        if (symbol := self._unit.imports.get(name)) is not None:
            return f"{symbol.module}.{symbol.name}".rstrip(".")
        if name in _BUILTINS:
            return name
        raise _NotComparableError

    def _injected(self, tree: ast.AST) -> Iterator[ast.expr]:
        for node in walk_ast(tree):
            match node:
                case ast.Call(func=marker, args=[dependency, *_]) if self._is_marker(marker):
                    yield dependency
                case ast.Call(func=marker, keywords=keywords) if self._is_marker(marker):
                    yield from (keyword.value for keyword in keywords if keyword.arg == "dependency")
                case _:
                    pass

    def _is_marker(self, node: ast.expr) -> bool:
        return any(self._imports.resolves(node, sources=_FASTAPI, symbol=marker) for marker in _MARKERS)

    def _guards(
        self, statements: Sequence[ast.stmt], injected: Collection[str], owner: ast.ClassDef | None
    ) -> Iterator[_Guard]:
        for function in statements:
            if not isinstance(function, _FUNCTIONS) or function.name not in injected or not _can_be_shared(function):
                continue
            try:
                check = _Check(self, function, owner).describe()
            except _NotComparableError:
                continue
            if check is not None:
                yield _Guard(self._unit.path, function, check)


def _can_be_shared(function: _Function) -> bool:
    nodes = [node for statement in function.body for node in walk_ast(statement)]
    return (
        not function.decorator_list
        and function.args.vararg is None
        and function.args.kwarg is None
        and any(isinstance(node, ast.Raise) for node in nodes)
        and not any(isinstance(node, _OPAQUE) for node in nodes)
    )


@final
class _Check(ast.NodeTransformer):
    def __init__(self, module: _ModuleReader, function: _Function, owner: ast.ClassDef | None) -> None:
        self._module = module
        self._function = function
        self._owner = owner
        self._known = {parameter.arg: parameter.arg for parameter, _ in parameters_with_defaults(function.args)}
        self._fields: dict[str, int] = {}
        self._uses_import = False
        for node in walk_ast(function):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                self._known.setdefault(node.id, f"<{len(self._known)}>")

    def describe(self) -> str | None:
        for parameter, _ in parameters_with_defaults(self._function.args):
            match parameter.annotation:
                case ast.Constant(value=str()):
                    raise _NotComparableError
                case _:
                    pass
        absent = ast.Constant(...)
        request = [
            part or absent
            for parameter, default in parameters_with_defaults(self._function.args)
            for part in (parameter.annotation, default)
        ]
        signature = self.generic_visit(ast.Tuple(copy.deepcopy(request)))
        self._uses_import = False
        body = self._function.body[ast.get_docstring(self._function) is not None :]
        check = self.generic_visit(ast.Module(copy.deepcopy(body), []))
        parameters = [parameter.arg for parameter, _ in parameters_with_defaults(self._function.args)]
        return f"{parameters} {ast.dump(signature)} {ast.dump(check)}" if self._uses_import else None

    def visit_Raise(self, node: ast.Raise) -> ast.Raise:
        return ast.copy_location(ast.Raise(), node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> ast.AST:
        if node.value is None:
            return ast.Pass()
        return self.generic_visit(ast.Assign(targets=[node.target], value=node.value))

    def visit_Attribute(self, node: ast.Attribute) -> ast.AST:
        if self._owner is None or (field := self_field(node)) is None:
            return self.generic_visit(node)
        if not isinstance(node.ctx, ast.Load):
            raise _NotComparableError
        number = self._fields.setdefault(field, len(self._fields))
        return ast.Name(f"<self {number}: {self._field_type(self._owner, field)}>")

    def visit_Name(self, node: ast.Name) -> ast.Name:
        if self._owner is not None and node.id == "self":
            raise _NotComparableError
        if (known := self._known.get(node.id)) is not None:
            return ast.Name(known)
        self._uses_import |= node.id not in _BUILTINS
        return ast.Name(self._module.resolve(node.id))

    def _field_type(self, owner: ast.ClassDef, field: str) -> str:
        match [found for statement in owner.body for found in _field_annotations(statement, field)]:
            case [ast.expr() as annotation]:
                nodes = tuple(walk_ast(annotation))
            case _:
                raise _NotComparableError
        if any(isinstance(node, ast.Constant) and isinstance(node.value, str) for node in nodes):
            raise _NotComparableError
        names = [self._module.resolve(node.id) for node in nodes if isinstance(node, ast.Name)]
        return f"{ast.unparse(annotation)} {names}"


def _own_names(tree: ast.Module) -> Iterator[str]:
    for statement in tree.body:
        match statement:
            case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
                yield name
            case _:
                yield from assigned_names(walk_ast(statement))


def _field_annotations(statement: ast.stmt, field: str) -> Iterator[ast.expr | None]:
    match statement:
        case ast.AnnAssign(target=ast.Name(id=name), annotation=annotation) if name == field:
            yield annotation
        case ast.FunctionDef(name="__init__", args=arguments, body=body):
            parameters = {parameter.arg: parameter.annotation for parameter, _ in parameters_with_defaults(arguments)}
            for assignment in body:
                match assignment:
                    case ast.AnnAssign(target=target, value=ast.Name(id=name)) if self_field(target) == field:
                        yield parameters.get(name)
                    case ast.Assign(targets=[target], value=ast.Name(id=name)) if self_field(target) == field:
                        yield parameters.get(name)
                    case _:
                        pass
        case _:
            pass
