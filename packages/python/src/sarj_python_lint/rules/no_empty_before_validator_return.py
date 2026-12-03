from __future__ import annotations

import ast
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, ClassVar, Final, final, override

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
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._warning_sites import warning_diagnostics


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext


_VALIDATOR: Final = frozenset({"pydantic.model_validator", "pydantic.functional_validators.model_validator"})
_MESSAGE = (
    "This model before-validator returns None or an empty mapping, which discards the input and fails validation "
    "later with an unrelated error. Return the input unchanged, or raise a ValueError that names the unknown key."
)
_EMPTY = """\
from pydantic import BaseModel, model_validator


class Event(BaseModel):
    kind: str

    @model_validator(mode="before")
    @classmethod
    def route(cls, data):
        if "legacy_kind" in data:
            return None
        return data
"""
_NAMED_ERROR = """\
from pydantic import BaseModel, model_validator


class Event(BaseModel):
    kind: str

    @model_validator(mode="before")
    @classmethod
    def route(cls, data):
        if "legacy_kind" in data:
            raise ValueError("legacy_kind is no longer accepted")
        return data
"""


@final
class NoEmptyBeforeValidatorReturn(Rule):
    id = "no-empty-before-validator-return"
    code = "SARJ671"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Do not return None or an empty mapping from a model before-validator.",
        rationale=(
            "A before-validator replaces the raw input. Returning None or an empty mapping from one branch, "
            "typically on a key the validator does not recognise, throws the payload away. Validation then reports "
            "a missing or invalid field far from the cause, or a stored default is applied silently."
        ),
        remediation=(
            "Return the input unchanged when the key is not handled, return a normalised copy, or raise a "
            "ValueError that names the unexpected key."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only functions decorated with an import-resolved Pydantic model_validator and a literal mode='before' are checked.",
            "The returned value must be the literal None (or a bare return), {} or dict() written directly in the validator body; values returned through helpers or variables are not followed.",
            "Returns inside nested functions and lambdas belong to those callables and are ignored.",
            "Tests, test support and generated files are excluded.",
        ),
        examples=(
            RuleExample(
                example_id="before-validator-returns-none",
                title="An unknown key discards the payload",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("app/events.py", _EMPTY),),
                focus_path=PurePosixPath("app/events.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="before-validator-names-the-key",
                title="The unknown key is reported",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python("app/events.py", _NAMED_ERROR),),
                focus_path=PurePosixPath("app/events.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            "model_validator" not in context.symbol_source
            or context.tree is None
            or context.generated
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        sites: list[ast.stmt] = []
        for function in (*context.nodes(ast.FunctionDef), *context.nodes(ast.AsyncFunctionDef)):
            if any(_before_validator(decorator, context) for decorator in function.decorator_list):
                sites.extend(item for item in _own_returns(function) if _empty_value(item.value, context))
        return warning_diagnostics(context, self.code, _MESSAGE, sites)


def _before_validator(decorator: ast.expr, context: PythonFileContext) -> bool:
    return (
        isinstance(decorator, ast.Call)
        and context.imports.resolved_qualified_name(decorator.func) in _VALIDATOR
        and any(
            keyword.arg == "mode" and isinstance(keyword.value, ast.Constant) and keyword.value.value == "before"
            for keyword in decorator.keywords
        )
    )


def _own_returns(function: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[ast.Return]:
    pending: list[ast.AST] = list(function.body)
    while pending:
        node = pending.pop()
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda | ast.ClassDef):
            continue
        if isinstance(node, ast.Return):
            yield node
        pending.extend(ast.iter_child_nodes(node))


def _empty_value(value: ast.expr | None, context: PythonFileContext) -> bool:
    match value:
        case None | ast.Constant(value=None) | ast.Dict(keys=[]):
            return True
        case ast.Call(func=ast.Name(id="dict"), args=[], keywords=[]):
            return context.imports.builtin_is_unshadowed("dict")
        case _:
            return False
