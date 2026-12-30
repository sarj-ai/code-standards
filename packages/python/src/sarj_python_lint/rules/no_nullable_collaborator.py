from __future__ import annotations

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
from sarj_python_lint.rules._ast_index import parent_map, walk as walk_ast
from sarj_python_lint.rules._ast_names import parameters_with_defaults
from sarj_python_lint.rules._binding_inventory import binding_names, enclosing_scope
from sarj_python_lint.rules._class_constructions import (
    constructions,
    constructor_parameters,
    defines,
    is_for_tests,
    resolve_name,
)
from sarj_python_lint.rules._imports import TYPING_SOURCES
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._project_index import SymbolRef


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._class_constructions import Construction, ConstructorParameter
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


_DATA_BASES = frozenset(
    {
        "BaseModel",
        "RootModel",
        "BaseSettings",
        "TypedDict",
        "NamedTuple",
        "Enum",
        "StrEnum",
        "IntEnum",
        "Exception",
        "BaseException",
    }
)
_VALUE_DECORATORS = frozenset({"attrs.define", "attrs.frozen", "attrs.mutable", "attr.s", "attr.attrs", "attr.define"})
_FUNCTIONS: Final = (ast.FunctionDef, ast.AsyncFunctionDef)
_CALLABLE_SOURCES: Final = frozenset({"collections.abc", *TYPING_SOURCES})
_PARTIAL: Final = SymbolRef("functools", "partial")
_PATH = "app/create_app.py"
_SWEEPER_PATH: Final = "app/sweeper.py"
_CONTRACT = (
    "from abc import ABC, abstractmethod\n\n\nclass CanaryService(ABC):\n"
    "    @abstractmethod\n    async def run(self) -> None: ...\n"
)
_BAD = (
    "from app.canary import CanaryService\n\n\n"
    "def create_app(*, canary_service: CanaryService | None = None) -> object:\n"
    "    return {'canary': canary_service}\n"
)
_GOOD = (
    "from app.canary import CanaryService\n\n\n"
    "def create_app(*, canary_service: CanaryService) -> object:\n"
    "    return {'canary': canary_service}\n"
)
_NULLABLE_FUNCTION: Final = """\
from collections.abc import Awaitable, Callable


class Sweeper:
    def __init__(self, *, on_finished: Callable[[], Awaitable[None]] | None) -> None:
        self._on_finished = on_finished

    async def sweep(self) -> None:
        if self._on_finished is not None:
            await self._on_finished()
"""
_REQUIRED_FUNCTION: Final = """\
from collections.abc import Awaitable, Callable


class Sweeper:
    def __init__(self, *, on_finished: Callable[[], Awaitable[None]]) -> None:
        self._on_finished = on_finished

    async def sweep(self) -> None:
        await self._on_finished()
"""
_ALWAYS_PASSES: Final = """\
from app.sweeper import Sweeper


def create_app(queue: Queue) -> Sweeper:
    async def start_next() -> None:
        await queue.start_next()

    return Sweeper(on_finished=start_next)
"""
_NEVER_PASSES: Final = (
    "from app.sweeper import Sweeper\n\n\ndef create_command() -> Sweeper:\n    return Sweeper(on_finished=None)\n"
)
_SOMETIMES_PASSES: Final = (
    f"{_ALWAYS_PASSES}\n\ndef create_command() -> Sweeper:\n    return Sweeper(on_finished=None)\n"
)


