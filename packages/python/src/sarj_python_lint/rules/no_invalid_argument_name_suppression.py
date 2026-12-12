from __future__ import annotations

import re
from typing import TYPE_CHECKING, ClassVar, final, override

from sarj_python_lint.rule_base import (
    ColumnEncoding,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
)
from sarj_python_lint.rules._suppression_comments import scan_comments_or_none


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_FORBIDDEN = re.compile(
    r"(?:^|[,:\s\[])\s*(?:N803|invalid-argument-name|non-lowercase-parameter-name)(?=$|[,\]\s])", re.IGNORECASE
)


@final
class NoInvalidArgumentNameSuppression(Rule):
    id = "no-invalid-argument-name-suppression"
    code = "SARJ448"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        summary="External parameter spelling must use framework aliases instead of disabling snake_case naming.",
        rationale="Naming suppressions leak an external wire vocabulary into Python APIs and normalize future exceptions.",
        remediation=(
            "Keep the Python parameter snake_case and preserve the external spelling with FastAPI `Query`/`Path` aliases "
            "or Pydantic `Field` aliases."
        ),
        category=RuleCategory.MAINTAINABILITY,
        limitations=("Generated source is excluded.",),
        examples={
            "camel-case-parameter-suppression": RuleExample(
                title="A wire parameter disables Python naming",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/routes.py": "def route(businessFunction: str):  # ruff: ignore[invalid-argument-name]\n    ...\n"
                },
                focus_path="app/routes.py",
                expected_count=1,
                public=True,
            ),
            "snake-case-wire-alias": RuleExample(
                title="A framework alias preserves external spelling",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/routes.py": "from fastapi import Query\ndef route(business_function: str = Query(alias='businessFunction')): ...\n"
                },
                focus_path="app/routes.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        source = context.source
        if context.generated:
            return []
        comments = scan_comments_or_none(source)
        if comments is None:
            return []
        return [
            Diagnostic(
                path=path,
                line=comment.line,
                col=comment.col,
                code=self.code,
                message=(
                    "do not suppress Python argument naming; use a snake_case parameter and an explicit wire alias"
                ),
                column_encoding=ColumnEncoding.CODEPOINTS,
            )
            for comment in comments
            if _FORBIDDEN.search(comment.body)
        ]
