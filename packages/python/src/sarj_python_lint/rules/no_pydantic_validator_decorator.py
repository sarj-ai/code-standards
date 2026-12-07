from __future__ import annotations

import ast
from pathlib import PurePosixPath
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
from sarj_python_lint.rules._ast_names import dotted_parts


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_SOURCES = frozenset({"pydantic", "pydantic.functional_validators", "pydantic.class_validators", "pydantic.v1"})
_CROSS_FIELD = "Model validators encode cross-field invariants; split the states into variant models joined by a discriminated union."
_PRESENCE = "This model validator only checks which optional fields are set together; make each allowed combination its own model with those fields required and accept their union, or group fields that travel together into one optional nested model."
_COERCION = "Before and plain validators coerce loosely typed input; parse it at the boundary into a named Annotated type or an input model."
_FIELD = (
    "Field validators reject values the field type admits; use Literal, Enum, Field bounds or a named constrained type."
)
_INLINE = "Inline validator metadata is an anonymous hook; name the refined type once at module level and reuse it."
_DERIVED = "This model validator checks a stored field against a value the model already holds or can compute; drop the stored copy and expose it as a plain property so the two cannot disagree (a computed_field is rejected on re-validation under extra='forbid')."
_UNIQUE = "This validator rejects duplicates; name the unique collection once as a module-level Annotated type and reuse it, or key the items in a mapping when one attribute identifies them (a frozenset field drops duplicates silently and loses order)."
_SELECTION = "This model validator allows an optional field only for some values of another field; declare it required on the variant model for that value and accept the discriminated union."
_STRICT = "This before validator rebuilds an enum, UUID or similar value from a string; strict models already accept those strings from JSON, so validate wire data with model_validate_json, or convert where the raw value is read, and drop the hook."
_NON_BLANK = "This field validator rejects blank text; annotate the field with one shared alias such as `NonEmptyStr = Annotated[str, StringConstraints(pattern=r'\\S')]`, adding strip_whitespace=True only when trimming is intended."
_BOUND = "This validator checks a numeric or length bound on one field; use PositiveInt, NonNegativeInt, Field(ge=..., le=...) or StringConstraints(min_length=..., max_length=...) so the schema states the bound."
_CLOSED = "This field validator admits a fixed set of values; type the field as a Literal or a StrEnum instead."
_ORDERING = "This model validator orders two fields, such as start before end; hold the pair in one range type named once at module level, for example `Annotated[tuple[T, T], AfterValidator(ordered)]`, and reuse it."
_SELECTORS = ast.Is | ast.IsNot | ast.Eq | ast.NotEq | ast.In | ast.NotIn
_ORDERS = ast.Lt | ast.LtE | ast.Gt | ast.GtE
_HOOKS: Final[dict[str, str]] = {
    "field_validator": _FIELD,
    "validator": _FIELD,
    "model_validator": _CROSS_FIELD,
    "root_validator": _CROSS_FIELD,
}
_METADATA = frozenset({"AfterValidator", "BeforeValidator", "PlainValidator", "WrapValidator"})
_BAD = (
    "from typing import Annotated\n\nfrom pydantic import BaseModel, Field, field_validator\n\n"
    "class PostTurnMapping(BaseModel):\n    response: Annotated[str, Field(min_length=1, max_length=500)]\n\n"
    "    @field_validator('response')\n    @classmethod\n"
    "    def validate_response(cls, response: str) -> str:\n"
    "        if not response.strip():\n            raise ValueError('A response is required')\n        return response\n"
)
_GOOD = (
    "from typing import Annotated\n\nfrom pydantic import BaseModel, Field, StringConstraints\n\n"
    "NonEmptyStr = Annotated[str, StringConstraints(pattern=r'\\S')]\n\n"
    "class PostTurnMapping(BaseModel):\n    response: Annotated[NonEmptyStr, Field(max_length=500)]\n"
)
_UNIQUE_BAD = (
    "from typing import Self\n\nfrom pydantic import BaseModel, model_validator\n\n"
    "class BatchTestRow(BaseModel):\n    phone_number: str\n\n"
    "class RunBatchTestMessage(BaseModel):\n    phone_number: str\n    additional_rows: tuple[BatchTestRow, ...] = ()\n\n"
    "    @model_validator(mode='after')\n    def _unique_phone_numbers(self) -> Self:\n"
    "        phone_numbers = (self.phone_number, *(row.phone_number for row in self.additional_rows))\n"
    "        if len(phone_numbers) != len(set(phone_numbers)):\n"
    "            raise ValueError('batch test phone numbers must be unique')\n        return self\n"
)
_UNIQUE_GOOD = (
    "from collections.abc import Mapping\nfrom typing import Annotated\n\nfrom pydantic import BaseModel, Field\n\n"
    "class BatchTestRow(BaseModel):\n    variables: Mapping[str, str] | None = None\n\n"
    "class RunBatchTestMessage(BaseModel):\n"
    "    rows_by_phone_number: Annotated[Mapping[str, BatchTestRow], Field(min_length=1, max_length=10)]\n"
)


