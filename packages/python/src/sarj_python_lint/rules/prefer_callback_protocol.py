import ast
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
from sarj_python_lint.rules._imports import TYPING_SOURCES
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._state_machine_ast import is_dataclass


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext


_SOURCES = TYPING_SOURCES | {"collections.abc"}
_OPAQUE = frozenset({"Any", "object", "typing.Any"})
_PATH = "app/webhooks.py"
_BAD = """\
from collections.abc import Awaitable, Callable


class WebhookPolicies:
    def __init__(self, enforced: Callable[[OrganizationId], Awaitable[bool | None]]) -> None:
        self._enforced = enforced

    async def blocks(self, organization_id: OrganizationId) -> bool:
        return await self._enforced(organization_id) is True
"""
_GOOD = """\
from enum import StrEnum
from typing import Protocol


class Enforcement(StrEnum):
    ON = "on"
    OFF = "off"
    UNKNOWN = "unknown"


class EnforcementLookup(Protocol):
    async def __call__(self, organization_id: OrganizationId, /) -> Enforcement: ...


class WebhookPolicies:
    def __init__(self, enforcement: EnforcementLookup) -> None:
        self._enforcement = enforcement

    async def blocks(self, organization_id: OrganizationId) -> bool:
        return await self._enforcement(organization_id) is Enforcement.ON
"""
_SLEEP = """\
from collections.abc import Awaitable, Callable


class Poller:
    def __init__(self, sleep: Callable[[float], Awaitable[None]]) -> None:
        self._sleep = sleep
"""


@final
class PreferCallbackProtocol(Rule):
    id = "prefer-callback-protocol"
    code = "SARJ827"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Declare a callback Protocol for an injected async function that takes arguments and returns a value.",
        rationale=(
            "An inline Callable drops the names of the arguments, spells an async function as a nested Awaitable, "
            "and has no name to look up. The reader of the constructor has to open the implementation to learn what "
            "to pass and what each result means."
        ),
        remediation=(
            "Pass the value itself when the caller already has it. Otherwise declare a Protocol beside its consumer "
            "with `async def __call__(self, organization_id: OrganizationId, /) -> Enforcement: ...`. Functions, "
            "bound methods and functools.partial satisfy it, so wiring stays the same. Keep `/` unless callers pass "
            "keywords. Return an enum instead of `bool | None` when None is a third outcome. Two exceptions: a `type` "
            "alias when the types already say everything or many constructors share the signature, and an ABC with "
            "named methods when the dependency has several operations. Guide: https://github.com/sarj-ai/"
            "code-standards/blob/main/plugins/sarj-skills/commands/service-layer.md#injected-callables"
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks `__init__` parameters and dataclass fields annotated inline as `Callable[[A, ...], Awaitable[R]]` or Coroutine, alone or in a union such as `| None`. A named alias or Protocol is accepted, and an alias to a `bool | None` result is not reported.",
            "Functions without arguments or whose arguments are all type parameters, object or Any (generic adapters), functions whose awaited result is None, object or Any (sleeps, hooks and notifications), synchronous functions, `Callable[..., R]` (SARJ473) and registries such as `Mapping[str, Callable[...]]` are not reported.",
            "Parameters of ordinary functions and methods, return types, locals, aliases and quoted annotations are not checked. Tests, test support and generated files are skipped.",
        ),
        examples={
            "inline-async-lookup": RuleExample(
                title="The constructor hides what the lookup takes and what None means",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BAD},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "callback-protocol": RuleExample(
                title="A callback Protocol names the argument and every result",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _GOOD},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "inline-sleep": RuleExample(
                title="A sleep has no result to explain",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/poller.py": _SLEEP},
                focus_path="app/poller.py",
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
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        return [
            Diagnostic(
                path=context.path,
                line=dependency.lineno,
                col=dependency.col_offset + 1,
                code=self.code,
                severity=Severity.WARNING,
                message=_message(dependency, result),
            )
            for owner in context.nodes(ast.ClassDef)
            for dependency in _dependencies(owner)
            if (result := _awaited_result(dependency.annotation, context)) is not None
            and not context.suppressions.is_suppressed(dependency.lineno, self.code)
        ]


def _message(dependency: ast.arg | ast.AnnAssign, result: ast.expr) -> str:
    name = dependency.arg if isinstance(dependency, ast.arg) else ast.unparse(dependency.target)
    message = (
        f"`{name}` is an async function typed as an inline `Callable`, which drops its argument names; declare a "
        "callback Protocol with `async def __call__`"
    )
    if _members(result) == {"bool", "None"}:
        return f"{message} and return an enum that names what `None` means instead of `{ast.unparse(result)}`."
    return f"{message}."


def _dependencies(owner: ast.ClassDef) -> Iterator[ast.arg | ast.AnnAssign]:
    record = is_dataclass(owner)
    for statement in owner.body:
        match statement:
            case ast.FunctionDef(name="__init__", decorator_list=[], args=arguments):
                yield from (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs)
            case ast.AnnAssign() if record:
                yield statement
            case _:
                pass


def _awaited_result(annotation: ast.expr | None, context: PythonFileContext) -> ast.expr | None:
    imports = context.module_imports
    match annotation:
        case ast.BinOp(op=ast.BitOr(), left=left, right=right):
            return _awaited_result(left, context) or _awaited_result(right, context)
        case ast.Subscript(
            value=carrier,
            slice=ast.Tuple(elts=[ast.List(elts=arguments), ast.Subscript(value=awaitable, slice=payload)]),
        ) if imports.resolves(carrier, sources=_SOURCES, symbol="Callable"):
            pass
        case _:
            return None
    match imports.resolved_symbol(awaitable, sources=_SOURCES), payload:
        case "Awaitable", result:
            pass
        case "Coroutine", ast.Tuple(elts=[_, _, result]):
            pass
        case _:
            return None
    if all(_members(argument) <= _OPAQUE | context.type_parameter_names for argument in arguments):
        return None
    return None if _members(result) <= _OPAQUE | {"None"} else result


def _members(annotation: ast.expr) -> set[str]:
    match annotation:
        case ast.BinOp(op=ast.BitOr(), left=left, right=right):
            return _members(left) | _members(right)
        case _:
            return {ast.unparse(annotation)}
