from __future__ import annotations

import ast
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, final, override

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
_HOOKS = frozenset({"field_validator", "model_validator", "validator", "root_validator"})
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
        summary="Encode Pydantic invariants in field types instead of validator decorators.",
        rationale="A validator hook means the declared types admit values the model rejects; the invariant lives in imperative code that readers, type checkers and schemas cannot see.",
        remediation="Make illegal states unrepresentable: use Literal, Enum, constrained or Annotated types, Field bounds, nested models or discriminated unions so the field types alone define the valid values.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only import-proven field_validator, model_validator, validator and root_validator decorators are reported.",
            "Annotated validator metadata and generated sources are not reported.",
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
                    line=decorator.lineno,
                    col=decorator.col_offset + 1,
                    code=self.code,
                    severity=Severity.WARNING,
                    message="Validator hooks signal a type that admits illegal states; encode the invariant in the field types instead.",
                )
                for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
                for decorator in function.decorator_list
                if context.imports.resolved_symbol(
                    decorator.func if isinstance(decorator, ast.Call) else decorator, sources=_SOURCES
                )
                in _HOOKS
                and not context.suppressions.is_suppressed(decorator.lineno, self.code)
            ),
            key=lambda finding: (finding.line, finding.col),
        )
