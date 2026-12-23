from __future__ import annotations

import ast
from typing import TYPE_CHECKING, final, override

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
from sarj_python_lint.rules._imports import TYPING_SOURCES
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Mapping

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit, SymbolRef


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
_PATH = "app/create_app.py"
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
        for parameter in _candidates(context, self.code):
            absent = None if parameter.annotation is None else _absent_member(parameter.annotation, context)
            name = _collaborator(project, unit, absent[0]) if absent is not None else None
            if absent is None or name is None:
                continue
            diagnostics.append(
                Diagnostic(
                    path=context.path,
                    line=parameter.lineno,
                    col=parameter.col_offset + 1,
                    code=self.code,
                    severity=Severity.ERROR,
                    message=(
                        f"`{parameter.arg}` accepts {absent[1]} for collaborator `{name}`; require it and pass a "
                        f"disabled implementation of `{name}` so call sites stay unconditional."
                    ),
                )
            )
        return diagnostics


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