@final
class NoNullableCollaborator(ProjectRule):
    id = "no-nullable-collaborator"
    code = "SARJ751"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Pass a disabled implementation instead of None or a sentinel for a collaborator parameter.",
        rationale=(
            "A collaborator typed `Service | None` makes every consumer branch on absence, and the branches spread: "
            "platform's create_app turns three nullable canary services into 8 identity checks across 3 files. A "
            "disabled implementation of the same contract keeps every call site unconditional."
        ),
        remediation=(
            "Require the collaborator and pass a disabled implementation of its contract when the feature is off, "
            "for example a `DisabledCanaryService` whose operations report the disabled state. Keep `None` only "
            "when absence changes what the caller builds, such as a route that is not registered, and say so in "
            "an exact local exception."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks parameters of every function and method outside tests, test support, stubs and generated files "
                "annotated `X | None`, `None | X`, `Optional[X]` or `X | Literal[Enum.MEMBER]`, where X resolves "
                "through the project index to a first-party class that declares at least one public method."
            ),
            (
                "Also warns about a constructor parameter without a default whose X is a function: `Callable`, a top-level "
                "alias of it, or a class with `__call__`. It is reported only when every call outside tests that creates the "
                "class visibly passes a function: a lambda, a `functools.partial`, a function of the project, or a "
                "local name bound once to one of these. A bound method, a parameter that is passed on and unpacked "
                "arguments prove nothing, and a use of the class other than creating or annotating keeps it silent. "
                "Callers in another repository are not seen."
            ),
            (
                "Reports a parameter of either kind differently when every such call passes a literal `None`: then only "
                "tests pass one, and the finding advises deleting the parameter or passing what the class falls back to."
            ),
            (
                "Pydantic models and settings, TypedDict, NamedTuple, enums, exceptions, dataclasses and attrs classes are values, not "
                "collaborators, and are skipped, also through first-party bases, as are third-party types and "
                "unresolved names. A class whose own static or class method returns `Cls | None` is a result handle "
                "whose absence that factory reports, and is skipped."
            ),
            (
                "SARJ468 keeps defaulted constructor parameters and constructed fallbacks, including a parameter "
                "__init__ stores on self that another method fills in later. No autofix: a disabled "
                "implementation has to be written for the contract."
            ),
        ),
        examples={
            "nullable-service": RuleExample(
                title="An application factory accepts a nullable service",
                outcome=ExampleOutcome.MATCH,
                files={"app/__init__.py": '"""Application."""\n', "app/canary.py": _CONTRACT, _PATH: _BAD},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "required-service": RuleExample(
                title="The factory requires the service; a disabled implementation stands for off",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/__init__.py": '"""Application."""\n', "app/canary.py": _CONTRACT, _PATH: _GOOD},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "function-always-passed": RuleExample(
                title="The application always passes the function; only a test passes None",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/__init__.py": '"""Application."""\n',
                    _PATH: _ALWAYS_PASSES,
                    _SWEEPER_PATH: _NULLABLE_FUNCTION,
                    "tests/test_sweeper.py": (
                        "from app.sweeper import Sweeper\n\n\n"
                        "async def test_sweep() -> None:\n    await Sweeper(on_finished=None).sweep()\n"
                    ),
                },
                focus_path=_SWEEPER_PATH,
                expected_count=1,
                public=True,
                scenario="function",
            ),
            "function-required": RuleExample(
                title="The class requires the function; a test passes one that does nothing",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/__init__.py": '"""Application."""\n',
                    _PATH: _ALWAYS_PASSES,
                    _SWEEPER_PATH: _REQUIRED_FUNCTION,
                },
                focus_path=_SWEEPER_PATH,
                expected_count=0,
                public=True,
                scenario="function",
            ),
            "function-never-passed": RuleExample(
                title="The application always passes None; only a test passes a function",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/__init__.py": '"""Application."""\n',
                    _PATH: _NEVER_PASSES,
                    _SWEEPER_PATH: _NULLABLE_FUNCTION,
                },
                focus_path=_SWEEPER_PATH,
                expected_count=1,
            ),
            "function-sometimes-absent": RuleExample(
                title="A command creates the class without the function",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/__init__.py": '"""Application."""\n',
                    _PATH: _SOMETIMES_PASSES,
                    _SWEEPER_PATH: _NULLABLE_FUNCTION,
                },
                focus_path=_SWEEPER_PATH,
                expected_count=0,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.tree is None
            or context.generated
            or context.path.suffix == ".pyi"
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        project = self.project_indexes
        unit = project.unit(context.path) if project is not None else None
        if project is None or unit is None:
            return []
        diagnostics: list[Diagnostic] = []
        fixed = _fixed_parameters(context, project, unit)
        never_passed = {item.argument: item.owner for item in fixed if item.passes_none}
        for parameter in _candidates(context, self.code):
            absent = None if parameter.annotation is None else _absent_member(parameter.annotation, context)
            name = _collaborator(project, unit, absent[0]) if absent is not None else None
            if absent is None or name is None:
                continue
            owner = never_passed.get(parameter)
            advice = (
                ""
                if owner is None
                else (
                    f" But outside tests every `{owner}` is created with None, so it needs no disabled one: delete "
                    f"the parameter and its branch, or require the `{name}` that `{owner}` falls back to and pass it where "
                    f"`{owner}` is created."
                )
            )
            diagnostics.append(
                Diagnostic(
                    path=context.path,
                    line=parameter.lineno,
                    col=parameter.col_offset + 1,
                    code=self.code,
                    severity=Severity.ERROR,
                    message=(
                        f"`{parameter.arg}` accepts {absent[1]} for collaborator `{name}`; require it and pass a "
                        f"disabled implementation of `{name}` so call sites stay unconditional.{advice}"
                    ),
                )
            )
        diagnostics.extend(self._fixed_functions(context, fixed))
        return diagnostics

    def _fixed_functions(self, context: PythonFileContext, fixed: Sequence[_FixedParameter]) -> Iterator[Diagnostic]:
        checked = _candidates(context, self.code)
        for item in fixed:
            if not item.nullable.is_function or item.argument not in checked:
                continue
            name = item.argument.arg
            yield Diagnostic(
                path=context.path,
                line=item.argument.lineno,
                col=item.argument.col_offset + 1,
                code=self.code,
                severity=Severity.WARNING,
                message=(
                    f"`{name}` accepts a function, but outside tests every `{item.owner}` is created with None; "
                    f"delete the parameter and its branch, or require the function that `{item.owner}` falls back to "
                    f"and pass it where `{item.owner}` is created."
                    if item.passes_none
                    else f"`{name}` accepts {item.nullable.absence}, but outside tests every `{item.owner}` is created with a "
                    "function; require the function, delete the branch for its absence and let tests pass one that does "
                    "nothing."
                ),
            )


class _NullableParameter(NamedTuple):
    parameter: ConstructorParameter
    absence: str
    is_function: bool


class _FixedParameter(NamedTuple):
    nullable: _NullableParameter
    owner: str
    passes_none: bool

    @property
    def argument(self) -> ast.arg:
        return self.nullable.parameter.argument


def _fixed_parameters(context: PythonFileContext, project: ProjectIndexSet, unit: SourceUnit) -> list[_FixedParameter]:
    return [item for owner in _top_level_classes(context) for item in _fixed_in_class(context, project, unit, owner)]


def _fixed_in_class(
    context: PythonFileContext, project: ProjectIndexSet, unit: SourceUnit, owner: ast.ClassDef
) -> Iterator[_FixedParameter]:
    nullable = list(_nullable_parameters(context, project, unit, owner))
    if not nullable or unit.module is None:
        return
    production = (source for source in project.source_units if not is_for_tests(source))
    calls = constructions(project, SymbolRef(unit.module, owner.name), production)
    if not calls:
        return
    for item in nullable:
        if item.absence == "None" and all(_is_none(item.parameter.passed_in(call.call)) for call in calls):
            yield _FixedParameter(item, owner.name, passes_none=True)
        elif item.is_function and all(_passes_function(project, call, item.parameter) for call in calls):
            yield _FixedParameter(item, owner.name, passes_none=False)


def _nullable_parameters(
    context: PythonFileContext, project: ProjectIndexSet, unit: SourceUnit, owner: ast.ClassDef
) -> Iterator[_NullableParameter]:
    for parameter in _required_parameters(owner):
        annotation = parameter.argument.annotation
        absent = None if annotation is None else _absent_member(annotation, context)
        if absent is None:
            continue
        is_function = _is_function_type(project, unit, absent[0], context)
        if is_function or _collaborator(project, unit, absent[0]) is not None:
            yield _NullableParameter(parameter, absent[1], is_function)


def _is_none(value: ast.expr | None) -> bool:
    return isinstance(value, ast.Constant) and value.value is None


def _top_level_classes(context: PythonFileContext) -> list[ast.ClassDef]:
    return [item for item in context.tree.body if isinstance(item, ast.ClassDef)] if context.tree is not None else []


def _required_parameters(owner: ast.ClassDef) -> list[ConstructorParameter]:
    match [item for item in owner.body if isinstance(item, _FUNCTIONS) and item.name == "__init__"]:
        case [ast.FunctionDef(decorator_list=[]) as constructor] if not any(map(_creates_own_class, walk_ast(owner))):
            defaulted = {
                item.parameter for item in parameters_with_defaults(constructor.args) if item.default is not None
            }
            return [item for item in constructor_parameters(constructor) if item.argument not in defaulted]
        case _:
            return []


def _creates_own_class(node: ast.AST) -> bool:
    match node:
        case ast.Call(func=ast.Name(id="cls") | ast.Attribute(attr="__class__") | ast.Call(func=ast.Name(id="type"))):
            return True
        case _:
            return False


def _is_function_type(project: ProjectIndexSet, unit: SourceUnit, member: ast.expr, context: PythonFileContext) -> bool:
    head = member.value if isinstance(member, ast.Subscript) else member
    if context.module_imports.resolves(head, sources=_CALLABLE_SOURCES, symbol="Callable"):
        return True
    symbol = project.resolve(unit, head)
    source = None if symbol is None else project.source_unit(symbol.module)
    if symbol is None or source is None or source.tree is None:
        return False
    return any(_declares_function_type(item, symbol.name, source) for item in source.tree.body)


def _declares_function_type(item: ast.stmt, name: str, source: SourceUnit) -> bool:
    match item:
        case ast.ClassDef(name=declared, body=body):
            methods = {method.name for method in body if isinstance(method, _FUNCTIONS)}
            return declared == name and "__call__" in methods and all(method.startswith("_") for method in methods)
        case (
            ast.TypeAlias(name=ast.Name(id=declared), value=value)
            | ast.Assign(targets=[ast.Name(id=declared)], value=value)
            | ast.AnnAssign(target=ast.Name(id=declared), value=ast.expr() as value)
        ):
            target = resolve_name(source, value.value if isinstance(value, ast.Subscript) else value)
            return (
                declared == name
                and target is not None
                and target.name == "Callable"
                and target.module in _CALLABLE_SOURCES
            )
        case _:
            return False


def _passes_function(project: ProjectIndexSet, item: Construction, parameter: ConstructorParameter) -> bool:
    match parameter.passed_in(item.call):
        case ast.Name(id=name):
            return _names_function(project, item, name)
        case value:
            return value is not None and _builds_function(item.unit, value)


def _names_function(project: ProjectIndexSet, item: Construction, name: str) -> bool:
    parents = parent_map(item.tree)
    scope = enclosing_scope(parents, item.call)
    while scope is not None:
        bound = [
            node
            for node in walk_ast(scope)
            if node is not scope and name in binding_names(node) and enclosing_scope(parents, node) is scope
        ]
        if bound and (not isinstance(scope, ast.ClassDef) or enclosing_scope(parents, item.call) is scope):
            return len(bound) == 1 and _binds_function(project, item.unit, bound[0], parents)
        scope = enclosing_scope(parents, scope)
    return False


def _binds_function(
    project: ProjectIndexSet, unit: SourceUnit, node: ast.AST, parents: Mapping[ast.AST, ast.AST]
) -> bool:
    match node:
        case ast.FunctionDef(decorator_list=[]) | ast.AsyncFunctionDef(decorator_list=[]):
            return True
        case ast.alias(name=name, asname=asname):
            symbol = unit.imports.get(asname or name)
            return symbol is not None and defines(project, symbol, *_FUNCTIONS)
        case ast.Name():
            match parents.get(node):
                case ast.Assign(targets=[target], value=value) if target is node:
                    return _builds_function(unit, value)
                case ast.AnnAssign(value=ast.expr() as value):
                    return _builds_function(unit, value)
                case _:
                    return False
        case _:
            return False


def _builds_function(unit: SourceUnit, value: ast.expr) -> bool:
    match value:
        case ast.Lambda():
            return True
        case ast.Call(func=func):
            return resolve_name(unit, func) == _PARTIAL
        case _:
            return False


def _parameters(function: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[ast.arg, ...]:
    arguments = function.args
    return (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs)


def _candidates(context: PythonFileContext, code: str) -> list[ast.arg]:
    lazy = set[ast.arg]().union(*(_lazy_parameters(node) for node in context.nodes(ast.ClassDef)))
    parameters = (
        parameter
        for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
        for parameter in _parameters(function)
    )
    return [
        parameter
        for parameter in parameters
        if parameter not in lazy and not context.suppressions.is_suppressed(parameter.lineno, code)
    ]


def _lazy_parameters(node: ast.ClassDef) -> set[ast.arg]:
    methods = [item for item in node.body if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef)]
    if (init := next((method for method in methods if method.name == "__init__"), None)) is None:
        return set()
    filled = set[str]().union(*(_assigned(method) for method in methods if method is not init))
    stored = _stored(init)
    return {parameter for parameter in _parameters(init) if stored.get(parameter.arg) in filled}


def _assigned(method: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    names: set[str] = set()
    for node in walk_ast(method):
        match node:
            case ast.Assign():
                names.update(_self_targets(node))
            case ast.AnnAssign(target=ast.Attribute(value=ast.Name(id="self"), attr=attr), value=ast.expr()):
                names.add(attr)
            case _:
                pass
    return names


def _stored(init: ast.FunctionDef | ast.AsyncFunctionDef) -> dict[str, str]:
    stored: dict[str, str] = {}
    for statement in init.body:
        match statement:
            case ast.Assign(value=ast.Name(id=param)):
                for name in _self_targets(statement):
                    stored[param] = name
            case ast.AnnAssign(target=ast.Attribute(value=ast.Name(id="self"), attr=name), value=ast.Name(id=param)):
                stored[param] = name
            case _:
                pass
    return stored


def _self_targets(statement: ast.Assign) -> list[str]:
    return [
        target.attr
        for target in statement.targets
        if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id == "self"
    ]


def _absent_member(annotation: ast.expr, context: PythonFileContext) -> tuple[ast.expr, str] | None:
    while (
        isinstance(annotation, ast.Subscript)
        and isinstance(annotation.slice, ast.Tuple)
        and annotation.slice.elts
        and context.module_imports.resolves(annotation.value, sources=TYPING_SOURCES, symbol="Annotated")
    ):
        annotation = annotation.slice.elts[0]
    match annotation:
        case ast.Subscript(value=value, slice=member) if context.module_imports.resolves(
            value, sources=TYPING_SOURCES, symbol="Optional"
        ):
            return member, "None"
        case ast.Subscript(value=value, slice=ast.Tuple(elts=[left, right])) if context.module_imports.resolves(
            value, sources=TYPING_SOURCES, symbol="Union"
        ):
            return _absent_pair(left, right, context)
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            return _absent_pair(left, right, context)
        case _:
            return None


def _absent_pair(left: ast.expr, right: ast.expr, context: PythonFileContext) -> tuple[ast.expr, str] | None:
    for member, other in ((left, right), (right, left)):
        if isinstance(other, ast.Constant) and other.value is None:
            return member, "None"
        if (sentinel := _enum_sentinel(other, context)) is not None:
            return member, f"the sentinel `{sentinel}`"
    return None


def _enum_sentinel(annotation: ast.expr, context: PythonFileContext) -> str | None:
    match annotation:
        case ast.Subscript(value=value, slice=ast.Attribute() as member) if context.module_imports.resolves(
            value, sources=TYPING_SOURCES, symbol="Literal"
        ):
            return ast.unparse(member)
        case _:
            return None


def _collaborator(project: ProjectIndexSet, unit: SourceUnit, member: ast.expr) -> str | None:
    if not isinstance(member, ast.Name | ast.Attribute):
        return None
    summary = project.class_for(unit, member)
    if (
        summary is None
        or summary.is_enum
        or any(base.name in _DATA_BASES for base in project.ancestors(summary.symbol))
    ):
        return None
    source = project.source_unit(summary.symbol.module)
    tree = source.tree if source is not None else None
    declaration = next(
        (
            item
            for item in (tree.body if tree is not None else ())
            if isinstance(item, ast.ClassDef) and item.name == summary.symbol.name
        ),
        None,
    )
    if (
        source is None
        or declaration is None
        or any(_value_decorator(decorator, source.imports) for decorator in declaration.decorator_list)
        or any(_optional_self_factory(item, declaration.name) for item in declaration.body)
    ):
        return None
    return summary.symbol.name if any(_public_operation(item) for item in declaration.body) else None


def _optional_self_factory(item: ast.stmt, name: str) -> bool:
    if (
        not isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef)
        or item.returns is None
        or not any(
            isinstance(decorator, ast.Name) and decorator.id in {"staticmethod", "classmethod"}
            for decorator in item.decorator_list
        )
    ):
        return False
    return _returns_optional_self(item.returns, name)


def _returns_optional_self(returns: ast.expr, name: str) -> bool:
    targets = {name, "Self"}
    match returns:
        case ast.BinOp(left=ast.Name(id=target), op=ast.BitOr(), right=ast.Constant(value=None)):
            return target in targets
        case ast.BinOp(left=ast.Constant(value=None), op=ast.BitOr(), right=ast.Name(id=target)):
            return target in targets
        case ast.Subscript(value=ast.Name(id="Optional") | ast.Attribute(attr="Optional"), slice=ast.Name(id=target)):
            return target in targets
        case ast.Subscript(
            value=ast.Name(id="Union") | ast.Attribute(attr="Union"),
            slice=ast.Tuple(elts=[left, right]),
        ):
            return any(
                isinstance(first, ast.Name)
                and first.id in targets
                and isinstance(second, ast.Constant)
                and second.value is None
                for first, second in ((left, right), (right, left))
            )
        case _:
            return False


def _value_decorator(decorator: ast.expr, imports: Mapping[str, SymbolRef]) -> bool:
    match decorator.func if isinstance(decorator, ast.Call) else decorator:
        case ast.Name(id=name):
            symbol = imports.get(name)
            qualified = name if symbol is None else f"{symbol.module}.{symbol.name}"
        case ast.Attribute(value=ast.Name(id=owner), attr=name):
            qualified = f"{owner}.{name}"
        case _:
            return False
    return qualified.rsplit(".", 1)[-1] == "dataclass" or qualified in _VALUE_DECORATORS


def _public_operation(item: ast.stmt) -> bool:
    match item:
        case (
            ast.FunctionDef(name=name, decorator_list=decorators)
            | ast.AsyncFunctionDef(name=name, decorator_list=decorators)
        ):
            return not name.startswith("_") and not any(
                isinstance(decorator, ast.Name) and decorator.id in {"property", "staticmethod", "classmethod"}
                for decorator in decorators
            )
        case _:
            return False
