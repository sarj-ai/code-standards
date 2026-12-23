from __future__ import annotations

import ast
from typing import TYPE_CHECKING, ClassVar, Final, final, override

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
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._warning_sites import error_diagnostics


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_VALIDATOR: Final = frozenset({"pydantic.model_validator", "pydantic.functional_validators.model_validator"})
_MAPPING_PROXY: Final = frozenset({"types.MappingProxyType"})
_ORDERED_DICT: Final = frozenset({"collections.OrderedDict"})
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
        default_level=Severity.ERROR,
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
            "A body whose last statement can fall through is reported, because it returns None implicitly. Loops that may not run and try blocks are treated as able to fall through.",
            "A return inside an if whose test is a None or emptiness check on the validator input (is None, not data, == {}) is accepted: it only lets field defaults apply.",
            "Returns inside nested functions and lambdas belong to those callables and are ignored.",
            "Tests, test support and generated files are excluded.",
        ),
        examples={
            "before-validator-returns-none": RuleExample(
                title="An unknown key discards the payload",
                outcome=ExampleOutcome.MATCH,
                files={"app/events.py": _EMPTY},
                focus_path="app/events.py",
                expected_count=1,
                public=True,
            ),
            "before-validator-names-the-key": RuleExample(
                title="The unknown key is reported",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/events.py": _NAMED_ERROR},
                focus_path="app/events.py",
                expected_count=0,
                public=True,
            ),
        },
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
            if not any(_before_validator(decorator, context) for decorator in function.decorator_list):
                continue
            sites.extend(
                item
                for item, guarded in _own_returns(function.body, _input_name(function), context, guarded=False)
                if not guarded and _empty_value(item.value, context)
            )
            if not _terminates(function.body):
                sites.append(function.body[-1])
        return error_diagnostics(context, self.code, _MESSAGE, sites)


def _before_validator(decorator: ast.expr, context: PythonFileContext) -> bool:
    return (
        isinstance(decorator, ast.Call)
        and context.imports.resolved_qualified_name(decorator.func) in _VALIDATOR
        and any(
            keyword.arg == "mode" and isinstance(keyword.value, ast.Constant) and keyword.value.value == "before"
            for keyword in decorator.keywords
        )
    )


def _input_name(function: ast.FunctionDef | ast.AsyncFunctionDef) -> str | None:
    names = [
        argument.arg
        for argument in (*function.args.posonlyargs, *function.args.args)
        if argument.arg not in {"self", "cls"}
    ]
    return names[0] if names else None


def _own_returns(
    statements: Sequence[ast.stmt], name: str | None, context: PythonFileContext, *, guarded: bool
) -> Iterator[tuple[ast.Return, bool]]:
    for statement in statements:
        match statement:
            case ast.Return():
                yield statement, guarded
            case ast.If(test=test, body=body, orelse=orelse):
                yield from _own_returns(body, name, context, guarded=guarded or _input_check(test, name, context))
                yield from _own_returns(orelse, name, context, guarded=guarded)
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
                continue
            case _:
                for child in child_nodes(statement):
                    yield from _nested_returns(child, name, context, guarded=guarded)


def _nested_returns(
    child: ast.AST, name: str | None, context: PythonFileContext, *, guarded: bool
) -> Iterator[tuple[ast.Return, bool]]:
    match child:
        case ast.stmt():
            yield from _own_returns([child], name, context, guarded=guarded)
        case ast.match_case() | ast.ExceptHandler():
            yield from _own_returns(child.body, name, context, guarded=guarded)
        case _:
            return


def _input_check(test: ast.expr, name: str | None, context: PythonFileContext) -> bool:
    if name is None:
        return False
    match test:
        case ast.UnaryOp(op=ast.Not(), operand=ast.Name(id=target)):
            return target == name
        case ast.Compare(left=left, ops=[op], comparators=[right]):
            return _is_input_empty_comparison(left, op, right, name, context)
        case ast.BoolOp(op=ast.Or(), values=values):
            return all(_input_check(value, name, context) for value in values)
        case _:
            return False


def _is_input_empty_comparison(
    left: ast.expr, op: ast.cmpop, right: ast.expr, name: str, context: PythonFileContext
) -> bool:
    match (left, op, right):
        case (ast.Name(id=target), ast.Is() | ast.Eq(), ast.Constant(value=None)) | (
            ast.Constant(value=None),
            ast.Is() | ast.Eq(),
            ast.Name(id=target),
        ):
            return target == name
        case (ast.Name(id=target), ast.Eq(), other) | (other, ast.Eq(), ast.Name(id=target)):
            return target == name and _is_empty_mapping(other, context)
        case _:
            return False


def _terminates(statements: Sequence[ast.stmt]) -> bool:
    return any(_statement_terminates(statement) for statement in statements)


def _statement_terminates(statement: ast.stmt) -> bool:
    match statement:
        case ast.Return() | ast.Raise():
            return True
        case ast.If(body=body, orelse=orelse):
            return _terminates(body) and _terminates(orelse)
        case ast.With(body=body) | ast.AsyncWith(body=body):
            return _terminates(body)
        case (
            ast.Try(body=body, orelse=orelse, handlers=handlers, finalbody=finalbody)
            | ast.TryStar(body=body, orelse=orelse, handlers=handlers, finalbody=finalbody)
        ):
            return _terminates(finalbody) or (
                _terminates([*body, *orelse]) and all(_terminates(handler.body) for handler in handlers)
            )
        case ast.Match(cases=cases):
            return any(
                isinstance(case.pattern, ast.MatchAs) and case.pattern.pattern is None and case.guard is None
                for case in cases
            ) and all(_terminates(case.body) for case in cases)
        case ast.While(test=ast.Constant(value=True), body=body):
            return not any(isinstance(node, ast.Break) for item in body for node in walk_ast(item))
        case _:
            return False


def _empty_value(value: ast.expr | None, context: PythonFileContext) -> bool:
    match value:
        case None | ast.Constant(value=None):
            return True
        case _:
            return _is_empty_mapping(value, context)


def _is_empty_mapping(value: ast.expr, context: PythonFileContext) -> bool:
    match value:
        case ast.Dict(keys=[]):
            return True
        case ast.Call(func=func, args=args, keywords=[]):
            return _is_empty_mapping_call(func, args, context)
        case _:
            return False


def _is_empty_mapping_call(func: ast.expr, args: Sequence[ast.expr], context: PythonFileContext) -> bool:
    if isinstance(func, ast.Name) and func.id == "dict" and context.imports.builtin_is_unshadowed("dict"):
        return _is_empty_dict_args(args)
    resolved = context.imports.resolved_qualified_name(func)
    if resolved in _ORDERED_DICT:
        return _is_empty_dict_args(args)
    if resolved in _MAPPING_PROXY and len(args) == 1:
        return _is_empty_mapping(args[0], context)
    return False


def _is_empty_dict_args(args: Sequence[ast.expr]) -> bool:
    match args:
        case [] | [ast.Tuple(elts=[]) | ast.List(elts=[]) | ast.Dict(keys=[])]:
            return True
        case _:
            return False
