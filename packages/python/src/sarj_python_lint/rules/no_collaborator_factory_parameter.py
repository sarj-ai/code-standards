from __future__ import annotations

import ast
from collections.abc import Sequence
from typing import TYPE_CHECKING, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_index import children as child_nodes, walk as walk_ast
from sarj_python_lint.rules._imports import TYPING_SOURCES
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


_CALLABLE_SOURCES = TYPING_SOURCES | {"collections.abc"}
_CONTEXT_MANAGERS = frozenset(
    {
        "contextlib.AbstractAsyncContextManager",
        "contextlib.AbstractContextManager",
        "typing.AsyncContextManager",
        "typing.ContextManager",
    }
)
_VALUES = frozenset(
    {
        "bool",
        "bytes",
        "date",
        "datetime",
        "Decimal",
        "float",
        "int",
        "str",
        "time",
        "timedelta",
        "UUID",
        "Awaitable",
        "Coroutine",
    }
)
_PATH = "app/model_probe.py"
_BAD = (
    "from collections.abc import Callable\n\nimport httpx\n\n\nclass ModelProbe:\n"
    "    def __init__(self, *, client_factory: Callable[[], httpx.AsyncClient]) -> None:\n"
    "        self.client_factory = client_factory\n\n"
    "    async def check(self, url: str) -> int:\n"
    "        async with self.client_factory() as client:\n"
    "            return (await client.get(url)).status_code\n"
)
_GOOD = (
    "import httpx\n\n\nclass ModelProbe:\n"
    "    def __init__(self, *, client: httpx.AsyncClient) -> None:\n"
    "        self.client = client\n\n"
    "    async def check(self, url: str) -> int:\n"
    "        return (await self.client.get(url)).status_code\n"
)


