from __future__ import annotations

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
from sarj_python_lint.rules._ast_names import dotted_parts


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext


type _Function = ast.FunctionDef | ast.AsyncFunctionDef
type _Key = tuple[str, ...]

_PYDANTIC = frozenset({"pydantic", "pydantic.functional_validators", "pydantic.class_validators", "pydantic.v1"})
_VALIDATORS = frozenset({"field_validator", "model_validator", "validator", "root_validator"})
_BAD = """from collections.abc import Sequence
from dataclasses import dataclass

@dataclass(frozen=True)
class McpMethodApproval:
    name: str

def approved_methods(approvals: Sequence[McpMethodApproval]) -> list[str]:
    if len({approval.name for approval in approvals}) != len(approvals):
        raise ValueError("Method approved twice")
    return [approval.name for approval in approvals]
"""
_GOOD = """from collections.abc import Mapping
from dataclasses import dataclass

@dataclass(frozen=True)
class McpMethodApproval:
    description: str

def approved_methods(approvals: Mapping[str, McpMethodApproval]) -> list[str]:
    return list(approvals)
"""


@final
class PreferUniqueCollectionType(Rule):
    id = "prefer-unique-collection-type"
    code = "SARJ781"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Carry collection uniqueness in the type instead of raising on a set length check.",
        rationale="A sequence admits duplicates even when the consumer requires unique values or keys. A unique collection makes the invariant part of the contract.",
        remediation=(
            "Use a frozenset[T] when the entire item is unique and order is irrelevant. Use a mapping keyed by the "
            "unique field for records. Preserve duplicate rejection at a wire boundary if callers rely on it."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks a single length comparison or an OR alternative that independently triggers a raise, including "
                "the else branch of a single equality comparison. It recognizes builtin len with builtin set or "
                "frozenset, an unfiltered set comprehension, or one starred collection in a set display."
            ),
            (
                "Traces simple parameter fields, aliases, projections and an adjacent loop that appends one key per item. "
                "Arbitrary parser outputs and computed selectors are outside this check."
            ),
            "Pydantic validator decorators, including import aliases and the v1 decorators, are excluded.",
            "For identity checks, returning the collection or projecting it into a returned list preserves its order.",
            "Changing a collection type can affect order, callers and how invalid external input is rejected.",
        ),
        examples={
            "duplicate-method-approval": RuleExample(
                title="A sequence admits duplicate method approval names",
                outcome=ExampleOutcome.MATCH,
                files={"app/approvals.py": _BAD},
                focus_path="app/approvals.py",
                expected_count=1,
                public=True,
            ),
            "approvals-by-method-name": RuleExample(
                title="Each method name keys one approval",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/approvals.py": _GOOD},
                focus_path="app/approvals.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated or "len" not in context.symbol_source:
            return []
        findings: list[Diagnostic] = []
        for node in context.nodes(ast.If):
            for test in _rejecting_comparisons(node):
                if (key := _checked_key(node, test, context)) is not None:
                    message = (
                        f"Key the collection by `{'.'.join(key)}` (a mapping) so duplicates cannot be represented."
                        if key
                        else "Type the collection as `frozenset[T]` so duplicates cannot be represented."
                    )
                    if not context.suppressions.is_suppressed(node.lineno, self.code):
                        findings.append(
                            Diagnostic(
                                context.path,
                                node.lineno,
                                node.col_offset + 1,
                                self.code,
                                message,
                                severity=Severity.ERROR,
                            )
                        )
                    break
        return findings


def _raises(body: Sequence[ast.stmt]) -> bool:
    match body:
        case [ast.Raise(), *_]:
            return True
        case [
            ast.Assign(targets=[ast.Name(id=name)]),
            ast.Raise(exc=ast.Call(args=[ast.Name(id=argument)], keywords=[])),
            *_,
        ]:
            return name == argument
        case _:
            return False


def _rejecting_comparisons(node: ast.If) -> Iterator[ast.Compare]:
    if _raises(node.body):
        for test in _alternatives(node.test):
            if isinstance(test, ast.Compare) and isinstance(test.ops[0], ast.NotEq | ast.Lt | ast.Gt):
                yield test
    if isinstance(node.test, ast.Compare) and isinstance(node.test.ops[0], ast.Eq) and _raises(node.orelse):
        yield node.test


def _alternatives(test: ast.expr) -> Iterator[ast.expr]:
    if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.Or):
        for alternative in test.values:
            yield from _alternatives(alternative)
    else:
        yield test


def _checked_key(node: ast.If, test: ast.Compare, context: PythonFileContext) -> _Key | None:
    match test:
        case ast.Compare(
            left=ast.Call(func=ast.Name(id="len"), args=[left], keywords=[]),
            ops=[operation],
            comparators=[ast.Call(func=ast.Name(id="len"), args=[right], keywords=[])],
        ):
            pass
        case _:
            return None
    if isinstance(operation, ast.Gt) or (not isinstance(operation, ast.Lt) and dotted_parts(left) is not None):
        left, right = right, left
    projection = _set_projection(left)
    if projection is None or (measured := dotted_parts(right)) is None:
        return None
    source, key = projection
    if dotted_parts(source) != measured:
        return None
    function = context.binding_inventory.scope(node)
    if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef) or _inside_validator(function, context):
        return None
    if _shadows_builtin("len", function, context) or (
        isinstance(left, ast.Call)
        and isinstance(left.func, ast.Name)
        and _shadows_builtin(left.func.id, function, context)
    ):
        return None
    origin_key = _collection_key(right, node, function, context)
    if origin_key is None or (key and origin_key):
        return None
    unique_key = key or origin_key
    if not unique_key and _returns_in_order(function.body, measured):
        return None
    return unique_key


