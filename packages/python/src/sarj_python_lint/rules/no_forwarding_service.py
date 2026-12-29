import ast
from collections.abc import Mapping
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
from sarj_python_lint.rules._ast_names import is_none, parameters_with_defaults, self_field
from sarj_python_lint.rules._docstrings import without_docstring
from sarj_python_lint.rules._imports import ABC_SOURCES, TYPING_SOURCES
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


class _Collaborator(NamedTuple):
    field: str
    annotation: ast.expr


_MIN_METHODS: Final = 2
_DATACLASS_SOURCES: Final = frozenset({"dataclasses"})
_STORE_PATH: Final = "shop/coupon_store.py"
_PATH: Final = "shop/coupon_service.py"
_PROJECT: Final[Mapping[str, str]] = {
    "pyproject.toml": '[project]\nname = "shop"\nversion = "0.1.0"\n',
    "shop/__init__.py": '"""Shop."""\n',
    _STORE_PATH: """\
from abc import ABC, abstractmethod


class CouponStore(ABC):
    @abstractmethod
    async def add(self, code: str) -> None: ...

    @abstractmethod
    async def list_all(self) -> list[str]: ...
""",
}
_SERVICE: Final = """\
from shop.coupon_store import CouponStore


class CouponService:
    def __init__(self, store: CouponStore) -> None:
        self._store = store

    async def add(self, code: str) -> None:
        await self._store.add(code)

    async def list_all(self) -> list[str]:
        return await self._store.list_all()


class CouponRouter:
    def __init__(self, coupons: CouponService) -> None:
        self._coupons = coupons
"""
_DIRECT: Final = """\
from shop.coupon_store import CouponStore


class CouponRouter:
    def __init__(self, coupons: CouponStore) -> None:
        self._coupons = coupons
"""


