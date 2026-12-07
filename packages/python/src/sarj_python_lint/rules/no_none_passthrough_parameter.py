from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._paths import is_generated, is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext


type _Function = ast.FunctionDef | ast.AsyncFunctionDef

_LEADING_STATEMENTS: Final = 3
_VALIDATOR_DECORATORS: Final = frozenset({"field_validator", "model_validator", "validator", "root_validator"})
_PATH = "app/scenario_router.py"
_IMPORTS = "from app.models import CustomScenarioConfig, UpsertCustomScenarioConfig\n\n\n"
_BAD = _IMPORTS + (
    "def keep_stored_use_cases(\n"
    "    config: UpsertCustomScenarioConfig | None, stored: CustomScenarioConfig\n"
    ") -> None:\n"
    "    if config is None:\n"
    "        return\n"
    "    config.knowledge_base_use_cases = {\n"
    "        kb_id: case for kb_id, case in stored.knowledge_base_use_cases.items() if kb_id in config.knowledge_base_ids\n"
    "    }\n"
)
_GOOD = _IMPORTS + (
    "def keep_stored_use_cases(config: UpsertCustomScenarioConfig, stored: CustomScenarioConfig) -> None:\n"
    "    config.knowledge_base_use_cases = {\n"
    "        kb_id: case for kb_id, case in stored.knowledge_base_use_cases.items() if kb_id in config.knowledge_base_ids\n"
    "    }\n"
)
_ROUTER = _IMPORTS + "class ScenarioRouter:\n"
_SAVE = "    async def save(self, config: UpsertCustomScenarioConfig | None, stored: CustomScenarioConfig) -> None:\n"
_USE_CASES = (
    "        config.knowledge_base_use_cases = {\n"
    "            key: case for key, case in stored.knowledge_base_use_cases.items() if key in config.knowledge_base_ids\n"
    "        }\n"
)
_DIRECT_AWAIT = (
    _ROUTER + _SAVE + "        await self._keep_stored_use_cases(config, stored)\n\n"
    "    async def _keep_stored_use_cases(\n"
    "        self, config: UpsertCustomScenarioConfig | None, stored: CustomScenarioConfig\n"
    "    ) -> None:\n"
    "        if config is None:\n"
    "            return\n" + _USE_CASES
)
_GUARDED_CALL = (
    _ROUTER + _SAVE + "        if config is not None:\n"
    "            await self._keep_stored_use_cases(config, stored)\n\n"
    "    async def _keep_stored_use_cases(\n"
    "        self, config: UpsertCustomScenarioConfig, stored: CustomScenarioConfig\n"
    "    ) -> None:\n" + _USE_CASES
)
_MAPPED = _IMPORTS + (
    "def schedule_label(config: UpsertCustomScenarioConfig | None) -> str:\n"
    "    if config is None:\n"
    "        return 'unscheduled'\n"
    "    return config.name\n"
)


@dataclass(frozen=True, slots=True)
class _Guard:
    statement: ast.If
    name: str
    inner: ast.expr
    leads_body: bool