@final
class NoPydanticValidatorDecorator(Rule):
    id = "no-pydantic-validator-decorator"
    code = "SARJ618"
    documentation = RuleDocumentation(
        aliases=("prefer-pydantic-field-bounds",),
        default_level=Severity.ERROR,
        summary="Encode Pydantic invariants in field types instead of validator hooks.",
        rationale="A validator hook means the declared types admit values the model rejects; the invariant lives in imperative code that readers, type checkers and schemas cannot see.",
        remediation="Make illegal states unrepresentable: use Literal, Enum, constrained or Annotated types, Field bounds, nested models or discriminated unions so the field types alone define the valid values, and name any remaining refined type once at module level.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reports import-proven field_validator, model_validator, validator and root_validator decorators, and validator metadata written inline in a class field annotation.",
            "Named module-level Annotated aliases, serializers and generated sources are not reported.",
            "A hook with a ValidationInfo parameter that reads its context, or passes it to a call, depends on caller-supplied validation context that no field type can carry, and is not reported.",
        ),
        examples=(
            RuleExample(
                example_id="validator-hook",
                title="A validator rejects blank text the field type accepts",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("app/models.py", _BAD),),
                focus_path=PurePosixPath("app/models.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="precise-type",
                title="A shared non-blank alias states the invariant in the type",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python("app/models.py", _GOOD),),
                focus_path=PurePosixPath("app/models.py"),
                expected_count=0,
                public=True,
            ),
            RuleExample(
                example_id="unique-validator",
                title="A validator rejects duplicate phone numbers across a primary field and a tuple of rows",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("app/messages.py", _UNIQUE_BAD),),
                focus_path=PurePosixPath("app/messages.py"),
                expected_count=1,
            ),
            RuleExample(
                example_id="rows-keyed-by-unique-field",
                title="One ordered mapping keyed by phone number holds every row, primary first, so duplicates cannot be written",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python("app/messages.py", _UNIQUE_GOOD),),
                focus_path=PurePosixPath("app/messages.py"),
                expected_count=0,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if "pydantic" not in context.symbol_source or context.generated or context.tree is None:
            return []
        return sorted(
            (
                Diagnostic(
                    path=context.path,
                    line=node.lineno,
                    col=node.col_offset + 1,
                    code=self.code,
                    severity=Severity.ERROR,
                    message=message,
                )
                for node, message in (_hooks(context) | _inline_metadata(context)).items()
                if not context.suppressions.is_suppressed(node.lineno, self.code)
            ),
            key=lambda finding: (finding.line, finding.col),
        )


def _hooks(context: PythonFileContext) -> dict[ast.expr, str]:
    return {
        decorator: _body_advice(function, advice)
        for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
        for decorator in function.decorator_list
        if (advice := _advice(decorator, context)) and not _reads_context(function)
    }