@final
class NoCollaboratorFactoryParameter(Rule):
    id = "no-collaborator-factory-parameter"
    code = "SARJ750"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Pass a constructed collaborator instead of a factory whose inputs the caller already holds.",
        rationale=(
            "A factory called without inputs of its own cannot vary its product, so a constructor that takes one either builds the "
            "collaborator once, which the caller could have done, or builds a fresh short-lived resource on every "
            "operation, which rebuilds connection pools and hides the resource's lifetime from the composition root."
        ),
        remediation=(
            "Take the constructed collaborator as the parameter. For a resource opened per operation, open one "
            "long-lived client or pool at the composition root (application lifespan, worker main) and inject it."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks __init__ parameters annotated Callable[..., X] from typing or collections.abc, or type[X], in "
                "production code. A parameter is reported when __init__ calls it exactly once and assigns the product "
                "to self, passing no arguments or only constants and other parameters of the same __init__, so the "
                "caller already holds every input; or when __init__ stores it on self and another method of the class "
                "enters `self.<attribute>()` as a with or async with item. Standard-library context managers "
                "annotated to yield None can provide a fresh lifecycle scope without returning a collaborator, "
                "so the second case skips those factories."
            ),
            (
                "Injected clocks, sleeps and value producers are functions, not collaborator factories: products named "
                "bool, bytes, date, datetime, Decimal, float, int, str, time, timedelta or UUID, and Awaitable or "
                "Coroutine products, are skipped."
            ),
            (
                "Factories called with self or with values computed in __init__, called lazily outside a with item, "
                "or passed on to other calls are real factories or cycle breakers and are not reported. Tests and test "
                "support are skipped."
            ),
        ),
        examples={
            "client-factory": RuleExample(
                title="A probe opens a client from a factory on every check",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BAD},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "injected-client": RuleExample(
                title="The probe receives the client",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _GOOD},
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
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        return [
            Diagnostic(
                path=context.path,
                line=parameter.lineno,
                col=parameter.col_offset + 1,
                code=self.code,
                severity=Severity.ERROR,
                message=f"`{parameter.arg}` is a {use}; pass the constructed collaborator instead.",
            )
            for node in context.nodes(ast.ClassDef)
            for parameter, use in _factory_parameters(node, context.module_imports)
            if not context.suppressions.is_suppressed(parameter.lineno, self.code)
        ]


def _factory_parameters(node: ast.ClassDef, imports: ImportIndex) -> list[tuple[ast.arg, str]]:
    init = next((item for item in node.body if isinstance(item, ast.FunctionDef) and item.name == "__init__"), None)
    if init is None or not init.args.args:
        return []
    receiver = init.args.args[0].arg
    return [
        (parameter, use)
        for parameter in (*init.args.args[1:], *init.args.kwonlyargs)
        if (product := _factory_product(parameter.annotation, imports)) is not None
        if (use := _use(node, init, receiver, parameter.arg, effect_only=_effect_only(product, imports))) is not None
    ]


def _factory_product(annotation: ast.expr | None, imports: ImportIndex) -> ast.expr | None:
    match annotation:
        case ast.Subscript(value=value, slice=ast.Tuple(elts=[ast.List(), product])) if imports.resolves(
            value, sources=_CALLABLE_SOURCES, symbol="Callable"
        ):
            return product if _collaborator(product) else None
        case ast.Subscript(value=ast.Name(id="type"), slice=product) if imports.builtin_is_unshadowed("type"):
            return product if _collaborator(product) else None
        case _:
            return None


def _collaborator(product: ast.expr) -> bool:
    match product:
        case (
            ast.Name(id=name)
            | ast.Attribute(attr=name)
            | ast.Subscript(value=ast.Name(id=name) | ast.Attribute(attr=name))
        ):
            return name not in _VALUES
        case _:
            return False


def _effect_only(product: ast.expr, imports: ImportIndex) -> bool:
    match product:
        case ast.Subscript(
            value=manager, slice=ast.Constant(value=None) | ast.Tuple(elts=[ast.Constant(value=None), _])
        ):
            return imports.resolved_qualified_name(manager) in _CONTEXT_MANAGERS
        case _:
            return False


def _use(cls: ast.ClassDef, init: ast.FunctionDef, receiver: str, name: str, *, effect_only: bool) -> str | None:
    reads = [
        read
        for read in walk_ast(init)
        if isinstance(read, ast.Name) and read.id == name and isinstance(read.ctx, ast.Load)
    ]
    if len(reads) != 1:
        return None
    parents = {child: parent for parent in walk_ast(init) for child in child_nodes(parent)}
    parent = parents.get(reads[0])
    match parent:
        case ast.Call(func=func) if func is reads[0]:
            return _called_once(init, receiver, parent, parents.get(parent))
        case (
            ast.Assign(targets=[ast.Attribute(value=ast.Name(id=owner), attr=attribute)])
            | ast.AnnAssign(target=ast.Attribute(value=ast.Name(id=owner), attr=attribute))
        ) if owner == receiver and not effect_only:
            method = _entering_method(cls, init, attribute)
            return None if method is None else f"zero-argument factory called for each `{method}` call"
        case _:
            return None


def _called_once(init: ast.FunctionDef, receiver: str, call: ast.Call, statement: ast.AST | None) -> str | None:
    match statement:
        case (
            ast.Assign(targets=[ast.Attribute(value=ast.Name(id=owner))])
            | ast.AnnAssign(target=ast.Attribute(value=ast.Name(id=owner)))
        ) if owner == receiver:
            values = [*call.args, *(keyword.value for keyword in call.keywords)]
            if not values:
                return "zero-argument factory called once in __init__"
            if _held(init, receiver, values):
                return "factory called once in __init__ only on constants and its caller's own arguments"
            return None
        case _:
            return None


def _held(init: ast.FunctionDef, receiver: str, values: Sequence[ast.expr]) -> bool:
    arguments = init.args
    parameters = {argument.arg for argument in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs)}
    return all(
        isinstance(value, ast.Constant) or (isinstance(value, ast.Name) and value.id in parameters - {receiver})
        for value in values
    )


def _entering_method(cls: ast.ClassDef, init: ast.FunctionDef, attribute: str) -> str | None:
    for method in cls.body:
        if method is init or not isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef) or not method.args.args:
            continue
        receiver = method.args.args[0].arg
        for item in walk_ast(method):
            match item:
                case ast.withitem(
                    context_expr=ast.Call(
                        func=ast.Attribute(value=ast.Name(id=owner), attr=called), args=[], keywords=[]
                    )
                ) if owner == receiver and called == attribute:
                    return method.name
                case _:
                    pass
    return None