@final
class NoForwardingService(ProjectRule):
    id = "no-forwarding-service"
    code = "SARJ831"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Use a collaborator directly instead of a class that only forwards to it.",
        rationale=(
            "A class whose every method calls the method of the same name on one injected object, with the same "
            "arguments, decides nothing. Each new operation must be written in the store, in its contract, in the "
            "class and often in a second contract, and a reader looks for a rule that is not there."
        ),
        remediation=(
            "Give the callers the collaborator itself and delete the class and its contract. When callers must see "
            "only some operations, type them against a small `Protocol`, which the collaborator satisfies as it is. "
            "Add the class back when it has a rule to hold."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports a module-level class outside tests that keeps one constructor argument, or one dataclass "
                "field, and has at least two methods, all public. Every method must be one call of the same-named "
                "method on that field that passes each parameter once and unchanged."
            ),
            (
                "The collaborator must be a class of the same project. A class over a library client, a container or "
                "a callback stays silent, because it can be the adapter that keeps the library out of other modules."
            ),
            (
                "A class with one method that renames, validates, logs, converts or adds a default other than `None` "
                "stays silent, and so does one with a property, a decorated or private method, or class state. A "
                "result that the class does not return is still forwarding."
            ),
            (
                "A class may extend abstract classes or protocols of its own module when no other production class "
                "extends them. An imported base, a base that the collaborator shares, as in a decorator, or a "
                "production subclass keeps the class silent."
            ),
        ),
        examples={
            "forwarding-service": RuleExample(
                title="The service repeats the store's methods",
                outcome=ExampleOutcome.MATCH,
                files={**_PROJECT, _PATH: _SERVICE},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "direct-store": RuleExample(
                title="The router uses the store",
                outcome=ExampleOutcome.NO_MATCH,
                files={**_PROJECT, _PATH: _DIRECT},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "service-with-a-rule": RuleExample(
                title="One method holds a rule",
                outcome=ExampleOutcome.NO_MATCH,
                files={**_PROJECT, _PATH: _SERVICE.replace("_store.add(code)", "_store.add(code.upper())")},
                focus_path=_PATH,
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        project = context.session.project
        if (
            project is None
            or context.generated
            or _is_test_or_support(context.path)
            or context.tree is None
            or (unit := project.unit(context.path)) is None
        ):
            return []
        return [
            Diagnostic(
                context.path,
                node.lineno,
                node.col_offset + 1,
                self.code,
                f"Every method of `{node.name}` only calls the same method on `self.{collaborator.field}`; give its "
                f"callers the `{ast.unparse(collaborator.annotation)}` directly and delete this class.",
                severity=Severity.WARNING,
            )
            for node in context.tree.body
            if isinstance(node, ast.ClassDef)
            and (collaborator := _forwarded_collaborator(node, context.module_imports)) is not None
            and project.class_for(unit, collaborator.annotation) is not None
            and _stands_alone(node, collaborator, context, project, unit)
            and not context.suppressions.is_suppressed(node.lineno, self.code)
        ]


def _is_test_or_support(path: Path) -> bool:
    return is_test_path(path) or is_test_support_path(path)


def _forwarded_collaborator(node: ast.ClassDef, imports: ImportIndex) -> _Collaborator | None:
    fields: list[_Collaborator] = []
    methods: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
    dataclass = any(_is_dataclass(decorator, imports) for decorator in node.decorator_list)
    if not all(
        _is_dataclass(decorator, imports) or imports.resolves(decorator, sources=TYPING_SOURCES, symbol="final")
        for decorator in node.decorator_list
    ):
        return None
    for statement in node.body:
        match statement:
            case ast.Expr(value=ast.Constant(value=str())) | ast.Pass():
                pass
            case ast.AnnAssign(target=ast.Name(id=name), annotation=annotation, value=None) if dataclass:
                fields.append(_Collaborator(name, annotation))
            case ast.FunctionDef(name="__init__") if not dataclass:
                if (stored := _stored_collaborator(statement)) is None:
                    return None
                fields.append(stored)
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                methods.append(statement)
            case _:
                return None
    if len(fields) != 1 or len(methods) < _MIN_METHODS:
        return None
    collaborator = fields[0]
    return collaborator if all(_forwards(method, collaborator.field, imports) for method in methods) else None


def _is_dataclass(decorator: ast.expr, imports: ImportIndex) -> bool:
    reference = decorator.func if isinstance(decorator, ast.Call) else decorator
    return imports.resolves(reference, sources=_DATACLASS_SOURCES, symbol="dataclass")


def _stored_collaborator(constructor: ast.FunctionDef) -> _Collaborator | None:
    parameters = parameters_with_defaults(constructor.args)[1:]
    if constructor.args.vararg is not None or constructor.args.kwarg is not None or constructor.decorator_list:
        return None
    match parameters, without_docstring(constructor.body):
        case (
            [(ast.arg(arg=parameter, annotation=ast.expr() as annotation), None)],
            [
                ast.Assign(targets=[target], value=ast.Name(id=stored))
                | ast.AnnAssign(target=target, value=ast.Name(id=stored))
            ],
        ) if stored == parameter and (field := self_field(target)) is not None:
            return _Collaborator(field, annotation)
        case _:
            return None


def _forwards(method: ast.FunctionDef | ast.AsyncFunctionDef, field: str, imports: ImportIndex) -> bool:
    if (
        method.name.startswith("_")
        or method.args.vararg is not None
        or method.args.kwarg is not None
        or not all(
            imports.resolves(decorator, sources=TYPING_SOURCES, symbol="override")
            for decorator in method.decorator_list
        )
    ):
        return False
    match without_docstring(method.body):
        case [ast.Return(value=ast.expr() as value) | ast.Expr(value=value)]:
            pass
        case _:
            return False
    if isinstance(method, ast.AsyncFunctionDef):
        if not isinstance(value, ast.Await):
            return False
        value = value.value
    match value:
        case ast.Call(func=ast.Attribute(value=receiver, attr=name)) if (
            name == method.name and self_field(receiver) == field
        ):
            return _passes_parameters(method.args, value)
        case _:
            return False


def _passes_parameters(arguments: ast.arguments, call: ast.Call) -> bool:
    parameters = parameters_with_defaults(arguments)[1:]
    positional = [parameter.arg for parameter in (*arguments.posonlyargs, *arguments.args)][1:]
    passed = [argument.id if isinstance(argument, ast.Name) else None for argument in call.args]
    named = [
        keyword.arg if isinstance(keyword.value, ast.Name) and keyword.value.id == keyword.arg else None
        for keyword in call.keywords
    ]
    return (
        passed == positional[: len(passed)]
        and sorted(filter(None, (*passed, *named))) == sorted(parameter.arg for parameter, _ in parameters)
        and None not in named
        and all(default is None or is_none(default) for _, default in parameters)
    )


def _stands_alone(
    node: ast.ClassDef,
    collaborator: _Collaborator,
    context: PythonFileContext,
    project: ProjectIndexSet,
    unit: SourceUnit,
) -> bool:
    if node.keywords or node.type_params or context.tree is None:
        return False
    local = {statement.name: statement for statement in context.tree.body if isinstance(statement, ast.ClassDef)}
    shared = project.resolve(unit, collaborator.annotation)
    for base in node.bases:
        if (
            not isinstance(base, ast.Name)
            or (contract := local.get(base.id)) is None
            or not _is_contract(contract, context.module_imports)
            or project.resolve(unit, base) == shared
            or _extended_in_production(base.id, project, unit, besides=node.name)
        ):
            return False
    return not _extended_in_production(node.name, project, unit)


def _is_contract(node: ast.ClassDef, imports: ImportIndex) -> bool:
    if len(node.bases) != 1 or node.keywords:
        return False
    if imports.resolves(node.bases[0], sources=TYPING_SOURCES, symbol="Protocol"):
        return True
    return imports.resolves(node.bases[0], sources=ABC_SOURCES, symbol="ABC") and all(
        any(
            imports.resolves(decorator, sources=ABC_SOURCES, symbol="abstractmethod")
            for decorator in item.decorator_list
        )
        for item in node.body
        if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef)
    )


def _extended_in_production(
    name: str, project: ProjectIndexSet, unit: SourceUnit, *, besides: str | None = None
) -> bool:
    return any(
        (path, subclass) != (unit.path, besides) and not _is_test_or_support(path)
        for path, subclass in project.direct_subclasses(unit, name)
    )