def _reads_context(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    names = {
        argument.arg
        for argument in function.args.args[1:]
        if argument.annotation is not None
        and (parts := dotted_parts(argument.annotation))
        and parts[-1] == "ValidationInfo"
    }
    return any(
        (isinstance(node, ast.Attribute) and node.attr == "context" and _named(node.value, names))
        or (isinstance(node, ast.Call) and any(_named(argument, names) for argument in node.args))
        for node in ast.walk(function)
    )


def _named(node: ast.expr, names: set[str]) -> bool:
    return isinstance(node, ast.Name) and node.id in names


def _body_advice(function: ast.FunctionDef | ast.AsyncFunctionDef, advice: str) -> str:
    if any(map(_unique_check, ast.walk(function))):
        return _UNIQUE
    if advice is _COERCION and _strict_returns(function):
        return _STRICT
    if advice is _FIELD:
        return _field_advice(function) or advice
    if advice is not _CROSS_FIELD:
        return advice
    return _cross_field_advice(function) or advice


def _cross_field_advice(function: ast.FunctionDef | ast.AsyncFunctionDef) -> str | None:
    messages = {_model_test(node.test) for node in ast.walk(function) if isinstance(node, ast.If)}
    if found := next((message for message in (_DERIVED, _SELECTION) if message in messages), None):
        return found
    guards = [node for test in _raise_tests(function) for node in ast.walk(test)]
    if any(map(_orders_fields, guards)):
        return _ORDERING
    if _presence_only(function):
        return _PRESENCE
    return _BOUND if any(_bound_test(node, "self") for node in guards) else None


def _field_advice(function: ast.FunctionDef | ast.AsyncFunctionDef) -> str | None:
    if len(function.args.args) <= 1:
        return None
    value = function.args.args[1].arg
    tests = _raise_tests(function)
    for advice, check in ((_NON_BLANK, _blank_test), (_CLOSED, _closed_test), (_BOUND, _bound_test)):
        if any(check(node, value) for test in tests for node in ast.walk(test)):
            return advice
    return None


def _raise_tests(function: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.expr]:
    return [
        node.test
        for node in ast.walk(function)
        if isinstance(node, ast.If) and any(isinstance(statement, ast.Raise) for statement in node.body)
    ]


def _blank_test(node: ast.AST, value: str) -> bool:
    match node:
        case ast.Call(func=ast.Attribute(value=ast.Name(id=name), attr="strip")):
            return name == value
        case _:
            return False


def _closed_test(node: ast.AST, value: str) -> bool:
    match node:
        case ast.Compare(
            left=ast.Name(id=name),
            ops=[ast.NotIn()],
            comparators=[ast.Set(elts=items) | ast.Tuple(elts=items) | ast.List(elts=items)],
        ):
            return name == value and all(
                isinstance(item, ast.Constant) and isinstance(item.value, str) for item in items
            )
        case _:
            return False


def _bound_test(node: ast.AST, value: str) -> bool:
    match node:
        case ast.Compare(left=left, ops=[op], comparators=[right]) if isinstance(op, _ORDERS):
            return any(_measured(side, value) for side in (left, right)) and any(map(_bound, (left, right)))
        case _:
            return False


def _measured(node: ast.expr, value: str) -> bool:
    match node:
        case ast.Call(func=ast.Name(id="len"), args=[measured], keywords=[]) if value == "self":
            return _self_field(measured) is not None
        case _ if value == "self":
            return _self_field(node) is not None
        case ast.Name(id=name) | ast.Call(func=ast.Name(id="len"), args=[ast.Name(id=name)], keywords=[]):
            return name == value
        case _:
            return False


def _bound(node: ast.expr) -> bool:
    match node:
        case ast.Constant(value=int() | float() as number):
            return not isinstance(number, bool)
        case ast.Name(id=name):
            return name.isupper()
        case _:
            return False


def _unique_check(node: ast.AST) -> bool:
    match node:
        case ast.Compare(
            left=ast.Call(func=ast.Name(id="len"), args=[left], keywords=[]),
            ops=[_],
            comparators=[ast.Call(func=ast.Name(id="len"), args=[right], keywords=[])],
        ):
            return any(
                isinstance(arg, ast.SetComp)
                or (
                    isinstance(arg, ast.Call) and isinstance(arg.func, ast.Name) and arg.func.id in {"set", "frozenset"}
                )
                for arg in (left, right)
            )
        case _:
            return False


def _strict_returns(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    if len(function.args.args) <= 1:
        return False
    parameter = function.args.args[1].arg
    values = [node.value for node in ast.walk(function) if isinstance(node, ast.Return)]
    rebuilds = False
    while values:
        match values.pop():
            case ast.IfExp(body=body, orelse=otherwise):
                values.extend((body, otherwise))
            case ast.Name(id=name) if name == parameter:
                pass
            case ast.Call(func=func, args=[ast.Name(id=name)], keywords=[]) if (
                name == parameter and (parts := dotted_parts(func)) and parts[-1][0].isupper()
            ):
                rebuilds = True
            case _:
                return False
    return rebuilds


def _model_test(test: ast.expr) -> str | None:
    compares = [node for node in ast.walk(test) if isinstance(node, ast.Compare) and len(node.ops) == 1]
    guarded = {field for node in compares if _is_none(node.comparators[0]) and (field := _self_field(node.left))}
    for node in compares:
        sides, op = (node.left, node.comparators[0]), node.ops[0]
        if any(map(_is_none, sides)):
            continue
        left, right = (set(filter(None, map(_self_field, ast.walk(side)))) for side in sides)
        both_fields = bool(left and right)
        if guarded and isinstance(op, _SELECTORS) and not both_fields and (left | right) - guarded:
            return _SELECTION
        unequal = isinstance(op, ast.NotEq | ast.IsNot)
        if unequal and not guarded and both_fields and any(map(_self_field, sides)) and not ast.compare(*sides):
            return _DERIVED
    return None


def _orders_fields(node: ast.AST) -> bool:
    match node:
        case ast.Compare(left=left, ops=[op], comparators=[right]) if isinstance(op, _ORDERS):
            return _self_field(left) is not None and _self_field(right) is not None
        case _:
            return False


def _is_none(node: ast.expr) -> bool:
    match node:
        case ast.Constant(value=None):
            return True
        case _:
            return False


def _self_field(node: ast.AST) -> str | None:
    match node:
        case ast.Attribute() if (parts := dotted_parts(node)) and parts[0] == "self":
            return parts[1]
        case _:
            return None


def _presence_only(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    checks = [statement for statement in function.body if not isinstance(statement, ast.Return | ast.Expr)]
    return bool(checks) and all(
        isinstance(check, ast.If) and isinstance(check.body[-1], ast.Raise) and _presence_test(check.test)
        for check in checks
    )


def _presence_test(test: ast.expr) -> bool:
    match test:
        case ast.BoolOp(values=values):
            return all(map(_presence_test, values))
        case ast.Compare(
            left=ast.Attribute(value=ast.Name()), ops=[ast.Is() | ast.IsNot()], comparators=[ast.Constant(value=None)]
        ):
            return True
        case _:
            return False


def _inline_metadata(context: PythonFileContext) -> dict[ast.expr, str]:
    findings: dict[ast.expr, str] = {}
    for model in context.nodes(ast.ClassDef):
        for field in model.body:
            if not isinstance(field, ast.AnnAssign):
                continue
            metadata = (
                node
                for node in ast.walk(field.annotation)
                if isinstance(node, ast.Call)
                and context.imports.resolved_symbol(node.func, sources=_SOURCES) in _METADATA
            )
            if node := next(metadata, None):
                findings[node] = _INLINE
    return findings


def _advice(decorator: ast.expr, context: PythonFileContext) -> str | None:
    match decorator:
        case ast.Call(func=func, keywords=keywords):
            advice = _HOOKS.get(context.imports.resolved_symbol(func, sources=_SOURCES) or "")
            return _COERCION if advice and any(map(_coerces, keywords)) else advice
        case _:
            return _HOOKS.get(context.imports.resolved_symbol(decorator, sources=_SOURCES) or "")


def _coerces(keyword: ast.keyword) -> bool:
    match keyword:
        case (
            ast.keyword(arg="mode", value=ast.Constant(value="before" | "plain"))
            | ast.keyword(arg="pre", value=ast.Constant(value=True))
        ):
            return True
        case _:
            return False