def _returns_in_order(body: Sequence[ast.stmt], measured: tuple[str, ...]) -> bool:
    for statement in body:
        match statement:
            case ast.Return(value=ast.ListComp(generators=[first, *_])):
                value = first.iter
            case ast.Return(value=ast.expr() as returned):
                value = returned
            case _:
                continue
        if dotted_parts(value) == measured:
            return True
    return False


def _inside_validator(function: _Function, context: PythonFileContext) -> bool:
    owner: ast.AST | None = function
    while owner is not None:
        if isinstance(owner, ast.FunctionDef | ast.AsyncFunctionDef):
            for decorator in owner.decorator_list:
                callee = decorator.func if isinstance(decorator, ast.Call) else decorator
                if context.imports.resolved_symbol(callee, sources=_PYDANTIC) in _VALIDATORS:
                    return True
        owner = context.parents.get(owner)
    return False


def _shadows_builtin(name: str, function: _Function, context: PythonFileContext) -> bool:
    inventory = context.binding_inventory
    return (
        inventory.wildcard
        or name in inventory.external_bindings
        or context.runtime_bindings.lookup(function, name) is not None
    )


def _set_projection(node: ast.expr) -> tuple[ast.expr, _Key] | None:
    match node:
        case (
            ast.Call(func=ast.Name(id="set" | "frozenset"), args=[source], keywords=[])
            | ast.Set(elts=[ast.Starred(value=source)])
        ):
            return source, ()
        case ast.SetComp(elt=element, generators=[generator]):
            return _projection(element, generator)
        case _:
            return None


def _projection(element: ast.expr, generator: ast.comprehension) -> tuple[ast.expr, _Key] | None:
    if generator.ifs or generator.is_async:
        return None
    match generator.target:
        case ast.Name() as target:
            key = _item_key(element, target)
        case ast.Tuple(elts=items) | ast.List(elts=items):
            key = _unpacked_key(element, items)
        case _:
            return None
    return (generator.iter, key) if key is not None else None


def _unpacked_key(element: ast.expr, items: list[ast.expr]) -> _Key | None:
    if (parts := dotted_parts(element)) is None:
        return None
    names = [item.id for item in items if isinstance(item, ast.Name)]
    name, *attributes = parts
    if len(names) != len(items) or names.count(name) != 1:
        return None
    return (f"item[{names.index(name)}]", *attributes)


def _item_key(element: ast.expr, target: ast.Name) -> _Key | None:
    parts = dotted_parts(element)
    return parts[1:] if parts is not None and parts[0] == target.id else None


def _collection_key(
    expression: ast.expr, check: ast.If | None, function: _Function, context: PythonFileContext
) -> _Key | None:
    if (parts := dotted_parts(expression)) is None:
        return None
    match context.runtime_bindings.lookup(function, parts[0]):
        case [ast.arg() as parameter] if context.binding_inventory.scope(parameter) is function:
            return ()
        case [ast.Name() as store] if len(parts) == 1:
            assignment = context.parents.get(store)
        case _:
            return None
    match assignment:
        case ast.Assign(targets=[target], value=value) | ast.AnnAssign(target=target, value=ast.expr() as value):
            if target is not store or assignment not in function.body or value.lineno >= expression.lineno:
                return None
        case _:
            return None
    match value:
        case ast.Name() | ast.Attribute():
            return _collection_key(value, None, function, context)
        case ast.ListComp(elt=element, generators=[generator]) if (
            projected := _projection(element, generator)
        ) is not None:
            source, key = projected
        case ast.List(elts=[]) if (
            check is not None and (appended := _loop_projection(assignment, check, store, function)) is not None
        ):
            source, key = appended
        case _:
            return None
    return key if _collection_key(source, None, function, context) == () else None


def _loop_projection(
    assignment: ast.stmt, check: ast.If, store: ast.Name, function: _Function
) -> tuple[ast.expr, _Key] | None:
    position = function.body.index(assignment)
    match function.body[position + 1 : position + 3]:
        case [ast.For(target=ast.Name() as target, iter=source, body=[*guards, append], orelse=[]), guard]:
            if guard is not check or not all(
                isinstance(statement, ast.If) and not statement.orelse and _raises(statement.body)
                for statement in guards
            ):
                return None
        case _:
            return None
    match append:
        case ast.Expr(
            value=ast.Call(
                func=ast.Attribute(value=ast.Name(id=name), attr="append"),
                args=[element],
                keywords=[],
            )
        ) if name == store.id and (key := _item_key(element, target)) is not None:
            return source, key
        case _:
            return None