@final
class NoNonePassthroughParameter(Rule):
    id = "no-none-passthrough-parameter"
    code = "SARJ773"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Type a parameter as its value instead of X | None when the function returns at once on None.",
        rationale=(
            "A helper that accepts `X | None` only to return immediately when it gets None moves the caller's "
            "absent case into every callee. The None then travels through signatures and return types, and each "
            "layer adds its own guard instead of one caller branching once."
        ),
        remediation=(
            "Type the parameter as `X`, drop the guard, and let the caller skip the call when it has no value "
            "(`if config is not None: keep_stored_use_cases(config, stored)`). Preserve the evaluation order "
            "of arguments when moving the guard."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports an `if p is None:` or `if not p:` statement among a function's first three statements "
                "(after a docstring) whose only body is a bare `return` or `return None` and that has no else, "
                "where `p` is a parameter annotated `X | None`, `None | X` or `Optional[X]`."
            ),
            (
                "A guard that returns any other value is skipped: mapping absence to a default, an empty "
                "collection or a named state is a decision, not a pass-through. Pydantic validator hooks, tests "
                "and test support are skipped."
            ),
            (
                "Boundary parsers of optional input (a header, a query parameter, a CLI value) and NULL-able SQL "
                "parameters are still reported; suppress them with a reason. There is no automatic fix, because "
                "every caller must be changed."
            ),
            (
                "An error requires an exact None guard on an `X | None` parameter as the first executable "
                "statement of an undecorated private async instance method returning None. Every visible "
                "reference must be a standalone "
                "`await self.method(...)` in the owning class, supplying the required positional argument as "
                "a name or a direct attribute. Complex arguments, indirect references and other guards are "
                "warnings. The rule checks references in the same file."
            ),
        ),
        examples=(
            RuleExample(
                example_id="caller-owned-config",
                title="A scenario save awaits a config update that skips absent config",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python(_PATH, _DIRECT_AWAIT),),
                focus_path=PurePosixPath(_PATH),
                expected_count=1,
                public=True,
                scenario="caller-owned-config",
            ),
            RuleExample(
                example_id="guarded-config-update",
                title="The scenario save checks for config and calls a required-parameter method",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python(_PATH, _GUARDED_CALL),),
                focus_path=PurePosixPath(_PATH),
                expected_count=0,
                public=True,
                scenario="caller-owned-config",
            ),
            RuleExample(
                example_id="returns-on-none",
                title="A helper returns at once when its optional config is None",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python(_PATH, _BAD),),
                focus_path=PurePosixPath(_PATH),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="required-parameter",
                title="The helper requires the config",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python(_PATH, _GOOD),),
                focus_path=PurePosixPath(_PATH),
                expected_count=0,
                public=True,
            ),
            RuleExample(
                example_id="absence-mapped-to-value",
                title="Absence is mapped to a named value",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python(_PATH, _MAPPED),),
                focus_path=PurePosixPath(_PATH),
                expected_count=0,
                public=False,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or "None" not in context.source or not _production(context.path, context.source):
            return []
        return [
            Diagnostic(
                path=context.path,
                line=guard.statement.lineno,
                col=guard.statement.col_offset + 1,
                code=self.code,
                severity=Severity.ERROR if _caller_owns_guard(context, function, guard) else Severity.WARNING,
                message=(
                    f"`{function.name}` returns at once when `{guard.name}` is None; type `{guard.name}` as "
                    f"`{ast.unparse(guard.inner)}` and let the caller skip the call when it has no value."
                ),
            )
            for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
            if not _is_validator(function)
            for guard in _passthrough_guards(function)
            if not context.suppressions.is_suppressed(guard.statement.lineno, self.code)
        ]


def _production(path: Path, source: str) -> bool:
    return not (path.suffix == ".pyi" or is_test_path(path) or is_test_support_path(path) or is_generated(path, source))


def _is_validator(function: _Function) -> bool:
    return any(_decorator_name(decorator) in _VALIDATOR_DECORATORS for decorator in function.decorator_list)


def _decorator_name(decorator: ast.expr) -> str | None:
    match decorator:
        case ast.Call(func=ast.Name(id=name) | ast.Attribute(attr=name)) | ast.Name(id=name) | ast.Attribute(attr=name):
            return name
        case _:
            return None


def _passthrough_guards(function: _Function) -> Iterator[_Guard]:
    optional = {
        parameter.arg: inner
        for parameter in (*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs)
        if (inner := _optional_inner(parameter.annotation)) is not None
    }
    if not optional:
        return
    body = function.body
    match body:
        case [ast.Expr(value=ast.Constant(value=str())), *rest]:
            body = rest
        case _:
            pass
    for index, statement in enumerate(body[:_LEADING_STATEMENTS]):
        match statement:
            case ast.If(test=test, body=[ast.Return(value=None | ast.Constant(value=None))], orelse=[]):
                name = _none_tested(test)
                if name in optional:
                    yield _Guard(statement, name, optional[name], leads_body=index == 0 and len(body) > 1)
            case _:
                pass


def _none_tested(test: ast.expr) -> str | None:
    match test:
        case ast.Compare(left=ast.Name(id=name), ops=[ast.Is()], comparators=[ast.Constant(value=None)]):
            return name
        case ast.UnaryOp(op=ast.Not(), operand=ast.Name(id=name)):
            return name
        case _:
            return None


