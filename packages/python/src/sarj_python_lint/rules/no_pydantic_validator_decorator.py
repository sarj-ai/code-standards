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
_HOOKS: Final[dict[str, str]] = {
    "field_validator": _FIELD,
    "validator": _FIELD,
    "model_validator": _CROSS_FIELD,
    "root_validator": _CROSS_FIELD,
}
_METADATA = frozenset({"AfterValidator", "BeforeValidator", "PlainValidator", "WrapValidator"})
_BAD = (
    "from pydantic import BaseModel, field_validator\n\n"
    "class Order(BaseModel):\n    status: str\n\n"
    "    @field_validator('status')\n    @classmethod\n"
    "    def known(cls, status: str) -> str:\n"
    "        if status not in {'open', 'closed'}:\n            raise ValueError(status)\n        return status\n"
)
_GOOD = "from typing import Literal\n\nfrom pydantic import BaseModel\n\nclass Order(BaseModel):\n    status: Literal['open', 'closed']\n"


@final
class NoPydanticValidatorDecorator(Rule):
    id = "no-pydantic-validator-decorator"
    code = "SARJ618"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Encode Pydantic invariants in field types instead of validator hooks.",
        rationale="A validator hook means the declared types admit values the model rejects; the invariant lives in imperative code that readers, type checkers and schemas cannot see.",
        remediation="Make illegal states unrepresentable: use Literal, Enum, constrained or Annotated types, Field bounds, nested models or discriminated unions so the field types alone define the valid values, and name any remaining refined type once at module level.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reports import-proven field_validator, model_validator, validator and root_validator decorators, and validator metadata written inline in a class field annotation.",
            "Named module-level Annotated aliases, serializers and generated sources are not reported.",
        ),
        examples=(
            RuleExample(
                example_id="validator-hook",
                title="A validator rejects values the field type accepts",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("app/models.py", _BAD),),
                focus_path=PurePosixPath("app/models.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="precise-type",
                title="The field type admits only valid values",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python("app/models.py", _GOOD),),
                focus_path=PurePosixPath("app/models.py"),
                expected_count=0,
                public=True,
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
                    severity=Severity.WARNING,
                    message=message,
                )
                for node, message in (_hooks(context) | _inline_metadata(context)).items()
                if not context.suppressions.is_suppressed(node.lineno, self.code)
            ),
            key=lambda finding: (finding.line, finding.col),
        )


def _hooks(context: PythonFileContext) -> dict[ast.expr, str]:
    return {
        decorator: _PRESENCE if advice is _CROSS_FIELD and _presence_only(function) else advice
        for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
        for decorator in function.decorator_list
        if (advice := _advice(decorator, context))
    }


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
