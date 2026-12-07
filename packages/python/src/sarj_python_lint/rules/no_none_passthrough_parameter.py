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


@final
class NoNonePassthroughParameter(Rule):
    id = "no-none-passthrough-parameter"
    code = "SARJ773"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Type a parameter as its value instead of X | None when the function returns at once on None.",
        rationale=(
            "A helper that accepts `X | None` only to return immediately when it gets None moves the caller's "
            "absent case into every callee. The None then travels through signatures and return types, and each "
            "layer adds its own guard instead of one caller branching once."
        ),
        remediation=(
            "Type the parameter as `X`, drop the guard, and let the caller skip the call when it has no value "
            "(`if config is not None: keep_stored_use_cases(config, stored)`)."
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
        ),
        examples=(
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
                title="The helper requires the config and the caller branches",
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
                severity=Severity.WARNING,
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
    for statement in body[:_LEADING_STATEMENTS]:
        match statement:
            case ast.If(test=test, body=[ast.Return(value=None | ast.Constant(value=None))], orelse=[]):
                name = _none_tested(test)
                if name in optional:
                    yield _Guard(statement, name, optional[name])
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