def _caller_owns_guard(context: PythonFileContext, function: _Function, guard: _Guard) -> bool:
    match function, context.parents.get(function), guard.statement.test:
        case (
            ast.AsyncFunctionDef(returns=ast.Constant(value=None), name=name) as method,
            ast.ClassDef(decorator_list=[]) as owner,
            ast.Compare(),
        ) if guard.leads_body and name.startswith("_") and not name.startswith("__"):
            pass
        case _:
            return False
    if _instance_receiver(method) is None:
        return False
    positional = [*method.args.posonlyargs, *method.args.args]
    required = positional[1 : len(positional) - len(method.args.defaults)]
    return any(
        parameter.arg == guard.name
        and isinstance(parameter.annotation, ast.BinOp)
        and _has_direct_effect_calls(context, owner, method, position, guard.name)
        for position, parameter in enumerate(required)
    )


def _instance_receiver(function: _Function) -> ast.arg | None:
    if function.decorator_list:
        return None
    match [*function.args.posonlyargs, *function.args.args]:
        case [ast.arg(arg="self") as receiver, *_]:
            return receiver
        case _:
            return None


def _has_direct_effect_calls(
    context: PythonFileContext, owner: ast.ClassDef, function: ast.AsyncFunctionDef, position: int, name: str
) -> bool:
    class_bindings = context.binding_inventory.bindings.get(owner, {})
    if (
        context.dynamic_namespace
        or context.has_wildcard_import
        or "__getattr__" in class_bindings
        or "__getattribute__" in class_bindings
    ):
        return False
    if (
        class_bindings.get(function.name) != (function,)
        or function.name in context.binding_inventory.reads
        or any(node.value == function.name for node in context.nodes(ast.Constant))
        or any(isinstance(node, ast.Yield | ast.YieldFrom) for node in ast.walk(function))
        or any(
            node is not function and node.name == function.name
            for node in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
        )
    ):
        return False
    uses = [node for node in context.nodes(ast.Attribute) if node.attr == function.name]
    return bool(uses) and all(_direct_effect_call(context, owner, use, position, name) for use in uses)


def _direct_effect_call(
    context: PythonFileContext, owner: ast.ClassDef, use: ast.Attribute, position: int, name: str
) -> bool:
    call = context.parents.get(use)
    if not (
        isinstance(use.value, ast.Name)
        and isinstance(use.ctx, ast.Load)
        and isinstance(call, ast.Call)
        and call.func is use
        and len(call.args) > position
        and _direct_argument(call.args[position])
    ):
        return False
    awaited = context.parents.get(call)
    return (
        isinstance(awaited, ast.Await)
        and isinstance(context.parents.get(awaited), ast.Expr)
        and all(_direct_argument(arg) or isinstance(arg, ast.Constant) for arg in call.args)
        and all(
            keyword.arg is not None
            and keyword.arg != name
            and (_direct_argument(keyword.value) or isinstance(keyword.value, ast.Constant))
            for keyword in call.keywords
        )
        and _same_instance(context, owner, use.value)
    )


def _direct_argument(argument: ast.expr) -> bool:
    return isinstance(argument, ast.Name) or (
        isinstance(argument, ast.Attribute) and isinstance(argument.value, ast.Name)
    )


def _same_instance(context: PythonFileContext, owner: ast.ClassDef, receiver: ast.Name) -> bool:
    match context.runtime_bindings.lookup(context.binding_inventory.scope(receiver), receiver.id):
        case [ast.arg() as binding]:
            caller = context.binding_inventory.scope(binding)
            return (
                isinstance(caller, ast.FunctionDef | ast.AsyncFunctionDef)
                and context.parents.get(caller) is owner
                and _instance_receiver(caller) is binding
            )
        case _:
            return False


def _optional_inner(annotation: ast.expr | None) -> ast.expr | None:
    match annotation:
        case (
            ast.BinOp(left=inner, op=ast.BitOr(), right=ast.Constant(value=None))
            | ast.BinOp(left=ast.Constant(value=None), op=ast.BitOr(), right=inner)
        ):
            return inner
        case ast.Subscript(value=ast.Name(id="Optional") | ast.Attribute(attr="Optional"), slice=inner):
            return inner
        case _:
            return None
